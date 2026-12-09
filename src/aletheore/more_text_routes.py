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


# ---- Crystal: Kemal, Lucky, Amber --------------------------------------------------------------------------------------------

def crystal_routes(text: str, rel_path: str) -> list[dict]:
    clean = _blank_line_comments(text, "#")
    entries: list[dict] = []
    if re.search(r'require\s+"kemal"|Lucky|Kemal', clean):
        for m in re.finditer(rf"""^\s*(get|post|put|delete|patch|options|ws)\s+(?:\(\s*)?"(/[^"]*)"(?!\s*,\s*\w+\s*,)""", clean, re.M):
            entries.append(_entry("kemal", "GET" if m.group(1) == "ws" else m.group(1).upper(), m.group(2), rel_path, clean, m.start()))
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
    for m in re.finditer(rf"^#[*']\s*@({_VERBS})\s+(/\S*)", text, re.M | re.I):
        entries.append(_entry("plumber", m.group(1).upper(), re.sub(r"<(\w+)(?::\w+)?>", r"{\1}", m.group(2)), rel_path, text, m.start(), note=None))
    return entries


# ---- Haskell: Scotty, Yesod --------------------------------------------------------------------------------------------------

def haskell_routes(text: str, rel_path: str) -> list[dict]:
    clean = _blank_line_comments(text, "--")
    entries: list[dict] = []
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


# ---- OCaml: Dream -------------------------------------------------------------------------------------------------------------

def ocaml_routes(text: str, rel_path: str) -> list[dict]:
    clean = re.sub(r"\(\*.*?\*\)", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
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

def erlang_routes(text: str, rel_path: str) -> list[dict]:
    clean = _blank_line_comments(text, "%")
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
    if "lapis" not in clean.lower():
        return []
    entries: list[dict] = []
    for m in re.finditer(rf"""\b\w+\s*:\s*(get|post|put|delete|patch|options|match)\s*\(\s*(?:["'][\w.]+["']\s*,\s*)?["'](/[^"']*)["']""", clean):
        entries.append(_entry("lapis", "ANY" if m.group(1) == "match" else m.group(1).upper(), re.sub(r"/:(\w+)", r"/{\1}", m.group(2)), rel_path, clean, m.start()))
    return entries


# ---- Zig: httpz ------------------------------------------------------------------------------------------------------------------

def zig_routes(text: str, rel_path: str) -> list[dict]:
    clean = _blank_line_comments(text, "//")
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
    if "mg_http_match_uri" not in text:
        return []
    clean = re.sub(r"/\*.*?\*/|//[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    entries: list[dict] = []
    for m in re.finditer(r'mg_http_match_uri\(\s*\w+\s*,\s*"(/[^"]*)"\s*\)', clean):
        entries.append(_entry("mongoose", "ANY", re.sub(r"/\*+", "/{path}", m.group(1)), rel_path, clean, m.start(),
                              note="mongoose matches the URI only; the handler checks the method"))
    return entries


_BY_SUFFIX = {
    ".pl": perl_routes, ".pm": perl_routes, ".psgi": perl_routes, ".t": perl_routes, ".cr": crystal_routes, ".nim": nim_routes, ".jl": julia_routes,
    ".r": r_routes, ".hs": haskell_routes, ".ml": ocaml_routes, ".erl": erlang_routes, ".clj": clojure_routes, ".cljc": clojure_routes,
    ".cljs": clojure_routes, ".lua": lua_routes, ".zig": zig_routes, ".c": c_routes,
}


def extract_more_routes(text: str, rel_path: str, suffix: str) -> list[dict]:
    """Routes in a Perl/Crystal/Nim/Julia/R/Haskell/OCaml/Erlang/Clojure/Lua/Zig/C file, by suffix; [] for any other."""
    reader = _BY_SUFFIX.get(suffix.lower())
    return reader(text, rel_path) if reader is not None else []
