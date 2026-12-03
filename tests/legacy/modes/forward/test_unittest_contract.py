import os
import shlex
import subprocess
import sys
from pathlib import Path

from programgen.modes.forward.grader import parse_test_output
from programgen.modes.forward.measurement import _parse_test_output
from programgen.modes.forward.test_contracts import (
    PythonAdapter,
    declared_unittest_discovery,
    parse_unittest_result,
)


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def configure(root, command="python -m unittest discover ./tests"):
    (root / "tests").mkdir(exist_ok=True)
    write(
        root,
        ".github/workflows/test.yml",
        "jobs:\n  test:\n    steps:\n"
        "      - run: pip install pytest\n      - run: " + command + "\n",
    )


def execute(root, limit=0, *, coverage=False):
    adapter = PythonAdapter()
    adapter.max_measured_tests = limit
    command = adapter.test_command_for_files(root, adapter.find_test_files(root))
    # The generated shell must use the interpreter running this test, including
    # its coverage installation, after the login shell has initialized PATH.
    command[-1] = (
        "export PATH="
        + shlex.quote(str(Path(sys.executable).parent))
        + ":$PATH\n"
        + command[-1]
    )
    env = dict(os.environ)
    if coverage:
        env["COVERAGE_FILE"] = str(root / ".coverage-measured")
    else:
        env.pop("COVERAGE_FILE", None)
    result = subprocess.run(
        command, cwd=root, env=env, text=True, capture_output=True, timeout=20
    )
    output = result.stdout + "\n" + result.stderr
    return result, output, adapter


def test_real_unittest_does_not_treat_helper_arguments_as_fixtures(tmp_path):
    configure(tmp_path)
    write(tmp_path, "library.py", "def add(a, b):\n    return a + b\n")
    write(
        tmp_path,
        "tests/test_example.py",
        """import unittest
from library import add
def test_helper(a, b): return add(a, b)
class TestExample(unittest.TestCase):
    def test_add(self): self.assertEqual(test_helper(1, 2), 3)
""",
    )
    result, output, adapter = execute(tmp_path, coverage=True)
    assert result.returncode == 0, output
    measured = _parse_test_output(output, language="python")
    assert measured["passed"] == measured["total"] == 1
    assert len(adapter.parse_passed_tests(output)) == 1
    assert "test_add" in adapter.parse_passed_tests(output)[0]
    assert parse_test_output(output, return_code=0)["passed"] == 1
    assert (tmp_path / ".coverage-measured").stat().st_size > 0


def test_budget_is_applied_to_real_discovery_and_spread_over_modules(tmp_path):
    configure(tmp_path)
    for module in ["a", "b"]:
        write(
            tmp_path,
            f"tests/test_{module}.py",
            "import unittest\nclass TestCases(unittest.TestCase):\n"
            "    def test_first(self): pass\n    def test_second(self): pass\n",
        )
    result, output, _ = execute(tmp_path, limit=2)
    assert result.returncode == 0, output
    passed = parse_unittest_result(output)["passed"]
    assert len(passed) == 2
    assert any("test_a." in item for item in passed) and any(
        "test_b." in item for item in passed
    )


def test_budget_cannot_hide_a_later_module_import_error(tmp_path):
    configure(tmp_path)
    write(
        tmp_path,
        "tests/test_a.py",
        "import unittest\nclass TestGood(unittest.TestCase):\n    def test_good(self): pass\n",
    )
    write(tmp_path, "tests/test_z.py", "import missing_unittest_dependency\n")
    result, output, _ = execute(tmp_path, limit=1)
    assert result.returncode == 2
    assert "missing_unittest_dependency" in output
    assert parse_unittest_result(output) is None


def test_subtests_do_not_double_count_failed_parent_or_hide_other_passes(tmp_path):
    configure(tmp_path)
    write(
        tmp_path,
        "tests/test_example.py",
        """import unittest
class TestCases(unittest.TestCase):
    def test_good(self): pass
    def test_bad(self):
        for item in range(3):
            with self.subTest(item=item): self.fail('expected failure')
""",
    )
    result, output, adapter = execute(tmp_path)
    assert result.returncode == 1, output
    measured = _parse_test_output(output, language="python")
    graded = parse_test_output(output, return_code=1)
    assert (measured["passed"], measured["total"]) == (1, 2)
    assert (graded["passed"], graded["failed"], graded["errors"]) == (1, 1, 0)
    assert len(adapter.parse_failed_tests(output)) == 1


def test_all_skipped_is_not_a_successful_measured_suite(tmp_path):
    configure(tmp_path)
    write(
        tmp_path,
        "tests/test_skip.py",
        """import unittest
class TestSkip(unittest.TestCase):
    @unittest.skip('unavailable prerequisite')
    def test_skip(self): pass
""",
    )
    result, output, _ = execute(tmp_path)
    assert result.returncode == 5
    measured = _parse_test_output(output, language="python")
    assert measured["total"] == 0 and measured["failure_kind"] == "no-runnable-tests"


def test_ambiguous_or_escaping_discovery_is_not_guessed(tmp_path):
    configure(tmp_path, "python -m unittest discover ../outside")
    assert declared_unittest_discovery(tmp_path) is None
    configure(tmp_path, "python -m unittest discover ./tests")
    write(
        tmp_path,
        ".github/workflows/other.yml",
        "jobs:\n  test:\n    steps:\n      - run: pytest tests\n",
    )
    assert declared_unittest_discovery(tmp_path) is None


def test_broad_source_glob_is_not_promoted_into_retained_test_payload(tmp_path):
    configure(tmp_path, 'python -m unittest discover . -p "*.py"')
    assert declared_unittest_discovery(tmp_path) is None
