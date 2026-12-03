from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from programgen.execution import CommandResult
from programgen.inventory.repository import (
    RepositoryOperationError,
    _git_args,
    _run_git_network,
    clone_at_ref,
)
from programgen.models import RepoRef


def _failure(code: str) -> RepositoryOperationError:
    return RepositoryOperationError(
        operation="fetch",
        code=code,
        result=CommandResult(["git", "fetch"], 128, "", "temporary failure"),
    )


def test_transient_fetch_retry_uses_remaining_original_deadline(tmp_path: Path) -> None:
    expected = CommandResult(["git", "fetch"], 0, "ok", "")
    with (
        patch(
            "programgen.inventory.repository._run_git",
            side_effect=[_failure("network"), expected],
        ) as run,
        patch(
            "programgen.inventory.repository.time.monotonic",
            side_effect=[100, 230, 235],
        ),
        patch("programgen.inventory.repository.time.sleep") as sleep,
    ):
        assert (
            _run_git_network(_git_args("fetch", "origin"), cwd=tmp_path, timeout=300)
            is expected
        )
    assert run.call_args_list[0].kwargs["timeout"] == 300
    assert run.call_args_list[1].kwargs["timeout"] == 165
    sleep.assert_called_once_with(5)


@pytest.mark.parametrize(
    "code", ["auth_challenge", "not_found", "unknown", "host_key", "rate_limit"]
)
def test_permanent_or_policy_failure_is_not_retried(tmp_path: Path, code: str) -> None:
    failure = _failure(code)
    with (
        patch("programgen.inventory.repository._run_git", side_effect=failure) as run,
        patch("programgen.inventory.repository.time.sleep") as sleep,
        pytest.raises(RepositoryOperationError) as caught,
    ):
        _run_git_network(_git_args("fetch", "origin"), cwd=tmp_path, timeout=300)
    assert caught.value is failure
    assert run.call_count == 1
    sleep.assert_not_called()


def test_second_failure_is_returned_and_retry_is_bounded(tmp_path: Path) -> None:
    failure = _failure("timeout")
    with (
        patch("programgen.inventory.repository._run_git", side_effect=failure) as run,
        patch("programgen.inventory.repository.time.sleep"),
        pytest.raises(RepositoryOperationError),
    ):
        _run_git_network(_git_args("fetch", "origin"), cwd=tmp_path, timeout=300)
    assert run.call_count == 2


def test_expired_deadline_does_not_start_another_fetch(tmp_path: Path) -> None:
    with (
        patch(
            "programgen.inventory.repository._run_git", side_effect=_failure("timeout")
        ) as run,
        patch("programgen.inventory.repository.time.monotonic", side_effect=[100, 400]),
        patch("programgen.inventory.repository.time.sleep") as sleep,
        pytest.raises(RepositoryOperationError),
    ):
        _run_git_network(_git_args("fetch", "origin"), cwd=tmp_path, timeout=300)
    assert run.call_count == 1
    sleep.assert_not_called()


def test_matching_checkout_resumes_incomplete_submodules(tmp_path: Path) -> None:
    dest = tmp_path / "repo"
    (dest / ".git").mkdir(parents=True)
    (dest / ".gitmodules").write_text(
        '[submodule "dependency"]\npath = dependency\nurl = https://example.invalid/dependency\n'
    )
    commit = "a" * 40
    ref = RepoRef("owner", "repo", "https://github.com/owner/repo.git", None, commit)
    with patch(
        "programgen.inventory.repository._run_git",
        return_value=CommandResult([], 0, commit + "\n", ""),
    ) as run:
        clone_at_ref(ref, dest)
    commands = [call.args[0] for call in run.call_args_list]
    assert any("submodule" in command for command in commands)
    assert not any("clone" in command or "checkout" in command for command in commands)
