import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

import pytest

from programgen.production import _recover_publication
from programgen.production import reap_resources
from programgen.execution import execution_workspace, isolated_process_env


def launch(root, candidates, output, **kwargs):
    worker = Path(__file__).parent / 'fixtures/production_worker.py'
    source = Path(__file__).parents[1] / 'src'
    proc = subprocess.Popen([sys.executable, str(worker)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env={**os.environ, 'PYTHONPATH': str(source)})
    proc.stdin.write(json.dumps({'root': str(root), 'candidates': str(candidates), 'output': str(output), **kwargs}))
    proc.stdin.close()
    proc.stdin = None
    return proc


def finish(proc):
    out, err = proc.communicate(timeout=30)
    assert proc.returncode == 0, err
    return json.loads(out)


def inventory(root, count=4):
    path = root / 'inputs.jsonl'
    path.write_text('\n'.join(json.dumps({'repo_key': f'owner/repo{i}', 'commit_sha': str(i) * 40, 'mode': 'forward'}) for i in range(count)))
    return path


def orphan_pids(root):
    directory = root / 'orphan-pids'
    return sorted(int(path.name) for path in directory.iterdir()) if directory.exists() else []


def test_two_processes_share_global_limit_and_deduplicate(tmp_path):
    path = inventory(tmp_path)
    output = tmp_path / 'output'
    first, second = [launch(tmp_path, path, output) for _ in range(2)]
    summaries = [finish(first), finish(second)]
    assert sum(s['promoted'] for s in summaries) == 4
    assert sum(s['skipped'] for s in summaries) == 4
    events = [json.loads(line) for line in (tmp_path / 'work/timeline.jsonl').read_text().splitlines()]
    active = peak = 0
    for event in events:
        active += 1 if event['event'] == 'start' else -1
        peak = max(peak, active)
        assert 0 <= active <= 2
    assert peak == 2 and active == 0


def test_killed_process_releases_lock_and_discards_partial_stage(tmp_path):
    path = inventory(tmp_path, 1)
    output = tmp_path / 'output'
    proc = launch(tmp_path, path, output, interrupt=True)
    try:
        deadline = time.monotonic() + 10
        while not (tmp_path / 'ready').exists():
            assert proc.poll() is None
            assert time.monotonic() < deadline
            time.sleep(.01)
        stage = Path((tmp_path / 'ready').read_text()).parents[1]
        assert stage.name.startswith('.')
        assert not list(output.glob('forward/*/.publication.json'))
        proc.kill()
        proc.communicate(timeout=10)
        assert finish(launch(tmp_path, path, output))['promoted'] == 1
        assert not stage.exists()
        assert len(list(output.glob('forward/*/.publication.json'))) == 1
        assert finish(launch(tmp_path, path, output))['skipped'] == 1
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate(timeout=10)


def test_shared_work_directory_separates_output_namespaces(tmp_path):
    path = inventory(tmp_path, 1)
    processes = [launch(tmp_path, path, tmp_path / name) for name in ['one', 'two']]
    assert all(finish(proc)['promoted'] == 1 for proc in processes)
    builds = [json.loads(line) for line in (tmp_path / 'builds.jsonl').read_text().splitlines()]
    assert len({row['work'] for row in builds}) == 2


def test_worker_limit_can_change_between_idle_runs(tmp_path):
    path = inventory(tmp_path, 2)
    output = tmp_path / 'output'
    assert finish(launch(tmp_path, path, output, workers=1))['promoted'] == 2
    assert finish(launch(tmp_path, path, output, workers=3))['skipped'] == 2
    assert json.loads((output / '.slots/workers.json').read_text())['workers'] == 3
    inventory(tmp_path, 4)
    result = finish(launch(tmp_path, path, output, workers=1))
    assert result['promoted'] == result['skipped'] == 2
    assert json.loads((output / '.slots/workers.json').read_text())['workers'] == 1


def test_worker_limit_cannot_change_during_an_active_run(tmp_path):
    path = inventory(tmp_path, 1)
    output = tmp_path / 'output'
    active = launch(tmp_path, path, output, interrupt=True, workers=2)
    try:
        deadline = time.monotonic() + 10
        while not (tmp_path / 'ready').exists():
            assert active.poll() is None and time.monotonic() < deadline
            time.sleep(.01)
        # Use a different identity so the task lock does not wait for this run.
        other = tmp_path / 'other.jsonl'
        other.write_text(json.dumps({'repo': 'owner/other', 'commit': 'f' * 40, 'mode': 'forward'}))
        assert finish(launch(tmp_path, other, output, workers=1))['failed'] == 1
        assert active.poll() is None
        assert json.loads((output / '.slots/workers.json').read_text())['workers'] == 2
    finally:
        active.send_signal(signal.SIGINT)
        active.communicate(timeout=15)


@pytest.mark.parametrize('stale_index', [0, 1])
@pytest.mark.parametrize('outside_workspace', [False, True])
def test_resume_reaps_detached_tool_before_reusing_crashed_slot(tmp_path, stale_index, outside_workspace):
    path = inventory(tmp_path, 1)
    output = tmp_path / 'output'
    proc = launch(tmp_path, path, output, interrupt=True, orphan=True, outside_workspace=outside_workspace)
    unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], cwd=tmp_path)
    child = None
    try:
        deadline = time.monotonic() + 10
        while not (tmp_path / 'ready').exists():
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(.01)
        children = orphan_pids(tmp_path)
        assert len(children) == 1
        child = children[0]
        proc.kill()
        proc.communicate(timeout=10)
        if stale_index:
            (output / '.slots/0.owner.json').replace(output / '.slots/1.owner.json')
        assert Path(f'/proc/{child}/stat').read_text().split(') ')[1][0] != 'Z'
        assert finish(launch(tmp_path, path, output))['promoted'] == 1
        stat = Path(f'/proc/{child}/stat')
        assert not stat.exists() or stat.read_text().split(') ')[1][0] == 'Z'
        assert unrelated.poll() is None
    finally:
        for process in [proc, unrelated]:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=10)
        if child is not None:
            try:
                os.kill(child, 9)
            except ProcessLookupError:
                pass


def test_recovers_complete_task_after_interrupted_replacement(tmp_path):
    final = tmp_path / 'task'
    retired = tmp_path / '.task.retired'
    retired.mkdir()
    (retired / 'payload').write_text('previous complete task')
    stage = tmp_path / '.task.pending'
    stage.mkdir()
    (stage / 'payload').write_text('incomplete replacement')
    _recover_publication(final)
    assert (final / 'payload').read_text() == 'previous complete task'
    assert not retired.exists() and not stage.exists()


@pytest.mark.parametrize('interrupt_signal', [signal.SIGINT, signal.SIGTERM])
def test_interrupt_stops_dispatch_and_reaps_owned_children(tmp_path, interrupt_signal):
    inputs = inventory(tmp_path, 6)
    output = tmp_path / 'output'
    process = launch(tmp_path, inputs, output, interrupt=True, orphan=True)
    try:
        deadline = time.monotonic() + 10
        while not (tmp_path / 'ready').exists() or len(orphan_pids(tmp_path)) < 2:
            assert process.poll() is None and time.monotonic() < deadline
            time.sleep(.01)
        before = time.monotonic()
        process.send_signal(interrupt_signal)
        process.communicate(timeout=12)
        assert process.returncode != 0
        assert time.monotonic() - before < 10
        assert len((tmp_path / 'builds.jsonl').read_text().splitlines()) <= 2
        assert not list((output / '.slots').glob('*.owner.json'))
        children = orphan_pids(tmp_path)
        assert len(children) == 2
        for child in children:
            stat = Path(f'/proc/{child}/stat')
            assert not stat.exists() or stat.read_text().split(') ')[1][0] == 'Z'
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)


def test_reaps_tool_after_its_temporary_working_directory_is_deleted(tmp_path):
    owner, workspace = tmp_path / 'owner', tmp_path / 'temporary-validation'
    owner.mkdir()
    workspace.mkdir()
    ready = tmp_path / 'child-ready'
    code = 'from pathlib import Path;import time;Path(' + repr(str(ready)) + ').touch();time.sleep(60)'
    with execution_workspace(owner):
        proc = subprocess.Popen([sys.executable, '-c', code], cwd=workspace,
                                env=isolated_process_env(workspace), start_new_session=True)
    try:
        deadline = time.monotonic() + 10
        while not ready.exists():
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(.01)
        shutil.rmtree(workspace)
        assert proc.poll() is None
        reap_resources({'work': str(owner), 'docker_name': 'controlled-deleted-cwd-' + str(proc.pid)})
        assert proc.wait(timeout=5) == -9
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)
