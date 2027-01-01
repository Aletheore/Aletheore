"""Change impact against the import blast radius and tests_for, on real commits.

    python bench.py --repos-dir DIR [--only flask cobra] [--per-repo 40] [--window 600] [--seed 7] [--json OUT]

A trial is one (commit, modified source file). The parent commit is scanned once per commit; for each trial the commit's change to
that one file is put in the working tree (so `git diff HEAD` shows exactly it, as a developer's edit would), and `change_impact`
is run. Ground truth is what the same commit changed besides that file: other non-test source files and test files that exist at
the parent. Baselines are the existing answers to the same question: the file's import dependents (`dependents_of`, direct and
transitive) for files, and `tests_for` candidates for tests.

This is a proxy. A file changed together with the seed is not proof it needed to change, and one that did not change may still
have been affected. It measures agreement with what developers actually touched, not correctness.
"""

import argparse
import json
import random
import shutil
import subprocess  # nosec B404 - runs git with literal argument lists, never a shell
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from scoring import aggregate, ground_truth, score  # noqa: E402

from aletheore.change_impact import change_impact  # noqa: E402
from aletheore.dependents import dependents_of  # noqa: E402
from aletheore.diff_symbols import git_changes  # noqa: E402
from aletheore.evidence import scan_repository  # noqa: E402
from aletheore.git_exec import git_executable  # noqa: E402
from aletheore.scanner.cache_scope import LANGUAGE_BY_SUFFIX  # noqa: E402
from aletheore.tests_for import _is_test_path, candidate_tests  # noqa: E402

LANGUAGE = {"flask": "python", "requests": "python", "cobra": "go"}
MAX_FILES = 30  # a commit touching more files is a refactor or a merge of work, not one change

FILES_PREDICTORS = ("engine_callers", "engine_callers_importers", "blast_direct", "blast_transitive")
# engine_tests_call_path_plus_high was added AFTER the first run's results were read (exploratory, not part of the decision rule):
# the call-path tests plus the candidates the answer marks as importing the changed file or named for it, which is the top of the list.
TESTS_PREDICTORS = ("engine_tests_call_path", "engine_tests_call_path_plus_high", "engine_tests_all", "tests_for_high", "tests_for_all")


def git(repo: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run([git_executable(), "-C", str(repo), *args],  # nosec B603 - absolute git, literal arguments
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {done.stderr.strip()[:200]}")
    return done.stdout


def is_source(path: str) -> bool:
    return Path(path).suffix.lower() in LANGUAGE_BY_SUFFIX


def name_status(repo: Path, parent: str, sha: str) -> list[tuple[str, str]]:
    out = []
    for line in git(repo, "diff", "--name-status", "--find-renames", parent, sha).splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            out.append((parts[0][0], parts[-1]))  # a rename's status is R<score>; the new name is last
    return out


def candidate_trials(repo: Path, pinned: str, window: int) -> list[dict]:
    trials = []
    for sha in git(repo, "log", "--no-merges", "--format=%H", "-n", str(window), pinned).split():
        parent = git(repo, "rev-parse", "--verify", "--quiet", f"{sha}^", check=False).strip()
        if not parent:
            continue
        changes = name_status(repo, parent, sha)
        if len(changes) > MAX_FILES or len(changes) < 2:
            continue
        for status, path in changes:
            if status == "M" and is_source(path) and not _is_test_path(path):
                files, tests = ground_truth(changes, path, is_source, _is_test_path)
                if files or tests:
                    trials.append({"sha": sha, "parent": parent, "file": path, "truth_files": sorted(files), "truth_tests": sorted(tests)})
    return trials


def _source_files(paths, seed_file: str) -> set[str]:
    return {p for p in paths if is_source(p) and not _is_test_path(p) and p != seed_file}


def run_commit(work: Path, sha: str, parent: str, trials: list[dict]) -> list[dict]:
    git(work, "checkout", "-q", "-f", "--detach", parent)
    git(work, "clean", "-fdxq")
    started = time.time()
    try:
        evidence = scan_repository(
            work, check_vulnerabilities=False, check_licenses=False, scan_git_history=False,
            run_language_tools=False,
        )
    except Exception as exc:  # noqa: BLE001
        return [{"skipped": f"scan failed: {type(exc).__name__}: {exc}"[:160], "sha": sha, "file": t["file"]} for t in trials]
    scan_seconds = round(time.time() - started, 1)
    modules = {m["path"]: m for m in evidence["repository"]["modules"]}
    graph = (evidence["repository"].get("call_graph") or {}).get("stats") or {}
    rows = []
    for trial in trials:
        seed_file = trial["file"]
        base = {"sha": sha, "file": seed_file}
        if seed_file not in modules:
            rows.append({**base, "skipped": "file not in the scan"})
            continue
        all_dependents, direct = dependents_of(evidence, seed_file)
        high, lower = candidate_tests(evidence, seed_file, work)
        git(work, "checkout", "-q", sha, "--", seed_file)  # the commit's edit to this one file, in the working tree
        try:
            # candidate_limit=None: the benchmark scores the whole candidate list; the product cuts it at 25 for display
            result = change_impact(evidence, work, changes=git_changes(work, None), candidate_limit=None)
        except Exception as exc:  # noqa: BLE001
            rows.append({**base, "skipped": f"change_impact failed: {type(exc).__name__}: {exc}"[:160]})
            continue
        finally:
            git(work, "checkout", "-q", "HEAD", "--", seed_file)
        callers = {c["file"] for c in result["callers"]["callers"]}
        importers = {i["file"] for i in result["importers"]}
        call_path_tests = {t["file"] for t in result["tests"]["by_call_path"]}
        candidates = {t["file"] for t in result["tests"]["candidates"]}
        high_candidates = {t["file"] for t in result["tests"]["candidates"] if t["basis"].startswith("imports the changed file")}
        truth_files, truth_tests = set(trial["truth_files"]), set(trial["truth_tests"])
        predicted_files = {
            "engine_callers": _source_files(callers, seed_file),
            "engine_callers_importers": _source_files(callers | importers, seed_file),
            "blast_direct": _source_files(direct, seed_file),
            "blast_transitive": _source_files(all_dependents, seed_file),
        }
        predicted_tests = {
            "engine_tests_call_path": {p for p in call_path_tests if is_source(p)},
            "engine_tests_call_path_plus_high": {p for p in call_path_tests | high_candidates if is_source(p)},
            "engine_tests_all": {p for p in call_path_tests | candidates if is_source(p)},
            "tests_for_high": {p for p in high if is_source(p)},
            "tests_for_all": {p for p in [*high, *lower] if is_source(p)},
        }
        rows.append({**base, "truth_files": len(truth_files), "truth_tests": len(truth_tests),
                     "files": {k: score(v, truth_files) for k, v in predicted_files.items()} if truth_files else None,
                     "tests": {k: score(v, truth_tests) for k, v in predicted_tests.items()} if truth_tests else None,
                     "seed_kinds": sorted({c["kind"] for c in result["changed"]}),
                     "stale": any("aletheore scan" in line for line in result["limits"]),
                     "callers_total": result["callers"]["total_found"], "callers_truncated": result["callers"]["truncated"],
                     "risk_level": result["risk"]["level"], "risk_reasons": [r["text"] for r in result["risk"]["reasons"]],
                     "untested_count": len(result["tests"]["untested"]), "endpoints_count": len(result["endpoints"]),
                     "graph_available": result["coverage"]["call_graph_available"], "scan_seconds": scan_seconds,
                     "call_sites": graph.get("call_sites"), "unresolved": graph.get("unresolved")})
    return rows


def run_repo(name: str, sha: str, clones: Path, work_root: Path, per_repo: int, window: int, seed: int) -> list[dict]:
    clone = clones / name
    trials = candidate_trials(clone, sha, window)
    sample = random.Random(f"{name}-{seed}").sample(trials, min(per_repo, len(trials)))  # nosec B311 - a seeded sample for a reproducible benchmark, not a security use
    print(f"{name}: {len(trials)} candidate trials in the last {window} commits; running {len(sample)}", flush=True)
    work = work_root / name
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(clone, work, symlinks=True)
    by_commit: dict[str, list[dict]] = {}
    for trial in sample:
        by_commit.setdefault(trial["sha"], []).append(trial)
    rows = []
    for index, (commit, group) in enumerate(by_commit.items(), 1):
        rows.extend({"repo": name, "lang": LANGUAGE.get(name, "?"), **r} for r in run_commit(work, commit, group[0]["parent"], group))
        print(f"  {name} {index}/{len(by_commit)} commits", flush=True)
    return rows


def _fmt(value, pct=True):
    return "  -  " if value is None else (f"{value * 100:5.1f}" if pct else f"{value:5.1f}")


def report(rows: list[dict]) -> dict:
    done = [r for r in rows if "skipped" not in r]
    skipped = [r for r in rows if "skipped" in r]
    print(f"\ntrials run {len(done)}, skipped {len(skipped)}"
          + (": " + "; ".join(sorted({r['skipped'].split(':')[0] for r in skipped})) if skipped else ""))
    print(f"stale scans {sum(1 for r in done if r['stale'])}, caller lists cut {sum(1 for r in done if r['callers_truncated'])}, "
          f"call graph unavailable {sum(1 for r in done if not r['graph_available'])}")
    summary: dict = {}
    scopes = [("ALL", done)] + [(f"lang {l}", [r for r in done if r["lang"] == l]) for l in sorted({r["lang"] for r in done})] \
        + [(f"repo {n}", [r for r in done if r["repo"] == n]) for n in sorted({r["repo"] for r in done})]
    for label, subset in scopes:
        summary[label] = {}
        for metric, predictors in (("files", FILES_PREDICTORS), ("tests", TESTS_PREDICTORS)):
            relevant = [r for r in subset if r[metric]]
            print(f"\n{label} - {metric}: {len(relevant)} trials with ground truth")
            print(f"  {'predictor':26} precision recall  hit    empty  mean-size")
            summary[label][metric] = {"trials": len(relevant)}
            for predictor in predictors:
                agg = aggregate([r[metric][predictor] for r in relevant])
                summary[label][metric][predictor] = agg
                print(f"  {predictor:26} {_fmt(agg['precision'])}    {_fmt(agg['recall'])}  {_fmt(agg['hit_rate'])}  {_fmt(agg['empty_rate'])}  {_fmt(agg['mean_size'], pct=False)}")
    verdict(summary["ALL"])
    summary["risk"] = risk_report(done)
    return summary


def risk_report(done: list[dict]) -> dict:
    """Does the risk level separate trials by how much the same commit actually touched? The outcome is the number of other source
    files and test files the commit changed (every trial has at least one by construction). A weak proxy for "how risky was this
    change": a level that does not order trials by it is not telling the reader anything this benchmark can see."""
    out: dict = {"levels": {}}
    print("\nrisk level against what the same commit also changed (files + tests):")
    print(f"  {'level':8} {'trials':>6} {'mean':>6} {'median':>7} {'share >= 3':>11}")
    for level in ("low", "medium", "high"):
        sizes = sorted((r["truth_files"] + r["truth_tests"]) for r in done if r["risk_level"] == level)
        if not sizes:
            print(f"  {level:8} {0:>6}")
            out["levels"][level] = {"trials": 0}
            continue
        mean = sum(sizes) / len(sizes)
        median = sizes[len(sizes) // 2]
        share = sum(1 for x in sizes if x >= 3) / len(sizes)
        out["levels"][level] = {"trials": len(sizes), "mean": mean, "median": median, "share_ge_3": share}
        print(f"  {level:8} {len(sizes):>6} {mean:>6.2f} {median:>7} {share * 100:>10.0f}%")
    pairs = [(r["callers_total"], r["truth_files"] + r["truth_tests"]) for r in done]
    out["spearman_callers_vs_cochange"] = _spearman(pairs)
    print(f"  Spearman correlation, callers found against co-change size: {_fmt_corr(out['spearman_callers_vs_cochange'])}")
    return out


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1  # ties share the average rank
        i = j + 1
    return ranks


def _spearman(pairs: list[tuple[float, float]]) -> float | None:
    if len(pairs) < 3:
        return None
    xs, ys = _ranks([p[0] for p in pairs]), _ranks([p[1] for p in pairs])
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    var = (sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys)) ** 0.5
    return cov / var if var else None


def _fmt_corr(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.2f}"


def verdict(overall: dict) -> None:
    """The decision rule from the design: ship by default only if, for tests, the call-path list is more precise than both
    baselines and the full list recalls at least as much as the better one; and for files, the engine is not worse than the
    direct-dependents baseline on both precision and recall."""
    t, f = overall["tests"], overall["files"]
    if not t.get("trials") or not f.get("trials"):
        print("\nverdict: not enough trials with ground truth")
        return
    p = lambda key: t[key]["precision"] or 0.0  # noqa: E731
    r = lambda key: t[key]["recall"] or 0.0  # noqa: E731
    tests_ok = p("engine_tests_call_path") > max(p("tests_for_high"), p("tests_for_all")) and r("engine_tests_all") >= max(r("tests_for_high"), r("tests_for_all"))
    fe, fb = f["engine_callers_importers"], f["blast_direct"]
    files_ok = (fe["precision"] or 0.0) >= (fb["precision"] or 0.0) and (fe["recall"] or 0.0) >= (fb["recall"] or 0.0)
    print(f"\nverdict: tests rule {'MET' if tests_ok else 'NOT met'}; files rule {'MET' if files_ok else 'NOT met'} "
          f"=> {'on by default' if tests_ok and files_ok else 'opt-in until the numbers move'}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos-dir", required=True)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--per-repo", type=int, default=40)
    ap.add_argument("--window", type=int, default=600)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--work-dir", default=None)
    ap.add_argument("--json")
    args = ap.parse_args()
    lock = [line.split() for line in (Path(__file__).parent / "repos.lock").read_text(encoding="utf-8").splitlines() if line.strip()]
    work_root = Path(args.work_dir) if args.work_dir else Path.home() / "dev" / "change-impact-bench" / "work"
    work_root.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    for name, _url, sha in lock:
        if args.only and name not in args.only:
            continue
        rows.extend(run_repo(name, sha, Path(args.repos_dir), work_root, args.per_repo, args.window, args.seed))
    summary = report(rows)
    if args.json:
        Path(args.json).write_text(json.dumps({"rows": rows, "summary": summary}, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
