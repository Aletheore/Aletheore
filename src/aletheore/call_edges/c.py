"""C call-edge extraction. C links by name: a call resolves to a static function in the same file (or an included header),
otherwise to the single non-static definition in the repo. Function-like macros, function pointers and ambiguous names
are left unresolved."""
from __future__ import annotations

import bisect

import re
from dataclasses import dataclass, field
import posixpath
import re as _re
from pathlib import Path

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .model import CallEdge, CallGraph, RefEdge, blank_decoration_macros, decoration_macros, parse_with_conditional_repair, source_files, type_parameter_macros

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
    # name -> (offset, is it now an alias for another name), for each #define and #undef
    renamed: dict[str, list[tuple[int, bool]]] = field(default_factory=dict)
    objects: set[str] = field(default_factory=set)   # file-scope variables, function pointers included
    orig: bytes = b""          # the file as written (decorations blanked) when the parsed reading blanked more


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
        pre = blank_decoration_macros(src, decor)
        src, root = parse_with_conditional_repair(_PARSER, pre, type_macros)
        rel = path.relative_to(repo).as_posix()
        f = _File(rel, src, root, orig=pre if pre != src else b"")
        files[rel] = f
        defined_at: dict[str, int] = {}   # macro -> byte offset of its first #define
        for m in _DEFINE_LINE.finditer(src):
            defined_at.setdefault(m.group(1).decode(errors="ignore"), m.start())
        for m in _ALIAS_LINE.finditer(src):   # `#define helper other` and `#undef helper`, in source order
            f.renamed.setdefault(m.group(2).decode(errors="ignore"), []).append(
                (m.start(), m.group(1) == b"define" and m.group(3) is not None))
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
            elif n.type in ("preproc_if", "preproc_ifdef", "preproc_else", "preproc_elif", "preproc_elifdef",
                            "linkage_specification", "declaration_list"):
                inside = cond or (n.type.startswith("preproc") and not _is_include_guard(src, n, defined_at))
                children = n.children
                test = n.child_by_field_name("condition")
                if test is not None and _t(src, test).strip() == "0":   # `#if 0`: only the other branches compile
                    children = [c for c in children if c.type in ("preproc_else", "preproc_elif", "preproc_elifdef")]
                stack.extend((c, inside) for c in children)
            elif n.type == "declaration":
                f.objects.update(_object_names(src, n))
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
                parenthesised = fn.type == "parenthesized_expression" and len(fn.named_children) == 1
                if parenthesised:
                    fn = fn.named_children[0]   # `(name)(x)`, written to stop a macro of that name expanding
                if fn.type != "identifier":
                    graph.unresolved += 1
                    continue
                name = _t(f.src, fn)
                visible = [files[r] for r in includes_of(f.rel) | {f.rel}]
                aliased = any(_aliased(v, name, fn.start_byte if v is f else None) for v in visible)
                expands = not parenthesised and name in macro_bodies
                if aliased or (not expands and any(name in v.objects for v in visible)):
                    graph.unresolved += 1  # through a file-scope function pointer, or a macro naming something else
                    continue
                if not parenthesised and name in macros and name not in locals_ and name in macro_bodies:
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
                if name in locals_ or (name in macros and not parenthesised):
                    graph.unresolved += 1
                    continue
                cands = by_name.get(name, [])
                if not cands:
                    graph.miss(True)
                    continue
                inc = includes_of(f.rel) | {f.rel}
                statics = [c for c in cands if c.static and c.rel in inc]
                pick = None
                if len(cands) > 1 and any(c.conditional for c in cands):
                    graph.unresolved += 1  # defined under #if/#ifdef: which definition is live is not static
                    continue
                if len(statics) == 1:
                    pick = statics[0]
                elif not statics:
                    globals_ = [c for c in cands if not c.static]
                    if len(globals_) == 1:
                        pick = globals_[0]
                if pick is not None and pick.rel == f.rel and _exclusive(n, pick.node):
                    pick = None   # the two sit in different arms of one #if: never compiled together
                if pick is None:
                    graph.unresolved += 1
                    continue
                # the one definition, but compiled only under a condition: the edge is likely, not certain
                confidence = "inferred" if pick.conditional else "resolved"
                graph.add(CallEdge(f.rel, d.name, fn.start_point[0] + 1, pick.rel, pick.name, confidence, pick.line, fn.start_point[1]))

    _CRefs(files, by_name, direct_includes, includes_of, graph).run()


_ALIAS_LINE = _re.compile(
    rb"^[ \t]*#[ \t]*(define|undef)[ \t]+([A-Za-z_]\w*)(?![\w(])(?:[ \t]+([A-Za-z_]\w*)[ \t\r]*$)?", _re.M)
_DEFINE_LINE = _re.compile(rb"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)", _re.M)


def _is_include_guard(src: bytes, n: Node, defined_at: dict[str, int]) -> bool:
    """`#ifndef NAME` followed at once by `#define NAME`, with no `#else`: it wraps a header, it selects nothing."""
    name = n.child_by_field_name("name")
    if n.type != "preproc_ifdef" or name is None or not n.children or n.children[0].type != "#ifndef":
        return False
    if any(c.type in ("preproc_else", "preproc_elif", "preproc_elifdef") for c in n.children):
        return False
    if defined_at.get(_t(src, name), n.start_byte) < n.start_byte:
        return False   # already defined here, so the block is disabled, not guarded
    first = next((c for c in n.named_children if c != name and c.type != "comment"), None)
    defined = first.child_by_field_name("name") if first is not None and first.type == "preproc_def" else None
    return defined is not None and _t(src, defined) == _t(src, name)


def _declares_function(pointer: Node) -> bool:
    """`*name(void)` inside parentheses: the operator nearest the name is a call, so name is a function."""
    d = pointer
    while d is not None and d.type == "pointer_declarator":
        d = d.child_by_field_name("declarator")
    return d is not None and d.type == "function_declarator"


def _object_names(src: bytes, decl: Node) -> set[str]:
    """Variables a file-scope declaration introduces. A prototype is not one; a function pointer is."""
    names: set[str] = set()
    for d in decl.children_by_field_name("declarator"):
        inner, is_object = d, True
        if d.type == "init_declarator":
            inner = d.child_by_field_name("declarator")
        else:
            node = d
            while node is not None and node.type == "pointer_declarator":
                node = node.child_by_field_name("declarator")
            if node is not None and node.type == "function_declarator":
                target = node.child_by_field_name("declarator")
                is_object = (target is not None and target.type == "parenthesized_declarator"
                             and any(c.type == "pointer_declarator" and not _declares_function(c)
                                     for c in target.named_children))
        nm = _declarator_name(src, inner) if is_object else None
        if nm is not None:
            names.add(_t(src, nm))
    return names


_CALL_IN_BODY = _re.compile(r"\b([A-Za-z_]\w*)\s*\(")
_KEYWORDS = {"if", "while", "for", "switch", "return", "sizeof", "defined", "typeof", "__typeof__", "case"}


def _aliased(f: _File, name: str, at: int | None) -> bool:
    """Is `name` an alias macro at byte `at` of `f` (`None`: once the file has been included)?"""
    state = False
    for offset, alias in f.renamed.get(name, []):
        if at is not None and offset >= at:
            break
        state = alias
    return state


def _arms(n: Node) -> dict[int, int]:
    """#if chain (its start byte) -> the arm of it that holds `n`."""
    arms: dict[int, int] = {}
    while n.parent is not None:
        parent = n.parent
        is_next_arm = n.type in ("preproc_else", "preproc_elif", "preproc_elifdef")
        if parent.type.startswith(("preproc_if", "preproc_el")) and not is_next_arm:
            root = parent
            while root.parent is not None and root.type in ("preproc_else", "preproc_elif", "preproc_elifdef"):
                root = root.parent
            arms[root.start_byte] = parent.start_byte
        n = parent
    return arms


def _exclusive(a: Node, b: Node) -> bool:
    theirs = _arms(b)
    return any(theirs.get(chain, arm) != arm for chain, arm in _arms(a).items())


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


# ---------- references ----------
# A typedef, struct, union or enum named in a declaration, a cast, a sizeof or a field (type_ref); an enumerator or a
# function named as a value, not called (value_ref). C has no inheritance. A name is looked for among the definitions the
# file can see: its own, those in the headers it includes, those in what includes it (a header or an included `.c`
# relies on its includer's earlier includes); failing that, the one definition of that name in the repo. Macros are
# read for the same names in their bodies, at the place the macro is used, as the compiler sees them after expansion;
# a call written in a macro body stays the call graph's.
_TAG_SPEC = {"struct_specifier": "struct", "union_specifier": "union", "enum_specifier": "enum"}
_DECLARATOR_PARENTS = {"function_declarator", "pointer_declarator", "array_declarator", "init_declarator",
                       "parenthesized_declarator", "attributed_declarator"}
_IDENT = _re.compile(r"\b[A-Za-z_]\w*\b")


@dataclass
class _TDef:
    name: str
    kind: str          # "struct" | "union" | "enum" | "typedef" | "enumerator"
    rel: str
    line: int
    qual: str


class _CRefs:
    def __init__(self, files, fns_by_name, direct_includes, includes_of, graph):
        self.files, self.fns, self.graph = files, fns_by_name, graph
        self.direct_includes, self.includes_of = direct_includes, includes_of
        self.tags: dict[str, list[_TDef]] = {}        # struct/union/enum tag
        self.ordinary: dict[str, list[_TDef]] = {}    # typedef names and enumerators (one namespace with functions)
        self.macros: dict[str, tuple[set[str] | None, str]] = {}   # every macro: (parameters or None, body)
        self.includers: dict[str, set[str]] = {}
        self._visible: dict[str, set[str]] = {}
        self.seen: set = set()
        self._holders: dict = {}

    # -- index --
    def index(self) -> None:
        for f in self.files.values():
            for inc in self.direct_includes(f.rel):
                self.includers.setdefault(inc, set()).add(f.rel)
            # what the file defines as written: a reading that blanked an #else branch would lose its definitions
            src = f.orig or f.src
            stack = [_PARSER.parse(f.orig).root_node if f.orig else f.root]
            while stack:
                n = stack.pop()
                t = n.type
                if t in ("preproc_def", "preproc_function_def"):
                    nm, val = n.child_by_field_name("name"), n.child_by_field_name("value")
                    if nm is not None and _t(src, nm) not in self.macros:
                        prm = n.child_by_field_name("parameters")
                        params = {_t(src, p) for p in prm.named_children} if prm is not None else None
                        self.macros[_t(src, nm)] = (params, _t(src, val) if val is not None else "")
                    continue
                if t in _TAG_SPEC and n.child_by_field_name("body") is not None:
                    nm = n.child_by_field_name("name")
                    if nm is not None:
                        self.tags.setdefault(_t(src, nm), []).append(
                            _TDef(_t(src, nm), _TAG_SPEC[t], f.rel, nm.start_point[0] + 1, _t(src, nm)))
                    if t == "enum_specifier":
                        body = n.child_by_field_name("body")
                        owner = _t(src, nm) if nm is not None else None
                        for e in body.named_children:
                            if e.type == "enumerator":
                                en = e.child_by_field_name("name")
                                q = f"{owner}::{_t(src, en)}" if owner else _t(src, en)
                                self.ordinary.setdefault(_t(src, en), []).append(
                                    _TDef(_t(src, en), "enumerator", f.rel, en.start_point[0] + 1, q))
                elif t == "type_definition":
                    for d in n.children_by_field_name("declarator"):
                        nm = _typedef_name(d)
                        if nm is not None:
                            self.ordinary.setdefault(_t(src, nm), []).append(
                                _TDef(_t(src, nm), "typedef", f.rel, nm.start_point[0] + 1, _t(src, nm)))
                stack.extend(n.children)

    def visible(self, rel: str) -> set[str]:
        v = self._visible.get(rel)
        if v is None:
            v = {rel} | self.includes_of(rel)
            for inc in self.includers.get(rel, ()):
                v |= {inc} | self.includes_of(inc)
                for inc2 in self.includers.get(inc, ()):
                    v |= {inc2} | self.includes_of(inc2)
            self._visible[rel] = v
        return v

    def pick(self, cands: list, rel: str):
        if not cands:
            return None
        if len(cands) == 1:
            return cands[0]
        vis = self.visible(rel)
        near = [c for c in cands if c.rel in vis]
        here = [c for c in near if c.rel == rel]
        if len(here) == 1:
            return here[0]
        if len({(c.rel, c.line) for c in near}) == 1:
            return near[0]
        return None

    def pick_fn(self, name: str, rel: str):
        cands = self.fns.get(name, [])
        if not cands:
            return None
        vis = self.visible(rel)
        statics = [c for c in cands if c.static and c.rel in vis]
        if len(statics) == 1:
            return statics[0]
        if not statics:
            globals_ = [c for c in cands if not c.static]
            if len(globals_) == 1:
                return globals_[0]
        return None

    # -- emit --
    def out(self, f, holder: str, node: Node, tgt, kind: str, conf: str = "resolved") -> None:
        if isinstance(tgt, _TDef):
            dst, line, rel = tgt.qual, tgt.line, tgt.rel
        else:
            dst, line, rel = tgt.name, tgt.line, tgt.rel
        key = (f.rel, node.start_byte, rel, line, dst)
        if key in self.seen:
            return
        self.seen.add(key)
        self.graph.ref(RefEdge(f.rel, holder, node.start_point[0] + 1, rel, dst, kind, conf, line, node.start_point[1]))

    def run(self) -> None:
        self.index()
        for f in self.files.values():
            self.walk(f)

    def walk(self, f) -> None:
        self.walk_tree(f, f.root, None)
        if f.orig:
            # code the parsed reading blanked (an #else branch, a statement-like macro line) is still code: read it
            # from the file as written, with the function around it taken from the parsed reading
            spans, i, n = [], 0, min(len(f.orig), len(f.src))
            while i < n:
                if f.src[i] != f.orig[i]:
                    j = i
                    while j < n and f.src[j] != f.orig[j]:
                        j += 1
                    spans.append((i, j))
                    i = j
                else:
                    i += 1
            if spans:
                view = _File(f.rel, f.orig, _PARSER.parse(f.orig).root_node)
                self.walk_tree(view, view.root, spans, f)

    def holder_at(self, f, byte: int):
        n = f.root.descendant_for_byte_range(byte, byte)
        while n is not None and n.type != "function_definition":
            n = n.parent
        if n is None:
            return "<module>", frozenset()
        key = (f.rel, n.start_byte)
        hit = self._holders.get(key)
        if hit is None:
            nm = _declarator_name(f.src, n.child_by_field_name("declarator"))
            hit = self._holders[key] = ((_t(f.src, nm) if nm is not None else "<module>"),
                                        frozenset(_local_names(f.src, n)))
        return hit

    def walk_tree(self, f, root, spans, parsed=None) -> None:
        src = f.src
        ends = [b for _, b in spans] if spans is not None else None
        stack = [(c, "<module>", frozenset()) for c in reversed(root.children)]
        while stack:
            n, holder, local = stack.pop()
            if spans is not None:
                # the first span ending after the node starts: the node overlaps it when that span starts before the
                # node ends
                k = bisect.bisect_right(ends, n.start_byte)
                if k == len(spans) or spans[k][0] >= n.end_byte:
                    continue
                if n.type in ("type_identifier", "identifier") or n.type in _TAG_SPEC:
                    if spans[k][0] > n.start_byte:
                        stack.extend((c, holder, local) for c in reversed(n.children))
                        continue
                    holder, local = self.holder_at(parsed, n.start_byte)
            t = n.type
            if t in ("comment", "preproc_include", "string_literal", "char_literal", "system_lib_string"):
                continue
            if t in ("preproc_def", "preproc_function_def", "preproc_call"):
                continue                    # a macro's body counts where the macro is used
            if t in ("preproc_if", "preproc_elif", "preproc_ifdef"):
                # the condition is the preprocessor's, not code: walk only the branches
                cond = n.child_by_field_name("condition") or n.child_by_field_name("name")
                stack.extend((c, holder, local) for c in reversed(n.children) if not _same_node(c, cond))
                continue
            if t == "function_definition":
                nm = _declarator_name(src, n.child_by_field_name("declarator"))
                if spans is None:
                    holder = _t(src, nm) if nm is not None else holder
                    local = frozenset(_local_names(src, n))
            elif t in ("type_definition",):
                for d in n.children_by_field_name("declarator"):
                    nm = _typedef_name(d)
                    if nm is not None:
                        holder = _t(src, nm)
                        break
            if t in _TAG_SPEC:
                nm = n.child_by_field_name("name")
                if nm is not None and n.child_by_field_name("body") is None:
                    tgt = self.pick(self.tags.get(_t(src, nm), []), f.rel)
                    if tgt is not None:
                        self.out(f, holder, nm, tgt, "type_ref")
                    else:
                        self.graph.ref_miss(_t(src, nm) not in self.tags)
                elif nm is not None and holder == "<module>":
                    holder = _t(src, nm)
                stack.extend((c, holder, local) for c in reversed(n.children) if not _same_node(c, nm))
                continue
            if t == "type_identifier":
                self.type_name(f, holder, n, local)
                continue
            if t == "identifier":
                self.ident(f, holder, n, local)
                continue
            stack.extend((c, holder, local) for c in reversed(n.children))

    def type_name(self, f, holder, n, local) -> None:
        p = n.parent
        if p is not None and p.type == "type_definition" or p is not None and p.type in _DECLARATOR_PARENTS and \
                _same_node(p.child_by_field_name("declarator"), n):
            return                              # the name a typedef declares
        name = _t(f.src, n)
        cands = [d for d in self.ordinary.get(name, []) if d.kind == "typedef"]
        tgt = self.pick(cands, f.rel)
        if tgt is not None:
            self.out(f, holder, n, tgt, "type_ref")
        elif name in self.macros and name not in local:
            self.expand(f, holder, n, name, 0, set())
        else:
            self.graph.ref_miss(not cands)

    def ident(self, f, holder, n, local) -> None:
        p = n.parent
        pt = p.type if p is not None else ""
        name = _t(f.src, n)
        if pt in _DECLARATOR_PARENTS or pt in ("parameter_declaration", "declaration", "field_declaration", "enumerator",
                                               "preproc_def", "preproc_function_def", "preproc_params",
                                               "labeled_statement", "goto_statement", "field_designator"):
            if pt not in ("init_declarator",) or _same_node(p.child_by_field_name("declarator"), n):
                if pt != "enumerator" or _same_node(p.child_by_field_name("name"), n):
                    return                      # a name being declared
        if name in local:
            return
        if pt == "call_expression" and _same_node(p.child_by_field_name("function"), n):
            if name in self.macros:
                self.expand(f, holder, n, name, 0, set(), skip_calls=True)
            return                              # the call graph's
        en = self.pick([d for d in self.ordinary.get(name, []) if d.kind == "enumerator"], f.rel)
        if en is not None:
            self.out(f, holder, n, en, "value_ref")
            return
        fn = self.pick_fn(name, f.rel)
        if fn is not None:
            self.out(f, holder, n, fn, "value_ref")
            return
        # a type the grammar read as a plain name (a cast inside a macro argument, a declaration it could not parse)
        td = self.pick([d for d in self.ordinary.get(name, []) if d.kind == "typedef"], f.rel)
        if td is not None and name not in self.fns:
            self.out(f, holder, n, td, "type_ref")
            return
        if name in self.macros:
            self.expand(f, holder, n, name, 0, set())
            return
        if name in self.ordinary or name in self.fns:
            self.graph.ref_miss(False)

    def expand(self, f, holder, node, name, depth, seen, skip_calls=False) -> None:
        """The names a macro's body (and the macros it uses) puts at this place: typedefs, tags, enumerators, and
        functions named without a call."""
        if depth > 4 or name in seen:
            return
        seen.add(name)
        params, body = self.macros[name]
        toks = list(_IDENT.finditer(body))
        for i, m in enumerate(toks):
            tok = m.group(0)
            if params is not None and tok in params or tok in ("struct", "union", "enum", "sizeof", "defined"):
                continue
            prev = body[:m.start()].rstrip()
            if prev.endswith("##") or body[m.end():].lstrip().startswith("##") or prev.endswith("#") and not prev.endswith("##"):
                continue                        # pasted or stringified: not this name
            if prev.endswith((".", "->")):
                continue                        # a field
            called = body[m.end():].lstrip().startswith("(")
            tag_kw = re.search(r"\b(struct|union|enum)\s*$", prev)
            if tag_kw:
                tgt = self.pick(self.tags.get(tok, []), f.rel)
                if tgt is not None:
                    self.out(f, holder, node, tgt, "type_ref", "inferred")
                continue
            td = self.pick([d for d in self.ordinary.get(tok, []) if d.kind == "typedef"], f.rel)
            if td is not None:
                self.out(f, holder, node, td, "type_ref", "inferred")
                continue
            en = self.pick([d for d in self.ordinary.get(tok, []) if d.kind == "enumerator"], f.rel)
            if en is not None:
                self.out(f, holder, node, en, "value_ref", "inferred")
                continue
            if tok in self.macros:
                self.expand(f, holder, node, tok, depth + 1, seen)
                continue
            if not called:
                fn = self.pick_fn(tok, f.rel)
                if fn is not None:
                    self.out(f, holder, node, fn, "value_ref", "inferred")


def _typedef_name(d: Node | None):
    """The name a typedef declarator declares (`foo_t`, `*foo_p`, `(*cb_t)(int)`)."""
    while d is not None:
        if d.type in ("type_identifier", "primitive_type"):
            return d if d.type == "type_identifier" else None
        nxt = d.child_by_field_name("declarator")
        if nxt is None:
            nxt = next((c for c in d.named_children if c.type in ("type_identifier", "parenthesized_declarator",
                                                                    "pointer_declarator", "function_declarator",
                                                                    "array_declarator")), None)
        d = nxt
    return None


def _same_node(a: Node | None, b: Node | None) -> bool:
    return a is not None and b is not None and a.start_byte == b.start_byte and a.end_byte == b.end_byte and a.type == b.type
