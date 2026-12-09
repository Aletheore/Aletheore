"""Ruby call-edge extraction. Ruby is dynamic, so only calls whose receiver is pinned by the source become edges:
an implicit or `self` receiver (looked up through the enclosing class, its superclass and its mixins), a constant
receiver (`Foo.bar`, `Foo::Bar.baz`, `Foo.new` -> initialize), and a variable assigned once from `Const.new` in the same
method or as an instance variable in the same class. Anything else (blocks yielding unknown objects, send, metaprogramming)
is left unresolved."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .model import CallEdge, CallGraph, source_files

_PARSER = Parser(_g.RUBY_LANGUAGE)


def _t(src: bytes, n: Node) -> str:
    return src[n.start_byte:n.end_byte].decode(errors="ignore")


@dataclass
class _Cls:
    qname: str
    rel: str
    superclass: str | None = None
    mixins: list[str] = field(default_factory=list)
    imethods: dict[str, tuple[str, int]] = field(default_factory=dict)
    smethods: dict[str, tuple[str, int]] = field(default_factory=dict)
    module_function: bool = False
    ivars: dict[str, str] = field(default_factory=dict)  # @name -> constant name assigned from Const.new


def _const_path(src: bytes, n: Node | None) -> str | None:
    if n is None:
        return None
    if n.type == "constant":
        return _t(src, n)
    if n.type == "scope_resolution":
        scope, name = n.child_by_field_name("scope"), n.child_by_field_name("name")
        left = _const_path(src, scope) if scope is not None else ""
        return None if left is None or name is None else (left + "::" + _t(src, name) if left else _t(src, name))
    return None


def _idents(n: Node):
    st = [n]
    while st:
        x = st.pop()
        if x.type == "identifier":
            yield x
        st.extend(x.children)


def extract_ruby(repo: Path, graph: CallGraph) -> None:
    classes: dict[str, _Cls] = {}
    toplevel: dict[str, tuple[str, int]] = {}
    parsed = []

    def collect(src: bytes, rel: str, node: Node, ns: str, in_singleton: bool = False) -> None:
        for c in node.children:
            if c.type in ("class", "module"):
                nm = _const_path(src, c.child_by_field_name("name"))
                if nm is None:
                    continue
                q = nm if (not ns or nm.startswith("::")) else ns + "::" + nm
                cls = classes.setdefault(q, _Cls(q, rel))
                sup = c.child_by_field_name("superclass")
                if sup is not None:
                    cls.superclass = _const_path(src, sup.named_children[0] if sup.named_children else None)
                collect(src, rel, c, q)
            elif c.type == "singleton_class":
                collect(src, rel, c, ns, True)
            elif c.type in ("method", "singleton_method"):
                nm = c.child_by_field_name("name")
                if nm is None:
                    continue
                name, line = _t(src, nm), nm.start_point[0] + 1
                if not ns:
                    toplevel.setdefault(name, (rel, line))
                    continue
                cls = classes.setdefault(ns, _Cls(ns, rel))
                if c.type == "singleton_method" or in_singleton:
                    cls.smethods.setdefault(name, (rel, line))
                else:
                    cls.imethods.setdefault(name, (rel, line))
            elif c.type == "call" and ns and c.child_by_field_name("receiver") is None:
                m = c.child_by_field_name("method")
                args = c.child_by_field_name("arguments")
                if m is not None and args is not None:
                    mn = _t(src, m)
                    consts = [_const_path(src, a) for a in args.named_children]
                    if mn in ("attr_reader", "attr_writer", "attr_accessor", "attr"):
                        cls = classes.setdefault(ns, _Cls(ns, rel))
                        for a in args.named_children:
                            if a.type in ("simple_symbol", "string"):
                                an = _t(src, a).lstrip(":").strip("\"'")
                                tbl = cls.smethods if in_singleton else cls.imethods
                                tbl.setdefault(an, (rel, a.start_point[0] + 1))
                    if mn in ("include", "extend", "prepend"):
                        classes.setdefault(ns, _Cls(ns, rel)).mixins += [x for x in consts if x]
                        if mn == "extend" and any(x == "self" for x in [_t(src, a) for a in args.named_children]):
                            classes[ns].module_function = True
            elif c.type == "identifier" and ns and _t(src, c) == "module_function":
                classes.setdefault(ns, _Cls(ns, rel)).module_function = True
            elif c.type == "body_statement" or c.type == "begin_block" or c.type == "program":
                collect(src, rel, c, ns, in_singleton)
            elif c.type in ("if", "unless", "then", "else", "begin"):
                collect(src, rel, c, ns, in_singleton)

    for path in source_files(repo, {".rb"}):
        try:
            src = path.read_bytes()
        except OSError:
            continue
        root = _PARSER.parse(src).root_node
        rel = path.relative_to(repo).as_posix()
        parsed.append((rel, src, root))
        collect(src, rel, root, "")

    by_last: dict[str, list[str]] = {}
    for q in classes:
        by_last.setdefault(q.rsplit("::", 1)[-1], []).append(q)

    def resolve_const(name: str, ns: str) -> str | None:
        name = name.lstrip(":")
        parts = ns.split("::") if ns else []
        while True:  # lexical scoping, innermost namespace first
            cand = "::".join(parts + [name]) if parts else name
            if cand in classes:
                return cand
            if not parts:
                break
            parts.pop()
        last = name.rsplit("::", 1)[-1]
        opts = by_last.get(last, [])
        return opts[0] if len(opts) == 1 else None

    def lookup(q: str, name: str, singleton: bool, seen: set | None = None):
        seen = seen if seen is not None else set()
        if q in seen or q not in classes:
            return None
        seen.add(q)
        c = classes[q]
        tables = [c.smethods, c.imethods] if (singleton and c.module_function) else [c.smethods] if singleton else [c.imethods]
        for t in tables:
            if name in t:
                return t[name]
        if not singleton:
            for mix in c.mixins:
                m = resolve_const(mix, q)
                r = lookup(m, name, False, seen) if m else None
                if r:
                    return r
        if singleton:  # `extend Mod` adds Mod's instance methods as class methods
            for mix in c.mixins:
                m = resolve_const(mix, q)
                if m:
                    r = lookup(m, name, False, seen)
                    if r:
                        return r
        if c.superclass:
            s = resolve_const(c.superclass, q)
            if s:
                return lookup(s, name, singleton, seen)
        return None

    # instance-variable types: @x = Const.new in any method of the class
    def new_const(src: bytes, v: Node | None) -> str | None:
        if v is not None and v.type == "call":
            m, r = v.child_by_field_name("method"), v.child_by_field_name("receiver")
            if m is not None and _t(src, m) == "new" and r is not None:
                return _const_path(src, r)
        return None

    for rel, src, root in parsed:
        stack = [(root, "")]
        while stack:
            n, ns = stack.pop()
            if n.type in ("class", "module"):
                nm = _const_path(src, n.child_by_field_name("name"))
                if nm:
                    ns = nm if (not ns or nm.startswith("::")) else ns + "::" + nm
            if n.type == "assignment" and ns in classes:
                left = n.child_by_field_name("left")
                if left is not None and left.type == "instance_variable":
                    k = new_const(src, n.child_by_field_name("right"))
                    if k:
                        classes[ns].ivars.setdefault(_t(src, left), k)
            stack.extend((c, ns) for c in n.children)

    def walk_method(rel, src, meth: Node, ns: str, cname: str) -> None:
        locals_: dict[str, str] = {}
        params: set[str] = set()
        assigned: set[str] = set()
        pstack = [meth]
        while pstack:  # every name bound anywhere in the method (parameters, assignments, block params) shadows a method
            q = pstack.pop()
            pstack.extend(q.children)
            if q.type in ("method_parameters", "block_parameters", "lambda_parameters"):
                params.update(_t(src, i) for i in _idents(q))
            elif q.type in ("assignment", "operator_assignment"):
                lf = q.child_by_field_name("left")
                if lf is not None:
                    assigned.update(_t(src, i) for i in _idents(lf) if i.parent is lf or lf.type in ("left_assignment_list", "destructured_left_assignment"))
            elif q.type in ("for",):
                params.update(_t(src, i) for i in _idents(q.child_by_field_name("pattern") or q))
        stack = [meth]
        while stack:
            n = stack.pop()
            stack.extend(n.children)
            if n.type == "assignment":
                left = n.child_by_field_name("left")
                k = new_const(src, n.child_by_field_name("right"))
                if left is not None and left.type == "identifier" and k:
                    locals_.setdefault(_t(src, left), k)
            if n.type == "identifier" and ns:
                par = n.parent
                nm0 = _t(src, n)
                if (par is not None and par.type not in ("call", "method", "singleton_method", "method_parameters", "optional_parameter", "keyword_parameter",
                                                           "block_parameters", "splat_parameter", "hash_splat_parameter", "block_parameter", "pair", "alias", "undef")
                        and not (par.type == "assignment" and par.child_by_field_name("left") == n)
                        and nm0 not in params and nm0 not in assigned and nm0 not in locals_):
                    tgt = lookup(ns, nm0, False) or lookup(ns, nm0, True)
                    if tgt:
                        graph.call_sites += 1
                        graph.add(CallEdge(rel, cname, n.start_point[0] + 1, tgt[0], nm0, "resolved", tgt[1], n.start_point[1]))
                continue
            if n.type != "call":
                continue
            m = n.child_by_field_name("method")
            if m is None:
                continue
            recv = n.child_by_field_name("receiver")
            name = _t(src, m)
            graph.call_sites += 1
            target = None
            external = False
            if recv is None or recv.type == "self":
                if recv is None and name in ("puts", "print", "raise", "require", "require_relative", "attr_reader", "attr_accessor", "attr_writer", "include", "extend", "private", "public", "protected", "lambda", "proc", "loop", "p", "format", "sleep", "catch", "throw", "block_given?", "freeze"):
                    graph.miss(True)
                    continue
                if ns:
                    target = lookup(ns, name, False) or lookup(ns, name, True)
                if target is None and recv is None:
                    target = toplevel.get(name)
            else:
                cn = _const_path(src, recv)
                cls_q = None
                instance = False
                if cn:
                    cls_q = resolve_const(cn, ns)
                    if cls_q is None:
                        external = True
                    elif name == "new":
                        name, instance = "initialize", True
                elif recv.type == "identifier" and _t(src, recv) in locals_:
                    cls_q, instance = resolve_const(locals_[_t(src, recv)], ns), True
                elif recv.type == "instance_variable" and ns in classes and _t(src, recv) in classes[ns].ivars:
                    cls_q, instance = resolve_const(classes[ns].ivars[_t(src, recv)], ns), True
                if cls_q:
                    target = lookup(cls_q, name, not instance)
            if target is None:
                graph.miss(external)
                continue
            if target[0] == rel and False:
                continue
            graph.add(CallEdge(rel, cname, m.start_point[0] + 1, target[0], name, "resolved", target[1], m.start_point[1]))

    for rel, src, root in parsed:
        stack = [(root, "")]
        while stack:
            n, ns = stack.pop()
            if n.type in ("class", "module"):
                nm = _const_path(src, n.child_by_field_name("name"))
                if nm:
                    ns = nm if (not ns or nm.startswith("::")) else ns + "::" + nm
            if n.type in ("method", "singleton_method"):
                nm = n.child_by_field_name("name")
                if nm is not None:
                    walk_method(rel, src, n, ns, (ns + "." if ns else "") + _t(src, nm))
                continue
            stack.extend((c, ns) for c in n.children)
