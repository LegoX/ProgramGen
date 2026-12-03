"""Migrated offline extension recipes from Program-gen dev.

Only the built-in backend assertion is adapted: this distribution retains
Docker and rejects the removed Kubernetes backend. The actual reference-build,
measurement and agent-provider recipes and their assertions are unchanged.
"""

from __future__ import annotations

import hashlib
import json
import shlex
import shutil
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from programgen.agent import (
    AgentHealthRequest,
    AgentRequest,
    AgentResponse,
    AgentRunner,
    get_agent_provider,
    register_agent_provider,
    resolve_agent_provider,
    unregister_agent_provider,
)
from programgen.agent.client import check_claude_sdk_health, run_claude_code_session
from programgen.config import load_create_config
from programgen.execution import (
    ExecutionDrivers,
    MeasuredTestOutput,
    MeasuredTestRequest,
    ReferenceBuildRequest,
    get_execution_backend,
    isolated_process_env,
    register_execution_backend,
    unregister_execution_backend,
)
from programgen.execution.state import StageState
from programgen.models import AgentConfig, ProjectProfile, RepoRef
from programgen.modes.reverse.reference import (
    build_reference,
    build_reference_from_manifest,
)
from programgen.modes.forward.env import build_repo_env
from programgen.modes.forward.measurement import _run_tests_measured


class LocalFixtureBackend:
    def __init__(self, requests: list):
        self.requests = requests

    def build_reference(self, request: ReferenceBuildRequest) -> Path:
        self.requests.append(request)
        # Adapt the recipe's two container paths into this self-authored fixture
        # workspace. The recipe itself, including its artifact protocol, is run.
        script = request.build_script.replace("/src", str(request.source_dir)).replace(
            "/out", str(request.out_dir)
        )
        result = subprocess.run(
            ["bash", "-c", script],
            cwd=request.source_dir,
            env=isolated_process_env(request.source_dir),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=request.build_timeout_seconds,
            check=True,
        )
        request.log_path.parent.mkdir(parents=True, exist_ok=True)
        request.log_path.write_bytes(result.stdout + result.stderr)
        return request.out_dir / "executable"

    def run_measured_tests(self, request: MeasuredTestRequest) -> MeasuredTestOutput:
        self.requests.append(request)
        result = subprocess.run(
            ["bash", "-c", request.command],
            cwd=request.repo_path,
            env=isolated_process_env(
                request.repo_path, {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
            ),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=request.timeout_seconds,
        )
        text = result.stdout + "\n" + result.stderr
        request.state.log("forward_measured_tests.log", text)
        return MeasuredTestOutput(
            text, "measured by the registered offline fixture backend"
        )


@contextmanager
def local_backend():
    requests = []
    register_execution_backend(
        "offline-fixture", lambda _drivers: LocalFixtureBackend(requests)
    )
    try:
        yield requests
    finally:
        unregister_execution_backend("offline-fixture")


@pytest.mark.parametrize("strategy", ["manifest", "heuristic"])
def test_registered_backend_builds_real_elf_and_measures_real_suite_without_mode_changes(
    tmp_path: Path, strategy: str
):
    assert shutil.which("cc") and shutil.which("make"), (
        "the offline extension fixture requires the declared native build tools"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    original = (
        "#include <stdio.h>\n#include <stdlib.h>\n"
        "int main(int argc, char **argv) {\n"
        "  if (argc == 1) { putchar(255); putchar(0); return 0; }\n"
        "  if (argc != 3) return 2;\n"
        '  printf("%d\\n", atoi(argv[1]) + atoi(argv[2])); return 0;\n}\n'
    )
    (repo / "main.c").write_text(original)
    (repo / "Makefile").write_text("tool: main.c\n\tcc -O0 -o tool main.c\n")
    config_file = tmp_path / "config.toml"
    config_file.write_text('[runtime]\nbackend = "OFFLINE_FIXTURE"\n')
    ref = RepoRef(
        "fixture",
        "adder",
        "https://example.invalid/fixture/adder.git",
        "main",
        "a" * 40,
    )
    profile = ProjectProfile(
        language="c", build_system="make", candidate_binaries=["tool"]
    )
    with local_backend() as requests:
        config = load_create_config(repo=ref.url, config_path=config_file, dry_run=True)
        assert config.runtime.backend == "offline-fixture"
        if strategy == "manifest":
            build = build_reference_from_manifest(
                repo_path=repo,
                ref=ref,
                binary="tool",
                work_dir=tmp_path / "work",
                runtime=config.runtime,
                manifest={
                    "build_commands": ["cc -O0 -o /out/tool main.c"],
                    "binary_name": "tool",
                    "expected_output_path": "/out/tool",
                    "system_packages": [],
                    "runtime_dependencies": [],
                },
                smoke_timeout_seconds=7,
            )
        else:
            build = build_reference(
                repo_path=repo,
                ref=ref,
                profile=profile,
                binary="tool",
                work_dir=tmp_path / "work",
                runtime=config.runtime,
                smoke_timeout_seconds=7,
            )
        assert build.executable.read_bytes().startswith(b"\x7fELF")
        assert subprocess.check_output([str(build.executable)]) == b"\xff\x00"
        assert subprocess.check_output([str(build.executable), "19", "23"]) == b"42\n"
        assert build.sha256 == hashlib.sha256(build.executable.read_bytes()).hexdigest()
        assert (repo / "main.c").read_text() == original
        test_file = repo / "test_program.py"
        test_file.write_text(
            "import os, subprocess\nfrom pathlib import Path\n"
            f"EXE = {str(build.executable)!r}\n"
            "def test_addition():\n    assert subprocess.check_output([EXE, '19', '23']) == b'42\\n'\n"
            "def test_boundary_and_isolated_home():\n    assert subprocess.check_output([EXE, '-1', '1']) == b'0\\n'\n    assert Path(os.environ['HOME']).parent == Path.cwd()\n"
        )
        command = [sys.executable, "-m", "pytest", "-q", test_file.name]
        state = StageState(tmp_path / "state")
        env = build_repo_env(config, state, ref, repo, profile, command)
        assert (
            env.built is False
        )  # This backend needs no Docker image/preparation hook.
        report = _run_tests_measured(config, repo, env, state)
        assert report is not None and report["passed"] == report["total"] == 2
        assert "2 passed" in report["raw_output"]
        assert report["note"] == "measured by the registered offline fixture backend"
        assert isinstance(requests[0], ReferenceBuildRequest)
        assert requests[0].smoke_timeout_seconds == 7
        assert requests[0].runtime is config.runtime
        assert isinstance(requests[-1], MeasuredTestRequest)
        assert requests[-1].command == shlex.join(command)
        assert requests[-1].config is config
    with pytest.raises(ValueError, match="unregistered backend"):
        load_create_config(repo=ref.url, config_path=config_file)


def test_backend_registration_protects_names_and_builtin_aliases():
    docker = get_execution_backend("docker", ExecutionDrivers())
    for removed in ("K8S", "kubernetes"):
        with pytest.raises(ValueError, match="unregistered backend"):
            get_execution_backend(removed)
    assert type(docker).__name__ == "DockerExecutionBackend"
    with pytest.raises(ValueError, match="already registered"):
        register_execution_backend("docker", lambda _drivers: docker)
    with pytest.raises(ValueError, match="built-in"):
        unregister_execution_backend("docker")
    with local_backend():
        with pytest.raises(ValueError, match="already registered"):
            register_execution_backend("offline_fixture", lambda _drivers: docker)
    with pytest.raises(ValueError, match="unregistered backend"):
        get_execution_backend("offline-fixture")


class LocalProgramProvider:
    """Run a real, bounded self-authored program for each request and health check."""

    def __init__(self):
        self.configs = []

    def _execute(
        self, cwd: Path, config: AgentConfig, values: str, manifest: Path | None
    ) -> dict:
        self.configs.append(config)
        if config.max_turns < 1 or config.tools != ("Bash",):
            raise ValueError("fixture provider requires one permitted program turn")
        result = subprocess.run(
            [
                sys.executable,
                str(cwd / "provider.py"),
                values,
                str(manifest) if manifest else "",
            ],
            cwd=cwd,
            env=isolated_process_env(cwd),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
            timeout=config.timeout_seconds,
        )
        return json.loads(result.stdout)

    def run(self, request: AgentRequest) -> AgentResponse:
        result = self._execute(
            request.cwd, request.config, request.prompt, request.manifest_path
        )
        request.log_path.write_text(json.dumps(result) + "\n")
        return AgentResponse(
            success=True,
            output=json.dumps(result),
            manifest_path=request.manifest_path,
            metadata={"executed_turns": 1},
        )

    def check_health(self, request: AgentHealthRequest) -> dict:
        result = self._execute(request.cwd, request.config, "31,11", None)
        request.log_path.write_text(json.dumps(result) + "\n")
        return {
            "passed": result["sum"] == 42 and result["isolated_home"],
            "output": result,
        }


def test_registered_provider_runs_through_runner_common_client_and_health(
    tmp_path: Path,
):
    (tmp_path / "provider.py").write_text(
        "import json, os, sys\nfrom pathlib import Path\n"
        "values = [int(n) for n in sys.argv[1].split(',')]\n"
        "result = {'sum': sum(values), 'isolated_home': Path(os.environ['HOME']).parent == Path.cwd()}\n"
        "if sys.argv[2]: Path(sys.argv[2]).write_text(json.dumps(result))\n"
        "print(json.dumps(result))\n"
    )
    provider = LocalProgramProvider()
    name = "plugin:local-program"
    config = AgentConfig(
        provider=name,
        model="offline-program",
        timeout_seconds=5,
        max_turns=1,
        tools=("Bash",),
        tool_read_paths=(str(tmp_path),),
    )
    register_agent_provider(name, provider)
    try:
        manifest = tmp_path / "manifest.json"
        response = AgentRunner().run(
            AgentRequest(
                "19,23",
                tmp_path,
                tmp_path / "run.log",
                config,
                manifest,
                {"task": "extension-fixture"},
            )
        )
        assert response.success and json.loads(response.output)["sum"] == 42
        assert json.loads(manifest.read_text())["isolated_home"]
        assert response.metadata == {"task": "extension-fixture", "executed_turns": 1}
        health = check_claude_sdk_health(
            cwd=tmp_path, log_path=tmp_path / "health.log", config=config
        )
        assert health["passed"] and health["output"]["sum"] == 42
        direct = run_claude_code_session(
            prompt="2,3",
            cwd=tmp_path,
            log_path=tmp_path / "common-client.log",
            config=config,
        )
        assert direct.success and json.loads(direct.output)["sum"] == 5
        assert len(provider.configs) == 3 and all(
            item is config for item in provider.configs
        )
        with pytest.raises(ValueError, match="already registered"):
            register_agent_provider(name, provider)
        with pytest.raises(ValueError, match="permitted program turn"):
            AgentRunner().run(
                AgentRequest(
                    "1,2",
                    tmp_path,
                    tmp_path / "denied.log",
                    replace(config, tools=("Read",)),
                )
            )
    finally:
        unregister_agent_provider(name)
    with pytest.raises(ValueError, match="not registered"):
        check_claude_sdk_health(
            cwd=tmp_path, log_path=tmp_path / "unloaded.log", config=config
        )


def test_provider_labels_preserve_legacy_and_unload_restores_it():
    legacy = get_agent_provider("claude")
    assert resolve_agent_provider("openai") is legacy
    assert resolve_agent_provider("glm") is legacy
    provider = LocalProgramProvider()
    register_agent_provider("custom-label", provider)
    try:
        assert resolve_agent_provider("custom-label") is provider
    finally:
        unregister_agent_provider("custom-label")
    assert resolve_agent_provider("custom-label") is legacy
    with pytest.raises(ValueError, match="not registered"):
        get_agent_provider("custom-label")
    with pytest.raises(ValueError, match="not registered"):
        resolve_agent_provider("plugin:missing")
    with pytest.raises(ValueError, match="already registered"):
        register_agent_provider("claude", provider)
    with pytest.raises(ValueError, match="built-in"):
        unregister_agent_provider("claude")
