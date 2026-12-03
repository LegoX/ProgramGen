from programgen.agent.client import _should_use_direct_messages
from programgen.config import agent_provenance, load_create_config


def test_backend_endpoint_reaches_the_generation_transport(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    path = tmp_path / "config.toml"
    path.write_text('[agent]\nmodel="deepseek-v4-pro-0813"\n[agent_backend]\nmode="local"\nbase_url="https://example.test"\napi_key="test-sensitive-key-491"\n')
    config = load_create_config(repo="owner/repo", config_path=path)
    assert _should_use_direct_messages(config.agent)
    provenance = agent_provenance(config.agent)
    assert provenance["runner"] == "direct-messages"
    assert "base_url" not in provenance
    assert "test-sensitive-key-491" not in repr(config)
    assert "test-sensitive-key-491" not in str(provenance)


def test_saved_metadata_exports_only_quality_and_model_identity():
    from programgen.artifacts.formats import public_docs_manifest, public_test_manifest
    private = "private-value"
    result = public_test_manifest({
        "agent_provenance": {"model": "example", "base_url": private, "label": private},
        "sdk_health_check": {"passed": True, "error": private, "base_url": private},
        "agent_errors": [private], "branches_dir": private, "test_count": 4,
    })
    assert result == {"agent_provenance": {"model": "example"}, "sdk_health_check": {"passed": True},
                      "test_count": 4}
    docs = public_docs_manifest({"docs": {"docs_dir": private, "included": [
        {"source": "/private-value/repo/guide.md", "output": "docs/guide.md"}]}})
    assert docs == {"docs": {"included": [{"source": "guide.md", "output": "docs/guide.md"}]}}


def test_task_manifest_keeps_local_configuration_out_of_exports(tmp_path):
    import json
    from programgen.execution.state import StageState
    from programgen.models import AgentConfig, CreateConfig, ProjectProfile, RepoRef
    from programgen.modes.reverse.output import _write_task_manifest

    task = tmp_path / "task"
    task.mkdir()
    state = StageState(tmp_path / "local-state")
    stage = {"status": "completed", "task_dir": str(task), "debug": "private-marker"}
    state.path.write_text(json.dumps({"stages": {"harbor": stage}}))
    config = CreateConfig(repo="owner/repo", output=task, state_dir=state.root,
                          agent=AgentConfig(api_key="private-marker", api_base_url="https://private-marker.invalid"))
    _write_task_manifest(task_dir=task, config=config, state=state,
                         ref=RepoRef("owner", "repo", "https://github.com/owner/repo", None, "a" * 40),
                         profile=ProjectProfile(language="go", build_system="go"), build=None, docs=[],
                         test_manifest={"agent_provenance": {"model": "fixture", "base_url": "private-marker"}},
                         docs_manifest={"docs_dir": str(state.root)}, quality={})
    text = (task / "task_manifest.json").read_text()
    assert "private-marker" not in text and json.dumps(str(tmp_path))[1:-1] not in text
    manifest = json.loads(text)
    assert manifest["stages"]["harbor"] == {"status": "completed"}
    assert manifest["generation"]["agent_provenance"] == {"model": "fixture"}
