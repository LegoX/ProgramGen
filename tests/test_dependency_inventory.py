"""Native task verification must not depend on pip being installed."""
from pathlib import Path
import json
import os
import subprocess
import sys

from programgen.verification.consumer import dependency_inventory_command, source_isolation_command


def test_python_inventory_retains_the_original_command():
    assert dependency_inventory_command("Python") == ["python3", "-m", "pip", "freeze"]


def test_node_inventory_runs_without_python_packaging(tmp_path):
    for name, version in [("node", "v20.0.0"), ("npm", "10.0.0")]:
        path = tmp_path / name
        path.write_text('#!/bin/sh\nprintf "%s\\n" "' + version + '"\n')
        path.chmod(0o755)
    command = dependency_inventory_command("javascript")
    # The task already requires Python for its grader, but no pip/module imports.
    result = subprocess.run([sys.executable, *command[1:]], env={**os.environ, "PATH": str(tmp_path)},
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    record = json.loads(result.stdout)
    assert record["language"] == "javascript"
    assert [r["stdout"].strip() for r in record["versions"]] == ["v20.0.0", "10.0.0"]


def test_missing_node_is_reported_as_a_runtime_failure(tmp_path):
    command = dependency_inventory_command("javascript")
    result = subprocess.run([sys.executable, *command[1:]], env={**os.environ, "PATH": str(tmp_path)},
                            capture_output=True, text=True, timeout=10)
    assert result.returncode != 0


def test_installed_original_package_copy_fails_closed_book_isolation(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    dependency = tmp_path / "node_modules/original"
    dependency.mkdir(parents=True)
    (dependency / "package.json").write_text('{"name":"original","version":"1.2.8"}')
    (dependency / "index.js").write_text("module.exports = function originalImplementation() { return 42; };\n")
    command = source_isolation_command({"index.js"}, "original", repo=tmp_path)
    result = subprocess.run([sys.executable, *command[1:]], capture_output=True, text=True, timeout=10)
    report = json.loads(result.stdout)
    assert result.returncode == 1 and not report["passed"]
    assert not report["present"] and not report["history_leaks"]
    assert report["target_dependency_copies"][0]["path"] == "node_modules/original"


def test_unrelated_dependency_remains_available(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    dependency = tmp_path / "node_modules/helper"
    dependency.mkdir(parents=True)
    (dependency / "package.json").write_text('{"name":"helper","version":"1.0.0"}')
    (dependency / "index.js").write_text("module.exports = {};\n")
    fixture = dependency / "test/fixtures/sample"
    fixture.mkdir(parents=True)
    (fixture / "package.json").write_text('{"name":"original","version":"0.0.0"}')
    (fixture / "index.js").write_text("module.exports = 'fake fixture';\n")
    command = source_isolation_command({"index.js", "TARGET_PACKAGE.js"}, "original", repo=tmp_path)
    result = subprocess.run([sys.executable, *command[1:]], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["passed"]
