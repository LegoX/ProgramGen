"""Minimal user files retain the certified production contracts."""
import json
from pathlib import Path

import pytest

from programgen.config import load_create_config, load_produce_config
from programgen.production import produce_tasks
from programgen.verification.policy import production_policy


@pytest.mark.parametrize("mode", ["reverse", "forward"])
def test_minimal_mode_has_complete_production_defaults(tmp_path, mode):
    path = tmp_path / "programgen.toml"
    path.write_text(f'[create]\nmode="{mode}"\n[agent]\nmodel="custom-model"\n')
    config = load_create_config(repo="owner/repo", config_path=path)
    assert production_policy(config)["passed"]
    assert config.output_format == "harbor"
    assert config.agent.model == "custom-model"
    assert config.agent.timeout_seconds == 5400
    assert config.tests.test_timeout_seconds == (5400 if mode == "reverse" else None)
    assert config.tests.semantic_review is False
    assert config.runtime.toolchain_root == Path(".programgen/toolchains")


def test_one_shared_file_routes_mixed_candidates_to_independent_defaults(tmp_path):
    path = tmp_path / "programgen.toml"
    path.write_text('[agent]\nmodel="custom-model"\n[produce]\ncandidates="candidates.jsonl"\n')
    (tmp_path / "candidates.jsonl").write_text("\n".join(
        json.dumps({"repo": "owner/" + mode, "commit": "a" * 40, "mode": mode})
        for mode in ("reverse", "forward")))
    config = load_produce_config(path)
    result = produce_tasks(config, check=True)
    assert result["passed"] and result["candidates"] == 2
    rows = {row["mode"]: row for row in result["records"]}
    assert rows["reverse"]["effective"]["source"] == "agent"
    assert rows["forward"]["effective"]["build_images"] is True
    assert not config.output.exists()
    assert not config.work_dir.exists()


def test_explicit_unsafe_override_is_rejected_not_silently_repaired(tmp_path):
    path = tmp_path / "programgen.toml"
    path.write_text('[create]\nmode="reverse"\n[tests]\nmin_tests=199\n')
    config = load_create_config(repo="owner/repo", config_path=path)
    assert config.tests.min_tests == 199
    assert not production_policy(config)["passed"]


def test_explicit_session_budget_keeps_legacy_test_inheritance(tmp_path):
    path = tmp_path / 'programgen.toml'
    path.write_text('[create]\nmode="reverse"\n[agent]\ntimeout_seconds=123\n')
    config = load_create_config(repo='owner/repo', config_path=path)
    assert config.agent.timeout_seconds == 123
    assert config.tests.test_timeout_seconds is None
    path.write_text(path.read_text()+'[tests]\ntest_timeout_seconds=45\n')
    config = load_create_config(repo='owner/repo', config_path=path)
    assert config.agent.timeout_seconds == 123
    assert config.tests.test_timeout_seconds == 45
