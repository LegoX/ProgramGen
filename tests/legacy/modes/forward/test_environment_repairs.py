import ast
import shlex

from programgen.modes.forward.env import (
    append_environment_repair,
    plan_environment_repair,
)


def test_known_missing_helpers_and_libraries_are_bounded(tmp_path):
    selection = dict(
        passed=False,
        failure_kind="test_collection_failed",
        raw_output="ModuleNotFoundError: No module named 'joblib'\n"
        "ImportError: libXrender.so.1: cannot open shared object file: No such file or directory",
    )
    repair = plan_environment_repair(tmp_path, selection)
    assert repair["python"] == ["joblib"] and repair["system"] == ["libxrender1"]
    assert not plan_environment_repair(tmp_path, selection, ["joblib", "libxrender1"])


def test_unknown_or_local_imports_and_package_api_mismatch_are_not_installed(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/joblib.py").write_text("")
    text = "\n".join(
        "ModuleNotFoundError: No module named '" + name + "'"
        for name in ["joblib", "private_credentials_helper", "marshmallow.base"]
    )
    assert not plan_environment_repair(
        tmp_path,
        dict(passed=False, failure_kind="test_environment_failed", raw_output=text),
    )


def test_quality_failures_are_never_environment_repaired(tmp_path):
    assert not plan_environment_repair(
        tmp_path,
        dict(
            passed=False,
            failure_kind="measured-test-count-below-threshold",
            raw_output="ModuleNotFoundError: No module named 'joblib'",
        ),
    )


def test_repair_recipe_preserves_original_and_pins_installed_versions():
    original = ["bash", "-lc", "set -e\noriginal-provision"]
    result = append_environment_repair(
        original, dict(python=["joblib"], system=["libxrender1"])
    )
    assert result[2].startswith(original[2] + "\n")
    assert "libxrender1" in result[2]
    code = shlex.split(result[2].splitlines()[-1])[-1]
    ast.parse(code)
    assert "constraints.txt" in code and '"-c",str(path)' in code
