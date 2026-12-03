from __future__ import annotations

import os
import subprocess
from pathlib import Path

from programgen.models import ProjectProfile
from programgen.modes.reverse.reference import (
    _packages_for_profile,
    _rust_system_packages,
    _rust_wrapper_setup,
    build_dockerfile_for,
)


def test_transitive_codegen_dependencies_reach_both_backends(tmp_path: Path) -> None:
    (tmp_path / "Cargo.lock").write_text(
        'version = 3\n[[package]]\nname = "prost-build"\nversion = "0.14.0"\n'
        '[[package]]\nname = "bindgen"\nversion = "0.72.0"\n'
    )
    profile = ProjectProfile(language="rust", build_system="cargo")
    dockerfile = build_dockerfile_for(profile, tmp_path)
    kubernetes_packages = _packages_for_profile(profile, tmp_path)
    for package in ("protobuf-compiler", "libclang-dev"):
        assert package in dockerfile
        assert package in kubernetes_packages
    assert "libgtk-3-dev" not in dockerfile


def test_workspace_aliases_and_target_dependencies_without_lockfile(
    tmp_path: Path,
) -> None:
    (tmp_path / "Cargo.toml").write_text(
        '[workspace.dependencies]\ncodegen = { package = "prost-build", version = "0.14" }\n'
        "[target.'cfg(target_os = \"linux\")'.dependencies]\n"
        'alsa-sys = "0.3"\nglib-sys = "0.18"\nxkbcommon = "0.8"\n'
    )
    assert set(_rust_system_packages(tmp_path)) == {
        "protobuf-compiler",
        "libasound2-dev",
        "libglib2.0-dev",
        "libxkbcommon-dev",
    }


def test_no_native_dependencies_does_not_install_unrelated_packages(
    tmp_path: Path,
) -> None:
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "bindgen"\nversion = "1.0.0"\n'
    )
    assert _rust_system_packages(tmp_path) == []


def _wrapper_environment(repo: Path, inherited: dict[str, str] | None = None) -> str:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER"}
    }
    env.update(inherited or {})
    return subprocess.check_output(
        [
            "bash",
            "-c",
            _rust_wrapper_setup(repo) + 'printf "%s" "${RUSTC_WRAPPER-unset}"',
        ],
        env=env,
        text=True,
    )


def test_missing_optional_cache_is_disabled_without_editing_config(
    tmp_path: Path,
) -> None:
    config = tmp_path / ".cargo" / "config.toml"
    config.parent.mkdir()
    content = '[build]\nrustc-wrapper = "/missing/programgen-test/sccache"\n'
    config.write_text(content)
    assert _wrapper_environment(tmp_path) == ""
    assert config.read_text() == content
    assert (
        _wrapper_environment(tmp_path, {"RUSTC_WRAPPER": "custom-wrapper"})
        == "custom-wrapper"
    )


def test_existing_cache_and_non_cache_wrapper_are_preserved(tmp_path: Path) -> None:
    config = tmp_path / ".cargo" / "config"
    config.parent.mkdir()
    wrapper = tmp_path / "sccache"
    wrapper.write_text("#!/bin/sh\nexit 0\n")
    wrapper.chmod(0o755)
    config.write_text(f'[build]\nrustc-wrapper = "{wrapper}"\n')
    assert _wrapper_environment(tmp_path) == "unset"
    config.write_text('[build]\nrustc-wrapper = "/missing/custom-wrapper"\n')
    assert _wrapper_environment(tmp_path) == "unset"


def test_cpal_without_lockfile_provisions_alsa(tmp_path):
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname="audio-cli"\nversion="0.1.0"\n[dependencies]\ncpal={version="0.15",optional=true}\n'
    )
    assert "libasound2-dev" in _rust_system_packages(tmp_path)


def test_cargo_artifact_selection_ignores_shared_libraries_and_tests(tmp_path):
    import json
    import sys
    from programgen.modes.reverse.reference import _rust_artifact_selector

    paths = {}
    for name in ["libmodule.so", "cli", "test-runner"]:
        paths[name] = tmp_path / name
        paths[name].write_text("test fixture")
        paths[name].chmod(0o755)
    rows = [
        {
            "reason": "compiler-artifact",
            "target": {"name": "module", "kind": ["cdylib"]},
            "executable": str(paths["libmodule.so"]),
        },
        {
            "reason": "compiler-artifact",
            "target": {"name": "a-tests", "kind": ["bin"]},
            "executable": str(paths["test-runner"]),
            "profile": {"test": True},
        },
        {
            "reason": "compiler-artifact",
            "target": {"name": "cli", "kind": ["bin"]},
            "executable": str(paths["cli"]),
            "profile": {"test": False},
        },
    ]
    run = subprocess.run(
        [sys.executable, "-c", _rust_artifact_selector()],
        input="\n".join(map(json.dumps, rows)),
        text=True,
        capture_output=True,
    )
    assert run.returncode == 0
    assert run.stdout.strip() == str(paths["cli"])
    run = subprocess.run(
        [sys.executable, "-c", _rust_artifact_selector()],
        input=json.dumps(rows[0]),
        text=True,
        capture_output=True,
    )
    assert run.returncode != 0
    assert "no runnable binary target" in run.stderr
