"""Compact review transport preserves the full original evidence contract."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

from programgen.verification.semantics import _expand_review_keys, verify_semantic_review
from test_verification import reviewed_suite


def test_alias_expansion_preserves_invalid_and_duplicate_identifiers():
    raw = {"reviewed_keys": ["r0001", "r0001", "unknown", 42],
           "exclude": [{"key": "r0001", "reason": "duplicate behavior"}],
           "categories": {"parse": {"description": "parsing", "witnesses": ["r0001", "unknown"]}}}
    before = deepcopy(raw)
    result = _expand_review_keys(raw, {"r0001": "api/test_real"})
    assert raw == before
    assert result["reviewed_keys"] == ["api/test_real", "api/test_real", "unknown", 42]
    assert result["exclude"] == [{"key": "api/test_real", "reason": "duplicate behavior"}]
    assert result["categories"]["parse"]["witnesses"] == ["api/test_real", "unknown"]


def test_real_review_flow_keeps_raw_response_and_original_verdict(tmp_path, monkeypatch):
    import programgen.verification.semantics as semantics
    from programgen.config import load_create_config

    review, inventory, validation = reviewed_suite(tmp_path)
    expected = verify_semantic_review(review, inventory, validation)
    def run(self, request):
        if request.metadata["part"].startswith("batch"):
            data = {"records": review["records"]}
        else:
            aliases = json.loads((request.cwd / "review-keys.json").read_text())
            reverse = {value: key for key, value in aliases.items()}
            data = _expand_review_keys(review["cross_suite_review"], reverse)
            assert '"r0001"' in request.prompt
        request.manifest_path.write_text(json.dumps(data))
        request.log_path.write_text("model response retained")
        return SimpleNamespace(success=True, error=None)

    monkeypatch.setattr(semantics.AgentRunner, "run", run)
    config = load_create_config(repo="fixture/repo", config_path=Path(__file__).parents[1] / "configs/reverse.toml")
    result = semantics.review_test_suite(catalog=tmp_path / "tests.json", branches=tmp_path / "branches",
                                         validation=validation, config=config, workspace=tmp_path / "review")
    assert result["cross_suite_review"] == review["cross_suite_review"]
    assert result["effective_lower_bound"] == expected["effective_lower_bound"]
    assert not result["passed"]
    response = next((tmp_path / "review").glob("*/cross-suite-review-attempt-1.json"))
    assert json.loads(response.read_text())["reviewed_keys"][0].startswith("r000")
