from pathlib import Path

from programgen.modes.forward.env import plan_environment_repair
from programgen.modes.forward.prerequisite_recipe import (
    static_ci_pytest_paths,
    static_ci_test_requirements,
    static_make_test_requirements,
)
from programgen.modes.forward.python_install import infer_python_install_contract
from programgen.modes.forward.test_contracts import PythonAdapter


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_ci_editable_extras_are_preserved_with_separate_test_requirements(tmp_path):
    write(
        tmp_path / ".github/workflows/tests.yml",
        """jobs:
  test:
    steps:
      - run: pip install --editable ".[http-test]" --no-deps pytest
      - run: pytest tests/
""",
    )
    result = static_ci_test_requirements(tmp_path)
    assert result["extras"] == ["http-test"]
    assert result["requirements"] == ["pytest"]
    assert result["issues"] == []
    write(tmp_path / "setup.py", 'from setuptools import setup\nsetup(name="pkg")\n')
    assert "http-test" in PythonAdapter().provision_command(tmp_path)[2]


def test_ci_outside_editable_target_is_not_substituted_with_index_package(tmp_path):
    write(
        tmp_path / ".github/workflows/tests.yml",
        """jobs:
  test:
    steps:
      - run: pip install -e ../unrelated
""",
    )
    result = static_ci_test_requirements(tmp_path)
    assert not result["requirements"] and result["issues"]


def test_make_test_dependencies_keep_bounds_and_ignore_docs(tmp_path):
    write(
        tmp_path / "Makefile",
        "PYDEPS_COMMON += 'pytest>=7,<8' \\\n 'bddcli>=2.10.3,<3'\nPYDEPS_TEST += requests\nPYDEPS_DOC += sphinx\n",
    )
    result = static_make_test_requirements(tmp_path)
    assert result == {
        "requirements": ["pytest>=7,<8", "bddcli>=2.10.3,<3", "requests"],
        "issues": [],
    }
    script = PythonAdapter().provision_command(tmp_path)[2]
    assert "bddcli>=2.10.3,<3" in script


def test_make_expansion_is_not_executed_or_guessed(tmp_path):
    marker = tmp_path / "should-not-exist"
    write(tmp_path / "Makefile", f"PYDEPS_TEST = $(shell touch {marker})\n")
    result = static_make_test_requirements(tmp_path)
    assert result["issues"] and not result["requirements"]
    assert not marker.exists()


def test_nonpackage_poetry_keeps_runtime_dependencies_without_editable_install(
    tmp_path,
):
    write(
        tmp_path / "pyproject.toml",
        """[tool.poetry]
package-mode = false
[tool.poetry.dependencies]
python = ">=3.10"
aiohttp = "^3.9"
[build-system]
requires = ["poetry-core>=1.2"]
build-backend = "poetry.core.masonry.api"
""",
    )
    contract = infer_python_install_contract(tmp_path)
    assert contract.valid and contract.strategy == "source-roots"
    assert contract.project_dependencies == ("aiohttp>=3.9,<4.0.0",)
    script = PythonAdapter().provision_command(tmp_path)[2]
    assert "aiohttp>=3.9,<4.0.0" in script and "install -e" not in script


def test_dependency_string_is_not_evidence_of_a_local_module(tmp_path):
    write(
        tmp_path / "setup.py",
        'from setuptools import setup\nsetup(name="example", install_requires=["requests"])\n',
    )
    result = plan_environment_repair(
        tmp_path,
        {
            "passed": False,
            "failure_kind": "test_environment_failed",
            "raw_output": "ModuleNotFoundError: No module named 'requests'",
        },
    )
    assert result["python"] == ["requests"]


def test_generated_extension_still_protects_local_module(tmp_path):
    write(
        tmp_path / "setup.py",
        'from setuptools import setup, Extension\nmodule = "yaml.parser"\nsetup(name="example", ext_modules=[Extension(module, ["generated.c"])])\n',
    )
    assert not plan_environment_repair(
        tmp_path,
        {
            "passed": False,
            "failure_kind": "test_environment_failed",
            "raw_output": "ModuleNotFoundError: No module named 'yaml'",
        },
    )


def test_ci_declared_test_root_does_not_collect_unrelated_cli_program(tmp_path):
    test = tmp_path / "tests/test_api.py"
    command = tmp_path / "models/recommend_test.py"
    write(test, "def test_api(): assert True\n")
    write(command, "import argparse\nargparse.ArgumentParser().parse_args()\n")
    write(
        tmp_path / ".github/workflows/tests.yml",
        """jobs:
  test:
    steps:
      - run: pytest tests/ -v
""",
    )
    assert static_ci_pytest_paths(tmp_path) == ("tests",)
    assert PythonAdapter().runnable_test_files(tmp_path, [test, command]) == [test]


def test_unknown_ci_command_does_not_narrow_test_discovery(tmp_path):
    write(tmp_path / "tests/test_api.py", "def test_api(): assert True\n")
    write(
        tmp_path / ".github/workflows/tests.yml",
        """jobs:
  test:
    steps:
      - run: pytest tests/
      - run: pip install package && pytest
""",
    )
    assert static_ci_pytest_paths(tmp_path) == ()


def test_native_header_and_library_repairs_remain_evidence_scoped(tmp_path):
    result = plan_environment_repair(
        tmp_path,
        {
            "passed": False,
            "failure_kind": "environment_build_failed",
            "raw_output": "fatal error: portaudio.h: No such file or directory\n"
            "fatal error: libxml/xmlreader.h: No such file or directory",
        },
    )
    assert result["system"] == ["libxml2-dev", "portaudio19-dev"]
    assert not plan_environment_repair(
        tmp_path,
        {
            "passed": False,
            "failure_kind": "test_environment_failed",
            "raw_output": "ModuleNotFoundError: No module named 'jax.config'",
        },
    )
