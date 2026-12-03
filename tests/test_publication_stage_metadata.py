"""Private timing records must not make an unchanged published task drift."""
import json

from programgen.execution.state import StageState
from programgen.modes.reverse.output import _stage_summary


def test_stage_summary_keeps_results_and_retains_private_timestamps(tmp_path):
    state = StageState(tmp_path / 'work')
    state.start('tests')
    state.finish('tests', {'test_count': 200, 'branches': ['core']})
    raw = state.path.read_bytes()
    before = _stage_summary(state)
    assert before == {'tests': {'status': 'completed', 'payload': {'test_count': 200, 'branches': ['core']}}}
    assert state.path.read_bytes() == raw
    data = json.loads(raw)
    assert data['stages']['tests']['started_at'] and data['stages']['tests']['finished_at']
    data['stages']['tests'].update(started_at='later start', finished_at='later finish')
    state.path.write_text(json.dumps(data))
    assert _stage_summary(state) == before
    assert json.loads(state.path.read_text())['stages']['tests']['finished_at'] == 'later finish'
