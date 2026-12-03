"""SDK budget failures must retain their actual type in live and saved reports."""
import json

from programgen.agent.client import _logged_result_error, _message_to_record, _sdk_result_error, _sdk_exception_reason


def test_sdk_turn_limit_survives_serialization_and_log_replay(tmp_path):
    class ResultMessage:
        subtype = 'error_max_turns'
        is_error = True
        result = None
        error = None
        content = []
        num_turns = 41

    record = _message_to_record(ResultMessage())
    assert record['subtype'] == 'error_max_turns'
    expected = 'Claude Code result error: error_max_turns'
    assert _sdk_result_error(record) == expected
    path = tmp_path / 'sdk.jsonl'
    path.write_text(json.dumps(record) + '\n')
    assert _logged_result_error(path) == expected


def test_typed_sdk_failure_keeps_the_actionable_detail():
    result = _sdk_result_error({'is_error': True, 'subtype': 'error_during_execution',
                                'result': 'Token quota exhausted'})
    assert result == 'Claude Code result error: error_during_execution: Token quota exhausted'
    from programgen.agent.retry import _is_llm_api_backoff_failure_reason
    assert _is_llm_api_backoff_failure_reason(result)


def test_legacy_details_and_assistant_error_fallback_are_preserved(tmp_path):
    assert _sdk_result_error({'is_error': True, 'error': 'original error'}) == 'original error'
    assert _sdk_result_error({'is_error': False, 'subtype': 'success', 'result': 'done'}) is None
    assert _sdk_result_error({'is_error': True}) is None
    path = tmp_path / 'sdk.jsonl'
    path.write_text('\n'.join(json.dumps(row) for row in [
        {'type': 'AssistantMessage', 'error': 'authentication_error', 'content': [{'text': 'not logged in'}]},
        {'type': 'ResultMessage', 'is_error': True},
    ]))
    assert _logged_result_error(path) == 'not logged in'


def test_empty_deadline_exception_names_the_actual_budget():
    assert _sdk_exception_reason(TimeoutError(), 1) == 'Claude CLI timed out after 1s'
    assert _sdk_exception_reason(TimeoutError('stream idle for 3s'), 180) == 'stream idle for 3s'
    assert _sdk_exception_reason(RuntimeError(), 180) == 'RuntimeError'


def test_model_transport_errors_are_independent_of_gateway_address():
    from programgen.agent.retry import _is_llm_api_backoff_failure_reason as retryable
    for endpoint in ('https://gateway.example.invalid', 'http://198.51.100.7:4003'):
        for failure in ('HTTP 503: service unavailable', 'connection refused', 'readtimeout'):
            assert retryable(f'Direct Messages request failed: {failure} at {endpoint}')
            assert retryable(f'Model endpoint {failure} at {endpoint}')
            assert not retryable(f'Direct tool Bash failed: {failure} at {endpoint}')
    assert not retryable('pytest timeout while connecting to https://gateway.example.invalid')
    assert not retryable('connection refused at http://198.51.100.7:4003')
    assert not retryable('Claude CLI timed out after 5400s')
