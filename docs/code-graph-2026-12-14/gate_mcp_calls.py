"""Gate: aletheore_calls served from the index equals the air.json answer, and what it costs.

Run from src/ with the worktree on PYTHONPATH:  gate_mcp_calls.py REPO_WITH_SCAN [N]
Targets: N files (spread over the repo, default 40) and the first symbol-bearing function of each.
"""
import json
import sys
import time
from pathlib import Path

from aletheore.call_edges.query import calls_from_index, find_calls
from aletheore.evidence import load_evidence_file

repo = Path(sys.argv[1])
n = int(sys.argv[2]) if len(sys.argv) > 2 else 40
ev = load_evidence_file(repo / ".aletheore" / "air.json")
mods = [m for m in ev["repository"]["modules"] if m["symbols"]["functions"]]
pick = mods[:: max(1, len(mods) // n)][:n]
cases = []
for m in pick:
    cases.append((m["path"], None))
    cases.append((m["path"], m["symbols"]["functions"][0]["name"]))
key = lambda r: {k: v for k, v in r.items() if k != "source"}
canon = lambda r: json.dumps({**key(r), "callers": sorted(map(json.dumps, r["callers"])), "callees": sorted(map(json.dumps, r["callees"]))}, sort_keys=True)
same = diff = none = 0
t_idx = t_air = 0.0
for f, s in cases:
    t = time.perf_counter(); a = calls_from_index(repo, f, s); t_idx += time.perf_counter() - t
    t = time.perf_counter(); b = find_calls(repo, f, s, ev); t_air += time.perf_counter() - t
    if a is None:
        none += 1
    elif canon(a) == canon(b):
        same += 1
    else:
        diff += 1
        print("DIFF", f, s)
print(json.dumps({"cases": len(cases), "identical": same, "different": diff, "index_unavailable": none,
                  "ms_per_call_index": round(1000 * t_idx / len(cases), 1), "ms_per_call_air_json_in_memory": round(1000 * t_air / len(cases), 1)}))
