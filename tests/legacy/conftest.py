"""Run migrated contract tests independently of ambient LLM credentials."""

import pytest




@pytest.fixture(autouse=True)
def offline_environment(monkeypatch):
    for name in (
        "TAGGING_API_BASE_URL", "TAGGING_API_KEY", "TAGGING_MODEL",
        "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
        "LLM_BASE_URL", "LLM_API_KEY", "LITELLM_API_KEY",
        "PROGRAMGEN_LITELLM_API_KEY", "OPENAI_BASE_URL", "OPENAI_API_KEY",
        "OPENAI_MODEL", "FORCE_COLOR", "PY_COLORS", "CLICOLOR_FORCE",
    ):
        monkeypatch.delenv(name, raising=False)
