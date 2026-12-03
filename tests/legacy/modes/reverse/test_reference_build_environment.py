from __future__ import annotations

from pathlib import Path

from programgen.execution.runtime import _rust_channel_supported, runtime_base_image
from programgen.models import ProjectProfile
from programgen.modes.reverse.reference import (
    RUST_SYSTEM_PACKAGES,
    _go_embed_frontend_dirs,
    _go_module_dir,
    _rust_system_packages,
    build_dockerfile_for,
    build_script_for,
    rust_toolchain_channel,
)


def test_sys_crates_map_to_system_libraries(tmp_path: Path) -> None:
    (tmp_path / "Cargo.lock").write_text(
        'version = 3\n[[package]]\nname = "zstd-sys"\nversion = "2.0"\n'
        '[[package]]\nname = "pq-sys"\nversion = "0.6"\n[[package]]\nname = "fontconfig-sys"\nversion = "0.1"\n'
    )
    packages = _rust_system_packages(tmp_path)
    assert {"libzstd-dev", "libpq-dev", "libfontconfig-dev"} <= set(packages)
    assert "libgtk-3-dev" not in packages
    assert all(isinstance(crates, set) for crates in RUST_SYSTEM_PACKAGES.values())
    dockerfile = build_dockerfile_for(
        ProjectProfile(language="rust", build_system="cargo"), tmp_path
    )
    assert "libzstd-dev" in dockerfile and "--default-toolchain stable" in dockerfile


def test_declared_nightly_channel_is_installed_not_rejected(tmp_path: Path) -> None:
    (tmp_path / "rust-toolchain.toml").write_text(
        '[toolchain]\nchannel = "nightly-2025-03-01"\n'
    )
    assert rust_toolchain_channel(tmp_path) == "nightly-2025-03-01"
    dockerfile = build_dockerfile_for(
        ProjectProfile(language="rust", build_system="cargo"), tmp_path
    )
    assert "--default-toolchain nightly-2025-03-01" in dockerfile
    assert _rust_channel_supported("nightly") and _rust_channel_supported("beta")
    assert _rust_channel_supported("nightly-2025-03-01") and _rust_channel_supported(
        "1.81.0"
    )
    assert not _rust_channel_supported("my-fork") and not _rust_channel_supported("")
    assert (
        runtime_base_image({"runtime": "rust", "version": "nightly"}) == "rust:bookworm"
    )
    assert (
        runtime_base_image({"runtime": "rust", "version": "1.81.0"})
        == "rust:1.81.0-bookworm"
    )
    (tmp_path / "rust-toolchain.toml").write_text('[toolchain]\nchannel = "../evil"\n')
    assert rust_toolchain_channel(tmp_path) == "stable"


def test_rust_build_keeps_target_on_the_source_filesystem(tmp_path: Path) -> None:
    script = build_script_for(
        ProjectProfile(language="rust", build_system="cargo"),
        "tool",
        "repo",
        repo_path=tmp_path,
    )
    assert (
        'export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$PROGRAMGEN_BUILD_ROOT/target}"'
        in script
    )
    assert 'cp "$CARGO_TARGET_DIR/release/tool" /out/executable' in script
    assert "export TMPDIR=" in script


def test_go_module_in_subdirectory_and_embedded_frontend(tmp_path: Path) -> None:
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "go.mod").write_text("module example.com/tool\n\ngo 1.22\n")
    (tmp_path / "backend" / "main.go").write_text(
        'package main\n\nimport "embed"\n\n//go:embed dist\nvar ui embed.FS\n'
    )
    (tmp_path / "backend" / "package.json").write_text("{}")
    assert _go_module_dir(tmp_path) == "backend"
    assert _go_embed_frontend_dirs(tmp_path, "backend") == ["."]
    script = build_script_for(
        ProjectProfile(language="go", build_system="go"),
        "tool",
        "repo",
        repo_path=tmp_path,
    )
    assert "cd backend\n" in script
    assert (
        "npm ci --ignore-scripts=false" in script
        and "npm run build --if-present" in script
    )
    assert 'GOCACHE="$PROGRAMGEN_BUILD_ROOT/go-build"' in script


def test_go_root_module_needs_no_cd(tmp_path: Path) -> None:
    (tmp_path / "go.mod").write_text("module example.com/tool\n")
    (tmp_path / "main.go").write_text(
        "package main\n//go:embed dist\nvar ui embed.FS\n"
    )
    (tmp_path / "dist").mkdir()
    assert _go_module_dir(tmp_path) == "" and _go_embed_frontend_dirs(tmp_path) == []
    script = build_script_for(
        ProjectProfile(language="go", build_system="go"),
        None,
        "repo",
        repo_path=tmp_path,
    )
    assert "\ncd " not in script and "npm ci" not in script
