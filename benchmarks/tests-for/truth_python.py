"""Per-test coverage truth for one Python repository, for the tests-for benchmark.

usage: truth_python.py REPO OUT.json [--cov DIR] [--test-dir tests] [--pytest-args ...]

Runs the repository's own suite under pytest-cov with `--cov-context=test`, then reads the `.coverage` SQLite
database (line_bits joined to context) so every executed line names the test that ran it. The truth is therefore
measured, not derived from the scanner: no code here imports aletheore.

Writes {
  "repo": name, "pin": git HEAD, "python": version, "cov": path,
  "collected": [test files pytest collects],
  "truth": {source file: [test files that execute at least one of its lines]},
  "tests_run": N, "status": "ok" | "skipped"
}.
"""

from __future__ import annotations

import argparse
import importlib.metadata as metadata
import json
import os
import sqlite3
import subprocess  # nosec B404 - a fixed argument list, never a shell
import sys
import tempfile
from pathlib import Path


def _run(cmd: list[str], cwd: Path, check: bool = True, env: dict | None = None) -> subprocess.CompletedProcess:
    print("+", " ".join(cmd[:6]), "..." if len(cmd) > 6 else "", flush=True)
    return subprocess.run(cmd, cwd=cwd, check=check, capture_output=True, text=True, env=env)  # nosec B603 - built in this file


def collected_files(repo: Path, test_dir: str, extra: list[str]) -> list[str]:
    # `-qq` prints one `path::test` line per collected item. A single `-q` is not enough: a repository whose
    # `addopts` carries `-v` (marshmallow's does) nets out to pytest's normal collect listing, which names no paths.
    # A parametrized id can itself contain "::" (an IPv6 address in marshmallow's tests did), so a line only counts
    # when its part before "::" is a file.
    result = _run(
        [sys.executable, "-m", "pytest", test_dir, "--collect-only", "-qq", "-p", "no:cacheprovider", *extra],
        repo,
        check=False,
    )
    files = {line.split("::", 1)[0] for line in result.stdout.splitlines() if "::" in line and line.split("::", 1)[0].endswith(".py")}
    return sorted(files)


def exercised_pairs(con: sqlite3.Connection) -> set[tuple[str, str]]:
    """(file, context) pairs where a line ran. Branch-enabled runs record arcs, not line bits, so both are read."""
    rows = con.execute(
        "SELECT f.path, c.context, lb.numbits FROM line_bits lb "
        "JOIN file f ON f.id = lb.file_id JOIN context c ON c.id = lb.context_id"
    ).fetchall()
    if rows:
        return {(path, context) for path, context, _ in rows}
    rows = con.execute(
        "SELECT f.path, c.context, a.fromno, a.tono FROM arc a "
        "JOIN file f ON f.id = a.file_id JOIN context c ON c.id = a.context_id"
    ).fetchall()
    pairs: set[tuple[str, str]] = set()
    for path, context, fromno, tono in rows:
        # Negative nodes are coverage's entry and exit markers, not source lines.
        if fromno and fromno > 0:
            pairs.add((path, context))
        if tono and tono > 0:
            pairs.add((path, context))
    return pairs


def truth_from_coverage(db: Path) -> dict[str, set[str]]:
    con = sqlite3.connect(str(db))
    try:
        pairs = exercised_pairs(con)
    finally:
        con.close()
    truth: dict[str, set[str]] = {}
    for path, context in pairs:
        test = str(context or "").split("|", 1)[0]
        if "::" not in test:
            continue  # a context with no test id (import time, collection) is not a test
        truth.setdefault(path, set()).add(test.split("::", 1)[0])
    return truth


def repo_relative_test(repo: Path, path: str, cache: dict[str, str]) -> str:
    """pytest reports node ids relative to its own rootdir, which is not always the repository root.

    rich keeps its suite in `tests/` and pytest's rootdir there, so a context reads `test_console.py` while the
    scan and this file speak `tests/test_console.py`. The first existing candidate wins; an unresolvable name is
    left as it came, so a mismatch shows up in the score instead of being hidden.
    """
    if path in cache:
        return cache[path]
    resolved = path
    for candidate in (repo / path, repo / "tests" / path, repo / "test" / path):
        if candidate.exists():
            resolved = candidate.resolve().relative_to(repo).as_posix()
            break
    cache[path] = resolved
    return resolved


def relative_to_repo(truth: dict[str, set[str]], repo: Path) -> dict[str, set[str]]:
    """coverage records absolute paths when --cov names a directory; the scan speaks repository-relative paths."""
    out: dict[str, set[str]] = {}
    for path, tests in truth.items():
        try:
            rel = Path(path).resolve().relative_to(repo).as_posix()
        except ValueError:
            continue  # outside the repository: not something tests-for is asked about
        out.setdefault(rel, set()).update(tests)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--cov", default="src", help="what to measure, passed to pytest-cov as --cov=... (default: src)")
    ap.add_argument("--test-dir", default="tests")
    ap.add_argument("--pytest-args", nargs=argparse.REMAINDER, default=[])
    args = ap.parse_args()

    repo = args.repo.resolve()
    out = args.out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()  # nosec B603 B607 - fixed argv
    def _version(name: str) -> str:
        try:
            return metadata.version(name)
        except metadata.PackageNotFoundError:
            return "missing"

    doc = {
        "repo": repo.name,
        "pin": head,
        "python": sys.version.split()[0],
        "pytest": _version("pytest"),
        "pytest_cov": _version("pytest-cov"),
        "cov": args.cov,
        "collected": [],
        "truth": {},
        "tests_run": 0,
        "status": "ok",
    }

    collected = collected_files(repo, args.test_dir, args.pytest_args)
    doc["collected"] = collected
    if not collected:
        doc["status"] = "skipped"
        doc["reason"] = "pytest collected no test file (or its collect output named none)"
        out.write_text(json.dumps(doc, indent=1))
        print(f"{repo.name}: no test file collected, wrote {out}")
        return 1

    with tempfile.TemporaryDirectory(prefix="tests-for-truth-") as tmp:
        db = Path(tmp) / ".coverage"
        env = dict(os.environ, COVERAGE_FILE=str(db))
        result = _run(
            [
                sys.executable, "-m", "pytest", args.test_dir, "-q", "-p", "no:cacheprovider",
                f"--cov={args.cov}", "--cov-context=test", *args.pytest_args,
            ],
            repo,
            check=False,
            env=env,
        )
        tail = (result.stdout + result.stderr).strip().splitlines()[-1:] or [""]
        print(f"suite: {tail[0][:160]}", flush=True)
        if not db.exists():
            doc["status"] = "skipped"
            doc["reason"] = f"no .coverage database written: {tail[0][:200]}"
            out.write_text(json.dumps(doc, indent=1))
            print(f"{repo.name}: {doc['reason']}, wrote {out}")
            return 1
        truth = truth_from_coverage(db)

    truth = relative_to_repo(truth, repo)
    test_paths: dict[str, str] = {}
    doc["collected"] = [repo_relative_test(repo, path, test_paths) for path in collected]
    doc["truth"] = {
        path: sorted({repo_relative_test(repo, test, test_paths) for test in tests})
        for path, tests in sorted(truth.items())
    }
    doc["tests_run"] = len({t for tests in truth.values() for t in tests})
    out.write_text(json.dumps(doc, indent=1))
    print(f"{repo.name}: {len(doc['truth'])} source files, {doc['tests_run']} test files with coverage, wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
