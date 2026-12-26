"""Score Aletheore's stored call edges against a SCIP index (python files only).

    python score_ours_calls.py --repo R --scip R.scip --project fastapi --callgraph cg.json --pb2-dir DIR [--out o.json]

Truth: SCIP references to in-repo functions/classes whose name is directly followed by "(" (call sites), import/comment/
def lines removed. A call site is found when an edge starts on that line in that file and targets that definition's file with
the same name (or a class's constructor). Pair level: "file F calls symbol S". Precision follows score_scip.py: an edge is
judged only where SCIP has a same-named reference on its line; correct if it is this definition, wrong otherwise.
Call sites are split by whether the line is inside a function body (ast) or at module/class level.
"""
import argparse
import ast
import collections
import json
import re
import sys
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--repo", required=True)
ap.add_argument("--scip", required=True)
ap.add_argument("--project", required=True)
ap.add_argument("--callgraph", required=True)
ap.add_argument("--pb2-dir", required=True)
ap.add_argument("--out")
a = ap.parse_args()
sys.path.insert(0, a.pb2_dir)
import scip_pb2  # noqa: E402

repo, PROJECT, DEF = Path(a.repo), a.project, 1
CTORS = {"__init__", "__new__"}
SKIP = ("from ", "import ", "#", '"""', "def ", "class ", "async def ")

_lines = {}


def line_text(path, ln):
    if path not in _lines:
        try:
            _lines[path] = (repo / path).read_text(errors="replace").splitlines()
        except OSError:
            _lines[path] = []
    ls = _lines[path]
    return ls[ln - 1] if 0 < ln <= len(ls) else ""


_fn = {}


def in_function(path, ln):
    """True when line `ln` is inside a def body (decorators and default values are NOT: they run at definition time)."""
    if path not in _fn:
        spans = []
        try:
            tree = ast.parse((repo / path).read_text(errors="replace"))
            for n in ast.walk(tree):
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.body:
                    spans.append((n.body[0].lineno, n.end_lineno))
        except (OSError, SyntaxError, ValueError):
            pass
        _fn[path] = spans
    return any(s <= ln <= e for s, e in _fn[path])


def descriptor_name(sym):
    m = re.search(r"(?:`([^`]+)`|([^\s/#.()`]+))(\(\)\.|\(.*?\)\.|#|\.)$", sym)
    if not m:
        return None
    suffix = m.group(3)
    return (m.group(1) or m.group(2)), ("fn" if suffix.startswith("(") else "cls" if suffix == "#" else "term")


def package_of(sym):
    parts = sym.split(" ", 4)
    return parts[2] if len(parts) > 2 else ""


idx = scip_pb2.Index()
idx.ParseFromString(open(a.scip, "rb").read())
defs, callish, occ_by_line = {}, set(), collections.defaultdict(list)
for doc in idx.documents:
    if not doc.relative_path.endswith(".py"):
        continue
    for o in doc.occurrences:
        sym = o.symbol
        if not sym or sym.startswith("local "):
            continue
        dn = descriptor_name(sym)
        if dn is None:
            continue
        ln = o.range[0] + 1
        occ_by_line[(doc.relative_path, ln)].append(sym)
        if o.symbol_roles & DEF:
            if package_of(sym) == PROJECT or sym not in defs:
                defs[sym] = (doc.relative_path, ln, dn[0], dn[1])
        elif len(o.range) >= 3:
            ec = o.range[2] if len(o.range) == 3 else o.range[3]
            if line_text(doc.relative_path, ln)[ec:ec + 1] == "(":
                callish.add((doc.relative_path, ln, sym))
in_repo = {s for s, (p, _, _, k) in defs.items() if k in ("fn", "cls") and package_of(s) == PROJECT}

cg = json.load(open(a.callgraph))
files = cg["files"]
edges = []  # (caller_file, caller, line, callee_file, callee)
for cf, caller, line, tf, callee, _tl, _c in cg["edges"]:
    if files[cf].endswith(".py") and files[tf].endswith(".py"):
        edges.append((files[cf], caller, line, files[tf], callee))
SEP = re.compile(r"[.:#]+")


def edge_targets(callee):
    parts = [p for p in SEP.split(callee) if p]
    names = {parts[-1]} if parts else set()
    if len(parts) >= 2 and parts[-1] in CTORS:
        names.add(parts[-2])
    return names


by_site = collections.defaultdict(set)  # (file, line) -> {(callee_file, name)}
pairs = set()
for cf, _caller, line, tf, callee in edges:
    for nm in edge_targets(callee):
        by_site[(cf, line)].add((tf, nm))
        pairs.add((cf, tf, nm))

# call-site recall
tot, found = collections.Counter(), collections.Counter()
scip_pairs = set()
for p, ln, s in callish:
    if s not in in_repo or line_text(p, ln).lstrip().startswith(SKIP):
        continue
    dp, _l, nm, _k = defs[s]
    kind = "in_function" if in_function(p, ln) else "module_level"
    tot[kind] += 1
    tot["all"] += 1
    scip_pairs.add((p, dp, nm))
    if (dp, nm) in by_site.get((p, ln), set()):
        found[kind] += 1
        found["all"] += 1
pair_found = len({x for x in scip_pairs if x in pairs})

# precision (score_scip.py rule): judged only where SCIP has a same-named reference on the edge's line
res = collections.Counter()
for cf, _caller, line, tf, callee in edges:
    names = edge_targets(callee)
    same = [s for s in occ_by_line.get((cf, line), []) if (descriptor_name(s) or ("", ""))[0] in names]
    if not same:
        res["unverified"] += 1
    elif any(s in in_repo and defs[s][0] == tf for s in same):
        res["correct"] += 1
    else:
        res["wrong"] += 1
judged = res["correct"] + res["wrong"]
out = {
    "edges_py": len(edges), "module_caller_edges": sum(1 for e in edges if e[1] == "<module>"),
    "call_sites": dict(tot), "found": dict(found),
    "recall_all": found["all"] / max(1, tot["all"]),
    "recall_in_function": found["in_function"] / max(1, tot["in_function"]),
    "recall_module_level": found["module_level"] / max(1, tot["module_level"]),
    "pairs_scip": len(scip_pairs), "pairs_found": pair_found, "pair_recall": pair_found / max(1, len(scip_pairs)),
    "precision": res["correct"] / max(1, judged), "judged": judged, "wrong": res["wrong"], "unverified": res["unverified"],
}
print(json.dumps(out, indent=1))
if a.out:
    Path(a.out).write_text(json.dumps(out, indent=1))
