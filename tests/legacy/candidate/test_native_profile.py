import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from programgen.execution.runtime import native_build_profile


def test_both_profiles_pin_c_and_cxx_compilers_separately():
    for lang in ("c", "cpp"):
        p = native_build_profile(lang)
        assert p["c_compiler"] == "gcc"
        assert p["cxx_compiler"] == "g++"


def test_dockerfile_never_assigns_one_compiler_to_both_vars():
    from types import SimpleNamespace

    from programgen.modes.reverse.reference import build_dockerfile_for

    for lang in ("c", "cpp"):
        df = build_dockerfile_for(SimpleNamespace(language=lang, build_system="cmake"))
        assert "ENV CC=gcc CXX=g++" in df, df
        assert "CC=g++" not in df and "CXX=gcc" not in df


def test_mixed_sources_are_labeled_mixed(tmp_path):
    from programgen.inventory.repository import _native_source_language

    (tmp_path / "a.c").write_text("int main(void){return 0;}")
    (tmp_path / "b.cpp").write_text("int f(){return 0;}")
    assert _native_source_language(tmp_path) == "mixed"


def test_mixed_profile_carries_both_standards():
    p = native_build_profile("mixed")
    flags = " ".join(p["cmake_flags"])
    assert "-DCMAKE_C_STANDARD=11" in flags and "-DCMAKE_CXX_STANDARD=17" in flags
    assert p["c_compiler"] == "gcc" and p["cxx_compiler"] == "g++"
    assert "c-compile" in p["failure_kinds"] and "cpp-compile" in p["failure_kinds"]


def test_mixed_language_stays_on_the_native_path(tmp_path):
    """A label the detector emits but the pipeline rejects is worse than the bug.

    ``mixed`` reaches runtime resolution, the toolchain layer, the adapter table
    and the reference Dockerfile; each has to route it to the native profile.
    """
    from programgen.config import load_create_config
    from programgen.execution.runtime import resolve_runtime
    from programgen.models import ProjectProfile
    from programgen.modes.reverse.reference import build_dockerfile_for
    from programgen.modes.forward.env import _toolchain
    from programgen.modes.forward.test_contracts import get_adapter

    profile = ProjectProfile(language="mixed", build_system="cmake")
    config = load_create_config(repo="owner/tool", mode="forward")

    manifest = resolve_runtime(tmp_path, profile, config.runtime)
    assert manifest["runtime"] == "native"
    assert manifest["build_profile"]["name"] == "mixed-native"

    assert get_adapter(profile).build_profile["mixed"] is True
    assert "PROGRAMGEN_NATIVE_PROFILE=mixed-native" in _toolchain(profile)
    assert "ENV CC=gcc CXX=g++" in build_dockerfile_for(profile)
