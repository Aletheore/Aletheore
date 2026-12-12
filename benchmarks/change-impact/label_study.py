"""Does a better label or a change-level feature predict better than file risk? Git only, no scans: reuses the file risk score from the
calibration rows.

    python label_study.py --repos-dir DIR --rows calib1.json calib2.json calib3.json [--json OUT]
"""

import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from calibration import DAY, _git, commit_time, later_fix_in_file, later_fix_of_change, later_revert  # noqa: E402
from scoring import auc, auc_interval  # noqa: E402

LABELS = ("fix_file", "fix_traced", "reverted")
FEATURES = ("file_risk", "commit_files", "commit_dirs", "tests_in_commit", "author_file_prior", "author_repo_prior", "file_prior_commits",
            "file_age_days", "days_since_file_change", "lines_added", "lines_deleted")


def _is_test(path: str) -> bool:
    from aletheore.tests_for import _is_test_path  # the same rule the benchmark's ground truth uses

    return _is_test_path(path)


def file_risk_at(repo: Path, sha: str) -> dict[str, float]:
    """The engine's churn-and-size file risk score for every file in the tree at `sha`, from the history up to and including it."""
    from aletheore.git_intel.analyzer import file_risk_scores

    churn: dict[str, int] = {}
    for line in _git(repo, "log", "--no-merges", "--name-only", "-z", "--format=", sha).stdout.split("\0"):
        line = line.strip("\n")
        if line:
            churn[line] = churn.get(line, 0) + 1
    sizes = {}
    for entry in _git(repo, "ls-tree", "-r", "-l", "-z", sha).stdout.split("\0"):
        head, _, name = entry.partition("\t")
        fields = head.split()
        if name and len(fields) == 4 and fields[3].isdigit():
            sizes[name] = int(fields[3])
    live = {path: count for path, count in churn.items() if path in sizes}
    return file_risk_scores(live, {path: sizes[path] for path in live})


def change_features(repo: Path, sha: str, path: str) -> dict:
    """Features of the commit and the file's history before it, from git only."""
    files = [f.strip("\n") for f in _git(repo, "show", "--no-renames", "--name-only", "-z", "--format=", sha).stdout.split("\0") if f.strip("\n")]
    author = _git(repo, "show", "-s", "--format=%ae", sha).stdout.strip()
    now = commit_time(repo, sha)
    prior = _git(repo, "log", "--format=%ae%x09%ct", f"{sha}^", "--", path).stdout.splitlines()
    times = [int(line.split("\t")[1]) for line in prior if "\t" in line]
    stat = _git(repo, "show", "--no-renames", "--numstat", "--format=", sha, "--", path).stdout.split()
    return {"commit_files": len(files), "commit_dirs": len({str(Path(f).parent) for f in files}),
            "tests_in_commit": int(any(_is_test(f) for f in files)),
            "author_file_prior": sum(1 for line in prior if line.split("\t")[0] == author),
            "author_repo_prior": int(_git(repo, "rev-list", "--count", f"--author={author}", f"{sha}^").stdout.strip() or 0),
            "file_prior_commits": len(prior),
            "file_age_days": (now - min(times)) // DAY if times else 0, "days_since_file_change": (now - max(times)) // DAY if times else 0,
            "lines_added": int(stat[0]) if stat and stat[0].isdigit() else 0, "lines_deleted": int(stat[1]) if len(stat) > 1 and stat[1].isdigit() else 0}


def enrich(rows: list[dict], clones: Path, pins: dict[str, str], window_days: int) -> list[dict]:
    out = []
    for index, row in enumerate(rows, 1):
        repo = clones / row["repo"]
        extra = change_features(repo, row["sha"], row["file"])
        extra["fix_traced"] = int(later_fix_of_change(repo, row["sha"], pins[row["repo"]], row["file"], window_days=window_days))
        extra["reverted"] = int(later_revert(repo, row["sha"], pins[row["repo"]], window_days=window_days))
        out.append({**row, **extra})
        if index % 100 == 0:
            print(f"  {index}/{len(rows)}", flush=True)
    return out


def analyze(rows: list[dict]) -> dict:
    result: dict = {}
    for label in LABELS:
        labels = [r[label] for r in rows]
        print(f"\nlabel {label}: n={len(rows)} base rate {sum(labels) / len(labels):.1%}")
        result[label] = {}
        for feature in FEATURES:
            scores = [float(r[feature]) for r in rows]
            point, interval = auc(scores, labels), auc_interval(scores, labels, resamples=500, seed=3)
            per = {repo: auc([float(r[feature]) for r in rows if r["repo"] == repo], [r[label] for r in rows if r["repo"] == repo])
                   for repo in sorted({r["repo"] for r in rows})}
            shown = "  ".join(f"{k} {v:.2f}" for k, v in per.items() if v is not None)
            ci = f"[{interval[0]:.2f}, {interval[1]:.2f}]" if interval else "n/a"
            print(f"  {feature:22} {'n/a' if point is None else f'{point:.2f}':>5} {ci:>14}  {shown}")
            result[label][feature] = {"auc": point, "interval": interval, "per_repo": per}
    return result


def sample_rows(clones: Path, pins: dict[str, str], per_repo: int, window: int, min_age_days: int, seed: int, window_days: int) -> list[dict]:
    """Draw (commit, modified source file) trials old enough for the follow-up window, with the git-only file risk at the parent."""
    import random

    import bench

    rows = []
    for name, pinned in pins.items():
        clone = clones / name
        cutoff = commit_time(clone, pinned) - min_age_days * DAY
        trials = [t for t in bench.candidate_trials(clone, pinned, window) if commit_time(clone, t["sha"]) <= cutoff]
        picked = random.Random(f"study-{name}-{seed}").sample(trials, min(per_repo, len(trials)))  # nosec B311 - a seeded sample for a reproducible benchmark, not a security use
        print(f"{name}: {len(trials)} eligible, drawing {len(picked)}", flush=True)
        cache: dict[str, dict] = {}
        for trial in picked:
            scores = cache.setdefault(trial["parent"], file_risk_at(clone, trial["parent"]))
            rows.append({"repo": name, "sha": trial["sha"], "file": trial["file"], "file_risk": scores.get(trial["file"], 0.0), "callers_total": 0,
                         "fix_file": int(later_fix_in_file(clone, trial["sha"], pinned, trial["file"], window_days=window_days))})
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos-dir", required=True)
    ap.add_argument("--rows", nargs="+", help="calibration outputs to reuse (their file risk scores)")
    ap.add_argument("--sample", type=int, metavar="PER_REPO", help="instead draw this many fresh trials per repository named in --lock")
    ap.add_argument("--lock", default=str(Path(__file__).parent / "repos.lock"))
    ap.add_argument("--seed", type=int, default=5)
    ap.add_argument("--window-days", type=int, default=180)
    ap.add_argument("--json")
    args = ap.parse_args()
    pins = {line.split()[0]: line.split()[2] for line in Path(args.lock).read_text(encoding="utf-8").splitlines() if line.strip()}
    if args.sample:
        rows = sample_rows(Path(args.repos_dir), pins, args.sample, 3000, 180, args.seed, args.window_days)
    else:
        rows = [r for f in args.rows for r in json.loads(Path(f).read_text(encoding="utf-8"))["rows"] if "skipped" not in r]
        rows = [{k: r[k] for k in ("repo", "sha", "file", "file_risk", "callers_total", "fix_file")} for r in rows]
    rows = enrich(rows, Path(args.repos_dir), pins, args.window_days)
    out = analyze(rows)
    if args.json:
        Path(args.json).write_text(json.dumps({"rows": rows, "analysis": out}, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
