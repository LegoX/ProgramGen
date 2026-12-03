from __future__ import annotations

import asyncio
import io
import os
from programgen.agent.direct import _headers
import json
import tarfile
import tempfile
import types
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from programgen.agent.client import (
    _message_to_record,
    _record_generation_attempt,
    _record_generation_result,
    _sdk_agent_env,
    check_claude_sdk_health,
    generate_tests_prompt,
    generation_cost_scope,
    run_claude_code_session,
)
from fixtures.legacy_config import load_stage_config as load_create_config
from programgen.execution.state import StageState
from programgen.models import (
    AgentConfig,
    ObservedCommand,
    ProjectProfile,
    ReferenceBuild,
    RepoRef,
)
from programgen.modes.reverse.behavior_tests import write_smoke_branch
from programgen.modes.reverse.output import (
    _ensure_publishable_tests,
    run_harbor_stage,
)
from programgen.modes.reverse.test_artifacts import (
    _agent_failure_rejection_reason,
    _test_generation_rejection_reason,
)
from programgen.modes.reverse.tests import run_test_stage


class AgentRetryTests(unittest.TestCase):
    def test_local_headers_prefer_literal_api_key(self) -> None:
        with patch.dict(
            "os.environ",
            {"ANTHROPIC_AUTH_TOKEN": "token-from-env"},
            clear=True,
        ):
            headers = _headers(
                AgentConfig(
                    auth_scheme="bearer",
                    auth_token_env="ANTHROPIC_AUTH_TOKEN",
                    api_key="token-from-config",
                ),
                dict(os.environ),
            )

        self.assertEqual(headers["Authorization"], "Bearer token-from-config")

    def test_local_sdk_env_uses_config_endpoint_and_api_key(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(
                "os.environ",
                {
                    "ANTHROPIC_API_KEY": "token-from-env",
                    "CUSTOM_AGENT_KEY": "token-from-custom-env",
                },
                clear=True,
            ),
        ):
            env = _sdk_agent_env(
                Path(tmp),
                AgentConfig(
                    api_base_url="https://upstream.example",
                    api_key="token-from-config",
                    auth_scheme="bearer",
                ),
            )
            env_fallback = _sdk_agent_env(
                Path(tmp),
                AgentConfig(
                    api_base_url="https://upstream.example",
                    auth_scheme="bearer",
                    auth_token_env="CUSTOM_AGENT_KEY",
                ),
            )

        self.assertEqual(env["ANTHROPIC_BASE_URL"], "https://upstream.example")
        self.assertEqual(env["LLM_BASE_URL"], "https://upstream.example")
        self.assertEqual(env["ANTHROPIC_AUTH_TOKEN"], "token-from-config")
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertEqual(
            env_fallback["ANTHROPIC_AUTH_TOKEN"],
            "token-from-custom-env",
        )

    def _ref(self) -> RepoRef:
        return RepoRef(
            "owner", "repo", "https://github.com/owner/repo.git", None, "abcdef0"
        )

    def _gold(self, root: Path) -> Path:
        gold = root / "gold"
        gold.write_text("#!/bin/sh\necho ok\n")
        gold.chmod(0o755)
        return gold

    def test_generation_cost_scope_counts_reported_and_unreported_sessions(
        self,
    ) -> None:
        class ResultMessage:
            usage = {
                "input_tokens": 100,
                "output_tokens": 20,
                "cache_read_input_tokens": 80,
                "cache_creation_input_tokens": 10,
            }
            total_cost_usd = 1.25
            num_turns = 4
            session_id = "session-redacted"
            result = "done"
            is_error = False
            error = None
            content = []

        with generation_cost_scope() as cost:
            _record_generation_attempt("claude-opus-4-6")
            _record_generation_result(ResultMessage(), "claude-opus-4-6")
            _record_generation_attempt("claude-opus-4-6")

        summary = cost.summary()
        self.assertIsInstance(summary.pop("last_successful_response_at"), float)
        self.assertEqual(
            summary,
            {
                "models": ["claude-opus-4-6"],
                "sessions_attempted": 2,
                "sessions_reported": 1,
                "sessions_priced": 1,
                "input_tokens": 100,
                "output_tokens": 20,
                "cache_read_tokens": 80,
                "cache_creation_tokens": 10,
                "num_turns": 4,
                "cost_usd": 1.25,
                "cost_source": "partial_provider_reported",
                "cost_complete": False,
            },
        )
        record = _message_to_record(ResultMessage())
        self.assertEqual(record["usage"]["input_tokens"], 100)
        self.assertEqual(record["total_cost_usd"], 1.25)
        self.assertEqual(record["num_turns"], 4)

    def test_generation_cost_scopes_are_isolated(self) -> None:
        with generation_cost_scope() as outer:
            _record_generation_attempt("outer")
            with generation_cost_scope() as inner:
                _record_generation_attempt("inner")
            _record_generation_attempt("outer")

        self.assertEqual(outer.summary()["sessions_attempted"], 2)
        self.assertEqual(outer.summary()["models"], ["outer"])
        self.assertEqual(inner.summary()["sessions_attempted"], 1)
        self.assertEqual(inner.summary()["models"], ["inner"])

    def _write_attempt_artifacts(
        self,
        *,
        root: Path,
        attempt_dir: Path,
        branch_name: str,
        tests: list[tuple[str, str]],
        manifest_path: Path,
    ) -> None:
        branches = attempt_dir / "branches"
        branches.mkdir(parents=True, exist_ok=True)
        work = root / f"work-{branch_name}"
        eval_dir = work / "eval"
        (eval_dir / "tests").mkdir(parents=True, exist_ok=True)
        (eval_dir / "run.sh").write_text(
            "python3 -m pytest eval/tests -q --junitxml=eval/results.xml\n"
        )
        (eval_dir / "tests" / "test_cli.py").write_text(
            "\n\n".join(body for _name, body in tests) + "\n"
        )
        with tarfile.open(branches / f"{branch_name}.tar.gz", "w:gz") as tf:
            tf.add(eval_dir, arcname="eval")
        tests_json = attempt_dir / "tests.json"
        tests_json.write_text(
            json.dumps(
                [
                    {
                        "branch": branch_name,
                        "file": "eval/tests/test_cli.py",
                        "test": name,
                        "category": "help",
                    }
                    for name, _body in tests
                ]
            )
        )
        manifest_path.write_text(
            json.dumps(
                {
                    "tests_json": str(tests_json),
                    "branches_dir": str(branches),
                    "generated_tests": [
                        f"{branch_name}/{name}" for name, _body in tests
                    ],
                    "coverage_categories": ["help"],
                    "test_generation_source": "claude-code-sdk",
                    "training_eligible": True,
                }
            )
        )

    def test_generate_tests_prompt_includes_preprobe_feedback_and_compact_retry(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_path = root / "attempt" / "test_manifest.json"
            normal = generate_tests_prompt(
                self._ref(),
                root,
                manifest_path,
                min_tests=50,
                iteration=1,
                gold_executable=root / "build" / "provided" / "executable",
                artifact_root="pivot_production",
                gold_probe_summary="- --help: returncode=0; stdout='usage'; stderr=''",
            )
            retry = generate_tests_prompt(
                self._ref(),
                root,
                manifest_path,
                min_tests=50,
                iteration=2,
                gold_executable=root / "build" / "provided" / "executable",
                artifact_root="pivot_production",
                previous_attempt_feedback="Prompt is too long",
                gold_probe_summary="- --help: returncode=0; stdout='usage'; stderr=''",
            )

        self.assertIn("Authoritative Program-Gen local gold preprobe", normal)
        self.assertIn(
            "do not mark behavior_surface_exhausted from the pod-only failure", normal
        )
        self.assertIn("Do not create a wrapper", normal)
        self.assertIn("build/provided/runtime", normal)
        self.assertIn("Program-Gen compact retry prompt", retry)
        self.assertIn("Previous attempt feedback from Program-Gen validation", retry)
        self.assertIn("Prompt is too long", retry)
        self.assertIn("CANDIDATE_EXECUTABLE", retry)
        self.assertLess(len(retry), len(normal))

    def test_generate_tests_prompt_uses_configured_template(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prompt = generate_tests_prompt(
                self._ref(),
                root,
                root / "manifest.json",
                min_tests=7,
                iteration=3,
                gold_executable=root / "gold" / "executable",
                artifact_root="pivot_production",
                prompt_template=(
                    "Repo {repo_full_name}; manifest {manifest_path}; min {min_tests}; "
                    "iter {iteration}; root {artifact_root}; raw {raw_test_target}; "
                    '{gold_hint}; json {"branches": {}}'
                ),
                previous_attempt_feedback="active after validation: 1",
            )

        self.assertIn("Repo owner/repo", prompt)
        self.assertIn("manifest.json", prompt)
        self.assertIn("min 7", prompt)
        self.assertIn("iter 3", prompt)
        self.assertIn("pivot_production", prompt)
        self.assertIn("raw 27", prompt)
        self.assertIn("Gold executable for probing", prompt)
        self.assertIn("build/provided/runtime", prompt)
        self.assertIn("Previous attempt feedback from Program-Gen validation", prompt)
        self.assertIn("active after validation: 1", prompt)


    def test_sdk_runner_sets_sandboxed_env_and_accepts_ready_manifest_error(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            log = root / "agent.jsonl"
            manifest = repo / "test_manifest.json"
            tests_json = repo / "tests.json"
            branches = repo / "branches"
            branches.mkdir()
            tests_json.write_text(
                json.dumps(
                    {"branches": {"ready": {"tests": ["eval.tests.test_cli.test_one"]}}}
                )
            )
            (branches / "ready.tar.gz").write_bytes(b"placeholder")
            seen_env: dict[str, str] = {}
            seen_options: dict[str, object] = {}

            class FakeOptions:
                def __init__(self, **kwargs):
                    self.kwargs = kwargs
                    seen_options.update(kwargs)

            class FakeHookMatcher:
                def __init__(self, **kwargs):
                    self.matcher = kwargs.get("matcher")
                    self.hooks = kwargs.get("hooks", [])

            class ResultMessage:
                content = []
                result = "Claude Code returned an error result: Reached maximum number of turns"
                is_error = True
                error = None

            async def fake_query(*, prompt, options):
                seen_env.update(options.kwargs.get("env", {}))
                manifest.write_text(
                    json.dumps(
                        {"tests_json": str(tests_json), "branches_dir": str(branches)}
                    )
                )
                yield ResultMessage()
                raise AssertionError("runner must stop after the terminal result")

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
                    seen_options["client_closed"] = True

            from claude_agent_sdk import create_sdk_mcp_server, tool
            fake_module = types.SimpleNamespace(
                create_sdk_mcp_server=create_sdk_mcp_server, tool=tool,
                ClaudeAgentOptions=FakeOptions,
                ClaudeSDKClient=FakeClient,
                HookMatcher=FakeHookMatcher,
                TextBlock=object,
                query=fake_query,
            )
            with (
                patch.dict("sys.modules", {"claude_agent_sdk": fake_module}),
                patch.dict(
                    "os.environ",
                    {
                        "ANTHROPIC_BASE_URL": "http://127.0.0.1:4003",
                        "LLM_BASE_URL": "http://127.0.0.1:4003/v1",
                    },
                ),
            ):
                result = run_claude_code_session(
                    prompt="Minimum active test target before adoption: 1",
                    cwd=repo,
                    log_path=log,
                    config=AgentConfig(
                        timeout_seconds=5,
                        max_turns=7,
                        tools=("Read", "Grep"),
                        tool_read_paths=("allowed.py",),
                    ),
                    manifest_path=manifest,
                )

        self.assertTrue(result.success)
        self.assertIsNone(result.error)
        sandbox_root = Path(seen_env["HOME"]).parent
        self.assertFalse(sandbox_root.is_relative_to(root))
        self.assertFalse(sandbox_root.exists())  # The SDK client closed first.
        self.assertEqual(seen_env["TMPDIR"], str(sandbox_root / "tmp"))
        self.assertEqual(seen_env["CARGO_HOME"], str(sandbox_root / "data" / "cargo"))
        self.assertEqual(seen_env["CLAUDE_CONFIG_DIR"], str(sandbox_root / "claude-config"))
        self.assertEqual(seen_env["PROGRAMGEN_EXECUTION_ROOT"], str(root))
        self.assertEqual(seen_env["GIT_CEILING_DIRECTORIES"], str(sandbox_root.parent))
        self.assertEqual(seen_options['cwd'], str(sandbox_root / 'session'))
        self.assertIn("context-1m-2025-08-07", seen_env["ANTHROPIC_CUSTOM_HEADERS"])
        self.assertEqual(seen_options["setting_sources"], [])
        self.assertEqual(seen_options["tools"], [])
        self.assertEqual(seen_options["allowed_tools"], ["mcp__programgen__Read", "mcp__programgen__Grep"])
        self.assertEqual(seen_options["max_turns"], 7)
        self.assertIn("programgen", seen_options["mcp_servers"])
        invocation_settings = json.loads(str(seen_options["settings"]))
        self.assertEqual(
            invocation_settings["env"],
            {
                "ANTHROPIC_BASE_URL": "http://127.0.0.1:4003",
                "LLM_BASE_URL": "http://127.0.0.1:4003/v1",
            },
        )

    def test_test_stage_retries_with_validator_feedback_when_active_count_is_too_low(
        self,
    ):
        self._check_test_stage_validator_feedback()

    def test_budget_max_turns_artifacts_still_validate_and_retry(self):
        self._check_test_stage_validator_feedback(
            "direct Messages agent reached max_turns=80"
        )

    def test_budget_timeout_artifacts_still_validate_and_retry(self):
        self._check_test_stage_validator_feedback(
            "direct Messages session timed out after 5400s"
        )

    def _check_test_stage_validator_feedback(
        self,
        error=None,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = StageState(root / "state")
            gold = self._gold(root)
            build = ReferenceBuild(gold, "0" * 64, "echo build", "tool")
            config_path = root / "programgen.toml"
            config_path.write_text(
                "[tests]\n"
                "sdk_health_check = false\n"
                "min_coverage_categories = 1\n"
                "max_iters = 2\n"
                "\n[agent_backend]\n"
                'mode = "local"\n'
                f"local_repo_path = {json.dumps(str(root))}\n"
                'mount_repo_path = "/workspace/Program-gen"\n'
            )
            config = load_create_config(
                repo="owner/repo", config_path=config_path, min_tests=2
            )
            seen_prompts: list[str] = []
            validate_calls: list[Path] = []

            def fake_agent(*, prompt, cwd, log_path, config, manifest_path):
                seen_prompts.append(prompt)
                attempt_number = len(seen_prompts)
                branch_name = f"attempt_{attempt_number}"
                self._write_attempt_artifacts(
                    root=root,
                    attempt_dir=manifest_path.parent,
                    branch_name=branch_name,
                    tests=[
                        ("test_one", "def test_one():\n    assert True"),
                        ("test_two", "def test_two():\n    assert True"),
                    ],
                    manifest_path=manifest_path,
                )
                return types.SimpleNamespace(
                    success=error is None,
                    output="",
                    manifest_path=manifest_path,
                    error=error,
                )

            def fake_validate(
                branches_dir,
                tests_json_path,
                gold,
                enabled,
                *,
                execution_env=None,
            ):
                self.assertIsNone(execution_env)
                validate_calls.append(tests_json_path)
                data = json.loads(tests_json_path.read_text())
                branch_name = next(iter(data["branches"]))
                tests = list(data["branches"][branch_name]["tests"])
                if len(validate_calls) == 1:
                    ignored = {
                        "name": tests[1],
                        "reasons": [{"id": "dummy_pass", "dummy": "constant-ok"}],
                    }
                    data["branches"][branch_name]["tests"] = tests[:1]
                    data["branches"][branch_name]["ignored_tests"] = [ignored]
                    tests_json_path.write_text(
                        json.dumps(data, indent=2, sort_keys=True)
                    )
                    report = {
                        "expected_tests": 2,
                        "active_tests": 1,
                        "ignored_tests": [ignored],
                        "gold_passed": True,
                        "dummy_failed": True,
                        "branch_publishable": True,
                    }
                else:
                    report = {
                        "expected_tests": 2,
                        "active_tests": 2,
                        "ignored_tests": [],
                        "gold_passed": True,
                        "dummy_failed": True,
                        "branch_publishable": True,
                    }
                return {
                    "enabled": True,
                    "gold_passed": True,
                    "dummy_failed": True,
                    "branch_publishable": True,
                    "branches": {branch_name: report},
                }

            with (
                patch(
                    "programgen.modes.reverse.tests.run_claude_code_session",
                    side_effect=fake_agent,
                ),
                patch(
                    "programgen.modes.reverse.tests.lint_branch_archives",
                    return_value={"pass_rate": 1.0, "total": 1, "passed": 1},
                ),
                patch(
                    "programgen.modes.reverse.tests._validate_branches",
                    side_effect=fake_validate,
                ),
            ):
                branches, tests_json, manifest = run_test_stage(
                    config=config,
                    state=state,
                    ref=self._ref(),
                    repo_path=root,
                    build=build,
                )
            attempt_1_exists = (branches / "attempt_1.tar.gz").exists()
            attempt_2_exists = (branches / "attempt_2.tar.gz").is_file()
            attempt_2_tests = json.loads(tests_json.read_text())["branches"][
                "attempt_2"
            ]["tests"]
            manifest_test_count = manifest["test_count"]
            manifest_training_eligible = manifest["training_eligible"]
            local_attempt_dir = str(
                state.root / "tests" / "agent_attempts" / "attempt_1"
            )

        self.assertEqual(len(seen_prompts), 2)
        self.assertIn(
            "Previous attempt 1 failed Program-Gen validation", seen_prompts[1]
        )
        self.assertIn("Active tests after Program-Gen validation: 1", seen_prompts[1])
        self.assertIn("Top validation reject reasons: dummy_pass=1", seen_prompts[1])
        self.assertIn("Previous attempt artifact workspace:", seen_prompts[1])
        self.assertIn(local_attempt_dir, seen_prompts[1])
        self.assertFalse(attempt_1_exists)
        self.assertTrue(attempt_2_exists)
        self.assertEqual(
            attempt_2_tests,
            ["eval.tests.test_cli.test_one", "eval.tests.test_cli.test_two"],
        )
        self.assertEqual(manifest_test_count, 2)
        self.assertTrue(manifest_training_eligible)

    def test_test_stage_passes_runner_failure_feedback_to_compact_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = StageState(root / "state")
            gold = self._gold(root)
            build = ReferenceBuild(gold, "0" * 64, "echo build", "tool")
            config_path = root / "programgen.toml"
            config_path.write_text(
                "[tests]\n"
                "sdk_health_check = false\n"
                "min_coverage_categories = 1\n"
                "max_iters = 2\n"
            )
            config = load_create_config(
                repo="owner/repo", config_path=config_path, min_tests=1
            )
            seen_prompts: list[str] = []

            def fake_agent(*, prompt, cwd, log_path, config, manifest_path):
                seen_prompts.append(prompt)
                if len(seen_prompts) == 1:
                    return types.SimpleNamespace(
                        success=False,
                        output="Prompt is too long",
                        manifest_path=manifest_path,
                        error="Prompt is too long",
                    )
                self._write_attempt_artifacts(
                    root=root,
                    attempt_dir=manifest_path.parent,
                    branch_name="attempt",
                    tests=[("test_one", "def test_one():\n    assert True")],
                    manifest_path=manifest_path,
                )
                return types.SimpleNamespace(
                    success=True, output="", manifest_path=manifest_path, error=None
                )

            with (
                patch(
                    "programgen.modes.reverse.tests.run_claude_code_session",
                    side_effect=fake_agent,
                ),
                patch(
                    "programgen.modes.reverse.tests.lint_branch_archives",
                    return_value={"pass_rate": 1.0, "total": 1, "passed": 1},
                ),
                patch(
                    "programgen.modes.reverse.tests._validate_branches",
                    return_value={
                        "enabled": True,
                        "gold_passed": True,
                        "dummy_failed": True,
                        "branch_publishable": True,
                        "branches": {},
                    },
                ),
            ):
                branches, _tests_json, manifest = run_test_stage(
                    config=config,
                    state=state,
                    ref=self._ref(),
                    repo_path=root,
                    build=build,
                )
            attempt_exists = (branches / "attempt.tar.gz").is_file()
            manifest_test_count = manifest["test_count"]
            manifest_training_eligible = manifest["training_eligible"]

        self.assertEqual(len(seen_prompts), 2)
        self.assertIn("Previous attempt 1 did not finish normally", seen_prompts[1])
        self.assertIn("Runner error: Prompt is too long", seen_prompts[1])
        self.assertIn("Program-Gen compact retry prompt", seen_prompts[1])
        self.assertLess(len(seen_prompts[1]), len(seen_prompts[0]))
        self.assertTrue(attempt_exists)
        self.assertEqual(manifest_test_count, 1)
        self.assertTrue(manifest_training_eligible)

    def test_test_stage_recovers_partial_agent_artifacts_without_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = StageState(root / "state")
            tests_dir = state.root / "tests"
            source_branches = tests_dir / "branches"
            source_branches.mkdir(parents=True)
            work = root / "partial-work"
            (work / "eval" / "tests").mkdir(parents=True)
            (work / "eval" / "run.sh").write_text(
                "python3 -m pytest eval/tests -q --junitxml=eval/results.xml\n"
            )
            (work / "eval" / "tests" / "test_cli.py").write_text(
                "def test_recovered():\n    assert True\n"
            )
            with tarfile.open(source_branches / "recovered.tar.gz", "w:gz") as tf:
                tf.add(work / "eval", arcname="eval")
            (tests_dir / "tests.json").write_text(
                json.dumps(
                    [
                        {
                            "branch": "recovered",
                            "file": "eval/tests/test_cli.py",
                            "test": "test_recovered",
                            "category": "help",
                        }
                    ]
                )
            )
            gold = self._gold(root)
            build = ReferenceBuild(gold, "0" * 64, "echo build", "tool")
            config_path = root / "programgen.toml"
            config_path.write_text(
                "[tests]\nmin_coverage_categories = 1\nvalidate_dummy = false\n"
            )
            config = load_create_config(
                repo="owner/repo",
                config_path=config_path,
                min_tests=1,
                no_agent=True,
                resume=True,
            )

            with (
                patch(
                    "programgen.modes.reverse.tests.lint_branch_archives",
                    return_value={"pass_rate": 1.0},
                ),
                patch(
                    "programgen.modes.reverse.tests._validate_branches",
                    return_value={
                        "enabled": True,
                        "gold_passed": True,
                        "dummy_failed": True,
                        "branch_publishable": True,
                        "branches": {},
                    },
                ),
            ):
                branches, tests_json, manifest = run_test_stage(
                    config=config,
                    state=state,
                    ref=self._ref(),
                    repo_path=root,
                    build=build,
                )
            recovered_exists = (branches / "recovered.tar.gz").is_file()
            recovered_tests = json.loads(tests_json.read_text())["branches"][
                "recovered"
            ]["tests"]
            recovered_partial = manifest["recovered_partial_agent_artifacts"]
            manifest_strategy = manifest["strategy"]
            manifest_test_count = manifest["test_count"]

        self.assertTrue(recovered_exists)
        self.assertEqual(
            recovered_tests,
            ["eval.tests.test_cli.test_recovered"],
        )
        self.assertTrue(recovered_partial)
        self.assertEqual(manifest_strategy, "agent")
        self.assertEqual(manifest_test_count, 1)

    def test_rejection_reason_preserves_validation_and_classifies_runner_errors(
        self,
    ) -> None:
        config = load_create_config(repo="owner/repo", min_tests=200)
        self.assertEqual(
            _agent_failure_rejection_reason("Prompt is too long"),
            "agent-test-generation-unavailable-or-low-quality: Prompt is too long",
        )
        self.assertEqual(
            _agent_failure_rejection_reason(
                "HTTP 403: User has been banned; model=claude-opus-4-6"
            ),
            "agent-test-generation-unavailable-or-low-quality: HTTP 403: User has been banned; model=claude-opus-4-6",
        )
        self.assertEqual(
            _test_generation_rejection_reason(
                config,
                {
                    "last_validation_rejection_reason": "agent-test-count-below-threshold",
                    "last_agent_error": "Prompt is too long",
                    "sdk_health_check": {"passed": True},
                    "test_count": 0,
                },
            ),
            "agent-test-count-below-threshold",
        )
        self.assertEqual(
            _test_generation_rejection_reason(
                config,
                {
                    "sdk_health_check": {
                        "passed": False,
                        "status_code": 400,
                        "error": "HTTP 400: prompt is too long: 167001 tokens > 167000 maximum",
                        "retryable_api_error": False,
                    },
                    "test_count": 0,
                },
            ),
            "agent-context-too-large: HTTP 400: prompt is too long: 167001 tokens > 167000 maximum",
        )

    def test_harbor_task_manifest_records_agent_provenance(self) -> None:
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
            public = {
                "provider": "example",
                "model": "example-model",
                "backend": "local",
                "runner": "direct-messages",
                "api_profile": "anthropic-messages",
            }
            provenance = {
                **public,
                "label": "private-deployment-label",
                "auth_scheme": "bearer",
                "base_url": "https://private-gateway.invalid/v1",
            }

            task_dir = run_harbor_stage(
                config=load_create_config(
                    repo="owner/repo",
                    output=root / "tasks",
                    min_tests=1,
                    no_agent=True,
                    force=True,
                ),
                state=state,
                ref=RepoRef(
                    "owner",
                    "repo",
                    "https://github.com/owner/repo.git",
                    None,
                    "abcdef0123456789",
                ),
                profile=ProjectProfile(language="go", build_system="go", docs=[docs]),
                build=ReferenceBuild(
                    exe, "0" * 64, "echo build", "repo", source="provided"
                ),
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
                    "dummy_validation": {"gold_passed": True, "dummy_failed": True},
                    "coverage": {"status": "smoke"},
                    "coverage_categories": [
                        "help",
                        "errors",
                        "file_io",
                        "format_conversion",
                    ],
                    "agent_provenance": provenance,
                },
                docs_manifest={
                    "included": [{"output": "README.md"}],
                    "leak_scan_pass": True,
                },
            )

            manifest = json.loads((task_dir / "task_manifest.json").read_text())

        self.assertEqual(manifest["generation"]["agent_provenance"], public)
        self.assertEqual(manifest["tests"]["agent_provenance"], public)
        serialized = json.dumps(manifest)
        self.assertNotIn("private-gateway.invalid", serialized)
        self.assertNotIn("private-deployment-label", serialized)
        self.assertNotIn(json.dumps(str(root))[1:-1], serialized)

    def test_empty_publishable_tests_preserve_agent_failure_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            branches = root / "branches"
            branches.mkdir()
            tests_json = root / "tests.json"
            tests_json.write_text(json.dumps({"branches": {}}, indent=2))
            config = load_create_config(repo="owner/repo")
            manifest = {
                "test_count": 0,
                "rejection_reason": "agent-authentication-failed: Not logged in · Please run /login",
            }

            with self.assertRaisesRegex(ValueError, "agent-authentication-failed"):
                _ensure_publishable_tests(
                    config=config,
                    branches_dir=branches,
                    tests_json_path=tests_json,
                    test_manifest=manifest,
                )

            manifest["rejection_reason"] = (
                "agent-test-generation-unavailable-or-low-quality: "
                "HTTP 403: User has been banned; model=claude-opus-4-6"
            )
            with self.assertRaisesRegex(ValueError, "User has been banned"):
                _ensure_publishable_tests(
                    config=config,
                    branches_dir=branches,
                    tests_json_path=tests_json,
                    test_manifest=manifest,
                )

    def test_test_stage_recovers_partial_artifacts_from_interrupted_attempt(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = StageState(root / "state")
            attempt_dir = state.root / "tests" / "agent_attempts" / "attempt_1"
            attempt_manifest = attempt_dir / "test_manifest.json"
            self._write_attempt_artifacts(
                root=root,
                attempt_dir=attempt_dir,
                branch_name="recovered",
                tests=[("test_recovered", "def test_recovered():\n    assert True")],
                manifest_path=attempt_manifest,
            )
            attempt_manifest.unlink()
            gold = self._gold(root)
            build = ReferenceBuild(gold, "0" * 64, "echo build", "tool")
            config_path = root / "programgen.toml"
            config_path.write_text(
                "[tests]\nmin_coverage_categories = 1\nvalidate_dummy = false\n"
            )
            config = load_create_config(
                repo="owner/repo",
                config_path=config_path,
                min_tests=1,
                no_agent=True,
                resume=True,
            )

            with (
                patch(
                    "programgen.modes.reverse.tests.lint_branch_archives",
                    return_value={"pass_rate": 1.0},
                ),
                patch(
                    "programgen.modes.reverse.tests._validate_branches",
                    return_value={
                        "enabled": True,
                        "gold_passed": True,
                        "dummy_failed": True,
                        "branch_publishable": True,
                        "branches": {},
                    },
                ),
            ):
                branches, tests_json, manifest = run_test_stage(
                    config=config,
                    state=state,
                    ref=self._ref(),
                    repo_path=root,
                    build=build,
                )

            self.assertTrue((branches / "recovered.tar.gz").is_file())
            self.assertEqual(manifest["strategy"], "agent")
            self.assertEqual(manifest["test_count"], 1)
            self.assertTrue(manifest["recovered_partial_agent_artifacts"])
            self.assertTrue(tests_json.is_file())


if __name__ == "__main__":
    unittest.main()
