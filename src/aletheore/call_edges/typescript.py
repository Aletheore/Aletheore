"""TypeScript / JavaScript call-edge extraction.

Receivers are typed only from declarations: annotations, `new X()`, `this`, class fields, declared return
types. Variables are scoped lexically and bound in source order. Anything else stays unresolved."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .model import CallEdge, CallGraph, RefEdge, source_files

_LANG = {
    ".ts": _g.TS_LANGUAGE, ".mts": _g.TS_LANGUAGE, ".cts": _g.TS_LANGUAGE, ".tsx": _g.TSX_LANGUAGE,
    ".js": _g.JS_LANGUAGE, ".jsx": _g.JS_LANGUAGE, ".mjs": _g.JS_LANGUAGE, ".cjs": _g.JS_LANGUAGE,
}
_PARSERS: dict = {}
_NULLISH = {"null", "undefined"}
_FN_VALUE = ("arrow_function", "function_expression", "function")
# Array methods: the ones that give back an array of the same elements, the ones that give back one element, and the
# ones that call back with one element.
_ARR_KEEP = {"filter", "slice", "sort", "reverse", "concat", "toSorted", "toReversed", "flat"}
_ARR_ONE = {"find", "at", "pop", "shift", "findLast"}
_ARR_CALLBACK = {"forEach", "map", "filter", "find", "findLast", "some", "every", "flatMap", "findIndex", "sort", "toSorted"}
_ARR_TYPES = {"Array", "ReadonlyArray", "Set", "ReadonlySet", "Iterable"}
_REF_NODES = {"identifier", "shorthand_property_identifier", "member_expression", "type_identifier", "nested_type_identifier"}
_REF_TYPE_DECL = {"interface_declaration", "type_alias_declaration", "class_declaration", "abstract_class_declaration", "class",
                  "type_parameter", "enum_declaration"}
# An identifier under one of these declares, imports or labels a name; it does not refer to a definition.
_REF_ID_SKIP_PARENTS = {"import_specifier", "import_clause", "namespace_import", "named_imports", "export_specifier",
                        "import_require_clause", "namespace_export", "labeled_statement", "break_statement",
                        "continue_statement", "pair_pattern", "object_pattern", "array_pattern", "rest_pattern",
                        "update_expression", "nested_identifier", "type_predicate",
                        "jsx_namespace_name", "formal_parameters"}


def _t(src: bytes, n: Node) -> str:
    return src[n.start_byte:n.end_byte].decode(errors="ignore")


def _parser(ext: str) -> Parser:
    if ext not in _PARSERS:
        _PARSERS[ext] = Parser(_LANG[ext])
    return _PARSERS[ext]


@dataclass
class _Cls:
    name: str
    rel: str
    line: int
    interface: bool = False
    methods: dict[str, int] = field(default_factory=dict)       # instance method / fn-valued field -> name line
    statics: dict[str, int] = field(default_factory=dict)
    fields: dict[str, list] = field(default_factory=dict)       # name -> [("ann", node)|("new", node)|("param", node)|("unknown",)]
    rets: dict[str, Node] = field(default_factory=dict)         # method -> return annotation node
    bases: list[Node] = field(default_factory=list)
    ctor_line: int = 0


@dataclass
class _File:
    rel: str
    src: bytes
    root: Node
    funcs: dict[str, tuple] = field(default_factory=dict)       # name -> (line, ret_node|None)
    classes: dict[str, _Cls] = field(default_factory=dict)
    vars: dict[str, tuple] = field(default_factory=dict)        # name -> (type_node|None, value_node|None)
    bindings: dict[str, tuple] = field(default_factory=dict)    # local -> ("sym", rel, name) | ("ns", rel) | ("ext",)
    exports: dict[str, tuple] = field(default_factory=dict)     # exported -> ("local", name) | ("re", rel, name) | ("ns", rel)
    stars: list[str] = field(default_factory=list)
    default_local: str | None = None
    # Read by reference edges only, never by call resolution: non-object type aliases and enums (name -> (line, is_enum)),
    # and the exports that name them.
    types: dict[str, tuple] = field(default_factory=dict)
    type_exports: dict[str, str] = field(default_factory=dict)


def _ts_files(repo: Path) -> list[Path]:
    return [p for p in source_files(repo, set(_LANG)) if not re.search(r"\.d\.[mc]?ts$", p.name)]


def extract_typescript(repo: Path, graph: CallGraph) -> None:
    workspaces = _g._load_js_workspaces(repo)
    aliases = _g._load_ts_aliases(repo)
    files: dict[str, _File] = {}
    paths: dict[str, Path] = {}
    for path in _ts_files(repo):
        try:
            src = path.read_bytes()
        except OSError:
            continue
        root = _parser(path.suffix).parse(src).root_node
        rel = path.relative_to(repo).as_posix()
        f = _File(rel, src, root)
        files[rel] = f
        paths[rel] = path

    def resolve(f: _File, spec: str):
        r = _g._resolve_js_import(repo, paths[f.rel], spec, workspaces, aliases)
        return r if r in files else None

    for f in files.values():
        _index(f, lambda spec, f=f: resolve(f, spec))
    ctx = _Ctx(files, graph)
    for f in files.values():
        _Walker(f, ctx).run()


class _Ctx:
    def __init__(self, files, graph):
        self.files = files
        self.graph = graph


def _string_value(src: bytes, node: Node | None) -> str | None:
    if node is None or node.type != "string":
        return None
    frag = next((c for c in node.children if c.type == "string_fragment"), None)
    return _t(src, frag) if frag is not None else ""


def _unwrap_export(node: Node) -> tuple[Node, bool, bool]:
    """-> (declaration node, exported, is_default)."""
    if node.type == "export_statement":
        decl = node.child_by_field_name("declaration")
        is_default = any(c.type == "default" for c in node.children)
        if decl is not None:
            return decl, True, is_default
    return node, False, False


def _index(f: _File, resolve) -> None:
    src = f.src
    for top in f.root.children:
        if top.type == "import_statement":
            spec = _string_value(src, top.child_by_field_name("source"))
            target = resolve(spec) if spec is not None else None
            clause = next((c for c in top.children if c.type == "import_clause"), None)
            if clause is None:
                continue
            for c in clause.children:
                if c.type == "identifier":
                    f.bindings[_t(src, c)] = ("sym", target, "default") if target else ("ext",)
                elif c.type == "namespace_import":
                    ident = next((x for x in c.children if x.type == "identifier"), None)
                    if ident is not None:
                        f.bindings[_t(src, ident)] = ("ns", target) if target else ("ext",)
                elif c.type == "named_imports":
                    for spec_node in c.children:
                        if spec_node.type != "import_specifier":
                            continue
                        nm = spec_node.child_by_field_name("name")
                        al = spec_node.child_by_field_name("alias")
                        local = _t(src, al) if al is not None else _t(src, nm)
                        f.bindings[local] = ("sym", target, _t(src, nm)) if target else ("ext",)
            continue
        if top.type == "export_statement" and top.child_by_field_name("declaration") is None:
            spec = _string_value(src, top.child_by_field_name("source"))
            target = resolve(spec) if spec is not None else None
            if any(c.type == "default" for c in top.children):
                val = top.child_by_field_name("value")
                if val is not None and val.type == "identifier":
                    f.default_local = _t(src, val)
                continue
            clause = next((c for c in top.children if c.type == "export_clause"), None)
            has_star = any(c.type == "*" for c in top.children)
            ns_export = next((c for c in top.children if c.type == "namespace_export"), None)
            if clause is not None:
                for e in clause.children:
                    if e.type != "export_specifier":
                        continue
                    nm = _t(src, e.child_by_field_name("name"))
                    al = e.child_by_field_name("alias")
                    ex = _t(src, al) if al is not None else nm
                    if spec is None:
                        f.exports[ex] = ("local", nm)
                    elif target:
                        f.exports[ex] = ("re", target, nm)
            elif has_star and target:
                f.stars.append(target)
            elif ns_export is not None and target:
                ident = next((x for x in ns_export.children if x.type == "identifier"), None)
                if ident is not None:
                    f.exports[_t(src, ident)] = ("ns", target)
            continue
        decl, exported, is_default = _unwrap_export(top)
        _index_decl(f, decl, exported, is_default)
        # CommonJS: const x = require("./m") / const { a, b: c } = require("./m")
        if decl.type in ("lexical_declaration", "variable_declaration"):
            for vd in decl.children:
                if vd.type != "variable_declarator":
                    continue
                val = vd.child_by_field_name("value")
                if val is not None and val.type == "call_expression":
                    fn = val.child_by_field_name("function")
                    args = val.child_by_field_name("arguments")
                    if fn is not None and _t(src, fn) == "require" and args is not None and args.named_children:
                        target = resolve(_string_value(src, args.named_children[0]) or "")
                        name = vd.child_by_field_name("name")
                        if name.type == "identifier":
                            f.bindings[_t(src, name)] = ("ns", target) if target else ("ext",)
                            f.vars.pop(_t(src, name), None)
                        elif name.type == "object_pattern":
                            for p in name.named_children:
                                if p.type == "shorthand_property_identifier_pattern":
                                    f.bindings[_t(src, p)] = ("sym", target, _t(src, p)) if target else ("ext",)
                                    f.vars.pop(_t(src, p), None)
                                elif p.type == "pair_pattern":
                                    k, v = p.child_by_field_name("key"), p.child_by_field_name("value")
                                    if v is not None and v.type == "identifier":
                                        f.bindings[_t(src, v)] = ("sym", target, _t(src, k)) if target else ("ext",)
                                    f.vars.pop(_t(src, v), None) if v is not None else None
        if top.type == "expression_statement" and top.named_children and top.named_children[0].type == "assignment_expression":
            _index_cjs_export(f, top.named_children[0])


def _jsdoc_block(src: bytes, fn: Node | None) -> str:
    """The `/** ... */` block right before a function, method, or the declaration or export that holds it."""
    node = fn
    while node is not None and node.parent is not None and node.parent.type in (
            "export_statement", "variable_declarator", "lexical_declaration", "variable_declaration", "assignment_expression", "expression_statement", "pair"):
        node = node.parent
    prev = node.prev_sibling if node is not None else None
    while prev is not None and prev.type == "comment":
        text = _t(src, prev)
        if text.startswith("/**"):
            return text
        prev = prev.prev_sibling
    return ""


def _jsdoc_returns(f: "_File", fn: Node | None):
    """`@returns {Type}` of the function's doc comment, as a marker the type resolver understands (plain JavaScript only)."""
    if not f.rel.endswith((".js", ".jsx", ".mjs", ".cjs")):
        return None
    m = re.search(r"@returns?\s+\{([^}]+)\}", _jsdoc_block(f.src, fn))
    return ("doc", m.group(1)) if m else None


def _index_cjs_export(f: _File, asg: Node) -> None:
    src = f.src
    left, right = asg.child_by_field_name("left"), asg.child_by_field_name("right")
    if left is None or right is None:
        return
    lt = _t(src, left)
    if lt == "module.exports":
        if right.type == "identifier":
            f.default_local = _t(src, right)
            f.exports["default"] = ("local", _t(src, right))
        elif right.type == "object":
            for p in right.named_children:
                if p.type == "shorthand_property_identifier":
                    f.exports[_t(src, p)] = ("local", _t(src, p))
                elif p.type == "pair":
                    k, v = p.child_by_field_name("key"), p.child_by_field_name("value")
                    if v is not None and v.type == "identifier":
                        f.exports[_t(src, k)] = ("local", _t(src, v))
                    elif v is not None and v.type in _FN_VALUE and k is not None and k.type == "property_identifier":
                        f.funcs.setdefault(_t(src, k), (k.start_point[0] + 1, v.child_by_field_name("return_type"), False))
                        f.exports[_t(src, k)] = ("local", _t(src, k))
                elif p.type == "method_definition":
                    k = p.child_by_field_name("name")
                    if k is not None and k.type == "property_identifier":
                        f.funcs.setdefault(_t(src, k), (k.start_point[0] + 1, p.child_by_field_name("return_type"), False))
                        f.exports[_t(src, k)] = ("local", _t(src, k))
    else:
        m = re.fullmatch(r"(?:module\.)?exports\.(\w+)", lt)
        if m and right.type == "identifier":
            f.exports[m.group(1)] = ("local", _t(src, right))
        elif m and right.type in _FN_VALUE:
            name = m.group(1)
            f.funcs.setdefault(name, (left.start_point[0] + 1, right.child_by_field_name("return_type"), False))
            f.exports[name] = ("local", name)


def _index_decl(f: _File, decl: Node, exported: bool, is_default: bool) -> None:
    src = f.src
    t = decl.type
    if t in ("function_declaration", "generator_function_declaration"):
        nm = decl.child_by_field_name("name")
        if nm is not None:
            name = _t(src, nm)
            prior = f.funcs.get(name)
            f.funcs[name] = (nm.start_point[0] + 1, decl.child_by_field_name("return_type") or _jsdoc_returns(f, decl), prior is not None and prior[2])
            if prior is not None:  # overload signatures share one name: the earlier line stays valid
                f.funcs[name] = (prior[0], prior[1] or decl.child_by_field_name("return_type"), False)
            if exported:
                f.exports["default" if is_default else name] = ("local", name)
    elif t in ("class_declaration", "abstract_class_declaration", "interface_declaration"):
        nm = decl.child_by_field_name("name")
        if nm is None:
            return
        cls = _Cls(_t(src, nm), f.rel, nm.start_point[0] + 1, interface=(t == "interface_declaration"))
        _index_class(f, decl, cls)
        f.classes[cls.name] = cls
        if exported:
            f.exports["default" if is_default else cls.name] = ("local", cls.name)
    elif t == "expression_statement" and decl.named_children and decl.named_children[0].type == "internal_module":
        _index_decl(f, decl.named_children[0], exported, is_default)
    elif t == "internal_module":
        # `namespace errorUtil { export const errToObj = ... }`: a bag of static members, called as errorUtil.errToObj().
        nm = decl.child_by_field_name("name")
        body = decl.child_by_field_name("body")
        if nm is None or nm.type != "identifier" or body is None:
            return
        cls = _Cls(_t(src, nm), f.rel, nm.start_point[0] + 1)
        for st in body.named_children:
            inner = st.child_by_field_name("declaration") if st.type == "export_statement" else None
            if inner is None:
                continue
            if inner.type in ("function_declaration", "generator_function_declaration"):
                fn_nm = inner.child_by_field_name("name")
                if fn_nm is not None:
                    cls.statics[_t(src, fn_nm)] = fn_nm.start_point[0] + 1
                    rt = inner.child_by_field_name("return_type")
                    if rt is not None:
                        cls.rets["s:" + _t(src, fn_nm)] = rt
            elif inner.type in ("lexical_declaration", "variable_declaration"):
                for vd in inner.children:
                    vn, vv = vd.child_by_field_name("name"), vd.child_by_field_name("value")
                    if vd.type == "variable_declarator" and vn is not None and vn.type == "identifier" and vv is not None and vv.type in _FN_VALUE:
                        cls.statics[_t(src, vn)] = vn.start_point[0] + 1
                        rt = vv.child_by_field_name("return_type")
                        if rt is not None:
                            cls.rets["s:" + _t(src, vn)] = rt
        f.classes.setdefault(cls.name, cls)
        if exported:
            f.exports["default" if is_default else cls.name] = ("local", cls.name)
    elif t == "type_alias_declaration":
        nm = decl.child_by_field_name("name")
        val = decl.child_by_field_name("value")
        if nm is not None and val is not None and val.type == "object_type":
            cls = _Cls(_t(src, nm), f.rel, nm.start_point[0] + 1, interface=True)
            _index_members(f, val, cls)
            f.classes[cls.name] = cls
            if exported:
                f.exports[cls.name] = ("local", cls.name)
        elif nm is not None:
            f.types.setdefault(_t(src, nm), (nm.start_point[0] + 1, False))
            if exported:
                f.type_exports["default" if is_default else _t(src, nm)] = _t(src, nm)
    elif t == "enum_declaration":
        nm = decl.child_by_field_name("name")
        if nm is not None:
            f.types.setdefault(_t(src, nm), (nm.start_point[0] + 1, True))
            if exported:
                f.type_exports["default" if is_default else _t(src, nm)] = _t(src, nm)
    elif t in ("lexical_declaration", "variable_declaration"):
        for vd in decl.children:
            if vd.type != "variable_declarator":
                continue
            name_n = vd.child_by_field_name("name")
            if name_n is None or name_n.type != "identifier":
                continue
            name = _t(src, name_n)
            val = vd.child_by_field_name("value")
            ann = vd.child_by_field_name("type")
            if val is not None and val.type in _FN_VALUE:
                f.funcs[name] = (name_n.start_point[0] + 1, val.child_by_field_name("return_type"), False)
            else:
                f.vars[name] = (ann, val)
            if exported:
                f.exports[name] = ("local", name)


def _index_class(f: _File, decl: Node, cls: _Cls) -> None:
    for c in decl.children:
        if c.type == "class_heritage":
            for h in c.children:
                if h.type == "extends_clause":
                    v = h.child_by_field_name("value")
                    if v is not None:
                        cls.bases.append(v)
        elif c.type == "extends_type_clause":
            cls.bases.extend(x for x in c.named_children if x.type in ("type_identifier", "nested_type_identifier", "generic_type"))
    body = decl.child_by_field_name("body")
    if body is not None:
        _index_members(f, body, cls)


def _index_members(f: _File, body: Node, cls: _Cls) -> None:
    src = f.src
    for m in body.children:
        t = m.type
        nm = m.child_by_field_name("name")
        if t in ("method_definition", "method_signature", "abstract_method_signature") and nm is not None:
            name = _t(src, nm)
            static = any(c.type == "static" for c in m.children)
            line = nm.start_point[0] + 1
            if name == "constructor":
                cls.ctor_line = m.start_point[0] + 1
                params = m.child_by_field_name("parameters")
                for p in (params.named_children if params is not None else []):
                    if p.type in ("required_parameter", "optional_parameter") and any(x.type in ("accessibility_modifier", "readonly") for x in p.children):
                        pat, ty = p.child_by_field_name("pattern"), p.child_by_field_name("type")
                        if pat is not None and pat.type == "identifier" and ty is not None:
                            cls.fields.setdefault(_t(src, pat), []).append(("ann", ty))
                self_scan_ctor(f, m, cls)
                continue
            if any(c.type in ("get", "set") for c in m.children):
                continue
            (cls.statics if static else cls.methods)[name] = line
            rt = m.child_by_field_name("return_type") or _jsdoc_returns(f, m)
            if rt is not None:
                cls.rets[("s:" if static else "") + name] = rt
        elif t in ("public_field_definition", "field_definition") and nm is not None:
            name = _t(src, nm)
            static = any(c.type == "static" for c in m.children)
            val = m.child_by_field_name("value")
            ty = m.child_by_field_name("type")
            if val is not None and val.type in _FN_VALUE:
                (cls.statics if static else cls.methods)[name] = nm.start_point[0] + 1
                rt = val.child_by_field_name("return_type")
                if rt is not None:
                    cls.rets[("s:" if static else "") + name] = rt
            elif not static:
                doc_type = re.search(r"@type\s+\{([^}]+)\}", _jsdoc_block(src, m)) if ty is None and f.rel.endswith((".js", ".jsx", ".mjs", ".cjs")) else None
                if doc_type:
                    cls.fields.setdefault(name, []).append(("ann", ("doc", doc_type.group(1))))
                elif ty is not None:
                    cls.fields.setdefault(name, []).append(("ann", ty))
                elif val is not None and val.type == "new_expression":
                    cls.fields.setdefault(name, []).append(("new", val))
                elif val is not None:
                    cls.fields.setdefault(name, []).append(("unknown",))
        elif t == "property_signature" and nm is not None:
            ty = m.child_by_field_name("type")
            if ty is not None:
                cls.fields.setdefault(_t(src, nm), []).append(("ann", ty))


def self_scan_ctor(f: _File, ctor: Node, cls: _Cls) -> None:
    """`this.x = new Foo()` / `this.x = param` inside the constructor."""
    src = f.src
    params = ctor.child_by_field_name("parameters")
    ptypes = {}
    for p in (params.named_children if params is not None else []):
        pat, ty = p.child_by_field_name("pattern"), p.child_by_field_name("type")
        if pat is not None and pat.type == "identifier" and ty is not None:
            ptypes[_t(src, pat)] = ty
    stack = list(ctor.child_by_field_name("body").children) if ctor.child_by_field_name("body") else []
    while stack:
        n = stack.pop()
        if n.type in ("function_declaration", "function_expression", "arrow_function", "class_declaration"):
            continue
        if n.type == "assignment_expression":
            left, right = n.child_by_field_name("left"), n.child_by_field_name("right")
            if left is not None and left.type == "member_expression" and left.child_by_field_name("object") is not None and left.child_by_field_name("object").type == "this":
                name = _t(src, left.child_by_field_name("property"))
                doc_type = re.search(r"@type\s+\{([^}]+)\}", _jsdoc_block(src, n)) if f.rel.endswith((".js", ".jsx", ".mjs", ".cjs")) else None
                if doc_type:
                    cls.fields.setdefault(name, []).append(("ann", ("doc", doc_type.group(1))))
                elif right is not None and right.type == "new_expression":
                    cls.fields.setdefault(name, []).append(("new", right))
                elif right is not None and right.type == "identifier" and _t(src, right) in ptypes:
                    cls.fields.setdefault(name, []).append(("ann", ptypes[_t(src, right)]))
                else:
                    cls.fields.setdefault(name, []).append(("unknown",))
        stack.extend(n.children)


class _Scope:
    __slots__ = ("vars", "parent")

    def __init__(self, parent=None):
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
    ref_mode = None     # "type" | "value" while resolving a reference: type aliases and enums become visible

    def __init__(self, f: _File, ctx: _Ctx):
        self.f = f
        self.src = f.src
        self.ctx = ctx
        self.ref_seen: set = set()

    # ---------- symbol lookup ----------
    def export_lookup(self, rel: str, name: str, depth: int = 0):
        """-> ("func", rel, name) | ("class", rel, name) | ("var", rel, name) | ("ns", rel) | None."""
        f = self.ctx.files.get(rel)
        if f is None or depth > 6:
            return None
        spec = f.exports.get(name)
        if spec is None and self.ref_mode and name in f.type_exports:
            spec = ("local", f.type_exports[name])
        if spec is None and name == "default" and f.default_local:
            spec = ("local", f.default_local)
        if spec is not None:
            if spec[0] == "local":
                return self.module_lookup(rel, spec[1], depth + 1)
            if spec[0] == "re":
                return self.export_lookup(spec[1], spec[2], depth + 1)
            if spec[0] == "ns":
                return ("ns", spec[1])
        for star in f.stars:
            hit = self.export_lookup(star, name, depth + 1)
            if hit:
                return hit
        return None

    def module_lookup(self, rel: str, name: str, depth: int = 0):
        f = self.ctx.files.get(rel)
        if f is None or depth > 6:
            return None
        if name in f.funcs:
            return ("func", rel, name)
        if name in f.classes:
            return ("class", rel, name)
        mode = self.ref_mode
        if mode == "type" and name in f.types:
            return ("type", rel, name)
        if name in f.vars:
            return ("var", rel, name)
        if mode == "value" and name in f.types and f.types[name][1]:
            return ("type", rel, name)
        b = f.bindings.get(name)
        if b is None:
            return None
        if b[0] == "sym":
            hit = self.export_lookup(b[1], b[2], depth + 1)
            return hit
        if b[0] == "ns":
            return ("ns", b[1])
        return None

    def cjs_self(self, hit, kinds):
        """`const x = require("./m")` where `module.exports = fnOrClass`: x IS that function or class."""
        if hit and hit[0] == "ns":
            d = self.export_lookup(hit[1], "default")
            if d and d[0] in kinds:
                return d
        return hit

    def class_of(self, hit):
        return (hit[1], hit[2]) if hit and hit[0] == "class" else None

    # ---------- type references ----------
    def type_ref(self, node: Node | None, rel: str | None = None, depth: int = 0):
        """Annotation -> ("C", rel, name) | ("P", ref) | None."""
        rel = rel or self.f.rel
        f = self.ctx.files[rel]
        src = f.src
        if node is None or depth > 5:
            return None
        if isinstance(node, tuple):          # ("doc", text): a JSDoc type
            return self.jsdoc_ref(node[1], rel, getattr(self, "doc_owner", None))
        t = node.type
        if t in ("type_annotation", "parenthesized_type", "readonly_type"):
            return self.type_ref(node.named_children[0] if node.named_children else None, rel, depth + 1)
        if t == "union_type":
            parts = [c for c in node.named_children if not (c.type in ("literal_type", "predefined_type") and _t(src, c) in _NULLISH)]
            return self.type_ref(parts[0], rel, depth + 1) if len(parts) == 1 else None
        if t == "array_type":
            inner = self.type_ref(node.named_children[0], rel, depth + 1) if node.named_children else None
            return ("A", inner) if inner and inner[0] == "C" else None
        if t == "generic_type":
            name = node.child_by_field_name("name")
            if name is not None and _t(src, name) in _ARR_TYPES:
                args = node.child_by_field_name("type_arguments")
                inner = self.type_ref(args.named_children[0], rel, depth + 1) if args is not None and args.named_children else None
                return ("A", inner) if inner and inner[0] == "C" else None
            if name is not None and _t(src, name) == "Promise":
                args = node.child_by_field_name("type_arguments")
                inner = self.type_ref(args.named_children[0], rel, depth + 1) if args is not None and args.named_children else None
                return ("P", inner) if inner else None
            return self.type_ref(name, rel, depth + 1)
        if t == "type_identifier":
            hit = self.module_lookup(rel, _t(src, node))
            return ("C", hit[1], hit[2]) if hit and hit[0] == "class" else None
        if t == "nested_type_identifier":
            mod = node.child_by_field_name("module")
            nm = node.child_by_field_name("name")
            if mod is not None and mod.type == "identifier" and nm is not None:
                hit = self.module_lookup(rel, _t(src, mod))
                if hit and hit[0] == "ns":
                    h2 = self.export_lookup(hit[1], _t(src, nm))
                    return ("C", h2[1], h2[2]) if h2 and h2[0] == "class" else None
        return None

    # ---------- class members ----------
    def find_member(self, cref, name: str, static: bool = False, depth: int = 0):
        """Method on class (own first, then bases) -> (rel, qual, line, ret_node, owner_rel) or None."""
        if depth > 5 or cref is None:
            return None
        f = self.ctx.files.get(cref[0])
        cls = f.classes.get(cref[1]) if f else None
        if cls is None:
            return None
        table = cls.statics if static else cls.methods
        if name in table:
            return (cref[0], f"{cls.name}.{name}", table[name], cls.rets.get(("s:" if static else "") + name), cref[0])
        hits = []
        for base in cls.bases:
            bref = self.base_ref(base, cref[0])
            if bref:
                h = self.find_member(bref, name, static, depth + 1)
                if h:
                    hits.append(h)
        return hits[0] if len(hits) == 1 else None

    def base_ref(self, node: Node, rel: str):
        """Base class / extended interface expression -> ("C", rel, name) or None."""
        f = self.ctx.files[rel]
        if node.type == "identifier":
            hit = self.module_lookup(rel, _t(f.src, node))
            return (hit[1], hit[2]) if hit and hit[0] == "class" else None
        if node.type == "member_expression":
            obj, prop = node.child_by_field_name("object"), node.child_by_field_name("property")
            if obj is not None and obj.type == "identifier" and prop is not None:
                hit = self.module_lookup(rel, _t(f.src, obj))
                if hit and hit[0] == "ns":
                    h2 = self.export_lookup(hit[1], _t(f.src, prop))
                    return (h2[1], h2[2]) if h2 and h2[0] == "class" else None
            return None
        ref = self.type_ref(node, rel)
        return (ref[1], ref[2]) if ref and ref[0] == "C" else None

    def field_type(self, cref, name: str, depth: int = 0):
        if depth > 5 or cref is None:
            return None
        f = self.ctx.files.get(cref[0])
        cls = f.classes.get(cref[1]) if f else None
        if cls is None:
            return None
        if name in cls.fields:
            found = set()
            for d in cls.fields[name]:
                if d[0] == "unknown":
                    return None
                if d[0] == "ann":
                    r = self.type_ref(d[1], cref[0])
                else:
                    r = self.new_type(d[1], cref[0])
                if r is None:
                    return None
                found.add(r)
            return found.pop() if len(found) == 1 else None
        hits = []
        for base in cls.bases:
            b = self.base_ref(base, cref[0])
            if b:
                r = self.field_type(b, name, depth + 1)
                if r:
                    hits.append(r)
        return hits[0] if len(set(hits)) == 1 else None

    def new_type(self, node: Node, rel: str):
        ctor = node.child_by_field_name("constructor")
        w = self if rel == self.f.rel else _Walker(self.ctx.files[rel], self.ctx)
        pair = w.resolve_class_expr(ctor, _Scope())
        return ("C", pair[0], pair[1]) if pair else None

    def resolve_class_expr(self, expr: Node | None, env: _Scope):
        """Identifier or ns.Class expression naming an in-repo class -> (rel, name)."""
        if expr is None:
            return None
        if expr.type == "identifier":
            n = _t(self.src, expr)
            if env.lookup(n)[0]:
                return None
            hit = self.cjs_self(self.module_lookup(self.f.rel, n), ("class",))
            return (hit[1], hit[2]) if hit and hit[0] == "class" else None
        if expr.type == "member_expression":
            hit = self.resolve_member_chain(expr, env)
            return (hit[1], hit[2]) if hit and hit[0] == "class" else None
        return None

    def resolve_member_chain(self, expr: Node, env: _Scope):
        """a.b.c made only of names, resolved through namespace imports. -> symbol hit or None."""
        parts = []
        cur = expr
        while cur is not None and cur.type == "member_expression":
            parts.append(_t(self.src, cur.child_by_field_name("property")))
            cur = cur.child_by_field_name("object")
        if cur is None or cur.type != "identifier":
            return None
        head = _t(self.src, cur)
        if env.lookup(head)[0]:
            # a module-level `const z = { ...ns }` is in the root scope; anything nearer is a shadowing local
            root = env
            while root.parent is not None:
                root = root.parent
            nearer = env
            while nearer is not root and head not in nearer.vars:
                nearer = nearer.parent
            if nearer is not root or head not in self.f.vars or self.spread_namespace(self.f.rel, head) is None:
                return None
        parts.reverse()
        hit = self.module_lookup(self.f.rel, head)
        if hit and hit[0] == "var":
            hit = self.spread_namespace(hit[1], hit[2]) or hit
        for p in parts:
            if hit is not None and hit[0] == "nsm":
                hit = self.nsm_member(hit, p)
                continue
            if hit is None or hit[0] != "ns":
                return None
            hit = self.export_lookup(hit[1], p)
        return hit

    def spread_namespace(self, rel: str, name: str):
        """`const z = { ...nsA, ...nsB, iso: nsC }` where each is a namespace import: z behaves as those namespaces."""
        f = self.ctx.files.get(rel)
        v = f.vars.get(name) if f else None
        val = v[1] if v else None
        if val is None or val.type != "object":
            return None
        spreads, keys = [], {}
        for c in val.named_children:
            if c.type == "spread_element" and c.named_children and c.named_children[0].type == "identifier":
                h = self.module_lookup(rel, _t(f.src, c.named_children[0]))
                if h is None or h[0] != "ns":
                    return None
                spreads.append(h[1])
            elif c.type == "pair":
                k, pv = c.child_by_field_name("key"), c.child_by_field_name("value")
                h = self.module_lookup(rel, _t(f.src, pv)) if pv is not None and pv.type == "identifier" else None
                if k is None or h is None or h[0] != "ns":
                    return None
                keys[_t(f.src, k)] = h[1]
            else:
                return None
        return ("nsm", spreads, keys) if spreads or keys else None

    def nsm_member(self, hit, name: str):
        if name in hit[2]:
            return ("ns", hit[2][name])
        found = [r for r in (self.export_lookup(rel, name) for rel in hit[1]) if r is not None]
        return found[0] if len({tuple(x) for x in found}) == 1 else None

    # ---------- references ----------
    # A reference names an in-repo function, class, interface, type alias or enum without calling it here. Every
    # reference position goes through ref_node once (ref_seen), whether visit() reaches it or ref_walk() does for the
    # parts visit() never enters (annotations, parameters, decorators, signatures). Neither adds a call edge.
    def ref_lookup(self, name: str, mode: str, rel: str | None = None):
        self.ref_mode = mode
        try:
            return self.module_lookup(rel or self.f.rel, name)
        finally:
            self.ref_mode = None

    def ref_export(self, rel: str, name: str, mode: str):
        self.ref_mode = mode
        try:
            return self.export_lookup(rel, name)
        finally:
            self.ref_mode = None

    def ref_target(self, hit, mode: str):
        """A lookup hit -> (rel, qual, line) of a definition, or None (a variable, a namespace, or the wrong kind)."""
        if not hit:
            return None
        f = self.ctx.files.get(hit[1]) if hit[0] != "ns" else None
        if f is None:
            return None
        if hit[0] == "func":
            return None if mode == "type" else (hit[1], hit[2], f.funcs[hit[2]][0])
        if hit[0] == "class":
            c = f.classes.get(hit[2])
            if c is None or (mode == "value" and c.interface):
                return None        # an interface or object type is not a value
            return (hit[1], hit[2], c.line)
        if hit[0] == "type":
            return (hit[1], hit[2], f.types[hit[2]][0])
        return None

    def ref_emit(self, holder: str, node: Node, target, kind: str) -> None:
        self.ctx.graph.ref(RefEdge(self.f.rel, holder, node.start_point[0] + 1, target[0], target[1], kind, "resolved",
                                   target[2], node.start_point[1]))

    def ref_miss_name(self, name: str) -> None:
        """A free name that named no definition: an import from outside the repo or a global is external; an import
        from a repo file that does not export it is unresolved. A module variable or namespace is not counted."""
        b = self.f.bindings.get(name)
        if b is not None and b[0] == "sym":
            self.ctx.graph.ref_miss(False)
        elif b is None or b[0] == "ext":
            self.ctx.graph.ref_miss(True)

    def ref_owner_name(self, n: Node) -> str | None:
        """Name of the class or interface whose heritage clause holds n."""
        cur = n.parent
        while cur is not None:
            if cur.type in ("class_declaration", "abstract_class_declaration", "class", "interface_declaration"):
                nm = cur.child_by_field_name("name")
                return _t(self.src, nm) if nm is not None else None
            cur = cur.parent
        return None

    def heritage_kind(self, n: Node):
        """"inherits" when n is the class or interface named directly by an extends/implements clause."""
        p = n.parent
        if p is not None and p.type == "generic_type" and p.child_by_field_name("name") == n:
            n, p = p, p.parent
        if p is None:
            return None
        if p.type == "extends_clause" and p.child_by_field_name("value") == n:
            return "inherits"
        if p.type in ("implements_clause", "extends_type_clause"):
            return "inherits"
        return None

    def is_type_param(self, n: Node, name: str) -> bool:
        cur, child = n.parent, n
        while cur is not None:
            tp = cur.child_by_field_name("type_parameters")
            if tp is not None:
                for p in tp.named_children:
                    pn = p.child_by_field_name("name")
                    if pn is not None and _t(self.src, pn) == name:
                        return True
            if cur.type == "index_signature":
                for c in cur.named_children:
                    if c.type == "mapped_type_clause":
                        mn = c.child_by_field_name("name")
                        if mn is not None and _t(self.src, mn) == name:
                            return True
            if cur.type == "conditional_type":
                right = cur.child_by_field_name("right")
                if right is not None and child != cur.child_by_field_name("left") and self.infers(right, name):
                    return True
            child, cur = cur, cur.parent
        return False

    def infers(self, node: Node, name: str) -> bool:
        stack = [node]
        while stack:
            x = stack.pop()
            if x.type == "infer_type":
                tn = next((c for c in x.named_children if c.type == "type_identifier"), None)
                if tn is not None and _t(self.src, tn) == name:
                    return True
            stack.extend(x.named_children)
        return False

    def block_decl(self, n: Node, name: str, mode: str):
        """A declaration of `name` in an enclosing block or namespace body, nearer than the module: ("ns", node) when it
        sits in a namespace body (a real target), ("local", None) when it sits in a function or block (it hides the
        module definition), None when there is none."""
        cur = n.parent
        while cur is not None:
            if cur.type == "statement_block":
                owner = cur.parent
                in_ns = owner is not None and owner.type in ("internal_module", "module")
                for st in cur.named_children:
                    d = st.child_by_field_name("declaration") if st.type == "export_statement" else st
                    if d is None:
                        continue
                    if d.type == "ambient_declaration" and d.named_children:
                        d = d.named_children[0]
                    dt = d.type
                    nm = None
                    if dt in ("interface_declaration", "type_alias_declaration") and mode == "type":
                        nm = d.child_by_field_name("name")
                    elif dt in ("class_declaration", "abstract_class_declaration", "enum_declaration"):
                        nm = d.child_by_field_name("name")
                    elif dt in ("function_declaration", "generator_function_declaration", "function_signature") and mode == "value":
                        nm = d.child_by_field_name("name")
                    elif dt in ("lexical_declaration", "variable_declaration") and mode == "value":
                        for vd in d.named_children:
                            vn = vd.child_by_field_name("name") if vd.type == "variable_declarator" else None
                            if vn is not None and vn.type == "identifier" and _t(self.src, vn) == name:
                                return ("local", None)
                        continue
                    if nm is not None and _t(self.src, nm) == name:
                        return ("ns", nm) if in_ns and dt != "lexical_declaration" else ("local", None)
            cur = cur.parent
        return None

    def ref_node(self, n: Node, env: _Scope, holder: str, cls) -> None:
        """cls: (rel, name) of the class `this` refers to here, or None."""
        key = (n.start_byte, n.end_byte, n.type)
        if key in self.ref_seen:
            return
        self.ref_seen.add(key)
        t = n.type
        p = n.parent
        if p is None:
            return
        src = self.src
        if t in ("type_identifier", "nested_type_identifier"):
            if p.type in _REF_TYPE_DECL and p.child_by_field_name("name") == n:
                return
            if p.type in ("infer_type", "mapped_type_clause", "type_parameter", "type_predicate"):
                return
            kind = self.heritage_kind(n) or "type_ref"
            if kind == "inherits":
                holder = self.ref_owner_name(n) or holder
            if t == "type_identifier":
                name = _t(src, n)
                if self.is_type_param(n, name):
                    return
                local = self.block_decl(n, name, "type")
                if local is not None:
                    if local[0] == "ns":
                        self.ref_emit(holder, n, (self.f.rel, name, local[1].start_point[0] + 1), kind)
                    return
                hit = self.ref_lookup(name, "type")
                tgt = self.ref_target(hit, "type")
                if tgt is not None:
                    self.ref_emit(holder, n, tgt, kind)
                elif hit is None:
                    self.ref_miss_name(name)
                return
            mod, nm = n.child_by_field_name("module"), n.child_by_field_name("name")
            for part in (mod, nm):
                if part is not None:
                    self.ref_seen.add((part.start_byte, part.end_byte, part.type))
            if mod is None or nm is None or mod.type != "identifier":
                return
            mhit = self.ref_lookup(_t(src, mod), "value")
            if mhit and mhit[0] == "ns":
                tgt = self.ref_target(self.ref_export(mhit[1], _t(src, nm), "type"), "type")
                if tgt is not None:
                    self.ref_emit(holder, nm, tgt, kind)
            elif mhit and mhit[0] == "type":          # Enum.Member used as a type: a reference to the enum
                tgt = self.ref_target(mhit, "value")
                if tgt is not None:
                    self.ref_emit(holder, mod, tgt, "type_ref")
            elif mhit is None:
                self.ref_miss_name(_t(src, mod))
            return
        if t in ("identifier", "shorthand_property_identifier"):
            name = _t(src, n)
            pt = p.type
            if t == "identifier":
                if pt in _REF_ID_SKIP_PARENTS:
                    return
                if p.child_by_field_name("name") == n and pt not in ("jsx_opening_element", "jsx_self_closing_element", "jsx_closing_element"):
                    return
                for field_ in ("pattern", "left", "parameter", "label", "alias"):
                    if p.child_by_field_name(field_) == n and not (field_ == "left" and pt == "binary_expression"):
                        return
                if pt == "call_expression" and p.child_by_field_name("function") == n:
                    return
                if pt == "new_expression" and p.child_by_field_name("constructor") == n:
                    return
                if pt in ("jsx_opening_element", "jsx_self_closing_element", "jsx_closing_element") and not name[:1].isupper():
                    return                                   # <div>: an intrinsic element
            kind = "value_ref"
            if pt == "binary_expression" and p.child_by_field_name("right") == n and any(c.type == "instanceof" for c in p.children):
                kind = "type_ref"
            elif pt == "type_query":
                kind = "type_ref"
            elif (pt == "extends_clause" and p.child_by_field_name("value") == n) or pt == "class_heritage":
                kind = "inherits"
                holder = self.ref_owner_name(n) or holder
            found, local = env.lookup(name)
            if found:
                if local and local[0] == "F":
                    self.ref_emit(holder, n, (self.f.rel, name, local[1]), kind)
                return
            local = self.block_decl(n, name, "value")
            if local is not None:
                if local[0] == "ns":
                    self.ref_emit(holder, n, (self.f.rel, name, local[1].start_point[0] + 1), kind)
                return
            hit = self.ref_lookup(name, "value")
            hit = self.cjs_self(hit, ("func", "class"))
            tgt = self.ref_target(hit, "value")
            if tgt is not None and self.bound_above(n, name):
                return
            if tgt is not None:
                self.ref_emit(holder, n, tgt, kind)
            elif hit is None:
                self.ref_miss_name(name)
            return
        if t == "member_expression":
            pt = p.type
            if pt == "call_expression" and p.child_by_field_name("function") == n:
                return
            if pt == "new_expression" and p.child_by_field_name("constructor") == n:
                return
            if pt in ("assignment_expression", "augmented_assignment_expression") and p.child_by_field_name("left") == n:
                return
            if pt in ("jsx_opening_element", "jsx_self_closing_element", "jsx_closing_element") and p.child_by_field_name("name") != n:
                return
            obj, prop = n.child_by_field_name("object"), n.child_by_field_name("property")
            if obj is None or prop is None or prop.type != "property_identifier":
                return
            kind = "value_ref"
            if pt == "binary_expression" and p.child_by_field_name("right") == n and any(c.type == "instanceof" for c in p.children):
                kind = "type_ref"
            elif pt in ("type_query",):
                kind = "type_ref"
            elif (pt == "extends_clause" and p.child_by_field_name("value") == n) or pt == "class_heritage":
                kind = "inherits"
                holder = self.ref_owner_name(n) or holder
            pname = _t(src, prop)
            if obj.type == "this":
                m = self.find_member(cls, pname) if cls else None
                if m:
                    self.ref_emit(holder, prop, (m[0], m[1], m[2]), kind)
                return
            self.ref_mode = "value"
            try:
                hit = self.resolve_member_chain(n, env)
            finally:
                self.ref_mode = None
            tgt = self.ref_target(hit, "value")
            if tgt is not None:
                self.ref_emit(holder, prop, tgt, kind)
                return
            # Class.staticMethod, or a method of a typed receiver, handed on as a value
            cls_hit = None
            if obj.type == "identifier" and not env.lookup(_t(src, obj))[0]:
                cls_hit = self.module_lookup(self.f.rel, _t(src, obj))
            elif obj.type == "member_expression":
                cls_hit = self.resolve_member_chain(obj, env)
            if cls_hit and cls_hit[0] == "class":
                m = self.find_member((cls_hit[1], cls_hit[2]), pname, static=True)
                if m:
                    self.ref_emit(holder, prop, (m[0], m[1], m[2]), kind)
                return
            if kind != "value_ref":
                return
            saved = (self.cur_class, getattr(self, "doc_owner", None))
            self.cur_class = cls
            try:
                recv = self.type_of(obj, env, cls)
            finally:
                self.cur_class, self.doc_owner = saved
            if recv and recv[0] == "C":
                m = self.find_member((recv[1], recv[2]), pname)
                if m:
                    self.ref_emit(holder, prop, (m[0], m[1], m[2]), kind)
            return

    def bound_above(self, n: Node, name: str) -> bool:
        """A parameter, catch or loop variable of that name in an enclosing scope that visit() did not bind (an
        object literal's method, a parameter default): the name is that local, not the module definition."""
        cur = n.parent
        while cur is not None:
            t = cur.type
            if t in ("method_definition", "function_expression", "function", "arrow_function", "function_declaration",
                     "generator_function", "generator_function_declaration"):
                ps = cur.child_by_field_name("parameters")
                if ps is None:
                    one = cur.child_by_field_name("parameter")
                    if one is not None and _t(self.src, one) == name:
                        return True
                elif name in self.pattern_names(ps):
                    return True
            elif t == "catch_clause":
                cp = cur.child_by_field_name("parameter")
                if cp is not None and name in self.pattern_names(cp):
                    return True
            cur = cur.parent
        return False

    def ref_walk(self, node: Node | None, env: _Scope, holder: str, cls) -> None:
        """References in a part of the tree visit() does not enter. Adds no call edge."""
        if node is None:
            return
        stack = [node]
        while stack:
            x = stack.pop()
            if x.type in _REF_NODES:
                self.ref_node(x, env, holder, cls)
            if x.type in ("string", "template_string", "comment", "regex"):
                if x.type != "template_string":
                    continue
            stack.extend(reversed(x.children))

    def ref_signature(self, fn: Node, env: _Scope, holder: str, cls) -> None:
        """Parameter types and defaults, return type and type parameters of a function, method or arrow."""
        for fld in ("type_parameters", "parameters", "return_type"):
            self.ref_walk(fn.child_by_field_name(fld), env, holder, cls)
        if fn.type == "arrow_function" and fn.child_by_field_name("parameters") is None:
            pass

    # ---------- walk ----------
    def run(self) -> None:
        env = _Scope()
        for top in self.f.root.children:
            try:
                self.visit(top, env, "<module>", None, False)
            except RecursionError:  # nested deeper than the walker can follow: keep the edges found so far
                self.ctx.graph.unresolved += 1

    # ---------- JSDoc types (plain JavaScript) ----------
    def jsdoc_text(self, fn: Node | None) -> str:
        return _jsdoc_block(self.src, fn)

    def jsdoc_ref(self, text: str, rel: str | None = None, owner=None):
        """`{Option}`, `{?Option}`, `{Option|undefined}`, `{Promise<Option>}` -> a class reference, or None."""
        rel = rel or self.f.rel
        text = text.strip().lstrip("?!").rstrip("=").strip()
        if text == "this":
            return ("C", owner[0], owner[1]) if owner else None
        parts = [x.strip() for x in re.split(r"\|", text) if x.strip() and x.strip() not in ("undefined", "null", "void")]
        if len(parts) != 1:
            return None
        t = parts[0]
        m = re.fullmatch(r"(?:Array|ReadonlyArray|Set)<(.+)>", t) or re.fullmatch(r"(.+)\[\]", t)
        if m:
            inner = self.jsdoc_ref(m.group(1), rel, owner)
            return ("A", inner) if inner and inner[0] == "C" else None
        m = re.fullmatch(r"Promise<(.+)>", t)
        if m:
            inner = self.jsdoc_ref(m.group(1), rel, owner)
            return ("P", inner) if inner else None
        if not re.fullmatch(r"[A-Za-z_$][\w$]*", t):
            return None
        hit = self.module_lookup(rel, t)
        return ("C", hit[1], hit[2]) if hit and hit[0] == "class" else None

    def jsdoc_params(self, fn: Node | None) -> dict:
        doc = self.jsdoc_text(fn)
        if not doc:
            return {}
        out = {}
        for m in re.finditer(r"@param\s+\{([^}]+)\}\s+\[?([\w$]+)", doc):
            ref = self.jsdoc_ref(m.group(1))
            if ref:
                out[m.group(2)] = ref
        return out

    def bind_params(self, params: Node | None, env: _Scope) -> None:
        docs = self.jsdoc_params(params.parent) if params is not None and self.f.rel.endswith((".js", ".jsx", ".mjs", ".cjs")) else {}
        for p in (params.named_children if params is not None else []):
            pat = p.child_by_field_name("pattern") if p.type in ("required_parameter", "optional_parameter") else p
            if pat is None:
                continue
            ty = self.type_ref(p.child_by_field_name("type")) if p.type in ("required_parameter", "optional_parameter") else None
            if pat.type == "identifier":
                env.vars[_t(self.src, pat)] = ty or docs.get(_t(self.src, pat))
            elif pat.type in ("object_pattern", "array_pattern", "rest_pattern", "assignment_pattern"):
                for ident in self.pattern_names(pat):
                    env.vars[ident] = None

    def pattern_names(self, pat: Node) -> list[str]:
        out = []
        stack = [pat]
        while stack:
            n = stack.pop()
            if n.type in ("identifier", "shorthand_property_identifier_pattern"):
                out.append(_t(self.src, n))
            elif n.type in ("pair_pattern",):
                v = n.child_by_field_name("value")
                if v is not None:
                    stack.append(v)
            else:
                stack.extend(n.named_children)
        return out

    def visit(self, n: Node, env: _Scope, caller: str, cls, in_fn_expr: bool) -> None:
        """cls: (rel, name) of the enclosing class for `this`, or None."""
        t = n.type
        src = self.src
        if t in _REF_NODES:
            self.ref_node(n, env, caller, None if in_fn_expr else cls)
            if not n.named_children:
                return
        if t in ("interface_declaration", "type_alias_declaration", "function_signature"):
            # types only: no call can sit in one, so nothing but references is read here
            nm = n.child_by_field_name("name")
            self.ref_walk(n, env, _t(src, nm) if nm is not None else caller, None)
            return
        if t == "export_statement":
            for c in n.children:
                self.visit(c, env, caller, cls, in_fn_expr)
            return
        if t in ("class_declaration", "abstract_class_declaration", "class"):
            nm = n.child_by_field_name("name")
            cname = _t(src, nm) if nm is not None else None
            cref = (self.f.rel, cname) if cname and cname in self.f.classes else None
            holder_c = cname or caller
            for c in n.children:
                if c.type == "class_heritage":
                    self.visit(c, env, caller, cls, in_fn_expr)
                elif c.type in ("decorator", "type_parameters"):
                    self.ref_walk(c, env, holder_c, cref)
            body = n.child_by_field_name("body")
            for m in (body.children if body is not None else []):
                if m.type in ("method_definition", "public_field_definition", "field_definition") and m.child_by_field_name("name") is None:
                    continue
                if m.type == "decorator":
                    self.ref_walk(m, env, holder_c, cref)
                elif m.type in ("method_signature", "abstract_method_signature", "index_signature"):
                    mn = m.child_by_field_name("name")
                    self.ref_walk(m, env, f"{cname}.{_t(src, mn)}" if cname and mn is not None else holder_c, cref)
                if m.type == "method_definition":
                    mname = _t(src, m.child_by_field_name("name"))
                    inner = env.child()
                    self.bind_params(m.child_by_field_name("parameters"), inner)
                    b = m.child_by_field_name("body")
                    qual = f"{cname}.{mname}" if cname else mname
                    self.ref_signature(m, inner, qual, cref)
                    if b is not None:
                        self.visit(b, inner, qual, cref, False)
                elif m.type in ("public_field_definition", "field_definition"):
                    v = m.child_by_field_name("value")
                    fname = _t(src, m.child_by_field_name("name"))
                    qual = f"{cname}.{fname}" if cname else fname
                    for c in m.children:
                        if c.type == "decorator":
                            self.ref_walk(c, env, qual, cref)
                    self.ref_walk(m.child_by_field_name("type"), env, qual, cref)
                    if v is not None:
                        if v.type in ("arrow_function",):
                            inner = env.child()
                            self.bind_params(v.child_by_field_name("parameters"), inner)
                            self.ref_signature(v, inner, qual, cref)
                            body_n = v.child_by_field_name("body")
                            if body_n is not None:
                                self.visit(body_n, inner, qual, cref, False)
                        else:
                            self.visit(v, env, qual, cref, False)
            return
        if t in ("function_declaration", "generator_function_declaration"):
            nm = n.child_by_field_name("name")
            name = _t(src, nm) if nm is not None else caller
            inner = env.child()
            self.bind_params(n.child_by_field_name("parameters"), inner)
            self.ref_signature(n, inner, name if caller == "<module>" else caller, None)
            b = n.child_by_field_name("body")
            if b is not None:
                self.visit(b, inner, name if caller == "<module>" else caller, None, True)
            return
        if t in ("function_expression", "function", "generator_function"):
            inner = env.child()
            self.bind_params(n.child_by_field_name("parameters"), inner)
            self.apply_callback_hint(n, n.child_by_field_name("parameters"), inner)
            self.ref_signature(n, inner, caller, None)
            b = n.child_by_field_name("body")
            if b is not None:
                self.visit(b, inner, caller, None, True)
            return
        if t == "arrow_function":
            inner = env.child()
            params = n.child_by_field_name("parameters")
            if params is None:
                p = n.child_by_field_name("parameter")
                if p is not None and p.type == "identifier":
                    inner.vars[_t(src, p)] = None
            else:
                self.bind_params(params, inner)
            self.apply_callback_hint(n, params, inner)
            self.ref_signature(n, inner, caller, None if in_fn_expr else cls)
            b = n.child_by_field_name("body")
            if b is not None:
                self.visit(b, inner, caller, cls, in_fn_expr)
            return
        if t in ("statement_block", "for_statement", "for_in_statement", "switch_statement", "catch_clause", "switch_case", "switch_default"):
            env = env.child()
            if t == "statement_block":
                for c in n.children:
                    d = c.child_by_field_name("declaration") if c.type == "export_statement" else c
                    if d is not None and d.type in ("function_declaration", "generator_function_declaration"):
                        nm_ = d.child_by_field_name("name")
                        if nm_ is not None:
                            env.vars[_t(src, nm_)] = ("F", nm_.start_point[0] + 1, d.child_by_field_name("return_type"))
            if t == "catch_clause":
                p = n.child_by_field_name("parameter")
                if p is not None:
                    for nm_ in self.pattern_names(p):
                        env.vars[nm_] = None
            if t == "for_in_statement":
                left = n.child_by_field_name("left")
                right = n.child_by_field_name("right")
                is_of = any(c.type == "of" for c in n.children)
                rt = self.type_of(right, env, cls) if is_of and right is not None else None
                if left is not None:
                    for nm_ in self.pattern_names(left):
                        env.vars[nm_] = rt[1] if rt and rt[0] == "A" and left.type == "identifier" else None
        if t in ("lexical_declaration", "variable_declaration"):
            for vd in n.children:
                if vd.type != "variable_declarator":
                    continue
                self.cur_class = None if in_fn_expr else cls
                val = vd.child_by_field_name("value")
                name_n = vd.child_by_field_name("name")
                is_fn = val is not None and val.type in _FN_VALUE
                holder_v = _t(src, name_n) if is_fn and caller == "<module>" and name_n is not None and name_n.type == "identifier" else caller
                self.ref_walk(vd.child_by_field_name("type"), env, holder_v, None if in_fn_expr else cls)
                if val is not None:
                    self.visit(val, env, holder_v, cls, in_fn_expr)
                if name_n is None:
                    continue
                if val is not None and val.type == "call_expression" and _t(src, val.child_by_field_name("function")) == "require":
                    # `const x = require("./m")` is an import: a local variable of the same name would shadow the binding
                    names = [_t(src, name_n)] if name_n.type == "identifier" else self.pattern_names(name_n)
                    for nm_ in names:
                        if nm_ not in self.f.bindings:
                            env.vars[nm_] = None
                    continue
                if name_n.type == "identifier" and is_fn:
                    env.vars[_t(src, name_n)] = ("F", name_n.start_point[0] + 1, val.child_by_field_name("return_type"))
                elif name_n.type == "identifier":
                    ann = vd.child_by_field_name("type")
                    ty = self.type_ref(ann) if ann is not None else (self.type_of(val, env) if val is not None else None)
                    env.vars[_t(src, name_n)] = ty
                else:
                    for nm_ in self.pattern_names(name_n):
                        env.vars[nm_] = None
            return
        if t == "call_expression":
            self.one_call(n, env, caller, cls, in_fn_expr)
            self.callback_hints(n, env, cls)
        elif t == "new_expression":
            self.one_new(n, env, caller)
        for c in n.children:
            self.visit(c, env, caller, cls, in_fn_expr)

    def callback_hints(self, call: Node, env: _Scope, cls) -> None:
        """`xs.forEach(x => ...)` where xs is an array of a repository class: x is that class."""
        fn = call.child_by_field_name("function")
        if fn is None or fn.type != "member_expression":
            return
        pn = fn.child_by_field_name("property")
        if pn is None or _t(self.src, pn) not in _ARR_CALLBACK:
            return
        self.cur_class = cls if self.cur_class is None else self.cur_class
        recv = self.type_of(fn.child_by_field_name("object"), env, cls)
        if not recv or recv[0] != "A":
            return
        args = call.child_by_field_name("arguments")
        hints = self.ctx.__dict__.setdefault("cb_hints", {})
        for a in (args.named_children if args is not None else []):
            if a.type in ("arrow_function", "function_expression", "function"):
                hints[a.start_byte] = recv[1]

    def apply_callback_hint(self, fn_node: Node, params: Node | None, env: _Scope) -> None:
        hint = self.ctx.__dict__.get("cb_hints", {}).get(fn_node.start_byte)
        if hint is None:
            return
        first = None
        if params is None:
            first = fn_node.child_by_field_name("parameter")
        else:
            first = next((p for p in params.named_children), None)
            if first is not None and first.type in ("required_parameter", "optional_parameter"):
                if first.child_by_field_name("type") is not None:
                    return
                first = first.child_by_field_name("pattern")
        if first is not None and first.type == "identifier" and env.vars.get(_t(self.src, first)) is None:
            env.vars[_t(self.src, first)] = hint

    # ---------- typing ----------
    def type_of(self, e: Node | None, env: _Scope, cls=None, depth: int = 0):
        if e is None or depth > 5:
            return None
        t = e.type
        src = self.src
        if t in ("parenthesized_expression", "non_null_expression", "satisfies_expression"):
            return self.type_of(e.named_children[0] if e.named_children else None, env, cls, depth + 1)
        if t == "as_expression":
            tn = e.named_children[-1] if e.named_children else None
            return self.type_ref(tn) if tn is not None and tn.type != "as_const" else None
        if t == "await_expression":
            r = self.type_of(e.named_children[0] if e.named_children else None, env, cls, depth + 1)
            return r[1] if r and r[0] == "P" else (r if r and r[0] == "C" else None)
        if t == "new_expression":
            pair = self.resolve_class_expr(e.child_by_field_name("constructor"), env)
            return ("C", pair[0], pair[1]) if pair else None
        if t == "identifier":
            n = _t(src, e)
            found, ty = env.lookup(n)
            if found:
                return None if ty and ty[0] == "F" else ty
            return self.var_type(self.f.rel, n, depth)
        if t == "member_expression":
            obj = e.child_by_field_name("object")
            prop = _t(src, e.child_by_field_name("property"))
            if obj is not None and obj.type == "this":
                return self.field_type(self.cur_class, prop) if self.cur_class else None
            hit = self.resolve_member_chain(e, env)
            if hit and hit[0] == "var":
                return self.var_type(hit[1], hit[2], depth)
            recv = self.type_of(obj, env, cls, depth + 1)
            if recv and recv[0] == "C":
                return self.field_type((recv[1], recv[2]), prop)
            return None
        if t == "subscript_expression":
            obj = e.child_by_field_name("object")
            r = self.type_of(obj, env, cls, depth + 1) if obj is not None else None
            return r[1] if r and r[0] == "A" else None
        if t == "call_expression":
            fn_ = e.child_by_field_name("function")
            if fn_ is not None and fn_.type == "member_expression":
                pn = fn_.child_by_field_name("property")
                recv_ = self.type_of(fn_.child_by_field_name("object"), env, cls, depth + 1) if pn is not None else None
                if recv_ and recv_[0] == "A":
                    pname = _t(src, pn)
                    if pname in _ARR_KEEP:
                        return recv_
                    if pname in _ARR_ONE:
                        return recv_[1]
            tgt = self.callee_target(e, env, depth + 1)
            if tgt and tgt[4] is not None:
                self.doc_owner = (tgt[0], tgt[1].rsplit(".", 1)[0]) if "." in tgt[1] else None
                return self.type_ref(tgt[4], tgt[5])
            return None
        return None

    def var_type(self, rel: str, name: str, depth: int):
        f = self.ctx.files.get(rel)
        if f is None or name not in f.vars or depth > 4:
            return None
        ann, val = f.vars[name]
        if ann is not None:
            return self.type_ref(ann, rel)
        if val is not None:
            w = self if rel == self.f.rel else _Walker(f, self.ctx)
            return w.type_of(val, _Scope(), None, depth + 1)
        return None

    # ---------- calls ----------
    cur_class = None

    def callee_target(self, call: Node, env: _Scope, depth: int = 0):
        """-> (rel, qual, line, name_node, ret_node, ret_rel) or None."""
        src = self.src
        fn = call.child_by_field_name("function")
        while fn is not None and fn.type in ("parenthesized_expression", "non_null_expression"):
            fn = fn.named_children[0] if fn.named_children else None
        if fn is None:
            return None
        if fn.type == "identifier":
            name = _t(src, fn)
            found, local = env.lookup(name)
            if found:
                if local and local[0] == "F":
                    return (self.f.rel, name, local[1], fn, local[2], self.f.rel)
                return None
            hit = self.cjs_self(self.module_lookup(self.f.rel, name), ("func",))
            if hit and hit[0] == "func":
                tf = self.ctx.files[hit[1]]
                line, ret, _ = tf.funcs[hit[2]]
                return (hit[1], hit[2], line, fn, ret, hit[1])
            return None
        if fn.type != "member_expression":
            return None
        obj = fn.child_by_field_name("object")
        prop_n = fn.child_by_field_name("property")
        if obj is None or prop_n is None or prop_n.type != "property_identifier":
            return None
        prop = _t(src, prop_n)
        if obj.type == "this":
            m = self.find_member(self.cur_class, prop) if self.cur_class else None
            return (m[0], m[1], m[2], prop_n, m[3], m[4]) if m else None
        if obj.type == "super":
            cls = self.ctx.files[self.cur_class[0]].classes.get(self.cur_class[1]) if self.cur_class else None
            if cls is None:
                return None
            hits = []
            for base in cls.bases:
                b = self.base_ref(base, self.cur_class[0])
                if b:
                    h = self.find_member(b, prop)
                    if h:
                        hits.append(h)
            m = hits[0] if len(hits) == 1 else None
            return (m[0], m[1], m[2], prop_n, m[3], m[4]) if m else None
        hit = self.resolve_member_chain(fn, env)
        if hit and hit[0] == "func":
            tf = self.ctx.files[hit[1]]
            line, ret, _ = tf.funcs[hit[2]]
            return (hit[1], hit[2], line, prop_n, ret, hit[1])
        # static call: Class.method() or ns.Class.method()
        cls_hit = None
        if obj.type == "identifier" and not env.lookup(_t(src, obj))[0]:
            cls_hit = self.module_lookup(self.f.rel, _t(src, obj))
        elif obj.type == "member_expression":
            cls_hit = self.resolve_member_chain(obj, env)
        if cls_hit and cls_hit[0] == "class":
            m = self.find_member((cls_hit[1], cls_hit[2]), prop, static=True)
            if m:
                return (m[0], m[1], m[2], prop_n, m[3], m[4])
            if prop != "init":
                return None
        recv = self.type_of(obj, env, None, depth + 1)
        if recv and recv[0] == "C":
            m = self.find_member((recv[1], recv[2]), prop)
            return (m[0], m[1], m[2], prop_n, m[3], m[4]) if m else None
        if prop == "init":
            # `const X = factory("X", ...)`; `X.init(...)`: the class is made by the factory, so the call runs its code.
            vhit = None
            if obj.type == "identifier" and self.module_scoped(env, _t(src, obj)):
                vhit = self.module_lookup(self.f.rel, _t(src, obj))
            elif obj.type == "member_expression":
                vhit = self.resolve_member_chain(obj, env)
            if vhit and vhit[0] == "class" and vhit[2] in self.ctx.files[vhit[1]].vars:
                vhit = ("var", vhit[1], vhit[2])      # an interface and a const of one name: the const is the value
            if vhit and vhit[0] == "var":
                vf = self.ctx.files.get(vhit[1])
                val = vf.vars.get(vhit[2], (None, None))[1] if vf else None
                if val is not None and val.type == "call_expression":
                    w = self if vf is self.f else _Walker(vf, self.ctx)
                    t2 = w.callee_target(val, _Scope(), depth + 1)
                    if t2 is not None:
                        return (t2[0], t2[1], t2[2], prop_n, None, t2[0])
        return None

    def module_scoped(self, env: _Scope, name: str) -> bool:
        """The name is not shadowed by anything nearer than the module's own scope."""
        s_ = env
        while s_ is not None:
            if name in s_.vars:
                return s_.parent is None
            s_ = s_.parent
        return True

    def is_external(self, fn: Node, env: _Scope) -> bool:
        cur = fn
        while cur is not None and cur.type in ("member_expression", "call_expression", "parenthesized_expression", "non_null_expression"):
            cur = cur.child_by_field_name("object") if cur.type == "member_expression" else (cur.child_by_field_name("function") if cur.type == "call_expression" else (cur.named_children[0] if cur.named_children else None))
        if cur is None or cur.type != "identifier":
            return False
        n = _t(self.src, cur)
        if env.lookup(n)[0]:
            return False
        b = self.f.bindings.get(n)
        return b is not None and b[0] == "ext"

    def one_call(self, call: Node, env: _Scope, caller: str, cls, in_fn_expr: bool) -> None:
        graph = self.ctx.graph
        fn = call.child_by_field_name("function")
        if fn is None or fn.type == "super":
            return
        graph.call_sites += 1
        self.cur_class = None if in_fn_expr else cls
        tgt = self.callee_target(call, env)
        if tgt is None:
            graph.miss(self.is_external(fn, env))
            return
        name_node = tgt[3]
        graph.add(CallEdge(self.f.rel, caller, name_node.start_point[0] + 1, tgt[0], tgt[1], "resolved", tgt[2], name_node.start_point[1]))

    def one_new(self, node: Node, env: _Scope, caller: str) -> None:
        graph = self.ctx.graph
        graph.call_sites += 1
        ctor = node.child_by_field_name("constructor")
        pair = self.resolve_class_expr(ctor, env)
        if pair is None:
            graph.unresolved += 1
            return
        tf = self.ctx.files[pair[0]]
        cls = tf.classes.get(pair[1])
        if cls is None or cls.interface:
            graph.unresolved += 1
            return
        name_node = ctor.child_by_field_name("property") if ctor.type == "member_expression" else ctor
        if cls.ctor_line:
            graph.add(CallEdge(self.f.rel, caller, name_node.start_point[0] + 1, pair[0], f"{pair[1]}.constructor", "resolved", cls.ctor_line, name_node.start_point[1]))
        else:
            graph.add(CallEdge(self.f.rel, caller, name_node.start_point[0] + 1, pair[0], pair[1], "resolved", cls.line, name_node.start_point[1]))
