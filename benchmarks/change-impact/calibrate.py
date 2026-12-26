"""Calibrate the change-impact risk level against a real outcome: was the changed code later fixed?

    python calibrate.py --repos-dir DIR [--only flask] [--per-repo 60] [--window 3000] [--min-age-days 180] [--json OUT]

Trials are the same (commit, file) pairs as bench.py, but drawn only from commits old enough that a 180-day follow-up window has fully
passed (otherwise recent commits look safe for lack of time). For each trial the engine's features are recorded, and two labels:
`fix_file` (a fix-like commit touched the file within the window) and `fix_func` (it touched one of the changed functions; None when
git cannot follow the function). Every feature and the current risk level are then scored by AUC, with a bootstrap interval, and by
leave-one-repository-out thresholds: fit on the other repositories, score the held-out one.
"""

import argparse
import json
import random
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import bench  # noqa: E402
from calibration import DAY, commit_time, later_fix_in_file, later_fix_in_function  # noqa: E402
from scoring import auc, auc_interval, leave_one_repo_out  # noqa: E402

from aletheore.change_impact import change_impact  # noqa: E402
from aletheore.diff_symbols import git_changes  # noqa: E402
from aletheore.evidence import scan_repository  # noqa: E402

LEVEL = {"low": 0, "medium": 1, "high": 2}
FEATURES = ("callers_total", "callers_files", "endpoints_count", "untested_count", "signature_count", "coverage_thin", "n_seed_symbols",
            "lines_changed", "file_risk", "file_churn", "risk_level")


def eligible_trials(clone: Path, pinned: str, window: int, min_age_days: int, exclude: set[tuple[str, str]] = frozenset()) -> list[dict]:
    cutoff = commit_time(clone, pinned) - min_age_days * DAY
    return [t for t in bench.candidate_trials(clone, pinned, window)
            if commit_time(clone, t["sha"]) <= cutoff and (t["sha"], t["file"]) not in exclude]


def features(result: dict, evidence: dict, change_lines: int, seed_file: str) -> dict:
    git_data = evidence.get("git") or {}
    scored = {h["path"]: h for h in [*(git_data.get("hotspots") or []), *(git_data.get("high_risk_files") or [])]}
    entry = scored.get(seed_file) or {}
    return {"callers_total": result["callers"]["total_found"],
            "callers_files": len({c["file"] for c in result["callers"]["callers"]}),
            "endpoints_count": len(result["endpoints"]), "untested_count": len(result["tests"]["untested"]),
            "signature_count": len(result["signature_changes"]),
            "coverage_thin": int(any("only" in w and "resolved" in w for w in result["coverage"]["warnings"])),
            "n_seed_symbols": sum(1 for c in result["changed"] if c["kind"] in ("modified", "removed", "added") and c["symbol"]),
            "lines_changed": change_lines, "file_risk": entry.get("risk_score", 0.0), "file_churn": entry.get("churn_count", 0),
            "risk_level": LEVEL[result["risk"]["level"]], "risk_reasons": [r["text"] for r in result["risk"]["reasons"]]}


def run_commit(work: Path, sha: str, parent: str, trials: list[dict], pinned: str, window_days: int) -> list[dict]:
    bench.git(work, "checkout", "-q", "-f", "--detach", parent)
    bench.git(work, "clean", "-fdxq")
    try:
        evidence = scan_repository(
            work, check_vulnerabilities=False, check_licenses=False, scan_git_history=False,
            run_language_tools=False,
        )
    except Exception as exc:  # noqa: BLE001
        return [{"skipped": f"scan failed: {type(exc).__name__}", "sha": sha, "file": t["file"]} for t in trials]
    modules = {m["path"] for m in evidence["repository"]["modules"]}
    rows = []
    for trial in trials:
        seed_file = trial["file"]
        if seed_file not in modules:
            rows.append({"skipped": "file not in the scan", "sha": sha, "file": seed_file})
            continue
        bench.git(work, "checkout", "-q", sha, "--", seed_file)
        try:
            changes = git_changes(work, None)
            result = change_impact(evidence, work, changes=changes, candidate_limit=None)
        except Exception as exc:  # noqa: BLE001
            rows.append({"skipped": f"change_impact failed: {type(exc).__name__}", "sha": sha, "file": seed_file})
            continue
        finally:
            bench.git(work, "checkout", "-q", "HEAD", "--", seed_file)
        lines = sum(h.old_len + h.new_len for c in changes if c.path == seed_file for h in c.hunks)
        names = sorted({c["symbol"] for c in result["changed"] if c["kind"] == "modified" and c["symbol"]})
        rows.append({"sha": sha, "file": seed_file, **features(result, evidence, lines, seed_file),
                     "fix_file": int(later_fix_in_file(work, sha, pinned, seed_file, window_days=window_days)),
                     "fix_func": (None if not names else
                                  (lambda v: None if v is None else int(v))(later_fix_in_function(work, sha, pinned, seed_file, names, window_days=window_days)))})
    return rows


def run_repo(name: str, pinned: str, clones: Path, work_root: Path, per_repo: int, window: int, min_age: int, window_days: int, seed: int,
             exclude: set[tuple[str, str]] = frozenset()) -> list[dict]:
    clone = clones / name
    trials = eligible_trials(clone, pinned, window, min_age, exclude)
    sample = random.Random(f"cal-{name}-{seed}").sample(trials, min(per_repo, len(trials)))  # nosec B311 - a seeded sample for a reproducible benchmark, not a security use
    print(f"{name}: {len(trials)} eligible trials older than {min_age} days; running {len(sample)}", flush=True)
    work = work_root / f"cal-{name}"
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(clone, work, symlinks=True)
    by_commit: dict[str, list[dict]] = {}
    for trial in sample:
        by_commit.setdefault(trial["sha"], []).append(trial)
    rows = []
    for index, (sha, group) in enumerate(by_commit.items(), 1):
        rows.extend({"repo": name, "lang": bench.LANGUAGE.get(name, "?"), **r} for r in run_commit(work, sha, group[0]["parent"], group, pinned, window_days))
        print(f"  {name} {index}/{len(by_commit)} commits", flush=True)
    return rows


def analyze(rows: list[dict]) -> dict:
    done = [r for r in rows if "skipped" not in r]
    print(f"\ntrials {len(done)} (skipped {len(rows) - len(done)}); base rate of a later fix in the file: "
          f"{sum(r['fix_file'] for r in done) / max(len(done), 1):.0%}")
    known = [r for r in done if r["fix_func"] is not None]
    print(f"function-level label known for {len(known)} trials; base rate {sum(r['fix_func'] for r in known) / max(len(known), 1):.0%}")
    for repo in sorted({r['repo'] for r in done}):
        sub = [r for r in done if r["repo"] == repo]
        print(f"  {repo}: {len(sub)} trials, later fix in file {sum(r['fix_file'] for r in sub) / len(sub):.0%}")
    out: dict = {}
    for label in ("fix_file", "fix_func"):
        use = [r for r in done if r[label] is not None]
        print(f"\nlabel {label}: n={len(use)}")
        print(f"  {'feature':18} {'AUC':>6} {'95% interval':>16} {'held-out AUC per repo':>34}")
        out[label] = {}
        for feature in FEATURES:
            scores, labels = [float(r[feature]) for r in use], [r[label] for r in use]
            point = auc(scores, labels)
            interval = auc_interval(scores, labels, resamples=1000, seed=3)
            folds = leave_one_repo_out(use, lambda r, f=feature: float(r[f]), lambda r, lb=label: r[lb])
            held = "  ".join(f"{f['held_out']} {f['auc']:.2f}" for f in folds)
            ci = f"[{interval[0]:.2f}, {interval[1]:.2f}]" if interval else "n/a"
            print(f"  {feature:18} {'n/a' if point is None else f'{point:.2f}':>6} {ci:>16}   {held}")
            out[label][feature] = {"auc": point, "interval": interval, "folds": folds}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos-dir", required=True)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--per-repo", type=int, default=60)
    ap.add_argument("--window", type=int, default=3000)
    ap.add_argument("--min-age-days", type=int, default=180)
    ap.add_argument("--window-days", type=int, default=180)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--work-dir", default=None)
    ap.add_argument("--exclude-from", help="a previous --json output: its (commit, file) trials are never drawn, for a fresh validation sample")
    ap.add_argument("--json")
    args = ap.parse_args()
    exclude = set()
    if args.exclude_from:
        exclude = {(r["sha"], r["file"]) for r in json.loads(Path(args.exclude_from).read_text(encoding="utf-8"))["rows"]}
    lock = [line.split() for line in (Path(__file__).parent / "repos.lock").read_text(encoding="utf-8").splitlines() if line.strip()]
    work_root = Path(args.work_dir) if args.work_dir else Path.home() / "dev" / "change-impact-bench" / "work"
    work_root.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    started = time.time()
    for name, _url, sha in lock:
        if args.only and name not in args.only:
            continue
        rows.extend(run_repo(name, sha, Path(args.repos_dir), work_root, args.per_repo, args.window, args.min_age_days, args.window_days, args.seed, exclude))
    summary = analyze(rows)
    print(f"\n{time.time() - started:.0f}s")
    if args.json:
        Path(args.json).write_text(json.dumps({"rows": rows, "summary": summary}, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
