"""Reproduce read-loop exhaustion, malformed submissions and stale review reuse."""
from dataclasses import replace
import copy
import json
import os

import pytest

from programgen.agent.completion import current_delivery, delivery_contract
from programgen.agent.direct import run_direct_session
from programgen.execution.state import StageState
from programgen.models import AgentConfig, CapabilityDoc, ComponentProfile, CreateConfig
from programgen.modes.forward import document_review


def text(value):
    return {"content": [{"type": "text", "text": value}], "stop_reason": "end_turn"}


def tool(name, payload):
    return {"content": [{"type": "tool_use", "id": "call", "name": name, "input": payload}],
            "stop_reason": "tool_use"}


def config(turns=20):
    return AgentConfig(model="test-model", api_base_url="https://example.test", max_turns=turns,
                       timeout_seconds=5400, tools=("Read",))


def test_nl_read_loop_reserves_delivery_and_corrects_schema_in_same_conversation(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_text("def f():\n    return 1\n")
    requests = []

    def post(url, headers, payload, timeout):
        requests.append(copy.deepcopy(payload))
        if len(requests) <= 18:
            return tool("Read", {"file_path": "source.py"})
        assert payload["tool_choice"] == {"type": "none"}
        if len(requests) == 19:
            return text('{"issues": [], "sufficient": false}')
        assert "No usable complete JSON" in json.dumps(payload["messages"])
        return text('{"issues": ["Document the state transition"], "sufficient": false}')

    monkeypatch.setattr("programgen.agent.direct._post_messages", post)
    result = document_review._run_json_agent_session(
        config=config(), state=StageState(tmp_path / "state"), repo_path=tmp_path,
        prompt="Review and return JSON.", log_name="critic.jsonl", role="critic",
        extract=document_review._extract_critic_json,
        validate=lambda value: document_review._critic_from_manifest(value) is not None,
    )
    assert len(requests) == 20
    assert result["sufficient"] is False
    assert result["issues"][0]["message"] == "Document the state transition"
    assert not list((tmp_path / "state/logs").glob("*_retry*.jsonl"))
    assert current_delivery() is None


def test_invalid_tools_never_execute_and_recovery_keeps_original_deadline(tmp_path, monkeypatch):
    requests = []
    clock = [0.0]
    monkeypatch.setattr("programgen.agent.direct.time.monotonic", lambda: clock[0])

    def post(url, headers, payload, timeout):
        requests.append((copy.deepcopy(payload), timeout))
        clock[0] += 10
        if len(requests) == 1:
            return tool("Write", '{"path": "bad", "content":')
        return text('{"ok": true}')

    monkeypatch.setattr("programgen.agent.direct._post_messages", post)
    with delivery_contract(lambda output: None if '"ok": true' in output else "Missing JSON",
                           instruction="Return complete JSON.", response_only=True):
        result = run_direct_session(prompt="check", cwd=tmp_path, log_path=tmp_path / "run.jsonl", config=config(4))
    assert result["success"] and result["turns_completed"] == 2
    assert [timeout for _, timeout in requests] == [5400, 5390]
    assert not (tmp_path / "bad").exists()
    rejected = result["records"][0]
    assert rejected["failure_kind"] == "protocol-invalid" and rejected["response"]["content"][0]["input"].endswith(":")
    assert all(message["role"] != "assistant" for message in requests[1][0]["messages"])


def test_manifest_schema_feedback_can_finish_on_final_write_without_extra_turn(tmp_path, monkeypatch):
    output = tmp_path / "result.json"
    responses = iter([tool("Write", {"path": "result.json", "content": '{}'}), text("done"),
                      tool("Write", {"path": "result.json", "content": '{"all_ids": [1, 2]}'} )])
    requests = []

    def post(url, headers, payload, timeout):
        requests.append(copy.deepcopy(payload))
        return next(responses)

    def validate(_):
        data = json.loads(output.read_text()) if output.exists() else {}
        return None if data.get("all_ids") == [1, 2] else "Missing original IDs; preserve the denominator."

    monkeypatch.setattr("programgen.agent.direct._post_messages", post)
    with delivery_contract(validate, instruction="Write complete result.json."):
        result = run_direct_session(prompt="review", cwd=tmp_path, manifest_path=output,
                                    log_path=tmp_path / "run.jsonl", config=replace(config(3), tools=("Write",)), tools=("Write",))
    assert result["success"] and len(requests) == 3
    assert "Missing original IDs" in json.dumps(requests[2])


def test_failed_delivery_cannot_reset_turn_limit_and_logs_survive_resume(tmp_path, monkeypatch):
    monkeypatch.setattr("programgen.agent.direct._post_messages", lambda *args: text("still prose"))
    log = tmp_path / "run.jsonl"
    log.write_text("original interrupted transcript")
    with delivery_contract(lambda output: "Missing JSON", instruction="Return JSON.", response_only=True):
        result = run_direct_session(prompt="review", cwd=tmp_path, log_path=log, config=config(3))
    assert not result["success"] and result["turns_completed"] == 3
    assert "max_turns=3" in result["error"]
    assert [path.read_text() for path in tmp_path.glob("*.previous-*")] == ["original interrupted transcript"]


@pytest.mark.parametrize("change", ["draft", "source", "model", "evidence", "response"])
def test_critic_cache_binds_bytes_even_when_mtimes_are_unchanged(tmp_path, monkeypatch, change):
    source = tmp_path / "api.py"
    source.write_text("def api():\n    return 1\n")
    cap = CapabilityDoc(capability="core", components=["api.api"])
    cap._components = [ComponentProfile(name="api", import_path="api.api", classification="direct",
                                        metadata={"source_file": "api.py"})]
    state = StageState(tmp_path / "state")
    cfg = CreateConfig(repo="owner/repo", resume=True)
    cfg = replace(cfg, env=replace(cfg.env, build_images=True))
    calls = []

    def session(**kwargs):
        calls.append(kwargs)
        from programgen.agent.client import AgentRunResult
        return AgentRunResult(success=True, output='{"issues": [], "sufficient": true}')

    monkeypatch.setattr("programgen.agent.run_agent_session", session)
    args = dict(config=cfg, state=state, repo_path=tmp_path, cap=cap, prose="guide", impl="nodes", evidence="facts")
    document_review._critic_agent(**args)
    document_review._critic_agent(**args)
    assert len(calls) == 1
    if change == "draft":
        args["prose"] = "different semantics"
    elif change == "source":
        before = source.stat()
        source.write_text("def api():\n    return 2\n")
        os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
    elif change == "model":
        args["config"] = replace(cfg, agent=replace(cfg.agent, model="different-model"))
    elif change == "evidence":
        args["evidence"] = "different API facts"
    else:
        target = state.root / "forward/critic_core.json"
        before = target.stat()
        target.write_text('{"issues": ["tampered judgment"], "sufficient": false}')
        os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
    result = document_review._critic_agent(**args)
    assert len(calls) == 2 and result["sufficient"] is True


def test_citation_ranges_copy_exact_original_bytes_without_mutating_reviewer_output(tmp_path):
    from programgen.verification.semantics import _resolve_citation_ranges
    original = 'x = "\u4f8b\\n"\r\nassert run(x) == "\u4f8b\\n"\r\n'
    data = {"records": {"case": {"input_evidence": [{"path": "main/test.py", "start": 1, "end": 2}]}}}
    before = copy.deepcopy(data)
    resolved = _resolve_citation_ranges(data, {"files": {"main/test.py": original}})
    assert data == before
    assert resolved["records"]["case"]["input_evidence"][0]["quote"] == original.rstrip("\r\n")
    data["records"]["case"]["input_evidence"][0]["end"] = 3
    with pytest.raises(ValueError, match="in-bounds"):
        _resolve_citation_ranges(data, {"files": {"main/test.py": original}})


def test_truncated_response_is_retained_without_executing_partial_tools(tmp_path, monkeypatch):
    partial = {"content": [{"type": "tool_use", "id": "partial", "name": "Write",
                            "input": '{"path":"must-not-exist","content":"incomplete'}],
               "stop_reason": "max_tokens", "usage": {"output_tokens": 8192}}
    requests = []

    def post(url, headers, payload, timeout):
        requests.append(copy.deepcopy(payload))
        return copy.deepcopy(partial) if len(requests) == 1 else text('{"ok": true}')

    monkeypatch.setattr("programgen.agent.direct._post_messages", post)
    log = tmp_path / "run.jsonl"
    result = run_direct_session(prompt="review", cwd=tmp_path, log_path=log, config=config(2))
    assert result["success"] and result["turns_completed"] == 2
    assert requests[0]["messages"] == requests[1]["messages"]
    assert not (tmp_path / "must-not-exist").exists()
    recorded = [json.loads(line) for line in log.read_text().splitlines()]
    assert recorded[0]["type"] == "direct_truncated"
    assert recorded[0]["response"] == partial == result["records"][0]["response"]
    assert result["usage"]["output_tokens"] == 8192


def test_pb_readonly_response_materializes_manifest_and_preserves_all_gates(tmp_path, monkeypatch):
    from pathlib import Path
    from test_verification import reviewed_suite
    from programgen.config import load_create_config
    from programgen.verification.semantics import review_test_suite

    review, inventory, validation = reviewed_suite(tmp_path)
    records = copy.deepcopy(review["records"])
    for key, row in records.items():
        source = inventory["records"][key]["sources"][0]
        for field in ("input_evidence", "assertion_evidence"):
            row[field] = [dict(source)]
    responses = iter([text('{"records": {}}'), text(json.dumps({"records": records})),
                      text(json.dumps(review["cross_suite_review"]))])
    requests = []

    def post(url, headers, payload, timeout):
        requests.append(copy.deepcopy(payload))
        assert [tool["name"] for tool in payload["tools"]] == ["Read"]
        assert "Required artifact target:" not in payload["messages"][0]["content"]
        return next(responses)

    monkeypatch.setattr("programgen.agent.direct._post_messages", post)
    cfg = load_create_config(repo="owner/repo", config_path=Path(__file__).parents[1] / "configs/reverse.toml")
    cfg = replace(cfg, agent=replace(cfg.agent, api_base_url="https://example.test", api_key="test"))
    args = dict(catalog=tmp_path / "tests.json", branches=tmp_path / "branches", validation=validation,
                config=cfg, workspace=tmp_path / "review")
    result = review_test_suite(**args)
    assert len(requests) == 3
    assert "records must cover exactly the requested IDs" in json.dumps(requests[1])
    assert "numbered_source" in requests[0]["messages"][0]["content"]
    assert "1: def test_real():" in requests[0]["messages"][0]["content"]
    assert set(result["records"]) == set(inventory["records"])
    assert result["effective_lower_bound"] == 2 and not result["passed"]
    assert result["verified_coverage_category_count"] == 1
    assert len(result["reviewer_runs"]) == 2
    assert list((tmp_path / "review").glob("logs/*/*.rejected-*.json"))
    review_test_suite(**args)
    assert len(requests) == 3


def test_numbered_review_navigation_keeps_original_line_positions():
    from programgen.verification.semantics import _numbered_source

    assert _numbered_source('x = "\u4f8b"\r\n\r\nassert x', 7) == '7: x = "\u4f8b"\r\n8: \r\n9: assert x\n'


def test_review_response_window_is_carried_without_changing_session_ceiling(tmp_path, monkeypatch):
    from programgen.agent.completion import ResponseBudget

    monkeypatch.setenv("PROGRAMGEN_DIRECT_MAX_TOKENS", "8192")
    monkeypatch.setenv("PROGRAMGEN_DIRECT_MAX_TOKENS_CEILING", "32768")
    requests = []
    responses = iter([{"content": [], "stop_reason": "max_tokens"}, text('{"ok":true}'),
                      text('{"ok":true}'), text('{"ok":true}')])
    def post(url, headers, payload, timeout):
        requests.append(copy.deepcopy(payload))
        return next(responses)
    monkeypatch.setattr("programgen.agent.direct._post_messages", post)
    budget = ResponseBudget()
    for index in range(3):
        if index == 2:
            monkeypatch.setenv("PROGRAMGEN_DIRECT_MAX_TOKENS_CEILING", "8192")
        with delivery_contract(lambda text: None if '"ok":true' in text else 'missing',
                               instruction="Return JSON", response_only=True, response_budget=budget):
            result = run_direct_session(prompt="review", cwd=tmp_path, log_path=tmp_path / f"part-{index}.jsonl", config=config(4))
        assert result["success"] and result["turns_completed"] == (2 if index == 0 else 1)
    assert [row["max_tokens"] for row in requests] == [8192, 16384, 16384, 8192]
    assert budget.max_tokens == 16384 and ResponseBudget().max_tokens == 0


def test_dependency_excerpts_copy_literal_fixtures_and_mark_omissions():
    from programgen.verification.semantics import _dependency_excerpts

    body = 'def test_one():\n    assert run_case("case-one") == "expected"\n'
    helper = 'def run_case(name):\n    return read_fixture(name)\n'
    fixture = 'package main\r\n// \u4f8b\r\n'
    inventory = {"files": {"api/eval/test.py": helper + body,
                           "api/eval/fixtures/case-one/main.go": fixture,
                           "api/eval/fixtures/case-two/main.go": "unrelated",
                           "other/eval/fixtures/case-one/main.go": "different branch"}}
    context = {"records": {"one": {"branch": "api", "source_excerpts": [{"text": body}]}},
               "dependency_navigation": [{"path": "api/eval/test.py", "start": 1, "end": 2}]}
    result = _dependency_excerpts(context, inventory)
    assert {row["path"] for row in result["excerpts"]} == {"api/eval/test.py", "api/eval/fixtures/case-one/main.go"}
    selected = next(row for row in result["excerpts"] if row["path"].endswith("main.go"))
    assert selected["numbered_source"] == '1: package main\r\n2: // \u4f8b\r\n'
    limited = _dependency_excerpts(context, inventory, byte_limit=0)
    assert not limited["excerpts"] and len(limited["omitted"]) == 2
    assert all(set(row) == {"path", "start", "end"} for row in limited["omitted"])
