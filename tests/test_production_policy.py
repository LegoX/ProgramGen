"""Production preflight must enforce the actual candidate's mode and policy."""
from dataclasses import replace
import json
from pathlib import Path

import pytest

from programgen.cli import main
from programgen.config import load_create_config, load_produce_config, load_search_config
from programgen.production import produce_tasks
from programgen.verification.policy import production_policy


ROOT = Path(__file__).parents[1]


def preset(mode):
    return load_create_config(repo="owner/fixture", config_path=ROOT / "configs" / ({"reverse": "reverse", "forward": "forward"}.get(mode, mode) + ".toml"))


def inputs(tmp_path, mapping):
    candidate = tmp_path / "candidates.jsonl"
    candidate.write_text("\n".join(json.dumps({"repo": "owner/" + mode, "commit": "a" * 40, "mode": mode})
                                   for mode in ("reverse", "forward")))
    path = tmp_path / "produce.toml"
    path.write_text('[produce]\ncandidates="candidates.jsonl"\noutput="output"\nwork_dir="work"\n' + mapping)
    return path


@pytest.mark.parametrize("mode", ["reverse", "forward"])
def test_production_presets_and_stronger_settings(mode):
    config = preset(mode)
    assert production_policy(config)["passed"]
    if mode == "reverse":
        config = replace(config, tests=replace(config.tests, min_tests=300, min_agent_tests=300, min_coverage_categories=12))
    else:
        config = replace(config, env=replace(config.env, min_measured_tests=30, coverage_min=.75, unit_test_pass_rate_min=.95,
                                            final_image_golden_pass_rate_min=.95, max_measured_tests=0),
                         forward_docs=replace(config.forward_docs, min_document_words=900, max_document_words=0))
    assert production_policy(config)["passed"]


@pytest.mark.parametrize("field,value", [
    ("min_tests", 199), ("min_agent_tests", 199), ("min_coverage_categories", 7),
    ("validate_dummy", False), ("strict_assertions", False), ("sdk_health_check", False),
    ("require_agent_tests", False), ("source", "repo"), ("max_tests", 100),
])
def test_pb_preflight_rejects_weakened_effective_settings(field, value):
    config = preset("reverse")
    report = production_policy(replace(config, tests=replace(config.tests, **{field: value})))
    assert not report["passed"] and any(field in error for error in report["errors"])
    assert report["task_quality"] == "unverified"


@pytest.mark.parametrize("field,value", [
    ("min_measured_tests", 19), ("unit_test_pass_rate_min", .89), ("coverage_min", .49),
    ("final_image_golden_pass_rate_min", .89), ("build_images", False), ("block_network", False),
    ("coverage_min", float("nan")), ("unit_test_pass_rate_min", 1.1),
])
def test_nl_preflight_rejects_missing_or_weakened_execution(field, value):
    config = preset("forward")
    report = production_policy(replace(config, env=replace(config.env, **{field: value})))
    assert not report["passed"] and any(field in error for error in report["errors"])


def test_nl_preflight_preserves_document_floor():
    config = preset("forward")
    for field, value in [("min_document_words", 599), ("require_core_indirect_coverage", False)]:
        assert not production_policy(replace(config, forward_docs=replace(config.forward_docs, **{field: value})))["passed"]


def test_mixed_preflight_uses_mode_specific_settings_without_side_effects(tmp_path):
    text = 'create_configs = {reverse = ' + json.dumps(str(ROOT / 'configs/reverse.toml'))
    text += ', forward = ' + json.dumps(str(ROOT / 'configs/forward.toml')) + '}\n'
    config = load_produce_config(inputs(tmp_path, text))
    config = replace(config, create_configs={key: replace(value, agent=replace(value.agent, api_key="private-key-sentinel"))
                                            for key, value in config.create_configs.items()})
    report = produce_tasks(config, check=True)
    assert report["passed"] and report["failed"] == 0 and report["promoted"] == 0
    records = {row["mode"]: row for row in report["records"]}
    assert records["reverse"]["effective"]["min_tests"] == 200
    assert records["reverse"]["effective"]["min_coverage_categories"] == 8
    assert records["forward"]["effective"]["build_images"] is True
    assert records["forward"]["effective"]["coverage_min"] == .5
    assert "private-key-sentinel" not in json.dumps(report)
    assert not config.output.exists() and not config.work_dir.exists()


@pytest.mark.parametrize("mode", ["reverse", "forward"])
def test_single_preset_cannot_silently_cross_modes(tmp_path, capsys, mode):
    config_path = inputs(tmp_path, f'mode={json.dumps(mode)}\ncreate_config={json.dumps(str(ROOT / "configs" / ({"reverse": "reverse", "forward": "forward"}.get(mode, mode) + ".toml")))}\n')
    assert main(["produce", "--config", str(config_path), "--check", "--detailed"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["failed"] == 1 and not report["passed"]
    failed = next(row for row in report["records"] if not row["passed"])
    assert failed["mode"] != mode and "requires its own" in failed["errors"][0]
    assert not (tmp_path / "output").exists()


def test_mapping_must_agree_with_preset_and_reject_alias_duplicates(tmp_path):
    for mapping, message in [
        ('create_configs={reverse=' + json.dumps(str(ROOT / 'configs/forward.toml')) + '}\n', 'declares mode'),
        ('create_configs={reverse=' + json.dumps(str(ROOT / 'configs/reverse.toml')) + ',REVERSE=' + json.dumps(str(ROOT / 'configs/reverse.toml')) + '}\n', 'duplicate'),
    ]:
        with pytest.raises(ValueError, match=message):
            load_produce_config(inputs(tmp_path, mapping))


def test_default_search_feeds_default_produce():
    search = load_search_config(ROOT / "configs/forward.toml")
    produce = load_produce_config(ROOT / "configs/forward.toml")
    assert search.output.resolve() == produce.candidates.resolve()


@pytest.mark.parametrize("enabled", [False, True])
def test_semantic_review_is_optional_additional_evidence(enabled):
    config = preset("reverse")
    report = production_policy(replace(config, tests=replace(config.tests, semantic_review=enabled)))
    assert report["passed"]
    assert report["effective"]["semantic_review"] is enabled
