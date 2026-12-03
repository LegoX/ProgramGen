"""The published grader must score the same TAP suite as build measurement."""
import pytest

from programgen.modes.forward.grader import score_test_run
from programgen.modes.forward.measurement import _parse_test_output


@pytest.mark.parametrize("failed", [0, 1, 16])
def test_measured_tap_and_original_score_formula_agree(failed):
    lines = ["0 errors, 7 warnings", "TAP version 13"]
    lines += [f"{'not ok' if i <= failed else 'ok'} {i} assertion" for i in range(1, 154)]
    lines += ["1..153", "  diagnostic: '999 passed, 0 failed'", f"[programgen] test exit code: {bool(failed):d}"]
    text = "\n".join(lines)
    measured = _parse_test_output(text, language="javascript")
    scored = score_test_run(text, return_code=int(bool(failed)), expected_count=153)
    assert measured["total"] == scored["denominator"] == 153
    assert measured["passed"] == scored["passed"] == 153 - failed
    assert scored["reward"] == pytest.approx((153 - failed) / 153)
    assert scored["complete"]
    larger = score_test_run(text, return_code=int(bool(failed)), expected_count=200)
    assert larger["denominator"] == 200 and not larger["complete"]


@pytest.mark.parametrize("text,rc", [
    ("TAP version 13\nok 1 good\n1..2", 0),
    ("TAP version 13\nok 1 good\nok 1 duplicate\n1..2", 0),
    ("TAP version 13\nok 1 good\n1..1\nBail out! fatal", 0),
    ("TAP version 13\nok 1 good\n1..1", 124),
    ("TAP version 13\nok 1 good\n1..1", 1),
    ("TAP version 13\nok 1 skipped # SKIP unavailable\n1..1", 0),
])
def test_incomplete_tap_cannot_receive_success(text, rc):
    result = score_test_run(text, return_code=rc, expected_count=2)
    assert result["reward"] == 0
    assert not result["complete"]


def test_nested_tap_and_skip_todo_do_not_inflate_denominator():
    text = "TAP version 13\n    ok 1 nested\n    1..1\nok 1 parent\nok 2 skip # SKIP\nnot ok 3 todo # TODO\nnot ok 4 failure\n1..4\n"
    result = score_test_run(text, return_code=1, expected_count=2)
    assert result["passed"] == result["failed"] == 1
    assert result["denominator"] == 2 and result["reward"] == .5
