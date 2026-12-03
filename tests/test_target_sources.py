"""Ownership evidence, bounded read-only scans, and unchanged consumer decisions."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import zipfile

import pytest

from programgen.verification.consumer import ConsumerQualityRejected, _audit_target_sources, _environment_diagnostics
from programgen.verification.target_sources import target_source_audit_command, target_source_inventory

CODE = 'def resolve(requirements):\n    return sorted(set(requirements), reverse=True)\n'


def put(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def inventory(ecosystem='python', name='target-lib'):
    return {'complete': True, 'identities': [{'ecosystem': ecosystem, 'name': name}], 'files': [], 'artifacts': []}


def scan(root, target=None, budget=10):
    command = target_source_audit_command(target or inventory(), roots=[str(root)], budget_seconds=budget)
    result = subprocess.run([sys.executable, *command[1:]], capture_output=True, text=True,
                            env={**os.environ, 'PATH': ''}, timeout=15)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.splitlines()[-1])


def strong(report):
    return [row for row in report['findings'] if row['strength'] == 'strong']


def test_vendor_copy_is_detected_without_import_or_mutation(tmp_path):
    vendor = tmp_path / 'python/site-packages/pip/_vendor'
    put(vendor, 'vendor.txt', 'target-lib==9.0\nother-lib==1.0\n')
    path = put(vendor, 'target_lib/resolver.py', CODE)
    before = path.read_bytes(), path.stat().st_mode
    report = scan(tmp_path)
    assert not report['passed'] and report['complete']
    assert strong(report)[0]['implementation'] == str(path)
    assert before == (path.read_bytes(), path.stat().st_mode)


def test_extra_environment_uses_distribution_record_not_current_python(tmp_path):
    site = tmp_path / 'opt/sdk-venv/lib/python3.10/site-packages'
    put(site, 'target_lib-2.0.dist-info/METADATA', 'Name: Target.Lib\nVersion: 2.0\n')
    put(site, 'target_lib-2.0.dist-info/RECORD', 'different_module/core.py,,\n')
    implementation = put(site, 'different_module/core.py', CODE)
    assert str(site) not in sys.path
    assert strong(scan(tmp_path))[0]['implementation'] == str(implementation)
    implementation.unlink()
    report = scan(tmp_path)
    assert report['passed'] and not strong(report)  # Stale metadata is not implementation.


@pytest.mark.parametrize('ecosystem,name,manifest,content,source', [
    ('npm', '@scope/target', 'node_modules/@scope/target/package.json', '{"name":"@scope/target"}', 'node_modules/@scope/target/index.js'),
    ('go', 'example.org/target', 'go/pkg/mod/example.org/target@v2/go.mod', 'module example.org/target\n', 'go/pkg/mod/example.org/target@v2/core.go'),
    ('go', 'example.org/target', 'project/vendor/modules.txt', '# example.org/target v1.2.3\n', 'project/vendor/example.org/target/core.go'),
    ('cargo', 'target-crate', 'cargo/registry/src/hash/target-crate-2/Cargo.toml', '[package]\nname = "target-crate"\nversion = "2.0"\n', 'cargo/registry/src/hash/target-crate-2/src/lib.rs'),
    ('maven', 'org.example:target', 'cache/target/pom.xml', '<project><groupId>org.example</groupId><artifactId>target</artifactId></project>', 'cache/target/src/Main.java'),
])
def test_other_ecosystems_without_pip(tmp_path, ecosystem, name, manifest, content, source):
    put(tmp_path, manifest, content)
    put(tmp_path, source, '// implementation of target functionality\n' * 3)
    report = scan(tmp_path, inventory(ecosystem, name))
    assert not report['passed'] and len(strong(report)) == 1
    assert report['runtime']['tools'] == []


@pytest.mark.parametrize('kind', ['wheel', 'jar', 'cargo', 'npm'])
def test_archive_metadata_and_readable_code(tmp_path, kind):
    cases = {
        'wheel': ('python', 'target-lib', {'target_lib-1.dist-info/METADATA': 'Name: target-lib\n',
                  'target_lib-1.dist-info/RECORD': 'target_lib/core.py,,\n', 'target_lib/core.py': CODE}),
        'jar': ('maven', 'org.example:target', {'META-INF/maven/org.example/target/pom.properties':
                'groupId=org.example\nartifactId=target\n', 'org/example/Main.class': 'compiled code' * 10}),
        'cargo': ('cargo', 'target-lib', {'target-lib/Cargo.toml': '[package]\nname="target-lib"\n', 'target-lib/src/lib.rs': CODE}),
        'npm': ('npm', 'target-lib', {'package/package.json': '{"name":"target-lib"}', 'package/index.js': CODE}),
    }
    ecosystem, name, files = cases[kind]
    with zipfile.ZipFile(tmp_path / ('cache.' + ('jar' if kind == 'jar' else 'whl' if kind == 'wheel' else 'zip')), 'w') as archive:
        for path, content in files.items():
            archive.writestr(path, content)
        archive.writestr('../escaped.py', CODE)
    report = scan(tmp_path, inventory(ecosystem, name))
    assert not report['passed'] and strong(report)
    assert not (tmp_path.parent / 'escaped.py').exists()
    assert not report['complete']  # Unsafe archive entries are reported, not extracted.


def test_unrelated_packages_fixtures_and_licenses_are_not_blocked(tmp_path):
    put(tmp_path, 'node_modules/helper/package.json', '{"name":"helper"}')
    put(tmp_path, 'node_modules/helper/index.js', CODE)
    put(tmp_path, 'node_modules/helper/test/fixtures/sample/package.json', '{"name":"target-lib"}')
    put(tmp_path, 'node_modules/helper/test/fixtures/sample/index.js', CODE)
    put(tmp_path, 'node_modules/target-lib/package.json', '{"name":"target-lib"}')
    put(tmp_path, 'node_modules/target-lib/LICENSE', CODE)
    report = scan(tmp_path, inventory('npm'))
    assert report['passed'] and not strong(report)
    assert report['findings']  # Weak matches stay reviewable.


def test_public_source_hashes_do_not_become_private_implementation(tmp_path):
    repo, public, visible = (tmp_path / name for name in ['original', 'public', 'visible'])
    put(repo, 'pyproject.toml', '[project]\nname="target-lib"\n')
    put(repo, 'src/target_lib/core.py', CODE)
    put(public, 'src/target_lib/core.py', CODE)
    target = target_source_inventory(repo, public=public)
    assert not target['files'] and target['public_sha256']
    put(visible, 'pip/_vendor/vendor.txt', 'target-lib==1.0\n')
    put(visible, 'pip/_vendor/target_lib/core.py', CODE)
    assert scan(visible, target)['passed']


def test_complete_original_collection_and_partial_common_snippets(tmp_path):
    repo, visible = tmp_path / 'original', tmp_path / 'visible'
    put(repo, 'src/alpha.cpp', 'int implement_original_alpha() {return 12;}\n' * 50)
    put(repo, 'src/beta.cpp', 'int implement_original_beta() {return 42;}\n' * 50)
    target = target_source_inventory(repo)
    put(visible, 'copy/src/alpha.cpp', (repo / 'src/alpha.cpp').read_text())
    assert scan(visible, target)['passed']
    put(visible, 'copy/src/beta.cpp', (repo / 'src/beta.cpp').read_text())
    assert strong(scan(visible, target))[-1]['kind'] == 'complete-target-source-collection'
    target['complete'] = False
    assert scan(visible, target)['passed']


def test_known_native_artifact_detected_by_content(tmp_path):
    binary = b'\x7fELF' + bytes(range(256)) * 4
    (tmp_path / 'renamed.dat').write_bytes(binary)
    target = inventory('native', 'unnamed')
    target['artifacts'] = [{'size': len(binary), 'sha256': hashlib.sha256(binary).hexdigest()}]
    assert strong(scan(tmp_path, target))[0]['kind'] == 'known-target-artifact'


def test_inventory_reads_workspace_declarations_without_executing_repo(tmp_path):
    put(tmp_path, 'package.json', '{"private":true,"workspaces":["packages/*"]}')
    put(tmp_path, 'packages/a/package.json', '{"name":"@scope/a"}')
    put(tmp_path, 'packages/b/Cargo.toml', '[package]\nname="rust-b"\n')
    put(tmp_path, 'third_party/foreign/package.json', '{"name":"foreign"}')
    put(tmp_path, 'tests/fixtures/pyproject.toml', '[project]\nname="fixture"\n')
    marker = tmp_path / 'executed'
    put(tmp_path, 'python/setup.py', f'open({str(marker)!r}, "w").write("bad")\nsetup(name="python-c")\n')
    result = target_source_inventory(tmp_path)
    assert {(r['ecosystem'], r['name']) for r in result['identities']} == {
        ('npm', '@scope/a'), ('cargo', 'rust-b'), ('python', 'python-c')}
    assert not marker.exists()


def test_symlink_loop_and_deadline_are_bounded(tmp_path):
    put(tmp_path, 'folder/file.py', CODE)
    (tmp_path / 'folder/loop').symlink_to(tmp_path, target_is_directory=True)
    assert scan(tmp_path)['complete']
    report = scan(tmp_path, budget=0)
    assert report['passed'] and not report['complete'] and report['warnings']


def test_missing_historical_inventory_is_visible(tmp_path):
    repo = tmp_path / 'original'
    put(repo, 'pyproject.toml', '[project]\nname="target-lib"\n')
    target = target_source_inventory(repo, include_sources=False)
    assert not target['complete'] and not target['files']
    assert target['identities'] and target['warnings']


def test_consumer_preserves_confirmed_evidence_on_timeout_and_only_warns_on_empty_output(tmp_path):
    report = {'target-source-audit': {}}
    partial = {'schema_version': 'programgen.target-source-audit.v1', 'complete': True,
               'findings': [{'strength': 'strong', 'path': '/opt/sdk/lib/target.py'}]}
    def run(*args, **kwargs):
        return SimpleNamespace(stdout=json.dumps(partial) + '\nincomplete output', returncode=124)
    with pytest.raises(ConsumerQualityRejected):
        _audit_target_sources('fixture', inventory(), report, run, lambda *a, **k: [])
    assert not report['target-source-audit']['result']['complete']
    partial.clear()
    _audit_target_sources('fixture', inventory(), report, run, lambda *a, **k: [])
    assert report['target-source-audit']['result']['passed']
    assert not report['target-source-audit']['result']['complete']


def test_environment_errors_are_diagnostics_not_decisions(tmp_path):
    put(tmp_path, 'gold/test-output.log', '45 passed, 2 errors\nModuleNotFoundError: No module named optional_dep\n')
    report = _environment_diagnostics(tmp_path)
    assert report[0]['kind'] == 'possible-environment-error'
    assert report[0]['line'] == 2


@pytest.mark.parametrize('strategy', ['source-roots', 'editable'])
def test_solver_contract_keeps_runtime_setup_not_provisioning(strategy):
    from programgen.models import ProjectProfile
    from programgen.modes.forward.document_rendering import _reconstruction_contract
    from programgen.modes.forward.python_install import PythonInstallContract, python_contract_runtime_shell
    contract = PythonInstallContract(strategy=strategy, runtime_strategy=strategy, package_roots=('src',),
                                     project_root='.', build_backend='setuptools.build_meta',
                                     build_system_requires=('setuptools',), editable=strategy == 'editable',
                                     project_dependencies=('dependency-that-is-already-installed',))
    env = SimpleNamespace(workdir='/workspace/repo', test_command=['python3', '-m', 'pytest'],
                          runtime_manifest={'runtime': 'python', 'version': '3.12'})
    result = _reconstruction_contract(ProjectProfile(language='python'), env,
                                      SimpleNamespace(python_install_contract=contract))
    assert 'Provision commands' not in result and 'dependency-that-is-already-installed' not in result
    assert 'version `3.12`' in result
    assert all('  ' + line in result for line in python_contract_runtime_shell(contract).splitlines())


def test_uncertain_nested_project_is_a_warning_not_a_rejection(tmp_path):
    original, visible = tmp_path / 'repo', tmp_path / 'visible'
    put(original, 'pyproject.toml', '[project]\nname="actual-target"\n')
    put(original, 'libraries/bundled/pyproject.toml', '[project]\nname="target-lib"\n')
    target = target_source_inventory(original)
    put(visible, 'pip/_vendor/vendor.txt', 'target-lib==1.0\n')
    put(visible, 'pip/_vendor/target_lib/core.py', CODE)
    report = scan(visible, target)
    assert report['passed'] and report['findings'][0]['strength'] == 'weak'


def test_explicit_workspace_exclusions_are_not_target_packages(tmp_path):
    repo, visible = tmp_path / 'repo', tmp_path / 'visible'
    put(repo, 'package.json', '{"workspaces":["packages/*", "!packages/foreign"]}')
    put(repo, 'packages/own/package.json', '{"name":"owned"}')
    put(repo, 'packages/foreign/package.json', '{"name":"target-lib"}')
    target = target_source_inventory(repo)
    put(visible, 'node_modules/target-lib/package.json', '{"name":"target-lib"}')
    put(visible, 'node_modules/target-lib/index.js', CODE)
    assert scan(visible, target)['passed']
    put(visible, 'node_modules/owned/package.json', '{"name":"owned"}')
    put(visible, 'node_modules/owned/index.js', CODE)
    assert not scan(visible, target)['passed']


@pytest.mark.skipif(shutil.which('docker') is None, reason='Docker required for actual task UID and pip vendor checks')
def test_docker_pip_vendor_and_actual_agent_uid(tmp_path):
    def execute(target, uid=None):
        command = ['docker', 'run', '--rm', '--network', 'none', '--cap-drop', 'ALL']
        if uid:
            command += ['--user', uid]
        command += ['python:3.12-slim', *target_source_audit_command(target)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=150)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout.splitlines()[-1])
    report = execute(inventory(name='resolvelib'), '65534:65534')
    assert report['runtime']['uid'] == 65534 and not report['passed']
    assert any(r['kind'] == 'target-package' and 'vendor.txt' in r['path'] for r in strong(report))
    report = execute(inventory(name='programgen-uninstalled-control'))
    assert report['passed']


def test_opaque_package_cache_archives_are_scanned(tmp_path):
    cache = tmp_path / '.cache/pip/http-v2/opaque.body'
    cache.parent.mkdir(parents=True)
    with zipfile.ZipFile(cache, 'w') as archive:
        archive.writestr('target_lib-1.dist-info/METADATA', 'Name: target-lib\n')
        archive.writestr('target_lib-1.dist-info/RECORD', 'target_lib/core.py,,\n')
        archive.writestr('target_lib/core.py', CODE)
    assert not scan(tmp_path)['passed']


def test_archive_symlink_is_not_mistaken_for_implementation(tmp_path):
    with zipfile.ZipFile(tmp_path / 'fixture.whl', 'w') as archive:
        archive.writestr('target_lib-1.dist-info/METADATA', 'Name: target-lib\n')
        archive.writestr('target_lib-1.dist-info/RECORD', 'target_lib/core.py,,\n')
        link = zipfile.ZipInfo('target_lib/core.py')
        link.create_system = 3
        link.external_attr = (0o120777 << 16)
        archive.writestr(link, '/not-a-readable-implementation/' + 'a' * 50)
    report = scan(tmp_path)
    assert report['passed'] and not report['complete']


def test_probe_start_failure_is_only_a_diagnostic():
    report = {}
    def run(*args, **kwargs):
        raise OSError('probe launcher unavailable')
    _audit_target_sources('fixture', inventory(), report, run, lambda *a, **k: [])
    assert report['target-source-audit']['result']['passed']
    assert not report['target-source-audit']['result']['complete']


def test_go_workspace_comments_do_not_break_inventory(tmp_path):
    put(tmp_path, 'go.work', 'go 1.22\nuse (\n // comment\n ./modules/one // project\n)\n')
    put(tmp_path, 'modules/one/go.mod', 'module example.org/one\n')
    target = target_source_inventory(tmp_path)
    assert target['identities'][0]['ownership'] == 'declared'


def test_timeout_cleanup_error_preserves_confirmed_copy():
    report = {'target-source-audit': {}}
    partial = {'schema_version': 'programgen.target-source-audit.v1', 'complete': False,
               'findings': [{'strength': 'strong', 'path': '/opt/target.py'}]}
    def run(name, *args, **kwargs):
        if name.endswith('-stop'):
            raise OSError('cleanup process could not start')
        return SimpleNamespace(stdout=json.dumps(partial), returncode=124)
    with pytest.raises(ConsumerQualityRejected):
        _audit_target_sources('fixture', inventory(), report, run,
                              lambda *a, **k: ['docker', 'run', '--name', 'probe'])
    assert report['target-source-audit']['result']['findings'] == partial['findings']


def test_historical_public_skeleton_does_not_trigger_package_rejection(tmp_path):
    original, public, visible = (tmp_path / p for p in ['original', 'public', 'visible'])
    put(original, 'go.mod', 'module example.org/target\n')
    code = 'package adapter\nfunc PublicAdapter() string {return "public adapter"}\n'
    put(original, 'adapter.go', code)
    put(public, 'adapter.go', code)
    put(visible, 'go.mod', 'module example.org/target\n')
    put(visible, 'adapter.go', code)
    target = target_source_inventory(original, public=public, include_sources=False)
    assert target['public_sha256'] and not target['files']
    assert scan(visible, target)['passed']
