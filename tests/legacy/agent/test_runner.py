from __future__ import annotations

from pathlib import Path

import pytest

from programgen.agent import (
    AgentRequest,
    AgentResponse,
    AgentRunner,
    RetryableAgentInterruption,
    raise_for_retryable_agent_response,
)
from programgen.agent.client import AgentRunResult
from programgen.models import AgentConfig


def test_agent_runner_maps_complete_request_to_response_without_hidden_state() -> None:
    calls = []

    def executor(**kwargs):
        calls.append(kwargs)
        return AgentRunResult(
            success=True,
            output=f"response-{len(calls)}",
            manifest_path=kwargs["manifest_path"],
        )

    runner = AgentRunner(executor)
    first = AgentRequest(
        prompt="first",
        cwd=Path("/workspace/first"),
        log_path=Path("/workspace/first.jsonl"),
        config=AgentConfig(run_agent=True),
        manifest_path=Path("/workspace/first.json"),
        metadata={"attempt": 1},
    )
    second = AgentRequest(
        prompt="second",
        cwd=Path("/workspace/second"),
        log_path=Path("/workspace/second.jsonl"),
        config=AgentConfig(run_agent=True),
        metadata={"attempt": 2},
    )

    first_response = runner.run(first)
    second_response = runner.run(second)

    assert first_response.output == "response-1"
    assert first_response.metadata == {"attempt": 1}
    assert second_response.output == "response-2"
    assert second_response.metadata == {"attempt": 2}
    assert calls[0]["prompt"] == "first"
    assert calls[1]["prompt"] == "second"
    assert calls[1]["manifest_path"] is None


def test_retryable_agent_response_interrupts_api_and_runner_failures() -> None:
    retryable = AgentResponse(
        success=False,
        output="",
        error="HTTP 429: rate limit from LiteLLM upstream",
    )
    with pytest.raises(RetryableAgentInterruption, match="HTTP 429"):
        raise_for_retryable_agent_response(retryable)

    incompatible_runner = AgentResponse(
        success=False,
        output="",
        error="path-scoped agent tools require the sdk runner",
    )
    with pytest.raises(RetryableAgentInterruption, match="path-scoped"):
        raise_for_retryable_agent_response(incompatible_runner)

    raise_for_retryable_agent_response(
        AgentResponse(success=False, output="", error="missing manifest")
    )
