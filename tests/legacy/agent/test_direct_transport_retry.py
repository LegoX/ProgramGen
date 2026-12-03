import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import pytest
from programgen.agent.direct import _MessagesHTTPError, _post_messages


DATABASE_BUSY = {
    "error": {
        "message": repr(
            json.dumps(
                {
                    "error": {
                        "type": "new_api_error",
                        "message": "database is locked (5) (SQLITE_BUSY)",
                    }
                }
            ).encode()
        ),
        "type": "None",
        "code": "403",
    }
}


def test_transient_errors_retry_same_payload_and_preserve_result():
    request = {
        "messages": [{"role": "user", "content": "work"}],
        "thinking": {"type": "enabled", "budget_tokens": 1000},
    }
    outcome = {"content": [{"type": "text", "text": "done"}], "stop_reason": "end_turn"}
    failures = [
        _MessagesHTTPError(429, "limit", "3"),
        _MessagesHTTPError(500, "connection error"),
        outcome,
    ]
    with (
        patch(
            "programgen.agent.direct._request_messages_once", side_effect=failures
        ) as call,
        patch("programgen.agent.direct.time.sleep") as sleep,
    ):
        result = _post_messages(
            "https://example.test", {"x-litellm-routing-key": "same"}, request, 100
        )
    assert result["transport_retries"] == 2
    assert result["content"] == outcome["content"]
    assert all(c.args[2] is request for c in call.call_args_list)
    assert all(
        c.args[1] == {"x-litellm-routing-key": "same"} for c in call.call_args_list
    )
    assert sleep.call_args_list[0].args[0] >= 3


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413, 422])
def test_permanent_http_errors_do_not_retry(status):
    with (
        patch(
            "programgen.agent.direct._request_messages_once",
            side_effect=_MessagesHTTPError(status, "permanent"),
        ) as call,
        patch("programgen.agent.direct.time.sleep") as sleep,
    ):
        with pytest.raises(_MessagesHTTPError):
            _post_messages("https://example.test", {}, {}, 100)
    assert call.call_count == 1
    sleep.assert_not_called()


@pytest.mark.parametrize("status,detail", [(500, "offline"), (403, DATABASE_BUSY)])
def test_retries_are_bounded(status, detail):
    with (
        patch(
            "programgen.agent.direct._request_messages_once",
            side_effect=_MessagesHTTPError(status, detail),
        ) as call,
        patch("programgen.agent.direct.time.sleep"),
    ):
        with pytest.raises(_MessagesHTTPError):
            _post_messages("https://example.test", {}, {}, 1000)
    assert call.call_count == 9


def test_retry_after_cannot_exceed_remaining_session_budget():
    with (
        patch(
            "programgen.agent.direct._request_messages_once",
            side_effect=_MessagesHTTPError(429, "limit", "120"),
        ) as call,
        patch("programgen.agent.direct.time.sleep") as sleep,
    ):
        with pytest.raises(_MessagesHTTPError):
            _post_messages("https://example.test", {}, {}, 10)
    assert call.call_count == 1
    sleep.assert_not_called()


def test_stream_disconnect_retries_without_exposing_partial_content():
    with (
        patch(
            "programgen.agent.direct._request_messages_once",
            side_effect=[
                RuntimeError(
                    "gateway Messages stream disconnected before message_stop"
                ),
                {"content": [{"type": "text", "text": "complete"}]},
            ],
        ),
        patch("programgen.agent.direct.time.sleep"),
    ):
        assert (
            _post_messages("https://example.test", {}, {}, 100)["transport_retries"]
            == 1
        )


def test_invalid_tool_json_is_not_retried_as_network_failure():
    with patch(
        "programgen.agent.direct._request_messages_once",
        side_effect=json.JSONDecodeError("invalid", "{", 0),
    ) as call:
        with pytest.raises(json.JSONDecodeError):
            _post_messages("https://example.test", {}, {}, 100)
    assert call.call_count == 1


@pytest.mark.parametrize(
    "error_status,error_body,backoff",
    [
        (524, {"error": {"message": "origin_response_timeout"}}, 120.0),
        (403, DATABASE_BUSY, 5.0),
    ],
)
def test_transient_http_errors_retry_same_request_after_backoff(
    monkeypatch, error_status, error_body, backoff
):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    requests = []
    outcome = {"content": [{"type": "text", "text": "done"}], "stop_reason": "end_turn"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            requests.append(
                (
                    json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                    self.headers.get("x-litellm-routing-key"),
                )
            )
            status = error_status if len(requests) == 1 else 200
            body = json.dumps(error_body if len(requests) == 1 else outcome).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    payload = {"messages": [{"role": "user", "content": "work"}]}
    try:
        with patch("programgen.agent.direct.time.sleep") as sleep:
            result = _post_messages(
                f"http://127.0.0.1:{server.server_port}/v1/messages",
                {"x-litellm-routing-key": "same"},
                payload,
                1000,
            )
        assert result["transport_retries"] == 1
        assert result["content"] == outcome["content"]
        assert requests == [({**payload, "stream": True}, "same")] * 2
        sleep.assert_called_once_with(backoff)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_origin_timeout_backoff_respects_session_budget():
    with (
        patch(
            "programgen.agent.direct._request_messages_once",
            side_effect=_MessagesHTTPError(524, "origin_response_timeout"),
        ) as call,
        patch("programgen.agent.direct.time.sleep") as sleep,
    ):
        with pytest.raises(_MessagesHTTPError):
            _post_messages("https://example.test", {}, {}, 100)
    assert call.call_count == 1
    sleep.assert_not_called()


def test_origin_timeout_honors_retry_after_header_and_retry_limit():
    failure = _MessagesHTTPError(524, "origin_response_timeout", "180")
    with (
        patch(
            "programgen.agent.direct._request_messages_once", side_effect=failure
        ) as call,
        patch("programgen.agent.direct.time.sleep") as sleep,
    ):
        with pytest.raises(_MessagesHTTPError):
            _post_messages("https://example.test", {}, {}, 10000)
    assert call.call_count == 9
    assert sleep.call_count == 8
    assert all(item.args == (180.0,) for item in sleep.call_args_list)


@pytest.mark.parametrize("status", [403, 500])
def test_database_busy_cannot_extend_session_deadline(status):
    failure = _MessagesHTTPError(status, DATABASE_BUSY)
    assert failure.retry_after == 5.0
    assert _MessagesHTTPError(status, DATABASE_BUSY, "17").retry_after == 17.0
    with (
        patch(
            "programgen.agent.direct._request_messages_once", side_effect=failure
        ) as call,
        patch("programgen.agent.direct.time.sleep") as sleep,
    ):
        with pytest.raises(_MessagesHTTPError):
            _post_messages("https://example.test", {}, {}, 4)
    assert call.call_count == 1
    sleep.assert_not_called()


@pytest.mark.parametrize(
    "detail",
    [
        {
            "error": {
                "type": "permission_error",
                "message": "database is locked (5) (SQLITE_BUSY)",
            }
        },
        {"error": {"type": "new_api_error", "message": "invalid API key"}},
        {
            "error": {
                "type": "new_api_error",
                "message": "permission denied; database is locked (5) (SQLITE_BUSY)",
            }
        },
        "__import__('os').system('exit 0')",
    ],
)
def test_database_error_exception_does_not_retry_access_denials_or_unparsed_bodies(
    detail,
):
    with (
        patch(
            "programgen.agent.direct._request_messages_once",
            side_effect=_MessagesHTTPError(403, detail),
        ) as call,
        patch("programgen.agent.direct.time.sleep") as sleep,
    ):
        with pytest.raises(_MessagesHTTPError):
            _post_messages("https://example.test", {}, {}, 100)
    assert call.call_count == 1
    sleep.assert_not_called()
