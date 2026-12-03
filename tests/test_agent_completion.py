"""Exercise artifact repair through the real direct tool loop and its fixed budget."""
import copy
import json

import pytest

from programgen.agent.client import generation_cost_scope, run_claude_code_session
from programgen.models import AgentConfig


PROMPT = 'Minimum active test target before adoption: 200'
IDS = [f'eval.tests.test_cli.test_{index}' for index in range(200)]


def reply(content=None):
    return {'content': content or [{'type': 'text', 'text': 'done'}],
            'stop_reason': 'tool_use' if content else 'end_turn',
            'usage': {'input_tokens': 3, 'output_tokens': 2}}


def write(name, content):
    return {'type': 'tool_use', 'id': name, 'name': 'Write',
            'input': {'path': name, 'content': json.dumps(content)}}


def run(root, *, max_turns=6, timeout=60, prompt=PROMPT):
    return run_claude_code_session(
        prompt=prompt, cwd=root, log_path=root/'agent.jsonl', manifest_path=root/'manifest.json',
        config=AgentConfig(model='test-model', api_base_url='https://gateway.test',
                           timeout_seconds=timeout, max_turns=max_turns, tools=('Write',)),
    )


@pytest.mark.parametrize('catalog,marker', [
    ({'branches': {'main': {'tests': 200}}}, '0 readable test entries'),
    ({'branches': {'main': {'file': 'test_cli.py', 'count': 200}}, 'tests': IDS}, '0 readable test entries'),
    ({'branches': {'main': {'tests': IDS[:48]}}}, '48 readable test entries'),
    ({'branches': {'main.tar': {'tests': IDS}}}, 'main.tar.tar.gz'),
])
def test_early_end_turn_repairs_original_artifacts_in_same_session(tmp_path, monkeypatch, catalog, marker):
    (tmp_path/'branches').mkdir()
    original_archive = tmp_path/'branches/main.tar.gz'
    original_archive.write_bytes(b'presence only; adoption still validates real archives')
    manifest = {'tests_json': 'tests.json', 'branches_dir': 'branches'}
    requests = []
    responses = iter([
        reply([write('tests.json', catalog), write('manifest.json', manifest)]),
        reply(),
        reply([write('tests.json', {'branches': {'main': {'tests': IDS}}})]),
        reply(),
    ])

    def post(_url, _headers, payload, timeout):
        requests.append(copy.deepcopy(payload))
        if len(requests) == 3:
            assert json.loads((tmp_path/'tests.json').read_text()) == catalog
            feedback = payload['messages'][-1]['content']
            assert marker in feedback and 'remaining session turns and time' in feedback
        return next(responses)

    monkeypatch.setattr('programgen.agent.direct._post_messages', post)
    with generation_cost_scope() as cost:
        result = run(tmp_path)
    assert result.success, result.error
    assert len(requests) == 4
    assert json.loads((tmp_path/'tests.json').read_text()) == {'branches': {'main': {'tests': IDS}}}
    assert original_archive.read_bytes() == b'presence only; adoption still validates real archives'
    rows = [json.loads(line) for line in (tmp_path/'agent.jsonl').read_text().splitlines()]
    rejected, = [row for row in rows if row['type'] == 'direct_completion_rejected']
    assert rejected['turn'] == 2 and rejected['remaining_turns'] == 4 and rejected['retrying'] is True
    assert rejected['feedback'] == requests[2]['messages'][-1]['content']
    assert [row['turn'] for row in rows if row['type'] == 'direct_assistant'] == [1, 2, 3, 4]
    summary = cost.summary()
    assert summary['sessions_attempted'] == summary['sessions_reported'] == 1
    assert summary['num_turns'] == 4 and summary['output_tokens'] == 8 and summary['input_tokens'] == 12


@pytest.mark.parametrize('max_turns', [1, 3])
def test_unrepaired_completion_cannot_reset_turn_budget(tmp_path, monkeypatch, max_turns):
    calls = []
    def post(*args):
        calls.append(copy.deepcopy(args[2]))
        return reply()
    monkeypatch.setattr('programgen.agent.direct._post_messages', post)
    result = run(tmp_path, max_turns=max_turns)
    assert not result.success and f'max_turns={max_turns}' in result.error
    assert len(calls) == max_turns and not (tmp_path/'manifest.json').exists()
    rows = [json.loads(line) for line in (tmp_path/'agent.jsonl').read_text().splitlines()]
    rejected = [row for row in rows if row['type'] == 'direct_completion_rejected']
    assert len(rejected) == max_turns and rejected[-1]['retrying'] is False


def test_unrepaired_completion_cannot_reset_deadline(tmp_path, monkeypatch):
    clock = [0]
    requests = []
    monkeypatch.setattr('programgen.agent.direct.time.monotonic', lambda: clock[0])
    def post(_url, _headers, payload, timeout):
        requests.append(timeout)
        clock[0] += 5
        return reply()
    monkeypatch.setattr('programgen.agent.direct._post_messages', post)
    result = run(tmp_path, max_turns=80, timeout=10)
    assert not result.success and 'timed out after 10s' in result.error
    assert requests == [10, 5] and not (tmp_path/'manifest.json').exists()
    rows = [json.loads(line) for line in (tmp_path/'agent.jsonl').read_text().splitlines()]
    assert rows[-1]['type'] == 'direct_completion_rejected'
    assert rows[-1]['remaining_seconds'] == 0 and rows[-1]['retrying'] is False


def test_non_pb_artifacts_do_not_enter_pb_completion_loop(tmp_path, monkeypatch):
    responses = iter([reply([write('manifest.json', {'records': {}})]), reply()])
    monkeypatch.setattr('programgen.agent.direct._post_messages', lambda *args: next(responses))
    result = run(tmp_path, prompt='Independent review; write records to manifest.json')
    assert result.success
    assert 'direct_completion_rejected' not in (tmp_path/'agent.jsonl').read_text()
