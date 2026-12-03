from types import SimpleNamespace
from unittest.mock import patch

import pytest

from programgen.execution.state import StageState
from programgen.modes.forward.measurement import _docker_build
from programgen.production import classify_build_failure


@pytest.mark.parametrize(
    "message",
    [
        "NotFound: content digest sha256:" + "a" * 64 + ": not found",
        'unable to find image "sha256:' + "b" * 64 + '"',
        "No such image: sha256:" + "c" * 64,
    ],
)
def test_missing_cache_rebuilds_once_without_cache(tmp_path, message):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "original.py").write_text("print(1)\n")
    state = StageState(tmp_path / "state")
    responses = [
        SimpleNamespace(returncode=1, stdout="dependency setup passed", stderr=message),
        SimpleNamespace(returncode=0, stdout="rebuilt", stderr=""),
    ]
    with patch(
        "programgen.modes.forward.measurement.subprocess.run",
        side_effect=responses,
    ) as run:
        assert _docker_build(
            repo, "FROM scratch\n", "sample:env", state, timeout_seconds=300
        )
    first, second = [call.args[0] for call in run.call_args_list]
    assert (
        "--no-cache" not in first and second == first[:2] + ["--no-cache"] + first[2:]
    )
    assert 0 < run.call_args_list[1].kwargs["timeout"] <= 300
    log = (state.logs_dir / "forward_env_build.log").read_text()
    assert message in log and "rebuilt" in log and "retrying once" in log
    assert classify_build_failure(message) == ("infrastructure", True)


@pytest.mark.parametrize(
    "message", ["pip: dependency conflict", "candidate compilation failed"]
)
def test_candidate_errors_are_not_cache_retried(tmp_path, message):
    repo = tmp_path / "repo"
    repo.mkdir()
    state = StageState(tmp_path / "state")
    with patch(
        "programgen.modes.forward.measurement.subprocess.run",
        return_value=SimpleNamespace(returncode=1, stdout="", stderr=message),
    ) as run:
        assert not _docker_build(repo, "FROM scratch\n", "sample:env", state)
    assert run.call_count == 1
