"""Gate for reading the call graph from the index: the rebuilt section equals air.json's, and `impact` and `tests-for`
answers (which walk calls) are identical.  Run from src/:  gate_calls.py REPO_WITH_SCAN [N] [SEED]
"""
import json
import os
import random
import sys
from pathlib import Path

from aletheore.change_impact import change_impact
from aletheore.code_graph.source import evidence_on_index
from aletheore.tests_for import call_graph_index, tests_for_data

repo = Path(sys.argv[1])
n = int(sys.argv[2]) if len(sys.argv) > 2 else 15
seed = int(sys.argv[3]) if len(sys.argv) > 3 else 7
ev = json.loads((repo / ".aletheore" / "air.json").read_text())
os.environ.pop("ALETHEORE_NO_CODE_GRAPH_READS", None)
on = evidence_on_index(ev, repo, calls=True)
assert on is not ev
sec_a, sec_b = on["repository"]["call_graph"], ev["repository"]["call_graph"]
out = {"section_identical": json.dumps(sec_a, sort_keys=True) == json.dumps(sec_b, sort_keys=True), "edges": len(sec_b["edges"])}
rng = random.Random(seed)  # nosec B311 - benchmark sampling, not security
callers = {}
for r in sec_b["edges"]:
    callers[sec_b["files"][r[3]]] = callers.get(sec_b["files"][r[3]], 0) + 1
files = sorted(callers, key=lambda f: (-callers[f], f))
sample = rng.sample(files[:200], min(n, len(files[:200])))
targets = list(sample)
for f in sample[: n // 2]:
    m = next((m for m in ev["repository"]["modules"] if m["path"] == f), None)
    fn = (m or {}).get("symbols", {}).get("functions") or []
    if fn:
        targets.append(f"{f}:{fn[0]['name']}")
imp_same = tf_same = 0
ga, gb = call_graph_index(on), call_graph_index(ev)
for t in targets:
    try:
        a = json.dumps(change_impact(on, repo, targets=[t]), sort_keys=True)
        b = json.dumps(change_impact(ev, repo, targets=[t]), sort_keys=True)
    except Exception as exc:  # noqa: BLE001 - a target the report refuses must be refused the same way both times
        a = b = type(exc).__name__ + str(exc)
    imp_same += a == b
for f in sample:
    tf_same += json.dumps(tests_for_data(on, repo, f, graph=ga), sort_keys=True) == json.dumps(tests_for_data(ev, repo, f, graph=gb), sort_keys=True)
out.update({"impact_targets": len(targets), "impact_identical": imp_same, "tests_for_files": len(sample), "tests_for_identical": tf_same})
print(json.dumps(out))
