import json
import tomllib

from programgen.artifacts.formats import write_harbor_task
from programgen.modes.reverse.behavior_tests import write_smoke_branch
from programgen.verification.artifacts import validate_task
from programgen.models import ObservedCommand, ProjectProfile, ReferenceBuild, RepoRef


def test_public_validator_uses_hidden_oracle_contract(tmp_path, monkeypatch):
    monkeypatch.setenv("PROGRAMGEN_SKIP_TASK_TAGGING", "1")
    gold = tmp_path / "gold"
    gold.write_text("#!/bin/sh\necho ok\n")
    gold.chmod(0o755)
    branches = tmp_path / "branches"
    branches.mkdir()
    catalog = tmp_path / "tests.json"
    write_smoke_branch(branches_dir=branches, tests_json_path=catalog,
                       observations=[ObservedCommand("help", ["--help"], 0, "usage\n", "")],
                       branch_name="cli-help")
    task = tmp_path / "task"
    write_harbor_task(task_dir=task, ref=RepoRef("owner", "repo", "https://github.com/owner/repo.git", None, "a" * 40), profile=ProjectProfile(language="go"), build=ReferenceBuild(gold, "stale", "go build", "repo"), docs=[], branches_dir=branches, tests_json_path=catalog, force=False)
    (task / "task_manifest.json").write_text(json.dumps({"quality": {"recommended_for_training": True}}))
    assert validate_task(task)["passed"]
    (task / "workspace/reference/executable").write_bytes(gold.read_bytes())
    assert not validate_task(task)["passed"]


def test_reverse_instructions_are_shared_and_self_contained(tmp_path, monkeypatch):
    monkeypatch.setenv("PROGRAMGEN_SKIP_TASK_TAGGING", "1")
    gold = tmp_path / "gold"
    gold.write_bytes(b"reference fixture")
    branches = tmp_path / "branches"
    branches.mkdir()
    catalog = tmp_path / "tests.json"
    catalog.write_text(json.dumps({"branches": {}}))
    instructions = []
    projects = [
        ("first-owner", "alpha-cli", "a" * 40, "rust", "cargo", "alpha-command"),
        ("second-owner", "beta-cli", "b" * 40, "go", "go", "beta-command"),
    ]
    for owner, name, commit, language, build_system, binary_name in projects:
        ref = RepoRef(owner, name, f"https://github.com/{owner}/{name}.git", None, commit)
        task = tmp_path / ref.instance_id
        write_harbor_task(
            task_dir=task, ref=ref,
            profile=ProjectProfile(language=language, build_system=build_system),
            build=ReferenceBuild(gold, "stale", "fixture build", binary_name),
            docs=[], branches_dir=branches, tests_json_path=catalog, force=False,
        )
        instruction = (task / "instruction.md").read_text()
        assert instruction == (task / "workspace/start.md").read_text()
        for identity in (owner, name, commit, ref.instance_id, binary_name):
            assert identity not in instruction
        metadata = tomllib.loads((task / "task.toml").read_text())["metadata"]
        assert metadata["repository"] == ref.url
        assert metadata["commit"] == commit
        assert metadata["programgen_instance_id"] == ref.instance_id
        assert metadata["language"] == language
        assert metadata["build_system"] == build_system
        assert metadata["reference_binary_name"] == binary_name
        instructions.append(instruction)

    assert instructions[0] == instructions[1]
    instruction = instructions[0]
    for requirement in (
        "/reference/executable", "/reference/docs/", "/reference/assets/",
        "package registries", "local source caches", "hidden tests",
        "strace", "ltrace", "during both build and execution",
        "Any implementation language", "fresh\n`/workspace`", "bash compile.sh",
        "/workspace/executable", "/logs/artifacts/submission.tar.gz",
    ):
        assert requirement in instruction
    assert "system prompt" not in instruction
    assert "COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT" not in instruction
    assert "call finish" not in instruction
