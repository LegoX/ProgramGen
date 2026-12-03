import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from programgen.modes.forward.python_dependencies import _pytest_collect_addopts
from programgen.modes.forward.test_contracts import PythonAdapter


def _repo(tmp_path: Path, body: str, name: str = "test_a.py") -> Path:
    (tmp_path / "tests").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tests" / name).write_text(body)
    return tmp_path


def _passing_body(count: int) -> str:
    return "\n".join(f"def test_{i}():\n    assert True\n" for i in range(count))


def _executed_ids(stdout: str) -> list[str]:
    return [
        line.split(" ")[0]
        for line in stdout.splitlines()
        if "::" in line and (" PASSED" in line or " FAILED" in line)
    ]


def _env() -> dict[str, str]:
    """Resolve ``python3`` to the interpreter running this suite.

    The generated command hardcodes ``python3`` because it executes inside the
    task container, where that is the only interpreter. The development host's
    ``python3`` is a different, plugin-polluted interpreter that crashes pytest
    before collection, so prepend this interpreter's bin directory to PATH.
    """
    env = dict(os.environ)
    env["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{env.get('PATH', '')}"
    return env


def test_over_budget_command_is_collect_based_and_has_no_dotted_ids(tmp_path):
    body = "\n".join(f"def test_{i}():\n    assert True\n" for i in range(10))
    repo = _repo(tmp_path, body)
    adapter = PythonAdapter(max_measured_tests=3)
    cmd = adapter.test_command_for_files(repo, [repo / "tests" / "test_a.py"])
    assert cmd[0] == "bash" and cmd[1] == "-lc"
    script = cmd[2]
    assert "--collect-only" in script
    assert "tests.test_a::" not in script  # Dotted test node names must never appear.


def test_over_budget_executes_exactly_limit_cases(tmp_path):
    body = "\n".join(f"def test_{i}():\n    assert True\n" for i in range(10))
    repo = _repo(tmp_path, body)
    adapter = PythonAdapter(max_measured_tests=3)
    cmd = adapter.test_command_for_files(repo, [repo / "tests" / "test_a.py"])
    proc = subprocess.run(
        cmd, cwd=repo, capture_output=True, text=True, timeout=180, env=_env()
    )
    assert " 3 passed" in proc.stdout, proc.stdout + proc.stderr


@pytest.mark.parametrize(
    "addopts",
    [
        "-v",
        "-vv",
        "--verbose",
        "-vvvv",
        "-ra -v",
        "-q",
        "-vs",
        "-sv",
        "--verbosity=2",
        "--verbosity 2",
        "--verbosity -1",
    ],
)
def test_repo_verbosity_addopts_do_not_disable_the_limiter(tmp_path, addopts):
    """Repo verbosity must not cancel the collector's ``-q``.

    pytest verbosity is additive, so a repo ``addopts`` of ``-v`` turns the
    ``-q --collect-only`` pass into an indented tree with no ``::`` node ids.
    That yields an empty collected array, the limiter never engages, and the
    whole suite runs unbudgeted while still reporting success. ``--verbosity``'s
    value fails the same way for a different reason: stripping the flag but
    keeping a negative value leaves an unrecognised ``-1`` that aborts collection.
    ``-vs``/``-sv`` fail the same way again: verbosity bundled into a short-option
    cluster is still verbosity, so the cluster has to be rewritten rather than
    kept whole.
    """
    repo = _repo(tmp_path, _passing_body(10))
    (repo / "pyproject.toml").write_text(
        f'[tool.pytest.ini_options]\naddopts = "{addopts}"\n'
    )
    adapter = PythonAdapter(max_measured_tests=3)
    cmd = adapter.test_command_for_files(repo, [repo / "tests" / "test_a.py"])
    proc = subprocess.run(
        cmd, cwd=repo, capture_output=True, text=True, timeout=180, env=_env()
    )
    assert " 3 passed" in proc.stdout, proc.stdout + proc.stderr
    assert "7 deselected" in proc.stdout, proc.stdout + proc.stderr


@pytest.mark.parametrize("token", ["-rav", "-rfEv"])
def test_value_taking_short_option_clusters_survive_the_collect_pass(token):
    """``-rav`` is ``-r`` with the value ``av``, not ``-r -a -v``.

    Rewriting every short-option cluster that contains a ``v``/``q`` would
    silently retarget the reporting selector here, and for the other value-taking
    short options (``-k``, ``-p``, ``-n``, ...) it would strand the option
    without its argument and abort the collect pass outright.
    """
    assert _pytest_collect_addopts([token]) == [token]


def test_failed_collection_aborts_instead_of_running_the_whole_suite(tmp_path):
    """A failing collect pass must fail closed, not silently unbudget the run.

    The collect pass is a second pytest invocation with different flags, so it
    can fail on its own: a conftest or plugin that misbehaves under
    ``--collect-only``, an unrecognised option, a collection error. Discarding
    its exit code and its diagnostics turns every such failure into the same
    silent success -- zero ``::`` lines, no budget applied, the full suite runs
    and reports rc=0.

    The conftest below fails only on the collect pass, because that is the shape
    that is actually dangerous: a failure that also breaks the real run costs
    nothing, since the task fails either way.
    """
    repo = _repo(tmp_path, _passing_body(10))
    (repo / "tests" / "conftest.py").write_text(
        'import sys\n\nif "--collect-only" in sys.argv:\n'
        '    raise ImportError("collect-only boom")\n'
    )
    adapter = PythonAdapter(max_measured_tests=3)
    proc = subprocess.run(
        adapter.test_command_for_files(repo, [repo / "tests" / "test_a.py"]),
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=180,
        env=_env(),
    )
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert "passed" not in proc.stdout, proc.stdout
    assert "ImportError" in proc.stderr, proc.stdout + proc.stderr


def test_repo_without_collectable_tests_is_not_a_collect_failure(tmp_path):
    """Zero collected tests is legitimate; only a *failing* collect is not.

    pytest exits 5 for a payload that defines no test functions and 4/2 for a
    real collect failure. Failing closed on any non-zero exit would turn every
    test-less payload into a hard error, so the two must stay distinguished.
    """
    repo = _repo(tmp_path, "def helper():\n    return 1\n")
    adapter = PythonAdapter(max_measured_tests=3)
    proc = subprocess.run(
        adapter.test_command_for_files(repo, [repo / "tests" / "test_a.py"]),
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=180,
        env=_env(),
    )
    assert proc.returncode == 5, proc.stdout + proc.stderr
    assert "no tests ran" in proc.stdout, proc.stdout + proc.stderr


def test_deselect_list_is_the_exact_complement_of_the_round_robin_keep_set(tmp_path):
    repo = tmp_path
    for name in ("test_a.py", "test_b.py", "test_c.py"):
        _repo(repo, _passing_body(10), name=name)
    adapter = PythonAdapter(max_measured_tests=5)
    files = [repo / "tests" / n for n in ("test_a.py", "test_b.py", "test_c.py")]
    cmd = adapter.test_command_for_files(repo, files)
    proc = subprocess.run(
        cmd, cwd=repo, capture_output=True, text=True, timeout=180, env=_env()
    )
    assert " 5 passed" in proc.stdout, proc.stdout + proc.stderr
    assert "25 deselected" in proc.stdout, proc.stdout + proc.stderr
    assert set(_executed_ids(proc.stdout)) == {
        "tests/test_a.py::test_0",
        "tests/test_b.py::test_0",
        "tests/test_c.py::test_0",
        "tests/test_a.py::test_1",
        "tests/test_b.py::test_1",
    }, proc.stdout


def test_budget_spreads_round_robin_across_files(tmp_path):
    repo = tmp_path
    for name in ("test_a.py", "test_b.py", "test_c.py"):
        _repo(repo, _passing_body(10), name=name)
    adapter = PythonAdapter(max_measured_tests=6)
    files = [repo / "tests" / n for n in ("test_a.py", "test_b.py", "test_c.py")]
    proc = subprocess.run(
        adapter.test_command_for_files(repo, files),
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=180,
        env=_env(),
    )
    executed = _executed_ids(proc.stdout)
    assert len(executed) == 6, proc.stdout + proc.stderr
    per_file = {name: 0 for name in ("test_a.py", "test_b.py", "test_c.py")}
    for node_id in executed:
        per_file[node_id.split("::")[0].split("/")[-1]] += 1
    assert per_file == {"test_a.py": 2, "test_b.py": 2, "test_c.py": 2}, proc.stdout


def test_failing_selected_test_propagates_exit_code(tmp_path):
    body = "def test_0():\n    assert False\n" + "\n".join(
        f"def test_{i}():\n    assert True\n" for i in range(1, 10)
    )
    repo = _repo(tmp_path, body)
    adapter = PythonAdapter(max_measured_tests=3)
    proc = subprocess.run(
        adapter.test_command_for_files(repo, [repo / "tests" / "test_a.py"]),
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=180,
        env=_env(),
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "1 failed, 2 passed" in proc.stdout, proc.stdout + proc.stderr


def test_under_budget_runs_every_case_without_deselect(tmp_path):
    repo = _repo(tmp_path, _passing_body(3))
    adapter = PythonAdapter(max_measured_tests=350)
    proc = subprocess.run(
        adapter.test_command_for_files(repo, [repo / "tests" / "test_a.py"]),
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=180,
        env=_env(),
    )
    assert " 3 passed" in proc.stdout, proc.stdout + proc.stderr
    assert "deselected" not in proc.stdout, proc.stdout


def test_limiter_does_not_write_shared_host_state(tmp_path):
    """The keep set must not round-trip through a fixed path.

    ``_run_tests_local`` executes this script on the build host, which builds
    many tasks concurrently, so a fixed scratch file cross-contaminates. Worse,
    an unwritable path fails open: neither the redirect nor the filter aborts
    under ``set -uo pipefail``, so no ``--deselect`` is added at all.
    """
    repo = _repo(tmp_path, _passing_body(10))
    adapter = PythonAdapter(max_measured_tests=3)
    script = adapter.test_command_for_files(repo, [repo / "tests" / "test_a.py"])[2]
    assert "/tmp/" not in script
    assert "grep" not in script


CASES = {
    "plain": "\n".join(f"def test_{i}():\n    assert True\n" for i in range(10)),
    "classbased": "class TestX:\n"
    + "\n".join(f"    def test_{i}(self):\n        assert True\n" for i in range(10)),
    "parametrize": (
        "import pytest\n"
        "@pytest.mark.parametrize('v', list(range(10)))\n"
        "def test_p(v):\n    assert True\n"
    ),
    "aliased": (
        "from pytest import mark as m\n"
        "@m.parametrize('v', list(range(10)))\n"
        "def test_p(v):\n    assert True\n"
    ),
    "generate": (
        "def pytest_generate_tests(metafunc):\n"
        "    if 'v' in metafunc.fixturenames:\n"
        "        metafunc.parametrize('v', list(range(10)))\n"
        "def test_g(v):\n    assert True\n"
    ),
}


@pytest.mark.parametrize("kind", sorted(CASES))
def test_every_parameterization_form_respects_limit(tmp_path, kind):
    """Only real collection sees every id shape.

    Static AST enumeration counts one node for a parametrized function, and
    regex parametrize detection misses ``aliased`` (the decorator is renamed at
    import) and ``generate`` (the ids exist only after the hook runs). Either
    shortcut under-counts, the budget check passes, and the full suite runs.
    """
    repo = _repo(tmp_path, CASES[kind])
    adapter = PythonAdapter(max_measured_tests=3)
    cmd = adapter.test_command_for_files(repo, [repo / "tests" / "test_a.py"])
    proc = subprocess.run(
        cmd, cwd=repo, capture_output=True, text=True, timeout=180, env=_env()
    )
    assert " 3 passed" in proc.stdout, f"{kind}: {proc.stdout}{proc.stderr}"
    assert "7 deselected" in proc.stdout, f"{kind}: {proc.stdout}{proc.stderr}"


def test_non_python_adapters_declare_no_narrowing():
    from programgen.modes.forward.test_contracts import (
        GoAdapter,
        NativeAdapter,
        NodeAdapter,
        RustAdapter,
    )

    assert PythonAdapter(max_measured_tests=350).can_narrow_to_budget() is True
    for cls in (GoAdapter, RustAdapter, NativeAdapter, NodeAdapter):
        assert cls(max_measured_tests=350).can_narrow_to_budget() is False


def test_over_budget_selection_is_tagged_hard_not_rejected():
    from programgen.modes.forward.env import annotate_selection_pool

    sel = {"passed": True, "measured_test_count": 900}
    out = annotate_selection_pool(sel, max_measured_tests=350)
    assert out["pool"] == "hard"
    assert out["pool_reason"] == "measured-test-count-over-limit"
    assert out["passed"] is True  # Label the hard pool without rejecting it.


def test_within_budget_selection_is_standard():
    from programgen.modes.forward.env import annotate_selection_pool

    out = annotate_selection_pool(
        {"passed": True, "measured_test_count": 100}, max_measured_tests=350
    )
    assert out["pool"] == "standard" and out["pool_reason"] is None


def test_over_budget_on_a_narrowable_language_reports_a_broken_limiter():
    """A narrowable language over budget is a defect, not a repo property.

    ``measured_test_count`` is what the image ran AFTER in-image narrowing, so
    pytest still reporting 900 means ``--deselect`` never engaged -- and the task
    ships that 900 as the denominator ``grader.py`` scores against. Sharing the
    unnarrowable languages' reason would bury a fixable grading defect among the
    tasks that are legitimately, permanently hard.
    """
    from programgen.modes.forward.env import annotate_selection_pool

    out = annotate_selection_pool(
        {"passed": True, "measured_test_count": 900},
        max_measured_tests=350,
        adapter=PythonAdapter(max_measured_tests=350),
    )
    assert out["pool"] == "hard"
    assert out["pool_reason"] == "measured-test-limiter-ineffective"


def test_over_budget_is_hard_when_the_language_cannot_narrow():
    """Go/Rust/Native/Node run the whole suite; over budget has no way out."""
    from programgen.modes.forward.env import annotate_selection_pool
    from programgen.modes.forward.test_contracts import GoAdapter

    out = annotate_selection_pool(
        {"passed": True, "measured_test_count": 900},
        max_measured_tests=350,
        adapter=GoAdapter(max_measured_tests=350),
    )
    assert out["pool"] == "hard"
    assert out["pool_reason"] == "measured-test-count-over-limit"


def test_zero_max_measured_tests_survives_the_loader(tmp_path):
    """The budget knob is meant to be turned by hand: 0 off, N the bound.

    Lifting a written 0 to ``min_measured_tests`` would narrow every Python
    suite to 20 cases while the config says the cap is off -- the opposite of
    the intended direction, and invisible in the config file.
    """
    from programgen.config import load_create_config

    off = tmp_path / "off.toml"
    off.write_text(
        '[create]\nrepo = "owner/mypkg"\n\n'
        "[env]\nmin_measured_tests = 20\nmax_measured_tests = 0\n"
    )
    raised = tmp_path / "raised.toml"
    raised.write_text(
        '[create]\nrepo = "owner/mypkg"\n\n'
        "[env]\nmin_measured_tests = 20\nmax_measured_tests = 900\n"
    )
    assert load_create_config(repo=None, config_path=off).env.max_measured_tests == 0
    assert (
        load_create_config(repo=None, config_path=raised).env.max_measured_tests == 900
    )


def test_zero_budget_emits_the_unnarrowed_command(tmp_path):
    """0 has to mean "no cap" for the emitted command too, not "cap at 20"."""
    repo = _repo(tmp_path, _passing_body(10))
    cmd = PythonAdapter(max_measured_tests=0).test_command_for_files(
        repo, [repo / "tests" / "test_a.py"]
    )
    assert "--collect-only" not in " ".join(cmd)
    proc = subprocess.run(
        cmd, cwd=repo, capture_output=True, text=True, timeout=180, env=_env()
    )
    assert " 10 passed" in proc.stdout, proc.stdout + proc.stderr


def test_python_adapter_without_a_budget_cannot_narrow():
    """``test_command_for_files`` skips deselection entirely at ``limit <= 0``.

    Claiming narrowing there would let an over-budget suite run whole and still
    be tagged standard -- exactly the silent case the tag exists to expose.
    """
    assert PythonAdapter().can_narrow_to_budget() is False
    assert PythonAdapter(max_measured_tests=0).can_narrow_to_budget() is False
    assert PythonAdapter(max_measured_tests=350).can_narrow_to_budget() is True


def test_only_the_pass_list_is_clamped_to_the_measured_denominator():
    """``unit_test`` is an enumeration, not the executed set.

    The in-image limiter keeps a round-robin subset spread ACROSS files, so a
    prefix cut would drop exactly the ids the later files contribute -- and
    ``docs.py`` feeds this list to ``_test_interfaces_for`` before scoring.
    """
    from programgen.modes.forward.mode import reconcile_test_denominator

    manifest = {
        "unit_test": [f"t{i}" for i in range(500)],
        "passed_ptp": [f"t{i}" for i in range(500)],
    }
    reconcile_test_denominator(manifest, measured_count=350)
    assert manifest["test_count"] == 350
    assert manifest["test_count_source"] == "measured-suite"
    assert manifest["enumerated_test_count"] == 500
    assert len(manifest["unit_test"]) == 500
    assert len(manifest["passed_ptp"]) == 350


def test_denominator_above_the_enumeration_leaves_both_lists_intact():
    from programgen.modes.forward.mode import reconcile_test_denominator

    manifest = {
        "unit_test": [f"t{i}" for i in range(10)],
        "passed_ptp": [f"t{i}" for i in range(10)],
    }
    reconcile_test_denominator(manifest, measured_count=350)
    assert manifest["test_count"] == 350
    assert manifest["test_count_source"] == "measured-suite"
    assert manifest["enumerated_test_count"] == 10
    assert manifest["unit_test"] == [f"t{i}" for i in range(10)]
    assert manifest["passed_ptp"] == [f"t{i}" for i in range(10)]


def test_zero_measured_count_does_not_empty_the_published_lists():
    """A zero denominator means the measurement is missing, not that the repo
    has no tests; clamping to it would publish a task with nothing to score."""
    from programgen.modes.forward.mode import reconcile_test_denominator

    manifest = {
        "unit_test": [f"t{i}" for i in range(10)],
        "passed_ptp": [f"t{i}" for i in range(10)],
    }
    reconcile_test_denominator(manifest, measured_count=0)
    assert manifest["enumerated_test_count"] == 10
    assert manifest["unit_test"] == [f"t{i}" for i in range(10)]
    assert manifest["passed_ptp"] == [f"t{i}" for i in range(10)]
