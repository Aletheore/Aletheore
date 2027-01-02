"""Kotlin call-edge extraction: packages and imports, classes/objects/companions, extension functions, declared-type
receivers, lexical scopes and arity-with-defaults overload selection. Lambda parameter types, generics and scope-function
receivers are left unresolved."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .model import CallEdge, CallGraph, RefEdge, source_files

_PARSER = Parser(_g.KOTLIN_LANGUAGE)
_CLASS_KINDS = ("class_declaration", "object_declaration")

# Standard-library collection types whose single type argument is the element type.
_COLLECTIONS = {"List", "MutableList", "Set", "MutableSet", "Collection", "MutableCollection", "Iterable",
                "MutableIterable", "Sequence", "Array", "ArrayList", "HashSet", "LinkedHashSet", "ArrayDeque", "Deque"}
# Calls on a collection that give back a collection of the same element type.
_KEEP_ELEMENTS = {"filter", "filterNot", "filterNotNull", "sorted", "sortedBy", "sortedDescending", "sortedByDescending",
                  "sortedWith", "take", "drop", "takeLast", "dropLast", "takeWhile", "dropWhile", "toList", "toSet",
                  "toMutableList", "toMutableSet", "distinct", "distinctBy", "reversed", "asSequence", "asIterable",
                  "onEach", "plus", "minus", "toTypedArray", "requireNoNulls", "shuffled"}
# Calls whose lambda takes one element: the element is `it`, or the one named parameter.
_ELEMENT_LAMBDA = {"forEach", "map", "mapNotNull", "flatMap", "filter", "filterNot", "any", "all", "none", "count",
                   "first", "firstOrNull", "last", "lastOrNull", "find", "findLast", "sumOf", "sortedBy",
                   "sortedByDescending", "maxBy", "minBy", "maxByOrNull", "minByOrNull", "groupBy", "associateBy",
                   "associate", "associateWith", "partition", "takeWhile", "dropWhile", "onEach", "distinctBy",
                   "indexOfFirst", "indexOfLast", "single", "singleOrNull", "mapTo", "filterTo", "flatMapTo", "forEachIndexed", "mapIndexed"}
_INDEXED = {"forEachIndexed", "mapIndexed"}          # the element is the second lambda parameter
_RECEIVER_AS_IT = {"let", "also", "takeIf", "takeUnless"}
_RECEIVER_AS_THIS = {"apply", "run"}
_RETURNS_ELEMENT = {"first", "last", "single", "firstOrNull", "lastOrNull", "singleOrNull", "get", "elementAt", "random"}


def _t(src: bytes, n: Node) -> str:
    return src[n.start_byte:n.end_byte].decode(errors="ignore")


@dataclass
class _Fn:
    name: str
    rel: str
    line: int
    required: int
    total: int
    vararg: bool
    ret: Node | None
    owner: str | None
    file: "_File | None" = None
    ext_recv: Node | None = None
    ptypes: list = field(default_factory=list)
    private: bool = False           # declared `private`: a top-level one is visible only inside its own file
    inferred: bool = False          # chosen by name alone (library-type receiver we cannot type)
    is_override: bool = False       # declared `override`: a subclass declaration hides the base method it overrides
    is_final: bool = False          # declared `final`: a final override cannot be overridden again
    overridable: bool = False       # open/abstract/interface/override with no final: calls may dispatch to subclass overrides
    sig: tuple | None = None        # resolved parameter identities, filled lazily for override/overload matching
    mtparams: tuple = ()            # method type parameters, in declaration order


@dataclass
class _Cls:
    fqn: str
    name: str
    rel: str
    line: int
    pkg: str
    kind: str                       # class | interface | object | enum
    file: "_File | None" = None
    bases: list = field(default_factory=list)
    methods: dict[str, list[_Fn]] = field(default_factory=dict)
    statics: dict[str, list[_Fn]] = field(default_factory=dict)     # companion-object members
    props: dict[str, tuple] = field(default_factory=dict)           # name -> (type node|None, init node|None)
    nested: dict[str, str] = field(default_factory=dict)
    ctor_required: int = 0
    ctor_total: int = 0
    ctor_line: int = 0              # the line a primary constructor starts on; the class line when the header is on one line
    secondary: list = field(default_factory=list)
    tparams: set = field(default_factory=set)
    torder: list = field(default_factory=list)     # type parameters as declared, to match type arguments
    tvariance: dict = field(default_factory=dict)  # type parameter -> "out" / "in" / "" (invariant)
    tbounds: dict = field(default_factory=dict)    # type parameter -> the node of its declared bound
    ambiguous: bool = False


@dataclass
class _File:
    rel: str
    src: bytes
    root: Node
    pkg: str = ""
    imports: dict[str, str] = field(default_factory=dict)
    wildcards: list[str] = field(default_factory=list)


def _qname(src: bytes, n: Node | None) -> str:
    return _t(src, n).replace(" ", "").replace("\n", "") if n is not None else ""


_TPARAM_RE = re.compile(r"@\{[^}]+\}")


def _tparam_marker(owner: str, name: str) -> str:
    return "@{" + owner + ":" + name + "}"


def _subst_type(text: str, mapping: dict[str, str], depth: int = 0) -> str:
    if not mapping or depth > 6:
        return text

    def repl(m: re.Match) -> str:
        key = m.group(0)
        val = mapping.get(key)
        if val is None or val == key:
            return key
        return _subst_type(val, mapping, depth + 1)

    return _TPARAM_RE.sub(repl, text)


_MODIFIER_WORDS = {"private", "open", "abstract", "final", "override"}


def _modifier_words(src: bytes, n: Node) -> set[str]:
    """Modifier keywords on a declaration, not annotation text or its arguments."""
    mods = next((x for x in n.children if x.type == "modifiers"), None)
    words: set[str] = set()
    stack = [mods] if mods is not None else []
    while stack:
        c = stack.pop()
        if "annotation" in c.type:
            continue
        if not c.children:
            txt = _t(src, c)
            if txt in _MODIFIER_WORDS:
                words.add(txt)
        else:
            stack.extend(c.children)
    return words


def _type_param_names(src: bytes, n: Node) -> tuple[str, ...]:
    tps = next((x for x in n.children if x.type == "type_parameters"), None)
    out = []
    for p in (tps.named_children if tps is not None else []):
        if p.type != "type_parameter":
            continue
        idn = next((x for x in p.children if x.type == "identifier"), None)
        if idn is not None:
            out.append(_t(src, idn))
    return tuple(out)


def _split_type_identity(text: str) -> tuple[str, list[str]]:
    """Split a canonical `name<arg,arg>` identity into its base name and top-level arguments."""
    if "<" not in text or not text.endswith(">"):
        return text, []
    base, rest = text.split("<", 1)
    inner = rest[:-1]
    args: list[str] = []
    start = 0
    angle = paren = 0
    for i, ch in enumerate(inner):
        if ch == "<":
            angle += 1
        elif ch == ">":
            if i > 0 and inner[i - 1] == "-":
                continue  # function arrow `->`, not a generic closing delimiter
            angle -= 1
        elif ch == "(":
            paren += 1
        elif ch == ")":
            paren -= 1
        elif ch == "," and angle == 0 and paren == 0:
            args.append(inner[start:i])
            start = i + 1
    args.append(inner[start:])
    return base, args


def _parse_projection(text: str) -> tuple[str, str]:
    if text.startswith("out "):
        return "out", text[4:]
    if text.startswith("in "):
        return "in", text[3:]
    return "", text


def _is_unknown_type(text: str) -> bool:
    return not text or "@" in text or "*" in text or text in ("?", "_")


def _arg_count(call: Node) -> int:
    va = next((x for x in call.children if x.type == "value_arguments"), None)
    nargs = len(va.named_children) if va is not None else 0
    if any(x.type == "annotated_lambda" for x in call.children):
        nargs += 1
    return nargs


def _params(src: bytes, pl: Node | None):
    req = tot = 0
    vararg = False
    types = []
    pending_vararg = False
    counted_required = False    # the last parameter was counted as required; a later "=" sibling gives it a default
    for c in (pl.children if pl is not None else []):
        if c.type == "parameter_modifiers":
            pending_vararg = any(_t(src, m) == "vararg" for m in c.named_children)
        elif c.type == "=" and counted_required:
            # In a function's parameter list the default value is a sibling of the `parameter` node, not a child.
            req -= 1
            counted_required = False
        elif c.type in ("parameter", "class_parameter"):
            tot += 1
            counted_required = False
            has_default = any(x.type == "=" for x in c.children)
            if pending_vararg:
                vararg = True
                pending_vararg = False
            elif not has_default:
                req += 1
                counted_required = True
            ty = next((x for x in c.children if x.type in ("user_type", "nullable_type", "function_type", "parenthesized_type")), None)
            types.append(ty)
    return req, tot, vararg, types


# tree-sitter-kotlin cannot read two common spellings; each rewrite keeps the row count and the row of every token
# that edges name, so edges keep their line numbers. They are tried only on a file that has parse errors, and kept only when
# the error is gone.
#   class Foo\n    private constructor(...)   the constructor on the line after the class name
#   inline = true                            `inline` used as a variable name
_CTOR_NEXT_LINE = re.compile(rb"(\bclass[ \t]+\w+[^\n{(=]*?)\n([ \t]*)((?:(?:private|internal|protected|public)[ \t]+)?constructor[ \t]*\()")
_INLINE_VAR = re.compile(rb"\binline(\s*=[^=])")


def _parse_kotlin(src: bytes):
    root = _PARSER.parse(src).root_node
    if not root.has_error:
        return src, root
    fixed = _CTOR_NEXT_LINE.sub(lambda m: m.group(1) + b" " + m.group(2) + m.group(3) + b"\n", src)
    fixed = _INLINE_VAR.sub(lambda m: b"inlinX" + m.group(1), fixed)
    if fixed == src:
        return src, root
    root2 = _PARSER.parse(fixed).root_node
    if not root2.has_error:
        return fixed, root2
    return src, root


def extract_kotlin(repo: Path, graph: CallGraph) -> None:
    ctx = _Ctx(graph)
    for path in source_files(repo, {".kt"}):
        try:
            src = path.read_bytes()
        except OSError:
            continue
        src, root = _parse_kotlin(src)
        f = _File(path.relative_to(repo).as_posix(), src, root)
        for c in root.children:
            if c.type == "package_header":
                f.pkg = _qname(src, next((x for x in c.children if x.type == "qualified_identifier"), None))
            elif c.type == "import":
                q = next((x for x in c.children if x.type == "qualified_identifier"), None)
                if q is None:
                    continue
                full = _qname(src, q)
                star = any(x.type == "*" for x in c.children)
                alias = c.children[-1] if any(x.type == "as" for x in c.children) else None
                if star:
                    f.wildcards.append(full)
                else:
                    f.imports[_t(src, alias) if alias is not None else full.rsplit(".", 1)[-1]] = full
        ctx.files.append(f)
        ctx.index_container(f, root, f.pkg, None)
    for f in ctx.files:
        w = _Walker(ctx, f)
        w.walk_container(f.root, f.pkg, None)
    # The call graph above leaves enum bodies unindexed; reference edges need what is declared there (a nested
    # `enum class Target` inside `enum class KModifier`). Index them only now, so the call edges stay as they were.
    for f in ctx.files:
        _index_enum_bodies(ctx, f, f.root, f.pkg, None)
    for f in ctx.files:
        _KtRefs(ctx, f).run()


class _Ctx:
    def __init__(self, graph: CallGraph):
        self.graph = graph
        self.files: list[_File] = []
        self.classes: dict[str, _Cls] = {}
        self.top: dict[str, list[_Fn]] = {}          # pkg.name -> fns
        self.exts: dict[str, list[_Fn]] = {}         # name -> extension fns
        self.props_top: dict[str, tuple] = {}
        self.aliases: dict[str, tuple] = {}
        self.alias_tparams: dict[str, tuple] = {}
        self.active_aliases: set[str] = set()

    def index_container(self, f: _File, container: Node, pkg: str, cls: _Cls | None) -> None:
        src = f.src
        for n in container.children:
            t = n.type
            if t in _CLASS_KINDS:
                nm = n.child_by_field_name("name") or next((x for x in n.children if x.type == "identifier"), None)
                if nm is None:
                    continue
                name = _t(src, nm)
                fqn = (cls.fqn + "." if cls else (pkg + "." if pkg else "")) + name
                kind = "object" if t == "object_declaration" else ("interface" if any(x.type == "interface" for x in n.children) else "class")
                c = _Cls(fqn, name, f.rel, nm.start_point[0] + 1, pkg, kind, f)
                if fqn in self.classes and self.classes[fqn].rel != f.rel:
                    self.classes[fqn].ambiguous = True  # expect/actual or per-platform copies: which one is meant is not static
                    c = _Cls(fqn + "#dup", name, f.rel, nm.start_point[0] + 1, pkg, kind, f)
                    self.classes[c.fqn] = c
                    continue
                self.classes[fqn] = c
                if cls is not None:
                    cls.nested[name] = fqn
                tp = next((x for x in n.children if x.type == "type_parameters"), None)
                for p in (tp.named_children if tp is not None else []):
                    pn = next((x for x in p.children if x.type == "identifier"), None)
                    if pn is not None:
                        name = _t(src, pn)
                        c.tparams.add(name)
                        c.torder.append(name)
                        vmod = next((x for x in p.children if x.type == "type_parameter_modifiers"), None)
                        vtext = _t(src, vmod).strip() if vmod is not None else ""
                        c.tvariance[name] = vtext if vtext in ("out", "in") else ""
                        bound = next((x for x in p.children if x.type in ("user_type", "nullable_type")), None)
                        if bound is not None:
                            c.tbounds[name] = bound
                pc = next((x for x in n.children if x.type == "primary_constructor"), None)
                if pc is not None:
                    c.ctor_line = pc.start_point[0] + 1
                    pl = next((x for x in pc.children if x.type == "class_parameters"), None)
                    c.ctor_required, c.ctor_total, _, _ = _params(src, pl)
                    for p in (pl.children if pl is not None else []):
                        if p.type == "class_parameter" and any(x.type in ("val", "var") for x in p.children):
                            pn = next((x for x in p.children if x.type == "identifier"), None)
                            ty = next((x for x in p.children if x.type in ("user_type", "nullable_type")), None)
                            if pn is not None:
                                c.props[_t(src, pn)] = (ty, None)
                else:
                    c.ctor_required = c.ctor_total = 0
                ds = next((x for x in n.children if x.type == "delegation_specifiers"), None)
                for d in (ds.named_children if ds is not None else []):
                    ty = d.named_children[0] if d.named_children else None
                    if ty is not None and ty.type == "constructor_invocation":
                        ty = next((x for x in ty.children if x.type == "user_type"), None)
                    elif ty is not None and ty.type == "explicit_delegation":    # `: I by x` still makes it an I
                        ty = next((x for x in ty.children if x.type == "user_type"), None)
                    if ty is not None:
                        c.bases.append((ty, f))
                body = next((x for x in n.children if x.type == "class_body"), None)
                if body is not None:
                    self.index_body(f, body, pkg, c)
            elif t == "type_alias":
                name = next((x for x in n.children if x.type == "identifier"), None)
                target = next((x for x in n.children if x.type == "user_type"), None)
                if name is not None and target is not None and cls is None:
                    key = (pkg + "." if pkg else "") + _t(src, name)
                    self.aliases[key] = (target, f, pkg)
                    self.alias_tparams[key] = _type_param_names(src, n)
            elif t == "function_declaration":
                self.index_fn(f, n, pkg, cls, False)
            elif t == "property_declaration" and cls is None:
                vd = next((x for x in n.children if x.type == "variable_declaration"), None)
                if vd is not None:
                    pn = next((x for x in vd.children if x.type == "identifier"), None)
                    ty = next((x for x in vd.children if x.type in ("user_type", "nullable_type")), None)
                    init = next((x for x in n.children if x.type == "call_expression"), None)
                    if pn is not None:
                        self.props_top[(pkg + "." if pkg else "") + _t(src, pn)] = (ty, init, f)

    def index_body(self, f: _File, body: Node, pkg: str, c: _Cls) -> None:
        src = f.src
        for m in body.children:
            t = m.type
            if t == "function_declaration":
                self.index_fn(f, m, pkg, c, False)
            elif t == "companion_object":
                cb = next((x for x in m.children if x.type == "class_body"), None)
                for x in (cb.children if cb is not None else []):
                    if x.type == "function_declaration":
                        self.index_fn(f, x, pkg, c, True)
            elif t in _CLASS_KINDS:
                self.index_container(f, _Wrap(body, [m]), pkg, c)
            elif t == "property_declaration":
                vd = next((x for x in m.children if x.type == "variable_declaration"), None)
                if vd is not None:
                    pn = next((x for x in vd.children if x.type == "identifier"), None)
                    ty = next((x for x in vd.children if x.type in ("user_type", "nullable_type")), None)
                    init = next((x for x in m.children if x.type in ("call_expression", "property_delegate")), None)
                    if pn is not None:
                        c.props[_t(src, pn)] = (ty, init)
            elif t == "secondary_constructor":
                pl = next((x for x in m.children if x.type == "function_value_parameters"), None)
                c.secondary.append(_params(src, pl)[:3] + (m.children[0].start_point[0] + 1,))

    def index_fn(self, f: _File, n: Node, pkg: str, cls: _Cls | None, static: bool) -> None:
        src = f.src
        nm = n.child_by_field_name("name")
        if nm is None:
            return
        name = _t(src, nm)
        pl = next((x for x in n.children if x.type == "function_value_parameters"), None)
        req, tot, var, ptypes = _params(src, pl)
        # return type: a type node between ':' and the body; extension receiver: a type node before '.'
        ret = None
        recv = None
        seen_colon = False
        seen_dot = False
        for ch in n.children:
            if ch.type == "." and not seen_dot:
                seen_dot = True
            if ch.type == ":" and ch.start_byte >= (pl.end_byte if pl is not None else 0):
                seen_colon = True
            elif seen_colon and ch.type in ("user_type", "nullable_type") and ret is None:
                ret = ch
        if seen_dot:
            recv = next((x for x in n.children if x.type in ("user_type", "nullable_type") and x.end_byte <= nm.start_byte), None)
        mods = _modifier_words(src, n)
        private = "private" in mods
        is_override = "override" in mods
        is_final = "final" in mods
        overridable = (
            cls is not None and recv is None and not static and not private
            and cls.kind in ("class", "interface")
            and ("open" in mods or "abstract" in mods or (is_override and not is_final)
                 or (cls.kind == "interface" and not is_final))
        )
        fn = _Fn(name, f.rel, nm.start_point[0] + 1, req, tot, var, ret, cls.fqn if cls else None, f, recv, ptypes,
                 private, is_override=is_override, is_final=is_final, overridable=overridable,
                 mtparams=_type_param_names(src, n))
        if recv is not None:
            self.exts.setdefault(name, []).append(fn)
        elif cls is not None:
            (cls.statics if static else cls.methods).setdefault(name, []).append(fn)
        else:
            self.top.setdefault((pkg + "." if pkg else "") + name, []).append(fn)


class _Wrap:
    """A container that lists one specific child, so nested declarations reuse index_container."""

    def __init__(self, parent: Node, children: list[Node]):
        self.children = children


def _fit(fns: list[_Fn], n: int):
    ok = [m for m in fns if (m.required <= n <= m.total) or (m.vararg and n >= m.required)]
    keys = {(m.owner, m.name, m.required, m.total, m.vararg, m.rel, m.line) for m in ok}
    return ok[0] if len(keys) == 1 else None


_STDLIB_NAMES = {"map", "filter", "associateBy", "associate", "forEach", "first", "last", "single", "toList", "toSet", "toMap", "joinToString", "plus", "minus",
                 "fold", "reduce", "any", "all", "none", "count", "sum", "max", "min", "sorted", "sortedBy", "distinct", "flatMap", "let", "also", "apply", "run",
                 "with", "takeIf", "lowercase", "uppercase", "trim", "split", "replace", "contains", "get", "set", "add", "remove", "copy", "toString", "equals",
                 "hashCode", "convert", "find", "indexOf", "drop", "take", "zip", "groupBy", "partition", "chunked", "windowed", "isEmpty", "isNotEmpty"}


class _MergedCall:
    """The call node of `f(a) { ... }` seen as one call: the parenthesised call's parts plus the trailing lambda."""
    type = "call_expression"

    def __init__(self, inner, lam):
        self._inner = inner
        self.children = list(inner.children) + [lam]
        self.start_point = inner.start_point
        self.start_byte = inner.start_byte
        self.end_byte = lam.end_byte

    def child_by_field_name(self, name):
        return self._inner.child_by_field_name(name)

    def __getattr__(self, item):
        return getattr(self._inner, item)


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
        self.chain: list[_Cls] = []
        self.pkg = f.pkg
        self.fun_tparams: dict[str, str | None] = {}   # type parameter of the enclosing function(s) -> bound's name

    # ---------- types ----------
    def type_name(self, node: Node | None) -> str | None:
        if node is None:
            return None
        t = node.type
        if t == "nullable_type":
            return self.type_name(node.named_children[0] if node.named_children else None)
        if t == "user_type":
            ids = [x for x in node.children if x.type == "identifier"]
            return ".".join(_t(self.src, i) for i in ids) if ids else None
        return None

    def resolve_type(self, node: Node | None, f: _File | None = None, chain=None, pkg=None) -> str | None:
        name = self.type_name(node)
        if name is None:
            return None
        return self.resolve_name(name, f or self.f, self.chain if chain is None else chain, self.pkg if pkg is None else pkg)

    def _type_identity_name(self, name: str, f: _File, chain: list["_Cls"],
                           mtparams: dict[str, str] | None = None) -> str:
        """Qualified identity of a written type name in the declaration's own package and imports; method type
        parameters are positional markers that shadow class parameters, and class parameters become markers so
        they can be substituted down an inheritance path."""
        if mtparams and name in mtparams:
            return mtparams[name]
        for i in range(len(chain) - 1, -1, -1):
            if name in chain[i].tparams:
                return _tparam_marker(chain[i].fqn, name)
        resolved = self.resolve_name(name, f, chain, f.pkg)
        if resolved:
            return resolved
        first, rest = name.partition(".")[0], name.partition(".")[2]
        if first in f.imports:
            return f.imports[first] + ("." + rest if rest else "")
        return name

    def _alias_key(self, name: str, f: _File) -> str | None:
        first, _, rest = name.partition(".")
        cands = []
        if first in f.imports:
            cands.append(f.imports[first] + ("." + rest if rest else ""))
        cands.append((f.pkg + "." if f.pkg else "") + name)
        for w in f.wildcards:
            cands.append(f"{w}.{name}")
        cands.append(name)
        for c in cands:
            if c in self.ctx.aliases:
                return c
        return None

    def _expand_alias(self, key: str, args: list[str]) -> str | None:
        if key in self.ctx.active_aliases:
            return None
        target, af, _apkg = self.ctx.aliases[key]
        params = self.ctx.alias_tparams.get(key, ())
        if len(params) != len(args):
            return None
        amap = {p: args[i] for i, p in enumerate(params)}
        self.ctx.active_aliases.add(key)
        try:
            return _Walker(self.ctx, af).type_identity(target, af, [], amap)
        finally:
            self.ctx.active_aliases.discard(key)

    def type_identity(self, node: Node | None, f: _File, chain: list["_Cls"],
                      mtparams: dict[str, str] | None = None) -> str:
        if node is None:
            return ""
        src = f.src
        t = node.type
        if t == "nullable_type":
            inner = node.named_children[0] if node.named_children else None
            return self.type_identity(inner, f, chain, mtparams) + "?"
        if t == "parenthesized_type":
            inner = node.named_children[0] if node.named_children else None
            return "(" + self.type_identity(inner, f, chain, mtparams) + ")"
        if t == "type_projection":
            vmod = next((x for x in node.children if x.type == "variance_modifier"), None)
            mark = _t(src, vmod).strip() if vmod is not None else ""
            inner = next((x for x in node.named_children if x.type != "variance_modifier"), None)
            val = self.type_identity(inner, f, chain, mtparams) if inner is not None else _qname(src, node)
            return (mark + " " + val) if mark else val
        if t == "user_type":
            ids = [x for x in node.children if x.type == "identifier"]
            name = ".".join(_t(src, x) for x in ids)
            ta = next((x for x in node.children if x.type == "type_arguments"), None)
            args = [self.type_identity(x, f, chain, mtparams) for x in ta.named_children] if ta is not None else []
            if name:
                is_tparam = bool((mtparams and name in mtparams) or any(name in c.tparams for c in chain))
                if not is_tparam:
                    alias_key = self._alias_key(name, f)
                    if alias_key is not None:
                        expanded = self._expand_alias(alias_key, args)
                        return expanded if expanded is not None else _qname(src, node)
            base = self._type_identity_name(name, f, chain, mtparams) if name else _qname(src, node)
            return base + ("<" + ",".join(args) + ">" if ta is not None else "")
        if t == "function_type":
            fp = next((x for x in node.children if x.type == "function_type_parameters"), None)
            params = [self.type_identity(x, f, chain, mtparams) for x in (fp.named_children if fp is not None else [])]
            kids = [x for x in node.named_children if x is not fp]
            ret = kids[-1] if kids else None
            recv = kids[0] if len(kids) > 1 else None
            val = "(" + ",".join(params) + ")->" + (self.type_identity(ret, f, chain, mtparams) if ret is not None else "")
            return (self.type_identity(recv, f, chain, mtparams) + "." + val) if recv is not None else val
        return _qname(src, node)

    def resolve_name(self, name: str, f: _File, chain, pkg: str, alias_depth: int = 0) -> str | None:
        seen: set = set()
        while name in self.fun_tparams and name not in seen:   # a type parameter stands for its bound, or for nothing
            seen.add(name)
            name = self.fun_tparams[name] or ""
        if not name or name in self.fun_tparams:
            return None
        first, _, rest = name.partition(".")
        for i in range(len(chain) - 1, -1, -1):
            c = chain[i]
            if first in c.tparams:    # it stands for its bound, or for nothing
                bound, seen = first, set()
                while bound in c.tparams and bound not in seen:
                    seen.add(bound)
                    node = c.tbounds.get(bound)
                    bound = _Walker(self.ctx, c.file).type_name(node) or ""
                if rest or not bound or bound in c.tparams:
                    return None
                return _Walker(self.ctx, c.file).resolve_name(bound, c.file, chain[:i + 1], c.pkg)
            cur = c
            cand = c.nested.get(first)
            if cand is None and c.name == first:
                cand = c.fqn
            if cand is None:
                cand = self.nested_in_bases(c, first, 0)
            if cand is not None:
                full = cand + ("." + rest if rest else "")
                if full in self.ctx.classes:
                    return full
        cands = []
        if first in f.imports:
            cands.append(f.imports[first] + ("." + rest if rest else ""))
        cands.append((pkg + "." if pkg else "") + name)
        for w in f.wildcards:
            cands.append(f"{w}.{name}")
        cands.append(name)
        for c in cands:
            if c in self.ctx.classes:
                return None if self.ctx.classes[c].ambiguous else c
        if alias_depth < 4:
            for c in cands:
                if c in self.ctx.aliases:
                    target, af, apkg = self.ctx.aliases[c]
                    w = _Walker(self.ctx, af)
                    return w.resolve_name(w.type_name(target) or "", af, [], apkg, alias_depth + 1)
        return None

    def nested_in_bases(self, c: _Cls, name: str, depth: int):
        if depth > 5:
            return None
        for b in self.bases_of(c):
            bc = self.ctx.classes[b]
            if name in bc.nested:
                return bc.nested[name]
            r = self.nested_in_bases(bc, name, depth + 1)
            if r:
                return r
        return None

    def bases_of(self, c: _Cls) -> list[str]:
        cache = self.ctx.__dict__.setdefault("bases_cache", {})
        if c.fqn in cache:
            return cache[c.fqn]
        cache[c.fqn] = []
        out = []
        w = _Walker(self.ctx, c.file)
        chain = []
        cur = c
        while cur is not None:
            chain.append(cur)
            parent = cur.fqn.rsplit(".", 1)[0] if "." in cur.fqn else None
            cur = self.ctx.classes.get(parent) if parent else None
        chain.reverse()
        for node, f in c.bases:
            r = w.resolve_type(node, f, [x for x in chain if x is not c], c.pkg)
            if r and r in self.ctx.classes and r != c.fqn:
                out.append(r)
        cache[c.fqn] = out
        return out

    def unknown_base(self, c: _Cls, depth: int = 0) -> bool:
        if depth > 5:
            return True
        for node, f in c.bases:
            nm = _Walker(self.ctx, f).type_name(node)
            known = None
            for b in self.bases_of(c):
                if self.ctx.classes[b].name == (nm or "").rsplit(".", 1)[-1]:
                    known = b
            if known is None:
                return True
            if self.unknown_base(self.ctx.classes[known], depth + 1):
                return True
        return False

    # ---------- members ----------
    def find_methods(self, cfqn: str, name: str, statics: bool = False, depth: int = 0, seen=None):
        seen = seen if seen is not None else set()
        if cfqn in seen or depth > 6 or cfqn not in self.ctx.classes:
            return []
        seen.add(cfqn)
        c = self.ctx.classes[cfqn]
        out = list((c.statics if statics else c.methods).get(name, []))
        if statics and c.kind == "object":
            out += c.methods.get(name, [])
        for b in self.bases_of(c):
            out.extend(self.find_methods(b, name, statics, depth + 1, seen))
        return out

    def prop_type(self, cfqn: str, name: str, depth: int = 0):
        c = self.ctx.classes.get(cfqn)
        if c is None or depth > 5:
            return None
        if name in c.props:
            ty, init = c.props[name]
            guard = self.ctx.__dict__.setdefault("prop_guard", set())
            if (cfqn, name) in guard:
                return None
            w = _Walker(self.ctx, c.file)
            chain = self.chain_for(c)
            if ty is not None:
                return w.resolve_type(ty, c.file, chain, c.pkg)
            if init is not None:
                w.chain = chain
                w.pkg = c.pkg
                guard.add((cfqn, name))
                try:
                    if init.type == "property_delegate":
                        return w.lazy_type(init)
                    return w.type_of(init, _Scope(None), 0)
                finally:
                    guard.discard((cfqn, name))
            return None
        for b in self.bases_of(c):
            r = self.prop_type(b, name, depth + 1)
            if r:
                return r
        return None

    def lazy_type(self, delegate: Node) -> str | None:
        """The type of a `by lazy` property: the written type argument, else what the lambda's last call returns."""
        e = delegate.named_children[0] if delegate.named_children else None
        if e is None or (self.pkg + "." if self.pkg else "") + "lazy" in self.ctx.top or "lazy" in self.f.imports:
            return None
        if e.type == "binary_expression":   # `lazy<T> { ... }` is read by the grammar as `lazy < T > { ... }`
            left = e.child_by_field_name("left")
            if left is None or left.type != "binary_expression":
                return None
            name, arg = left.child_by_field_name("left"), left.child_by_field_name("right")
            if name is None or arg is None or arg.type != "identifier" or _t(self.src, name) != "lazy":
                return None
            return self.resolve_name(_t(self.src, arg), self.f, self.chain, self.pkg)
        if e.type != "call_expression" or not e.children or _t(self.src, e.children[0]).split("(")[0] != "lazy":
            return None
        lam = next((x for x in e.children if x.type == "annotated_lambda"), None)
        lit = next((x for x in lam.children if x.type == "lambda_literal"), None) if lam is not None else None
        last = lit.named_children[-1] if lit is not None and lit.named_children else None
        # only a call: a bare name could be a local of the lambda, which is not in scope here
        return self.type_of(last, _Scope(None), 0) if last is not None and last.type == "call_expression" else None

    def chain_for(self, c: _Cls):
        out, cur = [], c
        while cur is not None:
            out.append(cur)
            parent = cur.fqn.rsplit(".", 1)[0] if "." in cur.fqn else None
            cur = self.ctx.classes.get(parent) if parent else None
        return list(reversed(out))

    # ---------- walk ----------
    def walk_container(self, container, pkg: str, cls: _Cls | None) -> None:
        src = self.src
        for n in container.children:
            t = n.type
            if t in _CLASS_KINDS:
                nm = n.child_by_field_name("name") or next((x for x in n.children if x.type == "identifier"), None)
                if nm is None:
                    continue
                parent = self.chain[-1].fqn + "." if self.chain else (pkg + "." if pkg else "")
                c = self.ctx.classes.get(parent + _t(src, nm))
                if c is None:
                    continue
                self.chain.append(c)
                self.walk_header(n, c)
                body = next((x for x in n.children if x.type == "class_body"), None)
                # property initialisers in the primary constructor are not calls; walk the body
                for m in (body.children if body is not None else []):
                    self.walk_member(m, pkg, c)
                self.chain.pop()
            elif t == "function_declaration":
                self.function(n, pkg, None, False)
            elif t == "property_declaration":
                self.visit(n, _Scope(None), "<init>")

    def walk_header(self, n: Node, c: _Cls) -> None:
        """`class C(p: T) : Base(p, make())`: the superclass constructor call and the calls in its arguments run in C's constructor."""
        env = _Scope(None)
        pc = next((x for x in n.children if x.type == "primary_constructor"), None)
        cp = next((x for x in (pc.children if pc is not None else []) if x.type == "class_parameters"), None)
        for p in (cp.children if cp is not None else []):
            if p.type == "class_parameter":
                pn = next((x for x in p.children if x.type == "identifier"), None)
                ty = next((x for x in p.children if x.type in ("user_type", "nullable_type")), None)
                if pn is not None:
                    env.vars[_t(self.src, pn)] = self.resolve_type(ty)
        ds = next((x for x in n.children if x.type == "delegation_specifiers"), None)
        for spec in (ds.children if ds is not None else []):
            ci = next((x for x in spec.children if x.type == "constructor_invocation"), None)
            if ci is None:
                continue
            ut = next((x for x in ci.children if x.type == "user_type"), None)
            base = self.resolve_type(ut) if ut is not None else None
            g = self.ctx.graph
            g.call_sites += 1
            if base in self.ctx.classes and self.ctx.classes[base].kind == "class":
                b = self.ctx.classes[base]
                g.add(CallEdge(self.f.rel, f"{c.name}.<init>", ut.start_point[0] + 1, b.rel, f"{b.name}.<init>", "resolved", b.line, ut.start_point[1]))
            else:
                g.unresolved += 1
            for x in ci.children:
                if x.type == "value_arguments":
                    self.visit(x, env, f"{c.name}.<init>")

    def walk_member(self, m: Node, pkg: str, c: _Cls) -> None:
        t = m.type
        if t == "function_declaration":
            self.function(m, pkg, c, False)
        elif t == "companion_object":
            cb = next((x for x in m.children if x.type == "class_body"), None)
            for x in (cb.children if cb is not None else []):
                if x.type == "function_declaration":
                    self.function(x, pkg, c, True)
                elif x.type in ("property_declaration", "anonymous_initializer"):
                    self.visit(x, _Scope(None), f"{c.name}.<init>")
        elif t in _CLASS_KINDS:
            self.walk_container(_Wrap(None, [m]), pkg, c)
        elif t == "property_declaration":
            self.visit(m, _Scope(None), f"{c.name}.<init>")
        elif t in ("secondary_constructor", "anonymous_initializer"):
            self.visit(m, _Scope(None), f"{c.name}.<init>")

    def function(self, n: Node, pkg: str, cls: _Cls | None, static: bool) -> None:
        src = self.src
        nm = n.child_by_field_name("name")
        if nm is None:
            return
        name = _t(src, nm)
        qual = f"{cls.name}.{name}" if cls is not None else name
        env = _Scope(None)
        enclosing_tparams = self.fun_tparams
        self.fun_tparams = self.type_parameters(n)
        pl = next((x for x in n.children if x.type == "function_value_parameters"), None)
        for p in (pl.children if pl is not None else []):
            if p.type == "parameter":
                pn = next((x for x in p.children if x.type == "identifier"), None)
                ty = next((x for x in p.children if x.type in ("user_type", "nullable_type")), None)
                if pn is not None:
                    env.vars[_t(src, pn)] = self.resolve_type(ty)
                    env.vars["<>" + _t(src, pn)] = ty
                    el = self.elem_from_node(ty)
                    if el:
                        env.vars["[]" + _t(src, pn)] = el
        # an extension function's `this` is its receiver type
        recv = None
        rn = next((x for x in n.children if x.type in ("user_type", "nullable_type") and x.end_byte <= nm.start_byte), None)
        if rn is not None:   # the grammar drops the `.`: a type before the name is the receiver
            recv = self.resolve_type(rn)
        env.vars["this"] = ("this", cls.fqn) if cls is not None and recv is None else (("this", recv) if recv else None)
        body = next((x for x in n.children if x.type == "function_body"), None)
        if body is not None:
            self.visit(body, env, qual)
        self.fun_tparams = enclosing_tparams

    def type_parameters(self, fn: Node) -> dict:
        out: dict[str, str | None] = {}
        tps = next((x for x in fn.children if x.type == "type_parameters"), None)
        for tp in (tps.named_children if tps is not None else []):
            tn = next((x for x in tp.children if x.type == "identifier"), None)
            bound = next((x for x in tp.children if x.type in ("user_type", "nullable_type")), None)
            if tn is not None:
                out[_t(self.src, tn)] = self.type_name(bound)
        return out

    def visit(self, n: Node, env: _Scope, caller: str) -> None:
        t = n.type
        src = self.src
        if t in ("block", "lambda_literal", "for_statement", "when_entry", "catch_block", "if_expression", "while_statement"):
            env = env.child()
        if t == "function_declaration":  # local function: bind, then walk with its own scope
            nm = n.child_by_field_name("name")
            if nm is not None:
                inner = env.child()
                outer_tparams = self.fun_tparams
                self.fun_tparams = {**outer_tparams, **self.type_parameters(n)}
                pl = next((x for x in n.children if x.type == "function_value_parameters"), None)
                for p in (pl.children if pl is not None else []):
                    if p.type == "parameter":
                        pn = next((x for x in p.children if x.type == "identifier"), None)
                        ty = next((x for x in p.children if x.type in ("user_type", "nullable_type")), None)
                        if pn is not None:
                            inner.vars[_t(src, pn)] = self.resolve_type(ty)
                req, tot, var, _ = _params(src, pl)
                env.vars[_t(src, nm)] = ("F", _Fn(_t(src, nm), self.f.rel, nm.start_point[0] + 1, req, tot, var, None, None, self.f))
                body = next((x for x in n.children if x.type == "function_body"), None)
                if body is not None:
                    self.visit(body, inner, caller)
                self.fun_tparams = outer_tparams
            return
        if t == "lambda_literal":
            pl = next((x for x in n.children if x.type == "lambda_parameters"), None)
            for p in (pl.named_children if pl is not None else []):
                pn = p if p.type == "identifier" else next((x for x in p.children if x.type == "identifier"), None)
                if pn is not None:
                    ty = next((x for x in p.children if x.type in ("user_type", "nullable_type")), None) if p.type != "identifier" else None
                    env.vars[_t(src, pn)] = self.resolve_type(ty) if ty is not None else None
            env.vars["it"] = None
            hint = self.ctx.__dict__.get("lambda_hints", {}).get((self.f.rel, n.start_byte))
            if hint is not None:
                if hint[0]:
                    env.vars["this"] = ("this", hint[0])
                if hint[1]:
                    env.vars["it"] = hint[1]
                    # one untyped named parameter takes the same type as `it` would
                    named = [p for p in (pl.named_children if pl is not None else [])]
                    if len(named) == 1 and len(hint) < 3:
                        pn = named[0] if named[0].type == "identifier" else next((x for x in named[0].children if x.type == "identifier"), None)
                        has_type = named[0].type != "identifier" and any(x.type in ("user_type", "nullable_type") for x in named[0].children)
                        if pn is not None and not has_type:
                            env.vars[_t(src, pn)] = hint[1]
                if len(hint) >= 3 and pl is not None:
                    for p, ty in zip(pl.named_children, hint[2]):
                        pn = p if p.type == "identifier" else next((x for x in p.children if x.type == "identifier"), None)
                        if pn is not None and ty:
                            env.vars[_t(src, pn)] = ty
        if t == "property_declaration":
            vd = next((x for x in n.children if x.type == "variable_declaration"), None)
            init = next((x for x in n.children if x.type not in ("variable_declaration", "modifiers", "val", "var", "=", "property_delegate") and x.is_named), None)
            if init is not None:
                self.visit(init, env, caller)
            for acc in n.children:
                if acc.type in ("getter", "setter", "property_delegate") and acc is not init:
                    # accessors and `by` delegates run code too; a setter's parameter is named in its first identifier
                    inner = env.child()
                    if acc.type == "setter":
                        sp = next((x for x in acc.children if x.type == "identifier"), None)
                        if sp is not None:
                            inner.vars[_t(src, sp)] = None
                    self.visit(acc, inner, caller)
            if vd is not None:
                pn = next((x for x in vd.children if x.type == "identifier"), None)
                ty = next((x for x in vd.children if x.type in ("user_type", "nullable_type")), None)
                if pn is not None:
                    env.vars[_t(src, pn)] = self.resolve_type(ty) if ty is not None else (self.type_of(init, env, 0) if init is not None else None)
                    env.vars["<>" + _t(src, pn)] = ty
                    el = self.elem_from_node(ty) if ty is not None else (self.elem_of(init, env, 0) if init is not None else None)
                    if el:
                        env.vars["[]" + _t(src, pn)] = el
                else:
                    for x in vd.children:
                        if x.type == "multi_variable_declaration":
                            pass
            return
        if t == "for_statement":
            kids = n.children
            seen_in = False
            iterable = None
            for x in kids:
                if x.type == "in":
                    seen_in = True
                elif seen_in and iterable is None and x.is_named:
                    iterable = x
            el = self.elem_of(iterable, env, 0) if iterable is not None else None
            for x in kids:
                if x.type == "variable_declaration":
                    pn = next((y for y in x.children if y.type == "identifier"), None)
                    if pn is not None:
                        ty = next((y for y in x.children if y.type in ("user_type", "nullable_type")), None)
                        env.vars[_t(src, pn)] = self.resolve_type(ty) if ty is not None else el
        if t == "catch_block":
            pn = next((x for x in n.children if x.type == "identifier"), None)
            ty = next((x for x in n.children if x.type in ("user_type", "nullable_type")), None)
            if pn is not None:
                env.vars[_t(src, pn)] = self.resolve_type(ty)
        if t == "infix_expression":
            self.infix_call(n, env, caller)
        if t == "when_expression":
            self.visit_when(n, env, caller)
            return
        if t == "if_expression":
            self.visit_if(n, env, caller)
            return
        if t == "call_expression":
            kids = n.children
            if len(kids) == 2 and kids[0].type == "call_expression" and kids[1].type == "annotated_lambda":
                # `f(a) { ... }` parses as call(call(f, (a)), lambda): one call with the lambda as its last argument
                merged = _MergedCall(kids[0], kids[1])
                self.one_call(merged, env, caller)
                self.hint_lambdas(merged, env)
                for c in kids[0].children:
                    self.visit(c, env, caller)
                self.visit(kids[1], env, caller)
                return
            self.one_call(n, env, caller)
            self.hint_lambdas(n, env)
        for c in n.children:
            self.visit(c, env, caller)

    def smart_casts(self, cond: Node | None, env: _Scope) -> dict:
        """`x is Foo` (joined by &&) -> {x: Foo} for a class of this repository."""
        out: dict = {}
        if cond is None:
            return out
        if cond.type == "is_expression":
            kids = cond.children
            if len(kids) >= 3 and kids[0].type == "identifier" and kids[1].type == "is":
                ty = next((x for x in kids if x.type in ("user_type", "nullable_type")), None)
                r = self.resolve_type(ty)
                if r in self.ctx.classes:
                    out[_t(self.src, kids[0])] = r
        elif cond.type == "binary_expression" and any(x.type == "&&" for x in cond.children):
            for x in cond.named_children:
                out.update(self.smart_casts(x, env))
        elif cond.type == "parenthesized_expression" and cond.named_children:
            out.update(self.smart_casts(cond.named_children[0], env))
        return out

    def visit_if(self, n: Node, env: _Scope, caller: str) -> None:
        env = env.child()
        kids = n.children
        close = next((i for i, x in enumerate(kids) if x.type == ")"), None)
        cond = next((x for x in kids[:close] if x.is_named), None) if close is not None else None
        then = next((x for x in kids[close + 1:] if x.is_named), None) if close is not None else None
        casts = self.smart_casts(cond, env)
        for x in kids:
            if x is then and casts:
                inner = env.child()
                inner.vars.update(casts)
                self.visit(x, inner, caller)
            else:
                self.visit(x, env, caller)

    def visit_when(self, n: Node, env: _Scope, caller: str) -> None:
        env = env.child()
        subject = None
        for x in n.children:
            if x.type == "when_subject":
                ids = [y for y in x.children if y.type == "identifier"]
                subject = _t(self.src, ids[0]) if len(ids) == 1 else None
        for x in n.children:
            if x.type != "when_entry":
                self.visit(x, env, caller)
                continue
            tests = [y for y in x.children if y.type == "type_test"]
            inner = env
            conds = [y for y in x.children if y.type in ("type_test", ",")]
            if subject and len(tests) == 1 and len([y for y in x.children if y.type == "type_test"]) == 1:
                kids = tests[0].children
                if kids and kids[0].type == "is":
                    ty = next((y for y in kids if y.type in ("user_type", "nullable_type")), None)
                    r = self.resolve_type(ty)
                    if r in self.ctx.classes:
                        inner = env.child()
                        inner.vars[subject] = r
            self.visit(x, inner, caller)

    def stdlib_hints(self, call: Node, env: _Scope) -> None:
        """Lambdas given to collection functions and scope functions: their element or receiver is known from the receiver."""
        c0 = call.children[0] if call.children else None
        if c0 is not None and c0.type == "identifier" and _t(self.src, c0) == "with" and not env.lookup("with")[0] and self.callee(call, env) is None:
            self.with_hint(call, env)
            return
        if c0 is None or c0.type != "navigation_expression":
            return
        recv, name = self.split_nav(c0)
        if recv is None:
            return
        lams = []
        trailing = next((x for x in call.children if x.type == "annotated_lambda"), None)
        if trailing is not None:
            lam = next((x for x in trailing.children if x.type == "lambda_literal"), None)
            if lam is not None:
                lams.append(lam)
        va = next((x for x in call.children if x.type == "value_arguments"), None)
        for a in (va.named_children if va is not None else []):
            lam = next((x for x in a.children if x.type == "lambda_literal"), None)
            if lam is not None:
                lams.append(lam)
        if not lams:
            return
        hints = self.ctx.__dict__.setdefault("lambda_hints", {})
        if name in _ELEMENT_LAMBDA:
            el = self.elem_of(recv, env, 0)
            if el:
                for lam in lams:
                    hints[self.f.rel, lam.start_byte] = (None, el, [None, el]) if name in _INDEXED else (None, el)
        elif name in _RECEIVER_AS_IT or name in _RECEIVER_AS_THIS:
            rt = self.type_of(recv, env, 0)
            if rt in self.ctx.classes:
                for lam in lams:
                    hints[self.f.rel, lam.start_byte] = (rt, None) if name in _RECEIVER_AS_THIS else (None, rt)

    def with_hint(self, call: Node, env: _Scope) -> None:
        """`with(x) { ... }`: inside the lambda, `this` is x."""
        va = next((x for x in call.children if x.type == "value_arguments"), None)
        first = va.named_children[0] if va is not None and va.named_children else None
        trailing = next((x for x in call.children if x.type == "annotated_lambda"), None)
        lam = next((x for x in trailing.children if x.type == "lambda_literal"), None) if trailing is not None else None
        if first is None or lam is None or not first.named_children:
            return
        rt = self.type_of(first.named_children[-1], env, 0)
        if rt in self.ctx.classes:
            self.ctx.__dict__.setdefault("lambda_hints", {})[self.f.rel, lam.start_byte] = (rt, None)

    def infix_call(self, n: Node, env: _Scope, caller: str) -> None:
        """`a join b` calls join on a, when a's class is known and declares it."""
        kids = n.named_children
        if len(kids) != 3 or kids[1].type != "identifier":
            return
        g = self.ctx.graph
        g.call_sites += 1
        rt = self.type_of(kids[0], env, 0)
        name = _t(self.src, kids[1])
        tgt = None
        if rt in self.ctx.classes:
            methods = self.find_methods(rt, name)
            tgt = self.fit_methods(methods, 1) if methods else self.imported_ext(rt, name, 1)
        if tgt is None:
            g.unresolved += 1
            return
        owner = self.ctx.classes.get(tgt.owner) if tgt.owner else None
        g.add(CallEdge(self.f.rel, caller, kids[1].start_point[0] + 1, tgt.rel, f"{owner.name}.{tgt.name}" if owner else tgt.name,
                       "inferred" if tgt.inferred else "resolved", tgt.line, kids[1].start_point[1]))
        if tgt.overridable and tgt.owner and rt in self.ctx.classes:
            self._add_override_edges(rt, kids[1], caller, tgt, self.receiver_type_args(kids[0], env, rt))

    def hint_lambdas(self, call: Node, env: _Scope) -> None:
        """A lambda passed for a parameter typed `T.() -> R` sees T as `this`; for `(T) -> R` its `it` is T."""
        self.stdlib_hints(call, env)
        tgt = self.callee(call, env)
        if tgt is None or not tgt.ptypes:
            return
        hints = self.ctx.__dict__.setdefault("lambda_hints", {})
        va = next((x for x in call.children if x.type == "value_arguments"), None)
        positional = [a for a in (va.named_children if va is not None else []) if a.type == "value_argument"]
        lambdas = []
        for i, a in enumerate(positional):
            lam = next((x for x in a.children if x.type == "lambda_literal"), None)
            if lam is not None and i < len(tgt.ptypes):
                lambdas.append((lam, tgt.ptypes[i]))
        trailing = next((x for x in call.children if x.type == "annotated_lambda"), None)
        if trailing is not None:
            lam = next((x for x in trailing.children if x.type == "lambda_literal"), None)
            if lam is not None:
                lambdas.append((lam, tgt.ptypes[-1]))
        owner = self.ctx.classes.get(tgt.owner) if tgt.owner else None
        chain = self.chain_for(owner) if owner else []
        w = _Walker(self.ctx, tgt.file)
        for lam, pty in lambdas:
            if pty is None or pty.type != "function_type":
                continue
            recv = None
            kids = pty.children
            if len(kids) > 2 and kids[0].type == "user_type" and kids[1].type == ".":
                recv = w.resolve_type(kids[0], tgt.file, chain, tgt.file.pkg)
            fp = next((x for x in kids if x.type == "function_type_parameters"), None)
            single = [x for x in (fp.named_children if fp is not None else []) if x.type in ("user_type", "nullable_type")]
            it_ty = w.resolve_type(single[0], tgt.file, chain, tgt.file.pkg) if len(single) == 1 and recv is None else None
            hints[self.f.rel, lam.start_byte] = (recv, it_ty)

    # ---------- typing ----------
    def type_of(self, e: Node | None, env: _Scope, depth: int = 0) -> str | None:
        if e is None or depth > 5:
            return None
        t = e.type
        src = self.src
        if t in ("parenthesized_expression",):
            return self.type_of(e.named_children[0] if e.named_children else None, env, depth + 1)
        if t == "postfix_expression" or t == "non_null_expression":
            return self.type_of(e.named_children[0] if e.named_children else None, env, depth + 1)
        if t == "this_expression":
            found, v = env.lookup("this")
            return v[1] if found and v else None
        if t == "unary_expression" and e.children and e.children[0].type == "!" :
            # the grammar reads `!a.f()` as `(!a).f()`: the receiver of f is still a
            return self.type_of(e.child_by_field_name("argument"), env, depth + 1)
        if t == "unary_expression" and any(x.type == "!!" for x in e.children):
            return self.type_of(e.named_children[0] if e.named_children else None, env, depth + 1)
        if t == "index_expression":
            receiver = e.named_children[0] if e.named_children else None
            rt = self.type_of(receiver, env, depth + 1)
            if rt in self.ctx.classes:   # a repository class: its own `get` says what indexing returns
                get = self.fit_methods(self.find_methods(rt, "get") or [], len(e.named_children) - 1)
                if get is None or get.ret is None:
                    return None
                owner = self.ctx.classes.get(get.owner) if get.owner else None
                return _Walker(self.ctx, get.file).resolve_type(
                    get.ret, get.file, self.chain_for(owner) if owner else [], get.file.pkg)
            return self.elem_of(receiver, env, depth + 1)
        if t == "as_expression":
            ty = next((x for x in e.children if x.type in ("user_type", "nullable_type")), None)
            r = self.resolve_type(ty)
            return r if r in self.ctx.classes else None
        if t == "elvis_expression" or (t == "binary_expression" and any(x.type == "?:" for x in e.children)):
            kids = [x for x in e.named_children]
            for k in kids:
                r = self.type_of(k, env, depth + 1)
                if r:
                    return r
            return None
        if t == "identifier":
            n = _t(src, e)
            found, v = env.lookup(n)
            if found:
                return v if isinstance(v, str) else None
            for c in reversed(self.chain):
                r = self.prop_type(c.fqn, n)
                if r:
                    return r
                if n in c.props or self.unknown_base(c):
                    return None
            f_this, tv = env.lookup("this")
            if f_this and tv and tv[1] in self.ctx.classes and not (self.chain and tv[1] == self.chain[-1].fqn):
                r = self.prop_type(tv[1], n)   # implicit receiver of an extension function or receiver lambda
                if r:
                    return r
            full = (self.pkg + "." if self.pkg else "") + n
            if full in self.ctx.props_top:
                ty, init, pf = self.ctx.props_top[full]
                w = _Walker(self.ctx, pf)
                return w.resolve_type(ty, pf, [], pf.pkg) if ty is not None else None
            return None
        if t == "navigation_expression":
            recv, name = self.split_nav(e)
            if recv is None:
                return None
            rt = self.type_of(recv, env, depth + 1)
            if rt not in self.ctx.classes:
                return None
            c = self.ctx.classes[rt]
            given = self.type_argument(recv, c, c.props[name][0], env) if name in c.props else None
            return given or self.prop_type(rt, name)
        if t == "call_expression":
            callee = e.children[0] if e.children else None
            if callee is not None and callee.type == "identifier":
                nm = _t(src, callee)
                if not env.lookup(nm)[0]:
                    cls = self.resolve_name(nm, self.f, self.chain, self.pkg)
                    if cls is not None:
                        return cls
            tgt = self.callee(e, env, depth + 1)
            if tgt is None and callee is not None and callee.type == "navigation_expression":
                recv, name = self.split_nav(callee)
                if recv is not None and name in _RETURNS_ELEMENT and name not in self.ctx.exts \
                        and self.type_of(recv, env, depth + 1) not in self.ctx.classes:
                    return self.elem_of(recv, env, depth + 1)
            if tgt is not None and tgt.ret is not None:
                owner = self.ctx.classes.get(tgt.owner) if tgt.owner else None
                if callee is not None and callee.type == "navigation_expression":
                    given = self.type_argument(self.split_nav(callee)[0], owner, tgt.ret, env)
                    if given:
                        return given
                w = _Walker(self.ctx, tgt.file)
                chain = self.chain_for(owner) if owner else []
                return w.resolve_type(tgt.ret, tgt.file, chain, tgt.file.pkg)
        return None

    def declared_type(self, e: Node, env: _Scope):
        """(type node, its file) that a name, or a property of a typed value, is declared with."""
        if e.type == "identifier":
            name = _t(self.src, e)
            scope = env
            while scope is not None:
                if name in scope.vars:   # the scope that binds the name: a shadowing one hides an outer type
                    node = scope.vars.get("<>" + name)
                    return (node, self.f) if node is not None else None
                scope = scope.parent
            for c in reversed(self.chain):
                if name in c.props:
                    return (c.props[name][0], c.file) if c.props[name][0] is not None else None
        elif e.type == "navigation_expression":
            recv, name = self.split_nav(e)
            rt = self.type_of(recv, env, 1) if recv is not None else None
            c = self.ctx.classes.get(rt) if rt else None
            if c is not None and name in c.props and c.props[name][0] is not None:
                return c.props[name][0], c.file
        return None

    def type_argument(self, recv: Node, owner: _Cls | None, member: Node | None, env: _Scope) -> str | None:
        """When a member of generic `owner` is declared as one of its type parameters, the class that `recv`'s
        declared type passes for it: `val b: Box<T>` gives `T` for `b.value` when `value: A` and `Box<A>`."""
        while member is not None and member.type == "nullable_type":
            member = member.named_children[0] if member.named_children else None
        if owner is None or member is None:
            return None
        name = _Walker(self.ctx, owner.file).type_name(member)
        declared = self.declared_type(recv, env) if name in owner.torder else None
        if declared is None:
            return None
        node, f = declared
        while node is not None and node.type == "nullable_type":
            node = node.named_children[0] if node.named_children else None
        args = next((x for x in node.children if x.type == "type_arguments"), None) if node is not None else None
        if args is None or len(args.named_children) != len(owner.torder):
            return None
        arg = args.named_children[owner.torder.index(name)]
        if arg.type == "type_projection":
            arg = next((x for x in arg.named_children if x.type in ("user_type", "nullable_type")), None)
        w = _Walker(self.ctx, f)
        w.fun_tparams = self.fun_tparams
        found = w.resolve_type(arg, f, self.chain, f.pkg) if arg is not None else None
        return found if found in self.ctx.classes else None

    def elem_from_node(self, node: Node | None, f=None, chain=None, pkg=None) -> str | None:
        """`List<Option>` (also nullable) -> the resolved element class, when it is a class of this repository."""
        while node is not None and node.type == "nullable_type":
            node = node.named_children[0] if node.named_children else None
        if node is None or node.type != "user_type":
            return None
        ids = [x for x in node.children if x.type == "identifier"]
        if not ids or _t(self.src, ids[-1]) not in _COLLECTIONS:
            return None
        ta = next((x for x in node.children if x.type == "type_arguments"), None)
        if ta is None or len(ta.named_children) != 1:
            return None
        arg = ta.named_children[0]
        if arg.type == "type_projection":
            arg = next((x for x in arg.named_children if x.type in ("user_type", "nullable_type")), None)
        r = self.resolve_type(arg, f, chain, pkg)
        return r if r in self.ctx.classes else None

    def prop_elem(self, cfqn: str, name: str, depth: int = 0) -> str | None:
        c = self.ctx.classes.get(cfqn)
        if c is None or depth > 5:
            return None
        if name in c.props:
            ty, init = c.props[name]
            w = _Walker(self.ctx, c.file)
            chain = self.chain_for(c)
            if ty is not None:
                return w.elem_from_node(ty, c.file, chain, c.pkg)
            return None
        for b in self.bases_of(c):
            r = self.prop_elem(b, name, depth + 1)
            if r:
                return r
        return None

    def elem_of(self, e: Node | None, env: _Scope, depth: int = 0) -> str | None:
        """The element class of a collection-valued expression, or None when unknown."""
        if e is None or depth > 6:
            return None
        t = e.type
        src = self.src
        if t in ("parenthesized_expression", "postfix_expression", "non_null_expression"):
            return self.elem_of(e.named_children[0] if e.named_children else None, env, depth + 1)
        if t == "identifier":
            n = _t(src, e)
            found, v = env.lookup("[]" + n)
            if found:
                return v
            if env.lookup(n)[0]:
                return None
            for c in reversed(self.chain):
                r = self.prop_elem(c.fqn, n)
                if r:
                    return r
                if n in c.props or self.unknown_base(c):
                    return None
            return None
        if t == "navigation_expression":
            recv, name = self.split_nav(e)
            if recv is None:
                return None
            rt = self.type_of(recv, env, depth + 1)
            return self.prop_elem(rt, name) if rt in self.ctx.classes else None
        if t == "call_expression":
            c0 = e.children[0] if e.children else None
            if c0 is not None and c0.type == "navigation_expression":
                recv, name = self.split_nav(c0)
                if name in _KEEP_ELEMENTS and recv is not None and not self.ctx.exts.get(name):
                    return self.elem_of(recv, env, depth + 1)
            tgt = self.callee(e, env, depth + 1)
            if tgt is not None and tgt.ret is not None:
                owner = self.ctx.classes.get(tgt.owner) if tgt.owner else None
                w = _Walker(self.ctx, tgt.file)
                return w.elem_from_node(tgt.ret, tgt.file, self.chain_for(owner) if owner else [], tgt.file.pkg)
        return None

    def split_nav(self, nav: Node):
        kids = [c for c in nav.children if c.type not in (".", "?.", "::")]
        if len(kids) < 2:
            return None, None
        last = kids[-1]
        if last.type == "navigation_suffix":
            last = last.named_children[-1] if last.named_children else None
        if last is None:
            return None, None
        return kids[0], _t(self.src, last)

    # ---------- calls ----------
    def callee(self, call: Node, env: _Scope, depth: int = 0):
        src = self.src
        c0 = call.children[0] if call.children else None
        if c0 is not None and c0.type == "unary_expression" and _t(src, c0).lstrip().startswith("!") and c0.named_children \
                and c0.named_children[-1].type == "identifier":
            c0 = c0.named_children[-1]  # the grammar reads `!f(x)` as `(!f)(x)`: the callee is still `f`
        nargs = _arg_count(call)
        if c0 is None:
            return None
        if c0.type == "identifier":
            name = _t(src, c0)
            found, v = env.lookup(name)
            if found:
                if isinstance(v, tuple) and v[0] == "F":
                    return _fit([v[1]], nargs)
                return None
            found_this, tv = env.lookup("this")
            if found_this and tv and tv[1] in self.ctx.classes and (not self.chain or tv[1] != self.chain[-1].fqn):
                m = self.find_methods(tv[1], name) + self.find_methods(tv[1], name, True)
                if m:
                    return self.fit_methods(m, nargs)
                ext = self.implicit_ext(tv[1], name, nargs)
                if ext is not None:
                    return ext
                if self.unknown_base(self.ctx.classes[tv[1]]):
                    return None
            for c in reversed(self.chain):
                m = self.find_methods(c.fqn, name) + self.find_methods(c.fqn, name, True)
                if m:
                    return self.fit_methods(m, nargs)
                ext = self.implicit_ext(c.fqn, name, nargs)
                if ext is not None:
                    return ext
                if self.unknown_base(c):
                    return None
            full = (self.pkg + "." if self.pkg else "") + name
            cands = self._visible(self.ctx.top.get(full))
            if not cands and name in self.f.imports:
                imp = self.f.imports[name]
                cands = self._visible(self.ctx.top.get(imp))
                if not cands and "." in imp:
                    owner_fq, _, member = imp.rpartition(".")
                    if owner_fq in self.ctx.classes:
                        cands = self.find_methods(owner_fq, member, True)
            if not cands:
                for w in self.f.wildcards:
                    cands = self._visible(self.ctx.top.get(f"{w}.{name}"))
                    if cands:
                        break
            return _fit(cands, nargs) if cands else None
        if c0.type == "navigation_expression":
            recv, name = self.split_nav(c0)
            if recv is None:
                return None
            while recv.type == "unary_expression" and recv.children and recv.children[0].type == "!" and recv.child_by_field_name("argument") is not None:
                recv = recv.child_by_field_name("argument")   # `!a.f()` is read by the grammar as `(!a).f()`
            if recv.type == "super_expression" and self.chain:
                qual = next((x for x in recv.children if x.type == "user_type"), None)   # super<Base>.m()
                want = self.resolve_type(qual) if qual is not None else None
                for b in self.bases_of(self.chain[-1]):
                    if want is not None and b != want:
                        continue
                    m = self.find_methods(b, name)
                    if m:
                        return self.fit_methods(m, nargs)
                return None
            # Class.member() / object.member()
            if recv.type == "identifier" and not env.lookup(_t(src, recv))[0] and not any(_t(src, recv) in c.props for c in self.chain):
                cfq = self.resolve_name(_t(src, recv), self.f, self.chain, self.pkg)
                if cfq is not None:
                    m = self.find_methods(cfq, name, True)
                    return self.fit_methods(m, nargs) if m else None
            rt = self.type_of(recv, env, depth + 1)
            if rt is None or rt not in self.ctx.classes:
                return self.lib_ext_fallback(name, nargs) if rt is None else None
            m = self.find_methods(rt, name)
            if m:
                return self.fit_methods(m, nargs)
            ext = self._visible([e for e in self.ctx.exts.get(name, []) if self.ext_applies(e, rt)])
            return _fit(ext, nargs) if ext else None
        return None

    def lib_ext_fallback(self, name: str, nargs: int):
        """Receiver of unknown type, and the only function of that name is an extension on a library type: that function."""
        if name in _STDLIB_NAMES:
            return None   # the library has its own `name`: which one runs depends on the receiver
        cands = [e for e in self.ctx.exts.get(name, []) if e.ext_recv is not None and len(_t(e.file.src, e.ext_recv).split("<")[0].split(".")[-1]) > 2
                 and _Walker(self.ctx, e.file).resolve_type(e.ext_recv, e.file, [], e.file.pkg) is None]
        if len(cands) != len(self.ctx.exts.get(name, [])) or not cands:
            return None
        names = self.ctx.__dict__.get("all_member_names")
        if names is None:
            names = self.ctx.all_member_names = {n for c in self.ctx.classes.values() for n in list(c.methods) + list(c.statics)}
        if name in names:
            return None
        r = _fit(cands, nargs)
        if r is None:
            return None
        import dataclasses
        return dataclasses.replace(r, inferred=True)

    def _visible(self, fns):
        """Top-level functions the current file can call: a `private` one is visible only inside its own file."""
        return [m for m in fns if not m.private or m.rel == self.f.rel] if fns else fns

    def implicit_ext(self, rt: str, name: str, nargs: int):
        """A bare call `name(...)` whose implicit receiver is of type `rt` and names an extension function on it."""
        ext = self._visible([e for e in self.ctx.exts.get(name, []) if self.ext_applies(e, rt)])
        return _fit(ext, nargs) if ext else None

    def imported_ext(self, rt: str, name: str, nargs: int):
        """An extension this file can name: from its own package, an import or a wildcard import."""
        ext = self._visible([e for e in self.ctx.exts.get(name, []) if self.ext_applies(e, rt)
                             and (e.file.pkg == self.pkg or e.file.pkg in self.f.wildcards
                                  or self.f.imports.get(name) == ".".join(filter(None, (e.file.pkg, name))))])
        return _fit(ext, nargs) if ext else None

    def ext_applies(self, e: _Fn, rt: str) -> bool:
        w = _Walker(self.ctx, e.file)
        r = w.resolve_type(e.ext_recv, e.file, [], e.file.pkg)
        return r == rt or (r is not None and r in self.all_bases(rt))

    def all_bases(self, fqn: str, depth: int = 0) -> set:
        out: set = set()
        if depth > 6 or fqn not in self.ctx.classes:
            return out
        for b in self.bases_of(self.ctx.classes[fqn]):
            out.add(b)
            out |= self.all_bases(b, depth + 1)
        return out

    def fn_sig(self, fn: _Fn) -> tuple:
        if fn.sig is not None:
            return fn.sig
        f = fn.file
        if f is None:
            fn.sig = ()
            return fn.sig
        owner = self.ctx.classes.get(fn.owner) if fn.owner else None
        chain = self.chain_for(owner) if owner is not None else []
        w = _Walker(self.ctx, f)
        mtparams = {p: f"@m{i}" for i, p in enumerate(fn.mtparams)}
        fn.sig = tuple(w.type_identity(ty, f, chain, mtparams) for ty in fn.ptypes)
        return fn.sig

    def base_types(self, c: _Cls) -> list[tuple[str, list[str]]]:
        """Direct bases of c with their type arguments normalized in c's declaration context."""
        cache = self.ctx.__dict__.setdefault("base_types_cache", {})
        if c.fqn in cache:
            return cache[c.fqn]
        cache[c.fqn] = []
        out: list[tuple[str, list[str]]] = []
        chain = self.chain_for(c)
        w = _Walker(self.ctx, c.file)
        for node, f in c.bases:
            b, args = _split_type_identity(w.type_identity(node, f, chain))
            if not b or b not in self.ctx.classes or b == c.fqn:
                continue
            out.append((b, args))
        cache[c.fqn] = out
        return out

    def supertype_subst(self, base: str, desc: str) -> dict[str, str] | None:
        """Map base's class type parameters to their identities at desc, or None when base is not an ancestor."""
        cache = self.ctx.__dict__.setdefault("supertype_subst_cache", {})
        key = (base, desc)
        if key in cache:
            return cache[key]
        result = None
        if base == desc:
            result = {}
        elif base in self.ctx.classes and desc in self.ctx.classes:
            dc = self.ctx.classes[desc]
            ident = {_tparam_marker(dc.fqn, p): _tparam_marker(dc.fqn, p) for p in dc.torder}
            stack = [(desc, ident, 0)]
            seen: set[tuple] = set()
            while stack:
                cur, mapping, depth = stack.pop()
                if cur == base:
                    result = mapping
                    break
                if depth >= 6:
                    continue
                c = self.ctx.classes.get(cur)
                if c is None:
                    continue
                for b, args in self.base_types(c):
                    bc = self.ctx.classes.get(b)
                    if bc is None:
                        continue
                    bmap = {}
                    for i, p in enumerate(bc.torder):
                        arg = args[i] if i < len(args) else _tparam_marker(b, p)
                        bmap[_tparam_marker(b, p)] = _subst_type(arg, mapping)
                    state = (b, tuple(sorted(bmap.items())))
                    if state in seen:
                        continue
                    seen.add(state)
                    stack.append((b, bmap, depth + 1))
        cache[key] = result
        return result

    def overrides_match(self, base_fn: _Fn, override_fn: _Fn) -> bool:
        if base_fn.name != override_fn.name or not base_fn.owner or not override_fn.owner:
            return False
        base_sig = self.fn_sig(base_fn)
        if base_fn.owner == override_fn.owner:
            return base_sig == self.fn_sig(override_fn)
        subst = self.supertype_subst(base_fn.owner, override_fn.owner)
        if subst is None:
            return False
        return tuple(_subst_type(t, subst) for t in base_sig) == self.fn_sig(override_fn)

    def fit_methods(self, fns: list[_Fn], n: int):
        """_fit, with an override inheriting its base's defaults and hiding only the same-signature declaration
        it overrides. Different overload signatures stay ambiguous when the call cannot pick between them."""
        bases_cache: dict[str, set] = {}

        def ancestors(owner: str) -> set:
            if owner not in bases_cache:
                bases_cache[owner] = self.all_bases(owner)
            return bases_cache[owner]

        def overridden(m: _Fn) -> _Fn | None:
            if not m.is_override or not m.owner:
                return None
            near = None
            for b in fns:
                if b is m or b.name != m.name or not b.owner or not b.overridable:
                    continue
                if b.owner == m.owner or b.owner not in ancestors(m.owner):
                    continue
                if not self.overrides_match(b, m):
                    continue
                if near is None or near.owner in ancestors(b.owner):
                    near = b
            return near

        arity: dict[int, tuple[int, int, bool]] = {}

        def effective(m: _Fn) -> tuple[int, int, bool]:
            key = id(m)
            if key not in arity:
                arity[key] = (m.required, m.total, m.vararg)
                b = overridden(m)
                if b is not None:
                    arity[key] = effective(b)
            return arity[key]

        def fits(m: _Fn) -> bool:
            req, tot, var = effective(m)
            return (req <= n <= tot) or (var and n >= req)

        ok = [m for m in fns if fits(m)]
        if len(ok) > 1:
            overrides = [m for m in ok if m.is_override and m.owner]
            if overrides:
                kept = []
                for m in ok:
                    shadowed = any(
                        o is not m and o.owner and m.owner and o.owner != m.owner and m.overridable
                        and m.owner in ancestors(o.owner) and self.overrides_match(m, o)
                        for o in overrides
                    )
                    if not shadowed:
                        kept.append(m)
                ok = kept
        keys = {(m.owner, m.name, m.required, m.total, m.vararg, m.rel, m.line) for m in ok}
        return ok[0] if len(keys) == 1 else None

    def subclass_map(self) -> dict[str, list[str]]:
        m = self.ctx.__dict__.get("subclass_map")
        if m is None:
            m = {}
            for fqn, c in self.ctx.classes.items():
                if fqn.endswith("#dup"):
                    continue
                for b in self.bases_of(c):
                    if b in self.ctx.classes:
                        m.setdefault(b, []).append(fqn)
            self.ctx.__dict__["subclass_map"] = m
        return m

    def receiver_type_args(self, e: Node | None, env: "_Scope", expected: str | None = None) -> list[str] | None:
        """Normalized type arguments of the receiver's declared type, when it has an explicit generic type."""
        if e is None:
            return None
        while e.type in ("parenthesized_expression", "non_null_expression", "postfix_expression"):
            e = e.named_children[0] if e.named_children else None
            if e is None:
                return None
        node = f = chain = None
        if e.type == "identifier":
            name = _t(self.src, e)
            scope = env
            found = False
            while scope is not None:
                if name in scope.vars:
                    found = True
                    node = scope.vars.get("<>" + name)
                    f, chain = self.f, self.chain
                    break
                scope = scope.parent
            if not found:
                for c in reversed(self.chain):
                    if name in c.props:
                        node = c.props[name][0]
                        f, chain = c.file, self.chain_for(c)
                        break
        elif e.type == "navigation_expression":
            recv, name = self.split_nav(e)
            rt = self.type_of(recv, env, 1) if recv is not None else None
            c = self.ctx.classes.get(rt) if rt else None
            if c is not None and name in c.props:
                node = c.props[name][0]
                f, chain = c.file, self.chain_for(c)
        if node is None or f is None:
            return None
        while node is not None and node.type == "nullable_type":
            node = node.named_children[0] if node.named_children else None
        if node is None or node.type != "user_type":
            return None
        ta = next((x for x in node.children if x.type == "type_arguments"), None)
        if ta is None:
            return None
        w = _Walker(self.ctx, f)
        mtparams = {p: f"@m{i}" for i, p in enumerate(self.fun_tparams)}
        base, args = _split_type_identity(w.type_identity(node, f, chain or [], mtparams))
        if expected is not None and base != expected:
            return None
        return args or None

    def is_subtype(self, sub: str, sup: str) -> bool | None:
        if sub == sup:
            return True
        sub_base, _ = _split_type_identity(sub)
        sup_base, _ = _split_type_identity(sup)
        if sub_base == sup_base:
            return None   # same generic class with different arguments: relation not resolved here
        if sub_base in self.ctx.classes and sup_base in self.ctx.classes:
            return sup_base in self.all_bases(sub_base)
        return None

    def specialization_matches(self, base: str, desc: str, recv_args: list[str] | None) -> bool:
        """False when a descendant specializes a receiver's generic base class with incompatible arguments."""
        if not recv_args:
            return True
        bc = self.ctx.classes.get(base)
        if bc is None or len(recv_args) != len(bc.torder):
            return True
        subst = self.supertype_subst(base, desc)
        if subst is None:
            return True
        for i, p in enumerate(bc.torder):
            recv_var, recv_type = _parse_projection(recv_args[i])
            desc_var, desc_type = _parse_projection(subst.get(_tparam_marker(base, p), _tparam_marker(base, p)))
            if desc_var or _is_unknown_type(recv_type) or _is_unknown_type(desc_type):
                continue  # generic, projected or unknown type: cannot rule this specialization out
            if recv_var == "out":
                if self.is_subtype(desc_type, recv_type) is False:
                    return False
                continue
            if recv_var == "in":
                if self.is_subtype(recv_type, desc_type) is False:
                    return False
                continue
            variance = bc.tvariance.get(p, "")
            if variance == "out":
                if self.is_subtype(desc_type, recv_type) is False:
                    return False
                continue
            if variance == "in":
                if self.is_subtype(recv_type, desc_type) is False:
                    return False
                continue
            if recv_type != desc_type:
                return False
        return True

    def overrides_of(self, base: str, tgt: _Fn, recv_args: list[str] | None = None) -> list[_Fn]:
        c = self.ctx.classes.get(base)
        if c is None or c.ambiguous:
            return []
        smap = self.subclass_map()
        out: list[_Fn] = []
        seen: set[str] = set()
        stack = list(smap.get(base, ()))
        while stack:
            cfqn = stack.pop()
            if cfqn in seen:
                continue
            seen.add(cfqn)
            child = self.ctx.classes.get(cfqn)
            if child is None or child.ambiguous:
                continue
            cands = [m for m in child.methods.get(tgt.name, []) if m.is_override and self.overrides_match(tgt, m)]
            keys = {(m.owner, m.rel, m.line) for m in cands}
            hit = cands[0] if len(keys) == 1 else None
            if hit is not None:
                if self.specialization_matches(base, cfqn, recv_args):
                    out.append(hit)
                if hit.is_final:
                    continue
            stack.extend(smap.get(cfqn, ()))
        return out

    def _dispatch_base(self, call: Node, env: "_Scope", tgt: _Fn, nargs: int) -> tuple[str, list[str] | None] | None:
        """The static receiver class whose subclasses may override `tgt` at this call site (plus its explicit
        generic arguments), or None for a call that cannot dispatch virtually (super, static/object member,
        extension, final/private method)."""
        if not tgt.overridable or not tgt.owner:
            return None
        src = self.src
        c0 = call.children[0] if call.children else None
        if c0 is None:
            return None
        if c0.type == "navigation_expression":
            recv, name = self.split_nav(c0)
            if recv is None or name != tgt.name:
                return None
            while recv.type == "unary_expression" and recv.children and recv.children[0].type == "!" and recv.child_by_field_name("argument") is not None:
                recv = recv.child_by_field_name("argument")
            if recv.type == "super_expression":
                return None
            if recv.type == "identifier" and not env.lookup(_t(src, recv))[0] and not any(_t(src, recv) in c.props for c in self.chain):
                if self.resolve_name(_t(src, recv), self.f, self.chain, self.pkg) is not None:
                    return None  # Class.member() / object.member() is static
            rt = self.type_of(recv, env, 1)
            if rt is not None and rt in self.ctx.classes and (rt == tgt.owner or tgt.owner in self.all_bases(rt)):
                return rt, self.receiver_type_args(recv, env, rt)
            return None
        if c0.type == "identifier":
            name = _t(src, c0)
            if env.lookup(name)[0]:
                return None
            found_this, tv = env.lookup("this")
            if found_this and tv and tv[1] in self.ctx.classes and (not self.chain or tv[1] != self.chain[-1].fqn):
                m = self.find_methods(tv[1], name) + self.find_methods(tv[1], name, True)
                if m:
                    return (tv[1], None) if self.fit_methods(m, nargs) is tgt else None
            for c in reversed(self.chain):
                m = self.find_methods(c.fqn, name) + self.find_methods(c.fqn, name, True)
                if m:
                    return (c.fqn, None) if self.fit_methods(m, nargs) is tgt else None
                if self.implicit_ext(c.fqn, name, nargs) is not None or self.unknown_base(c):
                    return None
        return None

    def _add_override_edges(self, base: str, name_n: Node, caller: str, tgt: _Fn,
                            recv_args: list[str] | None = None) -> None:
        for ov in self.overrides_of(base, tgt, recv_args):
            if ov is tgt:
                continue
            owner = self.ctx.classes.get(ov.owner) if ov.owner else None
            qual = f"{owner.name}.{ov.name}" if owner else ov.name
            self.ctx.graph.add(CallEdge(self.f.rel, caller, name_n.start_point[0] + 1, ov.rel, qual, "inferred",
                                        ov.line, name_n.start_point[1]))

    def one_call(self, call: Node, env: _Scope, caller: str) -> None:
        g = self.ctx.graph
        g.call_sites += 1
        src = self.src
        c0 = call.children[0] if call.children else None
        if c0 is None:
            return
        # constructor call: Foo(...) naming a class
        if c0.type == "identifier":
            name = _t(src, c0)
            if not env.lookup(name)[0]:
                cfq = self.resolve_name(name, self.f, self.chain, self.pkg)
                full_fn = (self.pkg + "." if self.pkg else "") + name
                shadow = any(self.find_methods(c.fqn, name) for c in self.chain) or bool(self.ctx.top.get(full_fn)) or bool(self.ctx.top.get(self.f.imports.get(name, "")))
                if shadow and cfq is not None:
                    g.unresolved += 1
                    return
                if cfq is not None and not shadow:
                    c = self.ctx.classes[cfq]
                    if c.kind in ("class",):
                        va = next((x for x in call.children if x.type == "value_arguments"), None)
                        n = (len(va.named_children) if va is not None else 0) + (1 if any(x.type == "annotated_lambda" for x in call.children) else 0)
                        cands = []
                        if not c.secondary or c.ctor_total or True:
                            cands.append((c.ctor_required, c.ctor_total, False, c.ctor_line or c.line))
                        cands += [(r, t_, v, ln) for r, t_, v, ln in c.secondary]
                        ok = [x for x in cands if (x[0] <= n <= x[1]) or (x[2] and n >= x[0])]
                        if not ok:
                            g.unresolved += 1
                            return
                        # Several constructors fit the argument count: the class is certain, the overload is not.
                        g.add(CallEdge(self.f.rel, caller, c0.start_point[0] + 1, c.rel, f"{c.name}.<init>", "resolved" if len(ok) == 1 else "inferred", ok[0][3] if len(ok) == 1 else c.line, c0.start_point[1]))
                        return
        if c0.type == "navigation_expression":
            qn = _qname(src, c0)
            first = qn.split(".")[0]
            if qn.replace("?", "").count(".") >= 1 and not env.lookup(first)[0]:
                cfq = self.resolve_name(qn, self.f, self.chain, self.pkg)
                if cfq is not None and self.ctx.classes[cfq].kind == "class":
                    c = self.ctx.classes[cfq]
                    va = next((x for x in call.children if x.type == "value_arguments"), None)
                    n_ = (len(va.named_children) if va is not None else 0) + (1 if any(x.type == "annotated_lambda" for x in call.children) else 0)
                    cands = [(c.ctor_required, c.ctor_total, False, c.ctor_line or c.line)] + [(r, t_, v, ln) for r, t_, v, ln in c.secondary]
                    ok = [x for x in cands if (x[0] <= n_ <= x[1]) or (x[2] and n_ >= x[0])]
                    kids = [x for x in c0.children if x.type not in (".", "?.", "::")]
                    last = kids[-1].named_children[-1] if kids and kids[-1].type == "navigation_suffix" and kids[-1].named_children else kids[-1]
                    if ok:
                        g.add(CallEdge(self.f.rel, caller, last.start_point[0] + 1, c.rel, f"{c.name}.<init>", "resolved" if len(ok) == 1 else "inferred", ok[0][3] if len(ok) == 1 else c.line, last.start_point[1]))
                    else:
                        g.unresolved += 1
                    return
        tgt = self.callee(call, env)
        if tgt is None:
            g.unresolved += 1
            return
        if c0.type == "identifier":
            name_n = c0
        else:
            kids = [c for c in c0.children if c.type not in (".", "?.", "::")]
            last = kids[-1] if kids else None
            if last is not None and last.type == "navigation_suffix":
                last = last.named_children[-1] if last.named_children else None
            name_n = last
        if name_n is None:
            g.unresolved += 1
            return
        owner = self.ctx.classes.get(tgt.owner) if tgt.owner else None
        qual = f"{owner.name}.{tgt.name}" if owner else tgt.name
        g.add(CallEdge(self.f.rel, caller, name_n.start_point[0] + 1, tgt.rel, qual, "inferred" if tgt.inferred else "resolved", tgt.line, name_n.start_point[1]))
        nargs = _arg_count(call)
        dispatch = self._dispatch_base(call, env, tgt, nargs)
        if dispatch is not None:
            base, recv_args = dispatch
            self._add_override_edges(base, name_n, caller, tgt, recv_args)


# A class, interface or object named in a type (parameter, return, property, type argument, bound, `is` / `as`, an
# annotation) or as the receiver of `Foo.member`, `Foo::member`, `Foo::class` is a type_ref; a supertype is inherits.
# `::f`, `Foo::f` and `this::f` name a function and are value_ref when exactly one function of that name fits. A
# constructor call `Foo(...)` is already a call edge and gives no reference. Names resolve as the calls do: enclosing
# classes and their supertypes' nested classes, imports, the package, wildcard imports. Type parameters give no edge.
def _index_enum_bodies(ctx, f, container, pkg, cls) -> None:
    for n in container.children:
        if n.type not in _CLASS_KINDS:
            continue
        nm = n.child_by_field_name("name") or next((x for x in n.children if x.type == "identifier"), None)
        c = ctx.classes.get((cls.fqn + "." if cls else (pkg + "." if pkg else "")) + _t(f.src, nm)) if nm is not None else None
        if c is None or c.rel != f.rel:
            continue
        for body in n.children:
            if body.type == "enum_class_body":
                ctx.index_body(f, body, pkg, c)
            if body.type in ("class_body", "enum_class_body"):
                _index_enum_bodies(ctx, f, body, pkg, c)


class _KtRefs(_Walker):
    def __init__(self, ctx, f):
        super().__init__(ctx, f)
        self.seen: set = set()
        self.tparams: list[set] = []

    def run(self) -> None:
        self.container(self.f.root, "<module>")

    def emit(self, node, holder, fq, kind) -> None:
        c = self.ctx.classes[fq]
        key = (node.start_byte, fq, kind)
        if key in self.seen:
            return
        self.seen.add(key)
        self.ctx.graph.ref(RefEdge(self.f.rel, holder, node.start_point[0] + 1, c.rel, c.fqn, kind, "resolved", c.line,
                                   node.start_point[1]))

    def emit_fn(self, node, holder, fns) -> None:
        lines = {(fn.rel, fn.line) for fn in fns}
        if len(lines) != 1:
            self.ctx.graph.ref_miss(not fns)
            return
        fn = fns[0]
        key = (node.start_byte, fn.rel, fn.line)
        if key in self.seen:
            return
        self.seen.add(key)
        dst = (self.ctx.classes[fn.owner].name + "." if fn.owner in self.ctx.classes else "") + fn.name
        self.ctx.graph.ref(RefEdge(self.f.rel, holder, node.start_point[0] + 1, fn.rel, dst, "value_ref", "resolved",
                                   fn.line, node.start_point[1]))

    def hidden(self, name: str) -> bool:
        return any(name in ps for ps in self.tparams)

    def user_type(self, n, holder, kind="type_ref") -> None:
        """Every class along `Outer.Inner<A, B>`, then the type arguments."""
        ids = [x for x in n.children if x.type == "identifier"]
        if ids and not self.hidden(_t(self.src, ids[0])):
            for i, idn in enumerate(ids):
                fq = self.resolve_name(".".join(_t(self.src, x) for x in ids[:i + 1]), self.f, self.chain, self.pkg)
                if fq is None:
                    if i == len(ids) - 1:
                        self.ctx.graph.ref_miss(True)
                    continue
                self.emit(idn, holder, fq, kind if i == len(ids) - 1 else "type_ref")
        for x in n.children:
            if x.type == "type_arguments":
                self.walk(x, holder)

    def type_params(self, n) -> set:
        tp = next((x for x in n.children if x.type == "type_parameters"), None)
        out = set()
        for p in (tp.named_children if tp is not None else []):
            pn = next((x for x in p.children if x.type == "identifier"), None)
            if pn is not None:
                out.add(_t(self.src, pn))
        return out

    def container(self, node, holder) -> None:
        for n in node.children:
            self.decl(n, holder)

    def decl(self, n, holder) -> None:
        t = n.type
        if t in ("package_header", "import", "comment", "line_comment", "block_comment"):
            return
        if t in _CLASS_KINDS or t == "companion_object":
            if t == "companion_object":
                c = None
            else:
                nm = n.child_by_field_name("name") or next((x for x in n.children if x.type == "identifier"), None)
                parent = self.chain[-1].fqn + "." if self.chain else (self.pkg + "." if self.pkg else "")
                c = self.ctx.classes.get(parent + _t(self.src, nm)) if nm is not None else None
            if c is not None:
                self.chain.append(c)
            self.tparams.append(self.type_params(n))
            h = c.name if c is not None else holder
            for x in n.children:
                if x.type == "delegation_specifiers":
                    for spec in x.named_children:
                        for y in spec.children:
                            if y.type == "user_type":
                                self.user_type(y, h, "inherits")
                            elif y.type in ("constructor_invocation", "explicit_delegation"):
                                ut = next((z for z in y.children if z.type == "user_type"), None)
                                if ut is not None:
                                    self.user_type(ut, h, "inherits")
                                for z in y.children:
                                    if z is not ut and z.type != "user_type":
                                        self.walk(z, h)
                elif x.type == "class_body" or x.type == "enum_class_body":
                    for m in x.children:
                        self.decl(m, h)
                elif x.type not in ("identifier",):
                    self.walk(x, h)
            self.tparams.pop()
            if c is not None:
                self.chain.pop()
            return
        if t == "function_declaration":
            nm = n.child_by_field_name("name")
            h = (f"{self.chain[-1].name}.{_t(self.src, nm)}" if self.chain else _t(self.src, nm)) if nm is not None else holder
            self.tparams.append(self.type_params(n))
            for x in n.children:
                if nm is None or x.start_byte != nm.start_byte:
                    self.walk(x, h)
            self.tparams.pop()
            return
        self.walk(n, holder)

    def walk(self, n, holder) -> None:
        t = n.type
        if t in ("comment", "line_comment", "block_comment", "string_content", "import", "package_header"):
            return
        if t in _CLASS_KINDS or t in ("function_declaration", "companion_object"):
            self.decl(n, holder)
            return
        if t == "user_type":
            self.user_type(n, holder)
            return
        if t == "call_expression":
            callee = n.named_children[0] if n.named_children else None
            for x in n.children:
                if callee is not None and x.start_byte == callee.start_byte and callee.type == "identifier":
                    continue                          # `Foo(...)`: a constructor call, already a call edge
                self.walk(x, holder)
            return
        if t == "navigation_expression":
            self.navigation(n, holder)
            return
        if t == "callable_reference":
            idn = next((x for x in n.children if x.type == "identifier"), None)
            if idn is not None:
                self.fn_value(idn, None, holder)
            return
        if t == "type_parameter":
            for x in n.children:
                if x.type != "identifier":
                    self.walk(x, holder)
            return
        for x in n.children:
            self.walk(x, holder)

    def navigation(self, n, holder) -> None:
        kids = n.children
        recv = kids[0] if kids else None
        op = kids[1] if len(kids) > 1 else None
        member = kids[2] if len(kids) > 2 else None
        cls = None
        if recv is not None and recv.type == "identifier":
            name = _t(self.src, recv)
            if name[:1].isupper() and not self.hidden(name):
                cls = self.resolve_name(name, self.f, self.chain, self.pkg)
                if cls is not None:
                    self.emit(recv, holder, cls, "type_ref")
        elif recv is not None and recv.type == "navigation_expression" and op is not None and op.type == "::":
            self.navigation(recv, holder)
            # `a.b.Foo::m`: a qualified class
            q = _t(self.src, recv).replace(" ", "")
            cls = self.resolve_name(q, self.f, self.chain, self.pkg) if q[:1].isalpha() else None
        elif recv is not None and recv.type == "this_expression":
            cls = self.chain[-1].fqn if self.chain else None
        elif recv is not None:
            self.walk(recv, holder)
        if op is not None and op.type == "::" and member is not None and member.type == "identifier":
            if _t(self.src, member) != "class" and cls is not None:
                self.fn_value(member, cls, holder)
        elif op is not None and op.type == "." and member is not None and cls is not None and member.type == "identifier":
            # `Outer.Inner`: a nested class named through its outer class
            nested = self.ctx.classes[cls].nested.get(_t(self.src, member)) if cls in self.ctx.classes else None
            if nested is not None:
                self.emit(member, holder, nested, "type_ref")
        for x in kids[1:]:
            if x.type not in ("identifier", ".", "::", "?."):
                self.walk(x, holder)

    def fn_value(self, idn, cls, holder) -> None:
        name = _t(self.src, idn)
        if cls is not None:
            fns = self.find_methods(cls, name) or self.find_methods(cls, name, statics=True)
            if fns or name not in self.ctx.classes[cls].props:
                self.emit_fn(idn, holder, fns)
            return
        fns = []
        for c in reversed(self.chain):                 # `::m` inside a class: a member of an enclosing class
            fns = self.find_methods(c.fqn, name) or self.find_methods(c.fqn, name, statics=True)
            if fns:
                break
        if not fns:
            cands = ([self.f.imports[name]] if name in self.f.imports else []) + [(self.pkg + "." if self.pkg else "") + name]
            cands += [f"{w}.{name}" for w in self.f.wildcards]
            for q in cands:
                if q in self.ctx.top:
                    fns = [fn for fn in self.ctx.top[q] if not fn.private or fn.rel == self.f.rel]
                    break
        if fns:
            self.emit_fn(idn, holder, fns)
