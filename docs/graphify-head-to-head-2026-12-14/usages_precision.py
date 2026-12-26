"""Homonym precision benchmark for `aletheore usages`, scored against a SCIP index (same truth as score_scip.py).

For N names defined in two or more project files, and for every such definition, compare four answers by (path, line):
  old            what `usages <name>` returned before the rebuild: every whole-word text hit (same list for each definition)
  new_resolved   the resolved calls for `usages <file>:<name>` (the call graph's answer for that one definition)
  new_refs       resolved calls plus the references the index resolved to that definition (only with reference edges)
  new_all        resolved calls, references and the labelled textual remainder of the same command
  graphify       Graphify's `calls` edges into that definition (when a graph.json is given)
Truth for a definition is its SCIP references (all, and call-shaped only). Scoring is exact on the line and also with a
+-2 line tolerance. Edges must come from master's engine: pass a call-graph section built with exact edges off
(gate_frozen_edges.py does that), never one that contains `exact` edges, because those come from the same index as the truth.

    python usages_precision.py --repo R --scip R.scip --project fastapi --callgraph cg.json --graphify graph.json \
        --pb2-dir <dir with scip_pb2.py> --n 30 --out results.json
"""
import argparse
import collections
import json
import os
import random
import re
import statistics
import sys
from pathlib import Path

os.environ["ALETHEORE_NO_EXACT_EDGES"] = "1"

ap = argparse.ArgumentParser()
ap.add_argument("--repo", required=True)
ap.add_argument("--scip", required=True)
ap.add_argument("--project", required=True, help="SCIP package name of the project (fastapi, erpnext)")
ap.add_argument("--callgraph", required=True, help="call graph section json from gate_frozen_edges.py")
ap.add_argument("--graphify", help="graphify-out/graph.json")
ap.add_argument("--pb2-dir", required=True)
ap.add_argument("--keep-def-lines", action="store_true",
                help="keep references on def/async def/class lines in the truth (calls in parameter defaults such as "
                     "`def f(x=Depends(g))` are real usages; score_scip.py drops them)")
ap.add_argument("--n", type=int, default=30)
ap.add_argument("--seed", type=int, default=0)
ap.add_argument("--out", required=True)
args = ap.parse_args()

sys.path.insert(0, args.pb2_dir)
import scip_pb2  # noqa: E402

import aletheore.usages as U  # noqa: E402
from aletheore.usages import UsagesError, usages_data  # noqa: E402

U.USAGES_MAX_HITS = 10**9  # score the whole answer, not the first 200 lines

repo = Path(args.repo)
PROJECT = args.project
DEF = 1

# ---------------------------------------------------------------- SCIP truth (same rules as score_scip.py)
idx = scip_pb2.Index()
idx.ParseFromString(open(args.scip, "rb").read())


def descriptor_name(sym):
    m = re.search(r"(?:`([^`]+)`|([^\s/#.()`]+))(\(\)\.|\(.*?\)\.|#|\.)$", sym)
    if not m:
        return None
    suffix = m.group(3)
    return (m.group(1) or m.group(2)), ("fn" if suffix.startswith("(") else "cls" if suffix == "#" else "term")


def package_of(sym):
    parts = sym.split(" ", 4)
    return parts[2] if len(parts) > 2 else ""


_lines = {}


def line_text(path, ln):
    if path not in _lines:
        try:
            _lines[path] = (repo / path).read_text(errors="replace").splitlines()
        except OSError:
            _lines[path] = []
    ls = _lines[path]
    return ls[ln - 1] if 0 < ln <= len(ls) else ""


defs, refs, callish = {}, [], set()
for doc in idx.documents:
    for o in doc.occurrences:
        sym = o.symbol
        if not sym or sym.startswith("local "):
            continue
        dn = descriptor_name(sym)
        if dn is None:
            continue
        line1 = o.range[0] + 1
        if o.symbol_roles & DEF:
            if package_of(sym) == PROJECT or sym not in defs:
                defs[sym] = (doc.relative_path, line1, dn[0], dn[1])
        else:
            refs.append((doc.relative_path, line1, sym))
            if len(o.range) >= 3:
                ec = o.range[2] if len(o.range) == 3 else o.range[3]
                lt = line_text(doc.relative_path, line1)
                if lt[ec:ec + 1] == "(":
                    callish.add((doc.relative_path, line1, sym))

in_repo = {s for s, (p, _, _, k) in defs.items() if k in ("fn", "cls") and package_of(s) == PROJECT}
SKIP = ("from ", "import ", "#", '"""') if args.keep_def_lines else ("from ", "import ", "#", '"""', "def ", "class ", "async def ")
truth = collections.defaultdict(set)
truth_call = collections.defaultdict(set)
for p, ln, s in refs:
    if s in in_repo and not line_text(p, ln).lstrip().startswith(SKIP):
        truth[s].add((p, ln))
for p, ln, s in callish:
    if s in in_repo and not line_text(p, ln).lstrip().startswith(SKIP):
        truth_call[s].add((p, ln))

# ---------------------------------------------------------------- Graphify predictions per (def file, name)
graphify = None
if args.graphify:
    g = json.load(open(args.graphify))
    N = {n["id"]: n for n in g["nodes"]}
    strip = lambda p: p.split("/", 1)[1] if p and "/" in p else p
    graphify = collections.defaultdict(set)
    for l in g["links"]:
        if l["relation"] != "calls" or not (l.get("source_location") or "").startswith("L"):
            continue
        t = N.get(l["target"], {})
        label = t.get("label", "")
        label = (label[:-2] if label.endswith("()") else label).lstrip(".")
        graphify[(strip(t.get("source_file") or ""), label)].add((strip(l["source_file"]), int(l["source_location"][1:])))

# ---------------------------------------------------------------- Aletheore evidence with master's call graph
evidence = json.load(open(repo / ".aletheore" / "air.json"))
evidence["repository"]["call_graph"] = json.load(open(args.callgraph))
modules = {m["path"]: m for m in evidence["repository"]["modules"] if m.get("path")}


def evidence_def(path, name, line1):
    """The evidence definition (start line) of `name` in `path` whose range holds the SCIP definition line."""
    best = None
    sy = (modules.get(path) or {}).get("symbols") or {}
    for key in ("functions", "classes"):
        for s in sy.get(key) or []:
            if s.get("name") == name and s["start_line"] <= line1 <= s["end_line"]:
                if best is None or s["start_line"] > best:
                    best = s["start_line"]
    return best


# ---------------------------------------------------------------- choose the homonyms
by_name = collections.defaultdict(list)
for s in in_repo:
    p, ln, nm, _k = defs[s]
    if p.startswith(PROJECT + "/") and not (nm.startswith("__") and nm.endswith("__")) and len(nm) >= 5:
        by_name[nm].append(s)
homonyms = sorted(n for n, ss in by_name.items() if len(ss) > 1)
chosen = sorted(random.Random(args.seed).sample(homonyms, min(args.n, len(homonyms))))  # nosec B311 - benchmark sampling, not security


def expand(lines, tol):
    return {(p, ln + d) for p, ln in lines for d in range(-tol, tol + 1)}


def score(pred, truth_set, tol):
    """(precision or None, recall or None, true positives among pred, covered truth)."""
    if tol == 0:
        tp = len(pred & truth_set)
        cov = tp
    else:
        te, pe = expand(truth_set, tol), expand(pred, tol)
        tp = sum(1 for x in pred if x in te)
        cov = sum(1 for x in truth_set if x in pe)
    return (tp / len(pred) if pred else None), (cov / len(truth_set) if truth_set else None), tp, cov


rows, errors, union_violations = [], [], []
for name in chosen:
    try:
        old = usages_data(evidence, repo, name)
    except UsagesError as exc:
        errors.append(f"{name}: {exc}")
        continue
    old_lines = {(u["path"], u["line"]) for u in old["usages"]}
    bare_union = {(x["path"], x["line"]) for g in old["groups"] for x in g["resolved"] + (g.get("references") or [])} | {
        (h["path"], h["line"]) for h in old["remainder"]["hits"]}
    if not old_lines <= bare_union:
        union_violations.append({"name": name, "lost": sorted(old_lines - bare_union)[:10]})
    for s in by_name[name]:
        path, line1, nm, _k = defs[s]
        start = evidence_def(path, nm, line1)
        if start is None:
            errors.append(f"{name}: no evidence definition for {path}:{line1}")
            continue
        try:
            data = usages_data(evidence, repo, f"{path}:{nm}")
        except UsagesError as exc:
            errors.append(f"{name} {path}: {exc}")
            continue
        grp = next((x for x in data["groups"] if x["definition"]["line"] == start), None)
        if grp is None:
            errors.append(f"{name}: group missing for {path}:{start}")
            continue
        resolved = {(x["path"], x["line"]) for x in grp["resolved"]}
        references = {(x["path"], x["line"]) for x in grp.get("references") or []}
        remainder = {(h["path"], h["line"]) for h in data["remainder"]["hits"]}
        arms = {"old": old_lines, "new_resolved": resolved}
        if grp.get("references") is not None:  # an index with reference edges (step 4)
            arms["new_refs"] = resolved | references
        arms["new_all"] = resolved | references | remainder
        if graphify is not None:
            arms["graphify"] = graphify.get((path, nm), set())
        row = {"name": nm, "def": f"{path}:{start}", "truth": len(truth[s]), "truth_call": len(truth_call[s]),
               "state": grp["call_graph"], "arms": {}}
        for arm, pred in arms.items():
            row["arms"][arm] = {"n": len(pred)}
            for tol in (0, 2):
                pr, rc, tp, cov = score(pred, truth[s], tol)
                _pr, rc_call, _t, cov_call = score(pred, truth_call[s], tol)
                row["arms"][arm][f"tol{tol}"] = {"precision": pr, "recall": rc, "recall_call": rc_call,
                                                 "tp": tp, "cov": cov, "cov_call": cov_call}
        rows.append(row)

# ---------------------------------------------------------------- aggregate
arm_names = list(rows[0]["arms"]) if rows else []


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


summary = {}
for arm in arm_names:
    summary[arm] = {}
    for tol in (0, 2):
        pre = [r["arms"][arm][f"tol{tol}"]["precision"] for r in rows]
        summary[arm][f"tol{tol}"] = {
            "median_precision": med(pre),
            "median_recall": med([r["arms"][arm][f"tol{tol}"]["recall"] for r in rows]),
            "median_recall_call": med([r["arms"][arm][f"tol{tol}"]["recall_call"] for r in rows]),
            "empty_answers": sum(1 for p in pre if p is None),
            "micro_precision": (sum(r["arms"][arm][f"tol{tol}"]["tp"] for r in rows)
                                / max(1, sum(r["arms"][arm]["n"] for r in rows))),
            "micro_recall": (sum(r["arms"][arm][f"tol{tol}"]["cov"] for r in rows) / max(1, sum(r["truth"] for r in rows))),
            "micro_recall_call": (sum(r["arms"][arm][f"tol{tol}"]["cov_call"] for r in rows)
                                  / max(1, sum(r["truth_call"] for r in rows))),
            "definitions": len(rows),
        }

# gate 2b: per definition, new_all recall must not fall below old recall (exact lines)
recall_drops = [
    {"def": r["def"], "old": r["arms"]["old"]["tol0"]["recall"], "new_all": r["arms"]["new_all"]["tol0"]["recall"]}
    for r in rows
    if r["arms"]["old"]["tol0"]["recall"] is not None
    and r["arms"]["new_all"]["tol0"]["recall"] + 1e-9 < r["arms"]["old"]["tol0"]["recall"]
]
result = {"repo": str(repo), "project": PROJECT, "names": chosen, "summary": summary, "rows": rows, "errors": errors,
          "gate_union_violations": union_violations, "gate_recall_drops_new_all_vs_old": recall_drops}
Path(args.out).write_text(json.dumps(result, indent=1))
print(f"{PROJECT}: {len(chosen)} names, {len(rows)} definitions scored, {len(errors)} skipped")
for tol in (0, 2):
    print(f" line tolerance +-{tol}")
    for arm in arm_names:
        s = summary[arm][f"tol{tol}"]
        f = lambda v: "n/a" if v is None else f"{v:.1%}"
        print(f"  {arm:13s} median precision {f(s['median_precision']):>6}  median recall {f(s['median_recall']):>6}  "
              f"call-recall {f(s['median_recall_call']):>6}  empty {s['empty_answers']}/{s['definitions']}  |  micro precision "
              f"{f(s['micro_precision']):>6}  recall {f(s['micro_recall']):>6}  call-recall {f(s['micro_recall_call']):>6}")
print(f" gate: bare-name union covers old hits: {'PASS' if not union_violations else 'FAIL ' + str(union_violations[:3])}")
print(f" gate: selector new_all recall >= old recall on every definition: "
      f"{'PASS' if not recall_drops else f'{len(recall_drops)} definitions lower (see json)'}")
