from pathlib import Path

from programgen.modes.forward.prerequisite_recipe import (
    static_ci_test_requirements,
)
from programgen.modes.forward.test_contracts import PythonAdapter


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_poetry_all_extras_preserves_named_extras_and_default_groups(tmp_path):
    write(
        tmp_path,
        "pyproject.toml",
        """[tool.poetry]
name = "example"
version = "1.0"
[tool.poetry.dependencies]
python = ">=3.10"
network-helper = {version = "<3", optional = true}
[tool.poetry.extras]
network = ["network-helper"]
[tool.poetry.group.tests.dependencies]
pytest = "<9"
[tool.poetry.group.docs]
optional = true
[tool.poetry.group.docs.dependencies]
sphinx = "*"
[build-system]
requires = ["poetry-core"]
build-backend = "poetry.core.masonry.api"
""",
    )
    write(
        tmp_path,
        ".github/workflows/ci.yml",
        """jobs:
  build-and-test:
    steps:
      - run: poetry install --all-extras
      - run: make tests
""",
    )
    result = static_ci_test_requirements(tmp_path)
    assert result["extras"] == ["network"]
    assert result["groups"] == ["tests"]
    assert not result["issues"]
    command = PythonAdapter().provision_command(tmp_path)[2]
    assert "network" in command and "pytest<9" in command
    assert "sphinx" not in command


def test_poetry_dynamic_extra_is_not_interpreted(tmp_path):
    write(tmp_path, "pyproject.toml", '[tool.poetry.extras]\nnetwork = ["helper"]\n')
    write(
        tmp_path,
        ".github/workflows/ci.yml",
        """jobs:
  test:
    steps:
      - run: poetry install --extras "$WHICH_EXTRA"
""",
    )
    result = static_ci_test_requirements(tmp_path)
    assert result["extras"] == [] and result["issues"]


def test_requirements_file_is_not_overridden_by_unconditional_dev_extra(tmp_path):
    write(
        tmp_path,
        "pyproject.toml",
        """[project]
name = "example"
version = "1.0"
[project.optional-dependencies]
dev = ["documentation-tool", "pytest"]
[dependency-groups]
dev = ["another-doc-tool"]
[build-system]
requires = ["setuptools"]
build-backend = "setuptools.build_meta"
""",
    )
    write(
        tmp_path,
        "requirements-dev.txt",
        'pytest\ndocumentation-tool; python_version >= "3.11"\n',
    )
    command = PythonAdapter().provision_command(tmp_path)[2]
    assert "-r requirements-dev.txt" in command
    assert "documentation-tool" not in command
    assert "another-doc-tool" not in command


def test_explicit_extra_still_applies_alongside_requirements_file(tmp_path):
    write(
        tmp_path,
        "pyproject.toml",
        """[project]
name = "example"
version = "1.0"
[project.optional-dependencies]
network = ["network-helper<3"]
dev = ["documentation-tool"]
[build-system]
requires = ["setuptools"]
build-backend = "setuptools.build_meta"
""",
    )
    write(tmp_path, "requirements-test.txt", "pytest\n")
    write(
        tmp_path,
        ".github/workflows/test.yml",
        """jobs:
  test:
    steps:
      - run: pip install -e ".[network]" -r requirements-test.txt
      - run: pytest
""",
    )
    command = PythonAdapter().provision_command(tmp_path)[2]
    assert "network-helper<3" in command
    assert "documentation-tool" not in command


def test_conventional_extra_remains_fallback_when_no_test_install_is_declared(tmp_path):
    write(
        tmp_path,
        "setup.py",
        'from setuptools import setup\nsetup(name="example", extras_require={"dev": ["helper<3"]})\n',
    )
    assert "helper<3" in PythonAdapter().provision_command(tmp_path)[2]


def test_empty_extra_selection_does_not_reenable_setup_cfg_or_setup_py_defaults(
    tmp_path,
):
    write(
        tmp_path,
        "setup.py",
        'from setuptools import setup\nsetup(name="example", extras_require={"dev": ["helper<3"]})\n',
    )
    write(tmp_path, "setup.cfg", "[options.extras_require]\ndev = helper2<4\n")
    write(tmp_path, "requirements-test.txt", "pytest\n")
    command = PythonAdapter().provision_command(tmp_path)[2]
    assert "helper<3" not in command and "helper2<4" not in command
