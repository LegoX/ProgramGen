from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from programgen.execution.probes import smoke_probe
from programgen.inventory import candidate_bank_record_to_build_candidate
from programgen.inventory.repository import profile_project
from programgen.models import (
    BuildabilityResult,
    CreateConfig,
    ProjectProfile,
    ReferenceBuild,
    RepoRef,
    RuntimeConfig,
)
from programgen.modes.reverse.reference import build_reference, build_script_for
from programgen.production import build_candidate, classify_build_failure


class BuildableInventoryTests(unittest.TestCase):
    def test_candidate_bank_record_maps_to_build_candidate(self) -> None:
        record = {
            "repo_key": "Owner/Tool",
            "commit_sha": "abcdef1234567890",
            "source_language": "Python",
            "tier": "A",
            "overall_score": 0.91,
            "likely_commands": {"smoke": ["./tool --help"]},
        }

        candidate = candidate_bank_record_to_build_candidate(record)

        self.assertEqual(candidate["candidate_key"], "owner/tool@abcdef123456")
        self.assertEqual(candidate["full_name"], "Owner/Tool")
        self.assertEqual(candidate["owner"], "Owner")
        self.assertEqual(candidate["name"], "Tool")
        self.assertEqual(candidate["commit"], "abcdef1234567890")
        self.assertEqual(candidate["language"], "Python")
        self.assertEqual(candidate["binary"], "tool")
        self.assertIs(candidate["source_candidate"], record)

    def test_build_candidate_rejects_large_checkout_before_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidate = {
                "candidate_key": "owner/tool@abcdef123456",
                "full_name": "Owner/Tool",
                "owner": "Owner",
                "name": "Tool",
                "clone_url": "https://github.com/Owner/Tool.git",
                "commit": "abcdef1234567890abcdef1234567890abcdef12",
            }

            def fake_clone(
                _ref: RepoRef,
                dest: Path,
                *,
                clean_existing: bool = False,
            ) -> None:
                self.assertTrue(clean_existing)
                dest.mkdir(parents=True)
                (dest / "huge.bin").write_bytes(b"123456")

            with (
                patch("programgen.production.MAX_REPO_BYTES", 5),
                patch(
                    "programgen.production.clone_at_ref", side_effect=fake_clone
                ),
                patch("programgen.production.profile_project") as profile_mock,
            ):
                result = build_candidate(
                    candidate,
                    run_dir=root,
                    runtime=RuntimeConfig(),
                    smoke_timeout_seconds=1,
                )

        self.assertFalse(result["accepted"])
        self.assertEqual(result["stage"], "checkout")
        self.assertIn("repo-too-large", result["reason"])
        profile_mock.assert_not_called()

    def test_build_candidate_reuses_runtime_recorded_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            executable = root / "built" / "executable"
            executable.parent.mkdir()
            __import__("shutil").copyfile("/bin/echo", executable)
            executable.chmod(0o755)
            candidate = {
                "candidate_key": "owner/tool@abcdef123456",
                "full_name": "Owner/Tool",
                "owner": "Owner",
                "name": "Tool",
                "clone_url": "https://github.com/Owner/Tool.git",
                "commit": "abcdef1234567890abcdef1234567890abcdef12",
            }
            recorded_smoke = {
                "accepted": True,
                "stable_commands": ["no_args"],
                "reason": "stable-observable-smoke-command",
            }
            reference = ReferenceBuild(
                executable=executable,
                sha256="0" * 64,
                build_script="echo build",
                binary_name="tool",
                build_manifest={"smoke": recorded_smoke, "executable_kind": "native"},
            )
            profile = ProjectProfile(
                language="go",
                build_system="go",
                candidate_binaries=["."],
            )

            def fake_clone(
                _ref: RepoRef,
                dest: Path,
                *,
                clean_existing: bool = False,
            ) -> None:
                self.assertTrue(clean_existing)
                dest.mkdir(parents=True)
                (dest / "go.mod").write_text("module example.com/tool\n")

            with (
                patch(
                    "programgen.production.clone_at_ref", side_effect=fake_clone
                ),
                patch(
                    "programgen.production.profile_project", return_value=profile
                ),
                patch(
                    "programgen.production.resolve_runtime",
                    return_value={
                        "runtime": "go",
                        "version": "1.22",
                        "fingerprint": "fp",
                    },
                ),
                patch(
                    "programgen.production.build_reference",
                    return_value=reference,
                ),
                patch(
                    "programgen.production.smoke_probe",
                    side_effect=AssertionError("local smoke must not rerun"),
                ),
            ):
                result = build_candidate(
                    candidate,
                    run_dir=root / "run",
                    runtime=RuntimeConfig(),
                    smoke_timeout_seconds=5,
                )

        self.assertTrue(result["accepted"])
        self.assertEqual(result["smoke"], recorded_smoke)

    def test_forward_only_does_not_require_reference_executable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidate = {
                "candidate_key": "owner/library@abcdef123456",
                "full_name": "Owner/Library",
                "owner": "Owner",
                "name": "Library",
                "clone_url": "https://github.com/Owner/Library.git",
                "commit": "abcdef1234567890abcdef1234567890abcdef12",
            }
            profile = ProjectProfile(
                language="python",
                build_system="python",
                candidate_binaries=[],
            )

            def fake_clone(
                _ref: RepoRef,
                dest: Path,
                *,
                clean_existing: bool = False,
            ) -> None:
                self.assertTrue(clean_existing)
                dest.mkdir(parents=True)
                (dest / "pyproject.toml").write_text("[project]\nname = 'library'\n")

            def without_check(_handler, static):
                return BuildabilityResult(
                    static=static,
                    mode="forward",
                    status="passed",
                    artifacts={"artifact": "precheck.json"},
                )

            without_config = CreateConfig(
                repo="owner/library",
                ref=candidate["commit"],
                mode="forward",
                state_dir=root / "state",
                runtime=RuntimeConfig(),
            )

            with (
                patch(
                    "programgen.production.clone_at_ref", side_effect=fake_clone
                ),
                patch(
                    "programgen.production.profile_project", return_value=profile
                ),
                patch(
                    "programgen.production.resolve_runtime",
                    return_value={
                        "runtime": "python",
                        "version": "3.11",
                        "fingerprint": "fp",
                    },
                ),
                patch("programgen.production.build_reference") as reference_mock,
                patch(
                    "programgen.modes.forward.mode.ForwardMode.check_buildability",
                    new=without_check,
                ),
            ):
                result = build_candidate(
                    candidate,
                    run_dir=root / "run",
                    runtime=RuntimeConfig(),
                    smoke_timeout_seconds=5,
                    modes=("forward",),
                    base_config=without_config,
                )

        self.assertTrue(result["accepted"])
        self.assertIsNone(result["executable"])
        self.assertEqual(result["mode_checks"]["forward"]["status"], "passed")
        reference_mock.assert_not_called()

    def test_mixed_mode_checks_are_independent_and_share_static_work(self) -> None:
        outcomes = (
            ("passed", "passed"),
            ("passed", "failed"),
            ("failed", "passed"),
            ("failed", "failed"),
        )
        for with_status, without_status in outcomes:
            with (
                self.subTest(
                    reverse=with_status,
                    forward=without_status,
                ),
                tempfile.TemporaryDirectory() as tmp,
            ):
                root = Path(tmp)
                candidate = {
                    "candidate_key": "owner/tool@abcdef123456",
                    "full_name": "Owner/Tool",
                    "owner": "Owner",
                    "name": "Tool",
                    "clone_url": "https://github.com/Owner/Tool.git",
                    "commit": "abcdef1234567890abcdef1234567890abcdef12",
                }
                profile = ProjectProfile(
                    language="python",
                    build_system="python",
                    candidate_binaries=["tool"],
                )
                counts = {
                    "clone": 0,
                    "profile": 0,
                    "runtime": 0,
                    "reverse": 0,
                    "forward": 0,
                }

                def fake_clone(
                    _ref: RepoRef,
                    dest: Path,
                    *,
                    clean_existing: bool = False,
                ) -> None:
                    self.assertTrue(clean_existing)
                    counts["clone"] += 1
                    dest.mkdir(parents=True)
                    (dest / "pyproject.toml").write_text("[project]\nname = 'tool'\n")

                def fake_profile(_repo: Path) -> ProjectProfile:
                    counts["profile"] += 1
                    return profile

                def fake_runtime(*_args, **_kwargs) -> dict:
                    counts["runtime"] += 1
                    return {
                        "runtime": "python",
                        "version": "3.11",
                        "fingerprint": "runtime",
                    }

                def with_check(_handler, static):
                    counts["reverse"] += 1
                    executable = root / "tool"
                    executable.write_text("#!/bin/sh\nexit 0\n")
                    executable.chmod(0o755)
                    return BuildabilityResult(
                        static=static,
                        mode="reverse",
                        status=with_status,
                        artifacts=(
                            {
                                "executable": str(executable),
                                "binary_name": "tool",
                            }
                            if with_status == "passed"
                            else {
                                "smoke": {
                                    "accepted": False,
                                    "reason": "no-stable-observable-smoke-command",
                                }
                            }
                        ),
                        reason=(
                            None if with_status == "passed" else "reverse failed"
                        ),
                    )

                def without_check(_handler, static):
                    counts["forward"] += 1
                    return BuildabilityResult(
                        static=static,
                        mode="forward",
                        status=without_status,
                        artifacts=(
                            {"artifact": str(root / "precheck.json")}
                            if without_status == "passed"
                            else {}
                        ),
                        reason=(
                            None
                            if without_status == "passed"
                            else "forward failed"
                        ),
                    )

                without_config = CreateConfig(
                    repo="owner/tool",
                    mode="forward",
                    state_dir=root / "state",
                    runtime=RuntimeConfig(),
                )
                with (
                    patch(
                        "programgen.production.clone_at_ref",
                        side_effect=fake_clone,
                    ),
                    patch(
                        "programgen.production.profile_project",
                        side_effect=fake_profile,
                    ),
                    patch(
                        "programgen.production.resolve_runtime",
                        side_effect=fake_runtime,
                    ),
                    patch(
                        "programgen.modes.reverse.mode.ReverseMode.check_buildability",
                        new=with_check,
                    ),
                    patch(
                        "programgen.modes.forward.mode.ForwardMode.check_buildability",
                        new=without_check,
                    ),
                ):
                    result = build_candidate(
                        candidate,
                        run_dir=root / "run",
                        runtime=RuntimeConfig(),
                        smoke_timeout_seconds=5,
                        modes=("reverse", "forward"),
                        base_config=without_config,
                    )

                self.assertEqual(
                    result["accepted"],
                    with_status == "passed" or without_status == "passed",
                )
                self.assertEqual(
                    result["mode_checks"]["reverse"]["status"],
                    with_status,
                )
                self.assertEqual(
                    result["mode_checks"]["forward"]["status"],
                    without_status,
                )
                self.assertEqual(
                    counts,
                    {
                        "clone": 1,
                        "profile": 1,
                        "runtime": 1,
                        "reverse": 1,
                        "forward": 1,
                    },
                )
                if with_status == "failed":
                    self.assertFalse(result["smoke"]["accepted"])

    def test_smoke_probe_accepts_stable_help_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "tool"
            exe.write_text("#!/bin/sh\necho usage: tool\n")
            exe.chmod(0o755)

            result = smoke_probe(exe, timeout=2)

        self.assertTrue(result["accepted"])
        self.assertIn("no_args", result["stable_commands"])

    def test_smoke_probe_rejects_stable_python_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "tool"
            exe.write_text(
                "#!/bin/sh\necho 'Traceback (most recent call last):' >&2\nexit 1\n"
            )
            exe.chmod(0o755)

            result = smoke_probe(exe, timeout=2)

        self.assertFalse(result["accepted"])
        self.assertEqual(result["reason"], "no-stable-observable-smoke-command")

    def test_clean_runtime_pod_failure_is_retryable_infrastructure(self) -> None:
        kind, retryable = classify_build_failure(
            "Kubernetes clean-runtime pod task-clean finished with phase Failed"
        )

        self.assertEqual(kind, "infrastructure")
        self.assertTrue(retryable)

    def test_structured_build_steps_override_outer_candidate_build_phase(self) -> None:
        cases = {
            "dependency": "build-dependency-unavailable",
            "configure": "build-configuration-unresolved",
            "compile": "candidate-build-failed",
            "artifact": "build-contract-unresolved",
            "build-contract-unresolved": "build-contract-unresolved",
        }
        for step, expected_kind in cases.items():
            with self.subTest(step=step):
                reason = (
                    f"__PROGRAMGEN_BUILD_STEP_FAILED__ step={step} returncode=1\n"
                    "__PROGRAMGEN_BUILD_COMMAND_FAILED__ step=compile returncode=1\n"
                    "__PROGRAMGEN_BUILD_PHASE_FAILED__ phase=candidate-build returncode=1"
                )
                kind, retryable = classify_build_failure(reason)
                self.assertEqual(kind, expected_kind)
                self.assertFalse(retryable)

        kind, retryable = classify_build_failure(
            "__PROGRAMGEN_BUILD_PHASE_FAILED__ phase=candidate-build returncode=1"
        )
        self.assertEqual(kind, "build-contract-unresolved")
        self.assertFalse(retryable)

        kind, retryable = classify_build_failure(
            "runtime bundle too large: 999999 KiB\n"
            "__PROGRAMGEN_BUILD_STEP_FAILED__ step=artifact returncode=1\n"
            "__PROGRAMGEN_BUILD_PHASE_FAILED__ phase=candidate-build returncode=1"
        )
        self.assertEqual(kind, "runtime-bundle-too-large")
        self.assertFalse(retryable)

        kind, retryable = classify_build_failure(
            "__PROGRAMGEN_BUILD_STEP_FAILED__ returncode=1"
        )
        self.assertEqual(kind, "build-contract-unresolved")
        self.assertFalse(retryable)

    def test_structured_build_step_beats_ambiguous_network_text(self) -> None:
        compile_reason = (
            "__PROGRAMGEN_BUILD_STEP_FAILED__ step=compile returncode=1\n"
            "connection reset by peer"
        )
        dependency_reason = (
            "__PROGRAMGEN_BUILD_STEP_FAILED__ step=dependency returncode=1\n"
            "service unavailable"
        )

        self.assertEqual(
            classify_build_failure(compile_reason),
            ("candidate-build-failed", False),
        )
        self.assertEqual(
            classify_build_failure(dependency_reason),
            ("build-dependency-unavailable", False),
        )

    def test_storage_failure_beats_structured_build_step(self) -> None:
        reason = (
            "__PROGRAMGEN_BUILD_STEP_FAILED__ step=compile returncode=1\n"
            "write failed: No space left on device"
        )
        self.assertEqual(classify_build_failure(reason), ("infrastructure", True))


    def test_build_reference_preserves_broken_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            (repo / "broken-link").symlink_to("missing-target")
            out_exe = root / "work" / "reference-build" / "out" / "executable"
            out_exe.parent.mkdir(parents=True)
            out_exe.write_text("#!/bin/sh\necho ok\n")
            out_exe.chmod(0o755)
            ref = RepoRef(
                "owner", "tool", "https://github.com/owner/tool.git", None, "a" * 40
            )
            profile = ProjectProfile(
                language="go", build_system="go", candidate_binaries=["."]
            )
            runtime = RuntimeConfig(backend="docker")

            with patch(
                "programgen.modes.reverse.reference.execute_reference_build",
                return_value=out_exe,
            ):
                build_reference(
                    repo_path=repo,
                    ref=ref,
                    profile=profile,
                    binary=None,
                    work_dir=root / "work",
                    runtime=runtime,
                )

            copied = root / "work" / "reference-build" / "src" / "broken-link"
            self.assertTrue(copied.is_symlink())
            self.assertEqual(copied.readlink(), Path("missing-target"))

    def test_profile_project_detects_python_entrypoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text(
                "[project]\nname = 'tool'\n[project.scripts]\ntool = 'pkg.cli:main'\n"
            )
            (root / "README.md").write_text("Usage: tool --help\n")

            profile = profile_project(root)

        self.assertEqual(profile.language, "python")
        self.assertEqual(profile.build_system, "python")
        self.assertIn("py:module_func:pkg.cli:main", profile.candidate_binaries)

    def test_profile_project_distinguishes_cmake_c_from_cpp(self) -> None:
        cases = (
            ("project(tool LANGUAGES C)\n", "main.c", "c"),
            ("project(tool C)\n", "main.c", "c"),
            ("project(tool LANGUAGES C CXX)\n", "main.c", "mixed"),
            ("cmake_minimum_required(VERSION 3.16)\n", "main.c", "c"),
            ("cmake_minimum_required(VERSION 3.16)\n", "main.cpp", "cpp"),
        )
        for cmake, source, expected in cases:
            with self.subTest(cmake=cmake, source=source):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    (root / "CMakeLists.txt").write_text(cmake)
                    (root / source).write_text("int main(void) { return 0; }\n")

                    profile = profile_project(root)

                self.assertEqual(profile.language, expected)
                self.assertEqual(profile.build_system, "cmake")

    def test_profile_project_distinguishes_make_c_from_cpp(self) -> None:
        cases = (
            ("Makefile", "main.c", "c"),
            ("makefile", "main.cpp", "cpp"),
            ("GNUmakefile", "main.cc", "cpp"),
        )
        for makefile, source, expected in cases:
            with (
                self.subTest(makefile=makefile, source=source),
                tempfile.TemporaryDirectory() as tmp,
            ):
                root = Path(tmp)
                (root / makefile).write_text("all:\n\t@true\n")
                (root / source).write_text("int main(void) { return 0; }\n")

                profile = profile_project(root)

                self.assertEqual(profile.language, expected)
                self.assertEqual(profile.build_system, "make")

    def test_profile_project_detects_make_driven_python_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Makefile").write_text("test:\n\tpython -m pytest tests -v\n")
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_tool.py").write_text("def test_tool():\n    assert True\n")

            profile = profile_project(root)

        self.assertEqual(profile.language, "python")
        self.assertEqual(profile.build_system, "python")
        self.assertEqual(profile.candidate_binaries, [])

    def test_profile_project_does_not_invent_c_for_makefile_only_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Makefile").write_text("all:\n\t@echo ok\n")

            profile = profile_project(root)

        self.assertEqual(profile.language, "unknown")
        self.assertEqual(profile.build_system, "make")

    def test_tool_only_pyproject_does_not_override_c_make_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text("[tool.ruff]\nline-length = 100\n")
            (root / "Makefile").write_text("all:\n\tcc main.c -o tool\n")
            (root / "main.c").write_text("int main(void) { return 0; }\n")

            profile = profile_project(root)

        self.assertEqual(profile.language, "c")
        self.assertEqual(profile.build_system, "make")

    def test_packaging_pyproject_remains_python(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text(
                '[project]\nname = "native-extension"\nversion = "1.0"\n'
            )
            (root / "Makefile").write_text("all:\n\tcc main.c -o tool\n")
            (root / "main.c").write_text("int main(void) { return 0; }\n")

            profile = profile_project(root)

        self.assertEqual(profile.language, "python")
        self.assertEqual(profile.build_system, "python")

    def test_python_package_precedes_cmake_extension_language(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "setup.py").write_text("from setuptools import setup\n")
            (root / "CMakeLists.txt").write_text("project(extension LANGUAGES C)\n")
            (root / "extension.c").write_text("int extension(void) { return 0; }\n")

            profile = profile_project(root)

        self.assertEqual(profile.language, "python")
        self.assertEqual(profile.build_system, "python")

    def test_profile_project_detects_npm_bin_entrypoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "package.json").write_text(
                json.dumps({"bin": {"tool": "dist/cli.js"}})
            )

            profile = profile_project(root)

        self.assertEqual(profile.build_system, "npm")
        self.assertIn("npm-bin:tool=dist/cli.js", profile.candidate_binaries)

    def test_metadata_only_package_does_not_override_cmake_c_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "package.json").write_text(
                json.dumps({"private": True, "devDependencies": {"cmake-fetch": "*"}})
            )
            (root / "CMakeLists.txt").write_text("project(tool LANGUAGES C)\n")
            (root / "main.c").write_text("int main(void) { return 0; }\n")

            profile = profile_project(root)

        self.assertEqual(profile.language, "c")
        self.assertEqual(profile.build_system, "cmake")

    def test_node_source_keeps_package_precedence_over_native_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "package.json").write_text(json.dumps({"private": True}))
            (root / "CMakeLists.txt").write_text("project(addon LANGUAGES C)\n")
            (root / "src").mkdir()
            (root / "src" / "index.js").write_text("module.exports = {};\n")

            profile = profile_project(root)

        self.assertEqual(profile.language, "javascript")
        self.assertEqual(profile.build_system, "npm")

    def test_npm_candidates_do_not_invent_missing_dist_entrypoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "package.json").write_text(json.dumps({"private": True}))

            profile = profile_project(root)

        self.assertEqual(profile.language, "javascript")
        self.assertEqual(profile.candidate_binaries, [])

    def test_python_build_script_creates_runtime_wrapper(self) -> None:
        profile = ProjectProfile(
            language="python",
            build_system="python",
            candidate_binaries=["py:module_func:pkg.cli:main"],
        )

        script = build_script_for(
            profile,
            binary=None,
            repo_name="tool",
            runtime_manifest={
                "runtime": "python",
                "version": "3.11",
                "toolchain_root": "pivot_production/toolchains",
            },
        )

        self.assertIn("/out/runtime/site-packages", script)
        self.assertIn("PROGRAMGEN_REQUIRED_PYTHON=3.11", script)
        self.assertIn(
            "PROGRAMGEN_TOOLCHAIN_ROOT=pivot_production/toolchains",
            script,
        )
        self.assertIn('command -v "python$PROGRAMGEN_REQUIRED_PYTHON"', script)
        self.assertIn("programgen_python_from_toolchain", script)
        self.assertIn('PYTHON_BIN="$(programgen_find_python)"', script)
        self.assertIn("importlib.import_module", script)
        self.assertIn("ENTRY_TARGET=pkg.cli:main", script)
        self.assertIn("programgen_enter_build_step dependency", script)
        self.assertIn("Python package installation failed", script)
        self.assertIn("programgen_enter_build_step artifact", script)
        self.assertNotIn("falling back to requirements.txt", script)
        self.assertNotIn("continuing with source-only smoke", script)
        self.assertEqual(
            subprocess.run(
                ["bash", "-n"],
                input=script,
                text=True,
                capture_output=True,
                check=False,
            ).returncode,
            0,
        )

    def test_python_runtime_wrapper_discovers_shared_toolchain(self) -> None:
        profile = ProjectProfile(
            language="python",
            build_system="python",
            candidate_binaries=["py:module_func:pkg.cli:main"],
        )
        script = build_script_for(
            profile,
            binary=None,
            repo_name="tool",
            runtime_manifest={
                "runtime": "python",
                "version": f"{sys.version_info.major}.{sys.version_info.minor}",
                "toolchain_root": "pivot_production/toolchains",
            },
        )
        wrapper = script.split(
            "cat > /out/executable <<'PYWRAP'\n",
            1,
        )[1].split("\nPYWRAP\n", 1)[0]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            executable = (
                root
                / "pivot_production"
                / "run"
                / "work"
                / "case"
                / "out"
                / "executable"
            )
            module = executable.parent / "runtime" / "src" / "pkg" / "cli.py"
            module.parent.mkdir(parents=True)
            module.write_text("def main():\n    print('pinned-ok')\n")
            executable.write_text(wrapper)
            executable.chmod(0o755)
            toolchain = (
                root
                / "pivot_production"
                / "toolchains"
                / "python"
                / f"cpython-{sys.version_info.major}.{sys.version_info.minor}.0-linux-x86_64-gnu"
                / "bin"
                / f"python{sys.version_info.major}.{sys.version_info.minor}"
            )
            toolchain.parent.mkdir(parents=True)
            toolchain.symlink_to(sys.executable)

            completed = subprocess.run(
                [str(executable)],
                text=True,
                capture_output=True,
                check=False,
                env={
                    **os.environ,
                    "PATH": "/usr/bin:/bin",
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
            )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), "pinned-ok")


if __name__ == "__main__":
    unittest.main()
