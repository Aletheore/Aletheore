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
ap.add_argument("--project", required=True, help="SCIP package name of the project; several, comma-separated, for a workspace")
ap.add_argument("--pb2-dir", required=True)
ap.add_argument("--languages", nargs="*", help="call-edge languages to build (default: python)")
ap.add_argument("--sample", type=int, default=0, help="also write N random false positives per kind for hand checks")
ap.add_argument("--misses", type=int, default=0, help="also write N random truth sites no edge covers, for hand checks")
ap.add_argument("--generic-blind", action="store_true",
                help="the indexer emits no reference for a use of a generic type or method (scip-dotnet): an edge at such a "
                     "use that the truth lacks is counted apart, not as a false positive")
ap.add_argument("--silent-columns", action="store_true",
                help="the indexer leaves many uses unrecorded (semanticdb-kotlinc: type arguments, casts, annotations, "
                     "companion receivers): a reference edge that the truth lacks, at a column where the truth records "
                     "nothing at all, is counted apart, not as a false positive")
ap.add_argument("--active-lines", help="JSON of the places each file's build reads (clang_to_scip.py --active-out): "
                                       "a prediction at another place of such a file is left unscored, as not compiled")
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


PROJECTS = set(args.project.split(","))


def package_of(sym):
    parts = sym.split(" ", 4)
    return parts[2] if len(parts) > 2 else ""


_lines = {}
_import_lines = {}
_function_terms = set()


_TS_SUFFIX = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")


def _ts_import_rows(path):
    """Lines of import statements and of export lists (`export { a, b }`, `export * from`): module plumbing, as in Python."""
    from aletheore.call_edges.typescript import _parser
    rows = set()
    try:
        root = _parser(Path(path).suffix).parse((repo / path).read_bytes()).root_node
    except OSError:
        return rows
    for top in root.children:
        if top.type == "import_statement" or (top.type == "export_statement" and top.child_by_field_name("declaration") is None
                                               and not any(c.type == "default" for c in top.children)):
            rows.update(range(top.start_point[0] + 1, top.end_point[0] + 2))
    return rows


def in_import(path, ln):
    """True when the line is part of an import statement (a parenthesised import spans several lines)."""
    if path not in _import_lines:
        rows = set()
        if path.endswith(_TS_SUFFIX):
            rows = _ts_import_rows(path)
        elif path.endswith(".py"):
            import ast
            try:
                tree = ast.parse((repo / path).read_text(errors="replace"))
            except (SyntaxError, ValueError, OSError):
                tree = None
            for node in ast.walk(tree) if tree is not None else ():
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    rows.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
        elif path.endswith(".rs"):
            # `use` declarations (a braced list spans lines), `mod x;` and `extern crate`, read from the syntax tree so a
            # line of a doc string that starts with "use" is not taken for one
            from aletheore.call_edges.rust import _PARSER
            try:
                stack = [_PARSER.parse((repo / path).read_bytes()).root_node]
            except OSError:
                stack = []
            while stack:
                n = stack.pop()
                if n.type in ("use_declaration", "extern_crate_declaration") or (n.type == "mod_item" and n.child_by_field_name("body") is None):
                    rows.update(range(n.start_point[0] + 1, n.end_point[0] + 2))
                elif n.type not in ("string_literal", "raw_string_literal", "line_comment", "block_comment"):
                    stack.extend(n.children)
        elif path.endswith(".php"):
            # `use Foo\Bar;`, `use function ...;`, grouped `use A\{B, C};` at namespace level (a trait `use` inside a class
            # body is inheritance, not an import, and stays scored)
            from aletheore.call_edges.php import _PARSER as _PHP
            try:
                stack = [_PHP.parse((repo / path).read_bytes()).root_node]
            except OSError:
                stack = []
            while stack:
                n = stack.pop()
                if n.type == "namespace_use_declaration":
                    rows.update(range(n.start_point[0] + 1, n.end_point[0] + 2))
                elif n.type in ("program", "namespace_definition", "compound_statement"):
                    stack.extend(n.children)
        elif path.endswith(".cs"):
            # `using X;`, `using static X;`, `using A = X;`, `global using X;` directives (not `using (...)` statements)
            for i, line in enumerate(line_text_all(path), 1):
                if re.match(r"\s*(global\s+)?using\s+(static\s+)?[\w.]+(\s*=\s*[\w.<>, ]+)?\s*;", line):
                    rows.add(i)
        _import_lines[path] = rows
    return ln in _import_lines[path]


def line_text_all(path):
    line_text(path, 1)
    return _lines[path]



def line_text(path, ln):
    if path not in _lines:
        try:
            _lines[path] = (repo / path).read_text(errors="replace").splitlines()
        except OSError:
            _lines[path] = []
    ls = _lines[path]
    return ls[ln - 1] if 0 < ln <= len(ls) else ""


_fn_term_lines = {}
_FN_NODES = ("arrow_function", "function_expression", "function", "generator_function")


def _ts_function_lines(path):
    """Lines where a variable or class field is given a function, read from the syntax tree alone."""
    from aletheore.call_edges.typescript import _parser
    rows = set()
    try:
        root = _parser(Path(path).suffix).parse((repo / path).read_bytes()).root_node
    except OSError:
        return rows
    stack = [root]
    while stack:
        n = stack.pop()
        if n.type in ("variable_declarator", "public_field_definition", "field_definition", "pair"):
            v = n.child_by_field_name("value")
            while v is not None and v.type in ("parenthesized_expression", "as_expression", "satisfies_expression"):
                v = v.named_children[0] if v.named_children else None
            k = n.child_by_field_name("name") or n.child_by_field_name("key")
            if v is not None and v.type in _FN_NODES and k is not None:
                rows.add((k.start_point[0] + 1, (repo / path).read_bytes()[k.start_byte:k.end_byte].decode(errors="replace")))
        stack.extend(n.children)
    return rows


def term_is_function(path, line1, sym):
    """scip-typescript names `const f = () => {}` and a class field `m = () => {}` as terms, not functions: count such a
    term as a function when the syntax tree gives it a function on its definition line."""
    if not path.endswith(_TS_SUFFIX):
        return False
    if path not in _fn_term_lines:
        _fn_term_lines[path] = _ts_function_lines(path)
    m = re.search(r"(?:`([^`]+)`|([^\s/#.()`:]+))\.$", sym)
    return m is not None and (line1, m.group(1) or m.group(2)) in _fn_term_lines[path]


def occ_line(o):
    """1-based start line of an occurrence: the packed `range` (scip-python, scip-typescript) or the typed single or
    multi-line range newer indexers write (scip-go)."""
    if o.range:
        return o.range[0] + 1
    if o.HasField("single_line_range"):
        return o.single_line_range.line + 1
    if o.HasField("multi_line_range"):
        return o.multi_line_range.start_line + 1
    return None


defs_at = {}          # (path, line) -> symbol, in-repo fn/cls definitions
refs = collections.defaultdict(set)
indexed_docs = {doc.relative_path for doc in idx.documents}
for doc in idx.documents:            # first pass: which terms are functions, before any reference to them is read
    for o in doc.occurrences:
        if occ_line(o) is None:
            continue
        if (o.symbol and o.symbol_roles & DEF and not o.symbol.startswith("local ") and package_of(o.symbol) in PROJECTS
                and descriptor_kind(o.symbol) == "term" and term_is_function(doc.relative_path, occ_line(o), o.symbol)):
            _function_terms.add(o.symbol)
occ_cols = {}      # (path, line, column) -> symbols the truth records there, for --silent-columns
for doc in idx.documents:
    for o in doc.occurrences:
        sym = o.symbol
        if args.silent_columns and occ_line(o) is not None and not (o.symbol_roles & DEF):
            col = o.range[1] if o.range else (o.single_line_range.start_character if o.HasField("single_line_range")
                                              else o.multi_line_range.start_character if o.HasField("multi_line_range") else None)
            occ_cols.setdefault((doc.relative_path, occ_line(o), col), set()).add(o.symbol)
        if occ_line(o) is None or not sym or sym.startswith("local ") or package_of(sym) not in PROJECTS:
            continue
        kind = descriptor_kind(sym)
        line1 = occ_line(o)
        if kind == "term" and sym in _function_terms:
            kind = "fn"
        if kind not in ("fn", "cls"):
            continue
        if o.symbol_roles & DEF:
            defs_at.setdefault((doc.relative_path, line1), []).append(sym)
        else:
            refs[sym].add((doc.relative_path, line1))
known = {x for v in defs_at.values() for x in v}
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
CTOR = {"__init__", "__new__", "constructor", "<init>", ".ctor"}


def class_of_ctor(dst_file, dst):
    parts = dst.split(".")
    if len(parts) >= 2 and parts[-1] in CTOR:
        return parts[-2]
    return None


# a class definition by (file, name) for constructor edges
class_line = {}
def sym_name(sym):
    m = re.search(r"(?:`([^`]+)`|([^\s/#.()`:]+))(?:\(\)\.|\(.*?\)\.|#|\.)$", sym)
    return (m.group(1) or m.group(2)) if m else None


for (p, ln), syms in defs_at.items():
    for sym in syms:
        if sym.endswith("#"):
            class_line.setdefault((p, sym_name(sym)), []).append((ln, sym))


def pick(syms, name):
    """The definition on a line whose name is the edge's target name; the only one when the line has one."""
    if len(syms) == 1:
        return syms[0]
    named = [x for x in syms if sym_name(x) == name]
    return named[0] if len(named) == 1 else None


def targets(dst_file, dst, dst_line):
    out = []
    name = re.split(r"\.|::|\\", dst)[-1]          # `Foo.bar`, `ns::Enum::NAME`, `Ns\\Cls`: the last name
    on_line = defs_at.get((dst_file, dst_line), [])
    sym = pick(on_line, name)
    if sym:
        out.append(sym)
    # scip-java puts an annotated class's definition on its annotation line and only the implicit constructor or the
    # type parameters on the name line; a reference to that class is scored against their owner class
    for x in on_line:
        m = re.match(r"(.*#)(?:`<init>`\(.*\)\.|\[[^\]]+\])$", x)
        if m and sym_name(m.group(1)) == name and m.group(1) not in out:
            out.append(m.group(1))
    if not out:
        # the same, for an annotated class with no definition at all on its name line: the nearest class definition
        # of that name on the annotation lines just above
        above = [(ln, csym) for ln, csym in class_line.get((dst_file, name), []) if 0 <= dst_line - ln <= 15]
        if above:
            out.append(max(above)[1])
    cls = class_of_ctor(dst_file, dst)
    if cls:
        for ln, csym in class_line.get((dst_file, cls), []):
            out.append(csym)
    return out


# one prediction per edge: (kind, its targets, site). A constructor edge has two candidate targets (the constructor and
# its class); it is a hit when the truth has the site for either, and counts once.
preds = []
blind = set()      # with --generic-blind: predictions at a generic use, which the truth cannot contain
silent = set()     # with --silent-columns: predictions at a column where the truth records nothing


def silent_at(syms, ts, kind):
    """The truth says nothing about this use: it records no symbol at the column, or only a member of the target
    (semanticdb records `Outer.Inner` once, at Outer's column, as Inner), or, for a type, kotlin/Array# (a
    `vararg x: T` parameter is recorded as its erased Array type, never as T)."""
    if not syms:
        return True
    return all(any(s != t and s.startswith(t) for t in ts) or (kind == "type_ref" and s == "semanticdb maven . . kotlin/Array#")
               for s in syms)


def generic_use(path, ln, col):
    return args.generic_blind and re.match(r"[A-Za-z_]\w*\s*<", line_text(path, ln)[col:]) is not None


unscorable = collections.Counter()
edges_by_kind = collections.Counter()
not_indexed = collections.Counter()   # edges whose site is in a file the SCIP index did not cover (outside its tsconfig)
not_compiled = collections.Counter()  # edges on a line the truth's build skips (an #if branch it does not compile)
compiled = json.load(open(args.active_lines)) if args.active_lines else None
if compiled is not None:
    compiled = {k: ({int(ln): set(cols) for ln, cols in v.items()} if isinstance(v, dict) else {ln: None for ln in v})
                for k, v in compiled.items()}


def skipped(path, ln, col=None):
    """True when the truth's build reads no token at this place: the line, or, when the file lists columns, the
    name's own column (a name inside the arguments of a macro that drops them is on a compiled line)."""
    if compiled is None or path not in compiled:
        return False
    cols = compiled[path].get(ln, False)
    if cols is False:
        return True
    return cols is not None and col is not None and col not in cols


for e in graph.edges:
    edges_by_kind["calls"] += 1
    if e.caller_file not in indexed_docs:
        not_indexed["calls"] += 1
        continue
    if skipped(e.caller_file, e.line, e.col):
        not_compiled["calls"] += 1
        continue
    ts = targets(e.callee_file, e.callee, e.callee_line)
    if not ts:
        unscorable["calls"] += 1
        continue
    preds.append(("calls", ts, (e.caller_file, e.line)))
    if generic_use(e.caller_file, e.line, e.col):
        blind.add(("calls", tuple(ts), (e.caller_file, e.line)))
for r in graph.refs:
    edges_by_kind[r.kind] += 1
    if r.src_file not in indexed_docs:
        not_indexed[r.kind] += 1
        continue
    if skipped(r.src_file, r.line, r.col):
        not_compiled[r.kind] += 1
        continue
    ts = targets(r.dst_file, r.dst, r.dst_line)
    if not ts:
        unscorable[r.kind] += 1
        continue
    preds.append((r.kind, ts, (r.src_file, r.line)))
    if generic_use(r.src_file, r.line, r.col):
        blind.add((r.kind, tuple(ts), (r.src_file, r.line)))
    if args.silent_columns and silent_at(occ_cols.get((r.src_file, r.line, r.col), ()), ts, r.kind):
        silent.add((r.kind, tuple(ts), (r.src_file, r.line)))
preds = sorted(set((k, tuple(ts), s) for k, ts, s in preds))
pred = collections.defaultdict(lambda: collections.defaultdict(set))   # kind -> sym -> {(path, line)} (hits only for recall)
for k, ts, s in preds:
    for sym in ts:
        if s in truth.get(sym, ()):
            pred[k][sym].add(s)

kinds = ["calls", "inherits", "type_ref", "value_ref"]
result = {"repo": str(repo), "project": args.project, "definitions": len(known),
          "truth_sites": sum(len(v) for v in truth.values()), "truth_import_lines_left_out": truth_import,
          "edges": dict(edges_by_kind), "unscorable": dict(unscorable), "site_not_indexed": dict(not_indexed),
          "site_not_compiled": dict(not_compiled),
          "ref_sites": graph.ref_sites, "ref_external": graph.ref_external, "ref_unresolved": graph.ref_unresolved,
          "kinds": {}}
fps = collections.defaultdict(list)
for k in kinds:
    tp = n = nb = ns = 0
    for kk, ts, site in preds:
        if kk != k:
            continue
        hit = any(site in truth.get(sym, ()) for sym in ts)
        if not hit and (kk, ts, site) in blind:
            nb += 1
            fps["generic:" + k].append((ts[0], site))
            continue
        if not hit and (kk, ts, site) in silent:
            ns += 1
            fps["silent:" + k].append((ts[0], site))
            continue
        n += 1
        if hit:
            tp += 1
        else:
            fps[k].append((ts[0], site))
    result["kinds"][k] = {"scored_edges": n, "true": tp, "precision": tp / n if n else None, "generic_uses_not_in_truth": nb,
                         "truth_silent_at_column": ns}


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
    rnd = random.Random(0)  # nosec B311 - benchmark sampling, not security
    result["false_positive_samples"] = {k: [{"target": s, "site": f"{p}:{ln}", "text": line_text(p, ln).strip()[:160]}
                                            for s, (p, ln) in rnd.sample(v, min(args.sample, len(v)))] for k, v in fps.items()}
if args.misses:
    import random
    got_all = collections.defaultdict(set)
    for k in allk:
        for sym, sites in pred[k].items():
            got_all[sym] |= sites
    missed = sorted((sym, p, ln) for sym, t in truth.items() for (p, ln) in t if (p, ln) not in got_all.get(sym, ()))
    rnd = random.Random(1)  # nosec B311 - benchmark sampling, not security
    result["miss_samples"] = [{"target": s_, "site": f"{p}:{ln}", "text": line_text(p, ln).strip()[:160]}
                              for s_, p, ln in rnd.sample(missed, min(args.misses, len(missed)))]
    result["missed_total"] = len(missed)
unsc = collections.defaultdict(list)
for e in list(graph.refs):
    if e.src_file in indexed_docs and not targets(e.dst_file, e.dst, e.dst_line):
        unsc[e.kind].append(f"{e.dst_file}:{e.dst_line} {e.dst}")
for e in graph.edges:
    if e.caller_file in indexed_docs and not targets(e.callee_file, e.callee, e.callee_line):
        unsc["calls"].append(f"{e.callee_file}:{e.callee_line} {e.callee}")
result["unscorable_targets"] = {k: collections.Counter(v).most_common(15) for k, v in unsc.items()}
Path(args.out).write_text(json.dumps(result, indent=1))
f = lambda v: "n/a" if v is None else f"{v:.1%}"
print(f"{args.project}: {len(known)} definitions, {total} reference lines in the truth ({truth_import} import lines left out)")
for k in kinds:
    r = result["kinds"][k]
    print(f"  {k:9s} edges {edges_by_kind[k]:>7}  scored {r['scored_edges']:>7}  precision {f(r['precision']):>6}  unscorable {unscorable[k]}  site not indexed {not_indexed[k]}"
          + (f"  not compiled {not_compiled[k]}" if compiled is not None else "")
          + (f"  generic uses not in the truth {r['generic_uses_not_in_truth']}" if args.generic_blind else "")
          + (f"  truth silent at the column {r['truth_silent_at_column']}" if args.silent_columns else ""))
print(f"  calls only           precision {f(result['calls_only']['precision'])}  recall {f(result['calls_only']['recall'])}")
print(f"  calls and references precision {f(result['calls_and_references']['precision'])}  recall {f(result['calls_and_references']['recall'])}")
print(f"  reference sites {graph.ref_sites}: external {graph.ref_external}, unresolved {graph.ref_unresolved}")
