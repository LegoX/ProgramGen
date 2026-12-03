from programgen.modes.forward.test_contracts import PythonAdapter


def test_setup_tests_require_and_named_extras_without_executing_setup(tmp_path):
    marker = tmp_path / "must-not-exist"
    (tmp_path / "setup.py").write_text(
        "from setuptools import setup\n"
        f"open({str(marker)!r}, 'w').write('executed')\n"
        "BASE = ['pytest-mock']\nTESTS = BASE + ['joblib']\n"
        "EXTRAS = {'tests': TESTS, 'docs': ['sphinx']}\n"
        "setup(name='sample', tests_require=['chai'], extras_require=EXTRAS)\n"
    )
    dependencies = PythonAdapter._setup_py_test_dependencies(tmp_path)
    assert set(dependencies) == {"chai", "pytest-mock", "joblib"}
    assert not marker.exists()


def test_setup_cfg_tests_require_without_extras(tmp_path):
    (tmp_path / "setup.cfg").write_text(
        "[options]\ntests_require =\n pytest-mock\n hypothesis\n"
    )
    assert PythonAdapter._setup_cfg_test_dependencies(tmp_path) == [
        "pytest-mock",
        "hypothesis",
    ]


def test_string_extra_and_dynamic_calls(tmp_path):
    (tmp_path / "setup.py").write_text(
        "setup(extras_require={'tests': 'pytest-mock\\nhypothesis'})\n"
        "setup(tests_require=load_secret())\n"
    )
    assert PythonAdapter._setup_py_test_dependencies(tmp_path) == [
        "pytest-mock",
        "hypothesis",
    ]


def test_system_packages_follow_declared_python_dependencies(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[build-system]\nrequires=["setuptools"]\nbuild-backend="setuptools.build_meta"\n'
        '[project]\nname="sample"\nversion="1.0"\ndependencies=["psycopg2", "systemd-python"]\n'
    )
    command = PythonAdapter().provision_command(tmp_path)[2]
    assert "libpq-dev" in command and "libsystemd-dev" in command
    assert "nodejs" not in command
