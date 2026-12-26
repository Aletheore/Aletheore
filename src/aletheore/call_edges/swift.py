"""Swift call-edge extraction: types, extensions, protocols, label-matched overloads, declared-type receivers.
Calls resolve only when the callee's argument labels fit exactly one declaration and the receiver type is pinned by a
declaration. Closure parameter types, generics and implicit-member expressions are left unresolved."""
from __future__ import annotations

import re

from dataclasses import dataclass, field
from pathlib import Path

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .model import CallEdge, CallGraph, RefEdge, source_files

_PARSER = Parser(_g.SWIFT_LANGUAGE)


# Standard-library collection types whose element type is the single type argument.
_COLLECTIONS = {"Array", "Set", "ContiguousArray", "ArraySlice"}
# Calls on a collection that give back a collection of the same element type.
_KEEP_ELEMENTS = {"filter", "sorted", "reversed", "dropFirst", "dropLast", "prefix", "suffix", "shuffled", "lazy", "drop"}
# Calls whose closure takes one element of the collection.
_ELEMENT_CLOSURE = {"forEach", "map", "flatMap", "compactMap", "filter", "first", "firstIndex", "last", "lastIndex", "contains",
                    "allSatisfy", "sorted", "min", "max", "drop", "prefix", "partition", "removeAll", "compactMap", "contains", "reduce"}


_RETURNS_ELEMENT = {"first", "last"}


def _t(src: bytes, n: Node) -> str:
    return src[n.start_byte:n.end_byte].decode(errors="ignore")


@dataclass
class _Fn:
    name: str
    rel: str
    line: int
    params: list            # (label|None, has_default, variadic)
    ret: Node | None
    owner: str | None
    file: "_File | None" = None
    static: bool = False
    decl: "Node | None" = None
    inferred: bool = False   # one of several overloads the argument types could not tell apart


@dataclass
class _Type:
    name: str
    kind: str               # struct | class | enum | protocol | actor
    rel: str
    line: int
    file: "_File | None" = None
    bases: list = field(default_factory=list)     # (type node, file)
    methods: dict[str, list[_Fn]] = field(default_factory=dict)
    inits: list[_Fn] = field(default_factory=list)
    props: dict[str, tuple] = field(default_factory=dict)   # name -> (type node|None, init node|None, file)
    nested: dict[str, str] = field(default_factory=dict)
    cases: set = field(default_factory=set)
    aliased: set = field(default_factory=set)   # names this type redeclares with `typealias`
    ambiguous: bool = False
    has_extension_base: bool = False
    bounds: dict = field(default_factory=dict)   # generic parameter -> the type it is bound to
    tparams: list = field(default_factory=list)  # generic parameters as declared, to match type arguments


@dataclass
class _File:
    rel: str
    src: bytes
    root: Node
    module: str = ""


def _type_text(src: bytes, n: Node | None) -> str | None:
    """user_type / optional_type / array wrapper -> dotted simple name, or None."""
    if n is None:
        return None
    t = n.type
    if t in ("optional_type",):
        return _type_text(src, n.child_by_field_name("wrapped") or (n.named_children[0] if n.named_children else None))
    if t == "user_type":
        ids = [x for x in n.children if x.type == "type_identifier"]
        return ".".join(_t(src, i) for i in ids) if ids else None
    if t == "type_identifier":
        return _t(src, n)
    if t in ("existential_type", "opaque_type"):   # `any P` / `some P`
        return _type_text(src, n.named_children[0] if n.named_children else None)
    if t == "tuple_type" and len(n.named_children) == 1 and n.named_children[0].type == "tuple_type_item":
        item = n.named_children[0].child_by_field_name("element")   # `(any P)`
        return _type_text(src, item)
    return None


def _label_params(src: bytes, fn_node: Node):
    out = []
    previous_was_param = False
    for c in fn_node.children:
        if c.type == "=" and previous_was_param and out:
            # In a function's parameter list the default value is a sibling of the `parameter` node, not a child.
            label, _, variadic, ty = out[-1]
            out[-1] = (label, True, variadic, ty)
        previous_was_param = c.type == "parameter"
        if c.type != "parameter":
            continue
        ext = c.child_by_field_name("external_name")
        names = [x for x in c.children if x.type == "simple_identifier"]
        internal = c.child_by_field_name("name")
        label = None
        if ext is not None:
            label = None if _t(src, ext) == "_" else _t(src, ext)
        elif names:
            label = _t(src, names[0])
        has_default = c.child_by_field_name("default_value") is not None
        variadic = any(x.type == "..." for x in c.children)
        out.append((label, has_default, variadic, next((x for x in c.children if x.type in ("user_type", "optional_type", "existential_type", "opaque_type")), None)))
    return out


def _payload_params(src: bytes, params: Node):
    """(label|None, has_default, variadic, type node) for each associated value of an enum case."""
    out = []
    group: list[Node] = []

    def flush():
        if not group:
            return
        label = _t(src, group[0]) if len(group) > 1 and group[0].type == "simple_identifier" and group[1].type == ":" else None
        ty = next((x for x in group if x.type in ("user_type", "optional_type", "existential_type", "opaque_type")), None)
        out.append((label, any(x.type == "=" for x in group), any(x.type == "..." for x in group), ty))
        group.clear()

    for c in params.children:
        if c.type in ("(", ")"):
            continue
        if c.type == ",":
            flush()
        else:
            group.append(c)
    flush()
    return out


# tree-sitter-swift reads `each(...)` as the start of a parameter pack, which breaks a function named `each`. The
# stand-in is the same length, so every offset still points into the original source, where names are read from.
_EACH = re.compile(rb"\beach\b(?=[ \t]*[(<])")


def _parse_swift(src: bytes) -> Node:
    root = _PARSER.parse(src).root_node
    if root.has_error and _EACH.search(src):
        retry = _PARSER.parse(_EACH.sub(b"eacx", src)).root_node
        if not retry.has_error:
            return retry
    return root


def _generic_bounds(src: bytes, n: Node) -> dict:
    """Generic parameter -> the type it is bound to, from `<T: P>` and `where T: P`."""
    out: dict[str, str | None] = {}
    tps = next((x for x in n.children if x.type == "type_parameters"), None)
    for tp in (tps.named_children if tps is not None else []):
        name = next((x for x in tp.named_children if x.type == "type_identifier"), None)
        bound = next((x for x in tp.named_children if x.type == "user_type"), None)
        if name is not None and bound is not None:
            out[_t(src, name)] = _type_text(src, bound)
    where = next((x for x in n.children if x.type == "type_constraints"), None)
    for tc in (where.named_children if where is not None else []):
        ic = next((x for x in tc.named_children if x.type == "inheritance_constraint"), None)
        if ic is None:
            continue
        name = ic.child_by_field_name("constrained_type")
        bound = next((x for x in ic.named_children if x.type == "user_type"), None)
        if name is not None and bound is not None:
            out.setdefault(_t(src, name), _type_text(src, bound))
    return out


def extract_swift(repo: Path, graph: CallGraph) -> None:
    import hashlib
    parsed = []
    for path in source_files(repo, {".swift"}):
        if ".build" in path.parts:
            continue
        try:
            src = path.read_bytes()
        except OSError:
            continue
        root = _parse_swift(src)
        parsed.append(_File(path.relative_to(repo).as_posix(), src, root))
    # byte-identical copies of a file (vendored twins, per-platform duplicates) would make every type they
    # declare ambiguous: resolve each copy against a world that holds only that copy
    groups: dict[str, list[_File]] = {}
    for f in parsed:
        groups.setdefault(hashlib.sha1(f.src, usedforsecurity=False).hexdigest(), []).append(f)
    unique = [g[0] for g in groups.values() if len(g) == 1]
    dups = [g for g in groups.values() if len(g) > 1]
    for k in range(max([1] + [len(g) for g in dups])):
        index_files = unique + [g[k] if k < len(g) else g[0] for g in dups]
        walk_files = (unique if k == 0 else []) + [g[k] for g in dups if k < len(g)]
        ctx = _Ctx(graph)
        for f in index_files:
            ctx.files.append(f)
            ctx.index(f, f.root, None)
        ctx.resolve_extensions()
        ctx.finish_externals()
        for f in walk_files:
            _Walker(ctx, f).walk(f.root, None)
        calls = {(e.caller_file, e.line, e.col) for e in graph.edges}
        for f in walk_files:
            _SwiftRefs(ctx, f, calls).run()


class _Ctx:
    def __init__(self, graph: CallGraph):
        self.graph = graph
        self.files: list[_File] = []
        self.types: dict[str, _Type] = {}
        self.funcs: dict[str, list[_Fn]] = {}
        self.aliases: dict[str, set] = {}   # typealias name -> every target declared for it
        self.extensions: list = []          # (type name text, file, node)
        self.external: dict[str, "_Type"] = {}   # library types (URLRequest, String...) the repo only extends
        self.ext_methods: dict[str, list] = {}   # method name -> declarations in extensions of types outside the repo

    def index(self, f: _File, container: Node, outer: _Type | None) -> None:
        src = f.src
        for n in container.children:
            t = n.type
            if t in ("class_declaration", "protocol_declaration"):
                kind = _t(src, n.child_by_field_name("declaration_kind")) if n.child_by_field_name("declaration_kind") is not None else "class"
                nm = n.child_by_field_name("name")
                if kind == "extension":
                    self.extensions.append((_type_text(src, nm), f, n, outer))
                    continue
                name = _type_text(src, nm) or (_t(src, nm) if nm is not None else None)
                if name is None:
                    continue
                key = (outer.name + "." if outer else "") + name
                ty = self.types.get(key)
                if ty is not None and ty.rel != f.rel:
                    ty.ambiguous = True
                    continue
                ty = _Type(key, kind, f.rel, nm.start_point[0] + 1, f)
                ty.bounds = _generic_bounds(src, n)
                tps = next((x for x in n.children if x.type == "type_parameters"), None)
                ty.tparams = [_t(src, name) for tp in (tps.named_children if tps is not None else [])
                              if (name := next((x for x in tp.named_children if x.type == "type_identifier"), None))]
                self.types[key] = ty
                if outer is not None:
                    outer.nested[name] = key
                for c in n.children:
                    if c.type == "inheritance_specifier":
                        ty.bases.append((c.child_by_field_name("inherits_from") or (c.named_children[0] if c.named_children else None), f))
                body = n.child_by_field_name("body")
                self.index_members(f, body, ty)
            elif t == "typealias_declaration":
                name = next((c for c in n.named_children if c.type == "type_identifier"), None)
                target = next((c for c in n.named_children if c.type == "user_type"), None)
                if name is not None and target is not None and outer is None:
                    self.aliases.setdefault(_t(src, name), set()).add(_type_text(src, target))
            elif t == "function_declaration":
                nm = n.child_by_field_name("name")
                if nm is not None and outer is None:
                    fn = _Fn(_t(src, nm), f.rel, nm.start_point[0] + 1, _label_params(src, n), self.ret_type(n), None, f)
                    self.funcs.setdefault(fn.name, []).append(fn)

    def ret_type(self, fn_node: Node):
        after_arrow = False
        for c in fn_node.children:
            if c.type == "->":
                after_arrow = True
            elif after_arrow and c.type in ("user_type", "optional_type", "existential_type", "opaque_type"):
                return c
        return None

    def index_members(self, f: _File, body: Node | None, ty: _Type) -> None:
        src = f.src
        if body is None:
            return
        for m in body.children:
            t = m.type
            if t in ("function_declaration", "protocol_function_declaration"):
                nm = m.child_by_field_name("name")
                if nm is None:
                    continue
                mods = next((x for x in m.children if x.type == "modifiers"), None)
                static = mods is not None and any(_t(src, x) in ("static", "class") for x in mods.named_children)
                fn = _Fn(_t(src, nm), f.rel, nm.start_point[0] + 1, _label_params(src, m), self.ret_type(m), ty.name, f, static, decl=m)
                ty.methods.setdefault(fn.name, []).append(fn)
            elif t == "init_declaration":
                ty.inits.append(_Fn("init", f.rel, m.child_by_field_name("name").start_point[0] + 1 if m.child_by_field_name("name") is not None else m.start_point[0] + 1, _label_params(src, m), None, ty.name, f))
            elif t in ("property_declaration", "protocol_property_declaration"):
                pat = m.child_by_field_name("name")
                bound = pat.child_by_field_name("bound_identifier") if pat is not None else None
                ta = next((x for x in m.children if x.type == "type_annotation"), None)
                tn = ta.child_by_field_name("name") if ta is not None else None
                val = m.child_by_field_name("value")
                if bound is not None:
                    ty.props[_t(src, bound)] = (tn, val, f)
            elif t in ("class_declaration", "protocol_declaration"):
                self.index(f, _One(m), ty)
            elif t == "typealias_declaration":
                ty.aliased.update(_t(src, c) for c in m.named_children if c.type == "type_identifier")
            elif t == "enum_entry":
                last = None
                for c in m.children:
                    if c.type == "simple_identifier":
                        ty.cases.add(_t(src, c))
                        last = c
                    elif c.type == "enum_type_parameters" and last is not None:
                        # a case with a payload is called like a static function: `E.bad(code: 1)`
                        fn = _Fn(_t(src, last), f.rel, last.start_point[0] + 1, _payload_params(src, c), None, ty.name, f, True)
                        ty.methods.setdefault(fn.name, []).append(fn)

    def finish_externals(self) -> None:
        for name, holder in self.external.items():
            self.types[name] = holder
            for mname, fns in holder.methods.items():
                self.ext_methods.setdefault(mname, []).extend(fns)

    def resolve_extensions(self) -> None:
        for name, f, n, outer in self.extensions:
            if name is None:
                continue
            ty = self.types.get(name) or self.types.get((outer.name + "." if outer else "") + name)
            if ty is None:
                # extension of a library type (String, Array, Sequence...): its methods are kept by name for receivers we cannot type
                if "." in name or name in self.types:
                    continue
                holder = self.external.get(name)
                if holder is None:
                    holder = self.external[name] = _Type(name, "external", f.rel, n.start_point[0] + 1, f)
                self.index_members(f, n.child_by_field_name("body"), holder)
                continue
            for c in n.children:
                if c.type == "inheritance_specifier":
                    ty.bases.append((c.child_by_field_name("inherits_from") or (c.named_children[0] if c.named_children else None), f))
            self.index_members(f, n.child_by_field_name("body"), ty)


class _One:
    def __init__(self, n: Node):
        self.children = [n]


def _fit(fns: list[_Fn], labels: list[str | None], trailing: bool = False, all_: bool = False):
    """Swift labels are part of the name: the call's labels must equal the declaration's, skipping defaulted parameters.
    A trailing closure fills the next parameter that still needs a value (its label is not written at the call)."""
    ok = []
    for fn in fns:
        i = 0
        good = True
        params = fn.params
        pi = 0
        for lab in labels:
            while pi < len(params) and params[pi][0] != lab and params[pi][1] and not params[pi][2]:
                pi += 1
            if pi >= len(params):
                good = False
                break
            if params[pi][0] != lab and not params[pi][2]:
                good = False
                break
            if not params[pi][2]:
                pi += 1
        if good and trailing:
            # the closure takes the first parameter still waiting for a value, or else a defaulted one
            rest = [p for p in params[pi:] if not p[2]]
            if not rest:
                good = False
            else:
                waiting = next((i for i, p in enumerate(params[pi:]) if not p[1] and not p[2]), None)
                pi += (waiting if waiting is not None else 0) + 1
        if good:
            while pi < len(params):
                if not params[pi][1] and not params[pi][2]:
                    good = False
                    break
                pi += 1
        if good:
            ok.append(fn)
    keys = {(f.owner, f.name, f.rel, f.line) for f in ok}
    if all_:
        return ok
    return ok[0] if len(keys) == 1 else None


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

    def collection(self, prefix: str, name: str):
        """Element ("[]") or dictionary value ("[:]") type of the variable `name` as bound here: an inner
        binding of the name hides an outer one's, whether or not it is a collection itself."""
        s = self
        while s is not None:
            if name in s.vars or "[]" + name in s.vars or "[:]" + name in s.vars:
                return prefix + name in s.vars, s.vars.get(prefix + name)
            s = s.parent
        return False, None


class _Walker:
    def __init__(self, ctx: _Ctx, f: _File):
        self.cur_static = False
        self.ctx = ctx
        self.f = f
        self.src = f.src
        self.chain: list[_Type] = []

    # ---------- types ----------
    def resolve(self, name: str | None, chain=None) -> str | None:
        if not name:
            return None
        chain = self.chain if chain is None else chain
        if name == "Self" and chain:
            return chain[-1].name
        for i in range(len(chain) - 1, -1, -1):
            bound = chain[i].bounds.get(name)
            if bound and bound != name:
                return self.resolve(bound, chain[:i])
        for t in reversed(chain):
            cand = f"{t.name}.{name}"
            if cand in self.ctx.types:
                return cand
        first = name.split(".")[0]
        for t in reversed(chain):
            cand = t.nested.get(first)
            if cand:
                full = ".".join([cand] + name.split(".")[1:])
                if full in self.ctx.types:
                    return full
        if name in self.ctx.types and not self.ctx.types[name].ambiguous:
            return name
        targets = self.ctx.aliases.get(name)
        if targets and len(targets) == 1 and name not in self.ctx.types and not any(name in t.aliased for t in chain):
            target = next(iter(targets))
            if target not in self.ctx.aliases:
                return self.resolve(target, [])   # a top-level alias names a top-level type
        return None

    def bases_of(self, ty: _Type) -> list[str]:
        cache = self.ctx.__dict__.setdefault("bases_cache", {})
        if ty.name in cache:
            return cache[ty.name]
        cache[ty.name] = []
        out = []
        for node, f in ty.bases:
            r = _Walker(self.ctx, f).resolve(_type_text(f.src, node), self.chain_of(ty))
            if r and r != ty.name:
                out.append(r)
        cache[ty.name] = out
        return out

    def chain_of(self, ty: _Type):
        parts = ty.name.split(".")
        return [self.ctx.types[".".join(parts[:i])] for i in range(1, len(parts) + 1) if ".".join(parts[:i]) in self.ctx.types]

    def unknown_base(self, ty: _Type, depth: int = 0) -> bool:
        if depth > 5 or ty.kind == "external":
            return True
        names = {self.ctx.types[b].name.split(".")[-1] for b in self.bases_of(ty)}
        for node, f in ty.bases:
            nm = (_type_text(f.src, node) or "").split(".")[-1]
            if nm not in names:
                if ty.kind in ("struct", "enum", "protocol") or nm in ("Error", "Equatable", "Hashable", "Codable", "Sendable", "CustomStringConvertible", "Comparable", "Identifiable", "Decodable", "Encodable", "CaseIterable", "RawRepresentable"):
                    continue
                return True
        return any(self.unknown_base(self.ctx.types[b], depth + 1) for b in self.bases_of(ty))

    def methods_of(self, tname: str, name: str, depth: int = 0, seen=None):
        seen = seen if seen is not None else set()
        if tname in seen or depth > 6 or tname not in self.ctx.types:
            return []
        seen.add(tname)
        ty = self.ctx.types[tname]
        out = list(ty.methods.get(name, []))
        if out:
            return out
        for b in self.bases_of(ty):
            out.extend(self.methods_of(b, name, depth + 1, seen))
        return out

    def prop_type(self, tname: str, name: str, depth: int = 0):
        ty = self.ctx.types.get(tname)
        if ty is None or depth > 5:
            return None
        if name in ty.props:
            tn, val, f = ty.props[name]
            w = _Walker(self.ctx, f)
            w.chain = self.chain_of(ty)
            if tn is not None:
                return w.resolve(_type_text(f.src, tn))
            if val is not None:
                return w.type_of(val, _Scope(None), 0)
            return None
        for b in self.bases_of(ty):
            r = self.prop_type(b, name, depth + 1)
            if r:
                return r
        return None

    def declared_type(self, e: Node, env: _Scope):
        """(type node, its file) that a name, or a property of a typed value, is declared with."""
        if e.type == "simple_identifier":
            name = _t(self.src, e)
            scope = env
            while scope is not None:
                if name in scope.vars:   # the scope that binds the name: a shadowing one hides an outer type
                    node = scope.vars.get("<>" + name)
                    return (node, self.f) if node is not None else None
                scope = scope.parent
            for ty in reversed(self.chain):
                if name in ty.props:
                    tn, _, f = ty.props[name]
                    return (tn, f) if tn is not None else None
        elif e.type == "navigation_expression":
            tgt = e.child_by_field_name("target")
            suf = e.child_by_field_name("suffix")
            sname = suf.child_by_field_name("suffix") if suf is not None else None
            rt = self.type_of(tgt, env, 1) if tgt is not None and sname is not None else None
            ty = self.ctx.types.get(rt) if rt else None
            if ty is not None and _t(self.src, sname) in ty.props:
                tn, _, f = ty.props[_t(self.src, sname)]
                return (tn, f) if tn is not None else None
        return None

    def type_argument(self, recv: Node, owner: _Type | None, member: str | None, env: _Scope) -> str | None:
        """When a member of generic `owner` is declared as one of its parameters, the type that `recv`'s declared
        type passes for it: `let b: Box<T>` gives `T` for `b.value` when `value: A` and `Box<A>`."""
        if owner is None or member not in owner.tparams:
            return None
        declared = self.declared_type(recv, env)
        if declared is None:
            return None
        node, f = declared
        args = next((x for x in node.children if x.type == "type_arguments"), None) if node.type == "user_type" else None
        if args is None or len(args.named_children) != len(owner.tparams):
            return None
        found = self.resolve(_type_text(f.src, args.named_children[owner.tparams.index(member)]))
        return found if found in self.ctx.types else None

    # ---------- walk ----------
    def walk(self, container: Node, outer: _Type | None) -> None:
        src = self.src
        for n in container.children:
            t = n.type
            if t in ("class_declaration", "protocol_declaration"):
                kind = _t(src, n.child_by_field_name("declaration_kind")) if n.child_by_field_name("declaration_kind") is not None else "class"
                nm = n.child_by_field_name("name")
                name = _type_text(src, nm) or (_t(src, nm) if nm is not None else None)
                if kind == "extension":
                    base = self.ctx.types.get(name or "") or (self.ctx.types.get(f"{outer.name}.{name}") if outer else None)
                    ty = base
                else:
                    key = (outer.name + "." if outer else "") + (name or "")
                    ty = self.ctx.types.get(key)
                if ty is None:
                    continue
                self.chain.append(ty)
                body = n.child_by_field_name("body")
                for m in (body.children if body is not None else []):
                    self.member(m, ty)
                self.chain.pop()
            elif t == "function_declaration":
                self.function(n, None)
            elif t == "property_declaration":
                self.visit(n, _Scope(None), "<init>")

    def member(self, m: Node, ty: _Type) -> None:
        t = m.type
        if t == "function_declaration":
            self.function(m, ty)
        elif t == "init_declaration":
            self.function(m, ty, init=True)
        elif t == "subscript_declaration":
            self.subscript(m, ty)
        elif t in ("class_declaration", "protocol_declaration"):
            self.walk(_One(m), ty)
        elif t == "property_declaration":
            self.visit(m, _Scope(None), f"{ty.name}.<init>")

    def function(self, n: Node, ty: _Type | None, init: bool = False) -> None:
        src = self.src
        nm = n.child_by_field_name("name")
        name = "init" if init else (_t(src, nm) if nm is not None else "?")
        env = _Scope(None)
        self.bind_params(n, env)
        mods = next((x for x in n.children if x.type == "modifiers"), None)
        self.cur_static = mods is not None and any(_t(src, x) in ("static", "class") for x in mods.named_children)
        if ty is not None:
            env.vars["self"] = ty.name
        body = n.child_by_field_name("body")
        if body is not None:
            self.visit(body, env, f"{ty.name}.{name}" if ty is not None else name)

    def subscript(self, n: Node, ty: _Type) -> None:
        env = _Scope(None)
        self.bind_params(n, env)
        env.vars["self"] = ty.name
        ret = next((c for c in n.children if c.type in ("user_type", "optional_type", "array_type", "existential_type", "opaque_type")), None)
        if ret is not None:
            env.vars["newValue"] = self.resolve(_type_text(self.src, ret))
            env.vars["#newValue"] = _type_text(self.src, ret)
            el = self.elem_from_node(ret)
            if el:
                env.vars["[]newValue"] = el
        for c in n.children:
            if c.type == "computed_property":
                self.visit(c, env, f"{ty.name}.subscript")

    def bind_params(self, n: Node, env: _Scope) -> None:
        src = self.src
        bounds = _generic_bounds(src, n)
        for c in n.children:
            if c.type == "parameter":
                names = [x for x in c.children if x.type == "simple_identifier"]
                internal = c.child_by_field_name("name")
                bound = None
                # `foo bar: T` -> bar is the second simple_identifier; `bar: T` -> the first
                if len(names) >= 2:
                    bound = names[1]
                elif names:
                    bound = names[0]
                tn = next((x for x in c.children if x.type in ("user_type", "optional_type", "existential_type", "opaque_type")), None)
                if bound is not None:
                    declared = _type_text(src, tn)
                    env.vars[_t(src, bound)] = self.resolve(bounds.get(declared, declared))
                    env.vars["#" + _t(src, bound)] = declared
                    env.vars["<>" + _t(src, bound)] = tn
                    mapping = next((x for x in c.children if x.type == "dictionary_type"), None)
                    if mapping is not None and mapping.named_children:
                        env.vars["[:]" + _t(src, bound)] = self.resolve(_type_text(src, mapping.named_children[-1]))
                    pt = next((x for x in c.children if x.type in ("user_type", "optional_type", "array_type", "existential_type", "opaque_type")), None)
                    el = self.elem_from_node(pt)
                    if el:
                        env.vars["[]" + _t(src, bound)] = el

    def visit(self, n: Node, env: _Scope, caller: str) -> None:
        t = n.type
        src = self.src
        if t in ("function_body", "statements", "if_statement", "for_statement", "lambda_literal", "switch_entry", "while_statement"):
            env = env.child() if t != "statements" else env
        if t == "function_declaration":
            nm = n.child_by_field_name("name")
            if nm is not None:
                inner = env.child()
                for c in n.children:
                    if c.type == "parameter":
                        names = [x for x in c.children if x.type == "simple_identifier"]
                        bound = names[1] if len(names) >= 2 else (names[0] if names else None)
                        tn = next((x for x in c.children if x.type in ("user_type", "optional_type", "existential_type", "opaque_type")), None)
                        if bound is not None:
                            inner.vars[_t(src, bound)] = self.resolve(_type_text(src, tn))
                env.vars[_t(src, nm)] = ("F", _Fn(_t(src, nm), self.f.rel, nm.start_point[0] + 1, _label_params(src, n), self.ctx.ret_type(n), None, self.f))
                body = n.child_by_field_name("body")
                if body is not None:
                    self.visit(body, inner, caller)
            return
        if t == "property_declaration":
            pat = n.child_by_field_name("name")
            bound = pat.child_by_field_name("bound_identifier") if pat is not None else None
            ta = next((x for x in n.children if x.type == "type_annotation"), None)
            tn = ta.child_by_field_name("name") if ta is not None else None
            val = n.child_by_field_name("value")
            if val is not None:
                self.visit(val, env, caller)
            if bound is not None:
                env.vars[_t(src, bound)] = self.resolve(_type_text(src, tn)) if tn is not None else (self.type_of(val, env, 0) if val is not None else None)
                env.vars["<>" + _t(src, bound)] = tn
                el = self.elem_from_node(tn) if tn is not None else (self.elem_of(val, env, 0) if val is not None else None)
                if el:
                    env.vars["[]" + _t(src, bound)] = el
            return
        if t == "for_statement":
            item = n.child_by_field_name("item")
            if item is not None:
                b = item.child_by_field_name("bound_identifier")
                if b is not None:
                    seen_in = False
                    iterable = None
                    for x in n.children:
                        if x.type == "in":
                            seen_in = True
                        elif seen_in and iterable is None and x.is_named:
                            iterable = x
                    env.vars[_t(src, b)] = self.elem_of(iterable, env, 0)
        if t in ("if_statement", "guard_statement"):
            kids = n.children
            for i, b in enumerate(kids):
                if b.type != "simple_identifier" or n.field_name_for_child(i) != "bound_identifier":
                    continue
                src_expr = None   # this binding's own initializer: up to the next binding
                for j in range(i + 1, len(kids) - 1):
                    if kids[j].type in (",", "else", "{"):
                        break
                    if kids[j].type == "=":
                        src_expr = kids[j + 1]
                        break
                if src_expr is None:  # `if let a {`: the same a, unwrapped
                    env.vars[_t(src, b)] = env.lookup(_t(src, b))[1]
                    continue
                env.vars[_t(src, b)] = self.type_of(src_expr, env, 0)
                if src_expr.type == "simple_identifier":
                    f_, raw = env.lookup("#" + _t(src, src_expr))
                    if f_:
                        env.vars["#" + _t(src, b)] = raw
        if t == "lambda_literal":
            el = self.ctx.__dict__.get("closure_hints", {}).get(n.start_byte)
            many = el if isinstance(el, list) else None
            if many is not None:
                for i, ty_ in enumerate(many):
                    env.vars[f"${i}"] = ty_
                el = many[0] if len(many) == 1 else None
            env.vars["$0"] = el if many is None or len(many) == 1 else many[0]
            params = next((x for x in n.children if x.type == "lambda_function_type"), None)
            plist = []
            if params is not None:
                lp = next((x for x in params.children if x.type == "lambda_function_type_parameters"), None)
                plist = [x for x in (lp.named_children if lp is not None else []) if x.type == "lambda_parameter"]
            for i, p in enumerate(plist):
                pn = next((x for x in p.children if x.type == "simple_identifier"), None)
                pt = next((x for x in p.children if x.type in ("user_type", "optional_type", "existential_type", "opaque_type")), None)
                if pn is not None:
                    declared = self.resolve(_type_text(src, pt)) if pt is not None else None
                    env.vars[_t(src, pn)] = declared or (many[i] if many is not None and i < len(many) else (el if len(plist) == 1 else None))
        if t == "switch_statement":
            self.visit_switch(n, env, caller)
            return
        if t == "call_expression":
            self.one_call(n, env, caller)
            self.closure_hints(n, env)
            self.closure_param_hints(n, env)
        after_else = False
        for c in n.children:
            after_else = after_else or c.type == "else"
            # a guard's else block leaves the scope: what it declares is not seen by what follows
            self.visit(c, env.child() if t == "guard_statement" and after_else else env, caller)

    # ---------- element types of collections ----------
    def elem_from_node(self, node: Node | None, f: _File | None = None, chain=None) -> str | None:
        """`[Opt]`, `Set<Opt>`, `Array<Opt>?` -> the element type, when it is a type of this repository."""
        f = f or self.f
        while node is not None and node.type == "optional_type":
            node = node.child_by_field_name("wrapped") or (node.named_children[0] if node.named_children else None)
        if node is None:
            return None
        inner = None
        if node.type == "array_type":
            inner = next((x for x in node.named_children if x.type in ("user_type", "optional_type", "existential_type", "opaque_type")), None)
        elif node.type == "user_type":
            ids = [x for x in node.children if x.type == "type_identifier"]
            ta = next((x for x in node.children if x.type == "type_arguments"), None)
            if ids and _t(f.src, ids[-1]) in _COLLECTIONS and ta is not None and len(ta.named_children) == 1:
                inner = ta.named_children[0]
        if inner is None:
            return None
        r = _Walker(self.ctx, f).resolve(_type_text(f.src, inner), self.chain if chain is None else chain)
        return r if r in self.ctx.types else None

    def prop_elem(self, tname: str, name: str, depth: int = 0) -> str | None:
        ty = self.ctx.types.get(tname)
        if ty is None or depth > 5:
            return None
        if name in ty.props:
            tn, val, f = ty.props[name]
            return self.elem_from_node(tn, f, self.chain_of(ty)) if tn is not None else None
        for b in self.bases_of(ty):
            r = self.prop_elem(b, name, depth + 1)
            if r:
                return r
        return None

    def elem_of(self, e: Node | None, env: _Scope, depth: int = 0) -> str | None:
        if e is None or depth > 6:
            return None
        t = e.type
        src = self.src
        if t in ("postfix_expression", "parenthesized_expression", "tuple_expression"):
            inner = e.child_by_field_name("target") or (e.named_children[0] if len(e.named_children) == 1 else None)
            return self.elem_of(inner, env, depth + 1)
        if t == "simple_identifier":
            n = _t(src, e)
            found, v = env.collection("[]", n)
            if found:
                return v
            if env.lookup(n)[0]:
                return None
            for ty in reversed(self.chain):
                r = self.prop_elem(ty.name, n)
                if r:
                    return r
                if n in ty.props or self.unknown_base(ty):
                    return None
            return None
        if t == "navigation_expression":
            tgt = e.child_by_field_name("target")
            suf = e.child_by_field_name("suffix")
            sname = suf.child_by_field_name("suffix") if suf is not None else None
            if tgt is None or sname is None:
                return None
            rt = self.type_of(tgt, env, depth + 1)
            return self.prop_elem(rt, _t(src, sname)) if rt else None
        if t == "call_expression":
            c0 = e.children[0] if e.children else None
            if c0 is not None and c0.type == "navigation_expression":
                tgt = c0.child_by_field_name("target")
                suf = c0.child_by_field_name("suffix")
                sname = suf.child_by_field_name("suffix") if suf is not None else None
                if sname is not None and _t(src, sname) in _KEEP_ELEMENTS and tgt is not None:
                    return self.elem_of(tgt, env, depth + 1)
            tgt = self.callee(e, env, depth + 1)
            if tgt is not None and tgt.ret is not None:
                ow = self.ctx.types.get(tgt.owner) if tgt.owner else None
                return self.elem_from_node(tgt.ret, tgt.file, self.chain_of(ow) if ow else [])
        return None

    def closure_hints(self, call: Node, env: _Scope) -> None:
        """A closure handed to a collection function sees one element: `$0`, or its one named parameter."""
        c0 = call.children[0] if call.children else None
        if c0 is None or c0.type != "navigation_expression":
            return
        tgt = c0.child_by_field_name("target")
        suf = c0.child_by_field_name("suffix")
        sname = suf.child_by_field_name("suffix") if suf is not None else None
        if tgt is None or sname is None or _t(self.src, sname) not in _ELEMENT_CLOSURE:
            return
        el = self.elem_of(tgt, env, 0)
        if not el:
            return
        hints = self.ctx.__dict__.setdefault("closure_hints", {})
        stack = [x for x in call.children if x.type in ("call_suffix", "value_arguments")]
        while stack:
            x = stack.pop()
            if x.type == "lambda_literal":
                hints[x.start_byte] = el
            elif x.type in ("call_suffix", "value_arguments", "value_argument"):
                stack.extend(x.named_children)

    def closure_param_hints(self, call: Node, env: _Scope) -> None:
        """A closure argument takes the parameter types of the function type its parameter was declared with."""
        lambdas = []
        suffix = next((c for c in call.children if c.type == "call_suffix"), None)
        if suffix is None:
            return
        for x in suffix.children:
            if x.type == "lambda_literal":
                lambdas.append((None, x))
            elif x.type == "value_arguments":
                for a in x.named_children:
                    v = a.child_by_field_name("value")
                    if v is not None and v.type == "lambda_literal":
                        lab = a.child_by_field_name("name")
                        lambdas.append((_t(self.src, lab.named_children[0]) if lab is not None and lab.named_children else None, v))
        if not lambdas:
            return
        tgt = self.callee(call, env)
        if tgt is None or tgt.decl is None or tgt.file is None:
            return
        fsrc = tgt.file.src
        fparams = []
        for c in tgt.decl.children:
            if c.type != "parameter":
                continue
            ext = c.child_by_field_name("external_name")
            names = [x for x in c.children if x.type == "simple_identifier"]
            label = (None if _t(fsrc, ext) == "_" else _t(fsrc, ext)) if ext is not None else (_t(fsrc, names[0]) if names else None)
            ft = next((x for x in c.children if x.type == "function_type"), None)
            if ft is not None:
                fparams.append((label, ft))
        used: set[int] = set()
        hints = self.ctx.__dict__.setdefault("closure_hints", {})
        for lab, lam in lambdas:
            idx = next((i for i, (pl, _) in enumerate(fparams) if i not in used and lab is not None and pl == lab), None)
            if idx is None:
                idx = next((i for i in range(len(fparams)) if i not in used), None)
            if idx is None:
                continue
            used.add(idx)
            tup = fparams[idx][1].child_by_field_name("params")
            items = [it for it in (tup.named_children if tup is not None else []) if it.type == "tuple_type_item"]
            tys = []
            for it in items:
                tn = next((y for y in it.children if y.type in ("user_type", "optional_type", "existential_type", "opaque_type", "array_type")), None)
                tys.append(self.resolve(_type_text(fsrc, tn)) if tn is not None else None)
            if any(tys) and lam.start_byte not in hints:
                hints[lam.start_byte] = tys

    def visit_switch(self, n: Node, env: _Scope, caller: str) -> None:
        """`case let d as Bar:` and `case is Bar:` type the bound name or the switched identifier inside the case."""
        subject = next((x for x in n.children if x.type == "simple_identifier"), None)
        subject_name = _t(self.src, subject) if subject is not None else None
        for x in n.children:
            if x.type != "switch_entry":
                self.visit(x, env, caller)
                continue
            inner = env.child()
            pat = next((y for y in x.children if y.type == "switch_pattern"), None)
            p = next((y for y in pat.children if y.type == "pattern"), None) if pat is not None else None
            if p is not None:
                ty = next((y for y in p.children if y.type in ("user_type", "optional_type", "existential_type", "opaque_type")), None)
                r = self.resolve(_type_text(self.src, ty)) if ty is not None else None
                if r in self.ctx.types:
                    bound = next((y for y in p.children if y.type == "pattern"), None)
                    if bound is not None:
                        inner.vars[_t(self.src, bound).replace("let ", "").replace("var ", "").strip()] = r
                    elif subject_name and any(y.type == "is" for y in p.children):
                        inner.vars[subject_name] = r
            self.visit(x, inner, caller)

    # ---------- typing ----------
    def type_of(self, e: Node | None, env: _Scope, depth: int = 0) -> str | None:
        if e is None or depth > 5:
            return None
        t = e.type
        src = self.src
        if t in ("postfix_expression", "parenthesized_expression", "await_expression", "try_expression"):
            # `try`, `try?` and `try!` are a named first child of try_expression: the typed expression is the one after it
            inner = e.child_by_field_name("target") or next((x for x in e.named_children if x.type != "try_operator"), None)
            return self.type_of(inner, env, depth + 1)
        if t == "tuple_expression" and len(e.named_children) == 1:
            return self.type_of(e.named_children[0], env, depth + 1)
        if t in ("ternary_expression", "nil_coalescing_expression"):
            values = e.named_children[1:] if t == "ternary_expression" else e.named_children
            found_types = {self.type_of(v, env, depth + 1) for v in values if src[v.start_byte:v.end_byte] != b"nil"}
            return found_types.pop() if len(found_types) == 1 else None
        if t == "as_expression":
            ty = next((x for x in e.children if x.type in ("user_type", "optional_type", "existential_type", "opaque_type")), None)
            r = self.resolve(_type_text(src, ty))
            return r if r in self.ctx.types else None
        if t == "self_expression":
            found, v = env.lookup("self")
            return v if found else (self.chain[-1].name if self.chain else None)
        if t == "simple_identifier":
            n = _t(src, e)
            found, v = env.lookup(n)
            if found:
                return v if isinstance(v, str) else None
            for ty in reversed(self.chain):
                r = self.prop_type(ty.name, n)
                if r:
                    return r
                if n in ty.props or self.unknown_base(ty):
                    return None
            return None
        if t == "navigation_expression":
            tgt = e.child_by_field_name("target")
            suf = e.child_by_field_name("suffix")
            sname = suf.child_by_field_name("suffix") if suf is not None else None
            if tgt is None or sname is None:
                return None
            rt = self.type_of(tgt, env, depth + 1)
            if rt is None and _t(src, sname) in _RETURNS_ELEMENT:
                return self.elem_of(tgt, env, depth + 1)
            if rt is None and tgt.type == "simple_identifier" and not env.lookup(_t(src, tgt))[0] \
                    and not any(_t(src, tgt) in ty.props for ty in self.chain):
                rt = self.resolve(_t(src, tgt))  # `A.shared`
            if not rt:
                return None
            ty, name = self.ctx.types.get(rt), _t(src, sname)
            if ty is not None and name in ty.props and ty.props[name][0] is not None:
                given = self.type_argument(tgt, ty, _type_text(ty.props[name][2].src, ty.props[name][0]), env)
                if given:
                    return given
            return self.prop_type(rt, name)
        if t == "call_expression":
            c0 = e.children[0] if e.children else None
            suffix = next((c for c in e.children if c.type == "call_suffix"), None)
            if c0 is not None and suffix is not None and src[suffix.start_byte:suffix.start_byte + 1] == b"[":
                if b".." in src[suffix.start_byte:suffix.end_byte]:
                    return None   # a range gives a slice, not an element
                if c0.type == "simple_identifier":
                    found, value = env.collection("[:]", _t(src, c0))
                    if found:
                        return value
                return self.elem_of(c0, env, depth + 1)
            if c0 is not None and c0.type == "simple_identifier":
                nm = _t(src, c0)
                if not env.lookup(nm)[0]:
                    r = self.resolve(nm)
                    if r is not None:
                        return r
            tgt = self.callee(e, env, depth + 1)
            if tgt is not None and tgt.ret is not None:
                ow = self.ctx.types.get(tgt.owner) if tgt.owner else None
                if c0 is not None and c0.type == "navigation_expression":
                    given = self.type_argument(c0.child_by_field_name("target"), ow,
                                               _type_text(tgt.file.src, tgt.ret), env)
                    if given:
                        return given
                w = _Walker(self.ctx, tgt.file)
                w.chain = self.chain_of(ow) if ow else []
                return w.resolve(_type_text(tgt.file.src, tgt.ret))
        return None

    # ---------- calls ----------
    def labels(self, call: Node) -> list[str | None]:
        va = None
        trailing = False
        for c in call.children:
            if c.type == "call_suffix":
                va = next((x for x in c.children if x.type == "value_arguments"), None)
                trailing = any(x.type == "lambda_literal" for x in c.children)
        out: list[str | None] = []
        for a in (va.named_children if va is not None else []):
            if a.type == "value_argument":
                lab = a.child_by_field_name("name")
                out.append(_t(self.src, lab.named_children[0]) if lab is not None and lab.named_children else None)
        if trailing:
            out.append("<trailing>")
        return out

    def ext_fallback(self, name: str, fit):
        """Receiver of unknown type and a method name only a library-type extension in this repo declares: that declaration."""
        fns = self.ctx.ext_methods.get(name)
        if not fns or any(name in t.methods for t in self.ctx.types.values() if t.kind != "external"):
            return None
        r = fit(fns)
        if r is None:
            return None
        import dataclasses
        return dataclasses.replace(r, inferred=True)

    def arg_type_text(self, v: Node | None, env: _Scope) -> str | None:
        if v is None:
            return None
        if v.type == "simple_identifier":
            f_, raw = env.lookup("#" + _t(self.src, v))
            if f_ and raw:
                return raw
        t = v.type
        if t in ("line_string_literal", "multi_line_string_literal"):
            return "String"
        if t == "integer_literal":
            return "Int"
        if t == "boolean_literal":
            return "Bool"
        if t == "real_literal":
            return "Double"
        return self.type_of(v, env, 1)

    _PRIMS = {"String", "Int", "Bool", "Double", "Float", "Data", "Date", "URL", "UInt", "Int64", "UInt8", "Character"}

    def concrete(self, name: str) -> bool:
        return name in self._PRIMS or name in self.ctx.types

    def pick_overload(self, ok: list, call: Node, env: _Scope):
        """Same labels, different parameter types: keep the overloads whose parameter types agree with the known argument types."""
        suffix = next((c for c in call.children if c.type == "call_suffix"), None)
        va = next((x for x in (suffix.children if suffix is not None else []) if x.type == "value_arguments"), None)
        args = [a for a in (va.named_children if va is not None else []) if a.type == "value_argument"]
        c0 = call.children[0] if call.children else None
        if c0 is not None and c0.type == "simple_identifier" and len({f.static for f in ok}) > 1:
            ok = [f for f in ok if f.static == self.cur_static]  # a bare call from a static method sees the static overload, else the instance one
            if len(ok) == 1:
                return ok[0]
        types = [self.arg_type_text(a.child_by_field_name("value"), env) for a in args]
        good = []
        if not any(types):
            good = list(ok)
            ok = []
        for fn in ok:
            if len(fn.params) < len(args):
                continue
            fine = True
            for a_ty, p in zip(types, fn.params):
                if a_ty is None or p[3] is None:
                    continue
                p_ty = _type_text(fn.file.src, p[3]) if fn.file is not None else None
                if p_ty is not None and p_ty != a_ty and self.concrete(p_ty) and self.concrete(a_ty):
                    fine = False
                    break
            if fine:
                good.append(fn)
        keys = {(f.owner, f.name, f.rel, f.line) for f in good}
        if len(keys) == 1:
            return good[0]
        if good and len({(f.owner, f.rel) for f in good}) == 1:
            import dataclasses
            return dataclasses.replace(min(good, key=lambda f: f.line), inferred=True)  # same type, same labels: the first overload stands for the set
        return None

    def callee(self, call: Node, env: _Scope, depth: int = 0):
        src = self.src
        c0 = call.children[0] if call.children else None
        if c0 is not None and c0.type == "prefix_expression" and _t(src, c0).lstrip().startswith("!") and c0.named_children \
                and c0.named_children[-1].type == "simple_identifier":
            c0 = c0.named_children[-1]  # the grammar reads `!f(x)` as `(!f)(x)`: the callee is still `f`
        labels = self.labels(call)
        trailing = labels and labels[-1] == "<trailing>"
        if trailing:
            labels = labels[:-1]
        if c0 is None:
            return None

        def fit(fns):
            r = _fit(fns, labels, bool(trailing))
            if r is not None:
                return r
            ok = _fit(fns, labels, bool(trailing), all_=True)
            return self.pick_overload(ok, call, env) if len(ok) > 1 else None

        if c0.type == "simple_identifier":
            name = _t(src, c0)
            found, v = env.lookup(name)
            if found:
                if isinstance(v, tuple) and v[0] == "F":
                    return fit([v[1]])
                return None
            for ty in reversed(self.chain):
                m = self.methods_of(ty.name, name)
                if m:
                    return fit(m)
                if self.unknown_base(ty):
                    return None
            cands = self.ctx.funcs.get(name)
            return fit(cands) if cands else None
        if c0.type == "navigation_expression":
            tgt = c0.child_by_field_name("target")
            suf = c0.child_by_field_name("suffix")
            sname = suf.child_by_field_name("suffix") if suf is not None else None
            if tgt is None or sname is None:
                return None
            name = _t(src, sname)
            if tgt.type == "super_expression" and self.chain:
                todo = list(self.bases_of(self.chain[-1]))
                seen_b: set[str] = set()
                while todo:
                    b = todo.pop(0)
                    bt = self.ctx.types.get(b)
                    if bt is None or bt.kind == "protocol" or b in seen_b:
                        continue
                    seen_b.add(b)
                    fns = bt.inits if name == "init" else self.methods_of(b, name)
                    if fns:
                        return fit(fns)  # an init-less superclass inherits its own superclass's inits
                    todo.extend(self.bases_of(bt))
                return None
            if tgt.type == "simple_identifier" and not env.lookup(_t(src, tgt))[0]:
                ty = self.resolve(_t(src, tgt))
                if ty is not None and not any(_t(src, tgt) in t_.props for t_ in self.chain):
                    m = [f for f in self.methods_of(ty, name) if f.static]
                    return fit(m) if m else None
            rt = self.type_of(tgt, env, depth + 1)
            if rt is None:
                return self.ext_fallback(name, fit)
            m = self.methods_of(rt, name)
            return fit(m) if m else None
        return None

    def one_call(self, call: Node, env: _Scope, caller: str) -> None:
        g = self.ctx.graph
        src = self.src
        c0 = call.children[0] if call.children else None
        if c0 is not None and c0.type == "prefix_expression" and _t(src, c0).lstrip().startswith("!") and c0.named_children \
                and c0.named_children[-1].type == "simple_identifier":
            c0 = c0.named_children[-1]  # `!f(x)` parses as `(!f)(x)`
        if c0 is None:
            return
        suffix = next((c for c in call.children if c.type == "call_suffix"), None)
        if suffix is None or src[suffix.start_byte:suffix.start_byte + 1] == b"[":
            return  # a subscript, not a call
        g.call_sites += 1
        labels = [x for x in self.labels(call) if x != "<trailing>"]
        if c0.type == "simple_identifier":
            name = _t(src, c0)
            if not env.lookup(name)[0] and not any(self.methods_of(t.name, name) for t in self.chain) and name not in self.ctx.funcs:
                ty = self.resolve(name)
                if ty is not None:
                    tt = self.ctx.types[ty]
                    if tt.kind == "external" and tt.inits:
                        init = _fit(tt.inits, labels)
                        if init is not None:
                            g.add(CallEdge(self.f.rel, caller, c0.start_point[0] + 1, init.rel, f"{tt.name}.init", "resolved", init.line, c0.start_point[1]))
                            return
                    if tt.kind in ("struct", "class", "actor", "enum"):
                        # sourcekit resolves `Type(...)` to the type declaration itself, so that is the edge target
                        g.add(CallEdge(self.f.rel, caller, c0.start_point[0] + 1, tt.rel, f"{tt.name}.init", "resolved", tt.line, c0.start_point[1]))
                        return
        tgt = self.callee(call, env)
        if tgt is None:
            g.unresolved += 1
            return
        if c0.type == "simple_identifier":
            name_n = c0
        else:
            suf = c0.child_by_field_name("suffix")
            name_n = suf.child_by_field_name("suffix") if suf is not None else None
        if name_n is None:
            g.unresolved += 1
            return
        qual = f"{tgt.owner}.{tgt.name}" if tgt.owner else tgt.name
        g.add(CallEdge(self.f.rel, caller, name_n.start_point[0] + 1, tgt.rel, qual, "inferred" if tgt.inferred else "resolved", tgt.line, name_n.start_point[1]))



class _SwiftRefs(_Walker):
    """Reference edges: superclasses and conformances (inherits), every type named in a type, cast, `X.self`,
    attribute, extension or static receiver (type_ref), and functions or methods passed as values (value_ref).
    A name at a place the call graph already resolved is left to the call graph."""

    def __init__(self, ctx, f, calls):
        super().__init__(ctx, f)
        self.calls = calls
        self.seen: set = set()
        self.tparams: list[set] = []
        self.locals: list[set] = []

    def run(self) -> None:
        self.container(self.f.root, "<module>")

    # ---------- emit ----------
    def emit(self, node, holder, tname, kind) -> None:
        ty = self.ctx.types.get(tname)
        if ty is None or ty.kind == "external":
            return
        row, col = node.start_point
        if (self.f.rel, row + 1, col) in self.calls:
            return
        key = (node.start_byte, tname, kind)
        if key in self.seen:
            return
        self.seen.add(key)
        self.ctx.graph.ref(RefEdge(self.f.rel, holder, row + 1, ty.rel, ty.name, kind, "resolved", ty.line, col))

    def emit_fn(self, node, holder, fns) -> None:
        lines = {(fn.rel, fn.line) for fn in fns}
        if len(lines) != 1:
            self.ctx.graph.ref_miss(not fns)
            return
        fn = fns[0]
        row, col = node.start_point
        if (self.f.rel, row + 1, col) in self.calls:
            return
        key = (node.start_byte, fn.rel, fn.line)
        if key in self.seen:
            return
        self.seen.add(key)
        self.ctx.graph.ref(RefEdge(self.f.rel, holder, row + 1, fn.rel, f"{fn.owner}.{fn.name}" if fn.owner else fn.name,
                                   "value_ref", "resolved", fn.line, col))

    def hidden(self, name: str) -> bool:
        return any(name in ps for ps in self.tparams) or any(name in ls for ls in self.locals)

    def type_params(self, n) -> set:
        tp = next((x for x in n.children if x.type == "type_parameters"), None)
        out = set()
        for p in (tp.named_children if tp is not None else []):
            pn = next((x for x in p.children if x.type == "type_identifier"), None)
            if pn is not None:
                out.add(_t(self.src, pn))
        return out

    def bound_names(self, body) -> set:
        """Every name a body binds: parameters, let/var (tuples included), if/guard/case/catch bindings, loop and
        closure variables. Nested type declarations keep their own."""
        out = set()
        todo = [body]
        while todo:
            n = todo.pop()
            pat = n.type in ("pattern", "lambda_parameter", "parameter")
            for i, x in enumerate(n.children):
                if x.type == "simple_identifier" and (pat or n.field_name_for_child(i) in ("bound_identifier", "name")):
                    out.add(_t(self.src, x))
                elif x.type not in ("class_declaration", "protocol_declaration"):
                    todo.append(x)
        return out

    # ---------- types ----------
    def user_type(self, n, holder, kind="type_ref") -> None:
        """Each type along `Outer.Inner<A, B>`, then the type arguments."""
        ids = [x for x in n.children if x.type == "type_identifier"]
        if ids and not self.hidden(_t(self.src, ids[0])) and _t(self.src, ids[0]) != "Self":
            for i, idn in enumerate(ids):
                tn = self.resolve(".".join(_t(self.src, x) for x in ids[:i + 1]))
                if tn is None:
                    if i == len(ids) - 1:
                        self.ctx.graph.ref_miss(True)
                    continue
                self.emit(idn, holder, tn, kind if i == len(ids) - 1 else "type_ref")
        for x in n.children:
            if x.type == "type_arguments":
                self.walk(x, holder)

    def inherits(self, spec, holder) -> None:
        for x in spec.children:
            if x.type == "user_type":
                self.user_type(x, holder, "inherits")
            else:
                self.walk(x, holder)

    # ---------- declarations ----------
    def container(self, node, holder) -> None:
        for n in node.children:
            self.decl(n, holder)

    def decl(self, n, holder) -> None:
        t = n.type
        src = self.src
        if t in ("import_declaration", "comment", "multiline_comment"):
            return
        if t in ("class_declaration", "protocol_declaration"):
            kn = n.child_by_field_name("declaration_kind")
            kind = _t(src, kn) if kn is not None else "class"
            nm = n.child_by_field_name("name")
            outer = self.chain[-1] if self.chain else None
            if kind == "extension":
                name = _type_text(src, nm)
                ty = self.ctx.types.get(name or "") or (self.ctx.types.get(f"{outer.name}.{name}") if outer else None)
                if nm is not None and nm.type == "user_type":
                    self.user_type(nm, holder)
            else:
                name = _type_text(src, nm) or (_t(src, nm) if nm is not None else None)
                ty = self.ctx.types.get((outer.name + "." if outer else "") + (name or ""))
            if ty is not None and ty.kind != "external":
                self.chain.append(ty)
            self.tparams.append(self.type_params(n))
            h = ty.name if ty is not None and ty.kind != "external" else holder
            for x in n.children:
                if x.type == "inheritance_specifier":
                    self.inherits(x, h)
                elif x.type in ("class_body", "enum_class_body", "protocol_body"):
                    for m in x.children:
                        self.decl(m, h)
                elif x.type not in ("type_identifier", "user_type", "type_parameters") or x.start_byte != (nm.start_byte if nm is not None else -1):
                    if x.type not in ("type_identifier",):
                        self.walk(x, h)
            self.tparams.pop()
            if ty is not None and ty.kind != "external":
                self.chain.pop()
            return
        if t in ("function_declaration", "init_declaration", "protocol_function_declaration", "subscript_declaration"):
            nm = n.child_by_field_name("name")
            name = "init" if t == "init_declaration" else ("subscript" if t == "subscript_declaration" else (_t(src, nm) if nm is not None else "?"))
            h = f"{self.chain[-1].name}.{name}" if self.chain else name
            self.tparams.append(self.type_params(n))
            self.locals.append(self.bound_names(n))
            for x in n.children:
                if nm is None or x.start_byte != nm.start_byte:
                    self.walk(x, h)
            self.locals.pop()
            self.tparams.pop()
            return
        if t in ("property_declaration", "protocol_property_declaration", "typealias_declaration"):
            h = f"{self.chain[-1].name}.<init>" if self.chain else "<module>"
            self.locals.append(self.bound_names(n))
            self.walk(n, h)
            self.locals.pop()
            return
        self.walk(n, holder)

    # ---------- bodies ----------
    def walk(self, n, holder) -> None:
        t = n.type
        if t in ("comment", "multiline_comment", "line_string_literal", "multi_line_string_literal") and t != "line_string_literal":
            return
        if t in ("class_declaration", "protocol_declaration", "function_declaration", "init_declaration"):
            self.decl(n, holder)
            return
        if t == "lambda_literal":
            self.locals.append(self.bound_names(n))
            for x in n.children:
                self.walk(x, holder)
            self.locals.pop()
            return
        if t == "user_type":
            self.user_type(n, holder)
            return
        if t == "navigation_expression":
            self.navigation(n, holder)
            return
        if t == "value_argument":
            vals = [x for x in n.named_children if x.type != "value_argument_label"]
            if len(vals) == 1 and vals[0].type == "simple_identifier":
                self.bare_value(vals[0], holder)
        if t == "simple_identifier" and n.parent is not None and n.parent.type == "call_expression" and n.parent.children[0].start_byte == n.start_byte:
            self.bare_type(n, holder)  # `Type(...)` the call graph did not resolve: left to emit's check
            return
        for x in n.children:
            self.walk(x, holder)

    def bare_type(self, n, holder) -> None:
        name = _t(self.src, n)
        if not name[:1].isupper() or name == "Self" or self.hidden(name) or any(name in ty.props for ty in self.chain):
            return
        tn = self.resolve(name)
        if tn is not None:
            self.emit(n, holder, tn, "type_ref")

    def bare_value(self, n, holder) -> None:
        """`xs.map(transform)`: a function or method of the enclosing type passed by name."""
        name = _t(self.src, n)
        if self.hidden(name) or any(name in ty.props for ty in self.chain):
            return
        if name[:1].isupper():
            self.bare_type(n, holder)
            return
        for ty in reversed(self.chain):
            m = self.methods_of(ty.name, name)
            if m:
                self.emit_fn(n, holder, m)
                return
            if self.unknown_base(ty):
                return
        cands = self.ctx.funcs.get(name)
        if cands:
            self.emit_fn(n, holder, cands)

    def navigation(self, n, holder) -> None:
        """`A.B.c`: each leading type, then `.c` as a method value when nothing calls it."""
        segs = []
        cur = n
        while cur is not None and cur.type == "navigation_expression":
            suf = cur.child_by_field_name("suffix")
            sname = suf.child_by_field_name("suffix") if suf is not None else None
            segs.append(sname)
            cur = cur.child_by_field_name("target")
        segs.reverse()
        head = cur
        owner = None
        if head is not None and head.type == "simple_identifier":
            name = _t(self.src, head)
            if name[:1].isupper() and name != "Self" and not self.hidden(name) and not any(name in ty.props for ty in self.chain):
                owner = self.resolve(name)
                if owner is not None:
                    self.emit(head, holder, owner, "type_ref")
        elif head is not None and head.type == "self_expression" and self.chain:
            owner = self.chain[-1].name
        elif head is not None:
            self.walk(head, holder)
        for i, sn in enumerate(segs):
            if sn is None:
                break
            name = _t(self.src, sn)
            last = i == len(segs) - 1
            if owner is not None and name[:1].isupper():
                nxt = self.resolve(f"{owner}.{name}") if f"{owner}.{name}" in self.ctx.types else None
                if nxt is not None:
                    self.emit(sn, holder, nxt, "type_ref")
                    owner = nxt
                    continue
            if owner is not None and name not in ("self", "init", "Type") and last and not self.called(n):
                ty = self.ctx.types.get(owner)
                if ty is not None and name not in ty.props and name not in ty.cases:
                    m = self.methods_of(owner, name)
                    if m:
                        self.emit_fn(sn, holder, m)
            owner = None
        # arguments inside the suffixes (`a[b]`, `.x(of: y)`) and anything else nested
        cur = n
        while cur is not None and cur.type == "navigation_expression":
            for x in cur.children:
                if x.type == "navigation_suffix":
                    for y in x.children:
                        if y.type not in ("simple_identifier", "."):
                            self.walk(y, holder)
            cur = cur.child_by_field_name("target")

    def called(self, nav) -> bool:
        """Applied, not passed: the callee of a call, or followed on its line by `(` or a trailing closure (the
        grammar can fold `a\n + b.c(x)` into a call of the whole sum)."""
        p = nav.parent
        if p is not None and p.type == "call_expression" and p.children[0].start_byte == nav.start_byte:
            return True
        rest = self.src[nav.end_byte:self.src.find(b"\n", nav.end_byte) if self.src.find(b"\n", nav.end_byte) >= 0 else len(self.src)]
        return rest.lstrip()[:1] in (b"(", b"{")
