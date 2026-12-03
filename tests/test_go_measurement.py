"""Go event completeness and unchanged consumer scoring of exact root tests."""
import json

import pytest

from programgen.modes.forward.go_tests import summarize_events
from programgen.modes.forward.grader import score_test_run
from programgen.modes.forward.measurement import _parse_test_output
from programgen.modes.forward.output import _test_sh
from programgen.modes.forward.test_contracts import GoAdapter


def events():
    return [
        {'Package': 'a', 'Test': 'TestParent', 'Action': 'run'},
        {'Package': 'b', 'Test': 'TestParent', 'Action': 'run'},
        {'Package': 'a', 'Test': 'TestParent/child', 'Action': 'run'},
        {'Package': 'a', 'Test': 'TestParent/child', 'Action': 'pass'},
        {'Package': 'a', 'Test': 'TestParent', 'Action': 'pass'},
        {'Package': 'a', 'Test': 'TestSkip', 'Action': 'run'},
        {'Package': 'a', 'Test': 'TestSkip', 'Action': 'skip'},
        {'Package': 'b', 'Test': 'TestParent', 'Action': 'pass'},
        {'Package': 'a', 'Action': 'pass'},
        {'Package': 'b', 'Action': 'pass'},
        {'Package': 'empty', 'Action': 'output', 'Output': '? empty [no test files]\n'},
        {'Package': 'empty', 'Action': 'skip'},
    ]


def summarize(rows, rc=0):
    return summarize_events([json.dumps(row) for row in rows], rc)


def summary_line(result):
    return f"{result['passed']} passed, {result['failed']} failed, {result['errors']} errors\n"


def test_go_root_denominator_excludes_nested_skipped_and_empty_packages():
    result = summarize(events())
    assert result['complete'] and result['passed'] == 2 and result['failed'] == result['errors'] == 0
    assert result['skipped'] == result['nested_outcomes'] == 1
    assert set(result['top_level_outcomes']) == {'a::TestParent', 'b::TestParent', 'a::TestSkip'}
    text = summary_line(result)
    assert _parse_test_output(text, language='go') == {'passed': 2, 'total': 2, 'coverage': None}
    assert score_test_run(text, return_code=0, expected_count=2)['reward'] == 1
    larger = score_test_run(text, return_code=0, expected_count=3)
    assert larger['denominator'] == 3 and larger['reward'] == 2/3 and not larger['complete']


def test_go_failed_parent_is_counted_once_by_original_consumer():
    rows = events()
    for index in (3, 4, 8):
        rows[index]['Action'] = 'fail'
    result = summarize(rows, 1)
    assert result['complete'] and result['passed'] == result['failed'] == 1
    observed = score_test_run(summary_line(result), return_code=1, expected_count=2)
    assert observed['reward'] == .5 and observed['denominator'] == 2 and observed['failed'] == 1


@pytest.mark.parametrize('damage', [
    'missing-package-end', 'unfinished-test', 'duplicate-test', 'duplicate-outcome',
    'invalid-json', 'process-failed', 'testmain-failed', 'nested-failure-hidden', 'duplicate-package',
])
def test_go_incomplete_or_inconsistent_events_cannot_receive_success(damage):
    rows, rc = events(), 0
    if damage == 'missing-package-end':
        rows.pop(9)
    elif damage == 'unfinished-test':
        rows.pop(4)
    elif damage == 'duplicate-test':
        rows.insert(1, dict(rows[0]))
    elif damage == 'duplicate-outcome':
        rows.insert(5, dict(rows[4]))
    elif damage == 'invalid-json':
        rows.append('truncated event')
    elif damage == 'process-failed':
        rc = -9
    elif damage == 'testmain-failed':
        rows[8]['Action'], rc = 'fail', 1
    elif damage == 'nested-failure-hidden':
        rows[3]['Action'] = 'fail'
    else:
        rows.append(dict(rows[9]))
    lines = [json.dumps(row) for row in rows]
    if damage == 'invalid-json':
        lines[-1] = '{"Package":'
    result = summarize_events(lines, rc)
    assert not result['complete'] and result['passed'] == result['failed'] == 0 and result['errors'] == 1
    assert score_test_run(summary_line(result), return_code=2, expected_count=2)['reward'] == 0


def test_go_python_runner_does_not_trigger_python_package_install(tmp_path):
    command = GoAdapter().test_command_for_files(tmp_path, [])
    script = _test_sh(command, language='go')
    assert 'python-install-contract' not in script
    assert 'pip-install.log' not in script
    assert '[programgen-go]' in script
