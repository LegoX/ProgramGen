from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

from programgen.execution.probes import _run_probe, smoke_probe
from programgen.execution.state import StageState
from programgen.models import AgentConfig, CreateConfig, ReferenceBuild, RepoRef
from programgen.models import TestConfig as GenerationTestConfig
from programgen.modes.reverse.output import (
    UnpublishableTestsError,
    _ensure_publishable_tests,
)
from programgen.modes.reverse.reference import (
    _gold_probe_summary,
    _reference_executable_unusable_reason,
)
from programgen.modes.reverse.tests import run_test_stage


def _executable(tmp_path: Path, source: str) -> Path:
    executable = tmp_path / "executable"
    executable.write_text(f"#!{sys.executable}\n{source}\n", encoding="utf-8")
    executable.chmod(0o755)
    return executable


@pytest.mark.parametrize(
    "stdout,stderr",
    [
        (b"\xff\xfe\x00", b"diagnostic:\x80\n"),
        ("\u7528\u6cd5：\u5de5\u5177 café\n".encode(), "\u63d0\u793a：\u6210\u529f\n".encode()),
    ],
    ids=["non-utf8", "utf8"],
)
def test_all_probe_paths_accept_stable_binary_and_text_output(tmp_path, stdout, stderr):
    executable = _executable(
        tmp_path,
        f"import os\nos.write(1, {stdout!r})\nos.write(2, {stderr!r})",
    )

    result = smoke_probe(executable, timeout=2)

    assert result["accepted"]
    assert len(result["stable_commands"]) == 4
    first = result["observations"][0]["first"]
    for stream, payload in (("stdout", stdout), ("stderr", stderr)):
        assert first[stream] == payload.decode("utf-8", errors="backslashreplace")
        assert first[f"{stream}_bytes"] == len(payload)
        assert first[f"{stream}_sha256"] == hashlib.sha256(payload).hexdigest()

    summary = _gold_probe_summary(executable, timeout_seconds=2)
    assert f"stdout_bytes={len(stdout)}" in summary
    assert f"stdout_sha256={hashlib.sha256(stdout).hexdigest()}" in summary
    assert f"stderr_sha256={hashlib.sha256(stderr).hexdigest()}" in summary
    assert _reference_executable_unusable_reason(executable, timeout_seconds=2) is None


@pytest.mark.parametrize("stream,fd", [("stdout", 1), ("stderr", 2)])
@pytest.mark.parametrize("second_tail", [b"\xfe", b"\xff\x00"], ids=["bytes", "length"])
def test_changing_binary_output_is_rejected_even_when_previews_match(
    tmp_path, stream, fd, second_tail
):
    executable = _executable(
        tmp_path,
        "import os\nfrom pathlib import Path\n"
        f"tail = b'\\xff' if Path.cwd().name == 'first' else {second_tail!r}\n"
        f"os.write({fd}, b'p' * 8000 + tail)",
    )

    result = smoke_probe(executable, timeout=2)

    assert not result["accepted"]
    assert result["reason"] == "no-stable-observable-smoke-command"
    first, second = (result["observations"][0][key] for key in ("first", "second"))
    assert first[stream] == second[stream]  # The difference is beyond the preview.
    assert first[f"{stream}_sha256"] != second[f"{stream}_sha256"]
    assert first[f"{stream}_bytes"] == 8001
    assert second[f"{stream}_bytes"] == 8000 + len(second_tail)


def test_timed_out_probe_keeps_binary_output_and_reaps_process(tmp_path):
    pid_path = tmp_path / "probe/pid"
    executable = _executable(
        tmp_path,
        "import os, time\nfrom pathlib import Path\n"
        f"Path({str(pid_path)!r}).write_text(Path('/proc/self/status').read_text())\n"
        "os.write(1, b'\\xff')\nos.write(2, b'\\xfe')\ntime.sleep(30)",
    )

    result = _run_probe(executable, [], cwd=tmp_path / "probe", timeout=1)

    assert result["timeout"]
    assert result["returncode"] is None
    assert result["stdout"] == "\\xff"
    assert result["stderr"] == "\\xfe"
    assert result["stdout_bytes"] == result["stderr_bytes"] == 1
    assert result["stdout_sha256"] == hashlib.sha256(b"\xff").hexdigest()
    # PIDs inside bubblewrap belong to its PID namespace, not the host.
    # No process may retain the unique task ownership environment after timeout.
    for environ in Path('/proc').glob('[0-9]*/environ'):
        try:
            assert (b'PROGRAMGEN_EXECUTION_ROOT=' + str(tmp_path / 'probe').encode() + b'\0') not in environ.read_bytes()
        except (OSError, ProcessLookupError):
            continue


def test_reverse_probe_timeouts_keep_existing_classification(tmp_path):
    executable = _executable(tmp_path, "import time\ntime.sleep(30)")

    summary = _gold_probe_summary(executable, timeout_seconds=0.1)

    assert summary.count("timed out after 0.1s") == 3
    assert (
        _reference_executable_unusable_reason(executable, timeout_seconds=0.1) is None
    )


def test_startup_failure_reverse_output_is_still_rejected(tmp_path):
    executable = _executable(
        tmp_path,
        "import os\nos.write(2, b'\\xff\\nModuleNotFoundError: No module named absent\\n')"
        "\nraise SystemExit(1)",
    )

    assert not smoke_probe(executable, timeout=2)["accepted"]
    reason = _reference_executable_unusable_reason(executable, timeout_seconds=2)
    assert reason is not None
    assert "ModuleNotFoundError: No module named absent" in reason


def test_distinct_binary_startup_messages_are_not_collapsed(tmp_path):
    executable = _executable(
        tmp_path,
        "import os, sys\n"
        "tail = b'\\xff' if len(sys.argv) == 1 else b'\\xfe'\n"
        "os.write(2, b'ImportError: absent ' + tail + b'\\n')\nraise SystemExit(1)",
    )

    assert _reference_executable_unusable_reason(executable, timeout_seconds=2) is None


def test_binary_debug_fallback_skips_nontext_and_remains_unpublishable(tmp_path):
    executable = _executable(
        tmp_path,
        "import os, sys\n"
        "if len(sys.argv) == 1:\n    os.write(1, b'\\xff\\xfe')\n"
        "else:\n    print('usage: tool --help --version')",
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    config = CreateConfig(
        repo="owner/binary",
        agent=AgentConfig(run_agent=False),
        tests=GenerationTestConfig(
            min_tests=200,
            min_agent_tests=200,
            min_coverage_categories=8,
            require_agent_tests=True,
        ),
    )
    state = StageState(tmp_path / "state")
    build = ReferenceBuild(
        executable=executable,
        sha256=hashlib.sha256(executable.read_bytes()).hexdigest(),
        build_script="",
        binary_name="tool",
    )

    branches, tests_json, manifest = run_test_stage(
        config=config,
        state=state,
        ref=RepoRef("owner", "binary", "https://example/binary.git", None, "a" * 40),
        repo_path=repo,
        build=build,
    )

    debug = manifest["debug_fallback"]
    assert debug["test_count"] > 0
    assert not debug["training_eligible"]
    debug_catalog = Path(debug["debug_artifact_dir"]) / "tests.json"
    assert "no_args" not in debug_catalog.read_text()
    assert json.loads(debug_catalog.read_text())["branches"]
    assert manifest["test_count"] == 0
    assert not manifest["training_eligible"]
    with pytest.raises(UnpublishableTestsError):
        _ensure_publishable_tests(
            config=config,
            branches_dir=branches,
            tests_json_path=tests_json,
            test_manifest=manifest,
        )
