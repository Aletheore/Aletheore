"""Gate for import edges on the index: modules, dependency graph, `dependents` and `tests-for` answers equal to air.json's.

Run from src/ with the worktree on PYTHONPATH:  gate_imports.py REPO_WITH_SCAN [N] [SEED]
"""
import json
import os
import random
import sys
from pathlib import Path

from aletheore.code_graph.source import evidence_on_index
from aletheore.dependents import dependents_data
from aletheore.tests_for import call_graph_index, tests_for_data

repo = Path(sys.argv[1])
n = int(sys.argv[2]) if len(sys.argv) > 2 else 30
seed = int(sys.argv[3]) if len(sys.argv) > 3 else 7
ev = json.loads((repo / ".aletheore" / "air.json").read_text())
os.environ.pop("ALETHEORE_NO_CODE_GRAPH_READS", None)
on = evidence_on_index(ev, repo)
assert on is not ev, "index not used (not the same scan?)"
out = {"modules_identical": json.dumps(on["repository"]["modules"], sort_keys=True) == json.dumps(ev["repository"]["modules"], sort_keys=True),
       "dependency_graph_identical": on["repository"]["dependency_graph"] == ev["repository"]["dependency_graph"]}
files = sorted(m["path"] for m in ev["repository"]["modules"] if m["imported_by"])
rng = random.Random(seed)  # nosec B311 - benchmark sampling, not security
sample = rng.sample(files, min(n, len(files)))
dep_same = tf_same = 0
graph = call_graph_index(ev)
for f in sample:
    dep_same += json.dumps(dependents_data(on, repo, f), sort_keys=True) == json.dumps(dependents_data(ev, repo, f), sort_keys=True)
    tf_same += json.dumps(tests_for_data(on, repo, f, graph=graph), sort_keys=True) == json.dumps(tests_for_data(ev, repo, f, graph=graph), sort_keys=True)
out.update({"files": len(sample), "dependents_identical": dep_same, "tests_for_identical": tf_same})
print(json.dumps(out))
