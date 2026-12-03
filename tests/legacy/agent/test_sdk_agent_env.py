"""The SDK runner must not expose the operator's HOME or repository to candidates."""

from __future__ import annotations

import os
import json
from pathlib import Path
from unittest.mock import patch

from programgen.agent.client import _sdk_agent_env


def test_sdk_agent_env_sandboxes_home_and_git_discovery(tmp_path: Path) -> None:
    real_home = tmp_path / "operator-home"
    real_home.mkdir()
    (real_home / ".claude.json").write_text('{"firstRun": false, "secret": "operator-private"}')
    (real_home / ".claude").mkdir()
    task_root = tmp_path / "work" / "owner__name.abc1234"
    cwd = task_root / "repo"
    cwd.mkdir(parents=True)

    with patch.dict(
        os.environ,
        {"HOME": str(real_home), "GIT_DIR": "/somewhere/.git", "GIT_WORK_TREE": "/x"},
        clear=False,
    ):
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        env = _sdk_agent_env(cwd)

    sandbox_home = task_root / ".programgen-agent-env" / "home"
    assert env["HOME"] == str(sandbox_home)
    assert env["HOME"] != str(real_home)
    assert json.loads((sandbox_home / ".claude.json").read_text()) == {'firstRun': False, 'hasCompletedOnboarding': True}
    assert env["CLAUDE_CONFIG_DIR"] == str(task_root / '.programgen-agent-env/claude-config')
    assert env["GIT_CEILING_DIRECTORIES"] == str(task_root)
    assert "GIT_DIR" not in env and "GIT_WORK_TREE" not in env
    assert env["XDG_CONFIG_HOME"] == str(sandbox_home / ".config")
    assert env["TMPDIR"] == str(task_root / ".programgen-agent-env" / "tmp")


def test_sdk_agent_env_does_not_import_operator_claude_config_dir(tmp_path: Path) -> None:
    cwd = tmp_path / "work" / "c" / "repo"
    cwd.mkdir(parents=True)
    with patch.dict(
        os.environ, {"CLAUDE_CONFIG_DIR": "/opt/claude-config"}, clear=False
    ):
        env = _sdk_agent_env(cwd)
    assert env["CLAUDE_CONFIG_DIR"] != "/opt/claude-config"
