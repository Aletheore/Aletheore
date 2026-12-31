"""PHP call-edge extraction. A call becomes an edge only when its receiver is pinned by the source: functions by
namespace, `Foo::bar()` / `new Foo` through `use` imports, `self`/`static`/`parent`, `$this->m()`, and `$x->m()` where `$x`
is a typed parameter or was assigned `new Foo`, plus `$this->prop->m()` through a typed property. Methods are looked up
through the class, its traits and its parents. Dynamic calls, untyped variables and union types stay unresolved."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from pathlib import PurePosixPath

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from ..safe_io import read_bytes_or_none
from .model import CallEdge, CallGraph, RefEdge, source_files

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
    methods: dict[str, tuple[str, int, str]] = field(default_factory=dict)  # lower-cased name -> (file, line, name as defined)
    props: dict[str, str] = field(default_factory=dict)  # property -> resolved class fqn
    lex: "_Lex | None" = None
    line: int = 0


@dataclass
class _Lex:
    ns: str
    use: dict[str, str]    # lower-cased alias -> lower-cased class or namespace (PHP names are case-insensitive)
    fuse: dict[str, str] = field(default_factory=dict)  # `use function`: lower-cased alias -> lower-cased function name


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
    functions: dict[str, tuple[str, int, str]] = {}  # lower-cased fqn -> (file, line, name as defined)
    parsed = []
    by_pos: dict[tuple[str, int], _Cls] = {}
    fn_lex: dict[tuple[str, int], _Lex] = {}
    ns_lex: dict[tuple[str, int], _Lex] = {}   # each `namespace` statement -> the names it imports

    def resolve(name: str | None, lex: _Lex, cur: _Cls | None = None) -> str | None:
        if not name or name.lower() in _SCALARS - {"self", "static", "parent"}:
            return None
        low = name.lower()
        if low in ("self", "static"):
            return cur.fqn.lower() if cur else None
        if low == "parent":
            return cur.extends if cur and cur.extends else None
        if name.startswith("\\"):
            return low[1:]
        first, _, rest = low.partition("\\")
        if first in lex.use:
            return lex.use[first] + ("\\" + rest if rest else "")
        return (lex.ns.lower() + "\\" + low) if lex.ns else low

    def collect(src: bytes, rel: str, node: Node, lex: _Lex) -> _Lex:
        for c in node.children:
            t = c.type
            if t == "namespace_definition":
                nm = c.child_by_field_name("name")
                lex = _Lex(_t(src, nm) if nm is not None else "", {}, {})
                ns_lex[(rel, c.start_byte)] = lex
                body = c.child_by_field_name("body")
                if body is not None:
                    collect(src, rel, body, lex)
            elif t == "namespace_use_declaration":
                decl_kind = "function" if any(k.type == "function" for k in c.children) else "const" if any(k.type == "const" for k in c.children) else "class"
                prefix = next((_t(src, k).strip("\\") + "\\" for k in c.named_children if k.type == "namespace_name"), "")
                clauses = [k for k in c.named_children if k.type == "namespace_use_clause"]
                for g in c.named_children:
                    if g.type == "namespace_use_group":
                        clauses += [k for k in g.named_children if k.type == "namespace_use_clause"]
                for cl in clauses:
                    kind = "function" if any(k.type == "function" for k in cl.children) else "const" if any(k.type == "const" for k in cl.children) else decl_kind
                    q = next((k for k in cl.named_children if k.type in ("qualified_name", "name")), None)
                    al = cl.child_by_field_name("alias")
                    if q is not None and kind != "const":
                        full = (prefix + _t(src, q).lstrip("\\")).lower()
                        alias = (_t(src, al) if al is not None else full.rsplit("\\", 1)[-1]).lower()
                        (lex.fuse if kind == "function" else lex.use)[alias] = full
            elif t in ("class_declaration", "interface_declaration", "trait_declaration", "enum_declaration"):
                nm = c.child_by_field_name("name")
                if nm is None:
                    continue
                fqn = (lex.ns + "\\" if lex.ns else "") + _t(src, nm)
                cls = classes.setdefault(fqn.lower(), _Cls(fqn, rel))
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
                            cls.methods.setdefault(_t(src, mn).lower(), (rel, mn.start_point[0] + 1, _t(src, mn)))
                            if _t(src, mn).lower() == "__construct":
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
                    functions.setdefault(((lex.ns + "\\" if lex.ns else "") + _t(src, nm)).lower(), (rel, nm.start_point[0] + 1, _t(src, nm)))
            elif t in ("declaration_list", "compound_statement"):
                collect(src, rel, c, lex)
        return lex

    php_paths = list(source_files(repo, {".php"}))
    composer_manifest = repo / "composer.json"
    if not composer_manifest.is_symlink() and composer_manifest.is_file():
        raw_manifest = read_bytes_or_none(composer_manifest)
        if raw_manifest is not None:
            try:
                manifest = json.loads(raw_manifest.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
                manifest = None
            declared_bins = manifest.get("bin") if isinstance(manifest, dict) else None
            bin_paths = [declared_bins] if isinstance(declared_bins, str) else (
                declared_bins if isinstance(declared_bins, list) else []
            )
            known_paths = {path.relative_to(repo).as_posix() for path in php_paths}
            for bin_path in bin_paths:
                if not isinstance(bin_path, str) or "\\" in bin_path:
                    continue
                relative = PurePosixPath(bin_path)
                if relative.is_absolute() or ".." in relative.parts or not relative.parts:
                    continue
                normalized = relative.as_posix()
                if normalized in known_paths or relative.suffix.casefold() == ".php":
                    continue
                candidate = repo.joinpath(*relative.parts)
                components = [repo.joinpath(*relative.parts[:index]) for index in range(1, len(relative.parts) + 1)]
                if not candidate.is_file() or any(part.is_symlink() for part in components):
                    continue
                php_paths.append(candidate)
                known_paths.add(normalized)

    for path in sorted(php_paths):
        try:
            src = path.read_bytes()
        except OSError:
            continue
        root = _PARSER.parse(src).root_node
        rel = path.relative_to(repo).as_posix()
        parsed.append((rel, src, root))
        ns_lex[(rel, -1)] = _Lex("", {}, {})
        collect(src, rel, root, ns_lex[(rel, -1)])

    def lookup(fqn: str | None, name: str, seen: set | None = None):
        seen = seen if seen is not None else set()
        if not fqn or fqn in seen or fqn not in classes:
            return None
        seen.add(fqn)
        c = classes[fqn]
        if name.lower() in c.methods:
            return c.methods[name.lower()]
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

    _NESTED_SCOPES = (
        "function_definition", "anonymous_function", "arrow_function", "method_declaration",
        "class_declaration", "interface_declaration", "trait_declaration", "enum_declaration",
    )

    def walk(rel: str, src: bytes, meth: Node, cur: _Cls | None, lex: _Lex, cname: str,
             seed_env: dict[str, list[tuple[int, str | None]]] | None = None) -> None:
        # variable -> [(byte offset the binding takes effect, class fqn or None)]; a later assignment of anything else
        # (None) shadows an earlier `new`, and a binding made inside a nested function, closure or class is not seen here
        env: dict[str, list[tuple[int, str | None]]] = {k: list(v) for k, v in seed_env.items()} if seed_env else {}
        params = meth.child_by_field_name("parameters")
        if params is not None:
            for p in params.named_children:
                if p.type in ("simple_parameter", "property_promotion_parameter"):
                    ty = resolve(_named_type(src, p.child_by_field_name("type")), lex, cur)
                    v = p.child_by_field_name("name")
                    if v is not None:
                        env.setdefault(var_name(src, v), []).append((-1, ty))
        body = meth.child_by_field_name("body")
        stack = [body] if body is not None else []
        while stack:
            n = stack.pop()
            if n is not body and n.type in _NESTED_SCOPES:
                continue
            stack.extend(n.children)
            if n.type == "assignment_expression":
                l, r = n.child_by_field_name("left"), n.child_by_field_name("right")
                if l is not None and l.type == "variable_name":
                    ty = None
                    if r is not None and r.type == "object_creation_expression":
                        k = next((x for x in r.named_children if x.type in ("name", "qualified_name")), None)
                        ty = resolve(_t(src, k), lex, cur) if k is not None else None
                    env.setdefault(var_name(src, l), []).append((n.end_byte, ty))
        for entries in env.values():
            entries.sort(key=lambda e: e[0])
        stack = [meth.child_by_field_name("body") or meth]

        def env_type(nm: str, at: int) -> str | None:
            found = None
            for pos, ty in env.get(nm, ()):
                if pos <= at:
                    found = ty
            return found

        def obj_type(o: Node | None, at: int) -> str | None:
            if o is None:
                return None
            if o.type == "variable_name":
                nm = var_name(src, o)
                return (cur.fqn.lower() if cur else None) if nm == "this" else env_type(nm, at)
            if o.type in ("member_access_expression", "nullsafe_member_access_expression"):
                base = obj_type(o.child_by_field_name("object"), at)
                pn = o.child_by_field_name("name")
                return prop_type(base, _t(src, pn)) if base and pn is not None else None
            if o.type == "parenthesized_expression" and o.named_children:
                return obj_type(o.named_children[0], at)
            if o.type == "object_creation_expression":
                k = next((x for x in o.named_children if x.type in ("name", "qualified_name")), None)
                return resolve(_t(src, k), lex, cur) if k is not None else None
            return None

        while stack:
            n = stack.pop()
            if n is not (meth.child_by_field_name("body") or meth) and n.type in _NESTED_SCOPES:
                if n.type == "anonymous_function":
                    use_clause = next((c for c in n.children if c.type == "anonymous_function_use_clause"), None)
                    captured = {}
                    if use_clause is not None:
                        for c in use_clause.named_children:
                            for v in ([c] if c.type == "variable_name" else c.children):
                                if v.type == "variable_name":
                                    nm = var_name(src, v)
                                    captured[nm] = [(-1, env_type(nm, n.start_byte))]
                    walk(rel, src, n, cur, lex, cname, captured)
                elif n.type == "arrow_function":
                    captured = {nm: [(-1, env_type(nm, n.start_byte))] for nm in env}
                    walk(rel, src, n, cur, lex, cname, captured)
                continue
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
                low = raw.lower()
                if low.startswith("\\"):
                    cand = [low[1:]]
                elif "\\" in low:
                    first, _, rest = low.partition("\\")
                    cand = [lex.use[first] + "\\" + rest] if first in lex.use else [(lex.ns.lower() + "\\" if lex.ns else "") + low]
                else:
                    cand = ([lex.fuse[low]] if low in lex.fuse else []) + [(lex.ns.lower() + "\\" if lex.ns else "") + low, low]
                target = next((functions[c] for c in cand if c in functions), None)
                external = target is None
                nm = target[2] if target else _t(src, ident)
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
                    nm = target[2] if target else nm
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
                        nm = target[2] if target else nm
                    elif fq and sc.type != "relative_scope":
                        external = True
                else:
                    ty = obj_type(n.child_by_field_name("object"), n.start_byte)
                    if ty and ty in classes:
                        target = lookup(ty, nm)
                        nm = target[2] if target else nm
                    elif ty:
                        external = True
            if target is None:
                graph.miss(external)
                continue
            graph.add(CallEdge(rel, cname, ident.start_point[0] + 1, target[0], nm, "resolved", target[1], ident.start_point[1]))

    for rel, src, root in parsed:
        stack = [(root, _Lex("", {}, {}), None)]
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

    _PhpRefs(graph, parsed, classes, functions, ns_lex, by_pos, resolve, lookup).run()

    # Module-level calls are needed to trace executable PHP scripts (for
    # example Composer bins) into repository-local functions. Restrict this
    # pass to statically named functions with a unique indexed definition;
    # dynamic callables and external functions remain unresolved.
    def add_module_calls(rel: str, src: bytes, top: Node, lex: _Lex) -> None:
        stack = [top]
        nested = {
            "function_definition", "method_declaration", "anonymous_function", "arrow_function",
            "class_declaration", "interface_declaration", "trait_declaration", "enum_declaration",
        }
        while stack:
            node = stack.pop()
            if node.type in nested:
                continue
            if node.type == "function_call_expression":
                function = node.child_by_field_name("function")
                if function is not None and function.type in {"name", "qualified_name"}:
                    raw_name = _t(src, function)
                    folded = raw_name.lower()
                    if folded.startswith("\\"):
                        candidates = [folded[1:]]
                    elif "\\" in folded:
                        first, _, rest = folded.partition("\\")
                        candidates = [
                            lex.fuse[first] + "\\" + rest
                            if first in lex.fuse else (lex.ns.lower() + "\\" if lex.ns else "") + folded
                        ]
                    else:
                        candidates = [
                            candidate for candidate in (
                                lex.fuse.get(folded),
                                (lex.ns.lower() + "\\" if lex.ns else "") + folded,
                                folded,
                            ) if candidate is not None
                        ]
                    targets = {functions[candidate] for candidate in candidates if candidate in functions}
                    if len(targets) == 1:
                        callee_file, callee_line, callee_name = next(iter(targets))
                        ident = function.named_children[-1] if function.type == "qualified_name" else function
                        graph.add(CallEdge(
                            rel, "<module>", ident.start_point[0] + 1, callee_file, callee_name,
                            "resolved", callee_line, ident.start_point[1],
                        ))
            stack.extend(reversed(node.named_children))

    for rel, src, root in parsed:
        current_lex = ns_lex[(rel, -1)]
        for child in root.named_children:
            if child.type == "namespace_definition":
                namespace_lex = ns_lex.get((rel, child.start_byte), current_lex)
                body = child.child_by_field_name("body")
                if body is not None:
                    add_module_calls(rel, src, body, namespace_lex)
                else:
                    current_lex = namespace_lex
                continue
            add_module_calls(rel, src, child, current_lex)


# A class, interface, trait or enum named where PHP's grammar can only mean a class is a type_ref: parameter, return and
# property types, `new Foo`, `Foo::m()`, `Foo::K`, `Foo::$p`, `instanceof Foo`, `catch (Foo $e)`, `#[Foo]`. `extends`,
# `implements` and a trait `use` are inherits. A callable that names a method or function is a value_ref:
# `[$this, 'm']`, `[self::class, 'm']`, `[Foo::class, 'm']`, `'Foo::m'`, and a function name in a string passed to a
# builtin that takes a callable. Names resolve through the file's namespace and `use` imports, as the calls do.
# `self` and `static` name the class the code is in, and `parent` the class it extends.
_CLASS_SLOT = {"named_type", "object_creation_expression", "attribute"}
_INHERIT_SLOT = {"base_clause", "class_interface_clause", "use_declaration"}
_CALLABLE_FUNCS = {"array_map": (0,), "array_filter": (1,), "array_walk": (1,), "array_walk_recursive": (1,), "array_reduce": (1,),
                   "usort": (1,), "uasort": (1,), "uksort": (1,), "call_user_func": (0,), "call_user_func_array": (0,),
                   "is_callable": (0,), "register_shutdown_function": (0,), "set_error_handler": (0,),
                   "set_exception_handler": (0,), "spl_autoload_register": (0,), "iterator_apply": (1,),
                   "preg_replace_callback": (1,), "fromcallable": (0,), "forward_static_call": (0,),
                   "forward_static_call_array": (0,), "ob_start": (0,), "array_udiff": (), "header_register_callback": (0,)}


class _PhpRefs:
    def __init__(self, graph, parsed, classes, functions, ns_lex, by_pos, resolve, lookup):
        self.graph, self.parsed, self.classes, self.functions = graph, parsed, classes, functions
        self.ns_lex, self.by_pos, self.resolve, self.lookup = ns_lex, by_pos, resolve, lookup
        self.seen: set = set()

    def run(self) -> None:
        for rel, src, root in self.parsed:
            lex = self.ns_lex[(rel, -1)]
            for c in root.children:
                if c.type == "namespace_definition":
                    lex = self.ns_lex.get((rel, c.start_byte), lex)
                    body = c.child_by_field_name("body")
                    if body is not None:
                        self.walk(rel, src, body, self.ns_lex.get((rel, c.start_byte), lex), None, "<module>")
                        lex = self.ns_lex[(rel, -1)]
                    continue
                self.walk(rel, src, c, lex, None, "<module>")

    def emit(self, rel, holder, node, fq, kind) -> None:
        cls = self.classes[fq]
        key = (rel, node.start_byte, fq, kind)
        if key in self.seen:
            return
        self.seen.add(key)
        self.graph.ref(RefEdge(rel, holder, node.start_point[0] + 1, cls.rel, cls.fqn, kind, "resolved", cls.line + 1,
                               node.start_point[1]))

    def name_ref(self, rel, src, n, lex, cur, holder, kind) -> None:
        raw = _t(src, n)
        if raw.lower() in _SCALARS - {"self", "static", "parent"}:
            return
        fq = self.resolve(raw, lex, cur)
        if fq in self.classes:
            last = n.named_children[-1] if n.type == "qualified_name" and n.named_children else n
            self.emit(rel, holder, last, fq, kind)
        else:
            self.graph.ref_miss(True)

    def walk(self, rel, src, top, lex, cur, holder) -> None:
        stack = [(top, cur, holder)]
        while stack:
            n, cur, holder = stack.pop()
            t = n.type
            if t in ("comment", "namespace_use_declaration", "namespace_definition"):
                continue
            if t in ("class_declaration", "interface_declaration", "trait_declaration", "enum_declaration"):
                nm = n.child_by_field_name("name")
                found = self.by_pos.get((rel, nm.start_point[0])) if nm is not None else None
                if found is not None:
                    cur, holder = found, found.fqn.rsplit("\\", 1)[-1]
                    lex = found.lex or lex
                stack.extend((c, cur, holder) for c in reversed(n.children)
                             if nm is None or (c.start_byte, c.end_byte) != (nm.start_byte, nm.end_byte))
                continue
            if t == "method_declaration" and cur is not None:
                mn = n.child_by_field_name("name")
                h = cur.fqn.rsplit("\\", 1)[-1] + "." + _t(src, mn) if mn is not None else holder
                stack.extend((c, cur, h) for c in reversed(n.children) if mn is None or c.start_byte != mn.start_byte)
                continue
            if t == "function_definition":
                mn = n.child_by_field_name("name")
                h = _t(src, mn) if mn is not None else holder
                stack.extend((c, cur, h) for c in reversed(n.children) if mn is None or c.start_byte != mn.start_byte)
                continue
            if t in ("name", "qualified_name", "relative_scope"):
                kind = self.slot(n)
                if kind:
                    self.name_ref(rel, src, n, lex, cur, holder, kind)
                continue
            if t == "array_creation_expression":
                self.array_callable(rel, src, n, lex, cur, holder)
            elif t in ("string", "encapsed_string"):
                self.string_callable(rel, src, n, lex, cur, holder)
            stack.extend((c, cur, holder) for c in reversed(n.children))

    @staticmethod
    def slot(n) -> str | None:
        p = n.parent
        if p is None:
            return None
        pt = p.type
        if pt in _CLASS_SLOT:
            if pt == "attribute" or pt == "named_type":
                return "type_ref"
            return "type_ref" if p.named_children and p.named_children[0].start_byte == n.start_byte else None
        if pt == "type_list":
            return "type_ref"
        if pt in _INHERIT_SLOT:
            return "inherits"
        if pt in ("scoped_call_expression", "scoped_property_access_expression"):
            sc = p.child_by_field_name("scope")
            return "type_ref" if sc is not None and sc.start_byte == n.start_byte else None
        if pt == "class_constant_access_expression":
            return "type_ref" if p.named_children and p.named_children[0].start_byte == n.start_byte else None
        if pt == "binary_expression":
            r, op = p.child_by_field_name("right"), p.child_by_field_name("operator")
            return "type_ref" if r is not None and r.start_byte == n.start_byte and op is not None and op.type == "instanceof" else None
        if pt == "use_instead_of_clause":
            return "type_ref"
        return None

    # -- callables --
    @staticmethod
    def literal(src, n) -> str | None:
        if n.type not in ("string", "encapsed_string"):
            return None
        kids = [c for c in n.named_children if c.type != "string_content"]
        if kids:                                    # interpolated
            return None
        return "".join(_t(src, c) for c in n.named_children)

    def class_of(self, src, n, lex, cur):
        """The class a callable's first element names: `$this`, `self::class`, `static::class`, `Foo::class`."""
        if n.type == "variable_name" and _t(src, n) == "$this":
            return cur.fqn.lower() if cur else None
        if n.type == "class_constant_access_expression" and len(n.named_children) == 2 \
                and _t(src, n.named_children[1]).lower() == "class":
            sc = n.named_children[0]
            return self.resolve(_t(src, sc), lex, cur)
        return None

    def method_value(self, rel, holder, node, fq, name) -> None:
        tgt = self.lookup(fq, name) if fq in self.classes else None
        if tgt is None:
            self.graph.ref_miss(fq not in self.classes)
            return
        key = (rel, node.start_byte, tgt, "value_ref")
        if key in self.seen:
            return
        self.seen.add(key)
        self.graph.ref(RefEdge(rel, holder, node.start_point[0] + 1, tgt[0], tgt[2], "value_ref", "resolved", tgt[1],
                               node.start_point[1]))

    def array_callable(self, rel, src, n, lex, cur, holder) -> None:
        els = [c for c in n.named_children if c.type == "array_element_initializer"]
        if len(els) != 2 or len(els[0].named_children) != 1 or len(els[1].named_children) != 1:
            return
        fq = self.class_of(src, els[0].named_children[0], lex, cur)
        name = self.literal(src, els[1].named_children[0])
        if fq and name and name.isidentifier():
            self.method_value(rel, holder, els[1].named_children[0], fq, name)

    def string_callable(self, rel, src, n, lex, cur, holder) -> None:
        text = self.literal(src, n)
        if not text:
            return
        if "::" in text:                             # 'Foo\Bar::method' (strings are always fully qualified)
            cls, _, meth = text.partition("::")
            if meth.isidentifier() and all(p.isidentifier() for p in cls.strip("\\").split("\\")):
                self.method_value(rel, holder, n, cls.strip("\\").lower(), meth)
            return
        arg = n.parent
        call = arg.parent.parent if arg is not None and arg.type == "argument" and arg.parent is not None else None
        if call is None or call.type not in ("function_call_expression", "scoped_call_expression"):
            return
        fname = call.child_by_field_name("function") if call.type == "function_call_expression" else call.child_by_field_name("name")
        if fname is None:
            return
        slots = _CALLABLE_FUNCS.get(_t(src, fname).rsplit("\\", 1)[-1].lower())
        args = [c for c in arg.parent.named_children if c.type == "argument"]
        if slots is None or not any(i < len(args) and args[i].start_byte == arg.start_byte for i in slots):
            return
        tgt = self.functions.get(text.strip("\\").lower())
        if tgt is None:
            return
        key = (rel, n.start_byte, tgt, "value_ref")
        if key not in self.seen:
            self.seen.add(key)
            self.graph.ref(RefEdge(rel, holder, n.start_point[0] + 1, tgt[0], tgt[2], "value_ref", "resolved", tgt[1],
                                   n.start_point[1]))
