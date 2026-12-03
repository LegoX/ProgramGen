"""A truncated review can finish inside its original budget without tool execution."""
import copy
import json

from programgen.agent.completion import delivery_contract
from programgen.agent.direct import run_direct_session
from programgen.models import AgentConfig
from programgen.modes.forward.document_review import _extract_critic_json, _critic_from_manifest


def config():
    return AgentConfig(model="custom-model", api_base_url="https://fixture.invalid", api_key="fixture-key",
                       timeout_seconds=120, max_turns=4)


def test_truncated_text_finishes_once_without_resetting_ceiling_or_deadline(tmp_path, monkeypatch):
    monkeypatch.setenv("PROGRAMGEN_DIRECT_MAX_TOKENS", "256")
    monkeypatch.setenv("PROGRAMGEN_DIRECT_MAX_TOKENS_CEILING", "256")
    requests = []
    clock = [0.0]
    monkeypatch.setattr("programgen.agent.direct.time.monotonic", lambda: clock[0])
    partial = 'MetaData{} needs clarification. {"issues":["Document mutation order"],"sufficient":false}\nAdditional analysis was interrupted.'
    def post(url, headers, payload, timeout):
        requests.append((copy.deepcopy(payload), timeout));clock[0] += 10
        if len(requests) == 1:
            return {"content": [{"type": "text", "text": partial}], "stop_reason": "max_tokens", "usage": {"output_tokens": 256}}
        assert payload["tool_choice"] == {"type": "none"}
        assert any(block.get("text") == partial for message in payload["messages"]
                   if isinstance(message["content"], list) for block in message["content"])
        return {"content": [{"type": "text", "text": '{"issues":[],"sufficient":true}'}], "stop_reason": "end_turn"}
    monkeypatch.setattr("programgen.agent.direct._post_messages", post)
    def validate(text):
        return None if _critic_from_manifest(_extract_critic_json(text)) is not None else "Return complete critic JSON"
    with delivery_contract(validate, response_only=True, instruction="Return critic JSON."):
        result = run_direct_session(prompt="Review source.", cwd=tmp_path, log_path=tmp_path / "run.jsonl",
                                    config=config(), tools=("Read",))
    assert result["success"] and len(requests) == 2
    assert [row[0]["max_tokens"] for row in requests] == [256, 256]
    assert requests[1][1] < requests[0][1]
    assert _extract_critic_json(result["output"])["sufficient"] is False
    assert result["records"][0]["response"]["content"][0]["text"] == partial


def test_truncated_tool_is_never_executed_or_converted_into_completion(tmp_path, monkeypatch):
    monkeypatch.setenv("PROGRAMGEN_DIRECT_MAX_TOKENS", "256")
    monkeypatch.setenv("PROGRAMGEN_DIRECT_MAX_TOKENS_CEILING", "256")
    calls = []
    def post(*args):
        calls.append(1)
        return {"content": [{"type": "text", "text": "partial"},
                            {"type": "tool_use", "id": "bad", "name": "Write", "input": {"file_path": "unsafe", "content": "bad"}}],
                "stop_reason": "max_tokens"}
    monkeypatch.setattr("programgen.agent.direct._post_messages", post)
    with delivery_contract(lambda text: None, response_only=True, instruction="Return JSON."):
        result = run_direct_session(prompt="Review.", cwd=tmp_path, log_path=tmp_path / "run.jsonl", config=config())
    assert not result["success"] and len(calls) == 1
    assert not (tmp_path / "unsafe").exists()


def test_repeated_truncation_has_only_one_final_delivery_attempt(tmp_path, monkeypatch):
    monkeypatch.setenv("PROGRAMGEN_DIRECT_MAX_TOKENS", "256")
    monkeypatch.setenv("PROGRAMGEN_DIRECT_MAX_TOKENS_CEILING", "256")
    calls = []
    def post(*args):
        calls.append(1)
        return {"content": [{"type": "text", "text": "still incomplete"}], "stop_reason": "max_tokens"}
    monkeypatch.setattr("programgen.agent.direct._post_messages", post)
    with delivery_contract(lambda text: "missing JSON", response_only=True, instruction="Return JSON."):
        result = run_direct_session(prompt="Review.", cwd=tmp_path, log_path=tmp_path / "run.jsonl", config=config())
    assert not result["success"] and len(calls) == 2


def test_nl_retries_share_the_original_wall_time(tmp_path, monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace
    import pytest
    from programgen.agent import RetryableAgentInterruption
    from programgen.modes.forward import document_review

    clock = [0.0]
    seen = []
    monkeypatch.setattr(document_review.time, "monotonic", lambda: clock[0])
    def session(**kwargs):
        seen.append(kwargs["config"].timeout_seconds)
        clock[0] += 60
        return SimpleNamespace(success=True, output="incomplete", error=None)
    monkeypatch.setattr(document_review.agent_runner, "run_agent_session", session)
    with pytest.raises(RetryableAgentInterruption, match="shared response budget exhausted"):
        document_review._run_json_agent_session(config=replace(config(), timeout_seconds=100),
            state=SimpleNamespace(logs_dir=tmp_path), repo_path=tmp_path, prompt="Review.",
            log_name="critic.jsonl", role="critic", extract=_extract_critic_json)
    assert seen == [100, 40]


def test_stream_exhausting_session_deadline_keeps_budget_failure_semantics(tmp_path, monkeypatch):
    from programgen.modes.reverse.tests import _agent_budget_exhausted

    clock = [0.0]
    monkeypatch.setattr("programgen.agent.direct.time.monotonic", lambda: clock[0])
    def post(*args):
        clock[0] = 120
        raise TimeoutError("direct Messages stream deadline exceeded")
    monkeypatch.setattr("programgen.agent.direct._post_messages", post)
    result = run_direct_session(prompt="Generate.", cwd=tmp_path, log_path=tmp_path / "run.jsonl", config=config())
    assert not result["success"] and _agent_budget_exhausted(result["error"])
    assert result["records"][-1]["cause"] == "direct Messages stream deadline exceeded"


def test_early_network_timeout_is_not_relabelled_as_artifact_budget_exhaustion(tmp_path, monkeypatch):
    from programgen.modes.reverse.tests import _agent_budget_exhausted

    monkeypatch.setattr("programgen.agent.direct.time.monotonic", lambda: 0.0)
    def post(*args):
        raise TimeoutError("socket idle timeout")
    monkeypatch.setattr("programgen.agent.direct._post_messages", post)
    result = run_direct_session(prompt="Generate.", cwd=tmp_path, log_path=tmp_path / "run.jsonl", config=config())
    assert not result["success"] and not _agent_budget_exhausted(result["error"])
