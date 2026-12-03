"""Generation isolation applies equally inside and outside the checkout."""
from pathlib import Path
import pytest
import programgen.execution.sandbox as sandbox


@pytest.fixture(autouse=True)
def available(monkeypatch):
    sandbox.containment_status.cache_clear()
    monkeypatch.setattr(sandbox, 'containment_status', lambda: (True, 'test'))
    monkeypatch.setattr(sandbox.shutil, 'which', lambda name: f'/usr/bin/{name}')


def test_repository_root_is_found_from_a_task_directory(tmp_path):
    root = tmp_path / 'ProgramGen'
    (root / 'src').mkdir(parents=True)
    (root / 'pyproject.toml').write_text('[project]\nname="programgen"\n')
    (root / 'src/models.py').write_text('')
    task = root / 'state/task'
    task.mkdir(parents=True)
    assert sandbox.repository_root(task) == root
    assert sandbox.repository_root(tmp_path / 'elsewhere') is None


def test_isolation_mounts_only_explicit_task_paths(tmp_path):
    task, reference = tmp_path / 'task', tmp_path / 'reference'
    task.mkdir()
    reference.mkdir()
    argv, contained = sandbox.contained_argv(['true'], cwd=task, read_roots=(reference,))
    assert contained and argv[0] == '/usr/bin/bwrap'
    assert '--unshare-all' in argv and '--die-with-parent' in argv
    assert argv[-4:] == ['--chdir', str(task), '--', 'true']
    assert str(tmp_path) not in argv
    index = argv.index(str(reference))
    assert argv[index - 1] == '--ro-bind'
    index = argv.index(str(task))
    assert argv[index - 1] == '--bind'
    assert '/var/run/docker.sock' not in argv


def test_external_workspace_is_also_isolated(tmp_path):
    argv, contained = sandbox.contained_argv(['true'], cwd=tmp_path)
    assert contained and argv[0].endswith('/bwrap')


def test_unavailable_isolation_never_falls_back(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, 'containment_status', lambda: (False, 'unavailable'))
    with pytest.raises(RuntimeError, match='unavailable'):
        sandbox.contained_argv(['true'], cwd=tmp_path)


def test_legacy_disable_environment_cannot_disable_boundary(tmp_path, monkeypatch):
    monkeypatch.setenv('PROGRAMGEN_DISABLE_NAMESPACE_SANDBOX', '1')
    assert sandbox.contained_argv(['true'], cwd=tmp_path)[1]
