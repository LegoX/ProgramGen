from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

from programgen.agent import RetryableAgentInterruption
from fixtures.legacy_config import load_stage_config as load_create_config
from programgen.execution.state import StageState
from programgen.models import ComponentProfile, ProjectProfile, RepoEnv, RepoRef
from programgen.modes.base import ReferenceArtifacts
from programgen.modes.forward.docs import generate_document
from programgen.modes.forward.document_review import verify_coverage
from programgen.modes.forward.env import (
    build_repo_env,
    prepare_inference_and_eval_images,
    repo_selection_gate,
)
from programgen.modes.forward.measurement import (
    _build_and_verify_closed_book,
    _golden_rerun_offline,
)
from programgen.modes.forward.mode import forward_quality_gate
from programgen.modes.forward.output import (
    assemble_forward_tests_dir,
    build_forward_instance,
    write_harbor_forward_task,
)
from programgen.modes.forward.profiles import profile_repository
from programgen.modes.forward.test_contracts import (
    LanguageAdapter,
    NativeAdapter,
    PythonAdapter,
    RustAdapter,
)
from programgen.modes.forward.test_payloads import collect_repo_tests


def _make_python_repo(root: Path) -> Path:
    repo = root / "repo"
    (repo / "mypkg").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "pyproject.toml").write_text('[project]\nname = "mypkg"\nversion = "0.1"\n')
    (repo / "mypkg" / "__init__.py").write_text("")
    (repo / "mypkg" / "core.py").write_text(
        "def add(a, b):\n"
        "    total = a\n"
        "    total = total + b\n"
        "    rounded = round(total)\n"
        "    return rounded\n\n\n"
        "class Calc:\n"
        "    def mul(self, a, b):\n"
        "        product = a\n"
        "        product = product * b\n"
        "        return product\n"
    )
    (repo / "mypkg" / "_internal.py").write_text("def _helper():\n    return 1\n")
    (repo / "tests" / "test_core.py").write_text(
        "from mypkg.core import add, Calc\n\n\n"
        "def test_add():\n    assert add(1, 2) == 3\n\n\n"
        "class TestCalc:\n    def test_mul(self):\n        assert Calc().mul(2, 3) == 6\n"
    )
    (repo / "tests" / "fixture.bin").write_bytes(b"\x00\x01\x02\x03")
    (repo / "README.md").write_text("# mypkg\n\nA tiny calculator library for demos.\n")
    return repo


def _ref() -> RepoRef:
    return RepoRef(
        owner="owner",
        name="mypkg",
        url="https://github.com/owner/mypkg.git",
        requested_ref="main",
        commit="abcdef0123456789",
    )


def _profile() -> ProjectProfile:
    return ProjectProfile(language="python", build_system="python", difficulty="medium")


def _passed_selection() -> dict[str, object]:
    return {
        "passed": True,
        "pass_rate": 1.0,
        "coverage": 1.0,
        "measured_test_count": 20,
        "measured_passed_count": 20,
        "min_measured_tests": 20,
    }


class ForwardTestsStage(unittest.TestCase):
    def test_capability_markdown_checkpoint_is_wrapped_without_bypassing_contract(
        self,
    ) -> None:
        from programgen.modes.forward.docs import _run_capability_session

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = StageState(root / "work")
            repo = root / "repo"
            repo.mkdir()
            manifest = state.root / "forward" / "cap_core.json"
            manifest.parent.mkdir(parents=True)
            result = SimpleNamespace(success=True, output="", error=None)
            config = SimpleNamespace(
                agent=SimpleNamespace(),
            )

            def write_markdown(**kwargs):
                kwargs["manifest_path"].write_text(
                    "# Capability: core\n\nSemantic guidance with enough content.\n"
                )
                return result

            with (
                patch(
                    "programgen.agent.run_agent_session",
                    side_effect=write_markdown,
                ),
                patch(
                    "programgen.modes.forward.docs.raise_for_retryable_agent_response"
                ),
            ):
                data = _run_capability_session(
                    config,
                    state,
                    repo,
                    manifest,
                    "write capability",
                    "cap.jsonl",
                )
        self.assertEqual(data["_serialization"], "markdown-compat")
        self.assertIn("Semantic guidance", data["api_guide"])

    def test_collect_repo_tests_captures_patch_and_unit_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            cfg = load_create_config(repo="owner/mypkg", dry_run=True)
            state = StageState(root / "work")
            arts = collect_repo_tests(cfg, state, repo, _profile(), PythonAdapter())
        manifest = arts.test_manifest
        self.assertIn("tests.test_core::test_add", manifest["unit_test"])
        self.assertIn("tests.test_core::TestCalc::test_mul", manifest["unit_test"])
        self.assertTrue(manifest["test_patch"].startswith("diff --git"))
        self.assertIn("tests/fixture.bin", manifest["test_binary_files"])

    def test_profile_repository_extracts_typed_signatures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            cfg = load_create_config(repo="owner/mypkg", no_agent=True, dry_run=True)
            state = StageState(root / "work")
            rp = profile_repository(cfg, state, repo, _profile(), PythonAdapter())
        directs = [c.import_path for c in rp.direct]
        # per-symbol import paths (no module-level collapse)
        self.assertIn("mypkg.core.add", directs)
        self.assertIn("mypkg.core.Calc", directs)
        # _internal exposes only underscore-prefixed defs => excluded
        self.assertFalse(any("_internal" in d for d in directs))

    def test_python_profile_ignores_agent_checkpoint_on_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            state = StageState(root / "work")
            checkpoint = state.root / "forward" / "repo_profile_agent.json"
            checkpoint.parent.mkdir(parents=True)
            checkpoint.write_text(
                json.dumps(
                    [
                        {
                            "import_path": "mypkg.core",
                            "name": "agent_extra",
                            "signature": "def agent_extra()",
                            "classification": "core-indirect",
                        }
                    ]
                )
            )
            cfg = load_create_config(
                repo="owner/mypkg",
                resume=True,
            )

            with patch(
                "programgen.modes.forward.profiles.run_claude_code_session",
                side_effect=AssertionError("agent must not rerun"),
            ):
                repo_profile = profile_repository(
                    cfg,
                    state,
                    repo,
                    _profile(),
                    PythonAdapter(),
                )

        self.assertNotIn(
            "mypkg.core.agent_extra",
            [component.import_path for component in repo_profile.components],
        )
        self.assertEqual(repo_profile.extraction, "python-ast")

    def test_docs_agents_reuse_overview_capability_and_critic_checkpoints(self) -> None:
        from programgen.models import CapabilityDoc
        from programgen.modes.forward.docs import (
            _agent_overview,
            _draft_critic_repair,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            state = StageState(root / "work")
            forward = state.root / "forward"
            forward.mkdir(parents=True)
            (forward / "overview.json").write_text(
                json.dumps({"overview": "Recovered project overview."})
            )
            component = ComponentProfile(
                name="add",
                import_path="mypkg.core.add",
                classification="direct",
                public_api=["def add(a, b)"],
            )
            capability = CapabilityDoc(
                capability="core",
                components=[component.import_path],
            )
            capability._components = [component]
            (forward / "cap_core.json").write_text(
                json.dumps(
                    {
                        "api_guide": "mypkg.core.add\nRecovered API guide.",
                        "implementation_nodes": "Recovered implementation guidance.",
                    }
                )
            )
            (forward / "critic_core.json").write_text(
                json.dumps({"issues": [], "sufficient": True})
            )
            cfg = load_create_config(repo="owner/mypkg", resume=True)

            with patch(
                "programgen.agent.run_agent_session",
                side_effect=AssertionError("agent must not rerun"),
            ):
                overview = _agent_overview(
                    cfg,
                    state,
                    repo,
                    _ref(),
                    _profile(),
                    "",
                )
                _draft_critic_repair(
                    cfg,
                    state,
                    repo,
                    capability,
                    overview,
                    repo_profile=None,
                )

        self.assertEqual(overview, "Recovered project overview.")
        self.assertIn("Recovered API guide", capability.final)
        self.assertIn("Recovered implementation guidance", capability.draft)

    def test_profile_records_exact_reexports_without_leaf_guessing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            (repo / "src" / "pkg" / "sub").mkdir(parents=True)
            (repo / "tests").mkdir()
            (repo / "pyproject.toml").write_text(
                '[project]\nname = "pkg"\nversion = "0.1"\n'
            )
            (repo / "src" / "pkg" / "__init__.py").write_text(
                "from .core import module_only as module_only\n"
                "from .core import shared as shared\n"
            )
            (repo / "src" / "pkg" / "sub" / "__init__.py").write_text(
                "from pkg.core import shared as shared\n"
            )
            (repo / "src" / "pkg" / "core.py").write_text(
                "def shared(value):\n    return value\n\n"
                "def module_only(value):\n    return value + 1\n"
            )
            (repo / "src" / "pkg" / "other.py").write_text(
                "def shared(value):\n    return value * 2\n"
            )
            (repo / "tests" / "test_api.py").write_text(
                "import pkg as package\n"
                "from pkg import shared as top_shared\n"
                "from pkg.sub import shared\n"
                "from external_pkg import shared as external_shared\n\n"
                "def test_shared():\n"
                "    assert top_shared(1) == shared(1)\n"
                "    assert package.module_only(1) == 2\n"
            )
            cfg = load_create_config(repo="owner/pkg", no_agent=True, dry_run=True)
            state = StageState(root / "work")
            rp = profile_repository(cfg, state, repo, _profile(), PythonAdapter())

        by_path = {component.import_path: component for component in rp.components}
        self.assertIn("pkg.core.shared", by_path)
        self.assertIn("pkg.other.shared", by_path)
        self.assertFalse(any(path.startswith("src.") for path in by_path))
        self.assertEqual(
            by_path["pkg.core.shared"].metadata["public_import_paths"],
            ["pkg.shared", "pkg.sub.shared"],
        )
        self.assertEqual(
            by_path["pkg.core.module_only"].metadata["public_import_paths"],
            ["pkg.module_only"],
        )
        self.assertNotIn(
            "public_import_paths",
            by_path["pkg.other.shared"].metadata,
        )
        self.assertNotIn(
            "external_pkg.shared",
            by_path["pkg.core.shared"].metadata["public_import_paths"],
        )

    def test_trace_profile_excludes_unexercised_and_splits_direct_core(self) -> None:
        # With runtime traces, only executed units are documented;
        # test-referenced -> direct, exercised-but-not-referenced -> core-indirect,
        # unexercised -> dropped (non-core).
        from programgen.modes.forward.profiles import _python_ast_profile

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "pkg").mkdir()
            (repo / "pkg" / "__init__.py").write_text("")
            (repo / "pkg" / "core.py").write_text(
                "def used(x):\n"  # 1
                "    return x + 1\n"  # 2
                "\n"  # 3
                "def dead(y):\n"  # 4
                "    return y - 1\n"  # 5
                "\n"  # 6
                "def helper_indirect(z):\n"  # 7
                "    return z * 2\n"  # 8
            )
            (repo / "tests").mkdir()
            (repo / "tests" / "test_core.py").write_text(
                "from pkg.core import used\n\n\ndef test_u():\n    assert used(1) == 2\n"
            )
            adapter = PythonAdapter()
            tf = adapter.find_test_files(repo)
            traces = {
                "pkg/core.py": {1, 2, 7, 8}
            }  # used + helper_indirect executed; dead not
            comps = _python_ast_profile(repo, tf, traces, {"used"})
        by_name = {c.name: c.classification for c in comps}
        self.assertEqual(by_name.get("used"), "direct")
        self.assertEqual(by_name.get("helper_indirect"), "core-indirect")
        self.assertNotIn("dead", by_name)  # unexercised -> excluded

    def test_trace_profile_falls_back_to_static_without_traces(self) -> None:
        from programgen.modes.forward.profiles import _python_ast_profile

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "pkg").mkdir()
            (repo / "pkg" / "__init__.py").write_text("")
            (repo / "pkg" / "core.py").write_text(
                "def used(x):\n    return x\n\n\ndef dead(y):\n    return y\n"
            )
            (repo / "tests").mkdir()
            (repo / "tests" / "test_core.py").write_text(
                "from pkg.core import used\n\n\ndef test_u():\n    assert used(1)==1\n"
            )
            adapter = PythonAdapter()
            tf = adapter.find_test_files(repo)
            comps = _python_ast_profile(
                repo, tf
            )  # no traces -> static: all public, all direct
        names = {c.name for c in comps}
        self.assertIn("used", names)
        self.assertIn("dead", names)  # static mode keeps unexercised public API
        self.assertTrue(all(c.classification == "direct" for c in comps))


class ForwardDocs(unittest.TestCase):
    def _repo_profile(self):
        from programgen.modes.forward.test_contracts import RepoProfile

        return RepoProfile(
            language="python",
            components=[
                ComponentProfile(
                    name="add",
                    import_path="mypkg.core.add",
                    classification="direct",
                    public_api=["def add(a: int, b: int) -> int"],
                    io_behavior="Return the sum.",
                ),
                ComponentProfile(
                    name="Calc",
                    import_path="mypkg.core.Calc",
                    classification="direct",
                    public_api=[
                        "class Calc:\n    def mul(self, a: int, b: int) -> int"
                    ],
                ),
            ],
            test_symbols=["add", "Calc"],
        )

    def test_generate_document_four_sections_no_leak(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            cfg = load_create_config(repo="owner/mypkg", no_agent=True, dry_run=True)
            state = StageState(root / "work")
            spec = generate_document(
                cfg, state, _ref(), repo, _profile(), self._repo_profile()
            )
        doc = spec.document
        for section in (
            "## Project Overview",
            "## Environment & Project Structure",
            "## API Usage Guide",
            "## Detailed Implementation Nodes",
            "## Submission Constraints",
        ):
            self.assertIn(section, doc)
        self.assertEqual(spec.docs_manifest["source"], "deterministic")
        self.assertIn("def add(a: int, b: int) -> int", doc)
        self.assertIn("class Calc", doc)
        self.assertNotIn("Critic Notes", doc)
        self.assertNotIn("Repair Notes", doc)
        self.assertTrue(spec.docs_manifest["coverage"]["covered"])

    def test_agent_narrative_gets_exact_deterministic_api_reference(self) -> None:
        from programgen.models import CapabilityDoc
        from programgen.modes.forward.document_rendering import (
            _assemble_document,
        )

        component = self._repo_profile().components[0]
        capability = CapabilityDoc(
            capability="Arithmetic workflow",
            components=[component.import_path],
        )
        capability._components = [component]
        capability.final = "Use the arithmetic operation when combining two values."
        capability.draft = "Preserve numeric addition semantics."

        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_python_repo(Path(tmp))
            document = _assemble_document(
                _ref(),
                _profile(),
                repo,
                SimpleNamespace(test_command=None),
                [],
                "Overview.",
                [capability],
                [],
            )

        self.assertIn("Use the arithmetic operation", document)
        self.assertIn("#### Exact API Reference", document)
        self.assertEqual(document.count("def add(a: int, b: int) -> int"), 1)

    def test_agent_required_does_not_fallback_when_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            cfg = load_create_config(repo="owner/mypkg", dry_run=True)
            object.__setattr__(cfg.agent, "run_agent", True)
            object.__setattr__(cfg.forward_docs, "use_agent", True)
            state = StageState(root / "work")
            with (
                patch(
                    "programgen.modes.forward.docs._agent_healthy",
                    return_value=False,
                ),
                self.assertRaisesRegex(
                    RetryableAgentInterruption,
                    "agent-authored forward documentation is required",
                ),
            ):
                generate_document(
                    cfg, state, _ref(), repo, _profile(), self._repo_profile()
                )

    def test_agent_required_retries_when_capability_prose_is_unusable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            cfg = load_create_config(repo="owner/mypkg", dry_run=True)
            object.__setattr__(cfg.agent, "run_agent", True)
            object.__setattr__(cfg.forward_docs, "use_agent", True)
            state = StageState(root / "work")
            failed_response = SimpleNamespace(
                success=False,
                output="",
                error="agent returned no document",
            )
            with (
                patch(
                    "programgen.modes.forward.docs._agent_healthy",
                    return_value=True,
                ),
                patch(
                    "programgen.modes.forward.docs._agent_overview",
                    return_value="Agent-authored overview.",
                ),
                patch(
                    "programgen.agent.run_agent_session",
                    return_value=failed_response,
                ),
                self.assertRaisesRegex(
                    RetryableAgentInterruption,
                    "agent produced no usable documentation",
                ),
            ):
                generate_document(
                    cfg, state, _ref(), repo, _profile(), self._repo_profile()
                )

    def test_sanitize_strips_leaked_critic_notes(self) -> None:
        from programgen.modes.forward.document_rendering import (
            _sanitize_document,
        )

        dirty = (
            "## API Usage Guide\n\nGood content here.\n\n"
            "### Critic Notes\n\n- this is internal scratch\n\n"
            "## Detailed Implementation Nodes\n\nMore good content.\n"
        )
        clean = _sanitize_document(dirty)
        self.assertNotIn("Critic Notes", clean)
        self.assertNotIn("internal scratch", clean)
        self.assertIn("More good content", clean)

    def test_verify_coverage_flags_missing_direct(self) -> None:
        rp = self._repo_profile()
        cov = verify_coverage("nothing here", rp)
        self.assertFalse(cov["covered"])
        self.assertIn("mypkg.core.add", cov["missing_direct"])

    def test_public_import_contract_requires_exact_path_and_is_rendered(self) -> None:
        from programgen.modes.forward.test_contracts import RepoProfile

        component = ComponentProfile(
            name="add",
            import_path="mypkg.core.add",
            classification="direct",
            public_api=["def add(a, b)"],
            metadata={
                "module": "mypkg.core",
                "public_import_paths": ["mypkg.add"],
            },
        )
        rp = RepoProfile(
            language="python",
            components=[component],
            test_symbols=["add"],
        )

        leaf_only = verify_coverage("mypkg.core.add and add", rp)
        self.assertFalse(leaf_only["covered"])
        self.assertEqual(leaf_only["missing_public_imports"], ["mypkg.add"])

        exact = verify_coverage(
            "mypkg.core.add\nfrom mypkg import add\ndef add(a, b)",
            rp,
        )
        self.assertTrue(exact["covered"])
        self.assertEqual(exact["public_import_total"], 1)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            cfg = load_create_config(
                repo="owner/mypkg",
                no_agent=True,
                dry_run=True,
            )
            state = StageState(root / "work")
            spec = generate_document(
                cfg,
                state,
                _ref(),
                repo,
                _profile(),
                rp,
            )
        self.assertIn("from mypkg import add", spec.document)
        self.assertIn("mypkg.add", spec.document)
        self.assertEqual(
            spec.docs_manifest["coverage"]["missing_public_imports"],
            [],
        )

    def test_map_components_to_abilities_groups_by_word_overlap(self) -> None:
        # P1: components map onto the semantic ability whose phrase/description
        # shares the most words with the component name; unmatched -> Additional.
        from programgen.models import ComponentProfile
        from programgen.modes.forward.docs import _map_components_to_abilities
        from programgen.modes.forward.test_contracts import RepoProfile

        rp = RepoProfile(
            language="python",
            components=[
                ComponentProfile(
                    name="connect",
                    import_path="kv.client.connect",
                    classification="direct",
                    public_api=["def connect()"],
                    metadata={"module": "kv.client"},
                ),
                ComponentProfile(
                    name="put",
                    import_path="kv.store.put",
                    classification="direct",
                    public_api=["def put()"],
                    metadata={"module": "kv.store"},
                ),
                ComponentProfile(
                    name="zz",
                    import_path="kv.misc.zz",
                    classification="direct",
                    public_api=["def zz()"],
                    metadata={"module": "kv.misc"},
                ),
            ],
        )
        outline = [
            ("Client connection setup", "Connect and authenticate the client."),
            ("Storage put and get", "Store and fetch values via put and get."),
        ]
        caps = _map_components_to_abilities(outline, rp, max_capabilities=12)
        by_cap = {c.capability: [p.split(".")[-1] for p in c.components] for c in caps}
        self.assertIn("connect", by_cap.get("Client connection setup", []))
        self.assertIn("put", by_cap.get("Storage put and get", []))
        # unmatched 'zz' lands in an Additional bucket, nothing dropped
        self.assertIn("Additional components", by_cap)
        self.assertIn("zz", by_cap["Additional components"])
        # capabilities carry their description (App D)
        self.assertTrue(any(c.description for c in caps))

    def test_capability_prompt_requests_compact_semantic_guidance(self) -> None:
        from programgen.modes.forward.docs import _capability_prompt
        from programgen.modes.forward.document_review import _component_evidence

        component = ComponentProfile(
            name="get",
            import_path="kv.store.get",
            classification="direct",
            public_api=["def get(key: str) -> bytes"],
            metadata={
                "module": "kv.store",
                "error_strings": ["missing key"],
            },
        )
        evidence = _component_evidence([component])

        p = _capability_prompt(
            "Storage ops",
            "Store and fetch values.",
            "overview text",
            evidence,
            Path("/tmp/x.json"),
            previous_ctx="- Client setup: connect",
        )
        self.assertIn("Capability description: Store and fetch values.", p)
        self.assertIn("avoid heavy overlap", p.lower())
        self.assertIn("Client setup: connect", p)
        self.assertIn("programgen.verified-component-evidence.v1", p)
        self.assertIn("authoritative_for_listed_fields", p)
        self.assertIn("intentionally_incomplete", p)
        self.assertIn("def get(key: str) -> bytes", p)
        self.assertIn("missing key", p)
        self.assertIn("target 300-700 words", p)
        self.assertIn("never above 1,200 words", p)
        self.assertIn("Do NOT repeat that API reference", p)
        self.assertNotIn("for EVERY component", p)

    def test_critic_uses_bounded_source_policy_and_host_writes_manifest(self) -> None:
        from programgen.models import CapabilityDoc
        from programgen.modes.forward.document_review import _critic_agent

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            state = StageState(root / "work")
            component = ComponentProfile(
                name="add",
                import_path="mypkg.core.add",
                classification="direct",
                public_api=["def add(a: int, b: int) -> int"],
                metadata={"source_file": "mypkg/core.py"},
            )
            capability = CapabilityDoc(
                capability="Arithmetic workflow",
                components=[component.import_path],
            )
            capability._components = [component]
            cfg = load_create_config(repo="owner/mypkg", dry_run=True)
            object.__setattr__(cfg.agent, "run_agent", True)
            object.__setattr__(cfg.agent, "max_turns", 80)
            object.__setattr__(cfg.forward_docs, "critic_model", "claude-opus-5")
            response = {
                "issues": [
                    {
                        "id": "ordering",
                        "type": "omission",
                        "target": "api_guide",
                        "evidence_ids": [component.import_path],
                        "message": "Ordering is missing.",
                        "required_change": "State the required ordering.",
                    }
                ],
                "sufficient": False,
            }

            with patch(
                "programgen.agent.run_agent_session",
                return_value=SimpleNamespace(
                    success=True,
                    output=f"Review complete.\n```json\n{json.dumps(response)}\n```",
                    error=None,
                ),
            ) as session:
                critic = _critic_agent(
                    cfg,
                    state,
                    repo,
                    capability,
                    "Initial semantic guide.",
                    "Initial implementation notes.",
                    json.dumps({"components": [component.import_path]}),
                )

            call = session.call_args.kwargs
            manifest = json.loads(
                (state.root / "forward" / "critic_Arithmetic_workflow.json").read_text()
            )
        self.assertEqual(call["config"].model, "claude-opus-5")
        self.assertEqual(call["config"].max_turns, 20)
        self.assertEqual(call["config"].tools, ("Read",))
        self.assertEqual(call["config"].tool_read_paths, ("mypkg/core.py",))
        self.assertIsNone(call["manifest_path"])
        self.assertIn("Do not write or edit any file", call["prompt"])
        self.assertEqual(critic["issues"][0]["id"], "ordering")
        self.assertEqual(manifest, critic)

    def test_capability_workers_bound_parallel_chains_and_preserve_cost_scope(
        self,
    ) -> None:
        from programgen.agent.client import (
            _record_generation_attempt,
            generation_cost_scope,
        )
        from programgen.models import CapabilityDoc
        from programgen.modes.forward.docs import _generate_capability_docs

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            state = StageState(root / "work")
            capabilities = [
                CapabilityDoc(capability=f"Capability {index}", components=[])
                for index in range(4)
            ]
            cfg = load_create_config(repo="owner/mypkg", dry_run=True)
            object.__setattr__(cfg.forward_docs, "capability_workers", 2)
            lock = threading.Lock()
            active = 0
            max_active = 0
            prefixes: dict[str, int] = {}

            def run_chain(_config, _state, _repo, cap, _overview, _profile, completed):
                nonlocal active, max_active
                _record_generation_attempt("test-model")
                with lock:
                    active += 1
                    max_active = max(max_active, active)
                    prefixes[cap.capability] = len(completed)
                time.sleep(0.03)
                with lock:
                    active -= 1

            with (
                generation_cost_scope() as cost,
                patch(
                    "programgen.modes.forward.docs._draft_critic_repair",
                    side_effect=run_chain,
                ),
            ):
                _generate_capability_docs(
                    cfg,
                    state,
                    repo,
                    capabilities,
                    "Overview",
                    repo_profile=None,
                )

        self.assertEqual(max_active, 2)
        self.assertEqual(prefixes, {f"Capability {index}": index for index in range(4)})
        self.assertEqual(cost.summary()["sessions_attempted"], 4)
        self.assertEqual(cost.summary()["models"], ["test-model"])

    def test_capability_runs_one_writer_critic_and_complete_repair(self) -> None:
        from programgen.models import CapabilityDoc
        from programgen.modes.forward.docs import _draft_critic_repair

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            state = StageState(root / "work")
            component = self._repo_profile().components[0]
            component.metadata["source_file"] = "mypkg/core.py"
            capability = CapabilityDoc(
                capability="Arithmetic workflow",
                components=[component.import_path],
            )
            capability._components = [component]
            cfg = load_create_config(repo="owner/mypkg", dry_run=True)
            object.__setattr__(cfg.agent, "run_agent", True)
            object.__setattr__(cfg.forward_docs, "divide_conquer_iters", 1)
            issues = [
                {
                    "id": f"issue-{index}",
                    "type": "omission",
                    "target": "api_guide",
                    "evidence_ids": [component.import_path],
                    "message": f"Missing behavior {index}",
                    "required_change": f"Add behavior {index}",
                }
                for index in range(1, 11)
            ]
            prompts: list[str] = []
            session_configs = []

            def run_session(**kwargs):
                prompts.append(kwargs["prompt"])
                session_configs.append(kwargs["config"])
                manifest = kwargs["manifest_path"]
                if len(prompts) == 1:
                    manifest.write_text(
                        json.dumps(
                            {
                                "api_guide": "Initial semantic guide.",
                                "implementation_nodes": "Initial implementation notes.",
                            }
                        )
                    )
                    return SimpleNamespace(success=True, output="", error=None)
                self.assertIsNone(manifest)
                self.assertIn("Initial semantic guide.", kwargs["prompt"])
                self.assertIn("issue-10", kwargs["prompt"])
                return SimpleNamespace(
                    success=True,
                    output=json.dumps(
                        {
                            "api_guide": "Repaired semantic guide.",
                            "implementation_nodes": "Repaired implementation notes.",
                        }
                    ),
                    error=None,
                )

            with (
                patch(
                    "programgen.agent.run_agent_session",
                    side_effect=run_session,
                ) as session,
                patch(
                    "programgen.modes.forward.docs._critic_agent",
                    return_value={"issues": issues, "sufficient": False},
                ) as critic,
            ):
                _draft_critic_repair(
                    cfg,
                    state,
                    repo,
                    capability,
                    "Project overview.",
                    repo_profile=None,
                )

            checkpoint = json.loads(
                (state.root / "forward" / "cap_Arithmetic_workflow.json").read_text()
            )
        self.assertEqual(session.call_count, 2)
        critic.assert_called_once()
        self.assertIn("Verified repository evidence", prompts[0])
        self.assertEqual(session_configs[1].max_turns, 12)
        self.assertEqual(session_configs[1].tools, ("Read",))
        self.assertEqual(session_configs[1].tool_read_paths, ("mypkg/core.py",))
        self.assertEqual(capability.final, "Repaired semantic guide.")
        self.assertEqual(checkpoint["_review"]["status"], "repaired")
        self.assertEqual(len(checkpoint["_review"]["resolved_issue_ids"]), 10)

    def test_sufficient_critic_skips_repair(self) -> None:
        from programgen.models import CapabilityDoc
        from programgen.modes.forward.docs import _draft_critic_repair

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            state = StageState(root / "work")
            component = self._repo_profile().components[0]
            capability = CapabilityDoc(
                capability="Arithmetic workflow",
                components=[component.import_path],
            )
            capability._components = [component]
            cfg = load_create_config(repo="owner/mypkg", dry_run=True)
            object.__setattr__(cfg.agent, "run_agent", True)
            object.__setattr__(cfg.forward_docs, "divide_conquer_iters", 1)

            def write_draft(**kwargs):
                kwargs["manifest_path"].write_text(
                    json.dumps(
                        {
                            "api_guide": "Complete semantic guide.",
                            "implementation_nodes": "Complete implementation notes.",
                        }
                    )
                )
                return SimpleNamespace(success=True, output="", error=None)

            with (
                patch(
                    "programgen.agent.run_agent_session",
                    side_effect=write_draft,
                ) as session,
                patch(
                    "programgen.modes.forward.docs._critic_agent",
                    return_value={"issues": [], "sufficient": True},
                ),
            ):
                _draft_critic_repair(
                    cfg,
                    state,
                    repo,
                    capability,
                    "Project overview.",
                    repo_profile=None,
                )

            checkpoint = json.loads(
                (state.root / "forward" / "cap_Arithmetic_workflow.json").read_text()
            )
        self.assertEqual(session.call_count, 1)
        self.assertEqual(checkpoint["_review"]["status"], "sufficient")

    def test_quality_repair_targets_only_leaking_capability(self) -> None:
        from programgen.models import CapabilityDoc
        from programgen.modes.forward.docs import _quality_repair_targets

        first, second = self._repo_profile().components
        first_cap = CapabilityDoc(
            capability="Addition",
            components=[first.import_path],
        )
        first_cap._components = [first]
        second_cap = CapabilityDoc(
            capability="Multiplication",
            components=[second.import_path],
        )
        second_cap._components = [second]

        targets, global_issues = _quality_repair_targets(
            {
                "leak_scan": {
                    "leaked": True,
                    "findings": [{"component": second.import_path, "fraction": 0.8}],
                },
                "missing_direct": [first.import_path],
                "document": {"length_ok": True, "missing_sections": []},
            },
            [first_cap, second_cap],
        )

        self.assertNotIn("Addition", targets)
        self.assertEqual(len(targets["Multiplication"]), 1)
        deterministic = next(
            issue
            for issue in global_issues
            if issue["type"] == "deterministic-contract"
        )
        self.assertEqual(deterministic["mapped_capabilities"], ["Addition"])

    def test_targeted_quality_repair_reuses_unaffected_manifest(self) -> None:
        from programgen.models import CapabilityDoc
        from programgen.modes.base import SpecArtifacts
        from programgen.modes.forward.docs import repair_document

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            state = StageState(root / "work")
            forward = state.root / "forward"
            forward.mkdir(parents=True)
            (forward / "overview.json").write_text(
                json.dumps({"overview": "Existing overview."})
            )
            first, second = self._repo_profile().components
            capabilities = []
            for name, component in (("Addition", first), ("Multiplication", second)):
                cap = CapabilityDoc(
                    capability=name,
                    components=[component.import_path],
                    final=f"Existing {name} guide.",
                    draft=f"Existing {name} nodes.",
                    coverage_ok=True,
                )
                cap._components = [component]
                capabilities.append(cap)
                (forward / f"cap_{name}.json").write_text(
                    json.dumps(
                        {
                            "api_guide": cap.final,
                            "implementation_nodes": cap.draft,
                            "_review": {"status": "sufficient"},
                        }
                    )
                )
            unaffected = forward / "cap_Addition.json"
            unaffected_before = unaffected.read_bytes()
            previous = SpecArtifacts(
                document="## Project Overview\n\nExisting overview.\n",
                capability_docs=capabilities,
                docs_manifest={"source": "claude-code-sdk"},
            )
            cfg = load_create_config(repo="owner/mypkg", dry_run=True)

            with patch(
                "programgen.modes.forward.docs._repair_capability_agent",
                return_value=("Repaired Multiplication guide.", "Repaired nodes."),
            ) as repair:
                spec = repair_document(
                    cfg,
                    state,
                    _ref(),
                    repo,
                    _profile(),
                    self._repo_profile(),
                    previous,
                    {
                        "leak_scan": {
                            "leaked": True,
                            "findings": [
                                {"component": second.import_path, "fraction": 0.8}
                            ],
                        },
                        "document": {"length_ok": True, "missing_sections": []},
                    },
                )

            repaired_checkpoint = json.loads(
                (forward / "cap_Multiplication.json").read_text()
            )
            unaffected_after = unaffected.read_bytes()
        repair.assert_called_once()
        self.assertEqual(unaffected_before, unaffected_after)
        self.assertEqual(repaired_checkpoint["_review"]["status"], "quality-repaired")
        self.assertEqual(
            spec.docs_manifest["repair"]["targeted_capabilities"],
            ["Multiplication"],
        )
        self.assertIn("Repaired Multiplication guide.", spec.document)

    def test_repair_promotion_reuses_environment_and_passes_report(self) -> None:
        from programgen.modes.base import SpecArtifacts
        from programgen.modes.forward.mode import ForwardMode

        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_create_config(repo="owner/mypkg", dry_run=True)
            mode = ForwardMode(cfg, StageState(Path(tmp) / "work"), _ref())
            previous_spec = SpecArtifacts(document="old")
            repaired_spec = SpecArtifacts(document="new")
            environment = object()
            report = {"leak_scan": {"leaked": True}}
            previous = SimpleNamespace(
                reference="reference",
                tests="tests",
                spec=previous_spec,
                environment=environment,
                metadata={"repair_report": report},
            )
            buildability = SimpleNamespace(
                accepted=True,
                reason=None,
                mode="forward",
            )

            with (
                patch.object(mode, "repair_spec", return_value=repaired_spec) as repair,
                patch.object(
                    mode,
                    "prepare_environment",
                    side_effect=AssertionError("environment must be reused"),
                ),
            ):
                promotion = mode.promote(
                    buildability,
                    previous=previous,
                    feedback=("remove source leakage",),
                )

        repair.assert_called_once_with("reference", "tests", previous_spec, report)
        self.assertIs(promotion.environment, environment)
        self.assertEqual(promotion.spec.document, "new")
        self.assertTrue(promotion.metadata["repair_report_provided"])

    def test_repair_coordinator_passes_full_quality_report(self) -> None:
        from unittest.mock import Mock

        from programgen.models import PromotionResult, QualityDecision
        from programgen.pipeline import RepairCoordinator

        first_promotion = PromotionResult(
            buildability=object(),
            reference=None,
            tests=None,
            spec=None,
            environment=None,
        )
        second_promotion = PromotionResult(
            buildability=object(),
            reference=None,
            tests=None,
            spec=None,
            environment=None,
        )
        report = {"missing_direct": ["mypkg.core.add"]}
        handler = Mock()
        handler.promote.side_effect = [first_promotion, second_promotion]
        handler.evaluate_quality.side_effect = [
            QualityDecision(
                status="repairable",
                report=report,
                feedback=("document must cover every direct component",),
            ),
            QualityDecision(
                status="accepted", report={"recommended_for_training": True}
            ),
        ]

        outcome = RepairCoordinator(max_repairs=1).run(handler, object())

        self.assertIs(outcome.promotion, second_promotion)
        self.assertEqual(outcome.repair_count, 1)
        self.assertEqual(
            handler.promote.call_args_list[1]
            .kwargs["previous"]
            .metadata["repair_report"],
            report,
        )

    def test_capabilities_do_not_collapse_across_modules(self) -> None:
        from programgen.modes.forward.test_contracts import RepoProfile

        rp = RepoProfile(
            language="python",
            components=[
                ComponentProfile(
                    name="add",
                    import_path="mypkg.core.add",
                    classification="direct",
                    public_api=["def add()"],
                ),
                ComponentProfile(
                    name="load",
                    import_path="mypkg.io.load",
                    classification="direct",
                    public_api=["def load()"],
                ),
            ],
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            cfg = load_create_config(repo="owner/mypkg", no_agent=True, dry_run=True)
            state = StageState(root / "work")
            spec = generate_document(cfg, state, _ref(), repo, _profile(), rp)
        self.assertIn("mypkg.core", spec.docs_manifest["capabilities"])
        self.assertIn("mypkg.io", spec.docs_manifest["capabilities"])


class ForwardEnvGate(unittest.TestCase):
    def _setup(self, root: Path):
        repo = _make_python_repo(root)
        cfg = load_create_config(repo="owner/mypkg", dry_run=True)
        # These tests inject measured reports; they do not validate image builds.
        object.__setattr__(cfg.runtime, "backend", "local")
        state = StageState(root / "work")
        env = build_repo_env(
            cfg, state, _ref(), repo, _profile(), PythonAdapter().test_command
        )
        return cfg, state, repo, env

    def test_python_toolchain_includes_common_native_build_tools(self) -> None:
        from programgen.modes.forward.env import _toolchain

        rendered = _toolchain(_profile(), runtime_provided=True)

        self.assertIn("build-essential", rendered)
        self.assertIn("pkg-config", rendered)
        self.assertIn("cmake", rendered)
        self.assertIn("ninja-build", rendered)

    def test_gate_rejects_low_pass_rate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, env = self._setup(Path(tmp))
            res = repo_selection_gate(
                cfg,
                state,
                repo,
                env,
                injected_report={"passed": 85, "total": 100, "coverage": 0.9},
            )
        self.assertFalse(res["passed"])

    def test_gate_rejects_low_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, env = self._setup(Path(tmp))
            res = repo_selection_gate(
                cfg,
                state,
                repo,
                env,
                injected_report={"passed": 100, "total": 100, "coverage": 0.40},
            )
        self.assertFalse(res["passed"])

    def test_gate_rejects_missing_python_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, env = self._setup(Path(tmp))
            res = repo_selection_gate(
                cfg,
                state,
                repo,
                env,
                injected_report={"passed": 100, "total": 100, "coverage": None},
            )
        self.assertFalse(res["passed"])
        self.assertEqual(res["failure_kind"], "coverage-unavailable")

    def test_gate_accepts_when_thresholds_met(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, env = self._setup(Path(tmp))
            res = repo_selection_gate(
                cfg,
                state,
                repo,
                env,
                injected_report={"passed": 95, "total": 100, "coverage": 0.60},
            )
        self.assertTrue(res["passed"])
        self.assertEqual(res["measured_test_count"], 100)

    def test_gate_rejects_fewer_than_twenty_measured_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, env = self._setup(Path(tmp))
            res = repo_selection_gate(
                cfg,
                state,
                repo,
                env,
                injected_report={"passed": 19, "total": 19, "coverage": 0.90},
            )
        self.assertFalse(res["passed"])
        self.assertEqual(res["failure_kind"], "measured-test-count-below-threshold")

    def test_gate_accepts_exactly_twenty_measured_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, env = self._setup(Path(tmp))
            res = repo_selection_gate(
                cfg,
                state,
                repo,
                env,
                injected_report={"passed": 20, "total": 20, "coverage": 0.90},
            )
        self.assertTrue(res["passed"])

    def test_gate_gives_a_broken_limiter_its_own_reason(self) -> None:
        """The pool tag has to be decided where the adapter is known.

        Deciding it later (quality gate) costs a document, an agent run and an
        image build first. Both languages are tagged hard here -- 900 executed
        tests is 900 either way -- but the reasons must differ: Go is
        permanently hard, while Python over budget means the in-image limiter
        failed and the published denominator is wrong.
        """
        from programgen.modes.forward.test_contracts import GoAdapter

        report = {"passed": 900, "total": 900, "coverage": 0.90}
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, env = self._setup(Path(tmp))
            budget = cfg.env.max_measured_tests
            go = repo_selection_gate(
                cfg,
                state,
                repo,
                env,
                injected_report=dict(report),
                adapter=GoAdapter(max_measured_tests=budget),
            )
            py = repo_selection_gate(
                cfg,
                state,
                repo,
                env,
                injected_report=dict(report),
                adapter=PythonAdapter(max_measured_tests=budget),
            )
        self.assertTrue(go["passed"])  # tagged, not rejected
        self.assertEqual(go["pool"], "hard")
        self.assertEqual(go["pool_reason"], "measured-test-count-over-limit")
        self.assertTrue(py["passed"])
        self.assertEqual(py["pool"], "hard")
        self.assertEqual(py["pool_reason"], "measured-test-limiter-ineffective")

    def test_docker_timeout_decodes_partial_byte_output(self) -> None:
        from programgen.modes.forward.measurement import _docker_run_tests

        timeout = subprocess.TimeoutExpired(
            cmd=["docker", "run"],
            timeout=1,
            output=b"21 passed\n",
            stderr=b"partial stderr\n",
        )
        removed = subprocess.CompletedProcess(
            args=["docker", "rm"], returncode=0, stdout="", stderr=""
        )
        with tempfile.TemporaryDirectory() as tmp:
            state = StageState(Path(tmp) / "work")
            with patch(
                "programgen.modes.forward.measurement.subprocess.run",
                side_effect=[timeout, removed],
            ):
                output = _docker_run_tests(
                    "example:env", "/workspace/repo", "pytest", state, 1
                )

            logged = (state.logs_dir / "forward_measured_tests.log").read_text()

        self.assertIn("21 passed", output)
        self.assertIn("partial stderr", output)
        self.assertIn("measured tests timed out after 1s", output)
        self.assertEqual(output, logged)

    def test_partial_pytest_summary_cannot_hide_measured_timeout(self) -> None:
        from programgen.modes.forward.measurement import _run_tests_measured

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            cfg = load_create_config(repo="owner/mypkg", dry_run=True)
            state = StageState(root / "work")
            env = RepoEnv(
                image_tag="example:env",
                workdir="/workspace/repo",
                test_command=["python3", "-m", "pytest", "-vv"],
                repo="owner/mypkg",
                commit=_ref().commit,
                language="python",
                user="root",
                built=True,
            )
            with (
                patch(
                    "programgen.modes.forward.env.shutil.which",
                    return_value="/usr/bin/docker",
                ),
                patch(
                    "programgen.modes.forward.measurement._docker_run_tests",
                    return_value=(
                        "21 passed in 1200.00s\n"
                        "[programgen] measured tests timed out after 1200s"
                    ),
                ),
            ):
                report = _run_tests_measured(cfg, repo, env, state)

        self.assertEqual(report["passed"], 21)
        self.assertEqual(report["total"], 21)
        self.assertEqual(report["failure_kind"], "test_timeout")

    def test_gate_rejects_incomplete_report_even_when_thresholds_met(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, env = self._setup(Path(tmp))
            res = repo_selection_gate(
                cfg,
                state,
                repo,
                env,
                injected_report={
                    "passed": 95,
                    "total": 100,
                    "coverage": 0.60,
                    "failure_kind": "test_output_unparsed",
                    "failure_summary": "test process exited before completing (exit code 2)",
                },
            )
        self.assertFalse(res["passed"])

    def test_gate_reports_environment_build_root_cause(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, env = self._setup(Path(tmp))
            env = RepoEnv(**{**env.__dict__, "built": False})
            state.log(
                "forward_env_build.log",
                "error: pg_config executable not found\nsubprocess-exited-with-error\n",
            )
            with patch(
                "programgen.modes.forward.env._run_tests_measured",
                return_value=None,
            ):
                res = repo_selection_gate(cfg, state, repo, env)

        self.assertFalse(res["passed"])
        self.assertEqual(res["mode"], "environment-build")
        self.assertEqual(res["failure_kind"], "missing_system_dependency")
        self.assertIn("pg_config", res["failure_summary"])


    def test_recipe_reuses_valid_build_precheck_without_remeasurement(self) -> None:
        import shutil

        from programgen.execution.runtime import resolve_runtime
        from programgen.modes.forward.mode import ForwardMode

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source_repo = _make_python_repo(root / "source")
            cfg = load_create_config(
                repo="owner/mypkg",
                mode="forward",
                no_agent=True,
                dry_run=True,
            )
            state = StageState(root / "work")
            manifest = resolve_runtime(source_repo, _profile(), cfg.runtime)
            raw_path = root / "precheck.log"
            raw_path.write_text("20 passed\nCOVERAGE_PERCENT=75.0000\n")
            traces_path = root / "coverage-traces.json"
            traces_path.write_text(json.dumps({"mypkg/core.py": [1, 2, 3]}))
            validated_provision = PythonAdapter().provision_command(source_repo)
            artifact_path = root / "forward-precheck.json"
            artifact_path.write_text(
                json.dumps(
                    {
                        "schema_version": 8,
                        "commit": _ref().commit,
                        "runtime_manifest": manifest,
                        "selection_policy": {
                            "version": 6,
                            "unit_test_pass_rate_min": cfg.env.unit_test_pass_rate_min,
                            "coverage_min": cfg.env.coverage_min,
                            "min_measured_tests": cfg.env.min_measured_tests,
                            "offline_measured_tests": cfg.env.block_network,
                        },
                        "selection": {
                            "passed": True,
                            "pass_rate": 1.0,
                            "coverage": 0.75,
                            "measured_test_count": 20,
                            "min_measured_tests": 20,
                        },
                        "raw_output_path": str(raw_path),
                        "coverage_traces_path": str(traces_path),
                        # Must match the adapter the mode builds, which carries
                        # the configured measured-test budget.
                        "test_command": PythonAdapter(
                            max_measured_tests=cfg.env.max_measured_tests
                        ).test_command_for_files(
                            source_repo,
                            PythonAdapter().find_test_files(source_repo),
                        ),
                        "provision_command": validated_provision,
                    }
                )
            )
            object.__setattr__(cfg, "precheck_artifact", artifact_path)

            def fake_clone(_ref_value, destination):
                if destination.exists():
                    shutil.rmtree(destination)
                shutil.copytree(source_repo, destination)

            recipe = ForwardMode(cfg, state, _ref())
            with (
                patch(
                    "programgen.modes.forward.mode.clone_at_ref",
                    side_effect=fake_clone,
                ),
                patch(
                    "programgen.modes.forward.mode.repo_selection_gate",
                    side_effect=AssertionError("measured gate must not rerun"),
                ),
            ):
                reference = recipe.acquire_reference()

        self.assertEqual(reference.extra["selection"]["mode"], "prechecked")
        self.assertIn("20 passed", reference.extra["selection"]["raw_output"])
        self.assertEqual(
            reference.repo_env.runtime_manifest["fingerprint"], manifest["fingerprint"]
        )
        self.assertEqual(reference.repo_env.provision_command, validated_provision)

    def _go_precheck_reuse(self, artifact_selection: dict):
        """Replay a Go precheck artifact through ``check_buildability``.

        Go/Rust/Native/Node test commands did not change in this series, so an
        artifact recorded before the budget existed still matches today's policy
        and is replayed verbatim. ``repo_selection_gate`` is patched to explode
        so that a fresh measurement cannot be mistaken for a successful replay.
        """
        from programgen.execution.runtime import resolve_runtime
        from programgen.models import StaticResult
        from programgen.modes.forward.mode import (
            ForwardMode,
            _selection_policy,
        )
        from programgen.modes.forward.test_contracts import GoAdapter

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            (repo / "pkg").mkdir(parents=True)
            (repo / "go.mod").write_text("module example.com/pkg\n\ngo 1.21\n")
            (repo / "pkg" / "calc.go").write_text(
                "package pkg\n\nfunc Add(a, b int) int { return a + b }\n"
            )
            (repo / "pkg" / "calc_test.go").write_text(
                'package pkg\n\nimport "testing"\n\n'
                "func TestAdd(t *testing.T) {\n"
                "\tif Add(1, 2) != 3 {\n\t\tt.Fatal()\n\t}\n}\n"
            )
            profile = ProjectProfile(language="go", build_system="go")
            cfg = load_create_config(
                repo="owner/mypkg",
                mode="forward",
                no_agent=True,
                dry_run=True,
            )
            state = StageState(root / "work")
            manifest = resolve_runtime(repo, profile, cfg.runtime)
            adapter = GoAdapter(max_measured_tests=cfg.env.max_measured_tests)
            test_command = adapter.test_command_for_files(
                repo, adapter.find_test_files(repo)
            )
            provision_command = adapter.provision_command(repo)
            raw_path = root / "precheck.log"
            raw_path.write_text("ok example.com/pkg\n")
            traces_path = root / "coverage-traces.json"
            traces_path.write_text(json.dumps({}))
            artifact_path = root / "forward-precheck.json"
            artifact_path.write_text(
                json.dumps(
                    {
                        "schema_version": 8,
                        "commit": _ref().commit,
                        "runtime_manifest": manifest,
                        "selection_policy": _selection_policy(cfg),
                        "selection": {
                            "passed": True,
                            "pass_rate": 1.0,
                            "coverage": None,
                            "min_measured_tests": cfg.env.min_measured_tests,
                            **artifact_selection,
                        },
                        "raw_output_path": str(raw_path),
                        "coverage_traces_path": str(traces_path),
                        "test_command": test_command,
                        "provision_command": provision_command,
                    }
                )
            )
            object.__setattr__(cfg, "precheck_artifact", artifact_path)
            repo_env = RepoEnv(
                image_tag="pgwob/owner-mypkg:env",
                workdir="/workspace/repo",
                test_command=test_command,
                repo=_ref().url,
                commit=_ref().commit,
                language="go",
                provision_command=provision_command,
                runtime_manifest=manifest,
            )
            static = StaticResult(
                ref=_ref(),
                repo_path=repo,
                profile=profile,
                runtime_manifest=manifest,
                work_dir=root / "work",
            )
            recipe = ForwardMode(cfg, state, _ref())
            with (
                patch(
                    "programgen.modes.forward.mode.build_repo_env",
                    return_value=repo_env,
                ),
                patch(
                    "programgen.modes.forward.mode.repo_selection_gate",
                    side_effect=AssertionError("measured gate must not rerun"),
                ),
            ):
                return recipe.check_buildability(static)

    def test_precheck_reuse_still_tags_an_over_budget_unnarrowable_suite(self) -> None:
        """A reused artifact has to pass the same pool tagging as a fresh one.

        The replayed selection carries 900 measured tests and no ``pool`` key.
        Tagging only inside ``repo_selection_gate`` would publish it as standard.
        """
        result = self._go_precheck_reuse({"measured_test_count": 900})

        selection = result.artifacts["_selection"]
        self.assertEqual(selection["mode"], "prechecked")
        self.assertEqual(selection["pool"], "hard")
        self.assertEqual(selection["pool_reason"], "measured-test-count-over-limit")
        self.assertEqual(result.artifacts["selection"]["pool"], "hard")

    def test_precheck_reuse_keeps_a_reason_recorded_by_another_producer(self) -> None:
        """Re-tagging on replay may only fill a blank, never overwrite.

        This call site can see the test budget and nothing else, so recomputing
        over a recorded reason silently drops whatever the other producers of
        this key wrote -- the document-contract budget lands on the same pair.
        """
        result = self._go_precheck_reuse(
            {
                "measured_test_count": 20,
                "pool": "hard",
                "pool_reason": "document-contract-exceeds-budget",
            }
        )

        selection = result.artifacts["_selection"]
        self.assertEqual(selection["pool"], "hard")
        self.assertEqual(selection["pool_reason"], "document-contract-exceeds-budget")

    def test_stale_precheck_policy_or_missing_sidecar_is_rejected(self) -> None:
        from programgen.execution.runtime import resolve_runtime
        from programgen.modes.forward.mode import _load_precheck_artifact

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root / "source")
            cfg = load_create_config(repo="owner/mypkg", mode="forward")
            manifest = resolve_runtime(repo, _profile(), cfg.runtime)
            test_command = PythonAdapter().test_command_for(repo)
            provision_command = PythonAdapter().provision_command(repo)
            policy = {
                "version": 6,
                "unit_test_pass_rate_min": cfg.env.unit_test_pass_rate_min,
                "coverage_min": cfg.env.coverage_min,
                "min_measured_tests": cfg.env.min_measured_tests,
                "offline_measured_tests": cfg.env.block_network,
            }
            raw_path = root / "precheck.log"
            raw_path.write_text("2 passed\n")
            traces_path = root / "coverage-traces.json"
            traces_path.write_text(json.dumps({"mypkg/core.py": [1, 2]}))
            artifact_path = root / "forward-precheck.json"
            artifact_path.write_text(
                json.dumps(
                    {
                        "schema_version": 8,
                        "commit": _ref().commit,
                        "runtime_manifest": manifest,
                        "selection_policy": policy,
                        "selection": {
                            "passed": True,
                            "pass_rate": 1.0,
                            "coverage": 0.75,
                            "measured_test_count": 20,
                            "min_measured_tests": 20,
                        },
                        "raw_output_path": str(raw_path),
                        "coverage_traces_path": str(traces_path),
                        "test_command": test_command,
                        "provision_command": provision_command,
                    }
                )
            )

            stale_policy = {**policy, "coverage_min": policy["coverage_min"] + 0.1}
            self.assertEqual(
                _load_precheck_artifact(
                    artifact_path,
                    _ref().commit,
                    test_command=test_command,
                    provision_command=provision_command,
                    runtime_manifest=manifest,
                    selection_policy=stale_policy,
                ),
                {},
            )
            self.assertEqual(
                _load_precheck_artifact(
                    artifact_path,
                    _ref().commit,
                    test_command=test_command,
                    provision_command=["true"],
                    runtime_manifest=manifest,
                    selection_policy=policy,
                ),
                {},
            )
            traces_path.unlink()
            self.assertEqual(
                _load_precheck_artifact(
                    artifact_path,
                    _ref().commit,
                    test_command=test_command,
                    provision_command=provision_command,
                    runtime_manifest=manifest,
                    selection_policy=policy,
                ),
                {},
            )

    def test_legacy_precheck_is_reusable_when_the_budget_knob_is_off(self) -> None:
        """``max_measured_tests = 0`` is "no cap", not "the tightest cap".

        This is the reuse admission read point. Reading the knob as ``value or
        0`` turns an operator's explicit "off" into a bound of zero, which every
        recorded count exceeds -- so switching the cap off silently rejects each
        v6 artifact instead of admitting it.
        """
        from programgen.execution.runtime import resolve_runtime
        from programgen.modes.forward.mode import (
            _load_precheck_artifact,
            _selection_policy,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root / "source")
            cfg = load_create_config(repo="owner/mypkg", mode="forward")
            manifest = resolve_runtime(repo, _profile(), cfg.runtime)
            test_command = PythonAdapter().test_command_for(repo)
            provision_command = PythonAdapter().provision_command(repo)
            raw_path = root / "precheck.log"
            raw_path.write_text("400 passed\n")
            traces_path = root / "coverage-traces.json"
            traces_path.write_text(json.dumps({"mypkg/core.py": [1, 2]}))
            artifact_path = root / "forward-precheck.json"
            artifact_path.write_text(
                json.dumps(
                    {
                        "schema_version": 8,
                        "commit": _ref().commit,
                        "runtime_manifest": manifest,
                        "selection_policy": {
                            "version": 6,
                            "unit_test_pass_rate_min": cfg.env.unit_test_pass_rate_min,
                            "coverage_min": cfg.env.coverage_min,
                            "min_measured_tests": cfg.env.min_measured_tests,
                            "offline_measured_tests": cfg.env.block_network,
                        },
                        "selection": {
                            "passed": True,
                            "pass_rate": 1.0,
                            "coverage": 0.75,
                            "measured_test_count": 400,
                            "min_measured_tests": 20,
                        },
                        "raw_output_path": str(raw_path),
                        "coverage_traces_path": str(traces_path),
                        "test_command": test_command,
                        "provision_command": provision_command,
                    }
                )
            )

            def load() -> dict:
                return _load_precheck_artifact(
                    artifact_path,
                    _ref().commit,
                    test_command=test_command,
                    provision_command=provision_command,
                    runtime_manifest=manifest,
                    selection_policy=_selection_policy(cfg),
                )

            object.__setattr__(cfg.env, "max_measured_tests", 0)
            self.assertEqual(load().get("schema_version"), 8)

            # The other half of the contract: a cap that IS on still rejects a
            # legacy artifact recorded above it.
            object.__setattr__(cfg.env, "max_measured_tests", 350)
            self.assertEqual(load(), {})

    def test_missing_precheck_falls_back_to_measured_gate(self) -> None:
        import shutil

        from programgen.modes.forward.mode import ForwardMode

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source_repo = _make_python_repo(root / "source")
            cfg = load_create_config(
                repo="owner/mypkg",
                mode="forward",
                no_agent=True,
                dry_run=True,
            )
            object.__setattr__(cfg, "precheck_artifact", root / "missing.json")
            state = StageState(root / "work")

            def fake_clone(_ref_value, destination):
                if destination.exists():
                    shutil.rmtree(destination)
                shutil.copytree(source_repo, destination)

            recipe = ForwardMode(cfg, state, _ref())
            measured_selection = {
                "passed": True,
                "pass_rate": 1.0,
                "coverage": 0.75,
                "raw_output": "2 passed",
                "coverage_traces": None,
            }
            with (
                patch(
                    "programgen.modes.forward.mode.clone_at_ref",
                    side_effect=fake_clone,
                ),
                patch(
                    "programgen.modes.forward.mode.repo_selection_gate",
                    return_value=measured_selection,
                ) as measured,
            ):
                reference = recipe.acquire_reference()

        measured.assert_called_once()
        # The adapter decides whether an over-budget count is recoverable, so
        # losing it here silently demotes every over-budget Python repo to hard.
        self.assertIsInstance(measured.call_args.kwargs["adapter"], PythonAdapter)
        self.assertEqual(reference.extra["selection"], measured_selection)


    def test_pypi_name_from_pyproject(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, env = self._setup(Path(tmp))
        self.assertEqual(env.pypi_name, "mypkg")


class ForwardQuality(unittest.TestCase):
    _MEASURED_SELECTION = {
        "passed": True,
        "pass_rate": 1.0,
        "measured_test_count": 20,
        "min_measured_tests": 20,
    }

    def _bits(self, root: Path):
        repo = _make_python_repo(root)
        cfg = load_create_config(repo="owner/mypkg", no_agent=True, dry_run=True)
        object.__setattr__(cfg.runtime, "backend", "local")
        # tiny fixture can't reach the production default length; relax for logic test
        object.__setattr__(cfg.forward_docs, "min_document_words", 50)
        state = StageState(root / "work")
        adapter = PythonAdapter()
        rp = profile_repository(cfg, state, repo, _profile(), adapter)
        tests = collect_repo_tests(cfg, state, repo, _profile(), adapter)
        spec = generate_document(cfg, state, _ref(), repo, _profile(), rp, tests=tests)
        env_obj = build_repo_env(
            cfg, state, _ref(), repo, _profile(), adapter.test_command
        )
        ref_art = ReferenceArtifacts(
            repo_path=repo, profile=_profile(), repo_env=env_obj
        )
        return cfg, state, repo, rp, tests, spec, ref_art

    def test_gate_passes_on_good_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            sel = dict(self._MEASURED_SELECTION)
            q = forward_quality_gate(cfg, state, ref_art, tests, spec, sel, rp)
        self.assertTrue(q["recommended_for_training"])
        self.assertFalse(q["leak_scan"]["leaked"])
        self.assertGreater(q["public_import_total"], 0)
        self.assertEqual(q["missing_public_imports"], [])

    def test_hard_pool_is_published_with_a_tag_instead_of_rejected(self) -> None:
        """A hard task still ships; downstream filters on the tag.

        The budget is a pool boundary, not an admissibility rule, so it must not
        set ``rejection_reason`` or clear ``recommended_for_training``.
        """
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            sel = dict(self._MEASURED_SELECTION)
            sel["measured_test_count"] = 900
            sel["pool"] = "hard"
            sel["pool_reason"] = "measured-test-count-over-limit"
            q = forward_quality_gate(cfg, state, ref_art, tests, spec, sel, rp)
        self.assertEqual(q["pool"], "hard")
        self.assertEqual(q["pool_reason"], "measured-test-count-over-limit")
        self.assertTrue(q["tests_publishable"])
        self.assertTrue(q["recommended_for_training"])
        self.assertIsNone(q["rejection_reason"])

    def test_untagged_selection_reports_the_standard_pool(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            q = forward_quality_gate(
                cfg, state, ref_art, tests, spec, dict(self._MEASURED_SELECTION), rp
            )
        self.assertEqual(q["pool"], "standard")
        self.assertIsNone(q["pool_reason"])

    def test_untagged_over_budget_measurement_is_demoted_to_hard(self) -> None:
        """The budget invariant needs one enforcement point that always runs.

        ``measured_test_count`` is what the image actually executed, so a count
        over the budget on a narrowable language means the in-image limiter did
        not take effect. That must be observable rather than shipped silently
        into the standard pool -- but it is still a pool move, not a rejection.
        The verdict is written back into the selection: the report and the
        published ``selection.json`` are both shipped, so they cannot disagree.
        """
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            sel = dict(self._MEASURED_SELECTION)
            sel["measured_test_count"] = 900
            q = forward_quality_gate(cfg, state, ref_art, tests, spec, sel, rp)
        self.assertEqual(q["pool"], "hard")
        self.assertEqual(q["pool_reason"], "measured-test-count-over-limit")
        self.assertEqual(sel["pool"], "hard")
        self.assertEqual(sel["pool_reason"], "measured-test-count-over-limit")
        self.assertIsNone(q["rejection_reason"])
        self.assertTrue(q["tests_publishable"])
        self.assertTrue(q["recommended_for_training"])

    def test_a_recorded_reason_survives_a_selection_without_a_pool_key(self) -> None:
        """Both re-tag guards have to key on the same field.

        The reuse path fills a blank ``pool_reason``; this one asked about
        ``pool``. A selection carrying a reason but no pool key -- what another
        producer of the pair writes -- was therefore re-annotated here, and the
        recorded reason was overwritten with ``None``.
        """
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            sel = dict(self._MEASURED_SELECTION)
            sel["pool_reason"] = "document-contract-exceeds-budget"
            q = forward_quality_gate(cfg, state, ref_art, tests, spec, sel, rp)
        self.assertEqual(q["pool_reason"], "document-contract-exceeds-budget")
        self.assertEqual(sel["pool_reason"], "document-contract-exceeds-budget")

    def test_a_disabled_budget_publishes_a_large_suite_as_standard(self) -> None:
        """``max_measured_tests = 0`` disables the cap on every read point.


        Reading the knob as ``value or 350`` turns an explicit "off" back into
        the default bound, so the deployment that switched the cap off would
        still see its large suites demoted -- with no trace of why.
        """
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            object.__setattr__(cfg.env, "max_measured_tests", 0)
            sel = dict(self._MEASURED_SELECTION)
            sel["measured_test_count"] = 900
            q = forward_quality_gate(cfg, state, ref_art, tests, spec, sel, rp)
        self.assertEqual(q["pool"], "standard")
        self.assertIsNone(q["pool_reason"])
        self.assertEqual(q["max_measured_tests"], 0)

    def test_gate_rejects_deterministic_docs_when_agent_is_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            object.__setattr__(cfg.agent, "run_agent", True)
            object.__setattr__(cfg.forward_docs, "use_agent", True)
            selection = dict(self._MEASURED_SELECTION)
            q = forward_quality_gate(cfg, state, ref_art, tests, spec, selection, rp)

            from programgen.modes.forward.mode import ForwardMode

            recipe = ForwardMode(cfg, state, _ref())
            with patch.object(recipe, "quality_gate", return_value=q):
                decision = recipe.evaluate_quality(
                    SimpleNamespace(
                        reference=None,
                        tests=None,
                        spec=None,
                        environment=None,
                    )
                )

        self.assertFalse(q["recommended_for_training"])
        self.assertEqual(q["doc_source"], "deterministic")
        self.assertTrue(q["agent_docs_required"])
        self.assertFalse(q["doc_source_ok"])
        self.assertEqual(q["rejection_reason"], "agent-document-required")
        self.assertEqual(decision.status, "repairable")
        self.assertIn("configured agent", " ".join(decision.feedback))

    def test_gate_accepts_measured_suite_when_static_test_ids_are_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            tests.test_manifest["test_count"] = 0
            tests.test_manifest["unit_test"] = []
            q = forward_quality_gate(
                cfg,
                state,
                ref_art,
                tests,
                spec,
                dict(self._MEASURED_SELECTION),
                rp,
            )
        self.assertTrue(q["recommended_for_training"])
        self.assertGreater(q["test_file_count"], 0)
        self.assertEqual(q["test_count"], 20)
        self.assertEqual(q["test_count_source"], "measured-suite")

    def test_gate_fails_when_selection_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            selection = {
                **self._MEASURED_SELECTION,
                "passed": False,
            }
            q = forward_quality_gate(cfg, state, ref_art, tests, spec, selection, rp)
        self.assertFalse(q["recommended_for_training"])
        self.assertEqual(q["rejection_reason"], "selection-gate-failed")

    def test_gate_fails_when_test_patch_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            tests.test_manifest["test_patch"] = ""
            q = forward_quality_gate(
                cfg, state, ref_art, tests, spec, dict(self._MEASURED_SELECTION), rp
            )
        self.assertFalse(q["recommended_for_training"])
        self.assertFalse(q["test_patch_present"])
        self.assertFalse(q["tests_publishable"])
        self.assertEqual(q["rejection_reason"], "missing-test-patch")

    def test_gate_fails_when_no_test_ids_or_files_exist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            tests.test_manifest["test_count"] = 0
            tests.test_manifest["unit_test"] = []
            tests.test_manifest["test_files"] = []
            selection = {**self._MEASURED_SELECTION, "measured_test_count": 0}
            q = forward_quality_gate(cfg, state, ref_art, tests, spec, selection, rp)
        self.assertFalse(q["recommended_for_training"])
        self.assertEqual(q["test_count"], 0)
        self.assertFalse(q["tests_publishable"])
        self.assertEqual(q["rejection_reason"], "insufficient-measured-tests")

    def test_gate_rejects_nonportable_final_test_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            tests.test_manifest["test_payload_contract"] = {
                **tests.test_manifest["test_payload_contract"],
                "nonportable_absolute_paths": [
                    "/mnt/shared/team/project/run/case"
                ],
            }
            q = forward_quality_gate(
                cfg,
                state,
                ref_art,
                tests,
                spec,
                dict(self._MEASURED_SELECTION),
                rp,
            )
        self.assertFalse(q["recommended_for_training"])
        self.assertEqual(q["rejection_reason"], "nonportable-test-path")

    def test_gate_rejects_unresolved_external_test_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            tests.test_manifest["test_payload_contract"] = {
                **tests.test_manifest["test_payload_contract"],
                "unresolved_external_commands": ["nats-server"],
            }
            q = forward_quality_gate(
                cfg,
                state,
                ref_art,
                tests,
                spec,
                dict(self._MEASURED_SELECTION),
                rp,
            )
        self.assertFalse(q["recommended_for_training"])
        self.assertEqual(
            q["rejection_reason"],
            "unresolved-external-test-command",
        )

    def _bits_no_docker(self, root: Path):
        # Same as _bits but forces a non-docker measured backend so build_repo_env
        # does not shell out to `docker build` (which would serialize on buildkit and
        # is irrelevant to the pure gate-logic assertions below).
        repo = _make_python_repo(root)
        cfg = load_create_config(repo="owner/mypkg", no_agent=True, dry_run=True)
        object.__setattr__(cfg.forward_docs, "min_document_words", 50)
        object.__setattr__(cfg.runtime, "backend", "local")
        state = StageState(root / "work")
        adapter = PythonAdapter()
        rp = profile_repository(cfg, state, repo, _profile(), adapter)
        tests = collect_repo_tests(cfg, state, repo, _profile(), adapter)
        spec = generate_document(cfg, state, _ref(), repo, _profile(), rp, tests=tests)
        env_obj = build_repo_env(
            cfg, state, _ref(), repo, _profile(), adapter.test_command
        )
        ref_art = ReferenceArtifacts(
            repo_path=repo, profile=_profile(), repo_env=env_obj
        )
        return cfg, state, repo, rp, tests, spec, ref_art

    def test_gate_final_image_none_is_backward_compatible(self) -> None:
        # build_images off => final_image None => today's behavior (recommended).
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits_no_docker(Path(tmp))
            q = forward_quality_gate(
                cfg,
                state,
                ref_art,
                tests,
                spec,
                dict(self._MEASURED_SELECTION),
                rp,
                final_image=None,
            )
        self.assertTrue(q["recommended_for_training"])

    def test_gate_rejects_when_final_image_build_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits_no_docker(Path(tmp))
            final_image = {
                "built": False,
                "passed": False,
                "reason": "final-image-build-failed",
            }
            q = forward_quality_gate(
                cfg,
                state,
                ref_art,
                tests,
                spec,
                dict(self._MEASURED_SELECTION),
                rp,
                final_image=final_image,
            )
        self.assertFalse(q["recommended_for_training"])
        self.assertEqual(q["rejection_reason"], "final-image-build-failed")
        self.assertEqual(q["final_image"], final_image)

    def test_gate_rejects_when_golden_below_threshold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits_no_docker(Path(tmp))
            final_image = {
                "built": True,
                "passed": False,
                "golden_pass_rate": 0.66,
                "reason": "golden-below-threshold",
            }
            q = forward_quality_gate(
                cfg,
                state,
                ref_art,
                tests,
                spec,
                dict(self._MEASURED_SELECTION),
                rp,
                final_image=final_image,
            )
        self.assertFalse(q["recommended_for_training"])
        self.assertEqual(q["rejection_reason"], "golden-below-threshold")

    def test_gate_passes_when_final_image_verified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits_no_docker(Path(tmp))
            final_image = {
                "built": True,
                "passed": True,
                "golden_pass_rate": 1.0,
                "reason": None,
            }
            q = forward_quality_gate(
                cfg,
                state,
                ref_art,
                tests,
                spec,
                dict(self._MEASURED_SELECTION),
                rp,
                final_image=final_image,
            )
        self.assertTrue(q["recommended_for_training"])
        self.assertEqual(q["final_image"], final_image)

    def test_quality_report_strips_nonserializable_selection(self) -> None:
        # selection may carry internal-only keys (raw pytest output, coverage_traces
        # sets); the shipped quality_report must exclude them and stay JSON-serializable.
        import json

        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            sel = {
                **self._MEASURED_SELECTION,
                "raw_output": "...pytest...",
                "coverage_traces": {"pkg/core.py": {1, 2, 3}},
            }
            q = forward_quality_gate(cfg, state, ref_art, tests, spec, sel, rp)
        self.assertNotIn("coverage_traces", q["selection"])
        self.assertNotIn("raw_output", q["selection"])
        json.dumps(q)  # must not raise

    def test_gate_fails_on_leaked_source_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, state, repo, rp, tests, spec, ref_art = self._bits(Path(tmp))
            # paste the full core.py source verbatim into the document => leak
            leaked = spec.document + "\n" + (repo / "mypkg" / "core.py").read_text() * 3
            spec.document = leaked + "\n".join(
                f"line filler number {i} of padding text" for i in range(20)
            )
            q = forward_quality_gate(
                cfg, state, ref_art, tests, spec, dict(self._MEASURED_SELECTION), rp
            )
        self.assertTrue(q["leak_scan"]["leaked"])
        self.assertFalse(q["recommended_for_training"])

    def test_annotation_only_stub_is_not_a_leak(self) -> None:
        # A type-stub class whose whole body is attribute annotations (`color: str`)
        # has no implementation to leak -- reproducing its fields in the doc is the
        # API contract, not a source leak. The scanner must not flag it.
        from programgen.modes.forward.mode import _scan_leak
        from programgen.modes.forward.test_contracts import RepoProfile

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "pkg").mkdir()
            (repo / "pkg" / "__init__.py").write_text("")
            (repo / "pkg" / "types.py").write_text(
                "import logging\n\n\n"
                "class ColoredLogRecord(logging.LogRecord):\n"
                "    color: str\n"
                "    color_stop: str\n"
            )
            comp = ComponentProfile(
                name="ColoredLogRecord",
                import_path="pkg.types.ColoredLogRecord",
                classification="direct",
                public_api=["class ColoredLogRecord(logging.LogRecord)"],
                metadata={"module": "pkg.types"},
            )
            rp = RepoProfile(language="python", components=[comp])
            # a faithful document reproduces the field annotations verbatim
            doc = (
                "## ColoredLogRecord\n\nclass ColoredLogRecord(logging.LogRecord):\n"
                "    color: str\n    color_stop: str\n"
            )
            leak = _scan_leak(doc, repo, rp)
        self.assertFalse(leak["leaked"])

    def test_write_harbor_task_shape_and_instance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            cfg = load_create_config(
                repo="owner/mypkg", output=root / "out", no_agent=True, dry_run=True
            )
            object.__setattr__(cfg.forward_docs, "min_document_words", 50)
            state = StageState(root / "work")
            adapter = PythonAdapter()
            rp = profile_repository(cfg, state, repo, _profile(), adapter)
            tests = collect_repo_tests(cfg, state, repo, _profile(), adapter)
            spec = generate_document(
                cfg, state, _ref(), repo, _profile(), rp, tests=tests
            )
            env_obj = build_repo_env(
                cfg, state, _ref(), repo, _profile(), adapter.test_command
            )
            env = prepare_inference_and_eval_images(
                cfg,
                state,
                _ref(),
                env_obj,
                tests,
                _profile(),
                adapter=adapter,
                repo_path=repo,
            )
            ref_art = ReferenceArtifacts(
                repo_path=repo, profile=_profile(), repo_env=env_obj
            )
            q = forward_quality_gate(
                cfg, state, ref_art, tests, spec, dict(self._MEASURED_SELECTION), rp
            )
            task_dir = write_harbor_forward_task(
                cfg, state, _ref(), ref_art, tests, spec, env, q
            )

            files = set(os.listdir(task_dir))
            self.assertEqual(
                {
                    "task.toml",
                    "instruction.md",
                    "environment",
                    "tests",
                    "solution",
                    "workspace",
                    "quality_report.json",
                },
                files,
            )
            self.assertTrue((task_dir / "environment" / "Dockerfile").exists())
            self.assertTrue((task_dir / "tests" / "test.sh").exists())
            task_toml = tomllib.loads((task_dir / "task.toml").read_text())
            self.assertEqual(task_toml["verifier"]["environment_mode"], "shared")
            self.assertEqual(task_toml["metadata"]["runtime"], "python")
            self.assertEqual(task_toml["metadata"]["runtime_version"], "3.10")
            self.assertTrue((task_dir / "solution" / "solve.sh").exists())
            self.assertTrue((task_dir / "solution" / "solve.sh").stat().st_mode & 0o111)
            self.assertEqual((task_dir / "instruction.md").read_text(), spec.document)

            inst = build_forward_instance(_ref(), ref_art, tests, spec, env)
            keys = set(asdict(inst).keys())
            self.assertEqual(
                {
                    "instance_id",
                    "document",
                    "pypi_name",
                    "image_url",
                    "user",
                    "repo",
                    "workdir",
                    "unit_test",
                    "test_patch",
                    "test_binary_files",
                    "difficulty",
                    "test_files",
                    "passed_ptp",
                },
                keys,
            )
            # Forward instance schema: repo is bare name, owner lives in user
            self.assertEqual(inst.repo, "mypkg")
            self.assertEqual(inst.user, "owner")
            self.assertEqual(inst.passed_ptp, inst.unit_test)
            self.assertTrue(inst.test_files)
            self.assertTrue((cfg.output / "verifiable_tasks.txt").exists())

    def test_self_contained_env_and_golden_selfcheck(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            cfg = load_create_config(
                repo="owner/mypkg", output=root / "out", no_agent=True, dry_run=True
            )
            object.__setattr__(cfg.forward_docs, "min_document_words", 50)
            state = StageState(root / "work")
            adapter = PythonAdapter()
            rp = profile_repository(cfg, state, repo, _profile(), adapter)
            tests = collect_repo_tests(cfg, state, repo, _profile(), adapter)
            spec = generate_document(
                cfg, state, _ref(), repo, _profile(), rp, tests=tests
            )
            env_obj = build_repo_env(
                cfg, state, _ref(), repo, _profile(), adapter.test_command
            )
            env = prepare_inference_and_eval_images(
                cfg,
                state,
                _ref(),
                env_obj,
                tests,
                _profile(),
                adapter=adapter,
                repo_path=repo,
            )
            ref_art = ReferenceArtifacts(
                repo_path=repo, profile=_profile(), repo_env=env_obj
            )
            q = forward_quality_gate(
                cfg, state, ref_art, tests, spec, dict(self._MEASURED_SELECTION), rp
            )
            task_dir = write_harbor_forward_task(
                cfg, state, _ref(), ref_art, tests, spec, env, q
            )

            # Docker and K8s build the exact same per-task, provisioned recipe.
            dockerfile = (task_dir / "environment" / "Dockerfile").read_text()
            inference_dockerfile = (
                task_dir / "environment" / "Dockerfile.inference"
            ).read_text()
            self.assertEqual(dockerfile, inference_dockerfile)
            self.assertGreaterEqual(dockerfile.count("FROM "), 2)
            self.assertIn("FROM python:3.10-slim-bookworm AS builder", dockerfile)
            self.assertIn("COPY repo/ .", dockerfile)
            self.assertIn("python3 -m pip install pytest coverage", dockerfile)
            self.assertIn("procps", dockerfile)
            self.assertIn("openssh-client", dockerfile)
            self.assertIn("pre_cleanup.sh", dockerfile)
            self.assertEqual(env.manifest["runtime_manifest"]["version"], "3.10")
            self.assertTrue((task_dir / "environment" / "build_env.sh").exists())
            self.assertTrue((task_dir / "environment" / "pre_cleanup.sh").exists())
            self.assertTrue((task_dir / "tests" / "grader.py").exists())
            tests_json = json.loads((task_dir / "tests" / "tests.json").read_text())
            self.assertEqual(
                tests_json["expected_test_count"], tests.test_manifest["test_count"]
            )
            self.assertEqual(
                tests_json["artifact_contract_version"],
                "programgen.forward-harbor.v7",
            )
            self.assertEqual(
                tests_json["test_command"], tests.test_manifest["test_command"]
            )
            self.assertEqual(
                tests_json["test_payload_contract"],
                tests.test_manifest["test_payload_contract"],
            )
            with tempfile.TemporaryDirectory() as harness_tmp:
                assembled_tests = assemble_forward_tests_dir(
                    Path(harness_tmp) / "tests",
                    forward_dir=state.root / "forward",
                    test_command=tests.test_manifest["test_command"],
                    python_install_contract=tests.test_manifest[
                        "python_install_contract"
                    ],
                    test_manifest=tests.test_manifest,
                )
                for filename in (
                    "grader.py",
                    "test.sh",
                    "tests.json",
                    "test_patch.diff",
                ):
                    self.assertEqual(
                        (assembled_tests / filename).read_bytes(),
                        (task_dir / "tests" / filename).read_bytes(),
                    )
            self.assertEqual(
                (task_dir / "tests/test_assets/tests/fixture.bin").read_bytes(),
                (task_dir / "solution/golden_assets/tests/fixture.bin").read_bytes(),
            )
            test_script = (task_dir / "tests/test.sh").read_text()
            self.assertIn(
                'find /tests/test_assets -mindepth 1 -maxdepth 1 -exec cp -a -t "$PWD"',
                test_script,
            )
            self.assertNotIn("cp -a /tests/test_assets/. .", test_script)
            self.assertIn("timeout --signal=TERM --kill-after=30s 3300s", test_script)
            self.assertIn("verifier-timeout", test_script)
            self.assertIn("tail -c 1500000", test_script)
            build_env = (task_dir / "environment" / "build_env.sh").read_text()
            self.assertIn("Dockerfile.inference", build_env)

            # workspace is the Harbor/K8s closed-book seed: build config remains,
            # but source/tests/docs are stripped before upload to /workspace/repo.
            workspace = task_dir / "workspace"
            self.assertTrue((workspace / "pyproject.toml").exists())
            self.assertFalse((workspace / "mypkg" / "core.py").exists())
            self.assertFalse((workspace / "tests" / "test_core.py").exists())
            self.assertFalse((workspace / "README.md").exists())

            # solution has golden.patch (restores original source), solve.sh for
            # Harbor oracle, and verify.sh for Docker-based reproducible self-check.
            golden = (task_dir / "solution" / "golden.patch").read_text()
            self.assertIn("mypkg/core.py", golden)
            self.assertIn("def add", golden)
            solve = (task_dir / "solution" / "solve.sh").read_text()
            verify = (task_dir / "solution" / "verify.sh").read_text()
            self.assertIn("golden.patch", solve)
            self.assertIn("git apply --check", solve)
            self.assertNotIn("patch -p1", solve)
            self.assertIn("/workspace/repo", solve)
            self.assertNotIn("build_env.sh", solve)
            self.assertIn("/solution/solve.sh", verify)
            self.assertIn("/tests/test.sh", verify)
            self.assertIn(":eval", verify)
            self.assertIn("build_env.sh", verify)
            self.assertIn(
                "reward.txt", verify
            )  # exact grader rejects vacuous collection
            self.assertTrue((task_dir / "solution" / "solve.sh").stat().st_mode & 0o111)
            self.assertTrue(
                (task_dir / "solution" / "verify.sh").stat().st_mode & 0o111
            )
            self.assertNotEqual(solve, verify)

            # A missing recipe is a corrupt/incomplete stage, not permission to
            # silently publish a generic runtime. Preserve an already-good task.
            (state.root / "forward" / "Dockerfile.inference").unlink()
            with self.assertRaisesRegex(FileNotFoundError, "inference recipe"):
                write_harbor_forward_task(
                    cfg, state, _ref(), ref_art, tests, spec, env, q
                )
            self.assertEqual(
                (task_dir / "environment" / "Dockerfile").read_text(), dockerfile
            )

    def test_golden_patch_restores_complete_source(self) -> None:
        from programgen.modes.forward.test_payloads import build_golden_patch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = _make_python_repo(root)
            (repo / "setup.py").write_text("from setuptools import setup\nsetup()\n")
            (repo / "mypkg" / "setup.py").write_text("FIXTURE = True\n")
            (repo / "mypkg" / "no_newline.py").write_text("VALUE = 1")
            (repo / "mypkg" / "crlf.py").write_bytes(b"FIRST = 1\r\nSECOND = 2\r\n")
            (repo / ".gitignore").write_text("mypkg/no_newline.py\nmypkg/crlf.py\n")
            adapter = PythonAdapter()
            tf = adapter.find_test_files(repo)
            golden = build_golden_patch(repo, tf, adapter)
            closed = root / "closed"
            from programgen.modes.forward.output import _copy_closed_workspace

            _copy_closed_workspace(repo, closed)
            for path in [closed, *closed.rglob("*")]:
                if not path.is_symlink():
                    path.chmod(path.stat().st_mode | 0o200)
            patch_path = root / "golden.patch"
            patch_path.write_text(golden)
            subprocess.run(["git", "init", "-q"], cwd=closed, check=True)
            result = subprocess.run(
                ["git", "apply", "--check", str(patch_path)],
                cwd=closed,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            subprocess.run(["git", "apply", str(patch_path)], cwd=closed, check=True)
            restored_no_newline = (closed / "mypkg/no_newline.py").read_bytes()
            restored_crlf = (closed / "mypkg/crlf.py").read_bytes()
        # golden.patch restores the COMPLETE original repo (impl + tests) so the
        # self-check runs the real test suite and it passes.
        self.assertIn("mypkg/core.py", golden)
        self.assertIn("def add", golden)
        self.assertIn("tests/test_core.py", golden)
        self.assertNotIn("diff --git a/setup.py", golden)
        self.assertIn("diff --git a/mypkg/setup.py", golden)
        self.assertEqual(restored_no_newline, b"VALUE = 1")
        self.assertEqual(restored_crlf, b"FIRST = 1\r\nSECOND = 2\r\n")
        self.assertIn("mypkg/no_newline.py", golden)
        self.assertIn("mypkg/crlf.py", golden)

    def test_new_file_diff_empty_file_applies(self) -> None:
        # An empty file (e.g. tests/__init__.py) must not emit a corrupt zero-line
        # hunk `@@ -0,0 +1,0 @@` -- that makes `git apply` reject the WHOLE patch and
        # silently drop every file after it. Empty files use a mode+index stanza.
        import subprocess

        from programgen.modes.forward.test_payloads import _unified_new_file_diff

        diff = _unified_new_file_diff(
            [
                ("pkg/__init__.py", ""),
                ("pkg/core.py", "x = 1\n"),
                ("tests/__init__.py", ""),
            ]
        )
        self.assertNotIn("@@ -0,0 +1,0 @@", diff)  # no corrupt empty hunk
        with tempfile.TemporaryDirectory() as t:
            subprocess.run(["git", "init", "-q"], cwd=t, check=True)
            (Path(t) / "d.patch").write_text(diff)
            r = subprocess.run(
                ["git", "apply", str(Path(t) / "d.patch")],
                cwd=t,
                capture_output=True,
                text=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((Path(t) / "pkg" / "__init__.py").is_file())
            self.assertTrue((Path(t) / "tests" / "__init__.py").is_file())
            self.assertEqual((Path(t) / "pkg" / "core.py").read_text(), "x = 1\n")


class ForwardDispatch(unittest.TestCase):
    def test_create_task_forward_end_to_end_offline(self) -> None:
        from programgen.pipeline import create_task

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_repo = _make_python_repo(root)

            def fake_clone(ref, dest):
                import shutil as _sh

                if dest.exists():
                    _sh.rmtree(dest)
                _sh.copytree(src_repo, dest)

            cfg = load_create_config(
                repo="owner/mypkg",
                mode="forward",
                no_agent=True,
                output=root / "out",
            )
            # route state_dir into tmp and stub the network clone
            object.__setattr__(cfg, "state_dir", root / "state")
            with (
                patch(
                    "programgen.modes.forward.mode.clone_at_ref",
                    side_effect=fake_clone,
                ),
                patch(
                    "programgen.pipeline.resolve_ref", return_value=_ref()
                ) as resolve_ref_mock,
                patch(
                    "programgen.modes.forward.mode.repo_selection_gate",
                    return_value=_passed_selection(),
                ),
            ):
                task_dir = create_task(cfg)

            resolve_ref_mock.assert_called_once_with(cfg.repo, cfg.ref)
            self.assertTrue((task_dir / "task.toml").exists())
            self.assertTrue((task_dir / "instruction.md").exists())
            self.assertIn("mypkg.core", (task_dir / "instruction.md").read_text())
            instance = json.loads(
                (
                    cfg.output / "forward_instances" / f"{_ref().instance_id}.json"
                ).read_text()
            )
            self.assertEqual(instance["repo"], "mypkg")
            self.assertEqual(instance["user"], "owner")
            self.assertTrue(instance["unit_test"])
            self.assertTrue(instance["test_patch"])

    def test_create_task_uses_supplied_resolved_ref_without_resolving(self) -> None:
        from programgen.pipeline import create_task

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_repo = _make_python_repo(root)
            supplied_ref = RepoRef(
                owner="owner",
                name="mypkg",
                url="https://github.com/owner/mypkg.git",
                requested_ref="buildable-ref",
                commit="1234567890abcdef",
                default_branch="main",
            )

            def fake_clone(ref, dest):
                import shutil as _sh

                self.assertEqual(ref, supplied_ref)
                if dest.exists():
                    _sh.rmtree(dest)
                _sh.copytree(src_repo, dest)

            cfg = load_create_config(
                repo="owner/mypkg",
                mode="forward",
                no_agent=True,
                output=root / "out",
            )
            object.__setattr__(cfg, "state_dir", root / "state")
            with (
                patch(
                    "programgen.modes.forward.mode.clone_at_ref",
                    side_effect=fake_clone,
                ),
                patch("programgen.pipeline.resolve_ref") as resolve_ref_mock,
                patch(
                    "programgen.modes.forward.mode.repo_selection_gate",
                    return_value=_passed_selection(),
                ),
            ):
                task_dir = create_task(cfg, resolved_ref=supplied_ref)

            resolve_ref_mock.assert_not_called()
            self.assertEqual(task_dir.name, supplied_ref.instance_id)


class ForwardMultiLanguage(unittest.TestCase):
    """Language-agnostic discovery + symbol scan across go / js / rust."""

    def test_error_strings_and_import_hint(self) -> None:
        import ast

        from programgen.models import ComponentProfile
        from programgen.modes.forward.document_review import (
            _import_hint,
            _render_component,
        )
        from programgen.modes.forward.profiles import (
            _extract_error_strings,
            _py_error_strings,
        )

        rust = [
            "pub fn validate(q: &str) -> Result<u8, Error> {",
            '    if bad { panic!("invalid quality value"); }',
            '    x.expect("missing output path")',
            "}",
        ]
        self.assertIn("invalid quality value", _extract_error_strings(rust, 0))
        self.assertIn("missing output path", _extract_error_strings(rust, 0))
        tree = ast.parse('def g(n):\n    if not n: raise ValueError("name required")\n')
        self.assertIn("name required", _py_error_strings(tree.body[0]))

        c = ComponentProfile(
            name="add",
            import_path="mypkg.core.add",
            classification="direct",
            public_api=["def add(a: int) -> int"],
            io_behavior="Return sum",
            metadata={"module": "mypkg.core", "error_strings": ["a must be positive"]},
        )
        rendered = _render_component(c)
        self.assertIn("from mypkg.core import add", rendered)
        self.assertIn("a must be positive", rendered)
        self.assertIn("Raises", rendered)
        cr = ComponentProfile(
            name="v",
            import_path="src::options::v",
            classification="direct",
            public_api=["pub fn v()"],
            metadata={"module": "src::options"},
        )
        self.assertEqual(_import_hint(cr), "use src::options::v;")

    def test_generic_discovery_go(self) -> None:
        from programgen.modes.forward.test_contracts import (
            _generic_enumerate_tests,
            _generic_find_test_files,
            scan_test_symbols,
        )

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "pkg").mkdir()
            (repo / "pkg" / "math.go").write_text(
                "package pkg\nfunc Add(a int, b int) int { return a + b }\n"
            )
            (repo / "pkg" / "math_test.go").write_text(
                'package pkg\nimport "testing"\nfunc TestAdd(t *testing.T){ if Add(1,2)!=3 {t.Fail()} }\n'
            )
            tf = _generic_find_test_files(repo, (".go",))
            ids = _generic_enumerate_tests(repo, tf, "go")
            syms = scan_test_symbols(repo, tf)
        self.assertTrue(any("math_test.go" in str(p) for p in tf))
        self.assertTrue(any("TestAdd" in i for i in ids))
        self.assertIn("Add", syms)

    def test_generic_discovery_js(self) -> None:
        from programgen.modes.forward.test_contracts import (
            NodeAdapter,
            scan_test_symbols,
        )

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "src").mkdir()
            (repo / "__tests__").mkdir()
            (repo / "src" / "calc.js").write_text(
                "function add(a, b) { return a + b }\nmodule.exports = { add }\n"
            )
            (repo / "__tests__" / "calc.test.js").write_text(
                "const { add } = require('../src/calc')\ntest('add', () => { expect(add(1,2)).toBe(3) })\n"
            )
            (repo / "__tests__" / "esm.test.mjs").write_text("test('esm', () => {})\n")
            (repo / "__tests__" / "common.test.cjs").write_text(
                "test('cjs', () => {})\n"
            )
            tf = NodeAdapter().find_test_files(repo)
            syms = scan_test_symbols(repo, tf)
        self.assertTrue(any("calc.test.js" in str(p) for p in tf))
        self.assertTrue(any("esm.test.mjs" in str(p) for p in tf))
        self.assertTrue(any("common.test.cjs" in str(p) for p in tf))
        self.assertIn("add", syms)

    def test_production_test_calls_are_not_collected_as_hidden_tests(self) -> None:
        from programgen.modes.forward.test_contracts import (
            CppAdapter,
            NodeAdapter,
        )

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "src").mkdir()
            js_impl = repo / "src" / "runner.js"
            cpp_impl = repo / "src" / "runner.cpp"
            js_impl.write_text("export function test(value) { return value; }\\n")
            cpp_impl.write_text("int test(int value) { return value; }\\n")

            self.assertNotIn(js_impl, NodeAdapter().find_test_files(repo))
            self.assertNotIn(cpp_impl, CppAdapter().find_test_files(repo))

    def test_rust_inline_hidden_module_is_renamed_deterministically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "src").mkdir()
            source = repo / "src" / "lib.rs"
            source.write_text(
                "pub fn answer() -> u8 { 42 }\n"
                "#[cfg(test)]\nmod tests {\n"
                "    #[test]\n    fn answer_is_42() { assert_eq!(answer(), 42); }\n"
                "}\n"
            )
            adapter = RustAdapter()
            payloads = adapter.test_payloads(repo, adapter.find_test_files(repo))

        self.assertEqual(len(payloads), 1)
        sidecar, block = payloads[0]
        self.assertEqual(Path(sidecar).as_posix(), "src/lib__forward_tests.rs")
        self.assertIn("mod programgen_hidden_tests_", block)
        self.assertNotIn("mod tests", block)
        self.assertNotIn("pub fn answer()", block)

    def test_generic_symbol_profile_go(self) -> None:
        from programgen.modes.forward.profiles import _generic_symbol_profile
        from programgen.modes.forward.test_contracts import (
            _generic_find_test_files,
            scan_test_symbols,
        )

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "pkg").mkdir()
            (repo / "pkg" / "math.go").write_text(
                "package pkg\n// Add returns the sum.\nfunc Add(a int, b int) int { return a + b }\n"
            )
            (repo / "pkg" / "math_test.go").write_text(
                'package pkg\nimport "testing"\nfunc TestAdd(t *testing.T){ if Add(1,2)!=3 {t.Fail()} }\n'
            )
            tf = _generic_find_test_files(repo, (".go",))
            syms = set(scan_test_symbols(repo, tf))
            comps = _generic_symbol_profile(repo, _profile(), tf, syms)
        names = [c.name for c in comps]
        self.assertTrue(any(n.endswith("Add") for n in names))
        self.assertTrue(
            any("func Add" in c.public_api[0] for c in comps if c.public_api)
        )


class ForwardAdapterProvision(unittest.TestCase):
    def test_python_runnable_suite_prefers_unit_and_excludes_support_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            paths = (
                "test/unit/client_test.py",
                "test/integration/client_test.py",
                "tests/data/workflows/unit_test.py",
                "tests/helpers.py",
                "tests/conftest.py",
            )
            for relative in paths:
                path = repo / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("def test_case(): assert True\n")

            adapter = PythonAdapter()
            payload = adapter.find_test_files(repo)
            runnable = adapter.runnable_test_files(repo, payload)
            command = adapter.test_command_for_files(repo, payload)

        self.assertEqual(
            [path.relative_to(repo).as_posix() for path in runnable],
            ["test/unit/client_test.py"],
        )
        self.assertIn("test/unit/client_test.py", command)
        self.assertNotIn("test/integration/client_test.py", command)
        self.assertNotIn("tests/data/workflows/unit_test.py", command)

    def test_python_runnable_suite_keeps_real_tests_outside_fixture_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            fixture = repo / "tests/data/workflows/unit_test.py"
            test = repo / "tests/scripts/test_workflow.py"
            for path in (fixture, test):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("def test_case(): assert True\n")

            adapter = PythonAdapter()
            runnable = adapter.runnable_test_files(repo, adapter.find_test_files(repo))

        self.assertEqual(runnable, [test])

    def test_python_runnable_suite_honors_declared_pytest_testpaths(self):
        configs = {
            "pyproject.toml": ("[tool.pytest.ini_options]\ntestpaths=['tests']\n"),
            "setup.cfg": "[tool:pytest]\ntestpaths = tests\n",
        }
        for config_name, config_text in configs.items():
            with self.subTest(config=config_name), tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp)
                declared = repo / "tests/test_core.py"
                example = repo / "docs/examples/pkg/tests/test_basic.py"
                for path in (declared, example):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("def test_case(): assert True\n")
                (repo / config_name).write_text(config_text)

                adapter = PythonAdapter()
                runnable = adapter.runnable_test_files(
                    repo, adapter.find_test_files(repo)
                )

            self.assertEqual(
                [path.relative_to(repo).as_posix() for path in runnable],
                ["tests/test_core.py"],
            )

    def test_python_test_command_removes_repo_coverage_instrumentation(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            test = repo / "tests/test_core.py"
            test.parent.mkdir(parents=True)
            test.write_text("def test_case(): assert True\n")
            (repo / "pyproject.toml").write_text(
                "[tool.pytest.ini_options]\n"
                "addopts=['--cov', 'pkg', '--cov-report=term-missing', "
                "'-n', '8', '--dist=loadscope', '--strict-markers', '-q']\n"
            )

            adapter = PythonAdapter()
            command = adapter.test_command_for_files(
                repo, adapter.find_test_files(repo)
            )

        addopts = command[command.index("-o") + 1]
        self.assertNotIn("--cov", addopts)
        self.assertNotIn("pkg", addopts)
        self.assertNotIn("-n", addopts)
        self.assertNotIn("loadscope", addopts)
        self.assertIn("--strict-markers", addopts)
        self.assertIn("-q", addopts)

    def test_native_make_uses_declared_test_target_variants(self):
        for target in ("test", "tests", "check", "test-all"):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp)
                (repo / "Makefile").write_text(f"all:\n\t@true\n{target}:\n\t@true\n")
                command = NativeAdapter().test_command_for(repo)

                self.assertEqual(command[:2], ["bash", "-lc"])
                self.assertIn(f"make {target}", command[2])

    def test_native_testrom_c_is_discovered_as_test_file(self):
        from programgen.modes.forward.test_contracts import (
            _generic_find_test_files,
        )

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "testrom.c").write_text("int main(void) { return 0; }\n")

            files = _generic_find_test_files(repo, (".c",))

        self.assertEqual(files, [repo / "testrom.c"])

    def test_rust_provision_and_offline(self):
        a = RustAdapter()
        self.assertEqual(a.provision_command(Path("/x")), ["cargo", "fetch"])
        self.assertEqual(
            a.offline_test_command, ["cargo", "test", "--offline"]
        )

    def test_rust_parse_passed(self):
        out = "test options::tests::test_quality_validator ... ok\ntest foo::bar ... FAILED\n"
        self.assertEqual(
            RustAdapter().parse_passed_tests(out),
            ["options::tests::test_quality_validator"],
        )

    def test_python_provision_installs_package_and_pytest(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "requirements.txt").write_text("requests\n")
            cmd = PythonAdapter().provision_command(repo)
            joined = " ".join(cmd)
            # runtime deps from requirements.txt AND pytest (test dep not in reqs)
            self.assertIn("pip install -r requirements.txt", joined)
            self.assertIn("pip install pytest coverage", joined)
            # an installable package + a test-requirements file are both picked up
            (repo / "setup.py").write_text(
                "from setuptools import setup; setup(name='x')\n"
            )
            (repo / "requirements-test.txt").write_text("pytest\ncoverage\n")
            joined2 = " ".join(PythonAdapter().provision_command(repo))
            self.assertIn("pip install -e .", joined2)
            self.assertIn("SETUPTOOLS_SCM_PRETEND_VERSION", joined2)
            self.assertIn("UV_DYNAMIC_VERSIONING_BYPASS", joined2)
            self.assertIn("pip install -r requirements-test.txt", joined2)
            self.assertIn("pip install pytest coverage", joined2)

    def test_python_provision_prefers_test_lock_over_dev_lock(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "requirements").mkdir()
            (repo / "requirements" / "test.txt").write_text("pytest==8.4.2\n")
            (repo / "requirements" / "dev.txt").write_text("conflicting-tool==1\n")
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertIn("pip install -r requirements/test.txt", joined)
        self.assertNotIn("pip install -r requirements/dev.txt", joined)

    def test_python_provision_recognizes_requirements_below_tests(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "tests").mkdir()
            (repo / "tests" / "requirements.txt").write_text("psutil\n")
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertIn("pip install -r tests/requirements.txt", joined)

    def test_python_provision_recognizes_plural_and_dotted_requirement_names(self):
        cases = (
            "requirements-tests.txt",
            "requirements.test.txt",
            "requirements.dev.txt",
        )
        for relative in cases:
            with self.subTest(relative=relative), tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp)
                (repo / relative).write_text("requests-mock\n")
                joined = " ".join(PythonAdapter().provision_command(repo))

            self.assertIn(f"pip install -r {relative}", joined)

    def test_python_provision_reads_poetry_test_group(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "pyproject.toml").write_text(
                "[tool.poetry]\nname='sdk'\nversion='0.1.0'\n"
                "[tool.poetry.group.dev.dependencies]\n"
                "pytest='>=7,<10'\nrequests-mock='^1.9.3'\n"
                "[build-system]\nrequires=['poetry-core']\n"
                "build-backend='poetry.core.masonry.api'\n"
            )
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertIn("requests-mock>=1.9.3,<2.0.0", joined)
        self.assertIn("pytest>=7,<10", joined)

    def test_python_provision_reads_setup_cfg_testing_extra(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "setup.cfg").write_text(
                "[metadata]\nname = sdk\n"
                "[options]\npackages = find:\n"
                "[options.extras_require]\n"
                "testing =\n    requests-mock>=1.9\n    pytest-cov\n"
            )
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertIn("requests-mock>=1.9", joined)
        self.assertIn("pytest-cov", joined)

    def test_python_provision_reads_setup_py_test_extra(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "setup.py").write_text(
                "from setuptools import setup\n"
                "setup(name='sdk', extras_require={'test': ['pytest-mock', 'ply==3.11']})\n"
            )
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertIn("pytest-mock", joined)
        self.assertIn("ply==3.11", joined)

    def test_python_provision_expands_uv_default_dependency_groups(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "pyproject.toml").write_text(
                "[project]\nname='connectors'\nversion='0.1'\n"
                "[dependency-groups]\n"
                "pytest=['pytest-mock']\n"
                "airtable=['pyairtable>=2']\n"
                "[tool.uv]\ndefault-groups=['pytest', 'airtable']\n"
            )
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertIn("pytest-mock", joined)
        self.assertIn("pyairtable", joined)

    def test_python_provision_declares_multicorn_system_capability(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "requirements").mkdir()
            (repo / "requirements" / "test.txt").write_text(
                "multicorn @ git+https://example.invalid/multicorn@v2.5\n"
            )
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertIn("postgresql-server-dev-all", joined)

    def test_editable_install_lets_local_backend_resolve_runtime_dependencies(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "setup.py").write_text(
                "from setuptools import setup\n"
                "setup(name='legacy', install_requires=['requests>=2'])\n"
            )
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertIn("pip install -e . --no-build-isolation", joined)
        self.assertIn("--no-deps --report", joined)
        self.assertIn("requires_dist", joined)

    def test_python_provision_pyproject_only(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "pyproject.toml").write_text("[project]\nname='x'\n")
            joined = " ".join(PythonAdapter().provision_command(repo))
            self.assertNotIn("pip install -e .", joined)
            self.assertIn("pip install pytest coverage", joined)

    def test_python_provision_config_only_pyproject_is_not_an_install_target(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "pyproject.toml").write_text(
                "[tool.pytest.ini_options]\ntestpaths=['tests']\n"
            )
            (repo / "requirements.txt").write_text("requests\n")
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertIn("pip install -r requirements.txt", joined)
        self.assertNotIn("pip install -e .", joined)
        self.assertNotIn("pip install .", joined)

    def test_python_provision_script_repo_does_not_install_current_directory(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "tool.py").write_text("print('ok')\n")
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertNotIn("pip install -e .", joined)
        self.assertNotIn("pip install .", joined)
        self.assertIn("pip install pytest coverage", joined)

    def test_python_provision_installs_requirements_in_for_script_repo(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "requirements.in").write_text("requests\n")
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertIn("pip install -r requirements.in", joined)
        self.assertNotIn("pip install -e .", joined)
        self.assertNotIn("pip install .", joined)

    def test_python_provision_installs_test_extras_and_fallbacks(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "pyproject.toml").write_text(
                "[project]\n"
                "name='x'\n"
                "version='0.1'\n"
                "[project.optional-dependencies]\n"
                "dev=['pytest-cov']\n"
                "test=['mcp']\n"
            )
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertIn("pip install -e", joined)
        self.assertIn("pip install", joined)
        self.assertIn("pip install pytest-cov mcp", joined)
        self.assertNotIn(".[dev,test]", joined)
        self.assertIn("pip install -e . --no-build-isolation", joined)
        self.assertIn("--no-deps --report", joined)
        self.assertIn("requires_dist", joined)
        # The local project install never has a shell fallback; only the test
        # requirement batch degrades to per-item installs with recorded skips.
        for line in joined.splitlines():
            if "pip install -e" in line:
                self.assertNotIn(" || ", line)
        self.assertIn("[programgen] skipped test requirement", joined)
        self.assertIn("pip install pytest coverage", joined)

    def test_python_provision_installs_hatch_test_environment_dependencies(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "pyproject.toml").write_text(
                "[project]\nname='x'\n"
                "[tool.hatch.envs.test]\n"
                "dependencies=['pytest>=8', 'pytest-asyncio>=0.25']\n"
            )
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertIn("pytest-asyncio", joined)

    def test_python_provision_does_not_guess_optional_extra_from_test_import(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "tests").mkdir()
            (repo / "tests" / "test_gym.py").write_text("import gymnasium\n")
            (repo / "pyproject.toml").write_text(
                "[project]\nname='x'\n"
                "[project.optional-dependencies]\n"
                "gymnasium=['gymnasium>=0.29']\n"
                "mujoco=['mujoco>=3.2']\n"
            )
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertNotIn(".[gymnasium]", joined)
        self.assertNotIn(".[mujoco]", joined)

    def test_python_provision_does_not_auto_install_umbrella_extra(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "tests").mkdir()
            (repo / "tests" / "test_optional.py").write_text("import hanlp\n")
            (repo / "pyproject.toml").write_text(
                "[project]\nname='x'\n"
                "[project.optional-dependencies]\n"
                "all=['hanlp', 'torch']\n"
                "hanlp=['hanlp']\n"
            )
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertNotIn(".[hanlp]", joined)
        self.assertNotIn(".[all", joined)
        self.assertNotIn(",all", joined)

    def test_python_provision_bounds_auto_discovered_optional_extras(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "tests").mkdir()
            imports = "\n".join(f"import optional_pkg_{index}" for index in range(5))
            (repo / "tests" / "test_optional.py").write_text(imports + "\n")
            optional = "\n".join(
                f"feature_{index}=['optional-pkg-{index}']" for index in range(5)
            )
            (repo / "pyproject.toml").write_text(
                "[project]\nname='x'\n"
                "[project.optional-dependencies]\n" + optional + "\n"
            )
            joined = " ".join(PythonAdapter().provision_command(repo))

        for index in range(5):
            self.assertNotIn(f"feature_{index}", joined)

    def test_python_provision_allows_requirements_source_fallback(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "pyproject.toml").write_text(
                "[build-system]\n"
                "requires=['setuptools']\n"
                "build-backend='missing.backend'\n"
            )
            (repo / "requirements.txt").write_text("requests\n")
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertNotIn("package install failed", joined)
        self.assertNotIn("continuing with requirements-based source tests", joined)
        self.assertNotIn(" || ", joined)
        self.assertIn("pip install -r requirements.txt", joined)

    def test_python_provision_keeps_package_install_mandatory_without_requirements(
        self,
    ):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "pyproject.toml").write_text("[project]\nname='x'\n")
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertNotIn("continuing with requirements-based source tests", joined)

    def test_python_provision_installs_dependency_groups_separately_from_extras(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "pyproject.toml").write_text(
                "[project]\n"
                "name='x'\n"
                "[dependency-groups]\n"
                "dev=['requests-mock', 'hypothesis']\n"
            )
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertIn("pip install requests-mock hypothesis", joined)
        self.assertNotIn("pip install --group", joined)
        self.assertNotIn(".[dev]", joined)

    def test_python_provision_expands_self_referencing_dependency_group(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "src/nemo_lens").mkdir(parents=True)
            (repo / "src/nemo_lens/__init__.py").write_text("")
            (repo / "pyproject.toml").write_text(
                "[project]\n"
                "name='nemo-lens'\n"
                "version='0.1'\n"
                "[project.optional-dependencies]\n"
                "sdk=['pydantic>=2', 'httpx']\n"
                "[dependency-groups]\n"
                "test=['pytest-timeout']\n"
                "dev=[{include-group='test'}, 'nemo-lens[sdk]']\n"
                "[tool.setuptools.packages.find]\n"
                "where=['src']\n"
            )
            joined = " ".join(PythonAdapter().provision_command(repo))

        self.assertIn("pytest-timeout", joined)
        self.assertIn("pydantic", joined)
        self.assertIn("httpx", joined)
        self.assertNotIn("nemo-lens[sdk]", joined)
        self.assertNotIn("pip install --group", joined)
        self.assertIn("pip install -e . --no-build-isolation", joined)
        self.assertIn("--no-deps --report", joined)
        self.assertIn("requires_dist", joined)

    def test_python_parse_passed(self):
        out = (
            "tests/test_a.py::test_one PASSED                               [ 50%]\n"
            "tests/test_a.py::test_param[    leaf()] PASSED                 [ 75%]\n"
            "tests/test_a.py::test_two FAILED                               [100%]\n"
        )
        self.assertEqual(
            PythonAdapter().parse_passed_tests(out),
            ["tests/test_a.py::test_one", "tests/test_a.py::test_param[    leaf()]"],
        )

    def test_python_test_commands_emit_per_test_results(self):
        from programgen.modes.forward.measurement import (
            _python_measured_test_command,
        )

        self.assertEqual(PythonAdapter.test_command, ["python3", "-m", "pytest", "-vv"])
        measured = _python_measured_test_command(
            ["python3", "-m", "pytest", "-vv", "tests/test_selected.py"]
        )
        self.assertIn("-m pytest -vv tests/test_selected.py", measured)
        self.assertNotIn("pytest -q", measured)

    def test_python_parse_failed_from_quiet_summary(self):
        out = (
            "........F                                                        [100%]\n"
            "FAILED tests/test_a.py::TestThing::test_two - AssertionError\n"
        )
        self.assertEqual(
            PythonAdapter().parse_failed_tests(out),
            ["tests/test_a.py::TestThing::test_two"],
        )

    def test_python_parse_failed_from_verbose_output_with_spaces(self):
        out = "tests/test_a.py::test_param[    leaf()] FAILED                [100%]\n"
        self.assertEqual(
            PythonAdapter().parse_failed_tests(out),
            ["tests/test_a.py::test_param[    leaf()]"],
        )

    def test_generic_provision_noop(self):
        self.assertEqual(LanguageAdapter().provision_command(Path("/x")), ["true"])
        self.assertEqual(LanguageAdapter().parse_passed_tests("anything"), [])


class ForwardPreCleanup(unittest.TestCase):
    def test_manifest_payloads_are_removed_from_script_and_workspace(self):
        from programgen.modes.forward.contracts import closed_book_payload_paths
        from programgen.modes.forward.env import _pre_cleanup_sh
        from programgen.modes.forward.output import _copy_closed_workspace

        manifest = {
            "test_files": ["test_rest/test_client.py"],
            "test_binary_files": ["test_rest/image.bin"],
            "test_payload_contract": {
                "text_fixtures": ["test_rest/payload.json"],
                "binary_fixtures": ["test_rest/image.bin"],
            },
        }
        payloads = closed_book_payload_paths(manifest)
        self.assertEqual(
            payloads,
            (
                "test_rest/image.bin",
                "test_rest/payload.json",
                "test_rest/test_client.py",
            ),
        )
        script = _pre_cleanup_sh(_profile(), test_payload_paths=payloads)
        for relative in payloads:
            self.assertIn(relative, script)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            destination = root / "closed"
            (source / "test_rest").mkdir(parents=True)
            (source / "pyproject.toml").write_text("[project]\nname='sample'\n")
            (source / "test_rest/test_client.py").write_text("def test_ok(): pass\n")
            (source / "test_rest/payload.json").write_text("{}\n")
            (source / "test_rest/image.bin").write_bytes(b"fixture")

            _copy_closed_workspace(source, destination, remove_paths=payloads)

            self.assertTrue((destination / "pyproject.toml").is_file())
            self.assertFalse((destination / "test_rest").exists())

    def test_closed_book_payload_paths_reject_escape(self):
        from programgen.modes.forward.contracts import closed_book_payload_paths

        with self.assertRaisesRegex(ValueError, "unsafe closed-book payload path"):
            closed_book_payload_paths({"test_files": ["../secret.py"]})

    def test_pre_cleanup_strips_source_keeps_deps(self):
        from programgen.modes.forward.env import _pre_cleanup_sh

        sh = _pre_cleanup_sh(_profile())
        # strips target-repo source/tests/.git/build caches
        for suffix in (
            "*.rs",
            "*.cc",
            "*.cxx",
            "*.hpp",
            "*.hh",
            "*.jsx",
            "*.tsx",
            "*.mjs",
            "*.cjs",
        ):
            self.assertIn(suffix, sh)
        self.assertIn("rm -rf .git", sh)
        self.assertIn("git init", sh)
        self.assertIn("-not -path './setup.py'", sh)
        self.assertIn("git add -f -A", sh)
        self.assertIn("git commit --allow-empty", sh)
        self.assertIn("target", sh)
        # keeps third-party dependency caches (must NOT delete these)
        self.assertNotIn("rm -rf /root/.cargo", sh)
        self.assertNotIn("rm -rf node_modules", sh)
        # keeps build config (only source deleted, never Cargo.toml)
        self.assertNotIn("Cargo.toml", sh)

    def test_closed_workspace_strips_extended_source_suffixes(self):
        from programgen.modes.forward.output import _copy_closed_workspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            destination = root / "closed"
            source.mkdir()
            (source / "pyproject.toml").write_text("[project]\\nname='sample'\\n")
            (source / "setup.py").write_text("from setuptools import setup\nsetup()\n")
            for name in (
                "answer.cc",
                "answer.cxx",
                "answer.hpp",
                "answer.hh",
                "answer.jsx",
                "answer.tsx",
                "answer.mjs",
                "answer.cjs",
            ):
                (source / name).write_text("implementation\\n")

            _copy_closed_workspace(source, destination)

            self.assertTrue((destination / "pyproject.toml").is_file())
            self.assertEqual(
                sorted(path.name for path in destination.iterdir()),
                ["pyproject.toml", "setup.py"],
            )

    def test_pre_cleanup_keeps_setup_py_build_config(self):
        from programgen.modes.forward.env import _pre_cleanup_sh

        sh = _pre_cleanup_sh(_profile())
        self.assertIn("-not -path './setup.py'", sh)

    def test_pre_cleanup_strips_editable_residue(self):
        from programgen.modes.forward.env import _pre_cleanup_sh

        sh = _pre_cleanup_sh(_profile())
        # `pip install -e .` leaves editable pointers that leak the target package
        # name/layout; pre_cleanup must remove them (repo-local + site-packages .pth).
        self.assertIn(".pdm-build", sh)
        self.assertIn("*.egg-info", sh)
        self.assertIn("*.egg-link", sh)
        self.assertIn("__editable__", sh)  # editable .pth in site-packages

    def test_pre_cleanup_uninstalls_local_and_named_target_distribution(self):
        from programgen.modes.forward.env import _pre_cleanup_sh

        sh = _pre_cleanup_sh(_profile(), target_distribution="my-pkg")
        self.assertIn("direct_url.json", sh)
        self.assertIn("pip uninstall -y", sh)
        self.assertIn("TARGET_DIST=my-pkg", sh)
        self.assertIn("for PROGRAMGEN_UNINSTALL_ATTEMPT in 1 2 3", sh)
        self.assertIn("normalized == target", sh)
        self.assertIn("metadata_is_local", sh)
        self.assertIn("target distributions remain installed", sh)

    def test_pre_cleanup_strips_docs_and_empty_dirs(self):
        from programgen.modes.forward.env import _pre_cleanup_sh

        sh = _pre_cleanup_sh(_profile())
        # docs/*.rst leak API usage; empty package dirs leak the package name/layout
        self.assertIn("*.rst", sh)
        self.assertIn("-name docs", sh)
        self.assertIn("-name examples", sh)
        self.assertIn("-type d -empty -delete", sh)


class ForwardInferenceDockerfile(unittest.TestCase):
    def test_non_python_images_supply_the_cleanup_interpreter(self):
        from programgen.modes.forward.env import (
            _inference_dockerfile,
            _pre_cleanup_sh,
        )

        cfg = load_create_config(repo="u/r")
        for language, runtime, version in (
            ("typescript", "node", "20"),
            ("javascript", "node", "20"),
            ("rust", "rust", "1.85.1"),
            ("go", "go", "1.24"),
        ):
            with self.subTest(language=language):
                profile = ProjectProfile(language=language)
                env = RepoEnv(
                    image_tag="pgwob/helpers:env",
                    workdir="/workspace/repo",
                    test_command=["true"],
                    repo="u/r",
                    commit="abc",
                    language=language,
                    runtime_manifest={"runtime": runtime, "version": version},
                )
                self.assertIn("python3", _pre_cleanup_sh(profile))
                dockerfile = _inference_dockerfile(profile, env, cfg, ["true"])
                stages = dockerfile.split("\nFROM ")
                self.assertEqual(len(stages), 2)
                for stage in stages:
                    installed = [
                        line
                        for line in stage.splitlines()
                        if line.startswith("RUN apt-get ") and "apt-get install" in line
                    ]
                    self.assertTrue(
                        any("python3" in line.split() for line in installed),
                        f"{language} stage cannot run the Python cleanup helpers",
                    )

    def test_inference_is_multistage_and_leak_proof(self):
        from programgen.config import load_create_config
        from programgen.models import RepoEnv
        from programgen.modes.forward.env import _inference_dockerfile

        env = RepoEnv(
            image_tag="pgwob/x:env",
            workdir="/workspace/repo",
            test_command=["cargo", "test", "--release"],
            repo="u/r",
            commit="abc",
            language="rust",
            user="u",
        )
        cfg = load_create_config(repo="u/r")
        df = _inference_dockerfile(
            ProjectProfile(language="rust"),
            env,
            cfg,
            ["cargo", "fetch"],
        )
        # builder stage provisions + strips
        self.assertIn("FROM ubuntu:22.04 AS builder", df)
        self.assertIn("COPY repo/ .", df)  # source enters the BUILDER only
        self.assertIn("cargo fetch", df)  # provision layer
        self.assertIn("pre_cleanup.sh", df)  # strip layer
        # final stage copies ONLY the already-cleaned workspace + deps (no `COPY repo/`)
        self.assertIn(
            "COPY --from=builder --chown=0:0 /workspace/repo /workspace/repo",
            df,
        )
        # exactly one `COPY repo/ .` (builder); final stage must not re-copy source
        self.assertEqual(df.count("COPY repo/ ."), 1)
        # there are two FROM lines (multi-stage)
        self.assertEqual(df.count("FROM ubuntu:22.04"), 2)

    def test_selected_rust_and_go_images_carry_offline_caches(self):
        from programgen.config import load_create_config
        from programgen.models import RepoEnv
        from programgen.modes.forward.env import _inference_dockerfile

        cfg = load_create_config(repo="u/r")
        rust = RepoEnv(
            image_tag="pgwob/rust:env",
            workdir="/workspace/repo",
            test_command=["cargo", "test"],
            repo="u/r",
            commit="abc",
            language="rust",
            runtime_manifest={"runtime": "rust", "version": "1.85.1"},
        )
        rust_df = _inference_dockerfile(
            ProjectProfile(language="rust"),
            rust,
            cfg,
            ["cargo", "fetch"],
        )
        self.assertIn("FROM rust:1.85.1-bookworm AS builder", rust_df)
        self.assertIn(
            "COPY --from=builder /usr/local/cargo /usr/local/cargo",
            rust_df,
        )
        self.assertIn(
            "COPY --from=builder /usr/local/rustup /usr/local/rustup",
            rust_df,
        )

        go = RepoEnv(
            image_tag="pgwob/go:env",
            workdir="/workspace/repo",
            test_command=["go", "test", "./..."],
            repo="u/r",
            commit="abc",
            language="go",
            runtime_manifest={"runtime": "go", "version": "auto", "constraint": "1.23"},
        )
        go_df = _inference_dockerfile(
            ProjectProfile(language="go"),
            go,
            cfg,
            ["go", "mod", "download"],
        )
        self.assertIn("FROM golang:1.23-bookworm AS builder", go_df)
        self.assertIn("COPY --from=builder /go /go", go_df)

    def test_python_inference_carries_pip_deps(self):
        from programgen.config import load_create_config
        from programgen.models import RepoEnv
        from programgen.modes.forward.env import _inference_dockerfile

        env = RepoEnv(
            image_tag="pgwob/x:env",
            workdir="/workspace/repo",
            test_command=["python", "-m", "pytest", "-q"],
            repo="u/r",
            commit="abc",
            language="python",
            user="u",
        )
        cfg = load_create_config(repo="u/r")
        df = _inference_dockerfile(_profile(), env, cfg, ["pip", "install", "-e", "."])
        self.assertIn("COPY --from=builder /usr/local/lib /usr/local/lib", df)
        self.assertIn("COPY --from=builder /usr/local/bin /usr/local/bin", df)


class ForwardVerifierScript(unittest.TestCase):
    def test_script_delegates_scoring_to_shipped_grader(self):
        from programgen.modes.forward.output import _test_sh

        script = _test_sh(["python3", "-m", "pytest", "-vv"])
        self.assertIn("python3 /tests/grader.py", script)
        self.assertIn("expected_test_count", script)
        self.assertIn("git apply --check /tests/test_patch.diff", script)
        self.assertIn("git apply --reverse --check /tests/test_patch.diff", script)
        self.assertIn("hidden-test-patch-failed", script)
        self.assertIn(
            "metrics.json",
            Path("src/modes/forward/grader.py").read_text(),
        )
        self.assertNotIn("PASS=$(echo", script)

    def test_pytest_errors_and_missing_tests_reduce_reward(self):
        from programgen.modes.forward.grader import score_test_run

        result = score_test_run(
            "2 passed, 1 error in 0.2s",
            return_code=1,
            expected_count=70,
        )
        self.assertEqual(result["passed"], 2)
        self.assertEqual(result["errors"], 1)
        self.assertEqual(result["denominator"], 70)
        self.assertAlmostEqual(result["reward"], 2 / 70)
        self.assertFalse(result["complete"])

    def test_partial_success_cannot_receive_full_reward(self):
        from programgen.modes.forward.grader import score_test_run

        result = score_test_run(
            "2 passed in 0.1s",
            return_code=0,
            expected_count=70,
        )
        self.assertAlmostEqual(result["reward"], 2 / 70)
        self.assertEqual(result["reason"], "incomplete-test-count")
        self.assertFalse(result["complete"])

    def test_compile_failure_after_passing_suite_cannot_receive_full_reward(self):
        from programgen.modes.forward.grader import score_test_run

        result = score_test_run(
            "test result: ok. 20 passed; 0 failed\\nerror: could not compile package",
            return_code=101,
            expected_count=20,
        )
        self.assertEqual(result["reward"], 0.0)
        self.assertEqual(result["reason"], "compile-failed")
        self.assertFalse(result["compiled"])

    def test_ctest_summary_uses_expected_denominator(self):
        from programgen.modes.forward.grader import score_test_run

        result = score_test_run(
            "80% tests passed, 2 tests failed out of 10",
            return_code=8,
            expected_count=20,
        )
        self.assertEqual(result["passed"], 8)
        self.assertEqual(result["failed"], 2)
        self.assertEqual(result["denominator"], 20)
        self.assertAlmostEqual(result["reward"], 0.4)

    def test_non_test_phase_always_emits_zero_diagnostics(self):
        from programgen.modes.forward.grader import score_test_run

        result = score_test_run(
            "hidden test patch could not be applied",
            return_code=1,
            expected_count=20,
            phase="patch",
            reason="hidden-test-patch-failed",
        )
        self.assertEqual(result["reward"], 0.0)
        self.assertEqual(result["phase"], "patch")
        self.assertEqual(result["reason"], "hidden-test-patch-failed")

    def test_ansi_colored_pytest_summary_scores_normally(self):
        from programgen.modes.forward.grader import score_test_run

        result = score_test_run(
            f"{chr(27)}[32m10 passed{chr(27)}[0m\n",
            return_code=0,
            expected_count=10,
        )
        self.assertEqual(result["passed"], 10)
        self.assertEqual(result["reward"], 1.0)
        self.assertTrue(result["complete"])

    def test_timeout_emits_partial_metrics_from_completed_pytest_nodes(self):
        from programgen.modes.forward.grader import score_test_run

        result = score_test_run(
            "tests/test_api.py::test_one PASSED [ 10%]\n"
            "tests/test_api.py::test_two FAILED [ 20%]\n"
            "tests/test_api.py::test_three ERROR [ 30%]\n",
            return_code=124,
            expected_count=10,
            reason="verifier-timeout",
        )
        self.assertEqual(
            result["schema_version"],
            "programgen.forward-grader.v2",
        )
        self.assertEqual(result["parser"], "pytest-verbose")
        self.assertEqual(result["passed"], 1)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["errors"], 1)
        self.assertEqual(result["denominator"], 10)
        self.assertAlmostEqual(cast(float, result["reward"]), 0.1)
        self.assertFalse(result["complete"])
        self.assertEqual(result["reason"], "verifier-timeout")


class ForwardMeasuredOutputParsing(unittest.TestCase):
    def test_cargo_summaries_are_aggregated_across_suites(self):
        from programgen.modes.forward.measurement import _parse_test_output

        output = """test result: ok. 40 passed; 0 failed; 0 ignored
test result: ok. 11 passed; 0 failed; 0 ignored
test result: ok. 0 passed; 0 failed; 0 ignored
[programgen] test exit code: 0
"""

        self.assertEqual(
            _parse_test_output(output),
            {"passed": 51, "total": 51, "coverage": None},
        )

    def test_project_local_total_passed_failed_summaries(self):
        from programgen.modes.forward.measurement import _parse_test_output

        outputs = (
            "Total: 304 Passed: 304 Failed: 0\n[programgen] test exit code: 0\n",
            "Total: 36 | Passed: 36 | Failed: 0\n[programgen] test exit code: 0\n",
        )

        self.assertEqual(
            _parse_test_output(outputs[0]),
            {"passed": 304, "total": 304, "coverage": None},
        )
        self.assertEqual(
            _parse_test_output(outputs[1]),
            {"passed": 36, "total": 36, "coverage": None},
        )

    def test_project_local_summary_rejects_inconsistent_total(self):
        from programgen.modes.forward.measurement import _parse_test_output

        self.assertIsNone(_parse_test_output("Total: 10 Passed: 9 Failed: 0\n"))

    def test_zero_test_markers_are_never_admitted_by_exit_code(self):
        from programgen.modes.forward.measurement import _parse_test_output

        outputs = (
            """ok\texample/pkg\t0.001s [no test files]
[programgen] test exit code: 0
""",
            """No tests were found!!!
[programgen] test exit code: 0
""",
            """Total Tests: 0
[programgen] test exit code: 0
""",
        )
        for output in outputs:
            self.assertIsNone(_parse_test_output(output), output)

    def test_go_mixed_test_and_no_test_packages_counts_tested_packages(self):
        from programgen.modes.forward.measurement import _parse_test_output

        output = """?\texample/cmd\t[no test files]
ok\texample/pkg\t0.014s
?\texample/internal\t[no test files]
ok\texample/other\t0.021s
[programgen] test exit code: 0
"""

        self.assertEqual(
            _parse_test_output(output),
            {"passed": 2, "total": 2, "coverage": None},
        )

    def test_go_failed_package_is_counted_on_exit_one(self):
        from programgen.modes.forward.measurement import _parse_test_output

        output = """?\texample/cmd\t[no test files]
ok\texample/pkg\t0.014s
--- FAIL: TestLocalStore (0.01s)
FAIL
FAIL\texample/store\t0.021s
FAIL
[programgen] test exit code: 1
"""

        self.assertEqual(
            _parse_test_output(output),
            {"passed": 1, "total": 2, "coverage": None},
        )

    def test_python_measured_command_preserves_pytest_exit_code(self):
        from programgen.modes.forward.measurement import (
            _python_measured_test_command,
        )

        command = _python_measured_test_command(
            ["python3", "-m", "pytest", "-vv", "tests/test_selected.py"]
        )

        self.assertIn("pytest_rc=$?", command)
        self.assertIn("[programgen] test exit code: %s", command)
        self.assertIn("tests/test_selected.py", command)
        self.assertIn("COVERAGE_FILE=/tmp/programgen.coverage", command)
        self.assertEqual(command.count("coverage json --ignore-errors"), 2)
        self.assertTrue(command.endswith("exit $pytest_rc"))

    def test_bash_wrapped_measured_command_emits_exit_code_marker(self):
        """The budget-limited wrapper must emit the marker too.

        Every limited Python suite now arrives as ``bash -lc <script>``. Without
        the marker ``_parse_test_output`` reads ``exit_code=None`` and the
        ``test_output_unparsed`` guard silently stops firing.
        """
        from programgen.modes.forward.measurement import (
            _parse_test_output,
            _python_measured_test_command,
        )

        command = _python_measured_test_command(
            ["bash", "-lc", "set -uo pipefail\nrun=(python3 -m pytest -vv t.py)"]
        )

        self.assertIn("pytest_rc=$?", command)
        self.assertIn("[programgen] test exit code: %s", command)
        self.assertTrue(command.endswith("exit $pytest_rc"))
        parsed = _parse_test_output(
            "46 passed, 3 failed, 80 deselected in 12.00s\n"
            "[programgen] test exit code: 2\n"
        )
        self.assertEqual(parsed["failure_kind"], "test_output_unparsed")

    def test_pytest_errors_override_misleading_zero_exit_marker(self):
        from programgen.modes.forward.measurement import _parse_test_output

        output = """
E fixture 'requests_mock' not found
2 failed, 14 passed, 6 skipped, 8 errors in 4.82s
COVERAGE_PERCENT=45.9165
[programgen] test exit code: 0
"""

        parsed = _parse_test_output(output)

        self.assertEqual(parsed["passed"], 14)
        self.assertEqual(parsed["total"], 24)
        self.assertEqual(parsed["failure_kind"], "test_environment_failed")

    def test_incomplete_pytest_exit_cannot_pass_from_partial_summary(self):
        from programgen.modes.forward.measurement import _parse_test_output

        output = """
collected 129 items
46 passed, 3 failed, 80 deselected in 287.57s
[programgen] test exit code: 2
"""

        parsed = _parse_test_output(output)

        self.assertEqual(parsed["passed"], 46)
        self.assertEqual(parsed["total"], 49)
        self.assertEqual(parsed["failure_kind"], "test_output_unparsed")
        self.assertIn("exit code 2", parsed["failure_summary"])

    def test_missing_openssl_is_a_deterministic_system_dependency_failure(self):
        from programgen.modes.forward.measurement import (
            _classify_measured_failure,
        )

        output = """
error: failed to run custom build command for `openssl-sys v0.9.115`
Could not find openssl via pkg-config:
For example, `libssl-dev` on Ubuntu.
[programgen] test exit code: 101
"""
        parsed = _classify_measured_failure(output)

        self.assertEqual(parsed["failure_kind"], "missing_system_dependency")
        self.assertIn("openssl", parsed["failure_summary"].lower())

    def test_shared_python_toolchain_install_race_is_retryable(self):
        from programgen.modes.forward.mode import _selection_failure_retryable

        transient = {
            "failure_kind": "provision_failed",
            "raw_output": (
                "error: failed to create file "
                "`/workspace/Program-gen/run/toolchains/python/"
                "cpython-3.10/lib/python3.10/EXTERNALLY-MANAGED`: "
                "No such file or directory (os error 2)"
            ),
        }
        deterministic = {
            "failure_kind": "provision_failed",
            "raw_output": "fatal error: liburing.h: No such file or directory",
        }

        self.assertTrue(_selection_failure_retryable(transient))
        self.assertFalse(_selection_failure_retryable(deterministic))

    def test_missing_pkg_config_system_library_is_deterministic(self):
        from programgen.modes.forward.measurement import (
            _classify_measured_failure,
        )

        output = """
The system library `alsa` required by crate `alsa-sys` was not found.
The file `alsa.pc` needs to be installed and the PKG_CONFIG_PATH environment variable must contain its parent directory.
[programgen] test exit code: 101
"""
        parsed = _classify_measured_failure(output)

        self.assertEqual(parsed["failure_kind"], "missing_system_dependency")
        self.assertIn("required by crate", parsed["failure_summary"].lower())

    def test_pyo3_python_version_mismatch_is_unsupported_runtime(self):
        from programgen.modes.forward.measurement import (
            _classify_measured_failure,
        )

        output = """
error: cannot set a minimum Python version 3.13 higher than the interpreter version 3.10
[programgen] test exit code: 101
"""
        parsed = _classify_measured_failure(output)

        self.assertEqual(parsed["failure_kind"], "unsupported-runtime")
        self.assertIn("minimum python version", parsed["failure_summary"].lower())

    def test_empty_pytest_collection_has_no_runnable_tests(self):
        from programgen.modes.forward.measurement import (
            _classify_measured_failure,
        )

        parsed = _classify_measured_failure(
            "collecting ... collected 0 items\n[programgen] test exit code: 5\n"
        )

        self.assertEqual(parsed["failure_kind"], "no-runnable-tests")

    def test_empty_collection_with_error_remains_retryable_collection_failure(self):
        from programgen.modes.forward.measurement import (
            _classify_measured_failure,
        )

        parsed = _classify_measured_failure(
            "collected 0 items / 1 error\nERROR collecting tests/test_api.py\n"
        )

        self.assertEqual(parsed["failure_kind"], "test_collection_failed")

    def test_all_skipped_pytest_suite_is_not_retryable_output_failure(self):
        from programgen.modes.forward.measurement import _parse_test_output

        parsed = _parse_test_output(
            "81 skipped, 2 warnings in 3.10s\n[programgen] test exit code: 0\n"
        )

        self.assertEqual(parsed["passed"], 0)
        self.assertEqual(parsed["total"], 0)
        self.assertEqual(parsed["failure_kind"], "no-runnable-tests")
        self.assertIn("81", parsed["failure_summary"])

    def test_pytest_internal_error_is_classified_as_collection_failure(self):
        from programgen.modes.forward.measurement import _parse_test_output

        output = "INTERNALERROR> SystemExit: dependency unavailable\n16 errors in 127.15s\n[programgen] test exit code: 3\n"
        parsed = _parse_test_output(output)

        self.assertEqual(parsed["passed"], 0)
        self.assertEqual(parsed["total"], 16)
        self.assertEqual(parsed["failure_kind"], "test_collection_failed")

    def test_unittest_failed_summary_reports_actual_pass_rate(self):
        from programgen.modes.forward.measurement import _parse_test_output

        output = "Ran 68 tests in 192.595s\n\nFAILED (failures=3)\n[programgen] test exit code: 1\n"

        self.assertEqual(
            _parse_test_output(output), {"passed": 65, "total": 68, "coverage": None}
        )

    def test_unittest_summary_excludes_skips_and_expected_failures(self):
        from programgen.modes.forward.measurement import _parse_test_output

        output = "Ran 12 tests in 1.0s\n\nOK (skipped=2, expected failures=1)\n"

        self.assertEqual(
            _parse_test_output(output), {"passed": 9, "total": 9, "coverage": None}
        )

    def test_programgen_exit_code_zero_without_a_test_summary_is_not_passing(self):
        from programgen.modes.forward.measurement import _parse_test_output

        out = _parse_test_output(
            ".... [100%]\nCOVERAGE_PERCENT=90.0000\n[programgen] test exit code: 0\n"
        )

        self.assertIsNone(out)

    def test_programgen_exit_code_zero_with_go_package_success_is_passing(self):
        from programgen.modes.forward.measurement import _parse_test_output

        out = _parse_test_output(
            "ok\texample/pkg\t0.015s\n[programgen] test exit code: 0\n"
        )

        self.assertEqual(out, {"passed": 1, "total": 1, "coverage": None})

    def test_programgen_exit_code_zero_does_not_hide_empty_test_suite(self):
        from programgen.modes.forward.measurement import _parse_test_output

        out = _parse_test_output("collected 0 items\n[programgen] test exit code: 0\n")

        self.assertIsNone(out)

    def test_coverage_parser_prefers_pytest_cov_table_when_outer_coverage_has_no_data(
        self,
    ):
        from programgen.modes.forward.measurement import _parse_coverage_percent

        text = """
Name                     Stmts   Miss  Cover   Missing
------------------------------------------------------
zuulcilint/__main__.py     256     49    81%   59-70
------------------------------------------------------
TOTAL                      522     66    87%
63 passed in 22.08s
/usr/local/lib/python3.10/dist-packages/coverage/control.py:956: CoverageWarning: No data was collected. (no-data-collected)
COVERAGE_PERCENT=0.0000
"""

        self.assertEqual(_parse_coverage_percent(text), 87.0)

    def test_coverage_parser_accepts_decimal_multicolumn_total(self):
        from programgen.modes.forward.measurement import _parse_coverage_percent

        text = """
Name                  Stmts   Miss Branch BrPart   Cover
-------------------------------------------------------
TOTAL                  3041    316    992    134  86.51%
CoverageWarning: No data was collected. (no-data-collected)
COVERAGE_PERCENT=0.0000
"""

        self.assertEqual(_parse_coverage_percent(text), 86.51)


class ForwardNoSpecOnly(unittest.TestCase):
    def test_gate_no_report_fails_not_pass(self):
        from programgen.models import RepoEnv
        from programgen.modes.forward.env import repo_selection_gate

        with tempfile.TemporaryDirectory() as t:
            cfg = load_create_config(repo="u/r")
            object.__setattr__(cfg.env, "builder", "measured")
            env = RepoEnv(
                image_tag="pgwob/x:env",
                workdir="/workspace/repo",
                test_command=["true"],
                repo="u/r",
                commit="a",
                language="rust",
                user="u",
            )
            st = StageState(Path(t) / "s")
            # no docker build => _run_tests_measured returns None => must FAIL, not pass
            res = repo_selection_gate(cfg, st, Path(t), env)
            self.assertFalse(res["passed"])
            self.assertNotEqual(res["mode"], "spec-only")

    def test_injected_still_works(self):
        from programgen.models import RepoEnv
        from programgen.modes.forward.env import repo_selection_gate

        with tempfile.TemporaryDirectory() as t:
            cfg = load_create_config(repo="u/r")
            env = RepoEnv(
                image_tag="pgwob/x:env",
                workdir="/workspace/repo",
                test_command=["true"],
                repo="u/r",
                commit="a",
                language="rust",
                user="u",
            )
            st = StageState(Path(t) / "s")
            res = repo_selection_gate(
                cfg, st, Path(t), env, injected_report={"passed": 20, "total": 20}
            )
            self.assertTrue(res["passed"])
            self.assertEqual(res["mode"], "injected")


class ForwardPassedPtp(unittest.TestCase):
    def test_filter_passed_ptp_keeps_only_passing(self):
        from programgen.modes.forward.test_payloads import filter_passed_ptp

        m = {
            "unit_test": ["a::t1", "a::t2", "a::t3"],
            "passed_ptp": ["a::t1", "a::t2", "a::t3"],
        }
        out = filter_passed_ptp(m, ["a::t1", "a::t3"])
        self.assertEqual(out["passed_ptp"], ["a::t1", "a::t3"])
        self.assertEqual(out["unit_test"], ["a::t1", "a::t2", "a::t3"])  # full set kept
        self.assertEqual(out["ptp_dropped"], ["a::t2"])
        self.assertEqual(out["ptp_method"], "runtime-passing")

    def test_filter_passed_ptp_empty_parse_falls_back(self):
        from programgen.modes.forward.test_payloads import filter_passed_ptp

        m = {"unit_test": ["a::t1"], "passed_ptp": ["a::t1"]}
        out = filter_passed_ptp(m, [])  # parser couldn't extract ids
        self.assertEqual(out["passed_ptp"], ["a::t1"])  # keep enumerated
        self.assertEqual(out["ptp_method"], "suite-passrate")

    def test_filter_passed_ptp_subtracts_quiet_pytest_failures(self):
        from programgen.modes.forward.test_payloads import filter_passed_ptp

        m = {
            "unit_test": ["tests.test_a::t1", "tests.test_a::t2", "tests.test_a::t3"],
            "passed_ptp": ["tests.test_a::t1", "tests.test_a::t2", "tests.test_a::t3"],
        }
        out = filter_passed_ptp(m, [], ["tests/test_a.py::t2"])
        self.assertEqual(out["passed_ptp"], ["tests.test_a::t1", "tests.test_a::t3"])
        self.assertEqual(out["ptp_dropped"], ["tests.test_a::t2"])
        self.assertEqual(out["ptp_method"], "runtime-failure-subtraction")


class ForwardBuildContext(unittest.TestCase):
    def test_build_env_sh_uses_environment_context(self):
        from programgen.modes.forward.env import _build_env_sh

        sh = _build_env_sh("pgwob/x:inference", "pgwob/x:eval")
        self.assertIn("docker build", sh)
        self.assertIn("environment", sh)

    def test_final_image_build_context_uses_canonical_copy_exclusions(self):
        from programgen.modes.forward.measurement import _copy_repo_build_context

        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "repo"
            (src / "src").mkdir(parents=True)
            (src / "src" / "pkg.py").write_text("VALUE = 1")
            (src / "src" / "pkg" / "build").mkdir(parents=True)
            (src / "src" / "pkg" / "build" / "__init__.py").write_text("VALUE = 2")
            (src / "build").mkdir()
            (src / "build" / "generated.py").write_text("generated")
            (src / ".git").mkdir()
            (src / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
            (src / "broken-link").symlink_to("missing-target")
            for name in (".claude", ".codex", ".worktrees", ".nox", ".tox"):
                hidden = src / name / "agent"
                hidden.mkdir(parents=True)
                (hidden / "leak.py").write_text("raise AssertionError")
            dest = Path(t) / "context"

            _copy_repo_build_context(src, dest)

            self.assertTrue((dest / "src" / "pkg.py").is_file())
            self.assertTrue((dest / "src" / "pkg" / "build" / "__init__.py").is_file())
            self.assertFalse((dest / "build").exists())
            self.assertTrue((dest / "broken-link").is_symlink())
            self.assertEqual((dest / "broken-link").readlink(), Path("missing-target"))
            self.assertFalse((dest / ".git").exists())
            self.assertFalse((dest / ".claude").exists())
            self.assertFalse((dest / ".codex").exists())
            self.assertFalse((dest / ".worktrees").exists())
            self.assertFalse((dest / ".nox").exists())
            self.assertFalse((dest / ".tox").exists())

    def test_environment_build_context_can_preserve_git_metadata(self):
        from programgen.modes.forward.measurement import _copy_repo_build_context

        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "repo"
            (src / "src").mkdir(parents=True)
            (src / "src" / "pkg.py").write_text("VALUE = 1")
            (src / ".git").mkdir()
            (src / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
            dest = Path(t) / "environment-context"

            _copy_repo_build_context(src, dest, include_git_metadata=True)

            self.assertEqual(
                (dest / ".git" / "HEAD").read_text(), "ref: refs/heads/main\n"
            )

    def test_declared_packaging_input_is_restored_without_agent_workspace(self):
        from programgen.modes.forward.measurement import _copy_repo_build_context
        from programgen.modes.forward.output import _copytree_if

        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "repo"
            required = src / ".claude/commands/shipgate.md"
            required.parent.mkdir(parents=True)
            required.write_text("required by Hatch")
            leak = src / ".claude/agent/private.txt"
            leak.parent.mkdir(parents=True)
            leak.write_text("must stay excluded")
            env_dest = Path(t) / "env-context"
            task_dest = Path(t) / "task-context"

            preserve = (".claude/commands/shipgate.md",)
            _copy_repo_build_context(src, env_dest, preserve_paths=preserve)
            _copytree_if(src, task_dest, preserve_paths=preserve)

            for dest in (env_dest, task_dest):
                self.assertEqual((dest / preserve[0]).read_text(), "required by Hatch")
                self.assertFalse((dest / ".claude/agent").exists())

    def test_copytree_if_ships_repo_excludes_git_and_caches(self):
        from programgen.modes.forward.output import _copytree_if

        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "repo"
            (src / "src").mkdir(parents=True)
            (src / "src" / "main.rs").write_text("fn main(){}")
            (src / "src").chmod(0o700)
            (src / "src" / "main.rs").chmod(0o600)
            (src / ".git").mkdir()
            (src / ".git" / "HEAD").write_text("ref")
            (src / "target").mkdir()
            (src / "target" / "junk.o").write_text("junk")
            (src / "tests" / "resources" / ".nox" / "bin").mkdir(parents=True)
            (src / "tests" / "resources" / ".nox" / "bin" / "python").write_text(
                "generated"
            )
            (src / ".tox").mkdir()
            (src / ".tox" / "generated.py").write_text("generated")
            (src / "vendor").mkdir()
            (src / "vendor" / "runtime.py").write_text("VALUE = 1")
            (src / "Cargo.toml").write_text("[package]")
            dest = Path(t) / "out"
            _copytree_if(src, dest)
            self.assertTrue((dest / "src" / "main.rs").is_file())
            self.assertTrue((dest / "Cargo.toml").is_file())
            self.assertEqual((dest / "src").stat().st_mode & 0o555, 0o555)
            self.assertEqual((dest / "src" / "main.rs").stat().st_mode & 0o444, 0o444)
            # .git excluded (a nested .git can't be committed; vcs builds handled via
            # SETUPTOOLS_SCM_PRETEND_VERSION) and heavy build caches excluded
            self.assertFalse((dest / ".git").exists())
            self.assertFalse((dest / "target").exists())
            self.assertFalse((dest / "tests" / "resources" / ".nox").exists())
            self.assertFalse((dest / ".tox").exists())
            # Vendored source remains part of the import/runtime contract.
            self.assertTrue((dest / "vendor" / "runtime.py").is_file())

    def test_copytree_if_preserves_symlinks_without_following_cycles(self):
        from programgen.modes.forward.output import _copytree_if

        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "repo"
            src.mkdir()
            (src / "README.md").write_text("repo")
            (src / "loop").symlink_to(".", target_is_directory=True)
            (src / "missing").symlink_to("does-not-exist")
            dest = Path(t) / "out"

            _copytree_if(src, dest)

            self.assertTrue((dest / "loop").is_symlink())
            self.assertEqual((dest / "loop").readlink(), Path("."))
            self.assertTrue((dest / "missing").is_symlink())
            self.assertEqual((dest / "missing").readlink(), Path("does-not-exist"))


class ClosedBookHarnessAssembly(unittest.TestCase):
    def test_offline_rerun_mounts_canonical_harness(self) -> None:
        cfg = load_create_config(repo="owner/mypkg", no_agent=True, dry_run=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            forward = root / "forward"
            forward.mkdir()
            (forward / "test_patch.diff").write_text("")
            state = StageState(root / "work")
            test_manifest = {
                "test_count": 1,
                "unit_test": ["tests/test_hidden.py::test_ok"],
                "test_files": ["tests/test_hidden.py"],
                "test_command": ["true"],
                "test_payload_contract": {"kind": "hidden-test-patch"},
            }
            observed = {"mounted": False}

            def fake_run(command, **_kwargs):
                mounts = [
                    command[index + 1]
                    for index, value in enumerate(command[:-1])
                    if value == "-v"
                ]
                tests_mount = next(
                    value.removesuffix(":/tests:ro")
                    for value in mounts
                    if value.endswith(":/tests:ro")
                )
                tests_dir = Path(tests_mount)
                for filename in (
                    "grader.py",
                    "test.sh",
                    "tests.json",
                    "test_patch.diff",
                ):
                    self.assertTrue((tests_dir / filename).is_file())
                tests_json = json.loads((tests_dir / "tests.json").read_text())
                self.assertEqual(
                    tests_json["renderer_schema_version"],
                    "programgen.forward-renderer.v5",
                )
                self.assertEqual(tests_json["test_command"], ["true"])
                self.assertIn("_ANSI_ESCAPE", (tests_dir / "grader.py").read_text())
                observed["mounted"] = True
                return subprocess.CompletedProcess(
                    command, 0, stdout="1.0\n", stderr=""
                )

            with patch(
                "programgen.modes.forward.measurement.subprocess.run",
                side_effect=fake_run,
            ):
                verdict = _golden_rerun_offline(
                    cfg,
                    state,
                    "pgwobtest/harness:latest",
                    "/workspace/repo",
                    "",
                    forward,
                    0.9,
                    repo_path=repo,
                    test_command=["true"],
                    python_install_contract={},
                    test_manifest=test_manifest,
                )

        self.assertTrue(observed["mounted"])
        self.assertTrue(verdict["passed"])
        self.assertEqual(verdict["golden_pass_rate"], 1.0)


@unittest.skipUnless(
    __import__("shutil").which("docker"), "docker required for closed-book build gate"
)
class ClosedBookBuildGate(unittest.TestCase):
    def _env(self) -> RepoEnv:
        return RepoEnv(
            image_tag="pgwobtest/cbgate:env",
            workdir="/workspace/repo",
            test_command=["python3", "-m", "pytest", "-vv"],
            repo="",
            commit="",
            language="python",
            user="",
            pypi_name=None,
            runtime_dependencies=[],
            provision_command=[],
            runtime_manifest={},
            built=False,
        )

    def test_build_failure_is_reported(self) -> None:
        cfg = load_create_config(repo="owner/mypkg", no_agent=True, dry_run=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "repo").mkdir()
            (root / "repo" / "x.txt").write_text("x")
            state = StageState(root / "work")
            df = "FROM busybox\nRUN false\n"  # deterministic build failure
            verdict = _build_and_verify_closed_book(
                config=cfg,
                state=state,
                env=self._env(),
                repo_path=root / "repo",
                inference_df=df,
                pre_cleanup_text="#!/bin/bash\ntrue\n",
                golden_patch="",
                forward_dir=root / "forward",
                threshold=0.9,
                test_command=["true"],
                python_install_contract={},
                test_manifest={},
            )
        self.assertFalse(verdict["built"])
        self.assertFalse(verdict["passed"])
        self.assertEqual(verdict["reason"], "final-image-build-failed")

    def test_built_image_with_no_reward_is_ungradeable(self) -> None:
        # Image builds and the harness IS mounted, but busybox has no python3/bash
        # verifier that writes reward.txt -> no parseable reward -> not passed.
        cfg = load_create_config(repo="owner/mypkg", no_agent=True, dry_run=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "repo").mkdir()
            (root / "forward").mkdir()
            state = StageState(root / "work")
            df = "FROM busybox\nRUN mkdir -p /workspace/repo\n"
            verdict = _build_and_verify_closed_book(
                config=cfg,
                state=state,
                env=self._env(),
                repo_path=root / "repo",
                inference_df=df,
                pre_cleanup_text="#!/bin/bash\ntrue\n",
                golden_patch="",
                forward_dir=root / "forward",
                threshold=0.9,
                test_command=["true"],
                python_install_contract={},
                test_manifest={},
            )
        self.assertTrue(verdict["built"])
        self.assertFalse(verdict["passed"])

    def test_passing_golden_scores_through_assembled_harness(self) -> None:
        # Regression for the gate mount bug: the gate must ASSEMBLE and mount the real
        # verifier harness (test.sh + grader.py + tests.json) -- not rely on a
        # state-side tests/ dir that does not exist yet. A repo whose own test passes
        # must score 1.0 through the gate; the old code left /tests unmounted -> every
        # built task became "golden-ungradeable".
        cfg = load_create_config(repo="owner/mypkg", no_agent=True, dry_run=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            (repo / "test_smoke.py").write_text("def test_ok():\n    assert True\n")
            (root / "forward").mkdir()
            # Hidden-test patch the verifier injects (adds one passing test); applied
            # with `patch -p1` so it needs no git repo.
            (root / "forward" / "test_patch.diff").write_text(
                "diff --git a/test_hidden.py b/test_hidden.py\n"
                "new file mode 100644\n"
                "--- /dev/null\n"
                "+++ b/test_hidden.py\n"
                "@@ -0,0 +1,2 @@\n"
                "+def test_hidden_ok():\n"
                "+    assert True\n"
            )
            state = StageState(root / "work")
            # Minimal python image that can run pytest, with the repo copied in.
            df = (
                "FROM python:3.11-slim\n"
                "RUN apt-get update >/dev/null 2>&1 && apt-get install -y git patch "
                ">/dev/null 2>&1\n"
                "RUN pip install --no-cache-dir pytest >/dev/null 2>&1\n"
                "WORKDIR /workspace/repo\n"
                "COPY repo/ /workspace/repo/\n"
            )
            verdict = _build_and_verify_closed_book(
                config=cfg,
                state=state,
                env=self._env(),
                repo_path=repo,
                inference_df=df,
                pre_cleanup_text="#!/bin/bash\ntrue\n",
                golden_patch="",
                forward_dir=root / "forward",
                threshold=0.9,
                test_command=["python3", "-m", "pytest", "-vv"],
                python_install_contract={
                    "strategy": "source-roots",
                    "project_root": ".",
                    "package_roots": ["."],
                    "build_backend": "",
                    "build_system_requires": [],
                    "editable": False,
                    "runtime_strategy": "source-roots",
                },
                test_manifest={
                    "test_count": 2,
                    "unit_test": [
                        "test_smoke.py::test_ok",
                        "test_hidden.py::test_hidden_ok",
                    ],
                },
            )
        self.assertTrue(verdict["built"], verdict)
        self.assertTrue(verdict["passed"], verdict)
        self.assertEqual(verdict["golden_pass_rate"], 1.0)


if __name__ == "__main__":
    unittest.main()
