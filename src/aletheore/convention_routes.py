"""Readers for frameworks that generate routes from documented conventions or from a table, rather than one call per route.

What they list is what the framework itself would register, derived from the declaration (Yii2 `yii\\rest\\UrlRule` config arrays, CakePHP
`resources()`, ThinkPHP route files, Vapor route tables); each says in a note which part it could not resolve (a module-id prefix, a
dynamic resource name).
Nothing here guesses: a value that is not a literal is reported unresolved.
"""

from __future__ import annotations

import re

from tree_sitter import Node

# ---- PHP array helpers ------------------------------------------------------------------------------------------------------


def _text(node: Node, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode(errors="replace")


def _php_string(node: Node | None, source: bytes) -> str | None:
    if node is None or node.type not in ("string", "encapsed_string"):
        return None
    content = next((c for c in node.children if c.type == "string_content"), None)
    return _text(content, source) if content is not None else ""


def _php_array(node: Node | None, source: bytes) -> list[tuple[str | None, Node]] | None:
    """[(literal string key or None for a positional element, value node)] of an array literal, else None."""
    if node is None or node.type != "array_creation_expression":
        return None
    items: list[tuple[str | None, Node]] = []
    for element in node.named_children:
        if element.type != "array_element_initializer":
            continue
        kids = [c for c in element.children if c.type not in ("=>", ",", "comment")]
        if len(kids) >= 2:
            items.append((_php_string(kids[0], source), kids[-1]))
        elif kids:
            items.append((None, kids[0]))
    return items


def _php_get(array: list[tuple[str | None, Node]], key: str) -> Node | None:
    return next((value for k, value in array if k == key), None)


def _php_string_list(node: Node | None, source: bytes) -> list[str] | None:
    items = _php_array(node, source)
    if items is None:
        return None
    return [s for _k, v in items if (s := _php_string(v, source)) is not None]


def _walk(root: Node):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.children))


def _pluralize(word: str) -> str:
    if re.search(r"[^aeiou]y$", word):
        return word[:-1] + "ies"
    if re.search(r"(s|x|z|ch|sh)$", word):
        return word + "es"
    return word + "s"


def _entry(framework: str, method: str, path: str, rel_path: str, node: Node, handler: str, note: str | None, unresolved: bool = False) -> dict:
    return {"method": method, "path": path if path.startswith("/") else "/" + path, "framework": framework, "file": rel_path,
            "line": node.start_point[0] + 1, "handler": handler, "unresolved": unresolved, "note": note}


# ---- Yii2: yii\rest\UrlRule -------------------------------------------------------------------------------------------------

_YII_DEFAULT_PATTERNS = {
    "PUT,PATCH {id}": "update", "DELETE {id}": "delete", "GET,HEAD {id}": "view", "POST": "create", "GET,HEAD": "index",
    "{id}": "options", "": "options",
}
_YII_VERBS = re.compile(r"^((?:GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS)(?:,(?:GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS))*)(?:\s+(.*))?$")


def extract_yii2_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    """Yii2 REST URL rules: `['class' => UrlRule::class, 'controller' => ['users' => 'auth'], 'only' => [..], 'extraPatterns' => [..]]`.
    The framework's own default patterns (`GET,HEAD {id}` view, `POST` create, ...) are merged with `extraPatterns` (which win) or
    replaced by `patterns`, then filtered by `only` / `except`. A controller given by name alone is pluralised, as Yii does; a
    `controller` map keeps its key. A `prefix` that is not a literal (`$this->id`, the module id) is not applied and the routes say so."""
    entries: list[dict] = []
    for node in _walk(root):
        items = _php_array(node, source)
        if not items:
            continue
        klass = _php_get(items, "class")
        if klass is None or "UrlRule" not in _text(klass, source) or "yii" not in source.decode(errors="replace").lower():
            continue
        controller = _php_get(items, "controller")
        if controller is None:
            continue
        names: list[str] = []
        controller_items = _php_array(controller, source)
        if controller_items is None:
            single = _php_string(controller, source)
            names = [single] if single is not None else []
            pluralize = True
        else:
            pluralize = not (_php_get(items, "pluralize") is not None and _text(_php_get(items, "pluralize"), source).strip().lower() == "false")
            names = [k if k is not None else (_php_string(v, source) or "") for k, v in controller_items]
            if all(k is None for k, _v in controller_items):  # a list of controller ids: pluralised url names
                names = [n.split("/")[-1] for n in names]
            else:
                pluralize = False  # `['users' => 'auth']`: the key is the url name, used as written
        if pluralize:
            names = [_pluralize(n) for n in names]
        prefix_node = _php_get(items, "prefix")
        prefix = _php_string(prefix_node, source)
        prefix_unresolved = prefix_node is not None and prefix is None
        patterns_node = _php_get(items, "patterns")
        patterns_items = _php_array(patterns_node, source)
        base = {k: _php_string(v, source) or "" for k, v in patterns_items if k is not None} if patterns_items is not None else dict(_YII_DEFAULT_PATTERNS)
        extra_items = _php_array(_php_get(items, "extraPatterns"), source) or []
        merged: dict[str, str] = {k: _php_string(v, source) or "" for k, v in extra_items if k is not None}
        for key, action in base.items():
            merged.setdefault(key, action)
        only = _php_string_list(_php_get(items, "only"), source) or []
        except_ = _php_string_list(_php_get(items, "except"), source) or []
        for name in names:
            for key, action in merged.items():
                if (only and action not in only) or action in except_:
                    continue
                match = _YII_VERBS.match(key)
                verbs, tail = (match.group(1).split(","), (match.group(2) or "")) if match else ([], key)
                parts = [p.strip("/") for p in ((prefix or ""), name, tail) if p and p.strip("/")]
                methods = verbs or (["OPTIONS"] if action == "options" else ["ANY"])
                for method in methods:
                    entries.append(_entry("yii2", method, "/" + "/".join(parts), rel_path, node, action,
                                          "the rule's prefix is the module id (not a literal); it is not in this path" if prefix_unresolved else None,
                                          prefix_unresolved))
    return entries


# ---- CakePHP: resources(), connect(), scope()/prefix() ---------------------------------------------------------------------

_CAKE_RESOURCE_ACTIONS = {  # action -> (verbs, path suffix), from CakePHP's RouteBuilder::resources
    "index": (["GET"], ""), "view": (["GET"], "/{id}"), "create": (["POST"], ""),
    "update": (["PUT", "PATCH"], "/{id}"), "delete": (["DELETE"], "/{id}"),
}


def _dasherize(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", name).replace("_", "-").lower()


def _singular(word: str) -> str:
    if word.endswith("ies"):
        return word[:-3] + "y"
    if re.search(r"(ss|us)$", word):
        return word
    return word[:-1] if word.endswith("s") else word


def _call_parts(node: Node, source: bytes) -> tuple[str, str, list[Node]] | None:
    if node.type not in ("member_call_expression", "scoped_call_expression"):
        return None
    receiver = node.child_by_field_name("object") if node.type == "member_call_expression" else node.child_by_field_name("scope")
    name, args = node.child_by_field_name("name"), node.child_by_field_name("arguments")
    if receiver is None or name is None or args is None:
        return None
    return _text(receiver, source), _text(name, source), [a.children[0] for a in args.named_children if a.type == "argument" and a.children]


def extract_cakephp_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    """CakePHP routes: `$routes->resources('Articles')` (index/view/create/update/delete, narrowed by `'only'`, nested through its
    callback as `/articles/{article_id}/comments`), `$routes->connect('/x', [.., '_method' => 'POST'])`, all under the enclosing
    `scope('/api', ..)` / `prefix('Api', ..)`. A resource name that is not a literal (`$this->getName()`) is taken from the service
    class's file name and the routes are marked unresolved."""
    entries: list[dict] = []
    stem = rel_path.replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".php")
    text = source.decode(errors="replace")

    def resource_chain(node: Node) -> tuple[list[str], list[str]]:
        """(path prefixes outermost first, enclosing resource path segments outermost first) around `node`."""
        prefixes: list[str] = []
        resources: list[str] = []
        parent = node.parent
        while parent is not None:
            call = _call_parts(parent, source)
            if call is not None and call[2]:
                name, args = call[1], call[2]
                if name == "scope" and (value := _php_string(args[0], source)) is not None and value.strip("/"):
                    prefixes.append(value.strip("/"))
                elif name == "prefix" and (value := _php_string(args[0], source)) is not None:
                    prefixes.append(_dasherize(value))
                elif name == "resources":
                    resource, _dyn = resource_name(args)
                    resources.append(f"{resource}/{{{_singular(resource.replace('-', '_'))}_id}}")
            parent = parent.parent
        return list(reversed(prefixes)), list(reversed(resources))

    def resource_name(args: list[Node]) -> tuple[str, bool]:
        literal = _php_string(args[0], source)
        if literal is not None:
            return _dasherize(literal), False
        return _dasherize(re.sub(r"(Service|Controller)$", "", stem)), True

    # A CakeDC Api service that defines no loadRoutes() inherits Service::loadRoutes(), which registers
    # `$routes->resources($this->getName(), $defaultOptions)` for the actions the service maps (read in cakedc/cakephp-api).
    if "CakeDC\\Api" in text and "function loadRoutes" not in text and re.search(r"\bclass\s+\w+\s+extends\s+\\?[\w\\]*Service\b", text):
        resource = _dasherize(re.sub(r"(Service|Controller)$", "", stem))
        for action, (verbs, suffix) in _CAKE_RESOURCE_ACTIONS.items():
            for verb in verbs:
                entries.append({"method": verb, "path": "/" + resource + suffix, "framework": "cakephp", "file": rel_path, "line": 1,
                                "handler": action, "unresolved": True,
                                "note": "from CakeDC Api's inherited default loadRoutes(); the resource name is the service class name, and only "
                                        "the actions the service maps answer"})
    for node in _walk(root):
        call = _call_parts(node, source)
        if call is None or not call[2]:
            continue
        _receiver, name, args = call
        if name == "resources":
            resource, dynamic = resource_name(args)
            options = _php_array(args[1], source) if len(args) > 1 else None
            only = _php_string_list(_php_get(options, "only"), source) if options is not None else None
            path_override = _php_string(_php_get(options, "path"), source) if options is not None else None
            prefixes, parents = resource_chain(node)
            base = [*prefixes, *parents, (path_override or resource).strip("/")]
            for action, (verbs, suffix) in _CAKE_RESOURCE_ACTIONS.items():
                if only is not None and action not in only:
                    continue
                for verb in verbs:
                    entries.append(_entry("cakephp", verb, "/" + "/".join(p.strip("/") for p in base if p) + suffix, rel_path, node, action,
                                          "the resource name is the service class name, not a literal in the file" if dynamic else None, dynamic))
        elif name == "mapAction" and len(args) >= 3:
            # CakeDC Api: `$this->mapAction('login', LoginAction::class, ['method' => ['POST'], 'path' => 'login'])` in a service class:
            # a custom action under the service's resource path (the service's file name gives the resource)
            options = _php_array(args[2], source)
            if options is None:
                continue
            method_node = _php_get(options, "method")
            methods = _php_string_list(method_node, source) or ([m] if (m := _php_string(method_node, source)) else [])
            path_node = _php_get(options, "path")
            sub = _php_string(path_node, source) if path_node is not None else (_php_string(args[0], source) or "")  # `'path' => ''` is the root
            sub = sub or ""
            resource = _dasherize(re.sub(r"(Service|Controller)$", "", stem))
            path = "/" + "/".join(p.strip("/") for p in (resource, sub) if p and p.strip("/"))
            path = re.sub(r"/:(\w+)", r"/{\1}", path)
            for method in (methods or ["ANY"]):
                entries.append(_entry("cakephp", method.upper(), path, rel_path, node, _php_string(args[0], source) or "action",
                                      "the resource name is the service class name, not a literal in the file", True))
        elif name == "connect" and (path := _php_string(args[0], source)) is not None:
            options = _php_array(args[1], source) if len(args) > 1 else None
            method_node = _php_get(options, "_method") if options is not None else None
            methods = _php_string_list(method_node, source) if method_node is not None and method_node.type == "array_creation_expression" \
                else ([m] if (m := _php_string(method_node, source)) else [])
            prefixes, _parents = resource_chain(node)
            full = "/" + "/".join(p.strip("/") for p in (*prefixes, path) if p and p.strip("/"))
            full = re.sub(r"/:(\w+)", r"/{\1}", full)
            for method in (methods or ["ANY"]):
                entries.append(_entry("cakephp", method.upper(), full, rel_path, node, "connect", None))
    return entries


# ---- ThinkPHP: Route::get(), rule(), resource(), group() ----------------------------------------------------------------------

_THINK_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "delete": "DELETE", "patch": "PATCH", "head": "HEAD", "options": "OPTIONS",
                "any": "ANY", "view": "GET", "redirect": "ANY"}  # think\Route registers view() as a GET rule and redirect() for every method
_THINK_RESOURCE_ACTIONS = {  # action -> (verb, path suffix), the `$rest` table of think\Route
    "index": ("GET", ""), "create": ("GET", "/create"), "edit": ("GET", "/{id}/edit"), "read": ("GET", "/{id}"),
    "save": ("POST", ""), "update": ("PUT", "/{id}"), "delete": ("DELETE", "/{id}"),
}


def _think_path(rule: str) -> str:
    """A ThinkPHP rule as a path: `:id` and `<id>` are a variable, `[:id]` and `<id?>` an optional one, and a trailing `$` only
    asks for a complete match (the table of `think\\route\\RuleItem::setRule`)."""
    rule = re.sub(r"\[:(\w+)\]|<(\w+)\?>", lambda m: "{" + (m.group(1) or m.group(2)) + "?}", rule.removesuffix("$"))
    return re.sub(r":(\w+)|<(\w+)>", lambda m: "{" + (m.group(1) or m.group(2)) + "}", rule)


def _think_resource_path(name: str) -> str:
    """`blog.comment` is the comments of one blog, `blog/{blog_id}/comment` (`think\\route\\Resource::parseGroupRule`)."""
    *parents, last = name.strip("/").split(".")
    return "/".join([*(f"{parent}/{{{parent}_id}}" for parent in parents), last])


def extract_thinkphp_routes(root: Node, source: bytes, rel_path: str, app: str | None = None) -> list[dict]:
    """ThinkPHP route files: `Route::get('hello/:name', 'index/hello')` and the other verbs (`view` and `redirect` too),
    `Route::rule('new/:id', 'News/read', 'GET|POST')` (every method without the third argument) and `Route::resource('blog', 'Blog')`
    (the seven routes of the framework's table, narrowed by `->only([..])` / `->except([..])` or by the same keys of ThinkPHP 5's
    options array), under the names of the enclosing `Route::group('admin', function () { .. })`. A group name, a method or an
    action list that is not a string literal is not guessed: the route is listed unresolved. A route whose own rule is not a
    literal is not listed. `app` names the application of a multi-app route file (`app/<name>/route/`): think-multi-app serves
    it under `/<name>`, and each route carries a note saying that this default is assumed."""
    entries: list[dict] = []

    def literal(node: Node | None) -> str | None:
        """The text of a string that interpolates nothing."""
        if node is None or any(child.type != "string_content" for child in node.named_children):
            return None
        return _php_string(node, source)

    def route_call(node: Node) -> tuple[str, list[Node]] | None:
        call = _call_parts(node, source) if node.type == "scoped_call_expression" else None
        return (call[1], call[2]) if call is not None and call[0].rsplit("\\", 1)[-1] == "Route" and call[2] else None

    def enclosing(node: Node) -> tuple[list[str], bool]:
        """(the path prefixes around `node`, outermost first; whether one of them is not a literal)."""
        prefixes: list[str] = []
        dynamic = False
        parent = node.parent
        while parent is not None:
            name, args = route_call(parent) or ("", [])
            if name == "group" and args[0].type not in ("anonymous_function", "arrow_function"):  # `group(function () {..})` names nothing
                # ThinkPHP 5: `Route::group(['name' => 'blog', 'prefix' => 'index/blog/'], ..)`. Only `name` is part of the URL:
                # `prefix`, as an option or as `->prefix(..)`, is put before the route address (the controller), not the rule.
                options = _php_array(args[0], source)
                named = args[0] if options is None else _php_get(options, "name")
                if named is not None:
                    prefix = literal(named)
                    dynamic = dynamic or prefix is None
                    prefixes.append(prefix or "")
            elif name == "resource" and (record := literal(args[0])) is not None:  # ThinkPHP 8: routes of the `$extend` closure
                prefixes.append(_think_resource_path(record) + "/{id}")
            parent = parent.parent
        return list(reversed(prefixes)), dynamic

    def resource_actions(node: Node, args: list[Node]) -> list[str] | None:
        """The actions a resource registers, or None when `only` / `except` is not a list of string literals."""
        chosen = {k: v for k, v in (_php_array(args[2], source) if len(args) > 2 else None) or [] if k in ("only", "except")}
        while node.parent is not None and node.parent.type == "member_call_expression" and node.parent.children[0].id == node.id:
            node = node.parent  # `Route::resource(..)->only([..])->middleware(..)`
            link = _call_parts(node, source)
            if link is not None and link[1] in ("only", "except") and link[2]:
                chosen[link[1]] = link[2][0]
        actions = list(_THINK_RESOURCE_ACTIONS)
        for key, value in chosen.items():
            items = _php_array(value, source)
            listed = [literal(item) for _key, item in items] if items is not None else [None]
            if None in listed:
                return None
            actions = [action for action in actions if (action in listed) == (key == "only")]
        return actions

    for node in _walk(root):
        name, args = route_call(node) or ("", [])
        rule = literal(args[0]) if name in _THINK_VERBS or name in ("rule", "resource") else None
        if rule is None:
            continue
        prefixes, dynamic = enclosing(node)
        target = args[1] if len(args) > 1 else None
        handler = literal(target) or "unknown"
        if target is not None and target.type in ("anonymous_function", "arrow_function"):
            handler = "closure"
        elif target is not None and target.type == "class_constant_access_expression":  # `Route::resource('cms', ArticleController::class)`
            handler = _text(target, source)

        def add(method: str | None, path: str, handler: str, unknown: str | None = None,
                node: Node = node, prefixes: list[str] = prefixes, dynamic: bool = dynamic) -> None:
            parts = [part.strip("/") for part in (app or "", *prefixes, path) if part.strip("/")]
            notes = [f"app/{app}/route: assumes think-multi-app's default /{app} prefix" if app else None,
                     "declared inside a Route::group whose name is not a string literal" if dynamic else None, unknown]
            entries.append(_entry("thinkphp", method, _think_path("/" + "/".join(parts)), rel_path, node, handler,
                                  "; ".join(n for n in notes if n) or None, dynamic or unknown is not None))

        if name == "resource":
            base = _think_resource_path(rule)
            actions = resource_actions(node, args)
            if actions is None:
                add(None, base, handler, "the resource's only / except is not a list of string literals")
            for action in actions or []:
                verb, suffix = _THINK_RESOURCE_ACTIONS[action]
                add(verb, base + suffix, f"{handler}/{action}")
        elif name == "rule" and len(args) > 2:
            methods = literal(args[2])
            if methods is None:
                add(None, rule, handler, "the request method is not a string literal")
            for method in (methods or "").split("|"):
                if method.strip():
                    add(method.strip().upper().replace("*", "ANY"), rule, handler)
        else:
            add(_THINK_VERBS.get(name, "ANY"), rule, handler)
    return entries


# ---- Vapor: route tables -----------------------------------------------------------------------------------------------------

_VAPOR_ENTRY = re.compile(r"\.init\(\s*method:\s*\.(get|post|put|delete|patch|head|options)\s*,\s*paths:\s*\[([^\]]*)\]")
_SWIFT_STRING = re.compile(r'^"((?:[^"\\]|\\.)*)"$')


def extract_vapor_route_table(text: str, rel_path: str) -> list[dict]:
    """Vapor applications that keep their routes in a table and register them in a loop (`.init(method: .post, paths: ["users",
    "login"], closure: ..)` entries, then `app.on(method, paths, use: closure)`). Path components are Swift string literals: a
    `":name"` component is a parameter (`{name}`); an entry with a component that is not a literal is skipped. Only repositories that
    depend on Vapor (Package.swift) reach this reader."""
    entries: list[dict] = []
    for match in _VAPOR_ENTRY.finditer(text):
        parts: list[str] = []
        for raw in (p.strip() for p in match.group(2).split(",") if p.strip()):
            literal = _SWIFT_STRING.match(raw)
            if literal is None or "\\(" in literal.group(1):
                parts = []
                break
            component = literal.group(1)
            parts.append("{" + component[1:] + "}" if component.startswith(":") else component)
        if not parts and match.group(2).strip():
            continue
        entries.append({"method": match.group(1).upper(), "path": "/" + "/".join(parts), "framework": "vapor", "file": rel_path,
                        "line": text.count("\n", 0, match.start()) + 1, "handler": "closure", "unresolved": False,
                        "note": "a route table entry: the application registers it in its own loop, so a group or prefix there is not in this path"})
    return entries
