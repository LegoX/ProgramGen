"""Controlled producer payloads for cross-process scheduler fault tests only."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from programgen.models import (
    BuildabilityResult, CreateConfig, ProduceConfig, ProjectProfile,
    PublishedTask, QualityDecision, RepoRef, StaticResult, buildability_result_to_record,
)
from programgen.execution import isolated_process_env
import programgen.production as production
from programgen.config import load_create_config
from certification import stub_certification

settings = json.loads(sys.stdin.read())
root = Path(settings['root'])


def build(candidate, **kwargs):
    work = kwargs['run_dir']
    production._append(root / 'builds.jsonl', {'repo': candidate['full_name'], 'work': str(work)})
    ref = RepoRef(candidate['owner'], candidate['name'], candidate['clone_url'], candidate['commit'], candidate['commit'])
    static = StaticResult(ref, work / 'repo', ProjectProfile(), {}, work)
    return {'buildability_results': {candidate['mode']: buildability_result_to_record(BuildabilityResult(static, candidate['mode'], 'passed'))}}


class Flow:
    def __init__(self, create, **kwargs):
        self.create = create
        self.work = kwargs['state_root'].parent

    def run_result(self):
        task = self.create.output / self.create.repo.replace('/', '__')
        task.mkdir(parents=True)
        (task / 'instruction.md').write_text('partially rendered')
        if settings.get('interrupt'):
            if settings.get('orphan'):
                self.work.mkdir(parents=True, exist_ok=True)
                workspace = Path(tempfile.mkdtemp(dir=root)) if settings.get('outside_workspace') else self.work
                child = subprocess.Popen(
                    [sys.executable, '-c', 'import time; time.sleep(60)'],
                    cwd=workspace, env=isolated_process_env(workspace),
                    start_new_session=True, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                # Each worker publishes its child without truncating another
                # worker's PID record when the controller interrupts both.
                pids = root / 'orphan-pids'
                pids.mkdir(exist_ok=True)
                (pids / str(child.pid)).touch()
            (root / 'ready').write_text(str(task))
            time.sleep(60)
        time.sleep(.2)
        for name in ('instruction.md', 'task.toml', 'quality_report.json', 'environment/Dockerfile', 'tests/test.sh', 'tests/grader.py', 'tests/tests.json', 'tests/test_patch.diff', 'solution/solve.sh', 'solution/golden.patch'):
            path = task / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('complete payload')
        return PublishedTask('forward', task, QualityDecision('accepted'))


production.build_candidate = build
production.CandidateFlow = Flow
production.certify_task = stub_certification
preset = load_create_config(repo='owner/fixture', config_path=Path(__file__).parents[2] / 'configs/forward.toml')
config = ProduceConfig(candidates=Path(settings['candidates']), output=Path(settings['output']), work_dir=root / 'work', promoted=root / 'journal.jsonl', workers=settings.get('workers', 2), create=preset)
print(json.dumps(production.produce_tasks(config)), flush=True)
