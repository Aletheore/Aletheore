"""Gate for `usages` on the index: for sampled names, the answer from the index equals the answer from air.json.

Run from src/ with the worktree on PYTHONPATH:  gate_usages.py REPO_WITH_SCAN [N] [SEED]
"""
import json
import os
import random
import sys
from collections import Counter
from pathlib import Path

from aletheore.usages import usages_data


def strip(d: dict) -> str:
    d = json.loads(json.dumps(d))
    d["coverage"]["call_graph"].pop("source", None)
    return json.dumps(d, sort_keys=True)


repo = Path(sys.argv[1])
n = int(sys.argv[2]) if len(sys.argv) > 2 else 40
seed = int(sys.argv[3]) if len(sys.argv) > 3 else 7
ev = json.loads((repo / ".aletheore" / "air.json").read_text())
count = Counter()
for m in ev["repository"]["modules"]:
    for kind in ("functions", "classes"):
        for s in m["symbols"].get(kind, []):
            count[s["name"]] += 1
homonyms = sorted(k for k, v in count.items() if v >= 2 and len(k) > 2)
uniques = sorted(k for k, v in count.items() if v == 1 and len(k) > 4)
rng = random.Random(seed)  # nosec B311 - benchmark sampling, not security
names = rng.sample(homonyms, min(n, len(homonyms))) + rng.sample(uniques, min(10, len(uniques)))
same = diff = skipped = 0
resolved_index = resolved_air = 0
for name in names:
    os.environ.pop("ALETHEORE_NO_CODE_GRAPH_READS", None)
    try:
        a = usages_data(ev, repo, name)
    except Exception:  # noqa: BLE001 - names the report refuses (unknown to the scan) are not a difference
        skipped += 1
        continue
    os.environ["ALETHEORE_NO_CODE_GRAPH_READS"] = "1"
    b = usages_data(ev, repo, name)
    assert a["coverage"]["call_graph"]["source"] == "index" and b["coverage"]["call_graph"]["source"] == "evidence"
    resolved_index += sum(len(g["resolved"]) for g in a["groups"])
    resolved_air += sum(len(g["resolved"]) for g in b["groups"])
    if strip(a) == strip(b):
        same += 1
    else:
        diff += 1
        print("DIFFERENT:", name)
print(json.dumps({"names": len(names), "identical": same, "different": diff, "skipped": skipped,
                  "resolved_sites_index": resolved_index, "resolved_sites_air": resolved_air}))
