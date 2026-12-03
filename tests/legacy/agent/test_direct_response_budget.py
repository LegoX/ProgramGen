import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from programgen.agent.direct import run_direct_session


def config(**kwargs):
    return SimpleNamespace(
        model="test-model",
        timeout_seconds=10,
        max_turns=4,
        api_base_url="https://gateway.test",
        api_key="test",
        auth_scheme="x-api-key",
        auth_token_env=None,
        **kwargs,
    )


def test_truncated_partial_tool_is_retried_without_execution(tmp_path, monkeypatch):
    monkeypatch.setenv("PROGRAMGEN_DIRECT_MAX_TOKENS", "256")
    monkeypatch.setenv("PROGRAMGEN_DIRECT_MAX_TOKENS_CEILING", "512")
    target = tmp_path / "result.json"
    requests = []
    responses = iter(
        [
            dict(
                content=[
                    dict(
                        type="tool_use",
                        id="partial",
                        name="Write",
                        input={"path": str(target), "content": "BAD"},
                    )
                ],
                stop_reason="max_tokens",
                usage={"output_tokens": 256},
            ),
            dict(
                content=[
                    dict(
                        type="tool_use",
                        id="complete",
                        name="Write",
                        input={"path": str(target), "content": '{"ok":true}'},
                    )
                ],
                stop_reason="tool_use",
                usage={"output_tokens": 20},
            ),
            dict(
                content=[dict(type="text", text="done")],
                stop_reason="end_turn",
                usage={"output_tokens": 1},
            ),
        ]
    )

    def respond(*args):
        requests.append(json.loads(json.dumps(args[2])))
        if len(requests) == 2:
            assert not target.exists()
            assert requests[0]["messages"] == requests[1]["messages"]
        return next(responses)

    with patch("programgen.agent.direct._post_messages", side_effect=respond):
        result = run_direct_session(
            prompt="write",
            cwd=tmp_path,
            manifest_path=target,
            log_path=tmp_path / "run.jsonl",
            config=config(),
            tools=("Write",),
        )
    assert result["success"] and json.loads(target.read_text()) == {"ok": True}
    assert [r["max_tokens"] for r in requests] == [256, 512, 512]
    assert result["usage"]["output_tokens"] == 277
    assert result["records"][0]["type"] == "direct_truncated"


@pytest.mark.parametrize(
    "stop", ["max_tokens", "length", "model_context_window_exceeded"]
)
def test_exhausted_response_is_never_reported_as_success(tmp_path, monkeypatch, stop):
    monkeypatch.setenv("PROGRAMGEN_DIRECT_MAX_TOKENS", "256")
    monkeypatch.setenv("PROGRAMGEN_DIRECT_MAX_TOKENS_CEILING", "256")
    response = dict(
        content=[dict(type="thinking", thinking="incomplete")],
        stop_reason=stop,
        usage={"output_tokens": 256},
    )
    with patch("programgen.agent.direct._post_messages", return_value=response):
        result = run_direct_session(
            prompt="write",
            cwd=tmp_path,
            manifest_path=tmp_path / "missing.json",
            log_path=tmp_path / "run.jsonl",
            config=config(),
        )
    assert not result["success"] and ("exhausted" in result["error"])
    assert not (tmp_path / "missing.json").exists()


@pytest.mark.parametrize(
    "budget,expected",
    [
        (None, None),
        (0, {"type": "disabled"}),
        (1024, {"type": "enabled", "budget_tokens": 1024}),
    ],
)
def test_explicit_thinking_budget_reaches_messages_request(tmp_path, budget, expected):
    response = dict(content=[dict(type="text", text="done")], stop_reason="end_turn")
    with patch("programgen.agent.direct._post_messages", return_value=response) as post:
        result = run_direct_session(
            prompt="reply",
            cwd=tmp_path,
            log_path=tmp_path / "run.jsonl",
            config=config(thinking_budget_tokens=budget),
            tools=(),
        )
    assert result["success"]
    payload = post.call_args.args[2]
    assert payload.get("thinking") == expected
    if expected and budget:
        assert payload["max_tokens"] > budget
