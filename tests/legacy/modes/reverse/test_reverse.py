from __future__ import annotations

import hashlib
import json
import tempfile

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib
import tarfile
import types
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from programgen.agent import RetryableAgentInterruption
from programgen.agent.client import (
    build_gold_prompt,
    check_claude_sdk_health,
    generate_tests_prompt,
    resolve_sdk_model,
    run_claude_code_session,
)
from programgen.artifacts.formats import (
    sync_programbench_task,
    validate_harbor_task,
    write_harbor_task,
    write_programbench_native_task,
)
from fixtures.legacy_config import load_stage_config as load_create_config
from programgen.execution.state import StageState
from programgen.inventory.repository import (
    assess_triviality,
    expand_short_sha_from_ls_remote,
    parse_github_repo,
    profile_project,
    resolve_short_sha_via_github_api,
)
from programgen.models import (
    AgentConfig,
    ObservedCommand,
    ProjectProfile,
    ReferenceBuild,
    RepoRef,
)
from programgen.modes.reverse.behavior_tests import (
    analyze_test_archive,
    extract_official_fixtures,
    import_programbench_tests,
    validate_branch,
    write_image_cli_behavior_branch,
    write_smoke_branch,
)
from programgen.modes.reverse.output import (
    _adopt_agent_docs,
    clean_usage_docs,
    copy_assets,
    run_harbor_stage,
)
from programgen.modes.reverse.reference import (
    ManifestValidationError,
    build_reference,
    build_reference_from_manifest,
    build_script_for,
    build_script_from_manifest,
    infer_manifest_toolchains,
    run_build_stage,
    sanitize_manifest_command,
    validate_build_manifest,
)
from programgen.modes.reverse.test_artifacts import (
    _adopt_agent_tests,
    lint_pytest_file,
    write_quality_report,
)
from programgen.modes.reverse.tests import run_test_stage
from programgen.pipeline import create_task


class ReverseModeTests(unittest.TestCase):
    def test_stage_state_write_json_serializes_sets_deterministically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = StageState(Path(tmp) / "state")

            output = state.write_json(
                "coverage/traces.json",
                {"covered_lines": {7, 3, 5}, "frozen_lines": frozenset({11, 2})},
            )

            self.assertEqual(
                json.loads(output.read_text()),
                {"covered_lines": [3, 5, 7], "frozen_lines": [2, 11]},
            )

    def test_default_agent_model_is_claude_sonnet_4_6(self) -> None:
        loaded = load_create_config(repo="owner/repo")
        self.assertEqual(loaded.agent.model, "claude-sonnet-4-6")
        self.assertEqual(loaded.native_output, Path("tasks-programbench-native"))

    def test_claude_model_is_not_remapped(self) -> None:
        self.assertEqual(
            resolve_sdk_model("claude-sonnet-4-6"), ("claude-sonnet-4-6", False)
        )

    def test_parse_github_repo(self) -> None:
        self.assertEqual(
            parse_github_repo("facebookresearch/ProgramBench"),
            (
                "facebookresearch",
                "ProgramBench",
                "https://github.com/facebookresearch/ProgramBench.git",
            ),
        )

    def test_expand_short_sha_from_ls_remote(self) -> None:
        output = (
            "a529b2e31c5e0714131e33869c54ecaa4b18d910\trefs/heads/main\n"
            "b111111111111111111111111111111111111111\trefs/tags/v1\n"
        )
        self.assertEqual(
            expand_short_sha_from_ls_remote("a529b2e", output),
            "a529b2e31c5e0714131e33869c54ecaa4b18d910",
        )

    def test_resolve_short_sha_via_github_api(self) -> None:
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(
                    {"sha": "a529b2e31c5e0714131e33869c54ecaa4b18d910"}
                ).encode()

        with patch("urllib.request.urlopen", return_value=Response()):
            self.assertEqual(
                resolve_short_sha_via_github_api("owner", "repo", "a529b2e"),
                "a529b2e31c5e0714131e33869c54ecaa4b18d910",
            )

    def test_profile_go_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "go.mod").write_text("module example.com/tool\n")
            (root / "README.md").write_text("# tool\n")
            (root / "cmd" / "tool").mkdir(parents=True)
            (root / "cmd" / "tool" / "main.go").write_text("package main\n")
            profile = profile_project(root)
        self.assertEqual(profile.language, "go")
        self.assertEqual(profile.build_system, "go")
        self.assertIn("./cmd/tool", profile.candidate_binaries)
        self.assertFalse(assess_triviality(profile).is_trivial)

    def test_go_build_script_contains_go_template(self) -> None:
        profile = ProjectProfile(language="go", build_system="go")
        script = build_script_for(profile, None, "tool")
        self.assertIn('{{if eq .Name "main"}}{{.ImportPath}}{{end}}', script)
        self.assertNotIn("ensure_programgen_go", script)
        self.assertNotIn("go.dev/dl", script)
        self.assertIn('test "$programgen_go_bin" = "$programgen_go_root_bin"', script)
        self.assertIn("programgen_enter_build_step dependency", script)
        self.assertIn("go mod download all", script)
        self.assertNotIn("go mod download || true", script)
        self.assertIn("programgen_enter_build_step compile", script)

    def test_manifest_commands_rewrite_repo_absolute_paths(self) -> None:
        command = (
            "cd /tmp/programgen/repo && cargo build --release && "
            "cp /tmp/programgen/repo/target/release/tool /out/executable"
        )
        self.assertEqual(
            sanitize_manifest_command(command, Path("/tmp/programgen/repo")),
            "cd /src && cargo build --release && cp /src/target/release/tool /out/executable",
        )

    def test_manifest_toolchain_inference_adds_rust_for_cargo(self) -> None:
        self.assertIn("rust", infer_manifest_toolchains(["cargo build --release"]))

    def test_manifest_build_script_does_not_self_copy_out_executable(self) -> None:
        script = build_script_from_manifest(
            {"expected_output_path": "/out/executable"},
            ["cp target/release/tool /out/executable"],
            "tool",
        )
        self.assertNotIn("cp /out/executable /out/executable", script)
        self.assertIn("programgen_enter_build_step build-contract-unresolved", script)
        self.assertIn("programgen_enter_build_step artifact", script)

    def test_manifest_validation_rejects_agent_prose_as_system_package(self) -> None:
        with self.assertRaises(ManifestValidationError) as caught:
            validate_build_manifest(
                {
                    "build_commands": ["go build -o /out/executable ./..."],
                    "system_packages": [
                        "golang-go (>=1.26) or self-provisioned Go toolchain"
                    ],
                    "binary_name": "tool",
                    "expected_output_path": "/out/executable",
                }
            )
        self.assertEqual(caught.exception.code, "invalid-build-manifest")
        self.assertIn("system_packages[0]", str(caught.exception))

    def test_manifest_validation_rejects_unsafe_paths_and_binary(self) -> None:
        with self.assertRaises(ManifestValidationError):
            validate_build_manifest(
                {
                    "build_commands": ["true"],
                    "binary_name": "../escape",
                    "expected_output_path": "/tmp/executable",
                    "runtime_dependencies": ["../secret"],
                }
            )

    def test_manifest_validation_accepts_concrete_contract(self) -> None:
        manifest = validate_build_manifest(
            {
                "build_commands": ["make"],
                "system_packages": ["build-essential", "golang-go"],
                "binary_name": "tool-1",
                "expected_output_path": "/out/bin/tool",
                "runtime_dependencies": ["runtime/lib.so"],
            }
        )
        self.assertEqual(manifest["binary_name"], "tool-1")
        self.assertEqual(manifest["expected_output_path"], "/out/bin/tool")

    def test_gold_prompt_explains_manifest_path_and_package_contract(self) -> None:
        prompt = build_gold_prompt(
            RepoRef(
                "owner", "repo", "https://github.com/owner/repo.git", None, "abcdef0"
            ),
            Path("/tmp/task/repo"),
            Path("/tmp/task/build/build_manifest.json"),
        )
        self.assertIn("already copied to and selected", prompt)
        self.assertIn("bare Ubuntu/Debian package name", prompt)
        self.assertIn("never use ``/repo``", prompt)

    def test_generated_build_scripts_label_failure_stages(self) -> None:
        npm = build_script_for(
            ProjectProfile(language="javascript", build_system="npm"),
            "node:index.js",
            "tool",
        )
        rust = build_script_for(
            ProjectProfile(language="rust", build_system="cargo"), "tool", "tool"
        )
        cmake = build_script_for(
            ProjectProfile(language="c", build_system="cmake"), "tool", "tool"
        )
        make = build_script_for(
            ProjectProfile(language="c", build_system="make"), "tool", "tool"
        )

        for script in (npm, rust, cmake, make):
            self.assertIn("__PROGRAMGEN_BUILD_STEP__", script)
            self.assertIn("__PROGRAMGEN_BUILD_STEP_FAILED__", script)
        self.assertIn("programgen_enter_build_step dependency", npm)
        self.assertIn("programgen_enter_build_step compile", npm)
        self.assertIn("programgen_enter_build_step artifact", npm)
        self.assertNotIn("npm install --ignore-scripts=false || true", npm)
        self.assertNotIn("npm run build --if-present || true", npm)
        self.assertIn("programgen_enter_build_step dependency", rust)
        self.assertIn("programgen_enter_build_step compile", rust)
        self.assertIn("programgen_enter_build_step artifact", rust)
        self.assertLess(cmake.index("step configure"), cmake.index("cmake -S"))
        self.assertLess(cmake.index("step compile"), cmake.index("cmake --build"))
        self.assertIn("programgen_enter_build_step build-contract-unresolved", make)

    def test_docker_builds_replace_stale_output_before_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            (repo / "Makefile").write_text("all:\n\t@true\n", encoding="utf-8")
            ref = RepoRef(
                "owner",
                "repo",
                "https://github.com/owner/repo.git",
                None,
                "a" * 40,
            )
            profile = ProjectProfile(language="c", build_system="make")
            entries = (
                (
                    "heuristic",
                    "reference-build",
                    lambda work_dir: build_reference(
                        repo_path=repo,
                        ref=ref,
                        profile=profile,
                        binary="tool",
                        work_dir=work_dir,
                    ),
                ),
                (
                    "manifest",
                    "reference-build-manifest",
                    lambda work_dir: build_reference_from_manifest(
                        repo_path=repo,
                        ref=ref,
                        manifest={
                            "build_commands": ["cp tool /out/executable"],
                            "binary_name": "tool",
                        },
                        binary="tool",
                        work_dir=work_dir,
                    ),
                ),
            )

            for label, build_subdir, invoke in entries:
                with self.subTest(entrypoint=label):
                    work_dir = root / label
                    out_dir = work_dir / build_subdir / "out"
                    (out_dir / "runtime").mkdir(parents=True)
                    (out_dir / "executable").write_text("stale", encoding="utf-8")
                    (out_dir / "runtime" / "stale.so").write_text(
                        "stale",
                        encoding="utf-8",
                    )
                    (out_dir / "smoke.json").write_text(
                        '{"accepted": true}',
                        encoding="utf-8",
                    )
                    copied_into_empty: list[bool] = []

                    def fake_run(args, **kwargs):
                        if args[:2] == ["docker", "create"]:
                            return types.SimpleNamespace(stdout="container-id\n")
                        if args[:2] == ["docker", "cp"]:
                            copied_into_empty.append(
                                out_dir.is_dir() and not any(out_dir.iterdir())
                            )
                            (out_dir / "executable").write_text(
                                "fresh",
                                encoding="utf-8",
                            )
                        return types.SimpleNamespace(stdout="")

                    with patch(
                        "programgen.modes.reverse.reference.run",
                        side_effect=fake_run,
                    ):
                        result = invoke(work_dir)

                    self.assertEqual(copied_into_empty, [True])
                    self.assertEqual(
                        result.executable.read_text(encoding="utf-8"),
                        "fresh",
                    )
                    self.assertFalse((out_dir / "runtime").exists())
                    self.assertFalse((out_dir / "smoke.json").exists())

    def test_config_file_controls_hidden_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "programgen.toml"
            config.write_text(
                """
[create]
ref = "abcdef0"
binary = "tool"
executable = "gold/tool"
output = "custom-tasks"

[agent]
model = "claude-test"
timeout_seconds = 42

[tests]
max_iters = 2
min_tests = 3
validate_dummy = false
"""
            )
            loaded = load_create_config(
                repo="owner/repo", config_path=config, dry_run=True
            )
        self.assertEqual(loaded.ref, "abcdef0")
        self.assertEqual(loaded.binary, "tool")
        self.assertEqual(loaded.executable, Path("gold/tool"))
        self.assertEqual(loaded.output, Path("custom-tasks"))
        self.assertFalse(loaded.agent.run_agent)
        self.assertEqual(loaded.agent.model, "claude-test")
        self.assertEqual(loaded.agent.timeout_seconds, 42)
        self.assertEqual(loaded.tests.max_iters, 2)
        self.assertEqual(loaded.tests.min_tests, 3)
        self.assertFalse(loaded.tests.validate_dummy)

    def test_config_can_supply_repo_and_create_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "programgen.toml"
            config.write_text(
                """
[create]
repo = "owner/from-config"
ref = "abc1234"
output = "tasks-harbor"
mode = "forward"
force = true
resume = true
verbose = true
dry_run = true
"""
            )
            loaded = load_create_config(repo=None, config_path=config)

        self.assertEqual(loaded.repo, "owner/from-config")
        self.assertEqual(loaded.ref, "abc1234")
        self.assertEqual(loaded.output, Path("tasks-harbor"))
        self.assertEqual(loaded.mode, "forward")
        self.assertTrue(loaded.force)
        self.assertTrue(loaded.resume)
        self.assertTrue(loaded.verbose)
        self.assertTrue(loaded.dry_run)
        self.assertFalse(loaded.agent.run_agent)

    def test_missing_repo_without_config_errors(self) -> None:
        with self.assertRaisesRegex(ValueError, r"--repo or \[create\].repo"):
            load_create_config(repo=None, dry_run=True)

    def test_config_controls_programbench_native_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "programgen.toml"
            config.write_text(
                """
[create]
output_format = "both"
native_output = "pb-native"
sync_programbench = true
programbench_dir = "ProgramBench"
"""
            )
            loaded = load_create_config(repo="owner/repo", config_path=config)

        self.assertEqual(loaded.output_format, "both")
        self.assertEqual(loaded.native_output, Path("pb-native"))
        self.assertTrue(loaded.sync_programbench)
        self.assertEqual(loaded.programbench_dir, Path("ProgramBench"))

    def test_mode_defaults_to_reverse(self) -> None:
        loaded = load_create_config(repo="owner/repo", dry_run=True)
        self.assertEqual(loaded.mode, "reverse")

    def test_config_controls_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "programgen.toml"
            config.write_text('[create]\nmode = "forward"\n')
            loaded = load_create_config(
                repo="owner/repo", config_path=config, dry_run=True
            )
        self.assertEqual(loaded.mode, "forward")

    def test_cli_mode_overrides_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "programgen.toml"
            config.write_text('[create]\nmode = "forward"\n')
            loaded = load_create_config(
                repo="owner/repo", config_path=config, mode="reverse", dry_run=True
            )
        self.assertEqual(loaded.mode, "reverse")

    def test_config_rejects_modes_outside_the_two_public_modes(self) -> None:
        with self.assertRaises(ValueError):
            load_create_config(repo="owner/repo", mode="custom-mode", dry_run=True)

    def test_normalize_mode_rejects_unsafe_name(self) -> None:
        with self.assertRaises(ValueError):
            load_create_config(
                repo="owner/repo",
                mode="../unsafe",
                dry_run=True,
            )

    def test_programbench_native_writer_outputs_official_shape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "executable"
            exe.write_text("#!/bin/sh\necho gold\n")
            exe.chmod(0o755)
            docs = root / "README.md"
            docs.write_text("# Usage\n")
            assets = root / "assets"
            assets.mkdir()
            (assets / "sample.txt").write_text("fixture\n")
            branches = root / "branches"
            tests_json = root / "tests.json"
            write_smoke_branch(
                branches_dir=branches,
                tests_json_path=tests_json,
                observations=[ObservedCommand("help", ["--help"], 0, "usage\n", "")],
                branch_name="abc123def456",
            )
            ref = RepoRef(
                "owner",
                "repo",
                "https://github.com/owner/repo.git",
                "abcdef0",
                "abcdef0123456789",
            )

            native_dir = write_programbench_native_task(
                native_output=root / "native",
                ref=ref,
                profile=ProjectProfile(
                    language="rust", build_system="cargo", difficulty="medium"
                ),
                build=ReferenceBuild(exe, "0" * 64, "echo build", "tool"),
                docs=[docs],
                assets_dir=assets,
                branches_dir=branches,
                tests_json_path=tests_json,
                test_manifest={
                    "strategy": "agent",
                    "test_count": 1,
                    "branches": ["abc123def456"],
                },
                docs_manifest={
                    "included": [{"output": "README.md"}],
                    "leak_scan_pass": True,
                },
                quality={"recommended_for_training": True},
            )

            self.assertTrue((native_dir / "task.yaml").exists())
            self.assertTrue((native_dir / "tests.json").exists())
            self.assertTrue((native_dir / "Dockerfile.task").exists())
            self.assertTrue((native_dir / "Dockerfile.task_cleanroom").exists())
            self.assertTrue((native_dir / "build_images.sh").exists())
            self.assertTrue((native_dir / "task_manifest.json").exists())
            self.assertFalse((native_dir / "task-image").exists())
            self.assertTrue(
                (
                    root
                    / "native"
                    / "blobs"
                    / ref.instance_id
                    / "tests"
                    / "abc123def456.tar.gz"
                ).exists()
            )
            task_yaml = (native_dir / "task.yaml").read_text()
            self.assertIn("repository: owner/repo", task_yaml)
            self.assertIn("language: rs", task_yaml)
            self.assertIn("eval_clean_hashes:", task_yaml)
            cleanroom_dockerfile = (
                native_dir / "Dockerfile.task_cleanroom"
            ).read_text()
            self.assertIn("COPY cleanroom/workspace/ /workspace/", cleanroom_dockerfile)
            self.assertIn("chmod 111 /workspace/executable", cleanroom_dockerfile)
            self.assertNotIn(
                "COPY cleanroom/reference/ /reference/", cleanroom_dockerfile
            )
            self.assertTrue(
                (native_dir / "cleanroom" / "workspace" / "executable").exists()
            )
            self.assertTrue(
                (native_dir / "cleanroom" / "workspace" / "README.md").exists()
            )
            self.assertTrue(
                (
                    native_dir / "cleanroom" / "workspace" / "assets" / "sample.txt"
                ).exists()
            )

    def test_create_task_can_write_native_without_harbor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            branches = root / "branches"
            tests_json = root / "tests.json"
            write_smoke_branch(
                branches_dir=branches,
                tests_json_path=tests_json,
                observations=[ObservedCommand("help", ["--help"], 0, "usage\n", "")],
                branch_name="abc123def456",
            )
            ref = RepoRef(
                "owner",
                "repo",
                "https://github.com/owner/repo.git",
                None,
                "abcdef0123456789",
            )
            profile = ProjectProfile(
                language="rust", build_system="cargo", docs=[], difficulty="medium"
            )
            build = ReferenceBuild(root / "gold", "0" * 64, "echo build", "tool")
            __import__("shutil").copyfile("/bin/echo", build.executable)
            build.executable.chmod(0o755)
            config = load_create_config(
                repo="owner/repo",
                output_format="programbench-native",
                native_output=root / "native",
            )

            with (
                patch("programgen.pipeline.resolve_ref", return_value=ref),
                patch(
                    "programgen.modes.reverse.mode.run_resolve_stage",
                    return_value=(root, profile, assess_triviality(profile)),
                ),
                patch(
                    "programgen.modes.reverse.mode.run_build_stage",
                    return_value=build,
                ),
                patch(
                    "programgen.modes.reverse.mode.run_test_stage",
                    return_value=(
                        branches,
                        tests_json,
                        {
                            "strategy": "agent",
                            "test_count": 1,
                            "branches": ["abc123def456"],
                            "training_eligible": True,
                        },
                    ),
                ),
                patch(
                    "programgen.modes.reverse.mode.run_docs_stage",
                    return_value=(
                        [],
                        root / "assets",
                        {
                            "included": [],
                            "generated_from_help": True,
                            "leak_scan_pass": True,
                        },
                    ),
                ),
                patch("programgen.modes.reverse.mode.run_harbor_stage") as harbor,
            ):
                out = create_task(config)

            self.assertEqual(out, root / "native" / "tasks" / ref.instance_id)
            self.assertTrue((out / "task.yaml").exists())
            self.assertFalse((root / "native" / "verifiable_tasks.txt").exists())
            validate_dir = root / "native" / "validate" / ref.instance_id
            self.assertTrue((validate_dir / "validation_summary.json").exists())
            self.assertTrue((validate_dir / "quality_report.json").exists())
            harbor.assert_not_called()

    def test_programbench_native_writes_verifiable_task_when_quality_passes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            branches = root / "branches"
            tests_json = root / "tests.json"
            write_smoke_branch(
                branches_dir=branches,
                tests_json_path=tests_json,
                observations=[
                    ObservedCommand("help", ["--help"], 0, "usage\n", ""),
                    ObservedCommand("bad-flag", ["--bad-flag"], 2, "", "error\n"),
                    ObservedCommand("version", ["--version"], 0, "repo 1.0\n", ""),
                    ObservedCommand("format", ["format"], 0, "formatted\n", ""),
                ],
                branch_name="abc123def456",
            )
            ref = RepoRef(
                "owner",
                "repo",
                "https://github.com/owner/repo.git",
                None,
                "abcdef0123456789",
            )
            profile = ProjectProfile(
                language="rust", build_system="cargo", docs=[], difficulty="medium"
            )
            build = ReferenceBuild(root / "gold", "0" * 64, "echo build", "tool")
            __import__("shutil").copyfile("/bin/echo", build.executable)
            build.executable.chmod(0o755)
            test_manifest = {
                "strategy": "agent",
                "test_generation_source": "claude-code-sdk",
                "sdk_health_check": {"passed": True},
                "training_eligible": True,
                "test_count": 4,
                "generated_test_count": 4,
                "harvested_test_count": 4,
                "ignored_test_count": 0,
                "branches": ["abc123def456"],
                "coverage_categories": ["help", "errors", "io", "format"],
                "assertion_lint": {"pass_rate": 1.0, "total": 1, "passed": 1},
                "dummy_validation": {
                    "gold_passed": True,
                    "dummy_failed": True,
                    "branch_publishable": True,
                },
            }
            config = load_create_config(
                repo="owner/repo",
                output_format="programbench-native",
                native_output=root / "native",
            )

            with (
                patch("programgen.pipeline.resolve_ref", return_value=ref),
                patch(
                    "programgen.modes.reverse.mode.run_resolve_stage",
                    return_value=(root, profile, assess_triviality(profile)),
                ),
                patch(
                    "programgen.modes.reverse.mode.run_build_stage",
                    return_value=build,
                ),
                patch(
                    "programgen.modes.reverse.mode.run_test_stage",
                    return_value=(branches, tests_json, test_manifest),
                ),
                patch(
                    "programgen.modes.reverse.mode.run_docs_stage",
                    return_value=(
                        [],
                        root / "assets",
                        {"included": [{"output": "usage.md"}], "leak_scan_pass": True},
                    ),
                ),
                patch("programgen.modes.reverse.mode.run_harbor_stage") as harbor,
            ):
                out = create_task(config)

            self.assertEqual(out, root / "native" / "tasks" / ref.instance_id)
            self.assertEqual(
                (root / "native" / "verifiable_tasks.txt").read_text(),
                f"{ref.instance_id}\n",
            )
            validate_dir = root / "native" / "validate" / ref.instance_id
            self.assertTrue((validate_dir / "validation_summary.json").exists())
            self.assertTrue((validate_dir / "quality_report.json").exists())
            self.assertTrue((validate_dir / "dummy_validation.json").exists())
            self.assertTrue((validate_dir / "assertion_lint.json").exists())
            validation_summary = json.loads(
                (validate_dir / "validation_summary.json").read_text()
            )
            self.assertTrue(validation_summary["recommended_for_training"])
            self.assertTrue(validation_summary["gold_tests_pass"])
            self.assertTrue(validation_summary["dummy_tests_fail"])
            manifest = json.loads((out / "task_manifest.json").read_text())
            self.assertTrue(manifest["quality"]["recommended_for_training"])
            harbor.assert_not_called()

    def test_sync_programbench_copies_only_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            native = (
                root / "tasks-programbench-native" / "tasks" / "owner__repo.abcdef0"
            )
            native.mkdir(parents=True)
            (native / "task.yaml").write_text("repository: owner/repo\n")
            (native / "tests.json").write_text('{"branches": {}}\n')
            (
                root
                / "tasks-programbench-native"
                / "blobs"
                / "owner__repo.abcdef0"
                / "tests"
            ).mkdir(parents=True)
            programbench = root / "ProgramBench"

            target = sync_programbench_task(
                native_task_dir=native, programbench_dir=programbench
            )

            self.assertEqual(
                target,
                programbench / "src" / "programbench" / "data" / "tasks" / native.name,
            )
            self.assertEqual(
                (target / "task.yaml").read_text(), "repository: owner/repo\n"
            )
            self.assertEqual((target / "tests.json").read_text(), '{"branches": {}}\n')
            self.assertFalse(
                (
                    programbench
                    / "src"
                    / "reverse"
                    / "data"
                    / "tasks"
                    / native.name
                    / "tests"
                ).exists()
            )

    def test_config_file_can_still_record_diagnostic_programbench_settings(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "programgen.toml"
            config.write_text(
                """
[tests]
source = "programbench_replay"
programbench_tests_dir = "ProgramBench/src/programbench/data/tasks"
official_tests_base_url = "https://example.test/data"
"""
            )

            loaded = load_create_config(repo="owner/repo", config_path=config)

            self.assertEqual(loaded.tests.source, "programbench_replay")
            self.assertEqual(
                loaded.tests.programbench_tests_dir,
                Path("ProgramBench/src/programbench/data/tasks"),
            )
            self.assertEqual(
                loaded.tests.official_tests_base_url, "https://example.test/data"
            )

    def test_test_stage_requires_agent_and_does_not_import_official_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gold = root / "gold"
            gold.write_text(
                '#!/bin/sh\nif [ "$1" = "--help" ]; then echo usage; exit 0; fi\nexit 2\n'
            )
            gold.chmod(0o755)
            config_path = root / "programgen.toml"
            config_path.write_text(
                """
[tests]
source = "programbench_replay"
"""
            )
            config = load_create_config(
                repo="owner/repo", config_path=config_path, no_agent=True
            )
            state = StageState(root / "state")
            ref = RepoRef(
                "owner", "repo", "https://github.com/owner/repo.git", None, "abcdef0"
            )
            build = ReferenceBuild(gold, "0" * 64, "echo build", "tool")
            with patch(
                "programgen.modes.reverse.behavior_tests.import_programbench_tests"
            ) as mocked:
                _branches, _tests_json, manifest = run_test_stage(
                    config=config,
                    state=state,
                    ref=ref,
                    repo_path=root,
                    build=build,
                )

            self.assertEqual(manifest["strategy"], "agent-required")
            self.assertEqual(manifest["test_generation_source"], "none")
            self.assertFalse(manifest["training_eligible"])
            self.assertEqual(
                manifest["rejection_reason"],
                "agent-test-generation-unavailable-or-low-quality",
            )
            self.assertEqual(manifest["test_count"], 0)
            self.assertEqual(manifest["branches"], [])
            self.assertTrue((state.root / "tests" / "debug_fallback").exists())
            self.assertNotIn("programbench_replay", manifest)
            mocked.assert_not_called()

    def test_test_stage_health_failure_does_not_publish_fallback_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gold = root / "gold"
            gold.write_text(
                '#!/bin/sh\nif [ "$1" = "--help" ]; then echo usage; exit 0; fi\nexit 2\n'
            )
            gold.chmod(0o755)
            state = StageState(root / "state")
            ref = RepoRef(
                "owner", "repo", "https://github.com/owner/repo.git", None, "abcdef0"
            )
            build = ReferenceBuild(gold, "0" * 64, "echo build", "tool")
            config = load_create_config(repo="owner/repo", min_tests=3)

            with self.assertRaisesRegex(
                RetryableAgentInterruption, "ANTHROPIC_API_KEY"
            ):
                with patch(
                    "programgen.modes.reverse.tests.check_claude_sdk_health",
                    return_value={
                        "passed": False,
                        "model": "claude-test",
                        "error": "missing ANTHROPIC_API_KEY",
                    },
                ):
                    run_test_stage(
                        config=config,
                        state=state,
                        ref=ref,
                        repo_path=root,
                        build=build,
                    )

            self.assertFalse((state.root / "tests" / "test_manifest.json").exists())

    def test_unrecognized_gateway_health_failure_is_not_candidate_rejection(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gold = root / "gold"
            gold.write_text(
                '#!/bin/sh\nif [ "$1" = "--help" ]; then echo usage; exit 0; fi\nexit 2\n'
            )
            gold.chmod(0o755)
            state = StageState(root / "state")
            config = load_create_config(repo="owner/repo", min_tests=3)
            with (
                patch(
                    "programgen.modes.reverse.tests.check_claude_sdk_health",
                    return_value={
                        "passed": False,
                        "error": "HTTP 400: A Programgen GLM trajectory key is required",
                    },
                ),
                self.assertRaisesRegex(RuntimeError, "test agent health check failed"),
            ):
                run_test_stage(
                    config=config,
                    state=state,
                    ref=RepoRef(
                        "owner",
                        "repo",
                        "https://github.com/owner/repo.git",
                        None,
                        "abcdef0",
                    ),
                    repo_path=root,
                    build=ReferenceBuild(gold, "0" * 64, "echo build", "tool"),
                )
            self.assertFalse((state.root / "tests/test_manifest.json").exists())

    def test_generate_tests_prompt_requires_high_quality_agent_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prompt = generate_tests_prompt(
                RepoRef(
                    "owner",
                    "repo",
                    "https://github.com/owner/repo.git",
                    None,
                    "abcdef0",
                ),
                Path(tmp),
                Path(tmp) / "manifest.json",
            )

        self.assertIn("continuously measure line coverage", prompt)
        self.assertIn("harvest", prompt.lower())
        self.assertIn("gold executable", prompt)
        self.assertIn("dummy binary", prompt)
        self.assertIn("exit-code-only", prompt)
        self.assertIn("Do not import or depend on official ProgramBench", prompt)

    def test_sdk_runner_treats_success_exception_with_manifest_as_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "manifest.json"
            manifest.write_text("{}")
            log = root / "agent.jsonl"

            class FakeTextBlock:
                def __init__(self, text: str):
                    self.text = text

            class FakeOptions:
                def __init__(self, **kwargs):
                    self.kwargs = kwargs

            async def fake_query(*, prompt, options):
                raise RuntimeError("Claude Code returned an error result: success")
                yield  # pragma: no cover

            class FakeClient:
                def __init__(self, *, options):
                    self.options = options

                async def __aenter__(self):
                    return self

                async def query(self, prompt):
                    self.prompt = prompt

                def receive_response(self):
                    return fake_query(prompt=self.prompt, options=self.options)

                async def __aexit__(self, *exc):
                    pass

            fake_module = types.SimpleNamespace(
                ClaudeAgentOptions=FakeOptions,
                ClaudeSDKClient=FakeClient,
                TextBlock=FakeTextBlock,
                query=fake_query,
            )
            with patch.dict("sys.modules", {"claude_agent_sdk": fake_module}), patch("programgen.agent.client._isolated_sdk_tools", return_value=({}, [])):
                result = run_claude_code_session(
                    prompt="write manifest",
                    cwd=root,
                    log_path=log,
                    config=AgentConfig(timeout_seconds=5),
                    manifest_path=manifest,
                )

            self.assertTrue(result.success)
            self.assertEqual(result.manifest_path, manifest)

    def test_sdk_health_check_reports_missing_environment(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict("os.environ", {}, clear=True),
        ):
            result = check_claude_sdk_health(
                cwd=Path(tmp), log_path=Path(tmp) / "health.jsonl", config=AgentConfig()
            )

        self.assertFalse(result["passed"])
        self.assertIn("ANTHROPIC_API_KEY", result["error"])

    def test_build_stage_accepts_provided_executable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "gold-tool"
            exe.write_text('#!/bin/sh\nif [ "$1" = "--help" ]; then echo usage; fi\n')
            exe.chmod(0o755)
            state = StageState(root / "state")
            build = run_build_stage(
                config=load_create_config(
                    repo="owner/repo",
                    config_path=None,
                    dry_run=False,
                    executable=exe,
                    no_agent=True,
                ),
                state=state,
                ref=RepoRef(
                    "owner",
                    "repo",
                    "https://github.com/owner/repo.git",
                    None,
                    "abcdef0",
                ),
                repo_path=root,
                profile=ProjectProfile(language="go", build_system="go"),
            )
            self.assertIsNotNone(build)
            self.assertEqual(build.source, "provided")
            self.assertTrue(build.executable.exists())
            self.assertEqual(build.binary_name, "gold-tool")

    def test_invalid_agent_manifest_is_structured_and_never_heuristic_falls_back(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = StageState(root / "state")
            manifest = root / "state" / "build" / "build_manifest.json"
            invalid = {
                "build_commands": ["go build -o /out/executable ./..."],
                "system_packages": [
                    "golang-go (>=1.26) or self-provisioned Go toolchain"
                ],
                "binary_name": "tool",
                "expected_output_path": "/out/executable",
            }

            def fake_agent(*, manifest_path, **_kwargs):
                manifest_path.parent.mkdir(parents=True, exist_ok=True)
                manifest_path.write_text(json.dumps(invalid), encoding="utf-8")
                return types.SimpleNamespace(
                    success=True, output="", manifest_path=manifest_path, error=None
                )

            config = load_create_config(repo="owner/repo", no_agent=False)
            config = replace(config, agent=replace(config.agent, run_agent=True))
            with (
                patch(
                    "programgen.modes.reverse.reference.run_claude_code_session",
                    side_effect=fake_agent,
                ),
                patch(
                    "programgen.modes.reverse.reference.build_reference",
                    side_effect=AssertionError("heuristic fallback must not run"),
                ),
            ):
                with self.assertRaises(ManifestValidationError) as caught:
                    run_build_stage(
                        config=config,
                        state=state,
                        ref=RepoRef(
                            "owner",
                            "repo",
                            "https://github.com/owner/repo.git",
                            None,
                            "abcdef0",
                        ),
                        repo_path=root,
                        profile=ProjectProfile(language="go", build_system="go"),
                    )
            self.assertEqual(caught.exception.code, "invalid-build-manifest")
            rejection = state.logs_dir / "build_manifest_rejection.json"
            self.assertTrue(rejection.is_file())
            self.assertIn("system_packages[0]", rejection.read_text())

    def test_docs_cleaner_strips_code_fences(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "README.md"
            raw.write_text(
                "# Usage\n\nRun `tool --help`.\n\n```go\nfunc main() {}\n```\n\n"
                "## Implementation\n\nInternal parser details.\n"
            )
            out = root / "clean"
            manifest = clean_usage_docs([raw], out)
            cleaned = (out / "README.md").read_text()
        self.assertIn("Run `tool --help`.", cleaned)
        self.assertNotIn("func main", cleaned)
        self.assertTrue(manifest["included"])

    def test_assertion_linter_flags_exit_code_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            test_file = Path(tmp) / "test_bad.py"
            test_file.write_text(
                "def test_bad(proc):\n    assert proc.returncode == 0\n"
            )
            report = lint_pytest_file(test_file)
        self.assertFalse(report["passed"])
        self.assertEqual(report["findings"][0]["kind"], "exit-code-only")

    def test_write_harbor_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "executable"
            exe.write_text("#!/bin/sh\nexit 0\n")
            exe.chmod(0o755)
            runtime_file = root / "runtime" / "lib" / "module.py"
            runtime_file.parent.mkdir(parents=True)
            runtime_file.write_text("VALUE = 1\n")
            expected_sha256 = hashlib.sha256(exe.read_bytes()).hexdigest()
            docs = root / "README.md"
            docs.write_text("# tool\n")
            generated = root / "generated"
            write_smoke_branch(
                branches_dir=generated / "branches",
                tests_json_path=generated / "tests.json",
                observations=[
                    ObservedCommand(
                        name="help",
                        args=["--help"],
                        returncode=0,
                        stdout="usage\n",
                        stderr="",
                    )
                ],
            )
            task_dir = root / "task"
            materialized_build = write_harbor_task(
                task_dir=task_dir,
                ref=RepoRef(
                    owner="owner",
                    name="repo",
                    url="https://github.com/owner/repo.git",
                    requested_ref=None,
                    commit="abcdef0123456789",
                ),
                profile=ProjectProfile(language="go", build_system="go", docs=[docs]),
                build=ReferenceBuild(
                    executable=exe,
                    sha256="0" * 64,
                    build_script="echo build",
                    binary_name="repo",
                    source="provided",
                    runtime_dependencies=["runtime"],
                    build_manifest={
                        "runtime_manifest": {
                            "runtime": "go",
                            "version": "1.23",
                            "constraint": "1.23",
                        }
                    },
                ),
                docs=[docs],
                branches_dir=generated / "branches",
                tests_json_path=generated / "tests.json",
                force=False,
                test_manifest={
                    "test_generation_source": "claude-code-sdk",
                    "training_eligible": True,
                    "coverage_categories": ["help"],
                },
            )
            self.assertTrue((task_dir / "task.toml").exists())
            task_toml = tomllib.loads((task_dir / "task.toml").read_text())
            self.assertEqual(task_toml["version"], "1.1")
            self.assertNotIn("artifacts", task_toml)
            self.assertEqual(
                task_toml["task"]["name"], "programgen/owner__repo.abcdef0"
            )
            self.assertEqual(task_toml["metadata"]["benchmark"], "Program-gen")
            self.assertEqual(
                task_toml["metadata"]["programgen_instance_id"], "owner__repo.abcdef0"
            )
            self.assertEqual(task_toml["metadata"]["repository_owner"], "owner")
            self.assertEqual(task_toml["metadata"]["repository_name"], "repo")
            self.assertEqual(task_toml["metadata"]["reference_sha256"], expected_sha256)
            self.assertEqual(task_toml["metadata"]["test_count"], 1)
            self.assertEqual(task_toml["metadata"]["branch_count"], 1)
            self.assertEqual(task_toml["metadata"]["coverage_categories"], ["help"])
            self.assertTrue(task_toml["metadata"]["recommended_for_training"])
            self.assertTrue(task_toml["metadata"]["programgen_reference_oracle"])
            self.assertFalse(task_toml["environment"]["allow_internet"])
            self.assertEqual(task_toml["environment"]["build_timeout_sec"], 1200.0)
            self.assertEqual(task_toml["environment"]["gpus"], 0)
            self.assertNotIn("reference_oracle", task_toml["environment"])
            self.assertEqual(task_toml["verifier"]["environment_mode"], "separate")
            self.assertEqual(task_toml["verifier"]["collect"][0]["user"], "agent")
            self.assertTrue((task_dir / "environment/docker-compose.yaml").is_file())
            self.assertTrue((task_dir / "tests/docker-compose.yaml").is_file())
            dockerfile = (task_dir / "environment" / "Dockerfile").read_text()
            self.assertIn("FROM programgen-toolchain:local", dockerfile)
            self.assertIn("programgen policy denied", dockerfile)
            self.assertIn("chmod 755 /reference/executable", dockerfile)
            self.assertNotIn("COPY assets/", dockerfile)
            self.assertNotIn("apt-get update", dockerfile)
            self.assertIn("USER agent", dockerfile)
            self.assertEqual(task_toml["agent"]["user"], "agent")
            self.assertEqual(task_toml["verifier"]["user"], "root")
            tests_dockerfile = (task_dir / "tests" / "Dockerfile").read_text()
            self.assertIn("programgen-toolchain:local", tests_dockerfile)
            self.assertIn("COPY . /tests", tests_dockerfile)
            instruction = (task_dir / "instruction.md").read_text()
            self.assertEqual(
                (task_dir / "workspace" / "start.md").read_text(), instruction
            )
            self.assertIn("ProgramBench-style cleanroom task", instruction)
            # Source identity remains in task metadata; the shared cleanroom
            # instruction deliberately omits repository names and commits.
            self.assertNotIn("owner/repo", instruction)
            self.assertNotIn("abcdef0123456789", instruction)
            self.assertIn("/reference/executable", instruction)
            self.assertIn("/reference/docs/", instruction)
            self.assertIn("submission.tar.gz", instruction)
            grader = (task_dir / "tests" / "grader.py").read_text()
            self.assertIn(
                'ARTIFACT = Path("/logs/artifacts/submission.tar.gz")', grader
            )
            self.assertIn("reset_workspace(workspace)", grader)
            self.assertIn("write_summary", grader)
            grader_ns = {"__name__": "programgen_generated_grader_test"}
            exec(grader, grader_ns)
            self.assertEqual(
                grader_ns["sha256"](exe), hashlib.sha256(exe.read_bytes()).hexdigest()
            )
            client = task_dir / "environment" / "reference" / "executable"
            oracle_executable = task_dir / "environment" / "oracle" / "executable"
            oracle_daemon = (
                task_dir / "environment" / "oracle" / "programgen_reference_oracle.py"
            )
            self.assertNotEqual(client.read_bytes(), exe.read_bytes())
            self.assertIn("PROGRAMGEN_REFERENCE_ORACLE_SOCKET", client.read_text())
            self.assertEqual(oracle_executable.read_bytes(), exe.read_bytes())
            self.assertEqual(
                (
                    task_dir
                    / "environment"
                    / "oracle"
                    / "runtime"
                    / "lib"
                    / "module.py"
                ).read_text(),
                "VALUE = 1\n",
            )
            compile(client.read_text(), str(client), "exec")
            compile(oracle_daemon.read_text(), str(oracle_daemon), "exec")
            self.assertFalse(
                (task_dir / "workspace" / "reference" / "executable").exists()
            )
            self.assertFalse(
                (task_dir / "workspace" / "reference" / "runtime").exists()
            )
            self.assertFalse(
                (task_dir / "environment" / "reference" / "runtime").exists()
            )
            self.assertTrue(
                (task_dir / "workspace" / "reference" / "docs" / "README.md").exists()
            )
            self.assertTrue(
                (task_dir / "tests" / "branches" / "smoke00000000.tar.gz").exists()
            )
            for hashes in (
                task_dir / "tests" / "hashes.txt",
                task_dir / "workspace" / "reference" / "hashes.txt",
                task_dir / "environment" / "reference" / "hashes.txt",
                task_dir / "environment" / "oracle" / "hashes.txt",
            ):
                self.assertEqual(hashes.read_text().strip(), expected_sha256)
            self.assertIsNotNone(materialized_build)
            self.assertEqual(materialized_build.sha256, expected_sha256)
            self.assertTrue(validate_harbor_task(task_dir)["passed"])

            (task_dir / "workspace" / "reference" / "executable").write_bytes(
                exe.read_bytes()
            )
            validation = validate_harbor_task(task_dir)
            self.assertFalse(validation["passed"])
            self.assertIn(
                "forbidden:workspace/reference/executable",
                validation["invalid"],
            )

            (task_dir / "workspace" / "reference" / "executable").unlink()
            (task_dir / "tests" / "hashes.txt").write_bytes(b"\xff")
            validation = validate_harbor_task(task_dir)
            self.assertFalse(validation["passed"])
            self.assertTrue(
                any(
                    item.startswith("tests/hashes.txt:")
                    for item in validation["invalid"]
                )
            )

    def test_harbor_environment_ignores_reference_runtime_manifest(self) -> None:
        from programgen.artifacts.formats import _environment_dockerfile

        build = ReferenceBuild(
            executable=Path("/tmp/executable"),
            sha256="0" * 64,
            build_script="echo build",
            binary_name="tool",
            build_manifest={
                "runtime_manifest": {
                    "runtime": "python",
                    "version": "3.10",
                    "constraint": ">=3.10",
                }
            },
        )

        dockerfile = _environment_dockerfile(build, has_assets=True)

        self.assertIn(
            "FROM programgen-toolchain:local",
            dockerfile,
        )
        self.assertNotIn("FROM python:3.10-bookworm", dockerfile)
        self.assertNotIn("apt-get update", dockerfile)
        self.assertIn("COPY assets/ /reference/assets/", dockerfile)
        self.assertIn("COPY assets/ /workspace/", dockerfile)

    def test_harbor_stage_writes_single_task_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "executable"
            exe.write_text("#!/bin/sh\nexit 0\n")
            exe.chmod(0o755)
            docs = root / "README.md"
            docs.write_text("# tool\n")
            generated = root / "generated"
            write_smoke_branch(
                branches_dir=generated / "branches",
                tests_json_path=generated / "tests.json",
                observations=[ObservedCommand("help", ["--help"], 0, "usage\n", "")],
            )

            state = StageState(root / "state")
            ref = RepoRef(
                "owner",
                "repo",
                "https://github.com/owner/repo.git",
                None,
                "abcdef0123456789",
            )
            profile = ProjectProfile(language="go", build_system="go", docs=[docs])
            build = ReferenceBuild(
                executable=exe,
                sha256="0" * 64,
                build_script="echo build",
                binary_name="repo",
                source="provided",
            )

            task_dir = run_harbor_stage(
                config=load_create_config(
                    repo="owner/repo",
                    output=root / "tasks",
                    min_tests=1,
                    no_agent=True,
                    force=True,
                ),
                state=state,
                ref=ref,
                profile=profile,
                build=build,
                docs=[docs],
                assets_dir=root / "assets",
                branches_dir=generated / "branches",
                tests_json_path=generated / "tests.json",
                test_manifest={
                    "strategy": "agent",
                    "test_count": 1,
                    "branches": ["smoke00000000"],
                    "generated_test_count": 1,
                    "harvested_test_count": 0,
                    "test_generation_source": "claude-code-sdk",
                    "sdk_health_check": {"passed": True},
                    "training_eligible": True,
                    "assertion_lint": {"pass_rate": 1.0},
                    "dummy_validation": {
                        "gold_passed": True,
                        "dummy_failed": True,
                        "branch_publishable": True,
                    },
                    "coverage": {"status": "smoke"},
                    "coverage_categories": [
                        "help",
                        "errors",
                        "file_io",
                        "format_conversion",
                    ],
                },
                docs_manifest={"included": ["README.md"], "leak_scan_pass": True},
            )

            manifest = json.loads((task_dir / "task_manifest.json").read_text())
            self.assertEqual(manifest["schema_version"], "programgen.task_manifest.v1")
            self.assertEqual(manifest["task"]["id"], "programgen/owner__repo.abcdef0")
            self.assertEqual(
                manifest["source"]["repo"], "https://github.com/owner/repo.git"
            )
            self.assertEqual(
                manifest["reference"]["sha256"],
                hashlib.sha256(exe.read_bytes()).hexdigest(),
            )
            self.assertTrue(manifest["quality"]["recommended_for_training"])
            self.assertIn("harbor", manifest["stages"])
            self.assertNotIn("programbench_replay", manifest["tests"])
            self.assertIn("generated_test_count", manifest["tests"])
            self.assertIn("harvested_test_count", manifest["tests"])
            self.assertFalse((task_dir / "metadata.json").exists())
            self.assertFalse((task_dir / "programgen-create.json").exists())
            self.assertFalse((task_dir / "quality_report.json").exists())
            self.assertFalse((task_dir / "stage_state.json").exists())
            self.assertTrue(state.path.exists())

    def test_smoke_branch_archives_are_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            observations = [
                ObservedCommand("help", ["--help"], 0, "usage\n", ""),
                ObservedCommand("bad", ["--definitely-invalid"], 2, "", "error\n"),
            ]
            write_smoke_branch(
                branches_dir=root / "a" / "branches",
                tests_json_path=root / "a" / "tests.json",
                observations=observations,
            )
            write_smoke_branch(
                branches_dir=root / "b" / "branches",
                tests_json_path=root / "b" / "tests.json",
                observations=observations,
            )
            first = (root / "a" / "branches" / "smoke00000000.tar.gz").read_bytes()
            second = (root / "b" / "branches" / "smoke00000000.tar.gz").read_bytes()
        self.assertEqual(first, second)

    def test_branch_validation_requires_gold_pass_and_dummy_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gold = root / "gold"
            gold.write_text(
                '#!/bin/sh\nif [ "$1" = "--help" ]; then echo usage; exit 0; fi\nexit 2\n'
            )
            gold.chmod(0o755)
            branches = root / "branches"
            tests_json = root / "tests.json"
            write_smoke_branch(
                branches_dir=branches,
                tests_json_path=tests_json,
                observations=[ObservedCommand("help", ["--help"], 0, "usage\n", "")],
            )
            report = validate_branch(
                branch_tar=branches / "smoke00000000.tar.gz",
                tests_json_path=tests_json,
                gold_executable=gold,
            )
        self.assertTrue(report["gold_passed"])
        self.assertTrue(report["dummy_failed"])

    def test_branch_validation_filters_per_test_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gold = root / "gold"
            gold.write_text(
                '#!/bin/sh\nif [ "$1" = "--help" ]; then echo usage; exit 0; fi\nexit 2\n'
            )
            gold.chmod(0o755)
            tests_json = root / "tests.json"
            tests_json.write_text(
                json.dumps(
                    {
                        "branches": {
                            "mixed": {
                                "ignored": False,
                                "ignore_reason": "",
                                "tests": [
                                    "eval.tests.test_cli.test_help",
                                    "eval.tests.test_cli.test_wrong_gold",
                                    "eval.tests.test_cli.test_dummy_passes",
                                ],
                                "ignored_tests": [],
                            }
                        }
                    }
                )
            )
            work = root / "work"
            (work / "eval" / "tests").mkdir(parents=True)
            (work / "eval" / "run.sh").write_text(
                "python3 -m pytest eval/tests -q --junitxml=eval/results.xml\n"
            )
            (work / "eval" / "tests" / "test_cli.py").write_text(
                "import os, subprocess\n"
                "EXE = os.environ.get('CANDIDATE_EXECUTABLE', './executable')\n"
                "def run(*args):\n"
                "    return subprocess.run([EXE, *args], text=True, capture_output=True)\n"
                "def test_help():\n"
                "    proc = run('--help')\n"
                "    assert proc.returncode == 0\n"
                "    assert 'usage' in proc.stdout\n"
                "def test_wrong_gold():\n"
                "    proc = run('--bad')\n"
                "    assert 'missing' in proc.stderr\n"
                "def test_dummy_passes():\n"
                "    assert True\n"
            )
            branch = root / "mixed.tar.gz"
            with tarfile.open(branch, "w:gz") as tf:
                tf.add(work / "eval", arcname="eval")

            report = validate_branch(
                branch_tar=branch, tests_json_path=tests_json, gold_executable=gold
            )

            updated = json.loads(tests_json.read_text())["branches"]["mixed"]
            self.assertEqual(updated["tests"], ["eval.tests.test_cli.test_help"])
            ignored = {
                item["name"]: {reason["id"] for reason in item["reasons"]}
                for item in updated["ignored_tests"]
            }
            self.assertIn("gold_fail", ignored["eval.tests.test_cli.test_wrong_gold"])
            self.assertIn(
                "dummy_pass", ignored["eval.tests.test_cli.test_dummy_passes"]
            )
            self.assertEqual(report["active_tests"], 1)

    def test_image_cli_behavior_fallback_requires_samples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = write_image_cli_behavior_branch(
                repo_path=root,
                branches_dir=root / "branches",
                tests_json_path=root / "tests.json",
            )
        self.assertIsNone(manifest)

    def test_image_cli_behavior_fallback_does_not_copy_official_shape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            samples = root / "samples"
            (samples / "level_1_0" / "level_2_0").mkdir(parents=True)
            (samples / "p0.png").write_bytes(b"png")
            (samples / "j0.JPG").write_bytes(b"jpg")
            (samples / "level_1_0" / "level_2_0" / "p2.png").write_bytes(b"png")
            (root / "Cargo.toml").write_text('[package]\nname = "caesiumclt"\n')

            manifest = write_image_cli_behavior_branch(
                repo_path=root,
                branches_dir=root / "branches",
                tests_json_path=root / "tests.json",
            )

            self.assertIsNotNone(manifest)
            self.assertNotIn("official_shape_target", manifest)
            self.assertNotIn("0b8272ce2673", manifest["branches"])
            self.assertLess(manifest["test_count"], 100)

    def test_quality_report_rejects_smoke_fallback_for_training(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = write_quality_report(
                path=Path(tmp) / "quality.json",
                build_success=True,
                test_count=3,
                min_tests=3,
                assertion_lint={"pass_rate": 1.0},
                docs_manifest={
                    "included": [{"output": "README.md"}],
                    "leak_scan_pass": True,
                },
                dummy_validation={
                    "dummy_failed": True,
                    "gold_passed": True,
                    "branch_publishable": True,
                },
                harbor_validation={"passed": True},
                generated_tests={"strategy": "smoke-fallback"},
            )
        self.assertFalse(report["recommended_for_training"])

    def test_quality_report_rejects_deterministic_fallback_for_training(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = write_quality_report(
                path=Path(tmp) / "quality.json",
                build_success=True,
                test_count=200,
                min_tests=200,
                assertion_lint={"pass_rate": 1.0},
                docs_manifest={
                    "included": [{"output": "README.md"}],
                    "leak_scan_pass": True,
                },
                dummy_validation={
                    "dummy_failed": True,
                    "gold_passed": True,
                    "branch_publishable": True,
                },
                harbor_validation={"passed": True},
                generated_tests={
                    "strategy": "deterministic-behavior-fallback",
                    "test_generation_source": "fallback",
                    "training_eligible": False,
                    "sdk_health_check": {"passed": False},
                    "coverage_categories": [
                        "help",
                        "errors",
                        "file_io",
                        "format_conversion",
                    ],
                },
            )
        self.assertFalse(report["recommended_for_training"])
        self.assertEqual(report["rejection_reason"], "fallback-tests-are-debug-only")

    def test_branch_validation_overwrites_archive_executable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gold = root / "gold"
            gold.write_text("#!/bin/sh\necho gold\n")
            gold.chmod(0o755)
            tests_json = root / "tests.json"
            tests_json.write_text(
                json.dumps(
                    {
                        "branches": {
                            "official": {
                                "ignored": False,
                                "tests": ["tests.test_cli.test_root_executable"],
                                "ignored_tests": [],
                            }
                        }
                    }
                )
            )
            work = root / "work"
            (work / "eval" / "tests").mkdir(parents=True)
            (work / "eval" / "run.sh").write_text(
                "python3 -m pytest eval/tests -q --junitxml=eval/results.xml\n"
            )
            (work / "eval" / "tests" / "test_cli.py").write_text(
                "import subprocess\n"
                "def test_root_executable():\n"
                "    assert subprocess.check_output(['./executable'], text=True) == 'gold\\n'\n"
            )
            (work / "executable").write_text("#!/bin/sh\necho stale\n")
            (work / "executable").chmod(0o755)
            branch = root / "official.tar.gz"
            with tarfile.open(branch, "w:gz") as tf:
                tf.add(work / "eval", arcname="eval")
                tf.add(work / "executable", arcname="executable")

            report = validate_branch(
                branch_tar=branch, tests_json_path=tests_json, gold_executable=gold
            )

            self.assertTrue(report["gold_passed"])

    def test_asset_copy_excludes_source_and_golden_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            examples = root / "examples"
            examples.mkdir()
            (examples / "input.txt").write_text("hello\n")
            (examples / "main.py").write_text("print('source leak')\n")
            (examples / "expected_output.txt").write_text("secret golden\n")
            manifest = copy_assets(root, root / "assets", policy="auto")
        self.assertIn("examples/input.txt", manifest["included"])
        excluded = {item["path"]: item["reason"] for item in manifest["excluded"]}
        self.assertEqual(excluded["examples/main.py"], "source-like extension")
        self.assertEqual(
            excluded["examples/expected_output.txt"], "golden-or-expected fixture"
        )

    def test_asset_copy_keeps_programbench_image_fixtures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            samples = root / "samples"
            samples.mkdir()
            for name in ("w0.webp", "t0.tif", "j0.JPG", "p0.png"):
                (samples / name).write_bytes(b"fixture")

            manifest = copy_assets(root, root / "assets", policy="auto")

            self.assertIn("samples/w0.webp", manifest["included"])
            self.assertIn("samples/t0.tif", manifest["included"])
            self.assertIn("samples/j0.JPG", manifest["included"])
            self.assertIn("samples/p0.png", manifest["included"])

    def test_adopt_agent_docs_handles_parent_docs_dir_without_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "docs"
            source.mkdir()
            (source / "usage.md").write_text("usage\n")
            manifest = source / "docs_manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "docs_dir": str(source),
                        "assets_dir": str(source / "assets"),
                        "assets": {"included": [], "excluded": []},
                        "leak_scan_pass": True,
                    }
                )
            )

            adopted = _adopt_agent_docs(manifest, source / "clean", source / "assets")

            self.assertIsNotNone(adopted)
            self.assertTrue((source / "clean" / "usage.md").exists())
            self.assertTrue((source / "assets").is_dir())

    def test_adopt_agent_docs_preserves_same_assets_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "docs"
            assets = source / "assets"
            assets.mkdir(parents=True)
            (source / "usage.md").write_text("usage\n")
            (assets / "sample.txt").write_text("sample\n")
            manifest = source / "docs_manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "docs_dir": str(source),
                        "assets_dir": str(assets),
                        "assets": {"included": ["sample.txt"], "excluded": []},
                        "leak_scan_pass": True,
                    }
                )
            )

            adopted = _adopt_agent_docs(manifest, source / "clean", assets)

            self.assertIsNotNone(adopted)
            self.assertTrue((assets / "sample.txt").exists())

    def test_adopt_agent_docs_rejects_missing_declared_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "docs"
            source.mkdir()
            (source / "usage.md").write_text("usage\n")
            manifest = source / "docs_manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "docs_dir": str(source),
                        "assets_dir": str(source / "assets"),
                        "assets": {"included": ["sample.txt"], "excluded": []},
                        "leak_scan_pass": True,
                    }
                )
            )

            self.assertIsNone(
                _adopt_agent_docs(manifest, source / "clean", source / "assets")
            )

    def test_adopt_agent_tests_handles_same_tests_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tests_dir = Path(tmp) / "tests"
            branches_dir = tests_dir / "branches"
            branches_dir.mkdir(parents=True)
            tests_json = tests_dir / "tests.json"
            tests_json.write_text(
                '{"branches": {"same": {"tests": ["tests.test_cli.test_help"]}}}'
            )
            work = Path(tmp) / "work"
            (work / "eval" / "tests").mkdir(parents=True)
            (work / "eval" / "run.sh").write_text(
                "python3 -m pytest eval/tests -q --junitxml=eval/results.xml\n"
            )
            (work / "eval" / "tests" / "test_cli.py").write_text(
                "def test_help():\n    assert True\n"
            )
            with tarfile.open(branches_dir / "same.tar.gz", "w:gz") as tf:
                tf.add(work / "eval", arcname="eval")
            manifest = tests_dir / "test_manifest.json"
            manifest.write_text(
                json.dumps(
                    {"tests_json": str(tests_json), "branches_dir": str(branches_dir)}
                )
            )

            self.assertTrue(_adopt_agent_tests(manifest, branches_dir, tests_json))

    def test_adopt_agent_tests_returns_generation_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "agent"
            source_branches = source / "branches"
            source_branches.mkdir(parents=True)
            work = root / "work"
            (work / "eval" / "tests").mkdir(parents=True)
            (work / "eval" / "run.sh").write_text(
                "python3 -m pytest eval/tests -q --junitxml=eval/results.xml\n"
            )
            (work / "eval" / "tests" / "test_cli.py").write_text(
                "def test_help():\n    assert True\n"
            )
            with tarfile.open(source_branches / "behavioral.tar.gz", "w:gz") as tf:
                tf.add(work / "eval", arcname="eval")
            source_tests = source / "tests.json"
            source_tests.write_text(
                '{"branches": {"behavioral": {"tests": ["tests.test_cli.test_help"]}}}'
            )
            manifest = source / "test_manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "tests_json": str(source_tests),
                        "branches_dir": str(source_branches),
                        "generated_tests": ["behavioral/test_help"],
                        "harvested_tests": ["behavioral/test_existing"],
                        "ignored_tests": ["behavioral/test_flaky"],
                        "flagged_tests": [
                            {"id": "behavioral/test_weak", "reason": "exit-code-only"}
                        ],
                        "discarded_tests": [
                            {"id": "behavioral/test_dummy", "reason": "dummy-pass"}
                        ],
                        "coverage_categories": ["help", "errors"],
                        "fixture_manifest": {
                            "included": ["samples/input.txt"],
                            "missing": [],
                        },
                        "coverage": {"status": "estimated", "percent": 0.5},
                    }
                )
            )

            adopted = _adopt_agent_tests(
                manifest, root / "out" / "branches", root / "out" / "tests.json"
            )

            self.assertIsNotNone(adopted)
            self.assertEqual(adopted["generated_test_count"], 1)
            self.assertEqual(adopted["harvested_test_count"], 1)
            self.assertEqual(adopted["ignored_test_count"], 1)
            self.assertEqual(adopted["coverage_categories"], ["help", "errors"])
            self.assertEqual(adopted["fixture_count"], 1)
            self.assertEqual(adopted["flagged_tests"][0]["reason"], "exit-code-only")
            self.assertEqual(adopted["discarded_tests"][0]["reason"], "dummy-pass")

    def test_adopt_agent_tests_rejects_invalid_branch_archives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "agent"
            source_branches = source / "branches"
            source_branches.mkdir(parents=True)
            work = root / "work"
            (work / "eval").mkdir(parents=True)
            with tarfile.open(source_branches / "broken.tar.gz", "w:gz") as tf:
                tf.add(work / "eval", arcname="eval")
            source_tests = source / "tests.json"
            source_tests.write_text(
                '{"branches": {"broken": {"tests": ["tests.test_missing.test_x"]}}}'
            )
            manifest = source / "test_manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "tests_json": str(source_tests),
                        "branches_dir": str(source_branches),
                        "generated_tests": ["broken/test_x"],
                    }
                )
            )

            adopted = _adopt_agent_tests(
                manifest, root / "out" / "branches", root / "out" / "tests.json"
            )

            self.assertIsNone(adopted)
            self.assertFalse((root / "out" / "branches" / "broken.tar.gz").exists())

    def test_import_programbench_tests_preserves_metadata_and_archives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            instance_id = "owner__repo.abcdef0"
            official_root = root / "official" / instance_id
            (official_root / "tests").mkdir(parents=True)
            metadata = {
                "branches": {
                    "branch123": {
                        "ignored": False,
                        "ignore_reason": "",
                        "tests": ["tests.test_cli.test_help"],
                        "ignored_tests": [],
                    }
                }
            }
            (official_root / "tests.json").write_text(json.dumps(metadata))
            work = root / "archive"
            (work / "eval" / "tests").mkdir(parents=True)
            (work / "eval" / "run.sh").write_text("pytest eval/tests\n")
            (work / "eval" / "tests" / "test_cli.py").write_text(
                "def test_help(): pass\n"
            )
            (work / "samples").mkdir()
            (work / "samples" / "sample.txt").write_text("sample\n")
            with tarfile.open(
                official_root / "tests" / "branch123.tar.gz", "w:gz"
            ) as tf:
                tf.add(work / "eval", arcname="eval")
                tf.add(work / "samples", arcname="samples")

            branches = root / "out" / "branches"
            tests_json = root / "out" / "tests.json"
            manifest = import_programbench_tests(
                instance_id=instance_id,
                branches_dir=branches,
                tests_json_path=tests_json,
                local_tasks_dir=root / "official",
            )

            self.assertEqual(manifest["strategy"], "programbench-replay")
            self.assertTrue(manifest["programbench_replay"])
            self.assertEqual(manifest["official_branch_count"], 1)
            self.assertEqual(manifest["official_test_count"], 1)
            self.assertEqual(manifest["fixture_count"], 1)
            self.assertTrue((branches / "branch123.tar.gz").exists())
            self.assertEqual(json.loads(tests_json.read_text()), metadata)

    def test_analyze_test_archive_counts_classes_and_fixtures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            (work / "eval" / "tests").mkdir(parents=True)
            (work / "eval" / "tests" / "test_cli.py").write_text(
                "class TestCli:\n"
                "    def test_help(self):\n"
                "        assert True\n"
                "def test_version():\n"
                "    assert True\n"
            )
            (work / "samples").mkdir()
            (work / "samples" / "sample.txt").write_text("sample\n")
            archive = Path(tmp) / "branch.tar.gz"
            with tarfile.open(archive, "w:gz") as tf:
                tf.add(work / "eval", arcname="eval")
                tf.add(work / "samples", arcname="samples")

            analysis = analyze_test_archive(archive)

            self.assertEqual(analysis["test_files"], 1)
            self.assertEqual(analysis["test_defs"], 2)
            self.assertEqual(analysis["fixture_count"], 1)

    def test_extract_official_fixtures_copies_non_eval_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            branches = root / "branches"
            branches.mkdir()
            work = root / "work"
            (work / "eval" / "tests").mkdir(parents=True)
            (work / "eval" / "tests" / "test_cli.py").write_text(
                "def test_help(): pass\n"
            )
            (work / "samples").mkdir()
            (work / "samples" / "j0.JPG").write_bytes(b"fixture")
            with tarfile.open(branches / "branch.tar.gz", "w:gz") as tf:
                tf.add(work / "eval", arcname="eval")
                tf.add(work / "samples", arcname="samples")

            manifest = extract_official_fixtures(branches, root / "assets")

            self.assertEqual(manifest["included"], ["samples/j0.JPG"])
            self.assertTrue((root / "assets" / "samples" / "j0.JPG").exists())

    def test_quality_report_requires_real_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = write_quality_report(
                path=Path(tmp) / "quality.json",
                build_success=True,
                test_count=3,
                min_tests=3,
                assertion_lint={"pass_rate": 1.0},
                docs_manifest={
                    "included": [{"output": "README.md"}],
                    "leak_scan_pass": True,
                },
                dummy_validation={
                    "dummy_failed": True,
                    "gold_passed": True,
                    "branch_publishable": True,
                },
                harbor_validation={"passed": True},
                generated_tests={
                    "strategy": "agent",
                    "generated_test_count": 2,
                    "harvested_test_count": 1,
                    "ignored_test_count": 0,
                    "fixture_count": 1,
                    "test_generation_source": "claude-code-sdk",
                    "sdk_health_check": {"passed": True},
                    "training_eligible": True,
                    "coverage_categories": [
                        "help",
                        "errors",
                        "file_io",
                        "format_conversion",
                    ],
                },
            )
        self.assertTrue(report["recommended_for_training"])
        self.assertNotIn("programbench_replay", report)
        self.assertNotIn("official_branch_count", report)
        self.assertEqual(report["generated_test_count"], 2)
        self.assertEqual(report["harvested_test_count"], 1)

    def test_quality_report_rejects_weak_or_unvalidated_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = write_quality_report(
                path=Path(tmp) / "quality.json",
                build_success=True,
                test_count=3,
                min_tests=3,
                assertion_lint={"pass_rate": 0.5},
                docs_manifest={
                    "included": [{"output": "README.md"}],
                    "leak_scan_pass": True,
                },
                dummy_validation={
                    "dummy_failed": False,
                    "gold_passed": True,
                    "branch_publishable": True,
                },
                harbor_validation={"passed": True},
                generated_tests={
                    "strategy": "agent",
                    "flagged_tests": [{"id": "x", "reason": "exit-code-only"}],
                },
            )
        self.assertFalse(report["recommended_for_training"])
        self.assertEqual(report["flagged_test_count"], 1)


if __name__ == "__main__":
    unittest.main()
