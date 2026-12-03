"""Native-only promotion and the standalone oracle's enforced boundaries."""
import base64
import json
import os
import ctypes
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import time

import pytest

from programgen.artifacts.oracle_runtime import inspect_native_reference
from programgen.artifacts.reference_oracle import programgen_reference_oracle


def test_native_eligibility(tmp_path):
    target = tmp_path / 'executable'
    for data in [b'#!/bin/sh\necho hello\n', b'PK\x03\x04not-an-executable', b'\x7fELF']:
        target.write_bytes(data)
        with pytest.raises(ValueError, match='unsupported-reference'):
            inspect_native_reference(target)
    shutil.copy('/bin/cat', target)
    assert inspect_native_reference(target)['kind'] == 'linux-x86_64-elf'
    with pytest.raises(ValueError, match='runtime bundles'):
        inspect_native_reference(target, ['runtime'])
    with target.open('ab') as stream:
        stream.write(b'NODE_SEA_BLOB')
    with pytest.raises(ValueError, match='embedded interpreted'):
        inspect_native_reference(target)


def _rpc(path, args=(), *, cwd='/tmp', stdin=b'', extra=None):
    request = {'argv_b64': [base64.b64encode(os.fsencode(a)).decode() for a in ['reference', *args]],
               'cwd': cwd, 'stdin_b64': base64.b64encode(stdin).decode(), **(extra or {})}
    payload = json.dumps(request).encode()
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(15)
        conn.connect(str(path))
        conn.sendall(struct.pack('>Q', len(payload)) + payload)
        def read(n):
            data = b''
            while len(data) < n:
                chunk = conn.recv(n - len(data))
                assert chunk
                data += chunk
            return data
        result = json.loads(read(struct.unpack('>Q', read(8))[0]))
        return result['return_code'], base64.b64decode(result['stdout_b64']), base64.b64decode(result['stderr_b64'])


@pytest.fixture
def oracle(tmp_path):
    if ctypes.CDLL(None).syscall(444, 0, 0, 1) < 3:
        pytest.skip("native oracle integration requires Landlock ABI 3+; run on the Docker acceptance host")
    if os.geteuid() != 0:
        pytest.skip('root supervisor fixture; deployment is separately tested in Docker')
    for parent in (tmp_path, tmp_path.parent, tmp_path.parent.parent):
        parent.chmod(0o755)
    target = tmp_path / 'original'
    shutil.copy('/bin/cat', target)
    target.chmod(0o700)
    daemon = tmp_path / 'daemon.py'
    daemon.write_text(programgen_reference_oracle().replace(
        'STATE_ROOT = "/var/lib/programgen-oracle"', 'STATE_ROOT = ' + repr(str(tmp_path / 'state'))))
    address = tmp_path / 'socket'
    proc = subprocess.Popen([sys.executable, str(daemon)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            env={**os.environ, 'PROGRAMGEN_REFERENCE_EXECUTABLE': str(target),
                                 'PROGRAMGEN_REFERENCE_ORACLE_SOCKET': str(address),
                                 'PROGRAMGEN_REFERENCE_ORACLE_TIMEOUT_SEC': '2'})
    try:
        deadline = time.monotonic() + 10
        while not address.exists():
            assert proc.poll() is None, proc.stderr.read().decode()
            assert time.monotonic() < deadline
            time.sleep(.01)
        yield tmp_path, address
    finally:
        proc.terminate()
        proc.communicate(timeout=10)


def test_raw_socket_cannot_read_private_reference_or_proc(oracle):
    root, address = oracle
    private = root / 'private'
    private.write_text('PRIVATE-CANARY')
    private.chmod(0o600)
    for path in [private, root / 'original', root / 'state/reference/executable', '/proc/self/exe', '/proc/self/mem']:
        code, out, err = _rpc(address, [str(path)])
        assert code != 0, (path, out, err)
        assert not out
    code, out, err = _rpc(address, stdin=bytes(range(256)) * 1024)
    assert (code, out, err) == (0, bytes(range(256)) * 1024, b'')


def test_oracle_rejects_bad_frames_and_cwd_then_recovers(oracle):
    root, address = oracle
    assert _rpc(address, cwd='/etc')[0] == 126
    assert _rpc(address, extra={'argv_b64': ['%%%']})[0] == 126
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(10)
        conn.connect(str(address))
        conn.sendall(struct.pack('>Q', 2**63))
        assert conn.recv(1024)
    assert _rpc(address, stdin=b'still alive')[1] == b'still alive'


def test_oracle_output_limit_and_timeout_are_explicit(oracle):
    _, address = oracle
    code, _, err = _rpc(address, ['/dev/zero'])
    assert code == 125 and b'output exceeds' in err


def test_oracle_times_out_blocking_file_and_recovers(oracle):
    root, address = oracle
    fifo = root / 'blocked-input'
    os.mkfifo(fifo, 0o666)
    fifo.chmod(0o666)
    code, _, err = _rpc(address, [str(fifo)])
    assert code == 124 and b'timed out' in err
    assert _rpc(address, stdin=b'recovered')[1] == b'recovered'


def test_oracle_does_not_follow_public_link_to_private_file(oracle):
    root, address = oracle
    private = root / 'secret'
    private.write_text('PRIVATE-CANARY')
    private.chmod(0o600)
    link = root / 'input-link'
    link.symlink_to(private)
    code, out, _ = _rpc(address, [str(link)])
    assert code != 0 and not out
