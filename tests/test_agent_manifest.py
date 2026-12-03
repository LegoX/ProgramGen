"""Malformed model catalogs must fail closed through normal and error exits."""
import json

import pytest

from programgen.agent.client import _agent_manifest_ready, run_claude_code_session
from programgen.models import AgentConfig


def catalog_files(tmp_path, catalog):
    tests = tmp_path/'tests.json'
    tests.write_text(json.dumps(catalog))
    branches = tmp_path/'branches'
    branches.mkdir(exist_ok=True)
    # Readiness checks presence only; adoption/consumer tests validate archives.
    (branches/'main.tar.gz').write_bytes(b'archive-presence-fixture')
    manifest = tmp_path/'manifest.json'
    manifest.write_text(json.dumps({'tests_json': str(tests), 'branches_dir': str(branches)}))
    return manifest


@pytest.mark.parametrize('invalid', [200, None, True, 'x'*200, {'test': 'id'}])
def test_direct_runner_rejects_malformed_branch_even_with_enough_valid_siblings(tmp_path, monkeypatch, invalid):
    manifest = tmp_path/'manifest.json'
    def run(**kwargs):
        catalog_files(tmp_path, {'branches': {
            'valid': {'tests': [f'eval.tests.test_cli.test_{i}' for i in range(200)]},
            'invalid': {'tests': invalid},
        }})
        return {'success': True, 'output': 'done'}
    monkeypatch.setattr('programgen.agent.direct.run_direct_session', run)
    result = run_claude_code_session(
        prompt='Minimum active test target before adoption: 200', cwd=tmp_path,
        log_path=tmp_path/'agent.jsonl', manifest_path=manifest,
        config=AgentConfig(model='declared-test-model', api_base_url='http://127.0.0.1:1'),
    )
    assert result.success is False
    assert 'missing or incomplete manifest' in result.error
    assert json.loads((tmp_path/'tests.json').read_text())['branches']['invalid']['tests'] == invalid


def test_malformed_catalog_does_not_mask_original_runner_failure(tmp_path, monkeypatch):
    manifest = tmp_path/'manifest.json'
    def run(**kwargs):
        catalog_files(tmp_path, {'branches': {'main': {'tests': 200}}})
        raise RuntimeError('transport disconnected')
    monkeypatch.setattr('programgen.agent.direct.run_direct_session', run)
    log = tmp_path/'agent.jsonl'
    result = run_claude_code_session(
        prompt='Minimum active test target before adoption: 200', cwd=tmp_path,
        log_path=log, manifest_path=manifest,
        config=AgentConfig(model='declared-test-model', api_base_url='http://127.0.0.1:1'),
    )
    assert result.success is False and result.error == 'transport disconnected'
    record = json.loads(log.read_text().splitlines()[-1])
    assert record['type'] == 'runner_error' and record['error'] == 'transport disconnected'


@pytest.mark.parametrize('shape', ['flat', 'tests', 'branches'])
def test_valid_catalog_retains_original_active_and_raw_targets(tmp_path, shape):
    def catalog(size):
        ids = [f'eval.tests.test_cli.test_{i}' for i in range(size)]
        return ids if shape == 'flat' else {'tests': ids} if shape == 'tests' else {'branches': {'main': {'tests': ids}}}
    manifest = catalog_files(tmp_path, catalog(199))
    assert not _agent_manifest_ready(manifest, tmp_path, None, 200, use_raw_target=False)
    catalog_files(tmp_path, catalog(200))
    assert _agent_manifest_ready(manifest, tmp_path, None, 200, use_raw_target=False)
    assert not _agent_manifest_ready(manifest, tmp_path, None, 200)
    catalog_files(tmp_path, catalog(280))
    assert _agent_manifest_ready(manifest, tmp_path, None, 200)


@pytest.mark.parametrize('incomplete', [20, {'file': 'eval/tests/test_cli.py', 'count': 11}])
def test_incomplete_branch_prevents_readiness_until_actual_catalog_repair(tmp_path, incomplete):
    catalog = {'branches': {'main': {'tests': [f'test_{i}' for i in range(200)]}, 'partial': incomplete}}
    manifest = catalog_files(tmp_path, catalog)
    assert not _agent_manifest_ready(manifest, tmp_path, None, 200, use_raw_target=False)
    catalog['branches']['partial'] = {'tests': ['eval.tests.test_cli.test_partial']}
    catalog_files(tmp_path, catalog)
    assert _agent_manifest_ready(manifest, tmp_path, None, 200, use_raw_target=False)


def test_top_level_tests_cannot_conceal_branch_summary(tmp_path):
    ids = [f'eval.tests.test_cli.test_{i}' for i in range(280)]
    catalog = {'branches': {'main': {'file': 'eval/tests/test_cli.py', 'count': len(ids)}},
               'tests': [{'branch': 'main', 'file': 'eval/tests/test_cli.py', 'test': key} for key in ids]}
    manifest = catalog_files(tmp_path, catalog)
    assert not _agent_manifest_ready(manifest, tmp_path, None, 200, use_raw_target=False)
    catalog['branches']['main']['tests'] = ids[:199]
    catalog_files(tmp_path, catalog)
    assert not _agent_manifest_ready(manifest, tmp_path, None, 200, use_raw_target=False)


@pytest.mark.parametrize('partial', [False, True])
@pytest.mark.parametrize('branches', [
    {'main': {'tests': 200}},
    [{'branch': 'main', 'tests': 200}],
    {'main': {'tests': ['eval.tests.test_cli.test_real']}, 'invalid': 'test-name'},
    {'main': {'file': 'eval/tests/test_cli.py', 'count': 11}},
])
def test_invalid_catalog_adoption_preserves_original_and_published_payload(tmp_path, partial, branches):
    from programgen.modes.reverse.test_artifacts import _adopt_agent_tests, _adopt_partial_agent_tests

    source = tmp_path/'source'
    source.mkdir()
    manifest = catalog_files(source, {'branches': branches})
    original = {path: path.read_bytes() for path in source.rglob('*') if path.is_file()}
    published_catalog = tmp_path/'published.json'
    published_catalog.write_text('original published catalog')
    published_branches = tmp_path/'published'
    published_branches.mkdir()
    sentinel = published_branches/'original.tar.gz'
    sentinel.write_bytes(b'original published archive')
    if partial:
        result = _adopt_partial_agent_tests(source, published_branches, published_catalog)
    else:
        result = _adopt_agent_tests(manifest, published_branches, published_catalog)
    assert result is None
    assert {path: path.read_bytes() for path in source.rglob('*') if path.is_file()} == original
    assert published_catalog.read_text() == 'original published catalog'
    assert list(published_branches.iterdir()) == [sentinel]
    assert sentinel.read_bytes() == b'original published archive'
