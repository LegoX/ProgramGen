"""Focused regression tests for the reverse branch publication gate.

The tests patch the branch runner so that each case is deterministic and does
not require a container, a model call, or a real candidate executable.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

import programgen.modes.reverse.behavior_tests as bt
import programgen.modes.reverse.mode as mode
import programgen.modes.reverse.test_artifacts as _owner_programgen_modes_reverse_test_artifacts
import programgen.modes.reverse.tests as _owner_programgen_modes_reverse_tests


def _validate_with(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    expected: list[str],
    gold: dict,
    rerun: dict | None = None,
):
    """Run ``validate_branch`` against scripted gold/rerun/dummy reports."""

    branch_name = "branch"
    branch_tar = tmp_path / f"{branch_name}.tar.gz"
    # The runner is patched for these tests, so the archive itself need not be
    # materialized.  Keeping a concrete path still exercises branch-name
    # normalization and tests.json rewriting.
    tests_json = tmp_path / "tests.json"
    tests_json.write_text(json.dumps({"branches": {branch_name: {"tests": expected}}}))

    gold_report = copy.deepcopy(gold)
    rerun_report = copy.deepcopy(rerun if rerun is not None else gold)
    dummy_report = {
        "returncode": 1,
        "passed": 0,
        "total": len(expected),
        "tests": {test_id: {"passed": False} for test_id in expected},
        "output": "",
        "timeout": False,
    }
    reports = iter(
        [gold_report, rerun_report, *([dummy_report] * len(bt._DUMMY_EXECUTABLES))]
    )

    def scripted_run(*_args, **_kwargs):
        return copy.deepcopy(next(reports))

    monkeypatch.setattr(bt, "_run_branch", scripted_run)
    monkeypatch.setattr(bt, "_weak_assertion_tests", lambda *_args, **_kwargs: set())
    return bt.validate_branch(
        branch_tar=branch_tar,
        tests_json_path=tests_json,
        gold_executable=tmp_path / "gold",
    )


def _passing_report(test_id: str, *, output: str = "") -> dict:
    return {
        "returncode": 0,
        "passed": 1,
        "total": 1,
        "tests": {test_id: {"passed": True}},
        "output": output,
        "timeout": False,
    }


def test_healthy_branch_output_mentioning_timeout_is_publishable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    report = _validate_with(
        monkeypatch,
        tmp_path,
        expected=["t::a"],
        gold=_passing_report(
            "t::a", output="test_timeout_handling PASSED\ntimeout=10\n"
        ),
    )

    assert report["timeout"] is False
    assert report["branch_publishable"] is True
    assert report["rejection_reason"] is None


def test_process_timeout_remains_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    report = _validate_with(
        monkeypatch,
        tmp_path,
        expected=["t::a"],
        gold={
            "returncode": 124,
            "passed": 0,
            "total": 1,
            "tests": {},
            "output": "",
            "timeout": True,
        },
    )

    assert report["timeout"] is True
    assert report["branch_publishable"] is False
    assert "timeout" in (report["rejection_reason"] or "")


def test_empty_branch_is_rejected_with_a_reason(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    report = _validate_with(
        monkeypatch,
        tmp_path,
        expected=[],
        gold={"returncode": 0, "passed": 0, "total": 0, "tests": {}, "output": ""},
    )

    assert report["branch_publishable"] is False
    assert "empty-branch" in (report["rejection_reason"] or "")


def test_rerun_is_independently_required_to_be_complete(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    report = _validate_with(
        monkeypatch,
        tmp_path,
        expected=["t::a"],
        gold=_passing_report("t::a"),
        rerun={
            "returncode": 0,
            "passed": 0,
            "total": 0,
            "tests": {},
            "output": "",
            "timeout": True,
        },
    )

    assert report["branch_publishable"] is False
    assert report["gold_complete_passed"] is True
    assert report["gold_rerun_complete_passed"] is False
    assert "rerun-incomplete" in (report["rejection_reason"] or "")


def test_rerun_only_unexpected_test_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rerun = _passing_report("t::a")
    rerun["tests"]["t::extra"] = {"passed": True}
    rerun["total"] = 2
    report = _validate_with(
        monkeypatch,
        tmp_path,
        expected=["t::a"],
        gold=_passing_report("t::a"),
        rerun=rerun,
    )

    assert report["rerun_only_unexpected_tests"] == ["t::extra"]
    assert "rerun-unexpected-tests" in (report["rejection_reason"] or "")
    assert "rerun-incomplete" in (report["rejection_reason"] or "")
    assert report["branch_publishable"] is False


def test_missing_archive_yields_structured_rejection(
    tmp_path: Path,
) -> None:
    branch_name = "missing"
    tests_json = tmp_path / "tests.json"
    tests_json.write_text(json.dumps({"branches": {branch_name: {"tests": ["t::a"]}}}))

    report = bt.validate_branch(
        branch_tar=tmp_path / f"{branch_name}.tar.gz",
        tests_json_path=tests_json,
        gold_executable=tmp_path / "gold",
    )

    assert report["branch_publishable"] is False
    assert "missing-branch-archive" in (report["rejection_reason"] or "")


def test_empty_branch_cannot_escape_aggregate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tests_json = tmp_path / "tests.json"
    tests_json.write_text(
        json.dumps(
            {
                "branches": {
                    "healthy": {"tests": ["t::a"]},
                    "empty": {"tests": []},
                }
            }
        )
    )
    reports = {
        "healthy": {
            "expected_tests": 1,
            "active_tests": 1,
            "branch_publishable": True,
            "gold_complete_passed": True,
            "dummy_failed": True,
        },
        "empty": {
            "expected_tests": 0,
            "active_tests": 0,
            "branch_publishable": False,
            "gold_complete_passed": False,
            "dummy_failed": False,
            "rejection_reason": "empty-branch",
        },
    }
    monkeypatch.setattr(
        __import__(
            "programgen.modes.reverse.test_artifacts", fromlist=["validate_branch"]
        ),
        "validate_branch",
        lambda *, branch_tar, tests_json_path, gold_executable, timeout, executable_env=None: (
            reports[branch_tar.name.removesuffix(".tar.gz")]
        ),
    )

    aggregate = _owner_programgen_modes_reverse_test_artifacts._validate_branches(
        tmp_path,
        tests_json,
        tmp_path / "gold",
        True,
    )

    assert aggregate["branch_publishable"] is False
    assert set(aggregate["branches"]) == {"healthy", "empty"}


def test_missing_branch_publishable_field_fails_closed() -> None:
    from programgen.config import load_create_config

    config = load_create_config(repo="owner/repo")
    manifest = {
        "test_generation_source": "claude-code-sdk",
        "sdk_health_check": {"passed": True},
        "test_count": 1,
        "assertion_lint": {"pass_rate": 1.0},
        "coverage_categories": ["cli"],
        "dummy_validation": {"gold_passed": True, "dummy_failed": True},
    }

    assert (
        _owner_programgen_modes_reverse_test_artifacts._agent_tests_meet_gate(
            config, manifest
        )
        is False
    )


def test_quality_report_missing_branch_publishable_fails_closed(tmp_path: Path) -> None:
    """Final quality/metadata propagation must preserve the explicit gate."""

    from programgen.modes.reverse.test_artifacts import write_quality_report

    report = write_quality_report(
        path=tmp_path / "quality.json",
        build_success=True,
        test_count=1,
        assertion_lint={"pass_rate": 1.0},
        docs_manifest={"included": ["README.md"], "leak_scan_pass": True},
        dummy_validation={"gold_passed": True, "dummy_failed": True, "branches": {}},
        min_tests=1,
        min_coverage_categories=1,
        generated_tests={
            "strategy": "agent",
            "test_generation_source": "claude-code-sdk",
            "sdk_health_check": {"passed": True},
            "training_eligible": True,
            "coverage_categories": ["cli"],
        },
    )

    assert report["branch_publishable"] is False
    assert report["recommended_for_training"] is False


@pytest.mark.parametrize("payload", ["{", "[]", "null", "{}"])
def test_partial_manifest_is_not_adopted(tmp_path, payload):
    manifest = tmp_path / "test_manifest.json"
    manifest.write_text(payload)
    assert (
        _owner_programgen_modes_reverse_test_artifacts._adopt_agent_tests(
            manifest, tmp_path / "branches", tmp_path / "tests.json"
        )
        is None
    )


@pytest.mark.parametrize(
    "error,expected",
    [
        ("direct Messages agent reached max_turns=80", True),
        ("direct Messages session timed out after 5400s", True),
        ("HTTP 503", False),
        ("direct tool Bash failed: permission denied", False),
    ],
)
def test_only_budget_exhaustion_enters_salvage(error, expected):
    assert (
        _owner_programgen_modes_reverse_tests._agent_budget_exhausted(error)
        is expected
    )


def test_full_id_overrides_conflicting_class_in_all_catalog_shapes():
    item = {
        "branch": "help",
        "file": "eval/tests/test_cli.py",
        "test": "test_cli.TestCLI.test_help",
        "class": "test_cli",
        "id": "eval.tests.test_cli.TestCLI.test_help",
    }
    expected = item["id"]
    assert (
        _owner_programgen_modes_reverse_test_artifacts._agent_branch_list_test_id(
            item, "help"
        )
        == expected
    )
    assert bt._test_id_from_catalog_item(item, "help") == expected
    assert (
        _owner_programgen_modes_reverse_test_artifacts._programbench_tests_json_from_agent_catalog(
            {"tests": [item]}
        )["branches"]["help"]["tests"]
        == [expected]
    )
    assert (
        _owner_programgen_modes_reverse_test_artifacts._programbench_tests_json_from_agent_branch_dict(
            {"branches": {"help": {"tests": [item]}}}
        )["branches"]["help"]["tests"]
        == [expected]
    )


def test_parameter_suffix_and_nested_module_survive_normalization():
    value = "eval/tests/nested/test_cli.py::TestCLI::test_help[url.a::b]"
    expected = "eval.tests.nested.test_cli.TestCLI.test_help[url.a::b]"
    assert bt.canonical_test_id(value) == expected
    assert (
        bt.catalog_test_id(
            {
                "file": "eval/tests/nested/test_cli.py",
                "test": "test_help[url.a::b]",
                "class": "TestCLI",
            },
            "help",
        )
        == expected
    )


def test_ambiguous_short_id_is_not_accepted():
    results = {
        "eval.tests.test_a.test_same": {"passed": True},
        "eval.tests.test_b.test_same": {"passed": False},
    }
    assert bt._lookup_test_result(results, "test_same") is None
    assert bt._lookup_test_result(results, "eval.tests.test_b.test_same") == {
        "passed": False
    }
    ignored = bt._ignored_tests_for_branch(
        expected_tests=["test_same"],
        gold_tests=results,
        gold_rerun_tests=results,
        dummy_reports={},
        weak_tests=set(),
    )
    assert {"id": "test_id_missing_or_ambiguous"} in ignored["test_same"]
    assert {"id": "gold_fail"} not in ignored["test_same"]
