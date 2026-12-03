"""Published settings must control the actual selected inputs and task recipes."""
from pathlib import Path
import json
import pytest

from programgen.config import load_create_config, load_produce_config
from programgen.production import produce_tasks
from programgen.artifacts.formats import (
    _environment_dockerfile, _tests_dockerfile, _task_dockerfile, _cleanroom_dockerfile,
)
from programgen.verification.policy import production_policy

ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize('mode', ['reverse', 'forward'])
def test_public_preset_selects_exactly_ten_rows_from_mixed_jsonl(tmp_path, mode):
    text = (ROOT / 'configs' / (mode + '.toml')).read_text()
    config = tmp_path / 'programgen.toml'
    config.write_text(text)
    (tmp_path / 'candidates.jsonl').write_bytes((ROOT / 'examples/candidate.jsonl').read_bytes())
    result = produce_tasks(load_produce_config(config), check=True)
    assert result['passed'] and result['candidates'] == 10
    expected = 'reverse' if mode == 'reverse' else 'forward'
    assert {row['mode'] for row in result['records']} == {expected}
    assert not (tmp_path / 'tasks').exists()
    assert production_policy(load_create_config(repo='owner/repo', config_path=config))['passed']


@pytest.mark.parametrize('suffix', ['.jsonl', '.jsonl.gz', '.json'])
def test_mode_selection_applies_to_all_plain_inventory_formats(tmp_path, suffix):
    import gzip
    rows = [dict(repo='owner/repo', commit='a'*40, mode=mode) for mode in ['reverse', 'forward']]
    data = tmp_path / ('candidates' + suffix)
    if suffix == '.json':
        data.write_text(json.dumps(rows))
    elif suffix.endswith('.gz'):
        with gzip.open(data, 'wt') as f:
            f.write('\n'.join(map(json.dumps, rows)))
    else:
        data.write_text('\n'.join(map(json.dumps, rows)))
    path = tmp_path / 'config.toml'
    path.write_text(f'[produce]\ncandidates="{data.name}"\nmodes=["forward"]\n')
    result = produce_tasks(load_produce_config(path), check=True)
    assert result['passed'] and result['candidates'] == 1
    assert result['records'][0]['mode'] == 'forward'


def test_configured_image_is_used_by_all_programbench_recipes():
    image = 'example.invalid/team/toolchain:test'
    recipes = [_environment_dockerfile(has_assets=False, builder_image=image),
               _tests_dockerfile(builder_image=image),
               _task_dockerfile(builder_image=image),
               _cleanroom_dockerfile(builder_image=image)]
    assert all(recipe.splitlines()[0] == 'FROM ' + image for recipe in recipes)


def test_repository_detection_uses_flat_source_layout():
    from programgen.execution.sandbox import repository_root
    assert repository_root(ROOT / 'src/modes') == ROOT
