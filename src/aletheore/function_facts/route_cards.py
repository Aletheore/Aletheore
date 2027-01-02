"""Route cards: one record per HTTP endpoint that joins what the endpoint scan found (method, path, where it is
registered) to the handler's facts (guards, statuses, messages, dependencies), the middleware and auth in front of it, the
request and response types, and the tests that call it. Built from the index, no model."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .model import MODULE, SCRIPT, FileFacts, FunctionFacts, TestFact, TypeFacts

_ANON = {"", "<inline handler>", "<anonymous>", "<unresolved>", None}
_AUTH = re.compile(
    r"PreAuthorize|PostAuthorize|Secured|RolesAllowed|Authorize|login_required|permission_required|UseGuards|AuthGuard|requireAuth|"
    r"authenticate|auth\.(?:required|optional)|verifyToken|isAuthenticated|ensureAuth|passport|IsAuthenticated|current_user|"
    r"get_current_user|Security\(|jwt|bearer token|@Auth\b|before_action\s*:authenticate|middleware\(['\"]auth", re.I)
_GENERIC_TYPES = {"request", "response", "req", "res", "next", "self", "this", "string", "int", "bool", "dict", "list", "any", "none", "object",
                  "void", "map", "model", "depends", "body", "query", "path", "header", "optional"}


def norm_path(path: str) -> str:
    """A path with its parameters made alike: `/a/{id}`, `/a/:id`, `/a/<id>`, `/a/[id]` and `/a/$id` are all `/a/{}`."""
    p = path.split("?")[0].split("#")[0]
    p = re.sub(r"\{[^}/]*\}|:[A-Za-z_]\w*|<[^>/]*>|\[[^\]/]*\]|\$\w+|\*", "{}", p)
    return (p.rstrip("/") or "/").lower()


def path_matches(template: str, concrete: str) -> bool:
    """A concrete path (`/api/profiles/bob/follow`) against a route template (`/api/profiles/{username}/follow`), segment by
    segment: a parameter segment matches any one non-empty segment. Both sides may also be templates."""
    a, b = norm_path(template).split("/"), norm_path(concrete).split("/")
    if len(a) != len(b):
        return False
    return all(x == y or x == "{}" or y == "{}" or (x == "" and y == "") for x, y in zip(a, b))


@dataclass(frozen=True)
class RouteCard:
    method: str
    path: str
    framework: str
    registered_file: str
    registered_line: int
    handler_file: str | None
    handler_name: str | None
    handler_lines: tuple[int, int] | None
    middleware: tuple[str, ...]
    auth: tuple[str, ...]
    request_types: tuple[str, ...]          # `UserInUpdate{username, email, ...}`
    response: tuple[str, ...]               # `response_model=UserInResponse`, `-> ResponseEntity<User>`, `{ user }`
    status_codes: tuple[str, ...]
    outcomes: tuple[str, ...]               # `400 'user can not follow him self'`: what the handler and its dependencies refuse with
    expectations: tuple[str, ...]           # what tests that call the route assert
    guards: tuple[str, ...]                 # `if profile.following -> raise HTTPException(...)`
    unresolved: bool = False


@dataclass(frozen=True)
class ServiceCard:
    client_file: str
    client_line: int
    client_function: str | None
    client: str
    method: str
    path: str
    route: RouteCard | None                 # None when no route matched: never a guess
    ambiguous: bool = False
    note: str | None = None


def _outside_functions(fn: FunctionFacts) -> bool:
    return fn.qualified_name in (MODULE, SCRIPT) or "<class body>" in fn.qualified_name


def _handler_tail(name: str) -> str:
    return re.split(r"@|::|\.|#", name.strip())[-1]


def _line_no(value, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _find_handler(ep: dict, facts: dict[str, FileFacts], by_tail: dict[str, list[FunctionFacts]]) -> FunctionFacts | None:
    file, line, name = ep.get("file"), _line_no(ep.get("line"), 0), ep.get("handler")
    own = list(facts[file].functions) if file in facts else []
    if name not in _ANON:
        tail = _handler_tail(str(name))
        local = [f for f in own if f.qualified_name.split(".")[-1] == tail]
        if local:
            return min(local, key=lambda f: abs(f.start_line - line))
        wide = by_tail.get(tail, [])
        if len(wide) == 1:
            return wide[0]
    inside = [f for f in own if f.start_line <= line <= f.end_line and not _outside_functions(f)]
    if inside:
        return min(inside, key=lambda f: f.end_line - f.start_line)
    after = [f for f in own if line <= f.start_line <= line + 12 and not _outside_functions(f)]
    return min(after, key=lambda f: f.start_line) if after else None


def _split_top(text: str) -> list[str]:
    out, depth, cur, quote = [], 0, "", ""
    for ch in text:
        if quote:
            cur += ch
            quote = "" if ch == quote else quote
        elif ch in "\"'`":
            quote, cur = ch, cur + ch
        elif ch in "([{":
            depth, cur = depth + 1, cur + ch
        elif ch in ")]}":
            depth, cur = depth - 1, cur + ch
        elif ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def _middleware(ep: dict, handler: FunctionFacts | None, read_lines: Callable[[str, int, int], list[str]] | None) -> tuple[str, ...]:
    """Identifiers passed between the path and the handler in a registration such as `router.get('/user', auth.required, handler)`."""
    if read_lines is None or not ep.get("file"):
        return ()
    lineno = _line_no(ep.get("line"), 1)
    text = " ".join(x.strip() for x in read_lines(ep["file"], lineno, lineno + 3))
    m = re.search(r"""\(\s*(['"`])[^'"`]*\1\s*,(.*)""", text)
    if not m:
        return ()
    out = []
    for item in _split_top(m.group(2)):
        item = item.strip().rstrip(";")
        if item.count(")") > item.count("("):
            item = item[:-1].rstrip()                  # the registration call's own closing paren
        if re.match(r"^(async\b|function\b|\()", item) or "=>" in item[:80] or item.startswith(("{", "[")):
            break                                      # the inline handler starts here
        if handler is not None and item.split("(")[0].strip() == handler.qualified_name.split(".")[-1]:
            break
        if re.fullmatch(r"[A-Za-z_$][\w$.]*(\([^()]*\))?", item):
            out.append(item)
    return tuple(out[:4])


def _response_bits(fn: FunctionFacts | None) -> tuple[str, ...]:
    if fn is None:
        return ()
    bits: list[str] = []
    for d in fn.decorators:
        for m in re.finditer(r"response_model\s*=\s*([\w\[\].]+)", d):
            bits.append("response_model=" + m.group(1))
    ret = re.search(r"->\s*([\w\[\], .<>?|]+?)\s*(?::|$)", fn.signature)
    if ret and ret.group(1).strip() not in ("None", "Any"):
        bits.append("returns " + ret.group(1).strip()[:60])
    java = re.match(r"^(?:public |private |protected |static )*([\w<>\[\], ?]+?)\s+\w+\s*\(", fn.signature)
    if java and "ResponseEntity" in java.group(1):
        bits.append("returns " + java.group(1).strip()[:60])
    for r in fn.returns[:3]:
        brace = re.search(r"\{([^{}]{1,120})\}", r.text)
        if brace:
            keys = []
            for part in _split_top(brace.group(1)):
                key = re.split(r"\s*:\s*", part, maxsplit=1)[0].strip().strip("\"'`")
                if re.fullmatch(r"[A-Za-z_$][\w$]*", key):
                    keys.append(key)
            if keys:
                bits.append("body {" + ", ".join(keys[:8]) + "}")
                break
    return tuple(dict.fromkeys(bits))[:4]


def _types_by_name(types: list[TypeFacts]) -> dict[str, TypeFacts]:
    out: dict[str, TypeFacts] = {}
    for t in types:
        out.setdefault(t.name.split(".")[-1], t)
    return out


def _params(signature: str) -> list[str]:
    start = signature.find("(")
    if start == -1:
        return []
    depth, end = 0, len(signature)
    for i in range(start, len(signature)):
        depth += signature[i] in "([{<" and 1 or 0
        depth -= signature[i] in ")]}>" and 1 or 0
        if depth == 0:
            end = i
            break
    return _split_top(signature[start + 1:end])


def _request_types(fn: FunctionFacts | None, types: dict[str, TypeFacts]) -> tuple[str, ...]:
    """Known types among the handler's own parameters; injected ones (`Depends(...)`, the authenticated principal) are not input."""
    if fn is None:
        return ()
    out: list[str] = []
    for param in _params(fn.signature):
        if "Depends(" in param or "Security(" in param or "AuthenticationPrincipal" in param or "@Context" in param:
            continue
        for ident in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", param):
            t = types.get(ident)
            if t is not None and ident.lower() not in _GENERIC_TYPES and t.kind != "constants" and ident not in [o.split("{")[0] for o in out]:
                out.append(f"{ident}{{{', '.join(f.name for f in t.fields[:8])}{', …' if len(t.fields) > 8 else ''}}}")
    return tuple(out[:2])


def _referenced(fn: FunctionFacts, by_tail: dict[str, list[FunctionFacts]]) -> list[FunctionFacts]:
    """Functions `fn` hands on without calling (`Depends(get_user)`): defined exactly once in the repository."""
    out: list[FunctionFacts] = []
    for c in fn.calls:
        for name in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", c.args_text):
            hits = by_tail.get(name, [])
            if len(hits) == 1 and hits[0] is not fn and hits[0] not in out:
                out.append(hits[0])
    return out[:6]


def build_route_cards(
    endpoints: list[dict],
    files: list[FileFacts],
    tests: list[TestFact] | None = None,
    read_lines: Callable[[str, int, int], list[str]] | None = None,
) -> list[RouteCard]:
    facts = {f.file: f for f in files}
    functions = [fn for f in files for fn in f.functions]
    by_tail: dict[str, list[FunctionFacts]] = {}
    for fn in functions:
        by_tail.setdefault(fn.qualified_name.split(".")[-1], []).append(fn)
    types = _types_by_name([t for f in files for t in f.types])
    tests = tests or []
    cards: list[RouteCard] = []
    for ep in endpoints:
        fn = _find_handler(ep, facts, by_tail)
        deps = _referenced(fn, by_tail) if fn else []
        statuses: list[str] = []
        outcomes: list[str] = []
        for source_fn in ([fn] if fn else []) + deps:
            for x in (*source_fn.raises, *source_fn.returns):
                if x.status and x.status.isdigit() and x.status not in statuses:
                    statuses.append(x.status)
            for r in source_fn.raises:
                if r.status:
                    outcomes.append(f"{r.status}" + (f" {r.message!r}" if r.message else "") + (f" ({source_fn.qualified_name})" if source_fn is not fn else ""))
        if fn:
            for d in fn.decorators:
                for m in re.finditer(r"status_code\s*=\s*(\d{3})", d):
                    if m.group(1) not in statuses:
                        statuses.insert(0, m.group(1))
        middleware = _middleware(ep, fn, read_lines)
        pieces = [*middleware, *(fn.decorators if fn else ())]
        auth = [p[:100] for p in pieces if _AUTH.search(p)]
        if fn:
            auth += [f"Depends({m.group(1)[:80]})" for c in fn.calls if c.callee_text == "Depends" for m in [re.match(r"(.*)", c.args_text)] if m and re.search(r"auth|token|jwt|current_user|login|session|permission", c.args_text, re.I)]
        method = (ep.get("method") or "").upper()
        expect = [
            f"{t.test_name}: {t.expectation}"[:200]
            for t in tests
            if (t.route and path_matches(ep.get("path") or "", t.route.split(" ", 1)[-1]) and (" " not in t.route or t.route.split(" ", 1)[0] == method))
            or (fn and t.target_file == fn.file and t.target_name == fn.qualified_name)
        ]
        cards.append(RouteCard(
            method=method, path=ep.get("path") or "", framework=ep.get("framework") or "", registered_file=ep.get("file") or "",
            registered_line=int(ep.get("line") or 0), handler_file=fn.file if fn else None, handler_name=fn.qualified_name if fn else None,
            handler_lines=(fn.start_line, fn.end_line) if fn else None, middleware=middleware, auth=tuple(dict.fromkeys(auth))[:3],
            request_types=_request_types(fn, types), response=_response_bits(fn), status_codes=tuple(statuses),
            outcomes=tuple(dict.fromkeys(outcomes))[:6], expectations=tuple(dict.fromkeys(expect))[:4],
            guards=tuple(f"{g.condition} -> {g.action}"[:110] for g in (fn.guards[:5] if fn else ())), unresolved=bool(ep.get("unresolved")),
        ))
    return cards


def _enclosing(files: dict[str, FileFacts], file: str, line: int) -> str | None:
    f = files.get(file)
    inside = [fn for fn in (f.functions if f else ()) if fn.start_line <= line <= fn.end_line and not _outside_functions(fn)]
    return min(inside, key=lambda fn: fn.end_line - fn.start_line).qualified_name if inside else None


def build_service_cards(http_clients: dict, cards: list[RouteCard], files: list[FileFacts]) -> list[ServiceCard]:
    """One card per client call: the route it reaches, or None. A match the scan flagged ambiguous says so."""
    by_file = {f.file: f for f in files}
    matched: dict[tuple[str, int], dict] = {}
    several: dict[tuple[str, int], list[dict]] = {}
    for m in http_clients.get("matches") or []:
        several.setdefault((m["call_file"], m["call_line"]), []).append(m)
    for site, ms in several.items():
        # A call site the scan matched to more than one route: a route whose path equals the call's literal beats a
        # parameter route (`/articles/feed` over `/articles/:slug`). Otherwise the first stays and is marked ambiguous.
        exact = [m for m in ms if norm_path(m["endpoint_path"]) == norm_path(m.get("literal_path") or "") and "{}" not in norm_path(m["endpoint_path"])]
        pick = exact[0] if len(exact) == 1 else ms[0]
        matched[site] = {**pick, "ambiguous": bool(pick.get("ambiguous")) and not len(exact) == 1} if len(ms) > 1 else pick
    by_site = {(c.registered_file, c.registered_line, c.method, norm_path(c.path)): c for c in cards}
    out: list[ServiceCard] = []
    for call in http_clients.get("calls") or []:
        site = (call["file"], call["line"])
        m = matched.get(site)
        route = None
        if m is not None:
            route = by_site.get((m["endpoint_file"], m["endpoint_line"], (m["endpoint_method"] or "").upper(), norm_path(m["endpoint_path"])))
        out.append(ServiceCard(
            call["file"], call["line"], _enclosing(by_file, call["file"], call["line"]), call.get("client") or "",
            (call.get("method") or "").upper(), call.get("path") or "", route, bool(m and m.get("ambiguous")), call.get("note"),
        ))
    return out


def render_route_card(c: RouteCard) -> str:
    head = f"{c.method} {c.path}"
    if c.handler_name:
        head += f" -> {c.handler_name} ({c.handler_file}:{c.handler_lines[0]}-{c.handler_lines[1]})"
    else:
        head += f" -> handler not found (registered at {c.registered_file}:{c.registered_line})"
    lines = [head]
    if c.auth:
        lines.append("  auth: " + "; ".join(c.auth))
    if c.middleware:
        lines.append("  middleware: " + ", ".join(c.middleware))
    if c.request_types:
        lines.append("  request: " + "; ".join(c.request_types))
    if c.response:
        lines.append("  response: " + "; ".join(c.response))
    if c.guards:
        lines.append("  guards: " + " | ".join(c.guards[:4]))
    if c.status_codes:
        lines.append("  statuses: " + ", ".join(c.status_codes))
    if c.outcomes:
        lines.append("  refuses with: " + "; ".join(c.outcomes))
    if c.expectations:
        lines.append("  tests: " + " | ".join(c.expectations[:3]))
    if c.unresolved:
        lines.append("  note: the endpoint scan could not resolve this route fully")
    return "\n".join(lines)


def render_service_card(s: ServiceCard) -> str:
    where = f"{s.client_file}:{s.client_line}" + (f" in {s.client_function}" if s.client_function else "")
    base = f"{where} calls {s.method} {s.path} via {s.client}"
    if s.route is None:
        return base + " -> no route matched" + (f" ({s.note})" if s.note else "")
    h = s.route.handler_name or "handler not found"
    return base + f" -> {s.route.method} {s.route.path} handled by {h}" + (f" ({s.route.handler_file}:{s.route.handler_lines[0]})" if s.route.handler_lines else "") + (" [ambiguous match]" if s.ambiguous else "")


def load_cards(repo: Path) -> tuple[list[RouteCard], list[ServiceCard]]:
    """Route and service cards for a scanned repository (empty lists when the index has no endpoints)."""
    from aletheore.code_graph.store import CodeGraphUnavailable, SQLiteCodeGraphStore, default_code_graph_path

    from . import store as facts_store

    try:
        s = SQLiteCodeGraphStore(default_code_graph_path(repo), read_only=True)
    except CodeGraphUnavailable:
        return [], []
    try:
        with s.snapshot():
            sections = s.facts_sections()
    except Exception:  # noqa: BLE001
        return [], []
    finally:
        s.close()
    endpoints = (sections.get("repository.api_endpoints") or {}).get("endpoints") or []
    if not endpoints:
        return [], []
    files = facts_store.load(repo)

    file_lines: dict[str, list[str]] = {}

    def read_lines(rel: str, start: int, end: int) -> list[str]:
        # One read per file, not one per route card; split on "\n" only, so a \f or \u2028 in a string literal
        # does not shift every later line the way splitlines() does.
        if rel not in file_lines:
            try:
                file_lines[rel] = (repo / rel).read_text(encoding="utf-8", errors="ignore").split("\n")
            except OSError:
                file_lines[rel] = []
        return file_lines[rel][max(0, start - 1):end]

    cards = build_route_cards(endpoints, files, [t for f in files for t in f.tests], read_lines)
    return cards, build_service_cards(sections.get("repository.http_clients") or {}, cards, files)
