"""Ground truth for Rust call edges from rust-analyzer's LSIF export.

usage: oracle_rust.py <repo> <out.json>
For every call expression (path call, method call, tuple-struct constructor) the callee name's definition is read from
rust-analyzer's resolved LSIF graph. Targets outside the repo are dropped.
"""
import json, subprocess, sys
from pathlib import Path
from urllib.parse import unquote, urlparse

import tree_sitter_rust as tsr
from tree_sitter import Language, Parser

repo = Path(sys.argv[1]).resolve()
out_path = sys.argv[2]
lsif = subprocess.run(["rust-analyzer", "lsif", str(repo)], capture_output=True, text=True, cwd=repo).stdout
docs, ranges, nxt, defres, items = {}, {}, {}, {}, {}
doc_ranges = {}
for line in lsif.splitlines():
    try:
        d = json.loads(line)
    except json.JSONDecodeError:
        continue
    t, lab = d.get("type"), d.get("label")
    if t == "vertex" and lab == "document":
        docs[d["id"]] = Path(unquote(urlparse(d["uri"]).path))
    elif t == "vertex" and lab == "range":
        ranges[d["id"]] = (d["start"]["line"], d["start"]["character"], d["end"]["line"], d["end"]["character"])
    elif t == "edge" and lab == "next":
        nxt[d["outV"]] = d["inV"]
    elif t == "edge" and lab == "textDocument/definition":
        defres[d["outV"]] = d["inV"]
    elif t == "edge" and lab == "item":
        items.setdefault(d["outV"], []).append((d.get("document"), d["inVs"]))
    elif t == "edge" and lab == "contains":
        doc_ranges.setdefault(d["outV"], []).extend(d["inVs"])
range_doc = {r: docs[doc] for doc, rs in doc_ranges.items() if doc in docs for r in rs}
by_pos = {}  # (file, line, col) -> range id
for r, f in range_doc.items():
    s = ranges[r]
    by_pos[(f, s[0], s[1])] = r

def targets_of(r):
    rs = nxt.get(r)
    seen = 0
    while rs is not None and rs not in defres and seen < 4:
        rs = nxt.get(rs); seen += 1
    dr = defres.get(rs)
    out = []
    for doc, inv in items.get(dr, []):
        for rid in inv:
            if rid in ranges and doc in docs:
                out.append((docs[doc], ranges[rid][0] + 1))
    return out

parser = Parser(Language(tsr.language()))
results = []
for f in sorted(repo.rglob("*.rs")):
    if "target" in f.relative_to(repo).parts or ".git" in f.parts:
        continue
    src = f.read_bytes()
    root = parser.parse(src).root_node
    rel = str(f.relative_to(repo))
    stack = [root]
    while stack:
        n = stack.pop()
        stack.extend(n.children)
        if n.type != "call_expression":
            continue
        fn = n.child_by_field_name("function")
        while fn is not None and fn.type in ("generic_function", "parenthesized_expression"):
            fn = fn.child_by_field_name("function") or (fn.named_children[0] if fn.named_children else None)
        if fn is None:
            continue
        if fn.type == "identifier":
            name = fn
        elif fn.type == "field_expression":
            name = fn.child_by_field_name("field")
        elif fn.type == "scoped_identifier":
            name = fn.child_by_field_name("name")
        else:
            continue
        if name is None:
            continue
        pos = (f, name.start_point[0], name.start_point[1])
        r = by_pos.get(pos)
        tg = []
        if r is not None:
            for tf, tl in targets_of(r):
                try:
                    trel = str(tf.relative_to(repo))
                except ValueError:
                    continue
                if "target" in Path(trel).parts or "/.cargo/" in str(tf):
                    continue
                tg.append([trel, tl, "function"])
        results.append({"file": rel, "line": name.start_point[0] + 1, "col": name.start_point[1], "targets": tg})
json.dump(results, open(out_path, "w"))
print(len(results), "call sites;", sum(1 for x in results if x["targets"]), "resolve in-repo")
