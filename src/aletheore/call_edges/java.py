"""Java call-edge extraction: declared types, lexical scopes, arity + argument-type overload selection.
Anything that depends on generics, lambdas' inferred parameter types or an unknown supertype stays unresolved."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .model import CallEdge, CallGraph, RefEdge, source_files, RefsOnlyGraph

_PARSER = Parser(_g.JAVA_LANGUAGE)
# Scope key prefix for a block-local type (a class, record, interface or enum declared in a method body), seen by
# reference resolution only: call resolution never looks up such a key, so its edges are unchanged.
_LT = "\x00T"
_TYPE_DECLS = ("class_declaration", "interface_declaration", "enum_declaration", "record_declaration", "annotation_type_declaration")
_JAVA_LANG = {"Object", "String", "Integer", "Long", "Short", "Byte", "Character", "Boolean", "Float", "Double", "Number",
              "Void", "Class", "Enum", "Record", "Iterable", "Comparable", "Runnable", "Thread", "Throwable", "Exception",
              "Error", "RuntimeException", "IllegalArgumentException", "IllegalStateException", "NullPointerException",
              "UnsupportedOperationException", "IndexOutOfBoundsException", "ClassCastException", "Override",
              "Deprecated", "SuppressWarnings", "FunctionalInterface", "SafeVarargs", "StringBuilder", "Math", "System",
              "CharSequence", "AutoCloseable", "Cloneable", "InterruptedException", "ClassNotFoundException",
              "CloneNotSupportedException", "ArithmeticException", "NumberFormatException", "StackOverflowError",
              "OutOfMemoryError", "AssertionError", "Iterable", "ThreadLocal", "Process", "Runtime", "SecurityException"}
_PRIMS = {"int", "long", "short", "byte", "char", "boolean", "float", "double"}


def _t(src: bytes, n: Node) -> str:
    return src[n.start_byte:n.end_byte].decode(errors="ignore")


@dataclass
class _M:
    name: str
    line: int
    params: list            # type nodes
    varargs: bool
    ret: Node | None
    static: bool
    owner: str              # fqn of declaring type
    tparams: set = field(default_factory=set)


@dataclass
class _Type:
    fqn: str
    name: str
    rel: str
    kind: str
    node: Node | None
    outer: str | None
    line: int
    superclass: Node | None = None
    ifaces: list[Node] = field(default_factory=list)
    methods: dict[str, list[_M]] = field(default_factory=dict)
    ctors: list[_M] = field(default_factory=list)
    fields: dict[str, Node] = field(default_factory=dict)
    nested: dict[str, str] = field(default_factory=dict)
    tparams: set[str] = field(default_factory=set)
    file: "_File | None" = None


@dataclass
class _File:
    rel: str
    src: bytes
    root: Node
    pkg: str
    singles: dict[str, str] = field(default_factory=dict)      # simple -> fqn
    wildcards: list[str] = field(default_factory=list)         # package or type fqns
    static_singles: dict[str, list[str]] = field(default_factory=dict)   # member -> [owner fqn]
    static_wild: list[str] = field(default_factory=list)
    tops: list[str] = field(default_factory=list)


def _dotted(src: bytes, n: Node) -> str:
    return _t(src, n).replace(" ", "").replace("\n", "")


def extract_java(repo: Path, graph: CallGraph) -> None:
    types: dict[str, _Type] = {}
    pkg_types: dict[str, dict[str, str]] = {}
    files: list[_File] = []
    for path in source_files(repo, {".java"}):
        if path.name in ("module-info.java", "package-info.java"):
            continue
        try:
            src = path.read_bytes()
        except OSError:
            continue
        root = _PARSER.parse(src).root_node
        pkg_node = next((c for c in root.children if c.type == "package_declaration"), None)
        pkg_id = next((c for c in pkg_node.children if c.type in ("scoped_identifier", "identifier")), None) if pkg_node else None
        pkg = _dotted(src, pkg_id) if pkg_id is not None else ""
        f = _File(path.relative_to(repo).as_posix(), src, root, pkg)
        files.append(f)
        for c in root.children:
            if c.type == "import_declaration":
                static = any(x.type == "static" for x in c.children)
                name = next((x for x in c.children if x.type in ("scoped_identifier", "identifier")), None)
                if name is None:
                    continue
                full = _dotted(src, name)
                star = any(x.type == "asterisk" for x in c.children)
                if static:
                    if star:
                        f.static_wild.append(full)
                    else:
                        owner, _, member = full.rpartition(".")
                        f.static_singles.setdefault(member, []).append(owner)
                elif star:
                    f.wildcards.append(full)
                else:
                    f.singles[full.rsplit(".", 1)[-1]] = full
            elif c.type in _TYPE_DECLS:
                _index_type(f, c, None, types, pkg_types)
    ctx = _Ctx(types, pkg_types, graph)
    for f in files:
        w = _Walker(f, ctx)
        for c in f.root.children:
            if c.type in _TYPE_DECLS:
                w.visit_type(c, None, _Scope(None))


class _Ctx:
    def __init__(self, types, pkg_types, graph):
        self.types = types
        self.pkg_types = pkg_types
        self.graph = graph
        self.anon_supers: dict[str, str] = {}


def _index_type(f: _File, node: Node, outer: _Type | None, types, pkg_types) -> _Type | None:
    src = f.src
    nm = node.child_by_field_name("name")
    if nm is None:
        return None
    name = _t(src, nm)
    fqn = (outer.fqn + "." if outer else (f.pkg + "." if f.pkg else "")) + name
    kind = node.type.replace("_declaration", "")
    t = _Type(fqn, name, f.rel, kind, node, outer.fqn if outer else None, nm.start_point[0] + 1, file=f)
    tp = node.child_by_field_name("type_parameters")
    if tp is not None:
        for p in tp.named_children:
            n0 = next((x for x in p.named_children if x.type == "type_identifier"), None)
            if n0 is not None:
                t.tparams.add(_t(src, n0))
    sc = node.child_by_field_name("superclass")
    if sc is not None and sc.named_children:
        t.superclass = sc.named_children[0]
    for key in ("interfaces",):
        ifs = node.child_by_field_name(key)
        if ifs is not None:
            for tl in ifs.named_children:
                t.ifaces.extend(x for x in tl.named_children if x.type in ("type_identifier", "generic_type", "scoped_type_identifier"))
    for c in node.children:
        if c.type == "extends_interfaces":
            for tl in c.named_children:
                t.ifaces.extend(x for x in tl.named_children if x.type in ("type_identifier", "generic_type", "scoped_type_identifier"))
    types[fqn] = t
    if outer is None:
        pkg_types.setdefault(f.pkg, {})[name] = fqn
        f.tops.append(fqn)
    else:
        outer.nested[name] = fqn
    body = node.child_by_field_name("body")
    if node.type == "record_declaration":
        params = node.child_by_field_name("parameters")
        for p in (params.named_children if params is not None else []):
            if p.type == "formal_parameter":
                t.fields[_t(src, p.child_by_field_name("name"))] = p.child_by_field_name("type")
                nm_ = _t(src, p.child_by_field_name("name"))
                t.methods.setdefault(nm_, []).append(_M(nm_, p.start_point[0] + 1, [], False, p.child_by_field_name("type"), False, fqn))
    if body is not None:
        _index_members(f, body, t, types, pkg_types)
    return t


def _index_members(f: _File, body: Node, t: _Type, types, pkg_types) -> None:
    src = f.src
    members = []
    for c in body.children:
        if c.type == "enum_body_declarations":
            members.extend(c.children)
        else:
            members.append(c)
    for m in members:
        if m.type in _TYPE_DECLS:
            _index_type(f, m, t, types, pkg_types)
        elif m.type == "method_declaration":
            nm = m.child_by_field_name("name")
            params, varargs = _params(src, m)
            mods = next((x for x in m.children if x.type == "modifiers"), None)
            static = mods is not None and any(x.type == "static" for x in mods.children)
            mtp = set()
            tpn = m.child_by_field_name("type_parameters")
            if tpn is not None:
                for p_ in tpn.named_children:
                    n0 = next((x for x in p_.named_children if x.type == "type_identifier"), None)
                    if n0 is not None:
                        mtp.add(_t(src, n0))
            t.methods.setdefault(_t(src, nm), []).append(_M(_t(src, nm), nm.start_point[0] + 1, params, varargs, m.child_by_field_name("type"), static, t.fqn, mtp))
        elif m.type == "constructor_declaration":
            nm = m.child_by_field_name("name")
            params, varargs = _params(src, m)
            t.ctors.append(_M(_t(src, nm), nm.start_point[0] + 1, params, varargs, None, False, t.fqn))
        elif m.type == "field_declaration":
            ty = m.child_by_field_name("type")
            for d in m.children:
                if d.type == "variable_declarator":
                    t.fields[_t(src, d.child_by_field_name("name"))] = ty
        elif m.type == "enum_constant":
            nm = m.child_by_field_name("name")
            t.fields[_t(src, nm)] = None  # enum constant: type is the enum itself (set lazily)
            t.fields[_t(src, nm)] = ("enum", t.fqn)


def _params(src: bytes, m: Node):
    out, varargs = [], False
    pl = m.child_by_field_name("parameters")
    for p in (pl.named_children if pl is not None else []):
        if p.type == "formal_parameter":
            out.append(p.child_by_field_name("type"))
        elif p.type == "spread_parameter":
            varargs = True
            out.append(next((x for x in p.named_children if x.type not in ("variable_declarator", "modifiers")), None))
    return out, varargs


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
        self.chain: list[_Type] = []     # enclosing types, outermost first
        self.tp_stack: list[set[str]] = []
        self.skip_hier = False

    # ---------- type resolution ----------
    def tparams_in_scope(self) -> set[str]:
        out = set()
        for t in self.chain:
            out |= t.tparams
        for s in self.tp_stack:
            out |= s
        return out

    def resolve_name(self, name: str) -> str | None:
        """Simple type name as seen from the current position -> fqn."""
        if name in self.tparams_in_scope():
            return None
        for t in reversed(self.chain):
            if t.name == name and t.kind != "anon":
                return t.fqn
            # While resolving a type's own supertypes its hierarchy is not known yet; an enclosing type's is.
            hit = t.nested.get(name) if self.skip_hier and t is self.chain[-1] else self.nested_in_hierarchy(t, name, 0)
            if hit:
                return hit
        f = self.f
        for top in f.tops:
            if self.ctx.types[top].name == name:
                return top
        if name in f.singles and f.singles[name] in self.ctx.types:
            return f.singles[name]
        local = self.ctx.pkg_types.get(f.pkg, {}).get(name)
        if local:
            return local
        for w in f.wildcards:
            cand = f"{w}.{name}"
            if cand in self.ctx.types:
                return cand
        return None

    def nested_in_hierarchy(self, t: _Type, name: str, depth: int) -> str | None:
        if depth > 5:
            return None
        if name in t.nested:
            return t.nested[name]
        for sup in self.supers(t):
            hit = self.nested_in_hierarchy(self.ctx.types[sup], name, depth + 1)
            if hit:
                return hit
        return None

    def resolve_type(self, node: Node | None, f: _File | None = None) -> str | None:
        if node is None:
            return None
        src = self.src
        t = node.type
        if t == "type_identifier":
            return self.resolve_name(_t(src, node))
        if t == "generic_type":
            first = next((c for c in node.named_children if c.type in ("type_identifier", "scoped_type_identifier")), None)
            return self.resolve_type(first)
        if t == "scoped_type_identifier":
            text = _dotted(src, node)
            if text in self.ctx.types:
                return text
            parts = [c for c in node.named_children]
            if len(parts) == 2:
                outer = self.resolve_type(parts[0])
                if outer:
                    return self.ctx.types[outer].nested.get(_t(src, parts[1]))
            return None
        return None

    def supers(self, t: _Type) -> list[str]:
        """In-repo direct supertypes (resolved in the declaring file's context)."""
        if t.kind == "anon":
            s = self.ctx.anon_supers.get(t.fqn)
            return [s] if s and s in self.ctx.types else []
        cache = self.ctx.__dict__.setdefault("super_cache", {})
        if t.fqn in cache:
            return cache[t.fqn]
        w = _Walker(t.file, self.ctx)
        w.chain = self.chain_of(t, w)
        w.skip_hier = True
        out = []
        for n in ([t.superclass] if t.superclass is not None else []) + t.ifaces:
            r = w.resolve_type(n)
            if r and r in self.ctx.types:
                out.append(r)
        cache[t.fqn] = out
        return out

    def chain_of(self, t: _Type, w: "_Walker") -> list[_Type]:
        chain = []
        cur = t
        while cur is not None:
            chain.append(cur)
            cur = self.ctx.types.get(cur.outer) if cur.outer else None
        return list(reversed(chain))

    def has_unknown_super(self, t: _Type, depth: int = 0) -> bool:
        if depth > 5:
            return True
        if t.kind == "anon":
            s = self.ctx.anon_supers.get(t.fqn)
            return not (s and s in self.ctx.types) or self.has_unknown_super(self.ctx.types[s], depth + 1)
        cache = self.ctx.__dict__.setdefault("unk_cache", {})
        if t.fqn in cache:
            return cache[t.fqn]
        w = _Walker(t.file, self.ctx)
        w.chain = self.chain_of(t, w)
        w.skip_hier = True
        res = False
        for n in ([t.superclass] if t.superclass is not None else []) + t.ifaces:
            r = w.resolve_type(n)
            if r is None or r not in self.ctx.types or self.has_unknown_super(self.ctx.types[r], depth + 1):
                res = True
                break
        cache[t.fqn] = res
        return res

    # ---------- members ----------
    def collect_methods(self, fqn: str, name: str, depth: int = 0, seen=None):
        seen = seen if seen is not None else set()
        if fqn in seen or depth > 6:
            return []
        seen.add(fqn)
        t = self.ctx.types[fqn]
        out = list(t.methods.get(name, []))
        for sup in self.supers(t):
            out.extend(self.collect_methods(sup, name, depth + 1, seen))
        return out

    def find_field(self, fqn: str, name: str, depth: int = 0):
        if depth > 6 or fqn not in self.ctx.types:
            return None
        t = self.ctx.types[fqn]
        if name in t.fields:
            ty = t.fields[name]
            if isinstance(ty, tuple):
                return ty[1]
            w = _Walker(t.file, self.ctx)
            w.chain = self.chain_of(t, w)
            return w.local_type(ty)
        for sup in self.supers(t):
            r = self.find_field(sup, name, depth + 1)
            if r:
                return r
        return None

    def pick(self, cands: list[_M], args: list[Node], env: "_Scope"):
        r = self.pick_exact(cands, args, env)
        if r is not None:
            return r
        # Overloads of one method on one type that the argument types cannot tell apart share a name and a file:
        # name the first as an `inferred` edge instead of dropping the call.
        n = len(args)
        fitting = [m for m in cands if len(m.params) == n or (m.varargs and n >= len(m.params) - 1)]
        if len(fitting) >= 2 and len({m.owner for m in fitting}) == 1 and not any(m.tparams for m in fitting):
            fitting = self.narrow_known(fitting, args, env)
            return min(fitting, key=lambda m: m.line), "inferred"
        return None

    def narrow_known(self, fitting: list[_M], args: list[Node], env: "_Scope") -> list[_M]:
        """Drop the overloads an argument of KNOWN type cannot be passed to, even when other arguments have unknown types;
        what is left still has to be guessed between, but the guess is among fewer."""
        atypes = [self.arg_ty(a, env) for a in args]
        keep = []
        for m in fitting:
            if m.varargs or len(m.params) != len(args):
                keep.append(m)
                continue
            if any(a is not None and self.applicable(a, self.param_ty(m, i)) is False for i, a in enumerate(atypes)):
                continue
            keep.append(m)
        return keep or fitting

    def pick_exact(self, cands: list[_M], args: list[Node], env: "_Scope"):
        """Java overload resolution in miniature: phases 1-2 (fixed arity, no varargs expansion) then phase 3
        (varargs). Returns (_M, confidence) or None whenever an argument type or applicability is unknown."""
        n = len(args)
        seen, uniq = set(), []
        for m in cands:
            key = (len(m.params), m.varargs, tuple(self.param_text(m, i) for i in range(len(m.params))))
            if key in seen:
                continue
            seen.add(key)
            uniq.append(m)
        p12 = [m for m in uniq if len(m.params) == n]
        p3 = [m for m in uniq if m.varargs and n >= len(m.params) - 1]
        fitting = []
        for m in p12 + p3:
            if m not in fitting:
                fitting.append(m)
        if not fitting:
            return None
        if len(fitting) == 1:
            return fitting[0], "resolved"
        atypes = [self.arg_ty(a, env) for a in args]
        if any(a is None for a in atypes):
            return None
        app = []
        for m in p12:
            if m.varargs:
                continue  # array-typed parameter: none of our (non-array) argument types applies
            verdicts = [self.applicable(a, self.param_ty(m, i)) for i, a in enumerate(atypes)]
            if any(v is False for v in verdicts):
                continue
            if any(v is None for v in verdicts):
                return None
            app.append(m)
        if len(app) == 1:
            return app[0], "inferred"
        if len(app) > 1:
            best = [m for m in app if all(m is o or self.more_specific(m, o) for o in app)]
            return (best[0], "inferred") if len(best) == 1 else None
        app3 = []
        for m in p3:
            k = len(m.params) - 1
            verdicts = []
            for i, a in enumerate(atypes):
                pi = i if i < k else k
                pt = self.param_ty(m, pi)
                verdicts.append(self.applicable(a, pt))
            if any(v is False for v in verdicts):
                continue
            if any(v is None for v in verdicts):
                return None
            app3.append(m)
        if len(app3) == 1:
            return app3[0], "inferred"
        if len(app3) > 1:
            best = [m for m in app3 if all(m is o or len(m.params) > len(o.params) for o in app3)]
            return (best[0], "inferred") if len(best) == 1 else None
        return None

    def param_text(self, m: _M, i: int) -> str:
        p = m.params[i]
        return _t(self.ctx.types[m.owner].file.src, p) if p is not None else "?"

    def param_ty(self, m: _M, i: int):
        owner = self.ctx.types[m.owner]
        w = _Walker(owner.file, self.ctx)
        w.chain = self.chain_of(owner, w)
        w.tp_stack = [m.tparams]
        p = m.params[i] if i < len(m.params) else None
        if p is None:
            return None
        r = w.local_type(p)
        if r is None:
            return None
        if r.startswith("prim:"):
            return ("P", r[5:])
        return ("T", r)

    def all_supers(self, fqn: str, depth: int = 0) -> set[str]:
        out: set[str] = set()
        if depth > 6 or fqn not in self.ctx.types:
            return out
        for s_ in self.supers(self.ctx.types[fqn]):
            out.add(s_)
            out |= self.all_supers(s_, depth + 1)
        return out

    _WIDEN = {"byte": {"short", "int", "long", "float", "double"}, "short": {"int", "long", "float", "double"}, "char": {"int", "long", "float", "double"},
              "int": {"long", "float", "double"}, "long": {"float", "double"}, "float": {"double"}}
    _BOX = {"int": "Integer", "long": "Long", "double": "Double", "float": "Float", "boolean": "Boolean", "char": "Character", "byte": "Byte", "short": "Short"}

    def applicable(self, a, p):
        """True / False / None(unknown) for passing an argument of type `a` to a parameter of type `p`."""
        if p is None or a is None:
            return None
        if a == ("P", "null"):
            return None
        a_arr = a[0] == "P" and a[1].endswith("[]")
        p_arr = p[0] == "P" and p[1].endswith("[]")
        if a_arr or p_arr:
            if p == ("P", "Object"):
                return True
            if a_arr and p_arr:
                if a[1] == p[1]:
                    return True
                return False if a[1][:-2] in _PRIMS or p[1][:-2] in _PRIMS else None   # Object[] accepts String[] ...
            other = p if a_arr else a      # an array is only assignable to Object, Cloneable and Serializable
            return None if other[0] == "P" and other[1] in ("Cloneable", "Serializable") else False
        if p[0] == "P" and p[1] == "Object":
            return True
        if a[0] == "T" and p[0] == "T":
            if a[1] == p[1] or p[1] in self.all_supers(a[1]):
                return True
            return None if self.has_unknown_super(self.ctx.types[a[1]]) else False
        if a[0] == "T" and p[0] == "P":
            if p[1] in _PRIMS:
                return False
            return None if self.has_unknown_super(self.ctx.types[a[1]]) else False
        if a[0] == "P" and p[0] == "T":
            return False if (a[1] in _PRIMS or a[1] == "String") else None
        # both external / primitive simple names
        if a[1] == p[1]:
            return True
        a_thr = a[1].endswith(("Exception", "Error")) or a[1] == "Throwable"
        if a_thr and p[1] in ("Throwable", "Exception", "Error", "RuntimeException") or a_thr and p[1].endswith(("Exception", "Error")):
            # a library exception type: every such type is a Throwable, and further than that its ancestry is unknown
            return True if p[1] == "Throwable" else (None if p[1] != a[1] else True)
        if a_thr and (p[1] in _PRIMS or p[1] in ("String", "CharSequence", "Number", "Integer", "Long", "Boolean")):
            return False
        if p[1] == "Throwable" and (a[1] in _PRIMS or a[1] == "String"):
            return False
        if a[1] in _PRIMS:
            if p[1] in self._WIDEN.get(a[1], ()):
                return True
            if self._BOX.get(a[1]) == p[1]:
                return True
            return False
        if p[1] in _PRIMS:
            return self._BOX.get(p[1]) == a[1] or False
        if a[1] == "String":
            return None if p[1] in ("CharSequence", "Comparable", "Serializable") else False
        return None if (a[1] in ("Integer", "Long", "Double", "Float", "Short", "Byte", "Character", "Boolean") and p[1] in ("Number", "Comparable", "Serializable")) else (False if a[1] in ("Integer", "Long", "Double", "Float", "Short", "Byte", "Character", "Boolean") else None)

    def more_specific(self, m: _M, o: _M) -> bool:
        if len(m.params) != len(o.params):
            return False
        for i in range(len(m.params)):
            if self.applicable(self.param_ty(m, i), self.param_ty(o, i)) is not True:
                return False
        return True

    def arg_ty(self, e: Node, env: "_Scope"):
        t = e.type
        if t == "string_literal":
            return ("P", "String")
        if t in ("decimal_integer_literal", "hex_integer_literal", "octal_integer_literal", "binary_integer_literal"):
            return ("P", "long" if _t(self.src, e).lower().endswith("l") else "int")
        if t == "character_literal":
            return ("P", "char")
        if t in ("true", "false"):
            return ("P", "boolean")
        if t == "null_literal":
            return ("P", "null")
        if t == "decimal_floating_point_literal":
            return ("P", "float" if _t(self.src, e).lower().endswith("f") else "double")
        if t == "parenthesized_expression" and e.named_children:
            return self.arg_ty(e.named_children[0], env)
        if t == "lambda_expression" or t == "method_reference":
            return None
        if t == "identifier":
            found, ty = env.lookup(_t(self.src, e))
            if found:
                if ty is None:
                    return None
                return ("P", ty[5:]) if ty.startswith("prim:") else ("T", ty)
        r = self.type_of(e, env)
        if r:
            return ("P", r[5:]) if r.startswith("prim:") else ("T", r)
        return None

    # ---------- typing ----------
    def type_of(self, e: Node | None, env: "_Scope", depth: int = 0) -> str | None:
        if e is None or depth > 5:
            return None
        t = e.type
        src = self.src
        if t == "parenthesized_expression":
            return self.type_of(e.named_children[0] if e.named_children else None, env, depth + 1)
        if t == "cast_expression":
            ct = e.child_by_field_name("type")
            if ct is not None and ct.type in ("integral_type", "floating_point_type", "boolean_type"):
                return "prim:" + _t(src, ct)
            return self.resolve_type(ct)
        if t == "object_creation_expression":
            if any(c.type == "class_body" for c in e.children):
                return None
            return self.resolve_type(e.child_by_field_name("type"))
        if t == "this":
            return self.chain[-1].fqn if self.chain and self.chain[-1].kind != "anon" else None
        if t == "identifier":
            n = _t(src, e)
            found, ty = env.lookup(n)
            if found:
                return ty if isinstance(ty, str) and not ty.startswith("prim:") else None
            for tt in reversed(self.chain):
                if tt.kind == "anon":
                    return None
                r = self.find_field(tt.fqn, n)
                if r:
                    return r
                if n in tt.fields or self.has_unknown_super(tt):
                    return None
            return None
        if t == "field_access":
            obj = e.child_by_field_name("object")
            fld = _t(src, e.child_by_field_name("field"))
            if obj.type == "identifier" and not env.lookup(_t(src, obj))[0] and self.as_type(obj, env):
                return self.find_field(self.as_type(obj, env), fld)
            recv = self.type_of(obj, env, depth + 1)
            return self.find_field(recv, fld) if recv else None
        if t == "method_invocation":
            r = self.resolve_call(e, env, depth + 1)
            if r is None:
                return None
            m = r[0]
            if m.ret is None:
                return None
            owner = self.ctx.types[m.owner]
            w = self if owner.file is self.f else _Walker(owner.file, self.ctx)
            saved, saved_tp = w.chain, w.tp_stack
            w.chain = self.chain_of(owner, w)
            w.tp_stack = [m.tparams]
            try:
                return w.local_type(m.ret)
            finally:
                w.chain, w.tp_stack = saved, saved_tp
        return None

    def as_type(self, e: Node, env: "_Scope") -> str | None:
        """An identifier / dotted expression that names an in-repo type."""
        src = self.src
        if e.type == "identifier":
            n = _t(src, e)
            if env.lookup(n)[0]:
                return None
            for tt in reversed(self.chain):
                if self.find_field(tt.fqn, n) or n in tt.fields:
                    return None
            return self.resolve_name(n)
        if e.type == "field_access":
            text = _dotted(src, e)
            if text in self.ctx.types:
                return text
            obj = e.child_by_field_name("object")
            outer = self.as_type(obj, env) if obj is not None else None
            if outer:
                return self.ctx.types[outer].nested.get(_t(src, e.child_by_field_name("field")))
        return None

    # ---------- calls ----------
    def resolve_call(self, call: Node, env: "_Scope", depth: int = 0):
        """-> (_M, confidence, name_node) or None."""
        src = self.src
        name_n = call.child_by_field_name("name")
        obj = call.child_by_field_name("object")
        args_n = call.child_by_field_name("arguments")
        args = [a for a in args_n.named_children if a.type not in ("line_comment", "block_comment")] if args_n is not None else []
        name = _t(src, name_n)
        cands = None
        if obj is None:
            # unqualified: innermost enclosing type that declares or inherits the name
            for tt in reversed(self.chain):
                if tt.kind == "anon" and not self.anon_ok(tt):
                    return None
                c = self.collect_methods(tt.fqn, name)
                if c:
                    cands = c
                    break
                if self.has_unknown_super(tt):
                    return None
            if cands is None:
                owners = self.f.static_singles.get(name, [])
                cs = []
                for o in owners:
                    if o in self.ctx.types:
                        cs.extend(m for m in self.collect_methods(o, name) if m.static)
                if len(owners) == 1 and cs:
                    cands = cs
                else:
                    wild = []
                    for o in self.f.static_wild:
                        if o in self.ctx.types:
                            wild.extend(m for m in self.collect_methods(o, name) if m.static)
                    cands = wild if wild else None
            if not cands:
                return None
        elif obj.type == "super":
            cur = self.chain[-1] if self.chain else None
            if cur is None or cur.kind == "anon":
                return None
            sups = self.supers(cur)
            sc = [s for s in sups if self.ctx.types[s].kind in ("class", "enum", "record")]
            target = sc[0] if len(sc) == 1 and cur.superclass is not None else None
            if target is None:
                return None
            cands = self.collect_methods(target, name)
        else:
            ty = None
            if obj.type == "identifier" or obj.type == "field_access":
                ty = self.as_type(obj, env)
                pass
            if ty is None:
                ty = self.type_of(obj, env, depth + 1)
            if ty is None or ty.startswith("prim:") or ty not in self.ctx.types:
                return None
            cands = self.collect_methods(ty, name)
            if not cands:
                return None
        picked = self.pick(cands, args, env)
        if picked is None:
            return None
        return picked[0], picked[1], name_n

    def is_external(self, call: Node, env: "_Scope") -> bool:
        obj = call.child_by_field_name("object")
        if obj is None:
            return False
        if obj.type in ("identifier", "field_access"):
            if self.as_type(obj, env):
                return False
            if obj.type == "identifier":
                n = _t(self.src, obj)
                found, ty = env.lookup(n)
                if found:
                    return isinstance(ty, str) and ty.startswith("prim:")
                if n in self.f.singles and self.f.singles[n] not in self.ctx.types:
                    return True
        ty = self.type_of(obj, env)
        return isinstance(ty, str) and ty.startswith("prim:")

    def anon_ok(self, t: _Type) -> bool:
        return not self.has_unknown_super(t)

    def emit(self, call: Node, caller: str, m: _M, conf: str, name_n: Node) -> None:
        owner = self.ctx.types[m.owner]
        qual = f"{owner.fqn.rsplit('.', 1)[-1] if owner.outer is None else owner.fqn[len(owner.file.pkg) + 1 if owner.file.pkg else 0:]}.{m.name}"
        self.ctx.graph.add(CallEdge(self.f.rel, caller, name_n.start_point[0] + 1, owner.rel, qual, conf, m.line, name_n.start_point[1]))

    # ---------- references (kept off the call graph: they read the scope and write graph.refs only) ----------
    def type_qual(self, t: _Type) -> str:
        return t.fqn[len(t.file.pkg) + 1:] if t.file.pkg else t.fqn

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
        if tt is not None and tt.kind != "anon":
            self.ref_out(holder, node, tt.rel, self.type_qual(tt), tt.line, kind)

    def ref_miss_type(self, name: str) -> None:
        if name in self.tparams_in_scope():
            return
        self.ctx.graph.ref_miss(name in self.f.singles or name in _JAVA_LANG)

    def ref_walk(self, n: Node | None, env: "_Scope", holder: str, kind: str = "type_ref") -> None:
        """References in a part of the tree the call walk does not visit: declarations, signatures, local types."""
        if n is None:
            return
        t = n.type
        if t in ("type_identifier", "scoped_type_identifier"):
            self.ref_type(n, env, holder, kind)
            return
        if t in ("annotation", "marker_annotation"):
            self.ref_annotation(n, holder)
        if t == "type_parameter":       # `<T extends B>`: T is declared here, B is referenced
            for c in n.named_children:
                if c.type != "type_identifier":
                    self.ref_walk(c, env, holder)
            return
        if t == "type_arguments":
            kind = "type_ref"            # `extends Base<Arg>`: Arg is a use, not a supertype
        for c in n.children:
            self.ref_walk(c, env, holder, kind)

    def ref_type(self, n: Node, env: "_Scope", holder: str, kind: str = "type_ref") -> None:
        src = self.src
        if n.type == "type_identifier":
            p = n.parent
            if p is not None and p.type == "type_parameter":
                return
            name = _t(src, n)
            if name == "var":
                return
            if self.ref_local_type(holder, n, env, name, kind):
                return
            fqn = self.resolve_name(name)
            if fqn is not None:
                self.ref_to_type(holder, n, fqn, kind)
            else:
                self.ref_miss_type(name)
            return
        # scoped_type_identifier `Outer.Inner` / `pkg.Type`: the whole names the last part; a type qualifier is a use too
        fqn = self.resolve_type(n)
        last = n.named_children[-1] if n.named_children else n
        if fqn is not None:
            self.ref_to_type(holder, last, fqn, kind)
        else:
            self.ctx.graph.ref_miss(not _t(src, n)[:1].isupper())
        q = n.named_children[0] if n.named_children else None
        if q is not None and q.type in ("type_identifier", "scoped_type_identifier"):
            qf = self.resolve_type(q)
            if qf is not None:
                self.ref_to_type(holder, q if q.type == "type_identifier" else q.named_children[-1], qf, "type_ref")

    def ref_local_type(self, holder: str, n: Node, env: "_Scope", name: str, kind: str) -> bool:
        """A use of a type declared in an enclosing method body; it shadows a member or imported type of that name."""
        if name in self.tparams_in_scope():
            return False
        hit, loc = env.lookup(_LT + name)
        if not hit:
            return False
        rel, qual, line = loc
        self.ref_out(holder, n, rel, qual, line, kind)
        return True

    def bind_local_types(self, n: Node, env: "_Scope", caller: str) -> None:
        for c in n.named_children:
            if c.type in _TYPE_DECLS:
                nm = c.child_by_field_name("name")
                if nm is not None:
                    env.vars[_LT + _t(self.src, nm)] = (self.f.rel, f"{caller}.{_t(self.src, nm)}", nm.start_point[0] + 1)

    def visit_local_type(self, n: Node, env: "_Scope", caller: str) -> None:
        """A type declared in a method body: its supertypes are inherits; the rest is walked as the method's code."""
        heads = set()
        for key in ("superclass", "interfaces"):
            c = n.child_by_field_name(key)
            if c is not None:
                heads.add(c.id)
                self.ref_walk(c, env, caller, "inherits")
        for c in n.children:
            if c.type == "extends_interfaces" and c.id not in heads:
                heads.add(c.id)
                self.ref_walk(c, env, caller, "inherits")
        for c in n.children:
            if c.id not in heads:
                self.visit(c, env, caller)

    def ref_annotation(self, n: Node, holder: str) -> None:
        nm = n.child_by_field_name("name")
        if nm is None:
            return
        text = _dotted(self.src, nm)
        fqn = text if text in self.ctx.types else self.resolve_name(text.rsplit(".", 1)[-1]) if "." not in text else None
        last = nm.named_children[-1] if nm.type == "scoped_identifier" and nm.named_children else nm
        if fqn is not None:
            self.ref_to_type(holder, last, fqn, "type_ref")
        else:
            self.ref_miss_type(text.rsplit(".", 1)[-1])

    def ref_static_owner(self, obj: Node, env: "_Scope", holder: str) -> None:
        """`Foo.bar()`, `Foo.CONST`, `Outer.Inner.m()`: the object names a type."""
        if obj.type == "identifier":
            name = _t(self.src, obj)
            if not env.lookup(name)[0] and self.ref_local_type(holder, obj, env, name, "type_ref"):
                return
        fqn = self.as_type(obj, env)
        if fqn is None:
            return
        node = obj if obj.type == "identifier" else obj.child_by_field_name("field")
        self.ref_to_type(holder, node, fqn, "type_ref")

    def m_target(self, m: _M, ctor: bool = False):
        owner = self.ctx.types[m.owner]
        return owner.rel, f"{self.type_qual(owner)}.{'<init>' if ctor else m.name}", m.line

    def ref_mref(self, n: Node, env: "_Scope", holder: str) -> None:
        """A method reference `Type::m`, `expr::m`, `this::m`, `super::m`, `Type::new`: a function used as a value."""
        kids = [c for c in n.children if c.type != "::"]
        if len(kids) < 2:
            return
        recv, name_n = kids[0], kids[-1]
        graph = self.ctx.graph
        ty = None
        rt = recv.type
        if rt == "this":
            cur = self.chain[-1] if self.chain else None
            ty = cur.fqn if cur is not None and cur.kind != "anon" else None
        elif rt == "super":
            cur = self.chain[-1] if self.chain else None
            if cur is not None and cur.kind != "anon" and cur.superclass is not None:
                sc = [x for x in self.supers(cur) if self.ctx.types[x].kind in ("class", "enum", "record")]
                ty = sc[0] if len(sc) == 1 else None
        elif rt in ("type_identifier", "scoped_type_identifier", "generic_type"):
            ty = self.resolve_type(recv)
        elif rt in ("identifier", "field_access"):
            ty = self.as_type(recv, env)
            if ty is not None:
                self.ref_static_owner(recv, env, holder)
            else:
                ty = self.type_of(recv, env)
        else:
            ty = self.type_of(recv, env)
        if ty is None or ty.startswith("prim:") or ty not in self.ctx.types:
            graph.ref_miss(ty is not None)
            return
        if name_n.type == "new":
            ctors = self.ctx.types[ty].ctors
            if len(ctors) == 1:
                self.ref_out(holder, name_n, *self.m_target(ctors[0], True), "value_ref")
            elif ctors:
                graph.ref_miss(False)
            return
        name = _t(self.src, name_n)
        own = self.ctx.types[ty].methods.get(name)        # the nearest declaration wins over the ones it overrides
        cands = {(m.owner, m.line): m for m in (own if own else self.collect_methods(ty, name))}
        if len(cands) == 1:
            self.ref_out(holder, name_n, *self.m_target(next(iter(cands.values()))), "value_ref")
        else:
            graph.ref_miss(not cands and self.has_unknown_super(self.ctx.types[ty]))

    # ---------- walk ----------
    def visit_type(self, node: Node, outer: _Type | None, env: "_Scope") -> None:
        nm = node.child_by_field_name("name")
        parent = self.chain[-1].fqn + "." if self.chain else (self.f.pkg + "." if self.f.pkg else "")
        fqn = parent + _t(self.src, nm)
        t = self.ctx.types.get(fqn)
        if t is None:
            return
        holder = self.type_qual(t)
        # annotations on a type are outside its body: its own members are not in scope there
        for c in node.children:
            if c.type == "modifiers":
                self.ref_walk(c, env, holder)
        self.chain.append(t)
        self.skip_hier = True       # supertypes resolve before the type's own hierarchy is known
        sc = node.child_by_field_name("superclass")
        self.ref_walk(sc, env, holder, "inherits")
        self.ref_walk(node.child_by_field_name("interfaces"), env, holder, "inherits")
        for c in node.children:
            if c.type == "extends_interfaces":
                self.ref_walk(c, env, holder, "inherits")
        self.skip_hier = False
        self.ref_walk(node.child_by_field_name("type_parameters"), env, holder)
        if node.type == "record_declaration":
            self.ref_walk(node.child_by_field_name("parameters"), env, holder)
        body = node.child_by_field_name("body")
        for c in (body.children if body is not None else []):
            self.visit_member(c, t, env)
        self.chain.pop()

    def visit_member(self, m: Node, t: _Type, env: "_Scope") -> None:
        if m.type in _TYPE_DECLS:
            self.visit_type(m, t, env)
        elif m.type == "enum_body_declarations":
            for c in m.children:
                self.visit_member(c, t, env)
        elif m.type == "enum_constant":
            args = m.child_by_field_name("arguments")
            if args is not None:
                self.visit(args, env.child(), f"{t.name}.{_t(self.src, m.child_by_field_name('name'))}")
            body = m.child_by_field_name("body")
            if body is not None:
                self.visit_anon(body, t.fqn, env, f"{t.name}")
        elif m.type in ("method_declaration", "constructor_declaration"):
            nm = _t(self.src, m.child_by_field_name("name"))
            inner = env.child()
            tp = m.child_by_field_name("type_parameters")
            names = set()
            if tp is not None:
                for p in tp.named_children:
                    n0 = next((x for x in p.named_children if x.type == "type_identifier"), None)
                    if n0 is not None:
                        names.add(_t(self.src, n0))
            self.tp_stack.append(names)
            self.bind_params(m, inner)
            body = m.child_by_field_name("body")
            caller = f"{t.fqn[len(t.file.pkg) + 1:] if t.file.pkg else t.fqn}.{nm}"
            for c in m.children:
                if c.type in ("modifiers", "throws"):
                    self.ref_walk(c, env, caller)
            for key in ("type_parameters", "type", "parameters"):
                self.ref_walk(m.child_by_field_name(key), env, caller)
            if body is not None:
                self.visit(body, inner, caller)
            self.tp_stack.pop()
        elif m.type == "field_declaration":
            first = next((d for d in m.children if d.type == "variable_declarator"), None)
            fholder = f"{t.name}.{_t(self.src, first.child_by_field_name('name'))}" if first is not None else t.name
            for c in m.children:
                if c.type == "modifiers":
                    self.ref_walk(c, env, fholder)
            self.ref_walk(m.child_by_field_name("type"), env, fholder)
            for d in m.children:
                if d.type == "variable_declarator":
                    v = d.child_by_field_name("value")
                    if v is not None:
                        self.visit(v, env.child(), f"{t.name}.{_t(self.src, d.child_by_field_name('name'))}")
        elif m.type in ("constant_declaration", "annotation_type_element_declaration"):
            # An interface constant or an annotation element. The call graph has never walked these (that stays as it
            # is: its edges are frozen), so the initializer is walked for references only.
            first = next((d for d in m.children if d.type == "variable_declarator"), None)
            name_n = first.child_by_field_name("name") if first is not None else m.child_by_field_name("name")
            fholder = f"{t.name}.{_t(self.src, name_n)}" if name_n is not None else t.name
            for c in m.children:
                if c.type == "modifiers":
                    self.ref_walk(c, env, fholder)
            self.ref_walk(m.child_by_field_name("type"), env, fholder)
            values = [d.child_by_field_name("value") for d in m.children if d.type == "variable_declarator"]
            values.append(m.child_by_field_name("value"))
            real = self.ctx.graph
            self.ctx.graph = RefsOnlyGraph(real)
            try:
                for v in values:
                    if v is not None:
                        self.visit(v, env.child(), fholder)
            finally:
                self.ctx.graph = real
        elif m.type in ("static_initializer", "block"):
            self.visit(m, env.child(), f"{t.name}.<clinit>")

    def bind_params(self, m: Node, env: "_Scope") -> None:
        pl = m.child_by_field_name("parameters")
        for p in (pl.named_children if pl is not None else []):
            if p.type == "formal_parameter":
                env.vars[_t(self.src, p.child_by_field_name("name"))] = self.local_type(p.child_by_field_name("type"))
            elif p.type == "spread_parameter":
                vd = next((x for x in p.named_children if x.type == "variable_declarator"), None)
                if vd is not None:
                    env.vars[_t(self.src, vd.child_by_field_name("name"))] = None

    def local_type(self, ty: Node | None):
        if ty is None:
            return None
        if ty.type in ("integral_type", "floating_point_type", "boolean_type"):
            return "prim:" + _t(self.src, ty)
        if ty.type == "array_type":
            el = ty.child_by_field_name("element")
            dims = ty.child_by_field_name("dimensions")
            if el is not None:
                base = _t(self.src, el).split("<")[0].rsplit(".", 1)[-1]
                return "prim:" + base + (_t(self.src, dims).replace(" ", "") if dims is not None else "[]")
        r = self.resolve_type(ty)
        if r is None and ty.type in ("type_identifier", "generic_type", "scoped_type_identifier"):
            base = ty
            if base.type == "generic_type":
                base = next((c for c in base.named_children if c.type in ("type_identifier", "scoped_type_identifier")), None)
            if base is not None and _t(self.src, base).rsplit(".", 1)[-1] not in self.tparams_in_scope():
                return "prim:" + _t(self.src, base).rsplit(".", 1)[-1]   # external named type: simple name only
        return r

    def visit_anon(self, body: Node, super_fqn: str | None, env: "_Scope", owner_name: str) -> None:
        anon = _Type(f"{self.chain[-1].fqn if self.chain else ''}$anon{body.start_byte}", "", self.f.rel, "anon", None, self.chain[-1].fqn if self.chain else None, 0, file=self.f)
        if super_fqn:
            anon.ifaces = []
            anon.superclass = None
            self.ctx.anon_supers.setdefault(anon.fqn, super_fqn)
        self.ctx.types[anon.fqn] = anon
        _index_members(self.f, body, anon, self.ctx.types, self.ctx.pkg_types)
        self.chain.append(anon)
        for c in body.children:
            self.visit_member(c, anon, env)
        self.chain.pop()

    def visit(self, n: Node, env: "_Scope", caller: str) -> None:
        t = n.type
        src = self.src
        if t in ("type_identifier", "scoped_type_identifier"):
            self.ref_type(n, env, caller)
            return
        if t in ("annotation", "marker_annotation"):
            self.ref_annotation(n, caller)
        elif t == "method_reference":
            self.ref_mref(n, env, caller)
        elif t in ("method_invocation", "field_access"):
            obj = n.child_by_field_name("object")
            if obj is not None and obj.type in ("identifier", "field_access"):
                self.ref_static_owner(obj, env, caller)
        if t in ("block", "constructor_body", "for_statement", "enhanced_for_statement", "switch_block", "catch_clause", "try_with_resources_statement", "switch_expression", "switch_block_statement_group"):
            env = env.child()
            self.bind_local_types(n, env, caller)
        if t in _TYPE_DECLS:
            self.visit_local_type(n, env, caller)
            return
        if t == "lambda_expression":
            env = env.child()
            p = n.child_by_field_name("parameters")
            if p is not None:
                for x in ([p] if p.type == "identifier" else p.named_children):
                    if x.type == "formal_parameter":
                        self.ref_walk(x.child_by_field_name("type"), env, caller)
                    ident = x if x.type == "identifier" else x.child_by_field_name("name")
                    if ident is not None:
                        env.vars[_t(src, ident)] = self.local_type(x.child_by_field_name("type")) if x.type == "formal_parameter" else None
            body = n.child_by_field_name("body")
            if body is not None:
                self.visit(body, env, caller)
            return
        if t == "local_variable_declaration":
            ty = n.child_by_field_name("type")
            if ty is not None and not (ty.type == "type_identifier" and _t(src, ty) == "var"):
                self.ref_walk(ty, env, caller)
            for d in n.children:
                if d.type != "variable_declarator":
                    continue
                v = d.child_by_field_name("value")
                if v is not None:
                    self.visit(v, env, caller)
                nm = _t(src, d.child_by_field_name("name"))
                if ty is not None and ty.type == "type_identifier" and _t(src, ty) == "var":
                    env.vars[nm] = self.type_of(v, env) if v is not None else None
                else:
                    env.vars[nm] = self.local_type(ty)
            return
        if t == "enhanced_for_statement":
            val = n.child_by_field_name("value")
            if val is not None:
                self.visit(val, env, caller)
            ty = n.child_by_field_name("type")
            if ty is not None and _t(src, ty) != "var":
                self.ref_walk(ty, env, caller)
            env.vars[_t(src, n.child_by_field_name("name"))] = None if (ty is not None and _t(src, ty) == "var") else self.local_type(ty)
            body = n.child_by_field_name("body")
            if body is not None:
                self.visit(body, env, caller)
            return
        if t == "catch_clause":
            for c in n.children:
                if c.type == "catch_formal_parameter":
                    ct = next((x for x in c.children if x.type == "catch_type"), None)
                    kinds = [x for x in ct.named_children] if ct is not None else []
                    env.vars[_t(src, c.child_by_field_name("name"))] = self.local_type(kinds[0]) if len(kinds) == 1 else None
        if t == "resource":
            nm = n.child_by_field_name("name")
            if nm is not None:
                env.vars[_t(src, nm)] = self.local_type(n.child_by_field_name("type"))
        if t == "instanceof_expression":
            nm = n.child_by_field_name("name")
            right = n.child_by_field_name("right")
            if nm is not None and right is not None:
                env.vars[_t(src, nm)] = self.local_type(right)
        if t == "object_creation_expression":
            body = next((c for c in n.children if c.type == "class_body"), None)
            ty = n.child_by_field_name("type")
            if body is not None:
                self.ref_walk(ty, env, caller, "inherits")     # an anonymous class extends the named type
            elif ty is not None and ty.type == "generic_type":
                for c in ty.named_children:                    # `new X<A, B>()`: X is the constructor call; A, B are references
                    if c.type == "type_arguments":
                        self.ref_walk(c, env, caller)
            args = n.child_by_field_name("arguments")
            if args is not None:
                self.visit(args, env, caller)
            if body is None:
                self.emit_new(n, env, caller)
            if body is not None:
                self.visit_anon(body, self.resolve_type(n.child_by_field_name("type")), env, "")
            return
        if t == "explicit_constructor_invocation":
            self.emit_explicit_ctor(n, env, caller)
        if t == "method_invocation":
            self.ctx.graph.call_sites += 1
            r = self.resolve_call(n, env)
            if r is None:
                self.ctx.graph.miss(self.is_external(n, env))
            else:
                self.emit(n, caller, r[0], r[1], r[2])
        for c in n.children:
            self.visit(c, env, caller)

    def emit_new(self, n: Node, env: "_Scope", caller: str) -> None:
        g = self.ctx.graph
        g.call_sites += 1
        fqn = self.resolve_type(n.child_by_field_name("type"))
        ty_node = n.child_by_field_name("type")
        name_n = ty_node
        while name_n is not None and name_n.type in ("generic_type", "scoped_type_identifier"):
            kids = [c for c in name_n.named_children if c.type in ("type_identifier", "scoped_type_identifier")]
            name_n = kids[-1] if kids else None
        if fqn is None or name_n is None:
            g.unresolved += 1
            return
        tt = self.ctx.types[fqn]
        args_n = n.child_by_field_name("arguments")
        args = [a for a in args_n.named_children if a.type not in ("line_comment", "block_comment")] if args_n is not None else []
        if not tt.ctors:
            g.unresolved += 1  # implicit default constructor: nothing declared to point at
            return
        picked = self.pick(tt.ctors, args, env)
        if picked is None:
            g.unresolved += 1
            return
        m = picked[0]
        qual = (tt.fqn[len(tt.file.pkg) + 1:] if tt.file.pkg else tt.fqn) + "." + "<init>"
        g.add(CallEdge(self.f.rel, caller, name_n.start_point[0] + 1, tt.rel, qual, picked[1], m.line, name_n.start_point[1]))

    def emit_explicit_ctor(self, n: Node, env: "_Scope", caller: str) -> None:
        g = self.ctx.graph
        g.call_sites += 1
        ctor = n.child_by_field_name("constructor")
        cur = self.chain[-1] if self.chain else None
        if cur is None or ctor is None or cur.kind == "anon":
            g.unresolved += 1
            return
        kind = _t(self.src, ctor)
        if kind == "this":
            target = cur
        else:
            sups = [s for s in self.supers(cur) if self.ctx.types[s].kind in ("class", "enum", "record")] if cur.superclass is not None else []
            target = self.ctx.types[sups[0]] if len(sups) == 1 else None
        if target is None or not target.ctors:
            g.unresolved += 1
            return
        args_n = n.child_by_field_name("arguments")
        picked = self.pick(target.ctors, [a for a in args_n.named_children if a.type not in ("line_comment", "block_comment")] if args_n is not None else [], env)
        if picked is None:
            g.unresolved += 1
            return
        qual = (target.fqn[len(target.file.pkg) + 1:] if target.file.pkg else target.fqn) + ".<init>"
        g.add(CallEdge(self.f.rel, caller, ctor.start_point[0] + 1, target.rel, qual, picked[1], picked[0].line, ctor.start_point[1]))

