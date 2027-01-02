"""C# call-edge extraction: namespaces, partial types, declared types, lexical scopes, extension methods,
optional/params-aware overload selection. Uncertain targets stay unresolved."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .model import CallEdge, CallGraph, RefEdge, RefsOnlyGraph, parse_with_conditional_repair, source_files

_PARSER = Parser(_g.CSHARP_LANGUAGE)
_DEFINES: frozenset = frozenset()   # conditional-compilation symbols treated as defined during one extraction
_TYPE_DECLS = ("class_declaration", "struct_declaration", "interface_declaration", "enum_declaration", "record_declaration", "record_struct_declaration")
_ALIAS = {"String": "string", "Int32": "int", "Int64": "long", "Int16": "short", "Byte": "byte", "SByte": "sbyte", "UInt32": "uint", "UInt64": "ulong",
          "UInt16": "ushort", "Boolean": "bool", "Double": "double", "Single": "float", "Char": "char", "Object": "object", "Decimal": "decimal"}
_PRIMS = {"int", "long", "short", "byte", "sbyte", "uint", "ulong", "ushort", "bool", "double", "float", "char", "decimal"}
_WIDEN = {"sbyte": {"short", "int", "long", "float", "double", "decimal"}, "byte": {"short", "ushort", "int", "uint", "long", "ulong", "float", "double", "decimal"},
          "short": {"int", "long", "float", "double", "decimal"}, "ushort": {"int", "uint", "long", "ulong", "float", "double", "decimal"},
          "int": {"long", "float", "double", "decimal"}, "uint": {"long", "ulong", "float", "double", "decimal"}, "long": {"float", "double", "decimal"},
          "ulong": {"float", "double", "decimal"}, "char": {"ushort", "int", "uint", "long", "ulong", "float", "double", "decimal"}, "float": {"double"}}


def _t(src: bytes, n: Node) -> str:
    return src[n.start_byte:n.end_byte].decode(errors="ignore")


@dataclass
class _M:
    name: str
    line: int
    params: list            # list of (type_node|None, has_default, is_params)
    ret: Node | None
    static: bool
    owner: str
    tparams: set = field(default_factory=set)
    ext_this: Node | None = None
    rel: str = ""
    file: object = None


@dataclass
class _Type:
    fqn: str
    name: str
    rel: str
    kind: str
    outer: str | None
    line: int
    ns: str
    bases: list = field(default_factory=list)      # (type node, file)
    methods: dict[str, list[_M]] = field(default_factory=dict)
    ctors: list[_M] = field(default_factory=list)
    fields: dict[str, tuple] = field(default_factory=dict)   # name -> (type node|None, file) | ("enum", fqn)
    nested: dict[str, str] = field(default_factory=dict)
    tparams: set = field(default_factory=set)
    is_static: bool = False
    files: list = field(default_factory=list)
    ambiguous: bool = False
    proj: str = ""


@dataclass
class _File:
    rel: str
    src: bytes
    root: Node
    usings: list[str] = field(default_factory=list)
    static_usings: list[str] = field(default_factory=list)
    proj: str = ""


def _qname(src: bytes, n: Node) -> str:
    return _t(src, n).replace(" ", "").replace("\n", "")



def _cond(src: bytes, n: Node | None) -> bool:
    """Evaluate a #if condition with no symbols defined (what a default Roslyn parse sees)."""
    if n is None:
        return False
    t = n.type
    if t == "identifier":
        return _t(src, n) in _DEFINES
    if t in ("boolean_literal", "true", "false"):
        return _t(src, n) == "true"
    if t == "parenthesized_expression" and n.named_children:
        return _cond(src, n.named_children[0])
    if t == "unary_expression":
        arg = n.child_by_field_name("argument") or (n.named_children[-1] if n.named_children else None)
        return not _cond(src, arg)
    if t == "binary_expression":
        op = _t(src, n.child_by_field_name("operator")) if n.child_by_field_name("operator") is not None else ""
        l, r = n.child_by_field_name("left"), n.child_by_field_name("right")
        if op == "&&":
            return _cond(src, l) and _cond(src, r)
        if op == "||":
            return _cond(src, l) or _cond(src, r)
    return False


def _flat(src: bytes, node: Node):
    """Children of node with #if/#elif/#else resolved to the active branch."""
    for c in node.children:
        t = c.type
        if t in ("preproc_if", "preproc_elif"):
            if _cond(src, c.child_by_field_name("condition")):
                for x in c.children:
                    if x.is_named and x.type not in ("preproc_elif", "preproc_else") and x.start_byte != (c.child_by_field_name("condition").start_byte if c.child_by_field_name("condition") is not None else -1):
                        yield from _flat_one(src, x)
            else:
                alt = c.child_by_field_name("alternative")
                if alt is not None:
                    yield from _flat_alt(src, alt)
        elif t in ("preproc_region", "preproc_endregion", "preproc_pragma", "preproc_nullable", "preproc_define", "preproc_undef", "preproc_line"):
            continue
        else:
            yield c


def _flat_one(src: bytes, x: Node):
    if x.type in ("preproc_if",):
        class _W:  # wrap a single preproc node as a parent
            children = [x]
        yield from _flat(src, _W)
    elif x.type in ("preproc_region", "preproc_endregion", "preproc_pragma", "preproc_nullable", "preproc_define", "preproc_undef", "preproc_line"):
        return
    else:
        yield x


def _flat_alt(src: bytes, alt: Node):
    if alt.type == "preproc_elif":
        if _cond(src, alt.child_by_field_name("condition")):
            for x in alt.children:
                if x.is_named and x.type not in ("preproc_elif", "preproc_else") and x.start_byte != alt.child_by_field_name("condition").start_byte:
                    yield from _flat_one(src, x)
        else:
            nxt = alt.child_by_field_name("alternative")
            if nxt is not None:
                yield from _flat_alt(src, nxt)
    elif alt.type == "preproc_else":
        for x in alt.children:
            if x.is_named:
                yield from _flat_one(src, x)


def _iter_decls(node: Node, ns: str, src: bytes, extra: tuple = ()):
    """Yield (decl_node, namespace) for every type declared under node, honouring file-scoped namespaces and
    #if blocks. Members the parser stranded at namespace level (after an error) are yielded too, tagged by type."""
    cur = ns
    for c in _flat(src, node):
        t = c.type
        if t == "file_scoped_namespace_declaration":
            nm = _qname(src, c.child_by_field_name("name"))
            cur = f"{ns}.{nm}" if ns else nm
        elif t == "namespace_declaration":
            nm = _qname(src, c.child_by_field_name("name"))
            full = f"{cur}.{nm}" if cur else nm
            body = c.child_by_field_name("body")
            if body is not None:
                yield from _iter_decls(body, full, src, extra)
        elif t in _TYPE_DECLS or t in _ORPHAN_MEMBERS or t in extra:
            yield c, cur


_ORPHAN_MEMBERS = ("method_declaration", "property_declaration", "field_declaration", "constructor_declaration")


def _collect_usings(f: _File) -> None:
    src = f.src
    stack = [f.root]
    while stack:
        n = stack.pop()
        for c in n.children:
            if c.type == "using_directive":
                static = any(x.type == "static" for x in c.children)
                alias = c.child_by_field_name("name")
                q = next((x for x in c.children if x.type in ("qualified_name", "identifier") and (alias is None or x.start_byte != alias.start_byte)), None)
                if q is None or alias is not None:
                    continue
                (f.static_usings if static else f.usings).append(_qname(src, q))
            elif c.type in ("namespace_declaration", "declaration_list", "file_scoped_namespace_declaration"):
                stack.append(c)


_DELEGATES = {"Func", "Action", "Predicate", "Comparison", "Expression", "Delegate", "Converter"}
_PRIM_NAMES = {"String": "string", "Int32": "int", "Int64": "long", "Int16": "short", "UInt32": "uint", "UInt64": "ulong", "Double": "double",
               "Single": "float", "Boolean": "bool", "Char": "char", "Byte": "byte", "Decimal": "decimal", "Object": "object"}


def _canon_prim(name: str) -> str:
    name = name.replace("global::", "").replace("System.", "").rstrip("?")
    return _PRIM_NAMES.get(name, name)


def _namespaces_of(f: _File) -> list[str]:
    out = []
    stack = [f.root]
    while stack:
        n = stack.pop()
        for c in n.children:
            if c.type in ("namespace_declaration", "file_scoped_namespace_declaration"):
                nm = c.child_by_field_name("name")
                if nm is not None:
                    out.append(_qname(f.src, nm))
                stack.append(c)
            elif c.type == "declaration_list":
                stack.append(c)
    return out


def _relative_usings(f: _File) -> None:
    """`using Internal;` inside `namespace FluentValidation;` also means `FluentValidation.Internal`."""
    extra = []
    for ns in _namespaces_of(f):
        parts = ns.split(".")
        for u in f.usings:
            if "." in u and u.split(".")[0] == parts[0]:
                continue
            for k in range(1, len(parts) + 1):
                extra.append(".".join(parts[:k]) + "." + u)
    f.usings.extend(x for x in dict.fromkeys(extra) if x not in f.usings)


def _project_of(repo: Path, path: Path, cache: dict) -> str:
    d = path.parent
    chain = []
    while True:
        if d in cache:
            res = cache[d]
            break
        chain.append(d)
        if any(d.glob("*.csproj")):
            res = str(d)
            break
        if d == repo or d.parent == d:
            res = ""
            break
        d = d.parent
    for c in chain:
        cache[c] = res
    return res


def _arity(src: bytes, node: Node) -> int:
    tpl = next((c for c in node.children if c.type == "type_parameter_list"), None)
    return len(tpl.named_children) if tpl is not None else 0


def _key(name: str, arity: int) -> str:
    return f"{name}`{arity}" if arity else name


def extract_csharp(repo: Path, graph: CallGraph, defines=()) -> None:
    global _DEFINES
    saved, _DEFINES = _DEFINES, frozenset(defines)
    try:
        _extract_csharp(repo, graph)
    finally:
        _DEFINES = saved


def _extract_csharp(repo: Path, graph: CallGraph) -> None:
    types: dict[str, _Type] = {}
    files: list[_File] = []
    exts: dict[str, list[_M]] = {}
    proj_cache: dict = {}
    for path in source_files(repo, {".cs"}):
        try:
            src = path.read_bytes()
        except OSError:
            continue
        src, root = parse_with_conditional_repair(_PARSER, src)
        f = _File(path.relative_to(repo).as_posix(), src, root)
        f.proj = _project_of(repo, path, proj_cache)
        _collect_usings(f)
        _relative_usings(f)
        files.append(f)
        last = None
        for decl, ns in _iter_decls(root, "", src):
            if decl.type in _ORPHAN_MEMBERS:
                if last is not None:
                    _index_member(f, decl, last, types, exts)
                continue
            last = _index_type(f, decl, None, ns, types, exts)
    ctx = _Ctx(types, exts, graph)
    for f in files:
        w = _Walker(f, ctx)
        last = None
        for decl, ns in _iter_decls(f.root, "", f.src, ("delegate_declaration",)):
            w.ns = ns
            if decl.type == "delegate_declaration":
                w.ref_signature(decl, _Scope(None), w.decl_holder(decl, ns))
                continue
            if decl.type in _ORPHAN_MEMBERS:
                if last is not None:
                    w.chain.append(last)
                    w.visit_member(decl, last, _Scope(None))
                    w.chain.pop()
                continue
            last = w.visit_type(decl, ns)
        # Top-level statements (`Program.cs` without a Main) run in a synthesized entry point.
        top_env = _Scope(None)
        w.chain = []
        for c in f.root.children:
            lf = c.named_children[0] if c.type == "global_statement" and c.named_children else None
            if lf is not None and lf.type == "local_function_statement" and lf.child_by_field_name("name") is not None:
                nm = lf.child_by_field_name("name")
                top_env.vars[_t(f.src, nm)] = ("F", _M(_t(f.src, nm), nm.start_point[0] + 1, [], None, False, ""))
        for c in f.root.children:
            if c.type == "global_statement":
                w.visit(c, top_env, "<top-level>")


class _Ctx:
    def __init__(self, types, exts, graph):
        self.types = types
        self.exts = exts
        self.graph = graph


def _index_type(f: _File, node: Node, outer: _Type | None, ns: str, types, exts) -> None:
    src = f.src
    nm = node.child_by_field_name("name")
    if nm is None:
        return None
    name = _t(src, nm)
    key = _key(name, _arity(src, node))
    fqn = (outer.fqn + "." if outer else (ns + "." if ns else "")) + key
    kind = node.type.replace("_declaration", "")
    t = types.get(fqn)
    if t is None:
        t = _Type(fqn, name, f.rel, kind, outer.fqn if outer else None, nm.start_point[0] + 1, ns, proj=f.proj)
        types[fqn] = t
        if outer is not None:
            outer.nested[key] = fqn
    elif t.proj != f.proj:
        t.ambiguous = True
    if f not in t.files:
        t.files.append(f)
    mods = [_t(src, m) for m in node.children if m.type == "modifier"]
    if "static" in mods:
        t.is_static = True
    for c in node.children:
        if c.type == "type_parameter_list":
            for p in c.named_children:
                pn = p.child_by_field_name("name")
                if pn is not None:
                    t.tparams.add(_t(src, pn))
        elif c.type == "base_list":
            for b in c.named_children:
                t.bases.append((b.named_children[0] if b.type == "primary_constructor_base_type" and b.named_children else b, f))
    params = node.child_by_field_name("parameters")
    if node.type in ("record_declaration", "record_struct_declaration") and params is not None:
        for p in params.named_children:
            if p.type == "parameter":
                pn = p.child_by_field_name("name")
                t.fields[_t(src, pn)] = (p.child_by_field_name("type"), f)
    body = node.child_by_field_name("body")
    for m in (_flat(src, body) if body is not None else []):
        _index_member(f, m, t, types, exts)
    return t


def _mparams(src: bytes, pl: Node | None):
    out = []
    is_ext_this = None
    kids = list(pl.children) if pl is not None else []
    i = 0
    while i < len(kids):
        p = kids[i]
        if p.type == "params":
            # `params T[] name` is flattened into the list: type then identifier follow the keyword
            ty = kids[i + 1] if i + 1 < len(kids) else None
            out.append((ty, False, True, _t(src, kids[i + 2]) if i + 2 < len(kids) else ""))
            i += 3
            continue
        if p.type == "parameter":
            mods = [_t(src, x) for x in p.children if x.type == "modifier"]
            has_params = any(x.type == "params" for x in p.children) or "params" in mods
            has_default = any(x.type == "=" for x in p.children) or p.child_by_field_name("default") is not None
            pn_ = p.child_by_field_name("name")
            out.append((p.child_by_field_name("type"), has_default, has_params, _t(src, pn_) if pn_ is not None else ""))
            if "this" in mods and len(out) == 1:
                is_ext_this = p.child_by_field_name("type")
        i += 1
    return out, is_ext_this


def _index_member(f: _File, m: Node, t: _Type, types, exts) -> None:
    src = f.src
    mt = m.type
    if mt in _TYPE_DECLS:
        _index_type(f, m, t, t.ns, types, exts)
    elif mt == "method_declaration":
        if any(c.type == "explicit_interface_specifier" for c in m.children):
            return
        nm = m.child_by_field_name("name")
        params, ext_this = _mparams(src, m.child_by_field_name("parameters"))
        mods = [_t(src, x) for x in m.children if x.type == "modifier"]
        tp = set()
        tpl = next((c for c in m.children if c.type == "type_parameter_list"), None)
        if tpl is not None:
            for p in tpl.named_children:
                pn = p.child_by_field_name("name")
                if pn is not None:
                    tp.add(_t(src, pn))
        meth = _M(_t(src, nm), nm.start_point[0] + 1, params, m.child_by_field_name("returns") or m.child_by_field_name("type"), "static" in mods, t.fqn, tp, ext_this, f.rel, f)
        t.methods.setdefault(meth.name, []).append(meth)
        if ext_this is not None:
            exts.setdefault(meth.name, []).append(meth)
    elif mt == "constructor_declaration":
        if any(_t(src, x) == "static" for x in m.children if x.type == "modifier"):
            return
        nm = m.child_by_field_name("name")
        params, _ = _mparams(src, m.child_by_field_name("parameters"))
        t.ctors.append(_M(_t(src, nm), nm.start_point[0] + 1, params, None, False, t.fqn, set(), None, f.rel, f))
    elif mt == "property_declaration":
        nm = m.child_by_field_name("name")
        t.fields[_t(src, nm)] = (m.child_by_field_name("type"), f)
    elif mt == "field_declaration":
        vd = next((c for c in m.children if c.type == "variable_declaration"), None)
        if vd is not None:
            ty = vd.child_by_field_name("type")
            for d in vd.children:
                if d.type == "variable_declarator":
                    t.fields[_t(src, d.child_by_field_name("name") or d.named_children[0])] = (ty, f)
    elif mt == "enum_member_declaration":
        nm = m.child_by_field_name("name")
        if nm is not None:
            t.fields[_t(src, nm)] = ("enum", t.fqn)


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
    def __init__(self, f: _File, ctx: _Ctx):
        self.f = f
        self.src = f.src
        self.ctx = ctx
        self.chain: list[_Type] = []
        self.tp_stack: list[set] = []
        self.ns = ""
        self.skip_hier = False
        self._resolving: dict | None = None      # answers found so far for the call being resolved, see resolve_call

    # ---------- type names ----------
    def tparams_in_scope(self) -> set:
        out = set()
        for t in self.chain:
            out |= t.tparams
        for s in self.tp_stack:
            out |= s
        return out

    def ns_chain(self, ns: str):
        parts = ns.split(".") if ns else []
        return [".".join(parts[:i]) for i in range(len(parts), -1, -1)]

    def resolve_simple(self, name: str, arity: int = 0) -> str | None:
        r = self._resolve_simple(name, arity)
        return None if r is not None and self.ctx.types[r].ambiguous else r

    def _resolve_simple(self, name: str, arity: int = 0) -> str | None:
        if name in self.tparams_in_scope():
            return None
        key = _key(name, arity)
        for t in reversed(self.chain):
            if t.name == name and (len(t.tparams) == arity):
                return t.fqn
            hit = t.nested.get(key) if self.skip_hier else self.nested_in_hierarchy(t, key, 0)
            if hit:
                return hit
        for ns in self.ns_chain(self.ns):
            cand = f"{ns}.{key}" if ns else key
            if cand in self.ctx.types:
                return cand
        for u in self.f.usings:
            cand = f"{u}.{key}"
            if cand in self.ctx.types:
                return cand
        for u in self.f.static_usings:
            if u in self.ctx.types and key in self.ctx.types[u].nested:
                return self.ctx.types[u].nested[key]
        return None

    def nested_in_hierarchy(self, t: _Type, name: str, depth: int) -> str | None:
        if depth > 5:
            return None
        if name in t.nested:
            return t.nested[name]
        for s in self.supers(t):
            h = self.nested_in_hierarchy(self.ctx.types[s], name, depth + 1)
            if h:
                return h
        return None

    def resolve_type(self, node: Node | None) -> str | None:
        if node is None:
            return None
        t = node.type
        src = self.src
        if t == "identifier":
            return self.resolve_simple(_t(src, node))
        if t == "generic_name":
            ident = next((c for c in node.children if c.type == "identifier"), None)
            tal = next((c for c in node.children if c.type == "type_argument_list"), None)
            return self.resolve_simple(_t(src, ident), len(tal.named_children) if tal is not None else 0) if ident is not None else None
        if t == "nullable_type":
            return self.resolve_type(node.named_children[0] if node.named_children else None)
        if t == "qualified_name":
            text = _qname(src, node)
            plain = text
            if "<" in plain:
                return None
            for ns in self.ns_chain(self.ns):
                cand = f"{ns}.{plain}" if ns else plain
                if cand in self.ctx.types:
                    return cand
            for u in self.f.usings:
                if f"{u}.{plain}" in self.ctx.types:
                    return f"{u}.{plain}"
            q = node.child_by_field_name("qualifier")
            r = node.child_by_field_name("name")
            if q is not None and r is not None:
                outer = self.resolve_type(q)
                if outer:
                    n2 = r if r.type == "identifier" else next((c for c in r.children if c.type == "identifier"), None)
                    ar = 0
                    if r.type == "generic_name":
                        tal = next((c for c in r.children if c.type == "type_argument_list"), None)
                        ar = len(tal.named_children) if tal is not None else 0
                    return self.ctx.types[outer].nested.get(_key(_t(src, n2), ar)) if n2 is not None else None
        return None

    def local_type(self, node: Node | None):
        """Type node -> fqn | "prim:name" (external, simple name) | None."""
        if node is None:
            return None
        src = self.src
        t = node.type
        if t == "implicit_type":
            return None
        if t == "predefined_type":
            return "prim:" + _t(src, node)
        r = self.resolve_type(node)
        if r:
            return r
        base = node
        if base.type == "nullable_type" and base.named_children:
            base = base.named_children[0]
            if base.type == "predefined_type":
                return "prim:" + _t(src, base)
        if base.type == "generic_name":
            base = next((c for c in base.children if c.type == "identifier"), None)
        elif base.type == "qualified_name":
            base = base.child_by_field_name("name")
            if base is not None and base.type == "generic_name":
                base = next((c for c in base.children if c.type == "identifier"), None)
        if base is not None and base.type == "identifier":
            n = _t(src, base)
            if n not in self.tparams_in_scope():
                return "prim:" + _ALIAS.get(n, n)
        return None

    # ---------- hierarchy ----------
    def chain_of(self, t: _Type) -> list[_Type]:
        out, cur = [], t
        while cur is not None:
            out.append(cur)
            cur = self.ctx.types.get(cur.outer) if cur.outer else None
        return list(reversed(out))

    def _mk(self, t: _Type, f: _File) -> "_Walker":
        w = _Walker(f, self.ctx)
        w.chain = self.chain_of(t)
        w.ns = t.ns
        w.skip_hier = True
        return w

    def supers(self, t: _Type) -> list[str]:
        cache = self.ctx.__dict__.setdefault("super_cache", {})
        if t.fqn in cache:
            return cache[t.fqn]
        out = []
        for node, f in t.bases:
            r = self._mk(t, f).resolve_type(node)
            if r and r in self.ctx.types and r != t.fqn:
                out.append(r)
        cache[t.fqn] = out
        return out

    def has_unknown_super(self, t: _Type, depth: int = 0) -> bool:
        if depth > 5:
            return True
        cache = self.ctx.__dict__.setdefault("unk_cache", {})
        if t.fqn in cache:
            return cache[t.fqn]
        res = False
        for node, f in t.bases:
            r = self._mk(t, f).resolve_type(node)
            if r is None or r not in self.ctx.types:
                # external base: interfaces named IFoo are almost always harmless for member lookup, but
                # an external class could supply members, so stay conservative for non-interface-looking names
                txt = _qname(f.src, node)
                simple = txt.split("<")[0].rsplit(".", 1)[-1]
                if not (len(simple) > 1 and simple[0] == "I" and simple[1].isupper()):
                    res = True
                    break
            elif self.has_unknown_super(self.ctx.types[r], depth + 1):
                res = True
                break
        cache[t.fqn] = res
        return res

    def all_supers(self, fqn: str, depth: int = 0) -> set:
        out: set = set()
        if depth > 6 or fqn not in self.ctx.types:
            return out
        for s in self.supers(self.ctx.types[fqn]):
            out.add(s)
            out |= self.all_supers(s, depth + 1)
        return out

    def collect_methods(self, fqn: str, name: str, depth: int = 0, seen=None):
        seen = seen if seen is not None else set()
        if fqn in seen or depth > 6:
            return []
        seen.add(fqn)
        t = self.ctx.types[fqn]
        out = list(t.methods.get(name, []))
        for s in self.supers(t):
            out.extend(self.collect_methods(s, name, depth + 1, seen))
        return out

    def find_field(self, fqn: str, name: str, depth: int = 0):
        if depth > 6 or fqn not in self.ctx.types:
            return None
        t = self.ctx.types[fqn]
        if name in t.fields:
            ty, f = t.fields[name]
            if ty == "enum":
                return f
            return self._mk(t, f).local_type(ty)
        for s in self.supers(t):
            r = self.find_field(s, name, depth + 1)
            if r:
                return r
        return None

    # ---------- overloads ----------
    def sig_key(self, m: _M):
        return (len(m.params), tuple((p[0].text.decode(errors="ignore") if p[0] is not None else "?", p[2]) for p in m.params), m.static)

    def param_ty(self, m: _M, i: int):
        t = self.ctx.types[m.owner]
        w = self._mk(t, m.file or t.files[0])
        w.tp_stack = [m.tparams]
        p = m.params[i][0] if i < len(m.params) else None
        if p is None:
            return None
        if p.type == "nullable_type" and p.named_children and not m.params[i][2]:
            p = p.named_children[0]     # `T?` and `string?` take what `T` and `string` take
        if p.type == "identifier" and _t(self.src if False else (m.file.src if m.file else t.files[0].src), p) in m.tparams:
            return ("P", "object")      # a method type parameter takes any argument (constraints aside)
        if p.type == "array_type" and m.params[i][2]:
            p = p.child_by_field_name("type") or p
            r = w.local_type(p)
            return None if r is None else (("P", r[5:]) if r.startswith("prim:") else ("T", r))
        r = w.local_type(p)
        if r is None:
            return None
        return ("P", r[5:]) if r.startswith("prim:") else ("T", r)

    def applicable(self, a, p):
        if p is None or a is None:
            return None
        if a == ("P", "null"):
            return None
        if p == ("P", "object"):
            return True
        if a[0] == "T" and p[0] == "T":
            if a[1] == p[1] or p[1] in self.all_supers(a[1]):
                return True
            return None if self.has_unknown_super(self.ctx.types[a[1]]) else False
        if a[0] == "T" and p[0] == "P":
            if p[1] in _PRIMS or p[1] == "string":
                return False
            return None if self.has_unknown_super(self.ctx.types[a[1]]) else False
        if a[0] == "P" and p[0] == "T":
            return False if (a[1] in _PRIMS or a[1] == "string") else None
        if a[1] == p[1]:
            return True
        if a[1] in _PRIMS:
            if p[1] in _WIDEN.get(a[1], ()):
                return True
            return False if p[1] in _PRIMS or p[1] == "string" or p[1] in _DELEGATES else None
        if a[1] == "string":
            return False if p[1] in _PRIMS or p[1] in _DELEGATES else None
        return None

    def more_specific(self, m: _M, o: _M) -> bool:
        if len(m.params) != len(o.params):
            return False
        return all(self.applicable(self.param_ty(m, i), self.param_ty(o, i)) is True for i in range(len(m.params)))

    def fits(self, m: _M, n: int) -> bool:
        req = sum(1 for p in m.params if not p[1] and not p[2])
        total = len(m.params)
        has_params = any(p[2] for p in m.params)
        return req <= n <= total or (has_params and n >= total - 1)

    def pick(self, cands: list[_M], args: list[Node], env: "_Scope"):
        named = [a for a in args if a.type == "argument" and any(c.type == "name_colon" for c in a.children)]
        if named:
            return self.pick_named(cands, args, named)
        r = self.pick_exact(cands, args, env)
        if r is not None:
            return r
        # Overloads of one method on one type that the argument types cannot tell apart: they share a name and a file,
        # so name the first as an `inferred` edge instead of dropping the call.
        fitting = [m for m in cands if self.fits(m, len(args))]
        if len(fitting) >= 2 and len({m.owner for m in fitting}) == 1 and (not any(m.tparams for m in fitting) or len({self.sig_key(m) for m in fitting}) == 1):
            return min(fitting, key=lambda m: m.line), "inferred"
        return None

    def pick_named(self, cands: list[_M], args: list[Node], named: list[Node]):
        """Named arguments: keep the overloads that have every named parameter and room for the argument count."""
        names = []
        for a in named:
            nc = next((c for c in a.children if c.type == "name_colon"), None)
            names.append(_t(self.src, nc).rstrip(":").strip() if nc is not None else "")
        fitting = [m for m in cands if self.fits(m, len(args)) and all(any(len(p) > 3 and p[3] == n for p in m.params) for n in names)]
        if len(fitting) == 1:
            return fitting[0], "resolved"
        if len(fitting) >= 2 and len({m.owner for m in fitting}) == 1 and (not any(m.tparams for m in fitting) or len({self.sig_key(m) for m in fitting}) == 1):
            return min(fitting, key=lambda m: m.line), "inferred"
        return None

    def pick_exact(self, cands: list[_M], args: list[Node], env: "_Scope"):
        if any(a.type == "argument" and any(c.type == "name_colon" for c in a.children) for a in args):
            return None  # named arguments
        n = len(args)
        seen, uniq = {}, []
        for m in cands:
            k = self.sig_key(m)
            if k in seen:
                if seen[k] == m.owner and m.tparams:
                    return None  # same owner, same written signature: overloads told apart only by generic constraints
                continue
            seen[k] = m.owner
            uniq.append(m)
        fitting = [m for m in uniq if self.fits(m, n)]
        if not fitting:
            return None
        if len(fitting) == 1:
            return fitting[0], "resolved"
        atypes = [self.arg_ty(a, env) for a in args]
        if any(a is None for a in atypes):
            return None
        app = []
        for m in fitting:
            verdicts = []
            for i, a in enumerate(atypes):
                if i >= len(m.params):
                    pt = self.param_ty(m, len(m.params) - 1) if m.params and m.params[-1][2] else None
                else:
                    pt = self.param_ty(m, i)
                verdicts.append(self.applicable(a, pt))
            if any(v is False for v in verdicts):
                continue
            if any(v is None for v in verdicts):
                return None
            app.append(m)
        if len(app) == 1:
            return app[0], "inferred"
        if len(app) > 1:
            nonp = [m for m in app if not any(p[2] for p in m.params) and len(m.params) == n]
            pool = nonp or app
            best = [m for m in pool if all(m is o or self.more_specific(m, o) for o in pool)]
            return (best[0], "inferred") if len(best) == 1 else None
        return None

    def arg_ty(self, a: Node, env: "_Scope"):
        e = a
        if a.type == "argument":
            if any(c.type in ("ref", "out", "in") for c in a.children):
                kids = [c for c in a.named_children]
                e = kids[-1] if kids else None
                if e is not None and e.type in ("declaration_expression",):
                    return None
            else:
                e = a.named_children[0] if a.named_children else None
        if e is None:
            return None
        t = e.type
        if t in ("string_literal", "verbatim_string_literal", "interpolated_string_expression", "raw_string_literal"):
            return ("P", "string")
        if t == "integer_literal":
            tx = _t(self.src, e).lower()
            return ("P", "long" if tx.endswith("l") and not tx.endswith("ul") else "uint" if tx.endswith("u") else "int")
        if t == "real_literal":
            tx = _t(self.src, e).lower()
            return ("P", "float" if tx.endswith("f") else "decimal" if tx.endswith("m") else "double")
        if t == "character_literal":
            return ("P", "char")
        if t == "invocation_expression" and _t(self.src, e.child_by_field_name("function")) == "nameof":
            return ("P", "string")
        if t == "boolean_literal":
            return ("P", "bool")
        if t == "null_literal":
            return ("P", "null")
        if t == "parenthesized_expression" and e.named_children:
            return self.arg_ty(e.named_children[0], env)
        if t in ("lambda_expression", "anonymous_method_expression"):
            return None
        if t == "identifier":
            found, ty = env.lookup(_t(self.src, e))
            if found:
                if ty is None or isinstance(ty, tuple):
                    return None
                return ("P", ty[5:]) if ty.startswith("prim:") else ("T", ty)
        r = self.type_of(e, env)
        if r:
            return ("P", r[5:]) if r.startswith("prim:") else ("T", r)
        return None

    # ---------- typing ----------
    def as_type(self, e: Node, env: "_Scope") -> str | None:
        src = self.src
        if e.type in ("identifier", "generic_name"):
            ident = e if e.type == "identifier" else next((c for c in e.children if c.type == "identifier"), None)
            n = _t(src, ident)
            if env.lookup(n)[0]:
                return None
            for tt in reversed(self.chain):
                if n in tt.fields or self.find_field(tt.fqn, n):
                    return None
            ar = 0
            if e.type == "generic_name":
                tal = next((c for c in e.children if c.type == "type_argument_list"), None)
                ar = len(tal.named_children) if tal is not None else 0
            return self.resolve_simple(n, ar)
        if e.type == "member_access_expression":
            text = _qname(src, e)
            if "<" not in text:
                for ns in self.ns_chain(self.ns):
                    cand = f"{ns}.{text}" if ns else text
                    if cand in self.ctx.types:
                        return cand
                for u in self.f.usings:
                    if f"{u}.{text}" in self.ctx.types:
                        return f"{u}.{text}"
            outer = self.as_type(e.child_by_field_name("expression"), env)
            nm = e.child_by_field_name("name")
            if outer and nm is not None:
                n2 = nm if nm.type == "identifier" else next((c for c in nm.children if c.type == "identifier"), None)
                return self.ctx.types[outer].nested.get(_t(src, n2)) if n2 is not None else None
        return None

    def type_of(self, e: Node | None, env: "_Scope", depth: int = 0) -> str | None:
        if e is None or depth > 5:
            return None
        t = e.type
        src = self.src
        if t == "parenthesized_expression":
            return self.type_of(e.named_children[0] if e.named_children else None, env, depth + 1)
        if t == "cast_expression":
            return self.local_type(e.child_by_field_name("type"))
        if t == "as_expression" or (t == "binary_expression" and any(c.type == "as" for c in e.children)):
            return self.local_type(e.named_children[-1]) if e.named_children else None
        if t == "await_expression":
            return None
        if t == "object_creation_expression":
            return self.resolve_type(e.child_by_field_name("type"))
        if t == "this_expression" or t == "this":
            return self.chain[-1].fqn if self.chain else None
        if t == "identifier":
            n = _t(src, e)
            found, ty = env.lookup(n)
            if found:
                return None if isinstance(ty, tuple) else ty
            for tt in reversed(self.chain):
                r = self.find_field(tt.fqn, n)
                if r:
                    return r
                if n in tt.fields or self.has_unknown_super(tt):
                    return None
            return None
        if t == "member_access_expression":
            obj = e.child_by_field_name("expression")
            nm = e.child_by_field_name("name")
            fld = _t(src, nm) if nm is not None and nm.type == "identifier" else None
            if fld is None:
                return None
            if obj.type in ("identifier", "member_access_expression") and (obj.type != "identifier" or not env.lookup(_t(src, obj))[0]):
                ty = self.as_type(obj, env)
                if ty:
                    return self.find_field(ty, fld)
            recv = self.type_of(obj, env, depth + 1)
            return self.find_field(recv, fld) if recv and recv in self.ctx.types else None
        if t == "invocation_expression":
            r = self.resolve_call(e, env, depth + 1)
            if r is None or r[0].ret is None:
                return None
            m = r[0]
            ow = self.ctx.types[m.owner]
            w = self._mk(ow, m.file or ow.files[0])
            w.tp_stack = [m.tparams]
            w.skip_hier = False
            return w.local_type(m.ret)
        if t == "conditional_access_expression":
            return None
        return None

    # ---------- calls ----------
    def call_parts(self, inv: Node):
        """-> (receiver_expr|None, name_node, kind) ; kind in plain|member|cond."""
        fn = inv.child_by_field_name("function")
        if fn is None:
            return None
        if fn.type == "identifier":
            return None, fn, "plain"
        if fn.type == "generic_name":
            return None, next((c for c in fn.children if c.type == "identifier"), None), "plain"
        if fn.type == "member_access_expression":
            nm = fn.child_by_field_name("name")
            if nm is None:
                return None
            ident = nm if nm.type == "identifier" else next((c for c in nm.children if c.type == "identifier"), None)
            return fn.child_by_field_name("expression"), ident, "member"
        if fn.type == "conditional_access_expression":
            bind = next((c for c in fn.children if c.type == "member_binding_expression"), None)
            if bind is None:
                return None
            nm = bind.child_by_field_name("name")
            ident = nm if nm.type == "identifier" else next((c for c in nm.children if c.type == "identifier"), None)
            return fn.child_by_field_name("condition"), ident, "member"
        return None

    def resolve_call(self, inv: Node, env: "_Scope", depth: int = 0):
        """The method a call names, as (method, confidence, name node), or None.

        A receiver of unknown type is asked for its type twice, and in `a.B().C().D()` each receiver is itself a call, so the work
        doubled with every link. Nothing changes scope while one call is resolved, so each question is answered once until it is."""
        outermost = self._resolving is None
        if outermost:
            self._resolving = {}
        try:
            key = (inv.id, id(env), depth)
            if key not in self._resolving:
                self._resolving[key] = self._resolve_call(inv, env, depth)
            return self._resolving[key]
        finally:
            if outermost:
                self._resolving = None

    def _resolve_call(self, inv: Node, env: "_Scope", depth: int):
        parts = self.call_parts(inv)
        if parts is None or parts[1] is None:
            return None
        recv, name_n, kind = parts
        src = self.src
        name = _t(src, name_n)
        args_n = inv.child_by_field_name("arguments")
        args = [a for a in args_n.named_children if a.type != "comment"] if args_n is not None else []
        cands = None
        if recv is None:
            found, local = env.lookup(name)
            if found and isinstance(local, tuple) and local[0] == "F":
                return local[1], "resolved", name_n
            if found:
                return None
            for tt in reversed(self.chain):
                c = self.collect_methods(tt.fqn, name)
                if c:
                    cands = c
                    break
                if self.has_unknown_super(tt):
                    return None
            if cands is None:
                cs = []
                for u in self.f.static_usings:
                    if u in self.ctx.types:
                        cs.extend(m for m in self.collect_methods(u, name) if m.static)
                cands = cs
            if not cands:
                return None
        elif recv.type == "base_expression" or (recv.type == "identifier" and _t(src, recv) == "base"):
            cur = self.chain[-1] if self.chain else None
            if cur is None:
                return None
            sups = [s for s in self.supers(cur) if self.ctx.types[s].kind in ("class", "record", "struct")]
            if len(sups) != 1:
                return None
            cands = self.collect_methods(sups[0], name)
        else:
            ty = None
            if recv.type in ("identifier", "member_access_expression", "generic_name"):
                ty = self.as_type(recv, env)
            if ty is None:
                ty = self.type_of(recv, env, depth + 1)
            if ty is None or ty.startswith("prim:") or ty not in self.ctx.types:
                # An extension method on a literal, a primitive or a library type: match the declared `this` type by name.
                at = self.arg_ty(recv, env) if ty is None else ("P", ty[5:])
                if at is None or at[0] != "P" or at[1] == "null":
                    return None
                want = _canon_prim(at[1])
                ext = [m for m in self.ctx.exts.get(name, []) if self.ext_prim_applies(m, want)]
                if not ext:
                    return None
                if len(ext) == 1:
                    return ext[0], "inferred", name_n
                pick = self.pick_ext(ext, args, env)
                return (pick[0], pick[1], name_n) if pick else None
            cands = self.collect_methods(ty, name)
            if not cands:
                ext = [m for m in self.ctx.exts.get(name, []) if self.ext_applies(m, ty)]
                cands = ext
                if not cands:
                    return None
                if len(ext) == 1:
                    return ext[0], "inferred", name_n
                args = [None] + args  # receiver is the first argument
                pick = self.pick_ext(cands, args[1:], env)
                return (pick[0], pick[1], name_n) if pick else None
        fn = inv.child_by_field_name("function")
        gen = None
        for cand in (fn, fn.child_by_field_name("name") if fn is not None and fn.type == "member_access_expression" else None):
            if cand is not None and cand.type == "generic_name":
                tal = next((c for c in cand.children if c.type == "type_argument_list"), None)
                gen = len(tal.named_children) if tal is not None else 0
        if gen is not None:
            cands = [m for m in cands if len(m.tparams) == gen]
        picked = self.pick(cands, args, env)
        if picked is None:
            return None
        return picked[0], picked[1], name_n

    def is_external(self, inv: Node, env: "_Scope") -> bool:
        parts = self.call_parts(inv)
        if parts is None or parts[0] is None:
            return False
        recv = parts[0]
        if recv.type in ("identifier", "member_access_expression", "generic_name") and self.as_type(recv, env):
            return False
        ty = self.type_of(recv, env)
        return isinstance(ty, str) and ty.startswith("prim:")

    def ext_applies(self, m: _M, recv_ty: str) -> bool:
        ow = self.ctx.types[m.owner]
        w = self._mk(ow, m.file or ow.files[0])
        w.tp_stack = [m.tparams]
        r = w.local_type(m.ext_this)
        if r is None:
            return False
        return r == recv_ty or r in self.all_supers(recv_ty)

    def ext_prim_applies(self, m: _M, want: str) -> bool:
        ow = self.ctx.types[m.owner]
        w = self._mk(ow, m.file or ow.files[0])
        w.tp_stack = [m.tparams]
        if m.ext_this is None or m.ext_this.type in ("generic_name", "array_type", "nullable_type"):
            return False    # `this IList<X>`: the receiver's own type arguments are not tracked, so a name match proves nothing
        r = w.local_type(m.ext_this)
        return r is not None and r.startswith("prim:") and _canon_prim(r[5:]) == want

    def pick_ext(self, cands: list[_M], args: list[Node], env):
        shifted = []
        for m in cands:
            shifted.append(_M(m.name, m.line, m.params[1:], m.ret, m.static, m.owner, m.tparams, None, m.rel, m.file))
        r = self.pick(shifted, args, env)
        if r is None:
            return None
        idx = shifted.index(r[0])
        return cands[idx], r[1]

    def emit_edge(self, node_name: Node, caller: str, m: _M, conf: str) -> None:
        ow = self.ctx.types[m.owner]
        qual = f"{(ow.fqn[len(ow.ns) + 1:] if ow.ns else ow.fqn).replace(chr(96), '_')}.{m.name}"
        self.ctx.graph.add(CallEdge(self.f.rel, caller, node_name.start_point[0] + 1, self.file_of(m), qual, conf, m.line, node_name.start_point[1]))

    def file_of(self, m: _M) -> str:
        ow = self.ctx.types[m.owner]
        # partial types span files: the method belongs to the file that declares it
        return m.rel or ow.files[0].rel

    # ---------- references ----------
    def type_qual(self, tt: _Type) -> str:
        return (tt.fqn[len(tt.ns) + 1:] if tt.ns else tt.fqn).replace(chr(96), '_')

    def decl_holder(self, decl: Node, ns: str) -> str:
        nm = decl.child_by_field_name("name")
        return _t(self.src, nm) if nm is not None else "<module>"

    def ref_out(self, holder: str, node: Node, rel: str, qual: str, line: int, kind: str) -> None:
        seen = self.ctx.__dict__.setdefault("ref_seen", set())
        key = (self.f.rel, node.start_byte, kind)
        if key in seen:
            return
        seen.add(key)
        self.ctx.graph.ref(RefEdge(self.f.rel, holder, node.start_point[0] + 1, rel, qual, kind, "resolved", line,
                                   node.start_point[1]))

    def ref_to_type(self, holder: str, node: Node, fqn: str, kind: str) -> None:
        tt = self.ctx.types.get(fqn)
        if tt is not None and not tt.ambiguous:
            self.ref_out(holder, node, tt.rel, self.type_qual(tt), tt.line, kind)

    def ref_miss_name(self, name: str) -> None:
        """A type name that named no in-repo type: external unless some in-repo type has that simple name."""
        names = self.ctx.__dict__.get("simple_names")
        if names is None:
            names = self.ctx.simple_names = {t.name for t in self.ctx.types.values()}
        self.ctx.graph.ref_miss(name not in names)

    def refs_only(self, n: Node | None, env: "_Scope", holder: str) -> None:
        """Walk code the call graph never walks, for its references alone."""
        if n is None:
            return
        real = self.ctx.graph
        if isinstance(real, RefsOnlyGraph):
            self.visit(n, env.child(), holder)
            return
        self.ctx.graph = RefsOnlyGraph(real)
        try:
            self.visit(n, env.child(), holder)
        finally:
            self.ctx.graph = real

    @staticmethod
    def _ident(n: Node | None) -> Node | None:
        if n is None:
            return None
        if n.type == "identifier":
            return n
        if n.type == "generic_name":
            return next((c for c in n.children if c.type == "identifier"), None)
        if n.type == "qualified_name":
            return _Walker._ident(n.child_by_field_name("name"))
        if n.type == "member_access_expression":
            return _Walker._ident(n.child_by_field_name("name"))
        return None

    def ref_signature(self, m: Node, env: "_Scope", holder: str) -> None:
        """The declared parts of a member: attributes, return or declared type, an explicit interface, type parameters
        and their constraints, parameters (types, attributes, default values) and a constructor initializer."""
        for c in m.children:
            if c.type in ("attribute_list", "explicit_interface_specifier", "type_parameter_list", "type_parameter_constraints_clause",
                          "parameter_list", "bracketed_parameter_list"):
                self.ref_walk(c, env, holder)
            elif c.type == "constructor_initializer":
                self.refs_only(c, env, holder)
        ty = m.child_by_field_name("returns") or m.child_by_field_name("type")
        if ty is not None:
            self.ref_walk(ty, env, holder)

    def ref_simple(self, n: Node, holder: str, kind: str) -> None:
        ident = self._ident(n)
        if ident is None:
            return
        name = _t(self.src, ident)
        if name in self.tparams_in_scope() or name in ("var", "dynamic", "nameof"):
            return
        arity = 0
        if n.type == "generic_name":
            tal = next((c for c in n.children if c.type == "type_argument_list"), None)
            arity = len(tal.named_children) if tal is not None else 0
        fqn = self.resolve_simple(name, arity)
        if fqn is not None:
            self.ref_to_type(holder, ident, fqn, kind)
        else:
            self.ref_miss_name(name)

    def ref_walk(self, n: Node | None, env: "_Scope", holder: str, kind: str = "type_ref") -> None:
        """References in a type expression or a declaration part the call walk does not read."""
        if n is None:
            return
        t = n.type
        if t in ("identifier", "generic_name"):
            self.ref_simple(n, holder, kind)
            if t == "generic_name":
                for c in n.children:
                    if c.type == "type_argument_list":
                        self.ref_walk(c, env, holder)
            return
        if t == "qualified_name":
            fqn = self.resolve_type(n)
            name_n = n.child_by_field_name("name")
            ident = self._ident(name_n)
            if fqn is not None and ident is not None:
                self.ref_to_type(holder, ident, fqn, kind)
            elif ident is not None:
                self.ctx.graph.ref_miss(not _t(self.src, ident)[:1].isupper() or self.resolve_type(n.child_by_field_name("qualifier")) is None)
            q = n.child_by_field_name("qualifier")
            if q is not None and q.type in ("identifier", "generic_name", "qualified_name"):
                qf = self.resolve_type(q)
                if qf is not None:
                    self.ref_to_type(holder, self._ident(q), qf, "type_ref")
            for part in (q, name_n):
                if part is not None and part.type == "generic_name":
                    for c in part.children:
                        if c.type == "type_argument_list":
                            self.ref_walk(c, env, holder)
            return
        if t in ("predefined_type", "implicit_type", "alias_qualified_name"):
            return
        if t == "attribute":
            self.ref_attribute(n, env, holder)
            return
        if t == "type_argument_list":
            kind = "type_ref"
        if t == "type_parameter":            # its name is declared here; only its attributes refer
            for c in n.children:
                if c.type == "attribute_list":
                    self.ref_walk(c, env, holder)
            return
        if t == "type_parameter_constraints_clause":
            for c in n.children:
                if c.type == "type_parameter_constraint":
                    self.ref_walk(c, env, holder)
            return
        if t == "type_parameter_constraint":
            ty = n.child_by_field_name("type")
            if ty is not None:
                self.ref_walk(ty, env, holder)
            return
        if t == "parameter":
            for c in n.children:
                if c.type == "attribute_list":
                    self.ref_walk(c, env, holder)
                elif c.type == "equals_value_clause":
                    self.refs_only(c, env, holder)
            self.ref_walk(n.child_by_field_name("type"), env, holder)
            return
        if t in ("tuple_element",):
            self.ref_walk(n.child_by_field_name("type"), env, holder)
            return
        if t in ("argument_list", "attribute_argument_list", "equals_value_clause", "bracketed_argument_list", "array_rank_specifier"):
            self.refs_only(n, env, holder)
            return
        for c in n.named_children:
            self.ref_walk(c, env, holder, kind)

    def ref_attribute(self, a: Node, env: "_Scope", holder: str) -> None:
        """`[Foo]` names `FooAttribute` when there is one, else `Foo`."""
        nm = a.child_by_field_name("name")
        ident = self._ident(nm)
        if ident is not None:
            name = _t(self.src, ident)
            fqn = None
            if nm.type == "qualified_name":
                q = nm.child_by_field_name("qualifier")
                outer = self.resolve_type(q) if q is not None else None
                text = _qname(self.src, nm)
                for cand in (text + "Attribute", text):
                    for ns in self.ns_chain(self.ns):
                        full = f"{ns}.{cand}" if ns else cand
                        if fqn is None and full in self.ctx.types:
                            fqn = full
                if fqn is None and outer is not None:
                    nest = self.ctx.types[outer].nested
                    fqn = nest.get(name + "Attribute") or nest.get(name)
            else:
                fqn = self.resolve_simple(name + "Attribute") or self.resolve_simple(name)
            if fqn is not None:
                self.ref_to_type(holder, ident, fqn, "type_ref")
            else:
                self.ref_miss_name(name)
        for c in a.children:
            if c.type == "attribute_argument_list":
                self.refs_only(c, env, holder)

    def ref_pattern(self, p: Node | None, env: "_Scope", holder: str) -> None:
        """Types named by a pattern: `is Foo`, `is Foo f`, `is Foo { }`, `is not Foo`, `case Foo:`."""
        if p is None:
            return
        t = p.type
        if t in ("declaration_pattern", "recursive_pattern", "type_pattern"):
            self.ref_walk(p.child_by_field_name("type") or (p.named_children[0] if t == "type_pattern" and p.named_children else None), env, holder)
        elif t == "constant_pattern":
            e = p.named_children[0] if p.named_children else None
            if e is not None and e.type in ("identifier", "generic_name", "qualified_name", "member_access_expression"):
                fqn = self.as_type(e, env) if e.type != "qualified_name" else self.resolve_type(e)
                if fqn is not None:
                    self.ref_to_type(holder, self._ident(e), fqn, "type_ref")
        elif t in ("negated_pattern", "and_pattern", "or_pattern", "parenthesized_pattern"):
            for c in p.named_children:
                self.ref_pattern(c, env, holder)
        elif t in ("identifier", "generic_name", "qualified_name"):
            fqn = self.as_type(p, env) if t != "qualified_name" else self.resolve_type(p)
            if fqn is not None:
                self.ref_to_type(holder, self._ident(p), fqn, "type_ref")

    def method_target(self, m: _M):
        ow = self.ctx.types[m.owner]
        return self.file_of(m), f"{self.type_qual(ow)}.{m.name}", m.line

    def ref_value(self, e: Node | None, env: "_Scope", holder: str) -> None:
        """An expression in a value position (an argument, a right-hand side, a return value, an initializer): a bare
        method name or `X.M` is a method group, a function passed on as a delegate; `nameof(T)` names a type."""
        if e is None:
            return
        src = self.src
        if e.type == "identifier":
            name = _t(src, e)
            if env.lookup(name)[0]:
                return
            for tt in reversed(self.chain):
                if name in tt.fields or self.find_field(tt.fqn, name):
                    return
                cands = self.collect_methods(tt.fqn, name)
                if cands:
                    self.ref_group(cands, holder, e)
                    return
            fqn = self.as_type(e, env)
            if fqn is not None:
                self.ref_to_type(holder, e, fqn, "type_ref")
            return
        if e.type == "member_access_expression":
            obj = e.child_by_field_name("expression")
            nm = e.child_by_field_name("name")
            if obj is None or nm is None or nm.type != "identifier":
                return
            name = _t(src, nm)
            ty = None
            if obj.type in ("this_expression", "this", "base_expression", "base"):
                ty = self.chain[-1].fqn if self.chain else None
                if ty is not None and obj.type.startswith("base"):
                    sup = [x for x in self.supers(self.ctx.types[ty]) if self.ctx.types[x].kind != "interface"]
                    ty = sup[0] if len(sup) == 1 else None
            elif obj.type in ("identifier", "generic_name", "member_access_expression") and (obj.type != "identifier" or not env.lookup(_t(src, obj))[0]):
                ty = self.as_type(obj, env)
                if ty is None:
                    ty = self.type_of(obj, env)
            else:
                ty = self.type_of(obj, env)
            if ty is None or ty not in self.ctx.types or self.find_field(ty, name) or name in self.ctx.types[ty].fields:
                return
            cands = self.collect_methods(ty, name)
            if cands:
                self.ref_group(cands, holder, nm)

    def ref_group(self, cands: list, holder: str, node: Node) -> None:
        targets = {(m.owner, m.line, m.rel) for m in cands}
        if len(targets) == 1:
            rel, qual, line = self.method_target(cands[0])
            self.ref_out(holder, node, rel, qual, line, "value_ref")
        else:
            self.ctx.graph.ref_miss(False)       # an overloaded group: the delegate type picks one; left unresolved

    def ref_hooks(self, n: Node, env: "_Scope", caller: str) -> None:
        """Reference positions inside code the call walk visits. Reads only; never changes the scope or the walk."""
        t = n.type
        if t == "variable_declaration":
            ty = n.child_by_field_name("type")
            if ty is not None and ty.type != "implicit_type":
                self.ref_walk(ty, env, caller)
            for d in n.children:
                if d.type == "variable_declarator":
                    after_eq = False
                    for c in d.children:
                        if c.type == "equals_value_clause" and c.named_children:   # older grammars wrap the value
                            self.ref_value(c.named_children[0], env, caller)
                        elif c.type == "=":
                            after_eq = True
                        elif after_eq and c.is_named:
                            self.ref_value(c, env, caller)
                            after_eq = False
        elif t in ("cast_expression", "typeof_expression", "default_expression", "sizeof_expression", "array_creation_expression",
                   "stackalloc_expression", "catch_declaration", "foreach_statement", "declaration_expression"):
            ty = n.child_by_field_name("type")
            if ty is not None and ty.type != "implicit_type":
                self.ref_walk(ty, env, caller)
        elif t == "as_expression" or (t == "binary_expression" and any(c.type == "as" for c in n.children)):
            ty = n.child_by_field_name("right") or (n.named_children[-1] if n.named_children else None)
            if ty is not None:
                self.ref_walk(ty, env, caller)
        elif t == "is_expression":
            ty = n.child_by_field_name("right")
            if ty is not None:
                self.ref_walk(ty, env, caller)
        elif t == "is_pattern_expression":
            self.ref_pattern(n.child_by_field_name("pattern"), env, caller)
        elif t in ("switch_expression_arm", "case_pattern_switch_label"):
            pat = n.child_by_field_name("pattern") or next((c for c in n.named_children if c.type.endswith("pattern")), None)
            self.ref_pattern(pat, env, caller)
        elif t == "case_switch_label":
            for c in n.named_children:
                self.ref_pattern(c, env, caller)
        elif t == "type_argument_list":
            self.ref_walk(n, env, caller)
        elif t == "parameter" and n.parent is not None and n.parent.type == "parameter_list" and n.parent.parent is not None \
                and n.parent.parent.type in ("lambda_expression", "anonymous_method_expression"):
            self.ref_walk(n.child_by_field_name("type"), env, caller)
        elif t == "attribute_list":
            self.ref_walk(n, env, caller)
        elif t == "member_access_expression":
            obj = n.child_by_field_name("expression")
            if obj is not None and obj.type in ("identifier", "generic_name", "member_access_expression") \
                    and (obj.type != "identifier" or not env.lookup(_t(self.src, obj))[0]):
                fqn = self.as_type(obj, env)
                if fqn is not None:
                    self.ref_to_type(caller, self._ident(obj), fqn, "type_ref")
        elif t == "argument":
            e = n.named_children[-1] if n.named_children else None
            self.ref_value(e, env, caller)
        elif t == "assignment_expression":
            self.ref_value(n.child_by_field_name("right"), env, caller)
        elif t in ("return_statement", "arrow_expression_clause", "yield_statement"):
            self.ref_value(n.named_children[0] if n.named_children else None, env, caller)
        elif t == "conditional_expression":
            self.ref_value(n.child_by_field_name("consequence"), env, caller)
            self.ref_value(n.child_by_field_name("alternative"), env, caller)
        elif t == "initializer_expression":
            for c in n.named_children:
                self.ref_value(c, env, caller)

    # ---------- walk ----------
    def visit_type(self, node: Node, ns: str) -> None:
        nm = node.child_by_field_name("name")
        parent = self.chain[-1].fqn + "." if self.chain else (ns + "." if ns else "")
        fqn = parent + _key(_t(self.src, nm), _arity(self.src, node))
        t = self.ctx.types.get(fqn)
        if t is None:
            return None
        env = _Scope(None)
        holder = self.type_qual(t)
        for c in node.children:          # attributes on a type are outside its body: its members are not in scope there
            if c.type == "attribute_list":
                self.ref_walk(c, env, holder)
        self.chain.append(t)
        self.skip_hier = True            # its bases resolve before its own hierarchy is known
        for c in node.children:
            if c.type == "base_list":
                for b in c.named_children:
                    if b.type == "primary_constructor_base_type":
                        if b.named_children:
                            self.ref_walk(b.named_children[0], env, holder, "inherits")
                        self.refs_only(b.child_by_field_name("arguments") or next((x for x in b.children if x.type == "argument_list"), None), env, holder)
                    else:
                        self.ref_walk(b, env, holder, "inherits")
        self.skip_hier = False
        for c in node.children:
            if c.type in ("type_parameter_list", "type_parameter_constraints_clause", "parameter_list"):
                self.ref_walk(c, env, holder)
        body = node.child_by_field_name("body")
        for m in (_flat(self.src, body) if body is not None else []):
            self.visit_member(m, t, env)
        self.chain.pop()
        return t

    def visit_member(self, m: Node, t: _Type, env: "_Scope") -> None:
        mt = m.type
        src = self.src
        qname = (t.fqn[len(t.ns) + 1:] if t.ns else t.fqn).replace(chr(96), '_')
        if mt in _TYPE_DECLS:
            self.visit_type(m, t.ns)
        elif mt in ("method_declaration", "constructor_declaration", "operator_declaration", "conversion_operator_declaration", "destructor_declaration"):
            nm = m.child_by_field_name("name")
            name = _t(src, nm) if nm is not None else mt
            inner = env.child()
            tp = set()
            tpl = next((c for c in m.children if c.type == "type_parameter_list"), None)
            if tpl is not None:
                for p in tpl.named_children:
                    pn = p.child_by_field_name("name")
                    if pn is not None:
                        tp.add(_t(src, pn))
            self.tp_stack.append(tp)
            self.bind_params(m.child_by_field_name("parameters"), inner)
            self.ref_signature(m, inner, f"{qname}.{name}")
            for c in m.children:
                if c.type in ("block", "arrow_expression_clause"):
                    self.visit(c, inner, f"{qname}.{name}")
            self.tp_stack.pop()
        elif mt == "property_declaration" or mt == "indexer_declaration":
            nm = m.child_by_field_name("name")
            name = _t(src, nm) if nm is not None else "this"
            self.ref_signature(m, env, f"{qname}.{name}")
            for c in m.children:
                if c.is_named and c.type not in ("modifier", "attribute_list", "parameter_list") and c.start_byte != (nm.start_byte if nm is not None else -1) and c.type not in ("identifier", "predefined_type", "generic_name", "qualified_name", "nullable_type", "array_type"):
                    self.visit(c, env.child(), f"{qname}.{name}")
        elif mt == "field_declaration":
            for c in m.children:
                if c.type == "attribute_list":
                    self.ref_walk(c, env, f"{qname}.<field>")
            self.visit(m, env.child(), f"{qname}.<field>")
        elif mt in ("event_field_declaration", "event_declaration", "delegate_declaration", "enum_member_declaration"):
            # never walked by the call graph: signatures, attributes and initializers for references only
            nm = m.child_by_field_name("name")
            holder = f"{qname}.{_t(src, nm)}" if nm is not None else f"{qname}.<field>"
            self.ref_signature(m, env, holder)
            for c in m.children:
                if c.type == "variable_declaration":
                    self.ref_walk(c.child_by_field_name("type"), env, holder)
                    self.refs_only(c, env, holder)
                elif c.type in ("accessor_list", "equals_value_clause"):
                    self.refs_only(c, env, holder)

    def bind_params(self, pl: Node | None, env: "_Scope") -> None:
        for p in (pl.named_children if pl is not None else []):
            if p.type == "parameter":
                nm = p.child_by_field_name("name")
                if nm is not None:
                    env.vars[_t(self.src, nm)] = self.local_type(p.child_by_field_name("type"))

    def visit(self, n: Node, env: "_Scope", caller: str) -> None:
        t = n.type
        src = self.src
        self.ref_hooks(n, env, caller)
        if t in ("block", "for_statement", "foreach_statement", "using_statement", "switch_section", "catch_clause", "lambda_expression", "anonymous_method_expression", "switch_expression_arm"):
            env = env.child()
        if t == "block":
            for c in n.children:
                if c.type == "local_function_statement":
                    nm = c.child_by_field_name("name")
                    if nm is not None:
                        env.vars[_t(src, nm)] = ("F", _M(_t(src, nm), nm.start_point[0] + 1, [], None, False, ""))
        if t == "local_function_statement":
            inner = env.child()
            self.bind_params(n.child_by_field_name("parameters"), inner)
            self.ref_signature(n, inner, caller)
            for c in n.children:
                if c.type in ("block", "arrow_expression_clause"):
                    self.visit(c, inner, caller)
            return
        if t in ("lambda_expression", "anonymous_method_expression"):
            ps = n.child_by_field_name("parameters")
            if ps is not None:
                if ps.type == "parameter_list":
                    for p in ps.named_children:
                        nm = p.child_by_field_name("name")
                        if nm is not None:
                            env.vars[_t(src, nm)] = self.local_type(p.child_by_field_name("type"))
                elif ps.type == "identifier":
                    env.vars[_t(src, ps)] = None
            for c in n.children:
                if c.type == "identifier" and c.start_byte == (ps.start_byte if ps is not None else -1):
                    env.vars[_t(src, c)] = None
        if t == "variable_declaration":
            ty = n.child_by_field_name("type")
            for d in n.children:
                if d.type != "variable_declarator":
                    continue
                nm_n = d.child_by_field_name("name") or d.named_children[0]
                val = None
                for c in d.children:
                    if c.start_byte == nm_n.start_byte:
                        continue
                    if c.type == "equals_value_clause":
                        val = c.named_children[0] if c.named_children else None
                    elif c.is_named and c.type not in ("bracketed_argument_list",):
                        val = c
                    self.visit(c, env, caller)
                if ty is not None and ty.type == "implicit_type":
                    env.vars[_t(src, nm_n)] = self.type_of(val, env) if val is not None else None
                else:
                    env.vars[_t(src, nm_n)] = self.local_type(ty)
            return
        if t == "foreach_statement":
            right = n.child_by_field_name("right")
            if right is not None:
                self.visit(right, env, caller)
            ty = n.child_by_field_name("type")
            left = n.child_by_field_name("left")
            if left is not None and left.type == "identifier":
                env.vars[_t(src, left)] = None if (ty is None or ty.type == "implicit_type") else self.local_type(ty)
            body = n.child_by_field_name("body")
            if body is not None:
                self.visit(body, env, caller)
            return
        if t == "declaration_pattern":
            nm = n.child_by_field_name("name")
            if nm is not None:
                env.vars[_t(src, nm)] = self.local_type(n.child_by_field_name("type"))
        if t == "catch_clause":
            decl = next((c for c in n.children if c.type == "catch_declaration"), None)
            if decl is not None:
                nm = decl.child_by_field_name("name")
                if nm is not None:
                    env.vars[_t(src, nm)] = self.local_type(decl.child_by_field_name("type"))
        if t == "declaration_expression":
            nm = n.child_by_field_name("name")
            if nm is not None:
                env.vars[_t(src, nm)] = None
        if t == "invocation_expression":
            self.ctx.graph.call_sites += 1
            r = self.resolve_call(n, env)
            if r is None:
                self.ctx.graph.miss(self.is_external(n, env))
            else:
                m, conf, name_n = r
                if m.owner == "":
                    self.ctx.graph.add(CallEdge(self.f.rel, caller, name_n.start_point[0] + 1, self.f.rel, m.name, conf, m.line, name_n.start_point[1]))
                else:
                    self.emit_edge(name_n, caller, m, conf)
        elif t == "object_creation_expression":
            self.emit_new(n, env, caller)
        for c in n.children:
            self.visit(c, env, caller)

    def emit_new(self, n: Node, env: "_Scope", caller: str) -> None:
        g = self.ctx.graph
        g.call_sites += 1
        ty = n.child_by_field_name("type")
        fqn = self.resolve_type(ty)
        name_n = ty
        while name_n is not None and name_n.type in ("generic_name", "qualified_name", "nullable_type"):
            if name_n.type == "generic_name":
                name_n = next((c for c in name_n.children if c.type == "identifier"), None)
            elif name_n.type == "qualified_name":
                name_n = name_n.child_by_field_name("name")
            else:
                name_n = name_n.named_children[0] if name_n.named_children else None
        if fqn is None or name_n is None:
            g.unresolved += 1
            return
        tt = self.ctx.types[fqn]
        args_n = n.child_by_field_name("arguments")
        args = [a for a in args_n.named_children if a.type != "comment"] if args_n is not None else []
        if not tt.ctors:
            if tt.kind in ("class", "struct") and not args:
                g.add(CallEdge(self.f.rel, caller, name_n.start_point[0] + 1, tt.files[0].rel, (tt.fqn[len(tt.ns) + 1:] if tt.ns else tt.fqn) + ".<init>", "resolved", tt.line, name_n.start_point[1]))
            else:
                g.unresolved += 1
            return
        picked = self.pick(tt.ctors, args, env)
        if picked is None:
            g.unresolved += 1
            return
        m = picked[0]
        qual = (tt.fqn[len(tt.ns) + 1:] if tt.ns else tt.fqn) + ".<init>"
        g.add(CallEdge(self.f.rel, caller, name_n.start_point[0] + 1, m.rel or tt.files[0].rel, qual, picked[1], m.line, name_n.start_point[1]))
