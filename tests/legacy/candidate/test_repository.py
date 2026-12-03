from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from programgen.execution import CommandResult
from programgen.inventory.repository import (
    RepositoryOperationError,
    _git_args,
    _run_git,
    classify_repository_error,
    clone_at_ref,
    probe_public_github_sentinel,
)
from programgen.models import RepoRef


@pytest.mark.parametrize("manifest", [None, "Pipfile", "python-requirements.txt"])
def test_profile_python_library_without_package_or_cli_entry(tmp_path, manifest):
    from programgen.inventory.repository import profile_project

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/__init__.py").write_text("def value(): return 1\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_pkg.py").write_text(
        "from pkg import value\ndef test_value(): assert value() == 1\n"
    )
    if manifest:
        (tmp_path / manifest).write_text("")
    profile = profile_project(tmp_path)
    assert profile.language == "python" and profile.build_system == "python"
    assert not profile.candidate_binaries


@pytest.mark.parametrize("suffix", [".rs", ".go", ".cpp", ".java", ".js"])
def test_python_helper_does_not_classify_other_source_tree_as_python(tmp_path, suffix):
    from programgen.inventory.repository import profile_project

    (tmp_path / ("main" + suffix)).write_text("source evidence\n")
    (tmp_path / "helper.py").write_text("VALUE = 1\n")
    assert profile_project(tmp_path).language != "python"


def test_vendored_python_does_not_classify_repository_as_python(tmp_path):
    from programgen.inventory.repository import profile_project

    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor/helper.py").write_text("VALUE = 1\n")
    assert profile_project(tmp_path).language == "unknown"


def test_run_git_disables_interactive_credentials_and_preserves_environment() -> None:
    captured: dict[str, object] = {}

    def fake_run(args, **kwargs):  # noqa: ANN001, ANN003
        captured["args"] = args
        captured.update(kwargs)
        return subprocess.CompletedProcess(
            args=args, returncode=0, stdout="ok\n", stderr=""
        )

    with (
        patch.dict(os.environ, {"PROGRAMGEN_TEST_ENV": "preserved"}, clear=True),
        patch("programgen.inventory.repository.subprocess.run", side_effect=fake_run),
    ):
        result = _run_git(
            _git_args("ls-remote", "https://github.com/owner/repo.git"), timeout=123
        )

    env = captured["env"]
    assert isinstance(env, dict)
    assert env["PROGRAMGEN_TEST_ENV"] == "preserved"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GCM_INTERACTIVE"] == "Never"
    assert env["GIT_ASKPASS"] == "/bin/false"
    assert env["SSH_ASKPASS"] == "/bin/false"
    assert env["GIT_SSH_COMMAND"] == "ssh -oBatchMode=yes -oStrictHostKeyChecking=yes"
    assert captured["stdin"] is subprocess.DEVNULL
    assert captured["timeout"] == 123
    assert result.stdout == "ok\n"


def test_run_git_bounds_repository_discovery_to_explicit_cwd(tmp_path: Path) -> None:
    captured: dict[str, object] = {}

    def fake_run(args, **kwargs):  # noqa: ANN001, ANN003
        captured["args"] = args
        captured.update(kwargs)
        return subprocess.CompletedProcess(
            args=args, returncode=0, stdout="", stderr=""
        )

    inherited = {
        "GIT_DIR": "/controller/.git",
        "GIT_WORK_TREE": "/controller",
        "GIT_COMMON_DIR": "/controller/.git",
        "GIT_INDEX_FILE": "/controller/.git/index",
    }
    with (
        patch.dict(os.environ, inherited, clear=True),
        patch("programgen.inventory.repository.subprocess.run", side_effect=fake_run),
    ):
        _run_git(_git_args("status"), cwd=tmp_path)

    env = captured["env"]
    assert isinstance(env, dict)
    assert env["GIT_CEILING_DIRECTORIES"] == str(tmp_path.resolve().parent)
    for key in inherited:
        assert key not in env


def test_git_args_keep_existing_credential_and_submodule_hardening() -> None:
    args = _git_args("submodule", "update", "--init", "--recursive")

    assert args[0] == "git"
    assert "credential.helper=" in args
    assert "credential.interactive=false" in args
    assert [arg for arg in args if "insteadOf" in arg] == [
        "url.https://github.com/.insteadOf=git@github.com:",
        "url.https://github.com/.insteadOf=ssh://git@github.com/",
        "url.https://github.com/.insteadOf=git://github.com/",
    ]
    assert args[-4:] == ["submodule", "update", "--init", "--recursive"]


def test_clone_at_ref_uses_extended_submodule_timeout(tmp_path: Path) -> None:
    ref = RepoRef(
        owner="owner",
        name="repo",
        url="https://github.com/owner/repo.git",
        requested_ref=None,
        commit="a" * 40,
        default_branch="main",
    )

    with patch("programgen.inventory.repository._run_git") as run_git:
        clone_at_ref(ref, tmp_path / "repo")

    submodule_call = next(
        call
        for call in run_git.call_args_list
        if "submodule" in call.args[0] and "update" in call.args[0]
    )
    assert submodule_call.kwargs["timeout"] == 600


def test_repository_failure_codes_are_normalized() -> None:
    cases = {
        "fatal: could not read Username for https://github.com: terminal prompts disabled": "auth_challenge",
        "ERROR: Repository not found.": "not_found",
        "remote: secondary rate limit exceeded": "rate_limit",
        "fatal: unable to access URL: Could not resolve host: github.com": "network",
        "fatal: unable to access URL: Operation timed out": "timeout",
        "Host key verification failed.": "host_key",
        "fatal: an unfamiliar Git failure": "unknown",
    }

    for stderr, expected in cases.items():
        result = CommandResult(
            args=["git", "clone"],
            returncode=128,
            stdout="",
            stderr=stderr,
        )
        assert classify_repository_error(result) == expected


def test_run_git_raises_sanitized_repository_error() -> None:
    secret = "sk-abcdefghijklmnop"
    url = f"https://user:{secret}@github.com/owner/repo.git"
    completed = subprocess.CompletedProcess(
        args=[],
        returncode=128,
        stdout="",
        stderr=f"fatal: Authentication failed for {url}",
    )

    with (
        patch(
            "programgen.inventory.repository.subprocess.run",
            return_value=completed,
        ),
        pytest.raises(RepositoryOperationError) as captured,
    ):
        _run_git(_git_args("clone", url))

    error = captured.value
    serialized = str(error.to_record())
    assert error.operation == "clone"
    assert error.code == "auth_challenge"
    assert secret not in str(error)
    assert secret not in serialized
    assert "[REDACTED]" in serialized


def test_run_git_turns_process_timeout_into_repository_error() -> None:
    timeout = subprocess.TimeoutExpired(
        cmd=["git", "fetch"],
        timeout=17,
        output=b"partial output",
    )

    with (
        patch(
            "programgen.inventory.repository.subprocess.run",
            side_effect=timeout,
        ),
        pytest.raises(RepositoryOperationError) as captured,
    ):
        _run_git(_git_args("fetch", "origin"), timeout=17)

    assert captured.value.operation == "fetch"
    assert captured.value.code == "timeout"
    assert captured.value.result.returncode == 124
    assert "partial output" in captured.value.result.stdout


def test_public_sentinel_uses_the_production_git_boundary() -> None:
    with patch("programgen.inventory.repository._run_git") as run_git:
        result = probe_public_github_sentinel(timeout=19)

    assert result.healthy
    run_git.assert_called_once_with(
        _git_args(
            "ls-remote",
            "--exit-code",
            "https://github.com/octocat/Hello-World.git",
            "HEAD",
        ),
        timeout=19,
    )


def test_public_sentinel_returns_sanitized_failure() -> None:
    command_result = CommandResult(
        args=["git", "ls-remote"],
        returncode=128,
        stdout="",
        stderr="fatal: Could not resolve host: github.com",
    )
    failure = RepositoryOperationError(
        operation="ls-remote",
        code="network",
        result=command_result,
    )

    with patch(
        "programgen.inventory.repository._run_git",
        side_effect=failure,
    ):
        result = probe_public_github_sentinel()

    assert not result.healthy
    assert result.code == "network"
    assert result.evidence


def test_clone_propagates_primary_repository_error(tmp_path: Path) -> None:
    ref = RepoRef(
        owner="owner",
        name="repo",
        url="https://github.com/owner/repo.git",
        requested_ref=None,
        commit="a" * 40,
        default_branch="main",
    )
    failure = RepositoryOperationError(
        operation="clone",
        code="network",
        result=CommandResult(
            args=["git", "clone"],
            returncode=128,
            stdout="",
            stderr="fatal: Could not resolve host: github.com",
        ),
    )

    with (
        patch(
            "programgen.inventory.repository._run_git",
            side_effect=failure,
        ),
        pytest.raises(RepositoryOperationError) as captured,
    ):
        clone_at_ref(ref, tmp_path / "repo")

    assert captured.value is failure
    assert captured.value.code == "network"


def test_clone_propagates_submodule_helper_failure(tmp_path: Path) -> None:
    ref = RepoRef(
        owner="owner",
        name="repo",
        url="https://github.com/owner/repo.git",
        requested_ref=None,
        commit="a" * 40,
        default_branch="main",
    )
    failure = RepositoryOperationError(
        operation="submodule-update",
        code="unknown",
        result=CommandResult(
            args=["git", "submodule", "update"],
            returncode=1,
            stdout="",
            stderr="git: submodule appears to be a git command, but was not executable",
        ),
    )

    with (
        patch(
            "programgen.inventory.repository._run_git",
            side_effect=[None, None, None, failure],
        ),
        pytest.raises(RepositoryOperationError) as captured,
    ):
        clone_at_ref(ref, tmp_path / "repo")

    assert captured.value is failure


def _test_repo_ref() -> RepoRef:
    return RepoRef(
        owner="owner",
        name="repo",
        url="https://github.com/owner/repo.git",
        requested_ref=None,
        commit="a" * 40,
        default_branch="main",
    )


def _repository_error(stderr: str) -> RepositoryOperationError:
    return RepositoryOperationError(
        operation="reset",
        code="unknown",
        result=CommandResult(
            args=["git", "reset", "--hard", "HEAD"],
            returncode=128,
            stdout="",
            stderr=stderr,
        ),
    )


def test_clean_existing_recovers_exact_stale_index_lock_once(
    tmp_path: Path,
) -> None:
    dest = tmp_path / "repo"
    lock_path = dest / ".git" / "index.lock"
    lock_path.parent.mkdir(parents=True)
    lock_path.write_text("orphaned", encoding="utf-8")
    first_failure = _repository_error(
        f"fatal: Unable to create {lock_path}: File exists."
    )
    success = CommandResult(args=[], returncode=0, stdout="", stderr="")

    with (
        patch(
            "programgen.inventory.repository._checkout_matches",
            return_value=True,
        ),
        patch(
            "programgen.inventory.repository._run_git",
            side_effect=[first_failure, success, success],
        ) as run_git,
    ):
        clone_at_ref(_test_repo_ref(), dest, clean_existing=True)

    assert not lock_path.exists()
    reset_args = _git_args("reset", "--hard", "HEAD")
    assert run_git.call_args_list[0].args == (reset_args,)
    assert run_git.call_args_list[1].args == (reset_args,)
    assert run_git.call_args_list[0].kwargs == {
        "cwd": dest,
        "timeout": 300,
    }
    assert run_git.call_args_list[1].kwargs == {
        "cwd": dest,
        "timeout": 300,
    }
    assert "clean" in run_git.call_args_list[2].args[0]


def test_existing_checkout_does_not_remove_lock_without_clean_existing(
    tmp_path: Path,
) -> None:
    dest = tmp_path / "repo"
    lock_path = dest / ".git" / "index.lock"
    lock_path.parent.mkdir(parents=True)
    lock_path.write_text("untouched", encoding="utf-8")

    with (
        patch(
            "programgen.inventory.repository._checkout_matches",
            return_value=True,
        ),
        patch("programgen.inventory.repository._run_git") as run_git,
    ):
        clone_at_ref(_test_repo_ref(), dest, clean_existing=False)

    run_git.assert_not_called()
    assert lock_path.read_text(encoding="utf-8") == "untouched"


def test_clean_existing_preserves_lock_for_unrelated_reset_failure(
    tmp_path: Path,
) -> None:
    dest = tmp_path / "repo"
    lock_path = dest / ".git" / "index.lock"
    lock_path.parent.mkdir(parents=True)
    lock_path.write_text("untouched", encoding="utf-8")
    failure = _repository_error("fatal: Unable to update the working tree")

    with (
        patch(
            "programgen.inventory.repository._checkout_matches",
            return_value=True,
        ),
        patch(
            "programgen.inventory.repository._run_git",
            side_effect=failure,
        ) as run_git,
        pytest.raises(RepositoryOperationError) as captured,
    ):
        clone_at_ref(_test_repo_ref(), dest, clean_existing=True)

    assert captured.value is failure
    assert run_git.call_count == 1
    assert lock_path.read_text(encoding="utf-8") == "untouched"


def test_clean_existing_does_not_remove_non_regular_index_lock(
    tmp_path: Path,
) -> None:
    dest = tmp_path / "repo"
    lock_path = dest / ".git" / "index.lock"
    lock_path.parent.mkdir(parents=True)
    target = tmp_path / "lock-target"
    target.write_text("untouched", encoding="utf-8")
    lock_path.symlink_to(target)
    failure = _repository_error(f"fatal: Unable to create {lock_path}: File exists.")

    with (
        patch(
            "programgen.inventory.repository._checkout_matches",
            return_value=True,
        ),
        patch(
            "programgen.inventory.repository._run_git",
            side_effect=failure,
        ),
        pytest.raises(RepositoryOperationError) as captured,
    ):
        clone_at_ref(_test_repo_ref(), dest, clean_existing=True)

    assert captured.value is failure
    assert lock_path.is_symlink()
    assert target.read_text(encoding="utf-8") == "untouched"


def test_clean_existing_retries_stale_index_lock_only_once(
    tmp_path: Path,
) -> None:
    dest = tmp_path / "repo"
    lock_path = dest / ".git" / "index.lock"
    lock_path.parent.mkdir(parents=True)
    lock_path.write_text("orphaned", encoding="utf-8")
    first_failure = _repository_error(
        f"fatal: Unable to create {lock_path}: File exists."
    )
    second_failure = _repository_error("fatal: reset still failed")

    with (
        patch(
            "programgen.inventory.repository._checkout_matches",
            return_value=True,
        ),
        patch(
            "programgen.inventory.repository._run_git",
            side_effect=[first_failure, second_failure],
        ) as run_git,
        pytest.raises(RepositoryOperationError) as captured,
    ):
        clone_at_ref(_test_repo_ref(), dest, clean_existing=True)

    assert captured.value is second_failure
    assert run_git.call_count == 2
    assert not lock_path.exists()
