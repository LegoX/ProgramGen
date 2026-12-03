from __future__ import annotations

from pathlib import Path

from programgen.agent.direct import read_scope_decision


def _permission(decision: dict) -> str:
    return decision["hookSpecificOutput"]["permissionDecision"]


def test_read_scope_allows_only_configured_source_file(tmp_path: Path) -> None:
    source = tmp_path / "src" / "pkg.py"
    source.parent.mkdir()
    source.write_text("VALUE = 1\n", encoding="utf-8")
    scope = {"cwd": str(tmp_path), "allowed_paths": ["src/pkg.py"]}

    allowed = read_scope_decision(
        {
            "cwd": str(tmp_path),
            "tool_name": "Read",
            "tool_input": {"file_path": "src/pkg.py"},
        },
        scope,
    )
    denied = read_scope_decision(
        {
            "cwd": str(tmp_path),
            "tool_name": "Read",
            "tool_input": {"file_path": "src/other.py"},
        },
        scope,
    )

    assert _permission(allowed) == "allow"
    assert _permission(denied) == "deny"


def test_read_scope_denies_implicit_or_empty_scope_reads(tmp_path: Path) -> None:
    scope = {"cwd": str(tmp_path), "allowed_paths": []}

    missing_path = read_scope_decision(
        {
            "cwd": str(tmp_path),
            "tool_name": "Read",
            "tool_input": {},
        },
        scope,
    )
    unconfigured_path = read_scope_decision(
        {
            "cwd": str(tmp_path),
            "tool_name": "Grep",
            "tool_input": {"path": str(tmp_path)},
        },
        scope,
    )

    assert _permission(missing_path) == "deny"
    assert _permission(unconfigured_path) == "deny"


def test_read_scope_resolves_absolute_grep_path(tmp_path: Path) -> None:
    source = tmp_path / "src" / "pkg.py"
    source.parent.mkdir()
    source.write_text("VALUE = 1\n", encoding="utf-8")
    scope = {"cwd": str(tmp_path), "allowed_paths": ["src/pkg.py"]}

    decision = read_scope_decision(
        {
            "cwd": str(tmp_path),
            "tool_name": "Grep",
            "tool_input": {"path": str(source)},
        },
        scope,
    )

    assert _permission(decision) == "allow"
