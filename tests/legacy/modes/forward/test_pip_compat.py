from types import SimpleNamespace

from programgen.modes.forward.python_dependencies import (
    INSTALLER_SOURCE,
    wrap_pip_commands,
)


def test_legacy_metadata_retry_keeps_requirements_unchanged():
    namespace = {"__name__": "fixture"}
    exec(INSTALLER_SOURCE, namespace)
    seen = []
    command = ["python3", "-m", "pip", "install", "-r", "requirements/test.txt"]

    def run(argv, **kwargs):
        seen.append(list(argv))
        if len(seen) == 1:
            return SimpleNamespace(
                returncode=1,
                stdout="invalid metadata\nPlease use pip<24.1 if you need to use this version.",
            )
        return SimpleNamespace(returncode=0, stdout="")

    assert namespace["install"](command, run) == 0
    assert len(seen) == 3 and seen[0] == seen[2] == command
    assert seen[1][-1] == "pip<24.1"


def test_missing_distribution_does_not_relax_pins_or_retry():
    namespace = {"__name__": "fixture"}
    exec(INSTALLER_SOURCE, namespace)
    seen = []

    def run(argv, **kwargs):
        seen.append(argv)
        return SimpleNamespace(
            returncode=1, stdout="No matching distribution found for sample==999"
        )

    assert (
        namespace["install"](["python3", "-m", "pip", "install", "sample==999"], run)
        == 1
    )
    assert len(seen) == 1


def test_wrapping_embedded_install_commands_is_idempotent():
    command = "(\npython3 -m pip install -e .\n)"
    wrapped = wrap_pip_commands(command)
    assert wrap_pip_commands(wrapped) == wrapped


def test_isolation_constraint_does_not_change_nonisolated_project_install(monkeypatch):
    monkeypatch.setenv("PROGRAMGEN_BUILD_CONSTRAINT", "/tmp/build-constraints.txt")
    namespace = {"__name__": "fixture"}
    exec(INSTALLER_SOURCE, namespace)
    command = ["python3", "-m", "pip", "install", "--no-build-isolation", "-e", "."]
    seen = []

    def run(argv, **kwargs):
        seen.append(argv)
        return SimpleNamespace(returncode=0, stdout="")

    assert namespace["install"](command, run) == 0
    assert seen == [command]


def test_runtime_lock_is_passed_only_to_target_install(monkeypatch):
    monkeypatch.setenv("PROGRAMGEN_BUILD_CONSTRAINT", "/tmp/build-constraints.txt")
    monkeypatch.setenv("PROGRAMGEN_RUNTIME_CONSTRAINT", "/tmp/runtime-constraints.txt")
    namespace = {"__name__": "fixture"}
    exec(INSTALLER_SOURCE, namespace)
    seen = []

    def run(argv, **kwargs):
        seen.append(argv)
        return SimpleNamespace(returncode=0, stdout="")

    assert (
        namespace["install"](["python3", "-m", "pip", "install", "some-package"], run)
        == 0
    )
    assert len(seen) == 3
    assert seen[1][-1] == "pip==25.3"
    assert "/tmp/runtime-constraints.txt" not in seen[1]
    assert seen[2][-3:] == ["some-package", "-c", "/tmp/runtime-constraints.txt"]
    assert "--build-constraint" in seen[2]


def test_repair_constraint_is_added_alongside_authoritative_lock(monkeypatch, tmp_path):
    declared = tmp_path / "declared.txt"
    repair = tmp_path / "repair.txt"
    declared.write_text("numpy==2.2.6\n")
    repair.write_text("numpy<2\n")
    monkeypatch.setenv("PROGRAMGEN_RUNTIME_CONSTRAINT", str(declared))
    monkeypatch.setenv("PROGRAMGEN_RUNTIME_REPAIR_CONSTRAINT", str(repair))
    monkeypatch.delenv("PROGRAMGEN_BUILD_CONSTRAINT", raising=False)
    namespace = {"__name__": "fixture"}
    exec(INSTALLER_SOURCE, namespace)
    seen = []

    def run(argv, **kwargs):
        seen.append(argv)
        return SimpleNamespace(
            returncode=1, stdout="ResolutionImpossible: incompatible constraints"
        )

    assert (
        namespace["install"](["python3", "-m", "pip", "install", "pandas==1.2.2"], run)
        == 1
    )
    assert len(seen) == 1
    assert seen[0][-4:] == ["-c", str(declared), "-c", str(repair)]
    assert declared.read_text() == "numpy==2.2.6\n"
