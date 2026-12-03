import json

import pytest

from programgen.modes.forward.prerequisite_recipe import (
    lock_constraint_bootstrap,
    lock_constraints,
    recipe_provenance,
    static_nox_test_requirements,
)


def test_pipfile_dependencies_and_lock_versions_are_preserved(tmp_path):
    from packaging.requirements import Requirement

    from programgen.modes.forward.test_contracts import PythonAdapter

    (tmp_path / "Pipfile").write_text("""[[source]]
name = "pypi"
url = "https://pypi.org/simple"
verify_ssl = true
[packages]
requests = {version = ">=2", extras = ["socks"], index = "pypi"}
[dev-packages]
pytest = "<8"
""")
    lock = {
        "_meta": {"sources": [{"name": "pypi", "url": "https://pypi.org/simple"}]},
        "default": {
            "requests": {"version": "==2.31.0", "index": "pypi"},
            "colorama": {"version": "==0.4.6", "markers": "sys_platform == 'win32'"},
        },
        "develop": {"pytest": {"version": "==7.4.4"}},
    }
    (tmp_path / "Pipfile.lock").write_text(json.dumps(lock))
    (tmp_path / "module.py").write_text("VALUE=1\n")
    constraints, issues = lock_constraints(tmp_path)
    assert not issues
    assert "requests==2.31.0" in constraints and "pytest==7.4.4" in constraints
    marker = next(
        Requirement(x).marker for x in constraints if x.startswith("colorama")
    )
    assert not marker.evaluate({"sys_platform": "linux"})
    command = PythonAdapter().provision_command(tmp_path)[-1]
    assert "requests[socks]>=2" in command and "pytest<8" in command
    assert "programgen-declared-runtime-constraints.txt" in command
    assert json.loads((tmp_path / "Pipfile.lock").read_text()) == lock


def test_pipfile_vcs_dependency_is_not_silently_ignored(tmp_path):
    from programgen.modes.forward.test_contracts import PythonAdapter

    (tmp_path / "Pipfile").write_text(
        '[packages]\nexample={git="https://example.test/repo.git", ref="main"}\n'
    )
    constraints, issues = lock_constraints(tmp_path)
    assert not constraints and issues
    with pytest.raises(ValueError):
        PythonAdapter().provision_command(tmp_path)


@pytest.mark.parametrize("with_lock", [False, True])
def test_pipfile_root_project_uses_the_native_install_contract(tmp_path, with_lock):
    from programgen.modes.forward.prerequisite_recipe import (
        static_pipfile_test_requirements,
    )
    from programgen.modes.forward.python_install import (
        infer_python_install_contract,
    )
    from programgen.modes.forward.test_contracts import PythonAdapter

    (tmp_path / "setup.py").write_text(
        "from setuptools import setup\nsetup(name='sample', version='1.0', packages=['sample'])\n"
    )
    (tmp_path / "sample").mkdir()
    (tmp_path / "sample/__init__.py").write_text("VALUE=1\n")
    (tmp_path / "Pipfile").write_text("""[packages]
toml = "*"
[dev-packages]
sample = {editable = true, path = "."}
pytest = "<8"
""")
    if with_lock:
        (tmp_path / "Pipfile.lock").write_text(
            json.dumps(
                {
                    "default": {"toml": {"version": "==0.10.2"}},
                    "develop": {
                        "sample": {"editable": True, "path": "."},
                        "pytest": {"version": "==7.4.4"},
                    },
                }
            )
        )
    before = {p.name: p.read_bytes() for p in tmp_path.glob("Pipfile*")}
    requirements, issues = static_pipfile_test_requirements(tmp_path)
    assert not issues and requirements == ["toml", "pytest<8"]
    constraints, issues = lock_constraints(tmp_path)
    assert not issues
    assert constraints == (["pytest==7.4.4", "toml==0.10.2"] if with_lock else [])
    assert infer_python_install_contract(tmp_path).strategy == "editable-install"
    command = PythonAdapter().provision_command(tmp_path)[-1]
    assert command.count("pip install -e .") == 1
    assert "toml" in command and "pytest<8" in command
    assert {p.name: p.read_bytes() for p in tmp_path.glob("Pipfile*")} == before


@pytest.mark.parametrize("path", ["../other", "other", "/outside"])
def test_pipfile_other_local_projects_are_not_dropped(tmp_path, path):
    from programgen.modes.forward.prerequisite_recipe import (
        static_pipfile_test_requirements,
    )
    from programgen.modes.forward.test_contracts import PythonAdapter

    (tmp_path / "Pipfile").write_text(
        "[packages]\nother={editable=true,path=" + json.dumps(path) + "}\n"
    )
    requirements, issues = static_pipfile_test_requirements(tmp_path)
    assert not requirements and issues == ["Pipfile:other:unsupported-dependency"]
    with pytest.raises(ValueError, match="Pipfile:other:unsupported-dependency"):
        PythonAdapter().provision_command(tmp_path)


def test_pipfile_and_other_lock_require_explicit_selection(tmp_path):
    (tmp_path / "Pipfile.lock").write_text('{"default":{},"develop":{}}')
    (tmp_path / "uv.lock").write_text("version=1\n")
    assert lock_constraints(tmp_path)[1] == [
        "multiple-lock-managers-require-explicit-selection"
    ]


def test_python_requirements_filename_is_used_as_runtime_fallback(tmp_path):
    from programgen.modes.forward.test_contracts import PythonAdapter

    (tmp_path / "module.py").write_text("VALUE=1\n")
    (tmp_path / "python-requirements.txt").write_text("requests==2.31.0\n")
    command = PythonAdapter().provision_command(tmp_path)[-1]
    assert "-r python-requirements.txt" in command


@pytest.mark.parametrize(
    "constraint,allowed,excluded",
    [
        ("^0.0.1b5", ["0.0.1b5", "0.0.1b6", "0.0.1"], ["0.0.1b4", "0.0.2"]),
        ("^1.2.3rc1", ["1.2.3rc1", "1.2.3", "1.9.0"], ["1.2.2", "2.0.0"]),
        ("^0.0", ["0.0.1", "0.0.99"], ["0.1.0"]),
        ("^0", ["0.1", "0.9.9"], ["1.0.0"]),
        ("~1", ["1.0.0", "1.9.9"], ["2.0.0"]),
        ("~1.2.3b1", ["1.2.3b1", "1.2.9"], ["1.2.2", "1.3.0"]),
    ],
)
def test_poetry_ranges_preserve_prerelease_and_partial_release_bounds(
    constraint, allowed, excluded
):
    from packaging.requirements import Requirement

    from programgen.modes.forward.test_contracts import PythonAdapter

    requirement = Requirement(PythonAdapter._poetry_requirement("example", constraint))
    assert all(
        requirement.specifier.contains(version, prereleases=True) for version in allowed
    )
    assert all(
        not requirement.specifier.contains(version, prereleases=True)
        for version in excluded
    )


@pytest.mark.parametrize("manager", ["uv.lock", "poetry.lock"])
def test_conditional_lock_versions_are_selected_in_target_environment(
    tmp_path, manager
):
    from packaging.markers import default_environment
    from packaging.requirements import Requirement

    rows = []
    for version, condition in [
        ("1.0", "python_full_version < '3.11'"),
        ("2.0", "python_full_version >= '3.11'"),
    ]:
        row = f'[[package]]\nname = "sample"\nversion = "{version}"\n'
        if manager == "uv.lock":
            row += 'source = { registry = "https://pypi.org/simple" }\n'
            row += "resolution-markers = [" + json.dumps(condition) + "]\n"
        else:
            row += "markers = " + json.dumps(condition) + "\n"
        rows.append(row)
    (tmp_path / manager).write_text("\n".join(rows))
    constraints, issues = lock_constraints(tmp_path)
    assert not issues and len(constraints) == 2
    for python, expected in [
        ("3.10.9", "==1.0"),
        ("3.11.8", "==2.0"),
        ("3.12.0", "==2.0"),
    ]:
        environment = dict(
            default_environment(),
            python_full_version=python,
            python_version=".".join(python.split(".")[:2]),
        )
        active = [
            str(requirement.specifier)
            for requirement in map(Requirement, constraints)
            if requirement.marker.evaluate(environment)
        ]
        assert active == [expected]


def test_uv_resolution_markers_preserve_disjunction(tmp_path):
    from packaging.requirements import Requirement

    (tmp_path / "uv.lock").write_text("""[[package]]
name = "sample"
version = "2.0"
source = { registry = "https://pypi.org/simple" }
resolution-markers = ["python_full_version == '3.11.*'", "python_full_version >= '3.12'"]
""")
    constraints, issues = lock_constraints(tmp_path)
    assert not issues
    marker = Requirement(constraints[0]).marker
    assert not marker.evaluate({"python_full_version": "3.10.9"})
    assert marker.evaluate({"python_full_version": "3.11.8"})
    assert marker.evaluate({"python_full_version": "3.12.0"})


def test_extra_conditioned_locks_are_not_silently_unpinned(tmp_path):
    (tmp_path / "poetry.lock").write_text("""[[package]]
name = "sample"
version = "2.0"
markers = "extra == 'special'"
""")
    constraints, issues = lock_constraints(tmp_path)
    assert constraints == [] and issues == ["sample:unsupported-lock-marker"]


def test_poetry_omitted_group_marker_preserves_unconditional_pin(tmp_path):
    (tmp_path / "poetry.lock").write_text("""[[package]]
name = "colorama"
version = "0.4.6"
groups = ["main", "test"]
markers = { test = "sys_platform == 'win32'" }
""")
    constraints, issues = lock_constraints(tmp_path)
    assert constraints == ["colorama==0.4.6"] and issues == []


def test_poetry_group_marker_union_keeps_all_environment_predicates(tmp_path):
    from packaging.requirements import Requirement

    (tmp_path / "poetry.lock").write_text("""[[package]]
name = "sample"
version = "1.0"
groups = ["main", "test"]
markers = { main = "sys_platform == 'linux'", test = "sys_platform == 'win32'" }
""")
    constraints, issues = lock_constraints(tmp_path)
    assert not issues
    marker = Requirement(constraints[0]).marker
    assert marker.evaluate({"sys_platform": "linux"})
    assert marker.evaluate({"sys_platform": "win32"})
    assert not marker.evaluate({"sys_platform": "darwin"})


def test_nox_reads_literal_test_requirements_without_executing_configuration(tmp_path):
    (tmp_path / "noxfile.py").write_text("""raise RuntimeError("must not execute")
@nox.session(python=["3.10", "3.11"])
def tests(session):
    session.install("pytest<8", "pytest-mock", ".")
    session.install(*unknown_dependencies)
@nox.session
def lint(session):
    session.install("ruff")
""")
    specs, issues = static_nox_test_requirements(tmp_path)
    assert specs == ["pytest<8", "pytest-mock"]
    assert len(issues) == 1 and "dynamic-install" in issues[0]


def test_lock_constraints_pin_runtime_dependencies_without_installing_unused_packages(
    tmp_path,
):
    (tmp_path / "uv.lock").write_text("""version = 1
[[package]]
name = "my-project"
version = "0.1"
source = { editable = "." }
[[package]]
name = "numpy"
version = "1.26.4"
source = { registry = "https://pypi.org/simple" }
""")
    constraints, issues = lock_constraints(tmp_path)
    assert constraints == ["numpy==1.26.4"] and issues == []
    command, _ = lock_constraint_bootstrap(tmp_path)
    assert "PROGRAMGEN_RUNTIME_CONSTRAINT=" in command
    assert "export PIP_CONSTRAINT=" not in command
    assert "pip install" not in command


@pytest.mark.parametrize("version", ["79.0.1", "82.0.1"])
def test_project_lock_controls_setuptools_bootstrap_before_local_install(
    tmp_path, version
):
    from programgen.modes.forward.test_contracts import PythonAdapter

    (tmp_path / "pyproject.toml").write_text("""[build-system]
requires = ["setuptools"]
build-backend = "setuptools.build_meta"
[project]
name = "locked-example"
version = "0.1"
""")
    (tmp_path / "test_example.py").write_text("def test_example(): assert True\n")
    (tmp_path / "uv.lock").write_text(
        '''version = 1
[[package]]
name = "setuptools"
version = "'''
        + version
        + """"
source = { registry = "https://pypi.org/simple" }
"""
    )
    command = PythonAdapter().provision_command(tmp_path)[-1]
    bootstrap = (
        "programgen_pip_install python3 -m pip install -U pip setuptools=="
        + version
        + " wheel"
    )
    assert bootstrap in command
    assert "setuptools<82" not in command
    assert command.index("export PROGRAMGEN_RUNTIME_CONSTRAINT=") < command.index(
        bootstrap
    )
    assert command.index(bootstrap) < command.index("pip install -e .")


def test_conditional_lock_versions_are_reported_instead_of_guessed(tmp_path):
    (tmp_path / "poetry.lock").write_text("""[[package]]
name = "numpy"
version = "1.26.4"
[[package]]
name = "numpy"
version = "2.0.0"
""")
    constraints, issues = lock_constraints(tmp_path)
    assert constraints == [] and issues == ["numpy:conditional-lock-versions"]


def test_recipe_digest_covers_declarations_runtime_and_repaired_commands(tmp_path):
    (tmp_path / "requirements.txt").write_text("pytest==7.4.4\n")
    kwargs = dict(provision=["bash", "-lc", "unchanged"], runtime={"version": "3.11"})
    first = recipe_provenance(tmp_path, **kwargs)
    (tmp_path / "requirements.txt").write_text("pytest==8.0.0\n")
    second = recipe_provenance(tmp_path, **kwargs)
    assert first["sha256"] != second["sha256"]
    assert (
        first["declarations"]["requirements.txt"]
        != second["declarations"]["requirements.txt"]
    )
    assert json.loads(json.dumps(first)) == first


def test_ci_reads_test_requirements_and_constraints_but_never_shell_code(tmp_path):
    from programgen.modes.forward.prerequisite_recipe import (
        static_ci_test_requirements,
    )

    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / "custom-tests.txt").write_text("pytest-mock==3.14.0\n")
    (tmp_path / "pins.txt").write_text("pytest<9\n")
    (tmp_path / ".github/workflows/test.yml").write_text("""jobs:
  tests:
    runs-on: ubuntu-latest
    steps:
      - run: python -m pip install -r custom-tests.txt -c pins.txt 'pytest-timeout>=2'
      - run: pip install $(execute-this)
      - run: pytest
  windows-tests:
    runs-on: windows-latest
    steps:
      - run: pip install pywin32
""")
    result = static_ci_test_requirements(tmp_path)
    assert result["requirements"] == ["pytest-timeout>=2"]
    assert result["requirement_files"] == ["custom-tests.txt"]
    assert result["constraint_files"] == ["pins.txt"]
    assert len(result["issues"]) == 1
