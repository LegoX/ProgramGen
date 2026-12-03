from programgen.modes.forward.env import (
    MAX_ENVIRONMENT_REPAIR_PREREQUISITES,
    MAX_ENVIRONMENT_REPAIR_ROUNDS,
    plan_environment_repair,
)


def test_linker_prerequisites_can_progress_beyond_two_rounds_without_repeating(
    tmp_path,
):
    applied = set()
    libraries = ["libglib-2.0.so.0", "libGL.so.1", "libxkbcommon.so.0", "libEGL.so.1"]
    assert len(libraries) <= MAX_ENVIRONMENT_REPAIR_ROUNDS
    for library in libraries:
        selection = dict(
            passed=False,
            failure_kind="test_collection_failed",
            raw_output=f"ImportError: {library}: cannot open shared object file: No such file or directory",
        )
        repair = plan_environment_repair(tmp_path, selection, applied)
        assert repair["system"] and not set(repair["system"]) & applied
        applied.update(repair["system"])
        assert not plan_environment_repair(tmp_path, selection, applied)


def test_finite_prerequisite_budget_stops_further_installs(tmp_path):
    applied = {
        f"previous-dependency-{index}"
        for index in range(MAX_ENVIRONMENT_REPAIR_PREREQUISITES)
    }
    assert not plan_environment_repair(
        tmp_path,
        dict(
            passed=False,
            failure_kind="test_collection_failed",
            raw_output="ImportError: libGL.so.1: cannot open shared object file: No such file or directory",
        ),
        applied,
    )


def test_lxml_tool_and_header_errors_request_both_build_prerequisites(tmp_path):
    selection = dict(
        passed=False,
        failure_kind="environment_build_failed",
        raw_output="ERROR: b'/bin/sh: 1: xslt-config: not found\\n'\n"
        "fatal error: libxml/xmlversion.h: No such file or directory",
    )
    repair = plan_environment_repair(tmp_path, selection)
    assert repair["system"] == ["libxml2-dev", "libxslt1-dev"]
    assert "xslt-config" in repair["evidence"]


def test_quality_failure_still_cannot_trigger_additional_rounds(tmp_path):
    assert not plan_environment_repair(
        tmp_path,
        dict(
            passed=False,
            failure_kind="selection-gate-failed",
            raw_output="No module named 'numpy'",
        ),
    )
