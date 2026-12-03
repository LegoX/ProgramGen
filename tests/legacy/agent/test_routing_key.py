"""Every task carries a stable sticky routing key so the gateway keeps it on one backend."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from programgen.agent.client import _sdk_agent_env
from programgen.agent.direct import ROUTING_KEY_HEADER, _headers, routing_key_for


def test_routing_key_is_the_task_workspace_with_mode_prefix(tmp_path: Path) -> None:
    task = (
        tmp_path
        / "hf-sharded-production"
        / "reverse"
        / "0007"
        / "work"
        / "owner__tool.abc1234"
    )
    (task / "repo").mkdir(parents=True)
    key = routing_key_for(task / "repo")
    assert key == "programgen/reverse/owner__tool.abc1234"
    assert routing_key_for(task) == key  # repo child and task root agree
    other = (
        tmp_path
        / "hf-sharded-production"
        / "forward"
        / "0007"
        / "work"
        / "owner__tool.abc1234"
    )
    other.mkdir(parents=True)
    assert routing_key_for(other) == "programgen/forward/owner__tool.abc1234"
    assert routing_key_for(tmp_path / "plain task") == "programgen/task/plain-task"


def test_routing_key_is_bounded_and_deterministic(tmp_path: Path) -> None:
    long_name = tmp_path / ("x" * 1100)
    key = routing_key_for(long_name)
    assert len(key) <= 1024 and key == routing_key_for(long_name)
    assert all(c.isalnum() or c in "_.@/-" for c in key)


def test_headers_carry_the_key_only_when_given() -> None:
    config = SimpleNamespace(auth_scheme="bearer", api_key="tok")
    plain = _headers(config, {})
    keyed = _headers(
        config,
        {"ANTHROPIC_CUSTOM_HEADERS": "x-extra: 1"},
        routing_key="programgen/reverse/a",
    )
    assert ROUTING_KEY_HEADER not in plain
    assert keyed[ROUTING_KEY_HEADER] == "programgen/reverse/a"
    assert keyed["x-extra"] == "1" and keyed["Authorization"] == "Bearer tok"


def test_sdk_env_sends_the_same_key(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    cwd = tmp_path / "forward" / "0001" / "work" / "owner__tool.abc1234" / "repo"
    cwd.mkdir(parents=True)
    with patch.dict(os.environ, {"HOME": str(home)}, clear=False):
        env = _sdk_agent_env(cwd)
    assert (
        f"{ROUTING_KEY_HEADER}: programgen/forward/owner__tool.abc1234"
        in env["ANTHROPIC_CUSTOM_HEADERS"].splitlines()
    )
