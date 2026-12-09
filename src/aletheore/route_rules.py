"""Declarative route rules: a framework that registers routes by calling a verb on a receiver is described as data, not code.

A rule says which receivers carry routes (`$app`, `router`), which method names are HTTP verbs, how route groups nest, and which
argument holds the path and the handler. One engine per language family reads the syntax tree and applies every rule whose gate
text appears in the file. Adding a framework of this shape is an entry in `RULES`, with a test, and no new extractor function.

Rule fields
    framework  label put on every endpoint
    language   "php" or "js" (which syntax-tree adapter reads the file)
    gate       any of these byte strings must appear in the file (cheap pre-check; a rule never runs on files it does not name)
    receiver   regex; the object the verb is called on must match it entirely (`\\$app`, `(router|app)`)
    verbs      method name -> HTTP method (`"any": "ANY"`)
    group      None, or {"names": [...], "prefix": {"arg": 0} | {"option": "prefix"}}: calls that wrap routes under a path prefix,
               the prefix being the first argument, or the `prefix` key of an options array in the first argument
    dirs       optional: the file must sit under a directory of one of these names (`routes`), for receivers that are common
               variable names outside route files
    slash      True when a route path must start with "/" (so `$config->get('name')` is not read as a route)
    handler    index of the handler argument
"""

from __future__ import annotations

import re
from typing import Any, Callable

from tree_sitter import Node

Rule = dict[str, Any]

_PHP_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "delete": "DELETE", "patch": "PATCH", "options": "OPTIONS", "any": "ANY"}
_JS_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "delete": "DELETE", "patch": "PATCH", "options": "OPTIONS", "head": "HEAD", "all": "ANY"}

RULES: list[Rule] = [
    {   # Slim: $app->get('/x', handler); $app->group('/api', function () { ... })
        "framework": "slim", "language": "php", "gate": [b"Slim\\", b"Slim/"], "receiver": r"\$\w+",
        "verbs": _PHP_VERBS, "group": {"names": ["group"], "prefix": {"arg": 0}}, "slash": True, "handler": 1,
    },
    {   # Mezzio (Laminas): the same call shape as Slim, added as data only: $app->get('/x', Handler::class)
        "framework": "mezzio", "language": "php", "gate": [b"Mezzio\\"], "receiver": r"\$\w+",
        "verbs": _PHP_VERBS, "group": {"names": ["group"], "prefix": {"arg": 0}}, "slash": True, "handler": 1,
    },
    {   # Lumen / Laravel written on a router variable: $router->get('x', 'C@m'); $router->group(['prefix' => 'api'], fn)
        "framework": "laravel", "language": "php", "gate": [b"$router->"], "dirs": ["routes"], "receiver": r"\$(router|app)",
        "verbs": {**_PHP_VERBS, "head": "HEAD"}, "group": {"names": ["group"], "prefix": {"option": "prefix"}}, "slash": False, "handler": 1,
    },
]


def _text(node: Node, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode(errors="replace")


# ---- language adapters: each turns a syntax node into (receiver text, method name, argument nodes) or None -------------------

def _php_call(node: Node, source: bytes) -> tuple[str, str, list[Node]] | None:
    if node.type != "member_call_expression":
        return None
    receiver, name, args = node.child_by_field_name("object"), node.child_by_field_name("name"), node.child_by_field_name("arguments")
    if receiver is None or name is None or args is None:
        return None
    values = [a.children[0] for a in args.named_children if a.type == "argument" and a.children]
    return _text(receiver, source), _text(name, source), values


def _js_call(node: Node, source: bytes) -> tuple[str, str, list[Node]] | None:
    if node.type != "call_expression":
        return None
    func, args = node.child_by_field_name("function"), node.child_by_field_name("arguments")
    if func is None or func.type != "member_expression" or args is None:
        return None
    receiver, prop = func.child_by_field_name("object"), func.child_by_field_name("property")
    if receiver is None or prop is None:
        return None
    return _text(receiver, source), _text(prop, source), list(args.named_children)


def _php_string(node: Node | None, source: bytes) -> str | None:
    if node is None or node.type not in ("string", "encapsed_string"):
        return None
    content = next((c for c in node.children if c.type == "string_content"), None)
    return _text(content, source) if content is not None else ""


def _js_string(node: Node | None, source: bytes) -> str | None:
    if node is None or node.type != "string":
        return None
    return _text(node, source)[1:-1]


def _php_option(node: Node | None, key: str, source: bytes) -> str | None:
    """`['prefix' => 'api']`: the string value stored under `key`."""
    if node is None or node.type != "array_creation_expression":
        return None
    for element in node.named_children:
        if element.type == "array_element_initializer" and len(element.children) >= 3 and _php_string(element.children[0], source) == key:
            return _php_string(element.children[-1], source)
    return None


def _php_handler(node: Node | None, source: bytes) -> str:
    if node is None:
        return "unknown"
    if node.type in ("anonymous_function", "arrow_function", "anonymous_function_creation_expression"):
        return "closure"
    text = _text(node, source).strip("'\"")
    return text if len(text) < 80 else "unknown"


def _js_handler(node: Node | None, source: bytes) -> str:
    if node is None:
        return "unknown"
    if node.type in ("arrow_function", "function_expression", "function"):
        return "<anonymous>"
    text = _text(node, source)
    return text if len(text) < 80 else "unknown"


_ADAPTERS: dict[str, tuple[Callable, Callable, Callable, Callable]] = {
    "php": (_php_call, _php_string, _php_handler, _php_option),
    "js": (_js_call, _js_string, _js_handler, lambda *_: None),
}


def extract_with_rules(root: Node, source: bytes, rel_path: str, language: str, rules: list[Rule] | None = None) -> list[dict]:
    """Endpoints every applicable rule finds in one parsed file."""
    from aletheore.endpoints import _walk_tree  # imported here: endpoints imports this module

    call_of, string_of, handler_of, option_of = _ADAPTERS[language]
    parts = set(rel_path.replace("\\", "/").split("/")[:-1])
    active = [
        r for r in (RULES if rules is None else rules)
        if r["language"] == language and any(g in source for g in r["gate"]) and (not r.get("dirs") or parts & set(r["dirs"]))
    ]
    if not active:
        return []
    compiled = [(r, re.compile(r["receiver"])) for r in active]
    entries: list[dict] = []
    for node in _walk_tree(root):
        call = call_of(node, source)
        if call is None:
            continue
        receiver, name, args = call
        for rule, pattern in compiled:
            method = rule["verbs"].get(name)
            if method is None or not pattern.fullmatch(receiver) or not args:
                continue
            path = string_of(args[0], source)
            if path is None or (rule.get("slash") and not path.startswith("/")):
                continue
            prefixes: list[str] = []
            parent = node.parent
            while parent is not None:
                outer = call_of(parent, source)
                group = rule.get("group")
                if outer is not None and group and pattern.fullmatch(outer[0]) and outer[1] in group["names"] and outer[2]:
                    spec = group["prefix"]
                    prefix = string_of(outer[2][0], source) if "arg" in spec else option_of(outer[2][0], spec["option"], source)
                    if prefix and prefix.strip("/"):
                        prefixes.append(prefix.strip("/"))
                parent = parent.parent
            parts = [*reversed(prefixes), path.strip("/")]
            full = "/" + "/".join(p for p in parts if p)
            if len(args) > rule["handler"]:
                handler = handler_of(args[rule["handler"]], source)
            else:
                handler = "unknown"
            entries.append({
                "method": method, "path": full, "framework": rule["framework"], "file": rel_path, "line": node.start_point[0] + 1,
                "handler": handler, "unresolved": False, "note": None,
            })
    return entries
