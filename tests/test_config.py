from pathlib import Path

import pytest

from programgen.config import load_create_config, load_produce_config, normalize_mode


def test_modes_are_public_names_only() -> None:
    assert normalize_mode("reverse") == "reverse"
    assert normalize_mode("forward") == "forward"
    with pytest.raises(ValueError):
        normalize_mode("unknown")


def test_create_paths_follow_legacy_working_directory_contract(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[create]\nrepo = "/tmp/repo"\noutput = "tasks"\nmode = "forward"\n', encoding="utf-8")
    loaded = load_create_config(config_path=config)
    assert loaded.output == Path("tasks")
    assert loaded.mode == "forward"


def test_produce_requires_candidates(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[produce]\noutput = "tasks"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="candidates"):
        load_produce_config(config)


@pytest.mark.parametrize("text", [
    '[create]\nmin_tests=64\n',
    '[llm]\nenabled=false\n',
    '[tests]\nmin_test=200\n',
    '[env]\ncoverage_mim=0.5\n',
])
def test_configuration_never_silently_drops_quality_settings(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text)
    with pytest.raises(ValueError, match="unsupported configuration"):
        load_create_config(repo="owner/repo", config_path=path)
