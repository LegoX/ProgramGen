"""Regressions for the frozen jq, go-toml and minimist buildability failures."""
from pathlib import Path
from dataclasses import replace
import subprocess
import sys

import pytest

from programgen.execution.runtime import resolve_runtime, runtime_base_image
from programgen.execution.state import StageState
from programgen.inventory.repository import profile_project
from programgen.models import CreateConfig, RepoRef, RuntimeConfig, StaticResult
from programgen.modes.reverse.mode import ReverseMode
from programgen.modes.reverse.reference import build_reference
from programgen.modes.forward.measurement import _parse_test_output, _run_tests_local


@pytest.mark.parametrize("language", ["c", "cpp", "mixed"])
def test_autotools_checkout_builds_an_actual_executable(tmp_path: Path, monkeypatch, language):
    (tmp_path / "configure.ac").write_text(
        "AC_INIT([native-probe], [1.0])\nAM_INIT_AUTOMAKE([foreign])\n"
        "AC_PROG_CC\nAC_PROG_CXX\nLT_INIT\nAC_CONFIG_FILES([Makefile])\nAC_OUTPUT\n"
    )
    suffix = "cpp" if language == "cpp" else "c"
    (tmp_path / "Makefile.am").write_text(
        f"bin_PROGRAMS = native-probe\nnative_probe_SOURCES = main.{suffix}"
        + (" helper.cpp" if language == "mixed" else "") + "\n"
    )
    # Like jq's bundled Oniguruma, these sources need GNU extensions. Let
    # configure negotiate the dialect instead of imposing Make's strict C11.
    extension_check = '#ifdef __STRICT_ANSI__\n#error GNU extensions required\n#endif\n'
    helper = 'const char *message(void);\n' if language == "mixed" else (
        'const char *message(void) { return "native probe"; }\n'
    )
    (tmp_path / f"main.{suffix}").write_text(
        '#include <stdio.h>\n#include <stdlib.h>\n' + extension_check + helper
        + 'int main(int argc, char **argv) {\n'
        '  char *buffer = (char *)alloca(argc + 1);\n'
        '  snprintf(buffer, argc + 1, "%d", argc);\n'
        '  puts(message()); return buffer[0] == 0;\n}\n'
    )
    if language == "mixed":
        (tmp_path / "helper.cpp").write_text(
            extension_check + 'extern "C" const char *message(void) { return "native probe"; }\n'
        )
    # Frontend-only package metadata must not hide the native project.
    (tmp_path / "package.json").write_text('{"devDependencies": {"eslint": "9"}}')
    profile = profile_project(tmp_path)
    assert (profile.language, profile.build_system) == (language, "autotools")
    runtime = resolve_runtime(tmp_path, profile, RuntimeConfig())
    assert runtime["runtime"] == "native"
    # Exercise the production mode and recipe; only container execution is local.
    def execute_locally(request, *, drivers):
        process = subprocess.run(
            ["bash", "-c", request.build_script.replace("/out", str(request.out_dir))],
            cwd=request.source_dir, capture_output=True, text=True, timeout=90,
        )
        if process.returncode:
            raise RuntimeError(process.stdout + process.stderr)

    monkeypatch.setattr("programgen.modes.reverse.reference.execute_reference_build", execute_locally)
    ref = RepoRef("example", "native-probe", "https://example.com/probe.git", None, "a" * 40)
    work = tmp_path.parent / (tmp_path.name + "-build")
    static = StaticResult(ref, tmp_path, profile, runtime, work, metadata={"_reference_builder": build_reference})
    config = CreateConfig(repo="example/native-probe", binary="native-probe")
    mode = ReverseMode(config, StageState(work), ref)
    result = mode.check_buildability(static)
    assert result.accepted
    assert runtime["build_profile"]["standard"] == "configure-selected"
    executable = Path(result.artifacts["executable"])
    assert executable.read_bytes().startswith(b"\x7fELF")
    assert subprocess.check_output([executable], text=True).strip() == "native probe"
    executable.unlink()
    missing = ReverseMode(replace(config, binary="missing-binary"), StageState(work), ref)
    with pytest.raises(RuntimeError, match="step=artifact"):
        missing.check_buildability(static)
    assert not executable.exists()
    unsupported = replace(static, profile=replace(profile, build_system="unsupported"))
    rejected = mode.check_buildability(unsupported)
    assert not rejected.accepted and rejected.reason == "profile-build-system-unsupported"


@pytest.mark.parametrize("version", ["1.18", "1.18.10", "1.20.1"])
def test_go_versions_predating_bookworm_keep_the_requested_toolchain(tmp_path: Path, version: str):
    (tmp_path / "go.mod").write_text(f"module example.com/probe\n\ngo {version}\n")
    runtime = resolve_runtime(tmp_path, profile_project(tmp_path), RuntimeConfig())
    assert runtime["version"] == version
    assert runtime_base_image(runtime) == f"golang:{version}"
    assert runtime_base_image({"runtime": "go", "version": version}) == f"golang:{version}"


def test_go_patch_version_in_current_module_is_not_truncated(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module example.com/probe\n\ngo 1.23.6\n")
    runtime = resolve_runtime(tmp_path, profile_project(tmp_path), RuntimeConfig())
    assert runtime["version"] == "1.23.6"
    assert runtime_base_image(runtime) == "golang:1.23.6-bookworm"


def test_tap_is_measured_after_npm_pretest_lint():
    text = """0 errors, 7 warnings
> tape test/*.js
TAP version 13
# first group
ok 1 should be deeply equivalent
not ok 2 should be equal
  ---
  message: '10 passed, 0 failed is only diagnostic text'
  ...
ok 3 argument is not unknown
1..3
# tests 3
# pass 2
# fail 1
[programgen] test exit code: 1
"""
    assert _parse_test_output(text, language="javascript") == {"passed": 2, "total": 3, "coverage": None}


def test_tap_subtests_are_not_double_counted_and_directives_are_excluded():
    text = """TAP version 13
# Subtest: first group
    ok 1 nested assertion
    ok 2 nested assertion
    1..2
ok 1 first group
ok 2 platform # SKIP unavailable
not ok 3 future case # TODO unfinished
not ok 4 actual failure
1..4
"""
    assert _parse_test_output(text) == {"passed": 1, "total": 2, "coverage": None}


@pytest.mark.parametrize("body", [
    "ok 1 first\n1..2\n",                         # truncated stream
    "ok 1 first\nok 1 duplicate\n1..2\n",         # duplicate ID
    "ok 1 first\nok 3 gap\n1..2\n",               # mismatched numbering
    "ok 1 first\n1..1\n1..1\n",                  # multiple root suites
    "ok 1 first\n1..1\nBail out! interrupted\n",  # fatal after completed plan
    "ok 1 first\n",                               # absent plan
    "ok 1 first\n1..1\n[programgen] test exit code: -9\n",
    "ok 1 first\n1..1\n[programgen] test exit code: 1\n",
])
def test_incomplete_or_inconsistent_tap_cannot_pass(body: str):
    result = _parse_test_output("TAP version 13\n" + body)
    assert result["passed"] == result["total"] == 0
    assert result["failure_kind"] == "test_output_unparsed"


@pytest.mark.parametrize("body", ["1..0 # SKIP empty suite\n", "ok 1 # SKIP unavailable\n1..1\n"])
def test_tap_empty_and_all_skipped_suites_have_no_runnable_tests(body: str):
    result = _parse_test_output("TAP version 13\n" + body)
    assert result["passed"] == result["total"] == 0
    assert result["failure_kind"] == "no-runnable-tests"


def test_real_process_failure_after_complete_tap_is_retained(tmp_path: Path):
    report = _run_tests_local(tmp_path, [sys.executable, "-c",
        "print('TAP version 13\\nok 1 success\\n1..1'); raise SystemExit(3)"], language="javascript")
    assert report["failure_kind"] == "test_output_unparsed"
    assert report["passed"] == report["total"] == 0
