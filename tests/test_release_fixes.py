"""Regression cases from installed-package acceptance failures."""
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from programgen.agent.client import _sdk_agent_env, _sdk_invocation_settings, _sdk_exception_reason
from programgen.modes.reverse.reference import build_script_for
from programgen.models import AgentConfig, ProjectProfile
from programgen.verification.consumer import source_isolation_command
from tools.build_starter import build_starter

ROOT = Path(__file__).parents[1]


def reference_wrapper(root, version):
    script = build_script_for(ProjectProfile(language='python', build_system='python', candidate_binaries=['py:module_func:app:main']),
                              binary=None, repo_name='fixture', runtime_manifest={'runtime': 'python', 'version': version})
    wrapper = script.split("cat > /out/executable <<'PYWRAP'\n", 1)[1].split('\nPYWRAP\n', 1)[0]
    root.mkdir(parents=True, exist_ok=True)
    executable = root / 'executable'
    executable.write_text(wrapper)
    executable.chmod(0o755)
    source = root / 'runtime/src'
    source.mkdir(parents=True)
    (source / 'app.py').write_text('def main():\n    print("bundled-runtime-ok")\n')
    return executable


def test_reference_prefers_bundled_python_over_host_override(tmp_path):
    executable = reference_wrapper(tmp_path, f'{sys.version_info.major}.{sys.version_info.minor}')
    bundled = tmp_path / 'runtime/python/bin/python3'
    bundled.parent.mkdir(parents=True)
    bundled.symlink_to(sys.executable)
    result = subprocess.run([str(executable)], env={**os.environ, 'PROGRAMGEN_PYTHON': '/missing/wrong-python'},
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == 'bundled-runtime-ok'


def test_reference_never_falls_back_to_wrong_host_python(tmp_path, monkeypatch):
    executable = reference_wrapper(tmp_path, '99.9')
    monkeypatch.delenv('PROGRAMGEN_PYTHON', raising=False)
    result = subprocess.run([str(executable)], capture_output=True, text=True, timeout=10)
    assert result.returncode != 0
    assert 'required reference Python 99.9 is unavailable' in result.stderr


def test_reference_rejects_mismatching_override(tmp_path):
    executable = reference_wrapper(tmp_path, '99.9')
    result = subprocess.run([str(executable)], env={**os.environ, 'PROGRAMGEN_PYTHON': sys.executable},
                            capture_output=True, text=True, timeout=10)
    assert result.returncode != 0
    assert 'reference Python version mismatch' in result.stderr


def test_dependency_preflight_finds_nested_target_before_source_cleanup(tmp_path):
    # No git history or source removal is needed for this early, dependency-only check.
    (tmp_path / 'index.js').write_text('module.exports = 42;')
    dependency = tmp_path / 'node_modules/nyc/node_modules/target'
    dependency.mkdir(parents=True)
    (dependency / 'package.json').write_text('{"name":"target","version":"1.2.8"}')
    (dependency / 'index.js').write_text('module.exports = 42;')
    command = source_isolation_command((), 'target', repo=tmp_path, dependencies_only=True)
    result = subprocess.run([sys.executable, *command[1:]], capture_output=True, text=True, timeout=10)
    assert result.returncode == 1
    assert json.loads(result.stdout)['target_dependency_copies'][0]['version'] == '1.2.8'
    command = source_isolation_command((), 'unrelated', repo=tmp_path, dependencies_only=True)
    assert subprocess.run([sys.executable, *command[1:]], capture_output=True, timeout=10).returncode == 0


def test_sdk_request_timeout_is_explicit_and_preserved(tmp_path, monkeypatch):
    monkeypatch.setenv('API_TIMEOUT_MS', '900000')
    env = _sdk_agent_env(tmp_path, AgentConfig())
    assert json.loads(_sdk_invocation_settings(env))['env']['API_TIMEOUT_MS'] == '900000'
    assert 'whole session seconds' in _sdk_exception_reason(TimeoutError('request timed out'), 5400)
    assert _sdk_exception_reason(TimeoutError(), 5400) == 'Claude CLI timed out after 5400s'


@pytest.mark.parametrize('value', ['-1', 'zero', '0'])
def test_sdk_request_timeout_rejects_invalid_values(tmp_path, monkeypatch, value):
    monkeypatch.setenv('API_TIMEOUT_MS', value)
    with pytest.raises(ValueError, match='positive integer'):
        _sdk_agent_env(tmp_path, AgentConfig())


def test_starter_is_reproducible_and_uses_public_presets(tmp_path):
    import tomllib
    from programgen.config import load_produce_config
    from programgen.production import produce_tasks
    one, two = tmp_path / 'one.zip', tmp_path / 'two.zip'
    manifest = build_starter(ROOT, one)
    build_starter(ROOT, two)
    assert one.read_bytes() == two.read_bytes()
    assert manifest['version'] == tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']['version']
    with zipfile.ZipFile(one) as archive:
        assert not any('.local' in name or name.endswith('.whl') for name in archive.namelist())
        archive.extractall(tmp_path)
    for mode in ['reverse', 'forward']:
        path = tmp_path / f'programgen-starter/{mode}/programgen.toml'
        assert tomllib.loads(path.read_text()) == tomllib.loads((ROOT / f'configs/{mode}.toml').read_text())
        report = produce_tasks(load_produce_config(path), check=True)
        assert report['passed'] and report['candidates'] == 1


def test_starter_install_commands_follow_package_version(tmp_path):
    import shutil
    source = tmp_path / 'source'
    source.mkdir()
    for name in ('configs', 'examples', 'docs', 'tools'):
        shutil.copytree(ROOT / name, source / name,
                        ignore=shutil.ignore_patterns('.local', '__pycache__', 'node_modules'))
    shutil.copy2(ROOT / 'LICENSE', source / 'LICENSE')
    import re
    project = re.sub(r'^version = ".*"$', 'version = "9.8.7"',
                     (ROOT / 'pyproject.toml').read_text(), count=1, flags=re.MULTILINE)
    (source / 'pyproject.toml').write_text(project)
    archive = tmp_path / 'starter.zip'
    assert build_starter(source, archive)['version'] == '9.8.7'
    with zipfile.ZipFile(archive) as payload:
        for name in ('README.md', 'README.zh-CN.md'):
            assert 'programgen-9.8.7-py3-none-any.whl[sdk]' in payload.read('programgen-starter/' + name).decode()


@pytest.mark.parametrize('kind,expected_rejection', [('quality-rejected', True), ('execution-error', False)])
def test_certification_keeps_policy_rejections_separate_from_runtime_errors(tmp_path, monkeypatch, kind, expected_rejection):
    import importlib
    from types import SimpleNamespace
    from programgen.production import _failure_record
    verification = importlib.import_module('programgen.verification.verify')
    (tmp_path / 'generation.json').write_text(json.dumps({'policy': {}, 'config_fingerprint': 'config', 'implementation_sha256': 'implementation'}))
    monkeypatch.setattr(verification.TaskArtifacts, 'open', lambda task: SimpleNamespace(evidence=tmp_path))
    monkeypatch.setattr('programgen.production._config_fingerprint', lambda config: 'config')
    monkeypatch.setattr('programgen.production._implementation_fingerprint', lambda: 'implementation')
    monkeypatch.setattr('programgen.verification.policy.require_production_policy', lambda config: {})
    monkeypatch.setattr(verification, 'verify_task', lambda *args, **kwargs: {
        'certified': False, 'error': 'golden denominator mismatch' if expected_rejection else 'Docker daemon unavailable',
        'evidence_directory': str(tmp_path), 'consumer': {'failure_kind': kind}})
    with pytest.raises(Exception) as error:
        verification.certify_task(tmp_path, config=None, work=tmp_path)
    record = _failure_record(error.value)
    assert record['expected_rejection'] is expected_rejection
    assert record['failure_kind'] == kind if expected_rejection else record['failure_kind'] != 'quality-rejected'
