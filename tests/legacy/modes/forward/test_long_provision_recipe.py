import subprocess
import sys

from programgen.modes.forward.env import _run_provision_line


def test_long_provision_keeps_exact_arguments_with_bounded_dockerfile_lines():
    value = "quote' newline\n dollar$ and Unicode\u5b57 " * 3000
    expected = str(len(value))
    command = [sys.executable, "-c", "import sys; print(len(sys.argv[1]))", value]
    line = _run_provision_line(command)
    assert max(map(len, line.splitlines())) < 65535
    result = subprocess.run(
        ["bash", "-c", line.removeprefix("RUN ")], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == expected


def test_large_test_selection_cannot_make_any_environment_dockerfile_unparseable():
    from types import SimpleNamespace

    from programgen.models import ProjectProfile
    from programgen.modes.forward.env import (
        _env_dockerfile,
        _eval_dockerfile,
        _inference_dockerfile,
    )

    command = [
        "python3",
        "-m",
        "pytest",
        *[f"tests/test_\u5b57_{i}.py" for i in range(10000)],
    ]
    env = SimpleNamespace(
        runtime_manifest={},
        language="python",
        workdir="/workspace/repo",
        test_command=command,
        image_tag="test:latest",
    )
    profile = ProjectProfile(language="python")
    config = SimpleNamespace(env=SimpleNamespace(block_network=True))
    recipes = [
        _env_dockerfile(profile, env),
        _inference_dockerfile(profile, env, config, ["true"]),
        _eval_dockerfile(profile, env, config),
    ]
    for recipe in recipes:
        assert max(len(line.encode()) for line in recipe.splitlines()) < 65535
        comments = "".join(
            line.removeprefix("# ")
            for line in recipe.splitlines()
            if line.startswith("# ")
        )
        assert " ".join(command) in comments
    assert env.test_command is command


def test_final_python_package_tree_replaces_base_metadata_before_copy():
    from types import SimpleNamespace

    from programgen.models import ProjectProfile
    from programgen.modes.forward.env import _inference_dockerfile

    env = SimpleNamespace(
        runtime_manifest={},
        language="python",
        workdir="/workspace/repo",
        test_command=["true"],
        image_tag="test:latest",
    )
    recipe = _inference_dockerfile(
        ProjectProfile(language="python"),
        env,
        SimpleNamespace(env=SimpleNamespace(block_network=True)),
        ["true"],
    )
    cleanup = "RUN rm -rf /usr/local/lib/python*/site-packages /usr/local/lib/python*/dist-packages"
    assert recipe.count(cleanup) == 1
    assert recipe.index(cleanup) > recipe.index("COPY --from=builder --chown=0:0")
    assert recipe.index(cleanup) < recipe.index(
        "COPY --from=builder /usr/local/lib /usr/local/lib"
    )
