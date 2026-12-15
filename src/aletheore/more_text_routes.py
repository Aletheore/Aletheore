"""Route readers for languages the scanner has no grammar for, read from source text: Perl, Crystal, Nim, Julia, R, Haskell, OCaml,
Erlang, Clojure, Lua, Zig and C.

One function per framework, dispatched by file suffix. Each strips comments first (except R's plumber, whose routes ARE comments), reads
only plain string-literal paths, and says in a note what it cannot follow (a prefix added by a group held in a variable, a route set
in another file). A framework that decides the verb inside a handler is listed as ANY, never guessed.
"""

from __future__ import annotations

import re

_VERBS = "get|post|put|delete|patch|head|options"


def _blank_line_comments(text: str, marker: str) -> str:
    """Blank `marker`-to-end-of-line comments (outside simple string literals), keeping line numbers."""
    out = []
    for line in text.split("\n"):
        quote, cut = "", None
        for i, ch in enumerate(line):
            if quote:
                if ch == quote and line[i - 1] != "\\":
                    quote = ""
            elif ch in "\"'":
                quote = ch
            elif line.startswith(marker, i) and (i == 0 or line[i - 1] in " \t;"):
                cut = i
                break
        out.append(line if cut is None else line[:cut])
    return "\n".join(out)


def _entry(framework: str, method: str, path: str, rel_path: str, text: str, offset: int, handler: str = "unknown", note: str | None = None,
           unresolved: bool = False) -> dict:
    return {"method": method, "path": path if path.startswith("/") else "/" + path, "framework": framework, "file": rel_path,
            "line": text.count("\n", 0, offset) + 1, "handler": handler, "unresolved": unresolved, "note": note}


def _balanced(text: str, start: int, open_ch: str, close_ch: str) -> int:
    """Index just past the bracket matching the `open_ch` at `start` (strings skipped); len(text) if unbalanced."""
    depth, i, n = 0, start, len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


# ---- Perl: Mojolicious (Lite and full), Dancer2 ----------------------------------------------------------------------------

def _strip_pod(text: str) -> str:
    """Blank Perl POD blocks (`=head1` ... `=cut`): documentation examples are not routes."""
    out, in_pod = [], False
    for line in text.split("\n"):
        if re.match(r"^=[a-zA-Z]", line):
            in_pod = not line.startswith("=cut")
            out.append("")
        elif in_pod:
            out.append("")
        else:
            out.append(line)
    return "\n".join(out)


def perl_routes(text: str, rel_path: str) -> list[dict]:
    clean = _blank_line_comments(_strip_pod(text), "#")
    entries: list[dict] = []
    if "Mojolicious" in clean:
        verbs = {"del": "DELETE"}
        for m in re.finditer(rf"""^\s*(get|post|put|del|patch|options|any)\s+(?:\[[^\]]*\]\s*=>\s*)?['"](/[^'"]*)['"]""", clean, re.M):
            entries.append(_entry("mojolicious", "ANY" if m.group(1) == "any" else verbs.get(m.group(1), m.group(1).upper()), m.group(2), rel_path, clean, m.start()))
        # Only router receivers count: `$r`, `$routes`, `$app->routes`, and variables assigned from them (`my $api = $r->any('/api')`);
        # `$ua->get('/x')` is an HTTP client call, not a route.
        receivers = {"r", "routes", "router"}
        for m in re.finditer(r"\bmy\s+\$(\w+)\s*=\s*\$(\w+)(?:\s*->\s*routes)?\s*->\s*(?:any|under|route|get|post|put|delete|patch)\b", clean):
            if m.group(2) in receivers:
                receivers.add(m.group(1))
        grouped = bool(re.search(r"->(?:any|under|route)\(\s*['\"]/", clean))
        for m in re.finditer(r"""\$(\w+)(?:\s*->\s*routes)?\s*->\s*(get|post|put|delete|patch|options)\(\s*['"](/[^'"]*)['"]""", clean):
            if m.group(1) not in receivers and not re.search(r"->\s*routes\s*->", clean[m.start():m.end()]):
                continue
            entries.append(_entry("mojolicious", m.group(2).upper(), m.group(3), rel_path, clean, m.start(),
                                  note="this file also groups routes (`->any('/x')`, `under`); a group prefix is not in this path" if grouped else None, unresolved=grouped))
    entries += catalyst_routes(text, rel_path)
    if re.search(r"\bKelp\b", clean):
        for m in re.finditer(r"""(?:add_route|->\s*add)\s*\(\s*(?:\[\s*(\w+)\s*=>\s*)?['"](/[^'"]*)['"]""", clean):
            entries.append(_entry("kelp", (m.group(1) or "ANY").upper(), re.sub(r"/:(\w+)", r"/{\1}", m.group(2)), rel_path, clean, m.start()))
    if re.search(r"\bDancer2?\b", clean):
        prefix, pos = "", 0
        statements = sorted([(m.start(), "prefix", m) for m in re.finditer(r"""^\s*prefix\s+['"]([^'"]*)['"]\s*;""", clean, re.M)] +
                            [(m.start(), "route", m) for m in re.finditer(r"""^\s*(get|post|put|del|patch|options|any)\s+['"](/[^'"]*|)['"]""", clean, re.M)])
        for _at, kind, m in statements:
            if kind == "prefix":
                prefix = m.group(1)
            else:
                verb = {"del": "DELETE", "any": "ANY"}.get(m.group(1), m.group(1).upper())
                entries.append(_entry("dancer", verb, (prefix.rstrip("/") + m.group(2)) or "/", rel_path, clean, m.start()))
    return entries



def catalyst_routes(text: str, rel_path: str) -> list[dict]:
    """Catalyst controllers: `package MyApp::Controller::Users;` then `sub list :Path('/users') :Args(0) {..}`. The controller's namespace
    is its package name after `Controller::`, lower-cased with `/` (`Root` is empty). `:Path('/x')` is absolute, `:Path('x')` and `:Local`
    are relative to the namespace, `:Path` alone is the namespace itself, `:Global` is `/subname`; a `:GET`/`:POST`/`:Method('GET')`
    attribute names the verb, otherwise it is ANY. `:Chained` actions compose across subs and are listed as unresolved."""
    clean = _blank_line_comments(_strip_pod(text), "#")
    package = re.search(r"^\s*package\s+[\w:]*::Controller(?:::([\w:]+))?\s*;", clean, re.M)
    if package is None and not re.search(r"^\s*package\s+[\w:]*::Controller::", clean, re.M):
        return []
    namespace = "/".join(part.lower() for part in (package.group(1) or "").split("::") if part) if package else ""
    if namespace == "root":
        namespace = ""
    entries: list[dict] = []
    for m in re.finditer(r"^\s*sub\s+(\w+)\s*((?::\s*\w+(?:\([^)]*\))?\s*)+)\{?", clean, re.M):
        name, attrs = m.group(1), m.group(2)
        found = re.findall(r":\s*(\w+)(?:\(([^)]*)\))?", attrs)
        kinds = {k for k, _v in found}
        verbs = [k.upper() for k, _v in found if k.upper() in ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS")]
        verbs += [v.strip("'\" ").upper() for k, v in found if k == "Method" and v]
        path = None
        if "Path" in kinds:
            arg = next((v for k, v in found if k == "Path"), "").strip("'\" ")
            path = arg if arg.startswith("/") else "/".join(p for p in (namespace, arg) if p)
        elif "Local" in kinds:
            path = "/".join(p for p in (namespace, name) if p)
        elif "Global" in kinds:
            path = name
        chained = "Chained" in kinds
        if path is None and not chained:
            continue
        if chained:
            part = next((v for k, v in found if k == "PathPart"), name).strip("'\" ")
            path = "/".join(p for p in (namespace, part) if p)
        for method in (verbs or ["ANY"]):
            entries.append(_entry("catalyst", method, path or "/", rel_path, clean, m.start(), name,
                                  "a chained action: the real path composes with the actions it chains to, which is not followed" if chained else None, chained))
    return entries


# ---- Crystal: Kemal, Lucky, Amber --------------------------------------------------------------------------------------------

def crystal_routes(text: str, rel_path: str) -> list[dict]:
    clean = _blank_line_comments(text, "#")
    entries: list[dict] = []
    if re.search(r'require\s+"kemal"|Lucky|Kemal', clean):
        for m in re.finditer(rf"""^\s*(get|post|put|delete|patch|options|ws)\s+(?:\(\s*)?"(/[^"]*)"(?!\s*,\s*\w+\s*,)""", clean, re.M):
            entries.append(_entry("kemal", "GET" if m.group(1) == "ws" else m.group(1).upper(), m.group(2), rel_path, clean, m.start()))
    if "Marten" in clean or "marten" in clean.lower():
        for m in re.finditer(r'^\s*path\s+"(/[^"]*)"\s*,\s*([A-Z][\w:]*)(?:\s*,|\s*$)', clean, re.M):
            if m.group(2).isupper():
                continue  # a nested route map held in a constant: its prefix is not followed
            entries.append(_entry("marten", "ANY", re.sub(r"<(\w+)(?::\w+)?>", r"{\1}", m.group(1)), rel_path, clean, m.start(), m.group(2),
                                  "a Marten route binds a path to a handler; the handler decides which methods answer"))
    if "AC::Route" in clean or "ACA::Route" in clean:
        base = re.search(r'^\s*base\s+"(/[^"]*)"', clean, re.M)
        for m in re.finditer(r'@\[\s*(?:AC|ACA)::Route::(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\(\s*"([^"]*)"', clean):
            path = "/".join(x.strip("/") for x in ((base.group(1) if base else ""), m.group(2)) if x and x.strip("/"))
            entries.append(_entry("spider_gazelle", m.group(1), re.sub(r"/:(\w+)", r"/{\1}", "/" + path), rel_path, clean, m.start()))
    if "Amber" in clean or re.search(r"^\s*routes\s+:\w+", clean, re.M):
        scope, offsets = [], []
        for m in re.finditer(r'^\s*routes\s+:(\w+)(?:\s*,\s*"([^"]*)")?\s*do', clean, re.M):
            offsets.append((m.start(), m.group(2) or ""))
        prefix_at = lambda pos: next((p for start, p in reversed(offsets) if start <= pos), "")
        for m in re.finditer(rf'^\s*(get|post|put|delete|patch|options)\s+"(/[^"]*)"\s*,\s*[\w:]+', clean, re.M):
            entries.append(_entry("amber", m.group(1).upper(), (prefix_at(m.start()) + m.group(2)), rel_path, clean, m.start()))
        rest = {"index": ("GET", ""), "new": ("GET", "/new"), "create": ("POST", ""), "show": ("GET", "/{id}"), "edit": ("GET", "/{id}/edit"),
                "update": ("PATCH", "/{id}"), "delete": ("DELETE", "/{id}")}
        for m in re.finditer(r'^\s*resources\s+"(/[^"]*)"\s*,\s*[\w:]+(?:\s*,\s*(only|except):\s*\[([^\]]*)\])?', clean, re.M):
            names = re.findall(r":(\w+)", m.group(3) or "")
            actions = [a for a in rest if (m.group(2) != "only" or a in names) and (m.group(2) != "except" or a not in names)]
            for action in actions:
                verb, suffix = rest[action]
                entries.append(_entry("amber", verb, prefix_at(m.start()) + m.group(1) + suffix, rel_path, clean, m.start(), action))
    return entries


# ---- Nim: Jester, Prologue ---------------------------------------------------------------------------------------------------

def nim_routes(text: str, rel_path: str) -> list[dict]:
    clean = _blank_line_comments(text, "#")
    entries: list[dict] = []
    if "jester" in clean.lower():
        for m in re.finditer(r'^\s*(get|post|put|delete|patch|options|head)\s+"(/[^"]*)"\s*:', clean, re.M):
            entries.append(_entry("jester", m.group(1).upper(), re.sub(r"@(\w+)", r"{\1}", m.group(2)), rel_path, clean, m.start()))
    if "happyx" in clean.lower():
        for m in re.finditer(r'^\s*(get|post|put|delete|patch|options|head)\s+"(/[^"]*)"\s*:', clean, re.M):
            entries.append(_entry("happyx", m.group(1).upper(), m.group(2), rel_path, clean, m.start()))
    if "prologue" in clean.lower():
        for m in re.finditer(r'\.\s*(get|post|put|delete|patch|options|head)\s*\(\s*"(/[^"]*)"', clean):
            entries.append(_entry("prologue", m.group(1).upper(), m.group(2), rel_path, clean, m.start()))
        for m in re.finditer(r'\.\s*addRoute\s*\(\s*"(/[^"]*)"\s*,\s*[\w.]+\s*(?:,\s*(Http\w+|@\[[^\]]*\]))?', clean):
            methods = re.findall(r"Http(\w+)", m.group(2) or "") or ["Get"]
            for verb in methods:
                entries.append(_entry("prologue", verb.upper(), m.group(1), rel_path, clean, m.start()))
    return entries


# ---- Julia: Oxygen, Genie ----------------------------------------------------------------------------------------------------

def julia_routes(text: str, rel_path: str) -> list[dict]:
    clean = _blank_line_comments(text, "#")
    entries: list[dict] = []
    if "Oxygen" in clean:
        for m in re.finditer(r'^\s*@(get|post|put|delete|patch|options|head)\s+"(/[^"]*)"', clean, re.M):
            entries.append(_entry("oxygen", m.group(1).upper(), re.sub(r"\{\{?(\w+)\}?\}", r"{\1}", m.group(2)), rel_path, clean, m.start()))
        for m in re.finditer(r'^\s*@route\s+\[([^\]]*)\]\s+"(/[^"]*)"', clean, re.M):
            for verb in re.findall(r'"(\w+)"', m.group(1)):
                entries.append(_entry("oxygen", verb.upper(), m.group(2), rel_path, clean, m.start()))
    if "Genie" in clean:
        for m in re.finditer(r'\broute\s*\(\s*"(/[^"]*)"(?:\s*,\s*method\s*=\s*(\w+))?', clean):
            method = (m.group(2) or "GET").upper()
            if "$" in m.group(1) or method not in ("GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"):
                continue  # an interpolated path, or Genie's own ROUTER / WS pseudo-methods, is not an HTTP route
            entries.append(_entry("genie", method, re.sub(r":(\w+)", r"{\1}", m.group(1)), rel_path, clean, m.start()))
    return entries


# ---- R: plumber (the routes are comment annotations) ------------------------------------------------------------------------

def r_routes(text: str, rel_path: str) -> list[dict]:
    entries: list[dict] = []
    if "ambiorix" in text.lower():
        clean = _blank_line_comments(text, "#")
        for m in re.finditer(r'\$\s*(get|post|put|delete|patch|options|head)\(\s*"(/[^"]*)"', clean):
            entries.append(_entry("ambiorix", m.group(1).upper(), re.sub(r"/:(\w+)", r"/{\1}", m.group(2)), rel_path, clean, m.start()))
    for m in re.finditer(rf"^#[*']\s*@({_VERBS})\s+(/\S*)", text, re.M | re.I):
        entries.append(_entry("plumber", m.group(1).upper(), re.sub(r"<(\w+)(?::\w+)?>", r"{\1}", m.group(2)), rel_path, text, m.start(), note=None))
    return entries


# ---- Haskell: Scotty, Yesod --------------------------------------------------------------------------------------------------


# ---- Haskell Spock --------------------------------------------------------------------------------------------------------

def _spock_path(expr: str) -> str | None:
    """`"users" <//> var <//> "items"` -> `users/{param}/items`; `root` -> ``; None for anything else."""
    parts: list[str] = []
    for piece in (x.strip() for x in expr.strip().strip("()").split("<//>")):
        literal = re.fullmatch(r'"([^"]*)"', piece)
        if literal:
            parts.append(literal.group(1))
        elif piece == "var":
            parts.append("{param}")
        elif piece == "root":
            continue
        else:
            return None
    return "/".join(parts)


def spock_routes(clean: str, rel_path: str) -> list[dict]:
    entries: list[dict] = []
    for m in re.finditer(r'^\s*(get|post|put|delete|patch|head|options|hookRoute)\s+(\(.*?\)|"[^"]*"|root)\s*\$', clean, re.M):
        if m.group(1) == "hookRoute":
            continue
        path = _spock_path(m.group(2))
        if path is not None:
            entries.append(_entry("spock", m.group(1).upper(), "/" + path, rel_path, clean, m.start()))
    return entries


# ---- Haskell IHP (AutoRoute) ------------------------------------------------------------------------------------------------

def ihp_routes(clean: str, rel_path: str) -> list[dict]:
    """IHP's AutoRoute: for `data PostsController = PostsAction | ShowPostAction { postId :: !(Id Post) } | CreatePostAction ...` with
    `instance AutoRoute PostsController`, each constructor `XAction` is served at `/X`; `Create*`/`Update*` answer POST (Update also PATCH),
    `Delete*` DELETE, anything else GET, and record fields are query parameters. The convention, not a literal path in the file."""
    entries: list[dict] = []
    for inst in re.finditer(r"instance\s+AutoRoute\s+(\w+)", clean):
        data = re.search(rf"data\s+{re.escape(inst.group(1))}\s*=((?:[^\n]*\n(?:[ \t]+[^\n]*\n)*)?)", clean)
        if data is None:
            continue
        for ctor in re.finditer(r"\b([A-Z]\w*?)Action\b", data.group(1)):
            name = ctor.group(1)
            verbs = ["POST"] if name.startswith("Create") else ["POST", "PATCH"] if name.startswith("Update") else ["DELETE"] if name.startswith("Delete") else ["GET"]
            for verb in verbs:
                entries.append(_entry("ihp", verb, "/" + name, rel_path, clean, data.start(), name + "Action",
                                      "AutoRoute's naming convention: the path is the action name, and record fields are query parameters", True))
    return entries


def haskell_routes(text: str, rel_path: str) -> list[dict]:
    clean = _blank_line_comments(text, "--")
    entries: list[dict] = []
    if "Servant" in clean and ":>" in clean:
        entries += servant_routes(text, rel_path)
    if "Web.Spock" in clean:
        entries += spock_routes(clean, rel_path)
    if "AutoRoute" in clean:
        entries += ihp_routes(clean, rel_path)
    if "Web.Scotty" in clean:
        for m in re.finditer(rf'^\s*(get|post|put|delete|patch|options)\s+"(/[^"]*)"', clean, re.M):
            entries.append(_entry("scotty", m.group(1).upper(), re.sub(r"/:(\w+)", r"/{\1}", m.group(2)), rel_path, clean, m.start()))
    return entries


def yesod_routes(text: str, rel_path: str) -> list[dict]:
    """Yesod's routes file: `/users/#UserId UserR GET POST` (`#Type` a parameter, `*Type` a multi-segment one); a resource with no verbs
    is listed as ANY; `/!path` and nested `!` markers are read as plain segments."""
    entries: list[dict] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split("--", 1)[0].rstrip()
        m = re.match(r"^(/\S*)\s+(\w+)((?:\s+[A-Z]+)*)\s*$", line)
        if not m or line.startswith("/static") and "Static" in line:
            continue
        path = re.sub(r"/[#*+](\w+)", r"/{\1}", m.group(1))
        verbs = m.group(3).split() or ["ANY"]
        for verb in verbs:
            entries.append({"method": verb, "path": path, "framework": "yesod", "file": rel_path, "line": number, "handler": m.group(2),
                            "unresolved": False, "note": None if m.group(3).strip() else "no verbs listed: the handler's methods decide which answer"})
    return entries



# ---- Haskell: Servant (type-level routes) -----------------------------------------------------------------------------------

_SERVANT_VERB = re.compile(r"^(Get|Post|Put|Delete|Patch)\w*\b")
_SERVANT_NOT_ALIAS = {"Capture", "CaptureAll", "ReqBody", "QueryParam", "QueryParams", "QueryFlag", "Header", "Raw", "NamedRoutes", "Auth",
                      "BasicAuth", "Summary", "Description", "Tags", "StreamGet", "StreamPost", "Stream", "Verb", "Vault", "RemoteHost",
                      "HttpVersion", "IsSecure", "WithResource", "Fragment", "AuthProtect", "UVerb"}


def _split_top(text: str, operator: str) -> list[str]:
    """Split `text` on `operator` outside parentheses, brackets and string literals."""
    parts, depth, start, i, n = [], 0, 0, 0, len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif depth == 0 and text.startswith(operator, i):
            parts.append(text[start:i])
            start = i + len(operator)
            i = start - 1
        i += 1
    parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


def _servant_expression(expr: str, prefix: list[str], aliases: dict[str, str], emit, depth: int = 0) -> None:
    for alternative in _split_top(expr, ":<|>"):
        segments = list(prefix)
        for item in _split_top(alternative, ":>"):
            item = item.strip()
            if item.startswith("(") and item.endswith(")"):
                _servant_expression(item[1:-1], segments, aliases, emit, depth + 1)
                break
            literal = re.fullmatch(r'"([^"]*)"', item)
            if literal:
                segments.append(literal.group(1))
                continue
            capture = re.match(r"Capture(?:All)?'?\s+(?:'\[[^\]]*\]\s+)?\"([^\"]*)\"", item)
            if capture:
                segments.append("{" + capture.group(1) + "}")
                continue
            verb = _SERVANT_VERB.match(item)
            if verb:
                emit(verb.group(1).upper(), segments)
                break
            name = re.match(r"^([A-Z]\w*)\s*$", item)
            if name and name.group(1) in aliases and name.group(1) not in _SERVANT_NOT_ALIAS and depth < 6:
                _servant_expression(aliases[name.group(1)], segments, aliases, emit, depth + 1)
                break


def servant_routes(text: str, rel_path: str) -> list[dict]:
    """Servant: `type API = "users" :> Capture "id" Int :> Get '[JSON] User :<|> "users" :> Post '[JSON] User`, with `:>` joining a
    path, `:<|>` separating alternatives, parentheses nesting a prefix over alternatives, and a type alias of the same file expanded
    where it is used. `NamedRoutes` records are read field by field (`name :: mode :- "x" :> Get ..`); a `NamedRoutes Other` reference
    to a record in another file is not followed."""
    clean = _blank_line_comments(text, "--")
    clean = re.sub(r"\{-.*?-\}", lambda m: re.sub(r"[^\n]", " ", m.group(0)), clean, flags=re.S)
    lines = clean.split("\n")

    def logical(start: int, first: str, base_indent: int) -> tuple[str, int]:
        body = [first]
        j = start + 1
        while j < len(lines):
            line = lines[j]
            if not line.strip():
                j += 1
                continue
            indent = len(line) - len(line.lstrip())
            if indent <= base_indent or line.lstrip().startswith((",", "}")):
                break
            body.append(line.strip())
            j += 1
        return " ".join(body), j

    aliases: dict[str, str] = {}
    chunks: list[tuple[int, str]] = []  # (line number, expression)
    i = 0
    while i < len(lines):
        m = re.match(r"^type\s+(\w+)(?:\s+\w+)*\s*=\s*(.*)$", lines[i])
        if m:
            expr, nxt = logical(i, m.group(2), 0)
            aliases[m.group(1)] = expr
            if ":>" in expr or _SERVANT_VERB.match(expr.strip()):
                chunks.append((i + 1, expr))
            i = nxt
            continue
        f = re.match(r"^(\s*)[,{]?\s*\w+\s*::\s*\w+\s*:-\s*(.*)$", lines[i])
        if f and (":>" in f.group(2) or _SERVANT_VERB.match(f.group(2).strip())):
            expr, nxt = logical(i, f.group(2), len(f.group(1)))
            chunks.append((i + 1, expr))
            i = max(nxt, i + 1)
            continue
        i += 1
    entries: list[dict] = []
    seen: set[tuple[str, str, int]] = set()
    for line_number, expr in chunks:
        def emit(method: str, segments: list[str], line_number: int = line_number) -> None:
            path = "/" + "/".join(x.strip("/") for x in segments if x.strip("/"))
            key = (method, path, line_number)
            if key not in seen:
                seen.add(key)
                entries.append({"method": method, "path": path, "framework": "servant", "file": rel_path, "line": line_number,
                                "handler": "type", "unresolved": False, "note": None})
        _servant_expression(expr, [], aliases, emit)
    return entries


# ---- OCaml: Dream -------------------------------------------------------------------------------------------------------------

def _sihl_routes(clean: str, rel_path: str) -> list[dict]:
    """Sihl: `Sihl.Web.get "/x" handler`, bound to a name (`let hello = Sihl.Web.get "" Handler.hello`) and placed by
    `Sihl.Web.choose ~scope:"/api" [ Api.hello ]`, or written inline in the list. A route's scope is the `~scope` of the `choose` whose list
    holds it (by name or by position); a name no scope lists keeps its own path."""
    routes = []  # (name | None, start, verb, path)
    for m in re.finditer(r'(?:let\s+(\w+)\s*=\s*)?Sihl\.Web\.(get|post|put|delete|patch|options|head|all)\s+"([^"]*)"', clean):
        routes.append((m.group(1), m.start(), m.group(2), m.group(3)))
    if not routes:
        return []
    scopes = []  # (list start, list end, scope)
    for m in re.finditer(r'choose\s*((?:~\w+:(?:"[^"]*"|\[[^\]]*\]|\w+(?:\.\w+)*)\s*)*)\[', clean):
        scope = re.search(r'~scope:"([^"]*)"', m.group(1))
        if scope:
            start = m.end() - 1
            scopes.append((start, _balanced(clean, start, "[", "]"), scope.group(1)))
    entries: list[dict] = []
    for name, start, verb, path in routes:
        prefixes = [sc for a, b, sc in sorted(scopes) if a < start < b]
        if name is not None:
            modules = [m for m in re.finditer(r"module\s+(\w+)\s*=\s*struct", clean) if m.start() < start]
            owner = modules[-1].group(1) if modules else None  # the nearest module opened before it: `Api.hello`, not `Site.hello`
            reference = rf"\b{re.escape(owner)}\.{re.escape(name)}(?![\w])" if owner else rf"(?<![\w.]){re.escape(name)}(?![\w])"
            for a, b, sc in sorted(scopes):
                if re.search(reference, clean[a:b]):
                    prefixes.append(sc)
        full = "/" + "/".join(p.strip("/") for p in (*prefixes, path) if p and p.strip("/"))
        entries.append(_entry("sihl", "ANY" if verb == "all" else verb.upper(), full, rel_path, clean, start))
    return entries


_TAPAK_PIECE = r'(?:s\s+"[^"]*"|str|int|int32|int64|float|bool|uuid|rest|nil)'


def _tapak_routes(clean: str, rel_path: str) -> list[dict]:
    """Tapak's typed routes: `get (s "users" / int / s "items")` (`s "x"` a literal segment, `str`/`int`/`int64`/`uuid`/.. a parameter, `rest` the
    remainder, `nil` the root) followed by `>>`. The verb functions are `get`/`post`/`put`/`delete`/`patch`/`head`/`options`."""
    entries: list[dict] = []
    pattern = rf"(?<![\w.])(get|post|put|delete|patch|head|options)\s*\(\s*({_TAPAK_PIECE}(?:\s*/\s*{_TAPAK_PIECE})*)\s*\)"
    for m in re.finditer(pattern, clean):
        parts: list[str] = []
        for piece in re.split(r"\s*/\s*", m.group(2).strip()):
            literal = re.fullmatch(r's\s+"([^"]*)"', piece)
            if literal:
                parts.append(literal.group(1))
            elif piece == "nil":
                continue
            elif piece == "rest":
                parts.append("{rest}")
            else:
                parts.append("{param}")
        entries.append(_entry("tapak", m.group(1).upper(), "/" + "/".join(parts), rel_path, clean, m.start()))
    return entries


def ocaml_routes(text: str, rel_path: str) -> list[dict]:
    clean = re.sub(r"\(\*.*?\*\)", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    if "Tapak" in clean or re.search(r"\bopen\s+Tapak\b", clean):
        found = _tapak_routes(clean, rel_path)
        if found:
            return found
    if "Sihl" in clean:
        sihl = _sihl_routes(clean, rel_path)
        if sihl:
            return sihl
    if "Opium" in clean or "App.get" in clean:
        found = [_entry("opium", "ANY" if m.group(1) == "all" else m.group(1).upper(), m.group(2), rel_path, clean, m.start())
                 for m in re.finditer(r'\bApp\.(get|post|put|delete|patch|options|head|all)\s+"(/[^"]*)"', clean)]
        if found:
            return found
    if "Dream." not in clean:
        return []
    scopes: list[tuple[int, int, str]] = []
    for m in re.finditer(r'Dream\.scope\s+"([^"]*)"\s*(\[[^\]]*\])\s*\[', clean):
        start = m.end() - 1
        scopes.append((start, _balanced(clean, start, "[", "]"), m.group(1)))
    entries: list[dict] = []
    for m in re.finditer(rf'Dream\.(get|post|put|delete|patch|options|head|any)\s+"(/[^"]*|)"', clean):
        prefix = "".join(p.rstrip("/") for a, b, p in sorted(scopes) if a < m.start() < b)
        entries.append(_entry("dream", "ANY" if m.group(1) == "any" else m.group(1).upper(), (prefix + m.group(2)) or "/", rel_path, clean, m.start()))
    return entries


# ---- Erlang: Cowboy ------------------------------------------------------------------------------------------------------------

def _nova_routes(clean: str, rel_path: str) -> list[dict]:
    """Nova: `#{prefix => "/api", routes => [{"/users/:id", fun ctl:show/1, #{methods => [get, delete]}}]}`; the prefix is the nearest one before."""
    entries: list[dict] = []
    prefixes = [(m.start(), m.group(1)) for m in re.finditer(r'prefix\s*=>\s*"([^"]*)"', clean)]
    for m in re.finditer(r'\{\s*"(/[^"]*)"\s*,\s*fun\s+[\w:]+/\d+\s*,\s*#\{([^}]*)\}', clean):
        prefix = next((p for at, p in reversed(prefixes) if at < m.start()), "")
        methods = re.search(r"methods\s*=>\s*\[([^\]]*)\]", m.group(2))
        verbs = [v.upper() for v in re.findall(r"\b(get|post|put|delete|patch|head|options)\b", methods.group(1))] if methods else []
        path = re.sub(r"/:(\w+)", r"/{\1}", (prefix.rstrip("/") + m.group(1)))
        for verb in (verbs or ["ANY"]):
            entries.append(_entry("nova", verb, path, rel_path, clean, m.start()))
    return entries


def erlang_routes(text: str, rel_path: str) -> list[dict]:
    clean = _blank_line_comments(text, "%")
    if "methods =>" in clean and "fun " in clean:
        nova = _nova_routes(clean, rel_path)
        if nova:
            return nova
    if "cowboy_router" not in clean:
        return []
    entries: list[dict] = []
    for m in re.finditer(r'\{\s*"(/[^"]*)"\s*,\s*(\w+)\s*,', clean):
        entries.append(_entry("cowboy", "ANY", re.sub(r"/:(\w+)", r"/{\1}", m.group(1)), rel_path, clean, m.start(), m.group(2),
                              "a Cowboy route binds a path to a handler module; the handler decides which verbs answer"))
    return entries


# ---- Clojure: Compojure, reitit ------------------------------------------------------------------------------------------------

def clojure_routes(text: str, rel_path: str) -> list[dict]:
    clean = _blank_line_comments(text, ";")
    entries: list[dict] = []
    if "compojure" in clean:
        contexts = []
        for m in re.finditer(r'\(\s*context\s+"([^"]*)"', clean):
            contexts.append((m.start(), _balanced(clean, m.start(), "(", ")"), m.group(1)))
        for m in re.finditer(rf'\(\s*(GET|POST|PUT|DELETE|PATCH|OPTIONS|HEAD|ANY)\s+"(/[^"]*|)"', clean):
            prefix = "".join(p.rstrip("/") for a, b, p in sorted(contexts) if a < m.start() < b)
            entries.append(_entry("compojure", m.group(1), re.sub(r"/:(\w+)", r"/{\1}", (prefix + m.group(2)) or "/"), rel_path, clean, m.start()))
    if "reitit" in clean:
        entries += _reitit(clean, rel_path)
    if "coast" in clean:
        for m in re.finditer(r'\[\s*:(get|post|put|delete|patch|head|options)\s+"(/[^"]*)"', clean):
            entries.append(_entry("coast", m.group(1).upper(), re.sub(r"/:(\w+)", r"/{\1}", m.group(2)), rel_path, clean, m.start()))
    if "pedestal" in clean:
        for m in re.finditer(r'\[\s*"(/[^"]*)"\s+:(get|post|put|delete|patch|head|options|any)\b', clean):
            entries.append(_entry("pedestal", "ANY" if m.group(2) == "any" else m.group(2).upper(), re.sub(r"/:(\w+)", r"/{\1}", m.group(1)), rel_path, clean, m.start()))
    return entries


def _reitit(text: str, rel_path: str) -> list[dict]:
    """reitit data routes: `["/api" ["/users" {:get h :post h2}] ["/users/:id" {:get h}]]`; nested vectors compose paths."""
    entries: list[dict] = []
    verbs = {f":{v}": v.upper() for v in _VERBS.split("|")}

    def walk(start: int, end: int, prefix: str) -> None:
        # `start` is just after `[`; the first element must be a string path for this vector to be a route
        m = re.match(r'\s*"([^"]*)"', text[start:end])
        if not m:
            return
        path = prefix + m.group(1)
        i = start + m.end()
        while i < end:
            ch = text[i]
            if ch == "[":
                close = _balanced(text, i, "[", "]")
                walk(i + 1, close - 1, path)
                i = close
            elif ch == "{":
                close = _balanced(text, i, "{", "}")
                body = text[i:close]
                for keyword, verb in verbs.items():
                    for km in re.finditer(rf"(?<![\w:]){re.escape(keyword)}\b", body):
                        entries.append(_entry("reitit", verb, re.sub(r"/:(\w+)", r"/{\1}", path) or "/", rel_path, text, i + km.start()))
                i = close
            else:
                i += 1

    for m in re.finditer(r'\[\s*"(/[^"]*)"', text):
        # only outermost route vectors: skip one nested inside another route vector
        before = text[: m.start()]
        depth_open = before.count("[") - before.count("]")
        if depth_open > 0 and re.search(r'\[\s*"/[^"]*"[^\[\]]*$', before[-400:]):
            continue
        walk(m.start() + 1, _balanced(text, m.start(), "[", "]") - 1, "")
    seen, unique = set(), []
    for e in entries:
        key = (e["method"], e["path"], e["line"])
        if key not in seen:
            seen.add(key)
            unique.append(e)
    return unique


# ---- Lua: Lapis ------------------------------------------------------------------------------------------------------------------

def lua_routes(text: str, rel_path: str) -> list[dict]:
    clean = _blank_line_comments(text, "--")
    lowered = clean.lower()
    if "fullmoon" in lowered:
        return _fullmoon(clean, rel_path)
    if "lapis" not in lowered and "lor" not in lowered:
        return []
    entries: list[dict] = []
    for m in re.finditer(rf"""\b\w+\s*:\s*(get|post|put|delete|patch|options|match)\s*\(\s*(?:["'][\w.]+["']\s*,\s*)?["'](/[^"']*)["']""", clean):
        entries.append(_entry("lapis" if "lapis" in lowered else "lor", "ANY" if m.group(1) == "match" else m.group(1).upper(), re.sub(r"/:(\w+)", r"/{\1}", m.group(2)), rel_path, clean, m.start()))
    return entries


def _fullmoon(clean: str, rel_path: str) -> list[dict]:
    """Fullmoon: `fm.setRoute("/hello/:name", fn)` (every method) and `fm.setRoute({"/items", method = "POST"}, fn)`."""
    entries: list[dict] = []
    for m in re.finditer(r'setRoute\s*\(\s*(?:\{\s*)?"(/[^"]*)"((?:\s*,\s*\w+\s*=\s*(?:"[^"]*"|\w+))*)', clean):
        method = re.search(r'method\s*=\s*"(\w+)"', m.group(2))
        entries.append(_entry("fullmoon", method.group(1).upper() if method else "ANY", re.sub(r"/:(\w+)", r"/{\1}", m.group(1)), rel_path, clean, m.start()))
    return entries


# ---- Zig: httpz ------------------------------------------------------------------------------------------------------------------


# ---- Erlang Zotonic dispatch files -------------------------------------------------------------------------------------------

def zotonic_routes(text: str, rel_path: str) -> list[dict]:
    """Zotonic `priv/dispatch/*` files: `{name, ["users", id], controller_page, [..]}` (a string is a segment, an atom a parameter); every
    method goes to the controller, so each route is ANY."""
    clean = _blank_line_comments(text, "%")
    entries: list[dict] = []
    for m in re.finditer(r"\{\s*(\w+)\s*,\s*\[([^\]]*)\]\s*,\s*(\w+)\s*,", clean):
        parts: list[str] = []
        for piece in (x.strip() for x in m.group(2).split(",") if x.strip()):
            literal = re.fullmatch(r'"([^"]*)"', piece)
            parts.append(literal.group(1) if literal else "{" + piece.strip("'") + "}")
        entries.append(_entry("zotonic", "ANY", "/" + "/".join(parts), rel_path, clean, m.start(), m.group(3),
                              "a Zotonic dispatch rule: the controller decides which methods answer"))
    return entries


# ---- Zig: Jetzig file-based views, Tokamak ----------------------------------------------------------------------------------

_JETZIG_ACTIONS = {"index": ("GET", ""), "get": ("GET", "/{id}"), "new": ("GET", "/new"), "edit": ("GET", "/{id}/edit"),
                   "post": ("POST", ""), "put": ("PUT", "/{id}"), "patch": ("PATCH", "/{id}"), "delete": ("DELETE", "/{id}")}


def _jetzig(clean: str, rel_path: str) -> list[dict]:
    posix = rel_path.replace("\\", "/")
    marker = "app/views/"
    at = posix.find(marker)
    if at < 0 or "jetzig" not in clean:
        return []
    stem = posix[at + len(marker) :].rsplit(".", 1)[0]
    base = "" if stem == "root" else "/" + re.sub(r"/root$", "", stem)
    entries: list[dict] = []
    for m in re.finditer(r"^pub\s+fn\s+(index|get|new|edit|post|put|patch|delete)\s*\(", clean, re.M):
        verb, suffix = _JETZIG_ACTIONS[m.group(1)]
        entries.append(_entry("jetzig", verb, (base + suffix) or "/", rel_path, clean, m.start(), m.group(1),
                              "Jetzig's file-based views: the path is the view's file path"))
    return entries


def zig_routes(text: str, rel_path: str) -> list[dict]:
    clean = _blank_line_comments(text, "//")
    if "tokamak" in clean or "tk.Route" in clean:
        found = [_entry("tokamak", m.group(1).upper(), re.sub(r"/:(\w+)", r"/{\1}", m.group(2)), rel_path, clean, m.start())
                 for m in re.finditer(r'\.\s*(get|post|put|delete|patch|head|options)\s*\(\s*"(/[^"]*)"', clean)]
        if found:
            return found
    jet = _jetzig(clean, rel_path)
    if jet:
        return jet
    if "httpz" not in clean:
        return []
    groups: dict[str, str] = {}
    for m in re.finditer(r'(?:var|const)\s+(\w+)\s*=\s*(?:try\s+)?(\w+)\.group\(\s*"(/[^"]*)"', clean):
        groups[m.group(1)] = groups.get(m.group(2), "").rstrip("/") + m.group(3)
    entries: list[dict] = []
    for m in re.finditer(rf'\b(\w+)\.(get|post|put|delete|patch|options|head|all)\(\s*"(/[^"]*)"', clean):
        prefix = groups.get(m.group(1), "")
        if m.group(1) not in groups and not re.search(r"router|r\b|api|app", m.group(1)):
            continue
        entries.append(_entry("httpz", "ANY" if m.group(2) == "all" else m.group(2).upper(), re.sub(r"/:(\w+)", r"/{\1}", prefix.rstrip("/") + m.group(3)), rel_path, clean, m.start()))
    return entries


# ---- C: mongoose ------------------------------------------------------------------------------------------------------------------

def c_routes(text: str, rel_path: str) -> list[dict]:
    """Mongoose: `mg_match(hm->uri, mg_str("/api/hi"), NULL)` (current API) and `mg_http_match_uri(hm, "/api/hi")` (older). The URI is
    matched without a verb (the handler checks `hm->method`), so routes are ANY; `#` matches the rest of the path and `*` one segment."""
    if "mg_http_match_uri" not in text and "mg_match" not in text:
        return []
    clean = re.sub(r"/\*.*?(?:\*/|\Z)|//[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    entries: list[dict] = []
    patterns = (r'mg_http_match_uri\(\s*\w+\s*,\s*"(/[^"]*)"\s*\)',
                r'mg_match\(\s*\w+\s*(?:->|\.)\s*uri\s*,\s*mg_str\(\s*"(/[^"]*)"\s*\)')
    for pattern in patterns:
        for m in re.finditer(pattern, clean):
            path = re.sub(r"/#$", "/{path}", re.sub(r"/\*", "/{segment}", m.group(1)))
            entries.append(_entry("mongoose", "ANY", path, rel_path, clean, m.start(), note="mongoose matches the URI only; the handler checks the method"))
    return entries



# ---- Prolog: SWI-Prolog http_handler/3 --------------------------------------------------------------------------------------

def prolog_routes(text: str, rel_path: str) -> list[dict]:
    """SWI-Prolog `:- http_handler(root(users/list), Handler, [methods([get,post])])` / `http_handler('/x', ...)`. `root(a/b)` is `/a/b`,
    `root(.)` is `/`; a `prefix` option serves everything below the path (`/x/{path}`); no method option means every method (ANY)."""
    if "http_handler" not in text:
        return []
    clean = re.sub(r"/\*.*?(?:\*/|\Z)", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    clean = _blank_line_comments(clean, "%")
    entries: list[dict] = []
    for m in re.finditer(r"http_handler\(\s*(root\([^)]*\)|'[^']*'|\"[^\"]*\")\s*,", clean):
        raw = m.group(1)
        if raw.startswith("root("):
            inner = raw[5:-1].strip()
            path = "/" if inner == "." else "/" + re.sub(r"\s*/\s*", "/", inner.replace("'", ""))
        else:
            path = raw[1:-1]
        end = _balanced(clean, clean.index("(", m.start()), "(", ")")
        options = clean[m.end() : end]
        if re.search(r"\bprefix\b", options):
            path = path.rstrip("/") + "/{path}"
        verbs = re.findall(r"\b(get|post|put|delete|patch|head|options)\b", (re.search(r"methods?\(\s*(\[[^\]]*\]|\w+)\s*\)", options) or [None, ""])[1])
        for verb in (verbs or ["any"]):
            entries.append(_entry("swi_prolog", verb.upper(), path or "/", rel_path, clean, m.start(), note=None if verbs else "no method option: every method is accepted"))
    return entries


# ---- Pascal / Delphi: Horse ---------------------------------------------------------------------------------------------------

def pascal_routes(text: str, rel_path: str) -> list[dict]:
    """Horse: `THorse.Get('/ping', Handler)`, `THorse.Group.Prefix('/v1').Get('/x', ..)`, `THorse.Route('/x').Get(..).Post(..)`."""
    clean = re.sub(r"\{[^}]*\}|\(\*.*?\*\)", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    clean = _blank_line_comments(clean, "//")
    if "THorse" not in clean:
        return []
    entries: list[dict] = []
    for m in re.finditer(r"THorse\s*(?:\.\s*Group\s*\.\s*Prefix\s*\(\s*'([^']*)'\s*\))?\s*\.\s*(Get|Post|Put|Delete|Patch|Head|All)\s*\(\s*'([^']*)'", clean, re.I):
        prefix = (m.group(1) or "").rstrip("/")
        path = prefix + (m.group(3) if m.group(3).startswith("/") else "/" + m.group(3))
        entries.append(_entry("horse", "ANY" if m.group(2).lower() == "all" else m.group(2).upper(), re.sub(r"/:(\w+)", r"/{\1}", path), rel_path, clean, m.start()))
    for m in re.finditer(r"THorse\s*\.\s*Route\s*\(\s*'([^']*)'\s*\)((?:\s*\.\s*(?:Get|Post|Put|Delete|Patch)\s*\([^)]*\))+)", clean, re.I):
        for verb in re.findall(r"\.\s*(Get|Post|Put|Delete|Patch)\s*\(", m.group(2), re.I):
            entries.append(_entry("horse", verb.upper(), re.sub(r"/:(\w+)", r"/{\1}", m.group(1) if m.group(1).startswith("/") else "/" + m.group(1)), rel_path, clean, m.start()))
    return entries


# ---- Ada: AWS dispatchers ------------------------------------------------------------------------------------------------------

def ada_routes(text: str, rel_path: str) -> list[dict]:
    """Ada Web Server: `Services.Dispatchers.URI.Register (H, "/disp1", Callback)` (and `Register_Regexp`, listed with the regexp as its path).
    A URI dispatcher matches the URI only, so routes are ANY."""
    if "Dispatchers.URI" not in text:
        return []
    clean = _blank_line_comments(text, "--")
    entries: list[dict] = []
    for m in re.finditer(r"Dispatchers\s*\.\s*URI\s*\.\s*(Register|Register_Regexp)\s*\(\s*\w+\s*,\s*(?:URI\s*=>\s*)?\"([^\"]*)\"", clean):
        regexp = m.group(1) == "Register_Regexp"
        entries.append(_entry("ada_aws", "ANY", m.group(2) if m.group(2).startswith("/") or regexp else "/" + m.group(2), rel_path, clean, m.start(),
                              note="registered as a regular expression, listed as written" if regexp else "AWS matches the URI only; the callback checks the method",
                              unresolved=regexp))
    return entries


# ---- Visual Basic .NET: ASP.NET Web API / Core attribute routes ------------------------------------------------------------------

def vb_routes(text: str, rel_path: str) -> list[dict]:
    """Attribute routing in VB.NET: `<RoutePrefix("api/x")>` / `<Route("api/[controller]")>` before the class, `<HttpGet>`, `<HttpPost("{id}")>`,
    `<Route("x")>`, `<AcceptVerbs("GET","POST")>` before each Function/Sub. `[controller]` is the class name without `Controller`. A method with no
    verb and no `Route` is conventional routing (by method name), which needs WebApiConfig and is not read."""
    if not re.search(r"<\s*(Http(Get|Post|Put|Delete|Patch)|Route|RoutePrefix|AcceptVerbs)\b", text):
        return []
    clean = re.sub(r"(?m)^\s*'.*$", "", text)
    entries: list[dict] = []
    pending: list[tuple[str, str | None, int]] = []
    prefix, controller = "", ""
    offset = 0
    for line in clean.split("\n"):
        stripped = line.strip().replace("_\r", "")
        attrs = []
        for name, raw in re.findall(r"<\s*(\w+)\s*(?:\(([^)]*)\))?\s*>", stripped):
            literals = re.findall(r'"([^"]*)"', raw)
            attrs.append((name, literals[0] if literals else None, literals))
        for name, arg, literals in attrs:
            pending.append((name, arg, offset))
            if name == "AcceptVerbs":
                pending.extend(("AcceptVerb", v, offset) for v in literals)
        decl = re.match(r"^(?:<[^>]*>\s*)*(?:Public|Friend|Protected|Private)?\s*(?:Overrides\s+|Shared\s+|Async\s+)*(Class|Function|Sub)\s+(\w+)", stripped, re.I)
        if decl and not (attrs and not re.search(r"\b(Class|Function|Sub)\b", re.sub(r"<[^>]*>", "", stripped), re.I)):
            kind, name = decl.group(1).lower(), decl.group(2)
            if kind == "class":
                controller = re.sub(r"Controller$", "", name)
                prefix = next((arg for n, arg, _o in pending if n in ("RoutePrefix", "Route") and arg is not None), "")
            else:
                verbs = [n.replace("Http", "").upper() for n, _a, _o in pending if n.startswith("Http") and n[4:].upper() in ("GET", "POST", "PUT", "DELETE", "PATCH")]
                verbs += [a.strip().upper() for n, a, _o in pending if n == "AcceptVerb" and a]
                routes = [arg for n, arg, _o in pending if n == "Route" and arg is not None] + \
                         [arg for n, arg, _o in pending if n.startswith("Http") and arg]
                if verbs or routes:
                    for route in (routes or [""]):
                        absolute = route.startswith("~/")
                        parts = [p.strip("/") for p in ((""  if absolute else prefix), route[2:] if absolute else route) if p and p.strip("/")]
                        path = "/" + "/".join(parts).replace("[controller]", controller.lower()).replace("[action]", name.lower())
                        for verb in (verbs or ["ANY"]):
                            entries.append({"method": verb, "path": path, "framework": "aspnet_vb", "file": rel_path,
                                            "line": clean.count("\n", 0, offset) + 1, "handler": name, "unresolved": False, "note": None})
            pending = []
        elif stripped and not attrs:
            pending = [] if not stripped.startswith("<") else pending
        offset += len(line) + 1
    return entries



# ---- Objective-C: GCDWebServer, Criollo -------------------------------------------------------------------------------------

def objc_routes(text: str, rel_path: str) -> list[dict]:
    """GCDWebServer `[server addHandlerForMethod:@"GET" path:@"/hello" requestClass:..]` and Criollo `[server get:@"/hello" block:..]`; a
    `addHandlerForMethod:@"GET" pathRegex:` handler is listed with the regular expression as its path, unresolved."""
    clean = re.sub(r"/\*.*?(?:\*/|\Z)|//[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    entries: list[dict] = []
    for m in re.finditer(r'addHandlerForMethod:\s*@"(\w+)"\s*(path|pathRegex):\s*@"([^"]*)"', clean):
        regex = m.group(2) == "pathRegex"
        entries.append(_entry("gcdwebserver", m.group(1).upper(), m.group(3) if m.group(3).startswith("/") or regex else "/" + m.group(3), rel_path, clean, m.start(),
                              note="a regular expression, listed as written" if regex else None, unresolved=regex))
    if "Criollo" in clean:
        for m in re.finditer(r'\[\s*\w+\s+(get|post|put|delete|patch|head|options):\s*@"(/[^"]*)"', clean):
            entries.append(_entry("criollo", m.group(1).upper(), m.group(2), rel_path, clean, m.start()))
    return entries



def volt_routes(text: str, rel_path: str) -> list[dict]:
    """Volt: `client "/about", ..` (a page, GET) and `get "/api/x", ..` / `post`.. in `config/routes.rb`; `{{ id }}` is a parameter."""
    if "Volt" not in text and not rel_path.replace("\\", "/").endswith("config/routes.rb"):
        return []
    clean = _blank_line_comments(text, "#")
    entries: list[dict] = []
    for m in re.finditer(r'^\s*(client|get|post|put|delete|patch)\s+[\'"](/[^\'"]*)[\'"]', clean, re.M):
        entries.append(_entry("volt", "GET" if m.group(1) == "client" else m.group(1).upper(), re.sub(r"\{\{\s*(\w+)\s*\}\}", r"{\1}", m.group(2)), rel_path, clean, m.start()))
    return entries


_BY_SUFFIX = {
    ".pl": perl_routes, ".pm": perl_routes, ".psgi": perl_routes, ".t": perl_routes, ".cr": crystal_routes, ".nim": nim_routes, ".jl": julia_routes,
    ".r": r_routes, ".hs": haskell_routes, ".ml": ocaml_routes, ".erl": erlang_routes, ".clj": clojure_routes, ".cljc": clojure_routes,
    ".cljs": clojure_routes, ".lua": lua_routes, ".zig": zig_routes, ".c": c_routes,
    ".m": objc_routes, ".mm": objc_routes, ".pas": pascal_routes, ".dpr": pascal_routes, ".pp": pascal_routes, ".lpr": pascal_routes, ".adb": ada_routes, ".ads": ada_routes, ".vb": vb_routes,
}


def extract_more_routes(text: str, rel_path: str, suffix: str) -> list[dict]:
    """Routes in a Perl/Crystal/Nim/Julia/R/Haskell/OCaml/Erlang/Clojure/Lua/Zig/C file, by suffix; [] for any other."""
    reader = _BY_SUFFIX.get(suffix.lower())
    if reader is None:
        return []
    found = reader(text, rel_path)
    if suffix.lower() == ".pl":  # `.pl` is Perl or Prolog: each reader checks for its own framework markers
        found = found + prolog_routes(text, rel_path)
    return found
