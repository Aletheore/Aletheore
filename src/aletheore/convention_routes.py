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
    if any(c.type != "string_content" for c in node.named_children):
        return None
    return "".join(_text(c, source) for c in node.named_children)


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


def _partly_unknown(node: Node | None, source: bytes) -> bool:
    """Whether a filter or method option is given but not every value in it is a literal."""
    if node is None:
        return False
    items = _php_array(node, source)
    values = [node] if items is None else [v for _k, v in items]
    return any(_php_string(v, source) is None for v in values)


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
            targets = [n.split("/")[-1] for n in names]
            pluralize = True
        else:
            pluralize = not (_php_get(items, "pluralize") is not None and _text(_php_get(items, "pluralize"), source).strip().lower() == "false")
            names = [k if k is not None else (_php_string(v, source) or "") for k, v in controller_items]
            if all(k is None for k, _v in controller_items):  # a list of controller ids: pluralised url names
                names = [n.split("/")[-1] for n in names]
                targets = list(names)
            else:
                pluralize = False  # `['users' => 'auth']`: the key is the url name, used as written
                # the controller each url name maps to: the last string of the target (`$this->id . '/auth'` -> auth)
                targets = [(re.findall(r"['\"]([^'\"]+)['\"]", _text(v, source)) or [k or ""])[-1].split("/")[-1] for k, v in controller_items]
        if pluralize:
            names = [_pluralize(n) for n in names]
        controller_for = dict(zip(names, targets))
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
        unknown_only = _partly_unknown(_php_get(items, "only"), source)
        unknown_filter = unknown_only or _partly_unknown(_php_get(items, "except"), source)
        if unknown_only:
            only = []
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
                    note = "the rule's prefix is the module id (not a literal); it is not in this path" if prefix_unresolved else None
                    if unknown_filter:
                        note = note or "the rule's only/except is not all literals; this action may be filtered out"
                    entries.append({**_entry("yii2", method, "/" + "/".join(parts), rel_path, node, action, note,
                                          prefix_unresolved or unknown_filter),
                                    "controller": controller_for.get(name)})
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
            unknown_only = options is not None and _partly_unknown(_php_get(options, "only"), source)
            if unknown_only:
                only = None
            prefixes, parents = resource_chain(node)
            base = [*prefixes, *parents, (path_override or resource).strip("/")]
            for action, (verbs, suffix) in _CAKE_RESOURCE_ACTIONS.items():
                if only is not None and action not in only:
                    continue
                for verb in verbs:
                    entries.append(_entry("cakephp", verb, "/" + "/".join(p.strip("/") for p in base if p) + suffix, rel_path, node, action,
                                          "the resource name is the service class name, not a literal in the file" if dynamic
                                          else "'only' is not all literals; this action may be filtered out" if unknown_only else None,
                                          dynamic or unknown_only))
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
                unknown = _partly_unknown(method_node, source)
                entries.append(_entry("cakephp", method.upper(), full, rel_path, node, "connect",
                                      "the method is not all literals" if unknown else None, unknown))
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


# ---- Hyperf: Router:: calls in config/routes.php, and controller annotations ----------------------------------------------------

_HYPERF_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "delete": "DELETE", "patch": "PATCH", "head": "HEAD"}
_HYPERF_MAPPINGS = {"RequestMapping": None, "GetMapping": ["GET"], "PostMapping": ["POST"], "PutMapping": ["PUT"],
                    "PatchMapping": ["PATCH"], "DeleteMapping": ["DELETE"]}  # RequestMapping takes its methods, GET and POST by default
_HYPERF_METHOD_CONSTANTS = {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}  # `RequestMapping::GET`
_FASTROUTE_PLACEHOLDER = re.compile(r"\{\s*([A-Za-z_][\w-]*)\s*(?::[^{}]*(?:\{[^{}]*\}[^{}]*)*)?\}")
_DOC_ANNOTATION = re.compile(r"@(\w+)\s*(?:\(((?:[^()\"]|\"(?:[^\"\\]|\\.)*\")*)\))?")
_DOC_ARGUMENT = re.compile(r"(?:(\w+)\s*=\s*)?(\"(?:[^\"\\]|\\.)*\"|\{[^{}]*\}|[\w\\:]+)")


def _php_literal(node: Node | None, source: bytes) -> str | None:
    """The text of a PHP string that interpolates nothing, else None."""
    if node is None or node.type not in ("string", "encapsed_string") or any(c.type != "string_content" for c in node.named_children):
        return None
    return _php_string(node, source)


def _fastroute_paths(route: str) -> list[str]:
    """The paths FastRoute's `Std` parser registers for one route: each optional tail (`/user[/{id:\\d+}[/{name}]]`) is one more
    route, and a placeholder's pattern is dropped (`{id:\\d+}` is `{id}`). A route FastRoute would refuse is listed as written."""
    trimmed = route.rstrip("]")
    parts, current, depth = [], "", 0
    for char in trimmed:
        depth += (char == "{") - (char == "}")
        if char == "[" and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += char
    parts.append(current)
    if len(parts) - 1 != len(route) - len(trimmed) or not all(parts[1:]):
        parts = [route]
    return [_FASTROUTE_PLACEHOLDER.sub(r"{\1}", "".join(parts[: i + 1])) for i in range(len(parts))]


def _hyperf_snake(value: str) -> str:
    """`Hyperf\\Stringable\\Str::snake`: `getUserInfo` is `get_user_info`."""
    value = re.sub(r"\s+", "", value[:1].upper() + value[1:])
    return re.sub(r"(.)(?=[A-Z])", r"\1_", value).lower()


def _hyperf_default_prefix(class_name: str) -> str:
    """The prefix Hyperf gives a controller whose annotation names none (`DispatcherFactory::getPrefix`):
    `App\\Controller\\Admin\\UserController` is served under `/admin/user`."""
    marker = "\\Controller\\"
    name = class_name[class_name.index(marker) + len(marker):] if marker in class_name else class_name
    name = name.replace("Controller", "", 1).replace("\\", "/")
    return "/" + _hyperf_snake(name).replace("/_", "/")


def _hyperf_annotations(declaration: Node, source: bytes) -> list[tuple[str, list, dict, int]]:
    """(name, positional values, named values, line) of each annotation on a class or method: PHP 8 attributes
    (`#[GetMapping(path: "x")]`) and Hyperf 2 docblock annotations (`@GetMapping(path="x")`). A value is a string, a list of strings,
    or None when it is not a literal."""

    def value_of(node: Node) -> str | list | None:
        if node.type == "array_creation_expression":
            return [value_of(item) for _key, item in _php_array(node, source) or []]
        if node.type == "class_constant_access_expression":  # `RequestMapping::GET`
            constant = _text(node, source).rsplit("::", 1)[-1]
            return constant if constant in _HYPERF_METHOD_CONSTANTS else None
        return _php_literal(node, source)

    found: list[tuple[str, list, dict, int]] = []
    comment = declaration.prev_named_sibling
    if comment is not None and comment.type == "comment" and _text(comment, source).startswith("/**"):
        text = _text(comment, source)
        for match in _DOC_ANNOTATION.finditer(text):
            positional: list = []
            named: dict = {}
            for key, raw in _DOC_ARGUMENT.findall(re.sub(r"\n\s*\*", " ", match.group(2) or "")):
                if raw.startswith('"'):
                    value: str | list | None = raw[1:-1]
                elif raw.startswith("{"):
                    value = re.findall(r"\"((?:[^\"\\]|\\.)*)\"", raw)
                else:
                    constant = raw.rsplit("::", 1)[-1]
                    value = constant if "::" in raw and constant in _HYPERF_METHOD_CONSTANTS else None
                if key:
                    named[key] = value
                else:
                    positional.append(value)
            found.append((match.group(1), positional, named, comment.start_point[0] + text.count("\n", 0, match.start()) + 1))
    for attributes in (c for c in declaration.children if c.type == "attribute_list"):
        for attribute in (n for n in _walk(attributes) if n.type == "attribute"):
            name = attribute.named_children[0] if attribute.named_children else None
            if name is None:
                continue
            positional, named = [], {}
            arguments = attribute.child_by_field_name("parameters")
            for argument in (a for a in (arguments.named_children if arguments is not None else []) if a.type == "argument"):
                key = argument.child_by_field_name("name")
                value_node = argument.named_children[-1]
                if key is not None:
                    named[_text(key, source)] = value_of(value_node)
                else:
                    positional.append(value_of(value_node))
            found.append((_text(name, source).rsplit("\\", 1)[-1], positional, named, attribute.start_point[0] + 1))
    return found


def _hyperf_argument(positional: list, named: dict, key: str, index: int) -> tuple[bool, str | list | None]:
    """(whether the argument was given, its value) by name or by position."""
    if key in named:
        return True, named[key]
    return (True, positional[index]) if len(positional) > index else (False, None)


def _hyperf_callable(node: Node, source: bytes) -> str | None:
    """`[App\\Controller\\B::class, 'c']` as `App\\Controller\\B@c`, the form annotation routes use; None for any other shape."""
    items = _php_array(node, source) if node.type == "array_creation_expression" else None
    if items is None or len(items) != 2 or any(key is not None for key, _v in items):
        return None
    owner, method = items[0][1], _php_literal(items[1][1], source)
    text = re.sub(r"\s+", "", _text(owner, source))
    if method is None or owner.type != "class_constant_access_expression" or not text.endswith("::class"):
        return None
    return text[: -len("::class")].lstrip("\\") + "@" + method


def _hyperf_methods(value: str | list | None) -> list[str] | None:
    """`methods="get,post"` or `methods: ["GET", "POST"]`, as RequestMapping normalises them; None when one is not a literal."""
    if isinstance(value, str):
        value = value.split(",")
    if value is None or any(v is None for v in value):
        return None
    return [v.replace(" ", "").upper() for v in value if v.strip()]


def extract_hyperf_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    """Hyperf routes, the two ways the framework registers them.

    Route files: `Router::addRoute(['GET', 'POST'], '/x', h)`, `Router::get('/x', h)` and the other verbs, under the prefixes of the
    enclosing `Router::addGroup('/api', fn)` calls. Hyperf joins a group prefix and a route by plain concatenation
    (`RouteCollector::addGroup`), so `addGroup('/user/', ..)` and `get('index', ..)` give `/user/index`.

    Annotations (`DispatcherFactory::handleController` / `handleAutoController`): a `Controller` class's `GetMapping` / `RequestMapping`
    / .. methods, and every public method of an `AutoController` class (`/prefix/method`, for GET, POST and HEAD unless
    `defaultMethods` says otherwise; an `index` method answers at the prefix too). A controller without a prefix is served under the
    one derived from its class name. A mapping path without a slash is relative to the prefix, one with a slash is absolute, and a
    mapping without a path is the method name in snake case.

    FastRoute's optional tails (`/user[/{id}]`) are one route each. Routes of a server other than `http` (`Router::addServer('ws', ..)`,
    `server: "ws"`) say so in a note. A group prefix, a controller prefix or a method list that is not a literal is not guessed: the route
    is listed unresolved. A route whose own path is not a literal is not listed."""
    entries: list[dict] = []

    def add(methods: list[str] | None, path: str, line: int, handler: str, notes: list[str | None], unresolved: bool) -> None:
        for full in _fastroute_paths(path):
            for method in [None] if methods is None else methods:  # an empty list registers nothing
                entries.append({"method": method, "path": full if full.startswith("/") else "/" + full, "framework": "hyperf",
                                "file": rel_path, "line": line, "handler": handler, "unresolved": unresolved or methods is None,
                                "note": "; ".join(n for n in notes if n) or None})

    def router_call(node: Node) -> tuple[str, list[Node]] | None:
        call = _call_parts(node, source) if node.type == "scoped_call_expression" else None
        return (call[1], call[2]) if call is not None and call[0].rsplit("\\", 1)[-1] == "Router" and call[2] else None

    def server_note(server: str | list | None) -> str | None:
        if server in (None, "http"):
            return None if server else "registered on a server whose name is not a string literal"
        return f"registered on the Hyperf server '{server}', not the http one"

    for node in _walk(root):
        name, args = router_call(node) or ("", [])
        if name not in _HYPERF_VERBS and not (name == "addRoute" and len(args) > 1):
            continue
        route = _php_literal(args[1] if name == "addRoute" else args[0], source)
        if route is None:
            continue
        methods: list[str] | None = [_HYPERF_VERBS[name]] if name in _HYPERF_VERBS else None
        if name == "addRoute":
            listed = _php_array(args[0], source)
            methods = _hyperf_methods([_php_literal(v, source) for _k, v in listed] if listed is not None else _php_literal(args[0], source))
        prefixes, dynamic, notes = [], False, []
        parent = node.parent
        while parent is not None:
            outer, outer_args = router_call(parent) or ("", [])
            if outer == "addGroup":
                prefix = _php_literal(outer_args[0], source)
                dynamic = dynamic or prefix is None
                prefixes.append(prefix or "")
            elif outer == "addServer":
                notes.append(server_note(_php_literal(outer_args[0], source)))
            parent = parent.parent
        target = args[2] if name == "addRoute" and len(args) > 2 else args[1] if name != "addRoute" and len(args) > 1 else None
        handler = "unknown" if target is None else "closure" if target.type in ("anonymous_function", "arrow_function") else (
            _php_literal(target, source) or _hyperf_callable(target, source) or re.sub(r"\s+", "", _text(target, source))[:80])
        if dynamic:
            notes.append("declared inside a Router::addGroup whose prefix is not a string literal")
        if methods is None:
            notes.append("the request method is not a string literal")
        add(methods, "".join(reversed(prefixes)) + route, node.start_point[0] + 1, handler, notes, dynamic)

    if b"Hyperf\\HttpServer\\Annotation" not in source:
        return entries
    namespace = next((n for n in _walk(root) if n.type == "namespace_definition"), None)
    namespace_name = namespace.child_by_field_name("name") if namespace is not None else None
    for declaration in (n for n in _walk(root) if n.type == "class_declaration"):
        class_name = declaration.child_by_field_name("name")
        body = declaration.child_by_field_name("body")
        if class_name is None or body is None:
            continue
        qualified = (_text(namespace_name, source) + "\\" if namespace_name is not None else "") + _text(class_name, source)
        controllers = [a for a in _hyperf_annotations(declaration, source) if a[0] in ("Controller", "AutoController")]
        if not controllers:
            continue
        kind, positional, named, _line = controllers[0]
        given, prefix = _hyperf_argument(positional, named, "prefix", 0)
        server_given, server = _hyperf_argument(positional, named, "server", 1)
        notes = [server_note(server if server_given else "http")]
        dynamic = given and not isinstance(prefix, str)
        if dynamic:  # listed without the prefix, not under the one the class name would give
            notes.append(f"the {kind} prefix is not a string literal")
            prefix = ""
        else:
            prefix = prefix or _hyperf_default_prefix(qualified)
            prefix = prefix if prefix.startswith("/") else "/" + prefix
        if kind == "AutoController" and any(c.type == "base_clause" for c in declaration.children):
            notes.append("the class has a parent: Hyperf also routes the parent's public methods, which are not listed here")
        for method in (m for m in body.named_children if m.type == "method_declaration"):
            method_name = _text(method.child_by_field_name("name"), source)
            handler = f"{qualified}@{method_name}"
            if kind == "AutoController":
                modifiers = {_text(c, source) for c in method.children if c.type == "visibility_modifier"}
                if method_name.startswith("__") or modifiers - {"public"}:
                    continue
                listed, default_methods = _hyperf_argument(positional, named, "defaultMethods", 3)
                verbs = _hyperf_methods(default_methods) if listed else ["GET", "POST", "HEAD"]
                for path in [prefix + "/" + method_name] + ([prefix] if method_name == "index" else []):
                    add(verbs, path, method.start_point[0] + 1, handler, notes, dynamic)
                continue
            for mapping, args, keywords, line in _hyperf_annotations(method, source):
                if mapping not in _HYPERF_MAPPINGS:
                    continue
                has_path, path = _hyperf_argument(args, keywords, "path", 0)
                if has_path and not isinstance(path, str):
                    continue
                verbs = _HYPERF_MAPPINGS[mapping]
                if verbs is None:
                    listed, given_methods = _hyperf_argument(args, keywords, "methods", 1)
                    verbs = _hyperf_methods(given_methods) if listed else ["GET", "POST"]
                if not has_path:
                    full = prefix + "/" + _hyperf_snake(method_name)
                elif path == "":
                    full = prefix
                elif not path.startswith("/"):
                    full = prefix.rstrip("/") + "/" + path
                else:
                    full = path
                method_notes = notes + ([] if verbs is not None else ["the request method is not a string literal"])
                add(verbs, full, line, handler, method_notes, dynamic and not (has_path and path.startswith("/")))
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
