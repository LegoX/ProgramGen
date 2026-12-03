#!/usr/bin/env python3
"""Export pinned task-source inputs from Hugging Face publication manifests."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import tarfile
from urllib.parse import urlsplit

from huggingface_hub import HfApi, hf_hub_download


def collect(repo: str, revision: str, output: Path, *, workers: int = 6,
            binary_overrides: Path | None = None) -> dict:
    token = os.getenv('HF_TOKEN')
    api = HfApi(token=token)
    revision = api.repo_info(repo, repo_type='dataset', revision=revision).sha
    overrides = {}
    if binary_overrides:
        for line in binary_overrides.read_text().splitlines():
            if line.strip():
                row = json.loads(line)
                if row.get('binary'):
                    overrides[(row['repo'].lower(), row['commit'])] = row['binary']
    inputs, errors, stats, manifest_hashes = {}, [], {}, {}
    # These are external dataset directory names, not accepted ProgramGen modes.
    for source_mode, mode in (('with_binary', 'reverse'), ('without_binary', 'forward')):
        prefix = 'tasks/v1/' + source_mode + '/'
        files = {entry.path: entry for entry in api.list_repo_tree(
            repo, repo_type='dataset', revision=revision,
            path_in_repo=prefix.rstrip('/'), recursive=True,
        ) if hasattr(entry, 'size')}
        archives = {path for path in files if path.endswith('.tar.gz')}
        manifests = sorted(path for path in files if path.endswith('/manifest.jsonl'))

        def read_manifest(name):
            path = Path(hf_hub_download(repo, name, repo_type='dataset',
                                      revision=revision, token=token))
            raw = path.read_bytes()
            return name, hashlib.sha256(raw).hexdigest(), [json.loads(line)
                    for line in raw.decode().splitlines() if line.strip()]

        seen_paths, duplicates, source_rows = set(), 0, 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for manifest, checksum, rows in pool.map(read_manifest, manifests):
                manifest_hashes[manifest] = checksum
                for record in rows:
                    source_rows += 1
                    path = str(record.get('path') or '')
                    if path not in archives:
                        errors.append({'manifest': manifest, 'error': 'manifest archive is missing', 'path': path})
                        continue
                    seen_paths.add(path)
                    key = str(record.get('candidate_key') or record.get('task_key') or '')
                    repository, separator, short_commit = key.partition('@')
                    short_commit = short_commit.split('::', 1)[0]
                    commit = str(record.get('source_commit') or '').lower()
                    if (not separator or not re.fullmatch(r'[^/\s]+/[^/\s]+', repository)
                            or not re.fullmatch(r'[0-9a-f]{40}', commit)
                            or not commit.startswith(short_commit)):
                        errors.append({'manifest': manifest, 'path': path, 'error': 'invalid source identity'})
                        continue
                    if str(record.get('mode', source_mode)).replace('-', '_') != source_mode:
                        errors.append({'path': path, 'error': 'manifest mode differs from directory'})
                        continue
                    lfs = getattr(files[path], 'lfs', None)
                    if lfs is not None and record.get('sha256') != lfs.sha256:
                        errors.append({'path': path, 'error': 'archive checksum differs from manifest'})
                        continue
                    row = {'repo': repository, 'commit': commit, 'mode': mode}
                    binary = record.get('binary') or overrides.get((repository.lower(), commit))
                    if mode == 'reverse' and binary:
                        row['binary'] = str(binary)
                    identity = (repository.lower(), commit, row['mode'], row.get('binary', ''))
                    if identity in inputs:
                        duplicates += 1
                    else:
                        inputs[identity] = row
        recovered = []
        def recover_archive(name):
            path = Path(hf_hub_download(repo, name, repo_type='dataset',
                                      revision=revision, token=token))
            with tarfile.open(path) as archive:
                member = next((item for item in archive if item.isfile()
                               and item.name.endswith('/task_manifest.json')), None)
                if member is None or member.size > 16 * 1024 * 1024:
                    raise ValueError('missing or oversized task manifest: ' + name)
                metadata = json.load(archive.extractfile(member))
            source = metadata.get('source', {})
            repository = '/'.join([source.get('owner', ''), source.get('name', '')]).strip('/')
            if not repository:
                repository = urlsplit(source.get('repo', '')).path.strip('/').removesuffix('.git')
            commit = str(source.get('commit') or '').lower()
            if (not re.fullmatch(r'[^/\s]+/[^/\s]+', repository)
                    or not re.fullmatch(r'[0-9a-f]{40}', commit)):
                raise ValueError('invalid archived source identity: ' + name)
            filename = PurePosixPath(name).name
            if not filename.startswith(repository.replace('/', '__') + '.' + commit[:7]):
                raise ValueError('archive name differs from source metadata: ' + name)
            row = {'repo': repository, 'commit': commit, 'mode': mode}
            binary = metadata.get('generation', {}).get('config', {}).get('binary')
            if mode == 'reverse' and binary:
                row['binary'] = str(binary)
            return name, row, hashlib.sha256(path.read_bytes()).hexdigest()

        missing = sorted(archives - seen_paths)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(recover_archive, name): name for name in missing}
            from concurrent.futures import as_completed
            for future in as_completed(futures):
                try:
                    name, row, checksum = future.result()
                    identity = (row['repo'].lower(), row['commit'], row['mode'], row.get('binary', ''))
                    if identity in inputs:
                        duplicates += 1
                    else:
                        inputs[identity] = row
                    recovered.append({'path': name, 'sha256': checksum})
                    seen_paths.add(name)
                    if len(recovered) % 25 == 0:
                        print(json.dumps({'mode': mode, 'recovered_archives': len(recovered),
                                          'missing_manifest_archives': len(missing)}), flush=True)
                except Exception as exc:
                    errors.append({'path': futures[future], 'error': str(exc)})
        stats[mode] = {'archives': len(archives), 'manifests': len(manifests),
                       'manifest_rows': source_rows, 'duplicate_rows': duplicates,
                       'covered_archive_paths': len(seen_paths), 'recovered_without_publication_manifest': recovered}
    rows = [inputs[key] for key in sorted(inputs)]
    report = {'schema': 'programgen.candidate-export.v1', 'dataset': repo,
              'revision': revision, 'modes': stats, 'rows': len(rows),
              'counts': dict(Counter(row['mode'] for row in rows)),
              'binary_discovery_required': sum(row['mode'] == 'reverse' and 'binary' not in row for row in rows),
              'manifest_hashes': manifest_hashes, 'errors': errors, 'passed': not errors}
    if errors:
        return report
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + '.tmp')
    temporary.write_text(''.join(json.dumps(row, separators=(',', ':')) + '\n' for row in rows))
    temporary.replace(output)
    report['output_sha256'] = hashlib.sha256(output.read_bytes()).hexdigest()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', required=True)
    parser.add_argument('--revision', default='main')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--binary-overrides', type=Path,
                        help='Optional JSONL with exact repo/commit/binary build targets.')
    args = parser.parse_args()
    if args.workers < 1:
        parser.error('workers must be positive')
    report = collect(args.dataset, args.revision, args.output, workers=args.workers,
                     binary_overrides=args.binary_overrides)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({key: report[key] for key in ('passed', 'revision', 'rows', 'counts', 'binary_discovery_required')}))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
