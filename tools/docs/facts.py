"""Derive documented quality and budget values from implementation and presets."""
from __future__ import annotations
import ast
import json
from pathlib import Path
import re
import tomllib
try:
    from .previews import generated_errors as preview_errors
except ImportError:
    from previews import generated_errors as preview_errors


def assignments(path):
    return {node.targets[0].id: ast.literal_eval(node.value)
            for node in ast.parse(path.read_text()).body
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, (ast.Constant, ast.Tuple))}


def defaults(repo, class_name):
    node = next(n for n in ast.parse((repo / 'src/models.py').read_text()).body
                if isinstance(n, ast.ClassDef) and n.name == class_name)
    values = {}
    for field in node.body:
        if isinstance(field, ast.AnnAssign) and isinstance(field.target, ast.Name) and field.value:
            try:
                values[field.target.id] = ast.literal_eval(field.value)
            except (ValueError, TypeError):
                pass
    return values


def facts(repo):
    policy = assignments(repo / 'src/verification/policy.py')
    # Count the declared controls without importing or executing generation code.
    behavior = ast.parse((repo / 'src/modes/reverse/behavior_tests.py').read_text())
    controls = next(node.value for node in behavior.body if isinstance(node, ast.AnnAssign)
                    and isinstance(node.target, ast.Name) and node.target.id == '_DUMMY_EXECUTABLES')
    if not isinstance(controls, (ast.Tuple, ast.List)):
        raise ValueError('Document the new dummy-control declaration format')
    reverse = tomllib.loads((repo / 'configs/reverse.toml').read_text())
    forward = tomllib.loads((repo / 'configs/forward.toml').read_text())
    runtime, env, docs = (defaults(repo, name) for name in ('RuntimeConfig', 'EnvBuilderConfig', 'ForwardDocsConfig'))
    if reverse['produce']['workers'] != forward['produce']['workers']:
        raise ValueError('Document separate concurrency defaults when presets differ')
    for name in ('cpu_limit', 'memory_limit'):
        if reverse['runtime'][name] != forward['runtime'][name]:
            raise ValueError('Document separate runtime limits when presets differ')
    for name in ('timeout_seconds', 'max_turns'):
        if reverse['agent'][name] != forward['agent'][name]:
            raise ValueError('Document separate agent budgets when presets differ')
    for name in ('api_base_url', 'model'):
        if reverse['agent'][name] != forward['agent'][name]:
            raise ValueError('Document separate model setup when presets differ')
    return dict(
        policy_version=policy['POLICY_VERSION'],
        harbor_versions=', '.join(assignments(repo / 'src/artifacts/harbor.py')['SUPPORTED_VERSIONS']),
        agent_endpoint=json.dumps(forward['agent']['api_base_url']),
        agent_model=json.dumps(forward['agent']['model']),
        reverse_min_tests=policy['PB_MIN_TESTS'], reverse_min_categories=policy['PB_MIN_CATEGORIES'],
        reverse_dummy_controls=len(controls.elts),
        forward_min_tests=policy['NL_MIN_TESTS'], forward_min_words=policy['NL_MIN_DOCUMENT_WORDS'],
        forward_pass_pct=round(100 * policy['NL_MIN_PASS_RATE']), forward_coverage_pct=round(100 * policy['NL_MIN_COVERAGE']),
        forward_reward=policy['NL_MIN_FINAL_REWARD'], workers=forward['produce']['workers'],
        cpu=forward['runtime']['cpu_limit'], memory=forward['runtime']['memory_limit'],
        session_seconds=forward['agent']['timeout_seconds'], session_turns=forward['agent']['max_turns'],
        runtime_seconds=forward['runtime'].get('timeout_seconds', runtime['timeout_seconds']),
        task_repairs=forward['create']['max_repair_attempts'], test_attempts=reverse['tests']['max_iters'],
        capability_workers=forward['docs']['capability_workers'],
        capability_cap=forward['docs'].get('max_capabilities', docs['max_capabilities']),
        env_attempts=forward['env'].get('repair_attempts', env['repair_attempts']),
        env_seconds=forward['env'].get('repair_timeout_seconds', env['repair_timeout_seconds']),
        measured_cap=forward['env'].get('max_measured_tests', env['max_measured_tests']),
        document_cap=forward['docs'].get('max_document_words', docs['max_document_words']),
    )


def generated_errors(repo, *, write=False):
    locales = json.loads((repo / 'tools/docs/locales.json').read_text())
    values, errors = facts(repo), []
    metadata = repo / 'pyproject.toml'
    project = tomllib.loads(metadata.read_text())['project'] if metadata.exists() else None
    wheel_pattern = re.compile(r'programgen-\d+\.\d+\.\d+(?:[a-zA-Z0-9.+-]*)?-py3-none-any\.whl')
    for language, names in {'en': ['README.md', 'docs/en.md'], 'zh-CN': ['README.zh-CN.md', 'docs/zh-CN.md']}.items():
        for name in names:
            path = repo / name
            text = path.read_text()
            if project:
                expected_wheel = f'programgen-{project["version"]}-py3-none-any.whl'
                if any(value != expected_wheel for value in wheel_pattern.findall(text)):
                    if write:
                        text = wheel_pattern.sub(expected_wheel, text)
                    else:
                        errors.append(f'{name}: installation command differs from package version')
            kinds = ['slogan', 'advantages', 'reverse-contract', 'extension-intro', 'extension-summary', 'model-setup', 'success-output', 'harbor-runtime', 'lego-rl-intro', 'lego-rl-training']
            kinds += ['quality-summary', 'core-output'] if name.startswith('README') else ['quality-table', 'reverse-gates', 'forward-gates', 'budgets', 'extension-directions']
            for kind in kinds:
                pattern = re.compile(r'(<!-- generated:' + kind + r' -->\n)(.*?)(\n<!-- endgenerated:' + kind + r' -->)', re.S)
                match = pattern.search(text)
                if not match:
                    errors.append(f'{name}: missing generated block {kind}')
                    continue
                extension_anchor = locales[language]['extension_anchor']
                extension_url = (locales[language]['guide'] if name.startswith('README') else '') + '#' + extension_anchor
                expected = locales[language]['generated'][kind].format_map(
                    {**values, 'slogan': locales[language]['slogan'], 'extension_url': extension_url,
                     'lego_rl_logo': ('docs/' if name.startswith('README') else '') + 'assets/legorl_emblem.png'}).strip()
                if match.group(2).strip() != expected:
                    if write:
                        text = text[:match.start(2)] + expected + text[match.end(2):]
                    else:
                        errors.append(f'{name}: {kind} differs from policy or preset values')
            if write:
                path.write_text(text)
    if project:
        slogan = locales['en']['slogan']
        if project['description'] != slogan or slogan not in project['readme']['text']:
            errors.append('Package description differs from the confirmed slogan')
    return errors + preview_errors(repo, values, write=write)
