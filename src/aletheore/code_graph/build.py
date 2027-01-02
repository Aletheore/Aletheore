"""Rows of the code graph from a scan's symbols and its (uncapped) call graph."""
from __future__ import annotations

import hashlib
from collections import defaultdict

from aletheore.call_edges.model import CallGraph
from aletheore.usage_edges import pick_definition, qualified_parts

from .facts import extract, whole_sections
from .model import CodeGraphRows, EdgeRow, FactRow, SymbolRow

MODULE = "<module>"
_RANK = {"function": 0, "class": 1}


def _holding(cands, line: int, name: str) -> dict | None:
    """The innermost definition named `name` whose range holds `line`. `cands` is a path's definitions or its name index."""
    if isinstance(cands, dict):
        cands = cands.get(name, ())
    hit = [c for c in cands if c["start"] <= line <= c["end"] and c["name"] == name]
    return max(hit, key=lambda c: c["start"]) if hit else None


def _target(by_file: dict[str, list[dict]], path: str, callee: str, callee_line: int, by_name=None) -> dict | None:
    parts = qualified_parts(callee)
    last = parts[-1] if parts else ""
    named = ((by_name or {}).get(path) or {}).get(last, []) if by_name is not None else [c for c in (by_file.get(path) or []) if c["name"] == last]
    if callee_line:
        return _holding(named, callee_line, last)
    return pick_definition(named, 0)


def _innermost(items: list[dict], line: int) -> dict | None:
    hit = [d for d in items if d["start"] <= line <= d["end"]]
    return max(hit, key=lambda d: (d["start"], -d["end"])) if hit else None


def build_rows(modules: list[dict], graph: CallGraph, sections: dict[str, dict] | None = None) -> CodeGraphRows:
    defs: dict[str, list[dict]] = {}
    langs: dict[str, str] = {}
    for m in modules:
        path = m["path"]
        langs[path] = m.get("language") or ""
        sy = m.get("symbols") or {}
        items = [dict(name=f["name"], start=f["start_line"], end=f["end_line"], kind="function", public=f.get("is_public", True))
                 for f in sy.get("functions", [])]
        items += [dict(name=c["name"], start=c["start_line"], end=c["end_line"], kind="class", public=c.get("is_public", True))
                  for c in sy.get("classes", [])]
        items.sort(key=lambda d: (d["start"], -d["end"], d["name"]))
        defs[path] = items

    by_name: dict[str, dict[str, list[dict]]] = {}
    for path, items in defs.items():
        idx: dict[str, list[dict]] = defaultdict(list)
        for d in items:
            idx[d["name"]].append(d)
        by_name[path] = idx
    edges = sorted(graph.edges, key=lambda e: (e.caller_file, e.line, e.col, e.callee_file, e.callee_line, e.callee))
    # qualified names: the enclosing class's range, else the qualifier the edges into a receiver method carry (Go, Rust)
    for path, items in defs.items():
        classes = [d for d in items if d["kind"] == "class"]
        for d in items:
            enclosing = [
                c for c in classes
                if c is not d and c["start"] <= d["start"] and d["end"] <= c["end"]
                and (d["kind"] != "class" or (c["start"], c["end"]) != (d["start"], d["end"]))
            ]
            parent = max(enclosing, key=lambda c: (c["start"], -c["end"])) if enclosing else None
            d["qual"] = f"{parent.get('qual') or parent['name']}.{d['name']}" if parent else None
            d["idq"] = d["qual"]
    for e in edges:
        t = _target(defs, e.callee_file, e.callee, e.callee_line, by_name)
        parts = qualified_parts(e.callee)
        if t is not None and not t.get("qual") and len(parts) >= 2 and parts[-1] == t["name"]:
            t["qual"] = ".".join(parts)
    rows = CodeGraphRows()
    for path, items in defs.items():
        seen: set[str] = set()
        for d in items:
            qual = d.get("qual") or d["name"]
            # the id never depends on edges (a receiver method's qualifier comes from its callers), so it is stable
            sid = f"{path}::{d.get('idq') or d['name']}"
            if sid in seen:
                base, n = f"{sid}@{d['start']}", 1
                sid = base
                while sid in seen:
                    n += 1
                    sid = f"{base}#{n}"
            seen.add(sid)
            d["id"], d["qualname"] = sid, qual
            rows.symbols.append(SymbolRow(sid, path, d["name"], qual, d["kind"], d["start"], d["end"], bool(d["public"])))
    module_files: set[str] = set()
    out_edges: list[EdgeRow] = []
    for e in edges:
        if e.caller == MODULE:
            src = f"{e.caller_file}::{MODULE}"
            module_files.add(e.caller_file)
        else:
            cl = qualified_parts(e.caller)
            c = _holding(by_name.get(e.caller_file) or {}, e.line, cl[-1] if cl else "")
            src = c["id"] if c else f"{e.caller_file}::{e.caller}"
        t = _target(defs, e.callee_file, e.callee, e.callee_line, by_name)
        out_edges.append(EdgeRow(src, t["id"] if t else None, e.callee_file, e.callee, "calls", e.confidence, e.line, e.col,
                                 e.caller, e.callee_line))
    # references (inherits, type_ref, value_ref): same source and target mapping as calls, kept apart by kind
    refs = sorted(getattr(graph, "refs", ()) or (), key=lambda r: (r.src_file, r.line, r.col, r.kind, r.dst_file, r.dst_line, r.dst, r.src))
    for r in refs:
        if r.src == MODULE:
            src = f"{r.src_file}::{MODULE}"
            module_files.add(r.src_file)
        else:
            cl = qualified_parts(r.src)
            c = _holding(by_name.get(r.src_file) or {}, r.line, cl[-1] if cl else "")
            src = c["id"] if c else f"{r.src_file}::{r.src}"
        t = _target(defs, r.dst_file, r.dst, r.dst_line, by_name)
        out_edges.append(EdgeRow(src, t["id"] if t else None, r.dst_file, r.dst, r.kind, r.confidence, r.line, r.col,
                                 r.src, r.dst_line))
    by_kind: dict[str, int] = defaultdict(int)
    for r in refs:
        by_kind[r.kind] += 1
    rows.ref_summary = {"total": len(refs), "by_kind": dict(sorted(by_kind.items())),
                        "sites": getattr(graph, "ref_sites", 0), "external": getattr(graph, "ref_external", 0),
                        "unresolved": getattr(graph, "ref_unresolved", 0),
                        "by_language": dict(sorted((getattr(graph, "refs_by_language", None) or {}).items()))}
    for path in sorted(module_files):
        rows.symbols.append(SymbolRow(f"{path}::{MODULE}", path, MODULE, MODULE, "module", 1, 1, False))
    # file-to-file import edges: the file's own path is its node id, the column keeps the order of the import statements
    for m in modules:
        for ordinal, target in enumerate(m.get("imports") or []):
            out_edges.append(EdgeRow(m["path"], target, target, "", "imports", "resolved", 0, ordinal))
    rows.edges = out_edges
    rows.facts_provided = sections is not None
    if sections:
        rows.whole = whole_sections(sections)
        extracted, rows.fact_summaries = extract(sections)
        for fact, _field in extracted:
            within = _innermost(defs.get(fact.path) or [], fact.line) if fact.line else None
            rows.facts.append(FactRow(fact.path, fact.kind, fact.ordinal, fact.line, fact.name, within["id"] if within else None, fact.data))
    # a file's fingerprint covers its symbols and the edges that start in it
    sym_by: dict[str, list[str]] = defaultdict(list)
    for s in rows.symbols:
        sym_by[s.path].append(f"{s.id}|{s.qualname}|{s.kind}|{s.start_line}|{s.end_line}|{int(s.is_public)}")
    edge_by: dict[str, list[str]] = defaultdict(list)
    for e in out_edges:
        row = f"{e.src_id}|{e.dst_id}|{e.dst_path}|{e.dst_name}|{e.confidence}|{e.line}|{e.col}|{e.src_name}|{e.dst_line}"
        # the kind joins the string only for references, so a file without any keeps the fingerprint it had before
        edge_by[e.src_id.split("::", 1)[0]].append(row if e.kind in ("calls", "imports") else f"{row}|{e.kind}")
    fact_by: dict[str, list[str]] = defaultdict(list)
    for f in rows.facts:
        fact_by[f.path].append(f"{f.kind}|{f.ordinal}|{f.line}|{f.name}|{f.symbol_id}|{f.data}")
    for path in set(langs) | set(sym_by) | set(edge_by) | set(fact_by):
        # "<symbols and edges>:<facts>" so a refresh that carries no facts can still tell whether the code itself changed
        h = (hashlib.sha256("\n".join(sorted(sym_by[path]) + ["--"] + sorted(edge_by[path])).encode()).hexdigest()
             + ":" + hashlib.sha256("\n".join(sorted(fact_by[path])).encode()).hexdigest())
        rows.files[path] = (langs.get(path, ""), h)
    return rows
