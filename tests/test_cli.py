from pathlib import Path

from programgen.cli import main


def test_cli_help_exposes_only_pipeline_commands(capsys) -> None:
    try:
        main(["--help"])
    except SystemExit as exc:
        assert exc.code == 0
    output = capsys.readouterr().out
    assert "search" in output
    assert "create" in output
    assert "produce" in output
    assert "recover" not in output


def test_search_plan_does_not_call_network(tmp_path: Path, capsys) -> None:
    config = tmp_path / "search.toml"
    config.write_text('[search]\nquery = "test"\noutput = "candidates.jsonl"\n', encoding="utf-8")
    assert main(["search", "--config", str(config), "--plan"]) == 0
    assert '"query": "test"' in capsys.readouterr().out
