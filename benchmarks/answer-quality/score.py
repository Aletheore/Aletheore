"""Unblind the judgments and aggregate coverage, wrong claims and usefulness per system and per question kind.

A judgment file holds, per question, one judgment per anonymous label: the verdict on each gold fact
("yes" 1.0, "partial" 0.5, "no" 0.0), the number of wrong claims in the answer and a usefulness score.
The private mapping file turns a label back into a system name.

usage: score.py --judged DIR --mapping FILE [--questions DIR]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
VAL = {"yes": 1.0, "partial": 0.5, "no": 0.0}


def _agg(rows: list[dict]) -> dict | None:
    n = len(rows)
    if not n:
        return None
    return {
        "n": n,
        "coverage": round(sum(r["coverage"] for r in rows) / n, 3),
        "wrong_per_answer": round(sum(r["wrong"] for r in rows) / n, 2),
        "answers_with_wrong": round(sum(1 for r in rows if r["wrong"] > 0) / n, 2),
        "useful": round(sum(r["useful"] for r in rows) / n, 2),
    }


def summarize(judged_dir: Path, mapping: Path, questions_dir: Path | None = None) -> dict:
    mapping_data = json.loads(Path(mapping).read_text())
    kinds = {}
    for f in (questions_dir or HERE / "questions").glob("realworld-*.json"):
        for q in json.load(open(f)):
            kinds[q["id"]] = q["kind"]
    rows: list[dict] = []
    for set_name, labels in mapping_data.items():
        path = Path(judged_dir) / f"{set_name}_judged.json"
        if not path.exists():
            continue
        for item in json.load(open(path)):
            for label, j in item["judgments"].items():
                facts = j["facts"]
                rows.append({
                    "system": labels[f"{item['id']}|{label}"], "set": set_name, "id": item["id"], "kind": kinds.get(item["id"], "?"),
                    "coverage": sum(VAL.get(x, 0.0) for x in facts) / max(1, len(facts)),
                    "wrong": j.get("wrong_claims", 0), "useful": j.get("useful", 0),
                })
    systems = sorted({r["system"] for r in rows})
    all_kinds = sorted({r["kind"] for r in rows})
    return {
        "overall": {s: _agg([r for r in rows if r["system"] == s]) for s in systems},
        "by_kind": {s: {k: _agg([r for r in rows if r["system"] == s and r["kind"] == k]) for k in all_kinds} for s in systems},
        "by_set": {s: {st: _agg([r for r in rows if r["system"] == s and r["set"] == st]) for st in sorted({r["set"] for r in rows})} for s in systems},
        "rows": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--judged", type=Path, required=True)
    ap.add_argument("--mapping", type=Path, required=True)
    ap.add_argument("--questions", type=Path, default=None)
    args = ap.parse_args()
    out = summarize(args.judged, args.mapping, args.questions)
    print("OVERALL (n, coverage, wrong claims per answer, share of answers with a wrong claim, usefulness)")
    for s, a in out["overall"].items():
        print(f"  {s:28} {a}")
    print("\nBY KIND (coverage / wrong per answer / useful)")
    kinds = sorted({k for v in out["by_kind"].values() for k in v})
    print("  " + " " * 28 + "".join(f"{k:>18}" for k in kinds))
    for s, per in out["by_kind"].items():
        line = f"  {s:28}"
        for k in kinds:
            a = per.get(k)
            line += f"{(str(a['coverage']) + '/' + str(a['wrong_per_answer']) + '/' + str(a['useful'])) if a else '-':>18}"
        print(line)
    sets = sorted({st for per in out["by_set"].values() for st in per})
    print("\nBY QUESTION SET (coverage / answers with a wrong claim)")
    print("  " + " " * 28 + "".join(f"{k:>14}" for k in sets))
    for s, per in out["by_set"].items():
        line = f"  {s:28}"
        for k in sets:
            a = per.get(k)
            line += f"{(str(a['coverage']) + '/' + str(a['answers_with_wrong'])) if a else '-':>14}"
        print(line)


if __name__ == "__main__":
    main()
