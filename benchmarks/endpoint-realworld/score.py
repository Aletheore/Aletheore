#!/usr/bin/env python3
"""Endpoint recall and precision of the scanner on real applications, against the RealWorld (Conduit) API spec.

The truth is the spec's 19 routes, independent of any scanner and of this repository. Every implementation in corpus.txt
(one per framework, pinned to a commit) is copied, scanned with endpoint mapping on, and compared with the spec: a route
counts when method and path match with every parameter written `{}`. `strict` keeps the `/api` prefix; `loose` drops a
leading `/api`, which deployment or a mount outside the code often supplies. HEAD and OPTIONS are ignored.

usage: score.py [--corpus DIR] [--json OUT] [name ...]
Clones are made into --corpus (default ~/dev/endpoint-realworld-corpus) at the pinned commit when missing."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess  # nosec B404 - runs git, rsync and the scanner with literal argument lists, never a shell
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = Path(os.environ.get("ALETHEORE_SRC") or HERE.parents[1] / "src")  # a frozen copy lets the scanner be edited during a long run
SPEC = [("POST", "/api/users/login"), ("POST", "/api/users"), ("GET", "/api/user"), ("PUT", "/api/user"), ("GET", "/api/profiles/{}"),
        ("POST", "/api/profiles/{}/follow"), ("DELETE", "/api/profiles/{}/follow"), ("GET", "/api/articles"), ("GET", "/api/articles/feed"),
        ("POST", "/api/articles"), ("GET", "/api/articles/{}"), ("PUT", "/api/articles/{}"), ("DELETE", "/api/articles/{}"),
        ("POST", "/api/articles/{}/comments"), ("GET", "/api/articles/{}/comments"), ("DELETE", "/api/articles/{}/comments/{}"),
        ("POST", "/api/articles/{}/favorite"), ("DELETE", "/api/articles/{}/favorite"), ("GET", "/api/tags")]


def norm(path: str) -> str:
    path = re.sub(r"<(?:[^:>]+:)?[^>]+>|\{[^}]*\}|(?<=/):[A-Za-z_]\w*|\[[^\]]+\]|\(\?P<[^>]+>[^)]*\)|(?<=/)\*\w*", "{}", path)
    path = re.sub(r"/+", "/", path)
    if not path.startswith("/"):
        path = "/" + path
    return (path.rstrip("/") or "/").lower()


def loose(path: str) -> str:
    return re.sub(r"^/api(?=/|$)", "", path) or "/"


def corpus_entries() -> list[tuple[str, str, str, bool]]:
    """(name, repo, commit, serves_the_api). A fourth column `ui` marks a web-UI application: it is scanned and listed but is not
    held to the API spec, so it stays out of the recall mean."""
    rows = []
    for line in (HERE / "corpus.txt").read_text().splitlines():
        fields = line.split()
        if fields and fields[0].startswith("#"):
            continue
        if fields and len(fields) < 3:
            raise SystemExit(f"corpus.txt: expected 'name owner/repo sha [ui]', got {line!r}")
        if fields:
            rows.append((fields[0], fields[1], fields[2], "ui" not in fields[3:]))
    return rows


_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SHA = re.compile(r"^[0-9a-f]{40}$")


def _tool(name: str) -> str:
    """Absolute path of an external tool, so no subprocess call resolves a bare name from PATH at run time."""
    found = shutil.which(name)
    if found is None:
        raise SystemExit(f"{name} is required but was not found on PATH")
    return found


def ensure_clone(root: Path, name: str, repo: str, sha: str) -> Path:
    if not (_NAME.match(name) and _REPO.match(repo) and _SHA.match(sha)):
        raise ValueError(f"refusing a corpus entry with an unexpected shape: {name!r} {repo!r} {sha!r}")
    git = _tool("git")
    dest = root / name
    if not dest.exists():
        subprocess.run([git, "clone", "-q", f"https://github.com/{repo}.git", str(dest)], check=True)  # nosec B603 - absolute git, validated repo slug
    subprocess.run([git, "-C", str(dest), "checkout", "-q", sha], check=True)  # nosec B603 - absolute git, 40-hex sha validated above
    return dest


def scan(source: Path, home: Path) -> list[dict]:
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "repo"
        subprocess.run([_tool("rsync"), "-a", "--exclude", ".git", "--exclude", ".aletheore", f"{source}/", f"{copy}/"], check=True)  # nosec B603 - absolute rsync, literal argv
        env = {**os.environ, "HOME": str(home), "PYTHONPATH": str(SRC)}
        subprocess.run([sys.executable, "-m", "aletheore.cli", "scan", str(copy), "--yes", "--no-check-vulnerabilities", "--no-check-licenses",
                        "--no-map-schema", "--no-check-static-analysis"], env=env, capture_output=True, text=True, timeout=1500)  # nosec B603 - this interpreter running the scanner, literal argv
        found = json.loads((copy / ".aletheore" / "air.json").read_text())["repository"]["api_endpoints"]["endpoints"]
        # An API contract (openapi.yaml / swagger.json) lists what a service is meant to serve, and several corpus repositories ship the
        # RealWorld spec itself: scoring those would credit routes the application never implements. This benchmark measures reading code.
        return [e for e in found if e.get("framework") != "openapi"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*")
    ap.add_argument("--corpus", default=str(Path.home() / "dev" / "endpoint-realworld-corpus"))
    ap.add_argument("--json", help="write per-implementation results here")
    args = ap.parse_args()
    root = Path(args.corpus)
    root.mkdir(parents=True, exist_ok=True)
    truth = {(m, norm(p)) for m, p in SPEC}
    truth_loose = {(m, loose(norm(p))) for m, p in SPEC}
    rows: dict[str, dict] = {}
    print(f"{'impl':10s} {'listed':>6s} | {'strict  P / R':24s} | loose (no /api)  P / R")
    with tempfile.TemporaryDirectory() as home:
        for name, repo, sha, serves_api in corpus_entries():
            if args.names and name not in args.names:
                continue
            try:
                endpoints = scan(ensure_clone(root, name, repo, sha), Path(home))
            except Exception as exc:  # noqa: BLE001 - a failed scan is a result, not a crash
                print(f"{name:10s} scan failed: {exc!r}")
                rows[name] = {"error": repr(exc)}
                continue
            got = {((e.get("method") or "UNKNOWN").upper(), norm(e["path"])) for e in endpoints
                   if e.get("path") is not None and (e.get("method") or "UNKNOWN").upper() not in ("HEAD", "OPTIONS")}
            got_loose = {(m, loose(p)) for m, p in got}

            def pr(listed: set, want: set) -> tuple[float, float, int]:
                hit = listed & want
                return (len(hit) / len(listed) if listed else 0.0, len(hit) / len(want), len(hit))

            strict, relaxed = pr(got, truth), pr(got_loose, truth_loose)
            rows[name] = {"listed": len(got), "api": serves_api, "strict": strict, "loose": relaxed,
                          "missing_loose": sorted(truth_loose - got_loose), "extra_loose": sorted(got_loose - truth_loose)[:10]}
            print(f"{name:10s} {len(got):6d} | {strict[0]:.2f} / {strict[1]:.2f} ({strict[2]:2d}/19)        | {relaxed[0]:.2f} / {relaxed[1]:.2f} ({relaxed[2]:2d}/19)" + ("" if serves_api else "   (web UI, not in the mean)"))
    done = [r for r in rows.values() if "loose" in r and r.get("api", True)]
    if done:
        print(f"\nmean recall: strict {sum(r['strict'][1] for r in done) / len(done):.3f}, loose {sum(r['loose'][1] for r in done) / len(done):.3f}"
              f"  | implementations at 19/19 loose: {sum(1 for r in done if r['loose'][2] == 19)} of {len(done)}")
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
