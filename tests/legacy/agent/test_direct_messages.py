from __future__ import annotations

import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from programgen.agent.client import generation_cost_scope, run_claude_code_session
from programgen.agent.direct import (
    _execute_tool,
    _response_payload,
    endpoint_url,
    run_direct_session,
)


class DirectMessagesTests(unittest.TestCase):
    def test_endpoint_normalization(self) -> None:
        self.assertEqual(
            endpoint_url("https://example.test"), "https://example.test/v1/messages"
        )
        self.assertEqual(
            endpoint_url("https://example.test/v1/"), "https://example.test/v1/messages"
        )
        self.assertEqual(
            endpoint_url("https://example.test/v1/messages"),
            "https://example.test/v1/messages",
        )

    def test_response_accepts_anthropic_and_openai_tool_shapes(self) -> None:
        blocks, stop = _response_payload(
            {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "x",
                        "name": "Write",
                        "input": {"content": "ok"},
                    }
                ],
                "stop_reason": "tool_use",
            }
        )
        self.assertEqual(stop, "tool_use")
        self.assertEqual(blocks[0]["name"], "Write")
        blocks, stop = _response_payload(
            {
                "choices": [
                    {
                        "message": {
                            "content": "done",
                            "tool_calls": [
                                {
                                    "id": "x",
                                    "function": {"name": "Read", "arguments": "{}"},
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ]
            }
        )
        self.assertEqual(stop, "tool_calls")
        self.assertEqual([b["type"] for b in blocks], ["text", "tool_use"])

    def test_response_accepts_reasoning_blocks_and_object_tool_arguments(self) -> None:
        blocks, stop = _response_payload(
            {
                "content": [
                    {"type": "thinking", "thinking": "inspect first"},
                    {
                        "type": "tool_use",
                        "id": "x",
                        "name": "Write",
                        "input": {"content": "ok"},
                    },
                ],
                "stop_reason": "tool_use",
            }
        )
        self.assertEqual(stop, "tool_use")
        self.assertEqual(blocks[0]["type"], "thinking")
        blocks, _ = _response_payload(
            {
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "id": "x",
                                    "function": {
                                        "name": "Write",
                                        "arguments": {"content": "ok"},
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        )
        self.assertEqual(blocks[0]["input"], {"content": "ok"})

    def test_malformed_response_and_tool_arguments_fail_closed(self) -> None:
        with self.assertRaises(ValueError):
            _response_payload({"content": []})
        with self.assertRaises(ValueError):
            _response_payload(
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "function": {
                                            "name": "Write",
                                            "arguments": "not-json",
                                        }
                                    }
                                ]
                            }
                        }
                    ]
                }
            )

    def test_write_read_and_scope_are_real(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            written, failed = _execute_tool(
                "Write",
                {"path": "result.txt", "content": "OK"},
                root=root,
                allowed_roots=(root,),
                read_paths=None,
                timeout_seconds=5,
            )
            self.assertFalse(failed)
            self.assertEqual((root / "result.txt").read_text(), "OK")
            read, failed = _execute_tool(
                "Read",
                {"file_path": "result.txt"},
                root=root,
                allowed_roots=(root,),
                read_paths=("other.py",),
                timeout_seconds=5,
            )
            self.assertTrue(failed)
            self.assertIn("limited", read)

    def test_bash_scope_rejects_workspace_escape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output, failed = _execute_tool(
                "Bash",
                {"command": "find /home -maxdepth 1 -type f"},
                root=root,
                allowed_roots=(root,),
                read_paths=None,
                timeout_seconds=5,
            )
            self.assertTrue(failed)
            self.assertIn("outside", output)
            output, failed = _execute_tool(
                "Bash",
                {"command": "cd ..; pwd"},
                root=root,
                allowed_roots=(root,),
                read_paths=None,
                timeout_seconds=5,
            )
            self.assertTrue(failed)
            self.assertIn("outside", output)

    def test_task_workspace_allows_gold_and_artifact_siblings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            task = Path(tmp) / "task"
            repo = task / "repo"
            tests = task / "tests" / "agent_attempts" / "attempt_1"
            repo.mkdir(parents=True)
            tests.mkdir(parents=True)
            gold = task / "reference-build" / "out" / "executable"
            gold.parent.mkdir(parents=True)
            gold.write_text("gold")
            allowed = f"cd {repo} && test -f {gold} && printf 'gold-ok'"
            output, failed = _execute_tool(
                "Bash",
                {"command": allowed},
                root=repo,
                allowed_roots=(repo, tests, task),
                read_paths=None,
                timeout_seconds=5,
            )
            self.assertFalse(failed)
            self.assertIn("gold-ok", output)
            output, failed = _execute_tool(
                "Bash",
                {"command": "cat /etc/passwd"},
                root=repo,
                allowed_roots=(repo, tests, task),
                read_paths=None,
                timeout_seconds=5,
            )
            self.assertTrue(failed)
            self.assertIn("outside", output)

    def test_task_workspace_maps_new_tmp_files_to_private_scratch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            task = Path(tmp) / "task-a"
            repo = task / "repo"
            repo.mkdir(parents=True)
            scratch = task / ".agent-tmp"
            outside = Path("/tmp/programgen-direct-new-scratch-proof")
            self.assertFalse(outside.exists())
            output, failed = _execute_tool(
                "Bash",
                {
                    "command": (
                        "printf private > /tmp/programgen-direct-new-scratch-proof "
                        "&& cat /tmp/programgen-direct-new-scratch-proof"
                    )
                },
                root=repo,
                allowed_roots=(repo, task),
                read_paths=None,
                timeout_seconds=5,
                scratch_root=scratch,
            )
            self.assertFalse(failed, output)
            self.assertIn("private", output)
            self.assertEqual(
                (scratch / "programgen-direct-new-scratch-proof").read_text(),
                "private",
            )
            self.assertFalse(outside.exists())

    def test_task_workspace_rejects_existing_or_nested_tmp_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            task = Path(tmp) / "task-a"
            repo = task / "repo"
            repo.mkdir(parents=True)
            scratch = task / ".agent-tmp"
            existing = Path("/tmp/programgen-direct-existing-proof")
            existing.write_text("foreign")
            try:
                for command in (
                    f"cat {existing}",
                    "cat /tmp/other-task/secret",
                    "cat /etc/passwd",
                ):
                    output, failed = _execute_tool(
                        "Bash",
                        {"command": command},
                        root=repo,
                        allowed_roots=(repo, task),
                        read_paths=None,
                        timeout_seconds=5,
                        scratch_root=scratch,
                    )
                    self.assertTrue(failed, command)
                    self.assertTrue("outside" in output or "No such file" in output, output)
                    self.assertNotIn("foreign", output)
            finally:
                existing.unlink(missing_ok=True)

    def test_task_workspace_maps_tmp_directory_itself(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            task = Path(tmp) / "task-a"
            repo = task / "repo"
            repo.mkdir(parents=True)
            scratch = task / ".agent-tmp"
            output, failed = _execute_tool(
                "Bash",
                {"command": "cd /tmp && printf local > marker && cat marker"},
                root=repo,
                allowed_roots=(repo, task),
                read_paths=None,
                timeout_seconds=5,
                scratch_root=scratch,
            )
            self.assertFalse(failed, output)
            self.assertIn("local", output)
            self.assertEqual((scratch / "marker").read_text(), "local")

    def test_task_scratch_is_not_shared_across_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            roots = []
            for name in ("task-a", "task-b"):
                task = Path(tmp) / name
                repo = task / "repo"
                repo.mkdir(parents=True)
                roots.append((task, repo))
            first_task, first_repo = roots[0]
            output, failed = _execute_tool(
                "Bash",
                {"command": "printf first > /tmp/session.out"},
                root=first_repo,
                allowed_roots=(first_repo, first_task),
                read_paths=None,
                timeout_seconds=5,
                scratch_root=first_task / ".agent-tmp",
            )
            self.assertFalse(failed, output)
            second_task, second_repo = roots[1]
            output, failed = _execute_tool(
                "Bash",
                {"command": "test ! -e /tmp/session.out"},
                root=second_repo,
                allowed_roots=(second_repo, second_task),
                read_paths=None,
                timeout_seconds=5,
                scratch_root=second_task / ".agent-tmp",
            )
            self.assertFalse(failed, output)
            self.assertFalse((second_task / ".agent-tmp" / "session.out").exists())

    def test_missing_manifest_gets_one_write_nudge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "artifact.json"
            config = types.SimpleNamespace(
                model="test-model",
                timeout_seconds=10,
                max_turns=3,
                api_base_url="https://gateway.test",
                api_key="key",
                auth_scheme="x-api-key",
                auth_token_env=None,
            )
            prompts: list[dict] = []
            responses = iter(
                [
                    {
                        "content": [{"type": "text", "text": "I will do that."}],
                        "stop_reason": "end_turn",
                    },
                    {
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "1",
                                "name": "Write",
                                "input": {
                                    "path": str(manifest),
                                    "content": '{"ok": true}',
                                },
                            }
                        ],
                        "stop_reason": "tool_use",
                    },
                    {
                        "content": [{"type": "text", "text": "done"}],
                        "stop_reason": "end_turn",
                    },
                ]
            )

            def fake_post(_url, _headers, payload, _timeout):
                prompts.append(payload)
                return next(responses)

            with patch("programgen.agent.direct._post_messages", side_effect=fake_post):
                result = run_direct_session(
                    prompt="write the artifact",
                    cwd=root,
                    log_path=root / "run.jsonl",
                    config=config,
                    manifest_path=manifest,
                    tools=("Write",),
                    max_turns=3,
                )
            self.assertTrue(result["success"])
            self.assertTrue(manifest.is_file())
            self.assertIn("required artifact", json.dumps(prompts[1]).lower())

    def test_session_runs_tools_and_preserves_manifest_contract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = types.SimpleNamespace(
                model="test-model",
                timeout_seconds=10,
                max_turns=3,
                api_base_url="https://gateway.test",
                api_key="key",
                auth_scheme="x-api-key",
                auth_token_env=None,
            )
            responses = iter(
                [
                    {
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "1",
                                "name": "Write",
                                "input": {"path": "result.txt", "content": "OK"},
                            }
                        ],
                        "stop_reason": "tool_use",
                    },
                    {
                        "content": [{"type": "text", "text": "done"}],
                        "stop_reason": "end_turn",
                    },
                ]
            )
            with patch(
                "programgen.agent.direct._post_messages",
                side_effect=lambda *args, **kwargs: next(responses),
            ):
                result = run_direct_session(
                    prompt="write",
                    cwd=root,
                    log_path=root / "run.jsonl",
                    config=config,
                    tools=("Write",),
                )
            self.assertTrue(result["success"])
            self.assertEqual((root / "result.txt").read_text(), "OK")
            self.assertEqual(result["output"], "done")
            self.assertTrue((root / "run.jsonl").is_file())

    def test_failed_tool_does_not_become_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = types.SimpleNamespace(
                model="test-model",
                timeout_seconds=10,
                max_turns=2,
                api_base_url="https://gateway.test",
                api_key="key",
                auth_scheme="x-api-key",
                auth_token_env=None,
            )
            responses = iter(
                [
                    {
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "1",
                                "name": "NoSuchTool",
                                "input": {},
                            }
                        ],
                        "stop_reason": "tool_use",
                    }
                ]
            )
            with patch(
                "programgen.agent.direct._post_messages",
                side_effect=lambda *args, **kwargs: next(responses),
            ):
                result = run_direct_session(
                    prompt="fail", cwd=root, log_path=root / "run.jsonl", config=config
                )
            self.assertFalse(result["success"])
            self.assertIn("tool", result["error"])

    def test_recoverable_shell_failure_is_returned_to_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = types.SimpleNamespace(
                model="test-model",
                timeout_seconds=10,
                max_turns=3,
                api_base_url="https://gateway.test",
                api_key="key",
                auth_scheme="x-api-key",
                auth_token_env=None,
            )
            responses = iter(
                [
                    {
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "1",
                                "name": "Bash",
                                "input": {"command": "false"},
                            }
                        ],
                        "stop_reason": "tool_use",
                    },
                    {
                        "content": [{"type": "text", "text": "recovered"}],
                        "stop_reason": "end_turn",
                    },
                ]
            )
            with patch(
                "programgen.agent.direct._post_messages",
                side_effect=lambda *args, **kwargs: next(responses),
            ):
                result = run_direct_session(
                    prompt="probe",
                    cwd=root,
                    log_path=root / "run.jsonl",
                    config=config,
                    tools=("Bash",),
                    max_turns=3,
                )
            self.assertTrue(result["success"])
            self.assertEqual(result["output"], "recovered")

    def test_shell_timeout_and_syntax_error_allow_artifact_recovery(self) -> None:
        for command, marker in (
            ("sleep 3", "timeout after"),
            ("echo '", "invalid shell command"),
        ):
            with self.subTest(command=command), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                manifest = root / "artifact.json"
                config = types.SimpleNamespace(
                    model="test-model",
                    timeout_seconds=10,
                    max_turns=3,
                    api_base_url="https://gateway.test",
                    api_key="key",
                    auth_scheme="x-api-key",
                    auth_token_env=None,
                )
                responses = iter(
                    [
                        {
                            "content": [
                                {
                                    "type": "tool_use",
                                    "id": "probe",
                                    "name": "Bash",
                                    "input": {"command": command, "timeout": 1},
                                }
                            ],
                            "stop_reason": "tool_use",
                        },
                        {
                            "content": [
                                {
                                    "type": "tool_use",
                                    "id": "write",
                                    "name": "Write",
                                    "input": {
                                        "path": str(manifest),
                                        "content": '{"recovered": true}',
                                    },
                                }
                            ],
                            "stop_reason": "tool_use",
                        },
                        {
                            "content": [{"type": "text", "text": "done"}],
                            "stop_reason": "end_turn",
                        },
                    ]
                )
                requests = []

                def respond(_url, _headers, payload, _timeout):
                    requests.append(json.loads(json.dumps(payload)))
                    return next(responses)

                with patch(
                    "programgen.agent.direct._post_messages", side_effect=respond
                ):
                    result = run_direct_session(
                        prompt="write artifact",
                        cwd=root,
                        log_path=root / "run.jsonl",
                        config=config,
                        manifest_path=manifest,
                        tools=("Bash", "Write"),
                        max_turns=3,
                    )
                self.assertTrue(result["success"], result)
                self.assertEqual(json.loads(manifest.read_text()), {"recovered": True})
                tool_result = requests[1]["messages"][-1]["content"][0]
                self.assertTrue(tool_result["is_error"])
                self.assertIn(marker, tool_result["content"])

    def test_cost_scope_records_one_session_for_multiple_direct_turns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = types.SimpleNamespace(
                model="custom-model",
                timeout_seconds=10,
                max_turns=3,
                api_base_url="https://gateway.test",
                api_key="key",
                auth_scheme="x-api-key",
                auth_token_env=None,
                backend="local",
                tools=("Write",),
                tool_read_paths=None,
            )
            responses = iter(
                [
                    {
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "1",
                                "name": "Write",
                                "input": {"path": "out.txt", "content": "ok"},
                            }
                        ],
                        "usage": {"input_tokens": 3, "output_tokens": 2},
                        "stop_reason": "tool_use",
                    },
                    {
                        "content": [{"type": "text", "text": "done"}],
                        "usage": {"input_tokens": 5, "output_tokens": 1},
                        "stop_reason": "end_turn",
                    },
                ]
            )
            with (
                patch(
                    "programgen.agent.direct._post_messages",
                    side_effect=lambda *args, **kwargs: next(responses),
                ),
                generation_cost_scope() as cost,
            ):
                result = run_claude_code_session(
                    prompt="write",
                    cwd=root,
                    log_path=root / "run.jsonl",
                    config=config,
                )
            self.assertTrue(result.success)
            summary = cost.summary()
            self.assertEqual(summary["sessions_attempted"], 1)
            self.assertEqual(summary["sessions_reported"], 1)
            self.assertEqual(summary["input_tokens"], 8)
            self.assertEqual(summary["output_tokens"], 3)
            self.assertEqual(summary["num_turns"], 2)
            self.assertEqual(summary["cost_source"], "unpriced_tokens")

    def test_bash_timeout_kills_process_group(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output, failed = _execute_tool(
                "Bash",
                {"command": "(sleep 30) & wait", "timeout": 1},
                root=root,
                allowed_roots=(root,),
                read_paths=None,
                timeout_seconds=1,
            )
            self.assertTrue(failed)
            self.assertIn("timeout", output)

    def test_bash_does_not_wait_for_detached_child_output_pipe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output, failed = _execute_tool(
                "Bash",
                {"command": "(sleep 30) & printf detached-done"},
                root=root,
                allowed_roots=(root,),
                read_paths=None,
                timeout_seconds=2,
            )
            self.assertFalse(failed, output)
            self.assertIn("detached-done", output)
