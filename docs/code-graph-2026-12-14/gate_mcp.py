"""Gate for the MCP evidence reader: read_evidence over the index equals the plain air.json read.

Run from src/ with the worktree on PYTHONPATH:  gate_mcp.py REPO_WITH_SCAN
"""
import json
import os
import sys
import time
from pathlib import Path

from aletheore.code_graph.source import evidence_on_index
from aletheore.evidence import load_evidence_file
from aletheore.mcp_server import read_evidence

repo = Path(sys.argv[1])
t = time.perf_counter()
plain = load_evidence_file(repo / ".aletheore" / "air.json")
t_plain = time.perf_counter() - t
t = time.perf_counter()
via = read_evidence(repo)
t_index = time.perf_counter() - t
t = time.perf_counter()
via_calls = read_evidence(repo, calls=True)  # the call graph is rebuilt only for the tools that walk calls
t_calls = time.perf_counter() - t


def same(a, b):
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


r1, r2 = plain["repository"], via["repository"]
out = {
    # evidence_on_index returns the evidence it was given on any fallback and a new dict only when the index was read
    "used_index": evidence_on_index(plain, repo, calls=True, sections=True) is not plain,
    "modules_identical": same(r1["modules"], r2["modules"]),
    "dependency_graph_identical": same(r1["dependency_graph"], r2["dependency_graph"]),
    "call_graph_identical": same(r1["call_graph"], r2["call_graph"]),
    "call_graph_from_index_identical": same(r1["call_graph"], via_calls["repository"]["call_graph"]),
    "rest_identical_with_calls": same({k: v for k, v in via.items() if k != "repository"}, {k: v for k, v in via_calls.items() if k != "repository"})
    and same({k: v for k, v in r2.items() if k != "call_graph"}, {k: v for k, v in via_calls["repository"].items() if k != "call_graph"}),
    "sections_identical": all(same(r1[k], r2[k]) for k in ("api_endpoints", "error_handling", "dead_code"))
    and same(plain["security"], via["security"]),
    "rest_identical": same({k: v for k, v in plain.items() if k not in ("repository", "security")},
                           {k: v for k, v in via.items() if k not in ("repository", "security")}),
    "seconds_air_json_only": round(t_plain, 2),
    "seconds_read_evidence_on_index": round(t_index, 2),
    "seconds_then_call_graph_on_index": round(t_calls, 2),
}
print(json.dumps(out, indent=1))
if not out["used_index"]:
    sys.exit("the index was not used: this gate compared air.json with itself")
