from __future__ import annotations

from pathlib import Path

import programgen.modes.reverse.reference as reference
from programgen.execution import CommandResult
from programgen.models import ProjectProfile, RepoRef, RuntimeConfig


def _fake_docker_run(seen: list[tuple[list[str], dict]]):
    def fake(args: list[str], **kwargs):
        seen.append((list(args), dict(kwargs)))
        if args[1:2] == ["create"]:
            return CommandResult(args, 0, "container-id\n", "")
        if args[1:2] == ["cp"]:
            destination = Path(args[-1])
            destination.mkdir(parents=True, exist_ok=True)
            executable = destination / "executable"
            executable.write_text("#!/bin/sh\nexit 0\n")
            executable.chmod(0o755)
        return CommandResult(args, 0, "", "")

    return fake


def test_native_reference_build_uses_profile_build_timeout(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Makefile").write_text("all:\n\t@true\n")
    ref = RepoRef("owner", "native", "https://example/native.git", "main", "a" * 40)
    profile = ProjectProfile(language="c", build_system="make")
    runtime = RuntimeConfig(timeout_seconds=99)
    manifest = {
        "runtime": "native",
        "build_profile": {"build_timeout_seconds": 37},
    }
    seen: list[tuple[list[str], dict]] = []
    monkeypatch.setattr(reference, "run", _fake_docker_run(seen))

    reference.build_reference(
        repo_path=repo,
        ref=ref,
        profile=profile,
        binary="native",
        work_dir=tmp_path / "work",
        runtime=runtime,
        runtime_manifest=manifest,
    )

    builds = [(args, kwargs) for args, kwargs in seen if args[1:2] == ["build"]]
    assert builds and builds[0][1]["timeout"] == 37


def test_manifest_reference_build_uses_manifest_timeout(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Makefile").write_text("all:\n\t@true\n")
    ref = RepoRef("owner", "native", "https://example/native.git", "main", "b" * 40)
    runtime = RuntimeConfig(timeout_seconds=99)
    manifest = {
        "build_commands": ["true"],
        "binary_name": "native",
    }
    runtime_manifest = {
        "runtime": "native",
        "build_profile": {"build_timeout_seconds": 23},
    }
    seen: list[tuple[list[str], dict]] = []
    monkeypatch.setattr(reference, "run", _fake_docker_run(seen))

    reference.build_reference_from_manifest(
        repo_path=repo,
        ref=ref,
        manifest=manifest,
        binary="native",
        work_dir=tmp_path / "work",
        runtime=runtime,
        runtime_manifest=runtime_manifest,
    )

    builds = [(args, kwargs) for args, kwargs in seen if args[1:2] == ["build"]]
    assert builds and builds[0][1]["timeout"] == 23


def test_non_native_reference_build_falls_back_to_runtime_timeout(
    tmp_path, monkeypatch
):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text("{}\n")
    ref = RepoRef("owner", "tool", "https://example/tool.git", "main", "c" * 40)
    profile = ProjectProfile(language="javascript", build_system="npm")
    runtime = RuntimeConfig(timeout_seconds=41)
    seen: list[tuple[list[str], dict]] = []
    monkeypatch.setattr(reference, "run", _fake_docker_run(seen))

    reference.build_reference(
        repo_path=repo,
        ref=ref,
        profile=profile,
        binary="tool.js",
        work_dir=tmp_path / "work",
        runtime=runtime,
    )

    builds = [(args, kwargs) for args, kwargs in seen if args[1:2] == ["build"]]
    assert builds and builds[0][1]["timeout"] == 41


def test_manifest_meson_dockerfile_installs_meson_and_ninja():
    dockerfile = reference._manifest_build_dockerfile(
        {"build_commands": ["meson setup build", "meson compile -C build"]}
    )
    assert "meson" in dockerfile
    assert "ninja-build" in dockerfile


def test_manifest_toolchain_detection_recognizes_meson_commands():
    assert "meson" in reference.infer_manifest_toolchains(
        ["meson setup build", "meson compile -C build"]
    )


def test_meson_reference_script_uses_concrete_binary_and_flags():
    script = reference.build_script_for(
        ProjectProfile(language="mixed", build_system="meson"),
        "demo",
        "demo",
    )
    assert "meson setup build -Dc_std=c11 -Dcpp_std=c++17" in script
    assert "-name demo" in script
    assert "programgen_enter_build_step compile" in script
