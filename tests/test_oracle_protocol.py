"""Exercise generated oracle/client processes with real native and Python programs."""
import os
import ctypes
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from programgen.artifacts.reference_oracle import (
    programgen_reference_client,
    programgen_reference_oracle,
)


@pytest.mark.parametrize("kind", ["native"])
def test_oracle_preserves_process_io_and_isolates_environment(tmp_path, kind):
    if ctypes.CDLL(None).syscall(444, 0, 0, 1) < 3:
        pytest.skip("native oracle integration requires Landlock ABI 3+; run on the Docker acceptance host")
    if os.geteuid() != 0:
        pytest.skip("oracle supervisor integration requires root; container checks cover ordinary installations")
    # Each child uses another UID. Make only this synthetic fixture traversable.
    for parent in (tmp_path, tmp_path.parent, tmp_path.parent.parent):
        parent.chmod(0o755)
    real = tmp_path / "private" / "executable"
    real.parent.mkdir()
    if kind == "native":
        compiler = shutil.which("cc")
        if not compiler:
            pytest.skip("native oracle regression requires a C compiler")
        source = tmp_path / "probe.c"
        source.write_text(r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
int main(int argc, char **argv) {
    char cwd[4096]; getcwd(cwd, sizeof(cwd));
    printf("%s\n%s\n%s\n%s\n%s\n", argv[0], argv[1], cwd,
           getenv("LC_ALL"), getenv("ORACLE_TEST_SECRET") ? "leaked" : "absent");
    FILE *out = fopen("created.bin", "wb");
    int c; while ((c = getchar()) != EOF) { putchar(c); fputc(c, out); }
    fclose(out); fwrite("\xff\0stderr", 1, 8, stderr); return 23;
}
''')
        subprocess.run([compiler, str(source), "-o", str(real)], check=True)
    else:
        real.write_text(f"#!{sys.executable}\n" + '''
import os, sys
from pathlib import Path
data = sys.stdin.buffer.read()
header = "\\n".join([sys.argv[0], sys.argv[1], os.getcwd(), os.environ["LC_ALL"],
                     "leaked" if "ORACLE_TEST_SECRET" in os.environ else "absent"]) + "\\n"
sys.stdout.buffer.write(os.fsencode(header) + data)
sys.stderr.buffer.write(b"\\xff\\0stderr")
Path("created.bin").write_bytes(data)
raise SystemExit(23)
''')
        real.chmod(0o755)
    client = tmp_path / "consumer" / "executable"
    client.parent.mkdir(mode=0o777)
    client.parent.chmod(0o777)
    client.write_text(programgen_reference_client())
    socket = tmp_path / "oracle.sock"
    daemon = tmp_path / "oracle.py"
    # Container-private writable directories are mapped to test-private paths.
    daemon.write_text(programgen_reference_oracle().replace(
        'STATE_ROOT = "/var/lib/programgen-oracle"', 'STATE_ROOT = ' + repr(str(tmp_path / "state"))))
    # setup-python exports LD_LIBRARY_PATH for host tooling. Task clients forbid
    # loader overrides; exercise their clean task environment and denial path.
    clean = {key: value for key, value in os.environ.items() if not key.startswith(("LD_", "DYLD_"))}
    env = {**clean, "PROGRAMGEN_REFERENCE_EXECUTABLE": str(real),
           "PROGRAMGEN_REFERENCE_ORACLE_SOCKET": str(socket),
           "LC_ALL": "C", "ORACLE_TEST_SECRET": "must-not-forward"}
    process = subprocess.Popen([sys.executable, str(daemon)], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 10
        while not socket.exists():
            assert process.poll() is None, process.stderr.read().decode()
            assert time.monotonic() < deadline, "oracle socket not ready"
            time.sleep(.01)
        denied = subprocess.run([sys.executable, str(client), "blocked"],
                                env={**env, "LD_LIBRARY_PATH": os.environ.get("LD_LIBRARY_PATH") or "/programgen-blocked-loader"},
                                cwd=client.parent, capture_output=True, timeout=10)
        assert denied.returncode == 126
        assert b"programgen policy denied" in denied.stderr
        payload = bytes(range(256)) * 1024
        stdin = tmp_path / "stdin.bin"
        stdin.write_bytes(payload)
        argument = b"argument-\xff"
        with stdin.open("rb") as stream:
            result = subprocess.run([os.fsencode(sys.executable), os.fsencode(client), argument],
                                    env=env, cwd=client.parent, stdin=stream,
                                    capture_output=True, timeout=10)
        # Linux preserves custom argv[0] for native executables; a shebang
        # interpreter receives the real script path, preserving script imports.
        argv0 = client if kind == "native" else real
        header = os.fsencode(argv0) + b"\n" + argument + b"\n" + os.fsencode(client.parent) + b"\nC\nabsent\n"
        assert result.returncode == 23
        assert result.stdout == header + payload
        assert result.stderr == b"\xff\0stderr"
        assert (client.parent / "created.bin").read_bytes() == payload
    finally:
        process.terminate()
        process.communicate(timeout=10)
