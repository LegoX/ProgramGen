import json
import shlex
import subprocess
import sys

import pytest

from programgen.modes.forward.python_install import (
    PythonInstallContract,
    python_contract_provision_commands,
)


def _installer(tmp_path, monkeypatch, metadata, extras):
    contract = PythonInstallContract(
        strategy="editable-install",
        project_root=".",
        package_roots=(".",),
        build_backend="setuptools.build_meta",
        build_system_requires=("setuptools",),
        editable=True,
        distribution_name="candidate",
    )
    commands = python_contract_provision_commands(contract, test_extras=extras)
    code = next(
        shlex.split(line)[2]
        for line in commands[-1].splitlines()
        if line.startswith("python3 -c ")
    )
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"install": [{"metadata": metadata}]}))
    calls = []
    monkeypatch.setattr(
        subprocess, "run", lambda argv, **kwargs: calls.append((argv, kwargs))
    )
    monkeypatch.setattr(sys, "argv", ["installer", str(report)])
    exec(code, {})
    return calls


def test_dynamic_backend_extras_select_test_dependencies_and_preserve_pins(
    tmp_path, monkeypatch
):
    calls = _installer(
        tmp_path,
        monkeypatch,
        {
            "name": "candidate",
            "version": "1.0",
            "provides_extra": ["test", "feature", "docs"],
            "requires_dist": [
                "runtime>=1",
                'helper<4; extra == "test" and python_version >= "3"',
                'wrong_python==1; extra == "test" and python_version < "2"',
                'candidate[feature]; extra == "test"',
                'runner==5; extra == "feature"',
                'sphinx==99; extra == "docs"',
            ],
        },
        ("test",),
    )
    assert len(calls) == 1
    assert set(calls[0][0][7:]) == {"runtime>=1", "helper<4", "runner==5"}
    assert calls[0][1] == {"check": True}


def test_no_selected_extra_installs_only_runtime_requirements(tmp_path, monkeypatch):
    calls = _installer(
        tmp_path,
        monkeypatch,
        {
            "name": "candidate",
            "version": "1.0",
            "provides_extra": ["test"],
            "requires_dist": ["runtime>=1", 'helper<4; extra == "test"'],
        },
        (),
    )
    assert calls[0][0][7:] == ["runtime>=1"]


@pytest.mark.parametrize(
    "dependency",
    [
        'candidate[missing]; extra == "test"',
        'candidate==2; extra == "test"',
        'candidate @ https://example.invalid/candidate.whl ; extra == "test"',
    ],
)
def test_self_extras_cannot_replace_local_candidate(tmp_path, monkeypatch, dependency):
    with pytest.raises(ValueError, match="local extra"):
        _installer(
            tmp_path,
            monkeypatch,
            {
                "name": "candidate",
                "version": "1.0",
                "provides_extra": ["test"],
                "requires_dist": [dependency],
            },
            ("test",),
        )


def test_cyclic_self_extras_terminate_without_installing_candidate(
    tmp_path, monkeypatch
):
    calls = _installer(
        tmp_path,
        monkeypatch,
        {
            "name": "candidate",
            "version": "1.0",
            "provides_extra": ["test", "feature"],
            "requires_dist": [
                'candidate[feature]; extra == "test"',
                'candidate[test]; extra == "feature"',
                'helper<4; extra == "feature"',
            ],
        },
        ("test",),
    )
    assert calls[0][0][7:] == ["helper<4"]
