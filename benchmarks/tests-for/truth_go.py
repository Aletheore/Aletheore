"""Per-test coverage truth for one Go repository, for the tests-for benchmark.

usage: truth_go.py REPO OUT.json [--timeout 120]

Every `Test*` function in every package runs on its own with `-coverprofile` and `-coverpkg=<module>/...`, so the
profile says which files that single test executed. The test-to-file map comes from a regex over the package's
`_test.go` files, because `go test` never reports where a test is defined.
A name repeated across package x and x_test runs once and is credited to every file that defines it.

This is slow on purpose: one `go test` invocation per test is the only way to attribute coverage to a test. Build
caching keeps later invocations to a second or two each.

Writes {
  "repo": name, "pin": git HEAD, "go": version, "module": path,
  "collected": [test files],
  "truth": {source file: [test files that execute at least one of its statements]},
  "tests_run": N, "status": "ok" | "skipped"
}.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess  # nosec B404 - a fixed argument list, never a shell
import sys
import tempfile
from pathlib import Path

TEST_FUNC = re.compile(r"^func (Test[A-Za-z0-9_]*)\s*\(", re.M)
PROFILE = re.compile(r"^(.+):(\d+)\.(\d+),(\d+)\.(\d+) (\d+) (\d+)$")


def _run(cmd: list[str], cwd: Path, timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)  # nosec B603 - built in this file


def test_files_and_funcs(repo: Path, pkg_rel: str) -> dict[str, list[str]]:
    """test function name -> sorted repository-relative test files that define it.

    A name can be defined in several files of one directory: package x and package x_test may each declare TestX.
    `go test -run '^TestX$'` runs all of them in one binary, so the profile belongs to every one of those files."""
    found: dict[str, list[str]] = {}
    for path in sorted((repo / pkg_rel).glob("*_test.go")):
        rel = path.relative_to(repo).as_posix()
        for name in TEST_FUNC.findall(path.read_text(encoding="utf-8", errors="replace")):
            if rel not in found.setdefault(name, []):
                found[name].append(rel)
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--timeout", type=int, default=180)
    args = ap.parse_args()

    repo = args.repo.resolve()
    out = args.out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()  # nosec B603 B607 - fixed argv
    go_version = subprocess.run(["go", "version"], capture_output=True, text=True).stdout.strip()  # nosec B603 B607 - fixed argv
    module = ""
    for line in (repo / "go.mod").read_text(encoding="utf-8").splitlines():
        if line.startswith("module "):
            module = line.split(None, 1)[1].strip()
            break
    doc = {"repo": repo.name, "pin": head, "go": go_version, "module": module, "collected": [], "truth": {},
           "tests_run": 0, "status": "ok"}

    listed = _run(["go", "list", "-f", "{{.Dir}}|{{.ImportPath}}", "./..."], repo, args.timeout)
    packages = []
    for line in listed.stdout.splitlines():
        if "|" not in line:
            continue
        directory, import_path = line.rsplit("|", 1)
        try:
            rel = Path(directory).resolve().relative_to(repo).as_posix()
        except ValueError:
            # `go list ./...` can report a package outside the checkout (a replace directive pointing at a local
            # path, or a symlinked module directory). Its files have no repository-relative name, so it is skipped
            # out loud instead of crashing the run after thousands of tests have already been measured.
            print(f"  skipped {directory}: outside the repository", flush=True)
            continue
        packages.append((rel, import_path))

    truth: dict[str, set[str]] = {}
    seen_tests = 0
    collected: set[str] = set()
    for rel, import_path in packages:
        funcs = test_files_and_funcs(repo, rel)
        collected.update(f for files in funcs.values() for f in files)
        if not funcs:
            continue
        names = _run(["go", "test", "-list", ".*", import_path], repo, args.timeout).stdout
        # `go test -list` prints a repeated name once per package (internal and external), but one -run covers both.
        tests = list(dict.fromkeys(name for name in names.split() if name.startswith("Test") and name in funcs))
        for test in tests:
            with tempfile.TemporaryDirectory(prefix="tests-for-go-") as tmp:
                profile = Path(tmp) / "cover.out"
                run = _run(
                    ["go", "test", "-count=1", "-run", f"^{test}$", f"-coverpkg={module}/...",
                     f"-coverprofile={profile}", import_path],
                    repo,
                    args.timeout,
                )
                if not profile.exists():
                    print(f"  skipped {rel} {test}: {(run.stdout + run.stderr).strip().splitlines()[-1:] or ['']}"[:200])
                    continue
                for line in profile.read_text(encoding="utf-8", errors="replace").splitlines():
                    match = PROFILE.match(line.strip())
                    if not match or match.group(7).strip() == "0":
                        continue
                    path = match.group(1)
                    if module and path.startswith(module + "/"):
                        path = path[len(module) + 1:]
                    truth.setdefault(path, set()).update(funcs[test])
            seen_tests += 1
        print(f"  {rel}: {len(tests)} test(s)", flush=True)

    doc["truth"] = {path: sorted(tests) for path, tests in sorted(truth.items())}
    doc["collected"] = sorted(collected)
    doc["tests_run"] = seen_tests
    if not seen_tests:
        doc["status"] = "skipped"
        doc["reason"] = "no Go tests ran"
    out.write_text(json.dumps(doc, indent=1))
    print(f"{repo.name}: {len(doc['truth'])} source files, {seen_tests} test(s), wrote {out}")
    return 0 if doc["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
