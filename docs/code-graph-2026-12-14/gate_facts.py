"""Gate for fact sections on the index: each section rebuilt from the index equals the scan's own.

Run from src/ with the worktree on PYTHONPATH:  gate_facts.py REPO_WITH_SCAN
Scan the repo with endpoint mapping on first (gates.py scan --endpoints).
"""
import json
import sys
from pathlib import Path

from aletheore.code_graph.facts import FACT_SECTIONS, WHOLE_SECTIONS
from aletheore.code_graph.source import evidence_on_index
from aletheore.code_graph.store import SQLiteCodeGraphStore, default_code_graph_path

def _items(section):
    if isinstance(section, list):
        return len(section)
    return sum(len(v) for v in section.values() if isinstance(v, list)) or len(section)


repo = Path(sys.argv[1])
ev = json.loads((repo / ".aletheore" / "air.json").read_text())
on = evidence_on_index(ev, repo, sections=True)
assert on is not ev, "index not used (not the same scan?)"
out = {}
for name in (*FACT_SECTIONS, *WHOLE_SECTIONS):
    top, key = name.split(".")
    if key not in ev[top]:
        out[name] = {"identical": None, "items": 0, "note": "not in this scan"}
        continue
    a, b = on[top][key], ev[top][key]
    out[name] = {"identical": json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True),
                 "items": _items(b)}
st = SQLiteCodeGraphStore(default_code_graph_path(repo))
c = st._conn
out["facts_total"] = st.counts()["facts"]
out["facts_linked_to_a_symbol"] = c.execute("SELECT COUNT(*) FROM code_facts WHERE symbol_id IS NOT NULL").fetchone()[0]
print(json.dumps(out, indent=1))
