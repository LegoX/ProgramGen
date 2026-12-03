from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from programgen.execution.state import StageState
from programgen.models import (
    AgentConfig,
    CapabilityDoc,
    ComponentProfile,
    CreateConfig,
    ForwardDocsConfig,
    ProjectProfile,
    RepoEnv,
    RepoRef,
)
from programgen.modes.base import ReferenceArtifacts, SpecArtifacts
from programgen.modes.forward.docs import (
    _finalize_document_spec,
    derive_prose_budget,
)
from programgen.modes.forward.document_review import (
    ensure_document_contract,
    verify_coverage,
)
from programgen.modes.forward.mode import forward_quality_gate
from programgen.modes.forward.profiles import profile_repository
from programgen.modes.forward.test_contracts import PythonAdapter, RepoProfile
from programgen.modes.forward.test_payloads import collect_repo_tests


def _ref() -> RepoRef:
    return RepoRef(
        owner="owner",
        name="budget-fixture",
        url="https://github.com/owner/budget-fixture.git",
        requested_ref="main",
        commit="abcdef0123456789",
    )


def _components(count: int = 3) -> list[ComponentProfile]:
    return [
        ComponentProfile(
            name=f"function_{index}",
            import_path=f"pkg.module_{index}.function_{index}",
            classification="direct",
            public_api=[f"def function_{index}(value: int) -> int:"],
            metadata={"module": f"pkg.module_{index}"},
        )
        for index in range(count)
    ]


def _document_fixture(
    tmp_path: Path,
    *,
    max_words: int,
    component_count: int = 3,
    prose: str | None = None,
) -> tuple[CreateConfig, StageState, RepoProfile, SpecArtifacts]:
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    for index in range(component_count):
        (repo / "pkg" / f"module_{index}.py").write_text(
            f"def function_{index}(value: int) -> int:\n    return value + {index}\n",
            encoding="utf-8",
        )
    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pyproject.toml").write_text(
        "[project]\nname = 'budget-fixture'\nversion = '0.1'\n",
        encoding="utf-8",
    )

    components = _components(component_count)
    repo_profile = RepoProfile(language="python", components=components)
    config = CreateConfig(
        repo="owner/budget-fixture",
        output=tmp_path / "output",
        state_dir=tmp_path / "state",
        agent=AgentConfig(run_agent=False),
        forward_docs=ForwardDocsConfig(
            use_agent=False,
            min_document_words=0,
            max_document_words=max_words,
            use_llm_ability_outline=False,
            use_llm_critic=False,
        ),
    )
    state = StageState(tmp_path / "state")
    repo_env = RepoEnv(
        image_tag="pgwob/owner-budget-fixture:env",
        workdir="/workspace/repo",
        test_command=["python", "-m", "pytest", "-q"],
        repo=_ref().url,
        commit=_ref().commit,
        language="python",
        user="owner",
    )
    cap = CapabilityDoc(
        capability="core arithmetic",
        components=[component.import_path for component in components],
        final=prose
        or ("A prose paragraph describing the tested behavior. " * 40).strip(),
        draft="Implementation guidance. " * 20,
    )
    cap._components = components  # type: ignore[attr-defined]
    spec = _finalize_document_spec(
        config,
        state,
        _ref(),
        ProjectProfile(language="python", build_system="python"),
        repo,
        repo_env,
        [],
        "A small arithmetic package.",
        [cap],
        ["tests/test_api.py"],
        repo_profile,
        "deterministic",
        finish_stage=False,
    )
    return config, state, repo_profile, spec


def test_over_budget_document_keeps_contract_signatures_and_fences(
    tmp_path: Path,
) -> None:
    _config, _state, profile, spec = _document_fixture(tmp_path, max_words=20)
    document = spec.document or ""

    assert spec.docs_manifest["pool"] == "hard"
    assert spec.docs_manifest["pool_reason"] == "document-contract-exceeds-budget"
    assert spec.docs_manifest["length_ok"] is False
    assert "## Install / Reconstruction Contract" in document
    assert "**Test startup**" in document
    assert "```python\n" in document
    assert "\n```" in document
    for component in profile.components:
        assert component.import_path in document
        for signature in component.public_api:
            assert signature in document


def test_over_budget_document_is_not_flattened_or_cut_inside_a_signature(
    tmp_path: Path,
) -> None:
    _config, _state, profile, spec = _document_fixture(tmp_path, max_words=20)
    document = spec.document or ""

    # Exact reference lines remain line-delimited; the old last-resort compactor
    # joined all words and could cut a signature in the middle.
    for component in profile.components:
        for signature in component.public_api:
            assert f"\n{signature}\n" in document
    assert "\n" in document
    assert " …" not in document.split("#### Exact API Reference", 1)[-1]


def test_feasible_and_disabled_budgets_are_standard(tmp_path: Path) -> None:
    _config, _state, _profile, feasible = _document_fixture(
        tmp_path / "feasible", max_words=5000
    )
    assert feasible.docs_manifest["pool"] == "standard"
    assert feasible.docs_manifest["pool_reason"] is None
    assert feasible.docs_manifest["length_ok"] is True

    _config, _state, _profile, disabled = _document_fixture(
        tmp_path / "disabled", max_words=0
    )
    assert disabled.docs_manifest["pool"] == "standard"
    assert disabled.docs_manifest["pool_reason"] is None
    assert disabled.docs_manifest["length_ok"] is True
    assert disabled.docs_manifest["max_word_count"] == 0


def test_prose_budget_accounts_for_deterministic_api_surface(tmp_path: Path) -> None:
    _config, _state, profile, _spec = _document_fixture(tmp_path, max_words=12000)
    caps = [CapabilityDoc(capability="one"), CapabilityDoc(capability="two")]
    small = derive_prose_budget(profile, caps, 12000)
    larger_profile = RepoProfile(
        language="python",
        components=_components(30),
    )
    large = derive_prose_budget(larger_profile, caps, 12000)
    assert large < small
    assert large >= 0


def test_missing_signature_and_leaf_substring_fail_coverage() -> None:
    component = ComponentProfile(
        name="add",
        import_path="pkg.core.add",
        classification="direct",
        public_api=["def add(value: int) -> int:"],
        metadata={"module": "pkg.core"},
    )
    profile = RepoProfile(language="python", components=[component])
    missing_signature = verify_coverage(
        "The documented component is pkg.core.add.\n",
        profile,
    )
    assert missing_signature["covered"] is False
    assert "pkg.core.add" in missing_signature["missing_signatures"]

    leaf_false_positive = verify_coverage("The address field is padded.\n", profile)
    assert leaf_false_positive["covered"] is False
    assert "pkg.core.add" in leaf_false_positive["missing_direct"]


def test_hard_document_pool_remains_training_eligible_without_repair(
    tmp_path: Path,
) -> None:
    from programgen.pipeline import RepairCoordinator
    from programgen.modes.forward.mode import ForwardMode

    config = CreateConfig(
        repo="owner/budget-fixture",
        output=tmp_path / "output",
        state_dir=tmp_path / "state",
        agent=AgentConfig(run_agent=False),
    )
    state = StageState(tmp_path / "state")
    recipe = ForwardMode(config, state, _ref())
    report = {
        "recommended_for_training": True,
        "pool": "hard",
        "pool_reason": "document-contract-exceeds-budget",
        "document": {
            "meets_min_words": True,
            "length_ok": False,
            "missing_sections": [],
        },
        "doc_covers_direct": True,
        "doc_source_ok": True,
        "leak_scan": {"leaked": False},
        "selection": {"passed": True},
        "test_count": 1,
        "test_patch_present": True,
        "python_install_contract_passed": True,
        "test_import_contract_matches_profile": True,
    }
    recipe.quality_gate = lambda *_args, **_kwargs: report  # type: ignore[method-assign]
    promotion = SimpleNamespace(reference=None, tests=None, spec=None, environment=None)
    recipe.promote = lambda *_args, **_kwargs: promotion  # type: ignore[method-assign]
    with patch.object(
        recipe, "repair_spec", side_effect=AssertionError("must not repair")
    ):
        outcome = RepairCoordinator(max_repairs=2).run(recipe, object())
    assert outcome.quality.status == "accepted"
    assert outcome.quality.accepted is True
    assert outcome.repair_count == 0
    assert outcome.quality.report["pool"] == "hard"


def test_quality_report_preserves_document_and_test_pool_evidence(
    tmp_path: Path,
) -> None:
    # Exercise the quality boundary with a real collected Python payload.  The
    # fixture intentionally uses a local backend, so this remains deterministic.
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "pkg/__init__.py").write_text("def add(value):\n    return value + 1\n")
    (repo / "tests/test_api.py").write_text(
        "from pkg import add\n\ndef test_add():\n    assert add(1) == 2\n"
    )
    (repo / "pyproject.toml").write_text(
        "[project]\nname='pkg'\nversion='0.1'\n",
    )
    config = CreateConfig(
        repo="owner/pkg",
        output=tmp_path / "output",
        state_dir=tmp_path / "state",
        agent=AgentConfig(run_agent=False),
        forward_docs=ForwardDocsConfig(use_agent=False, min_document_words=0),
    )
    object.__setattr__(config.runtime, "backend", "local")
    object.__setattr__(config.env, "min_measured_tests", 1)
    state = StageState(tmp_path / "state")
    profile = ProjectProfile(language="python", build_system="python")
    adapter = PythonAdapter()
    repo_profile = profile_repository(config, state, repo, profile, adapter)
    tests = collect_repo_tests(config, state, repo, profile, adapter)
    spec = SpecArtifacts(document="placeholder")
    spec.docs_manifest = {
        "pool": "hard",
        "pool_reason": "document-contract-exceeds-budget",
        "coverage": {"covered": True, "direct_total": 1},
    }
    reference = ReferenceArtifacts(
        repo_path=repo,
        profile=profile,
        repo_env=RepoEnv(
            image_tag="local",
            workdir="/workspace/repo",
            test_command=tests.test_manifest["test_command"],
            repo="https://github.com/owner/pkg.git",
            commit=_ref().commit,
            language="python",
        ),
    )
    selection = {
        "passed": True,
        "measured_test_count": 1,
        "min_measured_tests": 1,
        "pool": "hard",
        "pool_reason": "measured-test-count-over-limit",
    }
    report = forward_quality_gate(
        config,
        state,
        reference,
        tests,
        spec,
        selection,
        repo_profile,
    )
    assert report["pool"] == "hard"
    assert report["pool_reason"] == "document-contract-exceeds-budget"
    assert report["document_pool"] == "hard"
    assert report["test_pool"] == "hard"
    assert report["test_pool_reason"] == "measured-test-count-over-limit"
