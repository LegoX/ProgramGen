"""Cargo workspace discovery fixes create without bypassing candidate screening."""
from pathlib import Path

from programgen.inventory.repository import _rust_candidates, assess_triviality, profile_project


def crate(root, manifest, files=('src/main.rs',)):
    root.mkdir(parents=True, exist_ok=True)
    (root / 'Cargo.toml').write_text(manifest)
    for name in files:
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('fn main() {}\n')
    return root


def test_virtual_workspace_discovers_explicit_member_binary_and_keeps_screening(tmp_path):
    crate(tmp_path, '[workspace]\nmembers=["core", "cli"]\n', ())
    crate(tmp_path / 'core', '[package]\nname="library"\n', ('src/lib.rs',))
    crate(tmp_path / 'cli', '[package]\nname="tool-cli"\nedition="2021"\n[[bin]]\nname="tool"\npath="src/main.rs"\n')
    (tmp_path / 'README.md').write_text('# Tool\nUsage: tool --help\n')
    profile = profile_project(tmp_path)
    assert profile.candidate_binaries == ['tool']
    assert not assess_triviality(profile).is_trivial
    (tmp_path / 'README.md').unlink()
    assert 'missing-docs' in assess_triviality(profile_project(tmp_path)).reasons


def test_root_package_name_and_auto_targets_are_not_checkout_directory_name(tmp_path):
    crate(tmp_path, '[package]\nname="actual-package"\nedition="2021"\n',
          ('src/main.rs', 'src/bin/extra.rs', 'src/bin/nested/main.rs'))
    assert _rust_candidates(tmp_path) == ['actual-package', 'extra', 'nested']


def test_workspace_globs_exclusions_defaults_and_duplicates(tmp_path):
    crate(tmp_path, '[workspace]\nmembers=["crates/*", "crates/first"]\ndefault-members=["crates/second"]\nexclude=["crates/skip"]\n', ())
    for name in ('first', 'second', 'skip'):
        crate(tmp_path / 'crates' / name, f'[package]\nname="{name}"\nedition="2021"\n')
    assert _rust_candidates(tmp_path) == ['second', 'first']


def test_autobins_false_and_explicit_nonstandard_path(tmp_path):
    crate(tmp_path, '[package]\nname="pkg"\nautobins=false\n[[bin]]\nname="actual"\npath="cli/entry.rs"\n',
          ('src/main.rs', 'src/bin/ignored.rs', 'cli/entry.rs'))
    assert _rust_candidates(tmp_path) == ['actual']


def test_library_only_workspace_still_has_no_binary(tmp_path):
    crate(tmp_path, '[workspace]\nmembers=["core"]\n', ('src/main.rs',))
    crate(tmp_path / 'core', '[package]\nname="library"\n', ('src/lib.rs',))
    (tmp_path / 'README.md').write_text('# Library\n')
    assert _rust_candidates(tmp_path) == []
    assert 'no-obvious-binary-target' in assess_triviality(profile_project(tmp_path)).reasons


def test_workspace_never_reads_external_member_or_manifest(tmp_path):
    outside = crate(tmp_path / 'outside', '[package]\nname="external"\n')
    root = crate(tmp_path / 'repo', '[workspace]\nmembers=["../outside", "linked", "manifest-link"]\n', ())
    (root / 'linked').symlink_to(outside, target_is_directory=True)
    (root / 'manifest-link').mkdir()
    (root / 'manifest-link/Cargo.toml').symlink_to(outside / 'Cargo.toml')
    assert _rust_candidates(root) == []


def test_inherited_new_edition_and_legacy_target_autodiscovery(tmp_path):
    root = crate(tmp_path, '[workspace]\nmembers=["new", "old"]\n[workspace.package]\nedition="2021"\n', ())
    crate(root / 'new', '[package]\nname="new"\nedition.workspace=true\n[lib]\n', ('src/lib.rs', 'src/main.rs'))
    crate(root / 'old', '[package]\nname="old"\n[lib]\n', ('src/lib.rs', 'src/main.rs'))
    assert _rust_candidates(root) == ['new']


def test_old_bare_fixture_convention_remains_supported(tmp_path):
    crate(tmp_path, '')
    assert _rust_candidates(tmp_path) == [tmp_path.name]
