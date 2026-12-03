from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

import programgen.modes.forward.measurement as environment_measurements
from programgen.config import load_create_config
from programgen.execution.state import StageState
from programgen.models import ProjectProfile, RepoEnv


def test_meson_command_carries_language_standard(tmp_path):
    from programgen.modes.forward.test_contracts import NativeAdapter

    (tmp_path / "meson.build").write_text("project('x', 'c')\n")
    cmd = " ".join(NativeAdapter(max_measured_tests=0).test_command_for(tmp_path))
    assert "-Dc_std=c11" in cmd, cmd


def test_native_toolchain_installs_meson():
    from programgen.modes.forward.env import _LANG_TOOLCHAIN

    for lang in ("c", "cpp"):
        assert "meson" in _LANG_TOOLCHAIN[lang]


def test_native_toolchain_layer_installs_meson():
    """The reachable read point. ``_LANG_TOOLCHAIN`` never serves c/cpp.

    ``_toolchain`` returns its own apt line for every native language before it
    reaches the table, so pinning only the table leaves the layer that actually
    ships unverified -- which is how a meson repo got routed to a script that
    could only ever say ``meson: command not found``.
    """
    from programgen.modes.forward.env import _toolchain

    for lang in ("c", "cpp", "mixed"):
        layer = _toolchain(ProjectProfile(language=lang, build_system="meson"))
        assert "meson" in layer, layer


def test_meson_provision_carries_language_standard(tmp_path):
    from programgen.modes.forward.test_contracts import CppAdapter, MixedAdapter

    (tmp_path / "meson.build").write_text("project('x', 'cpp')\n")
    cmd = " ".join(CppAdapter(max_measured_tests=0).provision_command(tmp_path))
    assert "-Dcpp_std=c++17" in cmd, cmd

    mixed = " ".join(MixedAdapter(max_measured_tests=0).provision_command(tmp_path))
    assert "-Dc_std=c11" in mixed and "-Dcpp_std=c++17" in mixed, mixed


def test_meson_reconfigure_branch_keeps_the_standard(tmp_path: Path):
    """The reconfigure arm re-runs setup, so it needs the same flags."""
    from programgen.modes.forward.test_contracts import CppAdapter

    (tmp_path / "meson.build").write_text("project('x', 'cpp')\n")
    script = CppAdapter(max_measured_tests=0).test_command_for(tmp_path)[-1]
    setup_lines = [line for line in script.splitlines() if "meson setup" in line]
    assert setup_lines, script
    assert all("-Dcpp_std=c++17" in line for line in setup_lines), script


@pytest.mark.parametrize(
    "language, log, expected",
    [
        ("c", "gcc: error: undefined reference to `foo'", "c-link"),
        ("c", "gcc -std=c11 x.c\nx.c:3:1: error: expected ';'", "c-compile"),
        ("c", "./a.out\nSegmentation fault (core dumped)", "c-runtime"),
        ("cpp", "g++ -std=c++17 x.cpp\nundefined reference to ...", "cpp-link"),
        ("cpp", "x.cpp:9:5: error: no matching function", "cpp-compile"),
        ("cpp", "./a.out\nSegmentation fault", "cpp-runtime"),
    ],
)
def test_classifier_distinguishes_native_failure_stages(
    language: str, log: str, expected: str
):
    from programgen.modes.forward.measurement import _classify_measured_failure

    assert (
        _classify_measured_failure(log, language=language)["failure_kind"] == expected
    )


def test_timeout_maps_to_language_specific_native_kind():
    from programgen.modes.forward.measurement import _classify_measured_failure

    out = _classify_measured_failure(
        "[programgen] measured tests timed out", language="c"
    )
    assert out["failure_kind"] == "c-test-timeout"


def test_non_native_failure_mentioning_gcc_is_not_classified_as_c():
    from programgen.modes.forward.measurement import _classify_measured_failure

    log = "error: linking with `cc` failed\n  = note: gcc returned exit status 1"
    assert (
        _classify_measured_failure(log, language="rust")["failure_kind"] != "c-compile"
    )


def test_native_test_timeout_reaches_docker_runner(monkeypatch, tmp_path: Path):
    import programgen.modes.forward.env as envmod

    cfg = load_create_config(repo="owner/native", dry_run=True)
    state = StageState(tmp_path / "state")
    env = RepoEnv(
        image_tag="example:env",
        workdir="/workspace/repo",
        test_command=["ctest", "--output-on-failure"],
        repo="owner/native",
        commit="abcdef",
        language="c",
        runtime_manifest={
            "runtime": "native",
            "build_profile": {
                "name": "c-native",
                "test_timeout_seconds": 900,
            },
        },
        built=True,
    )
    seen: dict[str, object] = {}
    monkeypatch.setattr(envmod.shutil, "which", lambda _name: "/usr/bin/docker")
    monkeypatch.setattr(
        environment_measurements,
        "_docker_run_tests",
        lambda *args, **kwargs: seen.update(kwargs) or "1 passed in 0.01s\n",
    )

    envmod._run_tests_measured(cfg, tmp_path, env, state)

    assert seen["timeout_seconds"] == 900


def test_make_branch_enters_compile_step_and_has_no_duplicate_configure():
    from programgen.modes.reverse.reference import build_script_for

    script = build_script_for(
        ProjectProfile(language="c", build_system="make"), None, "demo"
    )
    assert "programgen_enter_build_step compile" in script
    assert script.count("programgen_enter_build_step configure") <= 1


def _run_native_command(cmd: list[str], repo: Path) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    # Keep the fixture independent of the host's pytest plugins while retaining
    # the toolchain binaries available to this workspace.
    return subprocess.run(
        cmd, cwd=repo, capture_output=True, text=True, timeout=120, env=env
    )


def _cmake_fixture(repo: Path, language: str) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    if language == "c":
        (repo / "main.c").write_text("int main(void) { return 0; }\n")
        source = "main.c"
        project_langs = "C"
    elif language == "cpp":
        (repo / "main.cpp").write_text("int main() { return 0; }\n")
        source = "main.cpp"
        project_langs = "CXX"
    else:
        (repo / "main.c").write_text(
            "int helper(void);\nint main(void) { return helper() == 41 ? 0 : 1; }\n"
        )
        (repo / "helper.cpp").write_text('extern "C" int helper(void) { return 41; }\n')
        source = "main.c helper.cpp"
        project_langs = "C CXX"
    (repo / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.16)\n"
        f"project(native_fixture LANGUAGES {project_langs})\n"
        "enable_testing()\n"
        f"add_executable(native_fixture {source})\n"
        "add_test(NAME native_fixture COMMAND native_fixture)\n"
    )


@pytest.mark.parametrize(
    "language, adapter_type",
    [("c", "CAdapter"), ("cpp", "CppAdapter"), ("mixed", "MixedAdapter")],
)
def test_native_cmake_fixture_really_builds_and_tests(
    tmp_path: Path, language: str, adapter_type: str
):
    """Exercise the emitted CMake command, not only its string rendering."""
    import programgen.modes.forward.test_contracts as testsmod

    repo = tmp_path / language
    _cmake_fixture(repo, language)
    adapter = getattr(testsmod, adapter_type)(max_measured_tests=0)
    result = _run_native_command(adapter.test_command_for(repo), repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "100% tests passed" in result.stdout, result.stdout + result.stderr


def test_native_make_fixture_preserves_space_containing_flags(tmp_path: Path):
    from programgen.modes.forward.test_contracts import MixedAdapter

    repo = tmp_path / "make"
    repo.mkdir()
    (repo / "Makefile").write_text(
        ".PHONY: all test\n"
        "all:\n"
        '\t@test "$(CC)" = gcc\n'
        "\t@test \"$(CFLAGS)\" = '-std=c11 -Wno-error'\n"
        '\t@test "$(CXX)" = g++\n'
        "\t@test \"$(CXXFLAGS)\" = '-std=c++17 -Wno-error'\n"
        "test: all\n"
    )
    result = _run_native_command(
        MixedAdapter(max_measured_tests=0).test_command_for(repo), repo
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("meson") is None, reason="meson is not installed")
def test_native_meson_mixed_fixture_really_builds_and_tests(tmp_path: Path):
    from programgen.modes.forward.test_contracts import MixedAdapter

    repo = tmp_path / "meson"
    repo.mkdir()
    (repo / "main.c").write_text(
        "int helper(void);\nint main(void) { return helper() == 7 ? 0 : 1; }\n"
    )
    (repo / "helper.cpp").write_text('extern "C" int helper(void) { return 7; }\n')
    (repo / "meson.build").write_text(
        "project('mixed_fixture', 'c', 'cpp', version: '0.1')\n"
        "exe = executable('mixed_fixture', ['main.c', 'helper.cpp'])\n"
        "test('mixed_fixture', exe)\n"
    )
    result = _run_native_command(
        MixedAdapter(max_measured_tests=0).test_command_for(repo), repo
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1/1" in result.stdout or "Ok:                 1" in result.stdout, (
        result.stdout
    )
