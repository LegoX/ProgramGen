"""Regressions for metadata shapes observed in real PB generation."""
import json

import pytest

from programgen.models import CreateConfig, ObservedCommand, TestConfig as ConfigTests
from programgen.modes.reverse.behavior_tests import write_smoke_branch
from programgen.modes.reverse.test_artifacts import (
    _adopt_agent_tests, _agent_tests_meet_gate, _agent_tests_summary, _count_tests,
)
from programgen.modes.reverse.tests import _agent_manifest_declared_test_count


def test_integer_declaration_is_diagnostic_and_cannot_satisfy_test_gate(tmp_path):
    source = tmp_path / 'agent'
    branches = source / 'branches'
    branches.mkdir(parents=True)
    catalog = source / 'tests.json'
    write_smoke_branch(branches_dir=branches, tests_json_path=catalog,
                       observations=[ObservedCommand('help', ['--help'], 0, 'usage\n', '')],
                       branch_name='help')
    manifest = source / 'test_manifest.json'
    # Real typeshare attempt_2 used an integer instead of test IDs.
    manifest.write_text(json.dumps({'generated_tests': 262, 'harvested_tests': [],
        'ignored_tests': [], 'flagged_tests': [], 'discarded_tests': [],
        'coverage_categories': ['help'], 'tests_json': str(catalog), 'branches_dir': str(branches)}))
    original = manifest.read_bytes()
    adopted = tmp_path / 'adopted'
    adopted.mkdir()
    summary = _adopt_agent_tests(manifest, adopted / 'branches', adopted / 'tests.json')
    assert summary is not None
    assert summary['generated_tests'] == []
    assert summary['generated_test_count'] == 262
    assert summary['agent_metadata_anomalies']['generated_tests'] == 262
    assert manifest.read_bytes() == original
    count = _count_tests(adopted / 'tests.json')
    assert count == 1
    config = CreateConfig(repo='owner/tool', tests=ConfigTests(min_tests=200, min_coverage_categories=1))
    assert not _agent_tests_meet_gate(config, {**summary,
        'test_generation_source': 'claude-code-sdk', 'sdk_health_check': {'passed': True},
        'test_count': count, 'assertion_lint': {'pass_rate': 1},
        'dummy_validation': {'gold_passed': True, 'dummy_failed': True, 'branch_publishable': True}})


def test_non_list_metadata_is_preserved_without_becoming_ids_or_categories():
    raw = {'generated_tests': None, 'harvested_tests': 12, 'ignored_tests': '3',
           'flagged_tests': 1, 'discarded_tests': {}, 'coverage_categories': 'abcdefgh',
           'fixture_manifest': {'included': 20, 'missing': None}, 'coverage': 90}
    summary = _agent_tests_summary(raw)
    for field in ['generated_tests', 'harvested_tests', 'ignored_tests', 'flagged_tests',
                  'discarded_tests', 'coverage_categories']:
        assert summary[field] == []
        assert summary['agent_metadata_anomalies'][field] == raw[field]
    assert summary['harvested_test_count'] == 12
    assert summary['ignored_test_count'] == 3
    assert summary['fixture_count'] == 0
    assert summary['fixture_manifest'] == {'included': [], 'missing': []}
    assert summary['coverage'] == {'status': 'unavailable'}


@pytest.mark.parametrize(('manifest', 'count'), [
    ({'test_count': 212}, 212),
    ({'generated_tests': ['one', 'two']}, 2),
    ({'generated_tests': 262}, 262),
    ({'generated_test_count': None, 'test_count': '210'}, 210),
    ({'generated_test_count': 'invalid', 'generated_tests': ['one']}, 1),
    ({'generated_test_count': 0, 'test_count': 212}, 0),
    ({'generated_test_count': -2, 'test_count': 212}, 212),
    ({'generated_test_count': True, 'generated_tests': None}, 0),
    ({'generated_tests': {'unverified': 262}}, 0),
])
def test_declared_count_fallback_is_typed_and_not_an_effective_count(manifest, count):
    assert _agent_manifest_declared_test_count(manifest) == count
