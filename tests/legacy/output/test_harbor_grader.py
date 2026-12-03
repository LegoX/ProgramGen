from __future__ import annotations

from pathlib import Path

import pytest

from programgen.artifacts.formats import _grader_py


def _grader_namespace() -> dict:
    namespace = {"__name__": "programgen_generated_grader_test"}
    exec(_grader_py(), namespace)
    return namespace


def _write_junit(path: Path, tests: list[tuple[str, str]]) -> None:
    cases = []
    for test_id, outcome in tests:
        classname, name = test_id.rsplit(".", 1)
        child = "" if outcome == "passed" else f"<{outcome} />"
        cases.append(
            f'<testcase classname="{classname}" name="{name}">{child}</testcase>'
        )
    path.write_text(
        "<testsuite>" + "".join(cases) + "</testsuite>",
        encoding="utf-8",
    )


def _score(
    tmp_path: Path,
    *,
    active: list[tuple[str, str]],
    ignored: list[tuple[str, str]],
) -> dict:
    results_xml = tmp_path / "results.xml"
    _write_junit(results_xml, [*active, *ignored])
    return _grader_namespace()["score_branch"](
        results_xml,
        {
            "tests": [test_id for test_id, _ in active],
            "ignored_tests": [
                {"name": test_id, "reasons": [{"id": "gold_fail"}]}
                for test_id, _ in ignored
            ],
        },
    )


def test_ignored_failure_does_not_affect_binary_reward(tmp_path: Path) -> None:
    result = _score(
        tmp_path,
        active=[("eval.tests.test_cli.test_active", "passed")],
        ignored=[("eval.tests.test_cli.test_ignored", "failure")],
    )

    assert result["passed"] == 1
    assert result["total"] == 1
    assert result["raw_total"] == 2
    assert result["ignored_total"] == 1
    assert _grader_namespace()["calculate_reward"](1, 1, complete=True) == 1.0


def test_active_failure_skip_and_missing_still_fail(tmp_path: Path) -> None:
    results_xml = tmp_path / "results.xml"
    _write_junit(
        results_xml,
        [
            ("eval.tests.test_cli.test_failure", "failure"),
            ("eval.tests.test_cli.test_skip", "skipped"),
            ("eval.tests.test_cli.test_ignored", "passed"),
        ],
    )
    result = _grader_namespace()["score_branch"](
        results_xml,
        {
            "tests": [
                "eval.tests.test_cli.test_failure",
                "eval.tests.test_cli.test_skip",
                "eval.tests.test_cli.test_missing",
            ],
            "ignored_tests": [{"name": "eval.tests.test_cli.test_ignored"}],
        },
    )

    assert result["passed"] == 0
    assert result["total"] == 3
    assert result["raw_total"] == 3
    assert result["ignored_total"] == 1
    assert result["missing_total"] == 1
    assert result["missing_tests"] == ["eval.tests.test_cli.test_missing"]


def test_no_ignored_tests_preserves_existing_counts(tmp_path: Path) -> None:
    result = _score(
        tmp_path,
        active=[
            ("eval.tests.test_cli.test_pass", "passed"),
            ("eval.tests.test_cli.test_fail", "failure"),
        ],
        ignored=[],
    )

    assert result["passed"] == 1
    assert result["total"] == 2
    assert result["raw_total"] == 2
    assert result["ignored_total"] == 0


def test_reward_is_pass_rate_but_incomplete_perfect_score_is_zero() -> None:
    calculate_reward = _grader_namespace()["calculate_reward"]

    assert calculate_reward(3, 4, complete=True) == 0.75
    assert calculate_reward(4, 4, complete=True) == 1.0
    assert calculate_reward(4, 4, complete=False) == 0.0


def test_unexpected_result_does_not_change_expected_denominator(
    tmp_path: Path,
) -> None:
    results_xml = tmp_path / "results.xml"
    _write_junit(
        results_xml,
        [
            ("eval.tests.test_cli.test_expected", "passed"),
            ("eval.tests.test_cli.test_unexpected", "passed"),
        ],
    )
    result = _grader_namespace()["score_branch"](
        results_xml,
        {"tests": ["eval.tests.test_cli.test_expected"], "ignored_tests": []},
    )

    assert result["passed"] == 1
    assert result["total"] == 1
    assert result["raw_total"] == 2
    assert result["unexpected_tests"] == ["eval.tests.test_cli.test_unexpected"]


def test_ambiguous_suffix_match_is_rejected(tmp_path: Path) -> None:
    results_xml = tmp_path / "results.xml"
    _write_junit(
        results_xml,
        [("one.test_same", "passed"), ("two.test_same", "passed")],
    )

    with pytest.raises(ValueError, match="ambiguous test id"):
        _grader_namespace()["score_branch"](
            results_xml,
            {"tests": ["test_same"], "ignored_tests": []},
        )


def test_duplicate_expected_ids_do_not_inflate_denominator(tmp_path: Path) -> None:
    results_xml = tmp_path / "results.xml"
    _write_junit(results_xml, [("eval.tests.test_cli.test_same", "passed")])

    result = _grader_namespace()["score_branch"](
        results_xml,
        {
            "tests": [
                "eval.tests.test_cli.test_same",
                "eval.tests.test_cli.test_same",
            ],
            "ignored_tests": [],
        },
    )

    assert result["passed"] == 1
    assert result["total"] == 1
    assert result["matched_total"] == 1
    assert result["missing_total"] == 0


def test_duplicate_actual_ids_are_aggregated_conservatively(tmp_path: Path) -> None:
    results_xml = tmp_path / "results.xml"
    _write_junit(
        results_xml,
        [
            ("eval.tests.test_cli.test_same", "passed"),
            ("tests.test_cli.test_same", "failure"),
        ],
    )

    result = _grader_namespace()["score_branch"](
        results_xml,
        {"tests": ["tests.test_cli.test_same"], "ignored_tests": []},
    )

    assert result["passed"] == 0
    assert result["total"] == 1
    assert result["matched_total"] == 1
    assert result["raw_total"] == 2
    assert result["missing_total"] == 0


def test_checkpoint_preserves_partial_pass_rate(tmp_path: Path) -> None:
    namespace = _grader_namespace()
    namespace["REWARD"] = tmp_path / "reward.txt"
    namespace["RESULTS_DIR"] = tmp_path / "results"

    payload = namespace["write_score"](
        passed=2,
        matched_total=2,
        raw_total=2,
        ignored_total=0,
        expected_active_total=4,
        expected_ignored_total=0,
        processed_branch_count=1,
        branch_count=2,
        timed_out_branches=["branch-a"],
        branch_results={"branch-a": {"passed": 2, "timed_out": True}},
    )

    assert payload["reward"] == 0.5
    assert payload["complete"] is False
    assert payload["missing_total"] == 2
    assert (tmp_path / "reward.txt").read_text() == "0.5\n"
    assert (tmp_path / "results" / "summary.json").is_file()


@pytest.mark.parametrize(("active_count", "ignored_count"), [(352, 8), (645, 217)])
def test_manifest_counts_define_scored_denominator(
    tmp_path: Path,
    active_count: int,
    ignored_count: int,
) -> None:
    result = _score(
        tmp_path,
        active=[
            (f"eval.tests.test_cli.test_active_{index}", "passed")
            for index in range(active_count)
        ],
        ignored=[
            (f"eval.tests.test_cli.test_ignored_{index}", "failure")
            for index in range(ignored_count)
        ],
    )

    assert result["passed"] == active_count
    assert result["total"] == active_count
    assert result["raw_total"] == active_count + ignored_count
    assert result["ignored_total"] == ignored_count
    assert result["expected_active_total"] == active_count
    assert result["expected_ignored_total"] == ignored_count


def test_whole_ignored_branch_stays_excluded() -> None:
    active_branch_names = _grader_namespace()["active_branch_names"]

    assert active_branch_names(
        {
            "branches": {
                "active": {"ignored": False},
                "ignored": {"ignored": True},
            }
        }
    ) == ["active"]
