"""Express router mounts resolved across files, and `route()` chains.

`router.get('/:id', h)` in routes/users.js is reachable at the prefix the router is mounted under, written elsewhere:
`app.use('/users', usersRouter)`. This follows a mount through
  * CommonJS (`require('./x')`, destructured `const { a, b: c } = require('./x')`, `require('./x').name`,
    `module.exports = router | { a, b } | function factory`, `exports.name = router`) and ES modules
    (`import x`, `import { a as b }`, `export default`, `export const router = Router()`, `export { a }`),
  * a router built and returned by a factory function (`app.use('/shop', makeShop())`),
  * nesting (`parent.use('/reports', reports)`; prefixes compose) and a router mounted at several prefixes.
A mount whose prefix is not a string literal marks the routes behind it `unresolved`; a mount whose router cannot be
found in the repository (a package, a computed value) stays reported as the unresolved `use` it always was.
"""

from __future__ import annotations

from typing import Callable

from tree_sitter import Node

UNKNOWN = "\0unknown"
_VERBS = ("get", "post", "put", "delete", "del", "patch", "all")  # `del` is koa-router's (and Restify's) spelling of delete


def _verb(name: str) -> str:
    return "DELETE" if name == "del" else "ANY" if name == "all" else name.upper()
_ROUTER_FACTORY_NAMES = ("Router", "express.Router")


def _text(source: bytes, node: Node | None) -> str:
    return source[node.start_byte:node.end_byte].decode(errors="ignore") if node is not None else ""


def _string(source: bytes, node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type == "string":
        return _text(source, node)[1:-1]
    if node.type == "template_string" and not any(c.type == "template_substitution" for c in node.children):
        return _text(source, node)[1:-1]
    return None


def _walk(root: Node):
    stack = [root]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(n.children))


def join_path(prefix: str, path: str) -> str:
    if not prefix:
        return path
    joined = prefix.rstrip("/") + "/" + path.lstrip("/")
    return joined if joined.startswith("/") else "/" + joined


_CHAINABLE = frozenset({"use", "get", "post", "put", "delete", "patch", "all", "param"})


def _unwrap_chain(source: bytes, value: Node | None) -> Node | None:
    """`Router().use(a).use(b)` -> the `Router()` call at its base (a router's own methods return the router)."""
    while value is not None and value.type == "call_expression":
        function = value.child_by_field_name("function")
        if function is not None and function.type == "member_expression" and _text(
            source, function.child_by_field_name("property")
        ) in _CHAINABLE:
            value = function.child_by_field_name("object")
        else:
            break
    return value


def _router_kind(source: bytes, value: Node | None) -> str | None:
    value = _unwrap_chain(source, value)
    if value is None or value.type != "call_expression":
        return None
    function_node = value.child_by_field_name("function")
    function = _text(source, function_node)
    if function == "express" or (
        function_node is not None and function_node.type == "call_expression"
        and _text(source, function_node.child_by_field_name("function")) == "require"
        and "express" in _text(source, function_node.child_by_field_name("arguments"))
    ):  # express() and require('express')()
        return "app"
    if function in _ROUTER_FACTORY_NAMES or function.endswith(".Router"):
        return "router"
    return None


def _returned_router(source: bytes, function_node: Node, routers: set[str]) -> str | None:
    local = set()
    for n in _walk(function_node):
        if n.type == "variable_declarator":
            name = n.child_by_field_name("name")
            if name is not None and name.type == "identifier" and _router_kind(source, n.child_by_field_name("value")):
                local.add(_text(source, name))
    for n in _walk(function_node):
        if n.type == "return_statement":
            value = next((c for c in n.named_children), None)
            if value is not None and value.type == "identifier" and _text(source, value) in (local | routers):
                return _text(source, value)
    return None


def _chain_owner(source: bytes, call: Node) -> str | None:
    """The name a fluent chain's router goes by: the variable it initialises, or `<default>` when the chain is
    exported directly (`export default Router().use(...)`, `module.exports = Router().use(...)`)."""
    top = call
    while (
        top.parent is not None and top.parent.type == "member_expression"
        and top.parent.parent is not None and top.parent.parent.type == "call_expression"
        and top.parent.child_by_field_name("object") == top
    ):
        top = top.parent.parent
    parent = top.parent
    if parent is None:
        return None
    if parent.type == "variable_declarator":
        name = parent.child_by_field_name("name")
        return _text(source, name) if name is not None and name.type == "identifier" else None
    if parent.type == "export_statement" or (
        parent.type == "assignment_expression" and _text(source, parent.child_by_field_name("left")) == "module.exports"
    ):
        return "<default>"
    return None


def collect_file_facts(root: Node, source: bytes, rel_path: str, resolve_module: Callable[[str], str | None]) -> dict:
    routers: dict[str, str] = {}
    functions: dict[str, str] = {}
    exports: dict[str, tuple[str, str]] = {}
    imports: dict[str, tuple[str, str]] = {}
    reexports: dict[str, tuple[str, str]] = {}  # exported name -> (file, name there) for `export { a as b } from './x'`
    star_reexports: list[str] = []  # files named by `export * from './x'`
    mounts: list[dict] = []

    for n in _walk(root):
        if n.type == "variable_declarator":
            name, value = n.child_by_field_name("name"), n.child_by_field_name("value")
            if name is not None and name.type == "identifier":
                kind = _router_kind(source, value)
                if kind:
                    routers[_text(source, name)] = kind
    for n in _walk(root):
        # function name -> the router it returns
        if n.type == "function_declaration":
            name = n.child_by_field_name("name")
            var = _returned_router(source, n, set(routers))
            if name is not None and var:
                functions[_text(source, name)] = var
        elif n.type == "variable_declarator":
            name, value = n.child_by_field_name("name"), n.child_by_field_name("value")
            if name is not None and name.type == "identifier" and value is not None and value.type in ("arrow_function", "function_expression", "function"):
                var = _returned_router(source, value, set(routers))
                if var:
                    functions[_text(source, name)] = var

    for n in _walk(root):
        # const users = makeRouter(): a variable holding what a local factory function returns is that router
        if n.type == "variable_declarator":
            name, value = n.child_by_field_name("name"), n.child_by_field_name("value")
            if name is not None and name.type == "identifier" and value is not None and value.type == "call_expression":
                callee = value.child_by_field_name("function")
                if callee is not None and callee.type == "identifier" and _text(source, callee) in functions \
                        and _text(source, name) not in routers:
                    routers[_text(source, name)] = routers.get(functions[_text(source, callee)], "router")

    def local_target(node: Node | None) -> tuple[str, str] | None:
        if node is None:
            return None
        if node.type == "identifier":
            name = _text(source, node)
            if name in routers:
                return ("router", name)
            if name in functions:
                return ("factory", name)
        if node.type == "call_expression" and _router_kind(source, node):
            routers.setdefault("<default>", "router")  # an unnamed router exported directly
            return ("router", "<default>")
        if node.type in ("function_expression", "function", "arrow_function", "function_declaration"):
            var = _returned_router(source, node, set(routers))
            if var:
                nm = node.child_by_field_name("name")
                key = _text(source, nm) if nm is not None else "<anonymous>"
                functions[key] = var
                return ("factory", key)
        return None

    for n in _walk(root):
        # ---- exports
        if n.type == "assignment_expression":
            left, right = n.child_by_field_name("left"), n.child_by_field_name("right")
            left_text = _text(source, left)
            if left_text == "module.exports":
                if right is not None and right.type == "object":
                    for p in right.named_children:
                        if p.type == "shorthand_property_identifier":
                            t = local_target(p)
                            if t is None:
                                nm = _text(source, p)
                                t = ("router", nm) if nm in routers else ("factory", nm) if nm in functions else None
                            if t:
                                exports[_text(source, p)] = t
                        elif p.type == "pair":
                            key, val = p.child_by_field_name("key"), p.child_by_field_name("value")
                            t = local_target(val)
                            if t and key is not None:
                                exports[_text(source, key)] = t
                else:
                    t = local_target(right)
                    if t:
                        exports["default"] = t
            elif left_text.startswith(("exports.", "module.exports.")):
                t = local_target(right)
                if t:
                    exports[left_text.rsplit(".", 1)[1]] = t
        elif n.type == "export_statement" and n.child_by_field_name("source") is not None:
            spec = _string(source, n.child_by_field_name("source"))
            file = resolve_module(spec) if spec else None
            if file:
                clause = next((c for c in n.children if c.type == "export_clause"), None)
                if clause is None:
                    if not any(c.type == "namespace_export" for c in n.children):  # `export * as ns from` names a namespace
                        star_reexports.append(file)
                else:
                    for part in clause.named_children:
                        if part.type == "export_specifier":
                            nm, alias = part.child_by_field_name("name"), part.child_by_field_name("alias")
                            if nm is not None:
                                reexports[_text(source, alias or nm)] = (file, _text(source, nm))
        elif n.type == "export_statement":
            default = any(c.type == "default" for c in n.children)
            declaration = n.child_by_field_name("declaration")
            value = n.child_by_field_name("value")
            if default:
                t = local_target(value or declaration)
                if t:
                    exports["default"] = t
            if declaration is not None:
                if declaration.type == "function_declaration":
                    nm = declaration.child_by_field_name("name")
                    t = local_target(declaration)
                    if t and nm is not None and not default:
                        exports[_text(source, nm)] = t
                elif declaration.type == "lexical_declaration":
                    for d in declaration.named_children:
                        if d.type == "variable_declarator":
                            nm = d.child_by_field_name("name")
                            if nm is not None and nm.type == "identifier":
                                t = local_target(nm)
                                if t:
                                    exports[_text(source, nm)] = t
            for c in n.children:
                if c.type == "export_clause":
                    for spec in c.named_children:
                        if spec.type == "export_specifier":
                            nm, alias = spec.child_by_field_name("name"), spec.child_by_field_name("alias")
                            t = local_target(nm)
                            if t:
                                exports[_text(source, alias or nm)] = t
        # ---- imports
        elif n.type == "variable_declarator":
            name, value = n.child_by_field_name("name"), n.child_by_field_name("value")
            required = value
            member = None
            if value is not None and value.type == "member_expression":
                required, member = value.child_by_field_name("object"), _text(source, value.child_by_field_name("property"))
            if required is not None and required.type == "call_expression" and _text(source, required.child_by_field_name("function")) == "require":
                arguments = required.child_by_field_name("arguments")
                spec = _string(source, arguments.named_children[0]) if arguments is not None and arguments.named_children else None
                file = resolve_module(spec) if spec else None
                if file and name is not None:
                    if name.type == "identifier":
                        imports[_text(source, name)] = (file, member or "default")
                    elif name.type == "object_pattern":
                        for p in name.named_children:
                            if p.type == "shorthand_property_identifier_pattern":
                                imports[_text(source, p)] = (file, _text(source, p))
                            elif p.type == "pair_pattern":
                                key, val = p.child_by_field_name("key"), p.child_by_field_name("value")
                                if val is not None and val.type == "identifier":
                                    imports[_text(source, val)] = (file, _text(source, key))
        elif n.type == "import_statement":
            spec = _string(source, n.child_by_field_name("source"))
            file = resolve_module(spec) if spec else None
            if not file:
                continue
            for c in n.children:
                if c.type != "import_clause":
                    continue
                for part in c.children:
                    if part.type == "identifier":
                        imports[_text(source, part)] = (file, "default")
                    elif part.type == "namespace_import":
                        ident = next((x for x in part.children if x.type == "identifier"), None)
                        if ident is not None:
                            imports[_text(source, ident)] = (file, "*")
                    elif part.type == "named_imports":
                        for spec_node in part.named_children:
                            nm, alias = spec_node.child_by_field_name("name"), spec_node.child_by_field_name("alias")
                            imports[_text(source, alias or nm)] = (file, _text(source, nm))

    def ref(node: Node | None):
        """A mount argument as ('node', local) / ('import', file, export) / ('factory', local) /
        ('factory-import', file, export), or None when it is not something a router can come from."""
        if node is None:
            return None
        if node.type == "identifier":
            name = _text(source, node)
            if name in routers:
                return ("node", name)
            if name in imports:
                return ("import", *imports[name])
            return None
        if node.type == "member_expression":
            obj, prop = node.child_by_field_name("object"), _text(source, node.child_by_field_name("property"))
            if obj is not None and obj.type == "identifier" and _text(source, obj) in imports:
                return ("import", imports[_text(source, obj)][0], prop)
            return None
        if node.type == "call_expression":
            function = node.child_by_field_name("function")
            if function is not None and function.type == "identifier":
                name = _text(source, function)
                if name == "require":
                    arguments = node.child_by_field_name("arguments")
                    spec = _string(source, arguments.named_children[0]) if arguments is not None and arguments.named_children else None
                    file = resolve_module(spec) if spec else None
                    return ("import", file, "default") if file else None
                if name in functions:
                    return ("factory", name)
                if name in imports:
                    return ("factory-import", *imports[name])
            if function is not None and function.type == "member_expression":
                obj, prop = function.child_by_field_name("object"), _text(source, function.child_by_field_name("property"))
                if obj is not None and obj.type == "identifier" and _text(source, obj) in imports:
                    return ("factory-import", imports[_text(source, obj)][0], prop)
        return None

    for n in _walk(root):
        if n.type != "call_expression":
            continue
        function = n.child_by_field_name("function")
        if function is None or function.type != "member_expression" or _text(source, function.child_by_field_name("property")) != "use":
            continue
        receiver = function.child_by_field_name("object")
        if receiver is None:
            continue
        if receiver.type == "identifier":
            receiver_name = _text(source, receiver)
        elif receiver.type == "call_expression" and _router_kind(source, receiver):
            receiver_name = _chain_owner(source, n)
            if receiver_name is None:
                continue
        else:
            continue
        arguments = n.child_by_field_name("arguments")
        args = arguments.named_children if arguments is not None else []
        if not args:
            continue
        targets = [(i, r) for i, a in enumerate(args) for r in [ref(a)] if r is not None]
        if not targets:
            continue
        first_index = targets[0][0]
        prefix: str | None = ""
        if first_index >= 1:
            literal = _string(source, args[0])
            if literal is not None:
                prefix = literal
            elif args[0].type not in ("arrow_function", "function_expression", "function"):  # middleware first: no prefix
                prefix = UNKNOWN
        for _target_index, target in targets:
            mounts.append({"recv": receiver_name, "target": target, "prefix": prefix, "site": (rel_path, n.start_byte)})
    return {
        "file": rel_path, "routers": routers, "functions": functions, "exports": exports, "imports": imports, "mounts": mounts,
        "reexports": reexports, "star_reexports": star_reexports,
    }


def resolve(all_facts: list[dict]):
    """(router node (file, local name) -> every prefix it is reachable at, nodes behind an unknown prefix,
    mount call sites that resolved to a router, the factory/export tables used to resolve names in a file)."""
    by_file = {f["file"]: f for f in all_facts}

    def node_of(file: str, target) -> tuple[str, str] | None:
        kind = target[0]
        facts = by_file.get(file)
        if kind == "node":
            return (file, target[1]) if facts and target[1] in facts["routers"] else None
        if kind == "factory":
            var = facts["functions"].get(target[1]) if facts else None
            return (file, var) if var else None
        other_file, export_name = target[1], target[2]
        other = by_file.get(other_file)
        for _hop in range(8):  # follow `export { x } from` / `export * from` barrels to where the router is defined
            if other is None or export_name in other["exports"]:
                break
            if export_name in other.get("reexports", {}):
                other_file, export_name = other["reexports"][export_name]
            else:
                star = next((f for f in other.get("star_reexports", [])
                             if by_file.get(f) and export_name in by_file[f]["exports"]), None)
                if star is None:
                    break
                other_file = star
            other = by_file.get(other_file)
        if other is None:
            return None
        target = (target[0], other_file, export_name)
        exported = other["exports"].get(target[2])
        if kind == "import" and exported and exported[0] == "router":
            return (target[1], exported[1])
        if kind == "factory-import" and exported and exported[0] == "factory":
            var = other["functions"].get(exported[1])
            return (target[1], var) if var else None
        return None

    def receiver_node(file: str, name: str) -> tuple[str, str] | None:
        facts = by_file.get(file)
        if facts is None:
            return None  # a file the pre-filter did not collect facts for (no express / .use( / Router in it)
        if name in facts["routers"]:
            return (file, name)
        if name in facts["imports"]:
            return node_of(file, ("import", *facts["imports"][name]))
        return None

    edges: list[tuple[tuple[str, str], tuple[str, str], str | None]] = []
    resolved_sites: set[tuple[str, int]] = set()
    partly_resolved: set[tuple[str, int]] = set()  # a call with a target that could not be followed keeps its marker
    for facts in all_facts:
        for m in facts["mounts"]:
            target = node_of(facts["file"], m["target"])
            recv = receiver_node(facts["file"], m["recv"])
            if target is None or recv is None:
                partly_resolved.add(m["site"])
                continue
            edges.append((recv, target, m["prefix"]))
            resolved_sites.add(m["site"])
    by_target: dict[tuple[str, str], list] = {}
    for recv, target, prefix in edges:
        by_target.setdefault(target, []).append((recv, prefix))
    memo: dict[tuple[str, str], list[str]] = {}
    unresolved: set[tuple[str, str]] = set()
    cuts = [0]  # how many times a mount cycle was cut short

    def eff(node, stack=()):
        if node in memo:
            return memo[node]
        if node in stack:
            cuts[0] += 1
            return [""]
        cuts_before = cuts[0]
        parents = by_target.get(node, [])
        if not parents:
            memo[node] = [""]
            return memo[node]
        out: list[str] = []
        for recv, prefix in parents:
            base = eff(recv, stack + (node,))
            if prefix == UNKNOWN or recv in unresolved:
                unresolved.add(node)
            for b in base:
                full = join_path(b, prefix if prefix and prefix != UNKNOWN else "") if (prefix and prefix != UNKNOWN) else b
                if full not in out:
                    out.append(full)
        if cuts[0] == cuts_before:
            memo[node] = out  # a result computed while a cycle was cut short depends on where the walk started: not cached
        return out

    final: dict[tuple[str, str], list[str]] = {}
    for node in sorted({t for _r, t, _p in edges}):
        final[node] = memo[node] if node in memo else eff(node)
    return final, unresolved, resolved_sites - partly_resolved, receiver_node


_NON_HANDLER_TYPES = frozenset({"object", "string", "template_string", "number", "true", "false", "null", "undefined"})
_HTTP_CLIENT_NAMES = frozenset({"axios", "got", "ky", "superagent", "request", "$http"})
_HTTP_CLIENT_PACKAGES = frozenset({"axios", "got", "ky", "superagent", "request"})
_HTTP_CLIENT_FACTORIES = frozenset({"create", "extend", "agent"})


def _is_handler(node):
    return node is not None and node.type not in _NON_HANDLER_TYPES


def _is_http_client_package(spec: str | None) -> bool:
    if not spec or spec.startswith((".", "/")):
        return False
    return spec.split("/", 1)[0] in _HTTP_CLIENT_PACKAGES


def _require_target(source: bytes, value: Node | None) -> tuple[str | None, str | None]:
    """Return `(module_spec, member_name)` for `require('pkg')`, `require('pkg').member`, or `require('pkg').default.member`."""
    base, props = _member_parts(source, value)
    if base is None or base.type != "call_expression":
        return None, None
    func = _unwrap_js_expression(base.child_by_field_name("function"))
    if func is None or _text(source, func) != "require":
        return None, None
    arguments = base.child_by_field_name("arguments")
    args = arguments.named_children if arguments is not None else []
    spec = _string(source, args[0]) if args else None
    if not props:
        return spec, None
    if len(props) == 1:
        return spec, props[0]
    if len(props) == 2 and props[0] == "default":
        return spec, props[1]
    return None, None


def _member_parts(source: bytes, node: Node | None) -> tuple[Node | None, list[str]]:
    """Return `(base_node, property_names)` for a chain of static `member_expression` nodes."""
    props: list[str] = []
    cur = _unwrap_js_expression(node)
    while cur is not None and cur.type == "member_expression":
        prop = _text(source, cur.child_by_field_name("property"))
        if not prop:
            return None, []
        props.append(prop)
        cur = _unwrap_js_expression(cur.child_by_field_name("object"))
    props.reverse()
    return cur, props


def _target_key(source: bytes, node: Node | None) -> str | None:
    """Return dotted binding key (`api`, `this.api`, `exports.api`) for an identifier or static member chain."""
    cur = _unwrap_js_expression(node)
    if cur is None:
        return None
    if cur.type == "identifier":
        return _text(source, cur)
    if cur.type == "member_expression":
        base, props = _member_parts(source, cur)
        if base is not None and base.type in ("identifier", "this") and props:
            return ".".join([_text(source, base), *props])
    return None


def _is_http_client_expr(
    node: Node | None,
    source: bytes,
    clients: set[str],
    factory_fns: set[str] | None = None,
    explicit_clients: set[str] | None = None,
) -> bool:
    """True when `node` evaluates to a known HTTP client module or instance (not response calls or arbitrary `.request`/`.$http`)."""
    node = _unwrap_js_expression(node)
    if node is None:
        return False
    if node.type == "identifier":
        return _text(source, node) in clients
    if node.type == "member_expression":
        if _target_key(source, node) in clients:
            return True
        prop = _text(source, node.child_by_field_name("property"))
        if prop in _HTTP_CLIENT_FACTORIES:
            return False
        base, props = _member_parts(source, node)
        # A client reached through a member chain ending in `.$http` is a Vue 2
        # style component alias: `this.$http`, `vm.$http`, `self.$http`,
        # `this.foo.$http`, `context.$http` (issue #1472). A chain rooted at a
        # router-named receiver (`router.$http`) stays a router — the existing
        # member_routes fixture reports it.
        if base is not None and base.type in ("identifier", "this") and props and props[-1] == "$http":
            if base.type == "identifier" and "router" in _text(source, base).lower():
                return False
            return True
        if base is not None and base.type in ("identifier", "this") and props:
            prefix = _text(source, base)
            if prefix in clients:
                return True
            for p in props:
                prefix = f"{prefix}.{p}"
                if prefix in clients:
                    return True
            return False
        return _is_http_client_expr(base, source, clients, factory_fns, explicit_clients)
    if node.type == "call_expression":
        spec, member = _require_target(source, node)
        if _is_http_client_package(spec) and member is None:
            return True
        func = _unwrap_js_expression(node.child_by_field_name("function"))
        if func is None:
            return False
        if _is_factory_expr(func, source, clients, factory_fns or set(), explicit_clients):
            return True
        req_spec, req_member = _require_target(source, func)
        if _is_http_client_package(req_spec) and (req_member is None or req_member == "default"):
            return True
        if func.type == "identifier":
            fn_name = _text(source, func)
            return fn_name in (_HTTP_CLIENT_NAMES - {"request"}) or (
                explicit_clients is not None and fn_name in explicit_clients
            )
        return False
    return False


def _is_factory_expr(
    node: Node | None,
    source: bytes,
    clients: set[str],
    factory_fns: set[str],
    explicit_clients: set[str] | None = None,
) -> bool:
    """True when `node` evaluates to an HTTP client factory function (e.g. `axios.create`, aliased `make`)."""
    node = _unwrap_js_expression(node)
    if node is None:
        return False
    if node.type == "identifier":
        return _text(source, node) in factory_fns
    if node.type == "member_expression":
        if _target_key(source, node) in factory_fns:
            return True
        prop = _text(source, node.child_by_field_name("property"))
        if prop in _HTTP_CLIENT_FACTORIES:
            return _is_http_client_expr(
                node.child_by_field_name("object"), source, clients, factory_fns, explicit_clients
            )
    return False


def _is_http_client_receiver(node: Node | None, source: bytes, clients: set[str]) -> bool:
    """True when `node` is a known HTTP client identifier or client-rooted/tracked member receiver."""
    return _is_http_client_expr(node, source, clients)


def _collect_http_clients(root: Node, source: bytes) -> set[str]:
    """Local/member bindings evaluated to known HTTP client packages or factory calls on them."""
    explicit_clients: set[str] = set()
    shadowed_names: set[str] = set()
    local_vars_with_init: set[str] = set()
    factory_fns: set[str] = set()
    bindings: list[tuple[str, Node]] = []

    def bind_require_target(target: Node | None, spec: str | None, member: str | None) -> bool:
        if target is None:
            return False
        if not _is_http_client_package(spec):
            # Track local non-HTTP require bindings so they don't inherit seeded client names (e.g. `const axios = require('./axios')`).
            if spec is not None and target.type == "identifier":
                shadowed_names.add(_text(source, target))
            return False
        if target.type == "object_pattern" and member is None:
            for p in target.named_children:
                if p.type == "shorthand_property_identifier_pattern":
                    nm = _text(source, p)
                    if nm in _HTTP_CLIENT_NAMES:
                        explicit_clients.add(nm)
                    elif nm in _HTTP_CLIENT_FACTORIES:
                        factory_fns.add(nm)
                elif p.type == "pair_pattern":
                    key, val = p.child_by_field_name("key"), p.child_by_field_name("value")
                    if val is not None and val.type == "identifier":
                        key_text = _text(source, key)
                        if key_text in ("default", *_HTTP_CLIENT_NAMES):
                            explicit_clients.add(_text(source, val))
                        elif key_text in _HTTP_CLIENT_FACTORIES:
                            factory_fns.add(_text(source, val))
            return True
        key = _target_key(source, target)
        if key is None:
            return False
        if member is None or member == "default" or member in _HTTP_CLIENT_NAMES:
            explicit_clients.add(key)
        elif member in _HTTP_CLIENT_FACTORIES:
            factory_fns.add(key)
        return True

    def record_binding(target: Node | None, value: Node | None) -> None:
        if value is None:
            return
        spec, member = _require_target(source, value)
        if bind_require_target(target, spec, member):
            return
        key = _target_key(source, target)
        if key is not None:
            bindings.append((key, value))

    for n in _walk(root):
        if n.type == "import_statement":
            if any(c.type == "type" for c in n.children):
                continue
            require_clause = next((c for c in n.children if c.type == "import_require_clause"), None)
            if require_clause is not None:
                ident = next((c for c in require_clause.children if c.type == "identifier"), None)
                spec_node = next((c for c in require_clause.children if c.type in ("string", "template_string")), None)
                if ident is not None:
                    if _is_http_client_package(_string(source, spec_node)):
                        explicit_clients.add(_text(source, ident))
                    else:
                        shadowed_names.add(_text(source, ident))
                continue
            spec = _string(source, n.child_by_field_name("source"))
            is_client_pkg = _is_http_client_package(spec)
            for c in n.children:
                if c.type != "import_clause":
                    continue
                for part in c.children:
                    if part.type == "identifier":
                        (explicit_clients.add if is_client_pkg else shadowed_names.add)(_text(source, part))
                    elif part.type == "namespace_import":
                        ident = next((x for x in part.children if x.type == "identifier"), None)
                        if ident is not None:
                            (explicit_clients.add if is_client_pkg else shadowed_names.add)(_text(source, ident))
                    elif part.type == "named_imports":
                        for spec_node in part.named_children:
                            if spec_node.type != "import_specifier":
                                continue
                            nm = spec_node.child_by_field_name("name")
                            alias = spec_node.child_by_field_name("alias")
                            nm_text = _text(source, nm)
                            bound = _text(source, alias or nm)
                            if not is_client_pkg:
                                shadowed_names.add(bound)
                            elif nm_text == "default" or nm_text in _HTTP_CLIENT_NAMES:
                                explicit_clients.add(bound)
                            elif nm_text in _HTTP_CLIENT_FACTORIES:
                                factory_fns.add(bound)
        elif n.type in ("function_declaration", "class_declaration"):
            name_node = n.child_by_field_name("name")
            if name_node is not None and name_node.type == "identifier":
                shadowed_names.add(_text(source, name_node))
        elif n.type == "variable_declarator":
            name, value = n.child_by_field_name("name"), n.child_by_field_name("value")
            if name is not None and name.type == "identifier" and value is not None:
                local_vars_with_init.add(_text(source, name))
            record_binding(name, value)
        elif n.type == "assignment_expression":
            record_binding(n.child_by_field_name("left"), n.child_by_field_name("right"))

    clients = (set(_HTTP_CLIENT_NAMES) - shadowed_names) | explicit_clients

    # Fixed-point propagation across derived clients, member assignments, and factory function aliases.
    changed = True
    while changed:
        changed = False
        for key, expr in bindings:
            if key not in clients and _is_http_client_expr(expr, source, clients, factory_fns, explicit_clients):
                clients.add(key)
                explicit_clients.add(key)
                changed = True
            elif key not in factory_fns and _is_factory_expr(expr, source, clients, factory_fns, explicit_clients):
                factory_fns.add(key)
                changed = True

    return clients - (local_vars_with_init - explicit_clients)


_ROUTER_CLASSES = frozenset({"Hono", "OpenAPIHono", "Elysia", "Router", "KoaRouter", "FastifyRouter"})


def _is_router_constructor(new_node: Node, source: bytes) -> bool:
    """True when `new X(...)` builds a known router class (`Hono`, `Elysia`, `Router`, also as `express.Router`)."""
    ctor = new_node.child_by_field_name("constructor")
    if ctor is None:
        return False
    if ctor.type == "member_expression":
        ctor = ctor.child_by_field_name("property")
        if ctor is None:
            return False
    return _text(source, ctor) in _ROUTER_CLASSES


def _unwrap_js_expression(node: Node | None) -> Node | None:
    """Parentheses, `as` / `satisfies` casts and `!` don't change the value a call chain starts from."""
    while node is not None and node.type in (
        "parenthesized_expression", "as_expression", "satisfies_expression", "non_null_expression",
    ):
        node = node.named_children[0] if node.named_children else None
    return node


def _rooted_at_new(node: Node | None, source: bytes) -> bool:
    """True when `node` is `new Ctor()` or calls that return that value (`new Hono().basePath('/v1')`).

    Route verbs are not stepped through: the caller already walked those. An identifier on the other side
    (`helper.lookup().get('/a')`) is not a constructor, so that chain stays ignored.
    """
    while node is not None:  # child links only, so this cannot cycle
        node = _unwrap_js_expression(node)
        if node is None or node.type == "new_expression":
            # only a known router class roots a route chain: `new Map().get('/a').post('/b')` is not a router
            return node is not None and _is_router_constructor(node, source)
        if node.type != "call_expression":
            return False
        func = node.child_by_field_name("function")
        if func is None or func.type != "member_expression":
            return False
        if _text(source, func.child_by_field_name("property")) in _VERBS:
            return False
        node = func.child_by_field_name("object")
    return False


_UNKNOWN_PREFIX = "\0"
_FUNCTION_NODES = ("arrow_function", "function_expression", "function", "function_declaration", "generator_function")


def _plugin_param(source: bytes, function_node: Node) -> str | None:
    params = function_node.child_by_field_name("parameters") or function_node.child_by_field_name("parameter")
    if params is None:
        return None
    first = params if params.type == "identifier" else next(iter(params.named_children), None)
    return _text(source, first) if first is not None and first.type == "identifier" else None


def express_wildcard_versions(all_facts, sources, versions, resolve_module, receiver_node):
    """Version metadata for proven Express receivers, including direct default-export registrations.

    This does not change route detection. Unattributed receivers and registrations
    used with unknown or conflicting instances retain the unversioned dialect.
    """
    by_file = {facts["file"]: facts for facts in all_facts}
    source_bytes = {rel: source for rel, (_root, source) in sources.items()}
    owned: set[tuple[str, str]] = set()
    callbacks: dict[str, tuple[int, str]] = {}
    local_bindings: dict[str, set[str]] = {}
    mutations: dict[str, set[str]] = {}

    def parameter_shadows(node, source, name):
        cursor = node.parent
        while cursor is not None:
            if cursor.type in _FUNCTION_NODES:
                params = cursor.child_by_field_name("parameters") or cursor.child_by_field_name("parameter")
                if params is not None and any(
                    n.type == "identifier" and _text(source, n) == name for n in _walk(params)
                ):
                    return cursor
            cursor = cursor.parent
        return None

    for rel, (root, source) in sources.items():
        nodes = list(_walk(root))
        factories: set[str] = set()
        declarations: dict[str, list[Node | None]] = {}
        reassigned: set[str] = set()
        exported = []
        for n in nodes:
            if n.type == "import_statement" and _string(source, n.child_by_field_name("source")) == "express":
                for clause in (c for c in n.children if c.type == "import_clause"):
                    for part in clause.named_children:
                        if part.type == "identifier":
                            factories.update({_text(source, part), _text(source, part) + ".Router"})
                        elif part.type == "named_imports":
                            for spec in part.named_children:
                                if _text(source, spec.child_by_field_name("name")) == "Router":
                                    factories.add(_text(source, spec.child_by_field_name("alias") or spec.child_by_field_name("name")))
            elif n.type == "variable_declarator":
                name, value = n.child_by_field_name("name"), n.child_by_field_name("value")
                spec, member = _require_target(source, value)
                if name is not None and name.type == "identifier":
                    declarations.setdefault(_text(source, name), []).append(value)
                    if spec == "express" and member in (None, "default", "Router"):
                        factories.add(_text(source, name))
                        if member != "Router":
                            factories.add(_text(source, name) + ".Router")
                elif name is not None and name.type == "object_pattern" and spec == "express" and member is None:
                    for part in name.named_children:
                        if part.type == "shorthand_property_identifier_pattern" and _text(source, part) == "Router":
                            factories.add("Router")
                        elif part.type == "pair_pattern" and _text(source, part.child_by_field_name("key")) == "Router":
                            factories.add(_text(source, part.child_by_field_name("value")))
            elif n.type == "assignment_expression":
                name, value = n.child_by_field_name("left"), n.child_by_field_name("right")
                reassigned.add(_text(source, name))
                if _text(source, name) == "module.exports":
                    exported.append(value)
            elif n.type == "export_statement" and any(c.type == "default" for c in n.children):
                exported.append(n.child_by_field_name("value") or n.child_by_field_name("declaration"))
        for name, values in declarations.items():
            if len(values) != 1 or name in reassigned:
                continue
            value = _unwrap_chain(source, _unwrap_js_expression(values[0]))
            if value is None or value.type != "call_expression":
                continue
            func = value.child_by_field_name("function")
            factory = _text(source, func)
            factory_root = factory.split(".")[0]
            factory_declarations = declarations.get(factory_root, [])
            spec, member = _require_target(source, func)
            bound_factory = (
                factory in factories and not {factory, factory_root}.intersection(reassigned)
                and len(factory_declarations) <= 1
                and (not factory_declarations or _require_target(source, factory_declarations[0])[0] == "express")
                and parameter_shadows(value, source, factory_root) is None
            )
            if bound_factory or spec == "express" and member in (None, "default", "Router"):
                owned.add((rel, name))
        local_bindings[rel] = set(declarations)
        mutations[rel] = reassigned
        if len(exported) == 1 and exported[0] is not None and exported[0].type in _FUNCTION_NODES:
            param = _plugin_param(source, exported[0])
            if param:
                callbacks[rel] = (exported[0].start_byte, param)

    def owns(rel, name, call):
        if not name or name in mutations[rel] or parameter_shadows(call, source_bytes[rel], name) is not None:
            return False
        if name in local_bindings[rel]:
            return (rel, name) in owned
        node = receiver_node(rel, name)
        return node in owned and versions.get(node[0]) == versions.get(rel)

    registrations: dict[str, set[int | None]] = {}
    for rel, (root, source) in sources.items():
        for call in _walk(root):
            if call.type != "call_expression":
                continue
            func, args = call.child_by_field_name("function"), call.child_by_field_name("arguments")
            if parameter_shadows(call, source, _text(source, func)) is not None or _text(source, func) in mutations[rel]:
                continue
            target = by_file[rel]["imports"].get(_text(source, func))
            if target is None:
                spec, member = _require_target(source, func)
                if spec and member is None:
                    target = (resolve_module(rel, spec), "default")
            if target is None or target[1] != "default" or target[0] not in callbacks:
                continue
            first = args.named_children[0] if args is not None and args.named_children else None
            name = _text(source, first) if first is not None and first.type == "identifier" else None
            registrations.setdefault(target[0], set()).add(versions.get(rel) if owns(rel, name, call) else None)

    def version_for(rel, name, call):
        major = versions.get(rel)
        if major is None or name is None or call is None or name in mutations[rel]:
            return None
        shadow = parameter_shadows(call, source_bytes[rel], name)
        if shadow is not None:
            registered = callbacks.get(rel) == (shadow.start_byte, name) and registrations.get(rel) == {major}
            return major if registered and name not in local_bindings[rel] else None
        return major if owns(rel, name, call) else None

    return version_for


def _fastify_plugins(root: Node, source: bytes, string_text) -> dict[int, tuple[str, str, str | None]]:
    """Fastify `parent.register(plugin, { prefix: "/x" })` with a plugin function written inline or declared in this file:
    function start byte -> (the plugin's own instance parameter, its prefix, the receiver the plugin is registered on)."""
    named_functions: dict[str, Node] = {}
    calls: list[Node] = []
    for n in _walk(root):
        if n.type == "function_declaration":
            nm = n.child_by_field_name("name")
            if nm is not None:
                named_functions[_text(source, nm)] = n
        elif n.type == "variable_declarator":
            nm, value = n.child_by_field_name("name"), n.child_by_field_name("value")
            if nm is not None and nm.type == "identifier" and value is not None and value.type in _FUNCTION_NODES:
                named_functions[_text(source, nm)] = value
        elif n.type == "call_expression":
            calls.append(n)
    plugins: dict[int, tuple[str, str, str | None]] = {}
    for call in calls:
        func, args = call.child_by_field_name("function"), call.child_by_field_name("arguments")
        if func is None or func.type != "member_expression" or args is None or _text(source, func.child_by_field_name("property")) != "register":
            continue
        named = args.named_children
        if not named:
            continue
        plugin = named[0]
        if plugin.type == "identifier":
            plugin = named_functions.get(_text(source, plugin))
        if plugin is None or plugin.type not in _FUNCTION_NODES:
            continue
        # register(plugin) adds no prefix; a prefix that is a variable, or options that are not an object literal, add an
        # unknown one: _UNKNOWN_PREFIX marks the routes behind it unresolved instead of reporting them unprefixed
        prefix = ""
        if len(named) >= 2 and named[1].type != "object":
            prefix = _UNKNOWN_PREFIX
        elif len(named) >= 2:
            for pair in named[1].named_children:
                if pair.type == "pair" and _text(source, pair.child_by_field_name("key")).strip("'\"") == "prefix":
                    value = pair.child_by_field_name("value")
                    prefix = string_text(value, source) if value is not None and value.type == "string" else _UNKNOWN_PREFIX
                elif pair.type == "spread_element" or (pair.type == "shorthand_property_identifier" and _text(source, pair) == "prefix"):
                    prefix = _UNKNOWN_PREFIX
        param = _plugin_param(source, plugin)
        owner = func.child_by_field_name("object")
        if prefix is not None and param:
            plugins[plugin.start_byte] = (param, prefix, _text(source, owner) if owner is not None and owner.type == "identifier" else None)
    return plugins


def _plugin_prefix(node: Node, receiver: str | None, plugins: dict[int, tuple[str, str, str | None]]) -> str:
    """The prefix Fastify plugins add to a route written on `receiver` at `node`: each enclosing registered plugin whose own
    instance is the receiver contributes its prefix, outermost first, and its parent instance becomes the next receiver."""
    prefix = ""
    unknown = False
    cursor = node.parent
    while cursor is not None and receiver is not None:
        entry = plugins.get(cursor.start_byte) if cursor.type in _FUNCTION_NODES else None
        if entry is not None and entry[0] == receiver:
            if entry[1] == _UNKNOWN_PREFIX:
                unknown = True
            else:
                prefix = join_path(entry[1], prefix) if prefix else entry[1]
            receiver = entry[2]
        cursor = cursor.parent
    return _UNKNOWN_PREFIX + prefix if unknown else prefix


def _adonis_receivers(root: Node, source: bytes) -> set[str]:
    """Names bound by an import from an AdonisJS module (`import Route from '@ioc:Adonis/Core/Route'`,
    `import router from '@adonisjs/core/services/router'`): their verb calls are routes whatever the handler looks like,
    since Adonis names controllers by string (`'ArticlesController.index'`)."""
    names: set[str] = set()
    for n in _walk(root):
        if n.type != "import_statement":
            continue
        spec = _string(source, n.child_by_field_name("source"))
        if not spec or "adonis" not in spec.lower():
            continue
        for clause in (c for c in n.children if c.type == "import_clause"):
            for part in clause.children:
                if part.type == "identifier":
                    names.add(_text(source, part))
                elif part.type == "named_imports":
                    for spec_node in part.named_children:
                        nm, alias = spec_node.child_by_field_name("name"), spec_node.child_by_field_name("alias")
                        if nm is not None:
                            names.add(_text(source, alias or nm))
    return names


def _adonis_group_prefix(call: Node, source: bytes, receivers: set[str]) -> str:
    """The prefix `Route.group(() => { ... }).prefix('/api')` puts on routes written inside its callback, composed through
    nested groups (outermost first). `.prefix(...)` may sit anywhere in the chain after `group(...)`."""
    prefixes: list[str] = []
    cursor = call.parent
    while cursor is not None:
        if cursor.type in ("arrow_function", "function_expression", "function"):
            group_call = cursor.parent.parent if cursor.parent is not None and cursor.parent.type == "arguments" else None
            func = group_call.child_by_field_name("function") if group_call is not None and group_call.type == "call_expression" else None
            obj = func.child_by_field_name("object") if func is not None and func.type == "member_expression" else None
            if (func is not None and _text(source, func.child_by_field_name("property")) == "group"
                    and obj is not None and obj.type == "identifier" and _text(source, obj) in receivers):
                link = group_call
                while link is not None and link.parent is not None and link.parent.type == "member_expression" \
                        and link.parent.parent is not None and link.parent.parent.type == "call_expression":
                    outer = link.parent.parent
                    if _text(source, link.parent.child_by_field_name("property")) == "prefix":
                        args = outer.child_by_field_name("arguments")
                        first = args.named_children[0] if args is not None and args.named_children else None
                        value = _string(source, first) if first is not None and first.type == "string" else None
                        if value is not None:
                            prefixes.insert(0, value)
                    link = outer
        cursor = cursor.parent
    result = ""
    for prefix in prefixes:
        result = join_path(result, prefix) if result else prefix
    return result


def extract_routes(
    root: Node, source: bytes, rel_path: str, prefixes: dict, unresolved_nodes: set, resolved_sites: set,
    receiver_node, helpers, wildcard_version=None,
) -> list[dict]:
    """Route entries of one file with mounted prefixes applied, `route()` chains expanded and resolved `use` mounts
    left out. `helpers` = (looks_like_express_path, express_handler_label, js_string_literal_text)."""
    looks_like_path, handler_label, string_text = helpers
    http_clients = _collect_http_clients(root, source)
    plugins = _fastify_plugins(root, source, string_text)
    adonis = _adonis_receivers(root, source)
    entries: list[dict] = []

    def emit(method, path, handler_node, line, receiver_name, at=None):
        node = receiver_node(rel_path, receiver_name) if receiver_name else None
        bases = prefixes.get(node, [""]) if node is not None else [""]
        plugin_base = _plugin_prefix(at, receiver_name, plugins) if plugins and at is not None else ""
        if adonis and at is not None and receiver_name in adonis:
            plugin_base = join_path(plugin_base, _adonis_group_prefix(at, source, adonis)) if plugin_base else _adonis_group_prefix(at, source, adonis)
        unknown_plugin = plugin_base.startswith(_UNKNOWN_PREFIX)
        if unknown_plugin:
            plugin_base = plugin_base[1:]
        if plugin_base:
            bases = [join_path(b, plugin_base) if b else plugin_base for b in bases]
        is_unresolved = (node in unresolved_nodes if node is not None else False) or unknown_plugin
        for base in bases:
            entry = {
                "method": method, "path": join_path(base, path) if base else path, "framework": "express",
                "file": rel_path, "line": line, "handler": handler_label(handler_node, source),
                "unresolved": is_unresolved,
                "note": "router is mounted under a prefix that is not a string literal" if is_unresolved else None,
            }
            if wildcard_version is not None and "*" in entry["path"]:
                major = wildcard_version(receiver_name, at)
                if major is not None:
                    entry["framework_version"] = major
            entries.append(entry)

    for n in _walk(root):
        if n.type != "call_expression":
            continue
        func = n.child_by_field_name("function")
        if func is None or func.type != "member_expression":
            continue
        prop = func.child_by_field_name("property")
        args = n.child_by_field_name("arguments")
        if prop is None or args is None:
            continue
        method_name = _text(source, prop)
        named = args.named_children
        line = n.start_point[0] + 1
        obj = func.child_by_field_name("object")
        receiver_name = _text(source, obj) if obj is not None and obj.type == "identifier" else None
        if method_name in _VERBS and obj is not None and obj.type == "call_expression":
            # R.route('/p').get(h).post(h): walk down the chain to the route(...) call
            verbs = [method_name]
            handlers = [named[0] if named else None]
            cursor = obj
            route_path = None
            root_name = None
            while cursor is not None and cursor.type == "call_expression":
                f = cursor.child_by_field_name("function")
                if f is None or f.type != "member_expression":
                    break
                p = _text(source, f.child_by_field_name("property"))
                a = cursor.child_by_field_name("arguments")
                if p == "route":
                    first = a.named_children[0] if a is not None and a.named_children else None
                    route_path = string_text(first, source) if first is not None and first.type == "string" else None
                    o = f.child_by_field_name("object")
                    root_name = _text(source, o) if o is not None and o.type == "identifier" else None
                    break
                if p in _VERBS:
                    verbs.append(p)
                    handlers.append(a.named_children[0] if a is not None and a.named_children else None)
                    cursor = f.child_by_field_name("object")
                else:
                    break
            if route_path is not None and root_name is not None:
                # the chain's outermost call is visited first; inner verbs are visited when the walk reaches them,
                # so only emit from the outermost call of a chain
                parent = n.parent
                if parent is not None and parent.type == "member_expression" and parent.parent is not None and parent.parent.type == "call_expression":
                    continue
                for verb, handler in zip(reversed(verbs), reversed(handlers)):
                    emit(_verb(verb), route_path, handler, line, root_name, n)
                continue
            if cursor is not None and cursor.type == "identifier":
                # `router.get('/a', hA).post('/b', hB)`: a chain of verb calls rooted at a router; the outer verb is an
                # ordinary route on that router (the inner ones are visited when the walk reaches them)
                receiver_name = _text(source, cursor)
            elif not _rooted_at_new(cursor, source):
                # `new Hono().get('/a').post('/b')` and `new Elysia()...` fall through and emit this one verb; the
                # inner calls are emitted when the walk reaches them, so the chain is not counted twice. Any other
                # root (a plain call) is not a router and stays ignored.
                continue
        if method_name == "route" and named and named[0].type == "string":
            # the chain's first link: handled from the outermost verb call above
            continue
        obj = _unwrap_js_expression(obj)  # `(new Map()).get('/key')`
        if obj is not None and obj.type == "new_expression" and not _is_router_constructor(obj, source):
            continue  # `new Map().get('/key')`: an ordinary call on an instance of a non-router class
        if named and named[0].type == "string":
            path = string_text(named[0], source)
            if not looks_like_path(path):
                continue
            handler_node = named[1] if len(named) > 1 else None
            if method_name in _VERBS:
                client_receiver = receiver_name or (
                    _text(source, obj) if obj is not None and obj.type == "identifier" else None
                )
                is_known_router = client_receiver is not None and (receiver_node(rel_path, client_receiver) is not None or client_receiver in adonis)
                if not is_known_router and (not _is_handler(handler_node) or _is_http_client_receiver(obj, source, http_clients)):
                    continue
                emit(_verb(method_name), path, handler_node, line, receiver_name, n)
            elif method_name == "use":
                if (rel_path, n.start_byte) in resolved_sites:
                    continue
                entries.append({
                    "method": None, "path": path, "framework": "express", "file": rel_path, "line": line,
                    "handler": "app.use(...)", "unresolved": True, "note": None,
                })
        elif method_name == "use" and (rel_path, n.start_byte) in resolved_sites:
            continue
    return entries
