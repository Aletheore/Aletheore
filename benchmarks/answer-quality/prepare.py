"""Copy the corpus into a work directory and scan each repository there, so the corpus itself stays clean.

usage: prepare.py --corpus DIR --work DIR

The corpus directory holds the RealWorld implementations (see README.md): rw-fastapi, rw-spring, rw-express, rw-react, and for
the other languages http4k, gin, axum, aspnet, laravel, rails, vapor, jq and fmt.
The work directory gets rw-fastapi, rw-spring and rw-combined (backend = rw-express, frontend = rw-react), each scanned,
so `.aletheore/air.json` and the code-graph index (with function facts) sit inside each copy.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess  # nosec B404 - runs the local aletheore CLI on benchmark checkouts
import sys
from pathlib import Path

LAYOUT = {
    "rw-fastapi": {".": "rw-fastapi"},
    "rw-spring": {".": "rw-spring"},
    "rw-combined": {"backend": "rw-express", "frontend": "rw-react"},
    # the other languages: one checkout each, the largest suitable one in the corpus (see README.md)
    "rw-kotlin": {".": "http4k"},
    "rw-go": {".": "gin"},
    "rw-rust": {".": "axum"},
    "rw-csharp": {".": "aspnet"},
    "rw-php": {".": "laravel"},
    "rw-ruby": {".": "rails"},
    "rw-swift": {".": "vapor"},
    "rw-c": {".": "jq"},
    "rw-cpp": {".": "fmt"},
}


def corpus_dir(repo: str) -> str | None:
    """The corpus directory a single-checkout set is cut from, or None for a combined set."""
    parts = LAYOUT.get(repo, {})
    return parts.get(".")
SKIP = shutil.ignore_patterns(".git", "node_modules", ".venv", "venv", "build", "target", "__pycache__", ".aletheore")


def cli() -> list[str]:
    beside = Path(sys.executable).parent / "aletheore"      # the CLI of the environment running this script, not whatever is on PATH
    exe = str(beside) if beside.exists() else shutil.which("aletheore")
    return [exe] if exe else [sys.executable, "-m", "aletheore.cli"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--only", action="append", help="prepare only this work name (repeatable), e.g. rw-go")
    args = ap.parse_args()
    for name, parts in LAYOUT.items():
        if args.only and name not in args.only:
            continue
        dest = args.work / name
        if dest.exists():
            shutil.rmtree(dest)
        for sub, src_name in parts.items():
            src = args.corpus / src_name
            if not src.is_dir():
                print(f"missing corpus checkout {src}", file=sys.stderr)
                return 2
            shutil.copytree(src, dest if sub == "." else dest / sub, ignore=SKIP)
        print(f"scanning {dest}", flush=True)
        # the packs use routes, symbols, imports and calls only: skip the network and slow checks
        flags = ["--no-check-vulnerabilities", "--no-check-licenses", "--no-scan-git-history", "--no-check-static-analysis"]
        done = subprocess.run([*cli(), "scan", str(dest), *flags], capture_output=True, text=True)  # nosec B603 - fixed argv, no shell
        if done.returncode != 0:
            print(done.stdout[-600:], done.stderr[-600:], file=sys.stderr)
            return done.returncode
    print("ready:", ", ".join(n for n in LAYOUT if not args.only or n in args.only))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
