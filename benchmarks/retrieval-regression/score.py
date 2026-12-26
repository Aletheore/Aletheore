"""Score fixture.json's questions against a real Aletheore search, and gate
on a real regression versus baseline.json. build_fixture.py must run first
to produce the index this scores against.

    python3 score.py                     # gate: exit 1 if MRR drops too far
    python3 score.py --update-baseline   # after a deliberate, reviewed change

Metric definitions (top-k hit rate, MRR) match aletheore-benchmarks'
scripts/score_retrieval_matrix.py exactly, so a number here is directly
comparable to that repo's published ones for the same corpus.
"""

import argparse
import json
import os
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "src"))

from aletheore.search_index import search_index  # noqa: E402

FIXTURE = json.loads((HERE / "fixture.json").read_text())
TOP_K = 10


def _workspace() -> Path:
    root = Path(os.environ.get("BENCH_CI_WORKSPACE", HERE / ".fixture-cache"))
    return root / FIXTURE["name"]


def _ranked_files(repo: Path, question: str) -> list[str]:
    # De-duplicated by path, matching run_retrieval_matrix.py: several
    # chunks of one file can each hit, and a file that answers the question
    # answers it once.
    hits = search_index(repo, question, k=TOP_K, allow_hosted=False)
    files: list[str] = []
    seen: set[str] = set()
    for hit in hits:
        path = hit.get("module_path")
        if path and path not in seen:
            seen.add(path)
            files.append(path)
    return files


def _summarise(rows: list[dict]) -> dict:
    def hits_at(k: int) -> int:
        return sum(
            1 for r in rows if any(f in r["ground_truth_files"] for f in r["ranked_files"][:k])
        )

    reciprocal = []
    for r in rows:
        rank = next(
            (i + 1 for i, f in enumerate(r["ranked_files"]) if f in r["ground_truth_files"]),
            None,
        )
        reciprocal.append(1.0 / rank if rank else 0.0)

    return {
        "n": len(rows),
        "top1": hits_at(1),
        "top3": hits_at(3),
        "top5": hits_at(5),
        "mrr": statistics.mean(reciprocal) if rows else 0.0,
    }


def write_ranks(path: Path, rows: list[dict]) -> None:
    Path(path).write_text("".join(json.dumps(row) + "\n" for row in rows))


def read_ranks(path: Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def _rank(row: dict) -> int | None:
    truth = row["ground_truth_files"]
    return next((i for i, f in enumerate(row["ranked_files"], 1) if f in truth), None)


def compare_ranks(before: list[dict], after: list[dict]) -> list[str]:
    """One line per question whose first expected file moved, worse ones first."""
    old = {r["id"]: r for r in before}
    worse, better = [], []
    for row in after:
        if row["id"] not in old:
            continue
        was, now = _rank(old[row["id"]]), _rank(row)
        if was == now:
            continue
        lost = now is None or (was is not None and now > was)
        files = ", ".join(row["ground_truth_files"])
        was_text, now_text = (f"rank {r}" if r else "not returned" for r in (was, now))
        (worse if lost else better).append(
            f"  {'WORSE' if lost else 'better'} {row['id']}: {files} ({was_text} -> {now_text})")
    new_ids = {r["id"] for r in after}
    return ([f"{len(worse)} worse, {len(better)} better"] + worse + better
            + [f"  only in baseline: {i}" for i in old if i not in new_ids]
            + [f"  only in this run: {i}" for i in sorted(new_ids - old.keys())])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--max-mrr-drop", type=float, default=0.02,
        help="fail if MRR falls this far below baseline.json's recorded value",
    )
    parser.add_argument(
        "--update-baseline", action="store_true",
        help="write the just-measured score into baseline.json instead of gating on it",
    )
    parser.add_argument("--ranks", type=Path, help="write one line per question to this file")
    args = parser.parse_args()

    repo = _workspace()
    questions = []
    for rel in FIXTURE["questions"]:
        questions.extend(json.loads((HERE / rel).read_text()))

    rows = []
    for q in questions:
        question = q.get("question") or q.get("q")
        rows.append({
            "id": q["id"],
            "ground_truth_files": q["ground_truth_files"],
            "ranked_files": _ranked_files(repo, question),
        })

    score = _summarise(rows)
    print(json.dumps(score, indent=2))
    if args.ranks:
        write_ranks(args.ranks, rows)
    baseline_ranks = HERE / "baseline.ranks.jsonl"

    baseline_path = HERE / "baseline.json"
    if args.update_baseline:
        baseline = json.loads(baseline_path.read_text())
        baseline.update(score)
        baseline_path.write_text(json.dumps(baseline, indent=2) + "\n")
        write_ranks(baseline_ranks, rows)
        print(f"baseline.json and {baseline_ranks.name} updated: mrr {score['mrr']:.4f}")
        return 0

    # Information only: the MRR limit below is the one thing that fails the job.
    if baseline_ranks.is_file():
        report = "\n".join(compare_ranks(read_ranks(baseline_ranks), rows))
    else:
        report = "No baseline.ranks.jsonl yet, so no per-question comparison."
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as handle:
            handle.write(f"### Retrieval, question by question\n\n```text\n{report}\n```\n")

    baseline = json.loads(baseline_path.read_text())
    drop = baseline["mrr"] - score["mrr"]
    print(f"baseline MRR: {baseline['mrr']:.4f}, current MRR: {score['mrr']:.4f}, drop: {drop:.4f}")
    if drop > args.max_mrr_drop:
        print(
            f"REGRESSION: MRR dropped by {drop:.4f}, more than the allowed {args.max_mrr_drop:.4f}",
            file=sys.stderr,
        )
        return 1
    print("OK: no regression beyond tolerance")
    return 0


if __name__ == "__main__":
    sys.exit(main())
