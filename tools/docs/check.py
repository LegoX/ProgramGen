#!/usr/bin/env python3
"""Check documentation links, bilingual structure and generated site inputs."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
from html.parser import HTMLParser
import json
import runpy
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
try:
    from .build import anchors, guide_sections, declared_anchors
    from .facts import generated_errors
    from .previews import PREVIEW_FILES
except ImportError:
    from build import anchors, guide_sections, declared_anchors
    from facts import generated_errors
    from previews import PREVIEW_FILES


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.ids, self.links = [], []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get('id'):
            self.ids.append(attrs['id'])
        for name in ('href', 'src'):
            if attrs.get(name):
                self.links.append(attrs[name])
        for source in attrs.get('srcset', '').split(','):
            if source.strip():
                self.links.append(source.strip().split()[0])


def check(repo, site=None):
    errors = generated_errors(repo)
    md = MarkdownIt('commonmark').enable('table')
    files = ['README.md', 'README.zh-CN.md', 'docs/en.md', 'docs/zh-CN.md',
             'CONTRIBUTING.md', 'tools/docs/README.md']
    for relative in files:
        path = repo / relative
        links = []
        for token in md.parse(path.read_text()):
            if token.type == 'html_block':
                links.extend(Page(token.content).links)
            for child in token.children or []:
                if child.type == 'html_inline':
                    links.extend(Page(child.content).links)
                if child.type not in {'link_open', 'image'}:
                    continue
                links.append(child.attrGet('href' if child.type == 'link_open' else 'src') or '')
        for link in links:
            parsed = urlsplit(link)
            if parsed.scheme or parsed.netloc:
                continue
            target = (path.parent / unquote(parsed.path)).resolve() if parsed.path else path
            if not target.exists():
                errors.append(f'{relative}: missing {target.relative_to(repo)}')
            elif parsed.fragment and target.suffix == '.md':
                ids = {ident for _, _, ident in anchors(target.read_text())}
                if unquote(parsed.fragment) not in ids:
                    errors.append(f'{relative}: missing anchor {parsed.path}#{parsed.fragment}')
    for first, second in [('README.md', 'README.zh-CN.md'), ('docs/en.md', 'docs/zh-CN.md')]:
        for name in (first, second):
            values = list(declared_anchors((repo / name).read_text()).values())
            if len(values) != len(set(values)):
                errors.append(f'{name}: duplicate stable identifier')
        keys = [set(declared_anchors((repo / name).read_text()).values()) for name in (first, second)]
        if keys[0] != keys[1]:
            errors.append(f'Stable identifiers differ: {first}, {second}')
    # A reader must get the same install and first-generation commands at every entry point.
    for marker in ('git clone https://github.com/LegoX/ProgramGen.git',
                   'programgen create --repo pallets/itsdangerous --check'):
        snippets = []
        for name in files[:4]:
            matches = [token.content.strip() for token in md.parse((repo / name).read_text())
                       if token.type == 'fence' and token.info == 'bash' and marker in token.content]
            if len(matches) != 1:
                errors.append(f'{name}: missing or ambiguous first-run command')
            else:
                snippets.append('\n'.join(line for line in matches[0].splitlines()
                                          if not line.lstrip().startswith('#')))
        if len(set(snippets)) > 1:
            errors.append('First-run commands differ between README and guides: ' + marker)
    page_count = 0
    if site:
        pages = {path.resolve(): Page(path.read_text()) for path in site.rglob('*.html')}
        page_count = len(pages)
        if page_count != 4:
            errors.append('Expected two landing pages and two complete guides')
        for path, page in pages.items():
            duplicates = [ident for ident, count in Counter(page.ids).items() if count > 1]
            if duplicates:
                errors.append(f'{path}: duplicate IDs {duplicates}')
            for link in page.links:
                parsed = urlsplit(link)
                if parsed.scheme or parsed.netloc:
                    continue
                target = ((site / unquote(parsed.path).lstrip('/')) if parsed.path.startswith('/') else path.parent / unquote(parsed.path)) if parsed.path else path
                if target.is_dir():
                    target = target / 'index.html'
                target = target.resolve()
                if not target.exists():
                    errors.append(f'{path.relative_to(site)}: missing {link}')
                elif parsed.fragment and target in pages and unquote(parsed.fragment) not in pages[target].ids:
                    errors.append(f'{path.relative_to(site)}: missing anchor {link}')
        downloads = ['configs/reverse.toml', 'configs/forward.toml', 'examples/candidate.jsonl', 'LICENSE']
        if (repo / 'docs/previews.json').exists():
            downloads.append('docs/previews.json')
        for relative in downloads:
            if (repo / relative).read_bytes() != (site / 'assets' / Path(relative).name).read_bytes():
                errors.append(f'Download differs from source: {relative}')
        snapshots = json.loads((repo / 'docs/previews.json').read_text()) if (repo / 'docs/previews.json').exists() else {}
        for case in snapshots.get('cases', []):
            for field, (filename, _) in PREVIEW_FILES.items():
                relative = case.get(field)
                if relative and relative == f'previews/{case["mode"]}/' + filename:
                    if (repo / 'docs' / relative).read_bytes() != (site / 'assets' / relative).read_bytes():
                        errors.append('Download differs from source: docs/' + relative)
        manifest = json.loads((site / 'build-info.json').read_text())
        with tempfile.TemporaryDirectory() as temporary:
            expected = Path(temporary) / 'starter.zip'
            runpy.run_path(str(repo / 'tools/build_starter.py'))['build_starter'](repo, expected)
            actual = site / 'assets/programgen-starter.zip'
            if not actual.is_file() or actual.read_bytes() != expected.read_bytes():
                errors.append('Starter download differs from current release sources')
        for relative, digest in manifest['source_files'].items():
            if hashlib.sha256((repo / relative).read_bytes()).hexdigest() != digest:
                errors.append(f'Build is stale: {relative}')
    return {'passed': not errors, 'source_files': len(files), 'guide_sections_per_language': len(guide_sections(repo, 'en')), 'html_pages': page_count, 'errors': errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--site', type=Path)
    parser.add_argument('--write', action='store_true', help='Synchronize quality, budgets and package installation versions.')
    args = parser.parse_args()
    if args.write:
        generated_errors(args.source_root.resolve(), write=True)
    result = check(args.source_root.resolve(), args.site.resolve() if args.site else None)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result['passed'] else 1)


if __name__ == '__main__':
    main()
