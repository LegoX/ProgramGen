"""Replay real post-P5 wire bytes plus adversarial framing and budget failures.

Provenance: private openlux-protocol-evidence.tar.gz, SHA256
d2e4223a8998c0fbcb2363112647a81019700a1aa8f3f6e0cce01f7976e13263.
The requests below go only to an in-process local HTTP server or a fake reader.
"""
import copy
import io
import json
from pathlib import Path
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from programgen.agent import direct
from programgen.models import AgentConfig


HEALTH_WIRE = b'''event: message_start
data: {"type":"message_start","message":{"type":"message","model":"example-model","usage":{"input_tokens":14,"cache_creation_input_tokens":0,"cache_read_input_tokens":0,"output_tokens":0},"role":"assistant","id":"message-health-stream-fixture","content":[]}}

event: content_block_stop
data: {"type":"content_block_stop","index":0}

event: message_delta
data: {"type":"message_delta","usage":{"input_tokens":14,"cache_creation_input_tokens":0,"cache_read_input_tokens":10,"output_tokens":7},"delta":{"stop_reason":"end_turn"}}

event: message_stop
data: {"type":"message_stop"}

event: content_block_start
data: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}

event: content_block_delta
data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"programgen-sdk-ok"}}

'''
TOOL_WIRE = (Path(__file__).parent / "fixtures/messages-tool.sse").read_bytes()
HEALTH_JSON = '{"id":"message-health-fixture","type":"message","role":"assistant","content":[{"type":"thinking","thinking":"The user asks to reply with exactly \\"programgen-s\u5f53\u524d\u4f4d\u7f6e-sdk-ok\\"? Let me re-read: \\"Reply with exactly: programgen-sdk-ok\\". So I should output exactly that."},{"type":"text","text":"programgen-sdk-ok"}],"stop_reason":"end_turn","model":"example-model","usage":{"input_tokens":40,"cache_creation_input_tokens":0,"cache_read_input_tokens":0,"output_tokens":48}}'.replace('\\\\"', '\\"').encode()
TOOL_JSON = b'{"id":"message-tool-fixture","type":"message","role":"assistant","content":[{"type":"tool_use","id":"call-tool-fixture","name":"Write","input":{"content":"programgen-wire-ok","path":"wire-test.txt"}}],"stop_reason":"tool_use","model":"example-model","usage":{"input_tokens":337,"cache_creation_input_tokens":0,"cache_read_input_tokens":256,"output_tokens":60}}'
FINAL_JSON = b'{"id":"message-final-fixture","type":"message","role":"assistant","content":[{"type":"text","text":"done"}],"stop_reason":"end_turn","model":"example-model","usage":{"input_tokens":440,"cache_creation_input_tokens":0,"cache_read_input_tokens":256,"output_tokens":2}}'


def response(raw, content_type="application/json", length=None):
    result = io.BytesIO(raw)
    result.headers = {"Content-Type": content_type, "Content-Length": str(len(raw) if length is None else length)}
    return result


def config(**overrides):
    return AgentConfig(**{**dict(model="example-model", api_key="test", api_base_url="https://example.test",
                                timeout_seconds=60, max_turns=2), **overrides})


@pytest.mark.parametrize("probe", ["health", "tool"])
def test_captured_wire_falls_back_to_complete_json_with_one_tool_execution(probe, tmp_path, monkeypatch):
    requests = []
    wire = HEALTH_WIRE if probe == "health" else TOOL_WIRE
    replies = [wire, HEALTH_JSON] if probe == "health" else [wire, TOOL_JSON, FINAL_JSON]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((payload, self.path, self.headers["x-litellm-routing-key"]))
            body = replies[len(requests) - 1]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if len(requests) == 1 else "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(direct.time, "sleep", lambda _: None)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        cfg = config(api_base_url=f"http://127.0.0.1:{server.server_port}")
        result = direct.run_direct_session(prompt="Reply with exactly: programgen-sdk-ok" if probe == "health" else "Write then reply",
            cwd=tmp_path, log_path=tmp_path / "run.jsonl", config=cfg, tools=() if probe == "health" else ("Write",),
            max_turns=1 if probe == "health" else 2)
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)
    assert result["success"] and result["turns_completed"] == len(replies) - 1
    assert result["output"] == ("programgen-sdk-ok" if probe == "health" else "done")
    assert len(requests) == len(replies)
    assert requests[0][0] == {**requests[1][0], "stream": True}
    assert all(row[0]["stream"] is False for row in requests[1:])
    assert all(row[1:] == requests[0][1:] for row in requests)
    failures = [row for row in result["records"] if row["type"] == "direct_transport_error"]
    assert len(failures) == 1 and failures[0]["response_complete"] is False
    assert failures[0]["response"]["content"] == []
    tools = [row for row in result["records"] if row["type"] == "direct_tool_result"]
    if probe == "tool":
        assert len(tools) == 1 and tools[0]["tool_use_id"] == json.loads(TOOL_JSON)["content"][0]["id"]
        assert (tmp_path / "wire-test.txt").read_text() == "programgen-wire-ok"
        assert result["usage"]["input_tokens"] == 98 + 337 + 440
        assert result["usage"]["output_tokens"] == 60 + 2
    else:
        assert not tools and result["usage"]["input_tokens"] == 14 + 40


@pytest.mark.parametrize("wire", [HEALTH_WIRE, TOOL_WIRE])
def test_captured_sse_is_rejected_without_reordering_or_exposing_tools(wire):
    with pytest.raises(direct._MessagesProtocolError, match="outside an open block") as failure:
        direct._read_message_stream(response(wire, "text/event-stream"), direct.time.monotonic() + 10)
    assert failure.value.streamed and not failure.value.response_complete
    assert not failure.value.response["content"]


@pytest.mark.parametrize("kind", ["thinking-only", "merged-tool-json"])
def test_complete_but_invalid_stream_uses_fresh_json_not_the_rejected_tool(kind, tmp_path, monkeypatch):
    block = ({"type": "thinking", "thinking": "unfinished"} if kind == "thinking-only" else
             {"type": "tool_use", "id": "rejected", "name": "Write", "input": '{"path":"bad"}{"content":"bad"}'})
    events = [{"type": "message_start", "message": {"content": [], "usage": {"input_tokens": 9}}},
              {"type": "content_block_start", "index": 0, "content_block": block},
              {"type": "content_block_stop", "index": 0},
              {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 11}},
              {"type": "message_stop"}]
    replies = iter([response(b"".join(("data: " + json.dumps(row) + "\n\n").encode() for row in events), "text/event-stream"),
                    response(HEALTH_JSON)])
    monkeypatch.setattr(direct.urllib.request, "urlopen", lambda *args, **kwargs: next(replies))
    monkeypatch.setattr(direct.time, "sleep", lambda _: None)
    result = direct.run_direct_session(prompt="health", cwd=tmp_path, log_path=tmp_path / "run.jsonl", config=config(), max_turns=1)
    assert result["success"] and result["turns_completed"] == 1
    assert result["usage"]["output_tokens"] == 11 + 48
    assert not (tmp_path / "bad").exists()
    assert not any(row["type"] == "direct_tool_result" for row in result["records"])


@pytest.mark.parametrize("damage", ["missing-stop", "string-input", "array-input", "concatenated-json", "incomplete-body", "ignored-stream-false"])
def test_json_fallback_never_executes_invalid_or_partial_tool(damage, tmp_path, monkeypatch):
    message = json.loads(TOOL_JSON)
    if damage == "missing-stop":
        message.pop("stop_reason")
    elif damage == "string-input":
        message["content"][0]["input"] = json.dumps(message["content"][0]["input"])
    elif damage == "array-input":
        message["content"][0]["input"] = [message["content"][0]["input"]]
    raw = json.dumps(message).encode()
    if damage == "concatenated-json":
        raw += raw
    clock, requests = [0.0], []

    def opening(request, timeout):
        requests.append(json.loads(request.data))
        if len(requests) == 1 or damage == "ignored-stream-false":
            return response(TOOL_WIRE, "text/event-stream")
        if damage == "incomplete-body":
            clock[0] = 59.5  # No time for a third request/backoff.
            return response(raw, length=len(raw) + 1)
        return response(raw)

    monkeypatch.setattr(direct.urllib.request, "urlopen", opening)
    monkeypatch.setattr(direct.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(direct.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr(direct.random, "uniform", lambda *args: 1)
    result = direct.run_direct_session(prompt="write", cwd=tmp_path, log_path=tmp_path / "run.jsonl", config=config())
    assert not result["success"] and len(requests) == 2
    assert not (tmp_path / "wire-test.txt").exists()
    assert not any(row["type"] == "direct_tool_result" for row in result["records"])


@pytest.mark.parametrize("budget,attempts", [(1, 1), (1000, 9)])
def test_fallback_shares_the_original_transport_attempt_and_wall_budget(budget, attempts, monkeypatch):
    clock, calls = [0.0], []

    def opening(request, timeout):
        calls.append((json.loads(request.data), timeout))
        if len(calls) == 1:
            return response(TOOL_WIRE, "text/event-stream")
        raise direct._MessagesHTTPError(503, "unavailable")

    monkeypatch.setattr(direct.urllib.request, "urlopen", opening)
    monkeypatch.setattr(direct.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(direct.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr(direct.random, "uniform", lambda *args: 1)
    payload = {"model": "same", "max_tokens": 8192, "messages": [{"role": "user", "content": "work"}]}
    original = copy.deepcopy(payload)
    with pytest.raises((direct._MessagesProtocolError, direct._MessagesHTTPError)) as failure:
        direct._post_messages("https://example.test/v1/messages", {}, payload, budget)
    assert len(calls) == len(failure.value.transport_errors) == attempts
    assert payload == original and calls[0][0] == {**original, "stream": True}
    assert all(row[0] == {**original, "stream": False} for row in calls[1:])
    assert clock[0] < budget


def test_json_reader_checks_shared_deadline_even_when_bytes_keep_arriving(monkeypatch):
    clock = [0.0]
    reader = response(TOOL_JSON)
    original = reader.read1

    def slow(size):
        clock[0] += 0.6
        return original(20)

    reader.read1 = slow
    monkeypatch.setattr(direct.time, "monotonic", lambda: clock[0])
    with pytest.raises(TimeoutError, match="JSON deadline") as failure:
        direct._read_message_json(reader, 1.0)
    assert len(failure.value.response["raw_body"]) == 40
    assert failure.value.response_complete is False


def test_json_content_length_eof_does_not_touch_the_closed_socket(monkeypatch):
    closed, timeouts = [False], []
    reader = response(HEALTH_JSON)
    original = reader.read1

    def reading(size):
        result = original(size)
        closed[0] = True
        return result

    def timeout(value):
        assert not closed[0]
        timeouts.append(value)

    reader.read1 = reading
    reader.isclosed = lambda: closed[0]
    reader.fp = SimpleNamespace(raw=SimpleNamespace(_sock=SimpleNamespace(settimeout=timeout)))
    assert direct._read_message_json(reader, direct.time.monotonic() + 10) == json.loads(HEALTH_JSON)
    assert len(timeouts) == 1
