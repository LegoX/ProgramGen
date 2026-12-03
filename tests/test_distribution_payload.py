"""Opt-in exact payload check for a locally built release wheel."""
import hashlib
import os
from pathlib import Path
import subprocess
import tarfile
import zipfile

import pytest


def test_wheel_contains_exactly_the_current_runtime():
    configured = os.environ.get('PROGRAMGEN_DISTRIBUTION_WHEEL')
    if not configured:
        pytest.skip('set PROGRAMGEN_DISTRIBUTION_WHEEL to audit a local wheel')
    root = Path(__file__).parents[1] / 'src'
    expected = {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in root.rglob('*') if path.is_file()
                and '__pycache__' not in path.parts and path.suffix != '.pyc'}
    with zipfile.ZipFile(configured) as archive:
        names = [name for name in archive.namelist() if name.startswith('programgen/') and not name.endswith('/')]
        assert len(names) == len(set(names)), 'duplicate wheel members'
        actual = {name.removeprefix('programgen/'): hashlib.sha256(archive.read(name)).hexdigest()
                  for name in names}
    assert actual == expected, 'wheel includes stale, missing or changed runtime files'


def test_sdist_contains_only_reviewed_source_and_package_metadata():
    configured = os.environ.get('PROGRAMGEN_DISTRIBUTION_SDIST')
    if not configured:
        pytest.skip('set PROGRAMGEN_DISTRIBUTION_SDIST to audit a local source archive')
    root = Path(__file__).parents[1]
    reviewed = set(subprocess.check_output(['git', 'ls-files', '-z'], cwd=root).decode().split('\0'))
    generated = {'PKG-INFO', 'setup.cfg'} | {
        'programgen.egg-info/' + name for name in (
            'PKG-INFO', 'SOURCES.txt', 'dependency_links.txt', 'entry_points.txt',
            'requires.txt', 'top_level.txt')}
    with tarfile.open(configured) as archive:
        for member in archive.getmembers():
            if member.isdir():
                continue
            relative = member.name.partition('/')[2]
            assert member.isfile(), f'unexpected source archive member: {relative}'
            assert relative in reviewed | generated, f'unreviewed source archive payload: {relative}'
            if relative in reviewed:
                assert archive.extractfile(member).read() == (root / relative).read_bytes(), relative


@pytest.mark.parametrize("passed", [True, False])
def test_upload_uses_only_verified_snapshots(tmp_path, monkeypatch, passed):
    import runpy
    import sys
    guard = runpy.run_path(str(Path(__file__).parents[1] / "tools/check_release.py"))["main"]
    wheel, sdist = tmp_path / "example.whl", tmp_path / "example.tar.gz"
    for path in (wheel, sdist):
        path.write_bytes(b"reviewed input")
    uploads = []

    def verify(root, *, history, wheel, sdist):
        assert history and wheel.parent != tmp_path and sdist.parent == wheel.parent
        (tmp_path / wheel.name).write_bytes(b"changed original")
        return {"passed": passed}

    def upload(argv, *, check):
        assert check and argv[:4] == [sys.executable, "-m", "twine", "upload"]
        uploads.append([Path(path).read_bytes() for path in argv[4:]])

    monkeypatch.setitem(guard.__globals__, "check", verify)
    monkeypatch.setattr(subprocess, "run", upload)
    monkeypatch.setattr(sys, "argv", ["check_release", "--upload", "--wheel", str(wheel), "--sdist", str(sdist)])
    if passed:
        guard()
        assert uploads == [[b"reviewed input", b"reviewed input"]]
    else:
        with pytest.raises(SystemExit) as failure:
            guard()
        assert failure.value.code == 1 and not uploads
