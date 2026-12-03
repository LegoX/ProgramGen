from __future__ import annotations

from pathlib import Path

import pytest

from programgen.config import load_create_config
from programgen.execution.state import StageState
from programgen.models import ComponentProfile, ProjectProfile
from programgen.modes.forward.document_review import (
    _render_component,
    verify_coverage,
)
from programgen.modes.forward.profiles import (
    _attach_python_public_imports,
    _components_from_agent,
    _merge_components,
    profile_repository,
)
from programgen.modes.forward.python_api import build_python_test_import_contract
from programgen.modes.forward.python_install import (
    infer_python_install_contract,
    python_contract_provision_commands,
    python_contract_runtime_shell,
)
from programgen.modes.forward.test_contracts import RepoProfile


def _write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    "config",
    ["", "[flake8]\nmax-line-length=100\n", "[metadata]\nlicense_file=LICENSE\n"],
)
def test_configuration_only_setup_cfg_uses_source_roots(tmp_path, config):
    from programgen.modes.forward.test_contracts import PythonAdapter

    _write(tmp_path / "setup.cfg", config)
    _write(tmp_path / "pkg/__init__.py", "VALUE = 1\n")
    _write(
        tmp_path / "tests/test_pkg.py",
        "from pkg import VALUE\ndef test_value(): assert VALUE == 1\n",
    )
    contract = infer_python_install_contract(tmp_path)
    assert contract.valid and contract.strategy == "source-roots"
    assert contract.runtime_strategy == "source-roots"
    commands = PythonAdapter().provision_command(tmp_path)[-1]
    assert "pip install -e " not in commands
    assert "pip install -e " not in python_contract_runtime_shell(contract)


def test_selected_test_requirements_keep_old_packaging_out_of_build_backend(tmp_path):
    from programgen.modes.forward.test_contracts import PythonAdapter

    _write(
        tmp_path / "setup.py",
        "from setuptools import setup\nsetup(name='pkg', version='0.1')\n",
    )
    _write(tmp_path / "pkg/__init__.py")
    _write(
        tmp_path / "tests/requirements.txt",
        "-r ../requirements-common.txt\npytest==6.2.3\n",
    )
    _write(tmp_path / "requirements-common.txt", "packaging==20.9\n")
    _write(tmp_path / "tests/test_pkg.py", "def test_ok(): assert True\n")
    before = (tmp_path / "requirements-common.txt").read_text()
    contract = infer_python_install_contract(tmp_path)
    assert contract.valid and contract.isolate_build_backend
    commands = PythonAdapter().provision_command(tmp_path)[-1]
    assert "-r tests/requirements.txt" in commands
    assert "PIP_NO_INDEX=1 PIP_FIND_LINKS=" in commands
    assert "--no-build-isolation" not in commands
    assert "PIP_NO_INDEX=1 PIP_FIND_LINKS=" in python_contract_runtime_shell(contract)
    assert (tmp_path / "requirements-common.txt").read_text() == before


def test_unselected_dev_requirements_do_not_change_build_isolation(tmp_path):
    _write(
        tmp_path / "setup.py",
        "from setuptools import setup\nsetup(name='pkg', version='0.1')\n",
    )
    _write(tmp_path / "pkg/__init__.py")
    _write(tmp_path / "tests/requirements.txt", "pytest\n")
    _write(tmp_path / "requirements-dev.txt", "packaging==20.9\n")
    assert not infer_python_install_contract(tmp_path).isolate_build_backend


def _separate_build_tools_repo(repo):
    _write(
        repo / "pyproject.toml",
        """[build-system]
requires = ["setuptools>=68,<82", "wheel"]
build-backend = "setuptools.build_meta"
[project]
name = "pkg"
version = "0.1"
""",
    )
    _write(repo / "pkg/__init__.py", "")
    _write(
        repo / "uv.lock",
        """[[package]]
name = "setuptools"
version = "82.0.0"
source = { registry = "https://pypi.org/simple" }
""",
    )


def test_declared_build_tools_are_isolated_from_conflicting_runtime_lock(tmp_path):
    from programgen.modes.forward.python_install import PythonInstallContract

    _separate_build_tools_repo(tmp_path)
    contract = infer_python_install_contract(tmp_path)
    assert contract.valid and contract.isolate_build_backend
    assert contract.build_system_requires == ("setuptools>=68,<82", "wheel")
    commands = python_contract_provision_commands(
        contract, locked_constraints=["setuptools==82.0.0"]
    )
    assert "setuptools==82.0.0" in commands[1]
    assert any(
        "pip wheel" in command and "setuptools>=68,<82" in command
        for command in commands
    )
    assert "--no-build-isolation" not in commands[-1]
    assert "PIP_NO_INDEX=1 PIP_FIND_LINKS=" in commands[-1]
    reconstructed = PythonInstallContract(**contract.to_dict())
    runtime = python_contract_runtime_shell(reconstructed)
    assert "--no-deps" in runtime and "--no-build-isolation" not in runtime
    assert "PIP_NO_INDEX=1 PIP_FIND_LINKS=" in runtime
    assert "82.0.0" in (tmp_path / "uv.lock").read_text()


def test_build_wheel_cache_cannot_carry_target_distribution(tmp_path, monkeypatch):
    import json
    import shlex
    import subprocess
    import sys

    import programgen.modes.forward.python_install as python_contract

    repo = tmp_path / "repo"
    _separate_build_tools_repo(repo)
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    monkeypatch.setattr(python_contract, "_BUILD_WHEELHOUSE", str(wheels))
    contract = infer_python_install_contract(repo)
    command = python_contract_provision_commands(contract)[-1]
    code = next(
        shlex.split(line)[2]
        for line in command.splitlines()
        if line.startswith("python3 -c ")
    )
    report = tmp_path / "report.json"
    report.write_text(
        json.dumps({"install": [{"metadata": {"name": "pkg", "requires_dist": []}}]})
    )
    (wheels / "setuptools-81.0.0-py3-none-any.whl").write_bytes(b"fixture")
    accepted = subprocess.run(
        [sys.executable, "-c", code, str(report)], capture_output=True, text=True
    )
    assert accepted.returncode == 0, accepted.stderr
    (wheels / "pkg-0.1-py3-none-any.whl").write_bytes(b"fixture")
    denied = subprocess.run(
        [sys.executable, "-c", code, str(report)], capture_output=True, text=True
    )
    assert (
        denied.returncode != 0
        and "target distribution in build wheel cache" in denied.stderr
    )


def test_provision_scopes_scm_fallback_to_local_project(tmp_path):
    """Exercise shell/function scope across dependency and editable installs."""
    import json
    import os
    import subprocess
    import sys

    from programgen.modes.forward.test_contracts import PythonAdapter

    repo = tmp_path / "repo"
    _write(repo / "setup.py", 'from setuptools import setup\nsetup(name="candidate")\n')
    _write(repo / "requirements-dev.txt", "black==20.8b1\n")
    _write(repo / "test_example.py", "def test_example(): assert True\n")
    variables = (
        "SETUPTOOLS_SCM_PRETEND_VERSION",
        "PDM_BUILD_SCM_VERSION",
        "POETRY_DYNAMIC_VERSIONING_BYPASS",
        "UV_DYNAMIC_VERSIONING_BYPASS",
    )
    capture = tmp_path / "calls.jsonl"
    # Replace the external Python executable, preserving the generated shell,
    # function calls and command-scoped environment assignments. No downloads.
    fake = tmp_path / "bin/python3"
    _write(
        fake,
        f"#!{sys.executable}\n"
        + """import json, os, sys
if 'install' in sys.argv:
    with open(os.environ['CAPTURE_CALLS'], 'a') as stream:
        stream.write(json.dumps({'args': sys.argv[1:], 'versions': {
            key: os.environ.get(key) for key in json.loads(os.environ['VERSION_KEYS'])}}) + '\\n')
""",
    )
    fake.chmod(0o755)
    environment = {
        key: value for key, value in os.environ.items() if key not in variables
    }
    environment.update(
        PATH=str(fake.parent) + os.pathsep + os.environ["PATH"],
        CAPTURE_CALLS=str(capture),
        VERSION_KEYS=json.dumps(variables),
    )
    script = PythonAdapter().provision_command(repo)[-1]
    subprocess.run(["bash", "-c", script], cwd=repo, env=environment, check=True)
    calls = [json.loads(line) for line in capture.read_text().splitlines()]
    local = [call for call in calls if "-e" in call["args"]]
    dependencies = [call for call in calls if "-e" not in call["args"]]
    assert len(local) == 1 and len(dependencies) >= 3
    assert any("requirements-dev.txt" in call["args"] for call in dependencies)
    assert all(set(call["versions"].values()) == {None} for call in dependencies)
    assert set(local[0]["versions"].values()) == {"0.0.0"}


def _contract_repo(root: Path) -> tuple[Path, list[Path]]:
    _write(
        root / "pyproject.toml",
        """
[build-system]
requires = ["setuptools>=68", "wheel"]
build-backend = "setuptools.build_meta"
[project]
name = "pkg"
""".strip()
        + "\n",
    )
    _write(
        root / "src/pkg/core.py",
        """
class PublicError(Exception):
    pass

class Symbol:
    pass

def _private_helper(value: int) -> int:
    return value + 1

CONSTANT = 7
""".lstrip(),
    )
    _write(root / "src/pkg/__init__.py", "from .core import Symbol\n")
    test = root / "tests/test_contract.py"
    _write(
        test,
        """
from pkg import Symbol
from pkg.core import CONSTANT, PublicError, _private_helper
import pkg.core as core

COLLECTION_VALUE = _private_helper(CONSTANT)

def test_symbol():
    assert core.Symbol is Symbol
    assert issubclass(PublicError, Exception)
""".lstrip(),
    )
    return root, [test]


def test_final_import_contract_adds_reexports_private_constants_and_exceptions(
    tmp_path: Path,
) -> None:
    repo, tests = _contract_repo(tmp_path)
    install = infer_python_install_contract(repo, tests)
    entries = build_python_test_import_contract(repo, tests, install)
    by_required = {
        entry["required_import_path"]: entry
        for entry in entries
        if entry["classification"].startswith("local")
    }

    assert by_required["pkg.Symbol"]["definition_path"] == "pkg.core.Symbol"
    assert (
        by_required["pkg.core._private_helper"]["definition_path"]
        == "pkg.core._private_helper"
    )
    assert by_required["pkg.core.CONSTANT"]["kind"] == "constant"
    assert by_required["pkg.core.PublicError"]["kind"] == "exception"
    assert by_required["pkg.core.Symbol"]["import_statement"] == (
        "import pkg.core as core"
    )

    components: list[ComponentProfile] = []
    _attach_python_public_imports(
        components,
        repo,
        tests,
        install_contract=install,
        test_import_contract=entries,
    )
    identities = {component.metadata["definition_path"] for component in components}
    assert {
        "pkg.core.Symbol",
        "pkg.core._private_helper",
        "pkg.core.CONSTANT",
        "pkg.core.PublicError",
    } <= identities


def test_collection_only_import_survives_runtime_trace_filter(tmp_path: Path) -> None:
    repo, _ = _contract_repo(tmp_path)
    config = load_create_config(
        repo="owner/pkg",
        no_agent=True,
        dry_run=True,
    )
    profile = profile_repository(
        config,
        StageState(tmp_path / "state"),
        repo,
        ProjectProfile(language="python", build_system="python"),
        coverage_traces={"src/pkg/core.py": {1}},
    )
    by_path = {component.import_path: component for component in profile.components}
    assert "pkg.core._private_helper" in by_path
    assert by_path["pkg.core._private_helper"].classification == "direct"


def test_agent_module_level_paths_do_not_merge_distinct_symbols() -> None:
    enriched = _components_from_agent(
        [
            {"import_path": "pt_api", "name": "first", "signature": "def first()"},
            {"import_path": "pt_api", "name": "second", "signature": "def second()"},
        ]
    )
    assert [component.import_path for component in enriched] == [
        "pt_api.first",
        "pt_api.second",
    ]
    base = [
        ComponentProfile(
            name="first",
            import_path="pt_api.first",
            classification="direct",
        ),
        ComponentProfile(
            name="second",
            import_path="pt_api.second",
            classification="direct",
        ),
    ]
    merged = _merge_components(base, enriched)
    assert len(merged) == 2
    assert merged[0].public_api == ["def first()"]
    assert merged[1].public_api == ["def second()"]


@pytest.mark.parametrize(
    ("layout", "expected_root"),
    [
        ("repo", "."),
        ("src", "src"),
        ("package_dir", "lib"),
    ],
)
def test_install_contract_layouts(
    tmp_path: Path,
    layout: str,
    expected_root: str,
) -> None:
    if layout == "repo":
        _write(tmp_path / "pkg/__init__.py")
        _write(tmp_path / "pyproject.toml", "[project]\nname='pkg'\n")
    elif layout == "src":
        _write(tmp_path / "src/pkg/__init__.py")
        _write(tmp_path / "pyproject.toml", "[project]\nname='pkg'\n")
    else:
        _write(tmp_path / "lib/pkg/__init__.py")
        _write(
            tmp_path / "setup.cfg",
            """
[metadata]
name = pkg
[options]
packages = find:
package_dir =
    = lib
[options.packages.find]
where = lib
""".strip()
            + "\n",
        )
    contract = infer_python_install_contract(tmp_path)
    assert contract.valid
    assert contract.package_roots == (expected_root,)


@pytest.mark.parametrize(
    ("backend", "requirement", "extra"),
    [
        ("uv_build", "uv_build>=0.8", "[tool.uv.build-backend]\nmodule-root='src'\n"),
        (
            "hatchling.build",
            "hatchling>=1.26",
            "[tool.hatch.build.targets.wheel]\npackages=['src/pkg']\n",
        ),
    ],
)
def test_build_backend_requirements_are_persisted_and_provisioned(
    tmp_path: Path,
    backend: str,
    requirement: str,
    extra: str,
) -> None:
    _write(tmp_path / "src/pkg/__init__.py")
    _write(
        tmp_path / "pyproject.toml",
        (
            "[build-system]\n"
            f"requires=['{requirement}']\n"
            f"build-backend='{backend}'\n"
            "[project]\nname='pkg'\nversion='0.1'\n" + extra
        ),
    )
    contract = infer_python_install_contract(tmp_path)
    commands = "\n".join(python_contract_provision_commands(contract))
    assert contract.build_backend == backend
    assert contract.build_system_requires == (requirement,)
    assert requirement in commands
    if backend == "hatchling.build":
        assert contract.editable_requires == ("editables",)
        assert "editables" in commands


def test_legacy_setup_requires_are_persisted_for_runtime_builds(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "pkg/__init__.py")
    _write(
        tmp_path / "setup.py",
        "from setuptools import setup\n"
        "setup(name='pkg', setup_requires=['setuptools_scm<10'])\n",
    )
    contract = infer_python_install_contract(tmp_path)
    provision = "\n".join(python_contract_provision_commands(contract))
    runtime = python_contract_runtime_shell(contract)
    assert contract.build_system_requires == (
        "setuptools>=61,<82",
        "wheel",
        "setuptools_scm<10",
    )
    assert "setuptools_scm<10" in provision
    assert "setuptools<82" in provision
    assert "SETUPTOOLS_SCM_WRITE_TO_SOURCE=1" in runtime


def test_installable_pure_python_runtime_repeats_editable_install(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "src/pkg/__init__.py")
    _write(tmp_path / "pyproject.toml", "[project]\nname='pkg'\nversion='0.1'\n")
    contract = infer_python_install_contract(tmp_path)
    setup = python_contract_runtime_shell(contract)
    assert contract.strategy == "editable-install"
    assert contract.runtime_strategy == "editable-install"
    assert "pip install -e" in setup


def test_incomplete_pep621_uses_source_roots_and_installs_declared_dependencies(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "src/pkg/__init__.py")
    _write(
        tmp_path / "pyproject.toml",
        "[project]\nname='pkg'\ndependencies=['requests>=2']\n",
    )
    contract = infer_python_install_contract(tmp_path)
    commands = "\n".join(python_contract_provision_commands(contract))
    runtime = python_contract_runtime_shell(contract)
    assert contract.strategy == "source-roots"
    assert contract.project_dependencies == ("requests>=2",)
    assert "requests>=2" in commands
    assert "pip install -e" not in commands
    assert runtime == 'export PYTHONPATH="$PWD/src:${PYTHONPATH:-}"'


def test_versioningit_contract_uses_source_roots_without_vcs_metadata(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "src/pkg/__init__.py")
    _write(
        tmp_path / "pyproject.toml",
        "[build-system]\n"
        "requires=['hatchling', 'versioningit']\n"
        "build-backend='hatchling.build'\n"
        "[project]\nname='pkg'\ndynamic=['version']\n"
        "[tool.versioningit]\n",
    )
    contract = infer_python_install_contract(tmp_path)
    assert contract.valid
    assert contract.strategy == "source-roots"
    assert "versioningit-without-vcs:source-roots" in contract.evidence
    assert "pip install -e" not in "\n".join(
        python_contract_provision_commands(contract)
    )


def test_setup_helper_and_poetry_readmes_are_runtime_build_inputs(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "pkg/__init__.py")
    _write(tmp_path / "README.md", "private docs\n")
    _write(tmp_path / "CHANGELOG.rst", "changes\n")
    _write(
        tmp_path / "setup.py",
        "from setuptools import setup\n"
        "def open_file(path):\n    return open(path).read()\n"
        "setup(name='pkg', long_description=open_file('README.md'))\n",
    )
    _write(
        tmp_path / "pyproject.toml",
        "[tool.poetry]\n"
        "name='pkg'\nversion='0.1'\n"
        "readme=['README.md', 'CHANGELOG.rst']\n",
    )
    contract = infer_python_install_contract(tmp_path)
    assert contract.runtime_build_inputs == ("README.md", "CHANGELOG.rst")


def test_non_installable_python_runtime_uses_only_persisted_source_root(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "src/pkg/__init__.py")
    contract = infer_python_install_contract(tmp_path)
    setup = python_contract_runtime_shell(contract)
    assert contract.strategy == "source-roots"
    assert contract.runtime_strategy == "source-roots"
    assert 'export PYTHONPATH="$PWD/src:$' + '{PYTHONPATH:-}"' == setup
    assert "pip install" not in setup


def test_runtime_install_recreates_only_declared_readme_placeholder(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "pkg/__init__.py")
    _write(tmp_path / "README.rst", "private API documentation\n")
    _write(
        tmp_path / "setup.py",
        "from pathlib import Path\n"
        "from setuptools import setup\n"
        "setup(name='pkg', long_description=Path('README.rst').read_text())\n",
    )
    contract = infer_python_install_contract(tmp_path)
    setup = python_contract_runtime_shell(contract)
    assert contract.runtime_build_inputs == ("README.rst",)
    assert ': > "$PWD"/README.rst' in setup
    assert "pip install -e" in setup


def test_native_python_runtime_keeps_deterministic_editable_build(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "src/pkg/__init__.py")
    _write(tmp_path / "src/pkg/native.pyx", "def answer():\n    return 42\n")
    _write(tmp_path / "pyproject.toml", "[project]\nname='pkg'\nversion='0.1'\n")
    contract = infer_python_install_contract(tmp_path)
    setup = python_contract_runtime_shell(contract)
    assert contract.runtime_strategy == "editable-install"
    assert "pip install -e" in setup
    assert "$PWD" in setup


def test_missing_hatch_version_source_rejects_install_contract(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "src/pkg/__init__.py")
    _write(
        tmp_path / "pyproject.toml",
        "[build-system]\n"
        "requires=['hatchling']\n"
        "build-backend='hatchling.build'\n"
        "[project]\nname='pkg'\ndynamic=['version']\n"
        "[tool.hatch.version]\npath='src/pkg/_version.py'\n",
    )
    contract = infer_python_install_contract(tmp_path)
    assert not contract.valid
    assert contract.strategy == "unresolved"
    assert contract.errors == (
        "declared Hatch version source does not exist: ./src/pkg/_version.py",
    )


def test_uv_build_empty_module_root_means_repository_root(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "pkg/__init__.py", "class Symbol:\n    pass\n")
    _write(
        tmp_path / "pyproject.toml",
        "[build-system]\n"
        "requires=['uv_build']\n"
        "build-backend='uv_build'\n"
        "[project]\nname='pkg'\n"
        "[tool.uv.build-backend]\nmodule-root=''\n",
    )
    contract = infer_python_install_contract(tmp_path)
    assert contract.valid
    assert contract.package_roots == (".",)


def test_instruction_must_include_exact_final_test_import(tmp_path: Path) -> None:
    repo, tests = _contract_repo(tmp_path)
    install = infer_python_install_contract(repo, tests)
    entries = build_python_test_import_contract(repo, tests, install)
    components: list[ComponentProfile] = []
    _attach_python_public_imports(
        components,
        repo,
        tests,
        install_contract=install,
        test_import_contract=entries,
    )
    profile = RepoProfile(
        language="python",
        components=components,
        test_import_contract=entries,
    )
    missing = verify_coverage("pkg.core.Symbol", profile)
    assert not missing["test_import_contract_passed"]
    assert "pkg.Symbol" in missing["missing_instruction_imports"]

    rendered = "\n".join(_render_component(component) for component in components)
    covered = verify_coverage(rendered, profile)
    assert covered["test_import_contract_passed"]


def test_external_imports_are_classified_but_not_required_api(tmp_path: Path) -> None:
    repo, tests = _contract_repo(tmp_path)
    test = tests[0]
    test.write_text("import requests\nfrom pkg import Symbol\n", encoding="utf-8")
    install = infer_python_install_contract(repo, tests)
    entries = build_python_test_import_contract(repo, tests, install)
    external = {
        entry["required_import_path"]
        for entry in entries
        if entry["classification"] == "external"
    }
    assert "requests" in external
    components: list[ComponentProfile] = []
    _attach_python_public_imports(
        components,
        repo,
        tests,
        install_contract=install,
        test_import_contract=entries,
    )
    assert all(component.import_path != "requests" for component in components)


def test_src_prefixed_import_keeps_canonical_definition_identity(
    tmp_path: Path,
) -> None:
    repo, tests = _contract_repo(tmp_path)
    tests[0].write_text(
        "from src.pkg.core import Symbol\n",
        encoding="utf-8",
    )
    install = infer_python_install_contract(repo, tests)
    entries = build_python_test_import_contract(repo, tests, install)
    entry = next(
        item
        for item in entries
        if item["required_import_path"] == "src.pkg.core.Symbol"
    )
    assert entry["classification"] == "local-resolved"
    assert entry["definition_path"] == "pkg.core.Symbol"
    assert entry["source_file"] == "src/pkg/core.py"


def test_repo_root_tooling_module_is_local_beside_src_layout(tmp_path: Path) -> None:
    repo, tests = _contract_repo(tmp_path)
    _write(repo / "scripts/generate_api.py", "def generate(): return 1\n")
    tests[0].write_text(
        "from scripts.generate_api import generate\n",
        encoding="utf-8",
    )
    install = infer_python_install_contract(repo, tests)
    entries = build_python_test_import_contract(repo, tests, install)
    entry = next(
        item
        for item in entries
        if item["required_import_path"] == "scripts.generate_api.generate"
    )
    assert entry["classification"] == "local-resolved"
    assert entry["definition_path"] == "scripts.generate_api.generate"


def test_explicit_test_sys_path_root_maps_to_canonical_source(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "pyproject.toml", "[project]\nname='tooling'\n")
    _write(
        tmp_path / "skills/tooling/scripts/scoring/core.py",
        "class Score: pass\n",
    )
    _write(tmp_path / "skills/tooling/scripts/scoring/__init__.py")
    test = tmp_path / "skills/tooling/tests/unit/test_score.py"
    _write(
        test,
        "import sys\n"
        "from pathlib import Path\n"
        "SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'\n"
        "sys.path.insert(0, str(SCRIPTS))\n"
        "from scoring.core import Score\n",
    )
    install = infer_python_install_contract(tmp_path, [test])
    entries = build_python_test_import_contract(tmp_path, [test], install)
    entry = next(
        item for item in entries if item["required_import_path"] == "scoring.core.Score"
    )
    assert entry["classification"] == "local-resolved"
    assert entry["definition_path"] == "skills.tooling.scripts.scoring.core.Score"
    assert entry["source_file"] == "skills/tooling/scripts/scoring/core.py"


def test_namespace_sibling_is_external_not_false_local_unresolved(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "pyproject.toml", "[project]\nname='ansys-sherlock'\n")
    _write(tmp_path / "src/ansys/sherlock/__init__.py")
    _write(tmp_path / "src/ansys/sherlock/client.py", "class Client: pass\n")
    test = tmp_path / "tests/test_client.py"
    _write(test, "from ansys.api.sherlock.v0 import Generated\n")
    install = infer_python_install_contract(tmp_path, [test])
    entries = build_python_test_import_contract(tmp_path, [test], install)
    entry = next(
        item
        for item in entries
        if item["required_import_path"] == "ansys.api.sherlock.v0.Generated"
    )
    assert entry["classification"] == "external"


def test_owned_package_missing_child_remains_local_unresolved(
    tmp_path: Path,
) -> None:
    repo, tests = _contract_repo(tmp_path)
    tests[0].write_text(
        "from pkg.missing import Symbol\n",
        encoding="utf-8",
    )
    install = infer_python_install_contract(repo, tests)
    entries = build_python_test_import_contract(repo, tests, install)
    entry = next(
        item for item in entries if item["required_import_path"] == "pkg.missing.Symbol"
    )
    assert entry["classification"] == "local-unresolved"


def test_vendored_python_module_is_part_of_local_import_contract(
    tmp_path: Path,
) -> None:
    repo, tests = _contract_repo(tmp_path)
    _write(repo / "src/pkg/vendor/__init__.py")
    _write(repo / "src/pkg/vendor/parser.py", "def parse(): return 1\n")
    tests[0].write_text(
        "from pkg.vendor.parser import parse\n",
        encoding="utf-8",
    )
    install = infer_python_install_contract(repo, tests)
    entries = build_python_test_import_contract(repo, tests, install)
    entry = next(
        item
        for item in entries
        if item["required_import_path"] == "pkg.vendor.parser.parse"
    )
    assert entry["classification"] == "local-resolved"
    assert entry["definition_path"] == "pkg.vendor.parser.parse"
    assert entry["source_file"] == "src/pkg/vendor/parser.py"


def test_same_leaf_in_distinct_modules_and_reexport_do_not_collide(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "pyproject.toml", "[project]\nname='pkg'\n")
    _write(tmp_path / "pkg/a.py", "class Symbol:\n    pass\n")
    _write(tmp_path / "pkg/b.py", "class Symbol:\n    pass\n")
    _write(tmp_path / "pkg/__init__.py", "from .a import Symbol\n")
    test = tmp_path / "tests/test_symbols.py"
    _write(
        test,
        "from pkg import Symbol as RootSymbol\nfrom pkg.b import Symbol as BSymbol\n",
    )
    install = infer_python_install_contract(tmp_path, [test])
    entries = build_python_test_import_contract(tmp_path, [test], install)
    definitions = {
        entry["definition_path"]
        for entry in entries
        if entry["classification"] == "local-resolved"
    }
    assert definitions == {"pkg.a.Symbol", "pkg.b.Symbol"}

    merged = _merge_components(
        [
            ComponentProfile("Symbol", "pkg.a.Symbol", "direct"),
            ComponentProfile("Symbol", "pkg.b.Symbol", "direct"),
        ],
        [
            ComponentProfile(
                "Symbol",
                "pkg.a.Symbol",
                "direct",
                public_api=["class Symbol: ..."],
            )
        ],
    )
    assert len(merged) == 2
    assert merged[0].public_api == ["class Symbol: ..."]
    assert merged[1].public_api == []


def test_module_attribute_dependency_is_not_false_local_api(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "pyproject.toml", "[project]\nname='pkg'\n")
    _write(tmp_path / "pkg/__init__.py")
    _write(tmp_path / "pkg/core.py", "import random\n")
    test = tmp_path / "tests/test_core.py"
    _write(
        test,
        "import pkg.core as core\n\ndef test_random():\n    assert core.random\n",
    )
    install = infer_python_install_contract(tmp_path, [test])
    entries = build_python_test_import_contract(tmp_path, [test], install)
    assert not [
        entry for entry in entries if entry["classification"] == "local-unresolved"
    ]
    assert any(
        entry["required_import_path"] == "pkg.core"
        and entry["classification"] == "local-module"
        for entry in entries
    )


def test_conditional_module_assignment_is_resolved(tmp_path: Path) -> None:
    _write(tmp_path / "pyproject.toml", "[project]\nname='main-app'\n")
    _write(
        tmp_path / "main.py",
        "if True:\n    app = object()\nelse:\n    app = None\n",
    )
    test = tmp_path / "tests/test_main.py"
    _write(test, "from main import app\n")
    install = infer_python_install_contract(tmp_path, [test])
    entries = build_python_test_import_contract(tmp_path, [test], install)
    app = next(
        entry for entry in entries if entry["required_import_path"] == "main.app"
    )
    assert app["classification"] == "local-resolved"
    assert app["definition_path"] == "main.app"


def test_wildcard_and_external_reexports_are_local_contracts(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "pyproject.toml", "[project]\nname='pkg'\n")
    _write(tmp_path / "pkg/core.py", "class Symbol:\n    pass\n")
    _write(
        tmp_path / "pkg/__init__.py",
        "from .core import *\nfrom requests import Session\n",
    )
    test = tmp_path / "tests/test_api.py"
    _write(
        test,
        "from pkg import *\nfrom pkg import Session, Symbol\n",
    )
    install = infer_python_install_contract(tmp_path, [test])
    entries = build_python_test_import_contract(tmp_path, [test], install)
    by_path = {entry["required_import_path"]: entry for entry in entries}
    assert by_path["pkg.*"]["classification"] == "local-module"
    assert by_path["pkg.Symbol"]["definition_path"] == "pkg.core.Symbol"
    assert by_path["pkg.Session"]["classification"] == "local-resolved"
    assert by_path["pkg.Session"]["kind"] == "reexport"


def test_payload_supplied_package_module_is_test_support(
    tmp_path: Path,
) -> None:
    _write(
        tmp_path / "pyproject.toml",
        "[project]\nname='pkg'\n[tool.setuptools.packages.find]\nwhere=['src']\n",
    )
    _write(tmp_path / "src/pkg/__init__.py")
    _write(tmp_path / "src/pkg/core.py", "class Symbol:\n    pass\n")
    support = tmp_path / "src/pkg/spec/__init__.py"
    _write(
        support,
        "from pkg.core import Symbol\nclass Helper:\n    pass\n",
    )
    test = tmp_path / "tests/test_api.py"
    _write(test, "from pkg.spec import Helper\n")
    install = infer_python_install_contract(tmp_path, [support, test])
    entries = build_python_test_import_contract(
        tmp_path,
        [support, test],
        install,
    )
    helper = next(
        entry for entry in entries if entry["required_import_path"] == "pkg.spec.Helper"
    )
    assert helper["classification"] == "test-support"
    assert any(
        entry["required_import_path"] == "pkg.core.Symbol"
        and entry["classification"] == "local-resolved"
        for entry in entries
    )


def test_cython_module_is_a_resolvable_local_module(tmp_path: Path) -> None:
    _write(
        tmp_path / "pyproject.toml",
        "[project]\nname='pkg'\n[tool.setuptools.packages.find]\nwhere=['src']\n",
    )
    _write(tmp_path / "src/pkg/__init__.py", "from . import cy_tools\n")
    _write(tmp_path / "src/pkg/cy_tools.pyx", "def answer():\n    return 42\n")
    test = tmp_path / "tests/test_api.py"
    _write(test, "from pkg import cy_tools\n")
    install = infer_python_install_contract(tmp_path, [test])
    entries = build_python_test_import_contract(tmp_path, [test], install)
    cy_tools = next(
        entry for entry in entries if entry["required_import_path"] == "pkg.cy_tools"
    )
    assert cy_tools["classification"] == "local-module"


def test_generated_module_symbol_is_a_dynamic_local_contract(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "pyproject.toml", "[project]\nname='pkg'\n")
    _write(tmp_path / "pkg/__init__.py")
    _write(
        tmp_path / "pkg/generated.py",
        "globals()['GeneratedMessage'] = type('GeneratedMessage', (), {})\n",
    )
    test = tmp_path / "tests/test_generated.py"
    _write(test, "from pkg.generated import GeneratedMessage\n")
    install = infer_python_install_contract(tmp_path, [test])
    entries = build_python_test_import_contract(tmp_path, [test], install)
    generated = next(
        entry
        for entry in entries
        if entry["required_import_path"] == "pkg.generated.GeneratedMessage"
    )
    assert generated["classification"] == "local-dynamic"
    components: list[ComponentProfile] = []
    _attach_python_public_imports(
        components,
        tmp_path,
        [test],
        install_contract=install,
        test_import_contract=entries,
    )
    assert components[0].metadata["definition_path"] == (
        "pkg.generated.GeneratedMessage"
    )


def test_hatch_build_dependencies_and_force_includes_are_persisted(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "src/shipgate/__init__.py")
    _write(tmp_path / ".claude/commands/shipgate.md", "packaging input\n")
    _write(
        tmp_path / "pyproject.toml",
        """
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
[project]
name = "shipgate"
version = "0.1"
[tool.hatch.build]
dependencies = ["tomlkit"]
[tool.hatch.build.targets.wheel]
packages = ["src/shipgate"]
[tool.hatch.build.targets.wheel.force-include]
".claude/commands/shipgate.md" = "shipgate.md"
""".lstrip(),
    )

    contract = infer_python_install_contract(tmp_path)
    commands = "\n".join(python_contract_provision_commands(contract))

    assert contract.valid
    assert contract.build_system_requires == ("hatchling", "tomlkit")
    assert contract.build_context_inputs == (".claude/commands/shipgate.md",)
    assert "tomlkit" in commands


def test_missing_hatch_force_include_rejects_install_contract(tmp_path: Path) -> None:
    _write(tmp_path / "src/pkg/__init__.py")
    _write(
        tmp_path / "pyproject.toml",
        """
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
[project]
name = "pkg"
version = "0.1"
[tool.hatch.build.targets.wheel]
packages = ["src/pkg"]
[tool.hatch.build.targets.wheel.force-include]
".claude/commands/missing.md" = "missing.md"
""".lstrip(),
    )

    contract = infer_python_install_contract(tmp_path)

    assert not contract.valid
    assert any(
        "declared packaging input does not exist" in error for error in contract.errors
    )


@pytest.mark.parametrize(
    ("revision", "valid"),
    [
        ("", False),
        ("@0123456789abcdef0123456789abcdef01234567", True),
    ],
)
def test_vcs_dependency_requires_a_persisted_revision(
    tmp_path: Path,
    revision: str,
    valid: bool,
) -> None:
    _write(tmp_path / "src/pkg/__init__.py")
    _write(
        tmp_path / "pyproject.toml",
        "[project]\n"
        "name='pkg'\n"
        "version='0.1'\n"
        f"dependencies=['remote @ git+https://example.test/repo.git{revision}']\n",
    )

    contract = infer_python_install_contract(tmp_path)

    assert contract.valid is valid
    assert (
        bool([error for error in contract.errors if "unpinned VCS" in error])
        is not valid
    )


def test_ambiguous_setuptools_flat_layout_requires_explicit_discovery(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "pkg_a/__init__.py")
    _write(tmp_path / "pkg_b/__init__.py")
    _write(
        tmp_path / "pyproject.toml",
        "[project]\nname='multi-package'\nversion='0.1'\n",
    )

    ambiguous = infer_python_install_contract(tmp_path)
    assert not ambiguous.valid
    assert any("flat-layout" in error for error in ambiguous.errors)

    _write(
        tmp_path / "pyproject.toml",
        "[project]\n"
        "name='multi-package'\n"
        "version='0.1'\n"
        "[tool.setuptools.packages.find]\n"
        "where=['.']\n",
    )
    explicit = infer_python_install_contract(tmp_path)
    assert explicit.valid
