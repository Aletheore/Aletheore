"""Route readers for languages the scanner has no grammar for (Groovy, Dart), working from the source text.

Both strip comments and string-aware braces first, so a route inside a comment or a brace inside a string never counts. They are
conservative: a path that is not a plain string literal is skipped, never guessed.
"""

from __future__ import annotations

import re

_VERBS = ("get", "post", "put", "delete", "patch", "head", "options")


def _blank_comments(text: str) -> str:
    """`//`, `/* */` and (for Groovy/Dart) nothing else, replaced by spaces so line numbers survive; strings are kept intact."""
    out: list[str] = []
    i, n, quote = 0, len(text), ""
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
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
        elif text.startswith("/*", i):
            while i < n and not text.startswith("*/", i):
                out.append("\n" if text[i] == "\n" else " ")
                i += 1
            out.extend((" ", " "))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


# ---- Groovy: Ratpack's handler DSL -----------------------------------------------------------------------------------------------

_GROOVY_BLOCK = re.compile(r"""\b(prefix|path)\s*\(\s*(?:"([^"]*)"|'([^']*)')\s*\)\s*\{""")
_GROOVY_ROUTE = re.compile(r"""\b(get|post|put|delete|patch|options)\b\s*(?:\(\s*(?:"([^"]*)"|'([^']*)')\s*\))?\s*\{""")


def extract_groovy_ratpack(text: str, rel_path: str) -> list[dict]:
    """Ratpack `handlers { get("books/:isbn") { .. } post { .. } prefix("api") { get(":id") { .. } } path("x") { byMethod { get { .. } } } }`.
    `prefix` / `path` blocks compose their paths; a verb with no path answers at the enclosing path. Needs `handlers {` in the file."""
    if "handlers" not in text:
        return []
    clean = _blank_comments(text)
    entries: list[dict] = []
    stack: list[tuple[int, str]] = []  # (brace depth at which the block was opened, path segment)
    depth = 0
    i, n = 0, len(clean)
    while i < n:
        ch = clean[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            while stack and stack[-1][0] >= depth:
                stack.pop()
            depth -= 1
        elif ch in "\"'":
            quote = ch
            i += 1
            while i < n and clean[i] != quote:
                i += 2 if clean[i] == "\\" else 1
        else:
            block = _GROOVY_BLOCK.match(clean, i) if clean[i] in "pP" and (i == 0 or not clean[i - 1].isalnum()) else None
            if block:
                stack.append((depth + 1, block.group(2) if block.group(2) is not None else block.group(3)))
                depth += 1
                i = block.end()
                continue
            route = _GROOVY_ROUTE.match(clean, i) if clean[i] in "gpdo" and (i == 0 or not (clean[i - 1].isalnum() or clean[i - 1] in "._")) else None
            if route:
                own = route.group(2) if route.group(2) is not None else route.group(3)
                parts = [seg.strip("/") for _d, seg in stack if seg.strip("/")] + ([own.strip("/")] if own and own.strip("/") else [])
                entries.append({"method": route.group(1).upper(), "path": "/" + "/".join(parts), "framework": "ratpack", "file": rel_path,
                                "line": clean.count("\n", 0, i) + 1, "handler": "closure", "unresolved": False, "note": None})
                depth += 1
                i = route.end()
                continue
        i += 1
    return entries


# ---- Dart: shelf_router -----------------------------------------------------------------------------------------------------

_DART_CALL = re.compile(r"""\b(\w*[rR]outer\w*|app)\s*\.\s*(get|post|put|delete|patch|head|options|all)\s*\(\s*(?:'([^']*)'|"([^"]*)")""")
_DART_ANNOTATION = re.compile(r"""@Route\s*\.\s*(get|post|put|delete|patch|head|options|all)\s*\(\s*(?:'([^']*)'|"([^"]*)")""")
_DART_MOUNT = re.compile(r"""\.\s*mount\s*\(""")


def extract_dart_shelf(text: str, rel_path: str) -> list[dict]:
    """shelf_router: `router.get('/users/<id>', handler)` and the generator form `@Route.get('/hello')` on service methods. A
    `mount('/api/', other.router)` prefix is not followed, so such files say so on each endpoint."""
    clean = _blank_comments(text)
    mounted = bool(_DART_MOUNT.search(clean))
    entries: list[dict] = []

    def add(verb: str, path: str, offset: int) -> None:
        path = re.sub(r"<(\w+)(?:[:|][^>]*)?>", r"{\1}", path)
        entries.append({"method": "ANY" if verb == "all" else verb.upper(), "path": path if path.startswith("/") else "/" + path,
                        "framework": "shelf_router", "file": rel_path, "line": clean.count("\n", 0, offset) + 1, "handler": "unknown",
                        "unresolved": mounted,
                        "note": "this file mounts another router; a prefix given there is not in this path" if mounted else None})

    for match in _DART_CALL.finditer(clean):
        add(match.group(2), match.group(3) if match.group(3) is not None else match.group(4), match.start())
    for match in _DART_ANNOTATION.finditer(clean):
        add(match.group(1), match.group(2) if match.group(2) is not None else match.group(3), match.start())
    return entries
