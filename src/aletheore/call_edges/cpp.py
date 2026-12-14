"""C++ call-edge extraction (scoped subset): free functions and methods by namespace/class scope, declared-type
receivers, `this`, base classes and arity-based overload selection. Constructors, operators, ADL and template
deduction beyond a declared type are left unresolved."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .c import _macro_callees
from .model import CallEdge, CallGraph, blank_decoration_macros, decoration_macros, parse_with_conditional_repair, source_files, type_parameter_macros

_PARSER = Parser(_g.CPP_LANGUAGE)
_EXTS = {".cc", ".cpp", ".cxx", ".c++", ".hpp", ".hh", ".hxx", ".h", ".ipp", ".tpp", ".inl"}
_SEQ = {"vector", "array", "list", "deque", "set", "unordered_set", "span", "initializer_list", "forward_list"}
_SMART = {"unique_ptr", "shared_ptr", "weak_ptr", "optional", "reference_wrapper"}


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


class _Ctx:
    def __init__(self, graph: CallGraph):
        self.graph = graph
        self.files: list[_File] = []
        self.classes: dict[str, _Cls] = {}
        self.free: dict[str, list[_Fn]] = {}        # fqn -> overloads
        self.deferring = True
        self.deferred: list = []
        self.macros: set[str] = set()
        self.macro_bodies: dict[str, tuple[set[str], str]] = {}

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
        elif t == "function_definition":
            self.index_function(f, n, ns, cls, True)
        elif t == "declaration":
            if cls is None:
                self.index_function(f, n, ns, cls, False)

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

    def lookup_class(self, name: str, ns: str, cls: _Cls | None) -> str | None:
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
        for p in (params.named_children if params is not None else []):
            if p.type in ("parameter_declaration", "optional_parameter_declaration"):
                pn, _ = _strip_decl(p.child_by_field_name("declarator"))
                if pn is not None and pn.type == "identifier":
                    env.vars[_t(src, pn)] = self.resolve_class(p.child_by_field_name("type"), fn_ns, owner)
                    el = self.elem_class(p.child_by_field_name("type"), fn_ns, owner)
                    if el:
                        env.vars["[]" + _t(src, pn)] = el
        body = n.child_by_field_name("body")
        if body is not None:
            self.visit(body, env, qual, fn_ns, owner)

    def visit(self, n: Node, env: _Scope, caller: str, ns: str, cls: _Cls | None) -> None:
        t = n.type
        src = self.src
        if t in ("compound_statement", "for_statement", "for_range_loop", "if_statement", "while_statement", "lambda_expression", "switch_statement", "catch_clause"):
            env = env.child()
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
                        el = self.elem_class(ty_node, ns, cls)
                        if el:
                            env.vars["[]" + _t(src, pn)] = el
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
        if t == "call_expression":
            self.one_call(n, env, caller, ns, cls)
        for c in n.children:
            self.visit(c, env, caller, ns, cls)

    def range_elem(self, e: Node | None, env: _Scope, ns: str, cls: _Cls | None) -> str | None:
        if e is None:
            return None
        if e.type == "identifier":
            found, ty = env.lookup("[]" + _t(self.src, e))
            if found:
                return ty
            if cls is not None:
                fld = cls.fields.get(_t(self.src, e))
                if fld is not None:
                    return _Walker(self.ctx, fld[1]).elem_class(fld[0], cls.ns, cls)
        if e.type == "field_expression":
            recv = self.type_of(e.child_by_field_name("argument"), env, ns, cls, 1)
            fld_n = e.child_by_field_name("field")
            c = self.ctx.classes.get(recv) if recv else None
            if c is not None and fld_n is not None and _t(self.src, fld_n) in c.fields:
                node, f = c.fields[_t(self.src, fld_n)][:2]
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
        if t == "call_expression":
            tgt = self.callee(e, env, ns, cls, depth + 1)
            if tgt is not None and tgt.ret is not None:
                ow = self.ctx.classes.get(tgt.owner) if tgt.owner else None
                return _Walker(self.ctx, tgt.file).resolve_class(tgt.ret, tgt.ns, ow)
            fn = e.child_by_field_name("function")
            if fn is not None and fn.type in ("identifier", "qualified_identifier", "template_function"):
                nm = fn.child_by_field_name("name") if fn.type == "template_function" else fn
                return self.lookup_class(_t(src, nm).replace(" ", ""), ns, cls) if nm is not None else None  # Foo(...) temporary
        return None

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
        if fn.type == "template_function":
            fn = fn.child_by_field_name("name") or fn
        if fn.type == "identifier":
            name = _t(src, fn)
            if name in self.ctx.macros:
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
                for u in self.f.usings.get(ns, []) + self.f.usings.get("", []):
                    cands = self.ctx.free.get(f"{u}::{name}", [])
                    if cands:
                        break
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
        fn = call.child_by_field_name("function")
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
