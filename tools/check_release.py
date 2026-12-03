#!/usr/bin/env python3
"""Scan reviewed source/history and verify locally built release archive contents."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import subprocess
import tarfile
import zipfile

PATTERNS = {
    "credential-token": re.compile(rb"(?<![\w-])(?:gh[pousr]_[A-Za-z0-9]{25,}|github_pat_[A-Za-z0-9_]{40,}|hf_[A-Za-z0-9]{25,}|sk-(?:ant-)?[A-Za-z0-9_-]{24,}|pypi-[A-Za-z0-9_-]{35,}|cfat_[A-Za-z0-9_-]{25,})"),
    "private-key": re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    "internal-address": re.compile(rb"\b(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})\b"),
    "private-work-path": re.compile(rb"/data/(?:ProgramGen(?:-work)?|Program-gen|\.opencode|\.codex|cpu-servers)(?:/|\b)"),
}
PRIVATE_FILENAMES = {"github-token.txt", "gh_tokens.txt", "llm-api.txt"}

GENERATED_SDIST = {"PKG-INFO", "setup.cfg"} | {
    "programgen.egg-info/" + name for name in (
        "PKG-INFO", "SOURCES.txt", "dependency_links.txt", "entry_points.txt",
        "requires.txt", "top_level.txt")
}


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root)


def inspect_bytes(name, data, credentials):
    findings = []
    for kind, pattern in PATTERNS.items():
        for match in pattern.finditer(data):
            findings.append({"file": name, "kind": kind,
                             "line": data[:match.start()].count(b"\n") + 1})
    for key, value in credentials.items():
        if value in data:
            findings.append({"file": name, "kind": "environment-credential",
                             "variable": key, "line": data[:data.index(value)].count(b"\n") + 1})
    return findings


def check(root, *, history=False, wheel=None, sdist=None):
    root = root.resolve()
    names = [n for n in git(root, "ls-files", "-z").decode().split("\0") if n]
    tracked = {}
    errors, findings = [], []
    credentials = {key: value.encode() for key, value in os.environ.items()
                   if re.search(r"TOKEN|API_KEY|PASSWORD|SECRET", key) and len(value) >= 16}
    for name in names:
        if Path(name).name.lower() in PRIVATE_FILENAMES:
            errors.append("credential filename in source: " + name)
        path = root / name
        if not path.is_file() or path.is_symlink():
            errors.append("missing or non-regular tracked file: " + name)
            continue
        tracked[name] = path.read_bytes()
        findings.extend(inspect_bytes(name, tracked[name], credentials))
    history_blobs = 0
    if history:
        objects = git(root, "rev-list", "--objects", "--all").decode().splitlines()
        process = subprocess.Popen(["git", "cat-file", "--batch"], cwd=root,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            for entry in objects:
                oid, _, name = entry.partition(" ")
                process.stdin.write((oid + "\n").encode())
                process.stdin.flush()
                header = process.stdout.readline().split()
                data = process.stdout.read(int(header[2]))
                if process.stdout.read(1) != b"\n":
                    raise RuntimeError("incomplete Git object stream")
                if header[1] in {b"blob", b"commit", b"tag"}:
                    findings.extend(inspect_bytes(oid + ":" + name, data, credentials))
                    history_blobs += header[1] == b"blob"
        finally:
            process.stdin.close()
            process.stdout.close()
            if process.wait() != 0:
                errors.append("Git object reader failed")
    archives = []
    for path, kind in [(wheel, "wheel"), (sdist, "sdist")]:
        if path is None:
            continue
        entries = {}
        if kind == "wheel":
            with zipfile.ZipFile(path) as archive:
                for member in archive.infolist():
                    if member.is_dir():
                        continue
                    if member.filename in entries:
                        errors.append("duplicate wheel member: " + member.filename)
                    entries[member.filename] = archive.read(member)
            expected = {"programgen/" + name.removeprefix("src/"): data
                        for name, data in tracked.items() if name.startswith("src/")}
            runtime = {name: data for name, data in entries.items() if name.startswith("programgen/")}
            if runtime != expected:
                errors.append("wheel runtime differs from reviewed source")
            if any(not name.startswith("programgen/") and ".dist-info/" not in name for name in entries):
                errors.append("wheel contains unexpected top-level files")
        else:
            with tarfile.open(path) as archive:
                for member in archive:
                    if member.isdir():
                        continue
                    name = member.name.partition("/")[2]
                    if not member.isfile() or name in entries:
                        errors.append("invalid source archive member: " + name)
                        continue
                    entries[name] = archive.extractfile(member).read()
            for name, data in entries.items():
                if name not in tracked and name not in GENERATED_SDIST:
                    errors.append("unreviewed source archive member: " + name)
                elif name in tracked and tracked[name] != data:
                    errors.append("source archive differs from reviewed file: " + name)
        for name, data in entries.items():
            if Path(name).name.lower() in PRIVATE_FILENAMES:
                errors.append("credential filename in " + kind + ": " + name)
            findings.extend(inspect_bytes(path.name + ":" + name, data, credentials))
        archives.append({"file": path.name, "members": len(entries),
                         "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    return {"passed": not errors and not findings, "tracked_files": len(names),
            "history_blobs": history_blobs, "archives": archives,
            "findings": findings, "errors": errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--history", action="store_true", help="Include all locally referenced Git history.")
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--sdist", type=Path)
    parser.add_argument("--release", action="store_true", help="Require both built distributions and scan history.")
    parser.add_argument("--upload", action="store_true", help="Check the release and upload those exact archives with Twine.")
    args = parser.parse_args()
    if (args.release or args.upload) and not (args.wheel and args.sdist):
        parser.error("release verification requires both --wheel and --sdist")

    with tempfile.TemporaryDirectory() as directory:
        wheel, sdist = args.wheel, args.sdist
        if args.upload:
            if not wheel.name.endswith(".whl") or not sdist.name.endswith(".tar.gz"):
                parser.error("expected a .whl and a .tar.gz")
            # Twine must read the same bytes that passed the guard.
            wheel = Path(shutil.copyfile(wheel, Path(directory) / wheel.name))
            sdist = Path(shutil.copyfile(sdist, Path(directory) / sdist.name))
        report = check(args.source_root, history=args.release or args.upload or args.history, wheel=wheel, sdist=sdist)
        print(json.dumps(report, indent=2), flush=True)
        if not report["passed"]:
            raise SystemExit(1)
        if args.upload:
            subprocess.run([sys.executable, "-m", "twine", "upload", str(wheel), str(sdist)], check=True)


if __name__ == "__main__":
    main()
