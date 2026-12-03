"""Run actual PB serializers and publication validators through the producer."""
import hashlib
import json
import multiprocessing
from dataclasses import replace
from pathlib import Path

import pytest

from programgen.execution.state import StageState
from programgen.models import (
    BuildabilityResult, CreateConfig, ObservedCommand, ProduceConfig,
    ProjectProfile, PublishedTask, QualityDecision, ReferenceBuild, RepoRef,
    StaticResult, buildability_result_to_record,
)
from programgen.modes.base import EnvArtifacts, ReferenceArtifacts, SpecArtifacts
from programgen.modes.base import TestArtifacts as ArtifactTests
from programgen.modes.reverse.behavior_tests import write_smoke_branch
from programgen.modes.reverse.mode import ReverseMode
import programgen.production as production
from programgen.config import load_create_config
from fixtures.certification import stub_certification


@pytest.mark.parametrize('output_format', ['harbor', 'programbench-native', 'both'])
def test_actual_writers_publish_each_layout_and_recover_payloads(tmp_path, monkeypatch, output_format):
    monkeypatch.setenv('PROGRAMGEN_SKIP_TASK_TAGGING', '1')
    monkeypatch.setattr(production, 'certify_task', stub_certification)
    inputs = tmp_path / 'inventory.jsonl'
    inputs.write_text(json.dumps({'repo_key': 'owner/tool', 'commit_sha': 'a' * 40,
                                 'mode': 'reverse'}))
    gold = tmp_path / 'gold'
    gold.write_text('#!/bin/sh\necho controlled-publication-fixture\n')
    gold.chmod(0o755)
    branches = tmp_path / 'branches'
    branches.mkdir()
    catalog = tmp_path / 'tests.json'
    write_smoke_branch(branches_dir=branches, tests_json_path=catalog,
        observations=[ObservedCommand('help', ['--help'], 0, 'fixture usage\n', '')],
        branch_name='cli-help')
    calls = multiprocessing.get_context('fork').Value('i', 0)

    def build(candidate, **kwargs):
        ref = RepoRef(candidate['owner'], candidate['name'], candidate['clone_url'],
                      candidate['commit'], candidate['commit'], execution_scope=candidate['_execution_scope'])
        static = StaticResult(ref, tmp_path / 'repo', ProjectProfile(language='go'), {}, kwargs['run_dir'])
        return {'buildability_results': {'reverse': buildability_result_to_record(
            BuildabilityResult(static, 'reverse', 'passed'))}}

    class RenderFlow:
        def __init__(self, create, *, prepared_buildability, state_root):
            self.handler = ReverseMode(create, StageState(state_root), prepared_buildability.static.ref)
            self.static = prepared_buildability.static

        def run_result(self):
            with calls.get_lock():
                calls.value += 1
            reference = ReferenceArtifacts(self.static.repo_path, self.static.profile,
                ReferenceBuild(gold, hashlib.sha256(gold.read_bytes()).hexdigest(), 'fixture build', 'tool'))
            tests = ArtifactTests(branches_dir=branches, tests_json_path=catalog,
                                  test_manifest={'test_count': 1, 'branches': ['cli-help']})
            # Controlled serializer input, not an agent-generation acceptance.
            quality = {'recommended_for_training': True}
            task = self.handler.write_output(reference, tests, SpecArtifacts(assets_dir=tmp_path / 'assets'), EnvArtifacts(), quality)
            return PublishedTask('reverse', task, QualityDecision('accepted', report=quality))

    monkeypatch.setattr(production, 'build_candidate', build)
    monkeypatch.setattr(production, 'CandidateFlow', RenderFlow)
    config = ProduceConfig(candidates=inputs, output=tmp_path / 'output', work_dir=tmp_path / 'work',
                           promoted=tmp_path / 'journal.jsonl', workers=2,
                           create=replace(load_create_config(repo='owner/fixture', config_path=Path(__file__).parents[1] / 'configs/reverse.toml'), output_format=output_format))
    assert production.produce_tasks(config) == {'candidates': 1, 'promoted': 1, 'failed': 0, 'skipped': 0}
    receipt_path = next(config.output.glob('reverse/*/.publication.json'))
    receipt = json.loads(receipt_path.read_text())
    root = receipt_path.parent
    task = Path(receipt['result']['task_dir'])
    assert task.is_dir() and task.is_relative_to(root)
    assert production.produce_tasks(config)['skipped'] == 1
    assert calls.value == 1
    # Simulate commit succeeding immediately before the controller's ledger append.
    config.promoted.unlink()
    assert production.produce_tasks(config)['skipped'] == 1
    assert calls.value == 1
    recovered = [json.loads(line) for line in config.promoted.read_text().splitlines()]
    assert sum(item['status'] == 'promoted' for item in recovered) == 1
    payloads = []
    if output_format in {'harbor', 'both'}:
        harbor = next((root / 'harbor/programgen').iterdir())
        payloads.append(harbor / 'tests/branches/cli-help.tar.gz')
        assert json.loads((harbor / 'task_manifest.json').read_text())['task']['task_dir'] == str(harbor)
    if output_format in {'programbench-native', 'both'}:
        native = next((root / 'native/tasks').iterdir())
        payloads.append(root / 'native/blobs' / native.name / 'tests/cli-help.tar.gz')
        assert json.loads((native / 'task_manifest.json').read_text())['task']['task_dir'] == str(native)
    for payload in payloads:
        original = payload.read_bytes()
        payload.write_bytes(b'corrupt published archive')
        assert production.produce_tasks(config)['promoted'] == 1
        assert payload.read_bytes() == original
    assert production.produce_tasks(config)['skipped'] == 1
    assert calls.value == 1 + len(payloads)
    assert not list((config.output / 'reverse').glob('.*'))
