"""Score agent runs against the scan's reference lists and compare the two arms.

paths: precision/recall/F1 of the file paths named in the answer. names: recall of the reference names.
paths-any (dead code, "list 5"): fraction of the 5 listed that are real unreachable modules (precision only).
"""
import json, re, statistics, sys
from pathlib import Path

from paths import B
tasks = {t["id"]: t for t in json.loads(Path(f"{B}/tasks.json").read_text())}
runs = [json.loads(l) for l in open(sys.argv[1] if len(sys.argv) > 1 else f"{B}/agent.jsonl")]
PATH = re.compile(r"[\w./@-]+\.[A-Za-z0-9]{1,6}\b")


def score(r):
    t = tasks[r["task"]]
    ref = set(t["ref"])
    ans = r["answer"]
    if t["kind"] == "names":
        got = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", ans))
        hit = len({x.split(".")[-1] for x in ref} & got)
        return {"precision": None, "recall": hit / len(ref), "f1": hit / len(ref)}
    ordered = [m.strip("./`") for m in PATH.findall(ans)]
    ordered = [g for g in ordered if "/" in g or g in ref or g.endswith((".py", ".js", ".ts", ".yml", ".md", ".json", ".toml"))]
    got = set(ordered)
    if t["kind"] == "paths-any":
        got = set(list(dict.fromkeys(ordered))[:5]) if ordered else set()  # the first 5 the answer lists, in its order
        p = len(got & ref) / len(got) if got else 0.0
        return {"precision": p, "recall": None, "f1": p}
    hit = len(got & ref)
    p = hit / len(got) if got else 0.0
    rc = hit / len(ref)
    return {"precision": p, "recall": rc, "f1": 2 * p * rc / (p + rc) if p + rc else 0.0}


for r in runs:
    r["score"] = score(r)
    tc = r["tool_calls"]
    r["n_calls"] = len(tc)
    r["tool_ms"] = sum(c["ms"] for c in tc)
    r["tool_bytes"] = sum(c["bytes"] for c in tc)
    r["errors"] = sum(c["error"] for c in tc)
    r["tok_in"] = (r["tokens"] or {}).get("input", 0)
    r["cost"] = (r["tokens"] or {}).get("cost", 0)

mean = lambda xs: round(statistics.mean(xs), 3) if xs else None
med = lambda xs: round(statistics.median(xs), 3) if xs else None
print(f"{'task':22} {'arm':7} n  wall_med  calls  tool_ms  tok_in   F1")
tab = {}
for tid in tasks:
    for arm in ("before", "after"):
        rs = [r for r in runs if r["task"] == tid and r["arm"] == arm]
        if not rs:
            continue
        tab[(tid, arm)] = rs
        print(f"{tid:22} {arm:7} {len(rs)}  {med([r['wall_s'] for r in rs]):8} {mean([r['n_calls'] for r in rs]):6} {mean([r['tool_ms'] for r in rs]):8} {mean([r['tok_in'] for r in rs]):8.0f}  {mean([r['score']['f1'] for r in rs])}")
print()
for arm in ("before", "after"):
    rs = [r for r in runs if r["arm"] == arm]
    print(arm, "runs", len(rs), "| wall median", med([r["wall_s"] for r in rs]), "| calls mean", mean([r["n_calls"] for r in rs]),
          "| tool ms total/run", mean([r["tool_ms"] for r in rs]), "| tokens in/run", mean([r["tok_in"] for r in rs]),
          "| cost/run", round(statistics.mean([r["cost"] for r in rs]), 5), "| F1 mean", mean([r["score"]["f1"] for r in rs]),
          "| tool errors", sum(r["errors"] for r in rs), "| timeouts", sum(r["rc"] == 124 for r in rs))
