from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import time

import pytest

from programgen.execution.runtime import resolve_runtime, runtime_base_image, RuntimeResolutionError
from programgen.inventory.repository import profile_project
from programgen.models import CreateConfig, EnvBuilderConfig, ProjectProfile, RuntimeConfig
from programgen.modes.forward.env import append_environment_repair, plan_environment_repair
from programgen.modes.forward.env_agent import (
    SCHEMA, cache_certified_recipe, cached_recipe, environment_failure, recipe_key, validate_recipe,
)
from programgen.modes.forward.test_contracts import JavaAdapter, JavascriptAdapter, RustAdapter, get_adapter
from programgen.modes.forward.test_reports import junit_results, mocha_results


@pytest.mark.parametrize('language,log,packages', [
    ('javascript', 'gyp ERR! configure error', ['g++', 'make', 'python3']),
    ('typescript', 'gyp ERR! build error', ['g++', 'make', 'python3']),
    ('rust', 'openssl-sys: Could not find directory of OpenSSL installation', ['libssl-dev', 'pkg-config']),
    ('go', 'fatal error: zlib.h: No such file or directory', ['zlib1g-dev']),
    ('c', 'fatal error: zlib.h: No such file or directory', ['zlib1g-dev']),
    ('cpp', 'fatal error: zlib.h: No such file or directory', ['zlib1g-dev']),
])
def test_evidence_driven_repair(tmp_path, language, log, packages):
    selection = {'passed': False, 'mode': 'environment-build', 'failure_kind': 'environment_build_failed', 'raw_output': log}
    repair = plan_environment_repair(tmp_path, selection, language=language)
    assert repair['system'] == packages
    assert not plan_environment_repair(tmp_path, selection, packages, language=language)
    command = append_environment_repair(['npm', 'ci'], repair)
    assert command[2].index('apt-get') < command[2].index('npm ci')


@pytest.mark.parametrize('language,log', [('go', 'assertion failed'), ('rust', 'error[E0308]: mismatched types'),
                                        ('java', 'cannot find symbol'), ('javascript', 'AssertionError: wrong value')])
def test_source_failures_are_not_dependency_repairs(tmp_path, language, log):
    selection = {'passed': False, 'failure_kind': 'environment_build_failed', 'raw_output': log}
    assert not plan_environment_repair(tmp_path, selection, language=language)
    if language != 'go':
        assert not environment_failure(selection)


def test_java_runtime_and_adapter(tmp_path):
    (tmp_path / 'pom.xml').write_text('<project><properties><maven.compiler.release>21</maven.compiler.release></properties></project>')
    profile = profile_project(tmp_path)
    assert profile.language == 'java' and profile.build_system == 'maven'
    manifest = resolve_runtime(tmp_path, profile, RuntimeConfig())
    assert manifest['version'] == '21' and runtime_base_image(manifest) == 'maven:3.9-eclipse-temurin-21'
    adapter = get_adapter(profile, tmp_path)
    assert isinstance(adapter, JavaAdapter)
    command = adapter.test_command_for(tmp_path)
    settings = json.loads(command[-1])
    assert '-o' in settings['command'] and settings['format'] == 'junit'
    assert '-Dmaven.test.failure.ignore=true' in adapter.provision_command(tmp_path)[-1]
    assert '-Dmaven.test.failure.ignore=true' not in settings['command']


def test_java_wrapper_and_gradle_declaration(tmp_path):
    (tmp_path / 'build.gradle.kts').write_text('java { toolchain { languageVersion = JavaLanguageVersion.of(17) } }')
    (tmp_path / 'gradlew').write_text('#!/bin/sh\n')
    adapter = JavaAdapter()
    assert adapter._runner(tmp_path) == ['bash', './gradlew']
    assert resolve_runtime(tmp_path, profile_project(tmp_path), RuntimeConfig())['version'] == '17'
    assert '--offline' in json.loads(adapter.test_command_for(tmp_path)[-1])['command']


def test_node_declared_runtime_must_match_engine(tmp_path):
    (tmp_path / 'package.json').write_text(json.dumps({'engines': {'node': '>=18'}}))
    (tmp_path / '.nvmrc').write_text('v22')
    assert resolve_runtime(tmp_path, ProjectProfile(language='javascript'), RuntimeConfig())['version'] == '22'
    (tmp_path / '.nvmrc').write_text('16')
    with pytest.raises(RuntimeResolutionError):
        resolve_runtime(tmp_path, ProjectProfile(language='javascript'), RuntimeConfig())


def test_node_unwrap_preserves_test_targets_and_compound_scripts(tmp_path):
    file = tmp_path / 'package.json'
    file.write_text(json.dumps({'scripts': {'test': 'jest src/unit --config jest.config.js'}}))
    command = JavascriptAdapter().test_command_for(tmp_path)
    assert command[:4] == ['node_modules/.bin/jest', 'src/unit', '--config', 'jest.config.js']
    file.write_text(json.dumps({'scripts': {'test': 'npm run unit && npm run integration'}}))
    assert JavascriptAdapter().test_command_for(tmp_path) == ['npm', 'test']
    assert RustAdapter().test_command_for(tmp_path) == ['cargo', 'test', '--offline']


def test_junit_reports_keep_errors_and_skips_and_reject_duplicates(tmp_path):
    file = tmp_path / 'report.xml'
    file.write_text('<testsuite><testcase classname="Example" name="a"/><testcase classname="Example" name="b"><failure/></testcase><testcase classname="Example" name="c"><error/></testcase><testcase classname="Example" name="d"><skipped/></testcase></testsuite>')
    result = junit_results([str(file)])
    assert [result[key] for key in ['passed', 'failed', 'errors', 'skipped']] == [1, 1, 1, 1]
    with pytest.raises(ValueError, match='duplicate'):
        junit_results([str(file), str(file)])
    file.write_text('<!DOCTYPE testsuite><testsuite/>')
    with pytest.raises(ValueError, match='unsafe'):
        junit_results([str(file)])


def test_mocha_report_normalization():
    report = {'stats': {'tests': 3}, 'passes': [{'fullTitle': 'suite a'}],
              'failures': [{'fullTitle': 'suite b'}], 'pending': [{'fullTitle': 'suite c'}]}
    result = mocha_results('diagnostic\n' + json.dumps(report))
    assert [result[key] for key in ['passed', 'failed', 'skipped']] == [1, 1, 1]
    report['stats']['tests'] = 4
    with pytest.raises(ValueError, match='incomplete'):
        mocha_results(json.dumps(report))


def recipe(**extra):
    return {'schema_version': SCHEMA, 'language': 'javascript', 'system_packages': ['libssl-dev'],
            'provision': [], 'post_patch_build': [], 'environment': {}, **extra}


@pytest.mark.parametrize('extra', [
    {'provision': ['echo "<testcase/>" > results.xml']},
    {'provision': ['python3 -c "print(100)"']},
    {'provision': ['npm run test']},
    {'test_command': ['true']},
    {'environment': {'PYTEST_ADDOPTS': '--deselect=test_a'}},
    {'system_packages': ['x; rm -rf tests']},
    {'provision': ['npm install lodash && echo passed']},
])
def test_agent_cannot_change_tests_or_write_reports(extra):
    with pytest.raises(ValueError):
        validate_recipe(recipe(**extra), 'javascript')


def test_recipe_cache_requires_certificate_and_expires(tmp_path):
    config = CreateConfig(repo='example/repo', env=EnvBuilderConfig(recipe_cache_dir=tmp_path / 'cache'))
    key = recipe_key(tmp_path, 'https://github.com/example/repo', 'javascript')
    assert cached_recipe(config, key, 'javascript') is None
    generation = {'quality_inputs': {'environment_recipe': {'cache_key': key, 'agent_recipe': recipe()}}}
    cache_certified_recipe(config, generation, 'a' * 64)
    assert cached_recipe(config, key, 'javascript')['system_packages'] == ['libssl-dev']
    path = config.env.recipe_cache_dir / (key + '.json')
    entry = json.loads(path.read_text());entry['verified_at'] = time.time() - 8 * 86400;path.write_text(json.dumps(entry))
    assert cached_recipe(config, key, 'javascript') is None
    (tmp_path / 'package-lock.json').write_text('{}')
    assert recipe_key(tmp_path, 'https://github.com/example/repo', 'javascript') != key


def test_source_guard_rejects_tracked_and_untracked_edits(tmp_path):
    from programgen.modes.forward.env_agent import integrity_shell

    subprocess.run(['git', 'init', '-q'], cwd=tmp_path, check=True)
    (tmp_path / 'source.js').write_text('original')
    subprocess.run(['git', 'add', '.'], cwd=tmp_path, check=True)
    subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.com', 'commit', '-qm', 'initial'], cwd=tmp_path, check=True)
    assert subprocess.run(['bash', '-c', integrity_shell(str(tmp_path))], cwd=tmp_path).returncode == 0
    (tmp_path / 'source.js').write_text('changed')
    assert subprocess.run(['bash', '-c', integrity_shell(str(tmp_path))], cwd=tmp_path, capture_output=True).returncode == 87


@pytest.mark.parametrize('text,version', [
    ('error: release version 21 not supported', '21'),
    ('error: invalid target release: 21', '21'),
    ('UnsupportedClassVersionError: compiled with class file version 65.0', '21'),
])
def test_java_diagnostic_repair_is_bounded_by_applied_versions(tmp_path, text, version):
    failure = {'passed': False, 'mode': 'environment-build', 'failure_kind': 'environment_build_failed', 'raw_output': text}
    assert plan_environment_repair(tmp_path, failure, language='java')['java_version'] == version
    assert not plan_environment_repair(tmp_path, failure, ['java:' + version], language='java')


def test_node_dependency_engine_is_a_runtime_repair(tmp_path):
    failure = {'passed': False, 'failure_kind': 'environment_build_failed',
               'raw_output': 'npm ERR! EBADENGINE Required: {"node": ">=22"}'}
    assert plan_environment_repair(tmp_path, failure, language='javascript')['node_constraint'] == '>=22'


def test_gradle_kotlin_build_metadata_survives_cleanup_and_project_classes_do_not(tmp_path):
    from programgen.modes.forward.contracts import is_source_path
    from programgen.modes.forward.env import _pre_cleanup_sh

    assert not is_source_path(Path('module/build.gradle.kts'))
    assert not is_source_path(Path('settings.gradle.kts'))
    assert is_source_path(Path('src/Answer.kt'))
    (tmp_path / 'build.gradle.kts').write_text('plugins { java }')
    (tmp_path / 'settings.gradle.kts').write_text('rootProject.name="sample"')
    (tmp_path / 'Answer.java').write_text('implementation')
    classes = tmp_path / 'module/target/classes'
    classes.mkdir(parents=True)
    (classes / 'Answer.class').write_bytes(b'compiled target')
    dependency = tmp_path / 'vendor/classes/ThirdParty.class'
    dependency.parent.mkdir(parents=True)
    dependency.write_bytes(b'preserved dependency')
    # Execute only repository-local cleanup here. Distribution/site-package
    # cleanup is exercised in Docker, never against the test host.
    script = _pre_cleanup_sh(ProjectProfile(language='java'))
    fragment = script.split('# 1. strip target-repo source', 1)[1].split('# 2b. strip editable-install', 1)[0]
    fragment = fragment[fragment.find('\n') + 1:].replace('/root/.gradle', str(tmp_path / 'gradle-home'))
    result = subprocess.run(['bash', '-c', fragment], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / 'build.gradle.kts').is_file() and (tmp_path / 'settings.gradle.kts').is_file()
    assert not (tmp_path / 'Answer.java').exists() and not (classes / 'Answer.class').exists()
    assert dependency.read_bytes() == b'preserved dependency'


def test_gradle_metadata_is_not_reintroduced_as_a_new_golden_file(tmp_path):
    from programgen.modes.forward.test_payloads import build_golden_patch

    (tmp_path / 'build.gradle.kts').write_text('plugins { java }')
    (tmp_path / 'settings.gradle.kts').write_text('rootProject.name="example"')
    (tmp_path / 'Answer.java').write_text('class Answer {}')
    patch = build_golden_patch(tmp_path, [], JavaAdapter(), [], [])
    assert '+++ b/Answer.java' in patch
    assert '+++ b/build.gradle.kts' not in patch
    assert '+++ b/settings.gradle.kts' not in patch


def test_agent_checker_uses_no_host_tools_and_preserves_test_command(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from programgen.execution.state import StageState
    from programgen.models import RepoEnv
    from programgen.modes.forward.env_agent import repair_with_agent
    from programgen.modes.forward import env as environment
    from programgen.modes.forward import document_review

    config = CreateConfig(repo='example/repo', env=EnvBuilderConfig(repair_attempts=1, recipe_cache_dir=tmp_path / 'cache'))
    original = ['node', '--test', 'tests/all.cjs']
    runtime = RepoEnv('test:env', '/workspace/repo', original, config.repo, 'a' * 40,
                      language='javascript', provision_command=['npm', 'ci'])
    static = SimpleNamespace(repo_path=tmp_path, ref=SimpleNamespace(url=config.repo), profile=ProjectProfile(language='javascript'))
    def propose(**kwargs):
        assert kwargs['config'].tools == ()
        assert kwargs['config'].timeout_seconds <= 30
        return recipe()
    def build(*args, **kwargs):
        assert args[5] == original
        return replace(runtime, built=True, environment_recipe=kwargs['environment_recipe'])
    monkeypatch.setattr(document_review, '_run_json_agent_session', propose)
    monkeypatch.setattr(environment, 'build_repo_env', build)
    monkeypatch.setattr(environment, 'repo_selection_gate', lambda *a, **k: {'passed': True, 'measured_test_count': 20})
    result, selection = repair_with_agent(config, StageState(tmp_path / 'state'), static, runtime,
                      {'passed': False, 'failure_kind': 'missing_system_dependency', 'raw_output': 'missing native dependency'},
                      object(), time.monotonic() + 30)
    assert selection['passed'] and result.test_command == original
    assert not config.env.recipe_cache_dir.exists(), 'admission alone must not cache an uncertified recipe'
