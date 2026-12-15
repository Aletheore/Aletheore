"""Score every call and reference edge the current source tree builds for a repo against a SCIP index.

Unlike `usages_precision.py`, which samples 30 homonym names through the `usages` command, this scores the whole graph:
every in-repo function and class definition the SCIP index knows, and every edge into one.

Truth: the SCIP index's reference occurrences of in-repo function and class definitions, by (file, line). Import lines are
counted apart (the graph keeps imports as file-to-file edges, so it never claims a line there), and so are lines inside
comments or docstrings (no tool claims those).

An edge is scored when its target is a SCIP definition: the target's (file, name line) is matched to the SCIP definition
on that line. A constructor edge (`Cls.__init__`, `Cls.__new__`) also counts for the class, as `usages` does. An edge is a
true positive when the SCIP index has a reference to that same definition on the edge's line. Edges whose target has no
SCIP definition (the indexer skipped it) are reported as unscorable, never as hits.

    PYTHONPATH=<tree>/src python score_references.py --repo R --scip R.scip --project fastapi --pb2-dir <dir> --out out.json
"""
import argparse
import collections
import json
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("ALETHEORE_NO_EXACT_EDGES", "1")  # never score exact edges against SCIP truth (circular)

ap = argparse.ArgumentParser()
ap.add_argument("--repo", required=True)
ap.add_argument("--scip", required=True)
ap.add_argument("--project", required=True, help="SCIP package name of the project")
ap.add_argument("--pb2-dir", required=True)
ap.add_argument("--languages", nargs="*", help="call-edge languages to build (default: python)")
ap.add_argument("--sample", type=int, default=0, help="also write N random false positives per kind for hand checks")
ap.add_argument("--out", required=True)
args = ap.parse_args()

sys.path.insert(0, args.pb2_dir)
import scip_pb2  # noqa: E402

from aletheore.call_edges import build_call_graph  # noqa: E402

repo = Path(args.repo)
DEF = 1
idx = scip_pb2.Index()
idx.ParseFromString(open(args.scip, "rb").read())


def descriptor_kind(sym):
    m = re.search(r"(?:`([^`]+)`|([^\s/#.()`]+))(\(\)\.|\(.*?\)\.|#|\.)$", sym)
    if not m:
        return None
    suffix = m.group(3)
    return "fn" if suffix.startswith("(") else "cls" if suffix == "#" else "term"


def package_of(sym):
    parts = sym.split(" ", 4)
    return parts[2] if len(parts) > 2 else ""


_lines = {}
_import_lines = {}


def in_import(path, ln):
    """True when the line is part of an import statement (a parenthesised import spans several lines)."""
    if path not in _import_lines:
        rows = set()
        if path.endswith(".py"):
            import ast
            try:
                tree = ast.parse((repo / path).read_text(errors="replace"))
            except (SyntaxError, ValueError, OSError):
                tree = None
            for node in ast.walk(tree) if tree is not None else ():
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    rows.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
        _import_lines[path] = rows
    return ln in _import_lines[path]



def line_text(path, ln):
    if path not in _lines:
        try:
            _lines[path] = (repo / path).read_text(errors="replace").splitlines()
        except OSError:
            _lines[path] = []
    ls = _lines[path]
    return ls[ln - 1] if 0 < ln <= len(ls) else ""


defs_at = {}          # (path, line) -> symbol, in-repo fn/cls definitions
refs = collections.defaultdict(set)
for doc in idx.documents:
    for o in doc.occurrences:
        sym = o.symbol
        if not sym or sym.startswith("local ") or package_of(sym) != args.project:
            continue
        kind = descriptor_kind(sym)
        if kind not in ("fn", "cls"):
            continue
        line1 = o.range[0] + 1
        if o.symbol_roles & DEF:
            defs_at[(doc.relative_path, line1)] = sym
        else:
            refs[sym].add((doc.relative_path, line1))
known = set(defs_at.values())
truth = {}
truth_import = 0
for sym, sites in refs.items():
    if sym not in known:
        continue
    keep = set()
    for p, ln in sites:
        t = line_text(p, ln).lstrip()
        if t.startswith(("from ", "import ")) or in_import(p, ln):
            truth_import += 1
            continue
        keep.add((p, ln))
    truth[sym] = keep

graph = build_call_graph(repo, args.languages or ["python"])
CTOR = {"__init__", "__new__"}


def class_of_ctor(dst_file, dst):
    parts = dst.split(".")
    if len(parts) >= 2 and parts[-1] in CTOR:
        return parts[-2]
    return None


# a class definition by (file, name) for constructor edges
class_line = {}
for (p, ln), sym in defs_at.items():
    if sym.endswith("#"):
        nm = re.search(r"([^\s/#.()`]+)#$", sym)
        if nm:
            class_line.setdefault((p, nm.group(1)), []).append(ln)


def targets(dst_file, dst, dst_line):
    out = []
    sym = defs_at.get((dst_file, dst_line))
    if sym:
        out.append(sym)
    cls = class_of_ctor(dst_file, dst)
    if cls:
        for ln in class_line.get((dst_file, cls), []):
            out.append(defs_at[(dst_file, ln)])
    return out


# one prediction per edge: (kind, its targets, site). A constructor edge has two candidate targets (the constructor and
# its class); it is a hit when the truth has the site for either, and counts once.
preds = []
unscorable = collections.Counter()
edges_by_kind = collections.Counter()
for e in graph.edges:
    edges_by_kind["calls"] += 1
    ts = targets(e.callee_file, e.callee, e.callee_line)
    if not ts:
        unscorable["calls"] += 1
        continue
    preds.append(("calls", ts, (e.caller_file, e.line)))
for r in graph.refs:
    edges_by_kind[r.kind] += 1
    ts = targets(r.dst_file, r.dst, r.dst_line)
    if not ts:
        unscorable[r.kind] += 1
        continue
    preds.append((r.kind, ts, (r.src_file, r.line)))
preds = sorted(set((k, tuple(ts), s) for k, ts, s in preds))
pred = collections.defaultdict(lambda: collections.defaultdict(set))   # kind -> sym -> {(path, line)} (hits only for recall)
for k, ts, s in preds:
    for sym in ts:
        if s in truth.get(sym, ()):
            pred[k][sym].add(s)

kinds = ["calls", "inherits", "type_ref", "value_ref"]
result = {"repo": str(repo), "project": args.project, "definitions": len(known),
          "truth_sites": sum(len(v) for v in truth.values()), "truth_import_lines_left_out": truth_import,
          "edges": dict(edges_by_kind), "unscorable": dict(unscorable),
          "ref_sites": graph.ref_sites, "ref_external": graph.ref_external, "ref_unresolved": graph.ref_unresolved,
          "kinds": {}}
fps = collections.defaultdict(list)
for k in kinds:
    tp = n = 0
    for kk, ts, site in preds:
        if kk != k:
            continue
        n += 1
        if any(site in truth.get(sym, ()) for sym in ts):
            tp += 1
        else:
            fps[k].append((ts[0], site))
    result["kinds"][k] = {"scored_edges": n, "true": tp, "precision": tp / n if n else None}


def covered(kset):
    cov = 0
    for sym, t in truth.items():
        got = set()
        for k in kset:
            got |= pred[k].get(sym, set())
        cov += len(t & got)
    return cov


total = result["truth_sites"]
allk = kinds
tp_all = sum(result["kinds"][k]["true"] for k in allk)
n_all = sum(result["kinds"][k]["scored_edges"] for k in allk)
result["calls_only"] = {"precision": result["kinds"]["calls"]["precision"], "recall": covered(["calls"]) / total if total else None}
result["calls_and_references"] = {"precision": tp_all / n_all if n_all else None, "recall": covered(allk) / total if total else None}
if args.sample:
    import random
    rnd = random.Random(0)
    result["false_positive_samples"] = {k: [{"target": s, "site": f"{p}:{ln}", "text": line_text(p, ln).strip()[:160]}
                                            for s, (p, ln) in rnd.sample(v, min(args.sample, len(v)))] for k, v in fps.items()}
Path(args.out).write_text(json.dumps(result, indent=1))
f = lambda v: "n/a" if v is None else f"{v:.1%}"
print(f"{args.project}: {len(known)} definitions, {total} reference lines in the truth ({truth_import} import lines left out)")
for k in kinds:
    r = result["kinds"][k]
    print(f"  {k:9s} edges {edges_by_kind[k]:>7}  scored {r['scored_edges']:>7}  precision {f(r['precision']):>6}  unscorable {unscorable[k]}")
print(f"  calls only           precision {f(result['calls_only']['precision'])}  recall {f(result['calls_only']['recall'])}")
print(f"  calls and references precision {f(result['calls_and_references']['precision'])}  recall {f(result['calls_and_references']['recall'])}")
print(f"  reference sites {graph.ref_sites}: external {graph.ref_external}, unresolved {graph.ref_unresolved}")
