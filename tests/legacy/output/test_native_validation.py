from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import programgen.artifacts as output_quality
from programgen.artifacts.formats import write_programbench_native_task
from programgen.artifacts.reference_oracle import programgen_reference_oracle
from programgen.execution.probes import smoke_probe
from programgen.models import (
    AgentConfig,
    CreateConfig,
    ProjectProfile,
    ReferenceBuild,
    RepoRef,
)
from programgen.models import TestConfig as ProgramGenTestConfig
from programgen.modes.reverse.behavior_tests import (
    BranchSpec,
    TestCaseSpec,
    _isolated_validation_env,
    _run_isolated_validation,
    _write_deterministic_tar_gz,
    validate_branch,
    write_branch_archive,
)
from programgen.modes.reverse.output import (
    _ensure_publishable_tests,
    _public_config,
)
from programgen.modes.reverse.reference import (
    _gold_probe_summary,
    _reference_executable_unusable_reason,
    observe_basic_commands,
)
from programgen.modes.reverse.test_artifacts import (
    _active_coverage_categories,
    write_quality_report,
)


class NativeValidationTests(unittest.TestCase):
    def test_public_config_redacts_literal_agent_api_key(self) -> None:
        config = CreateConfig(
            repo="owner/repo",
            agent=AgentConfig(api_key="token-from-config"),
        )

        public = _public_config(config)

        self.assertNotIn("api_key", public["agent"])
        self.assertNotIn("token-from-config", json.dumps(public, default=str))

    def test_validation_uses_isolated_home_session_and_cleans_children(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            marker = workspace / "orphan-ran"
            child_code = (
                "import pathlib,time; time.sleep(0.5); "
                f"pathlib.Path({str(marker)!r}).write_text('leaked')"
            )
            command = [
                sys.executable,
                "-c",
                "import json,os,subprocess,sys; "
                "tty=True; "
                "\ntry:\n open('/dev/tty').close()\nexcept OSError:\n tty=False\n"
                f"subprocess.Popen([sys.executable, '-c', {child_code!r}], "
                "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, "
                "stderr=subprocess.DEVNULL); "
                "print(json.dumps({'home': os.environ['HOME'], "
                "'pid_namespace': os.readlink('/proc/self/ns/pid'), "
                "'has_tty': tty, 'has_ssh_agent': 'SSH_AUTH_SOCK' in os.environ}))",
            ]
            env = _isolated_validation_env(
                workspace,
                {"SSH_AUTH_SOCK": "/tmp/programgen-must-not-inherit"},
            )

            proc = _run_isolated_validation(
                command,
                cwd=workspace,
                env=env,
                timeout=5,
            )
            result = json.loads(proc.stdout)
            time.sleep(0.7)
            self.assertFalse(marker.exists())

        self.assertEqual(proc.returncode, 0)
        self.assertTrue(result["home"].endswith("/.programgen-home"))
        self.assertNotEqual(result["pid_namespace"], os.readlink('/proc/self/ns/pid'))
        self.assertFalse(result["has_tty"])
        self.assertFalse(result["has_ssh_agent"])

    def test_validation_timeout_cleans_process_group(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            marker = workspace / "timed-out-child-ran"
            child_code = (
                "import pathlib,time; time.sleep(0.5); "
                f"pathlib.Path({str(marker)!r}).write_text('leaked')"
            )
            command = [
                sys.executable,
                "-c",
                "import subprocess,sys,time; "
                f"subprocess.Popen([sys.executable, '-c', {child_code!r}], "
                "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, "
                "stderr=subprocess.DEVNULL); time.sleep(30)",
            ]

            with self.assertRaises(subprocess.TimeoutExpired):
                _run_isolated_validation(
                    command,
                    cwd=workspace,
                    env=_isolated_validation_env(workspace),
                    timeout=0.1,
                )
            time.sleep(0.7)
            self.assertFalse(marker.exists())

    def test_git_discovery_cannot_escape_validation_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            controller = Path(tmp) / "controller"
            controller.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=controller, check=True)
            subprocess.run(
                ["git", "config", "--local", "programgen.sentinel", "original"],
                cwd=controller,
                check=True,
            )
            workspace = controller / "programgen_state" / "task"
            workspace.mkdir(parents=True)
            controller_config = controller / ".git" / "config"
            before = controller_config.read_bytes()
            child_code = (
                "import subprocess,sys; "
                "sys.exit(subprocess.run(['git','config','--local',"
                "'programgen.leak','true']).returncode)"
            )

            escaped = _run_isolated_validation(
                [sys.executable, "-c", child_code],
                cwd=workspace,
                env=_isolated_validation_env(workspace),
                timeout=5,
            )

            self.assertNotEqual(escaped.returncode, 0)
            self.assertEqual(controller_config.read_bytes(), before)

            inner_env = _isolated_validation_env(workspace)
            subprocess.run(
                ["git", "init", "-q"],
                cwd=workspace,
                env=inner_env,
                check=True,
            )
            nested = workspace / "nested"
            nested.mkdir()
            local_write = _run_isolated_validation(
                ["git", "config", "--local", "programgen.inner", "ok"],
                cwd=nested,
                env=inner_env,
                timeout=5,
            )

            self.assertEqual(local_write.returncode, 0)
            self.assertEqual(
                subprocess.run(
                    ["git", "config", "--local", "--get", "programgen.inner"],
                    cwd=workspace,
                    text=True,
                    capture_output=True,
                    check=True,
                ).stdout.strip(),
                "ok",
            )
            self.assertEqual(controller_config.read_bytes(), before)

    def test_native_probe_paths_cannot_modify_parent_git_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            controller = Path(tmp) / "controller"
            controller.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=controller, check=True)
            subprocess.run(
                ["git", "config", "--local", "programgen.sentinel", "original"],
                cwd=controller,
                check=True,
            )
            out = controller / "programgen_state" / "reference-build" / "out"
            out.mkdir(parents=True)
            executable = out / "executable"
            executable.write_text(
                "#!/bin/sh\n"
                "git config --local programgen.probe leaked >/dev/null 2>&1 || true\n"
                "printf 'usage\\n'\n"
            )
            executable.chmod(0o755)
            controller_config = controller / ".git" / "config"
            before = controller_config.read_bytes()

            smoke = smoke_probe(executable, timeout=2)
            observations = observe_basic_commands(executable, timeout=2)
            summary = _gold_probe_summary(executable, timeout_seconds=2)
            unusable = _reference_executable_unusable_reason(
                executable,
                timeout_seconds=2,
            )

            self.assertTrue(smoke["accepted"])
            self.assertTrue(observations)
            self.assertIn("usage", summary)
            self.assertIsNone(unusable)
            self.assertEqual(controller_config.read_bytes(), before)

    def test_interpreted_oracle_rejected_before_parent_git_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            controller = root / "controller"
            controller.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=controller, check=True)
            subprocess.run(
                ["git", "config", "--local", "programgen.sentinel", "original"],
                cwd=controller,
                check=True,
            )
            workspace = controller / "workspace"
            workspace.mkdir()
            executable = root / "reference"
            executable.write_text(
                "#!/bin/sh\n"
                "git config --local programgen.oracle leaked >/dev/null 2>&1 || true\n"
                "printf 'ok\\n'\n"
            )
            executable.chmod(0o755)
            controller_config = controller / ".git" / "config"
            before = controller_config.read_bytes()

            from programgen.artifacts.oracle_runtime import inspect_native_reference
            with self.assertRaisesRegex(ValueError, "interpreted entrypoints"):
                inspect_native_reference(executable)
            self.assertEqual(controller_config.read_bytes(), before)

    def test_output_quality_module_has_no_quality_gate(self) -> None:
        self.assertFalse(hasattr(output_quality, "write_quality_report"))
        self.assertFalse(hasattr(output_quality, "lint_pytest_file"))

    def _gold_executable(self, root: Path) -> Path:
        gold = root / "gold"
        gold.write_text("#!/bin/sh\nprintf 'real\\n'\n")
        gold.chmod(0o755)
        return gold

    def _write_smoke_archive(self, root: Path) -> tuple[Path, Path, str]:
        branches = root / "branches"
        tests_json = root / "tests.json"
        branch_name = "smoke00000000"
        write_branch_archive(
            branches_dir=branches,
            tests_json_path=tests_json,
            branch=BranchSpec(
                name=branch_name,
                cases=[
                    TestCaseSpec(
                        name="real-output",
                        args=[],
                        returncode=0,
                        stdout="real\n",
                        stderr="",
                    )
                ],
            ),
        )
        return branches, tests_json, branch_name

    def test_validate_branch_accepts_stable_gold_and_rejects_dummy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gold = self._gold_executable(root)
            branches, tests_json, branch_name = self._write_smoke_archive(root)

            report = validate_branch(
                branch_tar=branches / f"{branch_name}.tar.gz",
                tests_json_path=tests_json,
                gold_executable=gold,
            )

        self.assertTrue(report["gold_passed"])
        self.assertTrue(report["gold_rerun"]["passed"])
        self.assertTrue(report["dummy_failed"])
        self.assertEqual(report["active_tests"], 1)

    def test_validate_branch_normalizes_branch_list_tests_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gold = self._gold_executable(root)
            branches, tests_json, branch_name = self._write_smoke_archive(root)
            expected_id = "eval.tests.test_smoke_cli.test_observed_command[real-output]"
            tests_json.write_text(
                json.dumps(
                    {"branches": [{"branch": branch_name, "tests": [expected_id]}]},
                    indent=2,
                )
            )

            report = validate_branch(
                branch_tar=branches / f"{branch_name}.tar.gz",
                tests_json_path=tests_json,
                gold_executable=gold,
            )
            normalized = json.loads(tests_json.read_text())

        self.assertTrue(report["gold_passed"])
        self.assertIn(branch_name, normalized["branches"])
        self.assertEqual(normalized["branches"][branch_name]["tests"], [expected_id])

    def test_validate_branch_prunes_dummy_passing_tests_but_keeps_meaningful_tests(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gold = self._gold_executable(root)
            branch_name = "mixed"
            branches = root / "branches"
            work = root / "work" / "eval"
            tests_dir = work / "tests"
            tests_dir.mkdir(parents=True)
            (work / "run.sh").write_text(
                '#!/bin/sh\nset -e\ncd "$(dirname "$0")/.."\npython3 -m pytest eval/tests -q --junitxml=eval/results.xml\n'
            )
            (work / "run.sh").chmod(0o755)
            (tests_dir / "test_cli.py").write_text(
                "import subprocess\n\n"
                "def test_meaningful():\n"
                "    got = subprocess.run(['./executable'], text=True, capture_output=True, check=False)\n"
                "    assert got.stdout == 'real\\n'\n\n"
                "def test_exit_zero_only():\n"
                "    got = subprocess.run(['./executable'], text=True, capture_output=True, check=False)\n"
                "    assert got.returncode == 0\n"
            )
            branches.mkdir()
            _write_deterministic_tar_gz(
                work, branches / f"{branch_name}.tar.gz", arcname="eval"
            )
            tests_json = root / "tests.json"
            tests_json.write_text(
                json.dumps(
                    {
                        "branches": {
                            branch_name: {
                                "ignored": False,
                                "ignore_reason": "",
                                "tests": [
                                    "eval.tests.test_cli.test_meaningful",
                                    "eval.tests.test_cli.test_exit_zero_only",
                                ],
                                "ignored_tests": [],
                            }
                        }
                    },
                    indent=2,
                )
            )

            report = validate_branch(
                branch_tar=branches / f"{branch_name}.tar.gz",
                tests_json_path=tests_json,
                gold_executable=gold,
            )
            updated = json.loads(tests_json.read_text())["branches"][branch_name]

        self.assertTrue(report["gold_passed"])
        self.assertTrue(report["dummy_failed"])
        self.assertEqual(report["active_tests"], 1)
        self.assertEqual(updated["tests"], ["eval.tests.test_cli.test_meaningful"])
        ignored_reasons = [
            reason["id"]
            for item in updated["ignored_tests"]
            for reason in item["reasons"]
        ]
        self.assertIn("dummy_pass", ignored_reasons)

    def test_quality_report_accepts_dummy_pruned_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = write_quality_report(
                path=Path(tmp) / "quality.json",
                build_success=True,
                test_count=8,
                assertion_lint={"pass_rate": 1.0},
                docs_manifest={"included": ["README.md"], "leak_scan_pass": True},
                dummy_validation={
                    "gold_passed": True,
                    "dummy_failed": False,
                    "branch_publishable": True,
                    "branches": {
                        "mixed": {
                            "active_tests": 7,
                            "expected_tests": 8,
                            "dummy_failed": False,
                            "ignored_tests": [
                                {"name": "weak", "reasons": [{"id": "dummy_pass"}]}
                            ],
                        }
                    },
                },
                min_tests=5,
                min_coverage_categories=4,
                generated_tests={
                    "strategy": "agent",
                    "test_generation_source": "claude-code-sdk",
                    "sdk_health_check": {"passed": True},
                    "training_eligible": True,
                    "coverage_categories": ["help", "errors", "config", "format"],
                },
            )

        self.assertTrue(report["dummy_tests_fail"])
        self.assertTrue(report["recommended_for_training"])

    def test_quality_report_uses_configured_min_coverage_categories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = write_quality_report(
                path=Path(tmp) / "quality.json",
                build_success=True,
                test_count=8,
                assertion_lint={"pass_rate": 1.0},
                docs_manifest={"included": ["README.md"], "leak_scan_pass": True},
                dummy_validation={
                    "gold_passed": True,
                    "dummy_failed": True,
                    "branch_publishable": True,
                },
                min_tests=5,
                min_coverage_categories=5,
                generated_tests={
                    "strategy": "agent",
                    "test_generation_source": "claude-code-sdk",
                    "sdk_health_check": {"passed": True},
                    "training_eligible": True,
                    "coverage_categories": ["help", "errors", "config", "format"],
                },
            )

        self.assertEqual(report["min_coverage_categories"], 5)
        self.assertFalse(report["recommended_for_training"])

    def test_active_coverage_categories_only_counts_validated_active_tests(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tests_json = Path(tmp) / "tests.json"
            tests_json.write_text(
                json.dumps(
                    {
                        "branches": {
                            "help_branch": {
                                "tests": ["eval.tests.test_cli.test_help"],
                                "coverage_category": "help",
                            },
                            "config_branch": {
                                "tests": ["eval.tests.test_cli.test_config"],
                                "coverage_category": "config",
                            },
                        }
                    }
                )
            )
            validation = {
                "branches": {
                    "help_branch": {"active_tests": 1},
                    "config_branch": {"active_tests": 0},
                }
            }

            active = _active_coverage_categories(
                tests_json, validation, ["help", "config"]
            )

        self.assertEqual(active, ["help"])

    def test_publishability_rejects_low_quality_required_agent_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            branches, tests_json, branch_name = self._write_smoke_archive(root)
            config = CreateConfig(
                repo="owner/repo",
                tests=ProgramGenTestConfig(min_tests=1, require_agent_tests=True),
            )
            manifest = {
                "test_count": 1,
                "training_eligible": False,
                "rejection_reason": "agent-dummy-validation-failed",
            }

            with self.assertRaisesRegex(ValueError, "agent-dummy-validation-failed"):
                _ensure_publishable_tests(
                    config=config,
                    branches_dir=branches,
                    tests_json_path=tests_json,
                    test_manifest=manifest,
                )

            manifest["training_eligible"] = True
            _ensure_publishable_tests(
                config=config,
                branches_dir=branches,
                tests_json_path=tests_json,
                test_manifest=manifest,
            )

    def test_programbench_native_writer_requires_force_for_existing_output(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            branches, tests_json, _branch_name = self._write_smoke_archive(root)
            executable = self._gold_executable(root)
            build = ReferenceBuild(
                executable=executable,
                sha256="0" * 64,
                build_script="# provided\n",
                binary_name="tool",
                source="provided",
            )
            kwargs = {
                "native_output": root / "native",
                "ref": RepoRef(
                    "owner", "tool", "https://github.com/owner/tool.git", None, "a" * 40
                ),
                "profile": ProjectProfile(language="python", build_system="python"),
                "build": build,
                "docs": [],
                "assets_dir": root / "assets",
                "branches_dir": branches,
                "tests_json_path": tests_json,
                "test_manifest": {"test_count": 1, "coverage_categories": ["help"]},
                "docs_manifest": {"included": []},
                "quality": {"recommended_for_training": True},
            }
            (root / "assets").mkdir()

            task_dir = write_programbench_native_task(**kwargs)
            self.assertTrue((task_dir / "task.yaml").is_file())
            with self.assertRaises(FileExistsError):
                write_programbench_native_task(**kwargs)
            task_dir = write_programbench_native_task(**kwargs, force=True)
            self.assertTrue((task_dir / "tests.json").is_file())


if __name__ == "__main__":
    unittest.main()
