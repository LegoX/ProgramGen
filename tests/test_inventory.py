import gzip
import hashlib
import json

import pytest

from programgen.inventory import candidate_bank_record_to_build_candidate
from programgen.inventory.inputs import normalize_candidate, read_candidates


def test_original_and_converted_inventory_keep_identity_and_binary(tmp_path):
    row = {"repo_key": "Owner/Repo", "commit_sha": "ab" * 20, "package_names": {"binary": ["repo"]}, "source_language": "Go"}
    converted = candidate_bank_record_to_build_candidate(row)
    for name, data in [("raw.jsonl", row), ("converted.jsonl.gz", converted)]:
        path = tmp_path / name
        if name.endswith("gz"):
            with gzip.open(path, "wt") as stream:
                stream.write(json.dumps(data) + "\n")
        else:
            path.write_text(json.dumps(data) + "\n")
        result = normalize_candidate(next(read_candidates(path)), "reverse")
        assert result["commit"] == "ab" * 20
        assert result["candidate_key"] == "owner/repo@abababababab"
        assert result["binary"] == "repo"


@pytest.mark.parametrize("patch", [{"commit_sha": None}, {"commit_sha": "HEAD"}, {"mode": "unknown"}, {"mode": "deepswe"}, {"mode_hint": "unknown"}])
def test_invalid_inventory_never_falls_back_to_head_or_mode(patch):
    with pytest.raises(ValueError):
        normalize_candidate({"repo_key": "owner/repo", "commit_sha": "a" * 40, **patch}, "forward")


def test_manifest_checks_bytes_and_row_count(tmp_path):
    payload = tmp_path / "versions/v1/shards/reverse/0000.jsonl.gz"
    payload.parent.mkdir(parents=True)
    with gzip.open(payload, "wt") as stream:
        stream.write(json.dumps({"repo_key": "owner/repo", "commit_sha": "a" * 40}) + "\n")
    manifest = tmp_path / "versions/v1/manifest.json"
    shard = {"path": str(payload.relative_to(tmp_path)), "id": "0000", "count": 1, "sha256": hashlib.sha256(payload.read_bytes()).hexdigest()}
    data = {"modes": {"reverse": {"shards": [shard]}}}
    manifest.write_text(json.dumps(data))
    assert next(read_candidates(manifest))["mode"] == "reverse"
    shard["count"] = 2
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="count mismatch"):
        list(read_candidates(manifest))
    payload.write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="checksum mismatch"):
        list(read_candidates(manifest))


def test_normalization_retains_frozen_hf_provenance():
    row = {"repo_key": "owner/repo", "commit_sha": "a" * 40,
           "inventory_revision": "b" * 40, "inventory_repo": "owner/dataset"}
    for source in (row, {**candidate_bank_record_to_build_candidate(row),
                         "inventory_revision": row["inventory_revision"],
                         "inventory_repo": row["inventory_repo"]}):
        candidate = normalize_candidate(source, "reverse")
        assert candidate["inventory_revision"] == "b" * 40
        assert candidate["inventory_repo"] == "owner/dataset"


def test_raw_and_converted_mixed_inventory_use_mode_hints(tmp_path):
    rows = [{"repo_key": "owner/repo", "commit_sha": "a" * 40, "mode_hint": mode}
            for mode in ("reverse", "forward")]
    for converted in (False, True):
        inputs = [candidate_bank_record_to_build_candidate(row) for row in rows] if converted else rows
        path = tmp_path / "mixed.jsonl.gz"
        with gzip.open(path, "wt") as stream:
            stream.write("\n".join(json.dumps(row) for row in inputs))
        parsed = [normalize_candidate(row, "forward") for row in read_candidates(path)]
        assert [row["mode"] for row in parsed] == ["reverse", "forward"]
        override = normalize_candidate({**inputs[0], "mode": "forward"}, "reverse")
        assert override["mode"] == "forward"
