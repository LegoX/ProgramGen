import io
import json
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from programgen.agent.direct import (
    _post_messages,
    _read_message_stream,
    _response_payload,
    run_direct_session,
)


def sse(events):
    result = io.BytesIO(
        b"".join(
            (
                "event: "
                + e["type"]
                + "\r\ndata: "
                + json.dumps(e, ensure_ascii=False)
                + "\r\n\r\n"
            ).encode()
            for e in events
        )
    )
    result.headers = {"Content-Type": "text/event-stream; charset=utf-8"}
    return result


def events(stop="tool_use", partial='{"path":"out.json","content":"OK"}'):
    return [
        dict(
            type="message_start",
            message=dict(
                type="message",
                role="assistant",
                content=[],
                usage={"input_tokens": 10, "output_tokens": 1},
            ),
        ),
        dict(type="ping"),
        dict(
            type="content_block_start",
            index=0,
            content_block=dict(type="thinking", thinking="", signature=""),
        ),
        dict(
            type="content_block_delta",
            index=0,
            delta=dict(type="thinking_delta", thinking="\u601d\u8003"),
        ),
        dict(
            type="content_block_delta",
            index=0,
            delta=dict(type="signature_delta", signature="sig"),
        ),
        dict(type="content_block_stop", index=0),
        dict(
            type="content_block_start",
            index=1,
            content_block=dict(type="text", text=""),
        ),
        dict(type="content_block_stop", index=1),
        dict(
            type="content_block_start",
            index=2,
            content_block=dict(type="tool_use", name="Write", id="tool1", input={}),
        ),
        dict(
            type="content_block_delta",
            index=2,
            delta=dict(type="input_json_delta", partial_json=partial[:10]),
        ),
        dict(
            type="content_block_delta",
            index=2,
            delta=dict(type="input_json_delta", partial_json=partial[10:]),
        ),
        dict(type="content_block_stop", index=2),
        dict(
            type="message_delta",
            delta={"stop_reason": stop},
            usage={"output_tokens": 20},
        ),
        dict(type="message_stop"),
    ]


def test_stream_preserves_thinking_tools_and_cumulative_usage():
    response = _read_message_stream(sse(events()), time.monotonic() + 10)
    blocks, stop = _response_payload(response)
    assert stop == "tool_use"
    assert blocks[0] == dict(type="thinking", thinking="\u601d\u8003", signature="sig")
    assert blocks[1]["input"] == {"path": "out.json", "content": "OK"}
    assert response["usage"] == {"input_tokens": 10, "output_tokens": 20}


@pytest.mark.parametrize("cut", [1, 5, 10, 12, 13])
def test_disconnect_never_returns_partial_tools(cut):
    with pytest.raises(RuntimeError, match="before message_stop"):
        _read_message_stream(sse(events()[:cut]), time.monotonic() + 10)


def test_truncation_keeps_stop_reason_before_parsing_invalid_tool():
    response = _read_message_stream(
        sse(events("max_tokens", '{"path":')), time.monotonic() + 10
    )
    assert response["stop_reason"] == "max_tokens"
    with pytest.raises(ValueError):
        _read_message_stream(sse(events("tool_use", '{"path":')), time.monotonic() + 10)


def test_stream_error_is_not_success():
    source = events()[:10] + [
        dict(type="error", error={"message": "429 concurrency limit"})
    ]
    with pytest.raises(RuntimeError, match="429 concurrency limit"):
        _read_message_stream(sse(source), time.monotonic() + 10)


def test_deadline_is_bounded_even_with_pings():
    with pytest.raises(TimeoutError):
        _read_message_stream(sse(events()), time.monotonic() - 1)


def test_post_requests_stream_without_modifying_thinking_or_input():
    payload = {
        "model": "test",
        "messages": [],
        "thinking": {"type": "enabled", "budget_tokens": 1000},
    }
    with patch("urllib.request.urlopen", return_value=sse(events())) as opening:
        _post_messages(
            "https://example.test/v1/messages", {"x-api-key": "test"}, payload, 10
        )
    sent = json.loads(opening.call_args.args[0].data)
    assert sent == {**payload, "stream": True}
    assert "stream" not in payload


def test_disconnected_stream_does_not_write_file(tmp_path):
    config = SimpleNamespace(
        model="test",
        timeout_seconds=10,
        max_turns=2,
        api_base_url="https://example.test",
        api_key="test",
    )
    with patch("urllib.request.urlopen", return_value=sse(events()[:-1])):
        result = run_direct_session(
            prompt="write",
            cwd=tmp_path,
            log_path=tmp_path / "log.jsonl",
            config=config,
            tools=("Write",),
        )
    assert not result["success"]
    assert not (tmp_path / "out.json").exists()


def test_json_gateway_fallback():
    response = io.BytesIO(
        json.dumps(
            {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}
        ).encode()
    )
    response.headers = {"Content-Type": "application/json"}
    with patch("urllib.request.urlopen", return_value=response):
        assert (
            _post_messages("https://example.test", {}, {}, 10)["stop_reason"]
            == "end_turn"
        )
