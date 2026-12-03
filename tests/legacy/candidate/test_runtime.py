from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from programgen.config import load_create_config
from programgen.execution.runtime import (
    RuntimeResolutionError,
    python_runtime_executable,
    resolve_runtime,
    runtime_base_image,
    runtime_setup_command,
)
from programgen.models import ProjectProfile, RuntimeConfig
from programgen.modes.forward.test_contracts import get_adapter


class RuntimeResolutionTests(unittest.TestCase):
    def test_python_requires_python_selects_first_supported_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "pyproject.toml").write_text(
                '[project]\nname = "example"\nrequires-python = ">=3.12"\n'
            )
            manifest = resolve_runtime(
                repo, ProjectProfile(language="python"), RuntimeConfig()
            )

        self.assertEqual(manifest["version"], "3.12")
        self.assertEqual(manifest["source"], "pyproject.toml:project.requires-python")
        self.assertEqual(len(manifest["fingerprint"]), 64)

    def test_python_setup_cfg_constraint_selects_compatible_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "setup.cfg").write_text("[options]\npython_requires = >=3.11\n")
            manifest = resolve_runtime(
                repo,
                ProjectProfile(language="python"),
                RuntimeConfig(),
            )

        self.assertEqual(manifest["version"], "3.11")
        self.assertEqual(
            manifest["source"],
            "setup.cfg:options.python_requires",
        )

    def test_python_setup_py_constraint_selects_compatible_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "setup.py").write_text(
                "from setuptools import setup\n"
                "setup(name='example', python_requires='>=3.12')\n"
            )
            manifest = resolve_runtime(
                repo,
                ProjectProfile(language="python"),
                RuntimeConfig(),
            )

        self.assertEqual(manifest["version"], "3.12")
        self.assertEqual(manifest["source"], "setup.py:setup(python_requires)")

    def test_python_patch_lower_bound_selects_the_supported_minor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "pyproject.toml").write_text(
                '[project]\nname = "example"\nrequires-python = ">=3.10.6"\n'
            )
            manifest = resolve_runtime(
                repo, ProjectProfile(language="python"), RuntimeConfig()
            )

        self.assertEqual(manifest["version"], "3.10")

    def test_python_exact_patch_pin_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "pyproject.toml").write_text(
                '[project]\nname = "example"\nrequires-python = "==3.10.6"\n'
            )
            manifest = resolve_runtime(
                repo, ProjectProfile(language="python"), RuntimeConfig()
            )

        self.assertEqual(manifest["version"], "3.10.6")

    def test_python_unsupported_constraint_is_explicit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "pyproject.toml").write_text(
                '[project]\nname = "example"\nrequires-python = ">=3.14"\n'
            )
            with self.assertRaisesRegex(RuntimeResolutionError, "supported versions"):
                resolve_runtime(
                    repo, ProjectProfile(language="python"), RuntimeConfig()
                )

    def test_node_engine_selects_supported_major(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "package.json").write_text(
                json.dumps({"engines": {"node": ">=22"}})
            )
            manifest = resolve_runtime(
                repo, ProjectProfile(language="javascript"), RuntimeConfig()
            )

        self.assertEqual(manifest["runtime"], "node")
        self.assertEqual(manifest["version"], "22")

    def test_node_engine_supports_common_or_ranges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "package.json").write_text(
                json.dumps({"engines": {"node": "^18.18.0 || >=20"}})
            )
            manifest = resolve_runtime(
                repo, ProjectProfile(language="javascript"), RuntimeConfig()
            )

        self.assertEqual(manifest["version"], "20")

    def test_node_exact_patch_pin_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "package.json").write_text(
                json.dumps({"engines": {"node": "18.19.1"}})
            )
            manifest = resolve_runtime(
                repo, ProjectProfile(language="javascript"), RuntimeConfig()
            )

        self.assertEqual(manifest["version"], "18.19.1")

    def test_rust_and_go_constraints_are_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "rust-toolchain.toml").write_text(
                '[toolchain]\nchannel = "1.85.1"\n'
            )
            rust = resolve_runtime(
                repo, ProjectProfile(language="rust"), RuntimeConfig()
            )
            (repo / "go.mod").write_text("module example.com/x\n\ngo 1.23\n")
            go = resolve_runtime(repo, ProjectProfile(language="go"), RuntimeConfig())

        self.assertEqual(rust["version"], "1.85.1")
        self.assertEqual(go["constraint"], "1.23")
        self.assertEqual(go["version"], "1.23")

    def test_go_toolchain_directive_overrides_go_language_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "go.mod").write_text(
                "module example.com/x\n\ngo 1.21\ntoolchain go1.22.12\n"
            )
            manifest = resolve_runtime(
                repo, ProjectProfile(language="go"), RuntimeConfig()
            )

        self.assertEqual(manifest["version"], "1.22.12")
        self.assertEqual(manifest["constraint"], "1.22.12")
        self.assertEqual(manifest["source"], "go.mod:toolchain")

    def test_rust_stable_uses_valid_image_and_declared_channels_install(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            stable = resolve_runtime(
                repo, ProjectProfile(language="rust"), RuntimeConfig()
            )
            (repo / "rust-toolchain").write_text("nightly-2025-03-01\n")
            nightly = resolve_runtime(
                repo, ProjectProfile(language="rust"), RuntimeConfig()
            )
            (repo / "rust-toolchain").write_text("my-fork\n")
            with self.assertRaisesRegex(
                RuntimeResolutionError, "unsupported Rust toolchain"
            ):
                resolve_runtime(repo, ProjectProfile(language="rust"), RuntimeConfig())

        self.assertEqual(stable["version"], "stable")
        self.assertEqual(runtime_base_image(stable), "rust:bookworm")
        self.assertEqual(nightly["version"], "nightly-2025-03-01")
        self.assertEqual(runtime_base_image(nightly), "rust:bookworm")

    def test_runtime_base_image_matches_resolved_manifest(self) -> None:
        self.assertEqual(
            runtime_base_image({"runtime": "python", "version": "3.12"}),
            "python:3.12-slim-bookworm",
        )
        self.assertEqual(
            runtime_base_image({"runtime": "node", "version": "22"}),
            "node:22-bookworm-slim",
        )
        self.assertEqual(
            runtime_base_image({"runtime": "go", "constraint": "1.23"}),
            "golang:1.23-bookworm",
        )

    def test_python_runtime_executable_matches_requested_minor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            python_root = workspace / "toolchains" / "python"
            older = (
                python_root / "cpython-3.10.6-linux-x86_64-gnu" / "bin" / "python3.10"
            )
            newer = (
                python_root / "cpython-3.10.20-linux-x86_64-gnu" / "bin" / "python3.10"
            )
            for executable in (older, newer):
                executable.parent.mkdir(parents=True)
                executable.write_text("#!/bin/sh\nexit 0\n")
                executable.chmod(0o755)

            resolved = python_runtime_executable(
                {
                    "runtime": "python",
                    "version": "3.10",
                    "toolchain_root": "toolchains",
                },
                workspace_root=workspace,
            )

        self.assertEqual(resolved, newer)

    def test_runtime_setup_uses_scratch_and_shared_toolchain_root(self) -> None:
        command = runtime_setup_command(
            {
                "runtime": "python",
                "version": "3.12",
            },
            toolchain_root=Path("/workspace/toolchains"),
            scratch_root=Path("/scratch/runtime"),
        )

        self.assertIn("UV_PYTHON_INSTALL_DIR=/workspace/toolchains/python", command)
        self.assertIn("uv python install 3.12", command)
        self.assertIn(".python-runtime-install.lock", command)
        self.assertIn("flock -w 1200", command)
        self.assertIn("rm -rf /scratch/runtime/uv /scratch/runtime/venv", command)
        self.assertIn("uv venv --seed --python", command)
        self.assertIn(". /scratch/runtime/venv/bin/activate", command)

    def test_rust_runtime_uses_shared_toolchain_and_per_pod_cargo_cache(self) -> None:
        command = runtime_setup_command(
            {"runtime": "rust", "version": "1.98.0"},
            toolchain_root=Path("/workspace/toolchains"),
            scratch_root=Path("/scratch/runtime"),
        )

        self.assertIn("export RUSTUP_HOME=/workspace/toolchains/rustup", command)
        self.assertIn("export CARGO_HOME=/scratch/runtime/cargo", command)
        self.assertIn("export PATH=/workspace/toolchains/cargo/bin:$PATH", command)
        self.assertIn(".rustup-toolchain-install.lock", command)
        self.assertIn("flock -w 1200", command)
        self.assertIn('export RUSTUP_TOOLCHAIN="$programgen_rust_requested"', command)
        self.assertNotIn("rustup default", command)

    def test_go_runtime_setup_installs_declared_toolchain_on_mismatch(self) -> None:
        command = runtime_setup_command(
            {"runtime": "go", "version": "1.22", "constraint": "1.22"},
            toolchain_root=Path("/workspace/toolchains"),
            scratch_root=Path("/scratch/runtime"),
        )

        self.assertIn("go.dev/dl/?mode=json&include=all", command)
        self.assertIn(
            "go-toolchains/$programgen_go_version-linux-$programgen_go_arch",
            command,
        )
        self.assertIn(
            ".$programgen_go_version-linux-$programgen_go_arch.lock",
            command,
        )
        self.assertIn("flock -w 1200", command)
        self.assertIn(".programgen-complete", command)
        self.assertIn("mktemp -d /workspace/toolchains/go-toolchains/", command)
        self.assertNotIn("curl -fsSL", command)
        self.assertIn('export GOROOT="$programgen_go_install"', command)
        self.assertIn("export GOPATH=/scratch/runtime/go-path", command)
        self.assertIn("export GOMODCACHE=/scratch/runtime/go-mod", command)
        self.assertIn("export GOCACHE=/scratch/runtime/go-build", command)
        self.assertNotIn("export GOPATH=/workspace/toolchains/go-cache", command)
        self.assertIn("unset GOROOT", command)
        self.assertIn('export GOROOT="$(go env GOROOT)"', command)
        self.assertIn("ProgramGen Go toolchain mismatch", command)
        self.assertIn('export GOPROXY="https://proxy.golang.org,direct"', command)
        self.assertIn("export GOTOOLCHAIN=local", command)

    def test_config_reads_runtime_matrix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "programgen.toml"
            config_path.write_text(
                '[create]\nrepo = "owner/repo"\n'
                "[runtime_matrix]\n"
                'toolchain_root = "custom/toolchains"\n'
                'python = ["3.12"]\n'
                'node = ["22"]\n'
                'rust = "1.85.1"\n'
                'go = "auto"\n'
            )
            config = load_create_config(repo=None, config_path=config_path)

        self.assertEqual(config.runtime.toolchain_root, Path("custom/toolchains"))
        self.assertEqual(config.runtime.python_versions, ("3.12",))
        self.assertEqual(config.runtime.node_versions, ("22",))
        self.assertEqual(config.runtime.rust_toolchain, "1.85.1")


class LanguageAdapterTests(unittest.TestCase):
    def test_node_adapter_installs_dev_dependencies_and_requires_test_script(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "package.json").write_text(
                json.dumps({"scripts": {"test": "vitest run"}})
            )
            (repo / "package-lock.json").write_text("{}")
            adapter = get_adapter(ProjectProfile(language="typescript"), repo)

            self.assertEqual(adapter.test_command_for(repo), ["node_modules/.bin/vitest", "run"])
            self.assertIn(
                "npm ci --include=dev", " ".join(adapter.provision_command(repo))
            )

            (repo / "package.json").write_text(
                json.dumps({"scripts": {"build": "tsc"}})
            )
            self.assertEqual(adapter.test_command_for(repo), [])

    def test_go_and_cmake_adapters_prepare_before_testing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "go.mod").write_text("module example.com/x\n")
            go = get_adapter(ProjectProfile(language="go"), repo)
            self.assertEqual(go.provision_command(repo), ["go", "mod", "download"])
            self.assertEqual(go.test_command_for(repo), ["go", "test", "./..."])

            (repo / "CMakeLists.txt").write_text("project(x)\n")
            native = get_adapter(ProjectProfile(language="cpp"), repo)
            native_provision = native.provision_command(repo)
            self.assertEqual(native_provision[:2], ["bash", "-lc"])
            self.assertTrue(native_provision[2].startswith("set -e\n"))
            self.assertFalse(native_provision[2].startswith("'"))
            self.assertIn("cmake --build", native_provision[2])
            native_test_argv = native.test_command_for(repo)
            self.assertEqual(native_test_argv[:2], ["bash", "-lc"])
            native_test = " ".join(native_test_argv)
            self.assertIn("cmake -S . -B .programgen-build", native_test)
            self.assertIn("cmake --build .programgen-build", native_test)
            self.assertIn(
                "ctest --test-dir .programgen-build --output-on-failure",
                native_test,
            )


if __name__ == "__main__":
    unittest.main()
