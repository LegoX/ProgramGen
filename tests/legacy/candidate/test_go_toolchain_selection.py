import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from programgen.models import ProjectProfile
from programgen.modes.reverse.reference import build_script_for


class GoToolchainSelectionTests(unittest.TestCase):
    def test_configure_uses_toolchain_selected_by_go_mod(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bootstrap = root / "bootstrap"
            selected = root / "selected"
            for p in [
                bootstrap / "bin",
                selected / "bin",
                selected / "pkg/tool/linux_amd64",
            ]:
                p.mkdir(parents=True)
            entry = bootstrap / "bin/go"
            entry.write_text(
                '#!/bin/sh\n[ "$*" = "env GOROOT" ] || exit 99\nprintf "%s\\n" "$SELECTED_ROOT"\n'
            )
            entry.chmod(0o755)
            entry = selected / "bin/go"
            entry.write_text(
                '#!/bin/sh\ncase "$*" in\n"env GOTOOLDIR") printf "%s/pkg/tool/linux_amd64\\n" "$SELECTED_ROOT";;\nversion) echo "selected toolchain";;\n*) exit 98;;\nesac\n'
            )
            entry.chmod(0o755)
            script = build_script_for(
                ProjectProfile(language="go", build_system="go"), None, "tool"
            )
            configure = script.split("programgen_enter_build_step dependency")[0]
            configure = configure.replace("mkdir -p /out", 'mkdir -p "$TEST_OUT"')
            for initial in ["", str(bootstrap)]:
                env = dict(
                    os.environ,
                    GOROOT=initial,
                    PATH=f"{bootstrap}/bin:/usr/bin:/bin",
                    SELECTED_ROOT=str(selected),
                    TEST_OUT=str(root / "out"),
                    PROGRAMGEN_BUILD_ROOT=str(root / "build"),
                )
                result = subprocess.run(
                    ["/bin/bash", "-c", configure],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("selected toolchain", result.stdout)


if __name__ == "__main__":
    unittest.main()
