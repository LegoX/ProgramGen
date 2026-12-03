"""Exercise interrupted submodule checkout recovery with real local Git objects."""
import subprocess

import pytest

from programgen.inventory.repository import clone_at_ref, _truncate_evidence
from programgen.models import RepoRef


@pytest.mark.parametrize('clean_existing', [False, True])
def test_matching_submodule_head_does_not_imply_a_complete_checkout(tmp_path, monkeypatch, clean_existing):
    monkeypatch.setenv('GIT_ALLOW_PROTOCOL', 'file')

    def git(path, *args):
        return subprocess.check_output(['git', '-c', 'user.name=Fixture', '-c',
            'user.email=fixture@example.invalid', *args], cwd=path, text=True, stderr=subprocess.STDOUT).strip()

    dependency, parent = tmp_path/'dependency', tmp_path/'parent'
    dependency.mkdir();parent.mkdir()
    git(dependency, 'init', '-q')
    (dependency/'module.txt').write_text('exact frozen content\n')
    git(dependency, 'add', '.');git(dependency, 'commit', '-qm', 'fixture')
    git(parent, 'init', '-q')
    git(parent, 'submodule', 'add', str(dependency), 'vendor')
    git(parent, 'commit', '-qam', 'fixture')
    commit = git(parent, 'rev-parse', 'HEAD')
    child = parent/'vendor'
    child_commit = git(child, 'rev-parse', 'HEAD')
    git(child, 'rm', '-f', 'module.txt')
    assert git(child, 'rev-parse', 'HEAD') == child_commit
    ref = RepoRef('fixture', 'parent', str(parent), None, commit)
    clone_at_ref(ref, parent, clean_existing=clean_existing)
    assert git(child, 'rev-parse', 'HEAD') == child_commit
    if clean_existing:
        assert (child/'module.txt').read_text() == 'exact frozen content\n'
        assert git(parent, 'status', '--porcelain') == ''
    else:
        assert not (child/'module.txt').exists()


def test_long_git_diagnostics_keep_the_fatal_tail_after_redaction():
    value = 'Submodule registered\n' * 1000 + 'fatal: clone of https://secret@example.invalid/missing failed'
    result = _truncate_evidence(value, limit=200)
    assert result.startswith('Submodule registered')
    assert 'evidence truncated' in result
    assert result.endswith('fatal: clone of https://[REDACTED]@example.invalid/missing failed')
    assert 'secret' not in result
    assert len(result) < 250
