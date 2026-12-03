from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import programgen.agent as agent_runner
import programgen.modes.forward.document_review as docs
import programgen.modes.forward.docs as writer
from programgen.agent import RetryableAgentInterruption
from programgen.agent.client import AgentRunResult
from programgen.execution.state import StageState
from programgen.models import CapabilityDoc, CreateConfig


def test_extract_json_accepts_control_characters_and_invalid_escapes():
    text = (
        "Here is the result:\n"
        '{"api_guide": "call f(x\\) on\nC:\\Users", "implementation_nodes": "ok"}'
    )
    data = docs._extract_json(text)
    assert data is not None
    assert data["api_guide"] == "call f(x\\) on\nC:\\Users"
    assert data["implementation_nodes"] == "ok"


def test_extract_json_keeps_valid_escapes_untouched():
    text = '{"a": "tab\\tquote\\" slash\\/ uni\\u00e9"}'
    assert docs._extract_json(text) == {"a": 'tab\tquote" slash/ uni\u00e9'}


def test_extract_json_returns_none_without_object():
    assert docs._extract_json("The artifact has been written.") is None
    assert docs._extract_json("[1, 2, 3]") is None


@pytest.mark.parametrize('trailing_decision', [False, True])
def test_critic_split_response_preserves_every_issue_and_veto(trailing_decision):
    first = {'issues': [{'id': 'cache-key', 'message': 'Only parameters belong in the cache key.',
                         'required_change': 'Document parameter names and seed handling.'}]}
    text = json.dumps(first) + '\n\n' + json.dumps({'issues': [], 'sufficient': trailing_decision})
    result = docs._extract_critic_json(text)
    assert result['sufficient'] is False
    assert result['issues'][0]['id'] == 'cache-key'
    assert result['issues'][0]['required_change'] == first['issues'][0]['required_change']


@pytest.mark.parametrize('data', [
    {'issues': [], 'sufficient': False}, {'issues': [], 'sufficient': 'false'},
    {'issues': [None], 'sufficient': True}, {'issues': [{}], 'sufficient': True},
])
def test_critic_unusable_decisions_cannot_authorize_acceptance_or_poison_resume(data):
    assert docs._critic_from_manifest(data) is None
    assert docs._extract_critic_json(json.dumps(data)) is None


def test_critic_resumes_unusable_cache_without_overwriting_original_log(tmp_path, monkeypatch):
    state = StageState(tmp_path / 'state')
    cap = CapabilityDoc(capability='cache', description='Dataset preparation', components=[])
    manifest = state.root / 'forward/critic_cache.json'
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"issues": [], "sufficient": false}')
    log = state.logs_dir / 'forward_critic_cache.jsonl'
    log.write_text('original rejected raw response')
    calls = []

    def session(**kwargs):
        calls.append(kwargs)
        kwargs['log_path'].write_text('new bounded attempt')
        return AgentRunResult(success=True, output='{"issues": ["Explain seed caching"], "sufficient": false}')

    monkeypatch.setattr(agent_runner, 'run_agent_session', session)
    result = docs._critic_agent(CreateConfig(repo='owner/project', resume=True), state, tmp_path, cap, 'draft', 'nodes', 'evidence')
    assert len(calls) == 1 and result['sufficient'] is False
    assert result['issues'][0]['message'] == 'Explain seed caching'
    assert [path.read_text() for path in state.logs_dir.glob('*.previous-*')] == ['original rejected raw response']


def _state(tmp_path: Path):
    logs = tmp_path / "logs"
    logs.mkdir()
    return SimpleNamespace(logs_dir=logs)


def test_json_session_retries_with_reminder(tmp_path, monkeypatch):
    calls = []

    def fake_session(*, prompt, cwd, log_path, config, manifest_path):
        calls.append((prompt, log_path.name))
        if len(calls) == 1:
            return AgentRunResult(success=True, output="I inspected the files.")
        return AgentRunResult(success=True, output='{"issues": [], "sufficient": true}')

    monkeypatch.setattr(agent_runner, "run_agent_session", fake_session)
    data = docs._run_json_agent_session(
        config=None,
        state=_state(tmp_path),
        repo_path=tmp_path,
        prompt="Review this.",
        log_name="forward_critic_x.jsonl",
        role="critic for x",
    )
    assert data == {"issues": [], "sufficient": True}
    assert [name for _, name in calls] == [
        "forward_critic_x.jsonl",
        "forward_critic_x_retry1.jsonl",
    ]
    assert calls[0][0] == "Review this."
    assert calls[1][0].startswith("Review this.")
    assert docs._JSON_SESSION_RETRY_NOTE in calls[1][0]


def test_json_session_gives_up_after_bounded_attempts(tmp_path, monkeypatch):
    calls = []

    def fake_session(*, prompt, cwd, log_path, config, manifest_path):
        calls.append(log_path.name)
        return AgentRunResult(success=True, output="still prose")

    monkeypatch.setattr(agent_runner, "run_agent_session", fake_session)
    with pytest.raises(
        RetryableAgentInterruption, match="no usable JSON response for repair for y"
    ):
        docs._run_json_agent_session(
            config=None,
            state=_state(tmp_path),
            repo_path=tmp_path,
            prompt="Repair this.",
            log_name="forward_cap_y_repair.jsonl",
            role="repair for y",
        )
    assert len(calls) == docs._JSON_SESSION_ATTEMPTS


def test_repair_retries_split_json_without_losing_the_api_guide(tmp_path, monkeypatch):
    from programgen.models import CreateConfig

    responses = iter([
        '{"api_guide": "corrected guidance"}\n{"implementation_nodes": "constraints"}',
        '{"api_guide": "corrected guidance", "implementation_nodes": "constraints"}',
    ])
    calls = []

    def session(**kwargs):
        calls.append(kwargs)
        return AgentRunResult(success=True, output=next(responses))

    monkeypatch.setattr(agent_runner, "run_agent_session", session)
    cap = SimpleNamespace(capability="token parsing", _components=[])
    prose, impl = docs._repair_capability_agent(
        CreateConfig(repo="example/project"), _state(tmp_path), tmp_path, cap,
        "original guidance", "original constraints", "evidence", [], log_suffix="repair",
    )
    assert (prose, impl) == ("corrected guidance", "constraints")
    assert len(calls) == 2
    assert calls[1]["log_path"].name.endswith("_retry1.jsonl")


def test_json_session_propagates_retryable_transport_failures(tmp_path, monkeypatch):
    calls = []

    def fake_session(*, prompt, cwd, log_path, config, manifest_path):
        calls.append(log_path.name)
        return AgentRunResult(
            success=False, output="", error="direct Messages request failed: HTTP 503"
        )

    def fail(result):
        raise RetryableAgentInterruption(result.error)

    monkeypatch.setattr(agent_runner, "run_agent_session", fake_session)
    monkeypatch.setattr(docs, "raise_for_retryable_agent_response", fail)
    with pytest.raises(RetryableAgentInterruption, match="HTTP 503"):
        docs._run_json_agent_session(
            config=None,
            state=_state(tmp_path),
            repo_path=tmp_path,
            prompt="Review this.",
            log_name="forward_critic_z.jsonl",
            role="critic for z",
        )
    assert calls == ["forward_critic_z.jsonl"]


def test_writer_repairs_extra_brace_preserves_content_and_still_runs_critic(tmp_path, monkeypatch):
    state = StageState(tmp_path / 'state')
    calls = []
    authored = {'api_guide': 'The complete API guide, including error cases.',
                'implementation_nodes': 'The complete implementation constraints.'}
    malformed = json.dumps(authored) + '\n}\n'
    config = CreateConfig(repo='owner/project')

    def session(**kwargs):
        calls.append(kwargs)
        name = kwargs['log_path'].name
        if '_critic' in name:
            return AgentRunResult(success=True, output='{"sufficient": true, "issues": []}')
        path = kwargs['manifest_path']
        if len(calls) == 1:
            path.write_text(malformed)
        else:
            assert path.read_text() == malformed
            assert 'JSON' in kwargs['prompt'] and str(path) in kwargs['prompt']
            path.write_text(json.dumps(authored))
        assert kwargs['config'] == config.agent
        return AgentRunResult(success=True, output='The artifact has been written.')

    monkeypatch.setattr(agent_runner, 'run_agent_session', session)
    cap = CapabilityDoc(capability='Run orchestration', description='Run iterations', components=[])
    writer._draft_critic_repair(config, state, tmp_path, cap, '', None)
    assert (cap.final, cap.draft) == (authored['api_guide'], authored['implementation_nodes'])
    assert json.loads(cap.critic_notes)['status'] == 'sufficient'
    assert len(calls) == 3
    assert calls[1]['log_path'].name.endswith('_retry1.jsonl')
    assert '_critic' in calls[-1]['log_path'].name
    snapshots = list(state.logs_dir.glob('*.rejected-manifest.*.txt'))
    assert [p.read_text() for p in snapshots] == [malformed]


@pytest.mark.parametrize('stale', [False, True])
def test_writer_retries_are_bounded_and_do_not_accept_stale_or_empty_content(tmp_path, monkeypatch, stale):
    state = StageState(tmp_path / 'state')
    manifest = tmp_path / 'cap.json'
    if stale:
        manifest.write_text('{"api_guide": "Old draft", "implementation_nodes": "Old constraints"}')
    calls = []

    def session(**kwargs):
        calls.append(kwargs['log_path'].name)
        if not stale:
            manifest.write_text('{"api_guide": "", "implementation_nodes": "constraints"}')
        return AgentRunResult(success=True, output='The artifact has been written.')

    monkeypatch.setattr(agent_runner, 'run_agent_session', session)
    with pytest.raises(RetryableAgentInterruption, match='no usable documentation'):
        writer._run_capability_session(CreateConfig(repo='owner/project'), state, tmp_path,
                                       manifest, 'Write the capability.', 'writer.jsonl')
    assert len(calls) == docs._JSON_SESSION_ATTEMPTS
    assert len(set(calls)) == len(calls)


def test_writer_transport_failure_propagates_without_json_retries(tmp_path, monkeypatch):
    calls = []

    def session(**kwargs):
        calls.append(kwargs)
        return AgentRunResult(success=False, output='', error='direct Messages request failed: HTTP 503: anthropic service unavailable')

    monkeypatch.setattr(agent_runner, 'run_agent_session', session)
    with pytest.raises(RetryableAgentInterruption, match='HTTP 503'):
        writer._run_capability_session(CreateConfig(repo='owner/project'), _state(tmp_path), tmp_path,
                                       tmp_path / 'cap.json', 'Write the capability.', 'writer.jsonl')
    assert len(calls) == 1
