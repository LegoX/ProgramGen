"""Documentation facts and stable identifiers survive normal editing."""
import shutil
import hashlib
import json
from pathlib import Path
import pytest
pytest.importorskip('markdown_it')
from tools.docs.build import build, sections
from tools.docs.check import check
from tools.docs.facts import generated_errors
ROOT=Path(__file__).parents[1]

@pytest.fixture
def docs_source(tmp_path):
    root=tmp_path/'source';root.mkdir()
    for name in ['src','docs','configs','tools','examples']:
        shutil.copytree(ROOT/name,root/name,ignore=shutil.ignore_patterns('.local','__pycache__'))
    for name in ['README.md','README.zh-CN.md','CONTRIBUTING.md','pyproject.toml','LICENSE']:
        shutil.copyfile(ROOT/name,root/name)
    return root

def test_current_documentation_matches_code_and_links():
    assert check(ROOT)['passed']


def test_responsive_readme_image_paths_are_checked(docs_source):
    mobile = docs_source / 'docs/assets/programgen-overview-mobile.svg'
    mobile.unlink()
    result = check(docs_source)
    assert not result['passed']
    assert any('programgen-overview-mobile.svg' in error for error in result['errors'])


def test_local_starter_uses_release_version_without_installation_chapter(docs_source, tmp_path):
    import re
    import zipfile
    path = docs_source / 'pyproject.toml'
    path.write_text(re.sub(r'^version = ".*"$', 'version = "9.8.7"', path.read_text(),
                           count=1, flags=re.MULTILINE))
    site = tmp_path / 'site'
    build(docs_source, site)
    with zipfile.ZipFile(site / 'assets/programgen-starter.zip') as archive:
        manifest = json.loads(archive.read('programgen-starter/manifest.json'))
        assert manifest['version'] == '9.8.7'
        for name in ('README.md', 'README.zh-CN.md'):
            body = archive.read('programgen-starter/' + name)
            assert 'programgen-9.8.7-py3-none-any.whl' in body.decode()
            assert manifest['files'][name] == hashlib.sha256(body).hexdigest()
    assert check(docs_source, site)['passed']

def test_swapping_pass_rate_and_coverage_is_rejected(docs_source):
    path=docs_source/'docs/en.md'
    text=path.read_text().replace('pass rate at least 90%','pass rate at least 50%').replace('Python test coverage at least 50%','Python test coverage at least 90%')
    path.write_text(text)
    assert not check(docs_source)['passed']
    assert any('quality-table' in error for error in generated_errors(docs_source))

def test_budget_edits_and_missing_local_presets_are_detected(docs_source):
    path=docs_source/'docs/en.md'
    path.write_text(path.read_text().replace('5,400 / 80','5,400 / 40'))
    assert any('budgets' in error for error in generated_errors(docs_source))

def test_policy_change_requires_documentation_refresh(docs_source,tmp_path):
    path=docs_source/'src/verification/policy.py'
    path.write_text(path.read_text().replace('PB_MIN_TESTS = 200','PB_MIN_TESTS = 250'))
    with pytest.raises(ValueError,match='facts are stale'):
        build(docs_source,tmp_path/'site')
    assert generated_errors(docs_source,write=True)==[]
    assert generated_errors(docs_source)==[]

def test_reordering_and_inserting_sections_does_not_change_targets(docs_source,tmp_path):
    for name in ['README.md','README.zh-CN.md','docs/en.md','docs/zh-CN.md']:
        path=docs_source/name
        preface,blocks=sections(path.read_text())
        items=list(blocks.items())
        items=items[1:]+items[:1]
        text=preface+'\n\n'+''.join(f'<!-- section:{key} -->\n## {title}\n{body}\n\n' for key,(title,body) in items)
        if name.startswith('docs/'):
            text+='<!-- section:editing-example -->\n## Editing example\n\nA harmless added section.\n'
        path.write_text(text)
    output=tmp_path/'site'
    build(docs_source,output)
    assert check(docs_source,output)['passed']
    for name in ['guide/index.html','zh/guide/index.html']:
        text=(output/name).read_text()
        assert 'id="editing-example"' in text and 'id="quality-and-verification"' in text
    assert '/guide/#your-first-task' in (output/'index.html').read_text()

def test_two_configurations_are_prepared_in_mixed_walkthrough():
    for name in ['docs/en.md','docs/zh-CN.md']:
        text=(ROOT/name).read_text()
        for mode in ['reverse','forward']:
            assert f'cp ../ProgramGen/configs/{mode}.toml {mode}.toml' in text

def test_preview_evidence_cannot_swap_benchmarks_or_weaken_controls():
    from tools.docs.previews import validate
    from tools.docs.facts import facts
    cases=[]
    for mode,benchmark in [('reverse','ProgramBench'),('forward','NL2Repo')]:
        cases.append({'mode':mode,'benchmark':benchmark,'repo':'owner/repo','commit':'a'*40,
                      'origin':'current-produce','certified':True,'test_count':200,'category_count':8,
                      'spec_words':600,'instruction_excerpt':'Example task.','directory':'task/',
                      'certificate_sha256':'b'*64,'controls':{'gold':1.0,'rerun':1.0,'dummy':0.0,'copied-reference':0.0}})
    assert validate({'cases':cases},facts(ROOT))==[]
    cases[0]['benchmark']='NL2Repo'
    assert validate({'cases':cases},facts(ROOT))
    cases[0]['benchmark']='ProgramBench';cases[0]['controls']['gold']=0.99
    assert validate({'cases':cases},facts(ROOT))

def test_preview_snapshot_changes_and_stale_downloads_are_detected(docs_source,tmp_path):
    output=tmp_path/'site'
    build(docs_source,output)
    snapshot=docs_source/'docs/previews.json'
    manifest=json.loads((output/'build-info.json').read_text())
    assert manifest['source_files']['docs/previews.json']==hashlib.sha256(snapshot.read_bytes()).hexdigest()
    assert check(docs_source,output)['passed']
    (output/'assets/previews.json').write_text('{}\n')
    assert 'Download differs from source: docs/previews.json' in check(docs_source,output)['errors']
    snapshot.write_text(snapshot.read_text()+'\n')
    assert 'Build is stale: docs/previews.json' in check(docs_source,output)['errors']

def test_original_preview_files_are_hashed_and_linked(docs_source,tmp_path):
    data=json.loads((docs_source/'docs/previews.json').read_text())
    output=tmp_path/'site'
    manifest=build(docs_source,output)
    for case in data['cases']:
        assert len(case['directory'].splitlines())==6
        assert '.programgen-verification' not in case['directory']
        for field in ['instruction_file','task_config_file','certified_instruction_file']:
            if field not in case:
                continue
            source=docs_source/'docs'/case[field]
            assert manifest['source_files']['docs/'+case[field]]==hashlib.sha256(source.read_bytes()).hexdigest()
            assert (output/'assets'/case[field]).read_bytes()==source.read_bytes()
        html=(output/'guide/index.html').read_text()
        assert 'id="'+case['mode']+'-task-example"' in html
    assert check(docs_source,output)['passed']
    instruction=docs_source/'docs'/data['cases'][0]['instruction_file']
    instruction.write_text(instruction.read_text()+'\nChanged artifact.\n')
    with pytest.raises(ValueError,match='Preview file differs'):
        build(docs_source,tmp_path/'stale')


def test_reverse_template_matches_exporter_and_keeps_original_evidence(docs_source, tmp_path):
    from tools.docs.previews import reverse_instruction, validate
    from tools.docs.facts import facts
    data = json.loads((docs_source / 'docs/previews.json').read_text())
    case = data['cases'][0]
    instruction = docs_source / 'docs' / case['instruction_file']
    original = docs_source / 'docs' / case['certified_instruction_file']
    assert case['instruction_kind'] == 'template'
    assert instruction.read_text() == reverse_instruction(docs_source)
    assert '## Cleanroom Rules' in instruction.read_text()
    assert case['repo'] not in instruction.read_text()
    assert case['repo'] in original.read_text()
    assert hashlib.sha256(original.read_bytes()).hexdigest() == case['certified_instruction_sha256']
    output = tmp_path / 'site'
    build(docs_source, output)
    for page in output.rglob('*.html'):
        assert '0.3.3' not in page.read_text()
    assert (output / 'assets' / case['certified_instruction_file']).read_bytes() == original.read_bytes()
    # Updating a digest cannot disguise a stale template.
    instruction.write_text(instruction.read_text() + '\nOutdated instructions.\n')
    case['instruction_sha256'] = hashlib.sha256(instruction.read_bytes()).hexdigest()
    assert 'Reverse instruction template differs from the exporter' in validate(data, facts(docs_source), docs_source)


@pytest.mark.parametrize('change', ['missing', 'path', 'contents'])
def test_template_evidence_cannot_be_dropped_relocated_or_rewritten(docs_source, change):
    from tools.docs.previews import validate
    from tools.docs.facts import facts
    data = json.loads((docs_source / 'docs/previews.json').read_text())
    case = data['cases'][0]
    if change == 'missing':
        del case['certified_instruction_file']
    elif change == 'path':
        case['certified_instruction_file'] = '../instruction.md'
    else:
        (docs_source / 'docs' / case['certified_instruction_file']).write_text('changed')
    assert validate(data, facts(docs_source), docs_source)


def test_archived_instruction_download_is_checked(docs_source, tmp_path):
    output = tmp_path / 'site'
    build(docs_source, output)
    relative = 'previews/reverse/certified-instruction.md'
    (output / 'assets' / relative).write_text('changed')
    assert 'Download differs from source: docs/' + relative in check(docs_source, output)['errors']

def test_preview_files_cannot_escape_the_snapshot_directory(docs_source):
    from tools.docs.previews import validate
    from tools.docs.facts import facts
    data=json.loads((docs_source/'docs/previews.json').read_text())
    data['cases'][0]['task_config_file']='../../pyproject.toml'
    assert 'Invalid preview file path: task_config_file' in validate(data,facts(docs_source),docs_source)


def test_historical_preview_cannot_claim_the_new_runtime_policy(docs_source):
    from tools.docs.previews import validate
    data = json.loads((docs_source / 'docs/previews.json').read_text())
    from tools.docs.facts import facts
    values = facts(docs_source)
    assert validate(data, values, docs_source) == []
    data['cases'][0]['certification_policy'] = values['policy_version']
    assert 'Approved snapshot certification policy was changed' in validate(data, values, docs_source)

def test_slogan_and_package_description_cannot_drift(docs_source):
    path=docs_source/'README.md'
    path.write_text(path.read_text().replace('Scalable Environment Construction for Agents That Develop Software from Scratch', 'Unconfirmed slogan.',1))
    assert any('slogan' in error for error in generated_errors(docs_source))
    assert generated_errors(docs_source,write=True)==[]
    path=docs_source/'pyproject.toml'
    path.write_text(path.read_text().replace('Scalable Environment Construction for Agents That Develop Software from Scratch', 'Old package description.',1))
    assert 'Package description differs from the confirmed slogan' in generated_errors(docs_source)

def test_task_and_capability_concurrency_are_documented_separately():
    from tools.docs.facts import facts
    values=facts(ROOT)
    for name in ['docs/en.md','docs/zh-CN.md']:
        lines=(ROOT/name).read_text().splitlines()
        workers=next(line for line in lines if line.startswith('| `[produce].workers`'))
        capabilities=next(line for line in lines if line.startswith('| `[docs].capability_workers`'))
        assert f'| {values["workers"]} |' in workers
        assert f'| {values["capability_workers"]}' in capabilities


def test_starter_download_is_bound_to_sources(docs_source, tmp_path):
    site = tmp_path / 'site'
    manifest = build(docs_source, site)
    assert 'tools/build_starter.py' in manifest['source_files']
    assert 'tools/tested-constraints.txt' in manifest['source_files']
    assert 'tools/images/Dockerfile' in manifest['source_files']
    assert 'tools/docs/locales.json' in manifest['source_files']
    for page in ['guide/index.html', 'zh/guide/index.html']:
        assert 'href="/assets/programgen-starter.zip"' not in (site / page).read_text()
    assert check(docs_source, site)['passed']
    (site / 'assets/programgen-starter.zip').write_bytes(b'outdated download')
    assert 'Starter download differs from current release sources' in check(docs_source, site)['errors']


def test_first_run_command_drift_is_detected(docs_source):
    path = docs_source / 'README.zh-CN.md'
    path.write_text(path.read_text().replace('672971d66a2ef9f85151e53283113f33d642dabd', 'a' * 40))
    assert any('First-run commands differ' in e for e in check(docs_source)['errors'])


def test_preview_policy_date_and_original_metadata_are_checked(docs_source):
    from tools.docs.previews import validate
    from tools.docs.facts import facts
    path = docs_source / 'docs/previews.json'
    data = json.loads(path.read_text())
    assert validate(data, facts(docs_source), docs_source) == []
    for field, value, error in [
        ('certification_policy', 'obsolete-policy', 'policy differs'),
        ('certified_on', 'invalid-date', 'certification date'),
        ('commit', 'a' * 40, 'certified source'),
    ]:
        changed = json.loads(path.read_text())
        changed['cases'][0][field] = value
        assert any(error in e for e in validate(changed, facts(docs_source), docs_source))


def test_protected_and_public_builds_have_appropriate_index_metadata(docs_source, tmp_path):
    for protected in (True, False):
        output = tmp_path / str(protected)
        build(docs_source, output, require_login=protected)
        page = (output / 'zh/guide/index.html').read_text()
        assert 'rel="canonical" href="https://programgen-public-docs.pages.dev/zh/guide/"' in page
        assert 'hreflang="en"' in page and 'hreflang="zh-CN"' in page
        assert ('noindex,nofollow' in page) is protected
        assert ('Disallow: /' in (output / 'robots.txt').read_text()) is protected
        assert (output / 'sitemap.xml').exists() is not protected


def test_mode_summary_uses_named_rows_not_table_position(docs_source, tmp_path):
    for name in ('README.md', 'README.zh-CN.md'):
        path = docs_source / name
        original = path.read_text()
        block = sections(original)[1]['two-task-modes'][1]
        lines = block.splitlines()
        indexes = [i for i, line in enumerate(lines) if line.startswith('|')][2:]
        rows = [lines[i] for i in indexes]
        for i, value in zip(indexes, reversed(rows)):
            lines[i] = value
        path.write_text(original.replace(block, '\n'.join(lines)))
    output = tmp_path / 'site'
    build(docs_source, output)
    page = (output / 'index.html').read_text()
    assert 'Reproduce a program&#x27;s observable behavior' in page or "Reproduce a program's observable behavior" in page


@pytest.mark.parametrize('kind', ['advantages', 'extension-intro', 'extension-summary'])
@pytest.mark.parametrize('name', ['README.md', 'README.zh-CN.md', 'docs/en.md', 'docs/zh-CN.md'])
def test_shared_claims_cannot_drift_between_entry_points(docs_source, name, kind):
    path = docs_source / name
    marker = f'<!-- generated:{kind} -->'
    path.write_text(path.read_text().replace(marker, marker + '\nUnreviewed claim.'))
    assert any(kind + ' differs' in e for e in check(docs_source)['errors'])


def test_dummy_control_count_follows_code_and_requires_doc_refresh(docs_source, tmp_path):
    from tools.docs.facts import facts
    from programgen.modes.reverse.behavior_tests import _DUMMY_EXECUTABLES
    count = len(_DUMMY_EXECUTABLES)
    assert facts(docs_source)['reverse_dummy_controls'] == count
    source = docs_source / 'src/modes/reverse/behavior_tests.py'
    source.write_text(source.read_text().replace('    ("exit0-empty",',
        '    ("documentation-test-control", "unused"),\n    ("exit0-empty",', 1))
    assert facts(docs_source)['reverse_dummy_controls'] == count + 1
    with pytest.raises(ValueError, match='facts are stale'):
        build(docs_source, tmp_path / 'stale')
    assert generated_errors(docs_source, write=True) == []
    assert generated_errors(docs_source) == []
    for name in ('README.md', 'docs/en.md'):
        assert f'{count + 1} simple' in (docs_source / name).read_text()
    manifest = build(docs_source, tmp_path / 'site')
    assert manifest['source_files']['src/modes/reverse/behavior_tests.py'] == hashlib.sha256(source.read_bytes()).hexdigest()


@pytest.mark.parametrize('name', ['docs/en.md', 'docs/zh-CN.md'])
def test_extension_directions_are_reviewed_and_not_builtin_modes(docs_source, name):
    text = (docs_source / name).read_text()
    assert '<!-- section:extension-directions -->' in text
    assert 'Design sources and related work' not in text and '设计来源与相关工作' not in text
    table = text.split('<!-- generated:extension-directions -->')[1].split('<!-- endgenerated:extension-directions -->')[0]
    assert len([line for line in table.splitlines() if line.startswith('|')]) == 6
    path = docs_source / name
    path.write_text(text.replace('<!-- generated:extension-directions -->',
                                '<!-- generated:extension-directions -->\nAlready available.'))
    assert any('extension-directions differs' in e for e in check(docs_source)['errors'])


@pytest.mark.parametrize('language,readme,guide', [('en', 'README.md', 'docs/en.md'),
                                               ('zh-CN', 'README.zh-CN.md', 'docs/zh-CN.md')])
def test_opening_stays_compact_with_four_concrete_advantages(language, readme, guide):
    from markdown_it import MarkdownIt
    content = sections((ROOT / readme).read_text())[1]['why-programgen'][1]
    assert sum(token.type == 'list_item_open' for token in MarkdownIt().parse(content)) == 4
    # Measure visible prose, excluding Markdown markers and link destinations.
    content = ' '.join(child.content for token in MarkdownIt().parse(content)
                       for child in token.children or [] if child.type in {'text', 'code_inline'})
    assert (len(content.split()) <= 130 if language == 'en' else len(content) <= 400)
    opening = sections((ROOT / guide).read_text())[1]['understand-programgen'][1]
    opening = ' '.join(child.content for token in MarkdownIt().enable('table').parse(opening)
                       for child in token.children or [] if child.type in {'text', 'code_inline'})
    assert (len(opening.split()) <= 600 if language == 'en' else len(opening) <= 1700)


@pytest.mark.parametrize('name', ['README.md', 'README.zh-CN.md', 'docs/en.md', 'docs/zh-CN.md'])
def test_opening_links_to_extension_without_claiming_extra_modes(name):
    import re
    text = (ROOT / name).read_text()
    intro = re.search(r'<!-- generated:extension-intro -->\n(.*?)\n<!-- endgenerated:extension-intro -->', text, re.S).group(1)
    expected = '#use-tasks-and-extend-task-modes' if name in ('README.md', 'docs/en.md') else '#使用与扩展更多任务模式'
    assert expected in intro
    assert '{extension_url}' not in intro
    assert text.index('<!-- generated:extension-intro -->') < text.index('<!-- section:your-first-task -->' if name.startswith('docs/') else '<!-- section:two-task-modes -->')


def test_guides_do_not_reintroduce_retired_python_reference_support():
    for name in ('docs/en.md', 'docs/zh-CN.md'):
        text = (ROOT / name).read_text()
        assert 'Default Reverse Python reference builds include' not in text
        assert '默认 Reverse Python 参考构建会携带' not in text
        assert 'Historical preview certificates describe their original runs; they do not certify' not in text
        assert '旧版隔离策略' in text or 'older isolation policy' in text


@pytest.mark.parametrize('name', ['docs/en.md', 'docs/zh-CN.md'])
def test_guide_focuses_on_mode_extension_and_removes_secondary_walkthroughs(name):
    from markdown_it import MarkdownIt
    text = (ROOT / name).read_text()
    assert '<!-- section:installed-package -->' not in text
    assert '<!-- section:first-run-time-and-recovery -->' not in text
    assert 'PyPI' not in text
    extension = sections(text)[1]['use-and-extend-tasks'][1]
    assert not any(token.type == 'fence' for token in MarkdownIt().parse(extension))
    for key in ('shared-pipeline-design', 'where-to-extend-the-project', 'adding-a-mode'):
        assert f'<!-- section:{key} -->' in extension
    for hook in ('check_buildability', 'promote', 'evaluate_quality', 'publish'):
        assert f'`{hook}`' in extension
    for path in ('modes/base.py', 'modes/registry.py', 'pipeline.py', 'production.py',
                 'verification/', 'artifacts/', 'resources/prompts/'):
        assert (ROOT / 'src' / path).exists()
        assert path in extension


@pytest.mark.parametrize('relative',['README.md','README.zh-CN.md','docs/en.md','docs/zh-CN.md'])
def test_model_setup_snippets_match_both_presets(relative):
    import re
    import tomllib
    text=(ROOT/relative).read_text()
    block=re.search(r'<!-- generated:model-setup -->\n```toml\n(.*?)\n```',text,re.S).group(1)
    agent=tomllib.loads(block)['agent']
    for mode in ('reverse','forward'):
        preset=tomllib.loads((ROOT/'configs'/f'{mode}.toml').read_text())
        assert agent['api_base_url']==preset['agent']['api_base_url']
        assert agent['model']==preset['agent']['model']
    output=re.search(r'<!-- generated:success-output -->\n```json\n(.*?)\n```',text,re.S).group(1)
    assert json.loads(output)=={'certified':True,'mode':'forward','status':'promoted','task_dir':'tasks/.../harbor/pallets__itsdangerous.672971d'}


def test_readme_previews_link_original_instructions_and_mode_setup():
    data=json.loads((ROOT/'docs/previews.json').read_text())
    for language,name in [('en','README.md'),('zh-CN','README.zh-CN.md')]:
        text=(ROOT/name).read_text()
        for case in data['cases']:
            assert case['readme_goal'][language] in text
            assert f'(docs/{case["instruction_file"]})' in text
            assert f'(configs/{case["mode"]}.toml)' in text
        assert text.index('(configs/reverse.toml)')<text.index('<!-- section:quickstart -->')
        assert 'tests/test.sh' in text and 'solution/' in text


def test_bilingual_setup_or_output_drift_is_rejected(docs_source):
    path=docs_source/'README.zh-CN.md'
    path.write_text(path.read_text().replace('"https://your-api.example/v1"','"https://wrong.example/v1"'))
    assert any('model-setup' in e for e in check(docs_source)['errors'])
    generated_errors(docs_source,write=True)
    path.write_text(path.read_text().replace('"certified": true','"certified": false'))
    assert any('success-output' in e for e in check(docs_source)['errors'])


def test_contribution_paths_point_to_real_files_and_specific_checks():
    text=(ROOT/'CONTRIBUTING.md').read_text()
    for title in ('Documentation changes','Language support','Generation and verification changes','Distribution changes'):
        assert '## '+title in text
    for name in ('tests/test_docs.py','tests/test_docs_browser.py','tests/test_multilang_environment.py','tests/test_distribution_payload.py'):
        assert (ROOT/name).is_file() and name in text
