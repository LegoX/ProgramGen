"""Keep the public repository small, English in code, and free of local settings."""
from collections import Counter
import json
from pathlib import Path
import re
import tomllib

ROOT = Path(__file__).parents[1]


def test_exactly_two_public_configuration_examples():
    assert {p.name for p in (ROOT / 'configs').glob('*.toml')} == {
        'reverse.toml', 'forward.toml',
    }


def test_runtime_prompts_tools_and_public_configs_are_english():
    files = list((ROOT / 'src').rglob('*.py')) + list((ROOT / 'src').rglob('*.txt'))
    files += list((ROOT / 'tools').rglob('*.py')) + list((ROOT / 'configs').glob('*.toml'))
    for path in files:
        assert not re.search('[\u3400-\u9fff]', path.read_text()), str(path.relative_to(ROOT))


def test_machine_configuration_is_excluded_from_git_and_source_archives():
    assert '/configs/.local/' in (ROOT / '.gitignore').read_text()
    assert 'prune configs/.local' in (ROOT / 'MANIFEST.in').read_text()


def test_full_inputs_contain_only_pinned_candidate_fields():
    rows = [json.loads(line) for line in (ROOT / 'examples/candidates.full.jsonl').read_text().splitlines()]
    assert Counter(row['mode'] for row in rows) == {'reverse': 8254, 'forward': 6172}
    identities = set()
    for row in rows:
        assert set(row) <= {'repo', 'commit', 'mode', 'binary'}
        assert re.fullmatch('[0-9a-f]{40}', row['commit'])
        identity = (row['repo'].lower(), row['commit'], row['mode'], row.get('binary'))
        assert identity not in identities
        identities.add(identity)


def test_distribution_metadata_has_a_standalone_description_and_matching_version():
    from programgen import __version__
    project=tomllib.loads((ROOT/'pyproject.toml').read_text())['project']
    assert project['version']==__version__
    assert project['license']=='Apache-2.0'
    assert project['license-files']==['LICENSE']
    assert 'Apache License' in (ROOT/'LICENSE').read_text()
    assert project['readme']['content-type']=='text/markdown'
    for link in re.findall(r'\]\(([^)]+)\)',project['readme']['text']):
        assert link.startswith('https://')
