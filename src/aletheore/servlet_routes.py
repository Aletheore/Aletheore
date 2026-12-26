"""Java Servlet routes: `@WebServlet` annotations and the `servlet-mapping` entries of web.xml.

A servlet answers the methods it overrides (`doGet`, `doPost`, ...); one that overrides none of them in the file read
(it inherits them, or comes from a library) is listed as ANY. A pattern that is not a string literal is not guessed."""
from __future__ import annotations

import re

from tree_sitter import Node

_VERBS = {"doGet": "GET", "doPost": "POST", "doPut": "PUT", "doDelete": "DELETE", "doHead": "HEAD",
          "doOptions": "OPTIONS", "doPatch": "PATCH"}
_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.S)
_SERVLET = re.compile(r"<servlet\b[^>]*>(.*?)</servlet>", re.S)
_MAPPING = re.compile(r"<servlet-mapping\b[^>]*>(.*?)</servlet-mapping>", re.S)
_NAME = re.compile(r"<servlet-name>\s*(.*?)\s*</servlet-name>", re.S)
_CLASS = re.compile(r"<servlet-class>\s*(.*?)\s*</servlet-class>", re.S)
_PATTERN = re.compile(r"<url-pattern>\s*(.*?)\s*</url-pattern>", re.S)


def _text(node: Node, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode(errors="replace")


def _strings(node: Node | None, source: bytes) -> list[str]:
    if node is None:
        return []
    if node.type == "string_literal":
        return [_text(node, source)[1:-1]]
    if node.type == "element_value_array_initializer":
        return [s for child in node.named_children for s in _strings(child, source)]
    return []


def _classes(root: Node):
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "class_declaration":
            yield node
        stack.extend(reversed(node.named_children))


def handlers(cls: Node, source: bytes) -> list[tuple[str, str]]:
    """(HTTP method, handler name) for each `do*` method the class declares."""
    body = cls.child_by_field_name("body")
    found = []
    for member in (body.named_children if body is not None else []):
        name = member.child_by_field_name("name") if member.type == "method_declaration" else None
        if name is not None and _text(name, source) in _VERBS:
            found.append((_VERBS[_text(name, source)], _text(name, source)))
    return found


def declared_servlets(root: Node, source: bytes) -> dict[str, list[tuple[str, str]]]:
    """Qualified class name -> its handlers, for the classes of one file."""
    package = next((c for c in root.named_children if c.type == "package_declaration"), None)
    prefix = _text(package.named_children[-1], source) + "." if package is not None and package.named_children else ""
    return {prefix + _text(name, source): handlers(cls, source)
            for cls in _classes(root) if (name := cls.child_by_field_name("name")) is not None}


def _entries(path: str, class_name: str, found: list[tuple[str, str]], rel_path: str, line: int) -> list[dict]:
    short = class_name.rsplit(".", 1)[-1]
    pairs = [(method, f"{short}.{handler}") for method, handler in found] or [("ANY", class_name)]
    return [{"method": method, "path": path, "framework": "servlet", "file": rel_path, "line": line,
             "handler": handler, "unresolved": False, "note": None} for method, handler in pairs]


def annotation_routes(root: Node, source: bytes, rel_path: str) -> list[dict]:
    entries: list[dict] = []
    for cls in _classes(root):
        modifiers = next((c for c in cls.children if c.type == "modifiers"), None)
        for ann in (modifiers.named_children if modifiers is not None else []):
            name, args = ann.child_by_field_name("name"), ann.child_by_field_name("arguments")
            if name is None or args is None or _text(name, source).rsplit(".", 1)[-1] != "WebServlet":
                continue
            paths: list[str] = []
            for arg in args.named_children:
                if arg.type == "element_value_pair":
                    key = arg.child_by_field_name("key")
                    if key is not None and _text(key, source) in ("value", "urlPatterns"):
                        paths += _strings(arg.child_by_field_name("value"), source)
                else:
                    paths += _strings(arg, source)
            class_name = cls.child_by_field_name("name")
            if class_name is None:
                continue
            for path in paths:
                entries += _entries(path, _text(class_name, source), handlers(cls, source), rel_path,
                                    ann.start_point[0] + 1)
    return entries


def web_xml_routes(text: str, rel_path: str, servlets: dict[str, list[tuple[str, str]]]) -> list[dict]:
    # read with patterns, not an XML parser: a scanned repository's XML is untrusted (entity expansion)
    text = _COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text)
    classes = {}
    for block in _SERVLET.findall(text):
        name, cls = _NAME.search(block), _CLASS.search(block)
        if name and cls:
            classes[name.group(1)] = cls.group(1)
    entries: list[dict] = []
    for mapping in _MAPPING.finditer(text):
        name = _NAME.search(mapping.group(1))
        cls = classes.get(name.group(1)) if name else None
        if cls is None:
            continue
        for pattern in _PATTERN.finditer(mapping.group(1)):
            line = text.count("\n", 0, mapping.start(1) + pattern.start()) + 1
            entries += _entries(pattern.group(1), cls, servlets.get(cls, []), rel_path, line)
    return entries
