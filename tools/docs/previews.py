"""Render approved task snapshots consistently in Markdown and on the website."""
from __future__ import annotations
import ast
import html
import json
import math
from pathlib import Path
import re
import textwrap
import hashlib
import tomllib
from datetime import date

LOCALES = json.loads((Path(__file__).parent / "locales.json").read_text())
LABELS = {language: item["preview_labels"] for language, item in LOCALES.items()}

PREVIEW_FILES = {
    'instruction_file': ('instruction.md', 'instruction_sha256'),
    'task_config_file': ('task.toml', 'task_config_sha256'),
    'certified_instruction_file': ('certified-instruction.md', 'certified_instruction_sha256'),
}


def reverse_instruction(repo):
    """Read the literal export template without importing the runtime package."""
    tree = ast.parse((repo / 'src/artifacts/formats.py').read_text())
    renderer = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == '_instruction_md')
    return ast.literal_eval(next(node.value for node in renderer.body if isinstance(node, ast.Return)))


def load(repo):
    path = repo / 'docs/previews.json'
    return json.loads(path.read_text()) if path.exists() else None


def validate(data, values, repo=None):
    errors, seen = [], set()
    for case in data.get('cases', []):
        mode = case.get('mode')
        if mode not in {'reverse', 'forward'} or mode in seen:
            errors.append('Preview must contain one case for each canonical mode')
            continue
        seen.add(mode)
        if case.get('benchmark') != {'reverse': 'ProgramBench', 'forward': 'NL2Repo'}[mode]:
            errors.append('Preview benchmark does not match its task direction')
        if not re.fullmatch(r'[0-9a-f]{40}', case.get('commit', '')):
            errors.append('Preview needs a full source commit')
        if case.get('origin') not in {'current-produce', 'historical-hf'}:
            errors.append('Unknown preview provenance')
        if case.get('certified') and case.get('origin') != 'current-produce':
            errors.append('Historical snapshots cannot claim current generation certification')
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) or
               not math.isfinite(value) or not 0 <= value <= 1 for value in case.get('controls', {}).values()):
            errors.append('Invalid preview control reward')
        if case.get('origin') == 'current-produce':
            controls = case.get('controls', {})
            if not case.get('certified') or controls.get('gold', 0) < (1 if mode == 'reverse' else values['forward_reward']) or controls.get('rerun', 0) < (1 if mode == 'reverse' else values['forward_reward']):
                errors.append('Current task preview lacks complete positive controls')
            if controls.get('dummy', 1) >= (1 if mode == 'reverse' else values['forward_reward']):
                errors.append('Current task preview lacks a rejected empty implementation')
            if mode == 'reverse' and controls.get('copied-reference', 1) >= 1:
                errors.append('Reverse preview lacks a rejected copied reference')
            if case.get('test_count', 0) < values[mode + '_min_tests']:
                errors.append('Preview is below the current measured test floor')
            if mode == 'reverse' and case.get('category_count', 0) < values['reverse_min_categories']:
                errors.append('Reverse preview is below the behavioral category floor')
            if mode == 'forward' and case.get('spec_words', 0) < values['forward_min_words']:
                errors.append('Forward preview is below the specification length floor')
        for field in ('instruction_excerpt', 'directory', 'certificate_sha256'):
            if not case.get(field):
                errors.append('Missing preview field: ' + field)
        if not re.fullmatch(r'[0-9a-f]{64}', case.get('certificate_sha256', '')):
            errors.append('Invalid certificate digest')
        if data.get('schema_version', 1) >= 3:
            if not re.fullmatch(r'\d+\.\d+\.\d+', case.get('programgen_version', '')):
                errors.append('Preview needs its generating package version')
            try:
                date.fromisoformat(case.get('certified_on', ''))
            except ValueError:
                errors.append('Preview needs a valid certification date')
            # Preserve approved 0.3.3 snapshots without claiming that their
            # original configuration satisfies the newer public-Harbor contract.
            approved_snapshot = (case.get('programgen_version'), case.get('certification_policy')) == (
                '0.3.3', 'programgen.production.v3-native-isolation')
            if case.get('programgen_version') == '0.3.3' and not approved_snapshot:
                errors.append('Approved snapshot certification policy was changed')
            if case.get('certification_policy') != values['policy_version'] and not approved_snapshot:
                errors.append('Preview certification policy differs from current policy')
            if set(case.get('behavior_example', {})) != {'en', 'zh-CN'}:
                errors.append('Preview needs bilingual behavior examples')
            if set(case.get('readme_goal', {})) != {'en', 'zh-CN'} or any(
                not isinstance(goal, str) or not goal.strip() for goal in case.get('readme_goal', {}).values()
            ):
                errors.append('Preview needs concise bilingual task goals')
            if mode == 'reverse' and case.get('controls', {}).get('oracle-parity') != 1:
                errors.append('Reverse preview needs reference-service parity')
        if data.get('schema_version', 1) >= 2:
            for field, (filename, digest) in PREVIEW_FILES.items():
                if field == 'certified_instruction_file' and field not in case:
                    continue
                expected = f'previews/{mode}/{filename}'
                if case.get(field) != expected:
                    errors.append('Invalid preview file path: ' + field)
                    continue
                if repo is not None:
                    path = repo / 'docs' / expected
                    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != case.get(digest):
                        errors.append('Preview file differs from recorded artifact: ' + expected)
                    elif field == 'instruction_file' and data.get('schema_version', 1) >= 3:
                        text = ' '.join(path.read_text().split())
                        if any(' '.join(part.split()) not in text for part in case['instruction_excerpt'].split('\n\n')):
                            errors.append('Preview excerpt differs from original instruction')
                        if mode == 'forward' and len(path.read_text().split()) != case['spec_words']:
                            errors.append('Preview specification word count differs from original instruction')
            if repo is not None and case.get('task_config_file') == f'previews/{mode}/task.toml' and (repo / 'docs' / case['task_config_file']).is_file():
                task = tomllib.loads((repo / 'docs' / case['task_config_file']).read_text())
                if task.get('metadata', {}).get('programgen_mode') != mode or task.get('metadata', {}).get('commit') != case['commit']:
                    errors.append('Preview task settings do not match the certified source')
        kind = case.get('instruction_kind', 'artifact')
        if kind not in {'artifact', 'template'}:
            errors.append('Unknown preview instruction kind')
        if kind == 'template':
            if mode != 'reverse' or not case.get('certified_instruction_file'):
                errors.append('Instruction template needs the original certified Reverse instruction')
            if repo is not None and case.get('instruction_file') == 'previews/reverse/instruction.md':
                path = repo / 'docs' / case['instruction_file']
                if path.is_file() and path.read_text() != reverse_instruction(repo):
                    errors.append('Reverse instruction template differs from the exporter')
        if any(path in json.dumps(case) for path in ['/data/', '/var/tmp/', 'ANTHROPIC_API_KEY', 'cfat_']):
            errors.append('Preview contains machine-specific or credential information')
    if seen != {'reverse', 'forward'}:
        errors.append('Both task directions need a preview')
    return errors


def codeblock(text):
    # Use four delimiters because quoted task instructions may contain code fences.
    wrapped = '\n'.join(textwrap.fill(line, 88, replace_whitespace=False, drop_whitespace=False)
                        if len(line) > 100 and not line.startswith((' ', '\t')) else line
                        for line in text.splitlines())
    return '````text\n' + '\n'.join(line.rstrip() for line in wrapped.splitlines()) + '\n````'


def guide(data, language):
    labels = LABELS[language]
    pieces = [labels['intro']]
    for case in data['cases']:
        mode = case['mode']
        pieces += [f'<!-- section:{mode}-task-example -->\n### {LOCALES[language]["mode_names"][mode]}: {case["repo"]}',
                   case['description'][language],
                   f'**{labels["example"]}:** ' + case.get('behavior_example', {}).get(language, ''),
                   f'{labels["source"]}: [{case["repo"]}](https://github.com/{case["repo"]}/tree/{case["commit"]})',
                   f'[{labels["template"] if case.get("instruction_kind") == "template" else labels["read_instruction"]}]({case["instruction_file"]}) · [{labels["read_config"]}]({case["task_config_file"]})',
                   f'**{labels["tree"]}**', codeblock(case['directory']),
                   f'**{labels["evidence"]}**',
                   f'| {labels["check"]} | {labels["result"]} |\n| --- | --- |\n| {labels["tests"]} | {case["test_count"]} |']
        if case.get('category_count'):
            pieces[-1] += f'\n| {labels["categories"]} | {case["category_count"]} |'
        if case.get('spec_words'):
            pieces[-1] += f'\n| {labels["words"]} | {case["spec_words"]} |'
        for key in ['oracle-parity', 'gold', 'rerun', 'dummy', 'copied-reference']:
            if key in case['controls']:
                pieces[-1] += f'\n| {labels[key]} | {case["controls"][key]:.1f} |'
        pieces += [labels['compact_note']]
        if case.get('instruction_kind') == 'template':
            pieces += [labels['template_evidence'] + ' '
                       + f'[{labels["certified_instruction"]}]({case["certified_instruction_file"]}).']
    pieces.append(labels['core_note'])
    return '\n\n'.join(pieces)


def readme(data, language):
    labels = LABELS[language]
    target = ('docs/en.md#' if language == 'en' else 'docs/zh-CN.md#') + labels['readme_anchor']
    title = labels['table_header']
    rows = ['| ' + title + ' |', '| --- | --- | --- |']
    records = []
    for case in data['cases']:
        source = f'https://github.com/{case["repo"]}/tree/{case["commit"]}'
        goal = case['readme_goal'][language]
        instruction = 'docs/' + case['instruction_file']
        title = labels['template'] if case.get('instruction_kind') == 'template' else 'instruction.md'
        rows.append(f'| `{case["mode"]}` · [{case["repo"]}]({source}) | {goal} | [{title}]({instruction}) |')
        status = labels['verified'] if case['certified'] else labels['historical']
        records.append(labels['readme_record'].format(mode=case['mode'], test_count=case['test_count'], status=status))
    return '\n'.join(rows) + '\n\n' + ' · '.join(records) + f'\n\n[{labels["view"]}]({target})'


def generated_errors(repo, values, *, write=False):
    data = load(repo)
    if data is None:
        return []
    errors = validate(data, values, repo)
    for language, files in {'en': ['README.md', 'docs/en.md'], 'zh-CN': ['README.zh-CN.md', 'docs/zh-CN.md']}.items():
        for name in files:
            path = repo / name
            text = path.read_text()
            pattern = re.compile(r'(<!-- generated:task-previews -->\n)(.*?)(\n<!-- endgenerated:task-previews -->)', re.S)
            match = pattern.search(text)
            if not match:
                errors.append(name + ': missing task preview block')
                continue
            expected = (readme if name.startswith('README') else guide)(data, language).strip()
            if match.group(2).strip() != expected:
                if write:
                    text = text[:match.start(2)] + expected + text[match.end(2):]
                else:
                    errors.append(name + ': preview differs from the approved snapshot')
            if write:
                path.write_text(text)
    return errors


def cards(data, language, guide_url):
    if data is None:
        return ''
    labels = LABELS[language]
    output = []
    for case in data['cases']:
        status = labels['verified'] if case['certified'] else labels['historical']
        mode = case['mode']
        provenance = '' if case['certified'] else f'<span class="preview-status">{html.escape(status)}</span>'
        instruction = labels['open_template'] if case.get('instruction_kind') == 'template' else labels['open_instruction']
        output.append(f'<article class="mode-card preview-card" data-preview-mode="{mode}">'
                      f'<div class="preview-meta"><span class="mode-name">{html.escape(LOCALES[language]["mode_names"][mode])}</span>'
                      f'<span>{case["test_count"]} · {html.escape(labels["tests"])}</span></div>'
                      f'<h3><a href="{guide_url}#{mode}-task-example">{html.escape(case["repo"])}</a></h3>'
                      f'<p>{html.escape(case["readme_goal"][language])}</p>'
                      f'<div class="preview-actions"><a class="text-link" href="{guide_url}#{mode}-instruction">{html.escape(instruction)} →</a>'
                      f'<a href="{guide_url}#{mode}-verification">{html.escape(labels["open_checks"])}</a></div>'
                      f'{provenance}</article>')
    return '<div class="mode-grid">' + ''.join(output) + '</div>'


def web(data, language, repo, md):
    """Present long agent instructions without making the guide itself long."""
    labels = LABELS[language]
    output = [f'<p>{html.escape(labels["intro"])}</p>']
    for case in data['cases']:
        mode = case['mode']
        instruction = (repo / 'docs' / case['instruction_file']).read_text()
        tokens = md.parse(instruction)
        # Task headings belong inside the file viewer, not the guide navigation.
        instruction_toc = []
        for index, token in enumerate(tokens):
            if token.type in {'heading_open', 'heading_close'}:
                if token.type == 'heading_open':
                    ident = f'instruction-{mode}-{len(instruction_toc)}'
                    token.attrSet('id', ident)
                    instruction_toc.append((ident, tokens[index + 1].content))
                token.tag = 'h' + str(min(6, int(token.tag[1:]) + 3))
        document = md.renderer.render(tokens, md.options, {})
        document = document.replace('<table>', '<div class="table-wrap"><table>').replace('</table>', '</table></div>')
        settings = (repo / 'docs' / case['task_config_file']).read_text()
        source = f'https://github.com/{case["repo"]}/tree/{case["commit"]}'
        stats = f'{case["test_count"]} {labels["tests"]}'
        if mode == 'reverse':
            stats += f' · {case["category_count"]} {labels["categories"]}'
        else:
            stats += f' · {case["spec_words"]} {labels["words"]}'
        controls = ''.join(f'<tr><td>{html.escape(labels[key])}</td><td>{case["controls"][key]:.1f}</td></tr>'
                           for key in ['oracle-parity', 'gold', 'rerun', 'dummy', 'copied-reference'] if key in case['controls'])
        assets = '/assets/previews/' + mode + '/'
        ui = json.loads((repo / 'tools/docs/locales.json').read_text())[language]
        toc = ''.join(f'<a href="#{ident}">{html.escape(title)}</a>' for ident, title in instruction_toc)
        is_template = case.get('instruction_kind') == 'template'
        instruction_label = labels['template'] if is_template else labels['spec']
        instruction_hint = labels['template_hint'] if is_template else labels['instruction_hint']
        evidence_note = (f'<p>{html.escape(labels["template_evidence"])} '
                         f'<a download href="{assets}certified-instruction.md">{html.escape(labels["certified_instruction"])}</a>.</p>'
                         if is_template else '')
        output.append(f'''<article class="task-example" data-task-mode="{mode}">
<h3 id="{mode}-task-example">{html.escape(LOCALES[language]["mode_names"][case["mode"]])}: {html.escape(case["repo"])}</h3>
<p class="task-goal">{html.escape(case["description"][language])}</p>
<p class="example-behavior"><strong>{html.escape(labels['example'])}:</strong> {html.escape(case.get('behavior_example', {}).get(language, ''))}</p>
<p class="task-source"><a href="{source}">{html.escape(labels["source"])}: {html.escape(case["repo"])}</a> · {html.escape(case["benchmark"])}</p>
<details class="task-file instruction-file" id="{mode}-instruction" data-reading-target><summary><code>instruction.md</code><span>{html.escape(instruction_label)}</span></summary>
<div class="task-file-intro"><p>{html.escape(instruction_hint)}</p><div class="file-actions"><a download href="{assets}instruction.md">{html.escape(labels["download"])} instruction.md ↓</a><button data-expand-instruction aria-pressed="false">{html.escape(ui['expand_instruction'])}</button></div><details class="instruction-toc"><summary>{html.escape(ui['instruction_contents'])}</summary><nav>{toc}</nav></details></div>
<div class="instruction-document" role="region" tabindex="0" aria-label="{html.escape(labels["spec"])}">{document}</div></details>
<details class="task-file settings-file"><summary><code>task.toml</code><span>{html.escape(labels["file_settings"])}</span></summary>
<a class="task-download" download href="{assets}task.toml">{html.escape(labels["download"])} task.toml ↓</a><pre><code class="language-toml">{html.escape(settings)}</code></pre></details>
<div class="task-core"><strong>{html.escape(labels["tree"])}</strong><pre><code class="language-text">{html.escape(case["directory"])}</code></pre></div>
<p class="task-certification"><span class="preview-status">{html.escape(labels["verified"])}</span> {html.escape(stats)}</p>
<details class="task-controls" id="{mode}-verification" data-reading-target><summary>{html.escape(labels["controls"])}</summary><table><thead><tr><th>{html.escape(labels["check"])}</th><th>{html.escape(labels["result"])}</th></tr></thead><tbody>{controls}</tbody></table><p>{html.escape(labels["compact_note"])}</p>{evidence_note}</details></article>''')
    output.append(f'<p class="task-core-note">{html.escape(labels["core_note"])}</p>')
    return '\n'.join(output)
