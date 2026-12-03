"""An incomplete semantic audit must not ask the generator to replace its tests."""
from pathlib import Path
from dataclasses import replace

import pytest

from programgen.agent import RetryableAgentInterruption
from programgen.execution.state import StageState
from programgen.models import CreateConfig
from programgen.modes.reverse.tests import _review_attempt


@pytest.fixture(autouse=True)
def isolate_review_error_handling(monkeypatch):
    # These tiny fixtures exercise errors from the actual review entry point.
    # The production source feasibility gate has separate real-archive tests.
    from programgen.modes.reverse import tests
    monkeypatch.setattr(tests, '_review_source_bound', lambda *args: None)


@pytest.mark.parametrize('error', [
    ValueError('semantic review remained invalid after three bounded submissions: missing citations'),
    RuntimeError('upstream service failed'),
    OSError('evidence input unavailable'),
    TimeoutError('unrelated operation timed out'),
])
def test_incomplete_reviews_propagate_without_fabricating_quality_scores(monkeypatch, tmp_path, error):
    from programgen.verification import semantics

    def review(**kwargs):
        raise error

    monkeypatch.setattr(semantics, 'review_test_suite', review)
    state = StageState(tmp_path/'state')
    args = (CreateConfig(repo='owner/repo'), state, Path('catalog'), Path('branches'), {})
    with pytest.raises(type(error)) as caught:
        _review_attempt(*args)
    assert caught.value is error
    assert not (state.logs_dir/'semantic-review-failures.jsonl').exists()


def test_actual_review_deadline_preserves_the_suite_without_calling_a_model(tmp_path, monkeypatch):
    from programgen.modes.reverse.behavior_tests import write_smoke_branch
    from programgen.models import ObservedCommand
    from programgen.verification import semantics

    branches, catalog = tmp_path/'branches', tmp_path/'tests.json'
    write_smoke_branch(branches_dir=branches, tests_json_path=catalog,
                       observations=[ObservedCommand('help', ['--help'], 0, 'usage', '')])
    config = CreateConfig(repo='owner/repo')
    config = replace(config, agent=replace(config.agent, timeout_seconds=0))
    monkeypatch.setattr(semantics.AgentRunner, 'run', lambda *a, **k: pytest.fail('no budget for a model call'))
    before = {str(p):p.read_bytes() for p in branches.glob('*.tar.gz')}
    state = StageState(tmp_path/'state')
    with pytest.raises(RetryableAgentInterruption, match='shared attempt budget') as caught:
        _review_attempt(config, state, catalog, branches, {})
    assert isinstance(caught.value.__cause__, TimeoutError)
    assert before == {str(p):p.read_bytes() for p in branches.glob('*.tar.gz')}
    assert not (state.logs_dir/'semantic-review-failures.jsonl').exists()


def test_completed_negative_review_remains_quality_feedback(tmp_path, monkeypatch):
    from programgen.verification import semantics

    report = {'passed':False,'effective_lower_bound':123,'errors':['insufficient distinct behaviors']}
    monkeypatch.setattr(semantics, 'review_test_suite', lambda **kwargs: report)
    assert _review_attempt(CreateConfig(repo='owner/repo'), StageState(tmp_path/'state'),
                           Path('catalog'), Path('branches'), {}) is report


def test_review_budget_has_a_resumable_generation_outcome():
    from programgen.production import _failure_record

    result = _failure_record(RetryableAgentInterruption('semantic review exhausted its shared attempt budget'))
    assert result['expected_rejection'] and result['retryable']
    assert result['failure_kind'] == 'generation-incomplete'
