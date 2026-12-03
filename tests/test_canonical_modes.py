"""Engineering directions are the only built-in public mode names."""
import pytest
from programgen.config import normalize_mode
from programgen.cli import build_parser
from programgen.modes.registry import registered_modes

@pytest.mark.parametrize('mode', ['reverse', 'forward'])
def test_canonical_mode_is_shared_across_interfaces(mode):
    assert normalize_mode(mode) == mode
    assert build_parser().parse_args(['create', '--mode', mode]).mode == mode

@pytest.mark.parametrize('old', ['with-binary', 'without-binary', 'with_binary', 'without_binary', 'programbench', 'nl2repo', 'with', 'without', 'binary'])
def test_retired_names_are_not_mode_aliases(old):
    with pytest.raises(ValueError, match='unsupported task mode'):
        normalize_mode(old)
    with pytest.raises(SystemExit) as result:
        build_parser().parse_args(['create', '--mode', old])
    assert result.value.code == 2

def test_builtin_registry_uses_engineering_directions():
    assert set(registered_modes()) == {'reverse', 'forward'}

def test_external_manifest_names_are_converted_only_at_import(tmp_path):
    import hashlib
    import json
    from programgen.inventory.inputs import read_candidates, normalize_candidate
    payload = tmp_path / 'rows.jsonl'
    payload.write_text(json.dumps({'repo':'owner/repo', 'commit':'a'*40, 'mode':'with_binary'})+'\n')
    manifest = tmp_path / 'manifest.json'
    manifest.write_text(json.dumps({'modes':{'with_binary':{'shards':[{'id':'0','path':'rows.jsonl','sha256':hashlib.sha256(payload.read_bytes()).hexdigest(),'count':1}]}}}))
    imported = next(read_candidates(manifest))
    assert imported['mode'] == 'reverse'
    assert normalize_candidate(imported,'forward')['mode'] == 'reverse'
    with pytest.raises(ValueError):
        normalize_candidate(next(read_candidates(payload)), 'reverse')
