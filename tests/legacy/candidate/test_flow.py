from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from programgen.execution.state import StageState
from programgen.models import (
    BuildabilityResult,
    CreateConfig,
    ProjectProfile,
    PromotionResult,
    PublishedTask,
    QualityDecision,
    RepoRef,
    RuntimeConfig,
    StaticResult,
    buildability_result_from_record,
    buildability_result_to_record,
)
from programgen.modes.base import (
    EnvArtifacts,
    ModeHandler,
    ReferenceArtifacts,
    SpecArtifacts,
)
from programgen.modes.base import TestArtifacts as ModeTestArtifacts
from programgen.modes.registry import register_mode, unregister_mode
from programgen.modes.reverse.mode import ReverseMode
from programgen.pipeline import BuildabilityRejected, CandidateFlow, QualityRejected
from programgen.production import build_candidate


class RecordingMode(ModeHandler):
    name = "recording"
    events: list[str] = []
    promote_inputs: list[tuple[bool, tuple[str, ...]]] = []
    build_status = "passed"
    quality_status = "accepted"
    quality_statuses: list[str] = []

    def static_check(self, *, candidate=None):
        type(self).events.append("static")
        repo_path = self.state.root / "repo"
        repo_path.mkdir(parents=True, exist_ok=True)
        return StaticResult(
            ref=self.ref,
            repo_path=repo_path,
            profile=ProjectProfile(language="python", build_system="python"),
            runtime_manifest={"fingerprint": "runtime"},
            work_dir=self.state.root,
            candidate=dict(candidate or {}),
        )

    def check_buildability(self, static):
        type(self).events.append("buildability")
        return BuildabilityResult(
            static=static,
            mode="recording",
            status=type(self).build_status,
            reason=(
                None
                if type(self).build_status == "passed"
                else "mode buildability failed"
            ),
        )

    def promote(self, buildability, *, previous=None, feedback=()):
        type(self).events.append("promote")
        type(self).promote_inputs.append((previous is not None, tuple(feedback)))
        return PromotionResult(
            buildability=buildability,
            reference=ReferenceArtifacts(
                repo_path=buildability.static.repo_path,
                profile=buildability.static.profile,
            ),
            tests=ModeTestArtifacts(),
            spec=SpecArtifacts(),
            environment=EnvArtifacts(),
            metadata={"feedback": list(feedback)},
        )

    def evaluate_quality(self, promotion, *, attempt=0):
        type(self).events.append("quality")
        status = (
            type(self).quality_statuses.pop(0)
            if type(self).quality_statuses
            else type(self).quality_status
        )
        return QualityDecision(
            status=status,
            report={"attempt": attempt},
            feedback=(f"repair-attempt-{attempt}",),
        )

    def publish(self, promotion, quality):
        type(self).events.append("publish")
        task_dir = self.config.output / self.ref.instance_id
        task_dir.mkdir(parents=True, exist_ok=True)
        return PublishedTask(
            mode="recording",
            task_dir=task_dir,
            quality=quality,
        )


@pytest.fixture(autouse=True)
def recording_mode():
    RecordingMode.events = []
    RecordingMode.promote_inputs = []
    RecordingMode.build_status = "passed"
    RecordingMode.quality_status = "accepted"
    RecordingMode.quality_statuses = []
    register_mode("recording", RecordingMode)
    try:
        yield
    finally:
        unregister_mode("recording")


def _ref() -> RepoRef:
    return RepoRef(
        owner="owner",
        name="repo",
        url="https://github.com/owner/repo.git",
        requested_ref="a" * 40,
        commit="a" * 40,
        default_branch="main",
    )


def _config(
    root: Path,
    *,
    publish_rejected: bool = True,
) -> CreateConfig:
    return CreateConfig(
        repo="owner/repo",
        mode="recording",
        output=root / "out",
        state_dir=root / "state",
        publish_rejected=publish_rejected,
    )


def test_candidate_flow_runs_the_five_public_stages_in_order() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        result = CandidateFlow(_config(root), resolved_ref=_ref()).run_result()

    assert result.mode == "recording"
    assert RecordingMode.events == [
        "static",
        "buildability",
        "promote",
        "quality",
        "publish",
    ]


def test_prepared_buildability_skips_static_and_mode_check() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        static = StaticResult(
            ref=_ref(),
            repo_path=root / "shared-repo",
            profile=ProjectProfile(language="python", build_system="python"),
            runtime_manifest={"fingerprint": "runtime"},
            work_dir=root / "shared-work",
        )
        buildability = BuildabilityResult(
            static=static,
            mode="recording",
            status="passed",
        )
        result = CandidateFlow(
            _config(root),
            prepared_buildability=buildability,
        ).run_result()

    assert result.task_dir.name == _ref().instance_id
    assert RecordingMode.events == ["promote", "quality", "publish"]


def test_mode_buildability_failure_does_not_enter_promotion() -> None:
    RecordingMode.build_status = "failed"
    with tempfile.TemporaryDirectory() as tmp:
        with pytest.raises(BuildabilityRejected):
            CandidateFlow(_config(Path(tmp)), resolved_ref=_ref()).run_result()

    assert RecordingMode.events == ["static", "buildability"]


def test_terminal_quality_does_not_enter_output_writer() -> None:
    RecordingMode.quality_status = "terminal"
    with tempfile.TemporaryDirectory() as tmp:
        with pytest.raises(QualityRejected):
            CandidateFlow(
                _config(Path(tmp), publish_rejected=False),
                resolved_ref=_ref(),
            ).run_result()

    assert RecordingMode.events == [
        "static",
        "buildability",
        "promote",
        "quality",
    ]


def test_repairable_quality_reuses_previous_artifacts_and_feedback() -> None:
    RecordingMode.quality_statuses = ["repairable", "accepted"]
    with tempfile.TemporaryDirectory() as tmp:
        result = CandidateFlow(
            _config(Path(tmp)),
            resolved_ref=_ref(),
        ).run_result()

    assert result.quality.accepted
    assert RecordingMode.events == [
        "static",
        "buildability",
        "promote",
        "quality",
        "promote",
        "quality",
        "publish",
    ]
    assert RecordingMode.promote_inputs == [
        (False, ()),
        (True, ("repair-attempt-0",)),
    ]


def test_repair_limit_turns_repairable_quality_into_terminal() -> None:
    RecordingMode.quality_status = "repairable"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        config = CreateConfig(
            repo="owner/repo",
            mode="recording",
            output=root / "out",
            state_dir=root / "state",
            max_repair_attempts=1,
            publish_rejected=False,
        )
        with pytest.raises(QualityRejected):
            CandidateFlow(config, resolved_ref=_ref()).run_result()

    assert RecordingMode.events == [
        "static",
        "buildability",
        "promote",
        "quality",
        "promote",
        "quality",
    ]
    assert "publish" not in RecordingMode.events


def test_repair_limit_records_machine_readable_exhaustion_evidence() -> None:
    RecordingMode.quality_status = "repairable"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        config = CreateConfig(
            repo="owner/repo",
            mode="recording",
            output=root / "out",
            state_dir=root / "state",
            max_repair_attempts=0,
            publish_rejected=True,
        )
        result = CandidateFlow(config, resolved_ref=_ref()).run_result()

    assert result.quality.status == "terminal"
    assert result.quality.report == {
        "attempt": 0,
        "failure_kind": "repair-exhausted",
    }


def test_buildability_record_round_trip_preserves_shared_static_result() -> None:
    static = StaticResult(
        ref=_ref(),
        repo_path=Path("/workspace/repo"),
        profile=ProjectProfile(
            language="python",
            build_system="python",
            docs=[Path("README.md")],
            candidate_binaries=["tool"],
        ),
        runtime_manifest={"runtime": "python", "fingerprint": "runtime"},
        work_dir=Path("/workspace"),
        candidate={"candidate_key": "owner/repo@aaaaaaaaaaaa"},
    )
    original = BuildabilityResult(
        static=static,
        mode="recording",
        status="passed",
        artifacts={"artifact": "/workspace/precheck.json"},
    )

    restored = buildability_result_from_record(buildability_result_to_record(original))

    assert restored == original


def test_registered_mode_needs_no_production_orchestrator_branch(
    tmp_path: Path,
) -> None:
    candidate = {
        "candidate_key": "owner/repo@aaaaaaaaaaaa",
        "full_name": "Owner/Repo",
        "owner": "Owner",
        "name": "Repo",
        "clone_url": "https://github.com/Owner/Repo.git",
        "commit": "a" * 40,
    }
    profile = ProjectProfile(
        language="python",
        build_system="python",
        candidate_binaries=[],
    )

    def fake_clone(
        _resolved: RepoRef,
        destination: Path,
        *,
        clean_existing: bool = False,
    ) -> None:
        assert clean_existing
        destination.mkdir(parents=True)
        (destination / "pyproject.toml").write_text(
            "[project]\nname = 'repo'\n",
            encoding="utf-8",
        )

    def broken_config(_context):
        raise RuntimeError("broken mode config")

    register_mode(
        "broken_config",
        RecordingMode,
        build_config_factory=broken_config,
    )
    try:
        with (
            patch(
                "programgen.production.clone_at_ref",
                side_effect=fake_clone,
            ),
            patch(
                "programgen.production.profile_project",
                return_value=profile,
            ),
            patch(
                "programgen.production.resolve_runtime",
                return_value={
                    "runtime": "python",
                    "version": "3.11",
                    "fingerprint": "runtime",
                },
            ),
        ):
            build_record = build_candidate(
                candidate,
                run_dir=tmp_path / "run",
                runtime=RuntimeConfig(),
                smoke_timeout_seconds=5,
                modes=("broken_config", "recording"),
            )
    finally:
        unregister_mode("broken_config")

    assert build_record["accepted"]
    assert build_record["mode_checks"]["broken_config"]["status"] == "failed"
    assert build_record["mode_checks"]["recording"]["status"] == "passed"
    assert RecordingMode.events == ["buildability"]

    buildability = buildability_result_from_record(
        build_record["buildability_results"]["recording"]
    )
    RecordingMode.events = []
    direct = CandidateFlow(
        CreateConfig(
            repo="owner/repo",
            mode="recording",
            output=tmp_path / "direct-out",
            state_dir=tmp_path / "direct-state",
        ),
        prepared_buildability=buildability,
    ).run_result()
    direct_events = list(RecordingMode.events)

    assert direct.quality.accepted
    assert direct_events == ["promote", "quality", "publish"]


def test_reverse_quality_policy_rejects_negative_recommendation(
    tmp_path: Path,
    monkeypatch,
) -> None:
    static = StaticResult(
        ref=_ref(),
        repo_path=tmp_path / "repo",
        profile=ProjectProfile(language="python", build_system="python"),
        runtime_manifest={"fingerprint": "runtime"},
        work_dir=tmp_path,
    )
    buildability = BuildabilityResult(
        static=static,
        mode="reverse",
        status="passed",
    )
    promotion = PromotionResult(
        buildability=buildability,
        reference=ReferenceArtifacts(
            repo_path=static.repo_path,
            profile=static.profile,
        ),
        tests=ModeTestArtifacts(),
        spec=SpecArtifacts(),
        environment=EnvArtifacts(),
    )
    handler = ReverseMode(
        CreateConfig(repo="owner/repo"),
        StageState(tmp_path / "state"),
        static.ref,
    )
    monkeypatch.setattr(
        handler,
        "quality_gate",
        lambda *_args: {
            "recommended_for_training": False,
            "rejection_reason": "quality gate failed",
        },
    )

    decision = handler.evaluate_quality(promotion)

    assert decision.status == "terminal"
    assert decision.feedback == ("quality gate failed",)
