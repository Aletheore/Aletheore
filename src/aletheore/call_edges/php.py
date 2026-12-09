"""PHP call-edge extraction. A call becomes an edge only when its receiver is pinned by the source: functions by
namespace, `Foo::bar()` / `new Foo` through `use` imports, `self`/`static`/`parent`, `$this->m()`, and `$x->m()` where `$x`
is a typed parameter or was assigned `new Foo`, plus `$this->prop->m()` through a typed property. Methods are looked up
through the class, its traits and its parents. Dynamic calls, untyped variables and union types stay unresolved."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .model import CallEdge, CallGraph, source_files

_PARSER = Parser(_g.PHP_LANGUAGE)
_SCALARS = {"int", "float", "string", "bool", "array", "mixed", "void", "null", "callable", "iterable", "object", "never", "false", "true", "self", "static", "parent"}


def _t(src: bytes, n: Node) -> str:
    return src[n.start_byte:n.end_byte].decode(errors="ignore")


@dataclass
class _Cls:
    fqn: str
    rel: str
    extends: str | None = None
    uses: list[str] = field(default_factory=list)       # traits and (for interfaces) parent interfaces
    methods: dict[str, tuple[str, int]] = field(default_factory=dict)
    props: dict[str, str] = field(default_factory=dict)  # property -> resolved class fqn
    lex: "_Lex | None" = None
    line: int = 0


@dataclass
class _Lex:
    ns: str
    use: dict[str, str]


def _named_type(src: bytes, t: Node | None) -> str | None:
    if t is None:
        return None
    if t.type == "named_type":
        k = t.named_children[0] if t.named_children else None
        return _t(src, k) if k is not None else None
    if t.type == "optional_type":
        return _named_type(src, t.named_children[0] if t.named_children else None)
    if t.type in ("name", "qualified_name"):
        return _t(src, t)
    return None


def extract_php(repo: Path, graph: CallGraph) -> None:
    classes: dict[str, _Cls] = {}
    functions: dict[str, tuple[str, int]] = {}
    parsed = []
    by_pos: dict[tuple[str, int], _Cls] = {}
    fn_lex: dict[tuple[str, int], _Lex] = {}

    def resolve(name: str | None, lex: _Lex, cur: _Cls | None = None) -> str | None:
        if not name or name.lower() in _SCALARS - {"self", "static", "parent"}:
            return None
        low = name.lower()
        if low in ("self", "static"):
            return cur.fqn if cur else None
        if low == "parent":
            return resolve(cur.extends, cur.lex, None) if cur and cur.extends and cur.lex else None
        if name.startswith("\\"):
            return name[1:]
        first, _, rest = name.partition("\\")
        if first in lex.use:
            return lex.use[first] + ("\\" + rest if rest else "")
        return (lex.ns + "\\" + name) if lex.ns else name

    def collect(src: bytes, rel: str, node: Node, lex: _Lex) -> _Lex:
        for c in node.children:
            t = c.type
            if t == "namespace_definition":
                nm = c.child_by_field_name("name")
                lex = _Lex(_t(src, nm) if nm is not None else "", {})
                body = c.child_by_field_name("body")
                if body is not None:
                    collect(src, rel, body, lex)
            elif t == "namespace_use_declaration":
                for cl in c.named_children:
                    if cl.type == "namespace_use_clause":
                        q = next((k for k in cl.named_children if k.type in ("qualified_name", "name")), None)
                        al = cl.child_by_field_name("alias")
                        if q is not None:
                            full = _t(src, q).lstrip("\\")
                            lex.use[_t(src, al) if al is not None else full.rsplit("\\", 1)[-1]] = full
            elif t in ("class_declaration", "interface_declaration", "trait_declaration", "enum_declaration"):
                nm = c.child_by_field_name("name")
                if nm is None:
                    continue
                fqn = (lex.ns + "\\" if lex.ns else "") + _t(src, nm)
                cls = classes.setdefault(fqn, _Cls(fqn, rel))
                cls.lex = lex
                cls.line = nm.start_point[0]
                by_pos[(rel, nm.start_point[0])] = cls
                for k in c.named_children:
                    if k.type == "base_clause":
                        names = [_t(src, x) for x in k.named_children if x.type in ("name", "qualified_name")]
                        if t == "interface_declaration":
                            cls.uses += [resolve(n, lex) or n for n in names]
                        elif names:
                            cls.extends = resolve(names[0], lex)
                    elif k.type == "class_interface_clause":
                        pass
                body = c.child_by_field_name("body")
                if body is not None:
                    for m in body.named_children:
                        if m.type == "use_declaration":
                            cls.uses += [r for r in (resolve(_t(src, x), lex) for x in m.named_children if x.type in ("name", "qualified_name")) if r]
                        elif m.type == "property_declaration":
                            ty = resolve(_named_type(src, m.child_by_field_name("type")), lex, cls)
                            for pe in m.named_children:
                                if pe.type == "property_element" and ty:
                                    v = pe.child_by_field_name("name")
                                    if v is not None:
                                        cls.props[_t(src, v).lstrip("$")] = ty
                        elif m.type == "method_declaration":
                            mn = m.child_by_field_name("name")
                            if mn is None:
                                continue
                            cls.methods.setdefault(_t(src, mn), (rel, mn.start_point[0] + 1))
                            if _t(src, mn) == "__construct":
                                for p in (m.child_by_field_name("parameters") or m).named_children:
                                    if p.type == "property_promotion_parameter":
                                        ty = resolve(_named_type(src, p.child_by_field_name("type")), lex, cls)
                                        v = p.child_by_field_name("name")
                                        if ty and v is not None:
                                            cls.props[_t(src, v).lstrip("$")] = ty
            elif t == "function_definition":
                nm = c.child_by_field_name("name")
                if nm is not None:
                    fn_lex[(rel, nm.start_point[0])] = lex
                    functions.setdefault((lex.ns + "\\" if lex.ns else "") + _t(src, nm), (rel, nm.start_point[0] + 1))
            elif t in ("declaration_list", "compound_statement"):
                collect(src, rel, c, lex)
        return lex

    for path in source_files(repo, {".php"}):
        try:
            src = path.read_bytes()
        except OSError:
            continue
        root = _PARSER.parse(src).root_node
        rel = path.relative_to(repo).as_posix()
        parsed.append((rel, src, root))
        collect(src, rel, root, _Lex("", {}))

    def lookup(fqn: str | None, name: str, seen: set | None = None):
        seen = seen if seen is not None else set()
        if not fqn or fqn in seen or fqn not in classes:
            return None
        seen.add(fqn)
        c = classes[fqn]
        if name in c.methods:
            return c.methods[name]
        for u in c.uses:
            r = lookup(u, name, seen)
            if r:
                return r
        return lookup(c.extends, name, seen)

    def prop_type(fqn: str | None, name: str, seen: set | None = None) -> str | None:
        seen = seen if seen is not None else set()
        if not fqn or fqn in seen or fqn not in classes:
            return None
        seen.add(fqn)
        c = classes[fqn]
        return c.props.get(name) or prop_type(c.extends, name, seen) or next((p for p in (prop_type(u, name, seen) for u in c.uses) if p), None)

    def var_name(src: bytes, v: Node) -> str:
        return _t(src, v).lstrip("$")

    def walk(rel: str, src: bytes, meth: Node, cur: _Cls | None, lex: _Lex, cname: str) -> None:
        env: dict[str, str] = {}
        params = meth.child_by_field_name("parameters")
        if params is not None:
            for p in params.named_children:
                if p.type in ("simple_parameter", "property_promotion_parameter"):
                    ty = resolve(_named_type(src, p.child_by_field_name("type")), lex, cur)
                    v = p.child_by_field_name("name")
                    if ty and v is not None:
                        env[var_name(src, v)] = ty
        stack = [meth.child_by_field_name("body") or meth]
        while stack:
            n = stack.pop()
            stack.extend(n.children)
            if n.type == "assignment_expression":
                l, r = n.child_by_field_name("left"), n.child_by_field_name("right")
                if l is not None and l.type == "variable_name" and r is not None and r.type == "object_creation_expression":
                    k = next((x for x in r.named_children if x.type in ("name", "qualified_name")), None)
                    ty = resolve(_t(src, k), lex, cur) if k is not None else None
                    if ty:
                        env.setdefault(var_name(src, l), ty)
        stack = [meth.child_by_field_name("body") or meth]

        def obj_type(o: Node | None) -> str | None:
            if o is None:
                return None
            if o.type == "variable_name":
                nm = var_name(src, o)
                return (cur.fqn if cur else None) if nm == "this" else env.get(nm)
            if o.type == "member_access_expression":
                base = obj_type(o.child_by_field_name("object"))
                pn = o.child_by_field_name("name")
                return prop_type(base, _t(src, pn)) if base and pn is not None else None
            if o.type == "parenthesized_expression" and o.named_children:
                return obj_type(o.named_children[0])
            if o.type == "object_creation_expression":
                k = next((x for x in o.named_children if x.type in ("name", "qualified_name")), None)
                return resolve(_t(src, k), lex, cur) if k is not None else None
            return None

        while stack:
            n = stack.pop()
            stack.extend(n.children)
            t = n.type
            if t not in ("function_call_expression", "member_call_expression", "nullsafe_member_call_expression", "scoped_call_expression", "object_creation_expression"):
                continue
            ident = None
            target = None
            external = False
            if t == "function_call_expression":
                f = n.child_by_field_name("function")
                if f is None or f.type not in ("name", "qualified_name"):
                    graph.call_sites += 1
                    graph.unresolved += 1
                    continue
                ident = f.named_children[-1] if f.type == "qualified_name" and f.named_children else f
                raw = _t(src, f)
                graph.call_sites += 1
                cand = [raw[1:]] if raw.startswith("\\") else [(lex.ns + "\\" if lex.ns else "") + raw, raw]
                target = next((functions[c] for c in cand if c in functions), None)
                external = target is None
                nm = _t(src, ident)
            elif t == "object_creation_expression":
                k = next((x for x in n.named_children if x.type in ("name", "qualified_name")), None)
                if k is None:
                    continue
                graph.call_sites += 1
                fq = resolve(_t(src, k), lex, cur)
                ident = k.named_children[-1] if k.type == "qualified_name" and k.named_children else k
                nm = "__construct"
                if fq in classes:
                    target = lookup(fq, "__construct")
                    if target is None:
                        graph.unresolved += 1
                        continue
                else:
                    external = True
            else:
                ident = n.child_by_field_name("name")
                if ident is None or ident.type != "name":
                    graph.call_sites += 1
                    graph.unresolved += 1
                    continue
                nm = _t(src, ident)
                graph.call_sites += 1
                if t == "scoped_call_expression":
                    sc = n.child_by_field_name("scope")
                    if sc is None:
                        graph.unresolved += 1
                        continue
                    if sc.type == "relative_scope":
                        fq = resolve(_t(src, sc), lex, cur)
                    elif sc.type in ("name", "qualified_name"):
                        fq = resolve(_t(src, sc), lex, cur)
                    else:
                        fq = None
                    if fq and fq in classes:
                        target = lookup(fq, nm)
                    elif fq and sc.type != "relative_scope":
                        external = True
                else:
                    ty = obj_type(n.child_by_field_name("object"))
                    if ty and ty in classes:
                        target = lookup(ty, nm)
                    elif ty:
                        external = True
            if target is None:
                graph.miss(external)
                continue
            graph.add(CallEdge(rel, cname, ident.start_point[0] + 1, target[0], nm, "resolved", target[1], ident.start_point[1]))

    for rel, src, root in parsed:
        stack = [(root, _Lex("", {}), None)]
        while stack:
            n, lex, cur = stack.pop()
            if n.type in ("class_declaration", "interface_declaration", "trait_declaration", "enum_declaration"):
                nm = n.child_by_field_name("name")
                found = by_pos.get((rel, nm.start_point[0])) if nm is not None else None
                if found is not None:
                    cur, lex = found, found.lex
            if n.type == "method_declaration":
                mn = n.child_by_field_name("name")
                if mn is not None and cur is not None:
                    walk(rel, src, n, cur, lex, cur.fqn.rsplit("\\", 1)[-1] + "." + _t(src, mn))
                continue
            if n.type == "function_definition":
                mn = n.child_by_field_name("name")
                if mn is not None:
                    walk(rel, src, n, None, fn_lex.get((rel, mn.start_point[0]), lex), _t(src, mn))
                continue
            stack.extend((c, lex, cur) for c in n.children)
