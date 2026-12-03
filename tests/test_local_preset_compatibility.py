"""Retained local preset fields must preserve execution limits and explicit budgets."""
from pathlib import Path

import pytest

from programgen.config import load_create_config, load_produce_config
from programgen.execution.runtime import docker_build_options


def test_frozen_local_runtime_fields_keep_docker_limits(tmp_path):
    path = tmp_path / "old.toml"
    path.write_text('''[agent_backend]
mode = "local"
api_profile = "anthropic-messages"
[runtime]
backend = "docker"
push_image = false
cpu_request = "2"
memory_request = "4Gi"
cpu_limit = "4"
memory_limit = "8Gi"
''')
    with pytest.warns(UserWarning, match="ignored legacy scheduler requests"):
        loaded = load_create_config(repo="owner/repo", config_path=path)
    options = docker_build_options(docker_name="fixture", runtime=loaded.runtime)
    assert options[options.index("--memory") + 1] == "8g"
    assert options[options.index("--memory-swap") + 1] == "8g"
    assert options[options.index("--cpu-quota") + 1] == "400000"


@pytest.mark.parametrize("text, message", [
    ('[agent_backend]\napi_profile="openai-chat"', "api_profile"),
    ('[runtime]\npush_image=true', "push_image"),
])
def test_retired_execution_settings_are_not_silently_accepted(tmp_path, text, message):
    path = tmp_path / "config.toml"
    path.write_text(text)
    with pytest.raises(ValueError, match=message):
        load_create_config(repo="owner/repo", config_path=path)


@pytest.mark.parametrize("name", ["reverse", "forward"])
def test_preset_defaults_and_explicit_budget_overrides(tmp_path, name):
    preset = Path(__file__).resolve().parents[1] / "configs" / ({"reverse": "reverse", "forward": "forward"}.get(name, name) + ".toml")
    loaded = load_create_config(repo="owner/repo", config_path=preset)
    assert (loaded.agent.timeout_seconds, loaded.agent.max_turns, loaded.tests.max_iters,
            loaded.max_repair_attempts) == (5400, 80, 4, 1)
    assert loaded.tests.test_timeout_seconds is None
    assert (loaded.tests.test_timeout_seconds or loaded.agent.timeout_seconds) == 5400
    path = tmp_path / "override.toml"
    path.write_text(f'[create]\nmode="{loaded.mode}"\nmax_repair_attempts=3\n'
                    '[agent]\ntimeout_seconds=42\nmax_turns=7\n'
                    '[tests]\nmax_iters=2\n[env]\nmax_measured_tests=0\n'
                    '[docs]\nmax_document_words=0\n')
    explicit = load_create_config(repo="owner/repo", config_path=path)
    assert (explicit.agent.timeout_seconds, explicit.agent.max_turns, explicit.tests.max_iters,
            explicit.max_repair_attempts) == (42, 7, 2, 3)
    assert explicit.tests.test_timeout_seconds is None
    if name == "forward":
        assert loaded.forward_docs.max_capabilities == 12
        assert loaded.env.max_measured_tests == 500
        assert explicit.env.max_measured_tests == explicit.forward_docs.max_document_words == 0


def test_shared_docs_table_preserves_reverse_and_forward_options(tmp_path):
    path = tmp_path / "programgen.toml"
    path.write_text(
        '[create]\nmode = "forward"\n'
        '[produce]\ncandidates = "candidates.jsonl"\n'
        '[docs]\nclean_docs = false\nasset_policy = "copy"\nmax_capabilities = 3\n'
        '[env]\nmax_measured_tests = 27\n'
    )
    loaded = load_produce_config(path)
    forward = loaded.create_configs["forward"]
    reverse = loaded.create_configs["reverse"]
    assert forward.forward_docs.max_capabilities == 3
    assert forward.env.max_measured_tests == 27
    assert reverse.docs.clean_docs is False
    assert reverse.docs.asset_policy == "copy"


def test_docs_table_checks_document_budget_bounds(tmp_path):
    path = tmp_path / "programgen.toml"
    path.write_text("[docs]\nmin_document_words = 700\nmax_document_words = 600\n")
    with pytest.raises(ValueError, match=r"docs\.max_document_words must be >= docs\.min_document_words"):
        load_create_config(repo="owner/repo", config_path=path, mode="forward")
