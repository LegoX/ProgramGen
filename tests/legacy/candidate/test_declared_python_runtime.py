import json

import pytest

from programgen.execution.runtime import RuntimeResolutionError, resolve_runtime
from programgen.models import ProjectProfile, RuntimeConfig


@pytest.mark.parametrize("manager", ["Pipfile", "Pipfile.lock"])
@pytest.mark.parametrize(
    "key,value,expected",
    [
        ("python_version", "3.11", "3.11"),
        ("python_full_version", "3.10.9", "3.10.9"),
    ],
)
def test_pipfile_python_requirement_is_preserved(
    tmp_path, manager, key, value, expected
):
    if manager == "Pipfile":
        (tmp_path / manager).write_text(
            "[requires]\n" + key + " = " + json.dumps(value) + "\n"
        )
    else:
        (tmp_path / manager).write_text(
            json.dumps({"_meta": {"requires": {key: value}}})
        )
    result = resolve_runtime(
        tmp_path,
        ProjectProfile(language="python"),
        RuntimeConfig(python_versions=("3.10", "3.10.9", "3.11")),
    )
    assert result["version"] == expected
    assert manager in result["source"]


@pytest.mark.parametrize("manager", ["Pipfile", "Pipfile.lock"])
def test_pipfile_cannot_fall_back_to_unsupported_python(tmp_path, manager):
    if manager == "Pipfile":
        (tmp_path / manager).write_text('[requires]\npython_version = "3.9"\n')
    else:
        (tmp_path / manager).write_text(
            json.dumps({"_meta": {"requires": {"python_version": "3.9"}}})
        )
    with pytest.raises(RuntimeResolutionError) as exc:
        resolve_runtime(tmp_path, ProjectProfile(language="python"), RuntimeConfig())
    assert exc.value.kind == "unsupported-runtime"


def test_python_version_file_and_requires_python_are_both_respected(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nrequires-python = ">=3.10,<3.12"\n'
    )
    (tmp_path / ".python-version").write_text("3.10\n")
    result = resolve_runtime(
        tmp_path,
        ProjectProfile(language="python"),
        RuntimeConfig(python_versions=("3.11", "3.10", "3.12")),
    )
    assert result["version"] == "3.10"
    (tmp_path / ".python-version").write_text("3.12\n")
    with pytest.raises(RuntimeResolutionError):
        resolve_runtime(tmp_path, ProjectProfile(language="python"), RuntimeConfig())


def test_literal_ci_matrix_prefers_demonstrated_supported_python(tmp_path):
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / ".github/workflows/tests.yml").write_text("""jobs:
  tests:
    strategy:
      matrix:
        python-version: ["3.7", "3.10"]
""")
    result = resolve_runtime(
        tmp_path,
        ProjectProfile(language="python"),
        RuntimeConfig(python_versions=("3.11", "3.10")),
    )
    assert result["version"] == "3.10"


def test_lock_python_bound_is_not_ignored(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nrequires-python = ">=3.9"\n')
    (tmp_path / "uv.lock").write_text('version = 1\nrequires-python = ">=3.9,<3.11"\n')
    result = resolve_runtime(
        tmp_path,
        ProjectProfile(language="python"),
        RuntimeConfig(python_versions=("3.11", "3.10")),
    )
    assert result["version"] == "3.10"


def test_poetry_caret_python_constraint_is_preserved(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[tool.poetry.dependencies]\npython = "^3.10"\n'
    )
    result = resolve_runtime(
        tmp_path, ProjectProfile(language="python"), RuntimeConfig()
    )
    assert result["constraint"] == ">=3.10,<4.0"


def test_old_ci_matrix_does_not_override_current_formal_python_requirement(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nrequires-python = ">=3.12"\n')
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / ".github/workflows/test.yml").write_text("""jobs:
  test:
    strategy:
      matrix:
        python-version: ["3.10", "3.11"]
""")
    result = resolve_runtime(
        tmp_path,
        ProjectProfile(language="python"),
        RuntimeConfig(python_versions=("3.12", "3.11", "3.10")),
    )
    assert result["version"] == "3.12"


@pytest.mark.parametrize("constraint", [">=3.9 <4", ">= 3.9 < 4", "^3.9, <4"])
def test_poetry_conjunction_preserves_project_and_lock_bounds(tmp_path, constraint):
    (tmp_path / "pyproject.toml").write_text(
        '[tool.poetry.dependencies]\npython = "' + constraint + '"\n'
    )
    (tmp_path / "poetry.lock").write_text(
        '[metadata]\npython-versions = ">=3.9 <3.12"\n'
    )
    result = resolve_runtime(
        tmp_path,
        ProjectProfile(language="python"),
        RuntimeConfig(python_versions=("3.12", "3.11", "3.10")),
    )
    assert result["version"] == "3.11"
    assert "<3.12" in result["constraint"]


def test_poetry_conjunction_retains_excluded_patch_version(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[tool.poetry.dependencies]\npython = "~3.10.0 !=3.10.1"\n'
    )
    result = resolve_runtime(
        tmp_path,
        ProjectProfile(language="python"),
        RuntimeConfig(python_versions=("3.10.1", "3.10.2", "3.11")),
    )
    assert result["version"] == "3.10.2"


@pytest.mark.parametrize("declaration", ["poetry-union", "uv-invalid-specifier"])
def test_unrepresentable_constraints_are_not_loosened(tmp_path, declaration):
    if declaration == "poetry-union":
        (tmp_path / "pyproject.toml").write_text(
            '[tool.poetry.dependencies]\npython = "<3.10 || >=3.12"\n'
        )
    else:
        (tmp_path / "uv.lock").write_text('version = 1\nrequires-python = ">=3.9 <4"\n')
    with pytest.raises(RuntimeResolutionError):
        resolve_runtime(tmp_path, ProjectProfile(language="python"), RuntimeConfig())
