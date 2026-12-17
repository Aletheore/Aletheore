"""Gate for the architecture sections on the index: clusters, cross-cluster edges and layer violations computed from the
index's import edges and stored inputs equal the scan's own, and the scan writes the same evidence as before.

Run from src/ with the worktree on PYTHONPATH:  gate_architecture.py REPO_WITH_SCAN BEFORE_AIR_JSON
BEFORE_AIR_JSON is a copy of the repo's air.json from a scan by the previous branch (sections stored whole).
"""
import json
import sys
import time
from pathlib import Path

from aletheore.architecture import architecture_fingerprint
from aletheore.code_graph.source import ARCHITECTURE_SECTIONS, architecture_from_index, evidence_on_index
from aletheore.code_graph.store import SQLiteCodeGraphStore, default_code_graph_path


def same(a, b) -> bool:
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def rest(ev: dict) -> dict:
    return {k: v for k, v in ev.items() if k not in ("scanned_at", "scan_state", "architecture")}


repo, before_path = Path(sys.argv[1]), Path(sys.argv[2])
before = json.loads(before_path.read_text())
after = json.loads((repo / ".aletheore" / "air.json").read_text())
st = SQLiteCodeGraphStore(default_code_graph_path(repo), read_only=True)
stored = st.architecture()
leftover = [k for k in st.facts_sections() if k.startswith("architecture.")]
st.close()
t = time.perf_counter()
on = evidence_on_index(after, repo, sections=True)
read_s = time.perf_counter() - t
assert on is not after, "index not used (not the same scan?)"
dep = on["repository"]["dependency_graph"]
t = time.perf_counter()
recomputed = architecture_from_index(dep, stored, use_cache=False)
recompute_s = time.perf_counter() - t
t = time.perf_counter()
architecture_fingerprint(dep, stored["inputs"])
fingerprint_s = time.perf_counter() - t
out = {
    "scan_architecture_identical_to_before": same(after["architecture"], before["architecture"]),
    "rest_of_evidence_identical_to_before": same(rest(after), rest(before)),
    "architecture_stored_as_sections": leftover,
    "fingerprint_matches": stored["fingerprint"] == architecture_fingerprint(dep, stored["inputs"]),
    "index_read_identical": all(same(on["architecture"][k], after["architecture"][k]) for k in (*ARCHITECTURE_SECTIONS, "config_applied")),
    "recomputed_from_index_identical": all(same(recomputed[k], after["architecture"][k]) for k in ARCHITECTURE_SECTIONS),
    "clusters": len(after["architecture"]["clusters"]),
    "cross_cluster_pairs": len(after["architecture"]["cross_cluster_edges"]),
    "layer_violations": len(after["architecture"]["layer_violations"]["violations"]),
    "stored_bytes": len(json.dumps(stored)),
    "inputs_bytes": len(json.dumps(stored["inputs"])),
    "seconds_index_read_with_sections": round(read_s, 3),
    "seconds_fingerprint": round(fingerprint_s, 3),
    "seconds_recompute": round(recompute_s, 3),
}
print(json.dumps(out, indent=1))
