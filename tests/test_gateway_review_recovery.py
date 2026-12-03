"""Reproduce the fallback gateway's merged reads and transient SSE failure."""
import copy
import io
import json

import pytest

from programgen.agent import direct
from programgen.agent.completion import delivery_contract
from programgen.models import AgentConfig
from programgen.verification.semantics import _dependency_excerpts, _dependency_navigation


UNAVAILABLE = {"type": "new_api_error", "message":
    "The model service is temporarily unavailable. Please try again later. (request id: retained-request)"}
INCOMPLETE_STREAM = {"type": "new_api_error", "message":
    "The upstream stream ended before the response was complete. (request id: retained-request)"}


def stream(events):
    response = io.BytesIO(b"".join(("data: " + json.dumps(event) + "\n\n").encode() for event in events))
    response.headers = {"Content-Type": "text/event-stream"}
    return response


@pytest.mark.parametrize('detail', [UNAVAILABLE, INCOMPLETE_STREAM])
def test_transient_sse_retries_identical_request_without_exposing_partial_tools(tmp_path, monkeypatch, detail):
    requests, executed, clock = [], [], [0.0]
    start = {"type": "message_start", "message": {"type": "message", "role": "assistant",
             "content": [], "usage": {"input_tokens": 17, "output_tokens": 1}}}
    failed = [start, {"type": "content_block_start", "index": 0, "content_block": {
        "type": "tool_use", "id": "partial", "name": "Write", "input": {"path": "bad", "content": "bad"}}},
        {"type": "content_block_stop", "index": 0}, {"type": "error", "error": detail}]
    complete = [start, {"type": "content_block_start", "index": 0, "content_block": {
        "type": "text", "text": '{"ok":true}'}}, {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}},
        {"type": "message_stop"}]

    def opening(request, timeout):
        requests.append((request.data, dict(request.headers), timeout))
        clock[0] += 5
        return stream(failed if len(requests) == 1 else complete)

    monkeypatch.setattr(direct.urllib.request, "urlopen", opening)
    monkeypatch.setattr(direct.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(direct.time, "sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    monkeypatch.setattr(direct.random, "uniform", lambda *args: 1)
    monkeypatch.setattr(direct, "_execute_tool", lambda *args, **kwargs: executed.append(args))
    config = AgentConfig(model="same-model", api_base_url="https://example.test", api_key="test",
                         timeout_seconds=20, max_turns=4, tools=("Read",))
    with delivery_contract(lambda text: None if text == '{"ok":true}' else "missing",
                           instruction="Return JSON.", response_only=True):
        result = direct.run_direct_session(prompt="audit", cwd=tmp_path, log_path=tmp_path / "run.jsonl", config=config)
    assert result["success"] and result["turns_completed"] == 1
    assert requests[0][:2] == requests[1][:2]
    assert [row[2] for row in requests] == [20, 14]
    assert not executed and not (tmp_path / "bad").exists()
    assert result["records"][0]["type"] == "direct_transport_error"
    assert result["records"][0]["response_complete"] is False
    assert result["records"][1]["type"] == "direct_transport_recovered"
    assert result["records"][1]["errors"][0]["error"] == str(direct._MessagesStreamError(detail))
    assert result["usage"] == {"input_tokens": 34, "output_tokens": 4}


@pytest.mark.parametrize("budget,attempts", [(1, 1), (1000, 9)])
@pytest.mark.parametrize('detail', [UNAVAILABLE, INCOMPLETE_STREAM])
def test_transient_sse_keeps_original_retry_and_wall_limits(monkeypatch, budget, attempts, detail):
    calls, sleeps = [], []

    def failing(*args):
        calls.append(args)
        raise direct._MessagesStreamError(detail)

    monkeypatch.setattr(direct, "_request_messages_once", failing)
    monkeypatch.setattr(direct.time, "monotonic", lambda: 0)
    monkeypatch.setattr(direct.time, "sleep", sleeps.append)
    monkeypatch.setattr(direct.random, "uniform", lambda *args: 1)
    with pytest.raises(direct._MessagesStreamError) as error:
        direct._post_messages("https://example.test", {}, {}, budget)
    assert len(calls) == attempts and len(sleeps) == attempts - 1
    assert len(error.value.transport_errors) == attempts


@pytest.mark.parametrize('detail', [UNAVAILABLE, INCOMPLETE_STREAM])
def test_exhausted_gateway_retries_are_service_failures_not_quality_rejections(detail):
    from programgen.agent import raise_for_retryable_agent_failure, RetryableAgentInterruption
    from programgen.production import _failure_record

    error = 'direct Messages request failed: ' + str(direct._MessagesStreamError(detail))
    with pytest.raises(RetryableAgentInterruption) as caught:
        raise_for_retryable_agent_failure(error)
    record = _failure_record(caught.value)
    assert record['failure_kind'] == 'model-service-unavailable'
    assert record['retryable'] and not record['expected_rejection']


def test_insufficient_preflight_token_quota_is_an_operational_failure():
    from programgen.agent import raise_for_retryable_agent_failure, RetryableAgentInterruption
    from programgen.production import _failure_record

    error = ("direct Messages request failed: HTTP 403: "
             "{'error': {'type': 'new_api_error', 'message': 'token quota is not enough, "
             "token remain quota: <available>, need quota: <required>'}}")
    with pytest.raises(RetryableAgentInterruption) as caught:
        raise_for_retryable_agent_failure(error)
    result = _failure_record(caught.value)
    assert result['failure_kind'] == 'model-service-unavailable'
    assert not result['expected_rejection']


@pytest.mark.parametrize("detail", [
    {"type": "new_api_error", "message": "invalid API key"},
    {**UNAVAILABLE, "type": "permission_error"},
    {"type": "new_api_error", "message": "Account disabled; " + UNAVAILABLE["message"]},
])
def test_unavailable_exception_does_not_retry_denials(monkeypatch, detail):
    calls = []

    def failing(*args):
        calls.append(args)
        raise direct._MessagesStreamError(detail)

    monkeypatch.setattr(direct, "_request_messages_once", failing)
    with pytest.raises(direct._MessagesStreamError):
        direct._post_messages("https://example.test", {}, {}, 1000)
    assert len(calls) == 1


def test_merged_read_arguments_remain_unexecuted_and_recover_serially(tmp_path, monkeypatch):
    concatenated = '{"file_path":"one.py"}{"file_path":"two.py"}'
    requests, executed = [], []
    responses = iter([
        {"content": [{"type": "tool_use", "id": "merged", "name": "Read", "input": concatenated}], "stop_reason": "tool_use"},
        {"content": [{"type": "tool_use", "id": "single", "name": "Read", "input": {"file_path": "one.py"}}], "stop_reason": "tool_use"},
        {"content": [{"type": "text", "text": '{"ok":true}'}], "stop_reason": "end_turn"},
    ])

    def post(url, headers, payload, timeout):
        requests.append(copy.deepcopy(payload))
        return next(responses)

    def execute(name, arguments, **kwargs):
        executed.append((name, arguments))
        return "original source", False

    monkeypatch.setattr(direct, "_post_messages", post)
    monkeypatch.setattr(direct, "_execute_tool", execute)
    config = AgentConfig(model="same-model", api_base_url="https://example.test", api_key="test",
                         timeout_seconds=5400, max_turns=4, tools=("Read",))
    with delivery_contract(lambda text: None if '{"ok":true}' in text else "missing",
                           instruction="Return JSON.", response_only=True):
        result = direct.run_direct_session(prompt="audit", cwd=tmp_path, log_path=tmp_path / "run.jsonl", config=config)
    assert result["success"] and result["turns_completed"] == 3
    assert executed == [("Read", {"file_path": "one.py"})]
    assert result["records"][0]["response"]["content"][0]["input"] == concatenated
    assert "one tool call per response" in requests[1]["messages"][-1]["content"]
    assert requests[0]["tool_choice"] == requests[1]["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert requests[2]["tool_choice"] == {"type": "none"}


def test_helper_navigation_includes_referenced_constants_and_cycles_without_inference():
    source = ('USAGE_BODY = "four flags"\n'
              'UNRELATED = "unused"\n'
              'def assert_usage(output):\n    return matches(output)\n'
              'def matches(output):\n    return output == USAGE_BODY or assert_usage(output)\n')
    body = 'def test_usage():\n    assert assert_usage(run())\n'
    inventory = {"files": {"api/helpers.py": source, "other/helpers.py": source}}
    records = {"api/test_usage": {"branch": "api", "source_excerpts": [{"text": body}]}}
    locations = _dependency_navigation(inventory, records)
    assert {name for row in locations for name in row["names"]} == {"USAGE_BODY", "assert_usage", "matches"}
    assert all(row["path"] == "api/helpers.py" for row in locations)
    result = _dependency_excerpts({"records": records, "dependency_navigation": locations}, inventory)
    assert any(row["numbered_source"] == '1: USAGE_BODY = "four flags"\n' for row in result["excerpts"])
    assert not any("status" in row or "behavior" in row for row in result["excerpts"])
    bounded = _dependency_excerpts({"records": records, "dependency_navigation": locations}, inventory, byte_limit=1)
    assert not bounded["excerpts"] and len(bounded["omitted"]) == 3
