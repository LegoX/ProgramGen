import pytest

from programgen.modes.forward.grader import score_test_run


@pytest.mark.parametrize("text,rc,expected,reward,complete", [
    ("90 passed, 10 failed", 1, 100, .90, True),
    ("89 passed, 11 failed", 1, 100, .89, True),
    ("100 passed", 124, 100, 0, False),
    ("90 passed", 0, 100, .90, False),
    ("no tests ran", 5, 100, 0, False),
    ("100 passed, 38 skipped", 0, 100, 1, True),
])
def test_legacy_partial_reward_and_completion(text, rc, expected, reward, complete):
    metrics = score_test_run(text, return_code=rc, expected_count=expected)
    assert metrics["reward"] == pytest.approx(reward)
    assert metrics["complete"] is complete
