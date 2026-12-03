from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from programgen import __version__
from programgen.config import load_create_config, load_produce_config, load_search_config, normalize_mode
from programgen.inventory.github import search_github
from programgen.pipeline import create_task_result
from programgen.production import produce_tasks


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="programgen",
        description="Generate Harbor-compatible and ProgramBench-compatible tasks from repositories.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    search = commands.add_parser("search", help="Find GitHub repositories and write candidates.jsonl.")
    search.add_argument("--config", type=Path, default=Path("programgen.toml"))
    search.add_argument("--token-file", type=Path)
    search.add_argument("--check", "--plan", dest="check", action="store_true", help="Check the search request without calling GitHub.")

    create = commands.add_parser("create", help="Build one task from a repository.")
    create.add_argument("--config", type=Path, default=Path("programgen.toml"))
    create.add_argument("--repo")
    create.add_argument("--ref")
    create.add_argument("--mode", choices=("reverse", "forward"))
    create.add_argument("--binary")
    create.add_argument("--output-format", choices=("harbor", "programbench-native", "both"))
    create.add_argument("--output", type=Path)
    create.add_argument("--force", action="store_true")
    create.add_argument("--resume", action="store_true")
    create.add_argument("--no-agent", "--no-llm", dest="no_agent", action="store_true", help=argparse.SUPPRESS)
    create.add_argument("--check", action="store_true", help="Check effective production settings without generation.")
    create.add_argument("--certify", action="store_true", help=argparse.SUPPRESS)

    produce = commands.add_parser("produce", help="Generate tasks concurrently on this node.")
    produce.add_argument("--config", type=Path, default=Path("programgen.toml"))
    produce.add_argument("--check", action="store_true", help="Validate the input file and configuration only.")
    produce.add_argument("--detailed", action="store_true", help="Include per-candidate records in --check JSON.")

    verify = commands.add_parser("verify", help="Verify task quality evidence and replay its original consumer.")
    verify.add_argument("task", type=Path)
    verify.add_argument("--level", choices=("layout", "quality", "full"), default="full")
    verify.add_argument("--evidence", type=Path, help="New directory for results and raw evidence.")
    verify.add_argument("--generation-evidence", type=Path, help="External generation evidence for historical tasks.")
    verify.add_argument("--review-config", type=Path, help="Run a fresh PB semantic review using this create preset.")
    verify.add_argument("--oracle-override", type=Path, help="Diagnostic replay only; cannot certify the original task.")
    return parser


def _check_runtime(config):
    from programgen.diagnostics import doctor

    report = doctor(config)
    if not report["passed"]:
        details = {row["check"]: row for row in report.get("checks", [])}
        reasons = [name + ": " + str(details.get(name, {}).get("diagnostic") or "check failed")
                   for name in report["errors"]]
        raise RuntimeError("environment preflight failed: " + "; ".join(reasons))


def _progress(record):
    label = "Processing" if record["event"] == "start" else record.get("status", "finished").capitalize()
    message = f"{label}: {record['repo']} ({record['mode'].replace('_', '-')})"
    if record.get("failure_kind"):
        message += " — " + record["failure_kind"]
    if record.get("task_dir"):
        message += " → " + str(record["task_dir"])
    print(message, file=sys.stderr, flush=True)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "search":
            config = load_search_config(args.config, token_file=args.token_file)
            if args.check:
                print(json.dumps({"query": config.query, "limit": config.limit, "language": config.language, "output": str(config.output)}, sort_keys=True))
                return 0
            records = search_github(config)
            print(json.dumps({"output": str(config.output), "candidates": len(records)}, sort_keys=True))
            return 0
        if args.command == "create":
            config = load_create_config(
                config_path=args.config,
                repo=args.repo,
                ref=args.ref,
                mode=args.mode,
                output=args.output,
                force=args.force,
                resume=args.resume,
                no_agent=args.no_agent,
                binary=args.binary,
                output_format=args.output_format,
            )
            from programgen.verification.policy import production_policy, require_production_policy
            if args.check:
                report = production_policy(config)
                print(json.dumps(report, sort_keys=True))
                return 0 if report["passed"] else 1
            certify = not args.no_agent
            if certify:
                require_production_policy(config)
                _check_runtime(config)
            print(f"Creating: {config.repo} ({config.mode})", file=sys.stderr, flush=True)
            if certify:
                from programgen.production import create_certified_task
                record = create_certified_task(config)
                print(json.dumps({"task_dir": record["task_dir"], "mode": config.mode,
                                  "certified": True, "status": record["status"]}, sort_keys=True))
                return 0
            result = create_task_result(config)
            record = result.record()
            print(json.dumps({"task_dir": str(result.task_dir), "mode": config.mode,
                              "certified": certify, "status": record.get("status")}, sort_keys=True))
            return 0 if result.quality.accepted else 1
        if args.command == "produce":
            if args.detailed and not args.check:
                raise ValueError("--detailed requires --check")
            config = load_produce_config(args.config)
            if not args.check:
                report = produce_tasks(config, check=True)
                if not report["passed"]:
                    errors = [error for row in report["records"] for error in row.get("errors", [])]
                    raise ValueError("input/configuration preflight failed: " + "; ".join(errors))
                selected_modes = {row["mode"] for row in report["records"]}
                presets = list(config.create_configs.values()) or [config.create]
                for preset in presets:
                    if normalize_mode(preset.mode) in selected_modes:
                        _check_runtime(preset)
            summary = produce_tasks(config, check=args.check, progress=None if args.check else _progress)
            display = summary if args.check else {**summary, "output": str(config.output.resolve()),
                                                  "promoted_file": str(config.promoted.resolve())}
            if args.check and not args.detailed:
                records = summary["records"]
                display = {key: value for key, value in summary.items() if key != "records"}
                display["modes"] = sorted({row["mode"] for row in records})
                display["errors"] = sorted({error for row in records for error in row.get("errors", [])})
            print(json.dumps(display, sort_keys=True))
            if args.check:
                return 0 if summary["passed"] else 1
            return 0 if summary.get("errors", summary["failed"]) == 0 else 1
        if args.command == "verify":
            from programgen.verification.verify import verify_task
            report = verify_task(args.task, level=args.level, evidence=args.evidence, generation=args.generation_evidence,
                                 review_config=load_create_config(repo="verification/task", config_path=args.review_config) if args.review_config else None,
                                 oracle_override=args.oracle_override)
            print(json.dumps(report, sort_keys=True))
            return 0 if report["passed"] else 1
    except KeyboardInterrupt:
        print("Interrupted. Certified publications are preserved; rerun with resume to continue.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"programgen: {exc}", file=sys.stderr)
        return 1
    return 2
