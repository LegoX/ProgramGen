from programgen.modes.forward.env import (
    append_environment_repair,
    plan_environment_repair,
)


def test_native_provision_repair_runs_before_failing_install(tmp_path):
    selection = dict(
        passed=False,
        mode="environment-build",
        failure_kind="environment_build_failed",
        raw_output="fatal error: zlib.h: No such file or directory",
    )
    repair = plan_environment_repair(tmp_path, selection)
    assert repair["system"] == ["zlib1g-dev"]
    command = append_environment_repair(
        ["bash", "-lc", "set -e\noriginal-install"], repair
    )
    assert command[2].index("apt-get install") < command[2].index("original-install")
    assert not plan_environment_repair(tmp_path, selection, repair["system"])


def test_numpy_c_api_repair_requires_isolated_numpy2_evidence(tmp_path):
    message = "error: PyArray_Descr has no member named elsize"
    selection = dict(
        passed=False,
        mode="environment-build",
        failure_kind="environment_build_failed",
        raw_output=message,
    )
    assert not plan_environment_repair(tmp_path, selection)
    selection["raw_output"] += (
        "\n-I/tmp/pip-build-env-x/overlay/site-packages/numpy/_core/include"
    )
    repair = plan_environment_repair(tmp_path, selection)
    assert repair["build_constraints"] == ["numpy<2"]
    assert repair["runtime_constraints"] == ["numpy<2"]
    assert repair["python"] == [] and repair["system"] == []
    assert not plan_environment_repair(tmp_path, selection, ["numpy<2"])


def test_two_repair_rounds_preserve_all_build_and_runtime_constraints(tmp_path):
    import json
    import shlex
    import subprocess

    probe = (
        "import os,json; from pathlib import Path; "
        "print(json.dumps({key:Path(os.environ[key]).read_text().splitlines() "
        'for key in ("PROGRAMGEN_BUILD_CONSTRAINT", "PROGRAMGEN_RUNTIME_REPAIR_CONSTRAINT")}))'
    )
    script = ["bash", "-lc", "python3 -c " + shlex.quote(probe)]
    for build, runtime in [(["setuptools<81"], []), (["numpy<2"], ["numpy<2"])]:
        script = append_environment_repair(
            script,
            dict(
                phase="provision",
                python=[],
                system=[],
                build_constraints=build,
                runtime_constraints=runtime,
            ),
        )
    body = script[2].replace("/tmp/programgen-", str(tmp_path / "programgen-"))
    result = subprocess.run(
        ["bash", "-c", body], text=True, capture_output=True, check=True
    )
    data = json.loads(result.stdout)
    assert set(data["PROGRAMGEN_BUILD_CONSTRAINT"]) == {"setuptools<81", "numpy<2"}
    assert data["PROGRAMGEN_RUNTIME_REPAIR_CONSTRAINT"] == ["numpy<2"]


def test_isolated_build_tool_constraint_requires_isolated_evidence(tmp_path):
    selection = dict(
        passed=False,
        mode="environment-build",
        failure_kind="environment_build_failed",
        raw_output="ModuleNotFoundError: No module named 'pkg_resources'",
    )
    assert not plan_environment_repair(tmp_path, selection)
    selection["raw_output"] = (
        "/tmp/pip-build-env-abcdef/overlay/site-packages\n" + selection["raw_output"]
    )
    repair = plan_environment_repair(tmp_path, selection)
    assert repair["build_constraints"] == ["setuptools<81"]
    assert repair["python"] == []
    command = append_environment_repair(["bash", "-lc", "original-install"], repair)[2]
    assert "PROGRAMGEN_BUILD_CONSTRAINT=" in command
    assert "PIP_CONSTRAINT=" not in command


def test_nested_local_and_generated_extension_modules_are_not_downloaded(tmp_path):
    nested = tmp_path / "python" / "package"
    nested.mkdir(parents=True)
    (nested / "yaml.pyx").write_text("")
    selection = dict(
        passed=False,
        failure_kind="test_collection_failed",
        raw_output="ModuleNotFoundError: No module named 'yaml'",
    )
    assert not plan_environment_repair(tmp_path, selection)


def test_unavailable_version_is_not_relaxed(tmp_path):
    assert not plan_environment_repair(
        tmp_path,
        dict(
            passed=False,
            failure_kind="environment_build_failed",
            raw_output="No matching distribution found for numpy==0.0.0",
        ),
    )


def test_repository_fixture_is_not_replaced_by_a_third_party_plugin(tmp_path):
    (tmp_path / "conftest.py").write_text(
        "@pytest.fixture\ndef mocker():\n    return CustomMocker()\n"
    )
    assert not plan_environment_repair(
        tmp_path,
        dict(
            passed=False,
            failure_kind="test_collection_failed",
            raw_output="fixture 'mocker' not found",
        ),
    )


def test_known_plugin_options_are_repaired_without_changing_test_arguments(tmp_path):
    repair = plan_environment_repair(
        tmp_path,
        dict(
            passed=False,
            failure_kind="pytest_invocation_failed",
            raw_output="pytest: error: unrecognized arguments: --timeout=30 --cov-report=xml",
        ),
    )
    assert repair["python"] == ["pytest-cov", "pytest-timeout"]
