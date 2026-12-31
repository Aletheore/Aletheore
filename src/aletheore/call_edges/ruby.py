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
from .model import CallEdge, CallGraph, RefEdge, source_files

_PARSER = Parser(_g.RUBY_LANGUAGE)
_BUILTINS = frozenset(("puts", "print", "raise", "require", "require_relative", "attr_reader", "attr_accessor", "attr_writer", "include", "extend",
                       "private", "public", "protected", "lambda", "proc", "loop", "p", "format", "sleep", "catch", "throw", "block_given?", "freeze"))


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
    mf_names: set = field(default_factory=set)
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

    declared: set[str] = set()  # every class/module name spelled out in the repo, composed lexically, so lookup order does not matter

    def _qualify(ns: str, nm: str) -> str:
        """Name of the class a `class Nm` / `module Nm` statement opens inside namespace `ns`. A qualified `class Foo::Bar`
        reopens the Foo that constant lookup finds, which is an enclosing `Foo` declared anywhere in the repo, not always
        `ns::Foo`."""
        if not ns or nm.startswith("::"):
            return nm.lstrip(":") if nm.startswith("::") else nm
        if "::" in nm:
            first = nm.split("::", 1)[0]
            parts = ns.split("::")
            while parts:
                if "::".join(parts + [first]) in declared:
                    return "::".join(parts + [nm])
                parts.pop()
            if first in declared:
                return nm
        return ns + "::" + nm

    def collect(src: bytes, rel: str, node: Node, ns: str, in_singleton: bool = False) -> None:
        for c in node.children:
            if c.type in ("class", "module"):
                nm = _const_path(src, c.child_by_field_name("name"))
                if nm is None:
                    continue
                q = _qualify(ns, nm)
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
                owner = ns
                if c.type == "singleton_method":
                    obj = c.child_by_field_name("object")
                    if obj is not None and obj.type != "self":
                        path = _const_path(src, obj)
                        if path is None:
                            continue  # `def obj.m` on a variable: not a class method
                        owner = ns + "::" + path if ns and ns + "::" + path in declared else path
                cls = classes.setdefault(owner, _Cls(owner, rel))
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
                    if mn == "module_function":
                        cls = classes.setdefault(ns, _Cls(ns, rel))
                        for a in args.named_children:
                            if a.type in ("simple_symbol", "string"):
                                an = _t(src, a).lstrip(":").strip("\"'")
                                cls.mf_names.add(an)  # applied after collection: `module_function :foo` often precedes `def foo`
                    if mn in ("include", "extend", "prepend"):
                        classes.setdefault(ns, _Cls(ns, rel)).mixins += [x for x in consts if x]
                        if mn == "extend" and any(x == "self" for x in [_t(src, a) for a in args.named_children]):
                            classes[ns].module_function = True
            elif c.type == "identifier" and ns and _t(src, c) == "module_function":
                classes.setdefault(ns, _Cls(ns, rel)).module_function = True
            elif c.type == "body_statement" or c.type == "begin_block" or c.type == "program":
                collect(src, rel, c, ns, in_singleton)
            elif c.type in ("if", "unless", "then", "else", "elsif", "begin", "while", "until", "for", "do", "case", "when", "rescue", "ensure", "case_match", "in_clause"):
                collect(src, rel, c, ns, in_singleton)

    for path in source_files(repo, {".rb"}):
        try:
            src = path.read_bytes()
        except OSError:
            continue
        root = _PARSER.parse(src).root_node
        rel = path.relative_to(repo).as_posix()
        parsed.append((rel, src, root))
        pre = [(root, "")]
        while pre:
            pn, pns = pre.pop()
            if pn.type in ("class", "module"):
                pname = _const_path(src, pn.child_by_field_name("name"))
                if pname:
                    pns = pname.lstrip(":") if (not pns or pname.startswith("::")) else pns + "::" + pname
                    declared.add(pns)
            pre.extend((c, pns) for c in pn.children)
    class_defs: dict[str, list[tuple[str, int]]] = {}    # class/module -> every `class X` / `module X` line opening it
    for rel, src, root in parsed:
        st = [(root, "")]
        while st:
            pn, pns = st.pop()
            made = _made_class(src, pn)
            if made is not None:
                class_defs.setdefault(_qualify(pns, _t(src, made)), []).append((rel, made.start_point[0] + 1))
            if pn.type in ("class", "module"):
                nmn = pn.child_by_field_name("name")
                pname = _const_path(src, nmn)
                if pname:
                    pns = _qualify(pns, pname)
                    last = nmn.child_by_field_name("name") if nmn.type == "scope_resolution" else nmn
                    class_defs.setdefault(pns, []).append((rel, (last or nmn).start_point[0] + 1))
            st.extend((c, pns) for c in pn.children)
    for rel, src, root in parsed:
        collect(src, rel, root, "")
    for cls in classes.values():
        for an in cls.mf_names:
            if an in cls.imethods:
                cls.smethods.setdefault(an, cls.imethods[an])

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

    ivar_out: dict[tuple[str, str], set] = {}
    for rel, src, root in parsed:
        stack = [(root, "")]
        while stack:
            n, ns = stack.pop()
            if n.type in ("class", "module"):
                nm = _const_path(src, n.child_by_field_name("name"))
                if nm:
                    ns = _qualify(ns, nm)
            if n.type in ("assignment", "operator_assignment") and ns in classes:
                left = n.child_by_field_name("left")
                if left is not None and left.type == "instance_variable":
                    # only `@x = Const.new` / `@x ||= Const.new`; any other assignment of @x makes its type unknown
                    op = n.child_by_field_name("operator")
                    k = new_const(src, n.child_by_field_name("right")) if n.type == "assignment" or (op is not None and _t(src, op) == "||=") else None
                    ivar_out.setdefault((ns, _t(src, left)), set()).add(k)
            stack.extend((c, ns) for c in n.children)
    for (cn, iv), outs in ivar_out.items():
        if len(outs) == 1 and None not in outs:
            classes[cn].ivars[iv] = next(iter(outs))

    def walk_method(rel, src, meth: Node, ns: str, cname: str) -> None:
        locals_: dict[str, str] = {}
        params: set[str] = set()
        assigned: set[str] = set()
        local_out: dict[str, set] = {}
        pstack = [meth]
        while pstack:  # every name bound anywhere in the method (parameters, assignments, block params) shadows a method
            q = pstack.pop()
            if q != meth and q.type in ("method", "singleton_method"):
                continue  # a nested def is walked as its own method and does not share names with this one
            pstack.extend(q.children)
            if q.type in ("method_parameters", "block_parameters", "lambda_parameters"):
                params.update(_t(src, i) for i in _idents(q))
            elif q.type in ("assignment", "operator_assignment"):
                lf = q.child_by_field_name("left")
                if lf is not None:
                    assigned.update(_t(src, i) for i in _idents(lf) if i == lf or i.parent == lf or lf.type in ("left_assignment_list", "destructured_left_assignment"))
                    if lf.type == "identifier":  # a local's type is known only when every assignment to it is the same `Const.new`
                        op = q.child_by_field_name("operator")
                        k = new_const(src, q.child_by_field_name("right")) if q.type == "assignment" or (op is not None and _t(src, op) == "||=") else None
                        local_out.setdefault(_t(src, lf), set()).add(k)
            elif q.type in ("for",):
                params.update(_t(src, i) for i in _idents(q.child_by_field_name("pattern") or q))
        for nm_, outs in local_out.items():
            if len(outs) == 1 and None not in outs and nm_ not in params:
                locals_[nm_] = next(iter(outs))
        stack = [meth]
        while stack:
            n = stack.pop()
            if n != meth and n.type in ("method", "singleton_method"):
                continue
            stack.extend(n.children)
            if n.type == "identifier" and ns:
                par = n.parent
                nm0 = _t(src, n)
                if (par is not None and par.type not in ("method", "singleton_method", "method_parameters", "optional_parameter", "keyword_parameter",
                                                           "block_parameters", "splat_parameter", "hash_splat_parameter", "block_parameter", "alias", "undef")
                        and not (par.type == "call" and par.child_by_field_name("method") == n)
                        and not (par.type == "pair" and par.child_by_field_name("key") == n)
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
                if ns:
                    target = lookup(ns, name, False) or lookup(ns, name, True)
                if target is None and recv is None:
                    target = toplevel.get(name)
                if target is None and recv is None and name in _BUILTINS:
                    graph.miss(True)  # Kernel/Module methods; a class that defines its own of the same name is resolved above
                    continue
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
                    ns = _qualify(ns, nm)
            if n.type in ("method", "singleton_method"):
                nm = n.child_by_field_name("name")
                if nm is not None:
                    walk_method(rel, src, n, ns, (ns + "." if ns else "") + _t(src, nm))
            stack.extend((c, ns) for c in n.children)

    _RubyRefs(graph, parsed, class_defs, classes, toplevel, _qualify, resolve_const, lookup).run()


# Classes and modules named anywhere (`Foo`, `Foo::Bar`, `::Foo`, `rescue Foo`, `Foo.new`) are type_ref; a superclass and
# an `include` / `extend` / `prepend`ed module are inherits; a method named by `method(:m)`, `instance_method(:m)`,
# `alias new old` or `alias_method :new, :old` is a value_ref. A constant is looked up as Ruby does: the lexical nesting
# innermost first (`class A::B` nests A::B, not A), then the ancestors of the innermost class or module, then the top
# level. A name the repo does not define, or a constant that is not a class or module, gives no edge.
_METHOD_VALUE = {"method": False, "public_method": False, "instance_method": True, "public_instance_method": True,
                 "define_method": None}
_MIXIN = ("include", "extend", "prepend")


def _made_class(src, n):
    """The constant in `X = Struct.new(...)` / `X = Class.new(Base)` / `X = Data.define(...)`, else None."""
    if n.type != "assignment":
        return None
    left, right = n.child_by_field_name("left"), n.child_by_field_name("right")
    if left is None or right is None or left.type != "constant" or right.type != "call":
        return None
    recv, meth = right.child_by_field_name("receiver"), right.child_by_field_name("method")
    if recv is None or meth is None:
        return None
    pair = (_t(src, recv).lstrip(":"), _t(src, meth))
    return left if pair in (("Struct", "new"), ("Class", "new"), ("Module", "new"), ("Data", "define")) else None


class _RubyRefs:
    def __init__(self, graph, parsed, class_defs, classes, toplevel, qualify, resolve_const, lookup):
        self.graph, self.parsed, self.defs, self.classes = graph, parsed, class_defs, classes
        self.toplevel, self.qualify, self.resolve_const, self.lookup = toplevel, qualify, resolve_const, lookup
        self.seen: set = set()

    def run(self) -> None:
        for rel, src, root in self.parsed:
            self.walk(rel, src, root)

    # -- lookup --
    def ancestors(self, q: str, depth: int = 0) -> list[str]:
        c = self.classes.get(q)
        if c is None or depth > 8:
            return [q]
        out = [q]
        for mix in c.mixins:
            m = self.resolve_const(mix, q)
            if m and m not in out:
                out.extend(x for x in self.ancestors(m, depth + 1) if x not in out)
        if c.superclass:
            sup = self.resolve_const(c.superclass, q)
            if sup and sup not in out:
                out.extend(x for x in self.ancestors(sup, depth + 1) if x not in out)
        return out

    def resolve(self, name: str, nesting: list[str]) -> str | None:
        """A constant path as written, from a place whose lexical nesting is `nesting` (innermost first)."""
        if name.startswith("::"):
            name = name[2:]
            return name if name in self.defs else None
        head, _, rest = name.partition("::")
        base = None
        for cref in nesting:
            if f"{cref}::{head}" in self.defs:
                base = f"{cref}::{head}"
                break
        if base is None and nesting:
            for anc in self.ancestors(nesting[0])[1:]:
                if f"{anc}::{head}" in self.defs:
                    base = f"{anc}::{head}"
                    break
        if base is None and head in self.defs:
            base = head
        if base is None:
            return None
        while rest:
            seg, _, rest = rest.partition("::")
            nxt = None
            for anc in self.ancestors(base):
                if f"{anc}::{seg}" in self.defs:
                    nxt = f"{anc}::{seg}"
                    break
            if nxt is None:
                return None
            base = nxt
        return base

    def site(self, q: str, rel: str) -> tuple[str, int]:
        here = [d for d in self.defs[q] if d[0] == rel]
        return here[0] if here else min(self.defs[q])

    def out(self, rel, holder, node, q, kind) -> None:
        drel, dline = self.site(q, rel)
        key = (rel, node.start_byte, q, kind)
        if key in self.seen:
            return
        self.seen.add(key)
        self.graph.ref(RefEdge(rel, holder, node.start_point[0] + 1, drel, q, kind, "resolved", dline, node.start_point[1]))

    # -- walk --
    def const(self, rel, src, n, nesting, holder, last_kind="type_ref", skip_last=False) -> None:
        """A `constant` or `scope_resolution`: every class or module along the path."""
        segs = []
        cur = n
        while cur is not None and cur.type == "scope_resolution":
            nm = cur.child_by_field_name("name")
            segs.append(nm)
            cur = cur.child_by_field_name("scope")
        top = cur is None                              # `::Foo`
        if cur is not None:
            if cur.type != "constant":
                # `obj::Const` / `self.class::Const`: the scope is an expression
                self.walk_expr(rel, src, cur, nesting, holder)
                return
            segs.append(cur)
        segs.reverse()
        path = "::" if top else ""
        q = None
        for i, sg in enumerate(segs):
            if sg is None or sg.type != "constant":
                return
            last = i == len(segs) - 1
            path = (path + _t(src, sg)) if (not path or path == "::") else f"{path}::{_t(src, sg)}"
            q = self.resolve(path, nesting) if i == 0 else self._child(q, _t(src, sg))
            if q is None:
                self.graph.ref_miss(i == 0)
                return
            if last and skip_last:
                return
            self.out(rel, holder, sg, q, last_kind if last else "type_ref")

    def _child(self, base, seg):
        if base is None:
            return None
        for anc in self.ancestors(base):
            if f"{anc}::{seg}" in self.defs:
                return f"{anc}::{seg}"
        return None

    def walk(self, rel, src, root) -> None:
        stack = [(root, [], "<module>", None)]
        while stack:
            n, nesting, holder, meth = stack.pop()
            t = n.type
            if t in ("comment", "simple_symbol", "string_content"):
                continue
            if t in ("class", "module"):
                nmn = n.child_by_field_name("name")
                pname = _const_path(src, nmn)
                if not pname:
                    stack.extend((c, nesting, holder, meth) for c in reversed(n.children))
                    continue
                cref = self.qualify(nesting[0] if nesting else "", pname)
                if nmn.type == "scope_resolution":
                    self.const(rel, src, nmn, nesting, holder, skip_last=True)   # `class Rack::Auth::Basic`: Rack, Auth
                sup = n.child_by_field_name("superclass")
                if sup is not None:
                    for c in sup.named_children:
                        if c.type in ("constant", "scope_resolution"):
                            self.const(rel, src, c, nesting, cref, last_kind="inherits")
                        else:
                            self.walk_expr(rel, src, c, nesting, cref)        # `class Foo < Struct.new(:a)`
                inner = [cref] + nesting
                skip = {(nmn.start_byte, nmn.end_byte)} | ({(sup.start_byte, sup.end_byte)} if sup is not None else set())
                for c in reversed(n.children):
                    if (c.start_byte, c.end_byte) in skip or c.type == "superclass":
                        continue
                    stack.append((c, inner, cref, None))
                continue
            if t == "singleton_class":
                stack.extend((c, nesting, holder, meth) for c in reversed(n.children) if c.type != "self")
                continue
            if t in ("method", "singleton_method"):
                nm = n.child_by_field_name("name")
                ns = nesting[0] if nesting else ""
                h = (ns + "." if ns else "") + _t(src, nm) if nm is not None else holder
                for c in reversed(n.children):
                    if nm is not None and c.start_byte == nm.start_byte and c.end_byte == nm.end_byte:
                        continue
                    stack.append((c, nesting, h, n))
                continue
            if t in ("constant", "scope_resolution"):
                self.const(rel, src, n, nesting, holder)
                continue
            made = _made_class(src, n)
            if made is not None:                      # `Frame = Struct.new(...)`: Frame is defined here, not used
                right = n.child_by_field_name("right")
                stack.append((right, [self.qualify(nesting[0] if nesting else "", _t(src, made))] + nesting
                              if right.child_by_field_name("block") is not None else nesting, holder, meth))
                continue
            if t == "call":
                if self.call(rel, src, n, nesting, holder):
                    continue
            if t == "alias":
                old = n.child_by_field_name("alias")
                if old is not None and old.type == "identifier":
                    self.method_value(rel, n, old, _t(src, old), nesting, holder, instance=True)
                continue
            stack.extend((c, nesting, holder, meth) for c in reversed(n.children))

    def walk_expr(self, rel, src, n, nesting, holder) -> None:
        st = [n]
        while st:
            x = st.pop()
            if x.type in ("constant", "scope_resolution"):
                self.const(rel, src, x, nesting, holder)
                continue
            if x.type in ("comment", "simple_symbol", "string_content"):
                continue
            st.extend(reversed(x.children))

    def call(self, rel, src, n, nesting, holder) -> bool:
        """Mixins and method values; anything else walks on (its receiver and arguments may name classes)."""
        m = n.child_by_field_name("method")
        recv = n.child_by_field_name("receiver")
        args = n.child_by_field_name("arguments")
        if m is None:
            return False
        name = _t(src, m)
        if recv is None and name in _MIXIN and nesting and args is not None:
            for a in args.named_children:
                if a.type in ("constant", "scope_resolution"):
                    self.const(rel, src, a, nesting, nesting[0], last_kind="inherits")
                else:
                    self.walk_expr(rel, src, a, nesting, holder)
            return True
        if name in _METHOD_VALUE and _METHOD_VALUE[name] is not None and args is not None and \
                (recv is None or recv.type == "self"):
            syms = [a for a in args.named_children if a.type == "simple_symbol"]
            if len(syms) == 1 and len(args.named_children) == 1:
                self.method_value(rel, n, syms[0], _t(src, syms[0]).lstrip(":"), nesting, holder,
                                  instance=_METHOD_VALUE[name] or not self._in_singleton(n))
                return True
        if name == "alias_method" and recv is None and args is not None:
            syms = [a for a in args.named_children if a.type in ("simple_symbol", "string")]
            if len(syms) == 2:
                old = syms[1]
                self.method_value(rel, n, old, _t(src, old).lstrip(":").strip("\"'"), nesting, holder, instance=True)
                return True
        return False

    @staticmethod
    def _in_singleton(n) -> bool:
        p = n.parent
        while p is not None and p.type not in ("class", "module"):
            if p.type == "singleton_method" or p.type == "singleton_class":
                return True
            if p.type == "method":
                return False
            p = p.parent
        return False

    def method_value(self, rel, call, node, name, nesting, holder, instance: bool) -> None:
        ns = nesting[0] if nesting else ""
        tgt = (self.lookup(ns, name, not instance) if ns else None) or (self.toplevel.get(name) if not ns else None)
        if tgt is None:
            self.graph.ref_miss(False)
            return
        key = (rel, node.start_byte, tgt, "value_ref")
        if key in self.seen:
            return
        self.seen.add(key)
        self.graph.ref(RefEdge(rel, holder, node.start_point[0] + 1, tgt[0], name, "value_ref", "resolved", tgt[1],
                               node.start_point[1]))
