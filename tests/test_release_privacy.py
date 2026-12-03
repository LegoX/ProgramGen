"""Release guard checks redact findings and reject unreviewed archive contents."""
from pathlib import Path
import subprocess
import tarfile
import io
import zipfile

from tools.check_release import check, inspect_bytes


def test_findings_never_echo_credential_values():
    key = ('ghp_' + 'aB12' * 10).encode()
    findings = inspect_bytes('sample', b'key=' + key, {'EXAMPLE_API_KEY': key})
    assert {f['kind'] for f in findings} == {'credential-token', 'environment-credential'}
    assert key.decode() not in str(findings)
    assert all(f['line'] == 1 for f in findings)


def test_documentation_addresses_and_hashes_are_not_secrets():
    assert inspect_bytes('sample', b'https://198.51.100.7:4003 ' + b'a' * 64, {}) == []
    address = ('192.' + '168.0.7').encode()
    assert inspect_bytes('sample', address, {})[0]['kind'] == 'internal-address'


def test_source_archives_reject_untracked_files_and_changed_bytes(tmp_path):
    root = tmp_path / 'repo'; root.mkdir()
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    (root / 'src').mkdir(); (root / 'src/example.py').write_text('value = 1\n')
    subprocess.run(['git', 'add', '.'], cwd=root, check=True)
    wheel = tmp_path / 'example.whl'
    with zipfile.ZipFile(wheel, 'w') as z:
        z.writestr('programgen/example.py', 'value = 1\n')
    archive = tmp_path / 'example.tar.gz'
    with tarfile.open(archive, 'w:gz') as t:
        for name, data in [('src/example.py', b'value = 2\n'), ('configs/.local/full.toml', b'private=true\n')]:
            item = tarfile.TarInfo('example/' + name); item.size = len(data); t.addfile(item, io.BytesIO(data))
    result = check(root, wheel=wheel, sdist=archive)
    assert not result['passed']
    assert any('unreviewed' in e for e in result['errors'])
    assert any('differs' in e for e in result['errors'])
