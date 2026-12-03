from __future__ import annotations

import hashlib
import json
from pathlib import Path

import programgen.artifacts.reference_oracle as exporter


def test_inspection_normalizes_stale_hash_without_mutating_source(
    tmp_path: Path,
) -> None:
    instance_id = "owner__repo.1234567"
    task_dir = tmp_path / instance_id
    reference = task_dir / "environment" / "reference"
    workspace_reference = task_dir / "workspace" / "reference"
    tests = task_dir / "tests"
    for path in (
        reference / "runtime",
        task_dir / "environment" / "docs",
        task_dir / "environment" / "assets",
        workspace_reference,
        tests / "branches",
    ):
        path.mkdir(parents=True, exist_ok=True)

    executable = b"#!/bin/sh\necho ok\n"
    actual_hash = hashlib.sha256(executable).hexdigest()
    declared_hash = hashlib.sha256(b"old executable").hexdigest()
    (reference / "executable").write_bytes(executable)
    (workspace_reference / "executable").write_bytes(executable)
    (reference / "hashes.txt").write_text(declared_hash + "\n", encoding="utf-8")
    (reference / "runtime" / "python").write_text("runtime\n", encoding="utf-8")
    (task_dir / "environment" / "docs" / "README.md").write_text("docs\n")
    (task_dir / "environment" / "Dockerfile").write_text("FROM example\n")
    (task_dir / "instruction.md").write_text("instruction\n")
    (tests / "tests.json").write_text(
        json.dumps({"branches": {"behavior": {"ignored": False, "tests": ["test_ok"]}}})
    )
    (tests / "branches" / "behavior.tar.gz").write_bytes(b"archive")
    (tests / "Dockerfile").write_text("FROM example\n")
    (tests / "test.sh").write_text("#!/bin/sh\n")
    (tests / "grader.py").write_text("# grader\n")
    (task_dir / "task.toml").write_text(
        f'''version = "1.1"

[metadata]
programgen_schema_version = "programgen.programbench_native.v1"
programgen_instance_id = "{instance_id}"
repository = "https://github.com/owner/repo.git"
repository_owner = "owner"
repository_name = "repo"
commit = "1234567890"
requested_ref = "1234567890"
language = "python"
programbench_language = "python"
build_system = "python"
difficulty = "medium"
reference_binary_name = "repo"
reference_sha256 = "{declared_hash}"
reference_source = "built"
test_count = 1
branch_count = 1
recommended_for_training = true
''',
        encoding="utf-8",
    )
    (task_dir / "task_manifest.json").write_text(
        json.dumps(
            {
                "schema_version": "programgen.task_manifest.v1",
                "source": {"commit": "1234567890"},
                "profile": {"language": "python"},
                "reference": {"sha256": declared_hash},
                "quality": {
                    "recommended_for_training": True,
                    "training_eligible": True,
                    "harbor_validation": {"passed": True},
                },
            }
        ),
        encoding="utf-8",
    )
    record = {
        "accepted": True,
        "mode": "reverse",
        "commit": "1234567890",
        "task_dir": str(task_dir),
    }

    inspected = exporter.inspect_source_task(task_dir, record)

    assert inspected is not None
    assert inspected.reference_sha256 == actual_hash
    assert inspected.declared_reference_sha256 == declared_hash
    assert (
        exporter._normalized_manifest(inspected)["reference"]["sha256"] == actual_hash
    )

    stage = tmp_path / "stage"
    exporter.stage_native_task(stage, inspected)
    assert (
        stage / "tasks" / instance_id / "cleanroom" / "workspace" / "hashes.txt"
    ).read_text() == actual_hash + "\n"
    assert (reference / "hashes.txt").read_text() == declared_hash + "\n"
