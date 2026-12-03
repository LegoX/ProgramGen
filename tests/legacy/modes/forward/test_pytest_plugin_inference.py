from pathlib import Path
import os
import subprocess
import sys

import pytest

from programgen.modes.forward.python_dependencies import (
    _declared_system_packages_for,
    _pip_install_with_fallback,
    pytest_plugin_requirements,
)
from programgen.modes.forward.test_contracts import PythonAdapter


def write(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_plugins_are_inferred_from_addopts_conftest_imports_and_fixtures(tmp_path):
    write(
        tmp_path,
        "pyproject.toml",
        '[tool.pytest.ini_options]\naddopts = "--cov=example -p no:cacheprovider"\n',
    )
    write(tmp_path, "tests/conftest.py", 'pytest_plugins = ["pytest_asyncio"]\n')
    write(
        tmp_path,
        "tests/test_a.py",
        "import hypothesis\n\nasync def test_a(mocker, settings):\n    assert mocker\n\n"
        "def test_b(benchmark):\n    pass\n",
    )
    found = pytest_plugin_requirements(tmp_path, [tmp_path / "tests/test_a.py"])
    assert {
        "pytest-cov",
        "pytest-asyncio",
        "pytest-mock",
        "hypothesis",
        "pytest-benchmark",
    } <= set(found)
    assert "pytest-django" not in found  # bare `settings` fixture is not evidence


def test_async_tests_default_to_pytest_asyncio_unless_a_framework_is_declared(tmp_path):
    write(tmp_path, "tests/test_a.py", "async def test_a():\n    pass\n")
    assert pytest_plugin_requirements(tmp_path, [tmp_path / "tests/test_a.py"]) == [
        "pytest-asyncio"
    ]
    write(
        tmp_path,
        "tests/test_a.py",
        "import pytest\n@pytest.mark.anyio\nasync def test_a():\n    pass\n",
    )
    assert pytest_plugin_requirements(tmp_path, [tmp_path / "tests/test_a.py"]) == [
        "anyio"
    ]


def test_django_needs_django_evidence(tmp_path):
    write(
        tmp_path,
        "setup.cfg",
        "[tool:pytest]\nDJANGO_SETTINGS_MODULE = example.settings\n",
    )
    write(tmp_path, "tests/test_a.py", "def test_a(client):\n    pass\n")
    assert "pytest-django" in pytest_plugin_requirements(
        tmp_path, [tmp_path / "tests/test_a.py"]
    )


def test_local_cli_plugin_retains_its_session_fixture(tmp_path):
    # benchopt registers its own benchmark fixture via `-p`, not conftest.py.
    write(tmp_path, "pyproject.toml", '[tool.pytest.ini_options]\naddopts = "-p localpkg.fixtures --benchmark=sample"\n')
    write(tmp_path, "localpkg/__init__.py", "")
    write(tmp_path, "localpkg/fixtures.py", '''from pytest import fixture as resource
def pytest_addoption(parser):
    parser.addoption('--benchmark')
@resource(scope='session', name='benchmark')
def local_benchmark():
    return {'kind': 'repository'}
@resource(scope='session')
def test_environment(benchmark):
    return benchmark['kind']
''')
    write(tmp_path, "tests/test_a.py", '''def test_benchmark(benchmark, test_environment):
    assert benchmark == {'kind': 'repository'}
    assert test_environment == 'repository'
''')
    assert "pytest-benchmark" not in pytest_plugin_requirements(tmp_path, [tmp_path / "tests/test_a.py"])
    process = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests"], cwd=tmp_path,
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTHONPATH": str(tmp_path)},
        capture_output=True, text=True,
    )
    assert process.returncode == 0, process.stdout + process.stderr


@pytest.mark.parametrize("registration", [
    "from helpers import mocker\n",
    "pytest_plugins = ['helpers']\n",
])
def test_local_imported_fixtures_do_not_install_external_plugins(tmp_path, registration):
    write(tmp_path, "conftest.py", registration)
    write(tmp_path, "helpers.py", "import pytest as pt\n@pt.fixture\ndef mocker():\n    return object()\n")
    write(tmp_path, "tests/test_a.py", "def test_a(mocker):\n    assert mocker\n")
    assert "pytest-mock" not in pytest_plugin_requirements(tmp_path, [tmp_path / "tests/test_a.py"])


def test_nested_fixture_does_not_hide_dependency_in_another_suite(tmp_path):
    write(tmp_path, "tests/local/conftest.py", "import pytest\n@pytest.fixture\ndef mocker():\n    return object()\n")
    write(tmp_path, "tests/external/test_a.py", "def test_a(mocker):\n    assert mocker\n")
    assert "pytest-mock" in pytest_plugin_requirements(tmp_path, [tmp_path / "tests/external/test_a.py"])


@pytest.mark.parametrize("evidence", [
    'import pytest_benchmark\n',
    'pytest_plugins = ["pytest_benchmark.plugin"]\n',
])
def test_explicit_external_plugin_evidence_survives_local_name_collision(tmp_path, evidence):
    write(tmp_path, "conftest.py", evidence + "import pytest\n@pytest.fixture\ndef benchmark():\n    return 1\n")
    write(tmp_path, "tests/test_a.py", "def test_a(benchmark):\n    assert benchmark\n")
    assert "pytest-benchmark" in pytest_plugin_requirements(tmp_path, [tmp_path / "tests/test_a.py"])


def test_provision_command_installs_plugins_and_degrades_to_per_item(tmp_path):
    write(
        tmp_path,
        "pyproject.toml",
        """[project]
name = "example"
version = "1.0"
[tool.pytest.ini_options]
addopts = "--cov=example"
[build-system]
requires = ["setuptools"]
build-backend = "setuptools.build_meta"
""",
    )
    write(tmp_path, "example/__init__.py", "")
    write(tmp_path, "tests/test_a.py", "async def test_a(mocker):\n    assert mocker\n")
    write(tmp_path, "requirements-test.txt", "pytest-timeout\n")
    script = PythonAdapter().provision_command(tmp_path)[2]
    for spec in ("pytest-cov", "pytest-asyncio", "pytest-mock"):
        assert spec in script
    assert "[programgen] skipped test requirement" in script
    assert "batch test requirement file install failed" in script


def test_per_item_fallback_shape():
    command = _pip_install_with_fallback(
        " -c c.txt",
        ["'a>=1'", "b"],
        label="test requirement",
        batch="python3 -m pip install -c c.txt 'a>=1' b",
    )
    assert command.startswith("python3 -m pip install -c c.txt 'a>=1' b || {")
    assert "for programgen_item in 'a>=1' b; do" in command
    assert "python3 -m pip install -c c.txt $programgen_item" in command


def test_system_packages_follow_canonical_requirement_names(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        "Pillow>=9\nlxml==4.9.3 ; python_version < '3.12'\n# psycopg2\n"
    )
    table = PythonAdapter._SYSTEM_REQUIREMENT_PACKAGES
    packages = _declared_system_packages_for(
        tmp_path, ["requirements.txt"], ["python_ldap"], table=table
    )
    assert {"libjpeg-dev", "libxml2-dev", "libxslt1-dev", "libldap2-dev"} <= set(
        packages
    )
    assert "libpq-dev" not in packages
