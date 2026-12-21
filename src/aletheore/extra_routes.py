"""Route readers for frameworks that register routes in a shape the declarative rules cannot describe: file-system routing, routes in
annotations, XML or DSL tables, and tree routers. Each reader works from source text, strips nothing it does not need to, and lists only
paths that are plain string literals; where the framework decides more than the source says (the verb, a prefix mounted elsewhere), the
entry says so in `note` or is marked `unresolved`.

`extract_extra_routes(text, rel_path)` returns the routes of one file; a reader runs only when its gate text appears in the file.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from aletheore.auth_resolver import classify_body

_V = "get|post|put|delete|patch|head|options"
_SUFFIXES = {".py", ".js", ".mjs", ".ts", ".tsx", ".java", ".kt", ".scala", ".groovy", ".cs", ".fs", ".go", ".rs", ".rb", ".php", ".dart",
             ".swift", ".xml", ".proto", ".sc"}


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _auth(required: bool | None, evidence: str, source: str = "framework authorization construct") -> dict | None:
    return None if required is None else {"evidence": [evidence], "source": source, "required": required}


def _e(fw: str, method: str, path: str, rel: str, text: str, offset: int, handler: str = "unknown", note: str | None = None,
       unresolved: bool = False, auth: dict | None = None, middleware: list[str] | None = None) -> dict:
    path = re.sub(r"/{2,}", "/", path if path.startswith("/") else "/" + path)
    entry = {"method": method, "path": path, "framework": fw, "file": rel, "line": _line(text, offset), "handler": handler,
             "unresolved": unresolved, "note": note}
    if auth:
        entry["auth"] = auth
    if middleware:
        entry["middleware"] = middleware
    return entry


def _above(text: str, offset: int, limit: int = 8) -> str:
    """The lines just above the line holding `offset` (decorators and annotations), stopping at a blank line or the end of a block."""
    lines = text[:offset].split("\n")[:-1]
    out = []
    for raw in reversed(lines[-limit:]):
        if not raw.strip() or raw.strip().endswith(("}", ";", "{")) and not raw.strip().startswith(("@", "[", "#[")):
            break
        out.append(raw)
    return "\n".join(reversed(out))


def _block_end(text: str, start: int) -> int:
    """Index just past the `{ ... }` block opening at the first `{` at or after `start` (strings and comments are not skipped)."""
    i = text.find("{", start)
    if i == -1:
        return len(text)
    depth = 0
    for k in range(i, len(text)):
        depth += (text[k] == "{") - (text[k] == "}")
        if depth == 0:
            return k + 1
    return len(text)


def _ruby_blocks(text: str) -> list[tuple[int, int, int]]:
    """(start line, end line, indent) of every Ruby `do ... end` / `if ... end` block, by counting block openers and `end`s per line.
    Heredoc bodies, string contents, `x = if ... end` assignments and endless `def f = ...` are handled so one odd line does not shift
    every block after it."""
    lines = text.split("\n")
    opener = re.compile(r"^\s*(?:if|unless|while|until|case|def|class|module|begin|for)\b|=\s*(?:if|unless|case|begin|while)\b|\bdo\b(?:\s*\|[^|]*\|)?\s*$")
    stack: list[int] = []
    out = []
    heredoc: str | None = None
    for n, raw in enumerate(lines):
        if heredoc is not None:
            if raw.strip() == heredoc:
                heredoc = None
            continue
        doc = re.search(r"<<[~-]?(['\"]?)([A-Z_][A-Z0-9_]*)\1", raw)
        code = re.sub(r"\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'", '""', raw)
        code = re.sub(r"#.*$", "", code)
        if doc:
            heredoc = doc.group(2)
        if re.match(r"^\s*end\b", code):
            if stack:
                start = stack.pop()
                out.append((start, n, _indent(lines[start])))
        elif opener.search(code) and not re.search(r"\bend\s*$|\}\s*$", code.strip()) and not re.match(r"^\s*def\b[^\n]*\)\s*=[^=~]|^\s*def\s+\w+[?!]?\s*=[^=~]", code):
            stack.append(n)
    return out


def _join(*parts: str) -> str:
    return "/" + "/".join(p.strip("/") for p in parts if p and p.strip("/"))


# ---- Python ------------------------------------------------------------------------------------------------------------------------
def cherrypy(text: str, rel: str) -> list[dict]:
    if "cherrypy" not in text:
        return []
    out = []
    verbs = ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS")
    for cls in re.finditer(r"^class\s+(\w+)[^\n]*:\n((?:[ \t]+[^\n]*\n|\n)+)", text, re.M):
        name, body = cls.group(1), cls.group(2)
        mount = re.search(r"cherrypy\.(?:tree\.mount|quickstart)\(\s*" + re.escape(name) + r"\(\s*\)\s*(?:,\s*['\"]([^'\"]*)['\"])?", text)
        base = "/" + (mount.group(1) or "").strip("/") if mount and mount.group(1) else "/"
        class_cfg = re.search(r"_cp_config\s*=\s*\{[^}]*(?:auth|login)[^}]*\}", body)
        for m in re.finditer(r"^[ \t]+def\s+(" + "|".join(verbs) + r")\s*\(", body, re.M):
            out.append(_e("cherrypy", m.group(1), base, rel, text, cls.start(2) + m.start(), m.group(1),
                          "a MethodDispatcher resource; the path is its mount point" if mount else "a MethodDispatcher resource; the mount point is not in this file, root assumed",
                          unresolved=not mount))
        for m in re.finditer(r"((?:^[ \t]+@[^\n]*\n)+)[ \t]+def\s+(\w+)\s*\(", body, re.M):
            decorators, fname = m.group(1), m.group(2)
            if "cherrypy.expose" not in decorators and "@expose" not in decorators:
                continue
            allowed = re.search(r"tools\.allow\(\s*methods\s*=\s*\[([^\]]*)\]", decorators)
            methods = [v.upper() for v in re.findall(r"[A-Za-z]+", allowed.group(1))] if allowed else ["ANY"]
            authed = re.search(r"@cherrypy\.tools\.(?:\w*auth\w*|\w*login\w*)|@(?:require|login_required|authenticated)\b|auth_basic|auth_digest", decorators)
            auth = _auth(True, authed.group(0).strip(), "CherryPy auth tool") if authed else (_auth(True, "_cp_config auth tool", "CherryPy auth tool") if class_cfg else None)
            path = base if fname == "index" else _join(base, fname)
            for method in methods:
                out.append(_e("cherrypy", method, path, rel, text, cls.start(2) + m.start(), fname,
                              None if allowed else "a CherryPy exposed method answers every verb; the class is mounted at its tree.mount/quickstart path, root assumed if not in this file",
                              auth=auth))
    return out


def web2py(text: str, rel: str) -> list[dict]:
    parts = PurePosixPath(rel).parts
    if "controllers" not in parts or not rel.endswith(".py") or not re.search(r"\b(?:response|request|session|auth)\.|\bdb\.|from gluon|return\s+dict\(", text):
        return []
    controller = PurePosixPath(rel).stem
    app = parts[parts.index("applications") + 1] if "applications" in parts and parts.index("applications") + 1 < len(parts) - 2 else None
    out = []
    for m in re.finditer(r"((?:^@[^\n]*\n)*)^def\s+([a-zA-Z]\w*)\s*\(\s*\)\s*:", text, re.M):
        path = _join(*([app] if app else []), controller, m.group(2))
        authed = re.search(r"@auth\.requires(?:_login|_membership|_permission|_signature)?\b|@auth\.requires\(", m.group(1))
        out.append(_e("web2py", "ANY", path, rel, text, m.start(2), m.group(2),
                      "a web2py action answers every verb; `/app/controller/function` is the default URL mapping (a routes.py can rewrite it)",
                      auth=_auth(True, authed.group(0), "web2py auth decorator") if authed else None))
    return out


# ---- JavaScript / TypeScript -------------------------------------------------------------------------------------------------------
def totaljs(text: str, rel: str) -> list[dict]:
    if "ROUTE(" not in text and "F.route(" not in text:
        return []
    out = []
    for m in re.finditer(r"\bROUTE\(\s*['\"]\s*([+\-@#]\s*)?(?:(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\s+)?(/[^'\"\s]*)", text):
        flag = (m.group(1) or "").strip()
        authz = _auth(True, "ROUTE('+...')", "Total.js route flag") if flag in ("+", "@", "#") else _auth(False, "ROUTE('-...')", "Total.js route flag") if flag == "-" else None
        out.append(_e("totaljs", m.group(2) or "ANY", m.group(3), rel, text, m.start(), auth=authz))
    return out


def trpc(text: str, rel: str) -> list[dict]:
    if "@trpc/server" not in text and "initTRPC" not in text and "Procedure" not in text:
        return []
    out = []
    for m in re.finditer(r"^[ \t]+(\w+)\s*:\s*([\w.]*[pP]rocedure)\b", text, re.M):
        end = re.search(r"\n[ \t]{0,%d}\w+\s*:\s*[\w.]*[pP]rocedure\b|\n\}\)" % (len(re.match(r"[ \t]*", m.group(0)).group(0)) + 1), text[m.end():])
        body = text[m.end(): m.end() + (end.start() if end else 800)]
        kind = re.search(r"\.(query|mutation|subscription)\(", body)
        if not kind:
            continue
        base = m.group(2)
        inline = body[: kind.start()]
        verdict = None
        for use in re.finditer(r"\.use\(", inline):
            start = use.end()
            depth, i = 1, start
            while i < len(inline) and depth:
                depth += (inline[i] == "(") - (inline[i] == ")")
                i += 1
            callee = inline[start: i - 1]
            if classify_body("inline", callee):
                verdict = _auth(True, ".use(<inline middleware>)", "tRPC middleware rejects unauthenticated calls")
            elif re.fullmatch(r"\s*\w+\s*", callee):
                base = base + "|" + callee.strip()
        names = [x for x in base.split("|") if x not in ("t.procedure", "procedure", "publicProcedure", "baseProcedure")]
        out.append(_e("trpc", {"query": "GET", "mutation": "POST", "subscription": "GET"}[kind.group(1)], "/" + m.group(1), rel, text, m.start(), m.group(1),
                      "a tRPC procedure is served under the adapter's mount path (for example /trpc)", auth=verdict, middleware=names or None))
    return out


_QWIK = re.compile(r"export\s+(?:const|async\s+function|function)\s+(onGet|onPost|onPut|onDelete|onPatch|onRequest)\b")
_QV = {"onGet": "GET", "onPost": "POST", "onPut": "PUT", "onDelete": "DELETE", "onPatch": "PATCH", "onRequest": "ANY"}


def _fs_segments(parts: list[str]) -> list[str]:
    out = []
    for p in parts:
        if re.fullmatch(r"\(.*\)", p):  # route group
            continue
        p = re.sub(r"\[\[\.\.\.(\w+)\]\]|\[\.\.\.(\w+)\]", lambda m: "{" + (m.group(1) or m.group(2)) + "}", p)
        p = re.sub(r"\[\[(\w+)\]\]|\[(\w+)\]", lambda m: "{" + (m.group(1) or m.group(2)) + "}", p)
        out.append(p)
    return out


_SESSION_GATE = re.compile(r"if\s*\(\s*!\s*(?:await\s+)?(?:[\w$.?]*\(\s*['\"])?[\w$.?]*?(?<![A-Za-z])(?:session|user|currentUser|email|token|jwt|userId|auth)\w*(?:['\"]\s*\))?(?:\([^()]*\))?(?:\.\w+)?\s*\)\s*\{?[^}]{0,160}?(?:redirect|error|fail|writeHead\(\s*40[13]|status\(\s*40[13]|json\(\s*40[13]|\b40[13]\b)", re.I)


def _session_gate(body: str) -> bool:
    """`if (!session) throw redirect(..)` / `if (!user) return 401`: the handler turns away a caller with no session. A test that
    only *reads* an authentication helper (`if (await isUserAuthenticated()) redirect(..)`) is the opposite and does not match."""
    return bool(_SESSION_GATE.search(re.sub(r"//[^\n]*|/\*.*?\*/", "", body, flags=re.S)))


def qwik(text: str, rel: str) -> list[dict]:
    p = PurePosixPath(rel)
    if "routes" not in p.parts or p.stem not in ("index",) or p.suffix not in (".ts", ".tsx", ".js"):
        return []
    if "qwik" not in text and "onRequest" not in text and "onGet" not in text and "onPost" not in text:
        return []
    root = p.parts.index("routes")
    out = []
    for m in _QWIK.finditer(text):
        body = text[m.end(): m.end() + 1500]
        nxt = _QWIK.search(body)
        body = body[: nxt.start()] if nxt else body
        out.append(_e("qwik", _QV[m.group(1)], "/" + "/".join(_fs_segments(list(p.parts[root + 1:-1]))), rel, text, m.start(), m.group(1),
                      auth=_auth(True, "handler rejects unauthenticated requests", "Qwik City handler") if _session_gate(body) else None))
    return out


def nitro(text: str, rel: str) -> list[dict]:
    p = PurePosixPath(rel)
    if p.suffix not in (".ts", ".js", ".mjs") or "server" not in p.parts:
        return []
    i = len(p.parts) - 1 - list(reversed(p.parts)).index("server")
    sub = p.parts[i + 1:]
    if not sub or sub[0] not in ("api", "routes") or not re.search(r"defineEventHandler|eventHandler|defineWebSocketHandler|defineCachedEventHandler", text):
        return []
    stem = p.stem
    method = "ANY"
    m = re.fullmatch(r"(.+)\.(get|post|put|delete|patch|head|options)", stem)
    if m:
        stem, method = m.group(1), m.group(2).upper()
    segs = _fs_segments(list(sub[1:-1]) + ([] if stem == "index" else [stem]))
    base = ["api"] if sub[0] == "api" else []
    guard = re.search(r"\brequireUserSession\(|\bgetUserSession\([^)]*\)[\s\S]{0,120}?(?:statusCode\s*:\s*401|createError)|\bassertAuthenticated\(|\brequireAuth\(", text)
    gated = guard or classify_body("handler", text)
    return [_e("nitro", method, "/" + "/".join(base + segs), rel, text, 0, "default",
               None if method != "ANY" else "a Nitro/h3 file without a method suffix answers every verb",
               auth=_auth(True, guard.group(0) if guard else "handler rejects unauthenticated requests", "Nitro event handler") if gated else None)]


def encore(text: str, rel: str) -> list[dict]:
    if "encore.dev" not in text:
        return []
    out = []
    for m in re.finditer(r"\bapi(?:\.raw)?\(\s*\{([^}]*)\}", text):
        body = m.group(1)
        path = re.search(r"path\s*:\s*['\"`]([^'\"`]+)", body)
        if not path:
            continue
        methods = re.search(r"method\s*:\s*(\[[^\]]*\]|['\"][^'\"]+['\"])", body)
        verbs = re.findall(r"[A-Za-z*]+", methods.group(1)) if methods else ["POST"]
        flag = re.search(r"\bauth\s*:\s*(true|false)", body)
        # Encore's documented default is `auth: false`
        authz = _auth(flag.group(1) == "true" if flag else False, f"auth: {flag.group(1)}" if flag else "auth defaults to false", "Encore api() option")
        for verb in verbs:
            out.append(_e("encore", "ANY" if verb == "*" else verb.upper(), re.sub(r":(\w+)", r"{\1}", path.group(1)), rel, text, m.start(), auth=authz))
    return out


def sapper(text: str, rel: str) -> list[dict]:
    p = PurePosixPath(rel)
    if "routes" not in p.parts or p.suffix not in (".js", ".ts") or not re.search(r"\.json$|server$", p.stem) and p.stem != "index":
        return []
    root = p.parts.index("routes")
    if root == 0 and "src" not in p.parts:
        return []
    verbs = {"get": "GET", "post": "POST", "put": "PUT", "del": "DELETE", "patch": "PATCH"}
    out = []
    stem = p.stem
    segs = _fs_segments(list(p.parts[root + 1:-1]) + ([] if stem == "index" else [stem]))
    for m in re.finditer(r"export\s+(?:async\s+)?function\s+(get|post|put|del|patch)\s*\(\s*req\s*,\s*res", text):
        body = text[m.end(): _block_end(text, m.end())]
        out.append(_e("sapper", verbs[m.group(1)], "/" + "/".join(segs), rel, text, m.start(), m.group(1),
                      auth=_auth(True, "handler rejects unauthenticated requests", "Sapper handler") if _session_gate(body) else None))
    return out


# ---- JVM ---------------------------------------------------------------------------------------------------------------------------
def struts(text: str, rel: str) -> list[dict]:
    if not PurePosixPath(rel).name.startswith("struts") or not rel.endswith(".xml") or "<struts" not in text:
        return []
    out = []
    fqns = {m.group(1): m.group(2) for m in re.finditer(r'<interceptor\b[^>]*\bname\s*=\s*"([^"]+)"[^>]*\bclass\s*=\s*"([^"]+)"', text)}
    interceptors = {name: fqn.rsplit(".", 1)[-1] for name, fqn in fqns.items()}
    stacks = {m.group(1): re.findall(r'<interceptor-ref\s+name\s*=\s*"([^"]+)"', m.group(2)) for m in re.finditer(r'<interceptor-stack\s+name\s*=\s*"([^"]+)"[^>]*>(.*?)</interceptor-stack>', text, re.S)}

    def expand(names: list[str], seen: frozenset = frozenset()) -> list[str]:
        flat: list[str] = []
        for name in names:
            if name in stacks and name not in seen:
                flat.extend(expand(stacks[name], seen | {name}))
            else:
                flat.append(name)
        return flat
    for pkg in re.finditer(r"<package\b([^>]*)>(.*?)</package>", text, re.S):
        ns = re.search(r'namespace\s*=\s*"([^"]*)"', pkg.group(1))
        default_ref = re.search(r'<default-interceptor-ref\s+name\s*=\s*"([^"]+)"', pkg.group(2))
        for a in re.finditer(r'<action\b([^>]*)>(.*?)(?:</action>)|<action\b([^>]*)/>', pkg.group(2), re.S):
            head = a.group(1) or a.group(3) or ""
            name = re.search(r'\bname\s*=\s*"([^"]*)"', head)
            if not name:
                continue
            refs = re.findall(r'<interceptor-ref\s+name\s*=\s*"([^"]+)"', a.group(2) or "") or ([default_ref.group(1)] if default_ref else [])
            refs = expand(refs)
            classes = [interceptors[r] for r in refs if r in interceptors]
            entry = _e("struts", "ANY", _join(ns.group(1) if ns else "", name.group(1)), rel, text, pkg.start(2) + a.start(),
                       note="a Struts action answers every verb; the default extension (.action) is not added", middleware=classes or None)
            if classes:
                entry["_interceptors"] = [fqns[r] for r in refs if r in fqns]
            out.append(entry)
    return out


def _vaadin(text: str, rel: str) -> list[dict]:
    out = []
    for m in re.finditer(r"((?:@\w+(?:\([^)]*\))?\s*)*)@Route(?:\(([^)]*)\))?\s*((?:@\w+(?:\([^)]*\))?\s*)*)(?:public\s+)?class\s+(\w+)", text):
        value = re.search(r"(?:value\s*=\s*)?\"([^\"]*)\"", m.group(2) or "")
        if not value and not re.search(r"\"", m.group(2) or ""):  # `@Route` alone: the path comes from the class name (`MainView` is the root)
            implicit = re.sub(r"View$", "", m.group(4))
            value = re.match(r"(.*)", "" if implicit in ("Main", "") else re.sub(r"(?<!^)([A-Z])", r"-\1", implicit).lower())
        annotations = m.group(1) + m.group(3)
        if "@AnonymousAllowed" in annotations:
            authz = _auth(False, "@AnonymousAllowed", "Vaadin access annotation")
        elif "@DenyAll" in annotations:
            authz = _auth(True, "@DenyAll", "Vaadin access annotation")
        elif re.search(r"@(?:PermitAll|RolesAllowed)\b", annotations):
            authz = _auth(True, re.search(r"@(?:PermitAll|RolesAllowed)\b", annotations).group(0), "Vaadin access annotation")
        else:
            authz = None
        out.append(_e("vaadin", "GET", "/" + (value.group(1) if value else ""), rel, text, m.start(), m.group(4), "a Vaadin view is a page, so only GET", auth=authz))
    return out


def armeria(text: str, rel: str) -> list[dict]:
    if "com.linecorp.armeria" not in text:
        return []
    out = []
    class_starts = [c.start() for c in re.finditer(r"^[ \t]*(?:(?:public|final|abstract|open|internal|data)\s+)*(?:class|object)\s+\w+", text, re.M)]

    def prefix_at(offset: int) -> str:
        """The @PathPrefix written above the class that holds this route: not the first one in the file."""
        holder = max((c for c in class_starts if c <= offset), default=None)
        if holder is None:
            found = list(re.finditer(r"@PathPrefix\(\s*\"([^\"]*)\"", text[:offset]))
            return found[-1].group(1) if found else ""
        before = max((c for c in class_starts if c < holder), default=0)
        found = list(re.finditer(r"@PathPrefix\(\s*\"([^\"]*)\"", text[before:holder]))
        return found[-1].group(1) if found else ""
    class_decorators = re.findall(r"@Decorator\(\s*(\w+)(?:\.class|::class)", text[: text.find("class ")] if "class " in text else "")
    for m in re.finditer(r"@(Get|Post|Put|Delete|Patch|Head|Options)\(\s*(?:value\s*=\s*)?\"([^\"]*)\"", text):
        signature_end = re.search(r"\b(?:public|fun|private|protected)\b", text[m.end():])
        below = text[m.end(): m.end() + signature_end.start()] if signature_end else ""
        deco = re.findall(r"@Decorator\(\s*(\w+)(?:\.class|::class)", _above(text, m.start()) + text[m.start(): text.find("\n", m.start())] + below)
        names = list(dict.fromkeys([*class_decorators, *deco]))
        out.append(_e("armeria", m.group(1).upper(), _join(prefix_at(m.start()), m.group(2)), rel, text, m.start(), middleware=names or None))
    for m in re.finditer(r"\.service\(\s*\"(/[^\"]*)\"", text):
        tail = text[m.end(): text.find(";", m.end()) if text.find(";", m.end()) != -1 else m.end() + 300]
        guarded = re.search(r"AuthService\.(?:newDecorator|builder)|\.decorate\(\s*(?:AuthService|\w*Auth\w*)", tail)
        out.append(_e("armeria", "ANY", m.group(1), rel, text, m.start(), note="an Armeria service answers every verb unless it is wrapped by a method decorator",
                      auth=_auth(True, guarded.group(0), "Armeria AuthService decorator") if guarded else None))
    return out


def restlet(text: str, rel: str) -> list[dict]:
    if "org.restlet" not in text:
        return []
    guarded = re.search(r"new\s+ChallengeAuthenticator\(|\bChallengeAuthenticator\b", text) and ".setNext(" in text and "setOptional(true)" not in text
    return [_e("restlet", "ANY", m.group(1), rel, text, m.start(), m.group(2), "a Restlet resource answers the verbs its annotated methods declare",
               auth=_auth(True, "ChallengeAuthenticator.setNext(router)", "Restlet guard wrapping the router") if guarded else None)
            for m in re.finditer(r"\.attach\(\s*\"(/[^\"]*)\"\s*,\s*(\w+)\.class", text)]


def grails(text: str, rel: str) -> list[dict]:
    p = PurePosixPath(rel)
    out = []
    if p.name == "UrlMappings.groovy" or p.name == "UrlMappings.java":
        for m in re.finditer(r"^[ \t]*(?:(get|post|put|delete|patch)[ \t]+)?\"(/[^\"]*)\"\s*\(([^)]*)\)", text, re.M):
            path = re.sub(r"\$(\w+)\??", r"{\1}", m.group(2))
            args = m.group(3)
            res = re.search(r"resources\s*:\s*['\"](\w+)['\"]", args)
            if res:
                base = path.rstrip("/") + "/" + res.group(1)
                for verb, sub in (("GET", ""), ("POST", ""), ("GET", "/{id}"), ("PUT", "/{id}"), ("PATCH", "/{id}"), ("DELETE", "/{id}")):
                    out.append(_e("grails", verb, base + sub, rel, text, m.start()))
                continue
            method = re.search(r"method\s*:\s*['\"](\w+)['\"]", args)
            out.append(_e("grails", (m.group(1) or (method.group(1) if method else "ANY")).upper(), path, rel, text, m.start(),
                          note=None if (m.group(1) or method) else "a Grails mapping answers every verb unless the action restricts it"))
        return out
    if "controllers" in p.parts and p.name.endswith("Controller.groovy"):
        name = p.name[: -len("Controller.groovy")]
        ctrl = name[:1].lower() + name[1:]
        cls = re.search(r"((?:@\w+(?:\([^)]*\))?\s*)*)class\s+\w+Controller", text)
        class_secured = re.search(r"@Secured\(([^)]*)\)", cls.group(1)) if cls else None
        allowed = re.search(r"allowedMethods\s*=\s*\[([^\]]*)\]", text)
        allowed_map = {m.group(1): m.group(2).upper() for m in re.finditer(r"(\w+)\s*:\s*['\"](\w+)['\"]", allowed.group(1))} if allowed else {}
        for m in re.finditer(r"((?:^[ \t]+@\w+(?:\([^)]*\))?[ \t]*\n)*)^[ \t]+(?:def|Object|void|static)\s+(\w+)\s*\([^)]*\)\s*\{", text, re.M):
            action = m.group(2)
            if action in ("if", "for", "while", "switch", "catch", "static", "beforeInterceptor", "afterInterceptor") or action.startswith("_"):
                continue
            secured = re.search(r"@Secured\(([^)]*)\)", m.group(1)) or class_secured
            if secured:
                expr = secured.group(1)
                authz = _auth(False if re.search(r"permitAll|IS_AUTHENTICATED_ANONYMOUSLY", expr) else True, f"@Secured({expr})", "Grails Spring Security annotation")
            else:
                authz = None
            out.append(_e("grails", allowed_map.get(action, "ANY"), _join(ctrl, "" if action == "index" else action), rel, text, m.start(2), action,
                          "a Grails controller action is reachable at /controller/action by default; UrlMappings can change that" + ("" if action in allowed_map else "; it answers every verb unless allowedMethods limits it"),
                          auth=authz))
    return out


def wicket(text: str, rel: str) -> list[dict]:
    if "org.apache.wicket" not in text and "WebApplication" not in text and "AuthorizeInstantiation" not in text:
        return []
    out = [_e("wicket", "GET", m.group(1), rel, text, m.start(), m.group(2), "a Wicket page is mounted at a path; it answers GET and its form posts")
           for m in re.finditer(r"\bmountPage\(\s*\"/?([^\"]*)\"\s*,\s*(\w+)\.class", text)]
    for m in re.finditer(r"getHomePage\(\s*\)\s*\{\s*return\s+(\w+)\.class", text):
        out.append(_e("wicket", "GET", "/", rel, text, m.start(), m.group(1), "the application's home page"))
    for m in re.finditer(r"@MountPath\(\s*(?:value\s*=\s*)?\"([^\"]*)\"\s*\)", text):
        guard = re.search(r"@AuthorizeInstantiation\(([^)]*)\)", text[max(0, m.start() - 200): m.start() + 200])
        out.append(_e("wicket", "GET", m.group(1), rel, text, m.start(), note="a Wicket page is mounted at a path; it answers GET and its form posts",
                      auth=_auth(True, guard.group(0), "Wicket authorization annotation") if guard else None))
    return out


def blade(text: str, rel: str) -> list[dict]:
    if "com.hellokaob.blade" not in text and "com.mingyuan.blade" not in text and "com.blade" not in text and "Blade.create()" not in text and "Blade.of()" not in text:
        return []
    return [_e("blade", m.group(1).upper(), m.group(2), rel, text, m.start())
            for m in re.finditer(r"\.(get|post|put|delete|patch)\(\s*\"(/[^\"]*)\"", text)]


def finatra(text: str, rel: str) -> list[dict]:
    if "com.twitter.finatra" not in text and "com.twitter.finagle" not in text:
        return []
    out = []
    for m in re.finditer(r"^[ \t]+((?:(?:filter\[\w+\]|filter\(\s*(?:new\s+)?\w+[^)]*\))\s*\.\s*)*)(get|post|put|delete|patch|head|options)\(\s*\"(/[^\"]*)\"", text, re.M):
        names = [a or b for a, b in re.findall(r"filter\[(\w+)\]|filter\(\s*(?:new\s+)?(\w+)", m.group(1))]
        out.append(_e("finatra", m.group(2).upper(), m.group(3), rel, text, m.start(), middleware=names or None))
    return out


_TAPIR_AUTH_ARG = r'(?=\s*(?:auth\.|[^)]{0,80}?(?i:bearer|basic|apikey|oauth2|authorization|x-api-key)))'


def tapir(text: str, rel: str) -> list[dict]:
    if "sttp.tapir" not in text:
        return []
    out = []
    secured_bases = {m.group(1) or m.group(2) for m in re.finditer(r"\b(?:val|def|lazy val)\s+(\w+)\s*(?::[^=\n]+)?=\s*(?:\w+\s*\.\s*)*endpoint\b[^\n]*?\.(?:securityIn\((?=\s*(?:auth\.|[^)]{0,80}?(?i:bearer|basic|apikey|oauth2|authorization|x-api-key)))|auth\b)|\b(?:val|def)\s+(\w+)\s*=\s*endpoint[\s\S]{0,200}?\.securityIn\((?=\s*(?:auth\.|[^)]{0,80}?(?i:bearer|basic|apikey|oauth2|authorization|x-api-key)))", text)}
    secured_bases |= {m.group(1) for m in re.finditer(r"\b(?:val|def)\s+(\w+)\s*=\s*endpoint(?:\s*\.[^\n]*)*\n?(?:\s*\.[^\n]*\n?)*?\s*\.securityIn\((?=\s*(?:auth\.|[^)]{0,80}?(?i:bearer|basic|apikey|oauth2|authorization|x-api-key)))", text)}
    for m in re.finditer(r"\b(endpoint|\w+)((?:\s*\.\s*\w+(?:\[[^\]]*\])?(?:\([^()]*(?:\([^()]*\)[^()]*)*\))?)+)", text):
        base, chain = m.group(1), m.group(2)
        if base != "endpoint" and base not in secured_bases and not re.search(r"\.(get|post|put|delete|patch)\b", chain) or not re.search(r"\.(get|post|put|delete|patch|head|options)\b(?!\()", chain):
            continue
        if base != "endpoint" and base not in secured_bases:
            continue
        verb = re.search(r"\.(get|post|put|delete|patch|head|options)\b(?!\()", chain)
        segs = []
        for part in re.finditer(r"\.in\(", chain):
            depth, k = 1, part.end()
            while k < len(chain) and depth:
                depth += (chain[k] == "(") - (chain[k] == ")")
                k += 1
            args = chain[part.end(): k - 1]
            pieces, level, cur = [], 0, ""
            for ch in args:  # split `"a" / "b" / path[Int]("id")` on the `/` operators outside brackets and quotes
                level += (ch in "([") - (ch in ")]")
                if ch == "/" and level == 0 and cur.count('"') % 2 == 0:
                    pieces.append(cur)
                    cur = ""
                else:
                    cur += ch
            pieces.append(cur)
            for piece in pieces:
                piece = piece.strip()
                literal = re.fullmatch(r'"([^"]*)"', piece)
                variable = re.match(r'path\[[^\]]*\]\(\s*"(\w+)"\s*\)', piece)
                if literal:
                    segs.extend(x for x in literal.group(1).split("/") if x)
                elif variable:
                    segs.append("{" + variable.group(1) + "}")
                elif piece.startswith("paths"):
                    segs.append("{path...}")
        secured = base in secured_bases or bool(re.search(r"\.securityIn\(" + _TAPIR_AUTH_ARG, chain))
        out.append(_e("tapir", verb.group(1).upper(), "/" + "/".join(segs), rel, text, m.start(), note=None if segs else "the endpoint has no path input",
                      auth=_auth(True, ".securityIn(...)", "Tapir security input") if secured else None))
    return out


def cask(text: str, rel: str) -> list[dict]:
    if "cask" not in text:
        return []
    out = []
    for m in re.finditer(r"((?:^[ \t]*@[^\n]*\n)*?)[ \t]*@cask\.(get|post|put|delete|patch)\(\s*\"([^\"]*)\"[^\n]*\n((?:[ \t]*@[^\n]*\n)*)", text, re.M):
        deco = re.findall(r"@(\w+)(?:\(|\s)", m.group(4))
        out.append(_e("cask", m.group(2).upper(), m.group(3), rel, text, m.start(2) - 6, middleware=[d for d in deco if d != "cask"] or None))
    for m in re.finditer(r"@cask\.route\(\s*\"([^\"]*)\"\s*,\s*methods\s*=\s*Seq\(([^)]*)\)", text):
        for verb in re.findall(r"\"(\w+)\"", m.group(2)):
            out.append(_e("cask", verb.upper(), m.group(1), rel, text, m.start()))
    return out


def zio_http(text: str, rel: str) -> list[dict]:
    if "zio.http" not in text:
        return []
    out = []
    guards = []  # (start, end) of a Routes(...) group followed by `@@ <auth aspect>`
    for m in re.finditer(r"@@\s*(?:HandlerAspect|Middleware)\.(basicAuth\w*|bearerAuth\w*|customAuth\w*)", text):
        before = text[: m.start()].rstrip()
        if before.endswith(")"):
            depth, i = 0, len(before) - 1
            while i >= 0:
                depth += (before[i] == ")") - (before[i] == "(")
                if depth == 0:
                    break
                i -= 1
            guards.append((i, len(before), m.group(0)))
        else:
            guards.append((text.rfind("\n", 0, m.start()) + 1, m.start(), m.group(0)))
    for m in re.finditer(r"\bMethod\.(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\s*/\s*([^\n]*?)\s*->", text):
        segs = []
        for tok in re.split(r"\s*/\s*", m.group(2)):
            lit = re.fullmatch(r"\"([^\"]*)\"", tok)
            dyn = re.fullmatch(r"(?:string|int|long|uuid|boolean|zio\.http\.\w+)\(\s*\"(\w+)\"\s*\)", tok)
            if lit:
                segs.append(lit.group(1))
            elif dyn:
                segs.append("{" + dyn.group(1) + "}")
            elif tok in ("trailing", "Root", ""):
                continue
            else:
                segs.append("{" + tok + "}")
        # a handler followed by `} @@ someAspect` where `someAspect` is defined in this file from an auth aspect
        route_starts = [x.start() for x in re.finditer(r"\bMethod\.(?:GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\s*/", text)]
        following = [x for x in route_starts if x > m.start()]
        segment = text[m.end(): following[0] if following else len(text)]
        named = re.search(r"\}\s*@@\s*(\w+)\s*[,)]", segment)
        if named and not any(g[0] <= m.start() < g[1] for g in guards):
            defined = re.search(r"(?:val|def)\s+" + re.escape(named.group(1)) + r"\b[^=]*=\s*[\s\S]{0,160}?(?:basicAuth|bearerAuth|customAuth)\w*", text)
            if defined or re.fullmatch(r"(?:basicAuth|bearerAuth|customAuth)\w*", named.group(1)):
                guards.append((m.start(), m.start() + len(segment) + (m.end() - m.start()), "@@ " + named.group(1)))
        guard = next((g for g in guards if g[0] <= m.start() < g[1]), None)
        line_end = text.find("\n", m.end())
        inline = re.search(r"@@\s*(?:HandlerAspect|Middleware)\.(?:basicAuth|bearerAuth|customAuth)\w*", text[m.end(): line_end if line_end != -1 else len(text)])
        out.append(_e("zio_http", m.group(1), "/" + "/".join(segs), rel, text, m.start(),
                      auth=_auth(True, (guard[2] if guard else inline.group(0)), "ZIO HTTP auth aspect") if guard or inline else None))
    return out


# ---- .NET --------------------------------------------------------------------------------------------------------------------------
def servicestack(text: str, rel: str) -> list[dict]:
    if "ServiceStack" not in text:
        return []
    out = []
    for m in re.finditer(r"((?:\[[^\]]+\]\s*)*)\[Route\(\s*\"([^\"]+)\"(?:\s*,\s*\"([^\"]*)\")?([^\]]*)\)\]((?:\s*\[[^\]]+\])*)\s*(?:public\s+)?(?:partial\s+)?class\s+(\w+)", text):
        verbs = m.group(3) or (re.search(r"Verbs\s*=\s*\"([^\"]*)\"", m.group(4)).group(1) if re.search(r"Verbs\s*=\s*\"([^\"]*)\"", m.group(4)) else "")
        path = re.sub(r"\{(\w+)\*\}", r"{\1}", m.group(2))
        attrs = m.group(1) + m.group(5)
        guard = re.search(r"\[(Authenticate|RequiredRole|RequiredPermission|RequiresAnyRole|RequiresAnyPermission|ValidateIsAuthenticated|ValidateIsAdmin|RequiredClaim)\b", attrs)
        authz = _auth(True, guard.group(0).lstrip("["), "ServiceStack request attribute") if guard else None
        for verb in (re.split(r"[,\s]+", verbs.strip()) if verbs.strip() else ["ANY"]):
            out.append(_e("servicestack", verb.upper(), path, rel, text, m.start(), m.group(6), auth=authz))
    # a route written on a service class method also appears as a bare [Route] with no class right after
    seen = {(e["method"], e["path"]) for e in out}
    for m in re.finditer(r"\[Route\(\s*\"([^\"]+)\"(?:\s*,\s*\"([^\"]*)\")?([^\]]*)\)\]", text):
        named = re.search(r"Verbs\s*=\s*\"([^\"]*)\"", m.group(3))
        verbs = m.group(2) or (named.group(1) if named else "")
        for verb in (re.split(r"[,\s]+", verbs.strip()) if verbs.strip() else ["ANY"]):
            if (verb.upper(), m.group(1)) not in seen:
                out.append(_e("servicestack", verb.upper(), m.group(1), rel, text, m.start()))
                seen.add((verb.upper(), m.group(1)))
    return out


def _fs_bracket_end(text: str, start: int) -> int:
    depth = 0
    for k in range(start, len(text)):
        depth += (text[k] == "[") - (text[k] == "]")
        if depth == 0:
            return k
    return len(text)


def fsharp_web(text: str, rel: str) -> list[dict]:
    if not rel.endswith(".fs"):
        return []
    out = []
    giraffe = "Giraffe" in text
    saturn = "Saturn" in text
    suave = "Suave" in text and not giraffe
    auth_fn = re.compile(r"\b(requiresAuthentication|requiresRole|requiresRoleOf|requiresAuthPolicy|authorize|authenticated|Authentication\.authenticate|loggedOn|requiresLogin|mustBeLoggedIn)\b")
    if giraffe or suave:
        fw = "giraffe" if giraffe else "suave"
        verbs = r"GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS"
        spans: list[tuple[int, int, str, str]] = []  # start, end, kind, value
        for m in re.finditer(r"\b(" + verbs + r")\s*>=>\s*(?:choose\s*)?\[", text):
            spans.append((m.end() - 1, _fs_bracket_end(text, m.end() - 1), "verb", m.group(1)))
        for m in re.finditer(r"\bsubRoute(?:Ci)?\s+\"([^\"]*)\"\s*(?:>=>)?\s*\(?\s*choose\s*\[", text):
            spans.append((m.end() - 1, _fs_bracket_end(text, m.end() - 1), "prefix", m.group(1)))
        for m in auth_fn.finditer(text):  # `requiresAuthentication challenge >=> choose [ ... ]` guards the list that follows it
            tail = text[m.end(): m.end() + 300]
            opening = re.match(r"\s*(?:\((?:[^()]|\([^()]*\))*\)|[A-Za-z_][\w.]*)?\s*>=>\s*(?:choose\s*)?\[|\s*\[", tail)
            if opening:
                start = m.end() + opening.end() - 1
                spans.append((start, _fs_bracket_end(text, start), "auth", m.group(1)))
        for m in re.finditer(r"\b(route|routeCi|routef|path|pathScan|pathStarts|routeStartsWith)\s+\"([^\"]*)\"", text):
            pos = m.start()
            line_start = text.rfind("\n", 0, pos) + 1
            line_end = text.find("\n", pos)
            line_end = len(text) if line_end == -1 else line_end
            before, after = text[line_start:pos], text[m.end():line_end]
            verb = None
            near = re.search(r"\b(" + verbs + r")\s*>=>\s*$", before) or re.match(r"\s*>=>\s*(" + verbs + r")\b", after)
            if near:
                verb = near.group(1)
            inside = [sp for sp in spans if sp[0] < pos < sp[1]]
            if verb is None:
                blocks = [sp for sp in inside if sp[2] == "verb"]
                verb = blocks[-1][3] if blocks else "ANY"
            prefix = "".join(sp[3].rstrip("/") for sp in sorted(inside) if sp[2] == "prefix")
            path = prefix + re.sub(r"%[sdiucbOxXfFeEgG]|%\w", "{}", m.group(2))
            if m.group(1).endswith(("StartsWith", "Starts")):
                path += "/*"
            guard = next((sp[3] for sp in inside if sp[2] == "auth"), None) or (auth_fn.search(before) or auth_fn.search(after))
            guard_name = guard if isinstance(guard, str) else (guard.group(1) if guard else None)
            out.append(_e(fw, verb, path, rel, text, pos, note=None if verb != "ANY" else "no verb filter on this route; it answers every verb",
                          auth=_auth(True, guard_name, "F# web combinator") if guard_name else None))
    if saturn:
        router_starts = [r.start() for r in re.finditer(r"\brouter\s*\{", text)]
        guard_re = re.compile(r"\bpipe_through\s+\w*(?:auth|protected|secure)\w*|\brequiresAuthentication\b|\bplug\s+\w*[Aa]uth\w*")
        for m in re.finditer(r"^[ \t]+(get|post|put|delete|patch)f?\s+\"(/[^\"]*)\"", text, re.M):
            begin = max((x for x in router_starts if x <= m.start()), default=None)
            end = min((x for x in router_starts if x > m.start()), default=len(text))
            # Only the router block holding this route counts; a protected pipeline elsewhere in the file does not guard it.
            guarded = guard_re.search(text[begin:end]) if begin is not None else guard_re.search(text)
            out.append(_e("saturn", m.group(1).upper(), re.sub(r"%[sdiucbOxXfFeEgG]", "{}", m.group(2)), rel, text, m.start(),
                          unresolved="forward" in text, note="a forward in this router adds a prefix elsewhere" if "forward" in text else None,
                          auth=_auth(True, guarded.group(0), "Saturn pipeline") if guarded else None))
    return out


# ---- Go ----------------------------------------------------------------------------------------------------------------------------
def goa(text: str, rel: str) -> list[dict]:
    if "goa.design" not in text:
        return []
    out = []
    service_starts = [m.start() for m in re.finditer(r"\bService\(", text)] or [0]

    def service_head(offset: int) -> str:
        """The part of the service holding this method that comes before its first Method(): its Path and Security."""
        begin = max((x for x in service_starts if x <= offset), default=service_starts[0])
        first = text.find("Method(", begin)
        return text[begin: first if first != -1 else len(text)]
    starts = [m.start() for m in re.finditer(r"\bMethod\(", text)] + [len(text)]
    for i in range(len(starts) - 1):
        # A method ends where the next method or the next service begins: a later service's Security() is not this method's.
        block_end = min([starts[i + 1], *(x for x in service_starts if x > starts[i])])
        block = text[starts[i]: block_end]
        head = service_head(starts[i])
        prefix = re.findall(r"\bPath\(\s*\"([^\"]*)\"\s*\)", head)
        service_secured = bool(re.search(r"\bSecurity\(", head)) and not re.search(r"\bNoSecurity\(", head)
        method_secured = re.search(r"\bSecurity\(", block)
        none_sec = re.search(r"\bNoSecurity\(", block)
        secured = False if none_sec else True if (method_secured or service_secured) else None
        for m in re.finditer(r"\b(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\(\s*\"([^\"]*)\"\s*\)", block):
            path = re.sub(r"\{(\w+):[^}]*\}", r"{\1}", m.group(2))
            out.append(_e("goa", m.group(1), _join(prefix[0] if prefix else "", path), rel, text, starts[i] + m.start(),
                          auth=_auth(secured, "NoSecurity()" if none_sec else "Security(...)", "Goa design Security") if secured is not None else None))
    return out


def fuego(text: str, rel: str) -> list[dict]:
    if "go-fuego/fuego" not in text:
        return []
    groups = {m.group(1): m.group(2) for m in re.finditer(r"(\w+)\s*:?=\s*fuego\.Group\(\s*\w+\s*,\s*\"([^\"]*)\"", text)}
    out = []
    for m in re.finditer(r"\bfuego\.(Get|Post|Put|Delete|Patch|Options|Head|All)\(\s*(\w+)\s*,\s*\"([^\"]*)\"", text):
        path = _join(groups.get(m.group(2), ""), m.group(3))
        stmt_end = text.find("\n\n", m.end())
        stmt = text[m.end(): stmt_end if stmt_end != -1 else m.end() + 400]
        stmt = stmt[: stmt.find("\n\t", 1)] if "\n\t" in stmt[1:] and stmt.count("(") <= stmt.count(")") else stmt
        sec = re.search(r"option\.Security\(|option\.Middleware\(\s*\w*[Aa]uth\w*", stmt)
        out.append(_e("fuego", "ANY" if m.group(1) == "All" else m.group(1).upper(), re.sub(r"\{(\w+)\.\.\.\}", r"{\1}", path), rel, text, m.start(),
                      auth=_auth(True, sec.group(0), "Fuego route option") if sec else None))
    return out


def huma(text: str, rel: str) -> list[dict]:
    if "danielgtaylor/huma" not in text:
        return []
    out = []
    for m in re.finditer(r"\bhuma\.(Get|Post|Put|Delete|Patch|Head|Options)\(\s*\w+\s*,\s*\"([^\"]*)\"", text):
        out.append(_e("huma", m.group(1).upper(), m.group(2), rel, text, m.start()))
    for m in re.finditer(r"huma\.Operation\{", text):
        end = _block_end(text, m.end() - 1)
        body = text[m.end(): end]
        verb = re.search(r"Method\s*:\s*(?:http\.Method(\w+)|\"(\w+)\")", body)
        path = re.search(r"Path\s*:\s*\"([^\"]*)\"", body)
        if verb and path:
            sec = re.search(r"Security\s*:\s*\[\]map\[string\]\[\]string\{([^}]*(?:\{[^}]*\}[^}]*)*)\}", body)
            authz = _auth(bool(sec.group(1).strip()), "Operation.Security", "Huma operation security") if sec else None
            out.append(_e("huma", (verb.group(1) or verb.group(2)).upper(), path.group(1), rel, text, m.start(), auth=authz))
    return out


def proto_http(text: str, rel: str) -> list[dict]:
    if "google.api.http" not in text:
        return []
    out = []
    for m in re.finditer(r"option\s*\(\s*google\.api\.http\s*\)\s*=\s*\{", text):
        depth, i = 0, m.end() - 1
        while i < len(text):
            depth += (text[i] == "{") - (text[i] == "}")
            if depth == 0:
                break
            i += 1
        block = text[m.end(): i]
        for v in re.finditer(r"\b(get|post|put|delete|patch)\s*:\s*\"([^\"]+)\"", block):
            out.append(_e("grpc_gateway", v.group(1).upper(), re.sub(r"\{(\w+)=[^}]*\}", r"{\1}", v.group(2)), rel, text, m.start(),
                          note="an HTTP binding of a gRPC method (grpc-gateway / Kratos)"))
    return out


# ---- Rust --------------------------------------------------------------------------------------------------------------------------
def _rust_guard_names(text: str, name: str) -> str:
    """The body of `fn name` or `let name = middleware! {..}` in this file, for the resolver to classify."""
    m = re.search(r"\bfn\s+" + re.escape(name) + r"\b[^{]*\{", text) or re.search(r"\b(?:let|static|const)\s+" + re.escape(name) + r"\b[^=]*=\s*middleware!\s*\{", text)
    return text[m.end(): m.end() + 1200] if m else ""


def rust_verbs(text: str, rel: str) -> list[dict]:
    fw = "nickel" if "nickel" in text else "thruster" if "thruster" in text else None
    if not fw:
        return []
    out = []
    guards: list[tuple[str, int, str]] = []   # (receiver, offset, middleware) for Nickel `x.utilize(auth)` before the routes it covers
    mounts: list[tuple[str, int, str]] = []   # (server, offset, router) for `server.utilize(router)`
    if fw == "nickel":
        for u in re.finditer(r"\b(\w+)\.utilize\(\s*(?:middleware!\s*\{|(\w+))", text):
            if u.group(2):
                if re.search(r"\blet\s+(?:mut\s+)?" + re.escape(u.group(2)) + r"\s*(?::[^=]+)?=\s*(?:nickel::)?Nickel::router\(\)", text):
                    mounts.append((u.group(1), u.start(), u.group(2)))
                    continue
                body = _rust_guard_names(text, u.group(2))
                if body and (classify_body(u.group(2), body) or re.search(r"\.redirect\(\s*\"/?(?:login|signin|sign-in|auth)(?![\w])", body)):
                    guards.append((u.group(1), u.start(), u.group(2)))
            else:
                body = text[u.end(): u.end() + 800]
                if classify_body("inline", body):
                    guards.append((u.group(1), u.start(), "inline middleware"))
    for m in re.finditer(r"\b(\w+)\.(get|post|put|delete|patch|options)\(\s*\"(/[^\"]*)\"\s*,\s*(?:middleware!|async_middleware!|\w)", text):
        names = []
        mw = re.search(r"async_middleware!\(\s*\w+\s*,\s*\[([^\]]*)\]", text[m.start(): m.start() + 400])
        if mw:
            names = [n.strip() for n in mw.group(1).split(",") if n.strip() and not n.strip().startswith("_")]
        authz = None
        if fw == "nickel":
            hit = next((g for g in guards if g[0] == m.group(1) and g[1] < m.start()), None)
            if not hit:
                hit = next((g for mount in mounts if mount[2] == m.group(1) for g in guards if g[0] == mount[0] and g[1] < mount[1]), None)
            if hit:
                authz = _auth(True, hit[2], "Nickel middleware registered before this route rejects unauthenticated requests")
        out.append(_e(fw, m.group(2).upper(), m.group(3), rel, text, m.start(), middleware=names or None, auth=authz))
    return out


def rouille(text: str, rel: str) -> list[dict]:
    if "rouille" not in text:
        return []
    out = []
    arms = list(re.finditer(r"\(\s*(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\s*\)\s*\(\s*([^)]*?)\s*\)\s*=>", text))
    for i, m in enumerate(arms):
        arm = text[m.end(): arms[i + 1].start() if i + 1 < len(arms) else m.end() + 1500]
        gated = re.search(r"basic_http_auth_login_required|input::basic_http_auth|Response::empty_401|status_code\s*:\s*401|Authorization|bearer", arm, re.I)
        path = re.sub(r"\{(\w+)\s*:[^}]*\}", r"{\1}", m.group(2)).replace(" ", "")
        out.append(_e("rouille", m.group(1), path or "/", rel, text, m.start(),
                      auth=_auth(True, gated.group(0), "Rouille handler rejects missing credentials") if gated and re.search(r"401|login_required|empty_401", arm) else None))
    return out


# ---- Ruby --------------------------------------------------------------------------------------------------------------------------
def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


_RUBY_AUTH_CALL = re.compile(r"\b(?:rodauth\.)?(?:require_authentication|require_login|require_account|require_two_factor_authenticated|authenticate!|login_required|require_user|authorize!)\b|\bhalt\(?\s*401|response\.status\s*=\s*401|\bhalt\(?\s*403|res\.status\s*=\s*401")
_RUBY_PUBLIC_CALL = re.compile(r"\b(?:skip_before_action|allow_anonymous|public_access)\b")


def _ruby_guard(lines: list[str], blocks: list[tuple[int, int, int]], line_no: int) -> str | None:
    """An authentication call made, before `line_no`, directly inside a block that encloses it (not inside an earlier closed block)."""
    enclosing = [b for b in blocks if b[0] < line_no <= b[1]]
    for start, end, _ in sorted(enclosing, key=lambda b: b[0]):
        closed = [b for b in blocks if b[0] > start and b[1] < line_no and b[1] <= end]
        inner = [b for b in closed if not any(c is not b and c[0] < b[0] and b[1] < c[1] for c in closed)]
        for n in range(start + 1, line_no):
            if any(b[0] <= n <= b[1] for b in inner):
                continue
            m = _RUBY_AUTH_CALL.search(re.sub(r"#.*$", "", lines[n]))
            if m:
                return m.group(0)
    return None


def _brace_block_end(lines: list[str], start: int) -> int:
    """The line where a `{ ... }` block opened at the end of `lines[start]` closes (the start line when it never does)."""
    depth = 0
    for n in range(start, len(lines)):
        code = re.sub(r"\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'", '""', lines[n])
        code = re.sub(r"#.*$", "", code)
        depth += code.count("{") - code.count("}")
        if depth <= 0:
            return n
    return start


def roda(text: str, rel: str) -> list[dict]:
    if "Roda" not in text:
        return []
    out = []
    lines = text.split("\n")
    blocks = _ruby_blocks(text)
    by_start = {b[0]: b for b in blocks}
    offsets = [0]
    for raw in lines:
        offsets.append(offsets[-1] + len(raw) + 1)
    frames: list[tuple[int, int, list[str]]] = []  # (start line, end line, segments)
    for n, raw in enumerate(lines):
        m = re.match(r"\s*(?:r|request)\.(on|is|get|post|put|delete|patch|root)\b\s*(.*)", raw)
        if not m:
            continue
        frames = [f for f in frames if f[0] < n <= f[1]]
        call, rest = m.group(1), re.sub(r"\s+do\b.*$|\s*\{.*$", "", m.group(2))
        segs = []
        for tok in [t.strip() for t in rest.split(",") if t.strip()]:
            lit = re.fullmatch(r"['\"]([^'\"]*)['\"]", tok)
            if lit:
                segs.append(lit.group(1))
            elif tok in ("Integer", "String", "Numeric") or tok.startswith(":") or re.fullmatch(r"[A-Z]\w+", tok):
                segs.append("{param}")
        prefix = [x for f in frames for x in f[2]]
        block = by_start.get(n)
        if call in ("on", "is"):
            end = block[1] if block else n
            if not block and re.search(r"\{\s*(?:\|[^|]*\|)?\s*$", raw):
                end = _brace_block_end(lines, n)   # `r.on "admin" {` ... `}` is a block too
            frames.append((n, end, segs))
            continue
        guard = _ruby_guard(lines, blocks, n)
        authz = _auth(True, guard, "Roda authentication call before the route") if guard else None
        path_segs = prefix if (call == "root" or rest.strip() in ("", "true")) else prefix + segs
        out.append(_e("roda", "GET" if call == "root" else call.upper(), "/" + "/".join(path_segs), rel, text, offsets[n], auth=authz,
                      note="Roda routes are a tree; the path is read from the nested blocks"))
    return out


def padrino(text: str, rel: str) -> list[dict]:
    if "controllers" not in text and "controller " not in text:
        return []
    out = []
    for blk in re.finditer(r"^([ \t]*)(?:[\w:]+)?\.?controllers?\s+(?::(\w+)|['\"]([^'\"]*)['\"])?[^\n]*\bdo\b(.*?)^\1end\b", text, re.S | re.M):
        name = blk.group(2) or (blk.group(3) or "").strip("/")
        base = "/" + name if name else ""
        body = blk.group(4)
        filters = []  # (only set | None, except set, guarded)
        for f in re.finditer(r"^[ \t]+before\b([^\n]*?)\bdo\b(.*?)^[ \t]+end\b", body, re.S | re.M):
            if _RUBY_AUTH_CALL.search(f.group(2)) or re.search(r"redirect\s+['\"]?/?login|redirect\s+url\(\s*:session|halt\s+401", f.group(2)):
                only = re.search(r":only\s*=>\s*\[([^\]]*)\]|only:\s*\[([^\]]*)\]", f.group(1))
                exc = re.search(r":except\s*=>\s*\[([^\]]*)\]|except:\s*\[([^\]]*)\]", f.group(1))
                filters.append((set(re.findall(r":(\w+)", (only.group(1) or only.group(2)))) if only else None,
                                set(re.findall(r":(\w+)", (exc.group(1) or exc.group(2)))) if exc else set()))
        for m in re.finditer(r"^[ \t]+(get|post|put|delete|patch|head|options)\s+(?::(\w+)|['\"]([^'\"]*)['\"])([^\n]*?)\bdo\b", body, re.M):
            args = m.group(4)
            mapped = re.search(r":map\s*=>\s*['\"]([^'\"]+)['\"]|map:\s*['\"]([^'\"]+)['\"]", args)
            with_match = re.search(r":with\s*=>\s*(\[[^\]]*\]|:\w+)|\bwith:\s*(\[[^\]]*\]|:\w+)", args)
            with_ = re.findall(r":(\w+)", with_match.group(1) or with_match.group(2) or "") if with_match else []
            if mapped:
                path = mapped.group(1) or mapped.group(2)
            elif m.group(2):
                path = base + ("" if m.group(2) == "index" else "/" + m.group(2))
            else:
                path = base + "/" + m.group(3).lstrip("/")
            for w in with_:
                path += "/{" + w + "}"
            action = m.group(2)
            guarded = any((only is None or action in only) and action not in exc for only, exc in filters) if filters else False
            out.append(_e("padrino", m.group(1).upper(), path or "/", rel, text, blk.start(4) + m.start(),
                          auth=_auth(True, "before filter that requires login", "Padrino before filter") if guarded else None))
    return out


def cuba(text: str, rel: str) -> list[dict]:
    if "Cuba" not in text:
        return []
    lines = text.split("\n")
    blocks = _ruby_blocks(text)
    by_start = {b[0]: b for b in blocks}
    offsets = [0]
    for raw in lines:
        offsets.append(offsets[-1] + len(raw) + 1)
    nodes = []  # (line, end, kind, value)
    for n, raw in enumerate(lines):
        m = re.match(r"\s*on\s+(.*?)\s+do\b", raw)
        if not m or n not in by_start:
            continue
        arg = m.group(1)
        if arg in ("get", "post", "put", "delete", "patch"):
            kind, value = "verb", arg.upper()
        elif arg == "root":
            kind, value = "root", ""
        elif re.fullmatch(r"['\"]([^'\"]*)['\"]", arg):
            kind, value = "seg", arg.strip("'\"")
        elif re.fullmatch(r":\w+|param\(.*\)|\w+", arg):
            kind, value = "seg", "{" + (re.sub(r"\W", "", arg.split("(")[-1]) if arg.startswith(("param", ":")) else "param") + "}"
        else:
            continue
        nodes.append((n, by_start[n][1], kind, value))
    out = []
    for n, end, kind, value in nodes:
        chain = [x for x in nodes if x[0] <= n and n <= x[1]]
        children = [x for x in nodes if x[0] > n and x[1] <= end]
        if children and any(c[2] in ("seg", "root") for c in children) and kind == "seg":
            continue
        if kind == "verb" and any(c[2] in ("seg", "root") for c in children):
            continue
        segs = [x[3] for x in chain if x[2] == "seg"]
        verbs = [x[3] for x in chain if x[2] == "verb"]
        if not segs and not any(x[2] == "root" for x in chain):
            continue
        guard = _ruby_guard(lines, blocks, n)
        out.append(_e("cuba", verbs[-1] if verbs else "ANY", "/" + "/".join(segs), rel, text, offsets[n],
                      note="Cuba routes are nested `on` blocks; the path is read from the nesting",
                      auth=_auth(True, guard, "Cuba authentication call before the route") if guard else None))
    return out


# ---- PHP ---------------------------------------------------------------------------------------------------------------------------
def fuelphp(text: str, rel: str) -> list[dict]:
    m = re.search(r"class\s+Controller_(\w+)\s+extends\s+(\w+)", text)
    if not m or "action_" not in text and "Controller_Rest" not in text and "Controller_Hybrid" not in text:
        return []
    path = "/".join(part.lower() for part in m.group(1).split("_"))
    out = []
    rest = m.group(2) in ("Controller_Rest", "Controller_Hybrid") or "_Rest" in m.group(2)
    before = re.search(r"function\s+before\s*\([^)]*\)\s*\{", text)
    guarded = False
    if before:
        body = text[before.end(): _block_end(text, before.start())]
        guarded = bool(re.search(r"Auth::check\(\)|Auth::instance\(\)->check\(\)", body) and re.search(r"Response::redirect|HttpForbiddenException|HttpNotFoundException|403|401|logged_in", body))
    for f in re.finditer(r"public\s+function\s+(action|get|post|put|delete|patch)_(\w+)\s*\(", text):
        kind, name = f.group(1), f.group(2)
        authz = _auth(True, "before() requires Auth::check()", "FuelPHP before filter") if guarded else None
        if kind == "action":
            out.append(_e("fuelphp", "ANY", _join(path, "" if name == "index" else name), rel, text, f.start(), name,
                          "a FuelPHP action answers every verb; /controller/action is the default routing", auth=authz))
        elif rest:
            out.append(_e("fuelphp", kind.upper(), _join(path, "" if name == "index" else name), rel, text, f.start(), name, auth=authz))
    return out


_LAMINAS_STRUCTURAL = {"options", "defaults", "constraints", "child_routes", "routes", "router", "may_terminate", "route_plugins"}


def laminas_config(text: str, rel: str) -> list[dict]:
    """Laminas/Zend MVC route config. Child routes are walked with their parents so the path is the full path and `route_name` is the
    `parent/child` name that the access guards (BjyAuthorize, Lmc/ZfcRbac) are keyed by."""
    if "'routes'" not in text or not re.search(r"Literal|Segment|Regex|Hostname|Zend|Laminas|Method::class", text):
        return []
    start = text.find("'routes'")
    stack: list[dict] = []
    frames: list[dict] = []
    for tok in re.finditer(r"(?:'([^']+)'\s*=>\s*)?(\[|\barray\s*\()|'(?:[^'\\]|\\.)*'|\]|\)", text[start:]):
        pos = start + tok.start()
        whole = tok.group(0)
        if whole.startswith("'") and tok.group(2) is None:
            continue  # a plain string such as '/edit[/:id]' — its brackets are not array brackets
        if whole in ("]", ")"):
            if stack and stack[-1]["close"] == whole:
                frame = stack.pop()
                frame["end"] = pos
            continue
        frame = {"key": tok.group(1), "start": pos, "end": len(text), "close": "]" if tok.group(2) == "[" else ")",
                 "in_routes": any(f["key"] == "routes" for f in stack),
                 "parent": next((f for f in reversed(stack) if f["key"] not in _LAMINAS_STRUCTURAL and f["key"]), None)}
        stack.append(frame)
        frames.append(frame)
    out = []
    for frame in frames:
        body_end = frame["end"]
        child = text.find("'child_routes'", frame["start"], body_end)
        own = text[frame["start"]: child if child != -1 else body_end]
        route = re.search(r"'route'\s*=>\s*'(/[^']*|[^']*)'", own)
        if not route or not frame["key"] or frame["key"] in _LAMINAS_STRUCTURAL or not frame["in_routes"]:
            continue
        chain, f = [], frame
        while f:
            chain.append(f)
            f = f["parent"]
        chain.reverse()
        path, names = "", []
        for f in chain:
            f_text = text[f["start"]: (text.find("'child_routes'", f["start"], f["end"]) if text.find("'child_routes'", f["start"], f["end"]) != -1 else f["end"])]
            r = re.search(r"'route'\s*=>\s*'([^']*)'", f_text)
            path += r.group(1) if r else ""
            names.append(f["key"])
        path = re.sub(r"\[:(\w+)", r"{\1}", path)  # the stray `]` is removed below   # `[:controller[/:action]]` — an optional segment with no slash before the name
        path = re.sub(r"/:(\w+)", r"/{\1}", path)
        if "(" not in path and "\\" not in path:  # `/app[/:controller[/:action]]`: the brackets only mark optional segments
            path = path.replace("[", "").replace("]", "")
        verb = re.search(r"'verb'\s*=>\s*'([^']+)'", own)
        if verb is None and child != -1:
            # `'child_routes' => ['m' => ['type' => Method::class, 'options' => ['verb' => 'get']]]` limits the parent to that verb.
            method_child = re.search(r"'type'\s*=>\s*(?:Method::class|'(?:Laminas\\\\Router\\\\Http\\\\)?Method')[^\]]*?'verb'\s*=>\s*'([^']+)'", text[child:body_end])
            verb = method_child
        verbs = [v.strip().upper() for v in verb.group(1).split(",")] if verb else ["ANY"]
        for v in verbs:
            entry = _e("laminas", v, path or "/", rel, text, frame["start"], note=None if verb else "a Zend/Laminas route answers every verb unless a Method child route limits it")
            entry["route_name"] = "/".join(names)
            out.append(entry)
    return out


def spiral(text: str, rel: str) -> list[dict]:
    if "Spiral\\" not in text:
        return []
    out = []
    class_guard = re.search(r"#\[\s*(?:Guarded|GuardNamespace)\b[^\]]*\]\s*(?:#\[[^\]]*\]\s*)*(?:final\s+)?class\b", text)
    for m in re.finditer(r"((?:#\[[^\]]*\]\s*)*)#\[\s*Route\(([^\]]*?)\)\s*\]((?:\s*#\[[^\]]*\])*)", text, re.S):
        args = m.group(2)
        path = re.search(r"(?:route\s*:\s*)?['\"](/?[^'\"]*)['\"]", args)
        if not path:
            continue
        methods = re.search(r"methods\s*:\s*(\[[^\]]*\]|['\"][^'\"]*['\"])", args)
        verbs = [v.upper() for v in re.findall(r"[A-Za-z]+", methods.group(1))] if methods else ["ANY"]
        attrs = m.group(1) + m.group(3)
        guarded = re.search(r"#\[\s*Guarded\b", attrs) or class_guard
        for verb in verbs:
            out.append(_e("spiral", verb, re.sub(r"<(\w+)(?::[^>]*)?>", r"{\1}", path.group(1)), rel, text, m.start(),
                          auth=_auth(True, "#[Guarded]", "Spiral Guarded attribute") if guarded else None))
    return out


def _php_security(args: str) -> str | None:
    m = re.search(r'\bsecurity\s*:\s*(?:"([^"]*)"|\'([^\']*)\')', args)
    return (m.group(1) or m.group(2)) if m else None


def api_platform(text: str, rel: str) -> list[dict]:
    if "ApiPlatform\\" not in text:
        return []
    out = []
    res = re.search(r"#\[ApiResource\(([^\]]*)\)\]", text, re.S)
    resource_security = _php_security(re.sub(r"operations\s*:\s*\[.*\]", "", res.group(1), flags=re.S)) if res else None

    def verdict(expr: str | None):
        if expr is None:
            return None
        if "PUBLIC_ACCESS" in expr:
            return _auth(False, expr, "API Platform security expression")
        return _auth(True, expr, "API Platform security expression") if re.search(r"is_granted|ROLE_|IS_AUTHENTICATED|user", expr) else None

    for m in re.finditer(r"new\s+(Get|GetCollection|Post|Put|Patch|Delete)\s*\(", text):
        depth, k = 1, m.end()
        while k < len(text) and depth:
            depth += (text[k] == "(") - (text[k] == ")")
            k += 1
        args = text[m.end(): k - 1]
        uri = re.search(r"uriTemplate\s*:\s*'([^']+)'", args)
        sec = _php_security(args)
        if uri:
            out.append(_e("api_platform", {"GetCollection": "GET"}.get(m.group(1), m.group(1).upper()), re.sub(r"\.\{_format\}", "", uri.group(1)), rel, text, m.start(),
                          auth=verdict(sec if sec else resource_security)))
    if not out and res:
        cls = re.search(r"\bclass\s+(\w+)", text)
        if cls:
            base = "/" + re.sub(r"(?<!^)(?=[A-Z])", "_", cls.group(1)).lower() + "s"
            for verb, sub in (("GET", ""), ("POST", ""), ("GET", "/{id}"), ("PUT", "/{id}"), ("PATCH", "/{id}"), ("DELETE", "/{id}")):
                out.append(_e("api_platform", verb, base + sub, rel, text, 0, unresolved=True,
                              note="the default API Platform operations of this resource; the real path depends on its pluralisation and route prefix",
                              auth=verdict(resource_security)))
    return out


def yii_actions(text: str, rel: str) -> list[dict]:
    p = PurePosixPath(rel)
    if "controllers" not in p.parts or not p.name.endswith("Controller.php") or not re.search(r"extends\s+\\?(?:yii\\\w+\\)?\w*Controller", text) or "yii" not in text.lower():
        return []
    ctrl = re.sub(r"(?<!^)(?=[A-Z])", "-", p.name[: -len("Controller.php")]).lower()
    # behaviors(): AccessControl rules (`'roles' => ['@']` = logged in, `'?'` = guests) and VerbFilter limit actions
    access = []
    for allow in re.finditer(r"'allow'\s*=>\s*(true|false)", text):
        depth, i = 0, allow.start()
        while i > 0:  # the `[` that opens the rule array holding this 'allow'
            i -= 1
            depth += (text[i] == "]") - (text[i] == "[")
            if depth < 0:
                break
        depth, j = 0, i
        while j < len(text):
            depth += (text[j] == "[") - (text[j] == "]")
            if depth == 0:
                break
            j += 1
        rule = text[i: j + 1]
        roles = re.search(r"'roles'\s*=>\s*\[([^\]]*)\]", rule)
        actions = re.search(r"'actions'\s*=>\s*\[([^\]]*)\]", rule)
        if roles and allow.group(1) == "true":
            access.append((set(re.findall(r"'([\w-]+)'", actions.group(1))) if actions else None, "@" in roles.group(1) and "?" not in roles.group(1), "?" in roles.group(1)))
    verbs = {}
    vf = re.search(r"VerbFilter::class[\s\S]*?'actions'\s*=>\s*\[([\s\S]*?)\]\s*,?\s*\]", text)
    if vf:
        for v in re.finditer(r"'([\w-]+)'\s*=>\s*\[([^\]]*)\]", vf.group(1)):
            verbs[v.group(1)] = [x.upper() for x in re.findall(r"'(\w+)'", v.group(2))]
    out = []
    for m in re.finditer(r"public\s+function\s+action([A-Z]\w*)\s*\(", text):
        action = re.sub(r"(?<!^)(?=[A-Z])", "-", m.group(1)).lower()
        authz = None
        for actions, needs_login, guests in access:
            if actions is None or action in actions:
                authz = _auth(False, "AccessControl roles ['?']", "Yii2 AccessControl rule") if guests else _auth(True, "AccessControl roles ['@']", "Yii2 AccessControl rule") if needs_login else None
                break
        for verb in verbs.get(action, ["ANY"]):
            out.append(_e("yii2", verb, _join(ctrl, action), rel, text, m.start(), m.group(1),
                          "the default Yii route `controller/action`; a urlManager rule can change it" + ("" if verb != "ANY" else " and the verb is decided in the action"), auth=authz))
    return out


# ---- Dart / Swift ------------------------------------------------------------------------------------------------------------------
def dart_frog(text: str, rel: str) -> list[dict]:
    p = PurePosixPath(rel)
    if "routes" not in p.parts or p.suffix != ".dart" or p.stem.startswith("_") or "onRequest" not in text:
        return []
    root = p.parts.index("routes")
    segs = _fs_segments(list(p.parts[root + 1:-1]) + ([] if p.stem == "index" else [p.stem]))
    path = "/" + "/".join(segs)
    # a handler that switches on the request method answers exactly the verbs it names
    cases = list(dict.fromkeys(re.findall(r"HttpMethod\.(get|post|put|delete|patch|head|options)\b", text)))
    if cases:
        return [_e("dart_frog", c.upper(), path, rel, text, text.find("onRequest"), "onRequest") for c in cases]
    return [_e("dart_frog", "ANY", path, rel, text, text.find("onRequest"), "onRequest",
               "a Dart Frog route handler answers every verb unless it switches on the request method")]


def serverpod(text: str, rel: str) -> list[dict]:
    if "serverpod" not in text or "extends Endpoint" not in text:
        return []
    out = []
    for cls in re.finditer(r"class\s+(\w+?)(?:Endpoint)?\s+extends\s+Endpoint\s*\{", text):
        name = cls.group(1)
        name = name[:1].lower() + name[1:]
        end = _block_end(text, cls.end() - 1)
        body = text[cls.end(): end]
        login = re.search(r"bool\s+get\s+requireLogin\s*=>\s*(true|false)", body)
        scopes = re.search(r"Set<Scope>\??\s+get\s+requiredScopes\s*=>\s*\{([^}]+)\}", body)
        authz = _auth(True, "requireLogin => true", "Serverpod endpoint") if login and login.group(1) == "true" else _auth(True, "requiredScopes", "Serverpod endpoint") if scopes else None
        for m in re.finditer(r"^\s+Future<[^\n]*?>\s+(\w+)\s*\(\s*Session\s+\w+", body, re.M):
            out.append(_e("serverpod", "RPC", f"/{name}/{m.group(1)}", rel, text, cls.end() + m.start(), m.group(1),
                          "a Serverpod endpoint method is called with an RPC body (endpoint and method names) sent to the server root", auth=authz))
    return out


def perfect(text: str, rel: str) -> list[dict]:
    if "Perfect" not in text:
        return []
    out = []
    for m in re.finditer(r"\b(?:routes\.add|Route)\(\s*method:\s*\.(\w+)\s*,\s*uri:\s*\"([^\"]+)\"", text):
        out.append(_e("perfect", m.group(1).upper(), m.group(2), rel, text, m.start()))
    for m in re.finditer(r"\b(?:routes\.add|Route)\(\s*uri:\s*\"([^\"]+)\"\s*,\s*method:\s*\.(\w+)", text):
        out.append(_e("perfect", m.group(2).upper(), m.group(1), rel, text, m.start()))
    return out


_READERS = {
    ".py": (cherrypy, web2py),
    ".js": (totaljs, trpc, qwik, nitro, encore, sapper), ".mjs": (nitro, encore, sapper), ".ts": (totaljs, trpc, qwik, nitro, encore, sapper), ".tsx": (qwik,),
    ".java": (_vaadin, armeria, restlet, wicket, blade), ".kt": (armeria, blade), ".scala": (finatra, tapir, cask, zio_http), ".sc": (cask,),
    ".groovy": (grails,), ".xml": (struts,), ".cs": (servicestack,), ".fs": (fsharp_web,), ".go": (goa, fuego, huma), ".proto": (proto_http,),
    ".rs": (rust_verbs, rouille), ".rb": (roda, padrino, cuba), ".php": (fuelphp, laminas_config, spiral, api_platform, yii_actions),
    ".dart": (dart_frog, serverpod), ".swift": (perfect,),
}


def wants(suffix: str) -> bool:
    return suffix.lower() in _READERS


def _blank(match: re.Match) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


_C_STYLE = {".java", ".kt", ".scala", ".sc", ".groovy", ".cs", ".go", ".rs", ".dart", ".swift", ".js", ".mjs", ".ts", ".tsx", ".php", ".proto"}


def strip_comments(text: str, suffix: str) -> str:
    """Blank comments (keeping every offset and line) so a documented example such as `// path "/x" >=> authenticated` is not a route."""
    suffix = suffix.lower()
    if suffix in _C_STYLE:
        text = re.sub(r"/\*.*?\*/", _blank, text, flags=re.S)
        return re.sub(r"(?<![:\"'\w\\])//[^\n]*", _blank, text)
    if suffix == ".fs":
        text = re.sub(r"\(\*.*?\*\)", _blank, text, flags=re.S)
        return re.sub(r"(?<![:\"'\w\\])//[^\n]*", _blank, text)
    if suffix in (".py", ".rb"):
        return re.sub(r"^[ \t]*#[^\n]*", _blank, text, flags=re.M)
    return text


def extract_extra_routes(text: str, rel_path: str, suffix: str) -> list[dict]:
    found: list[dict] = []
    # The readers' patterns end lines with `\n`; a Windows checkout (CRLF) must read the same as a Unix one. Line numbers are counted
    # from `\n`, so dropping the `\r` moves nothing.
    text = strip_comments(text.replace("\r\n", "\n"), suffix)
    for reader in _READERS.get(suffix.lower(), ()):
        try:
            found.extend(reader(text, rel_path))
        except (re.error, RecursionError, ValueError):
            continue
    return found
