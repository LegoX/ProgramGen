from programgen.modes.forward.measurement import (
    _FAILURE_SUMMARY_LIMIT,
    _classify_environment_build_failure,
    _failure_headline,
    _measured_failure_summary,
)


def test_summary_keeps_context_before_and_after_the_marker():
    text = (
        "\n".join(f"line{i}" for i in range(100))
        + "\nERROR: subprocess-exited-with-error\nafter1\nafter2"
    )
    summary = _measured_failure_summary(text, ("subprocess-exited-with-error",))
    assert "line60" in summary and "line99" in summary and "after2" in summary
    assert "line10\n" not in summary
    assert _failure_headline(summary) == "line60"


def test_summary_without_marker_keeps_the_tail_and_is_bounded():
    text = "\n".join("x" * 400 for _ in range(50))
    summary = _measured_failure_summary(text, ("nope",))
    assert len(summary) <= _FAILURE_SUMMARY_LIMIT and summary
    assert (
        _measured_failure_summary("", ()) == "measured test output could not be parsed"
    )


def test_environment_build_failure_carries_the_root_cause():
    text = (
        "Collecting foo\n  Building wheel for foo\n  fatal error: xmlsec.h: No such file or directory\n"
        "  error: command 'gcc' failed\nERROR: Failed building wheel for foo\n"
        "error: subprocess-exited-with-error\n"
    )
    failure = _classify_environment_build_failure(text)
    assert failure["failure_kind"] == "environment_build_failed"
    assert "xmlsec.h: No such file" in failure["failure_summary"]
