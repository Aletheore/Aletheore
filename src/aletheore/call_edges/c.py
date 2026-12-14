"""C call-edge extraction. C links by name: a call resolves to a static function in the same file (or an included header),
otherwise to the single non-static definition in the repo. Function-like macros, function pointers and ambiguous names
are left unresolved."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
import posixpath
import re as _re
from pathlib import Path

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .model import CallEdge, CallGraph, blank_decoration_macros, decoration_macros, parse_with_conditional_repair, source_files, type_parameter_macros

_PARSER = Parser(_g.C_LANGUAGE)


def _t(src: bytes, n: Node) -> str:
    return src[n.start_byte:n.end_byte].decode(errors="ignore")


@dataclass
class _Def:
    name: str
    rel: str
    line: int
    static: bool
    node: Node
    conditional: bool = False


@dataclass
class _File:
    rel: str
    src: bytes
    root: Node
    includes: list[str] = field(default_factory=list)
    defs: list[_Def] = field(default_factory=list)


def _declarator_name(src: bytes, d: Node | None):
    while d is not None:
        if d.type == "identifier":
            return d
        if d.type == "function_declarator":
            inner = d.child_by_field_name("declarator")
            if inner is not None and inner.type == "parenthesized_declarator":
                inner = inner.named_children[0] if inner.named_children else None
            d = inner
        elif d.type in ("pointer_declarator", "parenthesized_declarator", "array_declarator"):
            d = d.child_by_field_name("declarator") or (d.named_children[-1] if d.named_children else None)
        else:
            return None
    return None


def extract_c(repo: Path, graph: CallGraph) -> None:
    files: dict[str, _File] = {}
    macros: set[str] = set()
    macro_bodies: dict[str, tuple[set[str], str]] = {}   # function-like macro -> (parameter names, body)
    sources = []
    for path in source_files(repo, {".c", ".h"}):
        try:
            sources.append((path, path.read_bytes()))
        except OSError:
            continue
    decor = decoration_macros(src for _, src in sources)
    type_macros = type_parameter_macros(src for _, src in sources)
    for path, src in sources:
        src, root = parse_with_conditional_repair(_PARSER, blank_decoration_macros(src, decor), type_macros)
        rel = path.relative_to(repo).as_posix()
        f = _File(rel, src, root)
        files[rel] = f
        stack = [(c, False) for c in root.children]
        while stack:
            n, cond = stack.pop()
            if n.type == "preproc_include":
                p = n.child_by_field_name("path")
                if p is not None and p.type == "string_literal":
                    f.includes.append(_t(src, p).strip('"'))
            elif n.type == "preproc_function_def":
                nm = n.child_by_field_name("name")
                if nm is not None:
                    macros.add(_t(src, nm))
                    val = n.child_by_field_name("value")
                    prm = n.child_by_field_name("parameters")
                    if val is not None and _t(src, nm) not in macro_bodies:
                        pnames = {_t(src, p) for p in (prm.named_children if prm is not None else [])}
                        macro_bodies[_t(src, nm)] = (pnames, _t(src, val))
            elif n.type in ("preproc_if", "preproc_ifdef", "preproc_else", "preproc_elif", "linkage_specification", "declaration_list"):
                stack.extend((c, cond or n.type.startswith("preproc")) for c in n.children)
            elif n.type == "function_definition":
                nm = _declarator_name(src, n.child_by_field_name("declarator"))
                if nm is not None:
                    static = any(c.type == "storage_class_specifier" and _t(src, c) == "static" for c in n.children)
                    f.defs.append(_Def(_t(src, nm), rel, nm.start_point[0] + 1, static, n, cond))
    by_name: dict[str, list[_Def]] = {}
    for f in files.values():
        for d in f.defs:
            by_name.setdefault(d.name, []).append(d)
    # include closure: quote includes resolved against the including file's directory, then by repo-wide basename
    by_base: dict[str, list[str]] = {}
    for rel in files:
        by_base.setdefault(posixpath.basename(rel), []).append(rel)

    direct_cache: dict[str, list[str]] = {}

    def direct_includes(rel: str) -> list[str]:
        if rel not in direct_cache:
            resolved: list[str] = []
            for inc in files[rel].includes:
                cand = posixpath.normpath(posixpath.join(posixpath.dirname(rel), inc))
                target = None
                if cand in files:
                    target = cand
                else:
                    options = [r for r in by_base.get(posixpath.basename(inc), []) if r.endswith(inc)]
                    if len(options) == 1:
                        target = options[0]
                if target:
                    resolved.append(target)
            direct_cache[rel] = resolved
        return direct_cache[rel]

    closure_cache: dict[str, set[str]] = {}

    def includes_of(rel: str) -> set[str]:
        """Files reachable through quote includes, up to 6 levels deep. A breadth-first walk with its own visited
        set, so an include cycle (a.h and b.h include each other) cannot leave a half-built set in the cache."""
        if rel in closure_cache:
            return closure_cache[rel]
        seen: set[str] = set()
        frontier = [rel]
        for _ in range(6):
            nxt = []
            for cur in frontier:
                for target in direct_includes(cur):
                    if target not in seen:
                        seen.add(target)
                        nxt.append(target)
            frontier = nxt
            if not frontier:
                break
        closure_cache[rel] = seen
        return seen

    def _pick(name: str, rel: str):
        cands = by_name.get(name, [])
        if not cands or any(c.conditional for c in cands):
            return None
        inc = includes_of(rel) | {rel}
        statics = [c for c in cands if c.static and c.rel in inc]
        if len(statics) == 1:
            return statics[0]
        if not statics:
            globals_ = [c for c in cands if not c.static]
            if len(globals_) == 1:
                return globals_[0]
        return None

    for f in files.values():
        for d in f.defs:
            body = d.node.child_by_field_name("body")
            if body is None:
                continue
            locals_ = _local_names(f.src, d.node)
            stack = [body]
            while stack:
                n = stack.pop()
                stack.extend(n.children)
                if n.type != "call_expression":
                    continue
                fn = n.child_by_field_name("function")
                if fn is None:
                    continue
                graph.call_sites += 1
                if fn.type != "identifier":
                    graph.unresolved += 1
                    continue
                name = _t(f.src, fn)
                if name in macros and name not in locals_ and name in macro_bodies:
                    # The call is a macro: the functions its body calls are what runs here.
                    hit = False
                    for callee in _macro_callees(name, macro_bodies, 0, set()):
                        pick = _pick(callee, f.rel)
                        if pick is not None:
                            graph.add(CallEdge(f.rel, d.name, fn.start_point[0] + 1, pick.rel, pick.name, "inferred", pick.line, fn.start_point[1]))
                            hit = True
                    if not hit:
                        graph.unresolved += 1
                    continue
                if name in locals_ or name in macros:
                    graph.unresolved += 1
                    continue
                cands = by_name.get(name, [])
                if not cands:
                    graph.miss(True)
                    continue
                inc = includes_of(f.rel) | {f.rel}
                statics = [c for c in cands if c.static and c.rel in inc]
                pick = None
                if any(c.conditional for c in cands):
                    graph.unresolved += 1  # defined under #if/#ifdef: which definition is live is not static
                    continue
                if len(statics) == 1:
                    pick = statics[0]
                elif not statics:
                    globals_ = [c for c in cands if not c.static]
                    if len(globals_) == 1:
                        pick = globals_[0]
                if pick is None:
                    graph.unresolved += 1
                    continue
                graph.add(CallEdge(f.rel, d.name, fn.start_point[0] + 1, pick.rel, pick.name, "resolved", pick.line, fn.start_point[1]))


_CALL_IN_BODY = _re.compile(r"\b([A-Za-z_]\w*)\s*\(")
_KEYWORDS = {"if", "while", "for", "switch", "return", "sizeof", "defined", "typeof", "__typeof__", "case"}


def _macro_callees(name: str, bodies, depth: int, seen: set) -> list[str]:
    """Names called inside a function-like macro's body, looking through macros it uses (a few levels)."""
    if depth > 3 or name in seen:
        return []
    seen.add(name)
    params, body = bodies[name]
    out: list[str] = []
    for m in _CALL_IN_BODY.finditer(body):
        callee = m.group(1)
        if callee in params or callee in _KEYWORDS:
            continue
        if callee in bodies:
            out.extend(_macro_callees(callee, bodies, depth + 1, seen))
        else:
            out.append(callee)
    return list(dict.fromkeys(out))


def _local_names(src: bytes, fn: Node) -> set[str]:
    """Parameters and locals: a call through one of these is a function-pointer call, not a named function."""
    names: set[str] = set()
    stack = [fn]
    while stack:
        n = stack.pop()
        if n.type == "parameter_declaration":
            nm = _declarator_name(src, n.child_by_field_name("declarator"))
            if nm is not None:
                names.add(_t(src, nm))
        elif n.type == "declaration":
            for c in n.children_by_field_name("declarator"):
                nm = _declarator_name(src, c.child_by_field_name("declarator") if c.type == "init_declarator" else c)
                if nm is not None:
                    names.add(_t(src, nm))
        stack.extend(n.children)
    return names
