"""Real original-consumer transport/isolation checks; these are not quality samples."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile

import pytest

from programgen.artifacts import formats
from programgen.models import AgentConfig, CreateConfig, ObservedCommand, ProjectProfile, ReferenceBuild, RepoEnv, RepoRef
from programgen.modes.reverse.behavior_tests import write_smoke_branch
from programgen.verification.consumer import replay_consumer
from programgen.verification.target_sources import target_source_inventory


@pytest.mark.skipif(shutil.which('docker') is None, reason='Docker required for egress privilege integration')
def test_forward_root_cannot_mark_sockets_to_bypass_egress():
    from programgen.artifacts.harbor import forward_compose

    main = forward_compose()['services']['main']
    flags = ['--cap-drop=' + cap for cap in main['cap_drop']]
    flags += ['--security-opt=' + main['security_opt'][0]]
    probe = '''import os, socket
assert os.geteuid() == 0
sock = socket.socket()
try:
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, 114514)
except PermissionError:
    pass
else:
    raise AssertionError('root agent can bypass transparent egress policy')
'''
    result = subprocess.run(['docker', 'run', '--rm', '--network=none', *flags,
                             'python:3.11-slim', 'python3', '-c', probe],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which('docker') is None, reason='Docker required for bootstrap privilege integration')
def test_trusted_bootstrap_does_not_grant_agent_root(tmp_path):
    from programgen.artifacts.harbor import reverse_compose

    tag = 'pg-bootstrap-test:' + hashlib.sha256(str(tmp_path).encode()).hexdigest()[:12]
    (tmp_path / 'Dockerfile').write_text(
        'FROM python:3.11-slim\n' + formats._policy_denied_shims() +
        'RUN useradd -u 1000 -m agent && mkdir /opt/bootstrap && '
        'cp /usr/local/bin/python3.11 /opt/setuid-python && chmod 4755 /opt/setuid-python && '
        'echo private > /opt/root-only && chmod 600 /opt/root-only\nUSER agent\n')
    main = reverse_compose(tag, verifier=False)['services']['main']
    flags = ['--cap-drop=ALL', '--security-opt=' + main['security_opt'][0]]
    flags += ['--cap-add=' + cap for cap in main['cap_add']]
    container = None
    try:
        subprocess.run(['docker', 'build', '-t', tag, str(tmp_path)], check=True, capture_output=True, timeout=300)
        container = subprocess.check_output(['docker', 'run', '-d', '--network=none', *flags, tag,
                                             'sleep', '120'], text=True).strip()
        setup = subprocess.run(['docker', 'exec', '-u', 'root', container, 'sh', '-ec',
                                'chown agent:agent /opt/bootstrap; apt-get --version; dpkg --version'],
                               capture_output=True, text=True, timeout=30)
        assert setup.returncode == 0, setup.stderr
        probe = r'''import os, pathlib, subprocess
assert os.getuid() == os.geteuid() == 1000
status = dict(line.split(':', 1) for line in pathlib.Path('/proc/self/status').read_text().splitlines())
assert int(status['CapEff'], 16) == 0 and int(status['NoNewPrivs']) == 1
try:
    os.setuid(0)
except PermissionError:
    pass
else:
    raise AssertionError('setuid succeeded')
try:
    pathlib.Path('/opt/root-only').read_bytes()
except PermissionError:
    pass
else:
    raise AssertionError('read root private file')
subprocess.run(['/opt/setuid-python', '-c', 'import os; assert os.geteuid() == 1000'], check=True)
for command in [['sudo', 'id'], ['chown', 'root:root', '/opt/bootstrap'], ['apt-get', 'update']]:
    assert subprocess.run(command, capture_output=True, timeout=15).returncode != 0, command
'''
        result = subprocess.run(['docker', 'exec', container, 'python3', '-c', probe],
                                capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
    finally:
        if container:
            subprocess.run(['docker', 'rm', '-f', container], check=True, capture_output=True)
        subprocess.run(['docker', 'image', 'rm', tag], capture_output=True)


@pytest.mark.skipif(shutil.which('docker') is None, reason='Docker required for original-consumer integration')
@pytest.mark.parametrize('native', [False, True])
def test_docker_consumer_preserves_original_payload_and_cleans_up(tmp_path, monkeypatch, native):
    monkeypatch.setenv('PROGRAMGEN_SKIP_TASK_TAGGING', '1')
    base = tmp_path / 'base'
    base.mkdir()
    (base / 'Dockerfile').write_text('FROM python:3.11-slim\nRUN apt-get update && apt-get install -y git tmux asciinema && pip install pytest\n')
    tag = 'pg-verification-test:' + hashlib.sha256(str(tmp_path).encode()).hexdigest()[:12]
    subprocess.run(['docker', 'build', '-t', tag, str(base)], check=True, capture_output=True, text=True, timeout=600)
    monkeypatch.setattr(formats, 'DEFAULT_BASE_IMAGE', tag)
    executable = tmp_path / 'gold'
    source = tmp_path / 'fixture.c'
    source.write_text(r"""
#include <stdio.h>
#include <string.h>
int main(int argc, char **argv) {
    if (argc > 2 && strcmp(argv[1], "--input") == 0) {
        FILE *f = fopen(argv[2], "rb"); if (!f) return 3;
        int c; while ((c = fgetc(f)) != EOF) putchar(c); fclose(f);
    } else puts("contract fixture usage");
    return 0;
}
""")
    subprocess.run(['cc', str(source), '-o', str(executable)], check=True)
    build = ReferenceBuild(executable, hashlib.sha256(executable.read_bytes()).hexdigest(), '', 'fixture')
    target_sources = target_source_inventory(tmp_path, executable=executable)
    ref = RepoRef('contract', 'fixture', 'https://example.invalid/contract/fixture', 'a' * 40, 'a' * 40)
    profile = ProjectProfile(language='c', build_system='make')
    branches, catalog = tmp_path / 'branches', tmp_path / 'tests.json'
    write_smoke_branch(branches_dir=branches, tests_json_path=catalog,
                       observations=[ObservedCommand('help', ['--help'], 0, 'contract fixture usage\n', '')])
    # Oracle workers share the agent UID, so private-mode input files remain
    # readable without granting access to root-owned reference implementation.
    branch = tmp_path / 'environment-case'
    (branch / 'eval/tests').mkdir(parents=True)
    (branch / 'eval/run.sh').write_text('python3 -m pytest eval/tests -q --junitxml=eval/results.xml\n')
    (branch / 'eval/tests/test_environment.py').write_text("""import os
from pathlib import Path
import subprocess

def test_input(tmp_path):
    input_file = tmp_path / 'input.txt'
    input_file.write_text('private-mode input')
    input_file.chmod(0o600)
    candidate = str(Path('executable').resolve())
    result = subprocess.run([candidate, '--input', str(input_file)],
                            capture_output=True, text=True, check=True)
    assert result.stdout == 'private-mode input'
""")
    with tarfile.open(branches / 'environment.tar.gz', 'w:gz') as archive:
        archive.add(branch / 'eval', arcname='eval')
    data = json.loads(catalog.read_text())
    data['branches']['environment'] = {'tests': ['eval.tests.test_environment.test_input']}
    catalog.write_text(json.dumps(data))
    assets = tmp_path / 'assets'
    assets.mkdir()
    if native:
        task = formats.write_programbench_native_task(native_output=tmp_path / 'native', ref=ref, profile=profile, build=build,
                   docs=[], assets_dir=assets, branches_dir=branches, tests_json_path=catalog,
                   test_manifest={'test_count': 2}, docs_manifest={}, quality={'recommended_for_training': False})
    else:
        task = tmp_path / 'harbor'
        formats.write_harbor_task(task_dir=task, ref=ref, profile=profile, build=build, docs=[], assets_dir=assets,
                                  branches_dir=branches, tests_json_path=catalog, force=False, agent=AgentConfig(run_agent=False))
    report = replay_consumer(task, tmp_path / 'evidence', target_sources=target_sources)
    assert report['passed'], report
    assert report['task_payload_unchanged'] and report['cleanup_errors'] == []
    assert report['oracle-parity']['reward'] == report['gold']['reward'] == report['rerun']['reward'] == 1
    assert report['dummy']['reward'] < 1
    assert report['golden_control']['kind'] == 'original-reference-build'
    assert report['golden_control']['reference_sha256'] == build.sha256
    assert report['copied-reference']['summary']['compiled'] is False
    assert report['copied-reference']['reward'] == 0
    assert report['copied-reference']['submitted_reference_sha256'] == build.sha256
    for phase in ['gold', 'rerun', 'dummy', 'copied-reference']:
        has_privileged_mount = any(':/programgen-gold-reference:ro' in arg for arg in report[phase]['command'])
        assert has_privileged_mount == (phase in {'gold', 'rerun'})
    assert report['gold']['summary']['total'] == report['expected_count']
    prefix = 'pg-verify-' + hashlib.sha256(str((tmp_path / 'evidence').resolve()).encode()).hexdigest()[:16]
    containers = subprocess.check_output(['docker', 'ps', '-aq', '--filter', 'name=' + prefix], text=True)
    assert not containers.strip()


@pytest.mark.skipif(shutil.which('docker') is None, reason='Docker required for legacy Go image integration')
def test_docker_consumer_legacy_go_keeps_toolchain_and_closed_book_layers(tmp_path):
    from programgen.modes.forward.env import _env_dockerfile, _inference_dockerfile, _pre_cleanup_sh
    from programgen.modes.forward.grader import score_test_run
    from programgen.modes.forward.measurement import _parse_test_output
    from programgen.modes.forward.output import assemble_forward_tests_dir, _solve_sh
    from programgen.modes.forward.test_contracts import GoAdapter

    suffix = hashlib.sha256(str(tmp_path).encode()).hexdigest()[:12]
    tags = ['pg-go-compat:' + suffix + kind for kind in ('-env', '-inference')]
    profile = ProjectProfile(language='go', build_system='go')
    env = RepoEnv(image_tag=tags[0], workdir='/workspace/repo', test_command=['go', 'test', './...'],
                  repo='example/fixture', commit='a' * 40, language='go',
                  runtime_manifest={'runtime': 'go', 'version': '1.18.10'})
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / 'go.mod').write_text('module example.com/fixture\n\ngo 1.18\n\nrequire github.com/google/uuid v1.3.0\n')
    marker = 'programgen-private-go-answer-' + suffix
    source = ('package main\nimport ("fmt"; "github.com/google/uuid")\n'
              'func answer() string { return "' + marker + '" }\n'
              'func main() {fmt.Println(answer(), uuid.Nil)}\n')
    (repo / 'main.go').write_text(source)
    (repo / 'main_test.go').write_text('''package main
import ("testing"; "os")
func TestNested(t *testing.T) { if answer() != "EXPECTED" { t.Fatal("wrong answer") }; t.Run("one", func(t *testing.T) {}); t.Run("two", func(t *testing.T) {}) }
func TestSkipped(t *testing.T) { t.Skip("not runnable") }
func TestFailure(t *testing.T) { if os.Getenv("PROGRAMGEN_FAIL") == "1" { t.Fatal("intentional failure") } }
'''.replace('EXPECTED', marker))
    adapter = GoAdapter()
    command = adapter.test_command_for_files(repo, [repo / 'main_test.go'])
    # This fixture starts without go.sum; provision the full pinned dependency
    # before exercising reconstruction without a network.
    provision = [*adapter.provision_command(repo), 'all']
    (tmp_path / 'Dockerfile.env').write_text(_env_dockerfile(profile, env, provision))
    (tmp_path / 'Dockerfile.inference').write_text(_inference_dockerfile(profile, env, CreateConfig(repo=env.repo), provision))
    (tmp_path / 'pre_cleanup.sh').write_text(_pre_cleanup_sh(profile))

    def run(args, **kwargs):
        process = subprocess.run(args, capture_output=True, text=True, timeout=900, **kwargs)
        assert process.returncode == 0, process.stdout + process.stderr
        return process.stdout

    try:
        for kind, tag in zip(('env', 'inference'), tags):
            run(['docker', 'build', '-t', tag, '-f', str(tmp_path / ('Dockerfile.' + kind)), str(tmp_path)])
            observed = run(['docker', 'run', '--rm', '--network', 'none', tag, 'sh', '-ec',
                'go version; go env GOROOT GOPATH; . /etc/os-release; echo "$VERSION_CODENAME"; gcc --version'])
            assert 'go1.18.10' in observed and '/usr/local/go\n/go\nbookworm\n' in observed
        assert marker in run(['docker', 'run', '--rm', '--network', 'none', tags[0], 'go', 'run', '-mod=mod', '.'])
        output = run(['docker', 'run', '--rm', '--network', 'none', tags[0], *command])
        assert _parse_test_output(output, language='go') == {'passed': 2, 'total': 2, 'coverage': None}
        assert score_test_run(output, return_code=0, expected_count=2)['reward'] == 1
        failed = subprocess.run(['docker', 'run', '--rm', '--network', 'none', '-e', 'PROGRAMGEN_FAIL=1',
            tags[0], *command], capture_output=True, text=True, timeout=120)
        assert failed.returncode == 1, failed.stdout + failed.stderr
        assert _parse_test_output(failed.stdout, language='go') == {'passed': 1, 'total': 2, 'coverage': None}
        assert score_test_run(failed.stdout, return_code=1, expected_count=2)['reward'] == .5
        # Execute the actual shipped harness and unchanged grader in the final
        # closed-book image, with gold, a real test failure, and missing source.
        forward = tmp_path / 'forward'
        forward.mkdir()
        test_lines = (repo / 'main_test.go').read_text().splitlines()
        (forward / 'test_patch.diff').write_text(
            'diff --git a/main_test.go b/main_test.go\nnew file mode 100644\n'
            '--- /dev/null\n+++ b/main_test.go\n'
            f'@@ -0,0 +1,{len(test_lines)} @@\n' + ''.join('+' + line + '\n' for line in test_lines))
        tests = assemble_forward_tests_dir(tmp_path / 'verifier', forward_dir=forward,
            test_command=command, python_install_contract=None,
            test_manifest={'test_count': 2}, language='go')
        dummy = tmp_path / 'dummy.go'
        dummy.write_text('package main\nfunc main() {}\n')
        for label, implementation, failure, reward in [
            ('gold', repo / 'main.go', '0', 1), ('failure', repo / 'main.go', '1', .5),
            ('dummy', dummy, '0', 0),
        ]:
            logs = tmp_path / ('logs-' + label)
            logs.mkdir(mode=0o777)
            run(['docker', 'run', '--rm', '--network', 'none', '-e', 'PROGRAMGEN_FAIL='+failure,
                 '-v', str(implementation)+':/workspace/repo/main.go:ro',
                 '-v', str(tests)+':/tests:ro', '-v', str(logs)+':/logs/verifier',
                 tags[1], 'bash', '/tests/test.sh'])
            metrics = json.loads((logs / 'metrics.json').read_text())
            assert metrics['reward'] == reward and metrics['denominator'] == 2, metrics
        # Also exercise the public consumer wrapper. A login shell here would
        # discard the official Go image's PATH before running the same harness.
        task = tmp_path / 'go-consumer-task'
        (task / 'environment').mkdir(parents=True)
        (task / 'solution').mkdir()
        (task / 'environment/Dockerfile').write_text('FROM ' + tags[1] + '\n')
        (task / 'task.toml').write_text('[metadata]\nprogramgen_mode="forward"\nlanguage="go"\n')
        shutil.copytree(tests, task / 'tests')
        source_lines = source.splitlines()
        (task / 'solution/golden.patch').write_text(
            'diff --git a/main.go b/main.go\nnew file mode 100644\n'
            '--- /dev/null\n+++ b/main.go\n'
            f'@@ -0,0 +1,{len(source_lines)} @@\n' + ''.join('+' + line + '\n' for line in source_lines))
        (task / 'solution/solve.sh').write_text(_solve_sh())
        report = replay_consumer(task, tmp_path / 'full-consumer',
                                 target_sources=target_source_inventory(repo, public=task / 'workspace'))
        assert report['passed'], report
        assert report['gold']['reward'] == report['rerun']['reward'] == 1
        assert report['dummy']['reward'] == 0
        assert report['task_payload_unchanged'] and not report['cleanup_errors']
        run(['docker', 'run', '--rm', '--network', 'none', tags[1], 'sh', '-ec',
             'test ! -e main.go; test ! -e main_test.go; test -f go.mod; test -d /go/pkg/mod/github.com/google/uuid@v1.3.0; '
             'test "$(git rev-list --all --count)" = 1'])
        # Reconstruct outside the image, then compile using only carried dependencies.
        assert marker in run(['docker', 'run', '--rm', '--network', 'none', '-v',
            str(repo / 'main.go') + ':/workspace/repo/main.go:ro', tags[1], 'go', 'run', '-mod=mod', '.'])
        saved = tmp_path / 'final-image.tar'
        run(['docker', 'save', '-o', str(saved), tags[1]])
        with tarfile.open(saved) as archive:
            manifests = json.load(archive.extractfile('manifest.json'))
            for layer in manifests[0]['Layers']:
                with tarfile.open(fileobj=archive.extractfile(layer)) as contents:
                    for member in contents:
                        assert member.name.lstrip('./') not in {'workspace/repo/main.go', 'workspace/repo/main_test.go'}
                        if member.isfile():
                            stream = contents.extractfile(member)
                            tail = b''
                            while chunk := stream.read(1024 * 1024):
                                block = tail + chunk
                                assert marker.encode() not in block
                                tail = block[-len(marker):]
    finally:
        subprocess.run(['docker', 'image', 'rm', '-f', *tags], capture_output=True, timeout=120)


@pytest.mark.skipif(shutil.which('docker') is None, reason='Docker required for reference runtime portability')
@pytest.mark.parametrize('version', ['3.10', '3.12'])
def test_python_reference_carries_its_interpreter_into_an_offline_consumer(tmp_path, version):
    import os
    import sys
    from programgen.modes.reverse.reference import build_reference
    from programgen.models import RuntimeConfig

    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / 'setup.py').write_text("from setuptools import setup\nsetup(name='runtime_fixture',version='1.0',py_modules=['runtime_fixture'])\n")
    (repo / 'runtime_fixture.py').write_text(
        'import json, sys, ssl, sqlite3\n'
        'def main():\n'
        '    try:\n'
        '        {}.get()\n'
        '    except TypeError as error:\n'
        '        print(json.dumps({"version":list(sys.version_info[:2]),"error":str(error),"ssl":bool(ssl.OPENSSL_VERSION),"sqlite":sqlite3.sqlite_version}))\n')
    ref = RepoRef('fixture', 'python-' + hashlib.sha256(str(tmp_path).encode()).hexdigest()[:10],
                  'https://example.invalid/fixture', 'main', 'a' * 40)
    try:
        build = build_reference(repo_path=repo, ref=ref,
            profile=ProjectProfile(language='python', build_system='python', candidate_binaries=['py:module_func:runtime_fixture:main']),
            binary=None, work_dir=tmp_path / 'work', runtime=RuntimeConfig(),
            runtime_manifest={'runtime': 'python', 'version': version})
        relocated = tmp_path / 'relocated'
        shutil.copytree(build.executable.parent, relocated, symlinks=True)
        assert (relocated / 'runtime/python-version.json').is_file()
        # An ambient override cannot substitute the generation host's interpreter.
        host = subprocess.run([str(relocated / 'executable')], check=True, capture_output=True, text=True,
                              env={**os.environ, 'PROGRAMGEN_PYTHON': sys.executable}, timeout=30)
        consumer = subprocess.run(['docker', 'run', '--rm', '--network', 'none',
                                  '-v', str(relocated) + ':/reference:ro', 'programgen-toolchain:local',
                                  '/reference/executable'], check=True, capture_output=True, text=True, timeout=60)
        assert host.stdout == consumer.stdout
        assert json.loads(host.stdout)['version'] == list(map(int, version.split('.')))
    finally:
        subprocess.run(['docker', 'image', 'rm', '-f', 'programgen-build/' + ref.docker_name + ':gold'],
                       capture_output=True, timeout=60)
