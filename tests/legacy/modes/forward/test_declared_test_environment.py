import os
import shlex
import subprocess
import sys
import textwrap
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from programgen.modes.forward.python_dependencies import (
    read_tox_test_dependencies,
)
from programgen.modes.forward.python_install import (
    infer_python_install_contract,
    python_contract_provision_commands,
)
from programgen.modes.forward.test_contracts import PythonAdapter


def test_tox_default_dependencies_and_named_extra(tmp_path):
    (tmp_path / "setup.cfg").write_text(
        "[metadata]\nname = sample\n[options.extras_require]\n"
        "htmlparser = lxml\nunrelated = never-install-this\n"
    )
    (tmp_path / "tox.ini").write_text(
        "[testenv]\ndeps =\n pytest-asyncio\n {[shared]deps}\n"
        "extras = htmlparser\n"
        "[shared]\ndeps = pytest-httpbin\n"
        "[testenv:old]\ndeps = pytest<4\n"
    )
    command = PythonAdapter().provision_command(tmp_path)[2]
    assert "pytest-asyncio" in command and "pytest-httpbin" in command
    assert "lxml" in command
    assert "never-install-this" not in command and "pytest<4" not in command
    assert command.index("pytest-asyncio") < command.index("pip install -e")


def test_tox_requirement_references_constraints_and_unresolved_matrix(tmp_path):
    (tmp_path / "deps").mkdir()
    (tmp_path / "deps/test.txt").write_text("pytest-mock\n")
    (tmp_path / "deps/pins.txt").write_text("pytest<9\n")
    (tmp_path / "tox.ini").write_text(
        "[testenv]\ndeps =\n -r{toxinidir}/deps/test.txt\n"
        " -c {tox_root}/deps/pins.txt\n py39: old-package\n"
        " {env:SECRET_PACKAGE}\n -r ../../outside.txt\n"
        " {[cycle]deps}\n[cycle]\ndeps = {[testenv]deps}\n"
    )
    contract = read_tox_test_dependencies(tmp_path)
    assert contract.requirement_files == ("deps/test.txt",)
    assert contract.constraint_files == ("deps/pins.txt",)
    assert contract.requirements == ()
    command = PythonAdapter().provision_command(tmp_path)[2]
    assert "pip install -c deps/pins.txt -r deps/test.txt" in command
    assert "pip install -c deps/pins.txt pytest coverage" in command


def test_declared_helper_survives_as_test_payload_but_application_does_not(tmp_path):
    (tmp_path / "test-tools").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()
    helper = tmp_path / "test-tools/helper.py"
    helper.write_text("VALUE = 42\n")
    implementation = tmp_path / "app/implementation.py"
    implementation.write_text("SECRET_IMPLEMENTATION = 99\n")
    (tmp_path / "run_tests.py").write_text(
        "import os, sys\n"
        "root = os.path.dirname(__file__)\n"
        "sys.path.insert(0, os.path.join(root, 'test-tools'))\n"
        "sys.path.insert(0, os.path.join(root, 'app'))\n"
    )
    test = tmp_path / "tests/test_helper.py"
    test.write_text(
        "from helper import VALUE\ndef test_value():\n    assert VALUE == 42\n"
    )
    adapter = PythonAdapter(max_measured_tests=20)
    files = adapter.find_test_files(tmp_path)
    assert helper in files and implementation not in files
    payloads = dict(adapter.test_payloads(tmp_path, files))
    assert (
        "test-tools/helper.py" in payloads and "app/implementation.py" not in payloads
    )
    command = adapter.test_command_for_files(tmp_path, files)
    # The production container owns python3; on the test host the login shell
    # otherwise resets PATH to a system Python without the test dependencies.
    command[2] = (
        f"export PATH={shlex.quote(str(Path(sys.executable).parent))}:$PATH\n"
        + command[2]
    )
    # Run the actual generated collection and measurement command, then verify
    # that restoring only the test payload still resolves the helper.
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout
    stripped = tmp_path / "stripped"
    stripped.mkdir()
    for name, text in payloads.items():
        path = stripped / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    result = subprocess.run(command, cwd=stripped, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_paths_outside_repository_are_not_inferred(tmp_path):
    (tmp_path / "run_tests.py").write_text("import sys\nsys.path.insert(0, '/tmp')\n")
    (tmp_path / "test_example.py").write_text("def test_ok(): pass\n")
    adapter = PythonAdapter()
    command = adapter.test_command_for_files(
        tmp_path, adapter.find_test_files(tmp_path)
    )
    assert command[0] == "python3"


def test_transitive_source_dependency_gets_its_own_build_environment(tmp_path):
    """A local project's no-isolation policy must not reach its dependencies."""
    wheelhouse = tmp_path / "wheelhouse"
    wheelhouse.mkdir()
    with zipfile.ZipFile(
        wheelhouse / "build_helper-1.0-py3-none-any.whl", "w"
    ) as wheel:
        wheel.writestr("build_helper.py", "VALUE = 1\n")
        wheel.writestr(
            "build_helper-1.0.dist-info/METADATA",
            "Metadata-Version: 2.1\nName: build-helper\nVersion: 1.0\n",
        )
        wheel.writestr(
            "build_helper-1.0.dist-info/WHEEL",
            "Wheel-Version: 1.0\nGenerator: regression\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        )
        wheel.writestr("build_helper-1.0.dist-info/RECORD", "")
    dependency = tmp_path / "dependency"
    dependency.mkdir()
    (dependency / "pyproject.toml").write_text(
        '[build-system]\nrequires = []\nbuild-backend = "backend"\nbackend-path = ["."]\n'
    )
    (dependency / "backend.py").write_text(
        textwrap.dedent("""\
        import pathlib, zipfile
        def get_requires_for_build_wheel(config_settings=None):
            return ["build-helper==1.0"]
        def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
            import build_helper
            assert build_helper.VALUE == 1
            name = "isolated_dependency-1.0-py3-none-any.whl"
            with zipfile.ZipFile(pathlib.Path(wheel_directory) / name, "w") as wheel:
                wheel.writestr("isolated_dependency.py", "VALUE = 42\\n")
                wheel.writestr("isolated_dependency-1.0.dist-info/METADATA", "Metadata-Version: 2.1\\nName: isolated-dependency\\nVersion: 1.0\\n")
                wheel.writestr("isolated_dependency-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\\nGenerator: regression\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n")
                wheel.writestr("isolated_dependency-1.0.dist-info/RECORD", "")
            return name
    """)
    )
    project = tmp_path / "project"
    project.mkdir()
    (project / "subject.py").write_text("VALUE = 1\n")
    (project / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["setuptools", "wheel"]\nbuild-backend = "setuptools.build_meta"\n'
        '[project]\nname = "isolation-regression-subject"\nversion = "1.0"\n'
        f'dependencies = ["isolated-dependency @ {dependency.as_uri()}"]\n'
        '[project.optional-dependencies]\nunselected = ["must-not-download-this-package"]\n'
        '[tool.setuptools]\npy-modules = ["subject"]\n'
    )
    envdir = tmp_path / "venv"
    subprocess.run(
        [sys.executable, "-m", "venv", "--system-site-packages", str(envdir)],
        check=True,
    )
    python = envdir / "bin/python"
    # ``--system-site-packages`` inherits the *base* interpreter's site, not the
    # site of the (uv-managed) virtualenv running this test, so setuptools from
    # the outer environment must be linked in explicitly. The scenario needs the
    # subject's build backend importable; only ``build_helper`` may be missing.
    outer_sites = [
        p for p in sys.path if p.endswith("site-packages") and p.startswith(sys.prefix)
    ]
    nested_site = next((envdir / "lib").glob("python*/site-packages"))
    (nested_site / "outer_venv.pth").write_text("\n".join(outer_sites) + "\n")
    env = dict(
        os.environ,
        PIP_NO_INDEX="1",
        PIP_FIND_LINKS=str(wheelhouse),
        PIP_DISABLE_PIP_VERSION_CHECK="1",
    )
    old = subprocess.run(
        [str(python), "-m", "pip", "install", "-e", ".", "--no-build-isolation"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
    )
    assert old.returncode != 0 and "build_helper" in old.stdout + old.stderr
    commands = python_contract_provision_commands(
        infer_python_install_contract(project, [])
    )
    command = commands[0] + "\n" + commands[-1]
    script = f"export PATH={shlex.quote(str(python.parent))}:$PATH\nset -e\n" + command
    repaired = subprocess.run(
        ["bash", "-lc", script], cwd=project, env=env, capture_output=True, text=True
    )
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    verified = subprocess.run(
        [
            str(python),
            "-c",
            "import isolated_dependency; assert isolated_dependency.VALUE == 42",
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    assert verified.returncode == 0, verified.stdout + verified.stderr


def test_accepted_environment_restores_after_recipe_inference_changes(
    tmp_path, monkeypatch
):
    import json

    import programgen.modes.forward.mode as mode_module
    from programgen.config import load_create_config
    from programgen.execution.runtime import runtime_fingerprint
    from programgen.execution.state import StageState
    from programgen.models import RepoEnv

    cfg = load_create_config(
        repo="owner/repo", mode="forward", no_agent=True, dry_run=True
    )
    recipe = mode_module.ForwardMode(
        cfg, StageState(tmp_path / "state"), SimpleNamespace(commit="a" * 40)
    )
    manifest = dict(
        language="python",
        runtime="python",
        version="3.10",
        source="test",
        schema_version=2,
    )
    manifest["fingerprint"] = runtime_fingerprint(manifest)
    raw = tmp_path / "raw.log"
    raw.write_text("20 passed\n")
    traces = tmp_path / "traces.json"
    traces.write_text("{}")
    validated = ["bash", "-lc", "validated-old-install-recipe"]
    command = ["python3", "-m", "pytest"]
    artifact = dict(
        schema_version=8,
        commit="a" * 40,
        runtime_manifest=manifest,
        selection_policy=mode_module._selection_policy(cfg),
        selection=dict(
            passed=True, pass_rate=1.0, coverage=0.9, measured_test_count=20
        ),
        raw_output_path=str(raw),
        coverage_traces_path=str(traces),
        test_command=command,
        provision_command=validated,
    )
    path = tmp_path / "precheck.json"
    path.write_text(json.dumps(artifact))
    env = RepoEnv(
        image_tag="pgwob/owner_repo:env",
        workdir="/workspace/repo",
        test_command=command,
        repo="owner/repo",
        commit="a" * 40,
        language="python",
        user="root",
        provision_command=validated,
        runtime_manifest=manifest,
        built=True,
    )
    adapter = PythonAdapter()
    monkeypatch.setattr(
        adapter, "provision_command", lambda repo: ["changed-new-recipe"]
    )
    monkeypatch.setattr(
        mode_module, "profile_repository", lambda *args, **kwargs: object()
    )
    buildability = SimpleNamespace(
        static=SimpleNamespace(
            repo_path=tmp_path,
            profile=object(),
            ref=SimpleNamespace(commit="a" * 40),
            runtime_manifest=manifest,
        ),
        artifacts=dict(
            _adapter=adapter, _repo_env=env, artifact=str(path), test_command=command
        ),
    )
    reference = recipe.reference_from_buildability(buildability)
    assert reference.repo_env.provision_command == validated
    assert reference.extra["selection"]["passed"]
    # Still reject a sidecar that no longer describes the accepted environment.
    buildability.artifacts.pop("_reference")
    artifact["provision_command"] = ["different-recorded-recipe"]
    path.write_text(json.dumps(artifact))
    with pytest.raises(ValueError, match="could not be restored"):
        recipe.reference_from_buildability(buildability)
