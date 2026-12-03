"""Rejected recovery and later transcript writes must retain their original evidence."""
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import tarfile

import pytest

from programgen.config import load_create_config
from programgen.execution.state import StageState, sha256_file
from programgen.models import ReferenceBuild, RepoRef
from programgen.modes.reverse.test_artifacts import _snapshot_agent_test_evidence
from programgen.modes.reverse.tests import run_test_stage


def test_rejected_recovery_preserves_catalog_execution_and_interrupted_log(tmp_path, monkeypatch):
    state = StageState(tmp_path / 'state')
    attempt = state.root / 'tests/agent_attempts/attempt_1'
    branches = attempt / 'branches'
    branches.mkdir(parents=True)
    original_catalog = b'{"branches":{"behavior":{"tests":["eval.tests.test_output.test_output"]}}}\n'
    (attempt / 'tests.json').write_bytes(original_catalog)
    source = b'''import subprocess
def test_output():
    result = subprocess.run(["./executable"], capture_output=True, text=True)
    assert result.stdout == "original behavioral output\\n"
'''
    with tarfile.open(branches / 'behavior.tar.gz', 'w:gz') as archive:
        for name, raw in [('eval/run.sh', b'python3 -m pytest eval/tests -q --junitxml=eval/results.xml\n'),
                          ('eval/tests/test_output.py', source)]:
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            info.mode = 0o755 if name.endswith('.sh') else 0o644
            archive.addfile(info, io.BytesIO(raw))
    original_archive = (branches / 'behavior.tar.gz').read_bytes()
    log = state.logs_dir / 'test_agent_1.jsonl'
    original_log = b'{"type":"interrupted","partial":'
    log.write_bytes(original_log)
    log.chmod(0o640)
    (attempt / 'fixture-link').symlink_to('branches/behavior.tar.gz')
    gold = tmp_path / 'gold'
    gold.write_text('#!/bin/sh\nprintf "original behavioral output\\n"\n')
    gold.chmod(0o755)
    config = load_create_config(repo='owner/repo', no_agent=True, resume=True, min_tests=200)
    config = replace(config, tests=replace(config.tests, semantic_review=False))
    monkeypatch.setattr('programgen.modes.reverse.tests._write_debug_fallback_tests', lambda **kwargs: None)
    _, catalog, manifest = run_test_stage(
        config=config, state=state, ref=RepoRef('owner', 'repo', 'https://example.invalid/repo', None, 'a' * 40),
        repo_path=tmp_path, build=ReferenceBuild(gold, sha256_file(gold), 'provided', 'gold'),
    )
    assert manifest['test_count'] == 0 and manifest['training_eligible'] is False
    assert json.loads(catalog.read_text()) == {'branches': {}}
    snapshots = list((state.root / 'test-evidence-history').glob('*.json'))
    assert len(snapshots) >= 2
    recovered_execution = False
    for path in snapshots:
        lock = json.loads(path.read_text())
        archive_path = path.with_name(lock['archive'])
        assert sha256_file(archive_path) == lock['archive_sha256']
        with tarfile.open(archive_path) as archive:
            assert archive.extractfile('logs/test_agent_1.jsonl').read() == original_log
            assert archive.getmember('logs/test_agent_1.jsonl').mode == 0o640
            assert archive.extractfile('tests/agent_attempts/attempt_1/tests.json').read() == original_catalog
            assert archive.extractfile('tests/agent_attempts/attempt_1/branches/behavior.tar.gz').read() == original_archive
            assert archive.getmember('tests/agent_attempts/attempt_1/fixture-link').linkname == 'branches/behavior.tar.gz'
            if 'tests/tests.validation.json' in lock['files']:
                validation = json.load(archive.extractfile('tests/tests.validation.json'))
                branch = validation['branches']['behavior']
                assert branch['gold']['passed'] == branch['gold_rerun']['passed'] == 1
                assert all(row['passed'] == 0 for row in branch['dummies'].values())
                assert json.load(archive.extractfile('tests/tests.json'))['branches']['behavior']['tests'] == ['eval.tests.test_output.test_output']
                recovered_execution = True
    assert recovered_execution
    hashes = {path: sha256_file(path) for path in (state.root / 'test-evidence-history').iterdir()}
    log.write_text('new agent session, replacing the old transcript')
    _snapshot_agent_test_evidence(state)
    assert all(sha256_file(path) == digest for path, digest in hashes.items())


def test_snapshot_detects_source_change_before_authorizing_repair(tmp_path, monkeypatch):
    state = StageState(tmp_path / 'state')
    (state.root / 'tests').mkdir()
    source = state.root / 'tests/tests.json'
    source.write_text('original')
    original = tarfile.TarFile.addfile

    def changed(archive, info, stream=None):
        result = original(archive, info, stream)
        if info.name == 'tests/tests.json':
            source.write_text('concurrent mutation')
        return result

    monkeypatch.setattr(tarfile.TarFile, 'addfile', changed)
    with pytest.raises(ValueError, match='changed while being preserved'):
        _snapshot_agent_test_evidence(state)
    assert not list((state.root / 'test-evidence-history').glob('*.json'))
