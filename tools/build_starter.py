#!/usr/bin/env python3
"""Build a deterministic, credential-free companion to an installed wheel."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import tomllib
import zipfile


def build_starter(repo: Path, output: Path) -> dict:
    repo = repo.resolve()
    version = tomllib.loads((repo / 'pyproject.toml').read_text())['project']['version']
    files = {name: (repo / source).read_bytes() for name, source in {
        'LICENSE': 'LICENSE', 'constraints.txt': 'tools/tested-constraints.txt',
        'images/Dockerfile': 'tools/images/Dockerfile',
    }.items()}
    candidates = [json.loads(line) for line in (repo / 'examples/candidate.jsonl').read_text().splitlines() if line.strip()]
    for mode, target in [('reverse', '1password/typeshare'), ('forward', 'pallets/itsdangerous')]:
        row = next(row for row in candidates if row['mode'] == mode and row['repo'].lower() == target.lower())
        files[f'{mode}/candidates.jsonl'] = (json.dumps(row, sort_keys=True) + '\n').encode()
        config = (repo / f'configs/{mode}.toml').read_text()
        config = config.replace('# Copy examples/candidate.jsonl there as candidates.jsonl (10 inputs per mode).',
                                '# This starter includes one pinned candidate in candidates.jsonl.')
        config = config.replace('# Select the ten ' + mode + ' rows from the mixed example input.',
                                '# Select the ' + mode + ' input supplied with this starter.')
        config = config.replace('# From the generator checkout root: docker build -t programgen-toolchain:local -f tools/images/Dockerfile .',
                                '# From the starter root: docker build -t programgen-toolchain:local -f images/Dockerfile .')
        files[f'{mode}/programgen.toml'] = config.encode()
    # Keep local distribution instructions independent of the public guide layout.
    locales = json.loads((repo / 'tools/docs/locales.json').read_text())
    for language, name in [('en', 'README.md'), ('zh-CN', 'README.zh-CN.md')]:
        body = locales[language]['starter_readme'].replace('{version}', version)
        files[name] = body.encode()
    manifest = {'version': version, 'files': {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}}
    files['manifest.json'] = (json.dumps(manifest, indent=2, sort_keys=True) + '\n').encode()
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo('programgen-starter/' + name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    if args.output.resolve().is_relative_to(repo):
        parser.error('write release artifacts outside the source checkout')
    result = build_starter(repo, args.output)
    print(json.dumps({'version': result['version'], 'files': len(result['files']), 'output': str(args.output)}))
