import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from programgen.agent.direct import (
    _execute_tool,
    _task_workspace_roots,
    run_direct_session,
)


def layout(tmp_path):
    run = tmp_path / "reverse/0015"
    work = run / "work/owner__repo.1234567"
    repo = work / "repo"
    repo.mkdir(parents=True)
    artifacts = run / "programgen_state/owner__repo.1234567"
    manifest = artifacts / "tests/agent_attempts/attempt_1/test_manifest.json"
    manifest.parent.mkdir(parents=True)
    gold = work / "reference-build/out/executable"
    gold.parent.mkdir(parents=True)
    gold.write_text('#!/bin/sh\nprintf "gold-help\\n"\n')
    gold.chmod(0o755)
    return run, work, repo, artifacts, manifest, gold


def test_production_session_can_probe_gold_and_write_manifest(tmp_path):
    run, work, repo, artifacts, manifest, gold = layout(tmp_path)
    assert _task_workspace_roots(repo, manifest) == (work, artifacts)
    config = SimpleNamespace(
        model="test-model",
        timeout_seconds=10,
        max_turns=3,
        api_base_url="https://gateway.test",
        api_key="test",
        auth_scheme="x-api-key",
        auth_token_env=None,
    )
    responses = iter(
        [
            dict(
                content=[
                    dict(
                        type="tool_use",
                        id="1",
                        name="Bash",
                        input={"command": f"cd {gold.parent} && ./executable --help"},
                    ),
                    dict(
                        type="tool_use",
                        id="2",
                        name="LS",
                        input={"path": str(artifacts / "tests")},
                    ),
                ],
                stop_reason="tool_use",
            ),
            dict(
                content=[
                    dict(
                        type="tool_use",
                        id="3",
                        name="Write",
                        input={"path": str(manifest), "content": '{"ok":true}'},
                    )
                ],
                stop_reason="tool_use",
            ),
            dict(content=[dict(type="text", text="done")], stop_reason="end_turn"),
        ]
    )

    def respond(*args):
        messages = args[2]["messages"]
        if len(messages) > 1:
            tool_results = [
                m
                for m in messages
                if m["role"] == "user" and isinstance(m["content"], list)
            ]
            if tool_results:
                assert all(
                    not c.get("is_error") for m in tool_results for c in m["content"]
                )
                if len(tool_results) == 1:
                    assert "gold-help" in tool_results[0]["content"][0]["content"]
        return next(responses)

    with patch("programgen.agent.direct._post_messages", side_effect=respond):
        result = run_direct_session(
            prompt="Probe gold then write JSON",
            cwd=repo,
            manifest_path=manifest,
            log_path=artifacts / "test.jsonl",
            config=config,
            tools=("Bash", "LS", "Write"),
        )
    assert result["success"], result.get("error")
    assert json.loads(manifest.read_text()) == {"ok": True}
    assert (work / ".agent-tmp").is_dir()


@pytest.mark.parametrize(
    "target",
    [
        "work/other.7654321/secret",
        "programgen_state/other.7654321/secret",
        "promoted.jsonl",
    ],
)
def test_production_scope_does_not_grant_other_candidates_or_ledgers(tmp_path, target):
    run, work, repo, artifacts, manifest, gold = layout(tmp_path)
    forbidden = run / target
    forbidden.parent.mkdir(parents=True, exist_ok=True)
    forbidden.write_text("private")
    result, failed = _execute_tool(
        "Read",
        {"path": str(forbidden)},
        root=repo,
        allowed_roots=_task_workspace_roots(repo, manifest),
        read_paths=None,
        timeout_seconds=5,
    )
    assert failed and "outside the agent workspace" in result


def test_mismatched_candidate_manifest_does_not_widen_scope(tmp_path):
    run, work, repo, artifacts, manifest, gold = layout(tmp_path)
    other = run / "programgen_state/other.7654321/tests/manifest.json"
    other.parent.mkdir(parents=True)
    assert _task_workspace_roots(repo, other) == ()


def test_symlinked_artifact_root_does_not_widen_scope(tmp_path):
    run, work, repo, artifacts, manifest, gold = layout(tmp_path)
    external = tmp_path / "outside"
    external.mkdir()
    linked = run / "programgen_state/owner__linked.1234567"
    linked.symlink_to(external, target_is_directory=True)
    other_repo = run / "work/owner__linked.1234567/repo"
    other_repo.mkdir(parents=True)
    assert _task_workspace_roots(other_repo, linked / "manifest.json") == ()


def test_rejected_boundary_call_can_recover_without_executing_it(tmp_path):
    run, work, repo, artifacts, manifest, gold = layout(tmp_path)
    outside = tmp_path / "protected.txt"
    outside.write_text("preserved")
    config = SimpleNamespace(
        model="test-model",
        timeout_seconds=10,
        max_turns=3,
        api_base_url="https://gateway.test",
        api_key="test",
        auth_scheme="x-api-key",
        auth_token_env=None,
    )
    responses = iter(
        [
            dict(
                content=[
                    dict(
                        type="tool_use",
                        id="1",
                        name="Bash",
                        input={"command": f"rm {outside}"},
                    )
                ],
                stop_reason="tool_use",
            ),
            dict(
                content=[
                    dict(
                        type="tool_use",
                        id="2",
                        name="Write",
                        input={"path": str(manifest), "content": '{"ok":true}'},
                    )
                ],
                stop_reason="tool_use",
            ),
            dict(content=[dict(type="text", text="done")], stop_reason="end_turn"),
        ]
    )

    def respond(*args):
        if len(args[2]["messages"]) > 1:
            error = args[2]["messages"][2]["content"][0]
            assert (
                error["is_error"] and "rejected without execution" in error["content"]
            )
            assert "$TMPDIR" in error["content"]
            assert outside.read_text() == "preserved"
        return next(responses)

    with patch("programgen.agent.direct._post_messages", side_effect=respond):
        result = run_direct_session(
            prompt="write",
            cwd=repo,
            manifest_path=manifest,
            log_path=artifacts / "recovery.jsonl",
            config=config,
            tools=("Bash", "Write"),
        )
    assert result["success"] and json.loads(manifest.read_text()) == {"ok": True}
    assert outside.read_text() == "preserved"


def test_repeated_boundary_calls_still_hit_turn_limit(tmp_path):
    run, work, repo, artifacts, manifest, gold = layout(tmp_path)
    outside = tmp_path / "protected.txt"
    outside.write_text("preserved")
    config = SimpleNamespace(
        model="test-model",
        timeout_seconds=10,
        max_turns=2,
        api_base_url="https://gateway.test",
        api_key="test",
        auth_scheme="x-api-key",
        auth_token_env=None,
    )
    response = dict(
        content=[
            dict(
                type="tool_use", id="1", name="Bash", input={"command": f"rm {outside}"}
            )
        ],
        stop_reason="tool_use",
    )
    with patch("programgen.agent.direct._post_messages", return_value=response):
        result = run_direct_session(
            prompt="write",
            cwd=repo,
            manifest_path=manifest,
            log_path=artifacts / "limit.jsonl",
            config=config,
            tools=("Bash",),
        )
    assert not result["success"] and "max_turns=2" in result["error"]
    assert outside.read_text() == "preserved" and not manifest.exists()
