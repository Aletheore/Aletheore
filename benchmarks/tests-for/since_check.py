"""Check `aletheore tests-for --since REF` against real history, not against coverage.

usage: since_check.py REPO [--commits N] [--json OUT.json] [--keep]

The issue asks for a weaker check than the coverage benchmark: on at least 50 commits that changed both source and
tests, does the answer for `--since` include the tests that changed with them? Three numbers per commit:

  changed tests included   the test files the commit touched that the answer lists. A changed test file is part of
                           the answer by construction (the `changed-test` signal), so this is the weakest of the
                           three and is reported as such, not as a win.
  sources answered         the changed source files that at least one selected test names as the reason it was
                           picked. This is the part that can actually fail.
  selection cost           selected test files against the test files the scan knows, so a commit that answers
                           everything by selecting everything is visible as such.

Failures are not measured: the suites are not run per commit, which is exactly why this ground truth is weaker than
the coverage benchmark, and the results file says so.

Each commit is read in a detached `git worktree`, so the scan sees the tree as it was at that commit and the diff is
the commit's own parent. Worktrees are removed afterwards; `--keep` leaves them for debugging.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess  # nosec B404 - a fixed argument list, never a shell
import sys
import tempfile
from pathlib import Path

SOURCE_SUFFIXES = {".py", ".go"}
DEFAULT_TIMEOUT = 900


def aletheore_cmd() -> list[str]:
    """The CLI that belongs to the interpreter running this script, so the scan and the check use one install."""
    sibling = Path(sys.executable).with_name("aletheore")
    if sibling.exists():
        return [str(sibling)]
    found = shutil.which("aletheore")
    if found:
        return [found]
    return [sys.executable, "-c", "from aletheore.cli import app; app()"]


def git(repo: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(  # nosec B603 B607 - fixed argv, executable resolved by the caller's PATH
        ["git", *args], cwd=repo, check=False, capture_output=True, text=True
    )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()[-1:]
        raise RuntimeError(f"git {' '.join(args)} failed{': ' + detail[0] if detail else ''}")
    return result.stdout


def is_shallow(repo: Path) -> bool:
    """A shallow clone records no parents for the oldest fetched commit, which is not the same as a root commit."""
    return git(repo, "rev-parse", "--is-shallow-repository").strip() == "true"


def parent_of(repo: Path, sha: str) -> str | None:
    """The commit to diff against, or None for a root commit, which has no change set this check can read.

    `rev-list --parents` answers both questions in one call: it lists the commit and its parents, so a single line
    means a real root commit, and a git failure raises instead of being read as one. An empty `rev-parse` could not
    tell a root commit from a shallow clone or a missing object.
    """
    fields = git(repo, "rev-list", "--parents", "-n", "1", sha).split()
    return fields[1] if len(fields) > 1 else None


def changed_in(repo: Path, sha: str) -> list[str]:
    """Files the commit added, copied, modified, renamed or type-changed; deletions cannot be answered by a scan."""
    out = git(repo, "show", "-z", "--name-only", "--format=", "--diff-filter=ACMRTUXB", sha)
    return sorted({path for path in out.split("\0") if path})


def is_test_path(path: str) -> bool:
    from aletheore.tests_for import _is_test_path

    return _is_test_path(path)


def candidate_commits(repo: Path, wanted: int, scan_limit: int) -> tuple[list[dict], int]:
    """The newest commits that changed at least one source file and one test file, newest first.

    Returns the picks and how many commits were looked at, so a repository where the pattern is rarer than one in
    `scan_limit / wanted` says so instead of quietly returning fewer rows than the caller asked for.
    """
    picks: list[dict] = []
    history = git(repo, "log", "--no-merges", "--format=%H", "-n", str(scan_limit)).split()
    looked_at = 0
    for sha in history:
        looked_at += 1
        try:
            files = changed_in(repo, sha)
        except RuntimeError as exc:
            print(f"  {sha[:8]} skipped: {exc}", flush=True)
            continue
        sources = [f for f in files if Path(f).suffix in SOURCE_SUFFIXES and not is_test_path(f)]
        tests = [f for f in files if is_test_path(f)]
        if sources and tests:
            picks.append({"sha": sha, "sources": sources, "tests": tests})
            if len(picks) >= wanted:
                break
    return picks, looked_at


def check_commit(repo: Path, pick: dict, workdir: Path, keep: bool, timeout: int) -> dict:
    """One commit, one worktree, one scan. Any failure is this commit's row, never the end of the run."""
    sha = pick["sha"]
    parent = parent_of(repo, sha)
    if parent is None:
        reason = (
            "shallow clone: this is the oldest fetched commit, not a root commit"
            if is_shallow(repo)
            else "root commit: no parent to diff against"
        )
        return {**pick, "error": [reason]}
    worktree = Path(tempfile.mkdtemp(dir=workdir, prefix="wt-"))
    shutil.rmtree(worktree)
    try:
        git(repo, "worktree", "add", "--detach", str(worktree), sha)
    except RuntimeError as exc:
        return {**pick, "error": [str(exc)]}
    try:
        scan = subprocess.run(  # nosec B603 - this script's own argv
            [*aletheore_cmd(), "scan", "."],
            cwd=worktree,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if scan.returncode != 0:
            return {**pick, "error": (scan.stderr or scan.stdout).strip().splitlines()[-1:] or ["scan failed"]}
        answer = subprocess.run(  # nosec B603 - this script's own argv
            [*aletheore_cmd(), "tests-for", "--since", parent, "--json"],
            cwd=worktree,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if answer.returncode != 0:
            return {**pick, "error": (answer.stderr or answer.stdout).strip().splitlines()[-1:] or ["tests-for failed"]}
        data = json.loads(answer.stdout)
        # A truncated or unexpected answer is one row's problem: read the fields here, so a missing key cannot take
        # down a run that has already spent minutes per commit.
        selected = {entry["path"]: set(entry.get("for") or []) for entry in data["tests"]}
        known = data["suite"]["test_files_known"]
        unscanned = data["unscanned"]
        scanned_changed = len(data["files"])
        changed = data["changed"]
    except subprocess.TimeoutExpired:
        return {**pick, "error": [f"timed out after {timeout}s"]}
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        return {**pick, "error": [f"unreadable answer: {exc}"]}
    finally:
        if not keep:
            subprocess.run(  # nosec B603 B607 - fixed argv, worktree path built here
                ["git", "worktree", "remove", "--force", str(worktree)], cwd=repo, capture_output=True, text=True
            )
            shutil.rmtree(worktree, ignore_errors=True)

    answered = {source: any(source in frozenset(reasons) for reasons in selected.values()) for source in pick["sources"]}
    return {
        **pick,
        "selected": len(selected),
        "known_test_files": known,
        "selected_share": len(selected) / known if known else 0.0,
        "changed_tests_included": [t for t in pick["tests"] if t in selected],
        "changed_tests_missing": [t for t in pick["tests"] if t not in selected],
        "sources_answered": [s for s, ok in answered.items() if ok],
        "sources_missing": [s for s, ok in answered.items() if not ok],
        "unscanned": unscanned,
        "scanned_changed": scanned_changed,
        "changed": changed,
    }


def summarize(repo: str, rows: list[dict]) -> dict:
    ok = [r for r in rows if "error" not in r]
    shares = sorted(r["selected_share"] for r in ok)
    narrow = [r for r in ok if r["selected_share"] <= 0.5]
    tests_total = sum(len(r["tests"]) for r in ok)
    tests_included = sum(len(r["changed_tests_included"]) for r in ok)
    sources_total = sum(len(r["sources"]) for r in ok)
    sources_answered = sum(len(r["sources_answered"]) for r in ok)
    return {
        "repo": repo,
        "commits": len(ok),
        "errors": len(rows) - len(ok),
        "changed_tests": tests_total,
        "changed_tests_included": tests_included,
        "sources": sources_total,
        "sources_answered": sources_answered,
        "commits_all_sources_answered": sum(1 for r in ok if not r["sources_missing"]),
        "selected_share": (
            sum(r["selected"] for r in ok) / sum(r["known_test_files"] for r in ok) if ok else 0.0
        ),
        "median_selected_share": shares[len(shares) // 2] if shares else 0.0,
        "narrow_commits": len(narrow),
        "narrow_sources": sum(len(r["sources"]) for r in narrow),
        "narrow_sources_answered": sum(len(r["sources_answered"]) for r in narrow),
        "narrow_tests": sum(len(r["tests"]) for r in narrow),
        "narrow_tests_included": sum(len(r["changed_tests_included"]) for r in narrow),
        "commits_with_unscanned": sum(1 for r in ok if r["unscanned"]),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("repos", nargs="+", type=Path, help="one or more pinned checkouts")
    parser.add_argument("--commits", type=int, default=10, help="commits per repository (default 10)")
    parser.add_argument(
        "--timeout", type=int, default=DEFAULT_TIMEOUT, help=f"seconds per scan or tests-for call (default {DEFAULT_TIMEOUT})"
    )
    parser.add_argument("--json", type=Path, help="write the per-commit rows here")
    parser.add_argument("--scan-limit", type=int, default=0, help="history entries to read per repository (default 12x --commits)")
    parser.add_argument("--keep", action="store_true", help="leave the worktrees in place")
    args = parser.parse_args()
    if args.commits < 1:
        parser.error("--commits must be 1 or more")
    if args.timeout < 1:
        parser.error("--timeout must be 1 or more")
    if args.scan_limit and args.scan_limit < args.commits:
        parser.error("--scan-limit must be at least --commits, or 0 to use the default")

    workdir = Path(tempfile.mkdtemp(prefix="since-check-"))
    all_rows: list[dict] = []
    summaries: list[dict] = []
    try:
        for repo in args.repos:
            repo = repo.resolve()
            scan_limit = args.scan_limit or max(args.commits * 12, 200)
            picks, looked_at = candidate_commits(repo, args.commits, scan_limit)
            print(
                f"{repo.name}: {len(picks)} commits that changed both source and tests"
                f" (newest {looked_at} commits read)",
                flush=True,
            )
            if len(picks) < args.commits:
                print(
                    f"  warning: only {len(picks)} of {args.commits} asked-for commits qualify in the newest"
                    f" {looked_at}; raise --scan-limit or read the number as this repository's ceiling",
                    flush=True,
                )
            rows = []
            for pick in picks:
                row = check_commit(repo, pick, workdir, args.keep, args.timeout)
                rows.append({"repo": repo.name, **row})
                mark = "ok" if "error" not in row and not row["sources_missing"] else "MISS"
                if "error" in row:
                    print(f"  {pick['sha'][:8]} {mark} {row['error']}", flush=True)
                else:
                    print(
                        f"  {pick['sha'][:8]} {mark} sources {len(row['sources_answered'])}/{len(row['sources'])}"
                        f" · changed tests {len(row['changed_tests_included'])}/{len(row['tests'])}"
                        f" · selected {row['selected']}/{row['known_test_files']}",
                        flush=True,
                    )
            all_rows.extend(rows)
            summaries.append(summarize(repo.name, rows))
    finally:
        if not args.keep:
            shutil.rmtree(workdir, ignore_errors=True)

    print()
    print(f"{'repo':12} {'commits':>7} {'changed tests':>13} {'sources answered':>17} {'selected':>9} {'median':>7}")
    for s in summaries:
        share = f"{s['selected_share'] * 100:.0f}%"
        median = f"{s['median_selected_share'] * 100:.0f}%"
        print(
            f"{s['repo']:12} {s['commits']:>7} "
            f"{s['changed_tests_included']}/{s['changed_tests']:<11} "
            f"{s['sources_answered']}/{s['sources']:<15} {share:>9} {median:>7}"
        )
    ok = [r for r in all_rows if "error" not in r]
    if ok:
        tests_total = sum(len(r["tests"]) for r in ok)
        tests_in = sum(len(r["changed_tests_included"]) for r in ok)
        src_total = sum(len(r["sources"]) for r in ok)
        src_in = sum(len(r["sources_answered"]) for r in ok)
        share = sum(r["selected"] for r in ok) / sum(r["known_test_files"] for r in ok)
        full = sum(1 for r in ok if not r["sources_missing"])
        narrow = [r for r in ok if r["selected_share"] <= 0.5]
        shares = sorted(r["selected_share"] for r in ok)
        print(
            f"{'pooled':12} {len(ok):>7} {tests_in}/{tests_total:<11} {src_in}/{src_total:<15} {share * 100:>8.0f}%"
            f" {shares[len(shares) // 2] * 100:>6.0f}%"
            f"  ({full}/{len(ok)} commits answer every changed source file)"
        )
        if narrow:
            ns = sum(len(r["sources"]) for r in narrow)
            na = sum(len(r["sources_answered"]) for r in narrow)
            nt = sum(len(r["tests"]) for r in narrow)
            ni = sum(len(r["changed_tests_included"]) for r in narrow)
            full_narrow = sum(1 for r in narrow if not r["sources_missing"])
            print(
                f"{'narrow half':12} {len(narrow):>7} {ni}/{nt:<11} {na}/{ns:<15}"
                f"  ({full_narrow}/{len(narrow)} of the commits that select at most half the suite)"
            )
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps({"rows": all_rows, "summary": summaries}, indent=1))
        print(f"wrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
