import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from programgen.execution.probes import _stable_observable
from programgen.modes.reverse.mode import ReverseMode
from programgen.modes.reverse.output import UnpublishableTestsError


@pytest.mark.parametrize(
    "returncode,output",
    [
        (
            127,
            "executable: error while loading shared libraries: libfoo.so: cannot open shared object file",
        ),
        (127, "executable: symbol lookup error: undefined symbol: foo"),
        (127, "executable: /lib/libc.so.6: version 'GLIBC_2.38' not found"),
        (1, "bwrap: execvp /missing: No such file or directory"),
        (-11, ""),
        (-6, "Aborted"),
    ],
)
def test_stable_startup_failures_are_not_cli_success(returncode, output):
    observation = dict(returncode=returncode, stdout="", stderr=output, timeout=False)
    assert not _stable_observable(observation, observation)


@pytest.mark.parametrize(
    "returncode,output",
    [
        (2, "Usage: tool INPUT"),
        (1, "Cannot open input file: missing.txt"),
        (0, "tool 1.2 (glibc compatible)"),
    ],
)
def test_normal_cli_help_and_input_errors_remain_observable(returncode, output):
    observation = dict(returncode=returncode, stdout=output, stderr="", timeout=False)
    assert _stable_observable(observation, observation)


def make_mode():
    mode = object.__new__(ReverseMode)
    mode.config = SimpleNamespace(
        dry_run=False,
        tests=SimpleNamespace(min_tests=200, require_agent_tests=True),
    )
    mode.state = SimpleNamespace()
    mode.ref = SimpleNamespace()
    return mode


def test_unpublishable_tests_stop_before_docs(tmp_path):
    branches = tmp_path / "branches"
    branches.mkdir()
    tests_json = tmp_path / "tests.json"
    tests_json.write_text(json.dumps({"branches": {}}))
    manifest = dict(
        test_count=0,
        training_eligible=False,
        rejection_reason="reference-executable-unusable: missing runtime",
    )
    mode = make_mode()
    reference = SimpleNamespace(repo_path=tmp_path, build=SimpleNamespace(executable=__import__("pathlib").Path("/bin/echo"), runtime_dependencies=[]), profile=None)
    with (
        patch(
            "programgen.modes.reverse.mode.run_test_stage",
            return_value=(branches, tests_json, manifest),
        ),
        patch("programgen.modes.reverse.mode.run_docs_stage") as docs,
    ):
        with pytest.raises(
            UnpublishableTestsError, match="reference-executable-unusable"
        ):
            tests = mode.acquire_tests(reference)
            mode.build_spec(reference, tests)
        docs.assert_not_called()


def test_publishable_tests_still_reach_docs(tmp_path):
    branches = tmp_path / "branches"
    branches.mkdir()
    (branches / "main.tar.gz").write_bytes(b"already-validated-archive")
    tests_json = tmp_path / "tests.json"
    tests_json.write_text(json.dumps({"branches": {"main": {"tests": [{}] * 200}}}))
    manifest = dict(test_count=200, training_eligible=True)
    mode = make_mode()
    reference = SimpleNamespace(repo_path=tmp_path, build=SimpleNamespace(executable=__import__("pathlib").Path("/bin/echo"), runtime_dependencies=[]), profile=None)
    with (
        patch(
            "programgen.modes.reverse.mode.run_test_stage",
            return_value=(branches, tests_json, manifest),
        ),
        patch(
            "programgen.modes.reverse.mode.run_docs_stage",
            return_value=(tmp_path / "docs", tmp_path / "assets", {}),
        ) as docs,
    ):
        tests = mode.acquire_tests(reference)
        mode.build_spec(reference, tests)
        docs.assert_called_once()


def test_docs_written_directly_to_destination_are_preserved(tmp_path):
    import json

    from programgen.modes.reverse.output import _adopt_agent_docs

    docs = tmp_path / "docs" / "clean"
    docs.mkdir(parents=True)
    usage = docs / "USAGE.md"
    usage.write_text("# Usage\nRun tool --help")
    manifest = tmp_path / "docs" / "docs_manifest.json"
    manifest.write_text(json.dumps({"docs_dir": str(docs), "leak_scan_pass": True}))
    assets = tmp_path / "docs" / "assets"
    result = _adopt_agent_docs(manifest, docs, assets)
    assert result is not None
    assert usage.read_text() == "# Usage\nRun tool --help"
    assert assets.is_dir()
    assert list(assets.iterdir()) == []


def test_nested_docs_source_is_not_deleted(tmp_path):
    import json

    from programgen.modes.reverse.output import _adopt_agent_docs

    docs = tmp_path / "clean"
    source = docs / "nested"
    source.mkdir(parents=True)
    usage = source / "USAGE.md"
    usage.write_text("usage")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"docs_dir": str(source)}))
    assert _adopt_agent_docs(manifest, docs, tmp_path / "assets") is None
    assert usage.read_text() == "usage"
