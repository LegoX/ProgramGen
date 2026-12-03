"""Regressions for externally observable I/O and publication failures."""
import json
import base64
from pathlib import Path
import subprocess
import sys

import pytest

from programgen.config import load_create_config
from programgen.models import ProjectProfile
from programgen.modes.reverse.reference import build_script_for
from programgen.production import _record_promoted


@pytest.mark.parametrize('entry', ['module_func:sample:main', 'module:sample'])
def test_python_wrapper_preserves_binary_stdio_and_ignores_cwd(tmp_path, entry):
    reference, workspace = tmp_path / 'reference', tmp_path / 'workspace'
    reference.mkdir()
    workspace.mkdir()
    script = build_script_for(ProjectProfile(language='python', build_system='python'),
        binary='py:' + entry, repo_name='sample',
        runtime_manifest={'runtime': 'python', 'version': f'{sys.version_info.major}.{sys.version_info.minor}'})
    wrapper = script.split("cat > /out/executable <<'PYWRAP'\n", 1)[1].split('\nPYWRAP\n', 1)[0]
    executable = reference / 'executable'
    executable.write_text(wrapper)
    executable.chmod(0o755)
    source = reference / 'runtime/src'
    source.mkdir(parents=True)
    source.joinpath('sample.py').write_text('''import sys
def main():
    sys.stdout.buffer.write(sys.stdin.buffer.read())
    sys.stderr.write(repr(sys.argv[1:]))
    return 7
if __name__ == '__main__':
    raise SystemExit(main())
''')
    interpreter = reference / 'runtime/python/bin/python3'
    interpreter.parent.mkdir(parents=True)
    interpreter.symlink_to(sys.executable)
    workspace.joinpath('sample.py').write_text('raise RuntimeError("workspace shadow executed")')
    payload = b'\x00\xff\ninput\r\n'
    wrapped = subprocess.run([str(executable), 'two words', '--option'], cwd=workspace,
                             input=payload, capture_output=True, timeout=5)
    upstream = subprocess.run([sys.executable, str(source / 'sample.py'), 'two words', '--option'],
                              cwd=workspace, input=payload, capture_output=True, timeout=5)
    assert (wrapped.returncode, wrapped.stdout, wrapped.stderr) == (upstream.returncode, upstream.stdout, upstream.stderr)


@pytest.mark.parametrize('table,key,value', [
    ('produce', 'resume', '"false"'), ('tests', 'semantic_review', '"false"'),
    ('agent', 'timeout_seconds', '0'), ('agent', 'max_turns', '1.5'),
    ('produce', 'workers', 'true'), ('env', 'coverage_min', 'nan'),
    ('runtime', 'cpu_limit', '"-1"'), ('runtime', 'memory_limit', '"0Gi"'),
    ('runtime', 'memory_limit', '"4Mi"'), ('runtime', 'cpu_limit', '"0.000001"'),
])
def test_config_rejects_ambiguous_scalar_values(tmp_path, table, key, value):
    path = tmp_path / 'invalid.toml'
    path.write_text(f'[{table}]\n{key} = {value}\n')
    with pytest.raises(ValueError, match=table + '.' + key):
        load_create_config(repo='owner/repo', config_path=path)


def test_only_trusted_docker_driver_receives_connection_settings(tmp_path, monkeypatch):
    from programgen.execution import docker_controller_env, isolated_process_env
    monkeypatch.setenv('DOCKER_HOST', 'unix:///run/user/1000/docker.sock')
    monkeypatch.setenv('DOCKER_CONFIG', '/operator/docker-config')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'synthetic-key')
    monkeypatch.setenv('GITHUB_TOKEN', 'synthetic-token')
    driver, tool = docker_controller_env(tmp_path), isolated_process_env(tmp_path)
    assert driver['DOCKER_HOST'] == 'unix:///run/user/1000/docker.sock'
    assert driver['DOCKER_CONFIG'] == '/operator/docker-config'
    assert 'DOCKER_HOST' not in tool and 'DOCKER_CONFIG' not in tool
    assert all(key not in env for env in (driver, tool) for key in ('ANTHROPIC_API_KEY', 'GITHUB_TOKEN'))


def test_unactivated_installation_uses_its_own_python_for_tools(tmp_path, monkeypatch):
    from programgen.execution import isolated_process_env
    import os
    monkeypatch.setenv('PATH', '/usr/bin:/bin')
    env = isolated_process_env(tmp_path)
    assert env['PATH'].split(os.pathsep)[0] == str(Path(sys.executable).parent)
    explicit = isolated_process_env(tmp_path, {'PATH': '/declared/toolchain/bin'})
    assert explicit['PATH'] == '/declared/toolchain/bin'


def test_resource_validation_preserves_fractional_and_millicpu_units(tmp_path):
    path = tmp_path / 'resources.toml'
    path.write_text('[runtime]\ncpu_limit="500m"\nmemory_limit="1.5Gi"\n')
    config = load_create_config(repo='owner/repo', config_path=path)
    assert config.runtime.cpu_limit == '500m' and config.runtime.memory_limit == '1.5Gi'


def test_promoted_ledger_repair_is_idempotent_and_recovers_torn_tail(tmp_path):
    ledger = tmp_path / 'promoted.jsonl'
    record = {'identity': 'fixture', 'status': 'promoted', 'verification': {'digest': 'abc'}}
    _record_promoted(ledger, record)
    _record_promoted(ledger, record)
    with ledger.open('a') as stream:
        stream.write('{"partial')
    _record_promoted(ledger, record)
    assert [json.loads(line) for line in ledger.read_text().splitlines()] == [record]
    second = {**record, 'identity': 'second'}
    _record_promoted(ledger, second)
    assert [json.loads(line) for line in ledger.read_text().splitlines()] == [record, second]


def test_real_tool_isolation_hides_host_files_credentials_and_socket(tmp_path, monkeypatch):
    from programgen.agent.direct import _execute_tool
    from programgen.execution.sandbox import containment_status
    if not containment_status()[0]:
        pytest.skip('requires real bubblewrap user namespaces')
    marker = tmp_path / 'host-private'
    marker.write_text('synthetic-host-marker')
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    monkeypatch.setenv('GITHUB_TOKEN', 'synthetic-token')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'synthetic-api-key')
    encoded = base64.b64encode(str(marker).encode()).decode()
    code = ("import os,json,base64;from pathlib import Path;"
            f"p=Path(base64.b64decode('{encoded}').decode());"
            "print(json.dumps(dict(host=p.exists(),github='GITHUB_TOKEN' in os.environ,"
            "api='ANTHROPIC_API_KEY' in os.environ,socket=Path('/var/run/docker.sock').exists())))")
    import shlex
    result, failed = _execute_tool('Bash', {'command': 'python3 -c ' + shlex.quote(code)},
        root=workspace, allowed_roots=(workspace,), read_paths=None, timeout_seconds=10)
    assert not failed, result
    assert json.loads(result.splitlines()[0]) == dict(host=False, github=False, api=False, socket=False)


def test_generation_fails_closed_without_isolation(tmp_path, monkeypatch):
    from programgen.execution import sandbox
    monkeypatch.setattr(sandbox, 'containment_status', lambda: (False, 'isolation unavailable'))
    with pytest.raises(RuntimeError, match='isolation unavailable'):
        sandbox.contained_argv(['true'], cwd=tmp_path)


def test_cancelled_sdk_tool_terminates_its_real_subprocess(tmp_path, monkeypatch):
    import asyncio
    import time
    from types import SimpleNamespace
    from programgen.agent.client import _isolated_sdk_tools
    from programgen.execution.sandbox import containment_status
    from programgen.models import AgentConfig
    if not containment_status()[0]:
        pytest.skip('requires real bubblewrap user namespaces')
    fake = SimpleNamespace(
        tool=lambda name, description, schema: lambda handler: SimpleNamespace(name=name, handler=handler),
        create_sdk_mcp_server=lambda **kwargs: kwargs)
    monkeypatch.setitem(sys.modules, 'claude_agent_sdk', fake)
    server, _ = _isolated_sdk_tools(AgentConfig(tools=('Bash',)), tmp_path, None)
    async def scenario():
        task = asyncio.create_task(server['tools'][0].handler({'command': 'touch ready; sleep 60'}))
        deadline = time.monotonic() + 10
        while not (tmp_path / 'ready').exists():
            assert not task.done() and time.monotonic() < deadline
            await asyncio.sleep(.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)
    asyncio.run(scenario())


def test_modern_generation_tools_share_only_their_candidate_paths(tmp_path):
    from programgen.agent.direct import _session_workspace_roots
    from programgen.execution import execution_workspace
    owner = tmp_path / 'candidate'
    repo = owner / 'work/example/repo'
    repo.mkdir(parents=True)
    manifest = owner / 'promotion/tests/attempt_1/manifest.json'
    manifest.parent.mkdir(parents=True)
    with execution_workspace(owner):
        roots = _session_workspace_roots(repo, manifest)
        assert repo.parent in roots and manifest.parent in roots
        assert tmp_path not in roots
        with pytest.raises(ValueError, match='escapes'):
            _session_workspace_roots(repo, tmp_path / 'other/manifest.json')


def test_create_preserves_last_certified_publication_on_failed_replacement(tmp_path, monkeypatch):
    from dataclasses import replace
    import programgen.production as production
    from programgen.models import (RepoRef, StaticResult, BuildabilityResult,
        PublishedTask, QualityDecision, buildability_result_to_record)
    from fixtures.certification import stub_certification

    ref = RepoRef('owner', 'fixture', 'https://github.com/owner/fixture', None, 'a' * 40)
    monkeypatch.setattr('programgen.inventory.repository.resolve_ref', lambda *args: ref)
    def build(candidate, **kwargs):
        static = StaticResult(ref, tmp_path / 'repo', ProjectProfile(), {}, kwargs['run_dir'])
        return {'buildability_results': {'forward': buildability_result_to_record(BuildabilityResult(static, 'forward', 'passed'))}}
    class Flow:
        def __init__(self, create, **kwargs):
            self.config = create
        def run_result(self):
            task = self.config.output / ref.instance_id
            for name in ('instruction.md', 'task.toml', 'quality_report.json', 'environment/Dockerfile',
                         'tests/test.sh', 'tests/grader.py', 'tests/tests.json', 'tests/test_patch.diff',
                         'solution/solve.sh', 'solution/golden.patch'):
                path = task / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('controlled payload')
            return PublishedTask('forward', task, QualityDecision('accepted'))
    monkeypatch.setattr(production, 'build_candidate', build)
    monkeypatch.setattr(production, 'CandidateFlow', Flow)
    monkeypatch.setattr(production, 'certify_task', stub_certification)
    config = replace(load_create_config(repo='owner/fixture', mode='forward'),
                     output=tmp_path / 'tasks', state_dir=tmp_path / 'state')
    first = production.create_certified_task(config)
    task = Path(first['task_dir'])
    publication = task.parents[1]
    before = production._payload_hashes(publication)
    with pytest.raises(FileExistsError):
        production.create_certified_task(config)
    retired = publication.with_name('.' + publication.name + '.retired')
    publication.rename(retired)
    with pytest.raises(FileExistsError):
        production.create_certified_task(config)
    assert production._payload_hashes(publication) == before
    def reject(*args, **kwargs):
        raise ValueError('controlled certification failure')
    monkeypatch.setattr(production, 'certify_task', reject)
    with pytest.raises(ValueError, match='controlled certification failure'):
        production.create_certified_task(replace(config, force=True))
    assert production._payload_hashes(publication) == before
    ledger = config.output / 'promoted.jsonl'
    ledger.unlink()
    assert production.create_certified_task(replace(config, resume=True))['status'] == 'skipped'
    assert json.loads(ledger.read_text())['status'] == 'promoted'
