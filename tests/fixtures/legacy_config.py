"""Explicit old diagnostic settings for the migrated tiny stage fixtures.

These unit fixtures intentionally contain 1--4 tests and mocked agents. Keep
their original settings while testing the new production defaults separately
in test_mode_defaults.py and test_production_policy.py. No production path
imports this helper, and none of the legacy assertions are changed.
"""
from dataclasses import replace
import tomllib

from programgen.config import load_create_config


def load_stage_config(**kwargs):
    config = load_create_config(**kwargs)
    path = kwargs.get("config_path")
    data = tomllib.loads(path.read_text()) if path else {}
    tests = data.get("tests", {})
    return replace(config, publish_rejected=data.get("create", {}).get("publish_rejected", True),
                   env=replace(config.env, build_images=data.get("env", {}).get("build_images", False)), tests=replace(
        config.tests,
        min_tests=kwargs.get("min_tests", tests.get("min_tests")),
        min_agent_tests=tests.get("min_agent_tests"),
        semantic_review=tests.get("semantic_review", False),
        min_coverage_categories=tests.get("min_coverage_categories", 4),
    ))
