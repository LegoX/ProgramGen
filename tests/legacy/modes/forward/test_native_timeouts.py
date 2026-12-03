from __future__ import annotations

import re
import subprocess
from pathlib import Path
from unittest.mock import patch

import programgen.modes.forward.measurement as _measurement
import programgen.modes.forward.measurement as environment_builds
import programgen.modes.forward.measurement as environment_measurements
from programgen.config import load_create_config
from programgen.execution.state import StageState
from programgen.models import ProjectProfile, RepoEnv, RepoRef


def _native_env(tmp_path: Path, *, language: str = "c") -> RepoEnv:
    return RepoEnv(
        image_tag="example:native-env",
        workdir="/workspace/repo",
        test_command=["ctest", "--output-on-failure"],
        repo="owner/native",
        commit="abcdef",
        language=language,
        runtime_manifest={
            "runtime": "native",
            "build_profile": {
                "name": f"{language}-native",
                "build_timeout_seconds": 1200,
                "test_timeout_seconds": 900,
            },
        },
        built=True,
    )






def test_build_repo_env_passes_native_build_timeout(tmp_path: Path, monkeypatch):
    import programgen.modes.forward.env as envmod

    config = load_create_config(repo="owner/native", dry_run=True)
    state = StageState(tmp_path / "state")
    repo = tmp_path / "repo"
    repo.mkdir()
    ref = RepoRef("owner", "native", "https://example/native.git", "main", "abc")
    profile = ProjectProfile(language="c", build_system="make")
    seen: dict[str, object] = {}

    monkeypatch.setattr(envmod.shutil, "which", lambda name: "/usr/bin/docker")

    def fake_build(*args, **kwargs):
        seen.update(kwargs)
        return True

    monkeypatch.setattr(envmod, "_docker_build", fake_build)
    envmod.build_repo_env(
        config,
        state,
        ref,
        repo,
        profile,
        ["make", "test"],
        runtime_manifest={
            "runtime": "native",
            "build_profile": {
                "name": "c-native",
                "build_timeout_seconds": 1200,
                "test_timeout_seconds": 900,
            },
        },
    )

    assert seen["timeout_seconds"] == 1200


def test_docker_build_timeout_is_enforced_and_logged(tmp_path: Path):
    from programgen.modes.forward.measurement import _docker_build

    repo = tmp_path / "repo"
    repo.mkdir()
    state = StageState(tmp_path / "state")
    expired = subprocess.TimeoutExpired(
        cmd=["docker", "build"],
        timeout=1200,
        output=b"partial build\n",
        stderr=b"stuck\n",
    )
    with patch(
        "programgen.modes.forward.measurement.subprocess.run",
        side_effect=expired,
    ) as run:
        result = _docker_build(
            repo,
            "FROM scratch\n",
            "example:native",
            state,
            timeout_seconds=1200,
        )

    assert result is False
    assert run.call_args.kwargs["timeout"] == 1200
    log = (state.logs_dir / "forward_env_build.log").read_text()
    assert "partial build" in log
    assert "docker build timed out after 1200s" in log


def test_closed_book_build_uses_native_profile_timeout_and_reports_timeout(
    tmp_path: Path, monkeypatch
):
    """The shipped inference image must not bypass the native build deadline."""
    import programgen.modes.forward.env as envmod

    config = load_create_config(repo="owner/native", dry_run=True)
    state = StageState(tmp_path / "state")
    repo = tmp_path / "repo"
    repo.mkdir()
    env = _native_env(tmp_path)
    expired = subprocess.TimeoutExpired(
        cmd=["docker", "build"], timeout=1200, output=b"partial\n", stderr=b"stuck\n"
    )

    def raise_timeout(*args, **kwargs):
        raise expired

    monkeypatch.setattr(environment_builds.subprocess, "run", raise_timeout)

    verdict = envmod._build_and_verify_closed_book(
        config=config,
        state=state,
        env=env,
        repo_path=repo,
        inference_df="FROM scratch\n",
        pre_cleanup_text="#!/bin/bash\ntrue\n",
        golden_patch="",
        forward_dir=tmp_path / "forward",
        threshold=0.9,
        test_command=["true"],
        python_install_contract={},
        test_manifest={},
    )

    assert verdict["reason"] == "final-image-build-timeout"
    assert verdict["timeout_seconds"] == 1200
    log = (state.logs_dir / "forward_final_image_build.log").read_text()
    assert "partial" in log and "timed out after 1200s" in log


def test_golden_rerun_accepts_explicit_profile_timeout(tmp_path: Path, monkeypatch):
    import programgen.modes.forward.env as envmod

    state = StageState(tmp_path / "state")
    repo = tmp_path / "repo"
    repo.mkdir()
    forward = tmp_path / "forward"
    forward.mkdir()
    calls: list[tuple[list[str], dict]] = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        if command[1:2] == ["run"]:
            raise subprocess.TimeoutExpired(
                cmd=command, timeout=900, output=b"running\n", stderr=b""
            )
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(environment_builds.subprocess, "run", fake_run)
    verdict = _measurement._golden_rerun_offline(
        load_create_config(repo="owner/native", dry_run=True),
        state,
        "example:native",
        "/workspace/repo",
        "",
        forward,
        0.9,
        repo_path=repo,
        test_command=["true"],
        python_install_contract={},
        test_manifest={},
        timeout_seconds=900,
    )

    assert verdict["reason"] == "golden-timeout"
    assert verdict["timeout_seconds"] == 900
    run_calls = [kwargs for command, kwargs in calls if command[1:2] == ["run"]]
    assert run_calls and run_calls[0]["timeout"] == 900


def test_local_timeout_preserves_partial_output_and_native_kind(
    tmp_path: Path, monkeypatch
):
    import programgen.modes.forward.env as envmod

    expired = subprocess.TimeoutExpired(
        cmd=["ctest"], timeout=900, output=b"1/4 Test #1: ok\n", stderr=b""
    )

    def raise_timeout(*args, **kwargs):
        raise expired

    monkeypatch.setattr('programgen.execution.sandbox.run_isolated', raise_timeout)
    report = _measurement._run_tests_local(
        tmp_path,
        ["ctest"],
        language="c",
        timeout_seconds=900,
    )
    assert report is not None
    assert report["timeout"] is True
    assert report["failure_kind"] == "c-test-timeout"
    assert "1/4 Test" in report["raw_output"]
