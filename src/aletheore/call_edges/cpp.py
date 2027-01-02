"""C++ call-edge extraction (scoped subset): free functions and methods by namespace/class scope, declared-type
receivers, `this`, base classes and arity-based overload selection. Constructors, operators, ADL and template
deduction beyond a declared type are left unresolved."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .c import _macro_callees
from .model import CallEdge, CallGraph, RefEdge, blank_decoration_macros, decoration_macros, parse_with_conditional_repair, source_files, type_parameter_macros

_PARSER = Parser(_g.CPP_LANGUAGE)
_EXTS = {".cc", ".cpp", ".cxx", ".c++", ".hpp", ".hh", ".hxx", ".h", ".ipp", ".tpp", ".inl"}
_SEQ = {"vector", "array", "list", "deque", "set", "unordered_set", "span", "initializer_list", "forward_list"}
_SMART = {"unique_ptr", "shared_ptr", "weak_ptr", "optional", "reference_wrapper"}


_NAMES_ITS_RESULT = {"make_shared", "make_unique", "static_cast", "dynamic_cast", "reinterpret_cast", "const_cast"}


def _unparen(fn: Node) -> Node:
    """`(name)(x)`, written to stop a macro of that name expanding, calls name."""
    if fn is not None and fn.type == "parenthesized_expression" and len(fn.named_children) == 1 \
            and fn.named_children[0].type in ("identifier", "qualified_identifier"):
        return fn.named_children[0]
    return fn


def _flat_qual(src: bytes, n: Node):
    """`a::B::m` parses as qualified_identifier(a, qualified_identifier(B, m)): -> ("a::B", m node)."""
    parts = []
    while n is not None and n.type == "qualified_identifier":
        sc = n.child_by_field_name("scope")
        if sc is not None:
            parts.append(_t(src, sc).replace(" ", "").split("<")[0] if sc.type != "template_type" else _t(src, sc.child_by_field_name("name")))
        n = n.child_by_field_name("name")
    return "::".join(parts), n


def _t(src: bytes, n: Node) -> str:
    return src[n.start_byte:n.end_byte].decode(errors="ignore")


@dataclass
class _Fn:
    name: str
    rel: str
    line: int
    required: int
    total: int
    variadic: bool
    is_def: bool
    owner: str | None         # class fqn
    ns: str
    static: bool = False
    ret: Node | None = None
    file: "_File | None" = None
    sig: tuple = ()


@dataclass
class _Cls:
    fqn: str
    name: str
    ns: str
    bases: list = field(default_factory=list)       # (type node, file)
    methods: dict[str, list[_Fn]] = field(default_factory=dict)
    fields: dict[str, tuple] = field(default_factory=dict)   # name -> (type node, file)
    nested: dict[str, str] = field(default_factory=dict)


@dataclass
class _File:
    rel: str
    src: bytes
    root: Node
    usings: dict[str, list[str]] = field(default_factory=dict)   # ns fqn -> namespaces made visible there


def _drop_template_arguments(name: str) -> str:
    """`Outer<int>::Inner` -> `Outer::Inner`."""
    out, depth = [], 0
    for ch in name:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def _is_pointer(d: Node | None) -> bool:
    """`*v`, `**v`, `*v[3]`: what is indexed or iterated is then not the container named in the type."""
    while d is not None:
        if d.type == "pointer_declarator":
            return True
        d = d.child_by_field_name("declarator") if d.type != "reference_declarator" else (d.named_children[-1] if d.named_children else None)
    return False


def _strip_decl(d: Node | None):
    """declarator -> (identifier-ish name node, fn declarator or None)."""
    fdecl = None
    while d is not None:
        if d.type == "function_declarator":
            fdecl = d
            d = d.child_by_field_name("declarator")
        elif d.type in ("pointer_declarator", "reference_declarator", "parenthesized_declarator", "array_declarator", "init_declarator"):
            d = d.child_by_field_name("declarator") or (d.named_children[0] if d.named_children else None)
        else:
            break
    return d, fdecl


def _sig(src: bytes, fdecl: Node | None) -> tuple:
    params = fdecl.child_by_field_name("parameters") if fdecl is not None else None
    out = []
    for p in (params.named_children if params is not None else []):
        if p.type in ("parameter_declaration", "optional_parameter_declaration"):
            ty = p.child_by_field_name("type")
            d = p.child_by_field_name("declarator")
            marks = ""
            cur = d
            while cur is not None and cur.type in ("pointer_declarator", "reference_declarator", "array_declarator", "abstract_pointer_declarator", "abstract_reference_declarator"):
                marks += "*" if "pointer" in cur.type else "&" if "reference" in cur.type else "[]"
                cur = cur.child_by_field_name("declarator") or (cur.named_children[0] if cur.named_children else None)
            quals = "const" if any(c.type == "type_qualifier" for c in p.children) else ""
            out.append((_t(src, ty) if ty is not None else "?", marks, quals))
    return tuple(out)


def _arity(src: bytes, fdecl: Node | None):
    params = fdecl.child_by_field_name("parameters") if fdecl is not None else None
    req = tot = 0
    variadic = False
    for p in (params.named_children if params is not None else []):
        if p.type == "variadic_parameter_declaration" or p.type == "variadic_parameter":
            variadic = True
        elif p.type in ("parameter_declaration", "optional_parameter_declaration"):
            if p.type == "parameter_declaration" and _t(src, p).strip() == "void" and tot == 0:
                continue
            tot += 1
            if p.type != "optional_parameter_declaration":
                req += 1
    return req, tot, variadic


def extract_cpp(repo: Path, graph: CallGraph) -> None:
    ctx = _Ctx(graph)
    sources = []
    for path in source_files(repo, _EXTS):
        try:
            sources.append((path, path.read_bytes()))
        except OSError:
            continue
    decor = decoration_macros(src for _, src in sources)
    type_macros = type_parameter_macros(src for _, src in sources)
    ctx.raw, ctx.decor, ctx.type_macros, ctx.repo = sources, decor, type_macros, repo
    for path, src in sources:
        src, root = parse_with_conditional_repair(_PARSER, blank_decoration_macros(src, decor), type_macros)
        f = _File(path.relative_to(repo).as_posix(), src, root)
        ctx.files.append(f)
        ctx.index_scope(f, root, "", None)
    # out-of-line `X::m() {}` definitions can sit in a file read before the one declaring class X
    ctx.deferring = False
    for f_, n_, ns_, def_ in ctx.deferred:
        ctx.index_function(f_, n_, ns_, None, def_)
    ctx.finish()
    for f in ctx.files:
        w = _Walker(ctx, f)
        w.walk_scope(f.root, "", None)
    _CppRefs(ctx).run()


class _Ctx:
    def __init__(self, graph: CallGraph):
        self.graph = graph
        self.files: list[_File] = []
        self.classes: dict[str, _Cls] = {}
        self.free: dict[str, list[_Fn]] = {}        # fqn -> overloads
        self.deferring = True
        self.deferred: list = []
        self.macros: set[str] = set()
        self._included: dict[str, set] = {}
        self._prefixes: set | None = None
        self.macro_bodies: dict[str, tuple[set[str], str]] = {}
        self.aliases: dict[str, dict[str, tuple[str, str]]] = {}   # alias fqn -> file -> (namespace, class it stands for)

    # ---------- indexing ----------
    def index_scope(self, f: _File, container: Node, ns: str, cls: _Cls | None) -> None:
        src = f.src
        for n in container.children:
            t = n.type
            if t == "template_declaration":
                for c in n.children:
                    if c.type in ("function_definition", "declaration", "class_specifier", "struct_specifier", "field_declaration"):
                        self.index_node(f, c, ns, cls)
            else:
                self.index_node(f, n, ns, cls)

    def index_node(self, f: _File, n: Node, ns: str, cls: _Cls | None) -> None:
        src = f.src
        t = n.type
        if t == "namespace_definition":
            nm = n.child_by_field_name("name")
            body = n.child_by_field_name("body")
            name = _t(src, nm) if nm is not None else ""
            inner = f"{ns}::{name}" if ns and name else (name or ns)
            if body is not None:
                self.index_scope(f, body, inner, None)
        elif t == "linkage_specification":
            body = n.child_by_field_name("body")
            if body is not None:
                self.index_scope(f, body, ns, cls)
        elif t in ("preproc_if", "preproc_ifdef", "preproc_else", "preproc_elif"):
            self.index_scope(f, n, ns, cls)
        elif t == "preproc_function_def":
            nm = n.child_by_field_name("name")
            if nm is not None:
                self.macros.add(_t(src, nm))
                val = n.child_by_field_name("value")
                prm = n.child_by_field_name("parameters")
                if val is not None and _t(src, nm) not in self.macro_bodies:
                    self.macro_bodies[_t(src, nm)] = ({_t(src, p) for p in (prm.named_children if prm is not None else [])}, _t(src, val))
        elif t in ("class_specifier", "struct_specifier"):
            nm = n.child_by_field_name("name")
            body = n.child_by_field_name("body")
            if nm is None or body is None:
                return
            name = _t(src, nm).split("<")[0]
            fqn = (cls.fqn + "::" if cls else (ns + "::" if ns else "")) + name
            c = self.classes.get(fqn) or _Cls(fqn, name, ns)
            self.classes[fqn] = c
            if cls is not None:
                cls.nested[name] = fqn
            for b in n.children:
                if b.type == "base_class_clause":
                    for x in b.named_children:
                        if x.type not in ("access_specifier", "virtual"):
                            c.bases.append((x, f))
            for m in body.children:
                self.index_member(f, m, c, ns)
        elif t in ("alias_declaration", "type_definition") and cls is None:
            self.index_alias(f, n, ns)
        elif t == "function_definition":
            self.index_function(f, n, ns, cls, True)
        elif t == "declaration":
            if cls is None:
                self.index_function(f, n, ns, cls, False)

    def index_alias(self, f: _File, n: Node, ns: str) -> None:
        """`using B = A;` and `typedef A B;` at namespace scope: B names the class A."""
        target = n.child_by_field_name("type")
        if target is not None and target.type == "type_descriptor":
            target = target.child_by_field_name("type")
        name = n.child_by_field_name("name" if n.type == "alias_declaration" else "declarator")
        if target is None or name is None or name.type != "type_identifier" \
                or target.type not in ("type_identifier", "qualified_identifier", "template_type"):
            return
        alias = _t(f.src, name)
        key = f"{ns}::{alias}" if ns else alias
        self.aliases.setdefault(key, {})[f.rel] = (ns, _drop_template_arguments(_t(f.src, target).replace(" ", "")))

    def index_member(self, f: _File, m: Node, c: _Cls, ns: str) -> None:
        src = f.src
        if m.type == "template_declaration":
            for x in m.children:
                if x.type in ("function_definition", "declaration", "field_declaration"):
                    self.index_member(f, x, c, ns)
            return
        if m.type in ("class_specifier", "struct_specifier"):
            self.index_node(f, m, ns, c)
        elif m.type == "function_definition":
            self.index_function(f, m, ns, c, True)
        elif m.type in ("field_declaration", "declaration"):
            d = m.child_by_field_name("declarator")
            ty = m.child_by_field_name("type")
            name_n, fdecl = _strip_decl(d)
            if name_n is None:
                return
            if fdecl is not None:
                self.add_fn(f, name_n, fdecl, m, ns, c, False)
            elif ty is not None and name_n.type == "field_identifier":
                c.fields[_t(src, name_n)] = (ty, f, m)

    def index_function(self, f: _File, n: Node, ns: str, cls: _Cls | None, is_def: bool) -> None:
        src = f.src
        d = n.child_by_field_name("declarator")
        name_n, fdecl = _strip_decl(d)
        if name_n is None or fdecl is None:
            return
        if name_n.type == "qualified_identifier":
            scope = name_n.child_by_field_name("scope")
            nm = name_n.child_by_field_name("name")
            if nm is None:
                return
            scope_txt = _t(src, scope).split("<")[0] if scope is not None else ""
            if self.deferring and scope_txt:
                self.deferred.append((f, n, ns, is_def))
                return
            owner_fqn = None
            for cand in self.ns_candidates(ns, scope_txt):
                if cand in self.classes:
                    owner_fqn = cand
                    break
            if owner_fqn is not None:
                self.add_fn(f, nm, fdecl, n, ns, self.classes[owner_fqn], is_def, via_qualified=True)
            else:
                fqn = f"{scope_txt}::{_t(src, nm)}" if not scope_txt.startswith("::") else _t(src, nm)
                self.add_free(f, nm, fdecl, n, scope_txt if scope_txt else ns, is_def)
            return
        if name_n.type in ("identifier", "field_identifier", "operator_name", "destructor_name"):
            if name_n.type not in ("identifier", "field_identifier"):
                return
            if cls is not None:
                self.add_fn(f, name_n, fdecl, n, ns, cls, is_def)
            else:
                self.add_free(f, name_n, fdecl, n, ns, is_def)

    def add_fn(self, f, name_n, fdecl, node, ns, cls, is_def, via_qualified=False) -> None:
        src = f.src
        name = _t(src, name_n)
        if name == cls.name or name.startswith("~") or name.startswith("operator"):
            return
        req, tot, var = _arity(src, fdecl)
        mods = [_t(src, c) for c in node.children if c.type == "storage_class_specifier"]
        fn = _Fn(name, f.rel, name_n.start_point[0] + 1, req, tot, var, is_def, cls.fqn, ns, "static" in mods, node.child_by_field_name("type"), f, _sig(src, fdecl))
        cls.methods.setdefault(name, []).append(fn)

    def add_free(self, f, name_n, fdecl, node, ns, is_def) -> None:
        src = f.src
        name = _t(src, name_n)
        req, tot, var = _arity(src, fdecl)
        fqn = f"{ns}::{name}" if ns else name
        fn = _Fn(name, f.rel, name_n.start_point[0] + 1, req, tot, var, is_def, None, ns, False, node.child_by_field_name("type"), f, _sig(src, fdecl))
        self.free.setdefault(fqn, []).append(fn)

    def included_by(self, f: _File) -> set:
        """The files `f` reaches through quote includes, matched by path suffix."""
        if f.rel not in self._included:
            by_rel = {x.rel: x for x in self.files}
            seen: set = set()
            todo = [f]
            while todo:
                for m in _INCLUDE.finditer(todo.pop().src):
                    inc = m.group(1).decode(errors="ignore").lstrip("./")
                    for rel, other in by_rel.items():
                        if rel not in seen and (rel == inc or rel.endswith("/" + inc)):
                            seen.add(rel)
                            todo.append(other)
            self._included[f.rel] = seen
        return self._included[f.rel]

    def is_namespace(self, prefix: str) -> bool:
        if self._prefixes is None:   # built once, on the first alias-qualified call, after indexing
            self._prefixes = set()
            for key in (*self.free, *self.classes):
                parts = key.split("::")
                self._prefixes.update("::".join(parts[:i]) for i in range(1, len(parts)))
        return prefix in self._prefixes

    def ns_candidates(self, ns: str, name: str) -> list[str]:
        parts = ns.split("::") if ns else []
        if name.startswith("::"):
            return [name[2:]]
        return [("::".join(parts[:i]) + "::" if i else "") + name for i in range(len(parts), -1, -1)]

    def finish(self) -> None:
        pass

    def has_unknown_base(self, cfqn: str, depth: int = 0) -> bool:
        c = self.classes.get(cfqn)
        if c is None or depth > 6:
            return True
        for node, f in c.bases:
            b = _Walker(self, f).resolve_class(node, c.ns, c)
            if b is None or self.has_unknown_base(b, depth + 1):
                return True
        return False

    # ---------- lookup ----------
    def method_candidates(self, cfqn: str, name: str, depth: int = 0, seen=None):
        seen = seen if seen is not None else set()
        if cfqn in seen or depth > 6 or cfqn not in self.classes:
            return []
        seen.add(cfqn)
        c = self.classes[cfqn]
        out = list(c.methods.get(name, []))
        if out:
            return out
        for node, f in c.bases:
            b = _Walker(self, f).resolve_class(node, c.ns, c)
            if b:
                out.extend(self.method_candidates(b, name, depth + 1, seen))
        return out


def _choose(cands: list[_Fn], nargs: int):
    fit = [c for c in cands if c.required <= nargs <= c.total or (c.variadic and nargs >= c.required)]
    if not fit:
        return None
    # one logical function: declaration(s) plus a definition at most
    keys = {(c.owner, c.ns, c.name, c.sig) for c in fit}
    if len(keys) != 1:
        return None
    defs = [c for c in fit if c.is_def]
    if len(defs) > 1:
        return None  # several definitions (anonymous namespaces, per-platform copies): which one is called is not static
    return defs[0] if defs else fit[0]


class _Scope:
    __slots__ = ("vars", "parent")

    def __init__(self, parent):
        self.vars: dict = {}
        self.parent = parent

    def child(self):
        return _Scope(self)

    def lookup(self, name: str):
        s = self
        while s is not None:
            if name in s.vars:
                return True, s.vars[name]
            s = s.parent
        return False, None


class _Walker:
    def __init__(self, ctx: _Ctx, f: _File):
        self.ctx = ctx
        self.f = f
        self.src = f.src

    # ---------- types ----------
    def resolve_class(self, node: Node | None, ns: str, cls: _Cls | None) -> str | None:
        if node is None:
            return None
        src = self.src
        t = node.type
        if t in ("type_qualifier", "reference_declarator", "pointer_declarator"):
            return None
        if t == "template_type":
            nm = node.child_by_field_name("name")
            base = _t(src, nm) if nm is not None else ""
            if base.split("::")[-1] in _SMART:
                args = node.child_by_field_name("arguments")
                first = args.named_children[0] if args is not None and args.named_children else None
                inner = first.child_by_field_name("type") if first is not None and first.type == "type_descriptor" else first
                return self.resolve_class(inner, ns, cls)
            return self.resolve_class(nm, ns, cls)
        if t == "type_descriptor":
            return self.resolve_class(node.child_by_field_name("type"), ns, cls)
        if t == "qualified_identifier":
            inner = node.child_by_field_name("name")
            if inner is not None and inner.type == "template_type":
                nm = inner.child_by_field_name("name")
                if nm is not None and _t(src, nm) in _SMART:
                    return self.resolve_class(inner, ns, cls)  # std::shared_ptr<D>
        if t in ("type_identifier", "qualified_identifier", "namespace_identifier", "identifier"):
            txt = _t(src, node).replace(" ", "")
            if "<" in txt:
                txt = txt.split("<")[0]
            return self.lookup_class(txt, ns, cls)
        return None

    def elem_class(self, node: Node | None, ns: str, cls: _Cls | None) -> str | None:
        """Element class of `std::vector<T>` / `array<T,N>` / `list<T>` ...; None for anything else."""
        while node is not None and node.type in ("qualified_identifier", "type_descriptor"):
            node = node.child_by_field_name("name" if node.type == "qualified_identifier" else "type")
        if node is None or node.type != "template_type":
            return None
        nm = node.child_by_field_name("name")
        if nm is None or _t(self.src, nm).split("::")[-1] not in _SEQ:
            return None
        args = node.child_by_field_name("arguments")
        first = args.named_children[0] if args is not None and args.named_children else None
        inner = first.child_by_field_name("type") if first is not None and first.type == "type_descriptor" else first
        return self.resolve_class(inner, ns, cls)

    def lookup_class(self, name: str, ns: str, cls: _Cls | None, depth: int = 0) -> str | None:
        c = cls
        while c is not None:
            first = name.split("::")[0]
            if first in c.nested:
                tail = name.split("::")[1:]
                fq = c.nested[first]
                cand = "::".join([fq] + tail)
                if cand in self.ctx.classes:
                    return cand
            if name == c.name:
                return c.fqn
            c = None
        for cand in self.ctx.ns_candidates(ns, name):
            if cand in self.ctx.classes:
                return cand
            if depth < 4 and cand in self.ctx.aliases:
                by_file = self.ctx.aliases[cand]
                seen = [by_file[r] for r in by_file if r == self.f.rel] or \
                    [by_file[r] for r in by_file if r in self.ctx.included_by(self.f)]
                if seen:   # declared where this file can see it: it hides anything further out
                    if len(set(seen)) != 1:
                        return None
                    target_ns, target = seen[0]
                    return self.lookup_class(target, target_ns, None, depth + 1)
        for u in self.f.usings.get(ns, []) + self.f.usings.get("", []):
            cand = f"{u}::{name}"
            if cand in self.ctx.classes:
                return cand
        return None

    # ---------- walk ----------
    def walk_scope(self, container: Node, ns: str, cls: _Cls | None) -> None:
        src = self.src
        for n in container.children:
            t = n.type
            if t == "template_declaration":
                for c in n.children:
                    self.walk_node(c, ns, cls)
            else:
                self.walk_node(n, ns, cls)

    def walk_node(self, n: Node, ns: str, cls: _Cls | None) -> None:
        src = self.src
        t = n.type
        if t == "using_declaration":
            qn = next((c for c in n.children if c.type in ("qualified_identifier", "identifier")), None)
            if qn is not None and any(c.type == "namespace" for c in n.children):
                self.f.usings.setdefault(ns, []).append(_t(src, qn).replace(" ", ""))
            elif qn is not None and qn.type == "qualified_identifier":
                full = _t(src, qn).replace(" ", "")
                self.f.usings.setdefault(f"using:{ns}:{full.split('::')[-1]}", []).append(full)
        elif t == "namespace_alias_definition":
            names = n.named_children
            if len(names) >= 2:
                self.f.usings.setdefault(f"alias:{ns}:{_t(src, names[0])}", []).append(_t(src, names[-1]).replace(" ", ""))
        elif t == "namespace_definition":
            nm = n.child_by_field_name("name")
            body = n.child_by_field_name("body")
            name = _t(src, nm) if nm is not None else ""
            inner = f"{ns}::{name}" if ns and name else (name or ns)
            if body is not None:
                self.walk_scope(body, inner, None)
        elif t == "linkage_specification":
            body = n.child_by_field_name("body")
            if body is not None:
                self.walk_scope(body, ns, cls)
        elif t in ("preproc_if", "preproc_ifdef", "preproc_else", "preproc_elif"):
            self.walk_scope(n, ns, cls)
        elif t in ("class_specifier", "struct_specifier"):
            nm = n.child_by_field_name("name")
            body = n.child_by_field_name("body")
            if nm is None or body is None:
                return
            name = _t(src, nm).split("<")[0]
            fqn = (cls.fqn + "::" if cls else (ns + "::" if ns else "")) + name
            c = self.ctx.classes.get(fqn)
            if c is None:
                return
            for m in body.children:
                if m.type == "template_declaration":
                    for x in m.children:
                        self.walk_member(x, ns, c)
                else:
                    self.walk_member(m, ns, c)
        elif t == "function_definition":
            self.function(n, ns, cls)

    def walk_member(self, m: Node, ns: str, c: _Cls) -> None:
        if m.type in ("class_specifier", "struct_specifier"):
            self.walk_node(m, ns, c)
        elif m.type == "function_definition":
            self.function(m, ns, c)
        elif m.type in ("field_declaration", "declaration"):
            for ch in m.children:
                if ch.type in ("compound_statement", "initializer_list", "argument_list"):
                    pass

    def function(self, n: Node, ns: str, cls: _Cls | None) -> None:
        src = self.src
        d = n.child_by_field_name("declarator")
        name_n, fdecl = _strip_decl(d)
        if name_n is None or fdecl is None:
            return
        owner = cls
        qual = None
        if name_n.type == "qualified_identifier":
            scope = name_n.child_by_field_name("scope")
            nm = name_n.child_by_field_name("name")
            scope_txt = _t(src, scope).split("<")[0] if scope is not None else ""
            ofq = None
            for cand in self.ctx.ns_candidates(ns, scope_txt):
                if cand in self.ctx.classes:
                    ofq = cand
                    break
            if ofq is not None:
                owner = self.ctx.classes[ofq]
                qual = f"{owner.name}::{_t(src, nm)}"
            else:
                qual = f"{scope_txt}::{_t(src, nm)}"
            fn_ns = owner.ns if owner is not None else (scope_txt if scope_txt else ns)
        elif name_n.type in ("identifier", "field_identifier"):
            qual = f"{cls.name}::{_t(src, name_n)}" if cls is not None else _t(src, name_n)
            fn_ns = ns
        else:
            qual = _t(src, name_n)
            fn_ns = ns
        env = _Scope(None)
        params = fdecl.child_by_field_name("parameters")
        if params is not None:
            self.bind_parameters(params, env, fn_ns, owner)
        body = n.child_by_field_name("body")
        if body is not None:
            self.visit(body, env, qual, fn_ns, owner)

    def bind_parameters(self, params: Node, env: _Scope, ns: str, cls: _Cls | None) -> None:
        for p in params.named_children:
            if p.type in ("parameter_declaration", "optional_parameter_declaration"):
                pn, _ = _strip_decl(p.child_by_field_name("declarator"))
                if pn is not None and pn.type == "identifier":
                    name = _t(self.src, pn)
                    env.vars[name] = self.resolve_class(p.child_by_field_name("type"), ns, cls)
                    env.vars["[]" + name] = None if _is_pointer(p.child_by_field_name("declarator")) \
                        else self.elem_class(p.child_by_field_name("type"), ns, cls)

    def visit(self, n: Node, env: _Scope, caller: str, ns: str, cls: _Cls | None) -> None:
        t = n.type
        src = self.src
        if t in ("compound_statement", "for_statement", "for_range_loop", "if_statement", "while_statement", "lambda_expression", "switch_statement", "catch_clause"):
            env = env.child()
        if t in ("alias_declaration", "type_definition"):   # a local type name hides a function
            declared = n.child_by_field_name("name" if t == "alias_declaration" else "declarator")
            if declared is not None:
                env.vars[_t(src, declared)] = None
        if t == "lambda_expression":
            captures = n.child_by_field_name("captures")
            if captures is not None:   # evaluated outside the lambda: its parameters do not hide them
                self.visit(captures, env, caller, ns, cls)
            declarator = n.child_by_field_name("declarator")
            params = declarator.child_by_field_name("parameters") if declarator is not None else None
            if params is not None:
                self.bind_parameters(params, env, ns, cls)
        if t == "declaration":
            ty_node = n.child_by_field_name("type")
            is_auto = ty_node is not None and ty_node.type == "placeholder_type_specifier"
            for d in n.children_by_field_name("declarator"):
                pn, _ = _strip_decl(d)
                if d.type == "init_declarator":
                    val = d.child_by_field_name("value")
                    if val is not None:
                        self.visit(val, env, caller, ns, cls)
                else:
                    val = None
                if pn is not None and pn.type == "identifier":
                    ty = None
                    if is_auto:
                        ty = self.type_of(val, env, ns, cls) if val is not None else None
                    else:
                        ty = self.resolve_class(ty_node, ns, cls)
                    declared = d.child_by_field_name("declarator") if d.type == "init_declarator" else d
                    env.vars["[]" + _t(src, pn)] = None if is_auto or _is_pointer(declared) \
                        else self.elem_class(ty_node, ns, cls)
                    env.vars[_t(src, pn)] = ty
                    if is_auto and val is not None and val.type == "lambda_expression":
                        env.vars["()" + _t(src, pn)] = (pn.start_point[0] + 1, pn.start_point[1])
            for c in n.children:
                if c not in n.children_by_field_name("declarator") and c.type == "argument_list":
                    self.visit(c, env, caller, ns, cls)
            return
        if t == "for_range_loop":
            d = n.child_by_field_name("declarator")
            pn, _ = _strip_decl(d)
            if pn is not None and pn.type == "identifier":
                env.vars[_t(src, pn)] = self.range_elem(n.child_by_field_name("right"), env, ns, cls)
                env.vars["[]" + _t(src, pn)] = None
        if t == "call_expression":
            self.one_call(n, env, caller, ns, cls)
        for c in n.children:
            if c.type != "lambda_capture_specifier":   # visited above, outside the lambda's parameters
                self.visit(c, env, caller, ns, cls)

    def range_elem(self, e: Node | None, env: _Scope, ns: str, cls: _Cls | None, depth: int = 0) -> str | None:
        if e is None:
            return None
        if e.type == "identifier":
            found, ty = env.lookup("[]" + _t(self.src, e))
            if found:
                return ty
            if cls is not None:
                fld = cls.fields.get(_t(self.src, e))
                if fld is not None:
                    if _is_pointer(fld[2].child_by_field_name("declarator")):
                        return None
                    return _Walker(self.ctx, fld[1]).elem_class(fld[0], cls.ns, cls)
        if e.type == "field_expression":
            recv = self.type_of(e.child_by_field_name("argument"), env, ns, cls, depth + 1)
            fld_n = e.child_by_field_name("field")
            c = self.ctx.classes.get(recv) if recv else None
            if c is not None and fld_n is not None and _t(self.src, fld_n) in c.fields:
                node, f, member = c.fields[_t(self.src, fld_n)][:3]
                if _is_pointer(member.child_by_field_name("declarator")):
                    return None
                return _Walker(self.ctx, f).elem_class(node, c.ns, c)
        return None

    # ---------- typing ----------
    def type_of(self, e: Node | None, env: _Scope, ns: str, cls: _Cls | None, depth: int = 0) -> str | None:
        if e is None or depth > 4:
            return None
        src = self.src
        t = e.type
        if t == "parenthesized_expression":
            return self.type_of(e.named_children[0] if e.named_children else None, env, ns, cls, depth + 1)
        if t == "identifier":
            found, ty = env.lookup(_t(src, e))
            if found:
                return ty
            if cls is not None:
                fld = cls.fields.get(_t(src, e))
                if fld is not None:
                    return _Walker(self.ctx, fld[1]).resolve_class(fld[0], cls.ns, cls)
            return None
        if t == "this":
            return cls.fqn if cls is not None else None
        if t == "new_expression":
            return self.resolve_class(e.child_by_field_name("type"), ns, cls)
        if t == "field_expression":
            recv = self.type_of(e.child_by_field_name("argument"), env, ns, cls, depth + 1)
            fld = e.child_by_field_name("field")
            if recv is None or fld is None or recv not in self.ctx.classes:
                return None
            return self.field_type(recv, _t(src, fld))
        if t == "subscript_expression":
            container = e.child_by_field_name("argument")
            if container is None or container.type not in ("identifier", "field_expression"):
                return None
            if self.type_of(container, env, ns, cls, depth + 1) is not None:
                return None  # a class of this repository: its own operator[] decides, not the template argument
            return self.range_elem(container, env, ns, cls, depth)
        if t == "call_expression":
            made = self.named_type_argument(e.child_by_field_name("function"), ns, cls)
            if made:
                return made
            tgt = self.callee(e, env, ns, cls, depth + 1)
            if tgt is not None and tgt.ret is not None:
                ow = self.ctx.classes.get(tgt.owner) if tgt.owner else None
                return _Walker(self.ctx, tgt.file).resolve_class(tgt.ret, tgt.ns, ow)
            fn = e.child_by_field_name("function")
            if fn is not None and fn.type in ("identifier", "qualified_identifier", "template_function"):
                nm = fn.child_by_field_name("name") if fn.type == "template_function" else fn
                return self.lookup_class(_t(src, nm).replace(" ", ""), ns, cls) if nm is not None else None  # Foo(...) temporary
        return None

    def named_type_argument(self, fn: Node | None, ns: str, cls: _Cls | None) -> str | None:
        """The class a call names as its result: `std::make_shared<A>()`, `static_cast<A*>(p)`."""
        scopes: list[str] = []
        while fn is not None and fn.type == "qualified_identifier":
            scope = fn.child_by_field_name("scope")
            if scope is not None:
                scopes.append(_t(self.src, scope))
            fn = fn.child_by_field_name("name")
        if fn is None or fn.type != "template_function":
            return None
        name, args = fn.child_by_field_name("name"), fn.child_by_field_name("arguments")
        if name is None or args is None or not args.named_children or _t(self.src, name) not in _NAMES_ITS_RESULT:
            return None
        word = _t(self.src, name)
        if word in ("make_shared", "make_unique") and scopes != ["std"]:
            imported = any(not u.lstrip(":").startswith("std::") for u in self.visible("using", ns, word)[1])
            if scopes or imported or any(self.ctx.free.get(c) for c in self.ctx.ns_candidates(ns, word)):
                return None  # the repository's own factory: its declared return type says what it makes
        return self.resolve_class(args.named_children[0], ns, cls)

    def visible(self, kind: str, ns: str, name: str) -> tuple[str, list[str]]:
        """The innermost enclosing namespace holding a `using` or namespace alias for `name`, and what it lists."""
        parts = ns.split("::") if ns else []
        for i in range(len(parts), -1, -1):
            scope = "::".join(parts[:i])
            found = self.f.usings.get(f"{kind}:{scope}:{name}")
            if found:
                return scope, found
        return "", []

    def expand_alias(self, scope_txt: str, ns: str) -> str:
        """`l::x` with `namespace l = lib;` in view is `::lib::x`, `lib` read where the alias was declared."""
        for _ in range(5):
            head, sep, tail = scope_txt.partition("::")
            declared, targets = self.visible("alias", ns, head)
            if not targets:
                break
            target, ns = targets[-1], declared
            first = target.lstrip(":").partition("::")[0]
            if target.startswith("::") or not self.visible("alias", ns, first)[1]:
                known = next((c for c in self.ctx.ns_candidates(ns, target) if self.ctx.is_namespace(c)),
                             target.lstrip(":"))
                return "::" + known + sep + tail
            scope_txt = target + sep + tail
        return scope_txt

    def field_type(self, cfqn: str, name: str, depth: int = 0):
        c = self.ctx.classes.get(cfqn)
        if c is None or depth > 5:
            return None
        if name in c.fields:
            ty, f, _ = c.fields[name]
            return _Walker(self.ctx, f).resolve_class(ty, c.ns, c)
        for node, f in c.bases:
            b = _Walker(self.ctx, f).resolve_class(node, c.ns, c)
            if b:
                r = self.field_type(b, name, depth + 1)
                if r:
                    return r
        return None

    # ---------- calls ----------
    def callee(self, call: Node, env: _Scope, ns: str, cls: _Cls | None, depth: int = 0):
        src = self.src
        fn = call.child_by_field_name("function")
        args = call.child_by_field_name("arguments")
        nargs = len(args.named_children) if args is not None else 0
        if fn is None:
            return None
        parenthesised = fn.type == "parenthesized_expression"
        fn = _unparen(fn)
        if fn.type == "template_function":
            fn = fn.child_by_field_name("name") or fn
        if fn.type == "identifier":
            name = _t(src, fn)
            if name in self.ctx.macros and not parenthesised:
                return None
            found, _ = env.lookup(name)
            if found:
                lam = env.lookup("()" + name)
                if lam[0]:
                    return _Fn(name, self.f.rel, lam[1][0], 0, 99, True, True, None, ns, file=self.f)
                return None
            if cls is not None:
                cands = self.ctx.method_candidates(cls.fqn, name)
                if cands:
                    return _choose(cands, nargs)
                if self.ctx.has_unknown_base(cls.fqn):
                    return None  # the name may be inherited from a base we cannot see
            cands = []
            for cand in self.ctx.ns_candidates(ns, name):
                cands = self.ctx.free.get(cand, [])
                if cands:
                    break
            if not cands:
                declared, brought = self.visible("using", ns, name)
                if brought:
                    keys = {next((c for c in self.ctx.ns_candidates(declared, t) if c in self.ctx.free), t) for t in brought}
                    if len(keys) != 1:
                        return None  # an overload set from several namespaces: arity alone cannot choose
                    cands = self.ctx.free.get(keys.pop(), [])
            if not cands:
                for u in self.f.usings.get(ns, []) + self.f.usings.get("", []):
                    cands = self.ctx.free.get(f"{u}::{name}", [])
                    if cands:
                        break
            if not cands and not parenthesised:   # `(f)(x)` turns argument-dependent lookup off
                cands = self.argument_dependent(name, args, env, ns, cls, depth)
            return _choose(cands, nargs) if cands else None
        if fn.type == "qualified_identifier":
            scope_txt, nm = _flat_qual(src, fn)
            if nm is None:
                return None
            if nm.type == "template_function":
                nm = nm.child_by_field_name("name") or nm
            name = _t(src, nm)
            if fn.child_by_field_name("scope") is None:
                scope_txt = ""
            if scope_txt:
                scope_txt = self.expand_alias(scope_txt, ns)
            cfq = self.lookup_class(scope_txt, ns, cls) if scope_txt else None
            if cfq is not None:
                return _choose([m for m in self.ctx.method_candidates(cfq, name) if m.static or True], nargs)
            for cand in self.ctx.ns_candidates(ns, f"{scope_txt}::{name}" if scope_txt else name):
                cands = self.ctx.free.get(cand, [])
                if cands:
                    return _choose(cands, nargs)
            return None
        if fn.type == "field_expression":
            recv = self.type_of(fn.child_by_field_name("argument"), env, ns, cls, depth + 1)
            fld = fn.child_by_field_name("field")
            if recv is None or fld is None:
                return None
            name = _t(src, fld.child_by_field_name("name") if fld.type == "template_method" else fld)
            return _choose(self.ctx.method_candidates(recv, name), nargs)
        return None

    def argument_dependent(self, name: str, args: Node | None, env: _Scope, ns: str, cls: _Cls | None, depth: int) -> list:
        """Free functions called `name` in the namespaces of the arguments' classes; none when two namespaces offer it."""
        found: dict[str, list] = {}
        for arg in (args.named_children if args is not None else []):
            if arg.type == "pointer_expression":   # `&x` and `*p` have the namespaces of what they point to and from
                arg = arg.child_by_field_name("argument")
            c = self.ctx.classes.get(self.type_of(arg, env, ns, cls, depth + 1) or "")
            if c is not None and c.ns and self.ctx.free.get(f"{c.ns}::{name}"):
                found[c.ns] = self.ctx.free[f"{c.ns}::{name}"]
        return next(iter(found.values())) if len(found) == 1 else []

    def one_call(self, call: Node, env: _Scope, caller: str, ns: str, cls: _Cls | None) -> None:
        g = self.ctx.graph
        g.call_sites += 1
        tgt = self.callee(call, env, ns, cls)
        if tgt is None:
            fn0 = call.child_by_field_name("function")
            if fn0 is not None and fn0.type == "identifier" and _t(self.src, fn0) in self.ctx.macro_bodies and not env.lookup(_t(self.src, fn0))[0]:
                # a function-like macro: the free functions its body calls are what runs here
                hit = False
                for callee in _macro_callees(_t(self.src, fn0), self.ctx.macro_bodies, 0, set()):
                    cands = []
                    for cand in self.ctx.ns_candidates(ns, callee):
                        cands = self.ctx.free.get(cand, [])
                        if cands:
                            break
                    keys = {(c.owner, c.ns, c.name, c.sig) for c in cands}
                    if cands and len(keys) == 1:
                        defs = [c for c in cands if c.is_def]
                        pick = defs[0] if len(defs) == 1 else (cands[0] if not defs else None)
                        if pick is not None:
                            g.add(CallEdge(self.f.rel, caller, fn0.start_point[0] + 1, pick.rel, pick.name, "inferred", pick.line, fn0.start_point[1]))
                            hit = True
                if hit:
                    return
            g.unresolved += 1
            return
        fn = _unparen(call.child_by_field_name("function"))
        if fn.type == "template_function":
            fn = fn.child_by_field_name("name") or fn
        if fn.type == "identifier":
            name_n = fn
        elif fn.type == "qualified_identifier":
            name_n = _flat_qual(self.src, fn)[1]
            if name_n is not None and name_n.type == "template_function":
                name_n = name_n.child_by_field_name("name")
        else:
            name_n = fn.child_by_field_name("field")
            if name_n is not None and name_n.type == "template_method":
                name_n = name_n.child_by_field_name("name")
        if name_n is None:
            g.unresolved += 1
            return
        qual = f"{tgt.owner.split('::')[-1]}::{tgt.name}" if tgt.owner else tgt.name
        g.add(CallEdge(self.f.rel, caller, name_n.start_point[0] + 1, tgt.rel, qual, "resolved", tgt.line, name_n.start_point[1]))


# ---------- references ----------
# Classes, structs, unions, enums, aliases and typedefs named in a declaration, a cast, a template argument or a
# qualified name (type_ref); a base class (inherits); an enumerator, a free function or a method named as a value, not
# called (value_ref). A name is looked up as the compiler would from where it is written: the enclosing classes, then
# the enclosing namespaces outward, then the namespaces a `using namespace` opened. Template parameters and locals hide
# a type or value of the same name. A call stays the call graph's; the class named in a qualified callee
# (`Status::OK()`) is a reference.
_INCLUDE = re.compile(rb'^[ \t]*#[ \t]*include[ \t]*"([^"]+)"', re.M)
_CLASSY = {"class_specifier": "class", "struct_specifier": "struct", "union_specifier": "union", "enum_specifier": "enum"}
_SCOPES = ("namespace_identifier", "type_identifier", "template_type", "qualified_identifier")


@dataclass
class _RDef:
    fqn: str
    kind: str
    rel: str
    line: int


class _CppRefs:
    def __init__(self, ctx: _Ctx):
        self.ctx, self.graph = ctx, ctx.graph
        self.types: dict[str, list[_RDef]] = {}
        self.values: dict[str, list[_RDef]] = {}      # enumerators
        self.seen: set = set()
        self.declared: set = set()                   # (file, byte) of a typedef's or alias's own name
        self.bases: dict[str, list] = {}             # class fqn -> [(file, ns, enclosing cls, base name)]
        self.aliased: dict[str, tuple] = {}          # typedef/alias fqn -> (file, ns, cls, the class it names)
        self._deref: dict[str, str | None] = {}
        self._bases_memo: dict[str, list[str]] = {}
        self._included: set[str] | None = None
        self.usedecl: dict[tuple, dict[str, str]] = {}   # (file, ns) -> {name: `a::B`} from `using a::B;`

    # -- index --
    def run(self) -> None:
        files = self.reparsed()
        for f in files:
            self.index(f, f.root, "", None)
        for f in files:
            self.walk(f, f.root, "", None, "<module>", frozenset())

    def reparsed(self) -> list:
        """The files as the references read them. A macro that only wraps another decoration macro
        (`#define LOCKABLE THREAD_ANNOTATION_ATTRIBUTE__(lockable)`, then `class LOCKABLE Mutex {`) is blanked too, so the
        class parses. The call graph keeps its own parse, unchanged; blanking keeps every byte offset."""
        raw = getattr(self.ctx, "raw", None)
        if not raw:
            return self.ctx.files
        extra = decoration_macros((src for _, src in raw), through_calls=True) - self.ctx.decor
        if not extra:
            return self.ctx.files
        hit = re.compile(rb"(?<![\w])(?:" + b"|".join(re.escape(n) for n in extra) + rb")(?![\w(])")
        by_rel = {f.rel: f for f in self.ctx.files}
        out = []
        repo = self.ctx.repo
        for path, src in raw:
            rel = path.relative_to(repo).as_posix() if repo is not None else None
            f = by_rel.get(rel)
            if f is None:
                continue
            if hit.search(src):
                s2, root2 = parse_with_conditional_repair(_PARSER, blank_decoration_macros(src, self.ctx.decor | extra),
                                                          self.ctx.type_macros)
                if len(s2) == len(f.src):
                    f = _File(f.rel, s2, root2, f.usings)
            out.append(f)
        return out if len(out) == len(self.ctx.files) else self.ctx.files

    def _add(self, table, fqn, kind, f, node):
        defs = table.setdefault(fqn, [])
        if not any(d.rel == f.rel and d.line == node.start_point[0] + 1 for d in defs):
            defs.append(_RDef(fqn, kind, f.rel, node.start_point[0] + 1))

    def index(self, f, container, ns, cls) -> None:
        src = f.src
        for n in container.children:
            t = n.type
            if t == "namespace_definition":
                nm = n.child_by_field_name("name")
                body = n.child_by_field_name("body")
                name = _t(src, nm) if nm is not None else ""
                if body is not None:
                    self.index(f, body, f"{ns}::{name}" if ns and name else (name or ns), None)
            elif t in ("linkage_specification",):
                body = n.child_by_field_name("body")
                if body is not None:
                    self.index(f, body, ns, cls)
            elif t in ("preproc_if", "preproc_ifdef", "preproc_else", "preproc_elif", "template_declaration",
                       "declaration_list", "field_declaration_list"):
                self.index(f, n, ns, cls)
            elif t in ("declaration", "field_declaration", "type_definition", "alias_declaration"):
                if t == "type_definition":
                    for d in n.children_by_field_name("declarator"):
                        nm, _ = _strip_decl(d)
                        if nm is not None and nm.type == "type_identifier":
                            fq = self.qual(ns, cls, _t(src, nm))
                            self._add(self.types, fq, "typedef", f, nm)
                            if _same(d, nm):
                                self._alias(f, ns, cls, fq, n.child_by_field_name("type"))
                elif t == "alias_declaration":
                    nm = n.child_by_field_name("name")
                    if nm is not None:
                        fq = self.qual(ns, cls, _t(src, nm))
                        self._add(self.types, fq, "alias", f, nm)
                        ty = n.child_by_field_name("type")
                        self._alias(f, ns, cls, fq, ty.child_by_field_name("type") if ty is not None else None)
                ty = n.child_by_field_name("type")
                if ty is not None and ty.type in _CLASSY:
                    self.index_class(f, ty, ns, cls)
            elif t in _CLASSY:
                self.index_class(f, n, ns, cls)
            elif t == "using_declaration" and cls is None and not any(c.type == "namespace" for c in n.children):
                q = next((c for c in n.named_children if c.type == "qualified_identifier"), None)
                if q is not None:
                    full = re.sub(r"<[^<>]*>", "", _t(src, q)).replace(" ", "")
                    self.usedecl.setdefault((f.rel, ns), {})[full.split("::")[-1]] = full
            elif t == "function_definition":
                ty = n.child_by_field_name("type")
                if ty is not None and ty.type in _CLASSY:
                    self.index_class(f, ty, ns, cls)

    def _alias(self, f, ns, cls, fq, ty) -> None:
        """`typedef SkipList<K, C> Table;`: Table names SkipList, so `Table::Iterator` is SkipList's Iterator."""
        if ty is None or ty.type in _CLASSY or ty.type == "primitive_type":
            return
        if ty.type == "template_type":
            ty = ty.child_by_field_name("name")
        if ty is not None and ty.type in ("type_identifier", "qualified_identifier"):
            txt = re.sub(r"<[^<>]*>", "", _t(f.src, ty)).replace(" ", "")
            if txt and txt.split("::")[-1] != fq.split("::")[-1]:
                self.aliased.setdefault(fq, (f, ns, cls, txt))

    def deref(self, fq: str) -> str:
        """A typedef or alias of a class -> the class (through a chain of them); anything else as it is."""
        seen = set()
        while fq in self.aliased and fq not in seen:
            seen.add(fq)
            if fq not in self._deref:
                f, ns, cls, txt = self.aliased[fq]
                self._deref[fq] = self.find(self.types, f, ns, cls, txt)
            nxt = self._deref[fq]
            if nxt is None:
                break
            fq = nxt
        return fq

    def with_bases(self, fq: str, depth: int = 0) -> list[str]:
        """A class and the classes it derives from, nearest first: a member type is found through them."""
        if depth == 0 and fq in self._bases_memo:
            return self._bases_memo[fq]
        out = [fq]
        if depth > 6:
            return out
        for f, ns, cls, txt in self.bases.get(fq, []):
            b = self.find(self.types, f, ns, cls, txt, bases=False)
            if b is not None:
                b = self.deref(b)
                if b not in out:
                    out.extend(x for x in self.with_bases(b, depth + 1) if x not in out)
        if depth == 0:
            self._bases_memo[fq] = out
        return out

    @staticmethod
    def qual(ns, cls, name):
        if cls:
            return f"{cls}::{name}"
        return f"{ns}::{name}" if ns else name

    def index_class(self, f, n, ns, cls) -> None:
        src = f.src
        nm = n.child_by_field_name("name")
        body = n.child_by_field_name("body")
        if nm is None and body is not None and n.type == "enum_specifier":
            # `enum { kBlockSize = 4096 };`: its enumerators belong to the enclosing scope
            for e in body.named_children:
                if e.type == "enumerator":
                    en = e.child_by_field_name("name")
                    self._add(self.values, self.qual(ns, cls, _t(src, en)), "enumerator", f, en)
            return
        if nm is None or body is None:
            return
        if nm.type == "template_type":
            return                                   # a specialization: the primary template is the definition
        name = _t(src, nm)
        if nm.type == "qualified_identifier":
            scope, last = _flat_qual(src, nm)        # `struct SkipList<K, C>::Node {`: SkipList::Node
            name = f"{scope}::{_t(src, last)}" if scope and last is not None else name.replace(" ", "")
        fqn = self.qual(ns, cls, name)
        self._add(self.types, fqn, _CLASSY[n.type], f, nm if nm.type != "qualified_identifier" else _flat_qual(src, nm)[1] or nm)
        for c in n.children:
            if c.type == "base_class_clause":
                for b in c.named_children:
                    if b.type in ("type_identifier", "qualified_identifier", "template_type"):
                        txt = re.sub(r"<[^<>]*>", "", _t(src, b)).replace(" ", "")
                        self.bases.setdefault(fqn, []).append((f, ns, cls, txt))
        if n.type == "enum_specifier":
            scoped = any(c.type in ("class", "struct") for c in n.children)
            for e in body.named_children:
                if e.type == "enumerator":
                    en = e.child_by_field_name("name")
                    self._add(self.values, f"{fqn}::{_t(src, en)}", "enumerator", f, en)
                    if not scoped:
                        self._add(self.values, self.qual(ns, cls, _t(src, en)), "enumerator", f, en)
            return
        self.index(f, body, ns, fqn)

    # -- lookup --
    def scopes(self, f, ns, cls):
        """Prefixes a name written here is looked up under, innermost first."""
        out = []
        if cls:
            parts = cls.split("::")
            nsparts = ns.split("::") if ns else []
            for i in range(len(parts), len(nsparts), -1):
                out.append("::".join(parts[:i]))
            # an out-of-line member's class may sit in another namespace than the file's
        parts = ns.split("::") if ns else []
        for i in range(len(parts), -1, -1):
            out.append("::".join(parts[:i]))
        for u in f.usings.get(ns, []) + (f.usings.get("", []) if ns else []):
            out.append(u.lstrip(":"))
        return list(dict.fromkeys(out))

    def find(self, table, f, ns, cls, name, bases=True):
        if name.startswith("::"):
            return table.get(name[2:]) and name[2:]
        for p in self.scopes(f, ns, cls):
            for q in (self.with_bases(p) if bases and p in self.bases else (p,)):
                fq = f"{q}::{name}" if q else name
                if fq in table:
                    return fq
        # `using leveldb::Slice;` in this file brings Slice into the namespace it is written in
        head, _, rest = name.partition("::")
        parts = ns.split("::") if ns else []
        for i in range(len(parts), -1, -1):
            full = self.usedecl.get((f.rel, "::".join(parts[:i])), {}).get(head)
            if full is not None:
                fq = full.lstrip(":") + (f"::{rest}" if rest else "")
                if fq in table:
                    return fq
                if rest:
                    base = self.deref(full.lstrip(":"))
                    if f"{base}::{rest}" in table:
                        return f"{base}::{rest}"
        return None

    def pick(self, defs, f, elaborated=False):
        if not defs:
            return None
        # `typedef struct X X;`: `struct X` names the struct, a plain `X` the typedef (clang's lookup does the same)
        tagged = [d for d in defs if d.kind not in ("typedef", "alias")]
        named = [d for d in defs if d.kind in ("typedef", "alias")]
        if elaborated and tagged:
            defs = tagged
        elif not elaborated and named and tagged and len({d.fqn for d in defs}) == 1:
            defs = named
        if len(defs) == 1:
            return defs[0]
        here = [d for d in defs if d.rel == f.rel]
        if len(here) == 1:
            return here[0]
        heads = [d for d in defs if not d.rel.endswith((".cc", ".cpp", ".cxx", ".c++"))]
        if len(heads) > 1:
            # a header nothing includes (`port/port_example.h`, documentation) is not what the build compiles
            heads = [d for d in heads if self.is_included(d.rel)]
        return heads[0] if len(heads) == 1 else None

    def is_included(self, rel: str) -> bool:
        if self._included is None:
            inc = set()
            for _, src in (getattr(self.ctx, "raw", None) or []):
                inc.update(m.group(1).decode(errors="ignore") for m in _INCLUDE.finditer(src))
            self._included = inc
        return any(rel == i or rel.endswith("/" + i) for i in self._included)

    def find_fn(self, f, ns, cls, name):
        """A free function or a method of an enclosing class, by name: its definition, or its one declaration."""
        cands = None
        if cls:
            c = self.ctx.classes.get(cls)
            while c is not None and cands is None:
                if name in c.methods:
                    cands = c.methods[name]
                break
        if cands is None:
            for p in self.scopes(f, ns, None):
                fq = f"{p}::{name}" if p else name
                if fq in self.ctx.free:
                    cands = self.ctx.free[fq]
                    break
        if not cands:
            return None
        if len({c.sig for c in cands}) > 1:
            return None                              # overloads: which one is meant depends on the target type
        defs = [c for c in cands if c.is_def]
        if len(defs) == 1:
            return defs[0]
        return cands[0] if not defs and len(cands) == 1 else None

    # -- emit --
    def out(self, f, holder, node, rel, line, dst, kind, conf="resolved"):
        key = (f.rel, node.start_byte, rel, line, kind)
        if key in self.seen:
            return
        self.seen.add(key)
        self.graph.ref(RefEdge(f.rel, holder, node.start_point[0] + 1, rel, dst, kind, conf, line, node.start_point[1]))

    def type_at(self, f, holder, node, name, ns, cls, kind="type_ref", elaborated=False) -> bool:
        fq = self.find(self.types, f, ns, cls, name)
        d = self.pick(self.types.get(fq, []), f, elaborated) if fq else None
        if d is None:
            self.graph.ref_miss(fq is None)
            return False
        self.out(f, holder, node, d.rel, d.line, d.fqn, kind)
        return True

    # -- walk --
    def walk(self, f, container, ns, cls, holder, hidden) -> None:
        src = f.src
        stack = [(c, ns, cls, holder, hidden) for c in reversed(container.children)]
        while stack:
            n, ns, cls, holder, hidden = stack.pop()
            t = n.type
            if t == "field_identifier" and n.parent is not None and n.parent.type == "field_initializer" and cls:
                # `: EnvWrapper(base_env)`: a base class's constructor named in the initializer list
                name = _t(src, n)
                fq = self.find(self.types, f, ns, cls, name)
                if fq is not None and fq != cls and fq in self.with_bases(cls):
                    d = self.pick(self.types[fq], f)
                    if d is not None:
                        self.out(f, holder, n, d.rel, d.line, d.fqn, "type_ref")
                continue
            if t in ("comment", "string_literal", "raw_string_literal", "char_literal", "preproc_include",
                     "preproc_def", "preproc_function_def", "preproc_call", "using_declaration_namespace",
                     "namespace_alias_definition", "field_identifier", "this", "number_literal"):
                continue
            if t in ("preproc_if", "preproc_elif", "preproc_ifdef"):
                cond = n.child_by_field_name("condition") or n.child_by_field_name("name")
                stack.extend((c, ns, cls, holder, hidden) for c in reversed(n.children) if not _same(c, cond))
                continue
            if t == "using_declaration" and any(c.type == "namespace" for c in n.children):
                continue
            if t == "using_declaration":
                # `using leveldb::Snapshot;`: the type (or the function, enumerator) it brings in
                q = next((c for c in n.named_children if c.type in ("qualified_identifier", "identifier")), None)
                if q is not None and q.type == "qualified_identifier":
                    scope, last = _flat_qual(src, q)
                    if last is not None and last.type in ("identifier", "type_identifier"):
                        self.qualified_type(f, holder, q, ns, cls, hidden, scope_only=True)
                        fq = self.find(self.types, f, ns, cls, f"{scope}::{_t(src, last)}")
                        d = self.pick(self.types.get(fq, []), f) if fq else None
                        if d is not None:
                            self.out(f, holder, last, d.rel, d.line, d.fqn, "type_ref")
                        elif fq is None:
                            self.value_at(f, holder, last, f"{scope}::{_t(src, last)}", ns, cls)
                continue
            if t == "namespace_definition":
                nm = n.child_by_field_name("name")
                body = n.child_by_field_name("body")
                name = _t(src, nm) if nm is not None else ""
                if body is not None:
                    inner = f"{ns}::{name}" if ns and name else (name or ns)
                    stack.extend((c, inner, None, holder, hidden) for c in reversed(body.children))
                continue
            if t == "type_definition":
                for d in n.children_by_field_name("declarator"):
                    nm, _ = _strip_decl(d)
                    if nm is not None:
                        self.declared.add((f.rel, nm.start_byte))
            elif t == "alias_declaration":
                nm = n.child_by_field_name("name")
                if nm is not None:
                    self.declared.add((f.rel, nm.start_byte))
            if t == "template_declaration":
                params = n.child_by_field_name("parameters")
                names = set()
                for p in (params.named_children if params is not None else []):
                    for c in p.named_children:
                        if c.type in ("type_identifier", "identifier"):
                            names.add(_t(src, c))
                            names.add("<tp>" + _t(src, c))   # a template parameter, which can open a scope
                inner = hidden | names
                stack.extend((c, ns, cls, holder, inner) for c in reversed(n.children) if not _same(c, params))
                if params is not None:            # default template arguments still name types
                    stack.extend((c, ns, cls, holder, inner) for c in params.named_children)
                continue
            if t in _CLASSY:
                nm = n.child_by_field_name("name")
                body = n.child_by_field_name("body")
                if nm is None:
                    stack.extend((c, ns, cls, holder, hidden) for c in reversed(n.children))
                    continue
                name = _t(src, nm).split("<")[0].replace(" ", "")
                if body is None:
                    par, nxt = n.parent, n.next_sibling
                    if par is not None and par.type != "friend_declaration" and (
                            (par.type in ("declaration", "field_declaration") and
                             par.child_by_field_name("declarator") is None) or (nxt is not None and nxt.type == ";")):
                        continue                     # `class Foo;`: a forward declaration declares, it does not use
                    # `struct Foo* p`: an elaborated use
                    if nm.type in ("type_identifier", "qualified_identifier") and name not in hidden:
                        self.qualified_type(f, holder, nm, ns, cls, hidden, elaborated=True)
                    continue
                fqn = self.qual(ns, cls, name)
                if nm.type == "qualified_identifier":
                    # `struct SkipList<K, C>::Node {`: the enclosing class is a reference; the body is Node's
                    scope, last = _flat_qual(src, nm)
                    if scope and last is not None:
                        sfq = self.find(self.types, f, ns, cls, scope)
                        name = _t(src, last)
                        fqn = f"{sfq}::{name}" if sfq else self.qual(ns, cls, f"{scope}::{name}")
                        self.qualified_type(f, holder, nm, ns, cls, hidden, scope_only=True)
                if nm.type == "template_type":
                    stack.append((nm.child_by_field_name("arguments"), ns, cls, holder, hidden))
                for c in n.children:
                    if c.type == "base_class_clause":
                        for b in c.named_children:
                            if b.type in ("type_identifier", "qualified_identifier", "template_type"):
                                self.qualified_type(f, name, b, ns, cls, hidden, last_kind="inherits")
                if n.type == "enum_specifier":
                    stack.extend((c, ns, cls, name, hidden) for c in reversed(body.children))
                    continue
                stack.extend((c, ns, fqn, name, hidden) for c in reversed(body.children))
                continue
            if t in ("function_definition", "lambda_expression") or (t in ("declaration", "field_declaration") and
                                                                      self.fn_declarator(n) is not None):
                self.function(f, n, ns, cls, holder, hidden, stack)
                continue
            if t in ("type_identifier", "qualified_identifier", "template_type"):
                self.qualified_type(f, holder, n, ns, cls, hidden)
                continue
            if t == "identifier":
                self.ident(f, holder, n, ns, cls, hidden)
                continue
            stack.extend((c, ns, cls, holder, hidden) for c in reversed(n.children))

    @staticmethod
    def fn_declarator(n):
        d = n.child_by_field_name("declarator")
        _, fdecl = _strip_decl(d)
        return fdecl

    def function(self, f, n, ns, cls, holder, hidden, stack) -> None:
        """A function (or a lambda): its name's class scope, its locals hidden inside it, its types and body."""
        src = f.src
        if n.type == "lambda_expression":
            local = hidden | _cpp_locals(src, n)
            stack.extend((c, ns, cls, holder, local) for c in reversed(n.children))
            return
        d = n.child_by_field_name("declarator")
        name_n, fdecl = _strip_decl(d)
        inner_cls, fn_holder = cls, holder
        if name_n is not None and name_n.type == "qualified_identifier":
            scope_txt, last = _flat_qual(src, name_n)
            fq = self.find(self.types, f, ns, cls, scope_txt) if scope_txt else None
            if fq is not None:
                inner_cls = fq
            # the class (and namespaces) a member definition is written under: `Status DBImpl::Get(...)`
            self.qualified_type(f, holder, name_n, ns, cls, hidden, scope_only=True)
            if last is not None:
                fn_holder = f"{scope_txt.split('::')[-1]}::{_t(src, last)}" if scope_txt else _t(src, last)
        elif name_n is not None and name_n.type in ("identifier", "field_identifier"):
            fn_holder = f"{cls.split('::')[-1]}::{_t(src, name_n)}" if cls else _t(src, name_n)
        elif name_n is not None and name_n.type == "destructor_name":
            fn_holder = f"{cls.split('::')[-1]}::{_t(src, name_n)}" if cls else _t(src, name_n)
        # a constructor's or destructor's name names its class (`Writer(...)`, `~Writer()`, `DBImpl::~DBImpl()`)
        own = inner_cls if name_n is not None and name_n.type == "qualified_identifier" else cls
        nm_n = last if name_n is not None and name_n.type == "qualified_identifier" else name_n
        if own and nm_n is not None:
            word = nm_n.named_children[0] if nm_n.type == "destructor_name" and nm_n.named_children else nm_n
            if word.type in ("identifier", "field_identifier", "type_identifier") and _t(src, word) == own.split("::")[-1]:
                cdef = self.pick(self.types.get(own, []), f, elaborated=True)
                if cdef is not None:
                    self.out(f, fn_holder if n.type == "function_definition" else holder, word, cdef.rel, cdef.line,
                             cdef.fqn, "type_ref")
        local = hidden | _cpp_locals(src, n)
        if n.type != "function_definition":
            fn_holder = holder                       # a declaration: its types belong to where it is written
        for c in n.children:
            if _same(c, d):
                # the parameters' types, not the declared name
                params = fdecl.child_by_field_name("parameters") if fdecl is not None else None
                if params is not None:
                    stack.append((params, ns, inner_cls, fn_holder, local))
                if c.type == "init_declarator" and c.child_by_field_name("value") is not None:
                    stack.append((c.child_by_field_name("value"), ns, cls, holder, hidden))   # `void (*fp)() = f;`
                for x in (fdecl.children if fdecl is not None else []):
                    if x.type in ("trailing_return_type", "noexcept", "throw_specifier"):
                        stack.append((x, ns, inner_cls, fn_holder, local))
                continue
            stack.append((c, ns, inner_cls, fn_holder, local))

    def qualified_type(self, f, holder, n, ns, cls, hidden, last_kind="type_ref", scope_only=False,
                       elaborated=False) -> None:
        """`a::B::C<D>`: each class along the path, then the type itself; template arguments walked."""
        src = f.src
        if n.type == "template_type":
            nm = n.child_by_field_name("name")
            args = n.child_by_field_name("arguments")
            if nm is not None:
                self.qualified_type(f, holder, nm, ns, cls, hidden, last_kind)
            if args is not None:
                self.walk(f, args, ns, cls, holder, hidden)
            return
        if n.type == "type_identifier":
            name = _t(src, n)
            if name not in hidden and (f.rel, n.start_byte) not in self.declared:
                self.type_at(f, holder, n, name, ns, cls, last_kind, elaborated)
            return
        if n.type != "qualified_identifier":
            if n.type == "namespace_identifier":
                return
            self.walk(f, n, ns, cls, holder, hidden)
            return
        # the chain of segments: scope nodes and the last name
        segs = []
        cur = n
        while cur is not None and cur.type == "qualified_identifier":
            sc = cur.child_by_field_name("scope")
            if sc is not None:
                segs.append(sc)
            cur = cur.child_by_field_name("name")
        if cur is not None and not scope_only:
            segs.append(cur)
        path = ""
        lead = _t(src, n).startswith("::")
        for i, sg in enumerate(segs):
            st = sg.type
            name_node = sg.child_by_field_name("name") if st in ("template_type", "template_function") else sg
            if name_node is None:
                return
            name = _t(src, name_node)
            path = f"{path}::{name}" if path else (("::" if lead else "") + name)
            last = i == len(segs) - 1 and not scope_only
            if st in ("template_type", "template_function"):
                args = sg.child_by_field_name("arguments")
                if args is not None:
                    self.walk(f, args, ns, cls, holder, hidden)
            if i == 0 and "<tp>" + name in hidden:
                return                               # `T::value_type`: a template parameter's member
            if st == "namespace_identifier":
                # the grammar cannot tell a namespace from a class in a scope: a class here is a reference
                fq = self.find(self.types, f, ns, cls, path)
                d = self.pick(self.types.get(fq, []), f) if fq else None
                if d is not None:
                    self.out(f, holder, sg, d.rel, d.line, d.fqn, "type_ref")
                    path = self.deref(fq)
                continue
            if i == 0 and "<tp>" + name in hidden:
                return
            if st in ("type_identifier", "template_type") or (not last and st == "identifier"):
                fq = self.find(self.types, f, ns, cls, path)
                d = self.pick(self.types.get(fq, []), f, elaborated and last) if fq else None
                if d is not None:
                    self.out(f, holder, name_node, d.rel, d.line, d.fqn, last_kind if last else "type_ref")
                    path = self.deref(fq) if not last else fq
                elif last or st != "identifier":
                    self.graph.ref_miss(fq is None)
            elif last and st in ("identifier", "template_function", "destructor_name", "operator_name"):
                self.value_at(f, holder, sg, path, ns, cls)

    def value_at(self, f, holder, node, path, ns, cls) -> None:
        """A name in an expression, as written (`RED`, `Color::RED`, `ns::fn`): an enumerator, or a function used as a
        value."""
        p = node.parent
        while p is not None and p.type == "qualified_identifier":
            node_top, p = p, p.parent
        top = node
        while top.parent is not None and top.parent.type == "qualified_identifier":
            top = top.parent
        if top.parent is not None and top.parent.type == "call_expression" and _same(top.parent.child_by_field_name("function"), top):
            return                                   # a call: the call graph's
        fq = self.find(self.values, f, ns, cls, path)
        if fq:
            d = self.pick(self.values[fq], f)
            if d is not None:
                self.out(f, holder, node, d.rel, d.line, d.fqn, "value_ref")
            return
        if "::" in path.strip(":"):
            head, _, name = path.rpartition("::")
            fqc = self.find(self.types, f, ns, cls, head)
            c = self.ctx.classes.get(fqc) if fqc else None
            if c is not None and name in c.methods:
                fn = self._one(c.methods[name])
                if fn is not None:
                    self.out(f, holder, node, fn.rel, fn.line, f"{c.name}::{fn.name}", "value_ref")
                return
            fn = None
            for pfx in self.scopes(f, ns, None):
                fq2 = f"{pfx}::{path.lstrip(':')}" if pfx else path.lstrip(":")
                if fq2 in self.ctx.free:
                    fn = self._one(self.ctx.free[fq2])
                    break
        else:
            fn = self.find_fn(f, ns, cls, path)
        if fn is not None:
            self.out(f, holder, node, fn.rel, fn.line, f"{fn.owner.split('::')[-1]}::{fn.name}" if fn.owner else fn.name,
                     "value_ref")

    @staticmethod
    def _one(cands):
        if len({c.sig for c in cands}) > 1:
            return None
        defs = [c for c in cands if c.is_def]
        return defs[0] if len(defs) == 1 else (cands[0] if not defs and len(cands) == 1 else None)

    def ident(self, f, holder, n, ns, cls, hidden) -> None:
        src = f.src
        name = _t(src, n)
        if name in hidden:
            return
        p = n.parent
        pt = p.type if p is not None else ""
        # a name being declared
        if pt in ("init_declarator", "pointer_declarator", "reference_declarator", "array_declarator",
                  "function_declarator", "parameter_declaration", "optional_parameter_declaration", "declaration",
                  "field_declaration", "enumerator", "labeled_statement", "goto_statement", "structured_binding_declarator",
                  "parenthesized_declarator", "attributed_declarator", "type_parameter_declaration",
                  "optional_type_parameter_declaration", "variadic_parameter_declaration", "for_range_loop",
                  "field_initializer", "field_designator", "namespace_definition", "preproc_params"):
            if not (pt == "init_declarator" and not _same(p.child_by_field_name("declarator"), n)) and \
                    not (pt == "array_declarator" and _same(p.child_by_field_name("size"), n)) and \
                    not (pt == "field_declaration" and _same(p.child_by_field_name("default_value"), n)) and \
                    not (pt == "for_range_loop" and not _same(p.child_by_field_name("declarator"), n)) and \
                    not (pt == "enumerator" and not _same(p.child_by_field_name("name"), n)):
                return
        if pt == "call_expression" and _same(p.child_by_field_name("function"), n):
            # `Foo(x)` constructing a class is a use of the class; a function call is the call graph's
            fq = self.find(self.types, f, ns, cls, name)
            if fq and self.find_fn(f, ns, cls, name) is None:
                d = self.pick(self.types[fq], f)
                if d is not None:
                    self.out(f, holder, n, d.rel, d.line, d.fqn, "type_ref")
            return
        if pt == "field_initializer" or (pt == "field_initializer_list"):
            return
        fq = self.find(self.types, f, ns, cls, name)
        if fq and self.find(self.values, f, ns, cls, name) is None:
            fn = self.find_fn(f, ns, cls, name)
            if fn is None or fn.name == fq.split("::")[-1]:
                d = self.pick(self.types[fq], f)
                if d is not None:
                    self.out(f, holder, n, d.rel, d.line, d.fqn, "type_ref")
                else:
                    self.graph.ref_miss(False)
                return
        self.value_at(f, holder, n, name, ns, cls)


def _same(a, b) -> bool:
    return a is not None and b is not None and a.start_byte == b.start_byte and a.end_byte == b.end_byte and a.type == b.type


def _cpp_locals(src: bytes, fn: Node) -> frozenset:
    """Parameters and locals of a function or lambda: a name they declare hides a value of the same name."""
    names = set()
    stack = [fn]
    while stack:
        n = stack.pop()
        t = n.type
        if t in ("parameter_declaration", "optional_parameter_declaration", "declaration", "for_range_loop",
                 "condition_clause", "init_statement"):
            for d in n.children_by_field_name("declarator"):
                nm, _ = _strip_decl(d)
                if nm is not None and nm.type == "identifier":
                    names.add(_t(src, nm))
                elif nm is not None and nm.type == "structured_binding_declarator":
                    names.update(_t(src, x) for x in nm.named_children if x.type == "identifier")
        elif t == "lambda_capture_specifier":
            for x in n.named_children:
                if x.type == "identifier":
                    names.add(_t(src, x))
        if t in ("class_specifier", "struct_specifier") and n is not fn:
            continue
        stack.extend(n.children)
    return frozenset(names)
