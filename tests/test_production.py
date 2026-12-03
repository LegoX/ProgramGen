"""Local scheduling/commit tests; generation policies are tested in legacy/."""
import json
import multiprocessing
from dataclasses import replace
from pathlib import Path

from programgen.models import BuildabilityResult, CreateConfig, ProduceConfig, ProjectProfile, PublishedTask, QualityDecision, RepoRef, StaticResult, buildability_result_to_record
from programgen.production import produce_tasks
from programgen.config import load_create_config
from fixtures.certification import stub_certification


def test_parallel_failure_isolation_dedup_and_verified_resume(tmp_path, monkeypatch):
    rows = [
        {"repo_key": "owner/one", "commit_sha": "a" * 40, "mode": "forward"},
        {"repo_key": "owner/two", "commit_sha": "b" * 40, "mode": "forward"},
        {"repo_key": "owner/bad", "commit_sha": "c" * 40, "mode": "forward"},
    ]
    path = tmp_path / "inventory.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in [*rows, rows[0]]))
    preset = load_create_config(repo="owner/fixture", config_path=Path(__file__).parents[1] / "configs/forward.toml")
    config = ProduceConfig(candidates=path, output=tmp_path / "tasks", work_dir=tmp_path / "work", promoted=tmp_path / "journal.jsonl", workers=2, create=replace(preset, repo=""))
    barrier = multiprocessing.get_context('fork').Barrier(2)
    counter = multiprocessing.get_context('fork').Value('i', 0)
    fail = True

    def build(candidate, **kwargs):
        ref = RepoRef(candidate["owner"], candidate["name"], candidate["clone_url"], candidate["commit"], candidate["commit"], execution_scope=candidate["_execution_scope"])
        static = StaticResult(ref, tmp_path / "repo", ProjectProfile(), {}, kwargs["run_dir"])
        result = BuildabilityResult(static, candidate["mode"], "passed")
        return {"buildability_results": {candidate["mode"]: buildability_result_to_record(result)}}

    class Flow:
        def __init__(self, create, **kwargs):
            self.create = create

        def run_result(self):
            with counter.get_lock():
                counter.value += 1
                number = counter.value
            if number <= 2:
                barrier.wait(timeout=5)
            if self.create.repo.endswith("/bad") and fail:
                raise RuntimeError("injected candidate interruption")
            task = self.create.output / self.create.repo.split("/")[-1]
            for name in ("instruction.md", "task.toml", "quality_report.json", "environment/Dockerfile", "tests/test.sh", "tests/grader.py", "tests/tests.json", "tests/test_patch.diff", "solution/solve.sh", "solution/golden.patch"):
                target = task / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("complete payload")
            return PublishedTask("forward", task, QualityDecision("accepted"))

    monkeypatch.setattr("programgen.production.build_candidate", build)
    monkeypatch.setattr("programgen.production.CandidateFlow", Flow)
    monkeypatch.setattr("programgen.production.certify_task", stub_certification)
    assert produce_tasks(config) == {"candidates": 4, "promoted": 2, "failed": 1, "skipped": 1}
    records = [json.loads(line) for line in config.promoted.read_text().splitlines()]
    assert sum(record["status"] == "promoted" for record in records) == 2
    events = [json.loads(line) for line in (config.work_dir / "timeline.jsonl").read_text().splitlines()]
    active = peak = 0
    for event in events:
        active += 1 if event["event"] == "start" else -1
        peak = max(peak, active)
    assert peak == 2 and active == 0
    fail = False
    assert produce_tasks(config) == {"candidates": 4, "promoted": 1, "failed": 0, "skipped": 3}
    task = Path(next(record["task_dir"] for record in records if record["status"] == "promoted"))
    (task / "instruction.md").unlink()
    assert produce_tasks(config) == {"candidates": 4, "promoted": 1, "failed": 0, "skipped": 3}
    (task / "tests/grader.py").write_text("corrupted")
    assert produce_tasks(config) == {"candidates": 4, "promoted": 1, "failed": 0, "skipped": 3}
    assert produce_tasks(config) == {"candidates": 4, "promoted": 0, "failed": 0, "skipped": 4}
    (task / ".programgen-verification/certification/result.json").unlink()
    assert produce_tasks(config) == {"candidates": 4, "promoted": 1, "failed": 0, "skipped": 3}
    def rejected(*args, **kwargs):
        raise ValueError("strict consumer rejected candidate")
    monkeypatch.setattr("programgen.production.certify_task", rejected)
    (task / "instruction.md").write_text("corrupted before rejected rebuild")
    assert produce_tasks(config) == {"candidates": 4, "promoted": 0, "failed": 1, "skipped": 3}
    assert (task / "instruction.md").read_text() == "corrupted before rejected rebuild"
    assert json.loads(config.promoted.read_text().splitlines()[-1])["status"] in {"failed", "skipped"}
    assert not list(config.output.glob("forward/.*.retired"))
    assert not list(config.output.glob("forward/.*.*"))


def test_full_commit_mode_and_binary_are_internal_identity():
    from programgen.inventory.inputs import identity, normalize_candidate
    base = {"repo_key": "owner/repo", "commit_sha": "a" * 40, "candidate_key": "original"}
    variants = [base, {**base, "mode": "reverse"}, {**base, "binary": "second"}, {**base, "commit_sha": "a" * 39 + "b"}]
    candidates = [normalize_candidate(row, "forward") for row in variants]
    assert len({identity(candidate) for candidate in candidates}) == 4
    assert {candidate["candidate_key"] for candidate in candidates} == {"original"}
