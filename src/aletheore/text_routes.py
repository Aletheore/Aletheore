"""Route readers for languages the scanner has no grammar for (Groovy, Dart), working from the source text.

Both strip comments and string-aware braces first, so a route inside a comment or a brace inside a string never counts. They are
conservative: a path that is not a plain string literal is skipped, never guessed.
"""

from __future__ import annotations

import posixpath
import re

from aletheore.more_text_routes import _balanced, _blank_line_comments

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


_CPP_RAW_STRING = re.compile(r'(?:u8|u|U|L)?R"([^ ()\\\t\r\n]{0,16})\(')


def _quoted_spans(text: str) -> list[tuple[int, int]]:
    """Offsets occupied by C/C++ ordinary and raw string or char literals."""
    spans = []
    i = 0
    while i < len(text):
        raw = _CPP_RAW_STRING.match(text, i)
        if raw:
            start = i
            terminator = ")" + raw.group(1) + '"'
            end = text.find(terminator, raw.end())
            i = len(text) if end < 0 else end + len(terminator)
            spans.append((start, i))
            continue
        if text[i] not in "\"'":
            i += 1
            continue
        quote, start = text[i], i
        i += 1
        while i < len(text):
            if text[i] == "\\":
                i += 2
            elif text[i] == quote:
                i += 1
                break
            else:
                i += 1
        spans.append((start, i))
    return spans


def _inside_quoted(offset: int, spans: list[tuple[int, int]]) -> bool:
    return any(start <= offset < end for start, end in spans)


# ---- Groovy: Ratpack's handler DSL -----------------------------------------------------------------------------------------------

_GROOVY_BLOCK = re.compile(r"""\b(prefix|path)\s*\(\s*(?:"([^"]*)"|'([^']*)')\s*\)\s*\{""")
_GROOVY_ROUTE = re.compile(r"""\b(get|post|put|delete|patch|options)\b\s*(?:\(\s*(?:"([^"]*)"|'([^']*)')\s*\))?\s*\{""")


_GROOVY_MOUNT = re.compile(r"""prefix\s*\(\s*(?:"([^"]*)"|'([^']*)')\s*\)\s*\{([^{}]*)\}""")
_GROOVY_MOUNTED_CLASS = re.compile(r"registry\s*\.\s*get\s*\(\s*(\w+)(?:\.class)?\s*\)|new\s+(\w+)\s*\(")


def groovy_ratpack_mounts(text: str) -> dict[str, str]:
    """class name -> prefix, from `prefix("api/book") { all chain(registry.get(BookRestEndpoint)) }` or `{ insert new X() }` blocks:
    how a Ratpack handler class written in another file is attached to the URL space."""
    mounts: dict[str, str] = {}
    for m in _GROOVY_MOUNT.finditer(_blank_comments(text)):
        prefix = m.group(1) if m.group(1) is not None else m.group(2)
        for c in _GROOVY_MOUNTED_CLASS.finditer(m.group(3)):
            mounts.setdefault(c.group(1) or c.group(2), prefix)
    return mounts


# `function () use ($x): void { require ...; }` (optionally `static`, by reference) or `fn() => require ...`;
# the return type may be a union or an intersection, and the arrow's operand may be parenthesized: `require(...)`
_WEBMAN_RETURN_TYPE = r"""(?::\s*\??[\w\\]+(?:\s*[|&]\s*\??[\w\\]+)*\s*)?"""
_WEBMAN_REQUIRE_GROUP = re.compile(
    r"""Route::group\(\s*(['"])(?P<prefix>[^'"]*)\1\s*,\s*(?:static\s+)?"""
    r"""(?:function\s*&?\s*\([^)]*\)\s*(?:use\s*\([^)]*\)\s*)?""" + _WEBMAN_RETURN_TYPE
    + r"""\{(?P<body>(?:\s*(?:require|include)(?:_once)?\b[^;{}]*;)+)\s*\}"""
    r"""|fn\s*&?\s*\([^)]*\)\s*""" + _WEBMAN_RETURN_TYPE
    + r"""=>\s*(?P<arrow>(?:require|include)(?:_once)?\b(?:[^;{}()]|\((?:[^;{}()]|\([^;{}()]*\))*\))*)\))"""
)
# `__DIR__ . '<path>'`, `dirname(__DIR__) . '<path>'` or `base_path('<path>')`
_WEBMAN_REQUIRED_FILE = re.compile(
    r"""(?:(?P<up>dirname\(\s*)?__DIR__(?(up)\s*\))\s*\.\s*|(?P<root>base_path)\(\s*)(['"])(?P<path>[^'"]+)\3"""
)


def webman_require_mounts(text: str, rel_path: str) -> dict[str, list[str]]:
    """required route file (repo-relative) -> prefixes, from `Route::group('/admin', function () { require __DIR__ . '/../app/admin/route.php'; })`:
    how a webman route file written apart from its group gets the group's prefix. Only a group whose body is nothing but such requires.
    A file required by several groups is mounted under each of their prefixes. `base_path()` is the project root, the parent of
    the `config/` directory that holds the route file; in a plugin's `config/` it is not known here, so that require is skipped."""
    base = posixpath.dirname(rel_path)
    mounts: dict[str, list[str]] = {}
    for m in _WEBMAN_REQUIRE_GROUP.finditer(_blank_comments(text)):
        for required in _WEBMAN_REQUIRED_FILE.finditer(m.group("body") or m.group("arrow")):
            if required.group("root"):
                if posixpath.basename(base) != "config" or "plugin" in base.split("/"):
                    continue
                directory = posixpath.dirname(base)
            else:
                directory = posixpath.dirname(base) if required.group("up") else base
            prefixes = mounts.setdefault(posixpath.normpath(posixpath.join(directory, required.group("path").lstrip("/"))), [])
            if m.group("prefix") not in prefixes:
                prefixes.append(m.group("prefix"))
    return mounts


def extract_groovy_ratpack(text: str, rel_path: str, mounts: dict[str, str] | None = None) -> list[dict]:
    """Ratpack `handlers { get("books/:isbn") { .. } post { .. } prefix("api") { get(":id") { .. } } path("x") { byMethod { get { .. } } } }`.
    `prefix` / `path` blocks compose their paths; a verb with no path answers at the enclosing path. Needs `handlers {` in the file."""
    chain_class = "GroovyChainAction" in text or "Action<Chain>" in text
    if "handlers" not in text and not chain_class:
        return []
    clean = _blank_comments(text)
    stem = rel_path.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    base = ""
    mounted = True
    if chain_class and "handlers" not in text:
        mounted = bool(mounts) and stem in mounts
        base = (mounts or {}).get(stem, "")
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
                parts = [base.strip("/")] * bool(base.strip("/")) + [seg.strip("/") for _d, seg in stack if seg.strip("/")] \
                    + ([own.strip("/")] if own and own.strip("/") else [])
                entries.append({"method": route.group(1).upper(), "path": "/" + "/".join(parts), "framework": "ratpack", "file": rel_path,
                                "line": clean.count("\n", 0, i) + 1, "handler": "closure", "unresolved": not mounted,
                                "note": None if mounted else "a handler class: the chain that mounts it is not in the repository, so its prefix is unknown"})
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


# ---- C++ web frameworks ------------------------------------------------------------------------------------------------------

_CPP_HTTPLIB = re.compile(r"""\b(\w+)\s*(?:\.|->)\s*(Get|Post|Put|Delete|Patch|Options)\s*\(\s*(?:R)?"([^"]*)"\s*[,)]""")
_CPP_CROW = re.compile(r"""CROW_ROUTE\s*\(\s*\w+\s*,\s*"([^"]*)"\s*\)((?:\s*\.\s*methods\s*\([^)]*\))?)""")
_CPP_CROW_METHOD = re.compile(r'"(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)"_method|HTTPMethod::(Get|Post|Put|Delete|Patch|Head|Options)', re.I)
_CPP_OATPP = re.compile(r'\bENDPOINT(?:_ASYNC)?\s*\(\s*"(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)"\s*,\s*"([^"]*)"')
_CPP_PISTACHE = re.compile(r'\bRoutes\s*::\s*(Get|Post|Put|Delete|Patch|Options)\s*\(\s*\w+\s*,\s*"([^"]*)"')
_CPP_DROGON_ADD = re.compile(r'\b(?:ADD_METHOD_TO|ADD_METHOD_VIA_REGEX)\s*\(\s*[\w:]+\s*,\s*"([^"]*)"\s*,([^)]*)\)')
_CPP_DROGON_REL = re.compile(r'\bMETHOD_ADD\s*\(\s*[\w:]+\s*,\s*"([^"]*)"\s*,([^)]*)\)')
_CPP_DROGON_PREFIX = re.compile(r'\bPATH_ADD\s*\(\s*"([^"]*)"')
_CPP_DROGON_VERBS = re.compile(r"\b(Get|Post|Put|Delete|Patch|Head|Options)\b")


def extract_cpp_routes(text: str, rel_path: str) -> list[dict]:
    """C++ web frameworks from source text: cpp-httplib `svr.Get("/x", h)`, Crow `CROW_ROUTE(app, "/x").methods("POST"_method)`
    (GET without `.methods`), oat++ `ENDPOINT("GET", "/x/{id}", ..)`, Pistache `Routes::Get(router, "/x", ..)` and Drogon
    `ADD_METHOD_TO(Ctl::f, "/x", Get, Post)` / `METHOD_ADD` under the class's `PATH_ADD("/prefix")`."""
    clean = _blank_comments(text)
    entries: list[dict] = []
    strings = _quoted_spans(clean)

    def add(framework: str, method: str, path: str, offset: int, note: str | None = None) -> None:
        entries.append({"method": method, "path": path if path.startswith("/") else "/" + path, "framework": framework, "file": rel_path,
                        "line": clean.count("\n", 0, offset) + 1, "handler": "unknown", "unresolved": False, "note": note})

    if "httplib" in clean:
        # httplib's `Client` has `.Get("/path")` too, so only receivers that are servers count: declared as a (SSL)Server, or named
        # like one; anything named like a client, or declared as one, never does.
        declared_servers = set(re.findall(r"\b(?:SSL)?Server\s*[&*]?\s*(\w+)", clean))
        declared_clients = set(re.findall(r"\b(?:SSL)?Client\s*[&*]?\s*(\w+)", clean))

        def is_server(name: str) -> bool:
            lowered = name.lower()
            if name in declared_clients or re.search(r"cli", lowered):
                return False
            return name in declared_servers or bool(re.search(r"svr|srv|server", lowered))

        for m in _CPP_HTTPLIB.finditer(clean):
            if not _inside_quoted(m.start(), strings) and m.group(3).startswith("/") and is_server(m.group(1)):
                add("cpp_httplib", m.group(2).upper(), m.group(3), m.start())
    if "wfrest" in clean:
        for m in re.finditer(r'\b(\w+)\s*(?:\.|->)\s*(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\s*\(\s*"(/[^"]*)"', clean):
            if not _inside_quoted(m.start(), strings) and re.search(r"svr|srv|server|app", m.group(1).lower()):
                add("wfrest", m.group(2), m.group(3), m.start())
    if "cinatra" in clean:
        for m in re.finditer(r'set_http_handler\s*<\s*([A-Z,\s]+)>\s*\(\s*"(/[^"]*)"', clean):
            if _inside_quoted(m.start(), strings):
                continue
            for verb in re.findall(r"[A-Z]+", m.group(1)):
                add("cinatra", verb, m.group(2), m.start())
    if "CROW_ROUTE" in clean:
        for m in _CPP_CROW.finditer(clean):
            if _inside_quoted(m.start(), strings):
                continue
            verbs = [(a or b).upper() for a, b in _CPP_CROW_METHOD.findall(m.group(2))] or ["GET"]
            for verb in verbs:
                add("crow", verb, re.sub(r"<[a-z]+>", lambda x: "{" + x.group(0)[1:-1] + "}", m.group(1)), m.start())
    if "ENDPOINT" in clean:
        for m in _CPP_OATPP.finditer(clean):
            if _inside_quoted(m.start(), strings):
                continue
            add("oatpp", m.group(1), m.group(2), m.start())
    if "Pistache" in clean or "Routes::" in clean:
        for m in _CPP_PISTACHE.finditer(clean):
            if _inside_quoted(m.start(), strings):
                continue
            add("pistache", m.group(1).upper(), m.group(2), m.start())
    if "drogon" in clean.lower():
        prefix = next((p.group(1) for p in _CPP_DROGON_PREFIX.finditer(clean)), "")
        for pattern, relative in ((_CPP_DROGON_ADD, False), (_CPP_DROGON_REL, True)):
            for m in pattern.finditer(clean):
                if _inside_quoted(m.start(), strings):
                    continue
                path = "/".join(p.strip("/") for p in ((prefix if relative else ""), m.group(1)) if p and p.strip("/"))
                for verb in _CPP_DROGON_VERBS.findall(m.group(2)) or ["Get"]:
                    add("drogon", verb.upper(), "/" + path, m.start(),
                        "path parameters are written `{1}`, `{name}` or a regex by Drogon; listed as declared" if "{" in path else None)
    return entries


# ---- C web frameworks ------------------------------------------------------------------------------------------------------

_C_ROUTE_REGISTRATION = re.compile(
    r"\b(?P<api>mg_set_request_handler|evhttp_set_cb|kore_route|onion_url_add)"
    r"\s*\(\s*(?:(?:[^,()]|\([^()]*\))*?,\s*)?"
    r"(?:\"(?P<dq>[^\"]+)\"|'(?P<sq>[^']+)')"
)
_MONGOOSE_URI_MATCH = re.compile(
    r"\b(?P<api>mg_http_match_uri|mg_match)\s*\(\s*[^,]+,\s*"
    r"(?:mg_str\s*\(\s*)?(?:\"(?P<dq>[^\"]+)\"|'(?P<sq>[^']+)')"
)


def extract_c_routes(text: str, rel_path: str) -> list[dict]:
    """Extract routes registered by common C HTTP servers.

    These registration APIs bind a path to a handler but allow the handler to
    decide which verbs it accepts. Keep that distinction visible as ANY and
    explain the limitation instead of inventing a verb.
    """
    clean = _blank_comments(text)
    strings = _quoted_spans(clean)
    frameworks = {
        "mg_set_request_handler": "civetweb",
        "evhttp_set_cb": "libevent",
        "kore_route": "kore",
        "onion_url_add": "onion",
    }
    entries = []
    for match in _C_ROUTE_REGISTRATION.finditer(clean):
        if _inside_quoted(match.start("api"), strings):
            continue
        path = match.group("dq") or match.group("sq")
        if not path or not path.startswith("/"):
            continue
        entries.append({
            "method": "ANY", "path": path, "framework": frameworks[match.group("api")],
            "file": rel_path, "line": clean.count("\n", 0, match.start()) + 1,
            "handler": "unknown", "unresolved": False,
            "note": "the registration binds a path; the handler's method checks are not resolved",
        })
    if "mg_http_match_uri" in clean or "mg_match" in clean:
        for match in _MONGOOSE_URI_MATCH.finditer(clean):
            if _inside_quoted(match.start("api"), strings):
                continue
            path = match.group("dq") or match.group("sq")
            if not path.startswith("/"):
                continue
            wildcard = "#" in path
            if wildcard:
                path = re.sub(r"#+", "{path}", path)
            path = re.sub(r"\*+", "{segment}", path)
            entries.append({
                "method": "ANY", "path": path, "framework": "mongoose",
                "file": rel_path, "line": clean.count("\n", 0, match.start()) + 1,
                "handler": "unknown", "unresolved": False, "confidence": "inferred",
                "note": "URI guard found; method checks are not resolved" + ("; Mongoose wildcard normalized as a route parameter" if wildcard else ""),
            })
    return entries


# ---- Scala: Scalatra, Akka HTTP ----------------------------------------------------------------------------------------------

_SCALATRA = re.compile(r'^\s*(get|post|put|delete|patch|options|head)\s*\(\s*"([^"]*)"\s*\)\s*\{', re.M)
_AKKA_TOKEN = re.compile(r'\b(pathPrefix|pathEndOrSingleSlash|pathEnd|pathSingleSlash|path|get|post|put|delete|patch|options|head)\b\s*(\()?')
_AKKA_SEGMENT_TYPES = {"Segment", "IntNumber", "LongNumber", "JavaUUID", "DoubleNumber", "HexIntNumber", "HexLongNumber", "Remaining", "RemainingPath"}


def _akka_path(expression: str) -> str | None:
    """`"users" / LongNumber / "items"` -> `users/{param}/items`; None if a component is neither a literal nor a known matcher."""
    parts: list[str] = []
    for raw in re.split(r"\s*/\s*", expression.strip()):
        raw = raw.strip()
        if not raw:
            continue
        literal = re.fullmatch(r'"([^"]*)"', raw)
        if literal:
            parts.append(literal.group(1))
        elif raw in _AKKA_SEGMENT_TYPES:
            parts.append("{param}")
        elif re.fullmatch(r"\w+\.?\w*", raw) and raw[0].isupper():
            parts.append("{" + raw.lower() + "}")
        else:
            return None
    return "/".join(parts)


def extract_scala_dsl_routes(text: str, rel_path: str) -> list[dict]:
    """Scalatra `get("/items/:id") { .. }` and Akka HTTP's nested directives (`pathPrefix("api") { path("users" / LongNumber) {
    id => get { .. } } }`, with `pathEnd` / `pathSingleSlash`): prefixes compose through braces; a verb directive inside a path
    block is a route at that path. Mounting (`mount(new X, "/api/*")`, `Route.seal`) is not followed, and each endpoint says so."""
    clean = _blank_comments(text)
    entries: list[dict] = []
    note = "where this route is mounted is not followed; a prefix added there is not in this path"
    if "org.scalatra" in clean:
        for m in _SCALATRA.finditer(clean):
            entries.append({"method": m.group(1).upper(), "path": m.group(2), "framework": "scalatra", "file": rel_path,
                            "line": clean.count("\n", 0, m.start()) + 1, "handler": "block", "unresolved": False, "note": note})
    verbs_open: list[str] = []
    if "akka.http" in clean or "pekko.http" in clean:
        # Each directive block is pushed as (brace depth, path segment, kind). A route is listed the moment both a verb block and a path
        # block are open, whichever was written first (`path("x") { get {..} }` or `get { path("x") {..} }`).
        stack: list[tuple[int, str, str]] = []
        depth, i, n = 0, 0, len(clean)
        pending: tuple[str, str] | None = None  # (segment, kind) waiting for its `{`

        def here() -> str:
            return "/" + "/".join(seg for _d, seg, k in stack if seg and k in ("prefix", "path"))

        def emit(method: str, offset: int) -> None:
            entries.append({"method": method, "path": here(), "framework": "akka_http", "file": rel_path,
                            "line": clean.count("\n", 0, offset) + 1, "handler": "directive", "unresolved": False, "note": note})

        while i < n:
            ch = clean[i]
            if ch == "{":
                depth += 1
                if pending is not None:
                    segment, kind = pending
                    pending = None
                    if kind == "verb":
                        stack.append((depth, "", "verb"))
                        if any(k == "path" for _d, _s, k in stack[:-1]) and stack[-2][2] == "path":
                            emit(segment, i)  # verb written directly inside a path block
                    else:
                        stack.append((depth, segment, kind))
                        if kind == "path" and verbs_open:
                            emit(verbs_open[-1], i)  # a verb block wraps this path block
            elif ch == "}":
                while stack and stack[-1][0] >= depth:
                    entry = stack.pop()
                    if entry[2] == "verb" and verbs_open:
                        verbs_open.pop()
                depth -= 1
            elif ch == '"':
                i += 1
                while i < n and clean[i] != '"':
                    i += 2 if clean[i] == "\\" else 1
            elif ch.isalpha() and (i == 0 or not (clean[i - 1].isalnum() or clean[i - 1] in "._")):
                m = _AKKA_TOKEN.match(clean, i)
                if m:
                    name, has_args = m.group(1), m.group(2)
                    if name in ("pathPrefix", "path") and has_args:
                        depth_paren, j = 1, m.end()
                        while j < n and depth_paren:
                            depth_paren += (clean[j] == "(") - (clean[j] == ")")
                            j += 1
                        converted = _akka_path(clean[m.end() : j - 1])
                        if converted is not None:
                            pending = (converted, "prefix" if name == "pathPrefix" else "path")
                        i = j
                        continue
                    if name in ("pathEnd", "pathEndOrSingleSlash", "pathSingleSlash"):
                        pending = ("", "path")
                    elif name in ("get", "post", "put", "delete", "patch", "options", "head") and not has_args:
                        tail = clean[m.end() :].lstrip()
                        if tail.startswith("{"):
                            pending = (name.upper(), "verb")
                            verbs_open.append(name.upper())
            i += 1
    return entries


# ---- Python web.py ---------------------------------------------------------------------------------------------------------

def extract_webpy_routes(text: str, rel_path: str) -> list[dict]:
    """web.py: `urls = ("/", "index", "/users/(\\d+)", "user")` pairs a path regex with a class, and the class's `GET`/`POST`/... methods are the
    verbs. A capture group in the path is listed as `{}`; a class not defined in the file is listed as ANY."""
    if "web.application" not in text and "import web" not in text:
        return []
    clean = _blank_line_comments(text, "#")
    m = re.search(r"\burls\s*=\s*\(", clean)
    if m is None:
        return []
    body = clean[m.end() : _balanced(clean, m.end() - 1, "(", ")") - 1]
    pairs = re.findall(r"""(["'])(.*?)\1\s*,\s*(["'])(\w[\w.]*)\3""", body)
    entries: list[dict] = []
    for _q1, path, _q2, klass in pairs:
        if not path.startswith("/"):
            continue
        cls = re.search(rf"^class\s+{re.escape(klass.split('.')[-1])}\b[^\n]*:\s*\n((?:[ \t]+[^\n]*\n|\s*\n)*)", clean + "\n", re.M)
        verbs = re.findall(r"^[ \t]+def\s+(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\s*\(", cls.group(1), re.M) if cls else []
        shown = re.sub(r"\([^)]*\)", "{}", path)
        for verb in (verbs or ["ANY"]):
            entries.append({"method": verb, "path": shown, "framework": "webpy", "file": rel_path, "line": clean.count("\n", 0, m.start()) + 1,
                            "handler": klass, "unresolved": False, "note": None if verbs else "the class is not in this file: every method listed as ANY"})
    return entries


# ---- Java: Nutz ------------------------------------------------------------------------------------------------------------------

def extract_nutz_routes(text: str, rel_path: str) -> list[dict]:
    """Nutz MVC: a class-level `@At("/user")` and method-level `@At("/list")` (or a bare `@At`, meaning the method name) with an optional
    `@GET`/`@POST`/`@PUT`/`@DELETE` annotation; no verb annotation means every method (ANY)."""
    if "org.nutz.mvc" not in text:
        return []
    clean = re.sub(r"/\*.*?(?:\*/|\Z)|//[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    entries: list[dict] = []
    class_match = re.search(r'@At\s*\(\s*(?:value\s*=\s*)?(?:\{\s*)?"([^"]*)"[^)]*\)\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:public\s+)?class\s+(\w+)', clean)
    prefix = class_match.group(1) if class_match else ""
    for m in re.finditer(r'@At(?:\s*\(\s*(?:value\s*=\s*)?(?:\{\s*)?"([^"]*)"[^)]*\))?((?:\s*@\w+(?:\([^)]*\))?)*)\s*(?:public|protected|private)?\s+[\w<>\[\], ?]+\s+(\w+)\s*\(', clean):
        if class_match and m.start() == class_match.start():
            continue
        sub = m.group(1) if m.group(1) is not None else m.group(3)
        path = "/" + "/".join(p.strip("/") for p in (prefix, sub) if p and p.strip("/"))
        verbs = re.findall(r"@(GET|POST|PUT|DELETE|PATCH)\b", m.group(2))
        for verb in (verbs or ["ANY"]):
            line = clean.count("\n", 0, m.start()) + 1
            entries.append({"method": verb, "path": path, "framework": "nutz", "file": rel_path, "line": line, "handler": m.group(3),
                            "unresolved": False, "note": None})
    return entries


def extract_rapidoid_routes(text: str, rel_path: str) -> list[dict]:
    """Rapidoid controllers: `@Controller("/books")` on the class (optional prefix) and `@GET("/x")` / `@POST` / `@PUT` / `@DELETE` on methods;
    a verb annotation with no path serves `/` + the method name, as Rapidoid does."""
    if "org.rapidoid" not in text:
        return []
    clean = re.sub(r"/\*.*?(?:\*/|\Z)|//[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    klass = re.search(r'@Controller(?:\s*\(\s*(?:value\s*=\s*)?"([^"]*)"\s*\))?[^{]*?\bclass\s+\w+', clean, re.S)
    prefix = (klass.group(1) or "") if klass else ""
    entries: list[dict] = []
    for m in re.finditer(r'@(GET|POST|PUT|DELETE|PATCH)(?:\s*\(\s*(?:value\s*=\s*)?"([^"]*)"[^)]*\))?((?:\s*@\w+(?:\([^)]*\))?)*)\s*(?:public|protected|private)?\s*(?:static\s+)?[\w<>\[\], ?]+\s+(\w+)\s*\(', clean):
        sub = m.group(2) if m.group(2) is not None else m.group(4)
        path = "/" + "/".join(p.strip("/") for p in (prefix, sub) if p and p.strip("/"))
        entries.append({"method": m.group(1), "path": path, "framework": "rapidoid", "file": rel_path, "line": clean.count("\n", 0, m.start()) + 1,
                        "handler": m.group(4), "unresolved": False, "note": None})
    return entries


def extract_alchemy_routes(text: str, rel_path: str) -> list[dict]:
    """Alchemy (Swift) attribute routes: `@GET("/todos")` / `@POST("/hello")` on a method of an `Application` or `Controller`."""
    if "import Alchemy" not in text:
        return []
    clean = re.sub(r"/\*.*?(?:\*/|\Z)|//[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    entries: list[dict] = []
    for m in re.finditer(r'@(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\(\s*"(/[^"]*)"[^)]*\)', clean):
        entries.append({"method": m.group(1), "path": re.sub(r"/:(\w+)", r"/{\1}", m.group(2)), "framework": "alchemy", "file": rel_path,
                        "line": clean.count("\n", 0, m.start()) + 1, "handler": "method", "unresolved": False, "note": None})
    return entries


# ---- attribute / annotation routes: Kara, Xitrum, ZKWeb, Grapevine, Simplify.Web, Cutelyst, Frappe -----------------------------

def _no_comments(text: str) -> str:
    return re.sub(r"/\*.*?(?:\*/|\Z)|//[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)


def _entry_at(framework: str, method: str, path: str, rel_path: str, clean: str, offset: int, handler: str = "unknown",
              note: str | None = None, unresolved: bool = False) -> dict:
    return {"method": method, "path": path if path.startswith("/") else "/" + path, "framework": framework, "file": rel_path,
            "line": clean.count("\n", 0, offset) + 1, "handler": handler, "unresolved": unresolved, "note": note}


def extract_kara_routes(text: str, rel_path: str) -> list[dict]:
    """Kara (Kotlin): `@Get("/")` / `@Post("/x")` / `@Route(...)` on a route class (a path `:id` is read as `{id}`)."""
    if "kara" not in text:
        return []
    clean = _no_comments(text)
    return [_entry_at("kara", m.group(1).upper(), re.sub(r":(\w+)", r"{\1}", m.group(2)), rel_path, clean, m.start())
            for m in re.finditer(r'@(Get|Post|Put|Delete|Patch)\(\s*"(/[^"]*)"', clean)]


def extract_dotnet_attribute_routes(text: str, rel_path: str) -> list[dict]:
    """C# attribute routes outside ASP.NET: ZKWeb `[Action("/hello", Method = "GET")]`, Grapevine `[RestRoute("Get", "/api/x")]` under
    `[RestResource(BasePath = "/api")]`, Simplify.Web `[Get("/users/{id}")]` on a controller class."""
    clean = _no_comments(text)
    entries: list[dict] = []
    if "ZKWeb" in clean:
        for m in re.finditer(r'\[Action\(\s*"([^"]*)"(?:[^\]]*?Method\s*=\s*"(\w+)")?', clean):
            entries.append(_entry_at("zkweb", (m.group(2) or "ANY").upper(), m.group(1), rel_path, clean, m.start()))
    if "RestRoute" in clean:
        # Grapevine 4 spells it with named arguments: [RestRoute(HttpMethod = HttpMethod.GET, PathInfo = "/stuff")]; PathInfo is a regular
        # expression there, so a pattern with regex syntax is listed as written and unresolved.
        for m in re.finditer(r"\[RestRoute\(", clean):
            end = _balanced(clean, m.end() - 1, "(", ")")  # string-aware: a `]` inside "/stuff/[0-9]+" does not end the attribute
            args = clean[m.end() : end - 1]
            path = re.search(r'PathInfo\s*=\s*"((?:[^"\\]|\\.)*)"', args)
            if path is None or "=" not in args:
                continue
            verb = re.search(r"HttpMethod\s*=\s*HttpMethod\.(\w+)", args)
            method = (verb.group(1).upper() if verb else "ANY")
            regexy = bool(re.search(r"[\^$\[\]()*+?\\|]", path.group(1)))
            entry = _entry_at("grapevine", "ANY" if method == "ALL" else method, path.group(1), rel_path, clean, m.start(),
                              note="PathInfo is a regular expression, listed as written" if regexy else None, unresolved=regexy)
            if regexy:
                entry["path"] = path.group(1)  # a pattern is not a path: no leading slash is invented
            entries.append(entry)
        base = re.search(r'\[RestResource\([^\]]*?BasePath\s*=\s*"([^"]*)"', clean)
        for m in re.finditer(r'\[RestRoute\(\s*(?:(?:HttpMethod\.)?"?(\w+)"?\s*,\s*)?"([^"]*)"\s*\)', clean):
            path = "/" + "/".join(x.strip("/") for x in ((base.group(1) if base else ""), m.group(2)) if x and x.strip("/"))
            entries.append(_entry_at("grapevine", (m.group(1) or "ANY").upper(), path, rel_path, clean, m.start()))
    if "Simplify.Web" in clean:
        for m in re.finditer(r'\[(Get|Post|Put|Delete|Patch)\(\s*"([^"]*)"\s*\)\]', clean):
            entries.append(_entry_at("simplify_web", m.group(1).upper(), m.group(2), rel_path, clean, m.start()))
    return entries


def extract_cutelyst_routes(text: str, rel_path: str) -> list[dict]:
    """Cutelyst (C++, Catalyst's design): `C_ATTR(list, :Path('/users') :Args(0))`, `:Local`, `:Global`; the controller's namespace is its
    `C_NAMESPACE("users")` (none: the class name, lower-cased, without `Controller`). `:Chained` actions are listed unresolved."""
    if "C_ATTR" not in text:
        return []
    clean = _no_comments(text)
    ns = re.search(r'C_NAMESPACE\(\s*"([^"]*)"\s*\)', clean)
    cls = re.search(r"\bclass\s+(?:\w+\s+)?(\w+)\s*:\s*public\s+Controller\b", clean)
    namespace = ns.group(1) if ns else (re.sub(r"Controller$", "", cls.group(1)).lower() if cls else "")
    if namespace.lower() == "root":
        namespace = ""
    entries: list[dict] = []
    for m in re.finditer(r"C_ATTR\(", clean):
        end = _balanced(clean, m.end() - 1, "(", ")")
        inner = clean[m.end() : end - 1]
        if "," not in inner:
            continue
        name, attrs = (x.strip() for x in inner.split(",", 1))
        found = re.findall(r":\s*(\w+)(?:\(([^)]*)\))?", attrs)
        kinds = {k for k, _v in found}
        verbs = [k.upper() for k, _v in found if k.upper() in ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS")]
        path = None
        if "Path" in kinds:
            arg = next((v for k, v in found if k == "Path"), "").strip("'\" ")
            path = arg if arg.startswith("/") else "/".join(p for p in (namespace, arg) if p)
        elif "Local" in kinds:
            path = "/".join(p for p in (namespace, name) if p)
        elif "Global" in kinds:
            path = name
        chained = "Chained" in kinds
        if chained:
            part = next((v for k, v in found if k == "PathPart"), name).strip("'\" ")
            path = "/".join(p for p in (namespace, part) if p)
        if path is None:
            continue
        for method in (verbs or ["ANY"]):
            entries.append(_entry_at("cutelyst", method, path or "/", rel_path, clean, m.start(), name,
                                     "a chained action: its real path composes with the actions it chains to" if chained else None, chained))
    return entries


def extract_frappe_routes(text: str, rel_path: str) -> list[dict]:
    """Frappe: a function decorated `@frappe.whitelist(...)` is served at `/api/method/<dotted module path>.<function>`. The dotted
    module path is taken from the file's location (without a leading `apps/<app>/`), so each route says it is inferred."""
    if "frappe.whitelist" not in text:
        return []
    text = text.replace("\r\n", "\n")  # files written on Windows
    parts = [p for p in rel_path.replace("\\", "/").rsplit(".", 1)[0].split("/") if p]
    if len(parts) > 2 and parts[0] == "apps":
        parts = parts[2:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    module = ".".join(parts)
    clean = re.sub(r"(?m)^[ \t]*#.*$", "", text)
    entries: list[dict] = []
    for m in re.finditer(r"^@frappe\.whitelist\(([^)]*)\)[ \t]*(?:\#[^\n]*)?\n(?:@[^\n]*\n)*def\s+(\w+)\s*\(", clean, re.M):
        methods = re.search(r"methods\s*=\s*\[([^\]]*)\]", m.group(1))
        verbs = [v.upper() for v in re.findall(r"[\"'](\w+)[\"']", methods.group(1))] if methods else []
        for verb in (verbs or ["ANY"]):
            entries.append(_entry_at("frappe", verb, f"/api/method/{module}.{m.group(2)}", rel_path, clean, m.start(), m.group(2),
                                     "the module path is inferred from the file location", True))
    # Frappe's own handler supports legacy shorthand RPC names via
    # get_attr(cmd) -> globals()[cmd]. These are distinct from dotted
    # module paths and only inferred when that dispatch is visible.
    if parts[-2:] == ["frappe", "handler"] and re.search(r"def\s+get_attr\s*\(\s*cmd\s*\)", clean) and "globals()[cmd]" in clean:
        for m in re.finditer(r"^@frappe\.whitelist\(([^)]*)\)[ \t]*(?:\#[^\n]*)?\n(?:@[^\n]*\n)*def\s+(\w+)\s*\(", clean, re.M):
            methods = re.search(r"methods\s*=\s*\[([^\]]*)\]", m.group(1))
            verbs = [v.upper() for v in re.findall(r"[\"'](\w+)[\"']", methods.group(1))] if methods else []
            for verb in (verbs or ["ANY"]):
                entry = _entry_at("frappe", verb, f"/api/method/{m.group(2)}", rel_path, clean, m.start(), m.group(2),
                                  "legacy Frappe shorthand inferred from handler dispatch; may be deprecated", False)
                entry["confidence"] = "inferred"
                entries.append(entry)
    return entries


def extract_xitrum_routes(text: str, rel_path: str) -> list[dict]:
    """Xitrum (Scala): `@GET("articles/:id")` / `@POST(..)` on an action class; `:id` is read as `{id}`."""
    if "xitrum" not in text:
        return []
    clean = _no_comments(text)
    return [_entry_at("xitrum", m.group(1), re.sub(r":(\w+)", r"{\1}", m.group(2)), rel_path, clean, m.start())
            for m in re.finditer(r'@(GET|POST|PUT|DELETE|PATCH|OPTIONS)\(\s*"([^"]*)"', clean)]
