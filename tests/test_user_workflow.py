"""Public workflow contracts: environment credentials, certification and results."""
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from programgen.cli import main, _check_runtime
from programgen.config import load_produce_config
from programgen.inventory.github import _token
from programgen.pipeline import QualityRejected
from programgen.models import QualityDecision
from programgen.production import produce_tasks


def test_search_reads_standard_environment_token_without_a_file(monkeypatch, tmp_path):
    monkeypatch.setenv("GITHUB_TOKEN", "github-sentinel")
    assert _token(None) == "github-sentinel"
    explicit = tmp_path / "token"
    explicit.write_text("file-sentinel")
    assert _token(explicit) == "file-sentinel"
    with pytest.raises(FileNotFoundError):
        _token(tmp_path / "missing")


def test_create_certifies_by_default(tmp_path, monkeypatch, capsys):
    path = tmp_path / "programgen.toml"
    path.write_text('[create]\nmode="forward"\nrepo="owner/repo"\n')
    calls = []
    monkeypatch.setattr("programgen.cli._check_runtime", lambda config: None)
    def certify(config):
        calls.append(config.repo)
        return {"task_dir": str(tmp_path / "task"), "status": "promoted"}
    monkeypatch.setattr("programgen.production.create_certified_task", certify)
    assert main(["create", "--config", str(path)]) == 0
    assert calls == ["owner/repo"]
    assert json.loads(capsys.readouterr().out)["certified"] is True


def test_failed_certification_is_not_reported_as_success(tmp_path, monkeypatch, capsys):
    path = tmp_path / "programgen.toml"
    path.write_text('[create]\nmode="forward"\nrepo="owner/repo"\n')
    monkeypatch.setattr("programgen.cli._check_runtime", lambda config: None)
    def fail(*args, **kwargs):
        raise ValueError("consumer failed")
    monkeypatch.setattr("programgen.production.create_certified_task", fail)
    assert main(["create", "--config", str(path)]) == 1
    assert not capsys.readouterr().out


def test_preflight_returns_actionable_error(monkeypatch):
    monkeypatch.setattr("programgen.diagnostics.doctor", lambda config: {
        "passed": False, "errors": ["agent-credential"],
        "checks": [{"check": "agent-credential", "diagnostic": "Set ANTHROPIC_API_KEY"}],
    })
    with pytest.raises(RuntimeError, match="Set ANTHROPIC_API_KEY"):
        _check_runtime(None)


def test_normal_rejections_complete_batch_and_keep_promoted_file_clean(tmp_path, monkeypatch, capsys):
    path = tmp_path / "programgen.toml"
    path.write_text('[produce]\ncandidates="candidates.jsonl"\noutput="tasks"\n')
    (tmp_path / "candidates.jsonl").write_text("\n".join(json.dumps(
        {"repo": "owner/" + name, "commit": "a" * 40}) for name in ["good", "rejected"]))
    def candidate(config, row):
        if row["name"] == "rejected":
            raise QualityRejected(QualityDecision("terminal", feedback=("insufficient measured tests",)))
        return {"status": "promoted", "task_dir": "fixture-only"}
    monkeypatch.setattr("programgen.production._produce_one", candidate)
    monkeypatch.setattr("programgen.cli._check_runtime", lambda config: None)
    assert main(["produce", "--config", str(path)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["promoted"] == summary["rejected"] == summary["failed"] == 1
    assert summary["errors"] == 0
    config = load_produce_config(path)
    promoted = [json.loads(line) for line in config.promoted.read_text().splitlines()]
    assert len(promoted) == 1 and promoted[0]["status"] == "promoted"
    failed = json.loads((config.output / "failed.jsonl").read_text())
    assert failed["expected_rejection"] and failed["failure_kind"] == "quality-rejected"
    assert len(config.result_journal.read_text().splitlines()) == 2


def test_unexpected_errors_fail_batch_and_remain_visible(tmp_path, monkeypatch):
    path = tmp_path / "programgen.toml"
    path.write_text('[produce]\ncandidates="candidates.jsonl"\noutput="tasks"\n')
    (tmp_path / "candidates.jsonl").write_text(json.dumps({"repo": "owner/broken", "commit": "a" * 40}))
    def broken(*args):
        raise RuntimeError("unexpected internal exception")
    monkeypatch.setattr("programgen.production._produce_one", broken)
    result = produce_tasks(load_produce_config(path))
    assert result["errors"] == result["failed"] == 1 and result["rejected"] == 0


@pytest.mark.parametrize("kind,exception,expected", [
    ("profile", None, True),
    ("build-contract-unresolved", "RuntimeError", True),
    ("infrastructure", "RuntimeError", False),
    ("repository-network", "RepositoryOperationError", False),
    ("build-failed", "TypeError", False),
])
def test_build_result_preserves_operational_and_programming_failures(kind, exception, expected):
    from programgen.pipeline import BuildabilityRejected
    from programgen.production import _failure_record

    build = SimpleNamespace(reason="retained original reason", mode="reverse", failure_kind=kind,
                            retryable=False, artifacts={"exception_type": exception})
    result = _failure_record(BuildabilityRejected(build))
    assert result["expected_rejection"] is expected
    assert result["failure_kind"] == kind


def test_environment_endpoint_is_bound_but_rotating_key_is_not(tmp_path, monkeypatch):
    from programgen.config import load_create_config
    from programgen.production import _config_fingerprint

    config = load_create_config(repo="owner/repo", config_path=None)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://first.example")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "first-secret")
    first = _config_fingerprint(config)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "rotated-secret")
    assert _config_fingerprint(config) == first
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://second.example")
    assert _config_fingerprint(config) != first
