from __future__ import annotations

import subprocess
from pathlib import Path

import pytest


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    root = tmp_path / "fixture"
    (root / "sample").mkdir(parents=True)
    (root / "README.md").write_text("# Fixture\nA small repository.\n", encoding="utf-8")
    (root / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.1.0"\n'
        '[project.scripts]\nfixture = "sample.cli:main"\n',
        encoding="utf-8",
    )
    (root / "sample" / "__init__.py").write_text("", encoding="utf-8")
    (root / "sample" / "cli.py").write_text("def main():\n    print('old')\n", encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "ProgramGen test")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "initial")
    (root / "sample" / "cli.py").write_text("def main():\n    print('ok')\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_cli.py").write_text(
        "from sample.cli import main\n\n"
        "def test_main(capsys):\n"
        "    main()\n"
        "    assert capsys.readouterr().out == 'ok\\n'\n",
        encoding="utf-8",
    )
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "implement cli output")
    return root


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
