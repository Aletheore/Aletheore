import ast
import json
import re
from .auth_resolver import AuthResolver
from pathlib import Path, PurePosixPath

from tree_sitter import Node, Parser

from aletheore.route_rules import RULES, applicable_rules, extract_with_rules
from aletheore.contract_routes import extract_openapi_routes, is_contract_file, parse_contract_document
from aletheore.api_protocols import extract_proto_rpc_operations, extract_graphql_operations
from aletheore.convention_routes import (extract_cakephp_routes, extract_hyperf_routes, extract_thinkphp_routes, extract_vapor_route_table,
                                         extract_yii2_routes)
from aletheore.api_protocols import extract_pact_interactions, is_pact_file
from aletheore.extra_routes import extract_extra_routes, wants as _extra_wants
from aletheore.more_text_routes import _BY_SUFFIX as _MORE_ROUTE_SUFFIXES, extract_more_routes, volt_routes, yesod_routes, zotonic_routes
from aletheore import servlet_routes
from aletheore.text_routes import (extract_c_routes, extract_cpp_routes, extract_dart_shelf, extract_groovy_ratpack, extract_alchemy_routes, extract_cutelyst_routes, extract_dotnet_attribute_routes, extract_frappe_routes, extract_kara_routes,
                                   extract_nutz_routes, extract_xitrum_routes, extract_rapidoid_routes, extract_scala_dsl_routes,
                                   extract_webpy_routes, groovy_ratpack_mounts, webman_require_mounts)
from aletheore.scanner.graph import (
    CSHARP_LANGUAGE,
    GO_LANGUAGE,
    JAVA_LANGUAGE,
    JS_LANGUAGE,
    KOTLIN_LANGUAGE,
    PHP_LANGUAGE,
    PY_LANGUAGE,
    RUBY_LANGUAGE,
    RUST_LANGUAGE,
    SWIFT_LANGUAGE,
    TS_LANGUAGE,
    TSX_LANGUAGE,
    _iter_source_files,
    _python_source_roots,
    _rel,
    _resolve_python_from_import,
)

from aletheore import flask_blueprints as _fb
from aletheore import express_mounts as _em
from aletheore.safe_io import read_bytes_or_none

_ROUTE_VERB_METHODS = {"get", "post", "put", "delete", "patch"}
_DJANGO_ROUTE_FUNCS = {"path", "re_path", "url"}  # url() is the pre-2.0 spelling of re_path()
_EXPRESS_ROUTE_METHODS = {"get", "post", "put", "delete", "del", "patch", "all"}
_GO_HANDLE_FIELDS = {"HandleFunc", "Handle"}
_HTTP_METHODS = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}
_GIN_VERB_METHODS = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}
_RUST_COMBINATOR_METHODS = {"get", "post", "put", "delete", "patch"}
_SPRING_VERB_ANNOTATIONS = {
    "GetMapping": "GET",
    "PostMapping": "POST",
    "PutMapping": "PUT",
    "DeleteMapping": "DELETE",
    "PatchMapping": "PATCH",
}
_VAPOR_VERB_METHODS = {"get", "post", "put", "delete", "patch"}
_RAILS_ROUTE_METHODS = {"get", "post", "put", "patch", "delete"}
_LARAVEL_ROUTE_METHODS = {"get", "post", "put", "delete", "patch", "any"}
# Laravel's direct equivalent of Rails' `resources` - generates all 7
# RESTful actions for a controller in one call. Unlike Rails, the
# controller is always an explicit second argument (::class reference or,
# in older code, a bare string), never inferred from the resource name by
# naming convention - confirmed empirically: this call form was completely
# unextracted before, a real gap of exactly the same shape and likely
# equal or greater real-world prevalence as the Rails `resources` gap
# #664 fixed, since Route::resource()/apiResource() is Laravel's own
# standard CRUD-controller idiom.
_LARAVEL_RESOURCE_METHODS = {"resource", "apiResource"}
_ASPNET_ATTRIBUTE_METHODS = {
    "HttpGet": "GET",
    "HttpPost": "POST",
    "HttpPut": "PUT",
    "HttpDelete": "DELETE",
    "HttpPatch": "PATCH",
}
_ASPNET_MINIMAL_METHODS = {
    "MapGet": "GET",
    "MapPost": "POST",
    "MapPut": "PUT",
    "MapDelete": "DELETE",
    "MapPatch": "PATCH",
}


MAX_ENDPOINTS = 50_000  # more than any real service; keeps one generated file from bloating the evidence

def _string_literal_text(node: Node, source: bytes) -> str:
    raw = source[node.start_byte : node.end_byte].decode(errors="replace")
    if raw.startswith(("r'", 'r"', "R'", 'R"')):
        raw = raw[1:]
    return raw.strip("'\"")


def _resolve_from_import_binding(
    root: Node, source: bytes, name: str, repo_path: Path, path: Path, source_roots: list[Path]
) -> str | None:
    """Finds which file `name` is bound to by a `from <module> import name
    [as alias]` statement in this same file - None if no such import binds
    it (the caller decides what that means: a same-file definition for a
    bare router name, or an unresolvable reference for a module alias -
    see _resolve_router_definition_file and the attribute-access branch of
    _collect_fastapi_include_prefixes)."""
    for n in _walk_tree(root):
        if n.type != "import_from_statement":
            continue
        module_node = n.child_by_field_name("module_name")
        if module_node is None:
            continue
        for name_node in n.children_by_field_name("name"):
            if name_node.type == "aliased_import":
                imported_node = name_node.child_by_field_name("name")
                alias_node = name_node.child_by_field_name("alias")
                local_name = (
                    source[alias_node.start_byte:alias_node.end_byte].decode(errors="replace") if alias_node else None
                )
            else:
                imported_node = name_node
                local_name = source[name_node.start_byte:name_node.end_byte].decode(errors="replace")
            if local_name != name or imported_node is None:
                continue
            module_name = source[module_node.start_byte:module_node.end_byte].decode(errors="replace")
            imported_name = source[imported_node.start_byte:imported_node.end_byte].decode(errors="replace")
            target, _ambiguous = _resolve_python_from_import(
                repo_path, module_name, imported_name, path, source_roots
            )
            if target is not None:
                return target
    return None


def _resolve_import_binding_with_name(
    root: Node, source: bytes, name: str, repo_path: Path, path: Path, source_roots: list[Path]
) -> tuple[str, str] | None:
    """Like _resolve_from_import_binding, but also gives the name the module itself calls it: for
    `from app.auth import bp as auth_bp`, `auth_bp` resolves to (the file of app.auth, "bp"). The blueprint
    registered under an alias is keyed by its real name in the file that defines it."""
    for n in _walk_tree(root):
        if n.type != "import_from_statement":
            continue
        module_node = n.child_by_field_name("module_name")
        if module_node is None:
            continue
        for name_node in n.children_by_field_name("name"):
            if name_node.type == "aliased_import":
                imported_node = name_node.child_by_field_name("name")
                alias_node = name_node.child_by_field_name("alias")
                local_name = source[alias_node.start_byte:alias_node.end_byte].decode(errors="replace") if alias_node else None
            else:
                imported_node = name_node
                local_name = source[name_node.start_byte:name_node.end_byte].decode(errors="replace")
            if local_name != name or imported_node is None:
                continue
            module_name = source[module_node.start_byte:module_node.end_byte].decode(errors="replace")
            imported_name = source[imported_node.start_byte:imported_node.end_byte].decode(errors="replace")
            target, _ambiguous = _resolve_python_from_import(repo_path, module_name, imported_name, path, source_roots)
            if target is not None:
                return target, imported_name
    return None


def _resolve_router_definition_file(
    root: Node, source: bytes, name: str, repo_path: Path, path: Path, source_roots: list[Path]
) -> str:
    """Finds which file `name` (the identifier passed as include_router's
    router argument) actually originates from, by following a `from
    <module> import name [as alias]` statement in this same file - "router"
    is the idiomatic FastAPI variable name, so without this, two different
    files' routers both imported under that same conventional bare name
    would be indistinguishable to the caller (see before_launch_fixes.md
    Batch 4 finding #4). Falls back to this file's own rel_path when no
    such import binds the name - the pre-existing, still-correct same-file
    case (`router = APIRouter()` and `include_router(router, ...)` both
    here)."""
    target = _resolve_from_import_binding(root, source, name, repo_path, path, source_roots)
    return target if target is not None else _rel(repo_path, path)


def _collect_fastapi_include_prefixes(
    root: Node, source: bytes, repo_path: Path, path: Path, source_roots: list[Path],
    mount_edges: list | None = None, router_constructors: dict | None = None,
    settings_defaults: dict | None = None,
    dynamic_mounts: set | None = None,
) -> dict[tuple[str, str], list[str]]:
    prefixes: dict[tuple[str, str], list[str]] = {}
    for n in _walk_tree(root):
        if n.type != "call":
            continue
        function = n.child_by_field_name("function")
        args = n.child_by_field_name("arguments")
        if function is None or args is None or function.type != "attribute":
            continue
        name = function.child_by_field_name("attribute")
        if name is None or source[name.start_byte:name.end_byte].decode(errors="replace") != "include_router":
            continue
        positional = [arg for arg in args.named_children if arg.type != "keyword_argument"]
        if not positional:
            continue
        router_arg = positional[0]
        if router_arg.type == "identifier":
            router = source[router_arg.start_byte:router_arg.end_byte].decode(errors="replace")
            binding = _resolve_import_binding_with_name(root, source, router, repo_path, path, source_roots)
            defining_file, router = binding if binding is not None else (_rel(repo_path, path), router)
        elif router_arg.type == "attribute":
            # include_router(users.router, prefix="/users") - the exact
            # namespacing pattern this whole feature exists to disambiguate
            # (a bare "router" collides across files) done properly, and
            # previously invisible to this scan entirely: positional[0].type
            # was required to be a plain identifier, so this branch never
            # matched and the call was silently skipped - the mount prefix
            # never applied, producing a real, reachable endpoint's path
            # with its mount prefix missing. Confirmed directly: a router
            # mounted this way reported "/list" instead of "/users/list".
            #
            # No same-file fallback here (unlike the identifier case above):
            # a locally-defined router is always referenced by its own bare
            # name, never via module.attribute, so if the module alias
            # can't be resolved to a real import, this mount is genuinely
            # unknown rather than "must be this file" - skip only this
            # mount, same discipline as the non-literal-prefix case below.
            object_node = router_arg.child_by_field_name("object")
            attribute_node = router_arg.child_by_field_name("attribute")
            if object_node is None or object_node.type != "identifier" or attribute_node is None:
                continue
            module_alias = source[object_node.start_byte:object_node.end_byte].decode(errors="replace")
            router = source[attribute_node.start_byte:attribute_node.end_byte].decode(errors="replace")
            defining_file = _resolve_from_import_binding(
                root, source, module_alias, repo_path, path, source_roots
            )
            if defining_file is None:
                continue
        else:
            continue
        prefix_arg = next(
            (arg for arg in args.named_children if arg.type == "keyword_argument"
             and source[arg.child_by_field_name("name").start_byte:arg.child_by_field_name("name").end_byte].decode(errors="replace") == "prefix"),
            None,
        )
        if prefix_arg is None:
            # No prefix= at all - an ordinary FastAPI pattern for mounting a
            # router unprefixed alongside also mounting it elsewhere under a
            # versioned/admin prefix. Recorded as an explicit empty-string
            # mount rather than skipped: skipping it left this router's
            # mounts list empty for this call, and if the same router also
            # had one explicitly-prefixed mount elsewhere, that non-empty
            # list silently suppressed the fan-out branch that would have
            # emitted the implicit mount's own unprefixed path - a real,
            # reachable endpoint dropped from the map entirely. compose()
            # below already treats an empty-string mount_prefix as "nothing
            # to join", so recording it here is enough to fix the fan-out.
            prefix_text = ""
        else:
            value = prefix_arg.child_by_field_name("value")
            is_dynamic = value is None or value.type != 'string' or any(child.type == 'interpolation' for child in value.named_children)
            if is_dynamic and dynamic_mounts is not None:
                dynamic_mounts.add((defining_file, router))
            if value is not None and value.type == 'attribute' and settings_defaults is not None:
                field = value.child_by_field_name('attribute')
                field_name = source[field.start_byte:field.end_byte].decode(errors='replace') if field else ''
                prefix_text = settings_defaults.get(field_name)
                if prefix_text is None:
                    continue
            elif is_dynamic:
                # prefix= given but not a literal string (a variable,
                # f-string, ...) - can't resolve it statically, so skip only
                # this mount rather than guessing at its value.
                continue
            else:
                prefix_text = _string_literal_text(value, source)
        prefixes.setdefault((defining_file, router), []).append(prefix_text)
        if mount_edges is not None:
            receiver = function.child_by_field_name('object')
            receiver_name = source[receiver.start_byte:receiver.end_byte].decode(errors='replace') if receiver is not None and receiver.type == 'identifier' else None
            parent = (_rel(repo_path, path), receiver_name)
            mount_edges.append(((defining_file, router), parent if parent in (router_constructors or {}) else None, prefix_text))
    return prefixes


def _enrich_fastapi_inherited_dependencies(endpoints: list[dict], repo_path: Path, source_paths: list[Path], parser: Parser) -> None:
    """Propagate literal FastAPI app/router/include_router dependencies to each route in that file."""
    wanted = [e for e in endpoints if e.get("framework") in {"fastapi", "flask_or_fastapi"}]
    if not wanted:
        return
    by_file: dict[str, list[dict]] = {}
    for endpoint in wanted:
        by_file.setdefault(endpoint.get("file", ""), []).append(endpoint)
    for path in source_paths:
        rel = _rel(repo_path, path)
        items = by_file.get(rel)
        if not items or path.suffix != ".py":
            continue
        source = read_bytes_or_none(path)
        if source is None:
            continue
        root = parser.parse(source).root_node
        text = source.decode("utf-8", "replace")
        # Each dependency list keeps the source text of the call that declared it, so the auth policy of one
        # declaration is never read from another declaration elsewhere in the file.
        router_deps: dict[str, tuple[list[str], str]] = {}
        app_deps: dict[str, tuple[list[str], str]] = {}
        include_deps: dict[str, list[tuple[list[str], str]]] = {}
        included_in: dict[str, set[str]] = {}
        for node in _walk_tree(root):
            if node.type != "call":
                continue
            fn = node.child_by_field_name("function")
            args = node.child_by_field_name("arguments")
            if fn is None or args is None:
                continue
            fn_text = source[fn.start_byte:fn.end_byte].decode(errors="replace")
            positional = [a for a in args.named_children if a.type != "keyword_argument"]
            if fn_text.endswith("include_router") and positional and positional[0].type == "identifier":
                child = source[positional[0].start_byte:positional[0].end_byte].decode(errors="replace")
                parent_name = fn_text.rsplit(".", 1)[0] if "." in fn_text else ""
                if parent_name.isidentifier():
                    included_in.setdefault(child, set()).add(parent_name)
            values = [a for a in args.named_children if a.type == "keyword_argument"]
            dependency_arg = next((a for a in values if source[a.child_by_field_name("name").start_byte:a.child_by_field_name("name").end_byte] == b"dependencies"), None)
            if dependency_arg is None:
                continue
            value = dependency_arg.child_by_field_name("value")
            value_text = source[value.start_byte:value.end_byte].decode(errors="replace") if value is not None else ""
            dependencies = list(dict.fromkeys(re.findall(r"(?:Depends|Security)\(\s*([A-Za-z_]\w*(?:\s*\([^()]*\))?)", value_text)))
            if not dependencies:
                continue
            if fn_text.endswith("APIRouter") or fn_text == "APIRouter" or fn_text.endswith("FastAPI") or fn_text == "FastAPI":
                parent = node.parent
                lhs = parent.child_by_field_name("left") if parent is not None and parent.type == "assignment" else None
                if lhs is not None:
                    name = source[lhs.start_byte:lhs.end_byte].decode(errors="replace")
                    target = router_deps if fn_text.endswith("APIRouter") else app_deps
                    target[name] = (dependencies, value_text)
            elif fn_text.endswith("include_router"):
                if positional and positional[0].type == "identifier":
                    include_deps.setdefault(source[positional[0].start_byte:positional[0].end_byte].decode(errors="replace"), []).append((dependencies, value_text))

        def declarations_for(receiver: str) -> list[tuple[list[str], str]]:
            """Dependency declarations that reach `receiver`: its own, every include_router(..) of it, and those of
            the app or router it is included in within this file."""
            found: list[tuple[list[str], str]] = []
            pending, seen = [receiver], set()
            while pending:
                name = pending.pop()
                if name in seen:
                    continue
                seen.add(name)
                found.extend(d for d in (app_deps.get(name), router_deps.get(name)) if d is not None)
                found.extend(include_deps.get(name, []))
                pending.extend(included_in.get(name, ()))
            return found

        for endpoint in items:
            line = int(endpoint.get("line") or 0)
            receiver = None
            for decorated in _walk_tree(root):
                if decorated.type != "decorated_definition":
                    continue
                for decorator in (c for c in decorated.children if c.type == "decorator"):
                    call = next((c for c in decorator.named_children if c.type == "call"), None)
                    if call is None or call.start_point[0] + 1 != line:
                        continue
                    fn = call.child_by_field_name("function")
                    obj = fn.child_by_field_name("object") if fn is not None and fn.type == "attribute" else None
                    if obj is not None and obj.type == "identifier":
                        receiver = source[obj.start_byte:obj.end_byte].decode(errors="replace")
            declared = declarations_for(receiver) if receiver else []
            dependencies = list(dict.fromkeys(name for names, _text in declared for name in names))
            if not dependencies:
                continue
            endpoint["middleware"] = list(dict.fromkeys(endpoint.get("middleware", []) + dependencies))
            auth = [name for name in dependencies if _is_auth_related_evidence(name)]
            if auth:
                # Dependencies stack, so one required declaration makes the route require auth; "not required" holds
                # only when every declaration that names auth says so.
                requirements = [_auth_requirement(names, text) for names, text in declared if any(_is_auth_related_evidence(n) for n in names)]
                required = True if True in requirements else False if requirements and all(r is False for r in requirements) else None
                endpoint["auth"] = {
                    "evidence": auth,
                    "source": "FastAPI inherited route dependency",
                    "required": required,
                }
            endpoint.setdefault("field_provenance", {})["middleware"] = {
                "source": "fastapi_router_or_app_dependency", "confidence": "declared", "evidence": dependencies,
            }


def _settings_path_defaults(root: Node, source: bytes) -> list[tuple[str, str]]:
    """Collect literal path defaults on settings classes as possible, not effective, values."""
    found = []
    for cls in _walk_tree(root):
        if cls.type != 'class_definition':
            continue
        name, body = cls.child_by_field_name('name'), cls.child_by_field_name('body')
        if name is None or body is None or not source[name.start_byte:name.end_byte].decode(errors='replace').endswith(('Settings', 'Config')):
            continue
        for statement in body.named_children:
            if statement.type != 'expression_statement' or not statement.named_children:
                continue
            assignment = statement.named_children[0]
            if assignment.type != 'assignment':
                continue
            key, value = assignment.child_by_field_name('left'), assignment.child_by_field_name('right')
            if key is None or key.type != 'identifier' or value is None or value.type != 'string':
                continue
            literal = _string_literal_text(value, source)
            if literal.startswith('/') and not literal.startswith('//') and '?' not in literal and '#' not in literal and '{' not in literal:
                found.append((source[key.start_byte:key.end_byte].decode(errors='replace'), literal))
    return found


def _fastapi_router_constructors(root: Node, source: bytes, rel_path: str) -> dict:
    """Literal APIRouter constructor prefixes used when composing nested mounts."""
    result = {}
    for node in _walk_tree(root):
        if node.type != 'assignment':
            continue
        ancestor = node.parent
        while ancestor is not None and ancestor.type not in {'function_definition', 'class_definition', 'module'}:
            ancestor = ancestor.parent
        if ancestor is None or ancestor.type != 'module':
            continue
        name, value = node.child_by_field_name('left'), node.child_by_field_name('right')
        if name is None or name.type != 'identifier' or value is None or value.type != 'call':
            continue
        function = value.child_by_field_name('function')
        if function is None or source[function.start_byte:function.end_byte].decode(errors='replace').split('.')[-1] != 'APIRouter':
            continue
        args = value.child_by_field_name('arguments')
        prefix = ''
        for arg in args.named_children if args else []:
            if arg.type == 'keyword_argument':
                key, val = arg.child_by_field_name('name'), arg.child_by_field_name('value')
                if key and source[key.start_byte:key.end_byte] == b'prefix':
                    prefix = _string_literal_text(val, source) if val is not None and val.type == 'string' else None
        if prefix is not None:
            result[(rel_path, source[name.start_byte:name.end_byte].decode(errors='replace'))] = prefix
    return result


def _compose_fastapi_mounts(edges: list, constructors: dict) -> dict:
    """Compose literal router chains with a bounded traversal; preserve multiple mounts."""
    incoming = {}
    for child, parent, prefix in edges:
        incoming.setdefault(child, []).append((parent, prefix))
    result = {}
    for child in incoming:
        paths, pending = [], [(child, '', frozenset())]
        while pending and len(paths) < 1024:
            current, suffix, seen = pending.pop()
            if current in seen or len(seen) >= 32:
                continue
            mounts = incoming.get(current)
            if not mounts:
                paths.append(suffix)
                continue
            for parent, prefix in mounts:
                combined = '/' + '/'.join(part.strip('/') for part in (prefix, suffix) if part.strip('/')) if prefix or suffix else ''
                if parent is None:
                    paths.append(combined)
                else:
                    parent_prefix = constructors.get(parent, '')
                    combined = '/' + '/'.join(part.strip('/') for part in (parent_prefix, combined) if part.strip('/')) if parent_prefix or combined else ''
                    pending.append((parent, combined, seen | {current}))
        if paths:
            result[child] = list(dict.fromkeys(paths))
    return result


def _walk_tree(root: Node):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.children))


_PY_ROUTE_VERBS = {"get", "post", "put", "delete", "patch", "head", "options"}


def _py_call_name(call: Node, source: bytes) -> tuple[str, str]:
    """(last name, full dotted text) of a call's callee: `web.get` -> (`get`, `web.get`)."""
    func = call.child_by_field_name("function")
    text = source[func.start_byte : func.end_byte].decode(errors="replace") if func is not None else ""
    return text.split(".")[-1], text


def _py_arguments(call: Node, source: bytes) -> tuple[list[Node], dict[str, Node]]:
    args = call.child_by_field_name("arguments")
    positional: list[Node] = []
    keyword: dict[str, Node] = {}
    for child in (args.named_children if args is not None else []):
        if child.type == "keyword_argument":
            key, value = child.child_by_field_name("name"), child.child_by_field_name("value")
            if key is not None and value is not None:
                keyword[source[key.start_byte : key.end_byte].decode(errors="replace")] = value
        else:
            positional.append(child)
    return positional, keyword


def _py_literal(node: Node | None, source: bytes) -> str | None:
    if node is None or node.type != "string" or any(c.type == "interpolation" for c in node.children):
        return None
    return _string_literal_text(node, source)


def _extract_aiohttp_route_tables(root: Node, source: bytes, rel_path: str) -> list[dict]:
    """aiohttp `RouteTableDef` routes (`routes = web.RouteTableDef()`, `@routes.get("/x")`, `routes.get("/x")(handler)` is not
    read), and the prefix their application is mounted under: `sub.add_routes(routes)` then `app.add_subapp("/api", sub)`
    gives `/api/x`. Only variables resolved inside this one file are followed; a prefix that comes from another module is
    not guessed. Also the prefix for `web.get(...)` entries inside `sub.add_routes([...])` (see `aiohttp_prefix_for`)."""
    tables: set[str] = set()
    parent: dict[str, tuple[str, str]] = {}
    mounted_on: dict[str, str] = {}

    def text(node: Node | None) -> str:
        return source[node.start_byte : node.end_byte].decode(errors="replace") if node is not None else ""

    def receiver(call: Node) -> str:
        func = call.child_by_field_name("function")
        obj = func.child_by_field_name("object") if func is not None and func.type == "attribute" else None
        return text(obj) if obj is not None and obj.type == "identifier" else ""

    for node in _walk_tree(root):
        if node.type == "assignment":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is not None and left.type == "identifier" and right is not None and right.type == "call" and _py_call_name(right, source)[0] == "RouteTableDef":
                tables.add(text(left))
        elif node.type == "call":
            name, _ = _py_call_name(node, source)
            owner = receiver(node)
            if not owner:
                continue
            positional, _kw = _py_arguments(node, source)
            if name == "add_subapp" and len(positional) >= 2 and positional[1].type == "identifier":
                prefix = _py_literal(positional[0], source)
                if prefix is not None:
                    parent[text(positional[1])] = (owner, prefix)
            elif name == "add_routes" and positional and positional[0].type == "identifier":
                mounted_on[text(positional[0])] = owner

    def prefix_of(app: str, seen: tuple[str, ...] = ()) -> str:
        if app not in parent or app in seen:
            return ""
        above, prefix = parent[app]
        return prefix_of(above, seen + (app,)) + "/" + prefix.strip("/") if prefix.strip("/") else prefix_of(above, seen + (app,))

    entries: list[dict] = []
    for decorated in _walk_tree(root):
        if decorated.type != "decorated_definition":
            continue
        fn = decorated.child_by_field_name("definition")
        if fn is None or fn.type != "function_definition":
            continue
        handler = text(fn.child_by_field_name("name"))
        for decorator in (c for c in decorated.children if c.type == "decorator"):
            call = next((c for c in decorator.named_children if c.type == "call"), None)
            if call is None or receiver(call) not in tables:
                continue
            name, _ = _py_call_name(call, source)
            positional, keyword = _py_arguments(call, source)
            if name in _PY_ROUTE_VERBS:
                method, path_node = name.upper(), positional[0] if positional else keyword.get("path")
            elif name == "route" and len(positional) >= 2:
                verb = _py_literal(positional[0], source)
                method, path_node = ("ANY" if verb == "*" else (verb or "").upper()), positional[1]
            else:
                continue
            path = _py_literal(path_node, source)
            if not method or path is None:
                continue
            prefix = prefix_of(mounted_on.get(receiver(call), ""))
            full = (prefix.rstrip("/") + "/" + path.lstrip("/")).rstrip("/") if prefix else path
            entries.append(
                {
                    "method": method,
                    "path": full or "/",
                    "framework": "aiohttp",
                    "file": rel_path,
                    "line": decorator.start_point[0] + 1,
                    "handler": handler,
                    "unresolved": False,
                    "note": None,
                }
            )
    return entries


def _extract_starlette_aiohttp_routes(root: Node, source: bytes, rel_path: str, framework: str) -> list[dict]:
    """Starlette: `Route("/x", endpoint, methods=[..])` and `WebSocketRoute`, with `Mount("/p", routes=[..])` prefixes,
    plus `app.add_route("/x", h, methods=[..])`. aiohttp: `web.get("/x", h)` (and post, put, ...), `web.route("GET", "/x", h)`,
    `app.router.add_get("/x", h)` and `add_route("GET", "/x", h)`."""
    entries: list[dict] = []

    def emit(method: str, path: str, handler: str, node: Node, prefix: str = "") -> None:
        full = (prefix.rstrip("/") + "/" + path.lstrip("/")).rstrip("/") if prefix else path
        entries.append(
            {
                "method": method,
                "path": full or "/",
                "framework": framework,
                "file": rel_path,
                "line": node.start_point[0] + 1,
                "handler": handler,
                "unresolved": False,
                "note": None,
            }
        )

    def mount_prefix(node: Node) -> str:
        parts: list[str] = []
        ancestor = node.parent
        while ancestor is not None:
            if ancestor.type == "call" and _py_call_name(ancestor, source)[0].lower() == "mount":
                positional = _py_arguments(ancestor, source)[0]
                literal = _py_literal(positional[0], source) if positional else None
                if literal:
                    parts.append(literal)
            ancestor = ancestor.parent
        return "".join("/" + p.strip("/") for p in reversed(parts) if p.strip("/"))

    def handler_of(node: Node | None) -> str:
        return source[node.start_byte : node.end_byte].decode(errors="replace")[:60] if node is not None else "unknown"

    for call in _walk_tree(root):
        if call.type != "call":
            continue
        name, dotted = _py_call_name(call, source)
        positional, keyword = _py_arguments(call, source)
        if framework == "starlette":
            if name in ("Route", "WebSocketRoute") or (name == "add_route" and "." in dotted) or name == "add_websocket_route":
                path = _py_literal(positional[0] if positional else keyword.get("path"), source)
                if path is None or not path.startswith("/"):
                    continue  # aiohttp's add_route("GET", "/x", h) has the verb first
                endpoint = positional[1] if len(positional) > 1 else keyword.get("endpoint") or keyword.get("route")
                methods_node = keyword.get("methods")
                methods = (
                    [m.upper() for m in re.findall(r"""["']([A-Za-z]+)["']""", source[methods_node.start_byte : methods_node.end_byte].decode(errors="replace"))]
                    if methods_node is not None
                    else ["WEBSOCKET"] if "WebSocket" in name or "websocket" in name else ["GET"]
                )
                prefix = mount_prefix(call)
                for method in methods:
                    emit(method, path, handler_of(endpoint), call, prefix)
        else:
            bare_ok = dotted == name and b"from aiohttp.web import" in source  # `from aiohttp.web import get`
            if name in _PY_ROUTE_VERBS and (dotted == f"web.{name}" or bare_ok) or (name.startswith("add_") and name[4:] in _PY_ROUTE_VERBS):
                verb = name if name in _PY_ROUTE_VERBS else name[4:]
                path = _py_literal(positional[0] if positional else keyword.get("path"), source)
                handler = positional[1] if len(positional) > 1 else keyword.get("handler")
                if path is not None:
                    emit(verb.upper(), path, handler_of(handler), call)
            elif name in ("route", "add_route") and ("web" in dotted or "router" in dotted) and (len(positional) >= 2 or keyword.get("path")):
                verb_node = positional[0] if positional else keyword.get("method")
                path_node = positional[1] if len(positional) > 1 else keyword.get("path")
                handler = positional[2] if len(positional) > 2 else keyword.get("handler")
                verb, path = _py_literal(verb_node, source), _py_literal(path_node, source)
                if verb is not None and path is not None:
                    emit(verb.upper() if verb != "*" else "ANY", path, handler_of(handler), call)
    return entries


_PYMISC_VERBS = {"get", "post", "put", "delete", "patch", "head", "options"}
_PYMISC_HANDLER_METHODS = ("get", "post", "put", "delete", "patch", "head", "options")


def _pymisc_text(node: Node | None, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode(errors="replace") if node is not None else ""


def _pymisc_string(node: Node | None, source: bytes) -> str | None:
    if node is None or node.type != "string" or any(c.type == "interpolation" for c in node.children):
        return None
    return "".join(_pymisc_text(c, source) for c in node.children if c.type == "string_content")


def _pymisc_call_args(call: Node, source: bytes) -> tuple[list[Node], dict[str, Node]]:
    args = call.child_by_field_name("arguments")
    positional: list[Node] = []
    keyword: dict[str, Node] = {}
    for child in (args.named_children if args is not None else []):
        if child.type == "keyword_argument":
            key, value = child.child_by_field_name("name"), child.child_by_field_name("value")
            if key is not None and value is not None:
                keyword[_pymisc_text(key, source)] = value
        else:
            positional.append(child)
    return positional, keyword


def _pymisc_strings(node: Node | None, source: bytes) -> list[str]:
    """Every string literal in a string or a list of strings."""
    if node is None:
        return []
    if node.type == "string":
        text = _pymisc_string(node, source)
        return [text] if text is not None else []
    return [t for c in node.named_children for t in _pymisc_strings(c, source)]


def _pymisc_entry(framework: str, method: str, path: str, rel_path: str, node: Node, handler: str, note: str | None = None) -> dict:
    return {
        "method": method,
        "path": path or "/",
        "framework": framework,
        "file": rel_path,
        "line": node.start_point[0] + 1,
        "handler": handler,
        "unresolved": False,
        "note": note,
    }


def _pymisc_class_methods(root: Node, source: bytes, class_name: str) -> list[str] | None:
    for cls in _walk_tree(root):
        if cls.type == "class_definition" and _pymisc_text(cls.child_by_field_name("name"), source) == class_name:
            body = cls.child_by_field_name("body")
            names = []
            for child in (body.named_children if body is not None else []):
                fn = child.child_by_field_name("definition") if child.type == "decorated_definition" else child
                if fn is not None and fn.type == "function_definition":
                    names.append(_pymisc_text(fn.child_by_field_name("name"), source))
            return names
    return None


def _extract_python_decorator_routes(root: Node, source: bytes, rel_path: str, framework: str) -> list[dict]:
    """Bottle and Litestar: the bare decorators `@get('/x')`, `@post`, `@route('/x', method='POST')` (Bottle; GET when no
    method is given) and `@route('/x', http_method=[...])` (Litestar), where a Litestar `Controller`'s `path = '/p'` prefixes
    its handlers. A decorator on a receiver (`@app.get`) is the Flask/FastAPI matcher's."""
    entries: list[dict] = []
    for decorated in _walk_tree(root):
        if decorated.type != "decorated_definition":
            continue
        fn = decorated.child_by_field_name("definition")
        if fn is None or fn.type != "function_definition":
            continue
        handler = _pymisc_text(fn.child_by_field_name("name"), source)
        prefix = ""
        block = decorated.parent
        enclosing = block.parent if block is not None and block.type == "block" else None
        if enclosing is not None and enclosing.type != "class_definition":
            enclosing = None  # a handler nested in another function does not belong to the enclosing class
        if enclosing is not None and framework == "litestar":
            body = enclosing.child_by_field_name("body")
            for stmt in (body.named_children if body is not None else []):
                assign = stmt.named_children[0] if stmt.type == "expression_statement" and stmt.named_children else None
                if assign is not None and assign.type == "assignment" and _pymisc_text(assign.child_by_field_name("left"), source) == "path":
                    prefix = _pymisc_string(assign.child_by_field_name("right"), source) or ""
        for decorator in (c for c in decorated.children if c.type == "decorator"):
            call = next((c for c in decorator.named_children if c.type == "call"), None)
            if call is None:
                continue
            func = call.child_by_field_name("function")
            if func is None or func.type != "identifier":
                continue
            name = _pymisc_text(func, source)
            positional, keyword = _pymisc_call_args(call, source)
            if name in _PYMISC_VERBS:
                methods = [name.upper()]
            elif name == "route":
                key = keyword.get("method") or keyword.get("http_method")
                methods = [m.upper() for m in _pymisc_strings(key, source)] or ["GET"]
            else:
                continue
            paths = _pymisc_strings(positional[0] if positional else keyword.get("path"), source) or ([""] if framework == "litestar" else [])
            for path in paths:
                joined = (prefix.rstrip("/") + "/" + path.lstrip("/")).rstrip("/") if prefix else path
                for method in methods:
                    entries.append(_pymisc_entry(framework, method, joined, rel_path, decorator, handler))
    return entries


def _tornado_pattern_to_path(pattern: str) -> str:
    """A Tornado route is a regular expression: `/items/(\\d+)$` -> `/items/{param:\\d+}`, `(?P<id>[^/]+)` -> `{id}`.
    Only constraints that can be stated exactly are kept (digits only, a catch-all); any other body becomes a plain parameter."""
    path = pattern.lstrip("^").rstrip("$")

    def constraint(body: str) -> str:
        if body in (r"\d+", "[0-9]+"):
            return r"\d+"  # `\d*` also allows empty, so it is not the same constraint and stays a plain parameter
        if body in (".*", ".+"):
            return body  # kept as written: `.+` needs at least one character
        return ""

    def group(match: re.Match) -> str:
        name, body = match.group("name") or "param", constraint(match.group("body"))
        return "{" + name + (":" + body if body else "") + "}"

    return re.sub(r"\((?:\?P<(?P<name>\w+)>)?(?P<body>(?:[^()]|\([^()]*\))*)\)", group, path)


def _extract_tornado_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    """Tornado: `Application([(r"/users", UserHandler), url(r"/x/(\\d+)", H)])`. The verbs are the handler class's
    `get` / `post` / ... methods when the class is in the same file, otherwise any method."""
    entries: list[dict] = []
    for call in _walk_tree(root):
        if call.type != "call" or _pymisc_text(call.child_by_field_name("function"), source) not in (
            "tornado.web.Application", "web.Application", "Application"
        ):
            continue  # not MyApplication / WsgiApplication / aiohttp's web.Application
        positional, keyword = _pymisc_call_args(call, source)
        routes = positional[0] if positional else keyword.get("handlers")
        for item in (routes.named_children if routes is not None and routes.type == "list" else []):
            parts = item.named_children
            if item.type == "call":  # url(r"/x", H)
                args, _kw = _pymisc_call_args(item, source)
                parts = args
            if len(parts) < 2:
                continue
            pattern = _pymisc_string(parts[0], source)
            if pattern is None:
                continue
            path = _tornado_pattern_to_path(pattern)
            handler = _pymisc_text(parts[1], source).split(".")[-1]
            methods = _pymisc_class_methods(root, source, handler)
            verbs = [m.upper() for m in (methods or []) if m in _PYMISC_HANDLER_METHODS]
            for verb in verbs or ["ANY"]:
                missing = "handler class not found in this file" if methods is None else "handler class defines no get/post/... method"
                entries.append(_pymisc_entry("tornado", verb, path, rel_path, item, handler, None if verbs else missing))
    return entries


def _extract_falcon_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    """Falcon: `app.add_route('/x', Resource())`; the verbs are the resource class's `on_get` / `on_post` / ... methods
    (any method when the class is not in this file)."""
    entries: list[dict] = []
    for call in _walk_tree(root):
        if call.type != "call":
            continue
        func = call.child_by_field_name("function")
        if func is None or func.type != "attribute" or _pymisc_text(func.child_by_field_name("attribute"), source) != "add_route":
            continue
        positional, _kw = _pymisc_call_args(call, source)
        path = _pymisc_string(positional[0], source) if positional else None
        if path is None or len(positional) < 2:
            continue
        target = positional[1]
        class_name = _pymisc_text(target.child_by_field_name("function") if target.type == "call" else target, source).split(".")[-1]
        methods = _pymisc_class_methods(root, source, class_name)
        verbs = [m[3:].upper() for m in (methods or []) if m.startswith("on_") and m[3:] in _PYMISC_HANDLER_METHODS]
        for verb in verbs or ["ANY"]:
            missing = "resource class not found in this file" if methods is None else "resource class has no on_get/on_post/... method"
            entries.append(_pymisc_entry("falcon", verb, path, rel_path, call, class_name, None if verbs else missing))
    return entries


def _pyramid_collect_routes(root: Node, source: bytes) -> dict[str, str]:
    """`config.add_route('home', '/home')` -> {'home': '/home'} (literal name and pattern only)."""
    routes: dict[str, str] = {}
    for call in _walk_tree(root):
        if call.type != "call":
            continue
        func = call.child_by_field_name("function")
        if func is None or func.type != "attribute" or _pymisc_text(func.child_by_field_name("attribute"), source) != "add_route":
            continue
        positional, keyword = _pymisc_call_args(call, source)
        name = _pymisc_string(positional[0] if positional else keyword.get("name"), source)
        pattern = _pymisc_string(positional[1] if len(positional) > 1 else keyword.get("pattern"), source)
        if name is not None and pattern is not None:
            routes.setdefault(name, pattern)
    return routes


def _pyramid_pattern_for(name: str, view_file: str, routes: dict[str, dict[str, str]]) -> str | None:
    """The pattern for a route name: the definition in the view's own file, else the one in the nearest directory
    (a repository can hold many unrelated apps that each call their route `home`)."""
    defined = routes.get(name)
    if not defined:
        return None
    if view_file in defined:
        return defined[view_file]
    view_parts = view_file.split("/")[:-1]

    def shared(other: str) -> int:
        count = 0
        for a, b in zip(view_parts, other.split("/")[:-1]):
            if a != b:
                break
            count += 1
        return count

    best = max(sorted(defined), key=shared)
    return defined[best]


def _extract_pyramid_routes(root: Node, source: bytes, rel_path: str, routes: dict[str, dict[str, str]]) -> list[dict]:
    """Pyramid views: `@view_config(route_name='home', request_method='GET')` on functions and methods,
    `@view_defaults(route_name=...)` on a class, and `config.add_view(fn, route_name=..., request_method=...)`. The path is
    the pattern `config.add_route('home', '/home')` registered for that name anywhere in the repository; the method is
    ANY when no `request_method` is given."""
    entries: list[dict] = []

    def emit(route_name: str | None, methods_node: Node | None, node: Node, handler: str) -> None:
        if route_name is None:
            return
        pattern = _pyramid_pattern_for(route_name, rel_path, routes)
        methods = [m.upper() for m in _pymisc_strings(methods_node, source)] or ["ANY"]
        for method in methods:
            entries.append(
                _pymisc_entry(
                    "pyramid", method, pattern or "/", rel_path, node, handler,
                    None if pattern is not None else f"route '{route_name}' has no add_route in the repository",
                )
            )

    for node in _walk_tree(root):
        if node.type == "decorated_definition":
            fn = node.child_by_field_name("definition")
            if fn is None or fn.type != "function_definition":
                continue
            default_route: str | None = None
            klass = node.parent
            while klass is not None and klass.type != "class_definition":
                klass = klass.parent
            if klass is not None and klass.parent is not None and klass.parent.type == "decorated_definition":
                for decorator in (c for c in klass.parent.children if c.type == "decorator"):
                    call = next((c for c in decorator.named_children if c.type == "call"), None)
                    if call is not None and _pymisc_text(call.child_by_field_name("function"), source).endswith("view_defaults"):
                        default_route = _pymisc_string(_pymisc_call_args(call, source)[1].get("route_name"), source)
            handler = _pymisc_text(fn.child_by_field_name("name"), source)
            for decorator in (c for c in node.children if c.type == "decorator"):
                call = next((c for c in decorator.named_children if c.type == "call"), None)
                if call is None or not _pymisc_text(call.child_by_field_name("function"), source).endswith("view_config"):
                    continue
                _pos, keyword = _pymisc_call_args(call, source)
                emit(_pymisc_string(keyword.get("route_name"), source) or default_route, keyword.get("request_method"), decorator, handler)
        elif node.type == "call":
            func = node.child_by_field_name("function")
            if func is not None and func.type == "attribute" and _pymisc_text(func.child_by_field_name("attribute"), source) == "add_view":
                positional, keyword = _pymisc_call_args(node, source)
                emit(_pymisc_string(keyword.get("route_name"), source), keyword.get("request_method"), node, _pymisc_text(positional[0], source)[:60] if positional else "unknown")
    return entries


def _extract_flask_fastapi_routes(
    root: Node,
    source: bytes,
    rel_path: str,
    external_router_mount_prefixes: dict[tuple[str, str], list[str]] | None = None,
    flask_blueprint_prefixes: dict[tuple[str, str], list[str]] | None = None,
    flask_unresolved_blueprints: set[tuple[str, str]] | None = None,
    flask_key_for=None,
    uncertain_router_keys: set | None = None,
) -> list[dict]:
    entries: list[dict] = []

    # Sanic and Quart use the same decorator shapes. Infer a file-wide
    # framework only when imports identify one unambiguous framework;
    # do not mistake comments, strings or relative imports for evidence.
    imported_frameworks: set[str] = set()
    if b"fastapi" in source or b"sanic" in source or b"quart" in source:
        for node in _walk_tree(root):
            if node.type == "import_from_statement":
                module = node.child_by_field_name("module_name")
                modules = [module] if module is not None else []
            elif node.type == "import_statement":
                modules = node.children_by_field_name("name")
            else:
                continue
            for module in modules:
                if module.type == "aliased_import":
                    module = module.child_by_field_name("name")
                if module is not None and module.type == "dotted_name":
                    name = source[module.start_byte:module.end_byte].decode(errors="replace").split(".")[0]
                    if name in {"flask", "fastapi", "sanic", "quart"}:
                        imported_frameworks.add(name)
    alternate_framework = (
        next(iter(imported_frameworks))
        if imported_frameworks in ({"sanic"}, {"quart"})
        else None
    )

    def literal(node: Node | None) -> str | None:
        if node is None or node.type != "string":
            return None
        return _string_literal_text(node, source)

    def join_prefix(prefix: str, path: str) -> str:
        if not prefix:
            return path
        if not path:
            return prefix
        return f"/{prefix.strip('/')}/{path.strip('/')}" if path != "/" else f"/{prefix.strip('/')}/"

    router_prefixes: dict[str, str] = {}
    # external_router_mount_prefixes is keyed by (defining_file, router_name)
    # - "router" is the idiomatic FastAPI variable name, so two different
    # files' routers both imported under that same conventional bare name
    # would otherwise collide (see before_launch_fixes.md Batch 4 finding
    # #4). Filtering to entries whose defining file is THIS file before
    # dropping down to a bare-name dict is what disambiguates them: this
    # file's own "router" only ever picks up mounts resolved back to it.
    router_mount_prefixes: dict[str, list[str]] = {
        name: list(prefixes)
        for (defining_file, name), prefixes in (external_router_mount_prefixes or {}).items()
        if defining_file == rel_path
    }

    def collect_static_prefixes(root: Node) -> None:
        # Iterative, not recursive - see graph.py's walk() for why. Prunes
        # rather than descending unconditionally (skips function/class
        # bodies below, per the module-scope note further down), so it
        # can't reuse the plain _walk_tree() generator the unconditional
        # walks in this file were converted to.
        stack = [root]
        while stack:
            n = stack.pop()
            collect_static_prefixes_body(n)
            if n.type not in ("function_definition", "class_definition"):
                stack.extend(reversed(n.children))

    def collect_static_prefixes_body(n: Node) -> None:
        # include_router(...) prefixes are deliberately NOT collected here even
        # when the call happens to live in this same file - map_api_endpoints's
        # cross-file pre-pass (_collect_fastapi_include_prefixes) already scans
        # every .py file, this one included, and hands the result in via
        # external_router_mount_prefixes. Collecting it again here double-counted
        # the prefix for any router mounted in the same file it's defined in
        # (e.g. router = APIRouter(...); ...; app.include_router(router, prefix=...)
        # all in one module) - confirmed via a real map_api_endpoints() run:
        # "/internal" was applied twice, producing .../internal/internal/....
        #
        # Restricted to module scope: router_prefixes is a flat dict keyed
        # only by variable name text, with no notion of which scope an
        # identifier belongs to. Descending into function/class bodies let
        # an unrelated local `router = APIRouter(...)` (the idiomatic
        # FastAPI factory-function shape reusing the "router" name)
        # silently overwrite the real module-level router's prefix -
        # confirmed directly: a `make_test_router()` helper building its
        # own local router flipped every `@router.get(...)` in the module
        # onto the local router's prefix instead. The router a decorator
        # actually binds to is always resolved from module scope (a
        # decorator can only reference a name already in scope at that
        # point), so nothing below module level is ever a real match here.
        # (function_definition/class_definition bodies are pruned by the
        # caller below, before it ever reaches this function.)
        if n.type == "call":
            function = n.child_by_field_name("function")
            args = n.child_by_field_name("arguments")
            if function is not None and args is not None:
                function_text = source[function.start_byte:function.end_byte].decode(errors="replace")
                if function.type == "identifier" and function_text == "APIRouter":
                    parent = n.parent
                    if parent is not None and parent.type == "assignment":
                        left = parent.child_by_field_name("left")
                        if left is not None and left.type == "identifier":
                            prefix_arg = next(
                                (arg for arg in args.named_children if arg.type == "keyword_argument"
                                 and source[arg.child_by_field_name("name").start_byte:arg.child_by_field_name("name").end_byte].decode(errors="replace") == "prefix"),
                                None,
                            )
                            prefix = literal(prefix_arg.child_by_field_name("value")) if prefix_arg else None
                            if prefix is not None:
                                router_prefixes[source[left.start_byte:left.end_byte].decode(errors="replace")] = prefix

    collect_static_prefixes(root)
    # FastAPI security schemes bound to a module variable (`bearer = HTTPBearer()`): a route depending on one requires credentials
    # unless the scheme was built with auto_error=False
    security_schemes = {
        match.group(1): "auto_error=False" not in match.group(2).replace(" ", "")
        for match in re.finditer(
            r"(?m)^(\w+)\s*(?::[^=\n]+)?=\s*(?:\w+\.)*(?:HTTPBearer|HTTPBasic|HTTPDigest|OAuth2PasswordBearer|OAuth2AuthorizationCodeBearer|OAuth2|OpenIdConnect|APIKeyHeader|APIKeyQuery|APIKeyCookie)\s*\((.*)\)",
            source.decode("utf-8", errors="replace"))
    } if b"fastapi" in source else {}

    for n in _walk_tree(root):
        if n.type == "decorated_definition":
            definition = n.child_by_field_name("definition")
            handler = "unknown"
            if definition is not None and definition.type == "function_definition":
                name_node = definition.child_by_field_name("name")
                if name_node is not None:
                    handler = source[name_node.start_byte : name_node.end_byte].decode(errors="replace")

            for decorator in (c for c in n.children if c.type == "decorator"):
                call = next((c for c in decorator.named_children if c.type == "call"), None)
                if call is None:
                    continue
                func = call.child_by_field_name("function")
                if func is None or func.type != "attribute":
                    continue
                attribute_node = func.child_by_field_name("attribute")
                if attribute_node is None:
                    continue
                attribute_name = source[
                    attribute_node.start_byte : attribute_node.end_byte
                ].decode(errors="replace")

                args = call.child_by_field_name("arguments")
                if args is None:
                    continue
                path_node = next((a for a in args.named_children if a.type == "string"), None)
                if path_node is None:
                    continue
                path = _string_literal_text(path_node, source)
                router_object = func.child_by_field_name("object")
                router_name = (
                    source[router_object.start_byte:router_object.end_byte].decode(errors="replace")
                    if router_object is not None and router_object.type == "identifier"
                    else None
                )
                # A router mounted at more than one prefix (include_router(router,
                # prefix="/api") in one place, include_router(router, prefix="/admin")
                # in another) is reachable at each mount separately - every route on it
                # really exists at both "/api/..." and "/admin/...". Chaining the mount
                # prefixes onto one path instead produced a single, wrong compound path
                # ("/api/admin/...") and silently dropped the other mount's endpoint
                # entirely. Each mount prefix now composes with the router's own
                # constructor prefix (if any) into its own separate path.
                constructor_prefix = router_prefixes.get(router_name) if router_name is not None else None
                mount_prefixes = (
                    router_mount_prefixes.get(router_name, []) if router_name is not None else []
                )
                blueprint_key = (
                    (flask_key_for(router_name) if flask_key_for else (rel_path, router_name))
                    if router_name is not None else None
                )
                is_blueprint = bool(flask_blueprint_prefixes) and blueprint_key in flask_blueprint_prefixes
                bp_unresolved = is_blueprint and blueprint_key in (flask_unresolved_blueprints or set())
                bp_note = "blueprint url_prefix is not a string literal; the real path is unknown" if bp_unresolved else None
                uncertain_mount = not is_blueprint and (rel_path, router_name) in (uncertain_router_keys or set())
                if uncertain_mount:
                    bp_note = 'router mount prefix is dynamic; this path may be incomplete'
                if is_blueprint:
                    # Flask's own rules, resolved across files (see flask_blueprints): the full prefixes this
                    # blueprint is reachable at replace the FastAPI-style constructor + mount composition.
                    constructor_prefix = None
                    mount_prefixes = list(flask_blueprint_prefixes[blueprint_key])

                def compose(mount_prefix: str | None, _path: str = path) -> str:
                    composed = _path
                    if constructor_prefix:
                        composed = join_prefix(constructor_prefix, composed)
                    if mount_prefix:
                        composed = join_prefix(mount_prefix, composed)
                    return composed

                paths = [compose(mp) for mp in mount_prefixes] if mount_prefixes else [compose(None)]
                line = decorator.start_point[0] + 1
                route_metadata = _endpoint_handler_metadata(definition, source, route_node=n)
                # Decorators other than route registration (`@login_required`, `@jwt_required()`, `@admin_only`) wrap the view
                other_decorators = [source[c.start_byte:c.end_byte].decode(errors="replace") for c in n.children
                                    if c.type == "decorator" and c is not decorator and not _is_route_registration_decorator(c, source)]
                if other_decorators:
                    route_metadata["middleware"] = list(dict.fromkeys(route_metadata.get("middleware", []) + other_decorators))
                if definition is not None and definition.type == "function_definition":
                    for route_arg in args.named_children:
                        if route_arg.type != "keyword_argument":
                            continue
                        key_node = route_arg.child_by_field_name("name")
                        value_node = route_arg.child_by_field_name("value")
                        if key_node is None or value_node is None:
                            continue
                        key_text = source[key_node.start_byte:key_node.end_byte].decode(errors="replace")
                        value_text = source[value_node.start_byte:value_node.end_byte].decode(errors="replace")
                        if key_text == "response_model" and value_node.type in {"identifier", "attribute", "subscript"}:
                            route_metadata["response_type"] = value_text
                        elif key_text == "status_code" and value_node.type == "integer":
                            route_metadata["status_codes"] = sorted(set(route_metadata["status_codes"]) | {*_status_literal(value_text)})
                        elif key_text == "dependencies":
                            dependencies = re.findall(r"(?:Depends|Security)\(\s*([A-Za-z_]\w*(?:\s*\([^()]*\))?)", value_text)
                            route_metadata["middleware"] = list(dict.fromkeys(route_metadata["middleware"] + dependencies))
                            auth_dependencies = [name for name in dependencies if _is_auth_related_evidence(name)]
                            if auth_dependencies:
                                route_metadata["auth"] = {
                                    "evidence": auth_dependencies,
                                    "source": "route dependency",
                                    "required": _auth_requirement(auth_dependencies, value_text),
                                }

                bound_schemes = [name for name in route_metadata.get("middleware", []) if name in security_schemes]
                if bound_schemes and not (route_metadata.get("auth") or {}).get("required") is not None:
                    route_metadata["auth"] = {"evidence": bound_schemes, "source": "FastAPI security scheme dependency",
                                              "required": any(security_schemes[name] for name in bound_schemes)}

                # FastAPI's `url_path_for()` resolves the explicit `name=` on
                # APIRouter decorators. Preserve that symbol so client URL
                # extraction can resolve the reverse route without guessing.
                route_name = None
                if "fastapi" in imported_frameworks:
                    for arg in args.named_children:
                        if arg.type == "keyword_argument":
                            key = arg.child_by_field_name("name")
                            value = arg.child_by_field_name("value")
                            if key is not None and source[key.start_byte:key.end_byte] == b"name" and value is not None:
                                route_name = _string_literal_text(value, source) if value.type == "string" else None
                                break

                if attribute_name in ("route", "api_route"):  # `api_route` is FastAPI's `route`
                    methods = ["GET"]
                    for arg in args.named_children:
                        if arg.type != "keyword_argument":
                            continue
                        kw_name = arg.child_by_field_name("name")
                        if kw_name is None:
                            continue
                        if source[kw_name.start_byte : kw_name.end_byte].decode(errors="replace") != "methods":
                            continue
                        value = arg.child_by_field_name("value")
                        # a list, tuple or set of strings: methods=["POST"], methods=("POST",), methods={"GET", "POST"}
                        if value is not None and value.type in ("list", "tuple", "set"):
                            methods = [
                                _string_literal_text(item, source).upper()
                                for item in value.named_children
                                if item.type == "string"
                            ]
                    for method in methods:
                        for entry_path in paths:
                            entries.append(
                                {
                                    "method": method,
                                    "path": entry_path,
                                    "framework": alternate_framework or ("flask_or_fastapi" if attribute_name == "api_route" else "flask"),
                                    "file": rel_path,
                                    "line": line,
                                    "handler": handler,
                                    **route_metadata,
                                    **({"route_name": route_name} if route_name else {}),
                                    "unresolved": bp_unresolved,
                                    "note": bp_note,
                                    **({'confidence': 'inferred'} if uncertain_mount else {}),
                                }
                            )
                elif attribute_name in _ROUTE_VERB_METHODS:
                    for entry_path in paths:
                        entries.append(
                            {
                                "method": attribute_name.upper(),
                                "path": entry_path,
                                "framework": alternate_framework or ("flask" if is_blueprint else "flask_or_fastapi"),
                                "file": rel_path,
                                "line": line,
                                "handler": handler,
                                **route_metadata,
                                **({"route_name": route_name} if route_name else {}),
                                "unresolved": bp_unresolved,
                                "note": bp_note,
                                **({'confidence': 'inferred'} if uncertain_mount else {}),
                            }
                        )
    return entries


def _extract_django_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries: list[dict] = []
    function_definitions: dict[str, list[Node]] = {}
    for node in _walk_tree(root):
        if node.type != "function_definition":
            continue
        name = node.child_by_field_name("name")
        if name is not None:
            function_definitions.setdefault(source[name.start_byte:name.end_byte].decode(errors="replace"), []).append(node)
    # Plain lists of path() calls other than `urlpatterns` (`api_patterns = [...]`), so `include(api_patterns)` in the
    # same file can be followed.
    named_lists: dict[str, Node] = {}
    for n in _walk_tree(root):
        if n.type == "assignment":
            left, right = n.child_by_field_name("left"), n.child_by_field_name("right")
            if left is not None and left.type == "identifier" and right is not None and right.type == "list":
                name = source[left.start_byte : left.end_byte].decode(errors="replace")
                if name != "urlpatterns":
                    named_lists[name] = right

    def included_list(call: Node) -> Node | None:
        """The list node a `path("x/", include(<list>))` call includes, when it is in this file."""
        func = call.child_by_field_name("function")
        args = call.child_by_field_name("arguments")
        if func is None or args is None or func.type != "identifier" or source[func.start_byte : func.end_byte].decode(errors="replace") not in _DJANGO_ROUTE_FUNCS:
            return None
        positional = [a for a in args.named_children if a.type != "keyword_argument"]
        if len(positional) < 2 or positional[1].type != "call":
            return None
        inner = positional[1]
        inner_func, inner_args = inner.child_by_field_name("function"), inner.child_by_field_name("arguments")
        if inner_func is None or inner_args is None or source[inner_func.start_byte : inner_func.end_byte].decode(errors="replace") != "include" or not inner_args.named_children:
            return None
        target = inner_args.named_children[0]
        if target.type == "list":
            return target
        if target.type == "identifier":
            return named_lists.get(source[target.start_byte : target.end_byte].decode(errors="replace"))
        return None

    def expand(items: list[Node], prefix: str, depth: int) -> None:
        for item in items:
            nested = included_list(item) if depth < 5 else None
            if nested is not None:
                args = item.child_by_field_name("arguments")
                first = next((a for a in args.named_children if a.type != "keyword_argument"), None)
                if first is not None and first.type == "string":
                    expand(list(nested.named_children), prefix + _string_literal_text(first, source), depth + 1)
                    continue
            entry = _django_call_to_entry(item, source, rel_path, function_definitions)
            if entry is not None:
                entry = dict(entry, path=prefix + entry["path"]) if prefix else entry
                entries.append(entry)

    for n in _walk_tree(root):
        # "urlpatterns += [...]" (splitting the list across an initial
        # assignment plus one or more extensions - an ordinary, documented
        # Django organizing pattern) parses to augmented_assignment, a
        # distinct node type from plain assignment - the unconditional
        # recursion below already walks into it, but nothing matched it
        # for extraction, so every route declared this way was silently
        # missing from the endpoint inventory with no indication anything
        # was skipped (audit finding 27). Both node types use the same
        # left/right field names in this grammar, confirmed directly.
        if n.type in ("assignment", "augmented_assignment"):
            left = n.child_by_field_name("left")
            right = n.child_by_field_name("right")
            is_urlpatterns = (
                left is not None
                and left.type == "identifier"
                and source[left.start_byte : left.end_byte].decode(errors="replace") == "urlpatterns"
            )
            if is_urlpatterns and right is not None and right.type == "list":
                expand(list(right.named_children), "", 0)
    return entries


def _is_route_registration_decorator(decorator: Node, source: bytes) -> bool:
    """`@app.route(..)`, `@router.get(..)`, `@bp.post(..)`: a decorator that registers the view rather than wrapping it."""
    call = next((c for c in decorator.named_children if c.type == "call"), None)
    func = call.child_by_field_name("function") if call is not None else None
    if func is None or func.type != "attribute":
        return False
    attribute = func.child_by_field_name("attribute")
    name = source[attribute.start_byte:attribute.end_byte].decode(errors="replace") if attribute is not None else ""
    return name in _ROUTE_VERB_METHODS or name in ("route", "api_route", "websocket", "add_url_rule", "errorhandler", "before_request", "after_request")


def _django_call_to_entry(call: Node, source: bytes, rel_path: str, function_definitions: dict[str, list[Node]] | None = None) -> dict | None:
    if call.type != "call":
        return None
    func = call.child_by_field_name("function")
    if func is None or func.type != "identifier":
        return None
    func_name = source[func.start_byte : func.end_byte].decode(errors="replace")
    if func_name not in _DJANGO_ROUTE_FUNCS and func_name != "include":
        return None

    args = call.child_by_field_name("arguments")
    if args is None:
        return None
    positional = [a for a in args.named_children if a.type != "keyword_argument"]
    if not positional or positional[0].type != "string":
        return None
    path = _string_literal_text(positional[0], source)
    line = call.start_point[0] + 1

    if func_name == "include":
        return {
            "method": None,
            "path": path,
            "framework": "django",
            "file": rel_path,
            "line": line,
            "handler": "include(...)",
            "unresolved": True,
            "note": None,
        }

    handler = "unknown"
    route_metadata = {}
    if len(positional) >= 2:
        view = positional[1]
        handler = source[view.start_byte : view.end_byte].decode(errors="replace")
        handler_name = handler.rsplit(".", 1)[-1]
        definitions = (function_definitions or {}).get(handler_name, []) if view.type == "identifier" else []
        if len(definitions) == 1:
            definition = definitions[0]
            route_metadata = _endpoint_handler_metadata(definition, source, route_node=definition)
            wrapper = definition.parent if definition.parent is not None and definition.parent.type == "decorated_definition" else None
            decorators = [child for child in wrapper.children if child.type == "decorator"] if wrapper is not None else []
            decorator_names = [source[child.start_byte:child.end_byte].decode(errors="replace") for child in decorators]
            auth = [value for value in decorator_names if re.search(r"login_required|permission_required|user_passes_test|staff_member_required", value, re.I)]
            route_metadata["middleware"] = list(dict.fromkeys(route_metadata.get("middleware", []) + decorator_names))
            if auth:
                route_metadata["auth"] = {"evidence": auth, "source": "Django authorization decorator"}

    return {
        "method": "ANY",
        "path": path,
        "framework": "django",
        "file": rel_path,
        "line": line,
        "handler": handler,
        **route_metadata,
        "unresolved": False,
        "note": None,
    }


def _js_string_literal_text(node: Node, source: bytes) -> str:
    raw = source[node.start_byte : node.end_byte].decode(errors="replace")
    return raw.strip("'\"")


def _express_handler_label(node: Node | None, source: bytes) -> str:
    if node is None:
        return "unknown"
    if node.type == "identifier":
        return source[node.start_byte : node.end_byte].decode(errors="replace")
    if node.type == "member_expression":
        return source[node.start_byte : node.end_byte].decode(errors="replace")
    if node.type in {"arrow_function", "function_expression"}:
        named = node.child_by_field_name("name")
        if named is not None:
            return source[named.start_byte:named.end_byte].decode(errors="replace")
        # Inline Express callbacks often delegate to a named controller/service
        # function. Use the first non-response call target as a graph-linkable
        # handler label while retaining the inline span separately.
        body = node.child_by_field_name("body")
        if body is not None:
            for child in _walk_tree(body):
                if child.type != "call_expression":
                    continue
                target = child.child_by_field_name("function")
                if target is None:
                    continue
                label = source[target.start_byte:target.end_byte].decode(errors="replace")
                if label and not re.match(r"(?:res|reply|response|next)\.", label):
                    return label
    return "<inline handler>"


def _endpoint_comment(source: bytes, node: Node) -> str | None:
    before = source[:node.start_byte].decode("utf-8", errors="replace")
    close = before.rfind("*/")
    opening = before.rfind("/**", 0, close) if close >= 0 else -1
    if opening < 0:
        return None
    between = before[close + 2:]
    between = re.sub(r"(?m)^\s*@[$\w.]+(?:\s*\(.*\))?\s*$", "", between)
    if between.strip():
        return None
    body = before[opening + 3:close]
    lines = [re.sub(r"^\s*\* ?", "", line).rstrip() for line in body.splitlines()]
    return "\n".join(lines).strip() or None


_PRIMITIVE_TYPES = frozenset({
    "int", "integer", "long", "short", "byte", "char", "float", "double", "number", "decimal", "bool", "boolean", "str", "string",
    "uuid", "bigint", "bigdecimal", "biginteger", "date", "datetime", "localdate", "localdatetime", "instant", "uint", "ulong",
    "i8", "i16", "i32", "i64", "i128", "isize", "u8", "u16", "u32", "u64", "u128", "usize", "f32", "f64", "any", "object", "unknown",
    "mixed", "array", "list", "map", "dict", "bytes", "uint8", "uint16", "uint32", "uint64", "int8", "int16", "int32", "int64",
    "float32", "float64", "rune", "ushort", "sbyte", "char", "guid", "datetimeoffset", "timespan",
})
_TRANSPORT_TYPES = frozenset({
    "context", "ctx", "request", "response", "req", "res", "httprequest", "httpresponse", "httpservletrequest", "httpservletresponse",
    "servletrequest", "servletresponse", "webrequest", "serverrequest", "serverresponse", "serverwebexchange", "nextfunction",
    "nextrequest", "nextresponse", "principal", "model", "modelmap", "bindingresult", "authentication", "session", "httpsession",
    "reply", "fastifyrequest", "fastifyreply", "httpcontext", "httprequestmessage", "httpresponsemessage", "pageable", "locale",
    "uriinfo", "securitycontext", "containerrequestcontext", "responsewriter", "requestcontext", "applicationcall", "routingcall",
    "call", "next", "error", "void", "unit", "nothing", "actionresult", "iactionresult", "iresult", "task", "valuetask", "mono",
    "flux", "responseentity", "jsonresponse", "streamedresponse", "redirectresponse", "binaryfileresponse", "htmlresponse",
    "httpresponseredirect", "jsonresult", "contentresult", "empty", "none", "never", "static", "self", "cls", "this",
})
_BODY_WRAPPERS = frozenset({"actionresult", "responseentity", "task", "valuetask", "mono", "flux", "promise", "optional", "option",
                            "future", "completablefuture", "iactionresult", "callable", "deferredresult", "observable", "single"})


def _split_top_level(text: str) -> list[str]:
    """Split a type list on commas that are not inside <> [] ()."""
    parts, depth, current = [], 0, []
    for char in text:
        if char in "<[(":
            depth += 1
        elif char in ">])":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    parts.append("".join(current).strip())
    return [part for part in parts if part]


def _type_head(type_text: str) -> str:
    """The lower-cased bare name of a type: `*gin.Context` -> context, `List<Item>` -> list, `Optional[Item]` -> optional."""
    head = re.split(r"[<\[(]", type_text.strip().lstrip("*&").removeprefix("mut ").removeprefix("final "), maxsplit=1)[0]
    return head.strip().rstrip("?").rsplit(".", 1)[-1].rsplit("\\", 1)[-1].rsplit("::", 1)[-1].lower()


def _generic_argument(type_text: str) -> str | None:
    match = re.match(r"^[^<\[(]+[<\[](.*)[>\]]\??$", type_text.strip(), re.S)
    return match.group(1).strip() if match else None


def _payload_request_type(value: object) -> str | None:
    """The request-payload types among a handler's declared parameter types: scalars (path and query values) and framework
    context/request types are not payloads, so a handler that takes only those has no request type."""
    if not value:
        return None
    kept = []
    for part in _split_top_level(str(value)):
        part = re.sub(r"^(?:\.\.\.|\*\*?)", "", part).strip()
        head = _type_head(part)
        if not head or head in _TRANSPORT_TYPES:
            continue
        if head in _PRIMITIVE_TYPES and not _generic_argument(part):
            continue
        if head in _PRIMITIVE_TYPES:  # List<Item> / Map<String, X>: a collection of payloads is a payload
            inner = _generic_argument(part)
            if inner and all(_type_head(piece) in _PRIMITIVE_TYPES | _TRANSPORT_TYPES for piece in _split_top_level(inner)):
                continue
        kept.append(part)
    return ", ".join(dict.fromkeys(kept)) or None


def _response_body_type(value: object) -> str | None:
    """The body type a handler declares it returns. Wrappers (ActionResult<T>, ResponseEntity<T>, Task<T>) are unwrapped; types that
    carry no body (void, error, IActionResult, ResponseEntity<Void>, framework response classes) give none."""
    if not value:
        return None
    text = str(value).strip().lstrip(": ").strip()
    for _ in range(4):
        head = _type_head(text)
        if head in _BODY_WRAPPERS:
            inner = _generic_argument(text)
            if inner is None:
                return None
            text = inner.strip()
            continue
        break
    head = _type_head(text)
    if not text or head in _TRANSPORT_TYPES or head in {"void"}:
        return None
    # a Go handler's result list `(Item, error)` states its body type in the first position
    if text.startswith("(") and text.endswith(")"):
        first = _split_top_level(text[1:-1])
        return _response_body_type(first[0]) if first else None
    return text


# Constructs whose documented meaning is an authentication requirement (or its explicit absence). Only these state a policy: a
# user-chosen name such as `requireAuth` or `get_current_user` does not, so it stays unknown.
_AUTH_FALSE_PATTERNS = re.compile(
    r"\bAllowAny\b|\bAllowAnonymous\b|\bPermitAll\b|\bpermitAll\b|\bPUBLIC_ACCESS\b|\bIS_ANONYMOUS\b|\bisAnonymous\b|"
    r"(?:jwt_required|verify_jwt_in_request|jwt_optional)\s*\([^)]*optional\s*=\s*True|\bjwt_optional\b|"
    r"passport\.authenticate\(\s*['\"]anonymous['\"]|credentialsRequired\s*:\s*false|passthrough\s*:\s*true|"
    r"required\s*=\s*False|\bskip_before_action\s+:authenticate|\boptional\s*=\s*true",
)
_AUTH_TRUE_PATTERNS = re.compile(
    r"(?<![\w.])(?:login_required|fresh_jwt_required|verify_jwt_in_request|permission_required|staff_member_required|"
    r"superuser_required|user_passes_test)\b|(?<![\w.])jwt_required\b|\bIsAuthenticated\b|\bIsAdminUser\b|\bDjangoModelPermissions\b|"
    r"\bDjangoObjectPermissions\b|\bJwtAuthentication\b|\bAuthGuard\s*\(|\bauthenticate_\w+!|"
    r"\bdoorkeeper_authorize!|passport\.authenticate\s*\(|(?<![\w.])(?:expressjwt|expressJwt|jwt)\s*\(|"
    r"\bmiddleware\.(?:JWT|JWTWithConfig|BasicAuth|BasicAuthWithConfig|KeyAuth|KeyAuthWithConfig)\b|\bgin\.BasicAuth\b|"
    r"^authenticate\b|\bIsGranted\s*\(\s*['\"](?:ROLE_|IS_AUTHENTICATED)|\bSecurity\s*\(|\bHTTPBearer\b|\bHTTPBasic\b|"
    r"\bOAuth2PasswordBearer\b|\bOAuth2AuthorizationCodeBearer\b|\bAPIKey(?:Header|Query|Cookie)\b|\bRequireAuthorization\b",
)


_LARAVEL_AUTH_TRUE = re.compile(r"^auth(?:$|[:.])|^can:|^password\.confirm\b")
_LARAVEL_AUTH_FALSE = re.compile(r"^guest(?:$|:)|^auth[\w.]*:optional\b")


def _framework_auth_policy(entries: list, framework: str | None = None) -> tuple[bool | None, list[str]]:
    """The auth requirement stated by recognised framework constructs among a route's middleware entries (raw source text), with
    the entries that state it. An explicit allow (AllowAny, AllowAnonymous, optional=True) wins over a requirement."""
    entries = [e for e in entries if not _CONDITIONAL_MIDDLEWARE.search(str(e)) or _AUTH_FALSE_PATTERNS.search(str(e))]
    laravel = framework in ("laravel", "lumen")  # `auth:sanctum` is a Laravel middleware alias; `auth.optional` elsewhere is just a name
    allowed = [str(e) for e in entries if _AUTH_FALSE_PATTERNS.search(str(e).strip()) or (laravel and _LARAVEL_AUTH_FALSE.search(str(e).strip()))]
    if allowed:
        return False, allowed
    required = [str(e) for e in entries if _AUTH_TRUE_PATTERNS.search(str(e).strip()) or (laravel and _LARAVEL_AUTH_TRUE.search(str(e).strip()))]
    return (True, required) if required else (None, [])


# Attributes/annotations that route or document a handler, or declare access control (reported as `auth`), are not middleware.
_NON_MIDDLEWARE_HEADS = frozenset({
    "ApiController", "Route", "HttpGet", "HttpPost", "HttpPut", "HttpDelete", "HttpPatch", "HttpHead", "HttpOptions", "AcceptVerbs",
    "Produces", "ProducesResponseType", "ProducesDefaultResponseType", "Consumes", "ApiExplorerSettings", "NonAction", "ApiVersion",
    "MapToApiVersion", "Area", "SwaggerOperation", "SwaggerResponse", "SwaggerTag", "FromBody", "FromQuery", "FromRoute", "FromForm",
    "Authorize", "AllowAnonymous", "IsGranted", "Security", "PreAuthorize", "PostAuthorize", "Secured", "RolesAllowed", "PermitAll",
    "DenyAll", "AnonymousAllowed", "Controller", "RestController", "RequestMapping", "GetMapping", "PostMapping", "PutMapping",
    "DeleteMapping", "PatchMapping", "ResponseStatus", "Status", "HttpCode", "Header", "Redirect", "Get", "Post", "Put", "Delete",
    "Patch", "Head", "Options", "All", "Body", "Query", "Param", "api_view", "action", "csrf_exempt", "permission_classes", "authentication_classes", "throttle_classes", "renderer_classes", "parser_classes", "require_http_methods",
    "require_GET", "require_POST", "require_safe", "never_cache",
})
_MIDDLEWARE_NAME = re.compile(r"^[A-Za-z_$][\w$.:\-!?/@,|]*$")
_RAILS_CALLBACK = re.compile(r"^(?:prepend_)?before_(?:action|filter)\s+(.*)$", re.S)
_ARGUMENT_NAMED_HEADS = frozenset({"guard", "wrap", "wrap_fn", "layer", "route_layer", "from_fn", "from_fn_with_state", "grouped", "with"})
_NEST_USE = re.compile(r"^(UseGuards|UseInterceptors|UsePipes|UseFilters)\s*\((.*)\)$", re.S)


_CONDITIONAL_MIDDLEWARE = re.compile(r"\bSkipper\b|\bskip\s*:|credentialsRequired\s*:\s*false|\boptional\s*[:=]\s*true|\bpassthrough\b|\bunless\b")


def _canonical_middleware(entries: list) -> list[str]:
    """Clean middleware names from the raw text the extractors record: attribute wrappers and call arguments are dropped
    (`passport.authenticate('jwt')` -> passport.authenticate), Nest `UseGuards(A, B)` and Rails `before_action :a, only: [..]`
    list their members, routing/documentation/access-control attributes and inline lambdas are not middleware."""
    names: list[str] = []
    for raw in entries:
        text = str(raw).strip()
        if not text:
            continue
        text = re.sub(r"^#\[\s*(.*?)\s*\]$", r"\1", text, flags=re.S)  # PHP/Rust attribute
        text = re.sub(r"^\[\s*(.*?)\s*\]$", r"\1", text, flags=re.S) if re.match(r"^\[\s*[A-Z]\w*", text) else text  # C# attribute
        text = text.removeprefix("@").strip()
        rails = _RAILS_CALLBACK.match(text)
        if rails:
            names.extend(m for m in re.findall(r":([A-Za-z_]\w*[!?]?)", re.split(r"\b(?:only|except|if|unless)\s*:", rails.group(1))[0]))
            continue
        nest = _NEST_USE.match(text)
        if nest:
            names.extend(_canonical_middleware(_split_top_level(nest.group(2))))
            continue
        if re.fullmatch(r"[a-z_]+\s+:\w+", text):  # Rails route DSL: `authenticate :user`, `devise_scope :user`
            names.append(text)
            continue
        head = re.split(r"\(", text, maxsplit=1)[0].strip()
        if head in _ARGUMENT_NAMED_HEADS:  # `#[guard(require_login)]`, `.wrap(Auth)`: the argument is the middleware, not the keyword
            inner = _split_top_level(text[len(head):].strip()[1:-1]) if "(" in text and text.rstrip().endswith(")") else []
            names.extend(_canonical_middleware(inner[:1]))
            continue
        if head in _NON_MIDDLEWARE_HEADS or not _MIDDLEWARE_NAME.match(head):
            continue
        # a lone boolean argument is a strictness switch (`AuthMiddleware(false)` lets anonymous requests through): keep it
        flag = re.fullmatch(r"[^(]*\(\s*(true|false|True|False)\s*\)", text)
        # a skipper or an optional/credentialsRequired:false switch makes the middleware apply to only some requests
        conditional = _CONDITIONAL_MIDDLEWARE.search(text)
        conditional = conditional or re.search(r"\brequired\s*=\s*False\b|\bauto_error\s*=\s*False\b", text)
        names.append(f"{head}({flag.group(1).lower()})" if flag else f"{head}(conditional)" if conditional else head)
    return list(dict.fromkeys(names))


def _endpoint_handler_metadata(node: Node | None, source: bytes, *, middleware: list[str] | None = None, route_node: Node | None = None) -> dict:
    handler_source = source[node.start_byte:node.end_byte].decode("utf-8", errors="replace") if node is not None else ""
    docstring = _endpoint_comment(source, route_node or node) if (route_node is not None or node is not None) else None
    request_types, response_type = [], None
    middleware = list(middleware or [])
    if node is not None:
        parameters = node.child_by_field_name("parameters")
        if parameters is not None:
            for parameter in parameters.named_children:
                # a parameter the framework fills in (FastAPI Depends/Security/Header/Query/Path/Cookie) is not the request payload
                if re.search(r"=\s*(?:Depends|Security|Header|Query|Path|Cookie)\s*\(", source[parameter.start_byte:parameter.end_byte].decode(errors="replace")):
                    continue
                type_node = parameter.child_by_field_name("type")
                if type_node is None and parameter.type == "typed_parameter":
                    type_node = parameter.child_by_field_name("type")
                if type_node is not None:
                    request_types.append(source[type_node.start_byte:type_node.end_byte].decode(errors="replace").lstrip(": "))
        return_node = node.child_by_field_name("return_type")
        if return_node is None and node.type == "method_declaration":
            return_node = node.child_by_field_name("type") or node.child_by_field_name("returns")
        if return_node is None and node.type == "function_declaration":
            return_node = node.child_by_field_name("result")
        if return_node is None and node.type == "function_definition":
            return_node = node.child_by_field_name("return_type")
        if return_node is not None:
            response_type = source[return_node.start_byte:return_node.end_byte].decode(errors="replace").lstrip(": ")
        if not request_types and parameters is not None:
            parameter_text = source[parameters.start_byte:parameters.end_byte].decode(errors="replace")
            for raw_parameter in parameter_text.strip("()").split(","):
                value = re.sub(r"\[[^]]*\]\s*", "", raw_parameter).strip()
                if not value or value in ("self", "cls", "()"):
                    continue
                if ":" in value:
                    inferred = value.split(":", 1)[1].split("=", 1)[0].strip()
                elif "$" in value:
                    inferred = value.split("$", 1)[0].strip()
                else:
                    # A parameter name is not a type. Java/C# handlers use AST type
                    # nodes above; dynamic or decorated untyped parameters remain unknown.
                    inferred = ""
                if inferred and inferred not in ("...", "*", "**"):
                    request_types.append(inferred)
        if node.type == "function_definition":
            dependency_source = source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")
            middleware.extend(re.findall(r"(?:Depends|Security)\(\s*([A-Za-z_]\w*(?:\s*\([^()]*\))?)", dependency_source))
            if docstring is None:
                body = node.child_by_field_name("body")
                first_statement = body.named_children[0] if body is not None and body.named_children else None
                literal = next((child for child in first_statement.named_children if child.type == "string"), None) if first_statement is not None and first_statement.type == "expression_statement" else None
                if literal is not None:
                    try:
                        value = ast.literal_eval(source[literal.start_byte:literal.end_byte].decode("utf-8", errors="replace"))
                        docstring = value if isinstance(value, str) else None
                    except (SyntaxError, ValueError):
                        docstring = None
    # The payload a handler binds from the request body rather than declares in its signature: Go (`c.ShouldBindJSON(&req)`,
    # `c.Bind(&req)`, `json.NewDecoder(r.Body).Decode(&req)`) and Ktor (`call.receive<T>()`)
    for variable in re.findall(r"\.(?:ShouldBind\w*|MustBindWith|Bind\w*|BodyParser|QueryParser|Decode)\(\s*&?(\w+)", handler_source):
        declared = (re.search(rf"\bvar\s+{variable}\s+\*?([\w.\[\]]+)", handler_source)
                    or re.search(rf"\b{variable}\s*:=\s*&?([\w.]+)\s*\{{", handler_source)
                    or re.search(rf"\b{variable}\s*:=\s*new\(([\w.]+)\)", handler_source))
        if declared:
            request_types.append(declared.group(1))
    request_types.extend(re.findall(r"\.receive(?:Nullable)?\s*<\s*([\w.]+(?:<[^>]*>)?\??)\s*>\s*\(", handler_source))
    middleware = list(dict.fromkeys(middleware))
    auth_evidence = [name for name in middleware if _is_auth_related_evidence(name)]
    if docstring:
        auth_evidence.extend(re.findall(r"(?im)^\s*@auth\s+(.+?)\s*$", docstring))
    statuses = {int(value) for value in re.findall(r"(?:\.|->)(?:status|code|json|writeheader|withStatus)\s*\(\s*(\d{3})", handler_source, re.I)}
    statuses.update(int(value) for value in re.findall(r"\.(?:json|JSON)\s*\([^)]*,\s*(\d{3})\s*\)", handler_source))
    statuses.update(int(value) for value in re.findall(r"\bProducesResponseType\s*\([^)]*?(\d{3})\s*\)", handler_source))
    statuses.update(int(value) for value in re.findall(r"\bstatus\s*:\s*(\d{3})\b", handler_source))
    # Python/JS keyword and assignment forms: Response(.., status=201), ctx.status = 201, res.sendStatus(204), reply.code(204)
    statuses.update(int(value) for value in re.findall(r"\bstatus(?:_code)?\s*=\s*(\d{3})\b", handler_source))
    statuses.update(int(value) for value in re.findall(r"\.(?:sendStatus|status_code|statusCode)\s*(?:=|\()\s*(\d{3})\b", handler_source))
    # Flask/Python tuple returns `return body, 201` and PHP `new Response('..', 200)` / `new JsonResponse([], 201)`
    statuses.update(int(value) for value in re.findall(r"\breturn\b[^\n]*,\s*(\d{3})\s*(?:\)|$|\n)", handler_source))
    statuses.update(int(value) for value in re.findall(r"\bnew\s+(?:Json|Redirect|Streamed)?Response\s*\([^;]*?,\s*(\d{3})\s*[,)]", handler_source))
    # Rails `render ..., status: :created` is handled below; Laravel `response()->noContent()` is 204
    if re.search(r"\bnoContent\s*\(\s*\)", handler_source):
        statuses.add(204)
    # Laravel's response()->json($body, 201) and response($body, 201)
    # pass the HTTP status as the second positional argument.
    statuses.update(int(value) for value in re.findall(r"\bresponse\s*\(\s*[^,()]*,\s*(\d{3})\s*\)", handler_source))
    statuses.update(int(value) for value in re.findall(r"\b(?:json|setStatusCode)\s*\([^)]*,\s*(\d{3})\s*\)", handler_source))
    go_statuses = {"StatusOK": 200, "StatusCreated": 201, "StatusAccepted": 202, "StatusNoContent": 204,
                   "StatusBadRequest": 400, "StatusUnauthorized": 401, "StatusForbidden": 403,
                   "StatusNotFound": 404, "StatusConflict": 409, "StatusUnprocessableEntity": 422,
                   "StatusInternalServerError": 500, "StatusNotImplemented": 501, "StatusServiceUnavailable": 503}
    statuses.update(go_statuses["Status" + name] for name in re.findall(r"\bStatus([A-Z]\w*)\b", handler_source) if "Status" + name in go_statuses)
    named_statuses = {"OK": 200, "CREATED": 201, "ACCEPTED": 202, "NO_CONTENT": 204, "BAD_REQUEST": 400,
                      "UNAUTHORIZED": 401, "FORBIDDEN": 403, "NOT_FOUND": 404, "CONFLICT": 409,
                      "UNPROCESSABLE_ENTITY": 422, "INTERNAL_SERVER_ERROR": 500, "NOT_IMPLEMENTED": 501,
                      "SERVICE_UNAVAILABLE": 503}
    statuses.update(named_statuses[name.upper()] for name in re.findall(r"(?:HttpStatusCode|StatusCode|HttpStatus|HTTPStatus)\.([A-Za-z_]+)", handler_source) if name.upper() in named_statuses)
    rust_statuses = {"OK": 200, "CREATED": 201, "ACCEPTED": 202, "NO_CONTENT": 204,
                     "BAD_REQUEST": 400, "UNAUTHORIZED": 401, "FORBIDDEN": 403, "NOT_FOUND": 404,
                     "CONFLICT": 409, "UNPROCESSABLE_ENTITY": 422, "INTERNAL_SERVER_ERROR": 500,
                     "NOT_IMPLEMENTED": 501, "SERVICE_UNAVAILABLE": 503}
    statuses.update(rust_statuses[name.upper()] for name in re.findall(r"\bStatusCode::([A-Za-z_]+)", handler_source) if name.upper() in rust_statuses)
    rocket_statuses = {"Ok": 200, "Created": 201, "Accepted": 202, "NoContent": 204, "BadRequest": 400,
                       "Unauthorized": 401, "Forbidden": 403, "NotFound": 404, "Conflict": 409,
                       "UnprocessableEntity": 422, "InternalServerError": 500, "NotImplemented": 501,
                       "ServiceUnavailable": 503}
    statuses.update(rocket_statuses[name] for name in re.findall(r"\bStatus::([A-Z][A-Za-z]+)", handler_source) if name in rocket_statuses)
    ruby_statuses = {"ok": 200, "created": 201, "accepted": 202, "no_content": 204, "bad_request": 400,
                     "unauthorized": 401, "forbidden": 403, "not_found": 404, "conflict": 409,
                     "unprocessable_entity": 422, "internal_server_error": 500, "service_unavailable": 503}
    statuses.update(ruby_statuses[name.lower()] for name in re.findall(r"\b(?:status\s*:\s*|head\s+):?(\w+)", handler_source) if name.lower() in ruby_statuses)
    statuses = sorted(statuses)
    metadata = {
        "handler_end_line": node.end_point[0] + 1 if node is not None else None,
        "docstring": docstring,
        "auth": {"evidence": list(dict.fromkeys(auth_evidence)), "source": "middleware or route documentation",
                 "required": _auth_requirement(list(dict.fromkeys(auth_evidence)), handler_source)} if auth_evidence else None,
        "middleware": middleware,
        "request_type": ", ".join(dict.fromkeys(request_types)) or None,
        "response_type": response_type,
        "status_codes": statuses,
    }
    provenance = {}
    if metadata["handler_end_line"] is not None:
        provenance["handler_end_line"] = {"source": "syntax_tree_handler_span", "confidence": "declared"}
    if docstring:
        provenance["docstring"] = {"source": "source_docstring_or_comment", "confidence": "declared"}
    if metadata["auth"]:
        auth_values = metadata["auth"]["evidence"]
        doc_auth = bool(docstring and any(value in docstring for value in auth_values))
        provenance["auth"] = {
            "source": "documentation_annotation" if doc_auth else "middleware_name_heuristic",
            "confidence": "inferred",
            "evidence": auth_values,
        }
    if middleware:
        provenance["middleware"] = {
            "source": "route_middleware_declaration",
            "confidence": "declared",
            "evidence": middleware,
        }
    if metadata["request_type"]:
        provenance["request_type"] = {"source": "handler_parameter_type_annotation", "confidence": "declared", "evidence": metadata["request_type"]}
    if response_type:
        provenance["response_type"] = {"source": "handler_return_type_annotation", "confidence": "declared", "evidence": response_type}
    if statuses:
        provenance["status_codes"] = {"source": "handler_response_expression", "confidence": "declared", "evidence": statuses}
    metadata["field_provenance"] = provenance
    return metadata


def _is_auth_related_evidence(value: object) -> bool:
    """Keep auth-name hints narrow and avoid matching arbitrary handler bodies or `user` names."""
    text = str(value).strip()
    if len(text) > 180 or "\n" in text or "=>" in text or "function(" in text:
        return False
    return bool(re.search(r"auth|login|session|token|protect|guard|require[_ -]?user", text, re.I))


def _auth_requirement(evidence: list[str], source: str = "") -> bool | None:
    """Return true/false only when evidence states a policy; keep naming conventions unknown."""
    text = " ".join([source, *(str(item) for item in evidence)])
    if re.search(
        r"required\s*=\s*false|optional\s*=\s*true|mode\s*[:=]\s*['\"]?(?:optional|try)\b|"
        r"IS_ANONYMOUS|PermitAll|AllowAnonymous|permitAll|@auth\s+(?:false|none|public|optional)\b",
        text,
        re.I,
    ):
        return False
    if re.search(r"IS_AUTHENTICATED|isAuthenticated\s*\(|@(?:Authorize|PreAuthorize|IsGranted|RolesAllowed|Security|Secured)\b|(?-i:\b(?:PreAuthorize|PostAuthorize|RolesAllowed|Secured)\b)|\bAuthorize(?:Attribute)?\b|RequireAuthorization|is_granted\s*\(\s*['\"]ROLE_", text, re.I):
        return True
    if source == "Hapi route auth configuration" and evidence:
        return True
    return None


def _auth_policy_is_declared(evidence: list[str], source: str = "") -> bool:
    """Distinguish policy syntax from a middleware/function name hint."""
    text = " ".join([source, *(str(item) for item in evidence)])
    return bool(re.search(
        r"required\s*=\s*(?:true|false)|optional\s*=\s*(?:true|false)|"
        r"mode\s*[:=]\s*['\"]?(?:optional|try|required)\b|"
        r"IS_ANONYMOUS|PermitAll|AllowAnonymous|permitAll|RequireAuthorization|"
        r"@(?:Authorize|PreAuthorize|IsGranted|RolesAllowed|Security)\b|"
        r"(?-i:\b(?:PreAuthorize|PostAuthorize|RolesAllowed|Secured)\b)|"
        r"@auth\s+(?:false|true|none|public|optional|protected|required)\b|"
        r"\bauth\s*[:=]\s*['\"][^'\"]+['\"]",
        text,
        re.I,
    ) or (source == "Hapi route auth configuration" and bool(evidence)))


def _spring_security_required(annotation_texts: list[str]) -> bool | None:
    """`required` for explicit Spring/JAX-RS security annotations, whose evidence keeps only the bare annotation
    names. @PreAuthorize/@PostAuthorize/@Secured/@RolesAllowed state an authorization requirement; an argument that
    permits everyone (`permitAll()`, `isAnonymous()`) states the opposite."""
    if any(re.search(r"permitAll|isAnonymous", text, re.I) for text in annotation_texts):
        return False
    return True if any(re.search(r"PreAuthorize|PostAuthorize|Secured|RolesAllowed", text) for text in annotation_texts) else None



def _java_auth_annotations(node: Node, source: bytes) -> list[str]:
    """Read method-level security annotations, falling back to its controller annotation."""
    annotation_pattern = re.compile(r"@(?:Secured|RolesAllowed|PreAuthorize|IsGranted|Security|PermitAll|AnonymousAllowed)\s*\([^\n]*?\)|@(?:PermitAll|AnonymousAllowed)\b")
    method_body = node.child_by_field_name("body")
    method_prefix = source[node.start_byte:method_body.start_byte if method_body is not None else node.start_byte + 1400].decode("utf-8", errors="replace")
    own = annotation_pattern.findall(method_prefix)
    class_node = node.parent
    while class_node is not None and class_node.type not in {"class_declaration", "interface_declaration", "record_declaration"}:
        class_node = class_node.parent
    if own or class_node is None:
        return own
    body = class_node.child_by_field_name("body")
    class_prefix = source[class_node.start_byte:body.start_byte if body is not None else class_node.start_byte + 1200].decode("utf-8", errors="replace")
    return annotation_pattern.findall(class_prefix)


def _statement_around(lines: list[str], index: int) -> str:
    """The one statement holding `lines[index]`, so a neighbouring route's auth is not read as this one's."""
    ends = (";", "{", "}")
    start = end = min(index, max(0, len(lines) - 1))
    while start > max(0, index - 8) and not lines[start - 1].rstrip().endswith(ends) and lines[start - 1].strip():
        start -= 1
    # A "{" inside the call's parentheses opens a closure body, and the policy can follow its closing "})".
    depth = sum(line.count("(") - line.count(")") for line in lines[start:end + 1])
    while end < min(len(lines) - 1, index + 40) and (depth > 0 or not lines[end].rstrip().endswith(ends)):
        end += 1
        depth += lines[end].count("(") - lines[end].count(")")
    return "\n".join(lines[start:end + 1])


def _endpoint_field_provenance(endpoint: dict) -> dict:
    """Return compact, field-scoped source evidence for route metadata.

    Keep route-level confidence separate: a literal route match does not make
    a name-based auth guess authoritative. Each populated metadata field gets
    its own source, evidence, and inference label.
    """
    provenance = dict(endpoint.get("field_provenance") or {})

    def add(field: str, source: str, confidence: str, evidence) -> None:
        value = endpoint.get(field)
        if value in (None, [], {}, ""):
            return
        provenance[field] = {"source": source, "confidence": confidence, "evidence": evidence}

    auth = endpoint.get("auth")
    if isinstance(auth, dict):
        auth_source = str(auth.get("source") or "")
        auth_evidence = auth.get("evidence") or []
        auth["required"] = auth.get("required") if auth.get("required") is not None else _auth_requirement(auth_evidence, auth_source)
        if auth_source == "middleware or route documentation":
            if any("@auth" in str(item).lower() for item in auth_evidence):
                source = "documentation_annotation"
            elif auth.get("required") is not None or _auth_policy_is_declared(auth_evidence):
                source = "authorization_policy_configuration"
            else:
                source = "middleware_name_heuristic"
        elif "decorator" in auth_source.lower() or "attribute" in auth_source.lower() or "annotation" in auth_source.lower():
            source = "authorization_decorator_or_attribute"
        elif "group" in auth_source.lower():
            source = "inherited_group_middleware"
        elif "dependency" in auth_source.lower():
            source = "dependency_name_heuristic"
        elif "controller callback" in auth_source.lower():
            source = "controller_callback_name_heuristic"
        elif "authorization" in auth_source.lower() or "policy" in auth_source.lower():
            source = "authorization_declaration"
        elif "middleware" in auth_source.lower():
            source = "route_or_group_middleware_name_heuristic"
        elif "documentation" in auth_source.lower() or "docstring" in auth_source.lower():
            source = "documentation_annotation"
        elif "heuristic" in auth_source.lower():
            source = "name_heuristic"
        else:
            source = "authorization_declaration"
        confidence = "inferred" if "heuristic" in source else "declared"
        add("auth", source, confidence, auth_evidence)

    middleware = endpoint.get("middleware")
    if middleware:
        provenance.setdefault("middleware", {"source": "route_or_inherited_middleware_declaration", "confidence": "declared", "evidence": middleware})
    if endpoint.get("request_type"):
        add("request_type", "handler_parameter_annotation_or_framework_declaration", "declared", endpoint["request_type"])
    if endpoint.get("response_type"):
        add("response_type", "handler_return_annotation_or_framework_declaration", "declared", endpoint["response_type"])
    if endpoint.get("status_codes"):
        provenance.setdefault("status_codes", {"source": "handler_response_or_route_status_declaration", "confidence": "declared", "evidence": endpoint["status_codes"]})
    if endpoint.get("docstring"):
        add("docstring", "source_docstring_or_comment", "declared", endpoint["docstring"])
    if endpoint.get("handler_end_line") is not None:
        add("handler_end_line", "syntax_tree_handler_span", "declared", endpoint["handler_end_line"])
    add("is_test", "test_path_pattern", "inferred", endpoint.get("file"))
    return provenance


def _looks_like_express_path(path: str) -> bool:
    # `.get(...)`/`.post(...)`/`.use(...)` are extremely common method names
    # on plain objects, Maps, and third-party libraries that have nothing to
    # do with Express (e.g. a Motion/animation library's internal state
    # getters: e.get("stroke-dasharray"), e.get("transformOrigin")). Without
    # this, any such call with a string literal first argument gets
    # misidentified as a registered route. A real Express path always
    # starts with "/" (or is the "*" wildcard) - this cheaply rejects the
    # overwhelming majority of false positives with no risk to real routes.
    return path == "*" or path.startswith("/")


def _status_literal(text: str) -> list[int]:
    """The status code a numeric literal states (201, 0xC9, 2e2), or nothing when it cannot be read."""
    text = text.replace("_", "")
    try:
        return [int(text, 0)]
    except ValueError:
        pass
    try:
        value = float(text)
    except ValueError:
        return []
    return [int(value)] if value.is_integer() else []


_TEST_DIRS = frozenset({"test", "tests", "__tests__", "__test__", "e2e", "spec", "specs", "integration_tests", "integrationtests"})
_ROUTE_DIRS = frozenset({"api", "app", "routes", "routers", "pages", "controllers"})
_TEST_FILE = re.compile(
    r"^(?:test_.*\.py|conftest\.py)$|_test\.(?:py|go|rb|exs|dart|c|cc|cpp)$|_spec\.rb$|\.(?:test|spec|e2e|e2e-spec|cy)\.[cm]?[jt]sx?$"
)
# "UserControllerTest.java" is a test; "ABTest.java" and "TestResultController.java" are not.
_TEST_CLASS_FILE = re.compile(r"[a-z0-9](?:Test|Tests|IT)\.(?:java|kt|scala|cs|php|swift)$")
_CONTRACT_SUFFIXES = frozenset({".yaml", ".yml", ".json", ".graphql", ".graphqls", ".gql", ".proto"})


def _looks_like_test_path(path: str) -> bool:
    if Path(path).suffix.lower() in _CONTRACT_SUFFIXES:
        # "spec" and "specs" mean an API specification for these, not an RSpec-style test.
        path = re.sub(r"(?i)(?<![A-Za-z])specs?(?![A-Za-z])", "contract", path)
    # A flagged route leaves the evidence, so only conventions that cannot be production names count.
    parts = [part.lower() for part in Path(path).parts]
    name = Path(path).name
    for index, part in enumerate(parts[:-1]):
        if part in _TEST_DIRS and not (index and parts[index - 1] in _ROUTE_DIRS):
            return True
    return bool(_TEST_FILE.search(name) or _TEST_CLASS_FILE.search(name))


def _deduplicate_fastapi_partial_mounts(endpoints: list[dict]) -> list[dict]:
    """Drop a partial dynamic mount when this same declaration has a static default path."""
    static_default_keys = {
        (item.get("file"), item.get("line"), item.get("method"), item.get("handler"), item.get("route_name"))
        for item in endpoints
        if item.get("framework") == "flask_or_fastapi"
        and "route prefix may come from a settings default" in (item.get("note") or "")
    }
    return [
        item for item in endpoints
        if not (
            item.get("framework") == "flask_or_fastapi"
            and "router mount prefix is dynamic" in (item.get("note") or "")
            and (item.get("file"), item.get("line"), item.get("method"), item.get("handler"), item.get("route_name")) in static_default_keys
        )
    ]


_NEXT_APP_ROUTE = re.compile(r"^((?:[^/]+/)*?(?:src/)?)app/((?:[^/]+/)*)route\.(?:ts|js|tsx|jsx)$")
_NEXT_PAGES_API = re.compile(r"^((?:[^/]+/)*?(?:src/)?)pages/(api(?:/[^/]+)*)\.(?:ts|js|tsx|jsx)$")
_NEXT_HTTP_EXPORT = re.compile(
    r"export\s+(?:async\s+)?(?:function\s+(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\b|const\s+(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\b)"
)
_NEXT_EXPORT_LIST = re.compile(r"export\s*\{([^}]*)\}")


def _next_segment(segment: str) -> str | None:
    """One folder / file name of a Next.js route -> its URL segment; None when it adds nothing (route groups, slots)."""
    if (segment.startswith("(") and segment.endswith(")")) or segment.startswith("@"):
        return None
    optional = re.fullmatch(r"\[\[\.\.\.(\w+)\]\]", segment)
    if optional:
        return "{..." + optional.group(1) + "?}"
    catch_all = re.fullmatch(r"\[\.\.\.(\w+)\]", segment)
    if catch_all:
        return "{..." + catch_all.group(1) + "}"
    dynamic = re.fullmatch(r"\[(\w+)\]", segment)
    return "{" + dynamic.group(1) + "}" if dynamic else segment


def _is_nextjs_project(repo_path: Path, prefix: str) -> bool:
    """`app/` and `pages/` are a Next.js router only in a Next.js project: the folder that holds them (`src/`'s parent
    when they sit under `src/`) has a `next.config.*` or a package.json that depends on `next`. A folder named `app` or
    `pages` deeper in the tree (`lib/app/`, `components/pages/`) is not that folder."""
    folder = (repo_path / (prefix[:-4] if prefix.endswith("src/") else prefix)).resolve()
    if any((folder / name).is_file() for name in ("next.config.js", "next.config.mjs", "next.config.ts", "next.config.cjs")):
        return True
    try:
        package_json = folder / "package.json"
        return package_json.is_file() and bool(re.search(r'"next"\s*:', package_json.read_text(encoding="utf-8", errors="ignore")))
    except OSError:
        return False


def _strip_js_comments(text: str) -> str:
    """The text with `//` and `/* */` comments blanked (same length, newlines kept)."""
    return re.sub(r"//[^\n]*|/\*.*?(?:\*/|\Z)", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)


def _js_http_exports(text: str) -> dict[str, int]:
    """The HTTP methods a module exports (a function, a const, or `export { GET }`) -> the line of the export."""
    found: dict[str, int] = {}
    for match in _NEXT_HTTP_EXPORT.finditer(text):
        found.setdefault(match.group(1) or match.group(2), text.count("\n", 0, match.start()) + 1)
    for match in _NEXT_EXPORT_LIST.finditer(text):
        for name in (item.split(" as ")[-1].strip() for item in match.group(1).split(",")):
            if name in ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"):
                found.setdefault(name, text.count("\n", 0, match.start()) + 1)
    return found


def _extract_nextjs_routes(rel_path: str, source: bytes, repo_path: Path | None = None) -> list[dict]:
    """Next.js file-system API routes. App router: `app/**/route.ts` (or under `src/`) exporting `GET`, `POST`, ... (a
    function, a const, or `export { GET }`); route groups `(group)` and slots `@slot` are not part of the URL and `[id]` /
    `[...slug]` become `{id}` / `{...slug}`. Pages router: every file under `pages/api/`, answering any method.
    A configured `basePath` is not applied."""
    app = _NEXT_APP_ROUTE.search(rel_path)
    pages = None if app else _NEXT_PAGES_API.search(rel_path)
    router = app or pages
    if router is None:
        return []  # most files: decided by the path alone, before the source is decoded
    if repo_path is not None and not _is_nextjs_project(repo_path, router.group(1)):
        return []
    text = _strip_js_comments(source.decode(errors="replace"))
    entries: list[dict] = []

    def emit(method: str, url_segments: list[str], line: int) -> None:
        parts = [seg for seg in (_next_segment(s) for s in url_segments) if seg]
        entries.append(
            {
                "method": method,
                "path": "/" + "/".join(parts),
                "framework": "nextjs",
                "file": rel_path,
                "line": line,
                "handler": method if method != "ANY" else "default",
                "unresolved": False,
                "note": None,
            }
        )

    if app:
        folders = [f for f in app.group(2).split("/") if f]
        for method, line in sorted(_js_http_exports(text).items()):
            emit(method, folders, line)
        return entries
    default_export = re.search(r"export\s+default\b", text)
    if pages and default_export:
        segments = pages.group(2).split("/")
        if segments[-1] == "index":
            segments = segments[:-1]
        emit("ANY", segments, text.count("\n", 0, default_export.start()) + 1)
    return entries


_SVELTEKIT_SERVER = re.compile(r"^((?:[^/]+/)*?)src/routes/((?:[^/]+/)*)\+server\.(?:ts|js)$")


def _sveltekit_segment(segment: str) -> str | None:
    """One folder name of a SvelteKit route -> its URL segment; None for a `(group)`. `[id]`, `[...rest]` and
    `[[lang]]` become `{id}`, `{...rest}` and `{lang?}`; a matcher (`[id=integer]`) is dropped from the name."""
    if segment.startswith("(") and segment.endswith(")"):
        return None
    segment = re.sub(r"\[\[(\w+)(?:=\w+)?\]\]", r"{\1?}", segment)
    return re.sub(r"\[(\.\.\.)?(\w+)(?:=\w+)?\]", r"{\1\2}", segment)


def _is_sveltekit_project(folder: Path) -> bool:
    """`src/routes/` is a SvelteKit router only where the folder holding `src/` has a package.json that depends on
    `@sveltejs/kit`."""
    try:
        package_json = folder / "package.json"
        return package_json.is_file() and bool(
            re.search(r'"@sveltejs/kit"\s*:', package_json.read_text(encoding="utf-8", errors="ignore"))
        )
    except OSError:
        return False


def _extract_sveltekit_routes(rel_path: str, source: bytes, repo_path: Path) -> list[dict]:
    """SvelteKit endpoints: `src/routes/**/+server.ts` (or `.js`) exporting `GET`, `POST`, ... or `fallback` (any
    method). A configured `kit.paths.base` or custom routes folder is not applied."""
    route = _SVELTEKIT_SERVER.search(rel_path)
    if route is None or not _is_sveltekit_project((repo_path / route.group(1)).resolve()):
        return []
    text = _strip_js_comments(source.decode(errors="replace"))
    found = _js_http_exports(text)
    fallback = re.search(r"export\s+(?:(?:async\s+)?function|const|let|var)\s+fallback\b", text)
    if fallback is None:
        fallback = next(
            (m for m in _NEXT_EXPORT_LIST.finditer(text)
             if "fallback" in (item.split(" as ")[-1].strip() for item in m.group(1).split(","))),
            None,
        )
    if fallback:
        found["ANY"] = text.count("\n", 0, fallback.start()) + 1
    segments = (_sveltekit_segment(f) for f in route.group(2).split("/") if f)
    url = "/" + "/".join(seg for seg in segments if seg)
    return [
        {
            "method": method,
            "path": url,
            "framework": "sveltekit",
            "file": rel_path,
            "line": line,
            "handler": method if method != "ANY" else "fallback",
            "unresolved": False,
            "note": None,
        }
        for method, line in sorted(found.items())
    ]


_NUXT_SERVER = re.compile(r"^((?:[^/]+/)*?)server/(api|routes)/([^/]+(?:/[^/]+)*)\.(?:ts|js|mts|mjs|cts|cjs)$")
_NUXT_HTTP_METHODS = {m.lower() for m in _HTTP_METHODS}


def _nuxt_segment(segment: str) -> str:
    """One segment of a Nuxt server route -> its URL segment (`[id]`, `[[id]]`, `[...slug]`, `[[...slug]]`, `[...]`
    -> `{id}`, `{id?}`, `{...slug}`, `{...slug?}`, `{...}`)."""
    segment = re.sub(r"\[\[(\.\.\.(?:[A-Za-z0-9_-]+)?|[A-Za-z0-9_-]+)\]\]", r"{\1?}", segment)
    return re.sub(r"(?<!\[)\[(\.\.\.(?:[A-Za-z0-9_-]+)?|[A-Za-z0-9_-]+)\](?!\])", r"{\1}", segment)


def _is_nuxt_project(folder: Path) -> bool:
    """`server/api/` and `server/routes/` are Nuxt server routes only where the folder holding `server/` has a
    package.json that depends on `nuxt`."""
    try:
        package_json = folder / "package.json"
        if not package_json.is_file():
            return False
        data = json.loads(package_json.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    return any(
        isinstance(data.get(section), dict) and "nuxt" in data[section]
        for section in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
    )


def _extract_nuxt_routes(
    rel_path: str,
    source: bytes,
    repo_path: Path,
    nuxt_project_cache: dict[Path, bool] | None = None,
) -> list[dict]:
    """Nuxt server endpoints: `server/api/**` (prefixed with `/api`) and `server/routes/**` (root-mapped) exporting a
    default handler; an optional `.<method>` filename suffix pins the HTTP verb, no suffix answers `ANY`, and a trailing
    `index` segment is dropped."""
    if rel_path.endswith((".d.ts", ".d.mts", ".d.cts")):
        return []
    route = _NUXT_SERVER.search(rel_path)
    if route is None:
        return []
    text = _strip_js_comments(source.decode(errors="replace"))
    default_export = re.search(r"\bexport\s+default\b|\bexport\s*\{[^}]*\bas\s+default\b", text)
    if default_export is None:
        return []
    folder = (repo_path / route.group(1)).resolve()
    if nuxt_project_cache is not None and folder in nuxt_project_cache:
        is_nuxt = nuxt_project_cache[folder]
    else:
        is_nuxt = _is_nuxt_project(folder)
        if nuxt_project_cache is not None:
            nuxt_project_cache[folder] = is_nuxt
    if not is_nuxt:
        return []
    kind = route.group(2)
    parts = route.group(3).split("/")
    base, dot, suffix_ext = parts[-1].rpartition(".")
    if dot and base and suffix_ext in _NUXT_HTTP_METHODS:
        method = suffix_ext.upper()
        parts[-1] = base
    else:
        method = "ANY"
    if parts[-1] == "index":
        parts = parts[:-1]
    url_segments = ["api", *parts] if kind == "api" else parts
    url = "/" + "/".join(_nuxt_segment(seg) for seg in url_segments if seg)
    return [
        {
            "method": method,
            "path": url,
            "framework": "nuxt",
            "file": rel_path,
            "line": text.count("\n", 0, default_export.start()) + 1,
            "handler": "default",
            "unresolved": False,
            "note": None,
        }
    ]


def _js_object_pairs(obj: Node, source: bytes) -> dict[str, Node]:
    pairs: dict[str, Node] = {}
    for child in obj.named_children:
        if child.type == "pair":
            key, value = child.child_by_field_name("key"), child.child_by_field_name("value")
            if key is not None and value is not None:
                pairs[source[key.start_byte : key.end_byte].decode(errors="replace").strip("'\"`")] = value
        elif child.type in ("method_definition", "shorthand_property_identifier"):
            name = child.child_by_field_name("name") or child
            pairs.setdefault(source[name.start_byte : name.end_byte].decode(errors="replace"), child)
    return pairs


_HTTP_VERB_NAMES = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}


def _thinkphp_app(path: Path, multi_app_projects: dict[Path, bool]) -> str | None:
    """The application a ThinkPHP route file belongs to: `app/<name>/route/*.php` in a project whose composer.json requires
    topthink/think-multi-app, which serves every application under its own name (`/<name>/..`)."""
    app_dir = path.parent.parent
    if path.parent.name != "route" or app_dir.parent.name != "app":
        return None
    project = app_dir.parent.parent
    if project not in multi_app_projects:
        try:
            required = json.loads((project / "composer.json").read_text(encoding="utf-8", errors="ignore")).get("require")
        except (OSError, ValueError, AttributeError):
            required = None
        multi_app_projects[project] = isinstance(required, dict) and "topthink/think-multi-app" in required
    return app_dir.name if multi_app_projects[project] else None


def _repo_depends_on_hapi(repo_path: Path) -> bool:
    """A package.json at the repository root (or one folder down) that depends on hapi."""
    for package_json in [repo_path / "package.json", *sorted(repo_path.glob("*/package.json"))]:
        try:
            data = json.loads(package_json.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and any(
            isinstance(data.get(section), dict) and ("hapi" in data[section] or "@hapi/hapi" in data[section])
            for section in ("dependencies", "devDependencies", "peerDependencies")
        ):
            return True
    return False


def _extract_hapi_route_literals(root: Node, source: bytes, rel_path: str, already: set[int]) -> list[dict]:
    """In a hapi repository a route is often a plain object (`{ method: 'GET', path: '/x', handler }`) in an array that a
    function returns and `server.route(...)` receives elsewhere. An object counts when it has a string `path` starting with
    `/`, an HTTP-verb `method` (or `'*'`) and a `handler`; objects `server.route({...})` already produced are skipped."""
    entries: list[dict] = []
    for obj in _walk_tree(root):
        if obj.type != "object" or obj.start_byte in already:
            continue
        pairs = _js_object_pairs(obj, source)
        path_node, method_node = pairs.get("path"), pairs.get("method")
        if path_node is None or method_node is None or "handler" not in pairs or path_node.type != "string":
            continue
        path = _js_string_literal_text(path_node, source)
        if not _looks_like_express_path(path):
            continue
        if method_node.type == "string":
            raw = [_js_string_literal_text(method_node, source)]
        elif method_node.type == "array":
            raw = [_js_string_literal_text(m, source) for m in method_node.named_children if m.type == "string"]
        else:
            continue
        methods = ["ANY" if m == "*" else m.upper() for m in raw]
        if not methods or any(m != "ANY" and m not in _HTTP_VERB_NAMES for m in methods):
            continue
        handler = _express_handler_label(pairs.get("handler"), source)
        handler_metadata = _js_route_object_metadata(root, source, pairs, obj, "hapi")
        for method in methods:
            entries.append({
                "method": method, "path": path, "framework": "hapi", "file": rel_path, "line": obj.start_point[0] + 1,
                "handler": handler, **handler_metadata, "unresolved": False, "note": None,
            })
    return entries


def _extract_js_route_objects(root: Node, source: bytes, rel_path: str, hapi_repo: bool = False) -> list[dict]:
    """The object form of a route: Fastify `fastify.route({ method: 'POST', url: '/items', handler })` and hapi
    `server.route({ method: 'GET', path: '/x', handler })` (also an array of them), `method: ['GET', 'HEAD']` allowed.
    The framework is named by what the file mentions (hapi, otherwise Fastify). The verb shorthands
    (`fastify.get('/x', h)`) are the Express matcher's."""
    entries: list[dict] = []
    lowered = source.lower()
    if hapi_repo and b"fastify" not in lowered:
        covered: set[int] = set()
        for call in _walk_tree(root):  # objects handed to `.route(...)` directly, read by the matcher below
            if call.type == "call_expression":
                args = call.child_by_field_name("arguments")
                for a in (args.named_children if args is not None else []):
                    covered.update(o.start_byte for o in ([a] if a.type == "object" else a.named_children if a.type == "array" else []))
        entries.extend(_extract_hapi_route_literals(root, source, rel_path, covered))
    if b"fastify" not in lowered and b"hapi" not in lowered:
        return entries  # an object-form `.route({...})` needs one of the two frameworks to be in play
    # hapi is named by its package (`@hapi/hapi`, `require('hapi')`), not by the word anywhere in the file
    framework = "hapi" if re.search(rb"""['"]@?hapi(?:/hapi)?['"]""", source) and b"fastify" not in lowered else "fastify"
    for call in _walk_tree(root):
        if call.type != "call_expression":
            continue
        func = call.child_by_field_name("function")
        if func is None or func.type != "member_expression":
            continue
        prop = func.child_by_field_name("property")
        args = call.child_by_field_name("arguments")
        if prop is None or source[prop.start_byte : prop.end_byte].decode(errors="replace") != "route" or args is None:
            continue
        first = next((a for a in args.named_children if a.type in ("object", "array")), None)
        if first is None or (first.type == "array" and framework != "hapi"):
            continue  # an array of routes is hapi's form; Fastify's route() takes one object
        objects = [first] if first.type == "object" else [o for o in first.named_children if o.type == "object"]  # hapi: an array
        for obj in objects:
            entries.extend(_js_route_object_entries(root, obj, call, source, rel_path, framework))
    return entries


def _js_route_handler_metadata(root: Node, source: bytes, value: Node | None, route: Node, middleware_nodes: list | None = None) -> dict:
    """Resolve a same-file JavaScript route handler for its signature and response evidence."""
    candidate = value
    if candidate is not None and candidate.type == "identifier":
        name = source[candidate.start_byte:candidate.end_byte].decode(errors="replace")
        for node in _walk_tree(root):
            if node.type == "function_declaration" and node.child_by_field_name("name") is not None and source[node.child_by_field_name("name").start_byte:node.child_by_field_name("name").end_byte].decode(errors="replace") == name:
                candidate = node
                break
            if node.type == "variable_declarator" and node.child_by_field_name("name") is not None and source[node.child_by_field_name("name").start_byte:node.child_by_field_name("name").end_byte].decode(errors="replace") == name:
                candidate = node.child_by_field_name("value")
                break
    middleware = [item if isinstance(item, str) else source[item.start_byte:item.end_byte].decode(errors="replace") for item in middleware_nodes or []]
    if candidate is None or candidate.type not in {"function_declaration", "function_expression", "arrow_function", "function"}:
        # a handler defined elsewhere (`users.get`, an imported controller) still leaves its route's own middleware readable
        return {"middleware": list(dict.fromkeys(middleware))} if middleware else {}
    return _endpoint_handler_metadata(candidate, source, middleware=middleware, route_node=route)


def _js_route_object_metadata(root: Node, source: bytes, pairs: dict[str, Node], route: Node, framework: str) -> dict:
    handler_metadata = _js_route_handler_metadata(root, source, pairs.get("handler"), route)
    middleware = []
    for key in ("onRequest", "preParsing", "preValidation", "preHandler"):
        value = pairs.get(key)
        if value is None:
            continue
        nodes = value.named_children if value.type == "array" else [value]
        middleware.extend(source[node.start_byte:node.end_byte].decode(errors="replace") for node in nodes)
    if middleware:
        handler_metadata["middleware"] = list(dict.fromkeys(handler_metadata.get("middleware", []) + middleware))
        auth = [name for name in middleware if _is_auth_related_evidence(name)]
        if auth and handler_metadata.get("auth") is None:
            handler_metadata["auth"] = {"evidence": auth, "source": f"{framework} route middleware"}
    hapi_config = pairs.get("config") or pairs.get("options")  # `options` is Hapi's current name for `config`
    if framework == "hapi" and hapi_config is not None:
        config = _js_object_pairs(hapi_config, source)
        auth = config.get("auth")
        if auth is not None:
            evidence = source[auth.start_byte:auth.end_byte].decode(errors="replace")
            if evidence.lower() in {"false"}:
                handler_metadata["auth"] = {"evidence": [evidence], "source": "Hapi route auth configuration", "required": False}
            elif evidence.lower() not in {"null", "undefined"}:
                handler_metadata["auth"] = {"evidence": [evidence], "source": "Hapi route auth configuration"}
    return handler_metadata


def _js_route_object_entries(root: Node, obj: Node, call: Node, source: bytes, rel_path: str, framework: str) -> list[dict]:
    pairs = _js_object_pairs(obj, source)
    url_node = pairs.get("url") or pairs.get("path")
    method_node = pairs.get("method")
    runtime_prefix = False
    if url_node is not None and url_node.type == "binary_expression":
        # `options.prefix + 'articles'`: a plugin that is given its prefix when it is registered (Fastify autoload). The tail is
        # known, the head is not: list the route with its tail and say so, rather than drop it or invent a prefix.
        left, right = url_node.child_by_field_name("left"), url_node.child_by_field_name("right")
        if (left is not None and right is not None and right.type == "string"
                and source[left.start_byte : left.end_byte].decode(errors="replace").replace(" ", "").rsplit(".", 1)[-1] == "prefix"):
            runtime_prefix = True
            tail = _js_string_literal_text(right, source)
            path = "/" + tail.lstrip("/")
    if method_node is None or url_node is None or (url_node.type != "string" and not runtime_prefix):
        return []
    if not runtime_prefix:
        path = _js_string_literal_text(url_node, source)
        if not _looks_like_express_path(path):
            return []
    if method_node.type == "string":
        methods = [_js_string_literal_text(method_node, source)]
    elif method_node.type == "array":
        methods = [_js_string_literal_text(m, source) for m in method_node.named_children if m.type == "string"]
    else:
        return []
    handler = _express_handler_label(pairs.get("handler"), source)
    handler_metadata = _js_route_object_metadata(root, source, pairs, call, framework)
    return [
        {
            "method": method.upper(),
            "path": path,
            "framework": framework,
            "file": rel_path,
            "line": call.start_point[0] + 1,
            "handler": handler,
            **handler_metadata,
            "unresolved": runtime_prefix,
            "note": "the path starts with a prefix given when the plugin is registered; only the part after it is known" if runtime_prefix else None,
        }
        for method in methods
    ]


_JS_RESOLVE_SUFFIXES = ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", "/index.ts", "/index.tsx", "/index.js")


def _js_resolve_relative(repo_path: Path, from_file: Path, spec: str) -> str | None:
    """A relative import specifier -> the repo-relative file it names (`./users` -> `src/users.ts`), None otherwise."""
    if not spec.startswith("."):
        return None
    base = (from_file.parent / spec).resolve()
    for suffix in _JS_RESOLVE_SUFFIXES:
        candidate = Path(str(base) + suffix)
        if candidate.is_file():
            try:
                return candidate.relative_to(repo_path.resolve()).as_posix()
            except ValueError:
                return None
    return None


def _chain_binding_name(call: Node, source: bytes) -> str | None:
    """`const api = new Hono().get('/a').post('/b')` -> `api`, for either call. None when the chain isn't assigned."""
    node: Node | None = call
    parent = node.parent
    while parent is not None:
        if (
            parent.type == "member_expression"
            and parent.child_by_field_name("object") == node
            and parent.parent is not None
            and parent.parent.type == "call_expression"
        ):
            node = parent.parent
            parent = node.parent
            continue
        if parent.type in ("parenthesized_expression", "as_expression", "satisfies_expression", "non_null_expression"):
            node = parent
            parent = node.parent
            continue
        break
    if parent is None or parent.type != "variable_declarator":
        return None
    name = parent.child_by_field_name("name")
    if name is None or name.type != "identifier":
        return None
    return source[name.start_byte : name.end_byte].decode(errors="replace")


def _js_call_receiver(call: Node, source: bytes) -> str | None:
    """The variable a (possibly chained) method call starts from: `app.get(..).post(..)` -> `app`.

    A chain rooted at a constructor has no identifier there (`const api = new Hono().get(..).post(..)`); the variable
    it is assigned to is the receiver, so a Hono `basePath` or `route()` mount still applies to every call in it.
    """
    func = call.child_by_field_name("function")
    node = func.child_by_field_name("object") if func is not None and func.type == "member_expression" else None
    node = _em._unwrap_js_expression(node)
    while node is not None and node.type == "call_expression":  # child links only, so this cannot cycle
        inner = node.child_by_field_name("function")
        node = inner.child_by_field_name("object") if inner is not None and inner.type == "member_expression" else None
        node = _em._unwrap_js_expression(node)
    if node is not None and node.type == "identifier":
        return source[node.start_byte : node.end_byte].decode(errors="replace")
    if node is not None and node.type == "new_expression":
        return _chain_binding_name(call, source)
    return None


def _js_string_arg(node: Node | None, source: bytes) -> str | None:
    return _js_string_literal_text(node, source) if node is not None and node.type == "string" else None


# Methods that return the same Hono app. Walking past them reaches `new Hono()` / `basePath()` on a chained constructor.
_HONO_CHAIN_PASSTHROUGH = _EXPRESS_ROUTE_METHODS | {"head", "options", "use", "on", "route"}


def _hono_chain_base_path(value: Node | None, source: bytes) -> str | None:
    """`new Hono()` -> ""; `new Hono().basePath('/v1')` -> "/v1".

    Route calls chained off that constructor (`new Hono().get('/a').post('/b')`, including after `basePath`) are the
    same instance. Anything that does not end at `new Hono()` / `new OpenAPIHono()` -> None.
    """
    base = ""
    node = _em._unwrap_js_expression(value)
    while node is not None and node.type == "call_expression":  # child links only, so this cannot cycle
        func = node.child_by_field_name("function")
        if func is None or func.type != "member_expression":
            return None
        prop = func.child_by_field_name("property")
        name = source[prop.start_byte : prop.end_byte].decode(errors="replace") if prop is not None else ""
        if name == "basePath":
            args = node.child_by_field_name("arguments")
            literal = _js_string_arg(args.named_children[0] if args is not None and args.named_children else None, source)
            base = "/" + literal.strip("/") + base if literal and literal.strip("/") else base
        elif name not in _HONO_CHAIN_PASSTHROUGH:
            return None
        node = _em._unwrap_js_expression(func.child_by_field_name("object"))
    if node is not None and node.type == "new_expression":
        ctor = node.child_by_field_name("constructor")
        if ctor is not None and source[ctor.start_byte : ctor.end_byte].decode(errors="replace") in ("Hono", "OpenAPIHono"):
            return base
    return None


def _hono_file_facts(root: Node, source: bytes, rel_path: str, resolve_module) -> dict:
    instances: dict[str, str] = {}
    mounts: list[tuple[str, str, str]] = []  # (parent var, mount path, sub-app identifier)
    imports: dict[str, tuple[str, str]] = {}  # local name -> (file, exported name or "default")
    exports: dict[str, str] = {}  # exported name -> local var
    for n in _walk_tree(root):
        if n.type == "variable_declarator":
            name = n.child_by_field_name("name")
            base = _hono_chain_base_path(n.child_by_field_name("value"), source)
            if name is not None and name.type == "identifier" and base is not None:
                instances[source[name.start_byte : name.end_byte].decode(errors="replace")] = base
                parent = n.parent.parent if n.parent is not None else None
                if parent is not None and parent.type == "export_statement":
                    exports[source[name.start_byte : name.end_byte].decode(errors="replace")] = source[name.start_byte : name.end_byte].decode(errors="replace")
        elif n.type == "call_expression":
            func = n.child_by_field_name("function")
            args = n.child_by_field_name("arguments")
            if func is not None and func.type == "member_expression" and args is not None:
                prop = func.child_by_field_name("property")
                obj = func.child_by_field_name("object")
                named = args.named_children
                if prop is not None and source[prop.start_byte : prop.end_byte].decode(errors="replace") == "route" and obj is not None \
                        and obj.type == "identifier" and len(named) >= 2 and named[1].type == "identifier":
                    mount_path = _js_string_arg(named[0], source)
                    if mount_path is not None:
                        mounts.append((source[obj.start_byte : obj.end_byte].decode(errors="replace"), mount_path, source[named[1].start_byte : named[1].end_byte].decode(errors="replace")))
        elif n.type == "import_statement":
            spec = _js_string_arg(n.child_by_field_name("source"), source)
            file = resolve_module(spec) if spec else None
            if not file:
                continue
            for clause in (c for c in n.children if c.type == "import_clause"):
                for part in clause.children:
                    if part.type == "identifier":
                        imports[source[part.start_byte : part.end_byte].decode(errors="replace")] = (file, "default")
                    elif part.type == "named_imports":
                        for spec_node in (c for c in part.children if c.type == "import_specifier"):
                            nm, alias = spec_node.child_by_field_name("name"), spec_node.child_by_field_name("alias")
                            if nm is not None:
                                imports[source[(alias or nm).start_byte : (alias or nm).end_byte].decode(errors="replace")] = (file, source[nm.start_byte : nm.end_byte].decode(errors="replace"))
        elif n.type == "export_statement":
            if any(c.type == "default" for c in n.children):
                value = n.child_by_field_name("value")
                if value is not None and value.type == "identifier":
                    exports["default"] = source[value.start_byte : value.end_byte].decode(errors="replace")
            for clause in (c for c in n.children if c.type == "export_clause"):
                for spec_node in (c for c in clause.children if c.type == "export_specifier"):
                    nm, alias = spec_node.child_by_field_name("name"), spec_node.child_by_field_name("alias")
                    if nm is not None:
                        exports[source[(alias or nm).start_byte : (alias or nm).end_byte].decode(errors="replace")] = source[nm.start_byte : nm.end_byte].decode(errors="replace")
    return {"file": rel_path, "instances": instances, "mounts": mounts, "imports": imports, "exports": exports}


def _hono_resolve_prefixes(all_facts: list[dict]) -> dict[tuple[str, str], list[str]]:
    """(file, Hono instance variable) -> every path prefix its routes are served at: the mount path of each `parent.route(
    '/p', sub)` in front of the instance's own `basePath`, on top of the parent's prefixes."""
    by_file = {f["file"]: f for f in all_facts}
    incoming: dict[tuple[str, str], list[tuple[tuple[str, str], str]]] = {}
    for facts in all_facts:
        for parent, mount_path, sub in facts["mounts"]:
            if parent not in facts["instances"]:
                continue
            target: tuple[str, str] | None = None
            if sub in facts["instances"]:
                target = (facts["file"], sub)
            elif sub in facts["imports"]:
                file, name = facts["imports"][sub]
                other = by_file.get(file)
                var = other["exports"].get(name) if other else None
                if var and other and var in other["instances"]:
                    target = (file, var)
            if target is not None:
                incoming.setdefault(target, []).append(((facts["file"], parent), mount_path))

    def prefixes(node: tuple[str, str], depth: int = 0) -> list[str]:
        base = by_file[node[0]]["instances"].get(node[1], "")
        if node not in incoming or depth > 8:
            return [base]
        out: list[str] = []
        for parent, mount_path in incoming[node]:
            for parent_prefix in prefixes(parent, depth + 1):
                mount = "/" + mount_path.strip("/") if mount_path.strip("/") else ""
                joined = parent_prefix + mount + base
                if joined not in out:
                    out.append(joined)
        return out

    return {(f["file"], var): prefixes((f["file"], var)) for f in all_facts for var in f["instances"]}


def _object_value(obj: Node, source: bytes, key_name: str) -> Node | None:
    """The value node of `key_name: value` in a JavaScript / TypeScript object literal."""
    for pair in (c for c in obj.named_children if c.type == "pair"):
        key = pair.child_by_field_name("key")
        if key is not None and source[key.start_byte : key.end_byte].decode(errors="replace").strip("'\"") == key_name:
            return pair.child_by_field_name("value")
    return None


def _koa_router_prefixes(root: Node, source: bytes) -> dict[str, str]:
    """`const r = new Router({ prefix: '/api' })` and `r.prefix('/api')` in a file that uses Koa -> {r: '/api'}."""
    found: dict[str, str] = {}
    for n in _walk_tree(root):
        if n.type == "variable_declarator":
            name, value = n.child_by_field_name("name"), n.child_by_field_name("value")
            if name is None or value is None or value.type not in ("new_expression", "call_expression"):
                continue
            ctor = value.child_by_field_name("constructor") or value.child_by_field_name("function")
            if ctor is None or ctor.type != "identifier" or source[ctor.start_byte : ctor.end_byte].decode(errors="replace") not in ("Router", "KoaRouter"):
                continue
            args = value.child_by_field_name("arguments")
            obj = next((a for a in (args.named_children if args is not None else []) if a.type == "object"), None)
            prefix = _js_string_arg(_object_value(obj, source, "prefix"), source) if obj is not None else None
            if prefix and prefix.strip("/"):
                found[source[name.start_byte : name.end_byte].decode(errors="replace")] = "/" + prefix.strip("/")
        elif n.type == "call_expression":
            func = n.child_by_field_name("function")
            args = n.child_by_field_name("arguments")
            if func is not None and func.type == "member_expression" and args is not None:
                prop, obj = func.child_by_field_name("property"), func.child_by_field_name("object")
                if prop is not None and obj is not None and obj.type == "identifier" and source[prop.start_byte : prop.end_byte].decode(errors="replace") == "prefix":
                    literal = _js_string_arg(args.named_children[0] if args.named_children else None, source)
                    if literal and literal.strip("/"):
                        found[source[obj.start_byte : obj.end_byte].decode(errors="replace")] = "/" + literal.strip("/")
    return found


def _extract_express_family_routes(
    root: Node, source: bytes, rel_path: str, hono_prefixes: dict[tuple[str, str], list[str]] | None = None,
    base_extract=None,
) -> list[dict]:
    """Express-style route calls, with the path prefixes of the frameworks that set one on the router object: a Koa
    router's `prefix`, and the `route('/p', sub)` mounts and `basePath` of a Hono app (mounts across files are in
    `hono_prefixes`). The receiver of each call is found by its line."""
    entries = (base_extract or _extract_express_routes)(root, source, rel_path)
    koa = _koa_router_prefixes(root, source) if re.search(rb"""['"](?:@koa/router|koa-router|koa-tree-router|@koa/[\w-]*router)['"]""", source) else {}
    hono = {key[1]: prefixes for key, prefixes in (hono_prefixes or {}).items() if key[0] == rel_path}
    # A constructor chain with basePath may not be bound to a const/let (`api = new Hono().basePath(...)`,
    # `export default ...`, a return, an argument). Those never land in `hono`, so still walk when basePath is present.
    if not entries or not (koa or hono or b"basePath" in source):
        return entries
    verbs = {"get", "post", "put", "delete", "patch", "head", "options", "all", "use", "route"}
    receivers: dict[int, list[str | None]] = {}
    chain_bases: dict[int, list[str | None]] = {}  # basePath on the call's own `new Hono()` / `new OpenAPIHono()` chain
    for call in _walk_tree(root):
        if call.type != "call_expression":
            continue
        func = call.child_by_field_name("function")
        prop = func.child_by_field_name("property") if func is not None and func.type == "member_expression" else None
        if prop is not None and source[prop.start_byte : prop.end_byte].decode(errors="replace") in verbs:
            receivers.setdefault(call.start_point[0] + 1, []).append(_js_call_receiver(call, source))  # source order
            chain_bases.setdefault(call.start_point[0] + 1, []).append(_hono_chain_base_path(call, source))
    taken: dict[int, int] = {}
    adjusted: list[dict] = []
    for entry in entries:
        on_line = receivers.get(entry["line"], [])
        index = taken.get(entry["line"], 0)  # several routes on one line take their receivers in source order
        taken[entry["line"]] = index + 1
        receiver = on_line[index] if index < len(on_line) else None
        on_bases = chain_bases.get(entry["line"], [])
        chain_base = on_bases[index] if index < len(on_bases) else None
        if receiver in koa:
            adjusted.append({**entry, "path": koa[receiver] + entry["path"] if entry["path"] != "/" else koa[receiver]})
        elif receiver in hono and hono[receiver] != [""]:
            for prefix in hono[receiver]:
                adjusted.append({**entry, "path": (prefix + entry["path"]) if entry["path"] != "/" else (prefix or "/")})
        elif chain_base:
            # named-instance prefixes above already cover const/let; this is the unbound constructor-chain case
            adjusted.append({**entry, "path": (chain_base + entry["path"]) if entry["path"] != "/" else (chain_base or "/")})
        else:
            adjusted.append(entry)
    return adjusted


def _extract_express_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries: list[dict] = []

    for n in _walk_tree(root):
        if n.type == "call_expression":
            func = n.child_by_field_name("function")
            if func is not None and func.type == "member_expression":
                property_node = func.child_by_field_name("property")
                args = n.child_by_field_name("arguments")
                if property_node is not None and args is not None:
                    method_name = source[
                        property_node.start_byte : property_node.end_byte
                    ].decode(errors="replace")
                    named = args.named_children
                    if named and named[0].type == "string":
                        path = _js_string_literal_text(named[0], source)
                        if _looks_like_express_path(path):
                            line = n.start_point[0] + 1
                            route_handlers = named[1:]
                            handler_node = route_handlers[-1] if route_handlers else None
                            middleware_nodes = route_handlers[:-1]
                            middleware = [
                                source[item.start_byte:item.end_byte].decode(errors="replace")
                                for item in middleware_nodes
                            ]

                            if method_name in _EXPRESS_ROUTE_METHODS:
                                entries.append(
                                    {
                                        "method": (
                                            "ANY" if method_name == "all" else "DELETE" if method_name == "del" else method_name.upper()
                                        ),
                                        "path": path,
                                        "framework": "express",
                                        "file": rel_path,
                                        "line": line,
                                        "handler": _express_handler_label(handler_node, source),
                                        **_endpoint_handler_metadata(
                                            handler_node, source, middleware=middleware, route_node=n
                                        ),
                                        "unresolved": False,
                                        "note": None,
                                    }
                                )
                            elif method_name == "use":
                                entries.append(
                                    {
                                        "method": None,
                                        "path": path,
                                        "framework": "express",
                                        "file": rel_path,
                                        "line": line,
                                        "handler": "app.use(...)",
                                        "unresolved": True,
                                        "note": None,
                                    }
                                )
    return entries


_GO_STRING_LITERALS = ("interpreted_string_literal", "raw_string_literal")
_GO_ESCAPE_RE = re.compile(rb'''\\(?:[abfnrtv\\"]|[0-7]{3}|x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8})''')
_GO_LONE_BYTE_RE = re.compile("[\udc80-\udcff]")  # a byte `decode(errors="surrogateescape")` could not read as UTF-8
_GO_SIMPLE_ESCAPES = {b"a": b"\a", b"b": b"\b", b"f": b"\f", b"n": b"\n", b"r": b"\r", b"t": b"\t", b"v": b"\v", b"\\": b"\\", b'"': b'"'}


def _go_unescape(match: re.Match) -> bytes:
    body = match.group(0)[1:]
    if body in _GO_SIMPLE_ESCAPES:
        return _GO_SIMPLE_ESCAPES[body]
    value = int(body, 8) if body[:1].isdigit() else int(body[1:], 16)
    if body[:1] in b"uU":  # a code point; `\x41` and `\101` are one byte each. Go rejects a surrogate half or one above U+10FFFF
        return chr(value).encode("utf-8") if value <= 0x10FFFF and not 0xD800 <= value <= 0xDFFF else match.group(0)
    return bytes([value]) if value <= 0xFF else match.group(0)


def _go_string_literal_text(node: Node, source: bytes) -> str:
    """The value of a Go string literal, as Go reads it: a raw string (in backticks) as written, without its carriage
    returns, and an interpreted string with its escapes decoded. In either, a byte that is not part of UTF-8 (`"\xff"`) is
    percent-encoded, `%FF`, as a request for that path sends it: a Python string cannot hold the byte, and `\xff` would
    read the same as a Go `"\\xff"`."""
    inner = source[node.start_byte + 1 : node.end_byte - 1]
    if node.type == "raw_string_literal":
        value = inner.replace(b"\r", b"")
    else:
        value = _GO_ESCAPE_RE.sub(_go_unescape, inner)
    return _GO_LONE_BYTE_RE.sub(lambda m: f"%{ord(m.group(0)) - 0xDC00:02X}", value.decode(errors="surrogateescape"))


def _split_go_pattern(raw_path: str) -> tuple[str, str]:
    parts = raw_path.split(" ", 1)
    if len(parts) == 2 and parts[0] in _HTTP_METHODS:
        return parts[0], parts[1]
    return "ANY", raw_path


_GO_HTTP_METHOD_CONSTANTS = {"MethodGet": "GET", "MethodHead": "HEAD", "MethodPost": "POST", "MethodPut": "PUT", "MethodPatch": "PATCH",
                             "MethodDelete": "DELETE", "MethodConnect": "CONNECT", "MethodOptions": "OPTIONS", "MethodTrace": "TRACE"}


def _go_http_method(node: Node, source: bytes) -> str | None:
    """The HTTP method an argument names: a string literal (`"GET"`) or a net/http or Fiber constant (`http.MethodGet`,
    `fiber.MethodGet`), else None."""
    if node.type == "interpreted_string_literal":
        return _go_string_literal_text(node, source).upper() or None
    if node.type == "selector_expression":
        operand, field = node.child_by_field_name("operand"), node.child_by_field_name("field")
        if operand is not None and field is not None and source[operand.start_byte : operand.end_byte] in (b"http", b"fiber"):
            return _GO_HTTP_METHOD_CONSTANTS.get(source[field.start_byte : field.end_byte].decode(errors="replace"))
    return None


def _go_http_methods(node: Node, source: bytes) -> list[str]:
    """The methods of a method argument: one method (`"GET"`, `http.MethodGet`) or each element of `[]string{..}`. A string counts
    only when it is written in capitals, so `cache.Add("key", "value", ttl)` is not a route."""
    def method(node: Node) -> str | None:
        if node.type == "interpreted_string_literal":
            text = _go_string_literal_text(node, source)
            return text if text.isalpha() and text.isupper() else None
        return _go_http_method(node, source)
    if node.type != "composite_literal":
        return [given] if (given := method(node)) else []
    body = node.child_by_field_name("body")
    elements = [e.named_children[0] if e.type == "literal_element" and e.named_children else e for e in (body.named_children if body else [])]
    return [given for e in elements if (given := method(e))]


def _go_is_wrapped_by_methods_chain(call_node: Node, source: bytes) -> bool:
    parent = call_node.parent
    if parent is None or parent.type != "selector_expression":
        return False
    grandparent = parent.parent
    if grandparent is None or grandparent.type != "call_expression":
        return False
    outer_field = parent.child_by_field_name("field")
    return (
        outer_field is not None
        and source[outer_field.start_byte : outer_field.end_byte].decode(errors="replace") == "Methods"
    )


def _go_handler_name(args_named: list[Node], source: bytes, framework: str | None = None) -> str:
    if len(args_named) <= 1:
        return "unknown"
    # Gin, Fiber and chi accept middleware before the final handler, so the handler is the last argument. Echo's
    # signature is `e.GET(path, handler, middleware...)`: the handler comes second and the rest is middleware.
    handler = args_named[1] if framework == "echo" else args_named[-1]
    if handler.type in {"identifier", "selector_expression"}:
        return source[handler.start_byte : handler.end_byte].decode(errors="replace")
    # Common registration helpers wrap the handler in a call, for example
    # Fiber's ProcessHandlers(controller.Method, middleware...). Use only the
    # first argument when it is a direct function reference.
    if handler.type == "call_expression":
        arguments = handler.child_by_field_name("arguments")
        first = arguments.named_children[0] if arguments is not None and arguments.named_children else None
        if first is not None and first.type in {"identifier", "selector_expression"}:
            return source[first.start_byte : first.end_byte].decode(errors="replace")
    return "unknown"


def _go_mux_methods_path(call: Node, field_name: str, source: bytes, rel_path: str, entries: list[dict]) -> bool:
    """gorilla/mux `router.Methods("GET").Path("/tags").Handler(h)` (or `.Path(..).Methods(..)`): a Methods call and a Path
    call chained on one receiver. Handled at the outer of the two calls; True when a route was recorded."""
    def chain_calls(node: Node) -> list[tuple[str, Node]]:
        found: list[tuple[str, Node]] = []
        while node is not None and node.type == "call_expression":
            func = node.child_by_field_name("function")
            if func is None or func.type != "selector_expression":
                break
            field = func.child_by_field_name("field")
            found.append((source[field.start_byte : field.end_byte].decode(errors="replace") if field is not None else "", node))
            node = func.child_by_field_name("operand")
        return found

    # only the OUTERMOST of a Methods/Path pair records, and only when the pair is not wrapped further by Methods/Path
    parent = call.parent
    if parent is not None and parent.type == "selector_expression":
        up = parent.parent
        if up is not None and up.type == "call_expression":
            outer_field = parent.child_by_field_name("field")
            if outer_field is not None and source[outer_field.start_byte : outer_field.end_byte].decode(errors="replace") in ("Path", "Methods"):
                return False
    chain = chain_calls(call)
    methods_call = next((c for name, c in chain if name == "Methods"), None)
    path_call = next((c for name, c in chain if name == "Path"), None)
    if methods_call is None or path_call is None:
        return False
    path_args = path_call.child_by_field_name("arguments")
    method_args = methods_call.child_by_field_name("arguments")
    if path_args is None or method_args is None or not path_args.named_children or path_args.named_children[0].type not in _GO_STRING_LITERALS:
        return False
    path = _go_string_literal_text(path_args.named_children[0], source)
    methods = [method for a in method_args.named_children if (method := _go_http_method(a, source))]
    for method in methods:
        entries.append({"method": method, "path": path, "framework": "gorilla_mux", "file": rel_path, "line": call.start_point[0] + 1,
                        "handler": "unknown", "unresolved": False, "note": None})
    return bool(methods)


def _extract_go_net_http_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries: list[dict] = []

    for n in _walk_tree(root):
        if n.type == "call_expression":
            func = n.child_by_field_name("function")
            if func is not None and func.type == "selector_expression":
                field = func.child_by_field_name("field")
                operand = func.child_by_field_name("operand")
                if field is not None and operand is not None:
                    field_name = source[field.start_byte : field.end_byte].decode(errors="replace")

                    if field_name in ("Path", "Methods") and _go_mux_methods_path(n, field_name, source, rel_path, entries):
                        pass

                    elif field_name == "Methods" and operand.type == "call_expression":
                        inner = operand
                        inner_func = inner.child_by_field_name("function")
                        if inner_func is not None and inner_func.type == "selector_expression":
                            inner_field = inner_func.child_by_field_name("field")
                            inner_operand = inner_func.child_by_field_name("operand")
                            inner_field_name = (
                                source[inner_field.start_byte : inner_field.end_byte].decode(errors="replace")
                                if inner_field is not None
                                else ""
                            )
                            if inner_field_name in _GO_HANDLE_FIELDS:
                                inner_args = inner.child_by_field_name("arguments")
                                outer_args = n.child_by_field_name("arguments")
                                if (
                                    inner_operand is not None
                                    and inner_args is not None
                                    and outer_args is not None
                                ):
                                    inner_named = inner_args.named_children
                                    if (
                                        inner_named
                                        and inner_named[0].type in _GO_STRING_LITERALS
                                    ):
                                        raw_path = _go_string_literal_text(inner_named[0], source)
                                        _, path = _split_go_pattern(raw_path)
                                        handler = _go_handler_name(inner_named, source)
                                        operand_text = source[
                                            inner_operand.start_byte : inner_operand.end_byte
                                        ].decode(errors="replace")
                                        framework = (
                                            "go_net_http"
                                            if operand_text == "http"
                                            else "gorilla_mux"
                                        )
                                        methods = [
                                            method
                                            for a in outer_args.named_children
                                            if (method := _go_http_method(a, source))
                                        ]
                                        line = inner.start_point[0] + 1
                                        for method in methods:
                                            entries.append(
                                                {
                                                    "method": method,
                                                    "path": path,
                                                    "framework": framework,
                                                    "file": rel_path,
                                                    "line": line,
                                                    "handler": handler,
                                                    "unresolved": False,
                                                    "note": None,
                                                }
                                            )

                    elif field_name == "PathPrefix":
                        args = n.child_by_field_name("arguments")
                        if args is not None:
                            named = args.named_children
                            if named and named[0].type in _GO_STRING_LITERALS:
                                path = _go_string_literal_text(named[0], source)
                                entries.append(
                                    {
                                        "method": None,
                                        "path": path,
                                        "framework": "gorilla_mux",
                                        "file": rel_path,
                                        "line": n.start_point[0] + 1,
                                        "handler": "Subrouter()",
                                        "unresolved": True,
                                        "note": None,
                                    }
                                )

                    elif field_name in _GO_HANDLE_FIELDS:
                        if not _go_is_wrapped_by_methods_chain(n, source):
                            args = n.child_by_field_name("arguments")
                            if args is not None:
                                named = args.named_children
                                # `Handle("GET", "/p", h)`: net/http's second argument is a handler, never a string
                                if named and named[0].type in _GO_STRING_LITERALS and not (
                                    len(named) > 1 and named[1].type in _GO_STRING_LITERALS
                                ):
                                    raw_path = _go_string_literal_text(named[0], source)
                                    method, path = _split_go_pattern(raw_path)
                                    handler = _go_handler_name(named, source)
                                    operand_text = source[
                                        operand.start_byte : operand.end_byte
                                    ].decode(errors="replace")
                                    framework = (
                                        "go_net_http" if operand_text == "http" else "gorilla_mux"
                                    )
                                    entries.append(
                                        {
                                            "method": method,
                                            "path": path,
                                            "framework": framework,
                                            "file": rel_path,
                                            "line": n.start_point[0] + 1,
                                            "handler": handler,
                                            "unresolved": False,
                                            "note": None,
                                        }
                                    )
    return entries


# Go's `:=` short declarations are scoped to the function they're declared
# in (or visible to a nested closure referencing an outer variable), never
# to a sibling function that merely happens to reuse the same identifier -
# real Go code does this routinely (every route-registration function in a
# typical gin app names its own local group variable "v1", "admin", "api").
_GO_FUNCTION_SCOPE_TYPES = {"function_declaration", "method_declaration", "func_literal"}


def _go_scope_chain(node: Node, root: Node) -> list[int]:
    """Ids of every function-scope boundary enclosing `node`, innermost
    first, always ending with the file's own root id (for a `:=` at file
    scope, which Go doesn't actually allow but costs nothing to fall back
    to safely)."""
    chain: list[int] = []
    current = node.parent
    while current is not None:
        if current.type in _GO_FUNCTION_SCOPE_TYPES:
            chain.append(current.id)
        current = current.parent
    chain.append(root.id)
    return chain


def _resolve_group_prefix(
    bindings: dict[tuple[int, str], str], node: Node, root: Node, var_name: str
) -> str:
    for scope_id in _go_scope_chain(node, root):
        prefix = bindings.get((scope_id, var_name))
        if prefix is not None:
            return prefix
    return ""


def _gin_group_prefix_bindings(root: Node, source: bytes) -> dict[tuple[int, str], str]:
    """(enclosing-function-scope id, var name) -> composed URL prefix for
    every `x := y.Group("/prefix")` short variable declaration in this
    file, including nested groups (`v2 := v1.Group("/v2")`).

    Keyed by scope, not by name alone: a flat file-wide `{name: prefix}`
    map means a later, unrelated `v1 := other.Group("/admin")` in a
    completely different function silently overwrites the map entry for
    every earlier route that used "v1" as its own, differently-scoped
    group variable - found via Flash Review, confirmed against a real
    two-function gin router file where this produced a wrong, plausible-
    looking `/admin` prefix on routes that were never actually grouped
    under `/admin` at all.

    A single forward pass is still sufficient within each scope: Go
    requires a variable declared before use, and _walk_tree visits nodes
    in source order, so a group's own receiver binding (if it has one) is
    already recorded by the time a later declaration in the same or an
    enclosing scope composes on top of it. A receiver not found in any
    enclosing scope (e.g. the base `*gin.Engine` returned by
    gin.Default()/gin.New(), which is never itself the result of a
    .Group() call) resolves to "" - the same unprefixed behavior every
    route already had before this existed, so this is purely additive,
    never a regression for the ungrouped case.
    """
    bindings: dict[tuple[int, str], str] = {}
    for n in _walk_tree(root):
        if n.type != "short_var_declaration":
            continue
        left = n.child_by_field_name("left")
        right = n.child_by_field_name("right")
        if left is None or right is None:
            continue
        left_names = left.named_children
        right_exprs = right.named_children
        if len(left_names) != 1 or left_names[0].type != "identifier":
            continue
        if len(right_exprs) != 1 or right_exprs[0].type != "call_expression":
            continue
        call = right_exprs[0]
        func = call.child_by_field_name("function")
        if func is None or func.type != "selector_expression":
            continue
        field = func.child_by_field_name("field")
        operand = func.child_by_field_name("operand")
        if field is None or operand is None or operand.type != "identifier":
            continue
        if source[field.start_byte : field.end_byte].decode(errors="replace") != "Group":
            continue
        args = call.child_by_field_name("arguments")
        if args is None:
            continue
        arg_named = args.named_children
        if not arg_named or arg_named[0].type not in _GO_STRING_LITERALS:
            continue
        prefix_literal = _go_string_literal_text(arg_named[0], source)
        receiver_name = source[operand.start_byte : operand.end_byte].decode(errors="replace")
        base_prefix = _resolve_group_prefix(bindings, n, root, receiver_name)
        var_name = source[left_names[0].start_byte : left_names[0].end_byte].decode(errors="replace")
        scope_id = _go_scope_chain(n, root)[0]
        bindings[(scope_id, var_name)] = f"{base_prefix.rstrip('/')}/{prefix_literal.strip('/')}"
    return bindings


_GO_WEB_FRAMEWORK_IMPORTS = (
    (b"github.com/go-chi/chi", "chi"),
    (b"github.com/labstack/echo", "echo"),
    (b"github.com/gofiber/fiber", "fiber"),
    (b"github.com/julienschmidt/httprouter", "httprouter"),
)
_GO_FRAMEWORK_VERBS = {
    "chi": {"Get": "GET", "Post": "POST", "Put": "PUT", "Delete": "DELETE", "Patch": "PATCH", "Head": "HEAD",
            "Options": "OPTIONS", "Connect": "CONNECT", "Trace": "TRACE", "Handle": "ANY", "HandleFunc": "ANY"},
    "echo": {"GET": "GET", "POST": "POST", "PUT": "PUT", "DELETE": "DELETE", "PATCH": "PATCH", "HEAD": "HEAD",
             "OPTIONS": "OPTIONS", "CONNECT": "CONNECT", "TRACE": "TRACE", "Any": "ANY"},
    "fiber": {"Get": "GET", "Post": "POST", "Put": "PUT", "Delete": "DELETE", "Patch": "PATCH", "Head": "HEAD",
              "Options": "OPTIONS", "Connect": "CONNECT", "Trace": "TRACE", "All": "ANY"},
    "httprouter": {"GET": "GET", "POST": "POST", "PUT": "PUT", "DELETE": "DELETE", "PATCH": "PATCH", "HEAD": "HEAD",
                   "OPTIONS": "OPTIONS", "Handler": "ANY", "HandlerFunc": "ANY"},
}


def _go_web_frameworks(source: bytes) -> list[str]:
    """Every one of chi, Echo, Fiber and httprouter the file imports: their route calls look like Gin's or net/http's, so
    the imports decide which framework a `r.Get("/x", h)` / `e.GET("/x", h)` belongs to."""
    return [name for marker, name in _GO_WEB_FRAMEWORK_IMPORTS if marker in source]


def _go_chi_route_prefix(node: Node, source: bytes) -> str:
    """Prefix a call carries from the enclosing `r.Route("/api", func(r chi.Router) { ... })` closures."""
    parts: list[str] = []
    current = node.parent
    while current is not None:
        if current.type == "func_literal":
            args = current.parent
            call = args.parent if args is not None and args.type == "argument_list" else None
            func = call.child_by_field_name("function") if call is not None else None
            if func is not None and func.type == "selector_expression":
                field = func.child_by_field_name("field")
                named = args.named_children
                if (
                    field is not None
                    and source[field.start_byte : field.end_byte].decode(errors="replace") == "Route"
                    and named
                    and named[0].type in _GO_STRING_LITERALS
                    and named[-1].id == current.id
                ):
                    parts.append(_go_string_literal_text(named[0], source))
        current = current.parent
    return "".join("/" + part.strip("/") for part in reversed(parts) if part.strip("/"))


def _extract_go_framework_routes(root: Node, source: bytes, rel_path: str, framework: str) -> list[dict]:
    """Routes of chi, Echo and Fiber: verb calls with a literal path, composed with the `Group("/p")` variable they are
    called on (Echo, Fiber) or the enclosing `Route("/p", func(r chi.Router) {..})` closures (chi)."""
    verbs = _GO_FRAMEWORK_VERBS[framework]
    group_prefixes = _gin_group_prefix_bindings(root, source) if framework in ("echo", "fiber") else {}
    entries: list[dict] = []
    for n in _walk_tree(root):
        if n.type != "call_expression":
            continue
        func = n.child_by_field_name("function")
        if func is None or func.type != "selector_expression":
            continue
        field = func.child_by_field_name("field")
        args = n.child_by_field_name("arguments")
        if field is None or args is None:
            continue
        name = source[field.start_byte : field.end_byte].decode(errors="replace")
        package = func.child_by_field_name("operand")
        if package is not None and package.type == "identifier" and source[package.start_byte : package.end_byte] == b"http":
            continue  # `http.HandleFunc(...)` is net/http's own matcher's
        named = args.named_children
        method = verbs.get(name)
        if framework == "httprouter" and name in ("Handle", "Handler", "HandlerFunc") and len(named) >= 3 and (given := _go_http_method(named[0], source)):
            method = given
            named = named[1:]
        elif framework == "httprouter" and name in ("Handler", "HandlerFunc"):
            method = None  # `Handler(method, path, h)` needs the method first
        if framework == "chi" and name in ("Method", "MethodFunc") and len(named) >= 3 and (given := _go_http_method(named[0], source)):
            method = given
            named = named[1:]
        methods = [method] if method else []
        generic = framework in ("echo", "fiber") and name in ("Add", "Match") and len(named) >= 3
        if generic:
            methods = _go_http_methods(named[0], source)  # Add(method, path, h), Match([]string{..}, path, h), Fiber v3 Add([]string{..}, ..)
            named = named[1:]
        if not methods or not named or named[0].type not in _GO_STRING_LITERALS:
            continue
        # A route call needs a handler after its path. Without this guard,
        # Fiber's `ctx.Get("Authorization")` and similar one-argument request
        # methods are misreported as routes in files that import Fiber.
        if len(named) < 2:
            continue
        # `cache.Add("KEY", "VALUE", ttl)` has the shape of `Add(method, path, h)`; a route path starts with a slash
        if generic and not _go_string_literal_text(named[0], source).startswith("/"):
            continue
        path = _go_string_literal_text(named[0], source)
        if framework == "chi":
            prefix = _go_chi_route_prefix(n, source)
        elif framework == "httprouter":
            prefix = ""
        else:
            operand = func.child_by_field_name("operand")
            receiver = source[operand.start_byte : operand.end_byte].decode(errors="replace") if operand is not None and operand.type == "identifier" else None
            prefix = _resolve_group_prefix(group_prefixes, n, root, receiver) if receiver else ""
        full_path = f"{prefix.rstrip('/')}/{path.lstrip('/')}" if prefix else path
        handler_name = _go_handler_name(named, source, framework)
        for method in methods:
            entries.append(
                {
                    "method": method,
                    "path": full_path or "/",
                    "framework": framework,
                    "file": rel_path,
                    "line": n.start_point[0] + 1,
                    "handler": handler_name,
                    "unresolved": False,
                    "note": None,
                }
            )
    return entries


_GO_JSON_ESCAPE_RE = re.compile(r'\\(?:["\\bfnrt]|u(?![dD][89a-fA-F])[0-9a-fA-F]{4})')


def _extract_go_zero_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    """Routes of go-zero: the `rest.Route{Method: .., Path: .., Handler: ..}` literals a file passes to `AddRoute` /
    `AddRoutes` (goctl writes them to `routes.go` from the `.api` file), under the `rest.WithPrefix("/v1")` of that call."""
    def text(node: Node) -> str:
        return source[node.start_byte : node.end_byte].decode(errors="replace")

    def literal(node: Node) -> str | None:
        if node.type == "raw_string_literal":
            return text(node)[1:-1]
        if node.type != "interpreted_string_literal":
            return None
        # decoded only when every escape is one Go and JSON read alike (`\"`, `\\`, `\n`, `\u00e9`); with any other the value is not
        # read: Go's own (`\x41`, `\a`), and JSON's that Go rejects (`\/`, half of a surrogate pair)
        if "\\" in _GO_JSON_ESCAPE_RE.sub("", text(node)):
            return None
        return json.loads(text(node), strict=False)

    rest = None  # the name this file gives the `rest` package: an import can rename it
    for n in _walk_tree(root):
        path_node = n.child_by_field_name("path") if n.type == "import_spec" else None
        if path_node is not None and (literal(path_node) or "").endswith("/go-zero/rest"):
            name = n.child_by_field_name("name")
            rest = text(name) if name is not None else "rest"
    if rest is None:
        return []

    def rest_member(node: Node | None, package_field: str, name_field: str) -> str | None:
        package = node.child_by_field_name(package_field) if node is not None else None
        name = node.child_by_field_name(name_field) if node is not None else None
        return text(name) if package is not None and name is not None and text(package) == rest else None

    def registration(node: Node) -> Node | None:
        """The `AddRoute` / `AddRoutes` call the literal is an argument of, through `rest.WithMiddlewares(ms, routes...)`
        and, for a `rest.Route{..}` written out as an element, through its `[]rest.Route{..}`."""
        current = node.parent
        while current is not None and current.type in ("argument_list", "variadic_argument", "call_expression",
                                                       "literal_element", "literal_value", "composite_literal"):
            func = current.child_by_field_name("function") if current.type == "call_expression" else None
            if func is not None and func.type == "selector_expression":
                if text(func.child_by_field_name("field")) in ("AddRoute", "AddRoutes"):
                    return current
                if rest_member(func, "operand", "field") not in ("WithMiddleware", "WithMiddlewares"):
                    return None
            elif func is not None:
                return None
            current = current.parent
        return None

    entries: list[dict] = []
    for n in _walk_tree(root):
        type_node = n.child_by_field_name("type") if n.type == "composite_literal" else None
        body = n.child_by_field_name("body") if type_node is not None else None
        if body is None:
            continue
        if type_node.type == "slice_type" and rest_member(type_node.child_by_field_name("element"), "package", "name") == "Route":
            # `[]rest.Route{{..}, {..}}`; an element written `rest.Route{..}` is a literal of its own, met later in this walk
            routes = [c.named_children[0] for c in body.named_children
                      if c.type == "literal_element" and c.named_children and c.named_children[0].type == "literal_value"]
        elif rest_member(type_node, "package", "name") == "Route":
            routes = [body]
        else:
            continue
        call = registration(n)
        notes: list[str] = []
        prefix = ""
        if call is None:
            notes.append("not passed to AddRoute / AddRoutes where it is written: a rest.WithPrefix of that call is not read")
        else:
            for option in call.child_by_field_name("arguments").named_children:
                if option.type == "call_expression" and rest_member(option.child_by_field_name("function"), "operand", "field") == "WithPrefix":
                    args = option.child_by_field_name("arguments").named_children
                    group = literal(args[0]) if args else None
                    if group is None:
                        notes.append("the rest.WithPrefix argument is not a string literal")
                    else:
                        prefix = group
        for route in routes:
            fields = {}
            for keyed in route.named_children:
                key, value = keyed.child_by_field_name("key"), keyed.child_by_field_name("value")
                if keyed.type == "keyed_element" and key is not None and value is not None and value.named_children:
                    fields[text(key)] = value.named_children[0]
            path = literal(fields["Path"]) if "Path" in fields else None
            if path is None:
                continue  # a path that is not a string literal is not listed, as in the Gin reader
            method_node = fields.get("Method")
            method = None
            if method_node is not None and method_node.type == "selector_expression":
                method = _GO_HTTP_METHOD_CONSTANTS.get(text(method_node.child_by_field_name("field")))
            elif method_node is not None and literal(method_node):
                method = literal(method_node).upper()
            handler = fields.get("Handler")
            if handler is not None and handler.type == "call_expression":  # `user.LoginHandler(serverCtx)` returns the handler
                handler = handler.child_by_field_name("function")
            route_notes = notes if method is not None else [*notes, "the Method is not a net/http constant or a string literal"]
            if prefix:  # `WithPrefix` joins with Go's path.Join, which also drops a trailing slash
                path = "/" + "/".join(part for part in f"{prefix}/{path}".split("/") if part)
            entries.append(
                {
                    "method": method,
                    "path": path,
                    "framework": "go_zero",
                    "file": rel_path,
                    "line": route.start_point[0] + 1,
                    "handler": text(handler) if handler is not None and handler.type in ("identifier", "selector_expression") else "unknown",
                    "unresolved": bool(route_notes),
                    "note": "; ".join(route_notes) or None,
                }
            )
    return entries


_HUMA_VERBS = {
    "Get": "GET",
    "Post": "POST",
    "Put": "PUT",
    "Delete": "DELETE",
    "Patch": "PATCH",
    "Head": "HEAD",
    "Options": "OPTIONS",
}


def _extract_huma_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    """Routes of Huma (github.com/danielgtaylor/huma/v2): shorthand calls like `huma.Get(api, "/x", h)` and
    `huma.Register(api, huma.Operation{Method: ..., Path: ...}, h)` (including wrappers such as
    `mcp.WithTool(huma.Operation{...})`), composed with `huma.NewGroup(api, "/prefix")` bindings."""

    def text(node: Node) -> str:
        return source[node.start_byte : node.end_byte].decode(errors="replace")

    def literal(node: Node | None) -> str | None:
        if node is None or node.type not in _GO_STRING_LITERALS:
            return None
        return _go_string_literal_text(node, source)

    huma_alias = None
    for n in _walk_tree(root):
        if n.type != "import_spec":
            continue
        path_node = n.child_by_field_name("path")
        imp = literal(path_node)
        if imp is None:
            continue
        if re.fullmatch(r"github\.com/danielgtaylor/huma/v\d+", imp):
            name = n.child_by_field_name("name")
            huma_alias = text(name) if name is not None else "huma"
            break
    if huma_alias is None:
        return []

    def named(node: Node) -> list[Node]:
        return [child for child in node.named_children if child.type != "comment"]

    def is_huma_call(node: Node, func_names: set[str] | None = None) -> tuple[str, list[Node]] | None:
        if node.type != "call_expression":
            return None
        func = node.child_by_field_name("function")
        if func is None or func.type != "selector_expression":
            return None
        operand = func.child_by_field_name("operand")
        field = func.child_by_field_name("field")
        args = node.child_by_field_name("arguments")
        if operand is None or field is None or args is None:
            return None
        if text(operand) != huma_alias:
            return None
        fname = text(field)
        if func_names is not None and fname not in func_names:
            return None
        return fname, named(args)

    def handler_name(node: Node | None) -> str:
        if node is None:
            return "unknown"
        if node.type in ("identifier", "selector_expression"):
            return text(node)
        if node.type == "func_literal":
            return "<inline handler>"
        return "unknown"

    def find_operation_literal(node: Node) -> Node | None:
        """Find a `huma.Operation{...}` composite literal inside an argument expression."""
        if node.type == "composite_literal":
            type_node = node.child_by_field_name("type")
            if type_node is not None and text(type_node) == f"{huma_alias}.Operation":
                return node
        for child in node.named_children:
            if child.type in ("composite_literal", "unary_expression", "parenthesized_expression", "call_expression", "argument_list"):
                found = find_operation_literal(child)
                if found is not None:
                    return found
        return None

    # Group bindings follow Go's lexical scope and source order. A declaration is visible inside its own
    # block; an assignment made in a nested block may or may not have run, so what it sets is unresolved.
    declarations: dict[str, list[dict]] = {}

    def enclosing(node: Node) -> list[int]:
        ids = []
        current = node.parent
        while current is not None:
            if current.type == "block" or current.type in _GO_FUNCTION_SCOPE_TYPES:
                ids.append(current.id)
            current = current.parent
        ids.append(root.id)
        return ids

    def visible(name: str, node: Node) -> dict | None:
        scopes = enclosing(node)
        for decl in reversed(declarations.get(name, [])):
            if decl["end"] <= node.start_byte and decl["block"] in scopes:
                return decl
        return None

    def prefixes(node: Node) -> list[tuple[str, bool]]:
        """The (prefix, unresolved) pairs an API expression registers under. A group made with several
        prefixes registers every operation once per prefix."""
        if node.type == "identifier":
            decl = visible(text(node), node)
            if decl is None:
                return [("", False)]
            value = decl["value"]
            scopes = enclosing(node)
            for start, block, assigned in decl["assigned"]:
                if start > node.start_byte:
                    break
                value = assigned if block in scopes else [(p, True) for p, _ in assigned]
            return value
        call = is_huma_call(node, {"NewGroup"})
        if call is None or not call[1]:
            return [("", False)]
        args = call[1]
        parents = prefixes(args[0])
        own = [literal(arg) for arg in args[1:]]
        if not own:
            return parents
        return [(base + (part or ""), unknown or part is None) for base, unknown in parents for part in own]

    statements = ("short_var_declaration", "var_spec", "assignment_statement", "parameter_declaration")
    for n in sorted((n for n in _walk_tree(root) if n.type in statements), key=lambda n: n.start_byte):
        if n.type == "parameter_declaration":
            function = n.parent
            while function is not None and function.type not in _GO_FUNCTION_SCOPE_TYPES:
                function = function.parent
            if function is None:
                continue
            for name in n.children_by_field_name("name"):
                declarations.setdefault(text(name), []).append(
                    {"end": n.end_byte, "block": function.id, "value": [("", False)], "assigned": []}
                )
            continue
        if n.type == "var_spec":
            names = n.children_by_field_name("name")
            right = n.child_by_field_name("value")
        else:
            left = n.child_by_field_name("left")
            names = named(left) if left is not None else []
            right = n.child_by_field_name("right")
        exprs = named(right) if right is not None else []
        values = [prefixes(e) for e in exprs] if len(exprs) == len(names) else [[("", False)]] * len(names)
        for name, value in zip(names, values):
            if name.type != "identifier":
                continue
            if n.type == "assignment_statement":
                decl = visible(text(name), name)
                if decl is not None:
                    decl["assigned"].append((n.end_byte, enclosing(n)[0], value))
            else:
                declarations.setdefault(text(name), []).append(
                    {"end": n.end_byte, "block": enclosing(n)[0], "value": value, "assigned": []}
                )

    def is_wrapped(op_node: Node, argument: Node) -> bool:
        """Whether a call other than Huma's own `mcp.WithTool` could have changed the operation."""
        current = op_node
        while current.id != argument.id and current.parent is not None:
            current = current.parent
            if current.type == "call_expression":
                func = current.child_by_field_name("function")
                if func is None or not text(func).endswith(".WithTool"):
                    return True
        return False

    entries: list[dict] = []
    for n in _walk_tree(root):
        call = is_huma_call(n)
        if call is None:
            continue
        fname, args = call
        if fname in _HUMA_VERBS and len(args) >= 3:
            path = literal(args[1])
            if path is None:
                continue
            for prefix, prefix_unresolved in prefixes(args[0]):
                notes = ["group prefix is not a string literal"] if prefix_unresolved else []
                entries.append(
                    {
                        "method": _HUMA_VERBS[fname],
                        "path": prefix + path,
                        "framework": "huma",
                        "file": rel_path,
                        "line": n.start_point[0] + 1,
                        "handler": handler_name(args[2]),
                        "unresolved": bool(notes),
                        "note": "; ".join(notes) or None,
                    }
                )
        elif fname == "Register" and len(args) >= 3:
            op_node = find_operation_literal(args[1])
            if op_node is None:
                continue
            body = op_node.child_by_field_name("body")
            if body is None:
                continue
            fields: dict[str, Node] = {}
            for keyed in body.named_children:
                if keyed.type != "keyed_element":
                    continue
                key = keyed.child_by_field_name("key")
                value = keyed.child_by_field_name("value")
                if key is not None and value is not None and named(value):
                    fields[text(key)] = named(value)[0]
            path = literal(fields.get("Path"))
            if path is None:
                continue
            method_node = fields.get("Method")
            method: str | None = None
            if method_node is not None:
                method = _go_http_method(method_node, source)
                if method is None:
                    lit = literal(method_node)
                    if lit:
                        method = lit.upper()
            for prefix, prefix_unresolved in prefixes(args[0]):
                notes: list[str] = []
                if prefix_unresolved:
                    notes.append("group prefix is not a string literal")
                if method is None:
                    notes.append("the Method is not a net/http constant or a string literal")
                if is_wrapped(op_node, args[1]):
                    notes.append("a wrapper function may change the operation")
                entries.append(
                    {
                        "method": method,
                        "path": prefix + path,
                        "framework": "huma",
                        "file": rel_path,
                        "line": n.start_point[0] + 1,
                        "handler": handler_name(args[2]),
                        "unresolved": bool(notes),
                        "note": "; ".join(notes) or None,
                    }
                )
                security = fields.get("Security")
                if security is not None:
                    schemes = security.child_by_field_name("body")
                    entries[-1]["auth"] = {"evidence": ["Operation.Security"], "source": "Huma operation security",
                                           "required": bool(schemes is not None and schemes.named_children)}
    return entries


def _extract_gin_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries: list[dict] = []
    group_prefixes = _gin_group_prefix_bindings(root, source)

    for n in _walk_tree(root):
        if n.type == "call_expression":
            func = n.child_by_field_name("function")
            if func is not None and func.type == "selector_expression":
                field = func.child_by_field_name("field")
                if field is not None:
                    field_name = source[field.start_byte : field.end_byte].decode(errors="replace")
                    if field_name in _GIN_VERB_METHODS or field_name in ("Any", "Handle"):
                        args = n.child_by_field_name("arguments")
                        if args is not None:
                            named = args.named_children
                            method = "ANY" if field_name == "Any" else field_name
                            if field_name == "Handle":  # Handle("GET", "/p", h): the method comes first
                                if len(named) < 2 or named[0].type != "interpreted_string_literal":
                                    continue
                                method = _go_string_literal_text(named[0], source).upper()
                                named = named[1:]
                            if named and named[0].type in _GO_STRING_LITERALS:
                                path = _go_string_literal_text(named[0], source)
                                handler = _go_handler_name(named, source)
                                operand = func.child_by_field_name("operand")
                                receiver_name = (
                                    source[operand.start_byte : operand.end_byte].decode(errors="replace")
                                    if operand is not None and operand.type == "identifier"
                                    else None
                                )
                                prefix = (
                                    _resolve_group_prefix(group_prefixes, n, root, receiver_name)
                                    if receiver_name
                                    else ""
                                )
                                full_path = f"{prefix.rstrip('/')}/{path.lstrip('/')}" if prefix else path
                                entries.append(
                                    {
                                        "method": method,
                                        "path": full_path,
                                        "framework": "gin",
                                        "file": rel_path,
                                        "line": n.start_point[0] + 1,
                                        "handler": handler,
                                        "unresolved": False,
                                        "note": None,
                                    }
                                )
    return entries


_GIN_ROUTER_TYPES = ("RouterGroup", "IRoutes", "IRouter", "Engine")


def _gin_registration_functions(root: Node, source: bytes) -> dict[str, dict]:
    """name -> {"param": parameter name, "start": line, "end": line} for functions that take a gin router group as a
    parameter (`func ArticlesRegister(router *gin.RouterGroup)`): the routes registered on that parameter are relative
    to whatever group the caller passes in."""
    funcs: dict[str, dict] = {}
    for n in _walk_tree(root):
        if n.type != "function_declaration":
            continue
        name_node = n.child_by_field_name("name")
        params = n.child_by_field_name("parameters")
        if name_node is None or params is None:
            continue
        for decl in params.named_children:
            if decl.type != "parameter_declaration":
                continue
            type_node = decl.child_by_field_name("type")
            type_text = source[type_node.start_byte : type_node.end_byte].decode(errors="replace") if type_node is not None else ""
            if "gin." in type_text and any(t in type_text for t in _GIN_ROUTER_TYPES):
                ident = next((c for c in decl.named_children if c.type == "identifier"), None)
                if ident is not None:
                    funcs[source[name_node.start_byte : name_node.end_byte].decode(errors="replace")] = {
                        "param": source[ident.start_byte : ident.end_byte].decode(errors="replace"),
                        "start": n.start_point[0] + 1, "end": n.end_point[0] + 1,
                    }
                    break
    return funcs


def _gin_group_argument(node: Node, source: bytes, root: Node, bindings: dict, caller: str | None, caller_param: str | None):
    """Evaluate the router-group argument of a call to a registration function: (base, prefix) where base is "" or
    ("param", caller function) when the group derives from the caller's own router parameter, and prefix is the literal
    URL prefix added on top. None when the expression is not understood."""
    if node.type == "identifier":
        name = source[node.start_byte : node.end_byte].decode(errors="replace")
        if caller_param and name == caller_param:
            return (("param", caller), "")
        return ("", _resolve_group_prefix(bindings, node, root, name))
    if node.type == "call_expression":
        func = node.child_by_field_name("function")
        args = node.child_by_field_name("arguments")
        if func is None or func.type != "selector_expression" or args is None:
            return None
        field = func.child_by_field_name("field")
        operand = func.child_by_field_name("operand")
        if field is None or operand is None or source[field.start_byte : field.end_byte].decode(errors="replace") != "Group":
            return None
        named = args.named_children
        if not named or named[0].type not in _GO_STRING_LITERALS:
            return None
        inner = _gin_group_argument(operand, source, root, bindings, caller, caller_param)
        if inner is None:
            return None
        return (inner[0], f"{inner[1].rstrip('/')}/{_go_string_literal_text(named[0], source).strip('/')}")
    return None


def _collect_gin_call_sites(root: Node, source: bytes, rel_path: str, funcs_here: dict[str, dict], bindings: dict) -> list[dict]:
    """Calls `Fn(group)` / `pkg.Fn(group)` with a group argument we can evaluate; Fn is matched by name later."""
    sites: list[dict] = []
    for n in _walk_tree(root):
        if n.type != "call_expression":
            continue
        func = n.child_by_field_name("function")
        args = n.child_by_field_name("arguments")
        if func is None or args is None or not args.named_children:
            continue
        if func.type == "identifier":
            callee = source[func.start_byte : func.end_byte].decode(errors="replace")
        elif func.type == "selector_expression" and func.child_by_field_name("field") is not None:
            field = func.child_by_field_name("field")
            callee = source[field.start_byte : field.end_byte].decode(errors="replace")
        else:
            continue
        caller, caller_param = None, None
        cursor = n.parent
        while cursor is not None:
            if cursor.type == "function_declaration":
                name_node = cursor.child_by_field_name("name")
                caller = source[name_node.start_byte : name_node.end_byte].decode(errors="replace") if name_node is not None else None
                caller_param = funcs_here.get(caller or "", {}).get("param")
                break
            cursor = cursor.parent
        value = _gin_group_argument(args.named_children[0], source, root, bindings, caller, caller_param)
        if value is not None:
            sites.append({"callee": callee, "file": rel_path, "caller": caller, "value": value})
    return sites


def _gin_registration_prefixes(go_files: list[tuple[str, Node, bytes]]) -> dict[str, list[tuple[int, int, list[str]]]]:
    """file -> [(first line, last line, URL prefixes)] for registration functions that are called with a group, composed
    through callers (and across files). A function name declared more than once in the repository is not resolved."""
    per_file_funcs = {rel: _gin_registration_functions(root, src) for rel, root, src in go_files}
    owners: dict[str, list[str]] = {}
    for rel, funcs in per_file_funcs.items():
        for name in funcs:
            owners.setdefault(name, []).append(rel)
    sites: list[dict] = []
    for rel, root, src in go_files:
        sites.extend(_collect_gin_call_sites(root, src, rel, per_file_funcs[rel], _gin_group_prefix_bindings(root, src)))
    by_callee: dict[tuple[str, str], list[dict]] = {}
    for site in sites:
        files = owners.get(site["callee"], [])
        if len(files) == 1:
            by_callee.setdefault((files[0], site["callee"]), []).append(site)

    def effective(key: tuple[str, str], depth: int = 0) -> list[str] | None:
        calls = by_callee.get(key)
        if not calls or depth > 6:
            return None
        out: list[str] = []
        for site in calls:
            base, prefix = site["value"]
            if base == "":
                candidates = [prefix]
            else:
                caller_key = (site["file"], base[1])
                parents = effective(caller_key, depth + 1)
                if parents is None:
                    continue  # the caller is itself never called with a group we can see
                candidates = [f"{p.rstrip('/')}/{prefix.strip('/')}" if prefix.strip("/") else p for p in parents]
            for candidate in candidates:
                if candidate not in out:
                    out.append(candidate)
        return out or None

    result: dict[str, list[tuple[int, int, list[str]]]] = {}
    for rel, funcs in per_file_funcs.items():
        for name, info in funcs.items():
            prefixes = effective((rel, name))
            if prefixes:
                result.setdefault(rel, []).append((info["start"], info["end"], prefixes))
    return result


def _apply_gin_registration_prefixes(entries: list[dict], ranges: list[tuple[int, int, list[str]]]) -> list[dict]:
    out: list[dict] = []
    for e in entries:
        for start, end, prefixes in ranges:
            if start <= e["line"] <= end:
                for prefix in prefixes:
                    joined = f"{prefix.rstrip('/')}/{e['path'].lstrip('/')}" if e["path"] else (prefix or "/")
                    out.append({**e, "path": joined})
                break
        else:
            out.append(e)
    return out


def _rust_string_literal_text(node: Node, source: bytes) -> str:
    content = next((c for c in node.children if c.type == "string_content"), None)
    if content is None:
        return ""
    return source[content.start_byte : content.end_byte].decode(errors="replace")


def _collect_axum_combinators(node: Node, source: bytes) -> list[tuple[str, str]]:
    results: list[tuple[str, str]] = []

    def walk(n: Node) -> None:
        if n.type != "call_expression":
            return
        func = n.child_by_field_name("function")
        if func is None:
            return
        if func.type == "identifier":
            name = source[func.start_byte : func.end_byte].decode(errors="replace")
            if name in _RUST_COMBINATOR_METHODS or name == "any":
                args = n.child_by_field_name("arguments")
                handler = "unknown"
                if args is not None:
                    named = args.named_children
                    if named and named[0].type in ("identifier", "scoped_identifier"):
                        handler = source[named[0].start_byte : named[0].end_byte].decode(errors="replace")
                method = "ANY" if name == "any" else name.upper()
                results.append((method, handler))
        elif func.type == "field_expression":
            value = func.child_by_field_name("value")
            if value is not None:
                walk(value)
            field = func.child_by_field_name("field")
            if field is not None:
                field_name = source[field.start_byte : field.end_byte].decode(errors="replace")
                if field_name in _RUST_COMBINATOR_METHODS or field_name == "any":
                    args = n.child_by_field_name("arguments")
                    handler = "unknown"
                    if args is not None:
                        named = args.named_children
                        if named and named[0].type in ("identifier", "scoped_identifier"):
                            handler = source[named[0].start_byte : named[0].end_byte].decode(errors="replace")
                    method = "ANY" if field_name == "any" else field_name.upper()
                    results.append((method, handler))

    walk(node)
    return results


_SINATRA_VERBS = {"get", "post", "put", "delete", "patch", "head", "options", "link", "unlink"}


def _sinatra_string(node: Node | None, source: bytes) -> tuple[str | None, bool]:
    """(text, dynamic) of a Ruby string argument; (None, False) when the argument is not a string at all."""
    if node is None or node.type != "string":
        return None, False
    if any(c.type == "interpolation" for c in node.children):
        return None, True
    return "".join(source[c.start_byte : c.end_byte].decode(errors="replace") for c in node.children if c.type == "string_content"), False


def _extract_sinatra_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    """Sinatra routes: `get '/users/:id' do ... end`, `post("/x") { }` and `route :get, :post, '/x' do`, with the
    `namespace '/api' do ... end` blocks (sinatra-contrib) around them composed into the path."""
    entries: list[dict] = []
    for node in _walk_tree(root):
        if node.type != "call":
            continue
        name_node = node.child_by_field_name("method") or next((c for c in node.children if c.type == "identifier"), None)
        if name_node is None or node.child_by_field_name("receiver") is not None:
            continue
        name = source[name_node.start_byte : name_node.end_byte].decode(errors="replace")
        args_node = node.child_by_field_name("arguments") or next((c for c in node.children if c.type == "argument_list"), None)
        if args_node is None or not any(c.type in ("do_block", "block") for c in node.children):
            continue
        args = args_node.named_children
        methods: list[str]
        if name in _SINATRA_VERBS:
            methods = [name.upper()]
        elif name == "route":
            methods = [source[a.start_byte + 1 : a.end_byte].decode(errors="replace").upper() for a in args if a.type == "simple_symbol"]
            if not methods:
                continue
        else:
            continue
        path_node = next((a for a in args if a.type == "string"), None)
        path, dynamic = _sinatra_string(path_node, source)
        if path is None and not dynamic:
            continue  # a regular expression or a constant: not a literal route
        prefix = ""
        ancestor = node.parent
        while ancestor is not None:
            if ancestor.type == "call":
                anc_name = ancestor.child_by_field_name("method") or next((c for c in ancestor.children if c.type == "identifier"), None)
                if anc_name is not None and source[anc_name.start_byte : anc_name.end_byte].decode(errors="replace") == "namespace":
                    anc_args = ancestor.child_by_field_name("arguments") or next((c for c in ancestor.children if c.type == "argument_list"), None)
                    anc_path, _ = _sinatra_string(next((a for a in (anc_args.named_children if anc_args else []) if a.type == "string"), None), source)
                    prefix = "/" + (anc_path or "").strip("/") + prefix if anc_path else prefix
            ancestor = ancestor.parent
        for method in methods:
            full = (prefix + "/" + (path or "").lstrip("/")).rstrip("/") if prefix else (path or "")
            entries.append(
                {
                    "method": method,
                    "path": full or "/",
                    "framework": "sinatra",
                    "file": rel_path,
                    "line": node.start_point[0] + 1,
                    "handler": "block",
                    "unresolved": dynamic,
                    "note": "path is built at run time" if dynamic else None,
                }
            )
    return entries


_GRAPE_NESTERS = {"namespace", "resource", "resources", "group", "segment", "route_param"}


def _grape_name(call: Node, source: bytes) -> str:
    name = call.child_by_field_name("method") or next((c for c in call.children if c.type == "identifier"), None)
    return source[name.start_byte : name.end_byte].decode(errors="replace") if name is not None else ""


def _grape_first_argument(call: Node, source: bytes) -> str | None:
    """First argument of a Grape DSL call as a path segment: `:users` / `'users'` / `"/users"` -> `users`."""
    args = call.child_by_field_name("arguments") or next((c for c in call.children if c.type == "argument_list"), None)
    first = args.named_children[0] if args is not None and args.named_children else None
    if first is None:
        return None
    if first.type == "simple_symbol":
        return source[first.start_byte + 1 : first.end_byte].decode(errors="replace")
    text, _dynamic = _sinatra_string(first, source)
    return text.strip("/") if text is not None else None


def _extract_grape_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    """Grape APIs: `get ':id' do ... end` (and post, put, delete, patch, head, options), inside the `resource :users`,
    `namespace :x`, `group`, `segment` and `route_param :id` blocks around them, with a class-level `prefix :api` and
    `version 'v1', using: :path` in front. Mounting one API class in another is not followed."""
    entries: list[dict] = []
    class_prefix: dict[int, list[str]] = {}
    for call in _walk_tree(root):
        if call.type == "call" and call.child_by_field_name("receiver") is None and _grape_name(call, source) in ("prefix", "version"):
            segment = _grape_first_argument(call, source)
            using_path = "using: :path" in source[call.start_byte : call.end_byte].decode(errors="replace") or _grape_name(call, source) == "prefix"
            klass = call.parent
            while klass is not None and klass.type != "class":
                klass = klass.parent
            if segment and using_path and klass is not None:
                class_prefix.setdefault(klass.id, []).append(segment)
    for call in _walk_tree(root):
        if call.type != "call" or call.child_by_field_name("receiver") is not None:
            continue
        name = _grape_name(call, source)
        if name not in _SINATRA_VERBS or not any(c.type in ("do_block", "block") for c in call.children):
            continue
        segments: list[str] = []
        ancestor = call.parent
        klass_id = None
        while ancestor is not None:
            if ancestor.type == "call" and _grape_name(ancestor, source) in _GRAPE_NESTERS:
                part = _grape_first_argument(ancestor, source)
                if part:
                    segments.insert(0, (":" + part) if _grape_name(ancestor, source) == "route_param" else part)
            if ancestor.type == "class" and klass_id is None:
                klass_id = ancestor.id
            ancestor = ancestor.parent
        leaf = _grape_first_argument(call, source)
        parts = [*class_prefix.get(klass_id, []), *segments, *([leaf] if leaf else [])]
        entries.append(
            {
                "method": name.upper(),
                "path": "/" + "/".join(p.strip("/") for p in parts if p.strip("/")),
                "framework": "grape",
                "file": rel_path,
                "line": call.start_point[0] + 1,
                "handler": "block",
                "unresolved": False,
                "note": None,
            }
        )
    return entries


_ROCKET_ATTRIBUTE_ROUTE = re.compile(
    r'#\[\s*(get|post|put|delete|patch|head|options)\s*\(\s*"([^"]*)"[^\]]*\](?:\s|//[^\n]*\n|/\*(?:[^*]|\*(?!/))*\*/|#\[[^\]]*\])*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+(\w+)',
    re.S,
)
_ROCKET_ROUTE_ATTRIBUTE = re.compile(
    r'#\[\s*route\s*\(\s*([A-Z]+)\s*,\s*uri\s*=\s*"([^"]*)"[^\]]*\](?:\s|//[^\n]*\n|/\*(?:[^*]|\*(?!/))*\*/|#\[[^\]]*\])*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+(\w+)',
    re.S,
)
_ROCKET_MOUNT = re.compile(r'\.mount\(\s*"([^"]*)"\s*,\s*routes!\[([^\]]*)\]', re.S)


def _rocket_collect_mounts(text: str) -> list[tuple[str, str | None, str]]:
    """(prefix, module the handler is written under or None, handler) for every `.mount("/p", routes![m::h, h2])`."""
    found: list[tuple[str, str | None, str]] = []
    for prefix, handlers in _ROCKET_MOUNT.findall(text):
        for item in (h.strip() for h in handlers.split(",")):
            if not item:
                continue
            segments = item.split("::")
            module = segments[-2] if len(segments) > 1 and segments[-2] not in ("self", "super", "crate") else None
            found.append((prefix, module, segments[-1]))
    return found


def _extract_rocket_routes(
    source: bytes, rel_path: str, repo_mounts: list[tuple[str, str | None, str]] | None = None
) -> list[dict]:
    """Rocket routes are attribute macros on functions (`#[get("/users/<id>")]`, `#[route(GET, uri = "/x")]`) mounted with
    `.mount("/api", routes![a, b])`, usually in a different file from the handlers (`routes![users::login]`). A handler
    takes the prefix of a mount that names it: one written with its module (`users::login`) matches the file or folder
    of that name, an unqualified one matches only a mount in the same file. A handler mounted at several prefixes is
    listed at each; one no mount names is listed with a note that its mount prefix is unknown."""
    text = source.decode(errors="replace")
    stem = Path(rel_path).stem
    module = Path(rel_path).parent.name if stem in ("mod", "lib", "main") else stem
    local = _rocket_collect_mounts(text)
    entries: list[dict] = []
    matches = [(m.group(1).upper(), m.group(2), m.group(3), m.start()) for m in _ROCKET_ATTRIBUTE_ROUTE.finditer(text)]
    matches += [(m.group(1), m.group(2), m.group(3), m.start()) for m in _ROCKET_ROUTE_ATTRIBUTE.finditer(text)]
    for method, raw_path, handler, start in sorted(matches, key=lambda item: item[3]):
        path = raw_path.split("?", 1)[0] or "/"  # `/articles?<params..>`: the query part is not the path
        prefixes: list[str] = []
        for prefix, mount_module, name in [*local, *(repo_mounts or [])]:
            if name == handler and (mount_module is None or mount_module == module) and prefix not in prefixes:
                if mount_module is None and (prefix, None, name) not in local:
                    continue
                prefixes.append(prefix)
        for prefix in prefixes or [None]:
            joined = ((prefix.rstrip("/") + "/" + path.lstrip("/")).rstrip("/") or "/") if prefix is not None else path
            entries.append(
                {
                    "method": method,
                    "path": joined,
                    "framework": "rocket",
                    "file": rel_path,
                    "line": text.count("\n", 0, start) + 1,
                    "handler": handler,
                    "unresolved": False,
                    "note": None if prefix is not None else "no mount of this handler found",
                }
            )
    return entries


_WARP_VERB = re.compile(r"warp::(get|post|put|delete|patch|head|options)\s*\(\s*\)")
_WARP_PATH_CALL = re.compile(r'warp::path\s*\(\s*"([^"]*)"\s*\)')
_WARP_PATH_MACRO = re.compile(r"warp::path!\s*\(([^)]*)\)")
_WARP_PARAM = re.compile(r"warp::path::param\b")
_WARP_HANDLER = re.compile(r"\.(?:and_then|then)\(\s*(?:[\w:]*::)?(\w+)\s*\)")


def _warp_skip_string(text: str, start: int) -> int:
    """Index just past the Rust string literal that opens at `start` (a `"`)."""
    i = start + 1
    while i < len(text) and text[i] != '"':
        i += 2 if text[i] == "\\" else 1
    return i + 1


def _warp_close(text: str, open_index: int) -> int:
    """Index just past the bracket that closes the one at `open_index` (strings skipped)."""
    depth = 0
    i = open_index
    while i < len(text):
        if text[i] == '"':
            i = _warp_skip_string(text, i)
            continue
        if text[i] in "([{":
            depth += 1
        elif text[i] in ")]}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


def _warp_split_alternatives(text: str) -> list[str]:
    """`head.or(a).or(b).and(tail)` -> [head.and(tail), a.and(tail), b.and(tail)], alternatives split in turn (the
    combinators after the last `.or(...)` apply to every alternative)."""
    head_end: int | None = None
    alternatives: list[str] = []
    last_end = 0
    depth = 0
    i = 0
    while i < len(text):
        if text[i] == '"':
            i = _warp_skip_string(text, i)
            continue
        if depth == 0 and text.startswith(".or(", i):
            if head_end is None:
                head_end = i
            end = _warp_close(text, i + 3)
            alternatives.append(text[i + 4 : end - 1])
            last_end = end
            i = end
            continue
        if text[i] in "([{":
            depth += 1
        elif text[i] in ")]}":
            depth -= 1
        i += 1
    if head_end is None:
        return [text]
    tail = text[last_end:]
    pieces: list[str] = []
    for alternative in [text[:head_end], *alternatives]:
        pieces.extend(_warp_split_alternatives(alternative + tail) if ".or(" in alternative else [alternative + tail])
    return pieces


def _warp_statements(text: str) -> list[tuple[int, str]]:
    """(offset, initializer text) of every `let name = ...;` whose initializer mentions `warp::`; the end is the first `;`
    outside any bracket or string, so closures with their own blocks and semicolons stay whole."""
    found: list[tuple[int, str]] = []
    consumed = 0
    for match in re.finditer(r"\blet\s+(?:mut\s+)?\w+\s*(?::[^=;{}]+)?=\s*", text):
        if match.start() < consumed:
            continue
        i = match.end()
        depth = 0
        while i < len(text):
            if text[i] == '"':
                i = _warp_skip_string(text, i)
                continue
            if text[i] in "([{":
                depth += 1
            elif text[i] in ")]}":
                depth -= 1
            elif text[i] == ";" and depth == 0:
                break
            i += 1
        expression = text[match.end() : i]
        consumed = i
        if "warp::" in expression:
            found.append((match.end(), expression))
    return found


def _extract_warp_routes(source: bytes, rel_path: str) -> list[dict]:
    """warp filters: each `let name = warp::path("users").and(warp::get())...;` chain (and each of its `.or(...)`
    alternatives) is one route: the `warp::path("a")` / `warp::path!("a" / "b" / u32)` segments in order (a non-literal
    segment or `path::param` is `{param}`), the `warp::get()` ... verb (any method when none is named), and the
    `and_then(handler)` name. A filter composed only of other named filters is not followed."""
    text = source.decode(errors="replace")
    entries: list[dict] = []
    for statement_start, body in _warp_statements(text):
        for piece in _warp_split_alternatives(body):
            events: list[tuple[int, str]] = []
            for m in _WARP_PATH_CALL.finditer(piece):
                events.append((m.start(), m.group(1)))
            for m in _WARP_PATH_MACRO.finditer(piece):
                for part in (p.strip() for p in m.group(1).split("/")):
                    if part:
                        events.append((m.start(), part.strip('"') if part.startswith('"') else "{param}"))
            for m in _WARP_PARAM.finditer(piece):
                events.append((m.start(), "{param}"))
            verb = _WARP_VERB.search(piece)
            if not events and verb is None:
                continue
            if not events and "path::end" not in piece:
                continue
            segments = [seg.strip("/") for _pos, seg in sorted(events, key=lambda item: item[0]) if seg.strip("/") or seg == ""]
            handler = _WARP_HANDLER.search(piece)
            entries.append(
                {
                    "method": verb.group(1).upper() if verb else "ANY",
                    "path": "/" + "/".join(s for s in segments if s),
                    "framework": "warp",
                    "file": rel_path,
                    "line": text.count("\n", 0, statement_start) + 1,
                    "handler": handler.group(1) if handler else "closure",
                    "unresolved": False,
                    "note": "read from the text of one filter chain; filters combined elsewhere are not followed",
                }
            )
    return entries


def _extract_axum_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries: list[dict] = []

    for n in _walk_tree(root):
        if n.type == "call_expression":
            func = n.child_by_field_name("function")
            if func is not None and func.type == "field_expression":
                field = func.child_by_field_name("field")
                if field is not None:
                    field_name = source[field.start_byte : field.end_byte].decode(errors="replace")
                    if field_name == "route":
                        args = n.child_by_field_name("arguments")
                        if args is not None:
                            named = args.named_children
                            if len(named) >= 2 and named[0].type == "string_literal":
                                path = _rust_string_literal_text(named[0], source)
                                line = n.start_point[0] + 1
                                for method, handler in _collect_axum_combinators(
                                    named[1], source
                                ):
                                    entries.append(
                                        {
                                            "method": method,
                                            "path": path,
                                            "framework": "axum",
                                            "file": rel_path,
                                            "line": line,
                                            "handler": handler,
                                            "unresolved": False,
                                            "note": None,
                                        }
                                    )
                    elif field_name == "nest":
                        args = n.child_by_field_name("arguments")
                        if args is not None:
                            named = args.named_children
                            if named and named[0].type == "string_literal":
                                path = _rust_string_literal_text(named[0], source)
                                entries.append(
                                    {
                                        "method": None,
                                        "path": path,
                                        "framework": "axum",
                                        "file": rel_path,
                                        "line": n.start_point[0] + 1,
                                        "handler": "nest(...)",
                                        "unresolved": True,
                                        "note": None,
                                    }
                                )
    return entries


_ACTIX_ATTRIBUTE_ROUTE = re.compile(
    r'#\[\s*(get|post|put|delete|patch|head)\s*\(\s*"([^"]*)"[^\]]*\]\s*(?:#\[[^\]]*\]\s*)*(?:pub(?:\([^)]*\))?\s+)?async\s+fn\s+(\w+)'
)
_ACTIX_METHODS = {"get", "post", "put", "delete", "patch", "head"}


def _actix_text(node: Node, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode(errors="replace")


def _actix_unroll(node: Node, source: bytes) -> tuple[Node | None, list[tuple[str, Node]]]:
    """Split ``base.a(x).b(y)`` into (base, [("a", args), ("b", args)])."""
    calls: list[tuple[str, Node]] = []
    cur = node
    while cur is not None and cur.type == "call_expression":
        func = cur.child_by_field_name("function")
        args = cur.child_by_field_name("arguments")
        if func is not None and func.type == "field_expression" and args is not None:
            field = func.child_by_field_name("field")
            if field is None:
                return None, []
            calls.append((_actix_text(field, source), args))
            cur = func.child_by_field_name("value")
        else:
            break
    calls.reverse()
    return cur, calls


def _actix_callee(node: Node, source: bytes) -> str:
    """``web::scope(..)`` -> ``scope``; plain ``get()`` -> ``get``."""
    func = node.child_by_field_name("function") if node.type == "call_expression" else None
    if func is None:
        return ""
    return _actix_text(func, source).split("::")[-1].strip()


def _actix_route_method(node: Node, source: bytes) -> tuple[str | None, str]:
    """Evaluate ``get().to(handler)`` / ``web::post().to(h)``."""
    base, calls = _actix_unroll(node, source)
    if base is None or base.type != "call_expression":
        return None, "unknown"
    name = _actix_callee(base, source)
    method = name.upper() if name in _ACTIX_METHODS else None
    handler = "unknown"
    for field, args in calls:
        if field in ("to", "to_async", "to_async_local") and args.named_children:
            handler = _actix_text(args.named_children[0], source)
    return method, handler


def _actix_guard_methods(calls: list[tuple[str, Node]], source: bytes) -> list[str]:
    """HTTP methods named by `.guard(guard::Get())` / `guard::Any(guard::Get()).or(guard::Post())` on a resource."""
    methods: list[str] = []
    for field, args in calls:
        if field == "guard" and "Not(" not in _actix_text(args, source):  # `guard::Not(guard::Get())` is everything but GET
            for found in re.findall(r"\b(Get|Post|Put|Delete|Patch|Head|Options)\s*\(\s*\)", _actix_text(args, source)):
                if found.upper() not in methods:
                    methods.append(found.upper())
    return methods


def _actix_join(prefix: str, path: str) -> str:
    joined = (prefix.rstrip("/") + "/" + path.lstrip("/")) if path else prefix
    return joined or "/"


def _extract_actix_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries: list[dict] = []
    covered: list[tuple[int, int]] = []

    def emit(method: str | None, path: str, handler: str, node: Node) -> None:
        entries.append(
            {
                "method": method,
                "path": path,
                "framework": "actix",
                "file": rel_path,
                "line": node.start_point[0] + 1,
                "handler": handler,
                "unresolved": method is None,
                "note": None,
            }
        )

    service_prefixes: dict[str, list[str]] = {}  # handler fn name -> prefixes it is registered under (known chains only)
    app_variables = set(re.findall(r"\blet\s+(?:mut\s+)?(\w+)\s*(?::[^=]+)?=\s*(?:actix_web::)?App::new\s*\(", source.decode(errors="replace")))

    def evaluate(node: Node, prefix: str, depth: int = 0, known: bool | None = None) -> None:
        if depth > 20:
            return
        base, calls = _actix_unroll(node, source)
        if base is None:
            return
        if known is None:
            # a chain rooted at a call (`App::new()`, `web::scope(..)`) has a known prefix; one rooted at a variable
            # (`cfg` in a `configure` function) may sit under any scope
            known = base.type == "call_expression" or (
                base.type == "identifier" and _actix_text(base, source) in app_variables  # `let app = App::new(); app.service(..)`
            )
        resource: str | None = None
        if base.type == "call_expression":
            name = _actix_callee(base, source)
            bargs = base.child_by_field_name("arguments")
            first = bargs.named_children[0] if bargs and bargs.named_children else None
            lit = (
                _rust_string_literal_text(first, source)
                if first is not None and first.type == "string_literal"
                else None
            )
            if name == "scope" and lit is not None:
                prefix = _actix_join(prefix, lit)
            elif name == "resource" and lit is not None:
                resource = _actix_join(prefix, lit)
        for field, args in calls:
            named = args.named_children
            if field == "route" and resource is None and len(named) >= 2:
                if named[0].type == "string_literal":
                    path = _actix_join(prefix, _rust_string_literal_text(named[0], source))
                    method, handler = _actix_route_method(named[1], source)
                    emit(method, path, handler, named[1])
            elif field == "route" and resource is not None and named:
                method, handler = _actix_route_method(named[0], source)
                emit(method, resource, handler, named[0])
            elif field == "to" and resource is not None and named:
                guarded = _actix_guard_methods(calls, source)
                for method in guarded or [None]:  # `.guard(guard::Get()).to(h)` serves GET only
                    emit(method, resource, _actix_text(named[0], source), named[0])
            elif field in ("service", "configure") and named:
                for arg in named:
                    if arg.type == "call_expression":
                        evaluate(arg, prefix, depth + 1, known)
                    elif arg.type in ("identifier", "scoped_identifier") and field == "service" and known:
                        prefixes = service_prefixes.setdefault(_actix_text(arg, source).split("::")[-1], [])
                        if prefix not in prefixes:
                            prefixes.append(prefix)

    text = source.decode(errors="replace")
    attribute_matches = list(_ACTIX_ATTRIBUTE_ROUTE.finditer(text))

    for n in _walk_tree(root):
        if n.type != "call_expression" or any(a <= n.start_byte and n.end_byte <= b for a, b in covered):
            continue
        func = n.child_by_field_name("function")
        if func is None or func.type != "field_expression":
            base_name = _actix_callee(n, source)
            if base_name not in {"scope", "resource"}:
                continue
        else:
            _, calls = _actix_unroll(n, source)
            if not any(f in {"route", "service"} for f, _ in calls):
                continue
        # Only evaluate outermost chains rooted at scope/resource or at a
        # configure-style parameter; nested ones are reached recursively.
        evaluate(n, "")
        covered.append((n.start_byte, n.end_byte))

    for m in attribute_matches:
        line = text.count("\n", 0, m.start()) + 1
        prefixes = service_prefixes.get(m.group(3))
        for prefix in prefixes or [None]:
            entries.append(
                {
                    "method": m.group(1).upper(),
                    "path": _actix_join(prefix, m.group(2)) if prefix is not None else (m.group(2) or "/"),
                    "framework": "actix",
                    "file": rel_path,
                    "line": line,
                    "handler": m.group(3),
                    "unresolved": False,
                    "note": None if prefix is not None else "attribute route: a surrounding web::scope prefix is not applied",
                }
            )
    return entries



def _java_string_literal_text(node: Node, source: bytes) -> str:
    content = next((c for c in node.children if c.type == "string_fragment"), None)
    if content is None:
        return ""
    return source[content.start_byte : content.end_byte].decode(errors="replace")


def _spring_annotation_args(ann: Node) -> Node | None:
    return ann.child_by_field_name("arguments")


def _spring_literal_strings(node: Node | None, source: bytes) -> list[str] | None:
    """A string literal, or an array `{"/a", "/b"}` of them; None when it is anything else (a constant, a concatenation)."""
    if node is None:
        return None
    if node.type == "string_literal":
        return [_java_string_literal_text(node, source)]
    if node.type == "element_value_array_initializer":
        out: list[str] = []
        for el in node.named_children:
            if el.type != "string_literal":
                return None
            out.append(_java_string_literal_text(el, source))
        return out
    return None


def _spring_paths_from_args(args_list: Node | None, source: bytes) -> tuple[list[str] | None, bool]:
    """(literal paths, present). The mapping path is the lone positional argument or `value = ...` / `path = ...`.
    `present` with None paths means the attribute is there but not a literal."""
    if args_list is None:
        return None, False
    for arg in args_list.named_children:
        if arg.type in ("string_literal", "element_value_array_initializer"):
            paths = _spring_literal_strings(arg, source)
            return paths, True
        if arg.type == "element_value_pair":
            key = arg.child_by_field_name("key")
            if key is not None and source[key.start_byte : key.end_byte].decode(errors="replace") in ("value", "path"):
                paths = _spring_literal_strings(arg.child_by_field_name("value"), source)
                return paths, True
        if arg.type in ("identifier", "field_access", "binary_expression"):
            return None, True  # a constant or a concatenation
    return None, False


def _spring_path_from_args(args_list: Node | None, source: bytes) -> str | None:
    paths, _present = _spring_paths_from_args(args_list, source)
    return paths[0] if paths else None


def _spring_request_methods(args_list: Node | None, source: bytes) -> list[str]:
    """The HTTP methods of @RequestMapping(method = RequestMethod.GET) or ({RequestMethod.GET, RequestMethod.POST});
    ANY when none is given."""
    if args_list is None:
        return ["ANY"]
    for arg in args_list.named_children:
        if arg.type == "element_value_pair":
            key = arg.child_by_field_name("key")
            if key is not None and source[key.start_byte : key.end_byte].decode(errors="replace") == "method":
                value = arg.child_by_field_name("value")
                nodes = value.named_children if value is not None and value.type == "element_value_array_initializer" else [value]
                methods = []
                for node in nodes:
                    if node is not None and node.type == "field_access":
                        field_node = node.child_by_field_name("field")
                        if field_node is not None and source[field_node.start_byte : field_node.end_byte].decode(errors="replace") in _HTTP_METHODS:
                            methods.append(source[field_node.start_byte : field_node.end_byte].decode(errors="replace"))
                    elif node is not None and node.type == "identifier":
                        # `method = POST` with `import static ...RequestMethod.POST`
                        word = source[node.start_byte : node.end_byte].decode(errors="replace")
                        if word in _HTTP_METHODS:
                            methods.append(word)
                if methods:
                    return methods
    return ["ANY"]


def _spring_method_attribute_unreadable(args_list: Node | None, source: bytes) -> bool:
    """True when @RequestMapping has a `method = ...` attribute that is not RequestMethod constants we can read."""
    if args_list is None:
        return False
    for arg in args_list.named_children:
        if arg.type == "element_value_pair":
            key = arg.child_by_field_name("key")
            if key is not None and source[key.start_byte : key.end_byte].decode(errors="replace") == "method":
                return _spring_request_methods(args_list, source) == ["ANY"]
    return False


def _spring_request_mapping_method(args_list: Node | None, source: bytes) -> str:
    return _spring_request_methods(args_list, source)[0]


def _spring_annotations(node: Node) -> list[Node]:
    modifiers = next((c for c in node.children if c.type == "modifiers"), None)
    if modifiers is None:
        return []
    return [c for c in modifiers.children if c.type in ("annotation", "marker_annotation")]


def _extract_spring_graphql_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries = []
    operations = {"QueryMapping": "query", "MutationMapping": "mutation", "SubscriptionMapping": "subscription"}
    for method_node in _walk_tree(root):
        if method_node.type != "method_declaration":
            continue
        name_node = method_node.child_by_field_name("name")
        handler = source[name_node.start_byte:name_node.end_byte].decode(errors="replace") if name_node else "unknown"
        for annotation in _spring_annotations(method_node):
            annotation_name = annotation.child_by_field_name("name")
            if annotation_name is None:
                continue
            short_name = source[annotation_name.start_byte:annotation_name.end_byte].decode(errors="replace").split(".")[-1]
            operation = operations.get(short_name)
            if operation is None:
                continue
            paths, present = _spring_paths_from_args(_spring_annotation_args(annotation), source)
            if present and not paths:
                continue
            field = paths[0] if paths else handler
            parameters = method_node.child_by_field_name("parameters")
            return_node = method_node.child_by_field_name("type")
            handler_metadata = _endpoint_handler_metadata(method_node, source)
            security = []
            security_texts = []
            for scope in (method_node, method_node.parent):
                if scope is None or (scope is not method_node and security):
                    continue
                for candidate in _spring_annotations(scope):
                    candidate_name = candidate.child_by_field_name("name")
                    if candidate_name is None:
                        continue
                    value = source[candidate_name.start_byte:candidate_name.end_byte].decode(errors="replace").split(".")[-1]
                    if re.search(r"PreAuthorize|PostAuthorize|Secured|RolesAllowed|PermitAll", value):
                        security.append(value)
                        security_texts.append(source[candidate.start_byte:candidate.end_byte].decode(errors="replace"))
            entries.append({
                "method": None, "path": "", "protocol": "graphql", "operation": operation,
                "field": field, "framework": "spring_graphql", "file": rel_path,
                "line": annotation.start_point[0] + 1, "handler": handler,
                "handler_end_line": method_node.end_point[0] + 1,
                "auth": {"evidence": list(dict.fromkeys(security)), "source": "Spring authorization annotation", "required": _spring_security_required(security_texts)} if security else None,
                "middleware": [],
                "request_type": handler_metadata.get("request_type"),
                "response_type": handler_metadata.get("response_type") or (source[return_node.start_byte:return_node.end_byte].decode(errors="replace") if return_node is not None else None),
                "docstring": handler_metadata.get("docstring"), "status_codes": handler_metadata.get("status_codes", []), "unresolved": False, "note": None,
            })
    return entries


def _spring_class_prefix(method_node: Node, source: bytes) -> tuple[list[str], bool]:
    """(literal prefixes, unresolved) of the enclosing class's @RequestMapping. `unresolved` is True when the class has a
    @RequestMapping whose path is not a literal."""
    node = method_node.parent
    while node is not None and node.type != "class_declaration":
        node = node.parent
    if node is None:
        return [], False
    for ann in _spring_annotations(node):
        name_node = ann.child_by_field_name("name")
        if name_node is not None and source[name_node.start_byte : name_node.end_byte].decode(errors="replace") == "RequestMapping":
            paths, present = _spring_paths_from_args(_spring_annotation_args(ann), source)
            if paths:
                return paths, False
            return [], present
    return [], False


def _spring_class_prefix_note(method_node: Node, source: bytes) -> str | None:
    _paths, unresolved = _spring_class_prefix(method_node, source)
    return "class-level @RequestMapping path is not a string literal, not composed into this path" if unresolved else None


def _spring_join(prefix: str | None, path: str | None) -> str:
    parts = [p.strip("/") for p in (prefix, path) if p and p.strip("/")]
    return "/" + "/".join(parts)


_SPRING_ROUTE_NAMES = tuple(name.encode() for name in (*_SPRING_VERB_ANNOTATIONS, "RequestMapping"))
# Text each non-Spring Java extractor in map_api_endpoints is gated on; a file without any of it cannot reach them.
_JAVA_FRAMEWORK_MARKERS = (b"ws.rs", b"io.micronaut", b"io.javalin", b"org.nutz.mvc", b"org.rapidoid", b"WebServlet",
                           b"QueryMapping", b"MutationMapping", b"SubscriptionMapping")


def _java_may_hold_routes(source: bytes, rel_path: str) -> bool:
    """False when no Java route extractor can find anything in this file, so it need not be parsed. Every extractor is
    gated on text it must contain: a Spring annotation name (matched as written, so it appears in the bytes), a framework
    package, or a route rule's own gate. Apache Camel has 24,500 Java files and about 50 routes; parsing and walking
    every one of them cost 40 s on every incremental rebuild."""
    return (
        any(name in source for name in _SPRING_ROUTE_NAMES)
        or any(marker in source for marker in _JAVA_FRAMEWORK_MARKERS)
        or bool(applicable_rules(source, rel_path, "java"))
    )


def _extract_spring_boot_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries: list[dict] = []

    for n in _walk_tree(root):
        if n.type != "method_declaration":
            continue
        parent = n.parent
        while parent is not None and parent.type not in {'class_declaration', 'interface_declaration'}:
            parent = parent.parent
        if parent is not None and parent.type == 'interface_declaration' and any(
            (ann.child_by_field_name('name') is not None and
             source[ann.child_by_field_name('name').start_byte:ann.child_by_field_name('name').end_byte].decode(errors='replace').split('.')[-1] == 'FeignClient')
            for ann in _spring_annotations(parent)
        ):
            continue  # outgoing declarative client, not a registered server controller
        name_node = n.child_by_field_name("name")
        handler = "unknown"
        if name_node is not None:
            handler = source[name_node.start_byte : name_node.end_byte].decode(errors="replace")
        parameters_node = n.child_by_field_name("parameters")
        return_node = n.child_by_field_name("type")
        security_annotations = []
        security_texts = []
        for scope in (n, parent):
            # A method annotation takes precedence over the class one.
            if scope is None or (scope is not n and security_annotations):
                continue
            for security_annotation in _spring_annotations(scope):
                security_name = security_annotation.child_by_field_name("name")
                if security_name is None:
                    continue
                security_value = source[security_name.start_byte:security_name.end_byte].decode(errors="replace").split(".")[-1]
                if re.search(r"PreAuthorize|PostAuthorize|Secured|RolesAllowed|PermitAll", security_value):
                    security_annotations.append(security_value)
                    security_texts.append(source[security_annotation.start_byte:security_annotation.end_byte].decode(errors="replace"))
        route_metadata = {
            "handler_end_line": n.end_point[0] + 1,
            "docstring": _endpoint_comment(source, n),
            "auth": {"evidence": list(dict.fromkeys(security_annotations)), "source": "Spring authorization annotation", "required": _spring_security_required(security_texts)} if security_annotations else None,
            "middleware": [],
            "request_type": None,
            "response_type": source[return_node.start_byte:return_node.end_byte].decode(errors="replace") if return_node is not None else None,
            "status_codes": [],
        }
        prefixes, prefix_unresolved = _spring_class_prefix(n, source)
        note = _spring_class_prefix_note(n, source)

        for ann in _spring_annotations(n):
            ann_name_node = ann.child_by_field_name("name")
            if ann_name_node is None:
                continue
            ann_name = source[ann_name_node.start_byte : ann_name_node.end_byte].decode(errors="replace")
            args_list = _spring_annotation_args(ann)
            if ann_name in _SPRING_VERB_ANNOTATIONS:
                methods = [_SPRING_VERB_ANNOTATIONS[ann_name]]
            elif ann_name == "RequestMapping":
                methods = _spring_request_methods(args_list, source)
            else:
                continue
            method_unreadable = ann_name == "RequestMapping" and _spring_method_attribute_unreadable(args_list, source)
            paths, present = _spring_paths_from_args(args_list, source)
            if present and not paths:
                continue  # the method's path is a constant or concatenation: not guessed
            for method in methods:
                for path in paths or [None]:
                    for prefix in prefixes or [None]:
                        if prefix is None and path is not None and not prefix_unresolved:
                            composed = path  # no class prefix: the path as written on the method
                        elif prefix is None and path is None and not prefix_unresolved:
                            composed = "/"
                        else:
                            composed = _spring_join(prefix, path) if not prefix_unresolved else (path or "/")
                        entries.append(
                            {
                                "method": method,
                                "path": composed,
                                "framework": "spring_boot",
                                "file": rel_path,
                                "line": ann.start_point[0] + 1,
                                "handler": handler,
                                **route_metadata,
                                "unresolved": prefix_unresolved or method_unreadable,  # a class prefix or method constraint could not be read
                                "note": note or ("RequestMapping method is not a RequestMethod constant" if method_unreadable else None),
                            }
                        )
    return entries


_SERVLET_METHODS = {"doGet": "GET", "doPost": "POST", "doPut": "PUT", "doDelete": "DELETE", "doPatch": "PATCH", "doHead": "HEAD", "doOptions": "OPTIONS"}


def _extract_servlet_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    """Servlet mappings: class-level @WebServlet value/urlPatterns joined to doX handler methods."""
    entries: list[dict] = []
    for cls in _walk_tree(root):
        if cls.type != "class_declaration":
            continue
        for ann in _spring_annotations(cls):
            ann_name = ann.child_by_field_name("name")
            if ann_name is None or source[ann_name.start_byte:ann_name.end_byte].decode(errors="replace").split(".")[-1] != "WebServlet":
                continue
            args = _spring_annotation_args(ann)
            paths: list[str] | None = None
            if args is not None:
                positional = [child for child in args.named_children if child.type != "element_value_pair"]
                pairs = {source[p.child_by_field_name("key").start_byte:p.child_by_field_name("key").end_byte].decode(errors="replace"):
                         p.child_by_field_name("value") for p in args.named_children if p.type == "element_value_pair" and p.child_by_field_name("key") is not None}
                raw_paths = pairs.get("urlPatterns", pairs.get("value"))
                if raw_paths is not None:
                    paths = _spring_literal_strings(raw_paths, source)
                elif positional:
                    paths = _spring_literal_strings(positional[0], source)
            unresolved = paths is None or not paths
            paths = paths or ["/"]
            class_name_node = cls.child_by_field_name("name")
            class_name = source[class_name_node.start_byte:class_name_node.end_byte].decode(errors="replace") if class_name_node is not None else ""
            class_body = next((child for child in cls.named_children if child.type == "class_body"), None)
            if class_body is None:
                continue
            for method_node in class_body.named_children:
                if method_node.type != "method_declaration":
                    continue
                name_node = method_node.child_by_field_name("name")
                handler = source[name_node.start_byte:name_node.end_byte].decode(errors="replace") if name_node is not None else "unknown"
                method = _SERVLET_METHODS.get(handler)
                if method is None:
                    continue
                for path in paths:
                    entries.append({"method": method, "path": path, "framework": "servlet", "file": rel_path,
                                    "line": ann.start_point[0] + 1, "handler": handler,
                                    "qualified_handler": f"{class_name}.{handler}" if class_name else handler,
                                    "unresolved": unresolved,
                                    "note": "@WebServlet path is empty or not a string literal" if unresolved else None})
    return entries


_JAXRS_VERBS = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}
_JAXRS_APPLICATION_PATH = re.compile(r'@ApplicationPath\(\s*(?:value\s*=\s*)?"([^"]*)"')


def _jaxrs_annotations(modifiers: Node | None, source: bytes, constants: dict[str, str] | None = None) -> list[tuple[str, str | None]]:
    """(annotation name, first string literal in its arguments) of each annotation in a Java `modifiers` node; a constant
    (`@Path(Paths.ARTICLES)`) is replaced by its value when the repository declares exactly one string of that name."""
    found: list[tuple[str, str | None]] = []
    for ann in (c for c in (modifiers.children if modifiers is not None else []) if c.type in ("annotation", "marker_annotation")):
        name_node = ann.child_by_field_name("name")
        if name_node is None:
            continue
        args = ann.child_by_field_name("arguments")
        literal = next((c for c in (args.children if args is not None else []) if c.type == "string_literal"), None)
        if literal is None and args is not None:  # `@Path(value = "/x")`
            for pair in args.children:
                literal = next((c for c in pair.children if c.type == "string_literal"), None)
                if literal is not None:
                    break
        text = _java_string_literal_text(literal, source) if literal is not None else None
        if text is None and constants and args is not None:
            reference = next((c for c in args.named_children if c.type in ("identifier", "field_access")), None)
            if reference is not None:
                text = constants.get(source[reference.start_byte : reference.end_byte].decode(errors="replace").split(".")[-1])
        found.append((source[name_node.start_byte : name_node.end_byte].decode(errors="replace").split(".")[-1], text))
    return found


def _extract_jaxrs_routes(
    root: Node, source: bytes, rel_path: str, application_path: str = "", ambiguous_application_path: bool = False,
    constants: dict[str, str] | None = None,
) -> list[dict]:
    """JAX-RS resources (javax.ws.rs / jakarta.ws.rs): a class `@Path` prefix, methods annotated `@GET` ... `@PATCH` with
    an optional `@Path`. The application-wide `@ApplicationPath`, declared on another class, is prepended when the
    repository has exactly one."""
    entries: list[dict] = []
    for cls in _walk_tree(root):
        if cls.type not in ("class_declaration", "interface_declaration"):
            continue
        class_path = next((text for name, text in _jaxrs_annotations(next((c for c in cls.children if c.type == "modifiers"), None), source, constants) if name == "Path"), None)
        body = next((c for c in cls.children if c.type == "class_body" or c.type == "interface_body"), None)
        for method in (c for c in (body.children if body is not None else []) if c.type == "method_declaration"):
            annotations = _jaxrs_annotations(next((c for c in method.children if c.type == "modifiers"), None), source, constants)
            verbs = [name for name, _t in annotations if name in _JAXRS_VERBS]
            if not verbs:
                continue
            method_path = next((text for name, text in annotations if name == "Path"), None)
            name_node = method.child_by_field_name("name")
            handler = source[name_node.start_byte : name_node.end_byte].decode(errors="replace") if name_node is not None else "unknown"
            route_metadata = _endpoint_handler_metadata(method, source)
            return_type = method.child_by_field_name("type")
            if return_type is not None:
                route_metadata["response_type"] = source[return_type.start_byte:return_type.end_byte].decode(errors="replace")
            security = [name for name, _value in annotations if name in {"RolesAllowed", "DenyAll"}]
            route_metadata["auth"] = {"evidence": security, "source": "JAX-RS authorization annotation", "required": True if "RolesAllowed" in security else None} if security else None
            parts = [p for p in (application_path, class_path, method_path) if p and p.strip("/")]
            path = "/" + "/".join(p.strip("/") for p in parts)
            for verb in verbs:
                entries.append(
                    {
                        "method": verb,
                        "path": path,
                        "framework": "jaxrs",
                        "file": rel_path,
                        "line": method.start_point[0] + 1,
                        "handler": handler,
                        **route_metadata,
                        "unresolved": False,
                        "note": (
                            "prefix from @ApplicationPath found elsewhere in the repository" if application_path
                            else "the repository declares several different @ApplicationPath values: none is applied"
                            if ambiguous_application_path else None
                        ),
                    }
                )
    return entries


_STRING_CONSTANT = re.compile(
    r"""(?:\bconst\s+val|\bstatic\s+final\s+String|\bfinal\s+static\s+String|\bval)\s+(\w+)\s*(?::\s*String\s*)?=\s*"([^"\\\n$]*)\""""
)


def _string_constants(texts: list[str]) -> dict[str, str]:
    """name -> value of string constants (`const val X = "/a"`, `static final String X = "/a"`) across a repository; a name
    declared with two different values is dropped, because which one a reference means is not knowable here."""
    found: dict[str, str] = {}
    clashing: set[str] = set()
    for text in texts:
        for name, value in _STRING_CONSTANT.findall(text):
            if name in found and found[name] != value:
                clashing.add(name)
            found.setdefault(name, value)
    return {name: value for name, value in found.items() if name not in clashing}


def _extract_kotlin_jaxrs_routes(
    root: Node, source: bytes, rel_path: str, application_path: str = "", ambiguous_application_path: bool = False,
    constants: dict[str, str] | None = None,
) -> list[dict]:
    """JAX-RS resources written in Kotlin: a class `@Path` prefix and functions annotated `@GET` ... `@PATCH`, optionally with
    their own `@Path`; a path given as a constant (`@Path(ARTICLES_PATH)`) is resolved from the repository's string constants."""
    entries: list[dict] = []

    unresolved_parts: list[bool] = []

    def path_of(args_text: str) -> str | None:
        """The path an annotation gives, with `$NAME` / `${NAME}` templates and constant references resolved; None (and the
        part marked unresolved) when one cannot be."""
        body = args_text.strip()[1:-1] if args_text else ""
        for index, argument in enumerate(_kotlin_split_arguments(body)):
            named = re.match(r"(\w+)\s*=\s*(.*)$", argument, re.S)
            if named and named.group(1) != "value":
                continue
            if not named and index != 0:
                continue
            value = (named.group(2) if named else argument).strip()
            literal = _KOTLIN_STRING.fullmatch(value)
            if literal:
                text, missing = literal.group(1), False

                def fill(match: re.Match) -> str:
                    nonlocal missing
                    name = match.group(1) or match.group(2)
                    if constants and name in constants:
                        return constants[name]
                    missing = True
                    return match.group(0)

                text = re.sub(r"\$\{(\w+)\}|\$(\w+)", fill, text)
                if missing:
                    unresolved_parts.append(True)
                    return text
                return text
            if re.fullmatch(r"[\w.]+", value):
                resolved = (constants or {}).get(value.split(".")[-1])
                if resolved is None:
                    unresolved_parts.append(True)
                return resolved
        return None

    for cls in _walk_tree(root):
        if cls.type != "class_declaration":
            continue
        unresolved_parts.clear()
        class_annotations = _kotlin_annotations(next((c for c in cls.children if c.type == "modifiers"), None), source)
        class_path = next((path_of(args) for name, args, _n in class_annotations if name == "Path"), None)
        class_unresolved = bool(unresolved_parts)
        body = next((c for c in cls.children if c.type == "class_body"), None)
        for fn in (c for c in (body.children if body is not None else []) if c.type == "function_declaration"):
            annotations = _kotlin_annotations(next((c for c in fn.children if c.type == "modifiers"), None), source)
            verbs = [name for name, _a, _n in annotations if name in _JAXRS_VERBS]
            if not verbs:
                continue
            unresolved_parts.clear()
            method_path = next((path_of(args) for name, args, _n in annotations if name == "Path"), None)
            path_unresolved = class_unresolved or bool(unresolved_parts)
            ident = next((c for c in fn.children if c.type == "identifier"), None)
            handler = source[ident.start_byte : ident.end_byte].decode(errors="replace") if ident is not None else "unknown"
            parts = [p for p in (application_path, class_path, method_path) if p and p.strip("/")]
            path = "/" + "/".join(p.strip("/") for p in parts)
            for verb in verbs:
                entries.append({
                    "method": verb, "path": path, "framework": "jaxrs", "file": rel_path, "line": fn.start_point[0] + 1,
                    "handler": handler, "unresolved": path_unresolved,
                    "note": (
                        "a @Path uses a constant or template the scan could not resolve" if path_unresolved
                        else "prefix from @ApplicationPath found elsewhere in the repository" if application_path
                        else "the repository declares several different @ApplicationPath values: none is applied"
                        if ambiguous_application_path else None
                    ),
                })
    return entries


_JAVALIN_VERBS = {"get", "post", "put", "delete", "patch", "head", "options"}


def _javalin_handler_label(node: Node | None, source: bytes) -> str:
    if node is None:
        return "<lambda>"
    if node.type in ("lambda_expression", "lambda_literal", "annotated_lambda"):
        return "<lambda>"
    text = source[node.start_byte : node.end_byte].decode(errors="replace").strip()
    return text or "<lambda>"


# A route's second argument is a handler. A string or number there means a `Map.get("/k", "default")`-style call.
_JAVALIN_NON_HANDLER_TYPES = {
    "string_literal", "character_literal", "decimal_integer_literal", "hex_integer_literal",
    "decimal_floating_point_literal", "true", "false", "null_literal", "integer_literal", "real_literal",
    "boolean_literal", "character_literal", "line_string_literal", "multi_line_string_literal",
}
# Receiver-less verbs (`get("/x") { ... }`) are Javalin's ApiBuilder, used inside these blocks.
_JAVALIN_ROUTE_BLOCKS = {"path", "apiBuilder", "routes"}


def _javalin_join_path(prefixes: list[str], path: str) -> str:
    """Join enclosing path() prefixes and a route path with exactly one slash between segments."""
    if not prefixes:
        return path
    joined = ""
    for part in [*prefixes, path]:
        segment = part.strip("/")
        if segment:
            joined += "/" + segment
    return joined or "/"


def _java_path_prefix(node: Node, source: bytes) -> list[str]:
    """The `path("/api", () -> { ... })` prefixes enclosing `node`, outermost first."""
    prefixes: list[str] = []
    parent = node.parent
    while parent is not None:
        if parent.type == "method_invocation":
            name_node = parent.child_by_field_name("name")
            args = parent.child_by_field_name("arguments")
            if (
                name_node is not None
                and source[name_node.start_byte : name_node.end_byte] == b"path"
                and args is not None
                and args.named_children
                and args.named_children[0].type == "string_literal"
            ):
                prefixes.append(_java_string_literal_text(args.named_children[0], source))
        parent = parent.parent
    return list(reversed(prefixes))


def _extract_javalin_java_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries: list[dict] = []
    for n in _walk_tree(root):
        if n.type != "method_invocation":
            continue
        name_node = n.child_by_field_name("name")
        args = n.child_by_field_name("arguments")
        if name_node is None or args is None:
            continue
        verb = source[name_node.start_byte : name_node.end_byte].decode(errors="replace")
        if verb not in _JAVALIN_VERBS:
            continue
        named = args.named_children
        if len(named) < 2 or named[0].type != "string_literal" or named[1].type in _JAVALIN_NON_HANDLER_TYPES:
            continue
        path = _java_string_literal_text(named[0], source)
        prefixes = _java_path_prefix(n, source)
        if not prefixes and not path.startswith("/"):
            continue
        entries.append(
            {
                "method": verb.upper(),
                "path": _javalin_join_path(prefixes, path),
                "framework": "javalin",
                "file": rel_path,
                "line": n.start_point[0] + 1,
                "handler": _javalin_handler_label(named[1], source),
                "unresolved": False,
                "note": None,
            }
        )
    return entries


def _kotlin_first_string_arg(args: Node | None, source: bytes) -> str | None:
    val_args = [c for c in args.children if c.type == "value_argument"] if args is not None else []
    if not val_args:
        return None
    str_lit = next((c for c in val_args[0].children if c.type == "string_literal"), None)
    if str_lit is None:
        return None
    raw = source[str_lit.start_byte : str_lit.end_byte].decode(errors="replace")
    if raw.startswith('"""') and raw.endswith('"""') and len(raw) >= 6:
        raw = raw[3:-3]
    elif raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
        raw = raw[1:-1]
    # Kotlin templates ("/users/${id}", "/users/$id") become Javalin-style path parameters.
    raw = re.sub(r"\$\{([^}]*)\}", r"{\1}", raw)
    return re.sub(r"\$([A-Za-z_]\w*)", r"{\1}", raw)


def _kotlin_callee(call: Node) -> Node:
    """`path("/api") { ... }` is a call whose first child is the call `path("/api")`; that inner call is the callee."""
    first = call.children[0] if call.children else None
    return first if first is not None and first.type == "call_expression" else call


def _kotlin_simple_call_name(call: Node, source: bytes) -> str | None:
    ident = call.children[0] if call.children else None
    if ident is not None and ident.type == "navigation_expression":
        # `apiBuilder.path(...)` / `app.routes { }`: the called name is the last identifier.
        ident = next((c for c in reversed(ident.children) if c.type == "identifier"), None)
    if ident is None or ident.type != "identifier":
        return None
    return source[ident.start_byte : ident.end_byte].decode(errors="replace")


def _kotlin_path_prefix(node: Node, source: bytes) -> tuple[list[str], bool]:
    """The `path("/api") { ... }` prefixes enclosing `node` (outermost first), and whether it is in an ApiBuilder block."""
    prefixes: list[str] = []
    in_block = False
    parent = node.parent
    while parent is not None:
        if parent.type == "call_expression":
            callee = _kotlin_callee(parent)
            name = _kotlin_simple_call_name(callee, source)
            if name in _JAVALIN_ROUTE_BLOCKS:
                in_block = True
                if name == "path":
                    text = _kotlin_first_string_arg(next((c for c in callee.children if c.type == "value_arguments"), None), source)
                    if text is not None:
                        prefixes.append(text)
        parent = parent.parent
    return list(reversed(prefixes)), in_block


def _extract_javalin_kotlin_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries: list[dict] = []
    for n in _walk_tree(root):
        if n.type != "call_expression":
            continue
        nav = next((c for c in n.children if c.type == "navigation_expression"), None)
        args = next((c for c in n.children if c.type == "value_arguments"), None)
        if args is None:
            continue
        if nav is not None:
            ident = next((c for c in reversed(nav.children) if c.type == "identifier"), None)
        else:
            # A receiver-less `get("/x") { ... }` is ApiBuilder, and only counts inside a path/apiBuilder block.
            ident = n.children[0] if n.children and n.children[0].type == "identifier" else None
        if ident is None:
            continue
        verb = source[ident.start_byte : ident.end_byte].decode(errors="replace")
        if verb not in _JAVALIN_VERBS:
            continue
        prefix, in_block = _kotlin_path_prefix(n, source)
        if nav is None and not in_block:
            continue
        val_args = [c for c in args.children if c.type == "value_argument"]
        trailing_lambda = next((c for c in n.children if c.type == "annotated_lambda"), None)
        if trailing_lambda is None and n.parent is not None and n.parent.type == "call_expression":
            trailing_lambda = next((c for c in n.parent.children if c.type == "annotated_lambda"), None)
        path = _kotlin_first_string_arg(args, source) if val_args else None
        pathless = False
        if path is None and nav is None and in_block:
            # ApiBuilder `get(controller::list, Role.X)` / `get { ctx -> ... }`: no path of its own, the enclosing `path(..) { }`
            # blocks are the whole path
            first = val_args[0] if val_args else None
            def is_function_reference(arg: Node) -> bool:
                return any(c.type == "callable_reference" or (c.type == "navigation_expression" and any(x.type == "::" for x in c.children))
                           for c in arg.children)

            if (first is not None and is_function_reference(first)) or (first is None and trailing_lambda is not None):
                path, pathless = "", True
        if path is None or (not prefix and not path.startswith("/") and not pathless):
            continue
        if not pathless and len(val_args) >= 2 and any(c.type in _JAVALIN_NON_HANDLER_TYPES for c in val_args[1].children):
            continue
        if not pathless and len(val_args) < 2 and trailing_lambda is None:
            continue
        handler_node = trailing_lambda if trailing_lambda is not None else val_args[0 if pathless else 1]
        entries.append(
            {
                "method": verb.upper(),
                "path": _javalin_join_path(prefix, path),
                "framework": "javalin",
                "file": rel_path,
                "line": n.start_point[0] + 1,
                "handler": _javalin_handler_label(handler_node, source),
                "unresolved": False,
                "note": None,
            }
        )
    return entries


def _extract_javalin_routes(root: Node, source: bytes, rel_path: str, is_kotlin: bool = False) -> list[dict]:
    """Javalin routes in Java (`app.get("/items", handler)`) or Kotlin (`app.get("/items") { ctx -> ... }`)."""
    return _extract_javalin_kotlin_routes(root, source, rel_path) if is_kotlin else _extract_javalin_java_routes(root, source, rel_path)


_KOTLIN_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')
_KOTLIN_SPRING_CONTROLLERS = {"RestController", "Controller"}


_SPRING_PLACEHOLDER = re.compile(r"\$\{[^}:]*:([^}]*)\}")


def _spring_placeholder_defaults(path: str) -> tuple[str, bool]:
    """`${api.base-path:/api}/users` -> (`/api/users`, True): a Spring property placeholder with a default stands for that
    default unless configuration overrides it."""
    replaced = _SPRING_PLACEHOLDER.sub(lambda m: m.group(1), path)
    return re.sub(r"/{2,}", "/", replaced), replaced != path


def _kotlin_annotations(modifiers: Node | None, source: bytes) -> list[tuple[str, str, Node]]:
    """(annotation name, argument text, node) for every annotation in a Kotlin `modifiers` node."""
    found: list[tuple[str, str, Node]] = []
    for ann in (c for c in (modifiers.children if modifiers is not None else []) if c.type == "annotation"):
        invocation = next((c for c in ann.children if c.type == "constructor_invocation"), None)
        head = invocation if invocation is not None else next((c for c in ann.children if c.type == "user_type"), None)
        if head is None:
            continue
        name_node = head if head.type == "user_type" else next((c for c in head.children if c.type in ("user_type", "identifier")), head)
        name = source[name_node.start_byte : name_node.end_byte].decode(errors="replace").split(".")[-1].split("<")[0].strip()
        args = next((c for c in head.children if c.type == "value_arguments"), None)
        found.append((name, source[args.start_byte : args.end_byte].decode(errors="replace") if args is not None else "", ann))
    return found


def _kotlin_split_arguments(body: str) -> list[str]:
    """Top-level comma-separated arguments of an annotation (brackets, parentheses and strings kept whole)."""
    parts: list[str] = []
    depth = 0
    quote = ""
    start = 0
    for i, char in enumerate(body):
        if quote:
            if char == quote and body[i - 1] != "\\":
                quote = ""
        elif char in "\"'":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(body[start:i])
            start = i + 1
    parts.append(body[start:])
    return [p.strip() for p in parts if p.strip()]


def _kotlin_spring_paths(args_text: str) -> list[str] | None:
    """The literal paths of a mapping annotation: the first positional argument, or `value =` / `path =` (a string or a list
    of them). [""] when no path is given; None when one is given but is not a string literal (a constant). Other string
    attributes (`name = "x"`, `params = "a,b"`) are not paths."""
    body = args_text.strip()[1:-1] if args_text else ""
    chosen: str | None = None
    for index, argument in enumerate(_kotlin_split_arguments(body)):
        named = re.match(r"(\w+)\s*=\s*(.*)$", argument, re.S)
        if named and named.group(1) in ("value", "path"):
            chosen = named.group(2)
        elif not named and index == 0:
            chosen = argument
    if chosen is None:
        return [""]
    literals = [text.replace("\\$", "$") for text in _KOTLIN_STRING.findall(chosen)]
    return literals or None


def _extract_kotlin_spring_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    """Spring MVC controllers written in Kotlin: `@RestController` / `@Controller` classes with a class-level
    `@RequestMapping` prefix and `@GetMapping` ... `@PatchMapping` / `@RequestMapping(method = [..])` functions."""
    entries: list[dict] = []
    for cls in _walk_tree(root):
        if cls.type != "class_declaration":
            continue
        class_annotations = _kotlin_annotations(next((c for c in cls.children if c.type == "modifiers"), None), source)
        if not any(name in _KOTLIN_SPRING_CONTROLLERS for name, _a, _n in class_annotations):
            continue
        prefixes = [""]
        prefix_is_constant = False
        for name, args, _node in class_annotations:
            if name == "RequestMapping":
                found = _kotlin_spring_paths(args)
                prefix_is_constant = found is None
                prefixes = found or [""]
        body = next((c for c in cls.children if c.type == "class_body"), None)
        for fn in (c for c in (body.children if body is not None else []) if c.type == "function_declaration"):
            ident = next((c for c in fn.children if c.type == "identifier"), None)
            handler = source[ident.start_byte : ident.end_byte].decode(errors="replace") if ident is not None else "unknown"
            for name, args, node in _kotlin_annotations(next((c for c in fn.children if c.type == "modifiers"), None), source):
                if name in _SPRING_VERB_ANNOTATIONS:
                    method = _SPRING_VERB_ANNOTATIONS[name]
                elif name == "RequestMapping":
                    found = re.search(r"RequestMethod\.([A-Z]+)", args)
                    method = found.group(1) if found else "ANY"
                else:
                    continue
                paths = _kotlin_spring_paths(args)
                for prefix in prefixes:
                    for path in paths if paths is not None else [None]:
                        joined = (prefix.rstrip("/") + "/" + (path or "").lstrip("/")).rstrip("/") if (prefix or path) else ""
                        joined, defaulted = _spring_placeholder_defaults(joined)
                        note = None
                        if path is None:
                            note = "path is a constant, not a string literal"
                        elif prefix_is_constant:
                            note = "the controller's @RequestMapping path is a constant, not a string literal"
                        elif "${" in joined:
                            note = "path holds a property placeholder with no default"
                        elif defaulted:
                            note = "a property placeholder was replaced by its default value"
                        entries.append(
                            {
                                "method": method,
                                "path": joined or "/",
                                "framework": "spring_boot",
                                "file": rel_path,
                                "line": node.start_point[0] + 1,
                                "handler": handler,
                                "unresolved": path is None or prefix_is_constant or "${" in joined,
                                "note": note,
                            }
                        )
    return entries


_MICRONAUT_VERBS = {"Get": "GET", "Post": "POST", "Put": "PUT", "Delete": "DELETE", "Patch": "PATCH", "Head": "HEAD",
                    "Options": "OPTIONS", "Trace": "TRACE"}
_MICRONAUT_CONTROLLER = re.compile(r"@Controller\b(?:\(([^)]*)\))?")
_MICRONAUT_ROUTE = re.compile(
    r"@(Get|Post|Put|Delete|Patch|Head|Options|Trace)\b(?:\(([^)]*)\))?"
    r"(?:\s*@\w+(?:\([^)]*\))?)*\s*"
    r"(?:[^;{}()@=]*?\bfun\s+(?:<[^>]*>\s*)?(\w+)|[^;{}()@=]*?\b(\w+)\s*\()"
)
_MICRONAUT_PLACEHOLDER = re.compile(r"\$\{[^}:]*:([^}]*)\}")


def _micronaut_blank_comments(text: str) -> str:
    """The text with `//`, `/* */` and KDoc/Javadoc comments blanked (same length, newlines kept)."""
    return re.sub(r"//[^\n]*|/\*.*?(?:\*/|\Z)", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)


def _micronaut_paths(args: str | None) -> list[str]:
    """Literal paths of a Micronaut annotation: the first positional argument, or `uri =` / `uris =` / `value =` (a string
    or a list of them). [""] when none is given. Other string attributes (`name = "x"`, `produces = ...`) are not paths."""
    if not args:
        return [""]
    parts: list[str] = []
    depth = 0
    quote = ""
    start = 0
    for i, char in enumerate(args):
        if quote:
            if char == quote and args[i - 1] != "\\":
                quote = ""
        elif char in "\"'":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(args[start:i])
            start = i + 1
    parts.append(args[start:])
    found: list[str] = []
    for index, part in enumerate(p.strip() for p in parts if p.strip()):
        named = re.match(r"(\w+)\s*=\s*(.*)$", part, re.S)
        if named and named.group(1) in ("uri", "uris", "value"):
            found.extend(re.findall(r"""["']([^"']*)["']""", named.group(2)))
        elif not named and index == 0:
            found.extend(re.findall(r"""["']([^"']*)["']""", part))
    return found or [""]


def _micronaut_class_spans(text: str, starts: list[int]) -> list[tuple[int, int]]:
    """(open, close) offsets of the class body that follows each annotation offset in `starts`."""
    spans: list[tuple[int, int]] = []
    for start in starts:
        open_index = text.find("{", start)
        if open_index < 0:
            continue
        depth = 0
        i = open_index
        while i < len(text):
            if text[i] == '"':
                i += 1
                while i < len(text) and text[i] != '"':
                    i += 2 if text[i] == "\\" else 1
            elif text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        spans.append((open_index, i))
    return spans


def _extract_micronaut_routes(source: bytes, rel_path: str) -> list[dict]:
    """Micronaut controllers in Java or Kotlin: a class `@Controller("/users")` (the root when it has no path) prefixes the
    `@Get("/{id}")` ... `@Trace` methods inside that class's body. Methods of other classes (a `@Client` interface uses the
    same annotations) and anything in a comment are ignored; a `${property:default}` placeholder is replaced by its default,
    one without a default is reported unresolved."""
    text = _micronaut_blank_comments(source.decode(errors="replace"))
    controllers = list(_MICRONAUT_CONTROLLER.finditer(text))
    spans = _micronaut_class_spans(text, [m.end() for m in controllers])
    entries: list[dict] = []
    for match in _MICRONAUT_ROUTE.finditer(text):
        owner = None
        for controller, (open_index, close_index) in zip(controllers, spans):
            if open_index < match.start() < close_index and (owner is None or open_index > owner[1][0]):
                owner = (controller, (open_index, close_index))
        if owner is None:
            continue  # an annotation outside a controller class
        prefix = _micronaut_paths(owner[0].group(1))[0]
        handler = match.group(3) or match.group(4) or "unknown"
        for path in _micronaut_paths(match.group(2)):
            joined = (prefix.rstrip("/") + "/" + path.lstrip("/")).rstrip("/") if prefix or path else ""
            replaced = _MICRONAUT_PLACEHOLDER.sub(lambda m: m.group(1), joined)
            unresolved = "${" in replaced
            entries.append(
                {
                    "method": _MICRONAUT_VERBS[match.group(1)],
                    "path": re.sub(r"/{2,}", "/", replaced) or "/",
                    "framework": "micronaut",
                    "file": rel_path,
                    "line": text.count("\n", 0, match.start()) + 1,
                    "handler": handler,
                    "unresolved": unresolved,
                    "note": (
                        "path holds a property placeholder with no default" if unresolved
                        else "a property placeholder was replaced by its default value" if replaced != joined else None
                    ),
                }
            )
    return entries


_KTOR_VERB_METHODS = {"get", "post", "put", "delete", "patch", "head", "options"}

# Ktor route-definition calls (route(...), routing { }, verb calls) are the
# one Kotlin call_expression shape tests directly against real parsed
# output (see _ktor_call_shape) - Gradle dependency calls in
# vulnerabilities.py's _parse_gradle_kts_pins independently discovered the
# same real fact about this grammar: call_expression has no "function"/
# "arguments" field names at all, purely positional children. Confirmed
# again here rather than assumed carried over.
def _ktor_call_shape(node: Node, source: bytes) -> tuple[str, str | None, Node] | None:
    """Recognizes `name { ... }` and `name("path") { ... }` - the two real
    shapes every Ktor DSL call takes (routing { }, route("/x") { },
    get { }, get("/x") { }, authenticate { }, and any other receiver-
    lambda call, since Ktor's own routing DSL is just ordinary Kotlin
    trailing-lambda syntax, not special grammar). Returns
    (identifier_name, path_or_None, annotated_lambda_node), or None if
    node isn't a call_expression shaped this way at all (e.g. a plain
    function call with no trailing lambda, or an assignment).
    """
    if node.type != "call_expression":
        return None
    children = node.children
    if len(children) != 2 or children[1].type != "annotated_lambda":
        return None
    head, lambda_node = children
    if head.type == "identifier":
        return source[head.start_byte:head.end_byte].decode(errors="ignore"), None, lambda_node
    if head.type == "call_expression":
        inner = head.children
        if len(inner) == 2 and inner[0].type == "identifier" and inner[1].type == "value_arguments":
            name = source[inner[0].start_byte:inner[0].end_byte].decode(errors="ignore")
            path = None
            named = inner[1].named_children
            if named and named[0].type == "value_argument" and named[0].named_children:
                value = named[0].named_children[0]
                if value.type == "string_literal":
                    content = next((c for c in value.children if c.type == "string_content"), None)
                    if content is not None:
                        path = source[content.start_byte:content.end_byte].decode(errors="ignore")
            return name, path, lambda_node
    return None


def _ktor_join_path(prefix_stack: list[str], leaf: str | None) -> str:
    segments = [seg.strip("/") for seg in (*prefix_stack, leaf) if seg]
    return "/" + "/".join(segments) if segments else "/"


def _extract_ktor_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    """Ktor's routing DSL has no special grammar of its own - `routing { }`,
    `route("/x") { }`, and `get("/x") { }` are ordinary Kotlin calls with a
    trailing lambda (see _ktor_call_shape), which is what makes this
    different from every other framework already handled here: Spring's
    shape is annotations (a fixed, closed vocabulary), Axum's is chained
    combinators (a flat call chain) - Ktor's is arbitrary nesting depth of
    the *same* call-with-lambda shape, where only real domain knowledge
    (which identifiers are HTTP verbs vs. the path-prefixing `route` vs.
    an unrelated pass-through wrapper like `authenticate { }`) distinguishes
    a route definition from routing-adjacent scaffolding. Confirmed
    against real, hand-verified Ktor code (parsed directly with
    tree_sitter_kotlin, not assumed from documentation) - no real Ktor
    server code was found in this project's own verification repo
    (android/architecture-samples, a client app), so this specific
    extractor's correctness rests on that direct grammar inspection plus
    its own test fixtures, not a real third-party server repo.
    """
    entries: list[dict] = []

    # Iterative, not recursive - see graph.py's walk() for why (deeply-nested
    # real-world ASTs can exceed Python's recursion limit and crash the whole
    # scan). This walk prunes rather than descending unconditionally (a
    # matched call recurses only into its own lambda body, carrying a
    # threaded prefix_stack), so it can't reuse the plain _walk_tree()
    # generator the other extractors below were converted to - the stack
    # here carries (node, prefix_stack) pairs instead of bare nodes, and
    # reversed(node.children) before pushing preserves the same left-to-right
    # visiting order the original recursive calls produced.
    stack: list[tuple[Node, list[str], list[str]]] = [(root, [], [])]
    while stack:
        node, prefix_stack, middleware_stack = stack.pop()
        shape = _ktor_call_shape(node, source)
        if shape is not None:
            name, path, lambda_node = shape
            lambda_literal = next((c for c in lambda_node.children if c.type == "lambda_literal"), None)
            if name in _KTOR_VERB_METHODS:
                metadata_node = lambda_literal or lambda_node
                route_metadata = _endpoint_handler_metadata(metadata_node, source, middleware=middleware_stack, route_node=node)
                entries.append(
                    {
                        "method": name.upper(),
                        "path": _ktor_join_path(prefix_stack, path),
                        "framework": "ktor",
                        "file": rel_path,
                        "line": node.start_point[0] + 1,
                        "handler": "<lambda>",
                        **route_metadata,
                        "unresolved": False,
                        "note": None,
                    }
                )
                if lambda_literal is not None:
                    stack.append((lambda_literal, prefix_stack, middleware_stack))
                continue
            if name == "route":
                new_stack = [*prefix_stack, path] if path else prefix_stack
                if lambda_literal is not None:
                    stack.append((lambda_literal, new_stack, middleware_stack))
                continue
            # Any other call-with-trailing-lambda (routing, authenticate,
            # install, intercept, static, ...) is real routing-adjacent
            # scaffolding, not a route itself and not a path prefix -
            # recurse into its body with the prefix stack unchanged rather
            # than either skipping it (would miss every route nested
            # inside authenticate { }, a real, common pattern) or treating
            # its own name as a path segment (wrong - authenticate isn't
            # part of the URL).
            if lambda_literal is not None:
                next_middleware = middleware_stack
                if name in {"authenticate", "authorize", "requireRole"}:
                    # keep every argument: `authenticate("jwt", optional = true)` is optional authentication
                    header = source[node.start_byte:lambda_literal.start_byte].decode(errors="replace")
                    arguments = re.search(r"\((.*)\)", header, re.S)
                    next_middleware = [*middleware_stack, f"{name}({arguments.group(1).strip()})" if arguments and arguments.group(1).strip() else name]
                stack.append((lambda_literal, prefix_stack, next_middleware))
            continue
        stack.extend((child, prefix_stack, middleware_stack) for child in reversed(node.children))

    return entries


def _extract_vapor_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    """Vapor's real routing shape (confirmed empirically against
    tree-sitter-swift, not assumed): `app.get("path") { req in ... }` or
    `app.get("path", use: handler)` - a call_expression whose callee is
    `<receiver>.<verb>` and whose call_suffix carries either a trailing
    lambda_literal or a `use:`-labeled argument. Matches on the verb/shape
    regardless of the receiver's own name (same as _extract_express_routes
    does for Express) so a route group's own variable (`app.grouped("api")`
    assigned to `api`, then `api.get(...)`) is still caught without needing
    to track that assignment.
    """
    entries: list[dict] = []

    def text(n: Node) -> str:
        return source[n.start_byte:n.end_byte].decode(errors="ignore")

    for n in _walk_tree(root):
        if n.type == "call_expression":
            nav = next((c for c in n.children if c.type == "navigation_expression"), None)
            suffix_node = next((c for c in n.children if c.type == "call_suffix"), None)
            if nav is not None and suffix_node is not None:
                nav_suffix = next((c for c in nav.children if c.type == "navigation_suffix"), None)
                method_id = next(
                    (c for c in nav_suffix.children if c.type == "simple_identifier"), None
                ) if nav_suffix is not None else None
                method_name = text(method_id) if method_id is not None else None

                if method_name in _VAPOR_VERB_METHODS:
                    args = next((c for c in suffix_node.children if c.type == "value_arguments"), None)
                    trailing_closure = next(
                        (c for c in suffix_node.children if c.type == "lambda_literal"), None
                    )
                    path_segments: list[str] = []
                    handler_label = None
                    if args is not None:
                        for arg in args.children:
                            if arg.type != "value_argument":
                                continue
                            label_node = next(
                                (c for c in arg.children if c.type == "value_argument_label"), None
                            )
                            if label_node is not None:
                                label_id = next(
                                    (c for c in label_node.children if c.type == "simple_identifier"), None
                                )
                                if label_id is not None and text(label_id) == "use" and arg.children:
                                    handler_label = text(arg.children[-1])
                                continue
                            str_lit = next(
                                (c for c in arg.children if c.type == "line_string_literal"), None
                            )
                            if str_lit is not None:
                                content = next(
                                    (c for c in str_lit.children if c.type == "line_str_text"), None
                                )
                                if content is not None:
                                    path_segments.append(text(content))

                    # A real Vapor route registration always either takes a
                    # trailing closure or a `use:`-labeled handler reference -
                    # required as a false-positive guard, since ".get"/".post"
                    # are extremely common method names on unrelated types
                    # (dictionaries, key-value stores) that also happen to take
                    # a string-literal first argument. Express's own path-
                    # must-start-with-"/" guard doesn't work here: unlike
                    # Express, real Vapor path segments never carry a leading
                    # "/" in source, so that signal isn't available.
                    #
                    # Real bug found via audit: `path_segments` was ALSO
                    # required to be non-empty, which drops a route
                    # registered with no additional path segment at all -
                    # `users.get(use: index)` for the idiomatic REST
                    # "index" action living at a group's own base path
                    # (`GET /users`, contrasted with `users.get(":id", use:
                    # show)` for `GET /users/:id`), or even the simplest
                    # possible case with no grouping at all,
                    # `app.get(use: index)` (the literal application
                    # root). Confirmed directly: both produced zero
                    # entries, not just an imprecise path - the whole
                    # route vanished, contradicting this function's own
                    # "still caught" claim above. An empty path_segments
                    # list is a valid state (root path relative to
                    # whatever prefix applies), not "no route here" -
                    # "/" + "/".join([]) already correctly produces "/"
                    # on its own, so only the guard was wrong.
                    if trailing_closure is not None or handler_label is not None:
                        entries.append(
                            {
                                "method": method_name.upper(),
                                # Normalized to a leading "/" for consistency
                                # with every other framework's stored paths -
                                # Vapor's own source never writes one.
                                "path": "/" + "/".join(seg.strip("/") for seg in path_segments if seg.strip("/")),
                                "framework": "vapor",
                                "file": rel_path,
                                "line": n.start_point[0] + 1,
                                "handler": handler_label or "<inline handler>",
                                "unresolved": False,
                                "note": None,
                            }
                        )
    return entries


def _ruby_string_content(node: Node, source: bytes) -> str:
    content = next((c for c in node.children if c.type == "string_content"), None)
    if content is None:
        return ""
    return source[content.start_byte : content.end_byte].decode(errors="replace")


def _rails_path_and_to(
    args: Node | None, source: bytes, is_root: bool
) -> tuple[str | None, str | None]:
    if args is None:
        return None, None
    path = None if not is_root else "/"
    to_value = None
    for arg in args.named_children:
        if arg.type == "string" and path is None:
            path = _ruby_string_content(arg, source)
        elif arg.type == "simple_symbol" and path is None:
            path = source[arg.start_byte : arg.end_byte].decode(errors="replace").lstrip(":")
        elif arg.type == "pair":
            key = arg.child_by_field_name("key")
            value = arg.child_by_field_name("value")
            if key is None:
                continue
            if key.type == "string":
                # The hash-rocket route form ("/404-body" => "exceptions#not_found_body")
                # - a single `pair` argument whose key IS the path, not a
                # `to:`/`hash_key_symbol` keyword arg. Confirmed on a real
                # repo (Discourse's own config/routes.rb): this form
                # outnumbers `to:` 819 to 15, so every hash-rocket route
                # was previously invisible to this extractor entirely -
                # neither branch matched a bare string-keyed pair, since
                # the top-level `arg.type == "string"` check only sees a
                # standalone string argument, not one bundled inside a pair.
                if path is None:
                    path = _ruby_string_content(key, source)
                if value is not None and value.type == "string":
                    to_value = _ruby_string_content(value, source)
            elif source[key.start_byte : key.end_byte].decode(errors="replace") == "to":
                if value is not None and value.type == "string":
                    to_value = _ruby_string_content(value, source)
    return path, to_value


def _rails_enclosing_module_prefix(call_node: Node, source: bytes) -> list[str]:
    """Every `namespace :x do ... end` / `scope module: "x" do ... end`
    block enclosing call_node, outermost first - Rails' *module* (not URL-
    path) namespacing, which is what determines a route's real controller
    file. `namespace :x` affects both the controller module and the URL
    path; a bare `scope "/logs" do` or `scope path: "..." do` affects only
    the URL and must NOT contribute a module segment - confirmed on
    Discourse's own routes.rb, where bare/path-only `scope` outnumbers
    `namespace` 20 to 3, and none of those 20 renamespace their contents'
    controllers.

    Walks upward from call_node rather than a push/pop descent - each
    do_block's owning `call` is checked in turn, so arbitrary nesting depth
    (namespace inside scope inside namespace, ...) falls out for free
    without a separate stateful traversal."""
    segments: list[str] = []
    node = call_node.parent
    while node is not None:
        if node.type == "do_block":
            enclosing_call = node.parent
            if enclosing_call is not None and enclosing_call.type == "call":
                method_node = enclosing_call.child_by_field_name("method")
                block_args = enclosing_call.child_by_field_name("arguments")
                if method_node is not None and block_args is not None:
                    block_method = source[method_node.start_byte : method_node.end_byte].decode(errors="replace")
                    segment = None
                    if block_method == "namespace":
                        first = next(
                            (a for a in block_args.named_children if a.type == "simple_symbol"),
                            None,
                        )
                        if first is not None:
                            segment = source[first.start_byte : first.end_byte].decode(errors="replace").lstrip(":")
                    elif block_method == "scope":
                        for arg in block_args.named_children:
                            if arg.type != "pair":
                                continue
                            key = arg.child_by_field_name("key")
                            value = arg.child_by_field_name("value")
                            if not (
                                key is not None
                                and key.type == "hash_key_symbol"
                                and source[key.start_byte : key.end_byte].decode(errors="replace") == "module"
                                and value is not None
                            ):
                                continue
                            if value.type == "string":
                                segment = _ruby_string_content(value, source)
                            elif value.type == "simple_symbol":
                                # `scope module: :admin do` - equally valid
                                # Rails syntax alongside `module: "admin"`,
                                # confirmed by Flash Review on #666 and
                                # missed entirely before: only the string
                                # form was handled.
                                segment = (
                                    source[value.start_byte : value.end_byte].decode(errors="replace").lstrip(":")
                                )
                    if segment:
                        segments.append(segment)
        node = node.parent
    segments.reverse()
    return segments


def _apply_rails_module_prefix(to_value: str, module_prefix: list[str]) -> str:
    if not module_prefix or "#" not in to_value:
        return to_value
    controller_part, action = to_value.split("#", 1)
    return "/".join([*module_prefix, controller_part]) + "#" + action


def _rails_enclosing_url_prefix(call_node: Node, source: bytes) -> list[str]:
    """Every namespace/scope block enclosing call_node that affects the
    real URL path, outermost first - the sibling of
    _rails_enclosing_module_prefix, which deliberately tracks the opposite
    half (confirmed real bug: nothing composed this half into `path`,
    only the module half into `handler`, so a route nested in namespace/
    scope reported a confidently wrong, unprefixed path while claiming
    unresolved: False).

    `namespace :x do` affects both halves, using :x for the URL too unless
    overridden by its own `path:` option (`namespace :api, path: "v2" do`
    - real, documented Rails syntax: module stays Api::, URL uses "v2").
    A bare `scope "/logs" do` or `scope path: "..." do` affects only the
    URL. `scope module: "..." do` with no `path:` affects only the module
    and contributes nothing here - mirrors _rails_enclosing_module_prefix's
    own reasoning for why a bare scope must not contribute there."""
    segments: list[str] = []
    node = call_node.parent
    while node is not None:
        if node.type == "do_block":
            enclosing_call = node.parent
            if enclosing_call is not None and enclosing_call.type == "call":
                method_node = enclosing_call.child_by_field_name("method")
                block_args = enclosing_call.child_by_field_name("arguments")
                if method_node is not None and block_args is not None:
                    block_method = source[method_node.start_byte : method_node.end_byte].decode(errors="replace")
                    path_override = None
                    for arg in block_args.named_children:
                        if arg.type != "pair":
                            continue
                        key = arg.child_by_field_name("key")
                        value = arg.child_by_field_name("value")
                        if (
                            key is not None
                            and key.type == "hash_key_symbol"
                            and source[key.start_byte : key.end_byte].decode(errors="replace") == "path"
                            and value is not None
                            and value.type == "string"
                        ):
                            path_override = _ruby_string_content(value, source)
                    segment = None
                    if block_method == "namespace":
                        if path_override is not None:
                            segment = path_override
                        else:
                            first = next(
                                (a for a in block_args.named_children if a.type == "simple_symbol"),
                                None,
                            )
                            if first is not None:
                                segment = source[first.start_byte : first.end_byte].decode(errors="replace").lstrip(":")
                    elif block_method == "scope":
                        if path_override is not None:
                            segment = path_override
                        else:
                            first_string = next(
                                (a for a in block_args.named_children if a.type in ("string", "simple_symbol")), None
                            )
                            if first_string is not None:
                                segment = _rails_symbol_text(first_string, source)  # `scope "/logs"` and `scope :api`
                    if segment:
                        segments.append(segment)
        node = node.parent
    segments.reverse()
    return segments


def _apply_rails_url_prefix(path: str, url_prefix: list[str]) -> str:
    cleaned = [s.strip("/") for s in url_prefix if s.strip("/")]
    if not cleaned:
        return path
    tail = path.strip("/")
    return "/".join([*cleaned, tail]) if tail else "/".join(cleaned)


_RAILS_RESOURCE_ROUTES = (
    ("index", "GET", ""), ("create", "POST", ""), ("new", "GET", "/new"), ("show", "GET", "/:id"),
    ("edit", "GET", "/:id/edit"), ("update", "PATCH", "/:id"), ("update", "PUT", "/:id"), ("destroy", "DELETE", "/:id"),
)
_RAILS_SINGULAR_ROUTES = (
    ("show", "GET", ""), ("create", "POST", ""), ("new", "GET", "/new"), ("edit", "GET", "/edit"),
    ("update", "PATCH", ""), ("update", "PUT", ""), ("destroy", "DELETE", ""),
)


def _rails_symbol_text(node: Node | None, source: bytes) -> str | None:
    if node is None:
        return None
    if node.type == "simple_symbol":
        return source[node.start_byte : node.end_byte].decode(errors="ignore").lstrip(":")
    if node.type == "string":
        return _ruby_string_content(node, source)
    return None


def _rails_option_node(args: Node | None, source: bytes, key: str) -> Node | None:
    if args is None:
        return None
    for arg in args.named_children:
        if arg.type == "pair":
            k = arg.child_by_field_name("key")
            if k is not None and source[k.start_byte : k.end_byte].decode(errors="ignore").rstrip(":").lstrip(":") == key:
                return arg.child_by_field_name("value")
    return None


def _rails_symbol_list(node: Node | None, source: bytes) -> list[str] | None:
    """[:a, :b] or :a as a list of names; None when it is anything else."""
    if node is None:
        return None
    single = _rails_symbol_text(node, source)
    if single is not None:
        return [single]
    if node.type == "array":
        out = []
        for el in node.named_children:
            text = _rails_symbol_text(el, source)
            if text is None:
                return None
            out.append(text)
        return out
    return None


_RAILS_IRREGULAR_SINGULARS = {"people": "person", "men": "man", "women": "woman", "children": "child", "mice": "mouse",
                              "statuses": "status", "aliases": "alias", "buses": "bus", "addresses": "address",
                              "analyses": "analysis", "indices": "index", "matrices": "matrix"}


def _rails_plural(name: str) -> str:
    """The controller name Rails derives for a singular `resource :name` (profile -> profiles, person -> people)."""
    for plural, singular in _RAILS_IRREGULAR_SINGULARS.items():
        if name == singular:
            return plural
    if name.endswith("y") and name[-2:-1] not in ("a", "e", "i", "o", "u"):
        return name[:-1] + "ies"
    if name.endswith(("s", "x", "z", "ch", "sh")):
        return name + "es"
    return name + "s"


def _rails_singular(name: str) -> str:
    """A small ActiveSupport-style singularizer for the names that occur in route files."""
    if name in _RAILS_IRREGULAR_SINGULARS:
        return _RAILS_IRREGULAR_SINGULARS[name]
    for suffix, replacement in (("ies", "y"), ("sses", "ss"), ("xes", "x"), ("ches", "ch"), ("shes", "sh"), ("zes", "z")):
        if name.endswith(suffix):
            return name[: -len(suffix)] + replacement
    return name[:-1] if name.endswith("s") and not name.endswith("ss") else name


def _rails_call_head(call: Node, source: bytes) -> str | None:
    method_node = call.child_by_field_name("method")
    if call.type != "call" or method_node is None or method_node.type != "identifier":
        return None
    return source[method_node.start_byte : method_node.end_byte].decode(errors="ignore")


def _rails_resource_of(call: Node, source: bytes) -> dict | None:
    """The resource a `resources :x` / `resource :x` call declares: kind, name, path segment, param, controller and the
    selected actions (None for `actions` when only/except is not a literal list)."""
    head = _rails_call_head(call, source)
    if head not in ("resources", "resource"):
        return None
    args = call.child_by_field_name("arguments")
    first = args.named_children[0] if args is not None and args.named_children else None
    name = _rails_symbol_text(first, source)
    if name is None:
        return None
    path_node = _rails_option_node(args, source, "path")
    path = _rails_symbol_text(path_node, source) if path_node is not None else None
    param_node = _rails_option_node(args, source, "param")
    param = _rails_symbol_text(param_node, source) if param_node is not None else None
    controller_node = _rails_option_node(args, source, "controller")
    controller = _rails_symbol_text(controller_node, source) if controller_node is not None else None
    table = _RAILS_RESOURCE_ROUTES if head == "resources" else _RAILS_SINGULAR_ROUTES
    actions: list[str] | None = [a for a, _m, _p in table]
    # Rails honours `only` and ignores `except` when both are given
    for key, keep in ((("only", True),) if _rails_option_node(args, source, "only") is not None else (("except", False),)):
        node = _rails_option_node(args, source, key)
        if node is not None:
            listed = _rails_symbol_list(node, source)
            if listed is None:
                actions = None
                break
            actions = [a for a in actions if (a in listed) == keep]
    return {"kind": head, "name": name, "segment": path or name, "param": param or "id",
            "controller": controller or (name if head == "resources" else _rails_plural(name)), "actions": actions, "table": table}


def _rails_enclosing_resources(call_node: Node, source: bytes) -> list[Node]:
    """`resources` / `resource` calls whose do-block contains call_node, outermost first."""
    found: list[Node] = []
    node = call_node.parent
    while node is not None:
        if node.type == "do_block" and node.parent is not None and node.parent.type == "call":
            if _rails_call_head(node.parent, source) in ("resources", "resource"):
                found.append(node.parent)
        node = node.parent
    return list(reversed(found))


def _rails_resource_base(resource_calls: list[Node], source: bytes) -> str | None:
    """The URL path of the innermost resource in a chain of nested ones (without any scope/namespace prefix):
    parent resources contribute `segment/:singular_param`, a singular parent just its segment."""
    parts: list[str] = []
    for index, call in enumerate(resource_calls):
        info = _rails_resource_of(call, source)
        if info is None:
            return None
        last = index == len(resource_calls) - 1
        parts.append(info["segment"])
        if info["kind"] == "resources" and not last:
            parts.append(f":{_rails_singular(info['name'])}_{info['param']}")
    return "/".join(parts)


def _rails_member_collection_scope(call_node: Node, source: bytes) -> str | None:
    node = call_node.parent
    while node is not None:
        if node.type == "do_block" and node.parent is not None and node.parent.type == "call":
            head = _rails_call_head(node.parent, source)
            if head in ("member", "collection"):
                return head
            if head in ("resources", "resource"):
                return None
        node = node.parent
    return None


def _rails_match_verbs(args: Node | None, source: bytes) -> list[str]:
    """`match "/x", to: "c#a", via: [:get, :delete]` -> GET, DELETE; `via: :all` or no `via` -> ANY."""
    via = _rails_option_node(args, source, "via")
    if via is None:
        return ["ANY"]
    text = source[via.start_byte : via.end_byte].decode(errors="replace")
    verbs = [v.upper() for v in re.findall(r"[:'\"](get|post|put|patch|delete|head|options)\b", text)]
    return verbs or ["ANY"]


def _extract_rails_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries: list[dict] = []

    for n in _walk_tree(root):
        if n.type == "call":
            method_node = n.child_by_field_name("method")
            args = n.child_by_field_name("arguments")
            if method_node is not None and method_node.type == "identifier":
                method_name = source[method_node.start_byte : method_node.end_byte].decode(errors="replace")
                nested = _rails_enclosing_resources(n, source) if method_name in _RAILS_ROUTE_METHODS else []
                first_arg = args.named_children[0] if args is not None and args.named_children else None
                if (
                    nested and method_name in _RAILS_ROUTE_METHODS and _rails_option_node(args, source, "to") is None
                    and _rails_symbol_text(first_arg, source) is not None
                    and not (_rails_symbol_text(first_arg, source) or "").startswith("/")  # `get '/health'` is a URL, not an action
                ):
                    # `get :feed, on: :collection` / `member do post :publish end` inside a resource block
                    action = _rails_symbol_text(first_arg, source)
                    resource_info = _rails_resource_of(nested[-1], source)
                    base = _rails_resource_base(nested, source)
                    if resource_info is not None and base is not None:
                        on_node = _rails_option_node(args, source, "on")
                        scope = (_rails_symbol_text(on_node, source) if on_node is not None else None) or _rails_member_collection_scope(n, source)
                        url_prefix = _rails_enclosing_url_prefix(n, source)
                        module_prefix = _rails_enclosing_module_prefix(n, source)
                        if scope == "collection" or resource_info["kind"] == "resource":
                            tail = f"/{action}"
                        elif scope == "member":
                            tail = f"/:{resource_info['param']}/{action}"
                        else:  # a bare verb in a resources block is nested under the member
                            tail = f"/:{_rails_singular(resource_info['name'])}_{resource_info['param']}/{action}"
                        entries.append(
                            {
                                "method": method_name.upper(),
                                "path": _apply_rails_url_prefix(base + tail, url_prefix),
                                "framework": "rails",
                                "file": rel_path,
                                "line": n.start_point[0] + 1,
                                "handler": _apply_rails_module_prefix(f"{resource_info['controller']}#{action}", module_prefix),
                                "unresolved": False,
                                "note": None,
                            }
                        )
                elif method_name in _RAILS_ROUTE_METHODS or method_name in ("root", "match"):
                    path, to_value = _rails_path_and_to(
                        args, source, is_root=(method_name == "root")
                    )
                    if to_value is not None and path is not None:
                        module_prefix = _rails_enclosing_module_prefix(n, source)
                        url_prefix = _rails_enclosing_url_prefix(n, source)
                        verbs = _rails_match_verbs(args, source) if method_name == "match" else [
                            "GET" if method_name == "root" else method_name.upper()
                        ]
                        for verb in verbs:
                            entries.append(
                                {
                                    "method": verb,
                                    "path": _apply_rails_url_prefix(path, url_prefix),
                                    "framework": "rails",
                                    "file": rel_path,
                                    "line": n.start_point[0] + 1,
                                    "handler": _apply_rails_module_prefix(to_value, module_prefix),
                                    "unresolved": False,
                                    "note": None,
                                }
                            )
                elif method_name in ("resources", "resource") and args is not None and _rails_resource_of(n, source) is not None \
                        and _rails_resource_of(n, source)["actions"] is not None \
                        and _rails_resource_base([*_rails_enclosing_resources(n, source), n], source) is not None:
                    info = _rails_resource_of(n, source)
                    base = _rails_resource_base([*_rails_enclosing_resources(n, source), n], source)
                    url_prefix = _rails_enclosing_url_prefix(n, source)
                    module_prefix = _rails_enclosing_module_prefix(n, source)
                    for action, http, suffix in info["table"]:
                        if action in info["actions"]:
                            entries.append(
                                {
                                    "method": http,
                                    "path": _apply_rails_url_prefix(base + suffix.replace(":id", ":" + info["param"]), url_prefix),
                                    "framework": "rails",
                                    "file": rel_path,
                                    "line": n.start_point[0] + 1,
                                    "handler": _apply_rails_module_prefix(f"{info['controller']}#{action}", module_prefix),
                                    "unresolved": False,
                                    "note": None,
                                }
                            )
                elif method_name == "devise_for" and first_arg is not None and _rails_symbol_text(first_arg, source):
                    entries.extend(_rails_devise_routes(n, args, source, rel_path, first_arg))
                elif method_name in ("resources", "resource") and args is not None:
                    named = args.named_children
                    if named and named[0].type == "simple_symbol":
                        resource_name = source[
                            named[0].start_byte : named[0].end_byte
                        ].decode(errors="replace").lstrip(":")
                        # `resources :keys, controller: "api"` - a real,
                        # live line in Discourse's own config/routes.rb
                        # (config/routes.rb:356) - routes the "keys"
                        # resource to ApiController, not KeysController.
                        # Without checking for this override, the resource
                        # name alone silently names the wrong controller.
                        for arg in named:
                            if arg.type != "pair":
                                continue
                            key = arg.child_by_field_name("key")
                            value = arg.child_by_field_name("value")
                            if (
                                key is not None
                                and key.type == "hash_key_symbol"
                                and source[key.start_byte : key.end_byte].decode(errors="replace") == "controller"
                                and value is not None
                                and value.type == "string"
                            ):
                                resource_name = _ruby_string_content(value, source)
                                break
                        module_prefix = _rails_enclosing_module_prefix(n, source)
                        if module_prefix:
                            resource_name = "/".join([*module_prefix, resource_name])
                        entries.append(
                            {
                                "method": None,
                                "path": resource_name,
                                "framework": "rails",
                                "file": rel_path,
                                "line": n.start_point[0] + 1,
                                "handler": "resources(...)",
                                "unresolved": True,
                                "note": None,
                            }
                        )
    return entries


_DEVISE_NOTE = "devise_for: sessions and registrations routes assumed (database_authenticatable, registerable)"


def _rails_devise_routes(call: Node, args: Node, source: bytes, rel_path: str, first_arg: Node) -> list[dict]:
    """`devise_for :users` generates sign-in/out and registration routes. Which ones
    exist depends on the model's Devise modules, so they are reported with a note."""
    name = _rails_symbol_text(first_arg, source) or "users"
    text = source[args.start_byte : args.end_byte].decode(errors="replace")

    def option(key: str, default: str) -> str:
        m = re.search(rf"\b{key}:\s*:?[\"']?([\w/]+)", text)
        return m.group(1) if m else default

    base = _apply_rails_url_prefix("/" + name, _rails_enclosing_url_prefix(call, source))
    module_prefix = _rails_enclosing_module_prefix(call, source)
    sign_in, sign_out = option("sign_in", "sign_in"), option("sign_out", "sign_out")
    sign_up = option("sign_up", "sign_up")
    sessions = option("sessions", "devise/sessions")
    registrations = option("registrations", "devise/registrations")
    table = [
        ("GET", f"{base}/{sign_in}", sessions, "new"),
        ("POST", f"{base}/{sign_in}", sessions, "create"),
        ("DELETE", f"{base}/{sign_out}", sessions, "destroy"),
        ("GET", f"{base}/{sign_up}", registrations, "new"),
        ("POST", base, registrations, "create"),
        ("GET", f"{base}/edit", registrations, "edit"),
        ("PATCH", base, registrations, "update"),
        ("PUT", base, registrations, "update"),
        ("DELETE", base, registrations, "destroy"),
    ]
    return [
        {
            "method": http,
            "path": path,
            "framework": "rails",
            "file": rel_path,
            "line": call.start_point[0] + 1,
            "handler": _apply_rails_module_prefix(f"{ctrl}#{action}", module_prefix),
            "unresolved": False,
            "note": _DEVISE_NOTE,
        }
        for http, path, ctrl, action in table
    ]


def _php_string_content(node: Node, source: bytes) -> str:
    content = next((c for c in node.children if c.type == "string_content"), None)
    if content is None:
        return ""
    return source[content.start_byte : content.end_byte].decode(errors="replace")


def _php_argument_value(arg_wrapper: Node) -> Node | None:
    return arg_wrapper.children[0] if arg_wrapper.type == "argument" and arg_wrapper.children else None


def _laravel_handler_label(node: Node | None, source: bytes) -> str:
    if node is None:
        return "unknown"
    if node.type == "string":
        # The legacy "'UserController@index'" form - still valid Laravel
        # syntax alongside the newer [Controller::class, 'method'] array
        # below, and the only one of the two with no accompanying `use`
        # import anywhere in the file (the array form requires importing
        # the ::class reference), so it's the shape dead_code.py's Laravel
        # route resolver actually needs captured here.
        return _php_string_content(node, source)
    if node.type == "array_creation_expression":
        elements = [c for c in node.named_children if c.type == "array_element_initializer"]
        if elements:
            last_value = elements[-1].children[0] if elements[-1].children else None
            if last_value is not None and last_value.type == "string":
                return _php_string_content(last_value, source)
    if node.type == "anonymous_function":
        return "<inline handler>"
    return "unknown"


def _laravel_resource_controller_class(node: Node | None, source: bytes) -> str | None:
    """The qualified controller class name from a Route::resource()/
    apiResource() second argument - either `Admin\\UserController::class`
    (a class_constant_access_expression whose first child is a `name` for
    an unqualified reference or `qualified_name` for a namespaced one,
    text already backslash-joined either way) or the older bare-string
    form, `'UserController'`."""
    if node is None:
        return None
    if node.type == "class_constant_access_expression" and node.children:
        first = node.children[0]
        if first.type in ("name", "qualified_name"):
            return source[first.start_byte : first.end_byte].decode(errors="replace")
        return None
    if node.type == "string":
        return _php_string_content(node, source)
    return None


_LARAVEL_RESOURCE_ACTIONS = (
    ("index", ("GET",), ""), ("create", ("GET",), "/create"), ("store", ("POST",), ""),
    ("show", ("GET",), "/{id}"), ("edit", ("GET",), "/{id}/edit"), ("update", ("PUT", "PATCH"), "/{id}"),
    ("destroy", ("DELETE",), "/{id}"),
)


def _laravel_array_strings(node: Node | None, source: bytes) -> list[str] | None:
    """The string elements of a literal PHP array, or None when it is not a plain array of strings."""
    if node is None or node.type != "array_creation_expression":
        return None
    out: list[str] = []
    for el in node.named_children:
        if el.type != "array_element_initializer" or not el.named_children or el.named_children[0].type != "string":
            return None
        out.append(_php_string_content(el.named_children[0], source))
    return out


def _laravel_array_option(node: Node | None, source: bytes, key: str) -> Node | None:
    """The value node of `'key' => value` in a literal PHP array, or None."""
    if node is None or node.type != "array_creation_expression":
        return None
    for el in node.named_children:
        if el.type == "array_element_initializer" and len(el.named_children) == 2:
            k, v = el.named_children
            if k.type == "string" and _php_string_content(k, source) == key:
                return v
    return None


def _laravel_chain_root_is_route(node: Node, source: bytes) -> bool:
    """True when a fluent `...->group(...)` chain starts at `Route::...` (not some other builder with a `group` method)."""
    cursor = node
    while cursor is not None and cursor.type == "member_call_expression":
        cursor = cursor.child_by_field_name("object")
    if cursor is None or cursor.type != "scoped_call_expression":
        return False
    scope = cursor.child_by_field_name("scope")
    return scope is not None and source[scope.start_byte:scope.end_byte].decode(errors="replace") == "Route"


def _laravel_group_prefixes(call_node: Node, source: bytes) -> tuple[list[str], bool]:
    """Literal URL prefixes of the Route groups enclosing a route call, outermost first, and whether any enclosing group
    has a prefix or host that cannot be read statically (`Route::prefix($x)`, `Route::domain(...)`)."""
    found: list[list[str]] = []
    uncertain = False
    node = call_node.parent
    while node is not None:
        prefixes: list[str] = []
        if node.type == "scoped_call_expression":
            scope, name = node.child_by_field_name("scope"), node.child_by_field_name("name")
            if scope is not None and name is not None and source[scope.start_byte:scope.end_byte].decode(errors="replace") == "Route" \
                    and source[name.start_byte:name.end_byte].decode(errors="replace") == "group":
                args = node.child_by_field_name("arguments")
                first = _php_argument_value(args.named_children[0]) if args is not None and args.named_children else None
                option = _laravel_array_option(first, source, "prefix")
                if option is not None:
                    if option.type == "string":
                        prefixes.append(_php_string_content(option, source))
                    else:
                        uncertain = True
                if _laravel_array_option(first, source, "domain") is not None:
                    uncertain = True
        elif node.type == "member_call_expression":
            name = node.child_by_field_name("name")
            if name is not None and source[name.start_byte:name.end_byte].decode(errors="replace") == "group" and _laravel_chain_root_is_route(node, source):
                chain = node.child_by_field_name("object")
                while chain is not None and chain.type in ("member_call_expression", "scoped_call_expression"):
                    link = chain.child_by_field_name("name")
                    link_name = source[link.start_byte:link.end_byte].decode(errors="replace") if link is not None else ""
                    if link_name in ("prefix", "domain"):
                        args = chain.child_by_field_name("arguments")
                        value = _php_argument_value(args.named_children[0]) if args is not None and args.named_children else None
                        if link_name == "prefix" and value is not None and value.type == "string":
                            prefixes.append(_php_string_content(value, source))
                        else:
                            uncertain = True
                    chain = chain.child_by_field_name("object") if chain.type == "member_call_expression" else None
        if prefixes:
            found.append(prefixes)
        node = node.parent
    return [p for group in reversed(found) for p in group], uncertain


def _laravel_group_middleware(call_node: Node, source: bytes) -> list[str]:
    """Return literal middleware declared by enclosing Laravel Route groups."""
    found: list[list[str]] = []
    node = call_node.parent
    while node is not None:
        options = None
        if node.type == "scoped_call_expression":
            scope, name = node.child_by_field_name("scope"), node.child_by_field_name("name")
            if scope is not None and name is not None and source[scope.start_byte:scope.end_byte].decode(errors="replace") == "Route" and source[name.start_byte:name.end_byte].decode(errors="replace") == "group":
                args = node.child_by_field_name("arguments")
                options = _php_argument_value(args.named_children[0]) if args is not None and args.named_children else None
        elif node.type == "member_call_expression":
            name = node.child_by_field_name("name")
            if name is not None and source[name.start_byte:name.end_byte].decode(errors="replace") == "group" and _laravel_chain_root_is_route(node, source):
                chain = node.child_by_field_name("object")
                while chain is not None and chain.type in ("member_call_expression", "scoped_call_expression"):
                    link = chain.child_by_field_name("name")
                    link_name = source[link.start_byte:link.end_byte].decode(errors="replace") if link is not None else ""
                    if link_name == "middleware":
                        found.append(_laravel_middleware_arguments(chain, source))
                    chain = chain.child_by_field_name("object") if chain.type == "member_call_expression" else None
        if options is not None:
            value = _laravel_array_option(options, source, "middleware")
            values = ([_php_string_content(value, source)] if value is not None and value.type == "string" else _laravel_array_strings(value, source)) if value is not None else None
            if values:
                found.append(values)
        node = node.parent
    return list(dict.fromkeys(value for group in reversed(found) for value in group))


_LARAVEL_VERBS = frozenset({"get", "post", "put", "patch", "delete", "options", "any", "match", "resource", "apiResource", "singleton", "view", "redirect"})


def _laravel_is_route_verb(node: Node, source: bytes) -> bool:
    """A `Route::get(...)` call or a `->get(...)` link of a fluent `Route::middleware(..)->get(...)` chain."""
    if node.type not in ("scoped_call_expression", "member_call_expression"):
        return False
    name = node.child_by_field_name("name")
    if name is None or source[name.start_byte:name.end_byte].decode(errors="replace") not in _LARAVEL_VERBS:
        return False
    return _laravel_chain_root_is_route(node, source)


def _laravel_middleware_arguments(call: Node, source: bytes) -> list[str]:
    args = call.child_by_field_name("arguments")
    found: list[str] = []
    for argument in args.named_children if args is not None else []:
        value = _php_argument_value(argument)
        if value is None:
            continue
        if value.type == "string":
            found.append(_php_string_content(value, source))
        else:
            found.extend(_laravel_array_strings(value, source) or [])
    return found


def _laravel_route_chain_middleware(route_call: Node, source: bytes) -> list[str]:
    """Middleware chained directly on this route: `Route::middleware('auth')->get(..)` before the verb and
    `Route::get(..)->middleware('throttle:60,1')` after it. Only this route's own chain is read, never its neighbours."""
    found: list[str] = []
    cursor = route_call.child_by_field_name("object") if route_call.type == "member_call_expression" else None
    while cursor is not None and cursor.type in ("member_call_expression", "scoped_call_expression"):
        link = cursor.child_by_field_name("name")
        if link is not None and source[link.start_byte:link.end_byte].decode(errors="replace") == "middleware":
            found = _laravel_middleware_arguments(cursor, source) + found
        cursor = cursor.child_by_field_name("object") if cursor.type == "member_call_expression" else None
    cursor = route_call
    while cursor.parent is not None and cursor.parent.type == "member_call_expression" and cursor.parent.child_by_field_name("object") == cursor:
        cursor = cursor.parent
        link = cursor.child_by_field_name("name")
        if link is not None and source[link.start_byte:link.end_byte].decode(errors="replace") == "middleware":
            found.extend(_laravel_middleware_arguments(cursor, source))
    return found


def _laravel_resource_selection(call_node: Node, options: Node | None, source: bytes, api: bool) -> list[str] | None:
    """The resource actions a Route::resource/apiResource call generates, honouring only/except given as the options
    array or chained on the call; None when only/except is not a literal list."""
    actions = [a[0] for a in _LARAVEL_RESOURCE_ACTIONS if not (api and a[0] in ("create", "edit"))]
    only = _laravel_array_option(options, source, "only")
    except_ = _laravel_array_option(options, source, "except")
    parent = call_node.parent
    while parent is not None and parent.type == "member_call_expression":
        link = parent.child_by_field_name("name")
        link_name = source[link.start_byte:link.end_byte].decode(errors="replace") if link is not None else ""
        if link_name in ("only", "except"):
            args = parent.child_by_field_name("arguments")
            value = _php_argument_value(args.named_children[0]) if args is not None and args.named_children else None
            listed = _laravel_array_strings(value, source)
            if listed is None:
                return None
            if link_name == "only":
                only = value
            else:
                except_ = value
        parent = parent.parent
    for node, keep in ((only, True), (except_, False)):
        if node is None:
            continue
        listed = _laravel_array_strings(node, source)
        if listed is None:
            return None
        actions = [a for a in actions if (a in listed) == keep]
    return actions


def _laravel_singular(segment: str) -> str:
    word = segment.strip("{}")
    if word.endswith("ies"):
        return word[:-3] + "y"
    return word[:-1] if word.endswith("s") and not word.endswith("ss") else word


_SYMFONY_ROUTE = re.compile(
    r"#\[\s*(?:\\?Symfony\\Component\\Routing\\(?:Attribute|Annotation)\\)?Route\s*\(((?:[^()]|\([^()]*\))*)\)\s*\]"
    r"\s*(?:#\[[^\]]*\]\s*)*(?:(?:public|private|protected|final|abstract|static|readonly)\s+)*(class|function)\s+(\w+)",
    re.S,
)
_SYMFONY_DOC_ROUTE = re.compile(  # the docblock annotation form: /** @Route("/x", methods={"POST"}) */ above a class or method
    r"/\*\*(?:(?!\*/).)*?@(?:\\?Symfony\\Component\\Routing\\Annotation\\)?Route\s*\(((?:[^()]|\([^()]*\))*)\)(?:(?!\*/).)*?\*/"
    r"\s*(?:#\[[^\]]*\]\s*)*(?:(?:public|private|protected|final|abstract|static|readonly)\s+)*(class|function)\s+(\w+)",
    re.S,
)
_PHP_STRING = re.compile(r"""['"]([^'"]*)['"]""")


def _php_brace_end(text: str, open_index: int) -> int:
    """Index of the `}` closing the `{` at `open_index`; braces inside strings and comments are not counted."""
    depth = 0
    i = open_index
    while i < len(text):
        char = text[i]
        if char in "'\"":
            i += 1
            while i < len(text) and text[i] != char:
                i += 2 if text[i] == "\\" else 1
        elif text.startswith("//", i) or char == "#" and not text.startswith("#[", i):
            i = text.find("\n", i) if text.find("\n", i) >= 0 else len(text)
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = end + 1 if end >= 0 else len(text)
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(text)


def _php_split_arguments(body: str) -> list[str]:
    """Top-level comma-separated arguments of an attribute (brackets, parentheses and strings kept whole)."""
    parts: list[str] = []
    depth = 0
    quote = ""
    start = 0
    for i, char in enumerate(body):
        if quote:
            if char == quote and body[i - 1] != "\\":
                quote = ""
        elif char in "'\"":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(body[start:i])
            start = i + 1
    parts.append(body[start:])
    return [p.strip() for p in parts if p.strip()]


def _extract_symfony_routes(source: bytes, rel_path: str) -> list[dict]:
    """Symfony routes written as attributes (`#[Route('/api')]`) or as docblock annotations (`@Route("/api")`): a class's
    route prefixes the routes on its methods, and `methods` restricts the HTTP methods (any when absent). A class route is
    itself the endpoint when none of the class's methods carries a route (an invokable controller). Routes configured in
    YAML are not read."""
    text = source.decode(errors="replace")
    entries: list[dict] = []
    class_routes: dict[str, tuple[int, str, list[str]]] = {}
    classes_with_method_routes: set[str] = set()
    class_starts = [(m.start(), m.group(1)) for m in re.finditer(r"\bclass\s+(\w+)", text)]
    found = [(m.start(), m.group(1), m.group(2), m.group(3), False) for m in _SYMFONY_ROUTE.finditer(text)]
    found += [(m.start(), m.group(1), m.group(2), m.group(3), True) for m in _SYMFONY_DOC_ROUTE.finditer(text)]

    def entry(start: int, method: str, path: str, name: str) -> dict:
        return {"method": method, "path": path or "/", "framework": "symfony", "file": rel_path,
                "line": text.count("\n", 0, start) + 1, "handler": name, "unresolved": False, "note": None}

    for start, args, kind, name, annotation in sorted(found):
        path = ""
        for index, argument in enumerate(_php_split_arguments(args)):
            named = re.match(r"(\w+)\s*" + (r"=" if annotation else r":") + r"\s*(.*)$", argument, re.S)
            literal = _PHP_STRING.fullmatch((named.group(2) if named else argument).strip())
            if literal and ((named and named.group(1) in ("path", "value")) or (not named and index == 0)):
                path = literal.group(1)
        methods_match = (
            re.search(r"\bmethods\s*=\s*(?:\{([^}]*)\}|(\"[^\"]*\"|'[^']*'))", args) if annotation
            else re.search(r"\bmethods\s*:\s*\[([^\]]*)\]", args)
        )
        methods_text = (methods_match.group(1) or methods_match.group(2)) if methods_match else None
        methods = (
            [m.upper() for m in _PHP_STRING.findall(methods_text)]
            + re.findall(r"\bMETHOD_([A-Z]+)\b", methods_text)  # Request::METHOD_GET
            if methods_text is not None else ["ANY"]
        )
        if kind == "class":
            class_routes[name] = (start, path, methods)
            continue
        enclosing = next((cname for cstart, cname in reversed(class_starts) if cstart < start), None)
        class_prefix = class_routes.get(enclosing or "", (0, "", []))[1]
        if enclosing:
            classes_with_method_routes.add(enclosing)
        full = (class_prefix.rstrip("/") + "/" + path.lstrip("/")).rstrip("/") if class_prefix else path
        entries.extend(entry(start, method, full, name) for method in methods)
    for name, (start, path, methods) in class_routes.items():
        if name in classes_with_method_routes:
            continue
        own = next((cstart for cstart, cname in class_starts if cname == name and cstart >= start), start)
        following = [cstart for cstart, _cname in class_starts if cstart > own]
        body_text = text[own : min(following) if following else len(text)]
        if re.search(r"\bfunction\s+__invoke\b", body_text):  # an invokable controller: the class route is the endpoint
            entries.extend(entry(start, method, path, name) for method in methods)
    return entries


# Phoenix `resources` action table: action -> (verbs, suffix)
_PHX_ACTIONS = (
    ("index", "GET", ""), ("new", "GET", "/new"), ("create", "POST", ""), ("show", "GET", "/:id"),
    ("edit", "GET", "/:id/edit"), ("update", "PATCH", "/:id"), ("update", "PUT", "/:id"), ("delete", "DELETE", "/:id"),
)
_PHX_VERBS = {"get", "post", "put", "patch", "delete", "head", "options"}
_PHX_STRING = r"""(?:"([^"]*)"|'([^']*)')"""


_PLAY_ROUTE = re.compile(r"^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(\S+)\s+(\S.*)$")


def _extract_play_routes(text: str, rel_path: str) -> list[dict]:
    """Play Framework `conf/routes`: `GET  /articles/:slug  controllers.Articles.show(slug)`, one route per line. Path
    parameters `:id`, `*rest` and `$id<regex>` are kept in `{name}` form; `->  /prefix  sub.Routes` includes are not
    followed (their routes live in another file with the prefix not known here), and comments are ignored."""
    entries: list[dict] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        match = _PLAY_ROUTE.match(line)
        if not match:
            continue
        method, path, handler = match.groups()
        path = re.sub(r"\$(\w+)<[^>]*>", r"{\1}", path)
        path = re.sub(r"(?<=/)[:*](\w+)", r"{\1}", path)
        entries.append({"method": method, "path": path, "framework": "play", "file": rel_path, "line": number,
                        "handler": handler.strip(), "unresolved": False, "note": None})
    return entries


_PLUG_VERB_ROUTE = re.compile(r'^\s*(get|post|put|patch|delete|head|options)\s*\(?\s*"([^"]+)"')
_PLUG_MATCH_ROUTE = re.compile(r'^\s*match\s*\(?\s*"([^"]+)"\s*,\s*via:\s*(:\w+|\[[^\]]*\])')


def _extract_plug_routes(text: str, rel_path: str) -> list[dict]:
    """Plug.Router: `get "/hello" do ... end`, `post "/items/:id" do`, and `match "/x", via: [:get, :post]`; `forward` and the
    catch-all `match _` are not routes this reads. Comments are ignored."""
    entries: list[dict] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0]
        verb = _PLUG_VERB_ROUTE.match(line)
        if verb:
            entries.append({"method": verb.group(1).upper(), "path": verb.group(2), "framework": "plug", "file": rel_path, "line": number,
                            "handler": "do-block", "unresolved": False, "note": None})
            continue
        match = _PLUG_MATCH_ROUTE.match(line)
        if match:
            for method in re.findall(r":(\w+)", match.group(2)):
                entries.append({"method": method.upper(), "path": match.group(1), "framework": "plug", "file": rel_path, "line": number,
                                "handler": "do-block", "unresolved": False, "note": None})
    return entries


_HTTP4S_CASE = re.compile(
    r'case\s+(?:\w+\s*@\s*)?(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\s*->\s*Root((?:\s*/\s*(?:"[^"]*"|[A-Za-z_]\w*(?:\([^)]*\))?))*)')
_HTTP4S_SEGMENT = re.compile(r'/\s*(?:"([^"]*)"|([A-Za-z_]\w*)(?:\(\s*(\w*)[^)]*\))?)')
_SIRD_CASE = re.compile(r'case\s+(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\(\s*p"([^"]*)"')


_HTTP4S_MOUNT = re.compile(r'Router\s*\(\s*"([^"]*)"\s*->')
_HTTP4S_ROUTE_OBJECT = re.compile(r"\b([A-Z]\w*Routes?)\b")


def http4s_mounts(text: str) -> dict[str, str]:
    """object name -> mount prefix, from a file with exactly one `Router("api" -> ...)` mount: every `XRoutes` object the file combines
    (`ArticleRoutes[F](..) <+> AuthRoutes[F](..)`) is served under that prefix. A file with several mounts is not guessed at."""
    mounts = list(_HTTP4S_MOUNT.finditer(text))
    if len(mounts) != 1 or "org.http4s" not in text:
        return {}
    prefix = mounts[0].group(1)
    body = re.sub(r"^import .*$", "", text, flags=re.M)
    return {name: prefix for name in _HTTP4S_ROUTE_OBJECT.findall(body)}


def _extract_scala_routes(text: str, rel_path: str, mounts: dict[str, str] | None = None) -> list[dict]:
    """Scala routes, read from source text (the scanner has no Scala grammar): http4s `case GET -> Root / "articles" / slug =>`
    (a literal is a path segment, a variable or extractor `LongVar(id)` a `{name}` parameter) and Play's sird router
    `case GET(p"/articles/$slug")`. Where the routes are mounted (`Router("/api" -> routes)`, `Router.from`) is not followed, so
    a prefix added there is missing from the path, and each endpoint says so."""
    entries: list[dict] = []
    owner = re.search(r"\bobject\s+(\w+)", text)
    mount_prefix = (mounts or {}).get(owner.group(1)) if owner else None

    def add(method: str, path: str, framework: str, offset: int) -> None:
        if mount_prefix is not None and framework == "http4s":
            path = "/" + "/".join(p.strip("/") for p in (mount_prefix, path) if p.strip("/"))
        entries.append({"method": method, "path": path or "/", "framework": framework, "file": rel_path, "line": text.count("\n", 0, offset) + 1,
                        "handler": "case", "unresolved": False,
                        "note": f"mounted under /{mount_prefix.strip('/')} by a Router elsewhere in the repository" if mount_prefix is not None and framework == "http4s"
                        else "the router these routes are mounted in is not followed; a prefix added there is not in this path"})

    if "org.http4s" in text:
        for match in _HTTP4S_CASE.finditer(text):
            segments = []
            for literal, name, extractor_arg in _HTTP4S_SEGMENT.findall(match.group(2)):
                segments.append(literal if literal or not name else "{" + (extractor_arg or name) + "}")
            add(match.group(1), "/" + "/".join(s for s in segments if s != ""), "http4s", match.start())
    if "sird" in text or 'p"' in text:
        for match in _SIRD_CASE.finditer(text):
            path = re.sub(r"\$\{[^}]*\}", "{}", re.sub(r"\$(\w+)", r"{\1}", match.group(2)))
            add(match.group(1), path, "play", match.start())
    return entries


_F3_INI_ROUTE = re.compile(
    r"^\s*((?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)(?:\|(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS))*)\s+(?:@\w+\s*:\s*)?(/\S*?)"
    r"(?:\s*\[(?:ajax|sync|cli)\])?\s*=\s*(\S.*)$")
_F3_INI_MAP = re.compile(r"^\s*(/[^\s=]*)\s*=\s*(\S.*)$")


def _extract_fatfree_ini(text: str, rel_path: str) -> list[dict]:
    """Fat-Free route files: `[routes]` lines `GET|POST /users/@id = Users->show, 3600` (optional `@alias:` and `[ajax]` markers)
    and `[maps]` lines `/rest/@id = RestCtl`, a controller whose methods answer every verb (listed as ANY, with a note)."""
    entries: list[dict] = []
    section = ""
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split(";", 1)[0].rstrip()
        header = re.match(r"^\s*\[([^\]]+)\]\s*$", line)
        if header:
            section = header.group(1).strip().lower()
            continue
        if section == "routes":
            match = _F3_INI_ROUTE.match(line)
            if match:
                path = re.sub(r"@(\w+)(?::[^/]*)?", r"{\1}", match.group(2))
                for method in match.group(1).split("|"):
                    entries.append({"method": method, "path": path, "framework": "fatfree", "file": rel_path, "line": number,
                                    "handler": match.group(3).split(",")[0].strip(), "unresolved": False, "note": None})
        elif section == "maps":
            match = _F3_INI_MAP.match(line)
            if match:
                path = re.sub(r"@(\w+)(?::[^/]*)?", r"{\1}", match.group(1))
                entries.append({"method": "ANY", "path": path, "framework": "fatfree", "file": rel_path, "line": number,
                                "handler": match.group(2).split(",")[0].strip(), "unresolved": False,
                                "note": "a Fat-Free map: the controller's methods decide which verbs answer"})
    return entries


def _extract_phoenix_routes(text: str, rel_path: str) -> list[dict]:
    """Phoenix router DSL: `scope "/api" do ... end` (nested), `get "/x", Controller, :action` (also post/put/patch/delete/
    head/options, with or without parentheses), `resources "/x", Controller, only: [...] / except: [...]` with nested
    resources under `/x/:x_id/...`, and `forward "/x", Plug`. Comments are ignored."""
    entries: list[dict] = []
    lines = text.splitlines()
    # block stack: each `do` opens a frame; `end` closes it. A frame is ("scope", prefix) / ("resources", prefix, param) / ("other",)
    stack: list[tuple] = []

    def prefix_now() -> str:
        out = ""
        for frame in stack:
            if frame[0] == "scope":
                out += "/" + frame[1].strip("/") if frame[1].strip("/") else ""
            elif frame[0] == "resources":
                out += "/" + frame[1].strip("/") + "/:" + frame[2]
        return out

    def add(method: str, path: str, handler: str, number: int) -> None:
        full = (prefix_now() + "/" + path.strip("/")).rstrip("/") or "/"
        entries.append({"method": method, "path": full, "framework": "phoenix", "file": rel_path, "line": number,
                        "handler": handler, "unresolved": False, "note": None})

    for number, raw in enumerate(lines, 1):
        line = re.sub(r"(?<!\\)#.*$", "", raw).strip()  # drop comments (a `#` inside a string is rare in a router)
        if not line:
            continue
        opens = bool(re.search(r"\bdo\s*$", line)) or bool(re.search(r"\bdo\b\s*(?:#.*)?$", line))
        closes = line == "end"
        if closes:
            if stack:
                stack.pop()
            continue
        m = re.match(r"scope\s*\(?\s*" + _PHX_STRING, line)
        if m and opens:
            stack.append(("scope", m.group(1) if m.group(1) is not None else m.group(2)))
            continue
        m = re.match(r"(get|post|put|patch|delete|head|options)\s*\(?\s*" + _PHX_STRING + r"\s*,\s*([\w.]+)\s*,\s*:(\w+)", line)
        if m:
            path = m.group(2) if m.group(2) is not None else m.group(3)
            add(m.group(1).upper(), path, f"{m.group(4)}.{m.group(5)}", number)
            continue
        m = re.match(r"resources\s*\(?\s*" + _PHX_STRING + r"\s*,\s*([\w.]+)(.*)$", line)
        if m:
            path = m.group(1) if m.group(1) is not None else m.group(2)
            controller, rest = m.group(3), m.group(4)
            only = re.search(r"\bonly:\s*\[([^\]]*)\]", rest)
            exc = re.search(r"\bexcept:\s*\[([^\]]*)\]", rest)
            def listed(grp):
                return set(re.findall(r":(\w+)", grp.group(1)))

            names = {a for a, _, _ in _PHX_ACTIONS}
            actions = listed(only) if only else names - (listed(exc) if exc else set())
            base = path.strip("/")
            for action, verb, suffix in _PHX_ACTIONS:
                if action in actions:
                    add(verb, base + suffix, f"{controller}.{action}", number)
            if opens:
                singular = re.sub(r"s$", "", base.split("/")[-1]) or base
                stack.append(("resources", base, singular + "_id"))
            continue
        if opens:
            stack.append(("other",))
    return entries


_CODEIGNITER_CALL = re.compile(r"\$routes->(get|post|put|patch|delete|options|head|add|match|group)\(")
_PHP_QUOTED = re.compile(r"'([^']*)'" + r'|"([^"]*)"')


def _codeigniter_join_path(prefix: str, path: str) -> str:
    parts = [p.strip("/") for p in (prefix, path) if p and p.strip("/")]
    return "/" + "/".join(parts) if parts else "/"


def _codeigniter_blank_comments(text: str) -> str:
    """Blank PHP `//`, `#` (outside `#[` attributes), and `/* ... */` comments while preserving string literals and newlines."""
    out: list[str] = []
    i = 0
    n = len(text)
    quote = ""
    while i < n:
        ch = text[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
        elif ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
        elif text.startswith("//", i) or (ch == "#" and not text.startswith("#[", i)):
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
        elif text.startswith("/*", i):
            while i < n and not text.startswith("*/", i):
                out.append("\n" if text[i] == "\n" else " ")
                i += 1
            if i < n:
                out.extend((" ", " "))
                i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _php_string_spans(text: str) -> list[tuple[int, int]]:
    """`(start, end)` index pairs of the single- and double-quoted string literals in `text` (comments already blanked)."""
    spans: list[tuple[int, int]] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] in "'\"":
            quote = text[i]
            start = i
            i += 1
            while i < n and text[i] != quote:
                i += 2 if text[i] == "\\" else 1
            spans.append((start, min(i, n - 1)))
        i += 1
    return spans


def _php_call_end(text: str, open_index: int) -> int:
    """Index of the `)` closing the `(` at `open_index`, counting brackets and skipping strings; -1 if unbalanced."""
    depth = 0
    quote = ""
    i = open_index
    while i < len(text):
        char = text[i]
        if quote:
            if char == "\\":
                i += 2
                continue
            if char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _php_literal(argument: str) -> str | None:
    match = _PHP_QUOTED.fullmatch(argument.strip())
    return None if match is None else (match.group(1) if match.group(1) is not None else match.group(2))


def _extract_codeigniter_routes(source: bytes, rel_path: str) -> list[dict]:
    """CodeIgniter 4 routes in `Routes.php`: `$routes->get('items', 'Items::index')`, `add`, `match(['get', 'post'], ...)`,
    and nested `$routes->group('api', [options], function ($routes) { ... })`. Paths have no leading slash in CI4,
    so `/` is prepended. Calls are read by balanced brackets, so options of any shape (nested arrays, a variable)
    do not hide a route or a group prefix; text inside string literals is never a route."""
    text = _codeigniter_blank_comments(source.decode(errors="replace"))
    string_spans = _php_string_spans(text)

    def in_string(pos: int) -> bool:
        return any(start <= pos <= end for start, end in string_spans)

    calls: list[tuple[re.Match, list[str]]] = []
    groups: list[tuple[int, int, str]] = []
    for match in _CODEIGNITER_CALL.finditer(text):
        if in_string(match.start()):
            continue
        open_index = match.end() - 1
        close_index = _php_call_end(text, open_index)
        if close_index < 0:
            continue
        args = _php_split_arguments(text[open_index + 1 : close_index])
        if match.group(1) != "group":
            calls.append((match, args))
            continue
        prefix = _php_literal(args[0]) if args else None
        closure = re.match(r"(?:static\s+)?(function|fn)\b", args[-1]) if len(args) >= 2 else None
        if prefix is None or closure is None:
            continue
        closure_at = text.rfind(args[-1], open_index, close_index)
        if closure.group(1) == "fn":
            # `fn ($routes) => $routes->get(...)`: the body runs from `=>` to the end of the call.
            start, end = text.find("=>", closure_at, close_index), close_index
        else:
            start = text.find("{", closure_at, close_index)
            end = _php_brace_end(text, start) if start >= 0 else -1
        if 0 <= start < end:
            groups.append((start, end, prefix))
    entries: list[dict] = []

    def group_prefix(pos: int) -> str:
        return "/".join(g[2].strip("/") for g in sorted(groups) if g[0] < pos < g[1] and g[2].strip("/"))

    for match, args in calls:
        kind = match.group(1)
        offset = 1 if kind == "match" else 0
        if len(args) < offset + 2:
            continue
        path = _php_literal(args[offset])
        if path is None:
            continue
        if kind == "match":
            methods = [m.upper() for m in re.findall(r"""['"]([A-Za-z]+)['"]""", args[0])]
        else:
            methods = ["ANY" if kind == "add" else kind.upper()]
        full_path = _codeigniter_join_path(group_prefix(match.start()), path)
        line = text.count("\n", 0, match.start()) + 1
        handler = _slim_handler_label(args[offset + 1])
        for method in methods:
            entries.append(
                {
                    "method": method,
                    "path": full_path,
                    "framework": "codeigniter",
                    "file": rel_path,
                    "line": line,
                    "handler": handler,
                    "unresolved": False,
                    "note": None,
                }
            )
    return entries


def _slim_handler_label(raw: str | None) -> str:
    if not raw:
        return "unknown"
    if raw.startswith(("function", "fn", "static")):
        return "closure"
    return raw.strip("'\"")


_LARAVEL_CATCH_ALL_REGEXES = {".*", ".+", "[^/]*", "[\\s\\S]*", "[\\s\\S]+"}


def _laravel_catch_all_parameters(route_call: Node, source: bytes) -> set[str]:
    """Parameters a route chain turns into catch-alls: `Route::get('/files/{name}', ...)->where('name', '.*')` or
    `->where(['name' => '.*'])` make `{name}` match slashes. Only those regexes are read; others change nothing."""
    names: set[str] = set()
    cursor = route_call
    while cursor.parent is not None and cursor.parent.type == "member_call_expression" and cursor.parent.child_by_field_name("object") == cursor:
        cursor = cursor.parent
        method = cursor.child_by_field_name("name")
        if method is None or source[method.start_byte : method.end_byte].decode(errors="replace") != "where":
            continue
        args = cursor.child_by_field_name("arguments")
        values = [_php_argument_value(a) for a in args.named_children] if args is not None else []
        if len(values) >= 2 and values[0] is not None and values[0].type == "string" and values[1] is not None and values[1].type == "string":
            if _php_string_content(values[1], source) in _LARAVEL_CATCH_ALL_REGEXES:
                names.add(_php_string_content(values[0], source))
        elif values and values[0] is not None and values[0].type == "array_creation_expression":
            for el in values[0].named_children:
                kids = [c for c in el.children if c.type == "string"]
                if el.type == "array_element_initializer" and len(kids) == 2 and _php_string_content(kids[1], source) in _LARAVEL_CATCH_ALL_REGEXES:
                    names.add(_php_string_content(kids[0], source))
    return names


def _extract_laravel_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries: list[dict] = []
    # routes/api.php is mounted under /api by Laravel's default routing (RouteServiceProvider / bootstrap/app.php)
    api_file = rel_path.replace("\\", "/").split("/")[-2:] == ["routes", "api.php"]

    def compose(call_node: Node, path: str) -> tuple[str, str | None]:
        prefixes, uncertain = _laravel_group_prefixes(call_node, source)
        if api_file:
            prefixes = ["api", *prefixes]
        parts = [p.strip("/") for p in (*prefixes, path) if p and p.strip("/")]
        composed = "/" + "/".join(parts)
        notes = []
        if uncertain:
            notes.append("declared inside a Route group whose prefix or domain is not a string literal (the literal parts are composed)")
        if api_file:
            notes.append("routes/api.php: assumes Laravel's default /api prefix")
        return composed, "; ".join(notes) or None

    for n in _walk_tree(root):
        # Laravel accepts both Route::get('/x', Handler::class) and fluent
        # chains such as Route::middleware('auth')->get('/x', Handler::class).
        # In the latter, the verb is a member_call_expression whose object
        # eventually leads back to the Route facade.
        if n.type == "scoped_call_expression":
            scope = n.child_by_field_name("scope")
            name = n.child_by_field_name("name")
            if scope is None or name is None or source[scope.start_byte:scope.end_byte].decode(errors="replace") != "Route":
                continue
            method_name = source[name.start_byte:name.end_byte].decode(errors="replace")
        elif n.type == "member_call_expression":
            name = n.child_by_field_name("name")
            if name is None:
                continue
            method_name = source[name.start_byte:name.end_byte].decode(errors="replace")
            if method_name not in _LARAVEL_ROUTE_METHODS | {"match"}:
                continue
            chain = n.child_by_field_name("object")
            while chain is not None and chain.type == "member_call_expression":
                chain = chain.child_by_field_name("object")
            scope = chain.child_by_field_name("scope") if chain is not None and chain.type == "scoped_call_expression" else None
            if scope is None or source[scope.start_byte:scope.end_byte].decode(errors="replace") != "Route":
                continue
        else:
            continue
        args = n.child_by_field_name("arguments")
        arg_values = [_php_argument_value(a) for a in args.named_children] if args is not None else []
        line = n.start_point[0] + 1

        def add(method: str | None, path: str, handler: str, unresolved: bool = False) -> None:
            for name_ in _laravel_catch_all_parameters(n, source):
                path = re.sub(r"\{" + re.escape(name_) + r"\}", "{" + name_ + ":.*}", path)
            composed, note = compose(n, path)
            entries.append({"method": method, "path": composed, "framework": "laravel", "file": rel_path, "line": line,
                            "handler": handler, "unresolved": unresolved, "note": note})

        if method_name in _LARAVEL_ROUTE_METHODS and arg_values and arg_values[0] is not None and arg_values[0].type == "string":
            handler = _laravel_handler_label(arg_values[1] if len(arg_values) > 1 else None, source)
            add("ANY" if method_name == "any" else method_name.upper(), _php_string_content(arg_values[0], source), handler)
        elif (
            method_name == "match" and len(arg_values) >= 2 and arg_values[0] is not None
            and arg_values[0].type == "array_creation_expression" and arg_values[1] is not None and arg_values[1].type == "string"
        ):
            methods = [
                _php_string_content(el.children[0], source).upper()
                for el in arg_values[0].named_children
                if el.type == "array_element_initializer" and el.children and el.children[0].type == "string"
            ]
            handler = _laravel_handler_label(arg_values[2] if len(arg_values) > 2 else None, source)
            for method in methods:
                add(method, _php_string_content(arg_values[1], source), handler)
        elif method_name in _LARAVEL_RESOURCE_METHODS and len(arg_values) >= 2 and arg_values[0] is not None and arg_values[0].type == "string":
            base = _php_string_content(arg_values[0], source)
            controller_class = _laravel_resource_controller_class(arg_values[1], source)
            if controller_class is None:
                continue
            options = arg_values[2] if len(arg_values) > 2 else None
            actions = _laravel_resource_selection(n, options, source, api=method_name == "apiResource")
            if actions is None:
                add(None, base, controller_class, unresolved=True)  # only/except is not a literal list: not guessed
                continue
            segment = _laravel_singular(base.rstrip("/").split("/")[-1])
            for action, methods, suffix in _LARAVEL_RESOURCE_ACTIONS:
                if action in actions:
                    for method in methods:
                        add(method, base.rstrip("/") + suffix.replace("{id}", "{" + segment + "}"), f"{controller_class}@{action}")
    return entries


def _csharp_string_literal_text(node: Node, source: bytes) -> str:
    content = next((c for c in node.children if c.type == "string_literal_content"), None)
    if content is None:
        return ""
    return source[content.start_byte : content.end_byte].decode(errors="replace")


def _aspnet_attribute_path(attr_node: Node, source: bytes) -> str | None:
    args_list = next(
        (c for c in attr_node.children if c.type == "attribute_argument_list"), None
    )
    if args_list is None:
        return None
    for arg in args_list.named_children:
        if (
            arg.type == "attribute_argument"
            and arg.children
            and arg.children[0].type == "string_literal"
        ):
            return _csharp_string_literal_text(arg.children[0], source)
    return None


def _aspnet_attributes(node: Node) -> list[Node]:
    # A class/method can carry several stacked attributes on separate lines
    # (e.g. [ApiController]\n[Route(...)], or [Authorize]\n[HttpGet(...)]) -
    # each line is its own sibling attribute_list under the same declaration,
    # not one shared list. Checking only the first one silently misses every
    # attribute after the first line - confirmed against a real stacked
    # [ApiController]/[Route] class and a real [Authorize]/[HttpGet] method,
    # both extremely common real-world patterns.
    return [
        attr
        for attr_list in node.children
        if attr_list.type == "attribute_list"
        for attr in attr_list.children
        if attr.type == "attribute"
    ]


def _aspnet_enclosing_class(method_node: Node) -> Node | None:
    node = method_node.parent
    while node is not None and node.type != "class_declaration":
        node = node.parent
    return node


def _aspnet_class_template(class_node: Node | None, source: bytes) -> tuple[str | None, bool]:
    """(literal template, present) of a controller's class-level [Route] / [RoutePrefix]. `present` with a None template
    means the attribute exists but its argument is not a string literal."""
    if class_node is None:
        return None, False
    for attr in _aspnet_attributes(class_node):
        name_node = attr.child_by_field_name("name")
        if name_node is not None and source[name_node.start_byte : name_node.end_byte].decode(errors="replace") in ("Route", "RoutePrefix"):
            return _aspnet_attribute_path(attr, source), True
    return None, False


def _aspnet_compose_route(class_template: str | None, method_template: str | None, controller: str, action: str) -> str:
    """ASP.NET attribute routing: a method template starting with `/` or `~/` replaces the class template, otherwise the
    two are joined; `[controller]` and `[action]` tokens are replaced by the class name (without `Controller`) and the
    method name."""
    if method_template is not None and method_template.startswith(("/", "~/")):
        path = "/" + method_template.lstrip("~").lstrip("/")
    else:
        parts = [p.strip("/") for p in (class_template, method_template) if p]
        path = "/" + "/".join(p for p in parts if p)
    return path.replace("[controller]", controller).replace("[action]", action)


def _extract_aspnet_attribute_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries: list[dict] = []

    for n in _walk_tree(root):
        if n.type != "method_declaration":
            continue
        name_node = n.child_by_field_name("name")
        handler = "unknown"
        if name_node is not None:
            handler = source[name_node.start_byte : name_node.end_byte].decode(errors="replace")
        class_node = _aspnet_enclosing_class(n)
        class_template, has_class_route = _aspnet_class_template(class_node, source)
        controller = ""
        qualified_handler = handler
        if class_node is not None:
            class_name = class_node.child_by_field_name("name")
            if class_name is not None:
                class_name_text = source[class_name.start_byte : class_name.end_byte].decode(errors="replace")
                controller = class_name_text.removesuffix("Controller")
                qualified_handler = f"{class_name_text}.{handler}"

        verb_attrs: list[tuple[str, str | None, Node]] = []
        route_template: str | None = None
        route_attr: Node | None = None
        for attr in _aspnet_attributes(n):
            attr_name_node = attr.child_by_field_name("name")
            if attr_name_node is None:
                continue
            attr_name = source[attr_name_node.start_byte : attr_name_node.end_byte].decode(errors="replace")
            if attr_name in _ASPNET_ATTRIBUTE_METHODS:
                verb_attrs.append((_ASPNET_ATTRIBUTE_METHODS[attr_name], _aspnet_attribute_path(attr, source), attr))
            elif attr_name == "Route":
                route_template = _aspnet_attribute_path(attr, source)
                route_attr = attr
        if not verb_attrs and route_template is not None and route_attr is not None:
            verb_attrs.append(("ANY", route_template, route_attr))
        for method, template, attr in verb_attrs:
            if template is None:
                template = route_template  # [HttpGet] with no template of its own uses the method's [Route]
            class_unresolved = has_class_route and class_template is None
            if class_unresolved:
                path, note = template or "/", "class-level [Route] template is not a string literal, not composed into this path"
            elif class_template is not None or template is None:
                path, note = _aspnet_compose_route(class_template, template, controller, handler), None
            else:
                path, note = template, None  # no class template: the path as written on the method
            entries.append(
                {
                    "method": method,
                    "path": path,
                    "framework": "aspnet_attribute",
                    "file": rel_path,
                    "line": attr.start_point[0] + 1,
                    "handler": handler,
                    "qualified_handler": qualified_handler,
                    "unresolved": class_unresolved,  # the class route could not be read: the path is partial
                    "note": note,
                }
            )
    return entries


def _aspnet_minimal_handler_label(arg_wrapper: Node | None, source: bytes) -> str:
    if arg_wrapper is None or not arg_wrapper.children:
        return "unknown"
    value = arg_wrapper.children[0]
    if value.type == "identifier":
        return source[value.start_byte : value.end_byte].decode(errors="replace")
    if value.type == "lambda_expression":
        return "<inline handler>"
    return "unknown"


def _extract_aspnet_minimal_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries: list[dict] = []

    for n in _walk_tree(root):
        if n.type == "invocation_expression":
            func = n.child_by_field_name("function")
            if func is not None and func.type == "member_access_expression":
                name_node = func.child_by_field_name("name")
                args = n.child_by_field_name("arguments")
                if name_node is not None and args is not None:
                    method_name = source[name_node.start_byte : name_node.end_byte].decode(errors="replace")
                    named = args.named_children

                    if (
                        method_name in _ASPNET_MINIMAL_METHODS
                        and named
                        and named[0].type == "argument"
                        and named[0].children
                        and named[0].children[0].type == "string_literal"
                    ):
                        path = _csharp_string_literal_text(named[0].children[0], source)
                        handler = _aspnet_minimal_handler_label(
                            named[1] if len(named) > 1 else None, source
                        )
                        entries.append(
                            {
                                "method": _ASPNET_MINIMAL_METHODS[method_name],
                                "path": path,
                                "framework": "aspnet_minimal",
                                "file": rel_path,
                                "line": n.start_point[0] + 1,
                                "handler": handler,
                                "unresolved": False,
                                "note": None,
                            }
                        )
                    elif (
                        method_name == "MapGroup"
                        and named
                        and named[0].type == "argument"
                        and named[0].children
                        and named[0].children[0].type == "string_literal"
                    ):
                        path = _csharp_string_literal_text(named[0].children[0], source)
                        entries.append(
                            {
                                "method": None,
                                "path": path,
                                "framework": "aspnet_minimal",
                                "file": rel_path,
                                "line": n.start_point[0] + 1,
                                "handler": "MapGroup(...)",
                                "unresolved": True,
                                "note": None,
                            }
                        )
    return entries


_JS_RESOLVE_EXTENSIONS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx")


def _resolve_js_module_spec(repo_path: Path, from_path: Path, spec: str) -> str | None:
    """Repo-relative file a relative `require('./x')` / `import ... from './x'` points at (x.js, x/index.js, an
    explicit extension, or a `.js` spec whose source is `.ts`); None for packages and anything outside the repo."""
    if not spec.startswith("."):
        return None
    base = (from_path.parent / spec).resolve()
    root = repo_path.resolve()
    candidates = [base]
    if base.suffix in _JS_RESOLVE_EXTENSIONS:
        candidates += [base.with_suffix(ext) for ext in _JS_RESOLVE_EXTENSIONS]
    candidates += [Path(str(base) + ext) for ext in _JS_RESOLVE_EXTENSIONS]
    candidates += [base / ("index" + ext) for ext in _JS_RESOLVE_EXTENSIONS]
    for candidate in candidates:
        try:
            if candidate.is_file() and (candidate == root or root in candidate.parents):
                return str(candidate.relative_to(root)).replace("\\", "/")
        except OSError:
            continue
    return None


_JS_REEXPORT = re.compile(rb"\bexport\s+(?:\*|\{[^}]*\})(?:\s+as\s+\w+)?\s+from\b")


_DRF_STANDARD_ACTIONS = ("list", "create", "retrieve", "update", "partial_update", "destroy")
_DRF_MIXIN_ACTIONS = {
    "ListModelMixin": {"list"}, "CreateModelMixin": {"create"}, "RetrieveModelMixin": {"retrieve"},
    "UpdateModelMixin": {"update", "partial_update"}, "DestroyModelMixin": {"destroy"},
    "ModelViewSet": set(_DRF_STANDARD_ACTIONS), "ReadOnlyModelViewSet": {"list", "retrieve"},
}
_DJANGO_REGEX_MARKERS = ("^", "$", "(?P<", "\\")


_DRF_GENERIC_VIEW_METHODS = {
    "ListAPIView": {"GET"}, "CreateAPIView": {"POST"}, "RetrieveAPIView": {"GET"}, "UpdateAPIView": {"PUT", "PATCH"},
    "DestroyAPIView": {"DELETE"}, "ListCreateAPIView": {"GET", "POST"}, "RetrieveUpdateAPIView": {"GET", "PUT", "PATCH"},
    "RetrieveDestroyAPIView": {"GET", "DELETE"}, "RetrieveUpdateDestroyAPIView": {"GET", "PUT", "PATCH", "DELETE"},
}
_HTTP_VIEW_METHODS = ("get", "post", "put", "patch", "delete")


def _collect_view_methods(py_trees: list[tuple[bytes, Node]]) -> dict[str, set[str]]:
    """function name -> HTTP methods from `@api_view([...])` / `@require_http_methods([...])` / `@require_POST`-style
    decorators, for function-based Django views."""
    found: dict[str, set[str]] = {}
    for source, root in py_trees:
        for n in _walk_tree(root):
            if n.type != "decorated_definition":
                continue
            definition = n.child_by_field_name("definition")
            if definition is None or definition.type != "function_definition":
                continue
            name = source[definition.child_by_field_name("name").start_byte : definition.child_by_field_name("name").end_byte].decode(errors="replace")
            for dec in (c for c in n.children if c.type == "decorator"):
                text = source[dec.start_byte : dec.end_byte].decode(errors="replace")
                m = re.match(r"@(?:\w+\.)*(api_view|require_http_methods|require_safe|require_GET|require_POST)\b(.*)", text, re.S)
                if not m:
                    continue
                kind, rest = m.groups()
                if kind == "require_GET" or kind == "require_safe":
                    found.setdefault(name, set()).add("GET")
                elif kind == "require_POST":
                    found.setdefault(name, set()).add("POST")
                else:
                    listed = {x.upper() for x in re.findall(r"['\"]([A-Za-z]+)['\"]", rest)}
                    found.setdefault(name, set()).update(listed & {"GET", "POST", "PUT", "PATCH", "DELETE"})
                    if kind == "api_view" and not listed:
                        found.setdefault(name, set()).add("GET")  # DRF's default
    return found


def _view_class_methods(name: str, classes: dict[str, tuple[list[str], set[str]]], depth: int = 0) -> set[str] | None:
    """HTTP methods a class-based Django/DRF view answers: methods named get/post/... on the class or its bases, plus those
    implied by DRF generic base classes. None when the class is not in the repository."""
    if name not in classes or depth > 6:
        return None
    bases, methods = classes[name]
    out = {m.upper() for m in methods if m in _HTTP_VIEW_METHODS}
    for base in bases:
        if base in _DRF_GENERIC_VIEW_METHODS:
            out |= _DRF_GENERIC_VIEW_METHODS[base]
        else:
            out |= _view_class_methods(base, classes, depth + 1) or set()
    return out or None


def _collect_viewset_classes(py_trees: list[tuple[bytes, Node]]) -> dict[str, tuple[list[str], set[str]]]:
    """name -> (base class names, method names) of every Python class, for resolving which actions a DRF viewset has."""
    classes: dict[str, tuple[list[str], set[str]]] = {}
    for source, root in py_trees:
        for n in _walk_tree(root):
            if n.type != "class_definition":
                continue
            name_node = n.child_by_field_name("name")
            if name_node is None:
                continue
            bases: list[str] = []
            args = n.child_by_field_name("superclasses")
            for base in (args.named_children if args is not None else []):
                if base.type in ("identifier", "attribute"):
                    bases.append(source[base.start_byte : base.end_byte].decode(errors="replace").split(".")[-1])
            body = n.child_by_field_name("body")
            methods = {
                source[m.child_by_field_name("name").start_byte : m.child_by_field_name("name").end_byte].decode(errors="replace")
                for m in (body.named_children if body is not None else [])
                if m.type == "function_definition" and m.child_by_field_name("name") is not None
            }
            classes[source[name_node.start_byte : name_node.end_byte].decode(errors="replace")] = (bases, methods)
    return classes


def _viewset_actions(name: str, classes: dict[str, tuple[list[str], set[str]]], depth: int = 0) -> set[str] | None:
    """The standard DRF actions a viewset class provides, from its mixin/base classes and methods; None when the class
    is not in the repository or provides none (not guessed)."""
    if name not in classes or depth > 6:
        return None
    bases, methods = classes[name]
    actions = {m for m in methods if m in _DRF_STANDARD_ACTIONS}
    for base in bases:
        if base in _DRF_MIXIN_ACTIONS:
            actions |= _DRF_MIXIN_ACTIONS[base]
        else:
            actions |= _viewset_actions(base, classes, depth + 1) or set()
    return actions or None


def _django_regex_to_route(raw: str) -> str:
    """`^articles/(?P<slug>[-\\w]+)/favorite/?$` -> `articles/<slug>/favorite` (anchors and an optional trailing slash
    dropped, named groups as <name>, other capturing groups as <arg>; an optional non-capturing group is dropped and a
    required one kept). A quantifier written after a group goes with it. A string with no regex marker is unchanged."""
    if not any(marker in raw for marker in _DJANGO_REGEX_MARKERS):
        return raw
    text = raw.removeprefix("^").removesuffix("$").removesuffix("\\Z")
    text = text.removesuffix("/?")

    def group_end(start: int) -> int:
        depth, j = 1, start
        while j < len(text) and depth:
            if text[j] == "\\":
                j += 2
                continue
            depth += (text[j] == "(") - (text[j] == ")")
            j += 1
        return j

    def after_quantifier(j: int) -> tuple[int, str]:
        if j < len(text) and text[j] in "?*+":
            q = text[j]
            j += 1
            if j < len(text) and text[j] == "?":
                j += 1  # lazy
            return j, q
        if j < len(text) and text[j] == "{":
            close = text.find("}", j)
            if close != -1:
                return close + 1, "{"
        return j, ""

    out, i = [], 0
    while i < len(text):
        if text.startswith("(?P<", i):
            close = text.index(">", i)
            name = text[i + 4 : close]
            i, _q = after_quantifier(group_end(close + 1))
            out.append(f"<{name}>")
        elif text.startswith("(?:", i):
            end = group_end(i + 3)
            inner = text[i + 3 : end - 1]
            i, quant = after_quantifier(end)
            if quant not in ("?", "*"):
                out.append(_django_regex_to_route(inner) if any(m in inner for m in _DJANGO_REGEX_MARKERS) else inner)
        elif text[i] == "(":
            i, _q = after_quantifier(group_end(i + 1))
            out.append("<arg>")
        elif text[i] == "\\" and i + 1 < len(text):
            out.append(text[i + 1])
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _django_join(*parts: str) -> str:
    segments = [p for p in (q.strip("/") for q in parts) if p]
    path = "/" + "/".join(segments)
    return path + "/" if parts and parts[-1].endswith("/") and path != "/" else path


def _django_router_registrations(root: Node, source: bytes) -> dict[str, dict]:
    """var -> {"trailing_slash": bool, "regs": [(prefix, viewset class name)]} for DRF `router = DefaultRouter()` and
    `router.register(r"x", ViewSet)` calls."""
    routers: dict[str, dict] = {}
    for n in _walk_tree(root):
        if n.type == "assignment":
            left, right = n.child_by_field_name("left"), n.child_by_field_name("right")
            if left is not None and left.type == "identifier" and right is not None and right.type == "call":
                func = right.child_by_field_name("function")
                func_name = source[func.start_byte : func.end_byte].decode(errors="replace").split(".")[-1] if func is not None else ""
                if func_name in ("DefaultRouter", "SimpleRouter"):
                    trailing = True
                    args = right.child_by_field_name("arguments")
                    for arg in (args.named_children if args is not None else []):
                        if arg.type == "keyword_argument" and source[arg.child_by_field_name("name").start_byte : arg.child_by_field_name("name").end_byte] == b"trailing_slash":
                            trailing = source[arg.child_by_field_name("value").start_byte : arg.child_by_field_name("value").end_byte] != b"False"
                    routers[source[left.start_byte : left.end_byte].decode(errors="replace")] = {"trailing_slash": trailing, "regs": []}
    for n in _walk_tree(root):
        if n.type == "call":
            func = n.child_by_field_name("function")
            if func is not None and func.type == "attribute":
                obj, attr = func.child_by_field_name("object"), func.child_by_field_name("attribute")
                if obj is not None and attr is not None and source[attr.start_byte : attr.end_byte] == b"register":
                    var = source[obj.start_byte : obj.end_byte].decode(errors="replace")
                    args = n.child_by_field_name("arguments")
                    positional = [a for a in (args.named_children if args is not None else []) if a.type != "keyword_argument"]
                    if var in routers and len(positional) >= 2 and positional[0].type == "string":
                        routers[var]["regs"].append((_string_literal_text(positional[0], source), source[positional[1].start_byte : positional[1].end_byte].decode(errors="replace").split(".")[-1]))
    return routers


def _resolve_django_include(repo_path: Path, roots: list[Path], dotted: str) -> str | None:
    for root in roots:
        base = root / Path(*dotted.split("."))
        for candidate in (base.with_suffix(".py"), base / "__init__.py"):
            if candidate.is_file():
                return _rel(repo_path, candidate)
    return None


def _django_view_http_methods(entry: dict, classes: dict, function_methods: dict[str, set[str]]) -> set[str] | None:
    """HTTP methods of the view a Django route points at: `View.as_view()` (class methods / DRF generics),
    `ViewSet.as_view({"get": "list"})` (the mapping's keys) or a function view decorated with `@api_view([...])`."""
    handler = entry.get("handler") or ""
    mapping = re.match(r"[\w.]+\.as_view\(\s*\{(.*?)\}", handler, re.S)
    if mapping:
        methods = {k.upper() for k in re.findall(r"['\"](get|post|put|patch|delete)['\"]\s*:", mapping.group(1))}
        return methods or None
    cls = re.match(r"([\w.]+)\.as_view\(", handler)
    if cls:
        return _view_class_methods(cls.group(1).split(".")[-1], classes)
    if re.fullmatch(r"[\w.]+", handler):
        return function_methods.get(handler.split(".")[-1]) or None
    return None


def _compose_django_routes(
    endpoints: list[dict], repo_path: Path, py_parser: Parser, roots: list[Path],
    classes: dict[str, tuple[list[str], set[str]]], function_methods: dict[str, set[str]] | None = None,
) -> list[dict]:
    """Django `include("app.urls")` / `include(router.urls)` composed across files: every route of an included urls module
    gets the including route's prefix; DRF router registrations expand to their list/detail routes; regex routes become
    templates. A route whose include target cannot be found in the repository stays as an unresolved include."""
    django = [e for e in endpoints if e.get("framework") == "django"]
    if not django:
        return endpoints
    rest = [e for e in endpoints if e.get("framework") != "django"]
    by_file: dict[str, list[dict]] = {}
    for e in django:
        by_file.setdefault(e["file"], []).append(e)

    def parse_include(entry: dict) -> tuple[str, str] | None:
        handler = entry["handler"] or ""
        m = re.match(r"include\(\s*(['\"])([\w.]+)\1", handler)
        if m:
            return "module", m.group(2)
        m = re.match(r"include\(\s*(\w+)\.urls\b", handler)
        if m:
            return "router", m.group(1)
        if entry.get("unresolved") and handler == "include(...)":
            return "module", entry["path"]
        return None

    targets: dict[str, set[str]] = {}
    for file, entries in by_file.items():
        for e in entries:
            inc = parse_include(e)
            if inc and inc[0] == "module":
                target = _resolve_django_include(repo_path, roots, inc[1])
                if target:
                    targets.setdefault(file, set()).add(target)
    included = {t for ts in targets.values() for t in ts}
    router_cache: dict[str, dict] = {}

    def routers_of(file: str) -> dict:
        if file not in router_cache:
            data = (repo_path / file).read_bytes() if (repo_path / file).is_file() else b""
            router_cache[file] = _django_router_registrations(py_parser.parse(data).root_node, data) if data else {}
        return router_cache[file]

    def expand(file: str, prefix: str, depth: int) -> list[dict]:
        out: list[dict] = []
        for e in by_file.get(file, []):
            converted = _django_regex_to_route(e["path"])
            own = _django_join(prefix, converted) if prefix else converted  # no prefix: the path as written
            inc = parse_include(e)
            if inc is None:
                methods = _django_view_http_methods(e, classes, function_methods or {}) if e.get("method") == "ANY" else None
                if methods:
                    out.extend({**e, "path": own, "method": m} for m in sorted(methods))
                else:
                    out.append({**e, "path": own})
            elif inc[0] == "module":
                target = _resolve_django_include(repo_path, roots, inc[1])
                if target and depth < 8:
                    out.extend(expand(target, own, depth + 1))
                else:
                    out.append({**e, "path": own, "unresolved": True, "note": "include target is not in the repository"})
            else:
                router = routers_of(file).get(inc[1])
                if router is None:
                    out.append({**e, "path": own, "unresolved": True, "note": "router is not defined in this file"})
                    continue
                slash = "/" if router["trailing_slash"] else ""
                for reg_prefix, viewset in router["regs"]:
                    base = _django_join(own, _django_regex_to_route(reg_prefix))
                    actions = _viewset_actions(viewset, classes)
                    if actions is None:
                        out.append({**e, "path": base + slash, "method": "ANY", "handler": viewset, "unresolved": True,
                                    "note": "DRF viewset actions could not be determined"})
                        continue
                    for action, method, suffix in (
                        ("list", "GET", ""), ("create", "POST", ""), ("retrieve", "GET", "/<pk>"),
                        ("update", "PUT", "/<pk>"), ("partial_update", "PATCH", "/<pk>"), ("destroy", "DELETE", "/<pk>"),
                    ):
                        if action in actions:
                            out.append({**e, "path": base.rstrip("/") + suffix + slash, "method": method,
                                        "handler": f"{viewset}.{action}", "unresolved": False, "note": None})
        return out

    composed: list[dict] = []
    for file in by_file:
        if file not in included:
            composed.extend(expand(file, "", 0))
    return rest + composed


_NEST_VERBS = {"Get": "GET", "Post": "POST", "Put": "PUT", "Delete": "DELETE", "Patch": "PATCH", "All": "ANY", "Head": "HEAD", "Options": "OPTIONS"}


def _nest_decorator(dec: Node, source: bytes) -> tuple[str, Node | None] | None:
    """(name, arguments node) of `@Name(...)` / `@Name`, or None."""
    for child in dec.named_children:
        if child.type == "call_expression":
            func = child.child_by_field_name("function")
            if func is not None and func.type == "identifier":
                return source[func.start_byte : func.end_byte].decode(errors="replace"), child.child_by_field_name("arguments")
        if child.type == "identifier":
            return source[child.start_byte : child.end_byte].decode(errors="replace"), None
    return None


def _nest_paths(args: Node | None, source: bytes, key: str | None = None) -> list[str] | None:
    """Literal path(s) of a NestJS decorator argument: '' when there is no argument, a string, an array of strings, or
    `{ path: ... }` for @Controller; None when the value is not a literal."""
    if args is None or not args.named_children:
        return [""]
    first = args.named_children[0]
    if first.type == "object" and key:
        for pair in first.named_children:
            if pair.type == "pair":
                k = pair.child_by_field_name("key")
                if k is not None and source[k.start_byte : k.end_byte].decode(errors="replace").strip("'\"") == key:
                    return _nest_paths_value(pair.child_by_field_name("value"), source)
        return [""]
    return _nest_paths_value(first, source)


def _nest_paths_value(node: Node | None, source: bytes) -> list[str] | None:
    if node is None:
        return None
    if node.type == "string":
        return [_js_string_literal_text(node, source)]
    if node.type == "array":
        out = []
        for el in node.named_children:
            if el.type != "string":
                return None
            out.append(_js_string_literal_text(el, source))
        return out
    return None


def _extract_nestjs_routes(root: Node, source: bytes, rel_path: str, global_prefix: str = "") -> list[dict]:
    entries: list[dict] = []
    for cls in _walk_tree(root):
        if cls.type != "class_declaration":
            continue
        decorators = [c for c in cls.children if c.type == "decorator"]
        if cls.parent is not None and cls.parent.type == "export_statement":
            decorators += [c for c in cls.parent.children if c.type == "decorator"]
        controller = next((d for d in decorators if (_nest_decorator(d, source) or ("", None))[0] == "Controller"), None)
        if controller is None:
            continue
        prefixes = _nest_paths(_nest_decorator(controller, source)[1], source, key="path")
        note = None
        if prefixes is None:
            prefixes, note = [""], "@Controller path is not a string literal, not composed into this path"
        body = next((c for c in cls.children if c.type == "class_body"), None)
        if body is None:
            continue
        pending: list[Node] = []
        for member in body.children:
            if member.type == "decorator":
                pending.append(member)
                continue
            if member.type == "method_definition":
                name_node = member.child_by_field_name("name")
                handler = source[name_node.start_byte : name_node.end_byte].decode(errors="replace") if name_node is not None else "unknown"
                route_metadata = _endpoint_handler_metadata(member, source)
                guards, middleware, status_codes = [], [], []
                for scope_decorators in (pending, [child for child in cls.children if child.type == "decorator"]):
                    for scope_decorator in scope_decorators:
                        info = _nest_decorator(scope_decorator, source)
                        if info is None:
                            continue
                        args_text = source[info[1].start_byte:info[1].end_byte].decode(errors="replace") if info[1] is not None else ""
                        if info[0] in {"UseGuards", "UseInterceptors", "UsePipes"}:
                            middleware.append(info[0] + (args_text if args_text else ""))
                        if info[0] == "UseGuards":
                            guards.append(args_text or "UseGuards")
                        if info[0] == "HttpCode" and info[1] is not None:
                            status = next((arg for arg in info[1].named_children if arg.type == "number"), None)
                            if status is not None:
                                status_codes.extend(_status_literal(source[status.start_byte:status.end_byte].decode(errors="replace")))
                route_metadata["middleware"] = list(dict.fromkeys(middleware))
                route_metadata["auth"] = {"evidence": list(dict.fromkeys(guards)), "source": "NestJS guard decorator"} if guards else None
                route_metadata["status_codes"] = sorted(set(status_codes))
                for dec in pending:
                    info = _nest_decorator(dec, source)
                    if info is None or info[0] not in _NEST_VERBS:
                        continue
                    paths = _nest_paths(info[1], source)
                    unresolved = paths is None or note is not None  # a non-literal @Controller path leaves the route partial
                    for path in paths or [""]:
                        for prefix in prefixes:
                            parts = [p.strip("/") for p in (global_prefix, prefix, path) if p and p.strip("/")]
                            entries.append({
                                "method": _NEST_VERBS[info[0]], "path": "/" + "/".join(parts), "framework": "nestjs",
                                "file": rel_path, "line": dec.start_point[0] + 1, "handler": handler,
                                **route_metadata,
                                "unresolved": unresolved,
                                "note": note or ("route path is not a string literal" if unresolved else (
                                    "composed with app.setGlobalPrefix()" if global_prefix else None)),
                            })
            pending = []
    return entries


_NEST_GLOBAL_PREFIX = re.compile(r"setGlobalPrefix\(\s*['\"]([^'\"]+)['\"]")


def _nest_global_prefix(source_paths: list[Path]) -> str:
    """The `app.setGlobalPrefix('api')` prefix when the repository sets exactly one literal one, else ''."""
    found: set[str] = set()
    for path in source_paths:
        if path.suffix == ".ts":
            data = read_bytes_or_none(path)
            if data is not None and b"setGlobalPrefix" in data:
                code = re.sub(r"/\*.*?(?:\*/|\Z)|//[^\n]*", " ", data.decode(errors="ignore"), flags=re.S)  # not from a comment
                found |= set(_NEST_GLOBAL_PREFIX.findall(code))
    return next(iter(found)).strip("/") if len(found) == 1 else ""


_LOCO_APP_PREFIX = re.compile(rb"AppRoutes\s*::[^;]*\.(?:prefix|nest_prefix)\(")


def _flag_loco_app_prefixes(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """`AppRoutes::..().prefix("/api")` sits in `src/app.rs`, apart from the controllers whose routes it prefixes. Every Loco route
    under the crate (the nearest `Cargo.toml`) of such a file is marked unresolved: the prefix is not applied, not guessed."""
    def crate_of(path: Path) -> Path:
        crate = path.parent
        while crate != repo_path and not (crate / "Cargo.toml").exists() and crate.parent != crate:
            crate = crate.parent
        return crate

    crates: set[Path] = set()
    for path in source_paths:
        if path.suffix != ".rs":
            continue
        data = read_bytes_or_none(path)
        if data is not None and b"AppRoutes" in data and _LOCO_APP_PREFIX.search(data):
            crates.add(crate_of(path))
    for entry in endpoints:
        if entry.get("framework") == "loco" and not entry.get("unresolved") and crate_of(repo_path / entry["file"]) in crates:
            entry["unresolved"] = True
            entry["note"] = "the application mounts its routes under a prefix (AppRoutes ... .prefix) the rule does not follow; the path may be incomplete"


def _rails_drawn_routes(repo_path: Path, source_paths: list[Path], parser: Parser) -> tuple[list[dict], bool, list[dict]]:
    """Resolve literal Rails draw(:name) route files inside the same config directory.

    Each inclusion carries the enclosing namespace/scope into the drawn file.
    Only already-visible repository files are read, and cycles are stopped.
    """
    visible = {str(path): path for path in source_paths}
    roots = [path for path in source_paths if path.suffix == ".rb" and path.name == "routes.rb" and path.parent.name == "config"]
    result = []
    unresolved = []
    parsed = {}
    visits = 0
    truncated = False
    for root_path in roots:
        config = root_path.parent
        queue = [(root_path, [], [], frozenset())]
        while queue and len(result) < MAX_ENDPOINTS:
            visits += 1
            if visits > 5000:
                truncated = True
                break
            path, url_prefix, module_prefix, ancestors = queue.pop()
            if str(path) in ancestors:
                unresolved.append({"file": _rel(repo_path, path), "line": 1, "reason": "cyclic route include"})
                continue
            if str(path) not in parsed:
                source = read_bytes_or_none(path)
                if source is None:
                    unresolved.append({"file": _rel(repo_path, path), "line": 1, "reason": "unreadable route file"})
                    continue
                parsed[str(path)] = (source, parser.parse(source).root_node)
            source, root = parsed[str(path)]
            if path != root_path:
                rel = _rel(repo_path, path)
                for entry in _extract_rails_routes(root, source, rel):
                    entry = dict(entry)
                    if url_prefix and entry.get("path"):
                        entry["path"] = _apply_rails_url_prefix(entry["path"], url_prefix)
                    if module_prefix and entry.get("handler"):
                        entry["handler"] = _apply_rails_module_prefix(entry["handler"], module_prefix)
                    entry["note"] = (entry.get("note") + "; " if entry.get("note") else "") + "included by Rails draw"
                    result.append(entry)
            for node in _walk_tree(root):
                if node.type != "call" or _rails_call_head(node, source) != "draw":
                    continue
                # Rails.application.routes.draw is the outer DSL, not an include.
                if node.child_by_field_name("receiver") is not None:
                    continue
                args = node.child_by_field_name("arguments")
                first = args.named_children[0] if args is not None and args.named_children else None
                name = _rails_symbol_text(first, source)
                if first is not None and first.type == "string" and any(c.type == "interpolation" for c in first.named_children):
                    name = None
                if not name or not re.fullmatch(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", name):
                    unresolved.append({"file": _rel(repo_path, path), "line": node.start_point.row + 1,
                                       "reason": "dynamic or unsupported route include"})
                    continue
                target = config / "routes" / (name + ".rb")
                if str(target) not in visible:
                    unresolved.append({"file": _rel(repo_path, path), "line": node.start_point.row + 1,
                                       "reason": "route include not present or not visible"})
                    continue
                queue.append((visible[str(target)], [*url_prefix, *_rails_enclosing_url_prefix(node, source)],
                              [*module_prefix, *_rails_enclosing_module_prefix(node, source)], ancestors | {str(path)}))
        if queue:
            truncated = True
        if truncated:
            break
    return result, truncated, sorted(unresolved, key=lambda item: (item["file"], item["line"], item["reason"]))


def _axum_nested_router_candidates(repo_path: Path, source_paths: list[Path], parser: Parser, endpoints: list[dict]) -> list[dict]:
    """Associate `.nest(prefix, Type::builder())` with a unique local impl method."""
    definitions, mounts = {}, []
    for path in source_paths:
        if path.suffix != '.rs':
            continue
        source = read_bytes_or_none(path)
        if not source or (b'.nest' not in source and not (b'impl' in source and b'.route' in source)):
            continue
        root = parser.parse(source).root_node
        rel = _rel(repo_path, path)
        for node in _walk_tree(root):
            if node.type == 'impl_item':
                typ = node.child_by_field_name('type')
                body = node.child_by_field_name('body')
                if typ is None or body is None or typ.type != 'type_identifier':
                    continue
                type_name = source[typ.start_byte:typ.end_byte].decode(errors='replace')
                for method in body.named_children:
                    name = method.child_by_field_name('name') if method.type == 'function_item' else None
                    if name:
                        key = (type_name, source[name.start_byte:name.end_byte].decode(errors='replace'))
                        definitions.setdefault(key, []).append((rel, method.start_point.row + 1, method.end_point.row + 1))
            elif node.type == 'call_expression':
                fn, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
                field = fn.child_by_field_name('field') if fn and fn.type == 'field_expression' else None
                values = args.named_children if args else []
                if not field or source[field.start_byte:field.end_byte] != b'nest' or len(values) < 2 or values[0].type != 'string_literal' or values[1].type != 'call_expression':
                    continue
                target = values[1].child_by_field_name('function')
                text = source[target.start_byte:target.end_byte].decode(errors='replace') if target else ''
                match = re.fullmatch(r'([A-Za-z_]\w*)::([A-Za-z_]\w*)', text)
                if match:
                    mounts.append(((match.group(1), match.group(2)), _rust_string_literal_text(values[0], source)))
    by_file = {}
    for endpoint in endpoints:
        if endpoint.get('framework') == 'axum' and not endpoint.get('unresolved'):
            by_file.setdefault(endpoint['file'], []).append(endpoint)
    candidates = []
    seen = set()
    for key, prefix in mounts:
        targets = definitions.get(key, [])
        if len(targets) != 1 or not prefix.startswith('/'):
            continue
        file, start, end = targets[0]
        for endpoint in by_file.get(file, []):
            if not start <= endpoint['line'] <= end:
                continue
            full = prefix.rstrip('/') + '/' + endpoint['path'].lstrip('/')
            identity = (file, endpoint['line'], endpoint['method'], full)
            if identity not in seen:
                seen.add(identity)
                candidates.append({**endpoint, 'path': full, 'confidence': 'inferred',
                                   'note': 'router mount inferred from a matching builder; module identity and runtime configuration are not verified'})
    return candidates


def _aspnet_convention_prefix_candidates(source_paths: list[Path]) -> set[str]:
    """Find literal defaults passed to a controller route-prefix convention.

    Registration and class semantics are approximated; callers must label
    the resulting routes inferred, including for literal constructor inputs.
    """
    sources = []
    classes = set()
    for path in source_paths:
        if path.suffix != '.cs':
            continue
        data = read_bytes_or_none(path)
        if not data:
            continue
        text = data.decode('utf-8', 'replace')
        if 'IApplicationModelConvention' in text and 'CombineAttributeRouteModel' in text:
            classes.update(re.findall(r'\bclass\s+(\w+)', text))
        if 'Conventions' in text and 'new ' in text:
            sources.append(text)
    prefixes = set()
    for name in classes:
        pattern = re.compile(r'\bnew\s+' + re.escape(name) + r'\s*\(\s*(?:[^();]{0,300}?\?\?\s*)?"(/?[A-Za-z0-9_/-]+)"\s*\)')
        for text in sources:
            prefixes.update('/' + m.group(1).strip('/') for m in pattern.finditer(text))
    return prefixes


def _enrich_additional_framework_metadata(endpoints: list[dict], repo_path: Path, source_paths: list[Path], parsers: dict[str, Parser]) -> None:
    """Attach metadata for framework routes whose handlers are declared as ordinary language functions.

    This pass intentionally records only evidence recoverable from the handler declaration and its nearby route
    registration. Framework runtime policies (such as a globally installed middleware) remain unknown unless the
    registration text names them.
    """
    relevant = {"gin", "echo", "chi", "rails", "laravel", "aspnet_attribute", "aspnet_minimal", "actix", "axum", "ktor", "vapor",
                "fastify", "koa", "hapi", "sinatra", "symfony", "slim", "quarkus", "tornado", "aiohttp", "rocket",
                "flask_restful", "micronaut", "starlette", "spring_boot"}
    requested = [entry for entry in endpoints if entry.get("framework") in relevant]
    if not requested:
        return
    by_rel: dict[str, list[dict]] = {}
    for endpoint in requested:
        by_rel.setdefault(endpoint.get("file", ""), []).append(endpoint)
    source_map = {_rel(repo_path, path): path for path in source_paths}
    declaration_kinds = {".go": ("go", {"function_declaration"}), ".rs": ("rs", {"function_item"}),
                         ".rb": ("rb", {"method", "singleton_method"}), ".php": ("php", {"method_declaration", "function_definition"}),
                         ".cs": ("cs", {"method_declaration"}), ".kt": ("kt", {"function_declaration"}),
                         ".swift": ("swift", {"function_declaration"}), ".java": ("java", {"method_declaration"}),
                         ".py": ("py", {"function_definition"}), ".js": ("js", {"function_declaration", "method_definition"}),
                         ".mjs": ("js", {"function_declaration", "method_definition"}), ".jsx": ("js", {"function_declaration", "method_definition"}),
                         ".ts": ("ts", {"function_declaration", "method_definition"}), ".tsx": ("tsx", {"function_declaration", "method_definition"})}
    declarations: dict[tuple[str, str], list[tuple[Node, bytes]]] = {}
    roots: dict[str, tuple[bytes, Node]] = {}
    controller_index: dict[str, tuple[dict[str, list[Path]], dict[str, list[Path]]]] = {}
    controller_parses: dict[Path, tuple[bytes, Node] | None] = {}
    go_group_middleware: dict[str, dict[str, list[str]]] = {}  # per file, not per route: `Use`/`Group` middleware of a Go file
    for rel, items in by_rel.items():
        path = source_map.get(rel)
        if path is None or path.suffix.lower() not in declaration_kinds:
            continue
        parser_name, _kinds = declaration_kinds[path.suffix.lower()]
        source = read_bytes_or_none(path)
        if source is None:
            continue
        root = parsers[parser_name].parse(source).root_node
        roots[rel] = (source, root)
        for node in _walk_tree(root):
            if node.type not in _kinds:
                continue
            name_node = node.child_by_field_name("name") or node.child_by_field_name("method")
            if name_node is None:
                name_node = next((child for child in node.children if child.type in ("identifier", "simple_identifier")), None)
            if name_node is None:
                continue
            name = source[name_node.start_byte:name_node.end_byte].decode(errors="replace")
            declarations.setdefault((rel, name), []).append((node, source))

    for rel, items in by_rel.items():
        route_source = read_bytes_or_none(source_map[rel]) if rel in source_map else None
        for endpoint in items:
            framework = endpoint.get("framework")
            raw_handler = endpoint.get("handler", "")
            handler = raw_handler.rsplit(".", 1)[-1]
            expected_class = ""
            if framework == "rails" and "#" in raw_handler:
                expected_class, handler = raw_handler.rsplit("#", 1)
            elif framework == "laravel" and "@" in raw_handler:
                expected_class, handler = raw_handler.rsplit("@", 1)
            elif framework == "slim":
                slim_handler = re.search(r"([A-Za-z_]\w*)\s*::\s*class\s*\.\s*['\"]:(\w+)", raw_handler)
                if slim_handler:
                    expected_class, handler = slim_handler.groups()
            elif framework == "symfony":
                # a method controller names its action; only an invokable controller (route on the class) is `__invoke`
                handler = handler if (rel, handler) in declarations else "__invoke"
            if framework == "laravel" and not expected_class and rel in source_map:
                route_bytes = read_bytes_or_none(source_map[rel]) or b""
                route_lines = route_bytes.decode(errors="replace").splitlines()
                route_line = max(1, int(endpoint.get("line") or 1))
                route_context = "\n".join(route_lines[max(0, route_line - 2):min(len(route_lines), route_line + 2)])
                class_match = re.search(r"([\\\w]+Controller)\s*::\s*class", route_context)
                if class_match:
                    expected_class = class_match.group(1)
            candidates = declarations.get((rel, handler), [])
            resolved_handler_source = None
            if framework == "vapor" and raw_handler == "<inline handler>" and rel in roots:
                swift_source, swift_root = roots[rel]
                for call in _walk_tree(swift_root):
                    if call.type != "call_expression" or call.start_point[0] + 1 != int(endpoint.get("line") or 0):
                        continue
                    closure = next((child for child in _walk_tree(call) if child.type == "lambda_literal"), None)
                    if closure is not None:
                        metadata = _endpoint_handler_metadata(closure, swift_source, route_node=call)
                        endpoint.update({key: value for key, value in metadata.items() if value is not None})
                        endpoint["status_codes"] = sorted(set(endpoint.get("status_codes", [])) | set(metadata.get("status_codes", [])))
                        break
            if framework in ("rails", "laravel", "slim") and expected_class:
                class_base = expected_class.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
                if framework == "laravel":
                    class_base = class_base.removesuffix("::class")
                suffix = ".rb" if framework == "rails" else ".php"
                if suffix not in controller_index:  # built once per suffix, not once per route
                    by_stem: dict[str, list[Path]] = {}
                    by_full_stem: dict[str, list[Path]] = {}
                    for path in source_paths:
                        if path.suffix.lower() == suffix:
                            by_stem.setdefault(path.stem.lower().removesuffix("controller").rstrip("_"), []).append(path)
                            by_full_stem.setdefault(path.stem.lower(), []).append(path)
                    controller_index[suffix] = (by_stem, by_full_stem)
                by_stem, by_full_stem = controller_index[suffix]
                target = re.sub(r"controller$", "", class_base, flags=re.I).lower()
                file_candidates = list(dict.fromkeys([*by_stem.get(target, []), *by_full_stem.get(class_base.lower(), [])]))
                if len(file_candidates) == 1:
                    controller_path = file_candidates[0]
                    if controller_path not in controller_parses:
                        controller_source = read_bytes_or_none(controller_path)
                        controller_parses[controller_path] = None if controller_source is None else (
                            controller_source, parsers[declaration_kinds[suffix][0]].parse(controller_source).root_node)
                    parsed = controller_parses[controller_path]
                    if parsed is not None:
                        source, root = parsed
                        resolved_handler_source = source
                        kinds = declaration_kinds[suffix][1]
                        methods = []
                        for node in _walk_tree(root):
                            if node.type not in kinds:
                                continue
                            name_node = node.child_by_field_name("name") or node.child_by_field_name("method")
                            if name_node is None:
                                name_node = next((child for child in node.children if child.type in ("identifier", "simple_identifier")), None)
                            if name_node is not None and source[name_node.start_byte:name_node.end_byte].decode(errors="replace") == handler:
                                methods.append((node, source))
                        candidates = methods if len(methods) == 1 else []
            if len(candidates) == 1:
                node, handler_source = candidates[0]
                resolved_handler_source = handler_source
                route_middleware = []
                if framework in ("gin", "echo", "chi") and rel in roots:
                    go_source, go_root = roots[rel]
                    route_methods = {"gin": _GIN_VERB_METHODS | {"Any", "Handle"}, "echo": set(_GO_FRAMEWORK_VERBS["echo"]), "chi": set(_GO_FRAMEWORK_VERBS["chi"])}[framework]
                    if rel not in go_group_middleware:
                        go_group_middleware[rel] = _go_group_middleware_map(go_root, go_source)
                    group_middleware = go_group_middleware[rel]
                    if "caller" not in go_group_middleware:
                        go_group_middleware["caller"] = _go_caller_middleware(roots)
                    for call in _walk_tree(go_root):
                        if call.type != "call_expression" or call.start_point[0] + 1 != int(endpoint.get("line") or 0):
                            continue
                        function = call.child_by_field_name("function")
                        arguments = call.child_by_field_name("arguments")
                        field = function.child_by_field_name("field") if function is not None and function.type == "selector_expression" else None
                        if field is None or arguments is None:
                            continue
                        field_name = go_source[field.start_byte:field.end_byte].decode(errors="replace")
                        values = arguments.named_children
                        if framework == "echo" and field_name in ("Add", "Match"):
                            values = values[1:]  # Add(method, path, handler, ...): the method precedes the path
                        if field_name not in route_methods or not values or _go_handler_name(values, go_source, framework).rsplit(".", 1)[-1] != handler:
                            continue
                        receiver = function.child_by_field_name("operand")
                        receiver_name = go_source[receiver.start_byte:receiver.end_byte].decode(errors="replace") if receiver is not None else ""
                        scope = _go_scope(call)
                        route_middleware.extend(item for pos, item in group_middleware.get((scope, receiver_name), []) if pos < call.start_byte)
                        route_middleware.extend(_go_inherited_middleware(call, receiver_name, go_source, go_group_middleware["caller"]))
                        route_middleware.extend(match.group(1).strip() for match in re.finditer(r"\.With\(([^)]*)\)", receiver_name))
                        if field_name == "Handle":
                            values = values[1:]
                        # gin/chi/fiber: middleware sits between the path and the final handler; echo: after the handler
                        trailing = values[2:] if framework == "echo" else values[1:-1]
                        route_middleware.extend(go_source[item.start_byte:item.end_byte].decode(errors="replace") for item in trailing)
                        route_middleware = list(dict.fromkeys(_go_resolve_variables(route_middleware, go_source)))
                        break
                metadata = _endpoint_handler_metadata(node, handler_source, middleware=route_middleware, route_node=node)
                if framework == "aspnet_attribute":
                    class_node = _aspnet_enclosing_class(node)
                    attrs = [handler_source[item.start_byte:item.end_byte].decode(errors="replace") for item in _aspnet_attributes(node)]
                    if class_node is not None:
                        attrs = [handler_source[item.start_byte:item.end_byte].decode(errors="replace") for item in _aspnet_attributes(class_node)] + attrs
                    # AllowAnonymous on the class or the method bypasses every Authorize.
                    auth = ([value for value in attrs if "AllowAnonymous" in value]
                            or [value for value in attrs if re.search(r"\bAuthorize(?:Attribute)?\b", value)])
                    statuses = set()
                    for value in attrs:
                        value = re.sub(r"typeof\s*\([^)]*\)", "", value)
                        statuses.update(int(code) for code in re.findall(r"(?:Status(?:Code)?|ProducesResponseType)\s*\([^)]*?(\d{3})\s*\)", value))
                        statuses.update(int(code) for code in re.findall(r"\bProducesResponseType\s*\([^)]*?\bStatus(\d{3})[A-Za-z]*", value))
                    metadata["middleware"] = list(dict.fromkeys(metadata.get("middleware", []) + attrs))
                    metadata["auth"] = {"evidence": auth, "source": "ASP.NET authorization attribute"} if auth else None
                    metadata["status_codes"] = sorted(statuses | set(metadata.get("status_codes", [])))
                elif framework in ("actix", "axum", "rocket"):
                    before = handler_source[:node.start_byte].decode(errors="replace").rstrip()
                    annotations = []
                    while before.endswith("]"):
                        opening = before.rfind("#[")
                        if opening < 0 or before[opening + 2:].count("[") != before[opening + 2:].count("]") - 1:
                            break
                        annotation = before[opening:].splitlines()[0].strip()
                        annotations.append(annotation)
                        before = before[:opening].rstrip()
                    annotations.reverse()
                    policy = [value for value in annotations if re.search(r"auth|permission|role|guard|protect|security", value, re.I)]
                    metadata["middleware"] = list(dict.fromkeys(metadata.get("middleware", []) + policy))
                    if policy:
                        metadata["auth"] = {"evidence": policy, "source": "Rust handler policy attribute"}
                elif framework in ("micronaut", "symfony"):
                    if framework == "micronaut":
                        annotations = _java_auth_annotations(node, handler_source)
                    else:
                        # the method's own attributes plus the controller class's (header up to its body); never the rest of the file
                        owner = node.parent
                        while owner is not None and owner.type not in ("class_declaration", "program"):
                            owner = owner.parent
                        class_header = handler_source[owner.start_byte:owner.start_byte + (handler_source[owner.start_byte:owner.end_byte].find(b"{") if owner.type == "class_declaration" else 0)] if owner is not None and owner.type == "class_declaration" else b""
                        def docblock_before(position: int) -> bytes:  # `/** @Security(...) */` directly above a class or method
                            before = handler_source[:position].rstrip()
                            return before[before.rfind(b"/**"):] if before.endswith(b"*/") and b"/**" in before else b""
                        class_docblock = docblock_before(owner.start_byte) if owner is not None and owner.type == "class_declaration" else b""
                        annotation_source = (class_docblock + b"\n" + class_header + b"\n" + docblock_before(node.start_byte) + b"\n"
                                             + handler_source[node.start_byte:node.end_byte][:2500]).decode(errors="replace")
                        annotations = re.findall(r"(?:@(?:Secured|RolesAllowed|PreAuthorize|IsGranted|Security)\s*\([^\n]*\)|#\[\s*(?:IsGranted|Security)\s*\([^\n]*\])", annotation_source)
                    policy = [value for value in annotations if re.search(r"Secured|RolesAllowed|PreAuthorize|IsGranted|Security", value)]
                    if policy:
                        metadata["middleware"] = list(dict.fromkeys(metadata.get("middleware", []) + policy))
                        metadata["auth"] = {"evidence": policy, "source": f"{framework} authorization annotation"}
                for key in ("handler_end_line", "docstring", "request_type", "response_type"):
                    if metadata.get(key) is not None:
                        endpoint[key] = metadata[key]
                endpoint["status_codes"] = sorted(set(endpoint.get("status_codes", [])) | set(metadata.get("status_codes", [])))
                endpoint["middleware"] = list(dict.fromkeys(endpoint.get("middleware", []) + metadata.get("middleware", [])))
                if endpoint.get("auth") is None and metadata.get("auth"):
                    endpoint["auth"] = metadata["auth"]
                if framework == "rails" and resolved_handler_source is not None:
                    controller_text = resolved_handler_source.decode(errors="replace")
                    parent_match = re.search(r"(?m)^\s*class\s+\w+\s*<\s*([A-Z]\w*)", controller_text)
                    if parent_match:
                        parent_name = parent_match.group(1)
                        normalized_parent = re.sub(r"[^a-z]", "", parent_name.lower())
                        parents = [p for p in source_paths if p.suffix.lower() == ".rb" and re.sub(r"[^a-z]", "", p.stem.lower()) == normalized_parent]
                        if len(parents) == 1:
                            parent_source = read_bytes_or_none(parents[0])
                            if parent_source is not None:
                                controller_text = parent_source.decode(errors="replace") + "\n" + controller_text
                    callbacks = []
                    for match in re.finditer(r"(?m)^\s*(before_(?:action|filter)\s+[^\n#]+)", controller_text):
                        declaration = match.group(1).strip()
                        options = re.search(r"\b(only|except):\s*(\[[^\]]*\]|:[\w]+)", declaration)
                        if options:
                            actions = re.findall(r":([\w]+)", options.group(2))
                            if actions and ((options.group(1) == "only" and handler not in actions) or (options.group(1) == "except" and handler in actions)):
                                continue
                        callbacks.append(declaration)
                    callback_names = callbacks
                    if callback_names:
                        endpoint["middleware"] = list(dict.fromkeys(endpoint.get("middleware", []) + callback_names))
                        auth = [value for value in callbacks if re.search(r"auth|login|user|session|token|protect", value, re.I)]
                        if auth:
                            endpoint["auth"] = {"evidence": auth, "source": "Rails controller callback"}
                # Go and Ruby use line comments for handler documentation rather than /** ... */.
                if endpoint.get("docstring") is None and node.start_point[0] > 0:
                    lines = handler_source[:node.start_byte].decode(errors="replace").splitlines()
                    comments = []
                    for line in reversed(lines):
                        stripped = line.strip()
                        prefix = "//" if framework in ("gin", "echo", "chi") else "#" if framework == "rails" else ""
                        if prefix and stripped.startswith(prefix):
                            comments.append(stripped[len(prefix):].strip())
                        elif stripped:
                            break
                    if comments:
                        endpoint["docstring"] = "\n".join(reversed(comments))

            if route_source is None:
                continue
            lines = route_source.decode(errors="replace").splitlines()
            line = max(1, int(endpoint.get("line") or 1))
            context = "\n".join(lines[max(0, line - 4):min(len(lines), line + 4)])
            if framework in ("laravel", "aspnet_minimal"):
                context = _statement_around(lines, line - 1)
            if framework == "laravel":
                middleware = []
                route_tree = roots.get(rel, (None, None))[1]
                if route_tree is not None and route_source is not None:
                    route_call = next((node for node in _walk_tree(route_tree) if node.start_point[0] + 1 == line and _laravel_is_route_verb(node, route_source)), None)
                    if route_call is not None:
                        middleware.extend(_laravel_route_chain_middleware(route_call, route_source))
                        middleware.extend(_laravel_group_middleware(route_call, route_source))
                        # a closure handler (`fn () => response('ok', 200)`) states its status in the route file itself
                        closure = next((c for c in _walk_tree(route_call) if c.type in ("arrow_function", "anonymous_function", "anonymous_function_creation_expression")), None)
                        if closure is not None:
                            closure_meta = _endpoint_handler_metadata(closure, route_source, route_node=route_call)
                            endpoint["status_codes"] = sorted(set(endpoint.get("status_codes", [])) | set(closure_meta.get("status_codes", [])))
                if middleware:
                    endpoint["middleware"] = list(dict.fromkeys(endpoint.get("middleware", []) + middleware))
                    auth = [value for value in middleware if _is_auth_related_evidence(value)]
                    if auth:
                        endpoint["auth"] = {"evidence": auth, "source": "Laravel route middleware"}
            elif framework == "aspnet_minimal":
                middleware = re.findall(r"\.(RequireAuthorization|AddEndpointFilter(?:Factory)?)\s*(?:\([^)]*\))?", context)
                if middleware:
                    endpoint["middleware"] = list(dict.fromkeys(endpoint.get("middleware", []) + middleware))
                    if any(name == "RequireAuthorization" for name in middleware):
                        endpoint["auth"] = {"evidence": ["RequireAuthorization"], "source": "ASP.NET minimal route policy"}
                status_names = {"Ok": 200, "Created": 201, "Accepted": 202, "NoContent": 204, "BadRequest": 400,
                                "Unauthorized": 401, "Forbid": 403, "NotFound": 404, "Conflict": 409,
                                "UnprocessableEntity": 422, "Problem": 500}
                endpoint["status_codes"] = sorted(set(endpoint.get("status_codes", [])) | {status_names[name] for name in re.findall(r"Results\.([A-Za-z]+)", context) if name in status_names})
            elif framework in ("actix", "axum", "vapor"):
                if framework == "actix":
                    wrappers = re.findall(r"\.(?:wrap|wrap_fn)\s*\(\s*([^,)]+)", context)
                elif framework == "axum":
                    wrappers = re.findall(r"\.(?:layer|route_layer)\s*\(\s*([^,)]+)", context)
                    wrappers += re.findall(r"from_fn(?:_with_state)?\s*\(\s*([\w:]+)", context)
                else:
                    wrappers = re.findall(r"\.grouped\s*\(\s*([\w:]+)", context)
                wrappers = [value.strip() for value in wrappers if value.strip()]
                if wrappers:
                    endpoint["middleware"] = list(dict.fromkeys(endpoint.get("middleware", []) + wrappers))
                    auth = [value for value in wrappers if re.search(r"auth|login|user|session|token|guard|protect", value, re.I)]
                    if auth:
                        endpoint["auth"] = {"evidence": auth, "source": f"{framework} route middleware"}
            elif framework == "rails":
                middleware = re.findall(r"\b(authenticate|authenticated|constraints|devise_scope)\b(?:\s*\(?\s*([^\n{)]*))?", context)
                values = [name + (" " + re.sub(r"\s+do\s*$", "", tail.strip()) if tail.strip() else "") for name, tail in middleware]
                if values:
                    endpoint["middleware"] = list(dict.fromkeys(endpoint.get("middleware", []) + values))
                    auth = [value for value in values if re.search(r"auth|devise", value, re.I)]
                    if auth:
                        existing = endpoint.get("auth") or {}
                        evidence = list(dict.fromkeys(existing.get("evidence", []) + auth))
                        source = "Rails route constraint and controller callback" if existing else "Rails route constraint"
                        endpoint["auth"] = {"evidence": evidence, "source": source}


def _enrich_django_view_metadata(endpoints: list[dict], repo_path: Path, source_paths: list[Path], parser: Parser) -> None:
    """Metadata of Django function views declared in another module (`path("me/", views.me)`): the decorators on the view
    (`@permission_classes([IsAuthenticated])`, `@login_required`), its status codes and its signature types."""
    wanted = [e for e in endpoints if e.get("framework") == "django" and "." in str(e.get("handler") or "") and e.get("handler_end_line") is None]
    if not wanted:
        return
    by_stem: dict[str, list[Path]] = {}
    for path in source_paths:
        if path.suffix == ".py":
            by_stem.setdefault(path.stem, []).append(path)
    parsed: dict[Path, tuple[bytes, Node]] = {}
    for endpoint in wanted:
        module, _, function = str(endpoint["handler"]).rpartition(".")
        candidates = by_stem.get(module.rsplit(".", 1)[-1], [])
        route_dir = Path(endpoint.get("file", "")).parent
        near = [p for p in candidates if _rel(repo_path, p).startswith(str(route_dir) + "/") or route_dir == Path(".")] or candidates
        if len(near) != 1:
            continue
        view_file = near[0]
        if view_file not in parsed:
            data = read_bytes_or_none(view_file)
            if data is None:
                continue
            parsed[view_file] = (data, parser.parse(data).root_node)
        data, root = parsed[view_file]
        definitions = [n for n in root.children if (n.type == "function_definition" or (n.type == "decorated_definition" and n.child_by_field_name("definition") is not None))
                       and (n.child_by_field_name("definition") or n).child_by_field_name("name") is not None
                       and data[(n.child_by_field_name("definition") or n).child_by_field_name("name").start_byte:(n.child_by_field_name("definition") or n).child_by_field_name("name").end_byte].decode(errors="replace") == function]
        if len(definitions) != 1:
            continue
        wrapper = definitions[0]
        definition = wrapper.child_by_field_name("definition") or wrapper
        metadata = _endpoint_handler_metadata(definition, data, route_node=wrapper)
        decorators = [data[c.start_byte:c.end_byte].decode(errors="replace") for c in wrapper.children if c.type == "decorator"] if wrapper.type == "decorated_definition" else []
        metadata["middleware"] = list(dict.fromkeys(metadata.get("middleware", []) + decorators))
        for key in ("handler_end_line", "docstring", "request_type", "response_type"):
            if metadata.get(key) is not None and endpoint.get(key) is None:
                endpoint[key] = metadata[key]
        endpoint["status_codes"] = sorted(set(endpoint.get("status_codes", [])) | set(metadata.get("status_codes", [])))
        endpoint["middleware"] = list(dict.fromkeys(endpoint.get("middleware", []) + metadata["middleware"]))
        if endpoint.get("auth") is None and metadata.get("auth"):
            endpoint["auth"] = metadata["auth"]


_LARAVEL_CTOR_MIDDLEWARE = re.compile(
    r"\$this->middleware\(\s*(['\"])(?P<name>[^'\"]+)\1\s*(?:,\s*(?P<options>\[.*?\]))?\s*\)(?P<chain>(?:\s*->\s*(?:only|except)\([^)]*\))*)", re.S)


def _laravel_names(text: str) -> list[str]:
    return re.findall(r"['\"]([A-Za-z_]\w*)['\"]", text or "")


def _laravel_controller_middleware(class_source: str) -> list[tuple[str, set[str], set[str]]]:
    """`$this->middleware('auth', ['except' => 'index'])` and `$this->middleware('auth')->only('store')` in a controller
    constructor: (middleware, only-methods, except-methods)."""
    found = []
    for match in _LARAVEL_CTOR_MIDDLEWARE.finditer(class_source):
        only, except_ = set(), set()
        options = match.group("options") or ""
        for key, target in (("only", only), ("except", except_)):
            option = re.search(rf"['\"]{key}['\"]\s*=>\s*(\[[^\]]*\]|['\"][^'\"]+['\"])", options)
            if option:
                target.update(_laravel_names(option.group(1)))
        for kind, body in re.findall(r"->\s*(only|except)\(([^)]*)\)", match.group("chain") or ""):
            (only if kind == "only" else except_).update(_laravel_names(body))
        found.append((match.group("name"), only, except_))
    return found


def _enrich_laravel_controller_middleware(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Middleware a Laravel/Lumen controller attaches in its constructor applies to the routes whose action it handles."""
    wanted = [e for e in endpoints if e.get("framework") in ("laravel", "lumen") and str(e.get("handler") or "") and str(e.get("handler")) != "unknown"]
    if not wanted:
        return
    route_lines: dict[str, list[str]] = {}
    by_class: dict[str, list[Path]] = {}
    for path in source_paths:
        if path.suffix == ".php" and "Controller" in path.stem:
            by_class.setdefault(path.stem, []).append(path)
    cache: dict[Path, list] = {}
    for endpoint in wanted:
        controller, _, action = str(endpoint["handler"]).rpartition("@")
        if not controller:
            # `[ItemController::class, 'index']` keeps only the action as the handler; the class is on the route line
            rel = str(endpoint.get("file") or "")
            if rel not in route_lines:
                data = read_bytes_or_none(repo_path / rel)
                route_lines[rel] = data.decode(errors="replace").splitlines() if data else []
            named = re.search(r"([\w\\]+)::class", _statement_text(route_lines[rel], int(endpoint.get("line") or 0), 4))
            if not named:
                continue
            controller = named.group(1)
        candidates = by_class.get(controller.rsplit("\\", 1)[-1], [])
        if len(candidates) != 1:
            continue
        if candidates[0] not in cache:
            data = read_bytes_or_none(candidates[0])
            cache[candidates[0]] = _laravel_controller_middleware(data.decode(errors="replace")) if data else []
        applied = [name for name, only, except_ in cache[candidates[0]] if (not only or action in only) and action not in except_]
        if applied:
            endpoint["middleware"] = list(dict.fromkeys([*(endpoint.get("middleware") or []), *applied]))


def _statement_end(text: str, start: int) -> int:
    """Index of the `;` that ends the statement beginning at `start` (outside brackets and strings)."""
    depth, quote, i = 0, "", start
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == ";" and depth <= 0:
            return i
        i += 1
    return len(text)


def _matching_paren(text: str, open_at: int) -> int:
    depth, quote, i = 0, "", open_at
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(text)


def _slim_container_classes(texts: list[str]) -> dict[str, str]:
    """`$container['jwt'] = function ($c) { ... return new \\Slim\\Middleware\\JwtAuthentication($settings); }` -> {'jwt': 'JwtAuthentication'}."""
    classes: dict[str, str] = {}
    for text in texts:
        for match in re.finditer(r"\$\w+\[\s*['\"]([\w.\-]+)['\"]\s*\]\s*=\s*(?:function|fn)?", text):
            window = text[match.end():_statement_end(text, match.end()) + 1]
            created = re.search(r"new\s+\\?(?:[\w]+\\)*(\w+)\s*\(", window)
            if created:
                classes[match.group(1)] = created.group(1)
    return classes


def _slim_added(text: str, start: int, end: int, containers: dict[str, str]) -> list[str]:
    """Middleware named in the `->add(...)` calls of text[start:end]: `->add($jwt)` where `$jwt = $this->getContainer()->get('jwt')`,
    `->add(new Auth())`, `->add(Auth::class)`."""
    names = []
    for match in re.finditer(r"->\s*add\(\s*(.*?)\)\s*(?=->|;|$)", text[start:end], re.S):
        argument = match.group(1).strip()
        variable = re.fullmatch(r"\$(\w+)", argument)
        if variable:
            assigned = re.search(r"\$" + variable.group(1) + r"\s*=\s*[^;]*?->get\(\s*['\"]([\w.\-]+)['\"]", text)
            key = assigned.group(1) if assigned else None
            names.append(containers.get(key, key) if key else variable.group(1))
            continue
        created = re.match(r"new\s+\\?(?:\w+\\)*(\w+)", argument) or re.match(r"\\?(?:\w+\\)*(\w+)::class", argument)
        names.append(created.group(1) if created else argument)
    return names


def _enrich_slim_middleware(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Slim route middleware: `$app->get(..)->add($mw)` on the route and `$app->group(..., fn)->add($mw)` on the group."""
    wanted = [e for e in endpoints if e.get("framework") == "slim"]
    if not wanted:
        return
    containers = _slim_container_classes([data.decode(errors="replace") for p in source_paths if p.suffix == ".php"
                                          for data in [read_bytes_or_none(p)] if data and b"container" in data.lower()])
    texts: dict[str, str] = {}
    for endpoint in wanted:
        rel = endpoint.get("file", "")
        if rel not in texts:
            data = read_bytes_or_none(repo_path / rel)
            texts[rel] = data.decode(errors="replace") if data else ""
        text = texts[rel]
        line_start = 0
        for _ in range(max(1, int(endpoint.get("line") or 1)) - 1):
            line_start = text.find("\n", line_start) + 1
            if line_start == 0:
                break
        added = _slim_added(text, line_start, _statement_end(text, line_start), containers)
        for group in re.finditer(r"->\s*group\(", text):
            close = _matching_paren(text, group.end() - 1)
            if group.start() < line_start < close:
                added.extend(_slim_added(text, close, _statement_end(text, close), containers))
        if added:
            endpoint["middleware"] = list(dict.fromkeys([*(endpoint.get("middleware") or []), *added]))


_YII_AUTHENTICATORS = frozenset({"HttpBearerAuth", "HttpBasicAuth", "QueryParamAuth", "HttpHeaderAuth", "CompositeAuth", "JwtHttpBearerAuth"})


def _yii_class_chain(start: str, by_class: dict[str, list[Path]], texts: dict[Path, str]) -> list[str]:
    """Source text of a Yii controller class, then its parents (`extends`), each followed by the traits it `use`s: first wins on conflicts."""
    chain, seen, name = [], set(), start
    for _ in range(5):
        files = by_class.get(name, [])
        if len(files) != 1 or name in seen:
            break
        seen.add(name)
        if files[0] not in texts:
            data = read_bytes_or_none(files[0])
            texts[files[0]] = data.decode(errors="replace") if data else ""
        text = texts[files[0]]
        chain.append(text)
        for trait in re.findall(r"^\s*use\s+([\w\\]+)\s*;", text[text.find("class "):], re.M):
            trait_files = by_class.get(trait.rsplit("\\", 1)[-1], [])
            if len(trait_files) == 1:
                data = read_bytes_or_none(trait_files[0])
                chain.append(data.decode(errors="replace") if data else "")
        parent = re.search(r"class\s+\w+\s+extends\s+\\?(?:[\w]+\\)*(\w+)", text)
        if not parent:
            break
        name = parent.group(1)
    return chain


def _enrich_yii2_authenticator(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Yii2 `authenticator` behavior (HttpBearerAuth and friends) declared on a controller, its parents or its traits; `except` and
    `optional` name the actions that skip it."""
    wanted = [e for e in endpoints if e.get("framework") == "yii2" and e.get("controller")]
    if not wanted:
        return
    by_class: dict[str, list[Path]] = {}
    for path in source_paths:
        if path.suffix == ".php":
            by_class.setdefault(path.stem, []).append(path)
    texts: dict[Path, str] = {}
    for endpoint in wanted:
        class_name = "".join(part.capitalize() for part in re.split(r"[-_]", str(endpoint["controller"]))) + "Controller"
        chain = _yii_class_chain(class_name, by_class, texts)
        if not chain:
            continue
        authenticator = next((m.group(1) for text in chain for m in [re.search(r"['\"]authenticator['\"]\s*=>\s*\[\s*['\"]class['\"]\s*=>\s*(?:[\w\\]*\\)?(\w+)::class", text)] if m), None)
        if authenticator not in _YII_AUTHENTICATORS or any(re.search(r"unset\(\s*\$behaviors\[\s*['\"]authenticator['\"]", text) for text in chain):
            continue
        skipped: set[str] = set()
        for key in ("except", "optional"):
            for text in chain[:1] + chain[1:]:
                for match in re.finditer(r"['\"]authenticator['\"]\s*\]?\s*(?:\[\s*['\"]" + key + r"['\"]\s*\]\s*=|=>\s*\[[^\]]*?['\"]" + key + r"['\"]\s*=>)\s*\[([^\]]*)\]", text):
                    skipped.update(re.findall(r"['\"]([\w-]+)['\"]", match.group(1)))
        # `'optional' => ['options']` written beside the class in the trait
        for text in chain:
            for match in re.finditer(r"['\"]optional['\"]\s*=>\s*\[([^\]]*)\]", text):
                skipped.update(re.findall(r"['\"]([\w-]+)['\"]", match.group(1)))
        if str(endpoint.get("handler")) in skipped or endpoint.get("method") == "OPTIONS":
            continue
        if (endpoint.get("auth") or {}).get("required") is None:
            endpoint["auth"] = {"evidence": [f"authenticator: {authenticator}"], "source": "Yii2 authenticator behavior", "required": True}


def _nest_route_key(path: str) -> str:
    return re.sub(r"\{[^}/]*\}|:[A-Za-z_]\w*|\*", "{}", "/" + str(path).strip("/")).rstrip("/") or "/"


def _nest_route_targets(arguments: str) -> list[tuple[str | None, str | None, str | None]]:
    """The routes a `forRoutes(...)`/`exclude(...)` argument list names: (path, method, controller-class)."""
    targets = []
    for obj in re.findall(r"\{[^{}]*\}", arguments):
        path = re.search(r"path\s*:\s*['\"]([^'\"]*)['\"]", obj)
        method = re.search(r"method\s*:\s*(?:[\w$]+\.)*RequestMethod\.(\w+)", obj)
        targets.append((path.group(1) if path else None, method.group(1).upper() if method else "ALL", None))
    rest = re.sub(r"\{[^{}]*\}", "", arguments)
    for path in re.findall(r"['\"]([^'\"]*)['\"]", rest):
        targets.append((path, "ALL", None))
    for controller in re.findall(r"\b([A-Z]\w*Controller)\b", rest):
        targets.append((None, "ALL", controller))
    return targets


def _enrich_nest_consumer_middleware(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """`configure(consumer) { consumer.apply(AuthMiddleware).exclude(..).forRoutes(..) }` in a Nest module attaches middleware to the
    routes it names (by path and method, or by controller class), minus the excluded ones."""
    wanted = [e for e in endpoints if e.get("framework") in ("nest", "nestjs")]
    if not wanted:
        return
    rules = []
    for path in source_paths:
        if path.suffix not in (".ts", ".js") or "node_modules" in path.parts:
            continue
        data = read_bytes_or_none(path)
        if not data or b"forRoutes" not in data:
            continue
        text = data.decode(errors="replace")
        for chain in re.finditer(r"\.apply\(([^)]*)\)((?:\s*\.\s*(?:exclude|forRoutes)\((?:[^()]|\([^()]*\))*\))+)", text, re.S):
            names = [n.strip().split("(")[0] for n in chain.group(1).split(",") if n.strip()]
            include = [t for call in re.findall(r"\.\s*forRoutes\(((?:[^()]|\([^()]*\))*)\)", chain.group(2), re.S) for t in _nest_route_targets(call)]
            exclude = [t for call in re.findall(r"\.\s*exclude\(((?:[^()]|\([^()]*\))*)\)", chain.group(2), re.S) for t in _nest_route_targets(call)]
            rules.append((names, include, exclude))
    if not rules:
        return
    file_text: dict[str, str] = {}

    def applies(endpoint: dict, target: tuple) -> bool:
        path, method, controller = target
        if method not in ("ALL", None) and method != str(endpoint.get("method")).upper():
            return False
        if controller:
            rel = endpoint.get("file", "")
            if rel not in file_text:
                data = read_bytes_or_none(repo_path / rel)
                file_text[rel] = data.decode(errors="replace") if data else ""
            return re.search(r"class\s+" + re.escape(controller) + r"\b", file_text[rel]) is not None
        if path is None:
            return False
        key, want = _nest_route_key(endpoint.get("path", "")), _nest_route_key(path)
        return key == want or key.endswith(want if want != "/" else "\x00") or want == "/{}" and False

    for endpoint in wanted:
        added = [name for names, include, exclude in rules
                 if any(applies(endpoint, t) for t in include) and not any(applies(endpoint, t) for t in exclude) for name in names]
        if added:
            endpoint["middleware"] = list(dict.fromkeys([*(endpoint.get("middleware") or []), *added]))


_SPRING_REQUIRES = ("authenticated", "fullyAuthenticated", "rememberMe", "hasRole", "hasAnyRole", "hasAuthority", "hasAnyAuthority")
_SPRING_MATCHER = re.compile(
    r"\b(?:antMatchers|requestMatchers|mvcMatchers|regexMatchers)\(((?:[^()]|\([^()]*\))*)\)\s*\.\s*(permitAll|denyAll|" + "|".join(_SPRING_REQUIRES) + r")\s*\(|"
    r"\banyRequest\(\)\s*\.\s*(permitAll|denyAll|" + "|".join(_SPRING_REQUIRES) + r")\s*\(|"
    r"\bignoring\(\)\s*\.\s*(?:antMatchers|requestMatchers|mvcMatchers)\(((?:[^()]|\([^()]*\))*)\)")


def _ant_regex(pattern: str) -> re.Pattern:
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("/**", i):
            out += "(?:/.*)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "{":
            end = pattern.find("}", i)
            out += "[^/]+"
            i = end + 1 if end != -1 else len(pattern)
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(out + "/?$")


def _spring_security_rules(text: str) -> list[tuple[set[str] | None, list[re.Pattern] | None, bool, str]]:
    """Ordered request rules of a Spring Security configuration: (methods, path patterns, requires-auth, source text). Rules that
    ignore a path (`web.ignoring().antMatchers(..)`) come first, as they do at runtime; `anyRequest()` has no patterns."""
    rules = []
    for match in _SPRING_MATCHER.finditer(text):
        matcher_args, decision, any_decision, ignoring_args = match.groups()
        arguments = matcher_args if matcher_args is not None else ignoring_args
        if arguments is None:
            patterns = None
            methods = None
        else:
            method = re.search(r"\b(?:HttpMethod\.)?(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b(?!\s*['\"])", re.sub(r"['\"][^'\"]*['\"]", "", arguments))
            methods = {method.group(1)} if method else None
            paths = re.findall(r"['\"]([^'\"]*)['\"]", arguments)
            patterns = [_ant_regex(path) for path in paths] if paths else None
            if not paths and not method:
                continue
        verdict = decision or any_decision
        if ignoring_args is not None:
            required = False
        elif verdict == "denyAll":
            required = None   # nobody gets in: not an authentication requirement, but it still ends the first-match search
        else:
            required = verdict in _SPRING_REQUIRES
        rules.append((methods, patterns, required, " ".join(match.group(0).split())[:120], ignoring_args is not None))
    rules.sort(key=lambda rule: not rule[4])
    return [rule[:4] for rule in rules]


def _enrich_spring_security_config(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Spring Security `authorizeRequests()/authorizeHttpRequests()` rules, first match wins. A route whose controller method already
    carries an authorization annotation keeps that."""
    wanted = [e for e in endpoints if str(e.get("framework", "")).startswith("spring") and "graphql" not in str(e.get("framework"))
              and (e.get("auth") or {}).get("required") is None]
    if not wanted:
        return
    rules = []
    for path in source_paths:
        if path.suffix not in (".java", ".kt"):
            continue
        data = read_bytes_or_none(path)
        if data and (b"HttpSecurity" in data or b"WebSecurityCustomizer" in data) and (b"authorizeRequests" in data or b"authorizeHttpRequests" in data or b"ignoring" in data):
            rules.extend(_spring_security_rules(data.decode(errors="replace")))
    if not rules:
        return
    for endpoint in wanted:
        route = _nest_route_key(endpoint.get("path", "")) if False else "/" + str(endpoint.get("path", "")).strip("/")
        route = re.sub(r":([A-Za-z_]\w*)", "{\\1}", route)
        method = str(endpoint.get("method") or "").upper()
        for methods, patterns, required, source in rules:
            if methods and method not in methods:
                continue
            if patterns is not None and not any(p.match(route) for p in patterns):
                continue
            if required is None:
                break   # a denyAll rule matched first: a later permitAll for the same path never applies
            endpoint["auth"] = {"evidence": [source], "source": "Spring Security request rule", "required": required}
            break


_JAXRS_SECURITY = re.compile(r"@(RolesAllowed|PermitAll|DenyAll|Authenticated|PreAuthorize|Secured)\b(\s*\([^)]*\))?")


def _annotation_lines_above(lines: list[str], index: int) -> list[str]:
    found: list[str] = []
    while index >= 0 and lines[index].strip().startswith("@"):
        found.append(lines[index])
        index -= 1
    return found


def _enrich_jaxrs_security(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """JAX-RS / Quarkus resources: `@RolesAllowed`, `@Authenticated` on the method or the resource class require an authenticated caller,
    `@PermitAll` does not. The method's annotation wins over the class's."""
    wanted = [e for e in endpoints if e.get("framework") in ("jaxrs", "quarkus") and (e.get("auth") or {}).get("required") is None and e.get("file", "").endswith((".java", ".kt"))]
    if not wanted:
        return
    texts: dict[str, list[str]] = {}
    for endpoint in wanted:
        rel = endpoint["file"]
        if rel not in texts:
            data = read_bytes_or_none(repo_path / rel)
            texts[rel] = data.decode(errors="replace").splitlines() if data else []
        lines = texts[rel]
        start = max(0, int(endpoint.get("line") or 1) - 1)
        handler = str(endpoint.get("handler") or "").rsplit(".", 1)[-1]
        end = next((i for i in range(start, min(len(lines), start + 25)) if re.search(r"\b" + re.escape(handler) + r"\s*\(", lines[i]) and not lines[i].strip().startswith("@")), None)
        if end is None:
            continue
        method_text = "\n".join(_annotation_lines_above(lines, start) + lines[start:end])
        class_index = next((i for i, line in enumerate(lines) if re.match(r"\s*(?:public\s+|open\s+|final\s+|abstract\s+)*(?:class|object|interface)\s+\w+", line)), None)
        class_text = "\n".join(_annotation_lines_above(lines, class_index - 1)) if class_index else ""
        for scope, text in (("method", method_text), ("class", class_text)):
            match = _JAXRS_SECURITY.search(text)
            if not match or match.group(1) == "DenyAll":
                continue
            endpoint["auth"] = {"evidence": [match.group(0).strip()], "source": f"JAX-RS {scope} security annotation",
                                "required": match.group(1) != "PermitAll"}
            break


_GO_FUNCTION_NODES = ("function_declaration", "method_declaration", "func_literal")


def _go_scope(node: Node) -> int:
    """Start offset of the function a Go node sits in (-1 at file level): `Use`/`Group` apply within one function's body."""
    while node is not None and node.type not in _GO_FUNCTION_NODES:
        node = node.parent
    return node.start_byte if node is not None else -1


def _go_text(source: bytes, node: Node) -> str:
    return source[node.start_byte:node.end_byte].decode(errors="replace")


def _go_group_middleware_map(root: Node, source: bytes) -> dict[tuple[int, str], list[tuple[int, str]]]:
    """(function, router variable) -> [(position, middleware)] for `r.Use(m...)`, and for `g := r.Group(path, m...)` (the group
    inherits what its parent had at that point). Positions order the calls: a route only gets middleware registered before it."""
    found: dict[tuple[int, str], list[tuple[int, str]]] = {}
    for call in _walk_tree(root):
        if call.type != "call_expression":
            continue
        function, arguments = call.child_by_field_name("function"), call.child_by_field_name("arguments")
        if function is None or function.type != "selector_expression" or arguments is None:
            continue
        field, operand = function.child_by_field_name("field"), function.child_by_field_name("operand")
        if field is None or operand is None or operand.type != "identifier":
            continue
        name, scope = _go_text(source, field), _go_scope(call)
        receiver = _go_text(source, operand)
        if name == "Use":
            found.setdefault((scope, receiver), []).extend((call.start_byte, _go_text(source, item)) for item in arguments.named_children)
        elif name == "Group":
            declaration = call.parent
            assignment = declaration.parent if declaration is not None and declaration.type == "expression_list" else None
            left = assignment.child_by_field_name("left") if assignment is not None else None
            if left is None or len(left.named_children) != 1:
                continue
            group_name = _go_text(source, left.named_children[0])
            args = arguments.named_children
            if args and args[0].type in _GO_STRING_LITERALS:
                found.setdefault((scope, group_name), []).extend((call.start_byte, _go_text(source, item)) for item in args[1:])
            found.setdefault((scope, group_name), []).extend((call.start_byte, item) for pos, item in found.get((scope, receiver), []) if pos < call.start_byte)
    return found


def _go_function_params(function: Node, source: bytes) -> list[str]:
    parameters = function.child_by_field_name("parameters")
    names: list[str] = []
    for declaration in (parameters.named_children if parameters is not None else []):
        names.extend(_go_text(source, n) for n in declaration.named_children if n.type == "identifier")
    return names


def _go_caller_middleware(roots: dict) -> dict[str, list[str]]:
    """Middleware a caller already put on the router it passes to a registering function: `v1.Use(auth); UsersRegister(v1.Group("/u"))`
    -> {'UsersRegister': ['auth']}. Callers that disagree cancel out: only middleware every caller passes is inherited."""
    per_function: dict[str, list[set[str]]] = {}
    for rel, (source, root) in roots.items():
        if not rel.endswith(".go") or rel.endswith("_test.go"):  # a test registers routes bare; production callers decide
            continue
        group_map = _go_group_middleware_map(root, source)
        for call in _walk_tree(root):
            if call.type != "call_expression":
                continue
            function, arguments = call.child_by_field_name("function"), call.child_by_field_name("arguments")
            if function is None or arguments is None or not arguments.named_children:
                continue
            callee = _go_text(source, function.child_by_field_name("field")) if function.type == "selector_expression" and function.child_by_field_name("field") is not None else (
                _go_text(source, function) if function.type == "identifier" else None)
            first = arguments.named_children[0]
            if callee is None:
                continue
            scope = _go_scope(call)
            if first.type == "identifier":
                inherited = {item for pos, item in group_map.get((scope, _go_text(source, first)), []) if pos < call.start_byte}
            elif first.type == "call_expression" and first.child_by_field_name("function") is not None and first.child_by_field_name("function").type == "selector_expression":
                inner = first.child_by_field_name("function")
                operand, field = inner.child_by_field_name("operand"), inner.child_by_field_name("field")
                if operand is None or field is None or operand.type != "identifier" or _go_text(source, field) != "Group":
                    continue
                inner_args = first.child_by_field_name("arguments").named_children if first.child_by_field_name("arguments") is not None else []
                inherited = {item for pos, item in group_map.get((scope, _go_text(source, operand)), []) if pos < call.start_byte}
                inherited |= {_go_text(source, item) for item in inner_args[1:]}
            else:
                continue
            per_function.setdefault(callee, []).append(inherited)
    return {name: sorted(set.intersection(*sets)) for name, sets in per_function.items() if sets and set.intersection(*sets)}


def _go_inherited_middleware(call: Node, receiver_name: str, source: bytes, caller_map: dict[str, list[str]]) -> list[str]:
    """Middleware inherited by a route registered on a router that is a parameter of its function."""
    node = call
    while node is not None and node.type not in ("function_declaration", "method_declaration"):
        node = node.parent
    if node is None:
        return []
    name_node = node.child_by_field_name("name")
    params = _go_function_params(node, source)
    if name_node is None or not params or receiver_name != params[0]:
        return []
    return list(caller_map.get(_go_text(source, name_node), []))


def _go_resolve_variables(names: list[str], source: bytes) -> list[str]:
    """`jwt := middleware.JWT(secret); v1.Group("/u", jwt)`: a bare variable stands for the expression it was assigned."""
    text = source.decode(errors="replace")
    resolved = []
    for name in names:
        if re.fullmatch(r"[a-z_]\w*", name):
            match = re.search(r"\b" + re.escape(name) + r"\s*:?=\s*([^\n]+)", text)
            resolved.append(match.group(1).strip() if match else name)
        else:
            resolved.append(name)
    return resolved


def _echo_skipper_verdict(text: str, method: str, path: str) -> bool | None:
    """Echo `middleware.JWTWithConfig(JWTConfig{Skipper: func(c) bool { if c.Request().Method == "GET" && c.Path() != "/api/x" { return true }; return false }})`:
    the JWT check is skipped for the listed methods except the listed paths. Only that exact shape is read; anything else is unknown."""
    skipper = re.search(r"Skipper\s*:\s*func\s*\([^)]*\)\s*bool\s*\{(.*?)\n\s*\},?\s*(?:\w+\s*:|\))", text, re.S)
    if not skipper:
        return None
    body = skipper.group(1)
    methods = set(re.findall(r"Method\s*==\s*\"(\w+)\"", body))
    exceptions = re.findall(r"Path\(\)\s*!=\s*\"([^\"]+)\"", body)
    if not methods or len(re.findall(r"\breturn\b", body)) != 2 or not re.search(r"return\s+true[\s\S]*return\s+false", body):
        return None
    if method.upper() not in methods:
        return True
    return True if any(path.rstrip("/").endswith(e.rstrip("/").split("/", 2)[-1].rstrip("/")) and e.rstrip("/").split("/")[-1] == path.rstrip("/").split("/")[-1] for e in exceptions) else False


def _enrich_go_route_middleware(endpoints: list[dict], repo_path: Path, source_paths: list[Path], parser: Parser) -> None:
    """Middleware of Gin/Echo/chi routes read from the route's own call and the groups it is registered on, whether or not the handler
    itself could be resolved: scoped `Use`/`Group` calls, middleware passed in the route call, middleware the caller put on a router it
    hands to a registering function, and variables standing for a middleware expression."""
    wanted = [e for e in endpoints if e.get("framework") in ("gin", "echo", "chi") and str(e.get("file", "")).endswith(".go")]
    if not wanted:
        return
    parsed: dict[str, tuple[bytes, Node]] = {}
    for path in source_paths:
        if path.suffix == ".go":
            data = read_bytes_or_none(path)
            if data:
                parsed[_rel(repo_path, path)] = (data, parser.parse(data).root_node)
    caller_map = _go_caller_middleware(parsed)
    group_maps: dict[str, dict] = {}
    for endpoint in wanted:
        entry = parsed.get(endpoint["file"])
        if entry is None:
            continue
        source, root = entry
        framework = endpoint["framework"]
        verbs = {"gin": _GIN_VERB_METHODS | {"Any", "Handle"}, "echo": set(_GO_FRAMEWORK_VERBS["echo"]), "chi": set(_GO_FRAMEWORK_VERBS["chi"])}[framework]
        if endpoint["file"] not in group_maps:
            group_maps[endpoint["file"]] = _go_group_middleware_map(root, source)
        line = int(endpoint.get("line") or 0)
        calls = []
        for call in _walk_tree(root):
            if call.type != "call_expression" or call.start_point[0] + 1 != line:
                continue
            function, arguments = call.child_by_field_name("function"), call.child_by_field_name("arguments")
            field = function.child_by_field_name("field") if function is not None and function.type == "selector_expression" else None
            if field is not None and arguments is not None and _go_text(source, field) in verbs:
                calls.append((call, function, arguments, _go_text(source, field)))
        if len(calls) != 1:
            continue
        call, function, arguments, field_name = calls[0]
        operand = function.child_by_field_name("operand")
        receiver = _go_text(source, operand) if operand is not None else ""
        values = arguments.named_children
        if framework == "echo" and field_name in ("Add", "Match"):
            values = values[1:]
        if field_name == "Handle":
            values = values[1:]
        trailing = values[2:] if framework == "echo" else values[1:-1]
        found = [item for pos, item in group_maps[endpoint["file"]].get((_go_scope(call), receiver), []) if pos < call.start_byte]
        found += _go_inherited_middleware(call, receiver, source, caller_map)
        found += [_go_text(source, item) for item in trailing]
        found = list(dict.fromkeys(_go_resolve_variables(found, source)))
        for item in list(found):
            if "Skipper" in item and re.search(r"JWT", item):
                verdict = _echo_skipper_verdict(item, str(endpoint.get("method") or ""), str(endpoint.get("path") or ""))
                if verdict is not None and (endpoint.get("auth") or {}).get("required") is None:
                    endpoint["auth"] = {"evidence": ["middleware.JWTWithConfig with a method/path Skipper"], "source": "Echo JWT middleware with a skipper", "required": verdict}
        if found:
            endpoint["middleware"] = list(dict.fromkeys([*(endpoint.get("middleware") or []), *found]))


def _enrich_go_wrapper_middleware(endpoints: list[dict], repo_path: Path, source_paths: list[Path], parser: Parser) -> None:
    """net/http style registration where the handler argument is wrapped: `mux.Handle("GET /u", authenticate(handleUser(db), secret))`.
    A call whose function takes a handler as its first parameter is middleware; wrappers nest."""
    wanted = [e for e in endpoints if str(e.get("file", "")).endswith(".go") and e.get("framework") not in ("gin", "echo", "chi", "openapi")]
    if not wanted:
        return
    parsed: dict[str, tuple[bytes, Node]] = {}
    definitions: set[str] = set()
    for path in source_paths:
        if path.suffix == ".go":
            data = read_bytes_or_none(path)
            if data:
                parsed[_rel(repo_path, path)] = (data, parser.parse(data).root_node)
                definitions.update(re.findall(r"func\s+(\w+)\s*\(\s*\w+\s+(?:\*?[\w.]*Handler\w*|[\w.]*HandlerFunc)\b", data.decode(errors="replace")))
    if not definitions:
        return
    for endpoint in wanted:
        entry = parsed.get(endpoint["file"])
        if entry is None:
            continue
        source, root = entry
        line = int(endpoint.get("line") or 0)
        calls = [c for c in _walk_tree(root) if c.type == "call_expression" and c.start_point[0] + 1 == line
                 and c.child_by_field_name("function") is not None and c.child_by_field_name("function").type == "selector_expression"
                 and c.child_by_field_name("arguments") is not None and c.child_by_field_name("arguments").named_children]
        if len(calls) != 1:
            continue
        argument = calls[0].child_by_field_name("arguments").named_children[-1]
        found = []
        while argument is not None and argument.type == "call_expression":
            function = argument.child_by_field_name("function")
            name = _go_text(source, function) if function is not None and function.type == "identifier" else None
            args = argument.child_by_field_name("arguments")
            if name not in definitions or args is None or not args.named_children:
                break
            found.append(name)
            argument = args.named_children[0]
        if found:
            endpoint["middleware"] = list(dict.fromkeys([*(endpoint.get("middleware") or []), *found]))


def _rust_signature_types(text: str, handler: str) -> list[str] | None:
    """Parameter types of `fn handler(...)` in a Rust source text; None when the function is absent or ambiguous."""
    matches = list(re.finditer(r"\bfn\s+" + re.escape(handler) + r"\s*(?:<[^>]*>)?\s*\(", text))
    if len(matches) != 1:
        return None
    end = _matching_paren(text, matches[0].end() - 1)
    types = []
    for parameter in _split_top_level(text[matches[0].end():end]):
        _, _, annotation = parameter.partition(":")
        if annotation.strip():
            types.append(annotation.strip())
    return types


def _enrich_rust_auth_guards(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Request guards / extractors in a Rust handler's signature (Rocket `FromRequest`, Axum `FromRequestParts`, Actix `FromRequest`):
    a parameter whose type implements the trait with a body that rejects unauthenticated requests makes the route require auth. An
    `Option<Guard>` parameter is optional authentication and states nothing."""
    from .auth_resolver import _OPTIONAL, _REJECTS
    wanted = [e for e in endpoints if e.get("framework") in ("axum", "rocket", "actix") and (e.get("auth") or {}).get("required") is None
              and e.get("handler") and e.get("handler") != "unknown"]
    if not wanted:
        return
    rust_texts: dict[str, str] = {}
    for path in source_paths:
        if path.suffix == ".rs":
            data = read_bytes_or_none(path)
            if data:
                rust_texts[_rel(repo_path, path)] = data.decode(errors="replace")
    implementations: dict[str, list[str]] = {}
    for text in rust_texts.values():
        for match in re.finditer(r"impl\b[^{;]*?\bFromRequest(?:Parts)?\b[^{;]*?\bfor\s+([A-Za-z_]\w*)[^{]*\{", text):
            body = _matching_brace_text(text, match.end() - 1)
            implementations.setdefault(match.group(1), []).append(body)
    verdicts: dict[str, bool] = {}
    rejecting_functions: dict[str, bool] = {}
    for endpoint in wanted:
        handler = str(endpoint["handler"]).rsplit("::", 1)[-1]
        module = str(endpoint["handler"]).rsplit("::", 2)[-2] if "::" in str(endpoint["handler"]) else None
        candidates = [t for t in ([rust_texts.get(endpoint.get("file", ""), "")] or []) if t and _rust_signature_types(t, handler) is not None]
        if not candidates and module:  # `users::register`: the function lives in users.rs or users/mod.rs
            candidates = [t for rel, t in rust_texts.items() if re.search(r"(?:^|/)" + re.escape(module) + r"(?:/mod)?\.rs$", rel) and _rust_signature_types(t, handler) is not None]
        if len(candidates) != 1:
            continue
        types = _rust_signature_types(candidates[0], handler) or []
        body = _rust_function_body(candidates[0], handler)
        called = [name for name in dict.fromkeys(re.findall(r"\b([a-z_]\w*)\s*\(", body)) if re.search(r"auth|require|ensure|verify|protect|login|token|claims", name)
                  and not re.search(rf"\b{name}\s*\([^)]*\)\s*(?:\.ok\(\)|\.or_else|\.unwrap_or|\.is_ok|\.is_err)", body)]
        # an authentication result that is converted, defaulted or recovered (`auth.ok()`, `.then(..)`, `.or_else(..)`) is optional authentication
        for name in ([] if re.search(r"\.ok\(\)|\.then\(|\.or_else\(|unwrap_or|\.is_ok\(\)|\.is_err\(\)|\.unwrap_or_default", body) else called):
            if name not in rejecting_functions:
                bodies = [_rust_function_body(t, name) for t in rust_texts.values() if _rust_signature_types(t, name) is not None]
                rejecting_functions[name] = len(bodies) == 1 and _rust_rejects(bodies[0], rust_texts)
            if rejecting_functions[name]:
                endpoint["auth"] = {"evidence": [f"{name}(..) rejects unauthenticated requests"], "source": "Rust handler calls an authentication function", "required": True}
                break
        if (endpoint.get("auth") or {}).get("required") is not None:
            continue
        for annotation in types:
            if re.match(r"\s*Option\s*<", annotation):
                continue
            name = re.match(r"\s*(?:&\s*(?:'\w+\s*)?(?:mut\s+)?)?([A-Za-z_]\w*)\s*$", annotation.split("<")[0] if "<" in annotation and not annotation.strip().startswith(("Result", "Json")) else annotation)
            if not name or name.group(1) not in implementations:
                continue
            guard = name.group(1)
            if guard not in verdicts:
                # the guard is a type about the caller (Auth, CurrentUser, Claims) whose `from_request` can fail with a 401/403
                verdicts[guard] = bool(re.search(r"auth|user|token|session|claims|identity|principal|credential", guard, re.I)) and not _OPTIONAL.search(guard) and all(
                    _REJECTS.search(body) or re.search(r"Outcome::(?:Failure|Error)|Error::Unauthorized|ErrorUnauthorized", body) for body in implementations[guard])
            if verdicts[guard]:
                endpoint["auth"] = {"evidence": [f"request guard {guard}"], "source": "Rust request guard that rejects unauthenticated requests", "required": True}
                break


def _rust_function_body(text: str, name: str) -> str:
    match = re.search(r"\bfn\s+" + re.escape(name) + r"\s*(?:<[^>]*>)?\s*\(", text)
    if not match:
        return ""
    close = _matching_paren(text, match.end() - 1)
    brace = text.find("{", close)
    return _matching_brace_text(text, brace) if brace != -1 else ""


def _rust_rejects(body: str, rust_texts: dict[str, str], depth: int = 0) -> bool:
    """A function body that answers a missing or bad credential with an Unauthorized/Forbidden error, directly or through one helper."""
    from .auth_resolver import _REJECTS
    if _REJECTS.search(body) and re.search(r"authorization|bearer|token|credential|jwt|session", body, re.I):
        return True
    if depth >= 2:
        return False
    for name in dict.fromkeys(re.findall(r"\b([a-z_]\w*)\s*\(", body)):
        if re.search(r"auth|token|credential|bearer", name):
            bodies = [_rust_function_body(t, name) for t in rust_texts.values() if _rust_signature_types(t, name) is not None]
            if len(bodies) == 1 and bodies[0] and _rust_rejects(bodies[0], rust_texts, depth + 1):
                return True
    return False


def _matching_brace_text(text: str, open_at: int) -> str:
    depth = 0
    for i in range(open_at, min(len(text), open_at + 6000)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[open_at:i + 1]
    return text[open_at:open_at + 6000]


_DRF_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _drf_permission_verdict(classes: list[str], method: str) -> bool | None:
    """Whether a method needs authentication under a Django REST Framework `permission_classes` tuple (all must pass)."""
    if not classes:
        return None
    verdicts = []
    for name in classes:
        name = name.strip().split(".")[-1]
        if name == "AllowAny":
            verdicts.append(False)
        elif name in ("IsAuthenticated", "IsAdminUser", "DjangoModelPermissions", "DjangoObjectPermissions", "DjangoModelPermissionsOrAnonReadOnly" if False else "IsAuthenticated"):
            verdicts.append(True)
        elif name in ("IsAuthenticatedOrReadOnly", "DjangoModelPermissionsOrAnonReadOnly"):
            verdicts.append(method not in _DRF_SAFE_METHODS)
        else:
            return None  # a project permission class: its rule is not a framework fact
    return True if any(verdicts) else False


def _enrich_django_class_permissions(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """DRF class-based views and viewsets: `permission_classes = (IsAuthenticatedOrReadOnly,)` on the view class (or its project-local
    base class), else `REST_FRAMEWORK['DEFAULT_PERMISSION_CLASSES']` in settings."""
    wanted = [e for e in endpoints if e.get("framework") == "django" and (e.get("auth") or {}).get("required") is None
              and re.match(r"^(?:[a-z_]\w*\.)*[A-Z]\w*(?:\.\w+|\.as_view\(\))?$", str(e.get("handler") or ""))]
    if not wanted:
        return
    class_files: dict[str, list[tuple[str, str]]] = {}
    default: list[str] | None = None
    for path in source_paths:
        if path.suffix != ".py":
            continue
        data = read_bytes_or_none(path)
        if not data:
            continue
        text = data.decode(errors="replace")
        for match in re.finditer(r"^class\s+(\w+)\s*\(([^)]*)\)\s*:", text, re.M):
            class_files.setdefault(match.group(1), []).append((text, match.group(2)))
        setting = re.search(r"['\"]DEFAULT_PERMISSION_CLASSES['\"]\s*:\s*[(\[]([^)\]]*)[)\]]", text)
        if setting:
            default = re.findall(r"['\"]([\w.]+)['\"]", setting.group(1))

    def class_permissions(name: str, seen: set[str]) -> list[str] | None:
        if name in seen or len(class_files.get(name, [])) != 1:
            return None
        seen.add(name)
        text, bases = class_files[name][0]
        start = text.find(f"class {name}(")
        nxt = re.search(r"^class\s", text[start + 1:], re.M)
        body = text[start:start + 1 + nxt.start()] if nxt else text[start:]
        own = re.search(r"^\s+permission_classes\s*=\s*[(\[]([^)\]]*)[)\]]", body, re.M)
        if own:
            return re.findall(r"[\w.]+", own.group(1))
        if re.search(r"def\s+get_permissions\s*\(", body):
            return None
        for base in re.findall(r"[\w.]+", bases):
            found = class_permissions(base.split(".")[-1], seen)
            if found is not None:
                return found
        return None

    for endpoint in wanted:
        view = re.match(r"^(?:[a-z_]\w*\.)*([A-Z]\w*)", str(endpoint["handler"])).group(1)
        classes = class_permissions(view, set())
        if classes is None:
            classes = [c.split(".")[-1] for c in default] if default else None
        verdict = _drf_permission_verdict(classes or [], str(endpoint.get("method") or "").upper())
        if verdict is not None:
            endpoint["auth"] = {"evidence": [f"permission_classes = ({', '.join(classes or [])})"], "source": "Django REST Framework permission classes", "required": verdict}


def _statement_text(lines: list[str], line: int, limit: int = 8) -> str:
    """The source of the route call that begins at `line`, continued while its parentheses are open."""
    text, depth = "", 0
    for raw in lines[max(0, line - 1):max(0, line - 1) + limit]:
        text += raw + "\n"
        depth += raw.count("(") - raw.count(")")
        if depth <= 0:
            break
    return text


def _enrich_kotlin_dsl_auth(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Javalin route roles (`get(handler, Roles.AUTHENTICATED)`, enforced by the repository's `accessManager`) and http4k filters
    (`"/x" bind GET to tokenAuth.required().then(handler)`)."""
    wanted = [e for e in endpoints if e.get("framework") in ("javalin", "http4k") and (e.get("auth") or {}).get("required") is None]
    if not wanted:
        return
    enforcing_manager = False
    if any(e["framework"] == "javalin" for e in wanted):
        for path in source_paths:
            if path.suffix in (".kt", ".java"):
                data = read_bytes_or_none(path)
                if data and b"accessManager" in data and re.search(rb"ForbiddenResponse|UnauthorizedResponse|HttpStatus\.(?:FORBIDDEN|UNAUTHORIZED)|\b40[13]\b", data):
                    enforcing_manager = True
                    break
    files: dict[str, list[str]] = {}
    for endpoint in wanted:
        rel = endpoint.get("file", "")
        if rel not in files:
            data = read_bytes_or_none(repo_path / rel)
            files[rel] = data.decode(errors="replace").splitlines() if data else []
        statement = _statement_text(files[rel], int(endpoint.get("line") or 0))
        if endpoint["framework"] == "javalin" and enforcing_manager:
            roles = re.findall(r"\b(?:Roles?|\w*Role\w*)\.([A-Z_]+)\b", statement)
            if roles:
                open_role = any(re.search(r"ANY|ANON|PUBLIC|GUEST|OPEN|NONE|EVERYONE", role) for role in roles)
                endpoint["auth"] = {"evidence": [", ".join(f"Roles.{role}" for role in roles)], "source": "Javalin route roles enforced by accessManager", "required": not open_role}
        elif endpoint["framework"] == "http4k":
            filter_call = re.search(r"\b(\w*[Aa]uth\w*)\.(required|optional)\(\)\s*\.then\(", statement)
            if filter_call:
                endpoint["auth"] = {"evidence": [f"{filter_call.group(1)}.{filter_call.group(2)}()"], "source": "http4k authentication filter",
                                    "required": filter_call.group(2) == "required"}


def _enrich_phoenix_plugs(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Phoenix controller plugs: `plug Guardian.Plug.EnsureAuthenticated when action in [:create, :delete]` (all actions without the guard clause)."""
    wanted = [e for e in endpoints if e.get("framework") == "phoenix" and (e.get("auth") or {}).get("required") is None and "." in str(e.get("handler") or "")]
    if not wanted:
        return
    files: dict[str, str] = {}
    for path in source_paths:
        if path.suffix == ".ex":
            data = read_bytes_or_none(path)
            if data and b"use RealWorldWeb" not in data[:0] and re.search(rb"defmodule\s+[\w.]+Controller\b", data):
                files[path.stem] = data.decode(errors="replace")
    for endpoint in wanted:
        controller, _, action = str(endpoint["handler"]).rpartition(".")
        stem = re.sub(r"(?<!^)(?=[A-Z])", "_", controller.rsplit(".", 1)[-1]).lower()
        text = files.get(stem)
        if not text:
            continue
        for match in re.finditer(r"plug\(?\s*([\w.]*?(?:EnsureAuthenticated|EnsureNotAuthenticated|RequireAuth\w*))\b([^\n]*(?:\n(?![^\n]*\bplug\b)[^\n]*?){0,3}?)\bwhen\s+action\s+in\s+\[([^\]]*)\]|plug\(?\s*([\w.]*?(?:EnsureAuthenticated|EnsureNotAuthenticated))\s*\)?\s*$", text, re.M):
            name = match.group(1) or match.group(4)
            actions = re.findall(r":(\w+)", match.group(3) or "")
            if actions and action not in actions:
                continue
            endpoint["auth"] = {"evidence": [name], "source": "Phoenix controller plug", "required": "EnsureNot" not in name}
            break


def _enrich_drash_services(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Drash resource `services = { "POST": [authService] }`: the services that run before that HTTP method, named by the class they instantiate."""
    wanted = [e for e in endpoints if e.get("framework") == "drash"]
    if not wanted:
        return
    texts: dict[str, str] = {}
    for endpoint in wanted:
        rel = endpoint.get("file", "")
        if rel not in texts:
            data = read_bytes_or_none(repo_path / rel)
            texts[rel] = data.decode(errors="replace") if data else ""
        text = texts[rel]
        block = re.search(r"\bservices\s*=\s*\{((?:[^{}]|\{[^{}]*\})*)\}", text)
        if not block:
            continue
        method = str(endpoint.get("method") or "").upper()
        for verb, names in re.findall(r"['\"]?(\w+)['\"]?\s*:\s*\[([^\]]*)\]", block.group(1)):
            if verb.upper() not in (method, "ALL"):
                continue
            added = []
            for variable in re.findall(r"\w+", names):
                created = re.search(r"\b" + re.escape(variable) + r"\s*=\s*new\s+(\w+)", text)
                added.append(created.group(1) if created else variable)
            if added:
                endpoint["middleware"] = list(dict.fromkeys([*(endpoint.get("middleware") or []), *added]))


def _enrich_moleculer_action_auth(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Moleculer actions with `auth: "required"` are enforced by the API gateway's `authorize()` hook when it rejects on that value."""
    wanted = [e for e in endpoints if e.get("framework") == "moleculer" and (e.get("auth") or {}).get("required") is None and "." in str(e.get("handler") or "")]
    if not wanted:
        return
    services: dict[str, str] = {}
    gateway_enforces = False
    for path in source_paths:
        if path.suffix != ".js":
            continue
        data = read_bytes_or_none(path)
        if not data:
            continue
        text = data.decode(errors="replace")
        name = re.search(r"\bname\s*:\s*['\"]([\w.-]+)['\"]", text)
        if name and "actions" in text:
            services[name.group(1)] = text
        if re.search(r"action\.auth\s*==+\s*['\"]required['\"]", text) and re.search(r"Unauthori[sz]ed|40[13]", text, re.I):
            gateway_enforces = True
    if not gateway_enforces:
        return
    for endpoint in wanted:
        service, _, action = str(endpoint["handler"]).rpartition(".")
        text = services.get(service)
        match = re.search(r"\b" + re.escape(action) + r"\s*:\s*\{", text or "")
        if not match:
            continue
        block = text[match.end():match.end() + 700]
        block = block[:block.find("handler")] if "handler" in block else block
        declared = re.search(r"\bauth\s*:\s*['\"](required|optional)['\"]", block)
        if declared:
            endpoint["auth"] = {"evidence": [f'auth: "{declared.group(1)}"'], "source": "Moleculer action auth enforced by the gateway authorize hook",
                                "required": declared.group(1) == "required"}


def _enrich_masonite_middleware(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Masonite routes: `Get(..).middleware('auth')` on the route and `RouteGroup([..], middleware=('auth',), prefix=..)` on its group."""
    wanted = [e for e in endpoints if e.get("framework") == "masonite"]
    if not wanted:
        return
    texts: dict[str, str] = {}
    for endpoint in wanted:
        rel = endpoint.get("file", "")
        if rel not in texts:
            data = read_bytes_or_none(repo_path / rel)
            texts[rel] = data.decode(errors="replace") if data else ""
        text = texts[rel]
        lines = text.splitlines(keepends=True)
        line = max(1, int(endpoint.get("line") or 1))
        offset = sum(len(item) for item in lines[:line - 1])
        found = re.findall(r"\.middleware\(\s*['\"]([\w.:-]+)['\"]", _statement_text([item.rstrip("\n") for item in lines], line, 4))
        for group in re.finditer(r"Group\(", text):
            close = _matching_paren(text, group.end() - 1)
            if group.start() < offset < close:
                # only the group's own keyword arguments, after its list of routes (a nested group's belong to that group)
                bracket = text.find("[", group.end())
                depth, end = 0, bracket
                while bracket != -1 and end < close:
                    depth += text[end] == "["
                    depth -= text[end] == "]"
                    if depth == 0:
                        break
                    end += 1
                header = text[end:close] if bracket != -1 else ""
                for option in re.findall(r"\bmiddleware\s*=\s*[(\[]([^)\]]*)[)\]]", header):
                    found.extend(re.findall(r"['\"]([\w.:-]+)['\"]", option))
        if found:
            endpoint["middleware"] = list(dict.fromkeys([*(endpoint.get("middleware") or []), *found]))


def _enrich_play_action_builders(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Scala Play SIRD routes (`case POST(p"/articles") => articleController.create`): the action builder the controller method is built
    with (`authenticatedAction.async { .. }`) is the route's middleware, named by its constructor-parameter type."""
    wanted = [e for e in endpoints if e.get("framework") == "play" and str(e.get("file", "")).endswith(".scala")]
    if not wanted:
        return
    controllers: dict[str, str] = {}
    for path in source_paths:
        if path.suffix == ".scala" and "Controller" in path.stem:
            data = read_bytes_or_none(path)
            if data:
                controllers[path.stem] = data.decode(errors="replace")
    files: dict[str, list[str]] = {}
    for endpoint in wanted:
        rel = endpoint["file"]
        if rel not in files:
            data = read_bytes_or_none(repo_path / rel)
            files[rel] = data.decode(errors="replace").splitlines() if data else []
        lines = files[rel]
        start = max(0, int(endpoint.get("line") or 1) - 1)
        end = next((i for i in range(start + 1, min(len(lines), start + 12)) if re.match(r"\s*case\s", lines[i])), min(len(lines), start + 12))
        call = re.search(r"=>\s*(\w+)\.(\w+)", " ".join(lines[start:end]))
        if not call:
            continue
        controller = controllers.get(call.group(1)[:1].upper() + call.group(1)[1:])
        if not controller:
            continue
        definition = re.search(r"def\s+" + re.escape(call.group(2)) + r"\b[^=]*=\s*\{?\s*(\w+)\s*\.\s*(?:async|apply)\b", controller)
        if not definition:
            continue
        builder = re.search(r"\b" + re.escape(definition.group(1)) + r"\s*:\s*(\w+)", controller)
        if builder:
            endpoint["middleware"] = list(dict.fromkeys([*(endpoint.get("middleware") or []), builder.group(1)]))


def _enrich_aspect_annotations(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """A project annotation on a handler (`@ApiKeySecured`) that an `@Aspect` class enforces by answering 401/403: required, unless the
    annotation is switched off at the use site (`mandatory = false`) or its default is off."""
    from .auth_resolver import _REJECTS
    wanted = [e for e in endpoints if str(e.get("framework", "")).startswith("spring") and (e.get("auth") or {}).get("required") is None
              and str(e.get("file", "")).endswith((".kt", ".java"))]
    if not wanted:
        return
    enforced: dict[str, bool] = {}
    for path in source_paths:
        if path.suffix not in (".kt", ".java"):
            continue
        data = read_bytes_or_none(path)
        if not data or b"@Aspect" not in data:
            continue
        text = data.decode(errors="replace")
        if not _REJECTS.search(text) or not re.search(r"authorization|token|api[_-]?key|credential", text, re.I):
            continue
        for name in re.findall(r"@([A-Z]\w+)", re.sub(r"@(?:Aspect|Component|Around|Before|After|Pointcut|Throws|Autowired|Override|Service)\b", "", text)):
            enforced[name] = True
        for name in re.findall(r"\b([A-Z]\w+)::class\.java", text):
            enforced[name] = True
    if not enforced:
        return
    defaults: dict[str, bool | None] = {}
    for path in source_paths:
        if path.suffix in (".kt", ".java"):
            data = read_bytes_or_none(path)
            if data and b"annotation class" in data or data and b"@interface" in data:
                for match in re.finditer(r"annotation\s+class\s+(\w+)\s*\(([^)]*)\)|@interface\s+(\w+)", data.decode(errors="replace")):
                    name = match.group(1) or match.group(3)
                    flag = re.search(r"(?:mandatory|required)\s*:\s*Boolean\s*=\s*(true|false)", match.group(2) or "")
                    defaults[name] = (flag.group(1) == "true") if flag else True
    files: dict[str, list[str]] = {}
    for endpoint in wanted:
        rel = endpoint["file"]
        if rel not in files:
            data = read_bytes_or_none(repo_path / rel)
            files[rel] = data.decode(errors="replace").splitlines() if data else []
        lines = files[rel]
        start = max(0, int(endpoint.get("line") or 1) - 1)
        above = "\n".join(lines[start:start + 1] + _annotation_lines_above(lines, start - 1) + _annotation_lines_above(lines, start))
        for name, arguments in re.findall(r"@([A-Z]\w+)(\([^)]*\))?", above):
            if name in enforced and name in defaults:
                switched = re.search(r"(?:mandatory|required)\s*=\s*(true|false)", arguments)
                required = (switched.group(1) == "true") if switched else bool(defaults[name])
                endpoint["auth"] = {"evidence": [f"@{name}{arguments}"], "source": "project annotation enforced by an aspect that answers 401/403", "required": required}
                break


def _enrich_vapor_middlewares(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Vapor route tables: `.init(method: .get, paths: [..], closure: h, middlewares: [authMiddleware])` where the variable holds
    `AuthMiddleware()`; the type is the middleware."""
    wanted = [e for e in endpoints if e.get("framework") == "vapor" and str(e.get("file", "")).endswith(".swift")]
    if not wanted:
        return
    files: dict[str, str] = {}
    for endpoint in wanted:
        rel = endpoint["file"]
        if rel not in files:
            data = read_bytes_or_none(repo_path / rel)
            files[rel] = data.decode(errors="replace") if data else ""
        text = files[rel]
        lines = text.splitlines()
        statement = _statement_text(lines, int(endpoint.get("line") or 0), 4)
        block = re.search(r"\bmiddlewares\s*:\s*\[([^\]]*)\]", statement)
        if not block:
            continue
        found = []
        for name in re.findall(r"[A-Za-z_]\w*", block.group(1)):
            created = re.search(r"\b(?:let|var)\s+" + re.escape(name) + r"\s*(?::\s*\w+\s*)?=\s*([A-Z]\w*)\s*\(", text)
            found.append(created.group(1) if created else name)
        if found:
            endpoint["middleware"] = list(dict.fromkeys([*(endpoint.get("middleware") or []), *found]))


def _enrich_http4s_authed_routes(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """http4s `AuthedRoutes.of[User, F] { case GET -> Root / "x" as user => .. }`: every route in that block is served only to an
    authenticated user (the AuthMiddleware wrapping it rejects the rest)."""
    wanted = [e for e in endpoints if str(e.get("file", "")).endswith(".scala") and e.get("framework") in ("http4s", "play_http4s") and (e.get("auth") or {}).get("required") is None]
    if not wanted:
        return
    files: dict[str, str] = {}
    for endpoint in wanted:
        rel = endpoint["file"]
        if rel not in files:
            data = read_bytes_or_none(repo_path / rel)
            files[rel] = data.decode(errors="replace") if data else ""
        text = files[rel]
        offset = sum(len(item) for item in text.splitlines(keepends=True)[:max(0, int(endpoint.get("line") or 1) - 1)])
        for block in re.finditer(r"AuthedRoutes\.of(?:\[[^\]]*\])?\s*\{", text):
            end = _matching_brace_text(text, block.end() - 1)
            if block.end() - 1 <= offset <= block.end() - 1 + len(end):
                endpoint["auth"] = {"evidence": ["AuthedRoutes.of"], "source": "http4s AuthedRoutes block", "required": True}
                break


def _utilmeta_optional_user(repo_path: Path, source_paths: list[Path], method: str, route: str, client_file: str) -> bool:
    """True when a UtilMeta API class mounted at `route` declares `method` with an `Optional[...] = X.user_config` user."""
    tail = route.strip("/")
    if not tail:
        return False
    for path in source_paths:
        if path.suffix != ".py" or _rel(repo_path, path) == client_file:
            continue
        data = read_bytes_or_none(path)
        if not data or b"user_config" not in data:
            continue
        text = data.decode(errors="replace")
        for mounted in re.finditer(r"@api\.route\(\s*['\"]/?" + re.escape(tail) + r"/?['\"]\s*\)\s*class\s+\w+[^\n]*:(.*?)(?=\n@api\.route|\nclass\s|\Z)", text, re.S):
            if re.search(r"@api\." + method.lower() + r"\b\s*(?:\([^)]*\))?\s*(?:async\s+)?def\s+\w+\([^)]*Optional\[[^\]]+\]\s*=\s*\w+\.user_config", mounted.group(1)):
                return True
    return False


def _enrich_python_decorator_security(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Python route decorators that carry an OpenAPI-style `security=[{"jwt": [..]}]` argument (UtilMeta and generated clients): a
    non-empty list means the operation needs credentials, `security=[]` means none. UtilMeta handlers whose signature takes the
    configured user (`user: User = API.user_config`) require that user unless the annotation is `Optional`."""
    wanted = [e for e in endpoints if str(e.get("file", "")).endswith(".py") and (e.get("auth") or {}).get("required") is None
              and e.get("framework") in ("flask", "flask_or_fastapi", "fastapi")]
    if not wanted:
        return
    files: dict[str, list[str]] = {}
    for endpoint in wanted:
        rel = endpoint["file"]
        if rel not in files:
            data = read_bytes_or_none(repo_path / rel)
            files[rel] = data.decode(errors="replace").splitlines() if data else []
        lines = files[rel]
        start = max(0, int(endpoint.get("line") or 1) - 1)
        statement = _statement_text(lines, start + 1, 8)
        head = re.split(r"\n\s*(?:async\s+)?def\s", statement, maxsplit=1)
        security = re.search(r"\bsecurity\s*=\s*\[(.*?)\]\s*[,)]", head[0], re.S)
        if security:
            required = bool(security.group(1).strip())
            if required and _utilmeta_optional_user(repo_path, source_paths, str(endpoint.get("method") or ""), str(endpoint.get("path") or ""), rel):
                required = False  # a generated client declares `security` for every user-aware operation; the API takes the user as Optional
            endpoint["auth"] = {"evidence": [f"security=[{security.group(1).strip()}]"], "source": "decorator security requirement", "required": required}
            continue
        signature = ""
        first = next((i for i in range(start, min(len(lines), start + 6)) if re.match(r"\s*(?:async\s+)?def\s", lines[i])), None)
        for index in range(first if first is not None else start, min(len(lines), (first or start) + 6)):
            if index > (first or start) and re.match(r"\s*(?:@|(?:async\s+)?def\s|class\s)", lines[index]):
                break
            signature += lines[index] + "\n"
            if re.search(r"\)\s*(?:->[^:]+)?:\s*(?:#.*)?$|:\s*pass\s*$", lines[index]):
                break
        if first is None:
            signature = ""
        configured = re.search(r"\b\w+\s*:\s*([^=,]+?)\s*=\s*\w+\.user_config\b", signature)
        if configured:
            endpoint["auth"] = {"evidence": [configured.group(0).strip()], "source": "handler requires the configured user", "required": False if re.match(r"Optional\b|.*\|\s*None", configured.group(1).strip()) else True}


_JAVA_METHOD = re.compile(r"(?:^|\n)[ \t]*(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|protected|private|static|final|synchronized|override|open|suspend)\s+)*(?:fun\s+|[\w<>\[\],.? ]+?\s+)(\w+)\s*\([^;{}]*?\)\s*(?:throws\s+[\w., ]+)?(?::\s*[\w<>?.]+\s*)?\{")
_AUTH_GATE_THROW = re.compile(r"throw\s+(?:new\s+)?\w*(?:NotAuthenticated|Unauthenticated|Unauthorized|AuthenticationRequired|NotLoggedIn)\w*", re.I)


def _enrich_java_gate_calls(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """A JVM handler (or the class implementing its interface) that calls, within three hops through uniquely named methods, a
    "gate" method (`authorization.requireLogin()`) which throws a not-authenticated exception when there is no principal."""
    wanted = [e for e in endpoints if str(e.get("file", "")).endswith((".java", ".kt")) and (e.get("auth") or {}).get("required") is None
              and e.get("handler") and e.get("handler") != "unknown" and e.get("framework") in ("jaxrs", "spring", "micronaut", "javalin", "quarkus", "helidon")]
    if not wanted:
        return
    methods: dict[str, list[tuple[str, str]]] = {}
    texts: dict[str, str] = {}
    for path in source_paths:
        if path.suffix not in (".java", ".kt") or "/test/" in str(path):
            continue
        data = read_bytes_or_none(path)
        if not data or len(data) > 400_000:
            continue
        text = data.decode(errors="replace")
        rel = _rel(repo_path, path)
        texts[rel] = text
        for match in _JAVA_METHOD.finditer(text):
            if match.group(1) in ("if", "for", "while", "switch", "catch", "synchronized", "return", "new"):
                continue
            methods.setdefault(match.group(1), []).append((rel, _matching_brace_text(text, match.end() - 1)))
    gates = {name for name, defs in methods.items() if defs and all(_AUTH_GATE_THROW.search(body) and re.search(r"null|principal|authenticated|loggedIn|token|user", body, re.I) for _, body in defs)}
    if not gates:
        return
    for endpoint in wanted:
        handler = str(endpoint["handler"])
        iface = Path(endpoint["file"]).stem
        starts = [body for rel, body in methods.get(handler, []) if rel == endpoint["file"] or re.search(r"(?:implements|extends|:)\s*[\w, .<>]*\b" + re.escape(iface) + r"\b", texts.get(rel, ""))]
        seen: set[tuple[str, str]] = set()
        frontier = [(body, texts.get(rel, "")) for rel, body in methods.get(handler, []) if rel == endpoint["file"] or re.search(r"(?:implements|extends|:)\s*[\w, .<>]*\b" + re.escape(iface) + r"\b", texts.get(rel, ""))]
        found = False
        for _ in range(4):
            nxt: list[tuple[str, str]] = []
            for body, owner_text in frontier:
                for receiver, name in re.findall(r"\b(?:(\w+)\.)?(\w+)\s*\(", body):
                    if name in gates:
                        endpoint["auth"] = {"evidence": [f"{name}() throws when unauthenticated"], "source": "handler reaches an authentication gate", "required": True}
                        found = True
                        break
                    candidates: list[tuple[str, str]] = []
                    declared = re.search(r"\b([A-Z]\w*)(?:<[^>]*>)?\s+" + re.escape(receiver) + r"\b", owner_text) if receiver else None
                    if declared:
                        kind = declared.group(1)
                        for rel, body2 in methods.get(name, []):
                            if re.search(r"(?:implements|extends|:)\s*[\w, .<>]*\b" + re.escape(kind) + r"\b", texts.get(rel, "")) or Path(rel).stem == kind:
                                candidates.append((body2, texts.get(rel, "")))
                    elif not receiver and len(methods.get(name, [])) == 1 and name != handler:
                        rel, body2 = methods[name][0]
                        candidates.append((body2, texts.get(rel, "")))
                    for candidate in candidates:
                        key = (name, candidate[0][:80])
                        if key not in seen:
                            seen.add(key)
                            nxt.append(candidate)
                if found:
                    break
            if found or not nxt:
                break
            frontier = nxt


def _enrich_principal_dereference(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """A route a Spring Security rule permits for everyone, whose handler takes an `@AuthenticationPrincipal` and uses it without a null
    check, only works for signed-in callers; the two sources disagree, so the verdict is withdrawn."""
    wanted = [e for e in endpoints if str(e.get("framework", "")).startswith("spring") and (e.get("auth") or {}).get("required") is False and str(e.get("file", "")).endswith((".java", ".kt"))]
    files: dict[str, list[str]] = {}
    for endpoint in wanted:
        rel = endpoint["file"]
        if rel not in files:
            data = read_bytes_or_none(repo_path / rel)
            files[rel] = data.decode(errors="replace").splitlines() if data else []
        lines = files[rel]
        start = max(0, int(endpoint.get("line") or 1) - 1)
        end = int(endpoint.get("handler_end_line") or 0) or start + 12
        block = "\n".join(lines[start:min(len(lines), max(end, start + 3))])
        named = re.search(r"@AuthenticationPrincipal(?:\([^)]*\))?\s+(?!@Nullable|Optional)[\w<>.]+\s+(\w+)", block)
        if not named or re.search(r"@Nullable|Optional<", block[:block.find(named.group(1))]):
            continue
        name = named.group(1)
        if re.search(r"\b" + name + r"\s*\.", block) and not re.search(r"\b" + name + r"\s*[!=]=\s*null|Objects\.(?:isNull|nonNull)\(\s*" + name, block):
            endpoint["auth"] = {"evidence": [f"@AuthenticationPrincipal {name} is dereferenced without a null check although a request rule is open to everyone"],
                                "source": "security rule and handler disagree", "required": None}


def _add_extra_framework_routes(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Routes of frameworks whose shape the declarative rules cannot describe (file routing, annotations, XML or DSL tables, tree
    routers), added unless another extractor already listed the same method, path and file."""
    seen = {(e.get("method"), str(e.get("path", "")).rstrip("/"), e.get("file")) for e in endpoints}
    # the default `controller/action` route of a Yii2 action is only the answer when the application lists no URL rules of its own
    # (per application: a repository can hold several, and only the one that lists rules loses its default routes)
    def yii_app(rel: str) -> str:
        parts = PurePosixPath(str(rel)).parts
        cut = next((i for i, part in enumerate(parts) if part in ("controllers", "config", "modules", "commands")), max(len(parts) - 1, 0))
        return "/".join(parts[:cut])

    yii_rule_apps = {yii_app(e.get("file", "")) for e in endpoints if str(e.get("framework", "")).startswith("yii")}
    # `server/api/x.get.ts` is a route only in a Nitro (or h3) project; Nuxt projects are listed by their own rule
    nitro_repo = any(
        p.name.startswith("nitro.config") or (p.name == "package.json" and re.search(rb'"(?:nitropack|nitro|h3)"', read_bytes_or_none(p) or b""))
        for p in repo_path.glob("*") if p.is_file()
    )
    for path in source_paths:
        if not _extra_wants(path.suffix):
            continue
        try:
            if path.stat().st_size > 1_500_000:
                continue
        except OSError:
            continue
        data = read_bytes_or_none(path)
        if not data:
            continue
        rel = _rel(repo_path, path)
        for entry in extract_extra_routes(data.decode(errors="replace"), rel, path.suffix):
            key = (entry["method"], entry["path"].rstrip("/"), entry["file"])
            if key in seen or (entry["framework"] == "yii2" and yii_app(entry["file"]) in yii_rule_apps) or (entry["framework"] == "nitro" and not nitro_repo):
                continue
            seen.add(key)
            endpoints.append(entry)
    _refine_extra_framework_routes(endpoints, repo_path, source_paths)


def _refine_extra_framework_routes(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Narrow what the text readers could not say alone: the verbs a Restlet resource class answers, the Hertz label on Gin-shaped routes,
    and the conventions (web2py, Grails) that a repository's own routing file can rewrite."""
    # Restlet: `router.attach("/items", ItemResource.class)` answers the verbs the resource class declares
    by_stem: dict[str, list[Path]] = {}
    restlet = [e for e in endpoints if e.get("framework") == "restlet" and e.get("method") == "ANY"]
    if restlet:
        for path in source_paths:
            if path.suffix == ".java":
                by_stem.setdefault(path.stem, []).append(path)
        for endpoint in restlet:
            candidates = by_stem.get(str(endpoint.get("handler")), [])
            if len(candidates) != 1:
                continue
            data = read_bytes_or_none(candidates[0])
            if not data:
                continue
            text = data.decode(errors="replace")
            verbs = list(dict.fromkeys(
                [m.group(1).upper() for m in re.finditer(r"@(Get|Post|Put|Delete|Patch|Options|Head)\b", text)]
                + [m.group(1).upper() for m in re.finditer(r"public\s+[\w<>\[\]., ?]+\s+(get|post|put|delete|patch)\s*\(", text)]))
            if verbs:
                endpoint["method"] = verbs[0]
                endpoint["note"] = None
                for verb in verbs[1:]:
                    endpoints.append({**endpoint, "method": verb})
    # Wicket: `mountPage("admin", AdminPage.class)` — the page class carries `@AuthorizeInstantiation(...)` when it is guarded
    wicket = [e for e in endpoints if e.get("framework") == "wicket" and (e.get("auth") or {}).get("required") is None and e.get("handler") not in (None, "unknown")]
    if wicket:
        pages: dict[str, list[Path]] = {}
        for path in source_paths:
            if path.suffix == ".java":
                pages.setdefault(path.stem, []).append(path)
        for endpoint in wicket:
            files = pages.get(str(endpoint["handler"]), [])
            if len(files) != 1:
                continue
            data = read_bytes_or_none(files[0])
            if not data:
                continue
            text = data.decode(errors="replace")
            decl = re.search(r"\bclass\s+" + re.escape(str(endpoint["handler"])) + r"\b", text)
            guard = re.search(r"@AuthorizeInstantiation\(([^)]*)\)\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:public\s+|final\s+|abstract\s+)*$", text[max(0, decl.start() - 400): decl.start()].rstrip() + "") if decl else None
            if not guard and decl:
                # Only the unbroken run of annotations written directly above this class: one on an earlier class, or on an
                # unrelated statement, is separated from it by that class's body or a semicolon and is not ours.
                tail = text[max(0, decl.start() - 600): decl.start()].rstrip()
                run = re.search(r"(?:@\w+(?:\((?:[^()]|\([^()]*\))*\))?\s*)+(?:(?:public|final|abstract)\s*)*$", tail)
                guard = re.search(r"@AuthorizeInstantiation\(([^)]*)\)", run.group(0)) if run else None
            if guard:
                endpoint["auth"] = {"evidence": [f"{endpoint['handler']}: @AuthorizeInstantiation({guard.group(1).strip()[:40]})"], "source": "Wicket authorization annotation", "required": True}
    # Hertz serves the Gin-shaped `h.GET("/x", handler)`; label the routes from files that import it
    hertz_files: dict[str, bool] = {}
    for endpoint in endpoints:
        if endpoint.get("framework") in ("gin",) and str(endpoint.get("file", "")).endswith(".go"):
            rel = endpoint["file"]
            if rel not in hertz_files:
                data = read_bytes_or_none(repo_path / rel)
                hertz_files[rel] = bool(data and b"cloudwego/hertz" in data)
            if hertz_files[rel]:
                endpoint["framework"] = "hertz"
    # web2py: a `routes.py` (routes_in / routes_out) rewrites the default /app/controller/function URLs
    web2py = [e for e in endpoints if e.get("framework") == "web2py"]
    if web2py and any(p.name in ("routes.py", "routes.example.py") and b"routes_in" in (read_bytes_or_none(p) or b"") and not p.name.endswith("example.py") for p in source_paths):
        for endpoint in web2py:
            endpoint["unresolved"] = True
            endpoint["note"] = (endpoint.get("note") or "") + "; this application has a routes.py that can rewrite the URL"
    # Grails: `/$controller/$action?/$id?` is a default mapping; without it in UrlMappings the convention route is not served
    grails = [e for e in endpoints if e.get("framework") == "grails" and "reachable at /controller/action" in str(e.get("note") or "")]
    if grails:
        mappings = [p for p in source_paths if p.name in ("UrlMappings.groovy",)]
        texts = [(read_bytes_or_none(p) or b"").decode(errors="replace") for p in mappings]
        if texts and not any("$controller" in t for t in texts):
            for endpoint in grails:
                endpoint["unresolved"] = True
                endpoint["note"] = str(endpoint["note"]) + "; this application's UrlMappings has no `/$controller/$action?` mapping, so the convention route may not be served"


def _enrich_extra_framework_auth(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Auth that lives outside the route's own file for the frameworks added in `extra_routes`: tRPC procedure bases, Dart Frog
    `_middleware.dart` files, and Silex access rules."""
    from .auth_resolver import classify_body
    from .extra_routes import _session_gate
    texts: dict[str, str] = {}

    def read(rel: str) -> str:
        if rel not in texts:
            data = read_bytes_or_none(repo_path / rel)
            texts[rel] = data.decode(errors="replace") if data else ""
        return texts[rel]

    # tRPC: `export const protectedProcedure = t.procedure.use(isAuthed)`, with `isAuthed` throwing TRPCError UNAUTHORIZED
    trpc = [e for e in endpoints if e.get("framework") == "trpc" and (e.get("auth") or {}).get("required") is None and e.get("middleware")]
    if trpc:
        definitions: dict[str, str] = {}
        for path in source_paths:
            if path.suffix in (".ts", ".tsx", ".js", ".mjs"):
                data = read_bytes_or_none(path)
                if data and (b"procedure" in data or b"middleware" in data):
                    text = data.decode(errors="replace")
                    for m in re.finditer(r"(?:export\s+)?(?:const|let)\s+(\w+)\s*=\s*", text):
                        statement = text[m.end(): m.end() + 1500]
                        if "procedure" in statement[:80] or "middleware" in statement[:80] or ".use(" in statement[:200]:
                            definitions.setdefault(m.group(1), statement)
        for endpoint in trpc:
            for name in endpoint["middleware"]:
                seen, queue = set(), [name]
                verdict = None
                while queue and verdict is None:
                    current = queue.pop()
                    if current in seen or current not in definitions:
                        continue
                    seen.add(current)
                    body = definitions[current]
                    if classify_body(current, body[: body.find("\n\n") if "\n\n" in body else 1500]):
                        verdict = current
                        break
                    queue.extend(re.findall(r"\.use\(\s*(\w+)\s*\)", body[:300]))
                    queue.extend(re.findall(r"\b(\w+Procedure)\b", body[:60]))
                if verdict:
                    endpoint["auth"] = {"evidence": [f"{name} -> {verdict} rejects unauthenticated calls"], "source": "tRPC procedure base", "required": True}
                    break

    # Dart Frog: a `_middleware.dart` in the route's directory or above it that applies an authentication middleware
    dart = [e for e in endpoints if e.get("framework") == "dart_frog" and (e.get("auth") or {}).get("required") is None]
    for endpoint in dart:
        parts = Path(endpoint["file"]).parts
        if "routes" not in parts:
            continue
        root = parts.index("routes")
        for depth in range(len(parts) - 1, root, -1):
            middleware_file = str(Path(*parts[:depth]) / "_middleware.dart")
            text = read(middleware_file) if (repo_path / middleware_file).exists() else ""
            hit = re.search(r"\b(bearerAuthentication|basicAuthentication|\w*[Aa]uthenticat\w*)\s*[<(]", text)
            if hit and "provider<" not in hit.group(0).lower():
                endpoint["auth"] = {"evidence": [f"{middleware_file}: {hit.group(1)}"], "source": "Dart Frog middleware", "required": True}
                break

    # Struts: the interceptor classes named in struts.xml (full class names, so two classes called `Auth` are told apart)
    struts = [e for e in endpoints if e.get("framework") == "struts"]
    if struts:
        by_path: dict[str, Path] = {}
        for path in source_paths:
            if path.suffix == ".java":
                by_path[path.as_posix()] = path
        verdicts_s: dict[str, str | None] = {}

        def interceptor_verdict(fqn: str) -> str | None:
            if fqn not in verdicts_s:
                verdicts_s[fqn] = None
                suffix = "/" + fqn.replace(".", "/") + ".java"
                match = next((p for k, p in by_path.items() if k.endswith(suffix)), None)
                data = read_bytes_or_none(match) if match else None
                if data:
                    text = data.decode(errors="replace")
                    hit = re.search(r"\bintercept\s*\(", text)
                    if hit and classify_body(fqn.rsplit(".", 1)[-1], text[hit.start(): hit.start() + 2500]):
                        verdicts_s[fqn] = fqn.rsplit(".", 1)[-1] + ".intercept turns away callers who are not signed in"
            return verdicts_s[fqn]

        for endpoint in struts:
            fqns = endpoint.pop("_interceptors", None)
            if fqns and (endpoint.get("auth") or {}).get("required") is None:
                for fqn in fqns:
                    note = interceptor_verdict(fqn)
                    if note:
                        endpoint["auth"] = {"evidence": [note], "source": "Struts interceptor", "required": True}
                        break

    # Qwik City: `layout.tsx` / `plugin@x.ts` `onRequest` handlers run for every route beneath them
    qwik = [e for e in endpoints if e.get("framework") == "qwik" and (e.get("auth") or {}).get("required") is None]
    if qwik:
        verdicts: dict[str, str | None] = {}

        def qwik_guard(rel: str) -> str | None:
            if rel not in verdicts:
                text = read(rel)
                verdicts[rel] = None
                hit = re.search(r"export\s+const\s+onRequest\b[^=]*=\s*(?:async\s*)?\(?", text)
                if hit:
                    body = text[hit.end(): hit.end() + 1500]
                    nxt = re.search(r"\n(?:export\s|const\s|function\s)", body)
                    body = body[: nxt.start()] if nxt else body
                    redirected = _session_gate(body)
                    if redirected:
                        verdicts[rel] = "onRequest rejects callers without a session"
            return verdicts[rel]

        for endpoint in qwik:
            parts = Path(endpoint["file"]).parts
            if "routes" not in parts:
                continue
            root = parts.index("routes")
            for depth in range(len(parts) - 1, root, -1):
                directory = Path(*parts[:depth])
                found = None
                for candidate in sorted((repo_path / directory).glob("layout*.ts*")) + sorted((repo_path / directory).glob("plugin*.ts")):
                    if candidate.name.startswith("layout") and not candidate.name.startswith(("layout.", "layout!", "layout-")):
                        continue
                    note = qwik_guard(str(candidate.relative_to(repo_path)))
                    if note:
                        found = (str(candidate.relative_to(repo_path)), note)
                        break
                if found:
                    endpoint["auth"] = {"evidence": [f"{found[0]}: {found[1]}"], "source": "Qwik City layout onRequest", "required": True}
                    break

    # Laminas/Zend MVC: access guards keyed by route name (BjyAuthorize route guard, Lmc/ZfcRbac RouteGuard)
    laminas = [e for e in endpoints if e.get("framework") == "laminas"]
    if laminas:
        import fnmatch
        guards: list[tuple[str, bool, str]] = []
        for path in source_paths:
            if path.suffix != ".php":
                continue
            data = read_bytes_or_none(path)
            if not data or not re.search(rb"BjyAuthorize|RouteGuard|ControllerGuard|Rbac", data):
                continue
            text = data.decode(errors="replace")
            for m in re.finditer(r"(?:\[|array\()\s*'route'\s*=>\s*'([^']+)'\s*,\s*'roles'\s*=>\s*(?:\[|array\()([^\])]*)[\])]", text):
                roles = re.findall(r"'([^']+)'", m.group(2))
                guards.append((m.group(1), not set(roles) <= {"guest", "*"}, "BjyAuthorize route guard"))
            block = re.search(r"RouteGuard(?:::class|')\s*(?:=>)?\s*\[(.*?)\]\s*\]", text, re.S)
            if block:
                for m in re.finditer(r"'([^']+)'\s*=>\s*\[([^\]]*)\]", block.group(1)):
                    roles = re.findall(r"'([^']+)'", m.group(2))
                    guards.append((m.group(1), not set(roles) <= {"guest", "*"}, "RBAC route guard"))
        for endpoint in laminas:
            name = endpoint.get("route_name")
            if name and (endpoint.get("auth") or {}).get("required") is None:
                for pattern, required, source in guards:
                    if fnmatch.fnmatchcase(name, pattern):
                        endpoint["auth"] = {"evidence": [f"{source}: {pattern}"], "source": source, "required": required}
                        break
    for endpoint in laminas:
        endpoint.pop("route_name", None)

    # Silex: `'security.access_rules' => [['^/admin', 'ROLE_ADMIN']]` and `->secure('ROLE_X')`
    silex = [e for e in endpoints if e.get("framework") == "silex" and (e.get("auth") or {}).get("required") is None]
    if silex:
        rules: list[tuple[str, str]] = []
        for path in source_paths:
            if path.suffix == ".php":
                data = read_bytes_or_none(path)
                if data and b"access_rules" in data:
                    text = data.decode(errors="replace")
                    block = re.search(r"access_rules['\"]\]?\s*(?:=>|=)\s*\[(.*?)\]\s*\]", text, re.S)
                    if block:
                        rules.extend(re.findall(r"\[\s*['\"]([^'\"]+)['\"]\s*,\s*['\"]?([^'\",\]]+)", block.group(1)))
        for endpoint in silex:
            for pattern, role in rules:
                try:
                    hit = re.match(pattern, endpoint["path"])
                except re.error:
                    continue
                if hit:
                    endpoint["auth"] = {"evidence": [f"access_rules {pattern} -> {role.strip()}"], "source": "Silex security access rule",
                                        "required": role.strip() not in ("IS_AUTHENTICATED_ANONYMOUSLY", "PUBLIC_ACCESS")}
                    break
            else:
                text = read(endpoint["file"])
                line = text.splitlines()[int(endpoint.get("line") or 1) - 1: int(endpoint.get("line") or 1) + 3]
                if re.search(r"->secure\(", " ".join(line)):
                    endpoint["auth"] = {"evidence": ["->secure(...)"], "source": "Silex route security", "required": True}


def _enrich_spring_advice_statuses(endpoints: list[dict], repo_path: Path, source_paths: list[Path]) -> None:
    """Attach an advice status only when a route method declares that exact exception type."""
    advice: dict[str, set[int]] = {}
    for path in source_paths:
        if path.suffix.lower() != ".java":
            continue
        source = read_bytes_or_none(path)
        if source is None:
            continue
        text = source.decode("utf-8", "replace")
        for block in re.finditer(r"(?s)@ExceptionHandler\s*\(([^)]*)\)(.*?)(?=\n\s*@|\Z)", text):
            exceptions = set(re.findall(r"([A-Za-z_]\w*(?:Exception|Error))\.class", block.group(1)))
            status_text = block.group(2)
            status = re.search(r"@ResponseStatus\s*\(\s*(?:code\s*=\s*)?HttpStatus\.([A-Z_]+)", status_text)
            if not status:
                continue
            codes = {"BAD_REQUEST":400,"UNAUTHORIZED":401,"FORBIDDEN":403,"NOT_FOUND":404,"CONFLICT":409,
                     "UNPROCESSABLE_ENTITY":422,"INTERNAL_SERVER_ERROR":500,"NOT_IMPLEMENTED":501,"SERVICE_UNAVAILABLE":503}
            if status.group(1) in codes:
                for exception in exceptions:
                    advice.setdefault(exception, set()).add(codes[status.group(1)])
    if not advice:
        return
    for endpoint in endpoints:
        if endpoint.get("framework") not in {"spring", "spring_boot"}:
            continue
        handler = endpoint.get("handler", "").rsplit(".", 1)[-1]
        route_path = next((p for p in source_paths if _rel(repo_path, p) == endpoint.get("file")), None)
        if route_path is None:
            continue
        source = read_bytes_or_none(route_path)
        if source is None:
            continue
        text = source.decode("utf-8", "replace")
        for method in re.finditer(r"(?s)\b(?:public|protected|private)\s+[^;{}]+?\b" + re.escape(handler) + r"\s*\([^)]*\)\s*(?:throws\s+([^\{]+))?\s*\{", text):
            declared = set(re.findall(r"([A-Za-z_]\w*(?:Exception|Error))", method.group(1) or ""))
            codes = sorted({code for name in declared for code in advice.get(name, set())})
            if codes:
                endpoint["status_codes"] = sorted(set(endpoint.get("status_codes", [])) | set(codes))
                endpoint.setdefault("field_provenance", {})["status_codes"] = {
                    "source": "spring_controller_advice_exception_handler", "confidence": "declared",
                    "evidence": {name: sorted(advice[name]) for name in declared if name in advice},
                }
            break


def map_api_endpoints(
    repo_path: Path,
    *,
    unchanged_endpoints: dict[str, list[dict]] | None = None,
    ignored_paths: list[str] | None = None,
) -> dict:
    """unchanged_endpoints: path -> the list of endpoint dicts previously
    found in that file (possibly empty), for files known not to have
    changed since that data was computed - skips tree-sitter parsing for
    those paths entirely, reusing the cached list as-is. Defaults to
    None: fully backward compatible, every file parsed fresh."""
    endpoints: list[dict] = []

    parsers: dict[str, Parser] = {}
    for name, lang in (
        ("py", PY_LANGUAGE),
        ("js", JS_LANGUAGE),
        ("ts", TS_LANGUAGE),
        ("tsx", TSX_LANGUAGE),
        ("go", GO_LANGUAGE),
        ("rs", RUST_LANGUAGE),
        ("java", JAVA_LANGUAGE),
        ("rb", RUBY_LANGUAGE),
        ("php", PHP_LANGUAGE),
        ("cs", CSHARP_LANGUAGE),
        ("kt", KOTLIN_LANGUAGE),
        ("swift", SWIFT_LANGUAGE),
    ):
        parser = Parser()
        parser.language = lang
        parsers[name] = parser

    python_source_roots = _python_source_roots(repo_path)
    # Walked once, not once per pass below - the FastAPI router-prefix
    # prescan and the main extraction loop each used to call
    # _iter_source_files independently, two full os.walk + ignore-pattern
    # + sort passes over the same tree per scan (same fix as
    # build_module_graph's own four-call version of this).
    # Go's `vendor/` holds copies of third-party modules (including whole web frameworks): their routes are not the
    # application's, and parsing them dominates the scan time.
    source_paths = [
        path for path in _iter_source_files(repo_path, ignored_paths)
        if not (path.suffix == ".go" and "vendor" in _rel(repo_path, path).replace("\\", "/").split("/")[:-1])
    ]
    gin_registration_prefixes: dict[str, list[tuple[int, int, list[str]]]] = {}
    go_trees: list[tuple[str, Node, bytes]] = []
    for path in source_paths:
        if path.suffix == ".go":
            data = read_bytes_or_none(path)
            if data is not None and b"gin." in data:
                go_trees.append((_rel(repo_path, path), parsers["go"].parse(data).root_node, data))
    if go_trees:
        gin_registration_prefixes = _gin_registration_prefixes(go_trees)
    nest_global_prefix = _nest_global_prefix(source_paths)
    cross_file_router_mounts: dict[tuple[str, str], list[str]] = {}
    fastapi_edges: list = []
    fastapi_constructors: dict = {}
    dynamic_mounts: set = set()
    settings_paths: dict[str, set[str]] = {}
    flask_facts: list[dict] = []
    python_trees = []
    for path in source_paths:
        if path.suffix != ".py":
            continue
        source = read_bytes_or_none(path)
        if source is None:
            continue
        # This pass only gathers router mounts, router constructors, settings
        # defaults and blueprint registrations. The main pass still parses
        # every supported source file for route declarations. Avoid holding
        # syntax trees for unrelated Python modules throughout the scan.
        if not (b'include_router' in source or b'APIRouter' in source or b'lueprint' in source
                or b'add_url_rule' in source or (b'class' in source and (b'Settings' in source or b'Config' in source))):
            continue
        tree = parsers["py"].parse(source)
        python_trees.append((path, source, tree))
        fastapi_constructors.update(_fastapi_router_constructors(tree.root_node, source, _rel(repo_path, path)))
        for name, value in _settings_path_defaults(tree.root_node, source):
            settings_paths.setdefault(name, set()).add(value)
    for path, source, tree in python_trees:
        collected = _collect_fastapi_include_prefixes(
            tree.root_node, source, repo_path, path, python_source_roots, fastapi_edges, fastapi_constructors,
            dynamic_mounts=dynamic_mounts,
        )
        for key, prefixes in collected.items():
            cross_file_router_mounts.setdefault(key, []).extend(prefixes)
        if b"lueprint" in source or b"add_url_rule" in source:  # Blueprint(...), register_blueprint(...)
            flask_facts.append(_fb.collect_file_facts(
                tree.root_node, source, _rel(repo_path, path),
                lambda name, _r=tree.root_node, _s=source, _p=path: _resolve_import_binding_with_name(
                    _r, _s, name, repo_path, _p, python_source_roots
                ),
            ))
    cross_file_router_mounts.update(_compose_fastapi_mounts(fastapi_edges, fastapi_constructors))
    children = {}
    for child, parent, _prefix in fastapi_edges:
        if parent is not None:
            children.setdefault(parent, set()).add(child)
    pending = list(dynamic_mounts)
    while pending:
        for child in children.get(pending.pop(), ()):
            if child not in dynamic_mounts:
                dynamic_mounts.add(child)
                pending.append(child)
    default_candidates = {name: next(iter(values)) for name, values in settings_paths.items() if len(values) == 1}
    candidate_edges: list = []
    if default_candidates:
        for path, source, tree in python_trees:
            _collect_fastapi_include_prefixes(tree.root_node, source, repo_path, path, python_source_roots,
                                              candidate_edges, fastapi_constructors, default_candidates)
    candidate_mounts = _compose_fastapi_mounts(candidate_edges, fastapi_constructors)
    candidate_files = {file for file, _ in candidate_mounts}
    flask_prefixes, flask_unresolved = _fb.effective_prefixes(flask_facts)

    # A router-defining file's composed endpoint paths depend on every
    # include_router(..., prefix=...) call that targets it, which can live
    # in a different file entirely - this loop is unconditional above (no
    # unchanged_endpoints check), so cross_file_router_mounts is always
    # fresh, but the cache-reuse skip below used to trust a defining file's
    # own hash/diff as if that were the whole story. Confirmed live: bumping
    # app.py's include_router prefix from /api/v1 to /api/v2 while
    # routers/users.py stayed byte-identical left the cached, now-stale
    # /api/v1/users path in place, since routers/users.py alone "looked"
    # unchanged. Excluding every defining file from cache-reuse trades a
    # little incremental-scan speed for those specific files for
    # correctness that doesn't depend on tracking which mounting file
    # changed - see docs/audits/Claude_Audit.md finding 20.
    cross_file_mount_defining_files = {defining_file for defining_file, _router in cross_file_router_mounts}
    # A mount may have been removed altogether since the last scan. Its
    # target then disappears from the current mount graph, but cached routes
    # for that router still contain the old prefix. Recompute every known
    # router definition, including currently unmounted ones.
    cross_file_mount_defining_files |= {file for file, _ in fastapi_constructors}
    cross_file_mount_defining_files |= candidate_files
    cross_file_mount_defining_files |= {file for file, _ in dynamic_mounts}
    # Django includes are composed across files below, so a cached (already composed) urls.py entry must not be reused
    cross_file_mount_defining_files |= {_rel(repo_path, path) for path in source_paths if path.name == "urls.py"}
    # a blueprint's routes depend on registrations in other files too (url_prefix, nesting, factories)
    cross_file_mount_defining_files |= {file for file, _name in flask_prefixes}

    # JAX-RS: `@ApplicationPath("/api")` sits on an Application class, apart from the resources it prefixes, so resource
    # files are read afresh each scan, never reused from the cache.
    scala_mounts: dict[str, str] = {}
    for path in source_paths:
        if path.suffix == ".scala":
            scala_source = read_bytes_or_none(path)
            if scala_source is not None and b"Router(" in scala_source and b"org.http4s" in scala_source:
                scala_mounts.update(http4s_mounts(scala_source.decode(errors="replace")))
    ratpack_mounts: dict[str, str] = {}
    for path in source_paths:
        if path.suffix == ".groovy":
            groovy_source = read_bytes_or_none(path)
            if groovy_source is not None and b"prefix" in groovy_source:
                ratpack_mounts.update(groovy_ratpack_mounts(groovy_source.decode(errors="replace")))
    # webman: `Route::group('/admin', function () { require __DIR__ . '/../app/admin/route.php'; })` prefixes the routes of
    # another file, so every webman route file is read afresh each scan, never reused from the cache: a file whose
    # mount was edited or removed must not keep the prefix it was cached with.
    webman_mounts: dict[str, list[str]] = {}
    for path in source_paths:
        if path.suffix != ".php":
            continue
        php_source = read_bytes_or_none(path)
        if php_source is None or not (b"Webman" in php_source or b"support\\Route" in php_source):
            continue
        cross_file_mount_defining_files.add(_rel(repo_path, path))
        if path.name == "route.php" and b"Route::group" in php_source and (b"__DIR__" in php_source or b"base_path" in php_source):
            found_mounts = webman_require_mounts(php_source.decode(errors="replace"), _rel(repo_path, path))
            for required, prefixes in found_mounts.items():
                mounted = webman_mounts.setdefault(required, [])
                mounted.extend(prefix for prefix in prefixes if prefix not in mounted)
    vapor_repo = any(
        path.name == "Package.swift" and b"vapor" in (read_bytes_or_none(path) or b"").lower() for path in source_paths if path.suffix == ".swift"
    )
    jaxrs_application_paths: set[str] = set()
    jaxrs_repo = False
    for path in source_paths:
        if path.suffix not in (".java", ".kt"):
            continue
        jaxrs_source = read_bytes_or_none(path)
        if jaxrs_source is None or b"ws.rs" not in jaxrs_source:
            continue
        jaxrs_repo = True
        cross_file_mount_defining_files.add(_rel(repo_path, path))
        uncommented = re.sub(r"/\*.*?(?:\*/|\Z)|//[^\n]*", " ", jaxrs_source.decode(errors="replace"), flags=re.S)
        jaxrs_application_paths.update(_JAXRS_APPLICATION_PATH.findall(uncommented))
    jaxrs_application_path = next(iter(jaxrs_application_paths)) if len(jaxrs_application_paths) == 1 else ""
    jaxrs_constants: dict[str, str] = {}
    if jaxrs_repo:  # `@Path(ARTICLES_PATH)` names a constant declared in another file: gather them, for JAX-RS repositories only
        texts = []
        for path in source_paths:
            if path.suffix in (".java", ".kt"):
                data = read_bytes_or_none(path)
                if data is not None and (b"const val" in data or b"static final" in data or b"final static" in data or b"val " in data):
                    texts.append(data.decode(errors="replace"))
        jaxrs_constants = _string_constants(texts)
    jaxrs_ambiguous_application_path = len(jaxrs_application_paths) > 1

    # web.xml maps a servlet class declared in another file: read the mapped classes' handlers first.
    web_xmls = [path for path in source_paths if path.name == "web.xml" and b"<servlet-mapping" in (read_bytes_or_none(path) or b"")]
    servlets: dict[str, list[tuple[str, str]]] = {}
    if web_xmls:
        mapped = b"\n".join(read_bytes_or_none(path) or b"" for path in web_xmls)
        for path in web_xmls:
            cross_file_mount_defining_files.add(_rel(repo_path, path))
        for path in source_paths:
            if path.suffix == ".java" and path.stem.encode() in mapped:
                data = read_bytes_or_none(path)
                if data is not None:
                    servlets.update(servlet_routes.declared_servlets(parsers["java"].parse(data).root_node, data))

    # Hono: `app.route('/api', sub)` mounts a sub-app that can live in another file, so every file that mentions Hono
    # is read afresh each scan, never reused from the cache.
    hono_facts: list[dict] = []
    for path in source_paths:
        hono_key = {".js": "js", ".jsx": "js", ".ts": "ts", ".tsx": "tsx"}.get(path.suffix)
        if hono_key is None:
            continue
        hono_source = read_bytes_or_none(path)
        if hono_source is None or b"hono" not in hono_source.lower():
            continue
        cross_file_mount_defining_files.add(_rel(repo_path, path))
        hono_facts.append(
            _hono_file_facts(
                parsers[hono_key].parse(hono_source).root_node, hono_source, _rel(repo_path, path),
                lambda spec, _p=path: _js_resolve_relative(repo_path, _p, spec),
            )
        )
    hono_prefixes = _hono_resolve_prefixes(hono_facts) if hono_facts else {}

    # Pyramid: a view's path is the pattern `config.add_route('name', '/p')` gave its route name, usually in another
    # file (an `includeme(config)` that never imports pyramid), so every file that mentions pyramid or calls add_route is
    # read afresh each scan, never reused from the cache. The table is only used when some file mentions pyramid.
    pyramid_routes: dict[str, dict[str, str]] = {}
    pyramid_files: list[str] = []
    repo_uses_pyramid = False
    for path in source_paths:
        if path.suffix != ".py":
            continue
        pyramid_source = read_bytes_or_none(path)
        if pyramid_source is None:
            continue
        mentions = b"pyramid" in pyramid_source
        repo_uses_pyramid = repo_uses_pyramid or mentions
        if not mentions and b"add_route(" not in pyramid_source:
            continue
        pyramid_files.append(_rel(repo_path, path))
        for route_name, pattern in _pyramid_collect_routes(parsers["py"].parse(pyramid_source).root_node, pyramid_source).items():
            pyramid_routes.setdefault(route_name, {})[_rel(repo_path, path)] = pattern
    if repo_uses_pyramid:
        cross_file_mount_defining_files.update(pyramid_files)  # not for a repo whose add_route calls belong to another framework
    else:
        pyramid_routes = {}

    # Rocket: `.mount("/api", routes![users::login])` lives apart from the handlers it prefixes, so every file that
    # mentions rocket is read afresh each scan, never reused from the cache.
    rocket_mounts: list[tuple[str, str | None, str]] = []
    rocket_prelude_candidates: list[str] = []
    for path in source_paths:
        if path.suffix != ".rs":
            continue
        rocket_source = read_bytes_or_none(path)
        if rocket_source is None:
            continue
        if b"rocket" not in rocket_source:
            # a handler file that gets the route macros through a prelude re-export never says "rocket"
            if b"actix_web" not in rocket_source and b"#[" in rocket_source and _ROCKET_ATTRIBUTE_ROUTE.search(rocket_source.decode(errors="replace")):
                rocket_prelude_candidates.append(_rel(repo_path, path))
            continue
        cross_file_mount_defining_files.add(_rel(repo_path, path))
        rocket_mounts.extend(_rocket_collect_mounts(rocket_source.decode(errors="replace")))
    rocket_prelude_files = set(rocket_prelude_candidates) if rocket_mounts else set()
    cross_file_mount_defining_files |= rocket_prelude_files

    express_facts: list[dict] = []
    for path in source_paths:
        parser_key = {".js": "js", ".jsx": "js", ".ts": "ts", ".tsx": "tsx"}.get(path.suffix)
        if parser_key is None:
            continue
        source = read_bytes_or_none(path)
        if source is None or (b"express" not in source and b".use(" not in source and b"Router" not in source
                              and not _JS_REEXPORT.search(source)):  # a barrel that re-exports routers
            continue
        tree = parsers[parser_key].parse(source)
        express_facts.append(_em.collect_file_facts(
            tree.root_node, source, _rel(repo_path, path),
            lambda spec, _p=path: _resolve_js_module_spec(repo_path, _p, spec),
        ))
    express_prefixes, express_unresolved, express_resolved_sites, express_receiver_node = (
        _em.resolve(express_facts) if express_facts else ({}, set(), set(), lambda _f, _n: None)
    )
    def express_metadata(root, source, handler, route, middleware):
        return _js_route_handler_metadata(root, source, handler, route, middleware)

    express_helpers = (_looks_like_express_path, _express_handler_label, _js_string_literal_text, express_metadata)

    def express_extract(root_node, source_bytes, rel):
        return _em.extract_routes(
            root_node, source_bytes, rel, express_prefixes, express_unresolved, express_resolved_sites,
            express_receiver_node, express_helpers,
        )

    # an Express router's paths depend on `use(...)` mounts in other files, so its file is never reused from cache
    cross_file_mount_defining_files |= {file for file, _name in express_prefixes}
    # Rails drawn route files depend on other files' include graph and scopes.
    # Never reuse their per-file endpoint cache independently.
    cross_file_mount_defining_files |= {
        _rel(repo_path, path) for path in source_paths
        if path.suffix == ".rb" and (path.name == "routes.rb" and path.parent.name == "config"
            or "config/routes/" in _rel(repo_path, path))
    }
    nuxt_project_cache: dict[Path, bool] = {}
    thinkphp_multi_app_projects: dict[Path, bool] = {}
    hapi_repo = _repo_depends_on_hapi(repo_path)
    contract_sources = {_rel(repo_path, path): path for path in source_paths if path.suffix.lower() in {'.json', '.jsonc', '.yaml', '.yml'}}
    contract_documents = {}

    def load_contract_reference(rel):
        if rel not in contract_documents:
            path = contract_sources.get(rel)
            source = read_bytes_or_none(path) if path is not None else None
            contract_documents[rel] = parse_contract_document(source.decode(errors='replace'), rel) if source is not None else None
        return contract_documents[rel]

    for path in source_paths:
        rel_path = _rel(repo_path, path)

        if (
            unchanged_endpoints is not None
            and rel_path in unchanged_endpoints
            and rel_path not in cross_file_mount_defining_files
            and not is_contract_file(path.name)
            and not is_pact_file(rel_path)
            and path.suffix.lower() not in {".proto", ".graphql", ".graphqls", ".gql"}
            # a SvelteKit or Nuxt route also depends on package.json, which the file's own hash does not cover
            and not _SVELTEKIT_SERVER.search(rel_path)
            and not _NUXT_SERVER.search(rel_path)
            # a ThinkPHP route file also depends on the `think` console beside its folder and on composer.json
            and not (path.suffix == ".php" and path.parent.name == "route")
        ):
            endpoints.extend(unchanged_endpoints[rel_path])
            continue

        suffix = path.suffix

        if suffix == ".py":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            tree = parsers["py"].parse(source)
            if b"web.application" in source or b"import web" in source:
                endpoints.extend(extract_webpy_routes(source.decode(errors="replace"), rel_path))
            if b"frappe.whitelist" in source:
                endpoints.extend(extract_frappe_routes(source.decode(errors="replace"), rel_path))
            endpoints.extend(extract_with_rules(tree.root_node, source, rel_path, "python"))
            def flask_key_for(name, _r=tree.root_node, _s=source, _p=path, _rel_path=rel_path):
                # the blueprint a name in THIS file stands for: its own definition, or the one it imports
                if (_rel_path, name) in flask_prefixes:
                    return (_rel_path, name)
                bound = _resolve_import_binding_with_name(_r, _s, name, repo_path, _p, python_source_roots)
                return bound if bound and bound in flask_prefixes else (_rel_path, name)

            extracted_routes = _extract_flask_fastapi_routes(
                    tree.root_node, source, rel_path, cross_file_router_mounts,
                    flask_blueprint_prefixes=flask_prefixes, flask_unresolved_blueprints=flask_unresolved,
                    flask_key_for=flask_key_for if flask_prefixes else None,
                    uncertain_router_keys=dynamic_mounts,
                )
            endpoints.extend(extracted_routes)
            if rel_path in candidate_files:
                existing = {(e['method'], e['path'], e['line'], e['handler']) for e in extracted_routes}
                for candidate in _extract_flask_fastapi_routes(tree.root_node, source, rel_path, candidate_mounts,
                        flask_blueprint_prefixes=flask_prefixes, flask_unresolved_blueprints=flask_unresolved,
                        flask_key_for=flask_key_for if flask_prefixes else None):
                    key = (candidate['method'], candidate['path'], candidate['line'], candidate['handler'])
                    if key not in existing:
                        candidate['confidence'] = 'inferred'
                        candidate['note'] = 'route prefix may come from a settings default; runtime configuration can differ'
                        endpoints.append(candidate)
            if b"add_url_rule" in source:
                endpoints.extend(_fb.extract_add_url_rules(
                    tree.root_node, source, rel_path, flask_prefixes, flask_unresolved, key_for=flask_key_for
                ))
            if path.name == "urls.py":
                endpoints.extend(_extract_django_routes(tree.root_node, source, rel_path))
            if b"starlette" in source:
                endpoints.extend(_extract_starlette_aiohttp_routes(tree.root_node, source, rel_path, "starlette"))
            if b"aiohttp" in source:
                table_routes = _extract_aiohttp_route_tables(tree.root_node, source, rel_path)
                if table_routes:  # the Flask/FastAPI matcher also sees `@routes.get(...)`, without the sub-app prefix
                    taken = {(e["line"], e["method"]) for e in table_routes}
                    endpoints[:] = [
                        e for e in endpoints
                        if not (e["file"] == rel_path and str(e.get("framework", "")).startswith("flask") and (e["line"], e["method"]) in taken)
                    ]
                    endpoints.extend(table_routes)
                endpoints.extend(_extract_starlette_aiohttp_routes(tree.root_node, source, rel_path, "aiohttp"))
            if b"bottle" in source:
                endpoints.extend(_extract_python_decorator_routes(tree.root_node, source, rel_path, "bottle"))
            if b"litestar" in source:
                endpoints.extend(_extract_python_decorator_routes(tree.root_node, source, rel_path, "litestar"))
            if b"tornado" in source:
                endpoints.extend(_extract_tornado_routes(tree.root_node, source, rel_path))
            if b"falcon" in source:
                endpoints.extend(_extract_falcon_routes(tree.root_node, source, rel_path))
            if b"pyramid" in source:
                endpoints.extend(_extract_pyramid_routes(tree.root_node, source, rel_path, pyramid_routes))
        elif suffix in (".js", ".jsx"):
            source = read_bytes_or_none(path)
            if source is None:
                continue
            tree = parsers["js"].parse(source)
            endpoints.extend(extract_with_rules(tree.root_node, source, rel_path, "js"))
            endpoints.extend(_extract_express_family_routes(tree.root_node, source, rel_path, hono_prefixes, express_extract))
            endpoints.extend(_extract_nextjs_routes(rel_path, source, repo_path))
            endpoints.extend(_extract_sveltekit_routes(rel_path, source, repo_path))
            endpoints.extend(_extract_nuxt_routes(rel_path, source, repo_path, nuxt_project_cache))
            endpoints.extend(_extract_js_route_objects(tree.root_node, source, rel_path, hapi_repo))
        elif suffix == ".ts":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            tree = parsers["ts"].parse(source)
            endpoints.extend(extract_with_rules(tree.root_node, source, rel_path, "js"))
            endpoints.extend(_extract_express_family_routes(tree.root_node, source, rel_path, hono_prefixes, express_extract))
            endpoints.extend(_extract_nextjs_routes(rel_path, source, repo_path))
            endpoints.extend(_extract_sveltekit_routes(rel_path, source, repo_path))
            endpoints.extend(_extract_nuxt_routes(rel_path, source, repo_path, nuxt_project_cache))
            endpoints.extend(_extract_js_route_objects(tree.root_node, source, rel_path, hapi_repo))
            if b"@Controller" in source and b"routing-controllers" not in source:  # the routing-controllers rule reads those
                endpoints.extend(_extract_nestjs_routes(tree.root_node, source, rel_path, nest_global_prefix))
        elif suffix == ".tsx":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            tree = parsers["tsx"].parse(source)
            endpoints.extend(extract_with_rules(tree.root_node, source, rel_path, "js"))
            endpoints.extend(_extract_express_family_routes(tree.root_node, source, rel_path, hono_prefixes, express_extract))
            endpoints.extend(_extract_nextjs_routes(rel_path, source, repo_path))
            endpoints.extend(_extract_js_route_objects(tree.root_node, source, rel_path, hapi_repo))
        elif suffix in (".mjs", ".cjs", ".mts", ".cts") and _NUXT_SERVER.search(rel_path):
            source = read_bytes_or_none(path)
            if source is None:
                continue
            endpoints.extend(_extract_nuxt_routes(rel_path, source, repo_path, nuxt_project_cache))
        elif suffix == ".go":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            tree = parsers["go"].parse(source)
            endpoints.extend(extract_with_rules(tree.root_node, source, rel_path, "go"))
            go_frameworks = _go_web_frameworks(source)
            for go_framework in go_frameworks:
                endpoints.extend(_extract_go_framework_routes(tree.root_node, source, rel_path, go_framework))
            # net/http and Gin keep their own matchers: always when no framework above is imported, and otherwise only when
            # the file really uses them (package-level http.Handle*, or the gin import), so a chi file is not read twice
            if not go_frameworks or b"http.Handle" in source or b"http.NewServeMux" in source:
                endpoints.extend(_extract_go_net_http_routes(tree.root_node, source, rel_path))
            if not go_frameworks or b"gin-gonic/gin" in source:
                endpoints.extend(_apply_gin_registration_prefixes(
                    _extract_gin_routes(tree.root_node, source, rel_path), gin_registration_prefixes.get(rel_path, [])
                ))
            if b"go-zero/rest" in source:
                endpoints.extend(_extract_go_zero_routes(tree.root_node, source, rel_path))
            if b"danielgtaylor/huma" in source:
                endpoints.extend(_extract_huma_routes(tree.root_node, source, rel_path))
        elif suffix == ".rs":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            tree = parsers["rs"].parse(source)
            endpoints.extend(extract_with_rules(tree.root_node, source, rel_path, "rust"))
            if b"actix_web" in source:
                endpoints.extend(_extract_actix_routes(tree.root_node, source, rel_path))
            elif not (b"poem" in source and b"axum" not in source):  # Poem's `.at` / `.nest` are read by its own rule
                endpoints.extend(_extract_axum_routes(tree.root_node, source, rel_path))
            if b"rocket" in source or rel_path in rocket_prelude_files:
                endpoints.extend(_extract_rocket_routes(source, rel_path, rocket_mounts))
            if b"warp::" in source:
                endpoints.extend(_extract_warp_routes(source, rel_path))
        elif suffix == ".java":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            if not _java_may_hold_routes(source, rel_path):
                continue
            tree = parsers["java"].parse(source)
            endpoints.extend(extract_with_rules(tree.root_node, source, rel_path, "java"))
            endpoints.extend(_extract_spring_boot_routes(tree.root_node, source, rel_path))
            if b"QueryMapping" in source or b"MutationMapping" in source or b"SubscriptionMapping" in source:
                endpoints.extend(_extract_spring_graphql_routes(tree.root_node, source, rel_path))
            if b"WebServlet" in source:
                # Preserve the legacy extractor's unresolved-path fallback,
                # while preferring the shared parser's qualified handler names.
                servlet_candidates = _extract_servlet_routes(tree.root_node, source, rel_path)
                servlet_candidates.extend(servlet_routes.annotation_routes(tree.root_node, source, rel_path))
                merged_servlet_routes: dict[tuple, dict] = {}
                for route in servlet_candidates:
                    key = (route.get("method"), route.get("path"), route.get("file"), route.get("line"))
                    previous = merged_servlet_routes.get(key)
                    if previous is None or ("." in str(route.get("handler", "")) and
                                             "." not in str(previous.get("handler", ""))):
                        merged_servlet_routes[key] = route
                endpoints.extend(merged_servlet_routes.values())
            if b"ws.rs" in source:
                endpoints.extend(
                    _extract_jaxrs_routes(tree.root_node, source, rel_path, jaxrs_application_path, jaxrs_ambiguous_application_path, jaxrs_constants)
                )
            if b"io.micronaut" in source:
                endpoints.extend(_extract_micronaut_routes(source, rel_path))
            if b"io.javalin" in source:
                endpoints.extend(_extract_javalin_routes(tree.root_node, source, rel_path))
            if b"org.nutz.mvc" in source:
                endpoints.extend(extract_nutz_routes(source.decode(errors="replace"), rel_path))
            if b"org.rapidoid" in source:
                endpoints.extend(extract_rapidoid_routes(source.decode(errors="replace"), rel_path))
        elif path.name == "web.xml":
            source = read_bytes_or_none(path)
            if source is not None:
                endpoints.extend(servlet_routes.web_xml_routes(source.decode(errors="replace"), rel_path, servlets))
        elif suffix == ".swift":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            if b"import Alchemy" in source:
                endpoints.extend(extract_alchemy_routes(source.decode(errors="replace"), rel_path))
            if vapor_repo and b"paths:" in source and b"method:" in source:
                endpoints.extend(extract_vapor_route_table(source.decode(errors="replace"), rel_path))
            tree = parsers["swift"].parse(source)
            endpoints.extend(extract_with_rules(tree.root_node, source, rel_path, "swift"))
            endpoints.extend(_extract_vapor_routes(tree.root_node, source, rel_path))
        elif suffix == ".rb" and path.name == "routes.rb":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            tree = parsers["rb"].parse(source)
            endpoints.extend(_extract_rails_routes(tree.root_node, source, rel_path))
            if re.search(rb"^[ \t]*client[ \t]+[\"']/", source, re.M):  # Volt keeps its routes in the same file name
                endpoints.extend(volt_routes(source.decode(errors="replace"), rel_path))
        elif suffix == ".rb":
            source = read_bytes_or_none(path)
            if source is None or (b"sinatra" not in source.lower() and b"Grape" not in source and b"Pakyow" not in source
                                  and b"Volt" not in source):
                continue
            tree = parsers["rb"].parse(source)
            endpoints.extend(extract_with_rules(tree.root_node, source, rel_path, "ruby"))
            if b"Volt" in source:
                endpoints.extend(volt_routes(source.decode(errors="replace"), rel_path))
            if b"Grape" in source:
                endpoints.extend(_extract_grape_routes(tree.root_node, source, rel_path))
            if b"sinatra" in source.lower():
                endpoints.extend(_extract_sinatra_routes(tree.root_node, source, rel_path))
        elif suffix == ".php" and "routes" in Path(rel_path).parts:
            source = read_bytes_or_none(path)
            if source is None:
                continue
            tree = parsers["php"].parse(source)
            endpoints.extend(_extract_laravel_routes(tree.root_node, source, rel_path))
            endpoints.extend(extract_with_rules(tree.root_node, source, rel_path, "php"))
            if b"Hyperf\\HttpServer\\" in source:
                endpoints.extend(extract_hyperf_routes(tree.root_node, source, rel_path))
        elif suffix == ".php":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            if b"Route(" in source and (b"#[" in source or b"@Route" in source or b"@Symfony" in source):
                endpoints.extend(_extract_symfony_routes(source, rel_path))
            if any(g in source for rule in RULES if rule["language"] == "php" for g in rule["gate"]):
                rule_endpoints = extract_with_rules(parsers["php"].parse(source).root_node, source, rel_path, "php")
                webman_prefixes = webman_mounts.get(rel_path)
                for endpoint in rule_endpoints:
                    if webman_prefixes and endpoint["framework"] == "webman":
                        route_path = "" if endpoint["path"] == "/" else endpoint["path"]
                        endpoints.extend({**endpoint, "path": prefix.rstrip("/") + route_path or "/"} for prefix in webman_prefixes)
                    else:
                        endpoints.append(endpoint)
            if b"UrlRule" in source:
                endpoints.extend(extract_yii2_routes(parsers["php"].parse(source).root_node, source, rel_path))
            # ThinkPHP 5.1 aliases `Route`: the route files of its skeleton import nothing, and are the ones beside the `think` console
            if b"Route::" in source and (b"think\\facade\\Route" in source or b"think\\Route" in source or (
                    b"\\Route;" not in source and path.parent.name == "route" and (path.parent.parent / "think").is_file())):
                endpoints.extend(extract_thinkphp_routes(parsers["php"].parse(source).root_node, source, rel_path,
                                                         _thinkphp_app(path, thinkphp_multi_app_projects)))
            if b"Hyperf\\HttpServer\\" in source:
                endpoints.extend(extract_hyperf_routes(parsers["php"].parse(source).root_node, source, rel_path))
            if b"->resources(" in source or b"->mapAction(" in source or (b"->connect(" in source and b"Cake" in source) or b"CakeDC\\Api" in source:
                endpoints.extend(extract_cakephp_routes(parsers["php"].parse(source).root_node, source, rel_path))
            if path.name == "Routes.php" or b"CodeIgniter" in source:
                endpoints.extend(_extract_codeigniter_routes(source, rel_path))
        elif suffix == ".cs":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            if b"ZKWeb" in source or b"RestRoute" in source or b"Simplify.Web" in source:
                endpoints.extend(extract_dotnet_attribute_routes(source.decode(errors="replace"), rel_path))
            tree = parsers["cs"].parse(source)
            endpoints.extend(extract_with_rules(tree.root_node, source, rel_path, "csharp"))
            endpoints.extend(_extract_aspnet_attribute_routes(tree.root_node, source, rel_path))
            endpoints.extend(_extract_aspnet_minimal_routes(tree.root_node, source, rel_path))
        elif path.name == "routes" and path.parent.name == "conf" or path.name.endswith(".routes"):
            source = read_bytes_or_none(path)
            if source is None:
                continue
            found = _extract_play_routes(source.decode(errors="replace"), rel_path)
            if path.name == "routes" and (path.parent / "app.conf").exists():  # Revel keeps the same file shape beside app.conf
                for entry in found:
                    entry["framework"] = "revel"
            endpoints.extend(found)
        elif suffix == ".c":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            if any(marker in source for marker in (b"mg_set_request_handler", b"evhttp_set_cb", b"kore_route", b"onion_url_add", b"mg_http_match_uri", b"mg_match")):
                endpoints.extend(extract_c_routes(source.decode(errors="replace"), rel_path))
        elif suffix in (".cpp", ".cc", ".cxx", ".hpp", ".h", ".hh", ".hxx"):
            source = read_bytes_or_none(path)
            if source is None:
                continue
            if any(marker in source for marker in (b"mg_set_request_handler", b"evhttp_set_cb", b"kore_route", b"onion_url_add", b"mg_http_match_uri", b"mg_match")):
                endpoints.extend(extract_c_routes(source.decode(errors="replace"), rel_path))
            if any(marker in source for marker in (b"httplib", b"CROW_ROUTE", b"ENDPOINT", b"Pistache", b"Routes::", b"drogon", b"Drogon", b"wfrest", b"cinatra")):
                endpoints.extend(extract_cpp_routes(source.decode(errors="replace"), rel_path))
            if b"C_ATTR" in source:
                endpoints.extend(extract_cutelyst_routes(source.decode(errors="replace"), rel_path))
        elif path.name == "dispatch" and path.parent.name == "dispatch":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            endpoints.extend(zotonic_routes(source.decode(errors="replace"), rel_path))
        elif is_contract_file(path.name):
            source = read_bytes_or_none(path)
            if source is None:
                continue
            endpoints.extend(extract_openapi_routes(source.decode(errors="replace"), rel_path, load_contract_reference))
        elif is_pact_file(rel_path):
            try:
                if path.stat().st_size > 4_000_000:
                    continue
            except OSError:
                continue
            source = read_bytes_or_none(path)
            if source is not None:
                endpoints.extend(extract_pact_interactions(source.decode(errors="replace"), rel_path))
        elif suffix.lower() in {".graphql", ".graphqls", ".gql"}:
            try:
                if path.stat().st_size > 4_000_000:
                    continue
            except OSError:
                continue
            source = read_bytes_or_none(path)
            if source is not None and len(source) <= 4_000_000:
                endpoints.extend(extract_graphql_operations(source.decode(errors="replace"), rel_path))
        elif suffix.lower() == ".proto":
            try:
                if path.stat().st_size > 4_000_000:
                    continue
            except OSError:
                continue
            source = read_bytes_or_none(path)
            if source is not None and len(source) <= 4_000_000:
                endpoints.extend(extract_proto_rpc_operations(source.decode(errors="replace"), rel_path))
        elif (path.name == "routes" and path.parent.name == "config") or suffix == ".yesodroutes":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            endpoints.extend(yesod_routes(source.decode(errors="replace"), rel_path))
        elif suffix.lower() in _MORE_ROUTE_SUFFIXES:
            source = read_bytes_or_none(path)
            if source is None:
                continue
            endpoints.extend(extract_more_routes(source.decode(errors="replace"), rel_path, suffix))
        elif suffix == ".groovy":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            if b"handlers" in source or b"GroovyChainAction" in source or b"Action<Chain>" in source:
                endpoints.extend(extract_groovy_ratpack(source.decode(errors="replace"), rel_path, ratpack_mounts))
        elif suffix == ".dart":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            if b"shelf_router" in source:
                endpoints.extend(extract_dart_shelf(source.decode(errors="replace"), rel_path))
        elif suffix == ".ini":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            if b"[routes]" in source or b"[maps]" in source:
                endpoints.extend(_extract_fatfree_ini(source.decode(errors="replace"), rel_path))
        elif suffix == ".scala":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            if b"org.http4s" in source or b"sird" in source:
                endpoints.extend(_extract_scala_routes(source.decode(errors="replace"), rel_path, scala_mounts))
            if b"xitrum" in source:
                endpoints.extend(extract_xitrum_routes(source.decode(errors="replace"), rel_path))
            if b"org.scalatra" in source or b"akka.http" in source or b"pekko.http" in source:
                endpoints.extend(extract_scala_dsl_routes(source.decode(errors="replace"), rel_path))
        elif suffix in (".ex", ".exs"):
            source = read_bytes_or_none(path)
            if source is None:
                continue
            if b"Phoenix.Router" in source or re.search(rb",\s*:router\b", source):
                endpoints.extend(_extract_phoenix_routes(source.decode(errors="replace"), rel_path))
            elif b"Plug.Router" in source:
                endpoints.extend(_extract_plug_routes(source.decode(errors="replace"), rel_path))
        elif suffix == ".kt":
            source = read_bytes_or_none(path)
            if source is None:
                continue
            tree = parsers["kt"].parse(source)
            endpoints.extend(extract_with_rules(tree.root_node, source, rel_path, "kotlin"))
            endpoints.extend(_extract_ktor_routes(tree.root_node, source, rel_path))
            if b"kara" in source and (b"@Get(" in source or b"@Post(" in source):
                endpoints.extend(extract_kara_routes(source.decode(errors="replace"), rel_path))
            if b"ws.rs" in source:
                endpoints.extend(_extract_kotlin_jaxrs_routes(
                    tree.root_node, source, rel_path, jaxrs_application_path, jaxrs_ambiguous_application_path, jaxrs_constants))
            if b"io.micronaut" in source:
                endpoints.extend(_extract_micronaut_routes(source, rel_path))
            endpoints.extend(_extract_kotlin_spring_routes(tree.root_node, source, rel_path))
            if b"io.javalin" in source:
                endpoints.extend(_extract_javalin_routes(tree.root_node, source, rel_path, is_kotlin=True))

    drawn_routes, drawn_truncated, unresolved_route_includes = _rails_drawn_routes(repo_path, source_paths, parsers["rb"])
    endpoints.extend(drawn_routes)

    if any(e.get("framework") == "django" for e in endpoints):
        py_trees = []
        for path in source_paths:
            if path.suffix == ".py":
                data = read_bytes_or_none(path)
                if data is not None:
                    py_trees.append((data, parsers["py"].parse(data).root_node))
        endpoints = _compose_django_routes(
            endpoints, repo_path, parsers["py"], python_source_roots, _collect_viewset_classes(py_trees),
            _collect_view_methods(py_trees),
        )

    if any(e.get("framework") == "loco" for e in endpoints):
        _flag_loco_app_prefixes(endpoints, repo_path, source_paths)

    axum_note = 'router mount inferred from a matching builder; module identity and runtime configuration are not verified'
    endpoints = [e for e in endpoints if e.get('note') != axum_note]
    if any(e.get('framework') == 'axum' for e in endpoints):
        endpoints.extend(_axum_nested_router_candidates(repo_path, source_paths, parsers['rs'], endpoints))
    convention_note = 'controller route prefix inferred from a convention default; configuration and project scope may differ'
    # Cached entries can include prior inferred prefixes; rebuild them from
    # current registrations so removed or changed defaults do not persist.
    endpoints = [e for e in endpoints if e.get('note') != convention_note]
    if any(e.get('framework') == 'aspnet_attribute' for e in endpoints):
        prefixes = _aspnet_convention_prefix_candidates(source_paths)
        candidates = []
        for endpoint in endpoints:
            if endpoint.get('framework') != 'aspnet_attribute' or endpoint.get('unresolved'):
                continue
            for prefix in sorted(prefixes):
                candidates.append({**endpoint, 'path': prefix + '/' + endpoint['path'].lstrip('/'),
                                   'confidence': 'inferred',
                                   'note': convention_note})
        endpoints.extend(candidates)

    # Normalize GraphQL as its own protocol shape and link SDL fields to
    # uniquely matching Spring resolver declarations.
    for endpoint in endpoints:
        if endpoint.get("protocol") == "graphql" and "operation" not in endpoint:
            old_method = endpoint.get("method")
            endpoint["operation"] = (old_method or "").lower()
            old_handler = endpoint.get("handler", "")
            endpoint["field"] = old_handler.rsplit(".", 1)[-1] if old_handler else ""
            endpoint["method"] = None
            endpoint["path"] = ""
    resolver_index: dict[tuple[str, str], list[dict]] = {}
    for endpoint in endpoints:
        if endpoint.get("protocol") == "graphql" and endpoint.get("framework") == "spring_graphql":
            resolver_index.setdefault((endpoint.get("operation", ""), endpoint.get("field", "")), []).append(endpoint)
    for endpoint in endpoints:
        if endpoint.get("protocol") != "graphql" or endpoint.get("framework") == "spring_graphql":
            continue
        candidates = resolver_index.get((endpoint.get("operation", ""), endpoint.get("field", "")), [])
        if len(candidates) == 1:
            resolver = candidates[0]
            endpoint["handler"] = resolver["handler"]
            endpoint["resolver"] = {"file": resolver["file"], "line": resolver["line"], "handler": resolver["handler"]}

    _enrich_additional_framework_metadata(endpoints, repo_path, source_paths, parsers)
    _enrich_fastapi_inherited_dependencies(endpoints, repo_path, source_paths, parsers["py"])
    _add_extra_framework_routes(endpoints, repo_path, source_paths)
    _enrich_extra_framework_auth(endpoints, repo_path, source_paths)
    _enrich_django_view_metadata(endpoints, repo_path, source_paths, parsers["py"])
    _enrich_spring_advice_statuses(endpoints, repo_path, source_paths)
    _enrich_laravel_controller_middleware(endpoints, repo_path, source_paths)
    _enrich_slim_middleware(endpoints, repo_path, source_paths)
    _enrich_yii2_authenticator(endpoints, repo_path, source_paths)
    _enrich_nest_consumer_middleware(endpoints, repo_path, source_paths)
    _enrich_spring_security_config(endpoints, repo_path, source_paths)
    _enrich_jaxrs_security(endpoints, repo_path, source_paths)
    _enrich_go_route_middleware(endpoints, repo_path, source_paths, parsers["go"])
    _enrich_go_wrapper_middleware(endpoints, repo_path, source_paths, parsers["go"])
    _enrich_rust_auth_guards(endpoints, repo_path, source_paths)
    _enrich_django_class_permissions(endpoints, repo_path, source_paths)
    _enrich_kotlin_dsl_auth(endpoints, repo_path, source_paths)
    _enrich_phoenix_plugs(endpoints, repo_path, source_paths)
    _enrich_drash_services(endpoints, repo_path, source_paths)
    _enrich_masonite_middleware(endpoints, repo_path, source_paths)
    _enrich_play_action_builders(endpoints, repo_path, source_paths)
    _enrich_aspect_annotations(endpoints, repo_path, source_paths)
    _enrich_vapor_middlewares(endpoints, repo_path, source_paths)
    _enrich_http4s_authed_routes(endpoints, repo_path, source_paths)
    _enrich_moleculer_action_auth(endpoints, repo_path, source_paths)
    _enrich_python_decorator_security(endpoints, repo_path, source_paths)
    _enrich_java_gate_calls(endpoints, repo_path, source_paths)
    _enrich_principal_dereference(endpoints, repo_path, source_paths)

    named_candidates: list[str] = []
    for endpoint in endpoints:
        if endpoint.get("middleware") and (endpoint.get("auth") or {}).get("required") is None and _framework_auth_policy(endpoint["middleware"], endpoint.get("framework"))[0] is None:
            named_candidates.extend(_canonical_middleware(endpoint["middleware"]))
    resolved_auth = AuthResolver(repo_path, source_paths).resolve(named_candidates) if named_candidates else {}

    for endpoint in endpoints:
        endpoint["is_test"] = _looks_like_test_path(endpoint.get("file", ""))
        endpoint.setdefault("protocol", "http")
        endpoint.setdefault("confidence", "inferred" if endpoint.get("unresolved") or endpoint.get("note") else "matched")
        if endpoint.get("middleware"):
            policy, evidence = _framework_auth_policy(endpoint["middleware"], endpoint.get("framework"))
            if policy is not None:
                auth = endpoint.get("auth")
                if isinstance(auth, dict):
                    if auth.get("required") is None:
                        auth["required"] = policy
                else:
                    endpoint["auth"] = {"evidence": [_canonical_middleware([e])[0] if _canonical_middleware([e]) else str(e) for e in evidence],
                                        "source": "framework authorization construct", "required": policy}
            endpoint["middleware"] = _canonical_middleware(endpoint["middleware"])
            if (endpoint.get("auth") or {}).get("required") is None:
                for name in endpoint["middleware"]:
                    verdict = resolved_auth.get(name)
                    if verdict:
                        auth = endpoint.get("auth")
                        evidence = f"{name} ({verdict[1]}) rejects unauthenticated requests"
                        if isinstance(auth, dict):
                            auth["required"] = True
                            auth["evidence"] = [*auth.get("evidence", []), evidence]
                        else:
                            endpoint["auth"] = {"evidence": [evidence], "source": "resolved middleware definition", "required": True}
                        break
            if endpoint["middleware"]:
                (endpoint.get("field_provenance") or {}).get("middleware", {}).update({"evidence": endpoint["middleware"]})
            else:
                (endpoint.get("field_provenance") or {}).pop("middleware", None)
        for field, normalise in (("request_type", _payload_request_type), ("response_type", _response_body_type)):
            if endpoint.get(field):
                cleaned = normalise(endpoint[field])
                if cleaned:
                    endpoint[field] = cleaned
                else:
                    endpoint.pop(field)
                    (endpoint.get("field_provenance") or {}).pop(field, None)
        field_provenance = _endpoint_field_provenance(endpoint)
        if field_provenance:
            endpoint["field_provenance"] = field_provenance
        else:
            endpoint.pop("field_provenance", None)
        # Keep AIR and MCP route payloads proportional to evidence. A missing
        # field means the scanner had no source-backed value; empty arrays and
        # nulls add bytes without adding information.
        for field in ("handler_end_line", "docstring", "auth", "middleware", "request_type", "response_type", "status_codes"):
            if endpoint.get(field) in (None, [], {}, ""):
                endpoint.pop(field, None)
    endpoints = _deduplicate_fastapi_partial_mounts(endpoints)

    from aletheore.openapi_drift import compare_contract_routes
    if len(endpoints) > MAX_ENDPOINTS or drawn_truncated:
        result = {"checked": True, "endpoints": endpoints[:MAX_ENDPOINTS], "truncated": True, "total": len(endpoints)}
        contract_drift = compare_contract_routes(endpoints, truncated=True)
        if contract_drift.get("contract_files"):
            result["contract_drift"] = contract_drift
        if drawn_truncated:
            result["total_is_lower_bound"] = True
        if unresolved_route_includes:
            result["unresolved_includes"] = unresolved_route_includes
        return result
    result = {"checked": True, "endpoints": endpoints}
    contract_drift = compare_contract_routes(endpoints)
    if contract_drift.get("contract_files"):
        result["contract_drift"] = contract_drift
    if unresolved_route_includes:
        result["unresolved_includes"] = unresolved_route_includes
    return result
