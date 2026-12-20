"""Route readers for frameworks that register routes in a shape the declarative rules cannot describe: file-system routing, routes in
annotations, XML or DSL tables, and tree routers. Each reader works from source text, strips nothing it does not need to, and lists only
paths that are plain string literals; where the framework decides more than the source says (the verb, a prefix mounted elsewhere), the
entry says so in `note` or is marked `unresolved`.

`extract_extra_routes(text, rel_path)` returns the routes of one file; a reader runs only when its gate text appears in the file.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

_V = "get|post|put|delete|patch|head|options"
_SUFFIXES = {".py", ".js", ".mjs", ".ts", ".tsx", ".java", ".kt", ".scala", ".groovy", ".cs", ".fs", ".go", ".rs", ".rb", ".php", ".dart",
             ".swift", ".xml", ".proto", ".sc"}


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _e(fw: str, method: str, path: str, rel: str, text: str, offset: int, handler: str = "unknown", note: str | None = None,
       unresolved: bool = False) -> dict:
    path = re.sub(r"/{2,}", "/", path if path.startswith("/") else "/" + path)
    return {"method": method, "path": path, "framework": fw, "file": rel, "line": _line(text, offset), "handler": handler,
            "unresolved": unresolved, "note": note}


def _join(*parts: str) -> str:
    return "/" + "/".join(p.strip("/") for p in parts if p and p.strip("/"))


# ---- Python ------------------------------------------------------------------------------------------------------------------------
def cherrypy(text: str, rel: str) -> list[dict]:
    if "cherrypy" not in text:
        return []
    out = []
    for cls in re.finditer(r"^class\s+(\w+)[^\n]*:\n((?:[ \t]+[^\n]*\n|\n)+)", text, re.M):
        for m in re.finditer(r"@cherrypy\.expose[^\n]*\n[ \t]+def\s+(\w+)\s*\(", cls.group(2)):
            name = m.group(1)
            path = "/" if name == "index" else "/" + name
            out.append(_e("cherrypy", "ANY", path, rel, text, cls.start(2) + m.start(), name,
                          "a CherryPy exposed method answers every verb; the class is mounted at its quickstart/tree.mount path, taken as the root here"))
    return out


def web2py(text: str, rel: str) -> list[dict]:
    parts = PurePosixPath(rel).parts
    if "controllers" not in parts or not rel.endswith(".py") or not re.search(r"\b(?:response|request|session|auth)\.|\bdb\.|from gluon|return\s+dict\(", text):
        return []
    controller = PurePosixPath(rel).stem
    app = parts[parts.index("applications") + 1] if "applications" in parts and parts.index("applications") + 1 < len(parts) - 2 else None
    out = []
    for m in re.finditer(r"^def\s+([a-zA-Z]\w*)\s*\(\s*\)\s*:", text, re.M):
        path = _join(*( [app] if app else []), controller, m.group(1))
        out.append(_e("web2py", "ANY", path, rel, text, m.start(), m.group(1), "a web2py action answers every verb; `/app/controller/function` is the default URL mapping"))
    return out


# ---- JavaScript / TypeScript -------------------------------------------------------------------------------------------------------
def totaljs(text: str, rel: str) -> list[dict]:
    if "ROUTE(" not in text and "F.route(" not in text:
        return []
    out = []
    for m in re.finditer(r"\bROUTE\(\s*['\"]\s*(?:(?:[+-@#]\s*)?(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\s+)?(/[^'\"\s]*)", text):
        out.append(_e("totaljs", m.group(1) or "ANY", m.group(2), rel, text, m.start()))
    return out


def trpc(text: str, rel: str) -> list[dict]:
    if "@trpc/server" not in text and "initTRPC" not in text:
        return []
    out = []
    for m in re.finditer(r"^[ \t]+(\w+)\s*:\s*[\w.]*[pP]rocedure\b", text, re.M):
        end = re.search(r"\n[ \t]{0,%d}\w+\s*:\s*[\w.]*[pP]rocedure\b|\n\}\)" % (len(re.match(r"[ \t]*", m.group(0)).group(0)) + 1), text[m.end():])
        body = text[m.end(): m.end() + (end.start() if end else 800)]
        kind = re.search(r"\.(query|mutation|subscription)\(", body)
        if kind:
            out.append(_e("trpc", {"query": "GET", "mutation": "POST", "subscription": "GET"}[kind.group(1)], "/" + m.group(1), rel, text, m.start(), m.group(1),
                          "a tRPC procedure is served under the adapter's mount path (for example /trpc)"))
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


def qwik(text: str, rel: str) -> list[dict]:
    p = PurePosixPath(rel)
    if "routes" not in p.parts or p.stem not in ("index",) or p.suffix not in (".ts", ".tsx", ".js"):
        return []
    if "qwik" not in text and "onRequest" not in text and "onGet" not in text and "onPost" not in text:
        return []
    root = p.parts.index("routes")
    out = []
    for m in _QWIK.finditer(text):
        out.append(_e("qwik", _QV[m.group(1)], "/" + "/".join(_fs_segments(list(p.parts[root + 1:-1]))), rel, text, m.start(), m.group(1)))
    return out


def nitro(text: str, rel: str) -> list[dict]:
    p = PurePosixPath(rel)
    if p.suffix not in (".ts", ".js", ".mjs") or "server" not in p.parts:
        return []
    i = len(p.parts) - 1 - list(reversed(p.parts)).index("server")
    sub = p.parts[i + 1:]
    if not sub or sub[0] not in ("api", "routes") or not re.search(r"defineEventHandler|eventHandler|defineEventHandler|defineWebSocketHandler|defineCachedEventHandler", text):
        return []
    stem = p.stem
    method = "ANY"
    m = re.fullmatch(r"(.+)\.(get|post|put|delete|patch|head|options)", stem)
    if m:
        stem, method = m.group(1), m.group(2).upper()
    segs = _fs_segments(list(sub[1:-1]) + ([] if stem == "index" else [stem]))
    base = ["api"] if sub[0] == "api" else []
    return [_e("nitro", method, "/" + "/".join(base + segs), rel, text, 0, "default",
               None if method != "ANY" else "a Nitro/h3 file without a method suffix answers every verb")]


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
        for verb in verbs:
            out.append(_e("encore", "ANY" if verb == "*" else verb.upper(), re.sub(r":(\w+)", r"{\1}", path.group(1)), rel, text, m.start()))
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
        out.append(_e("sapper", verbs[m.group(1)], "/" + "/".join(segs), rel, text, m.start(), m.group(1)))
    return out


# ---- JVM ---------------------------------------------------------------------------------------------------------------------------
def struts(text: str, rel: str) -> list[dict]:
    if not PurePosixPath(rel).name.startswith("struts") or not rel.endswith(".xml") or "<struts" not in text:
        return []
    out = []
    for pkg in re.finditer(r"<package\b([^>]*)>(.*?)</package>", text, re.S):
        ns = re.search(r'namespace\s*=\s*"([^"]*)"', pkg.group(1))
        for a in re.finditer(r'<action\b[^>]*\bname\s*=\s*"([^"]+)"', pkg.group(2)):
            out.append(_e("struts", "ANY", _join(ns.group(1) if ns else "", a.group(1)), rel, text, pkg.start(2) + a.start(),
                          note="a Struts action answers every verb; the default extension (.action) is not added"))
    return out


def _vaadin(text: str, rel: str) -> list[dict]:
    out = []
    for m in re.finditer(r"@Route\(([^)]*)\)\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:public\s+)?class\s+(\w+)", text):
        value = re.search(r"(?:value\s*=\s*)?\"([^\"]*)\"", m.group(1))
        out.append(_e("vaadin", "GET", "/" + (value.group(1) if value else ""), rel, text, m.start(), m.group(2), "a Vaadin view is a page, so only GET"))
    return out


def armeria(text: str, rel: str) -> list[dict]:
    if "com.linecorp.armeria" not in text:
        return []
    out = []
    prefix = re.search(r"@PathPrefix\(\s*\"([^\"]*)\"", text)
    for m in re.finditer(r"@(Get|Post|Put|Delete|Patch|Head|Options)\(\s*(?:value\s*=\s*)?\"([^\"]*)\"", text):
        out.append(_e("armeria", m.group(1).upper(), _join(prefix.group(1) if prefix else "", m.group(2)), rel, text, m.start()))
    for m in re.finditer(r"\.service\(\s*\"(/[^\"]*)\"", text):
        out.append(_e("armeria", "ANY", m.group(1), rel, text, m.start(), note="an Armeria service answers every verb unless it is wrapped by a method decorator"))
    return out


def restlet(text: str, rel: str) -> list[dict]:
    if "org.restlet" not in text:
        return []
    return [_e("restlet", "ANY", m.group(1), rel, text, m.start(), m.group(2), "a Restlet resource answers the verbs its annotated methods declare")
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
        for m in re.finditer(r"^[ \t]+(?:def|Object|void|static)?\s*(\w+)\s*\([^)]*\)\s*\{", text, re.M):
            action = m.group(1)
            if action in ("if", "for", "while", "switch", "catch", "static", "beforeInterceptor", "afterInterceptor") or action.startswith("_"):
                continue
            if not re.match(r"^[ \t]+def\s", text[m.start():m.end()]) and "def" not in text[m.start():m.end()].split("(")[0]:
                continue
            out.append(_e("grails", "ANY", _join(ctrl, "" if action == "index" else action), rel, text, m.start(), action,
                          "a Grails controller action is reachable at /controller/action by default; UrlMappings can change that"))
    return out


def wicket(text: str, rel: str) -> list[dict]:
    if "org.apache.wicket" not in text and "WebApplication" not in text:
        return []
    return [_e("wicket", "GET", m.group(1), rel, text, m.start(), m.group(2), "a Wicket page is mounted at a path; it answers GET and its form posts")
            for m in re.finditer(r"\bmountPage\(\s*\"(/[^\"]*)\"\s*,\s*(\w+)\.class", text)]


def blade(text: str, rel: str) -> list[dict]:
    if "com.hellokaob.blade" not in text and "com.mingyuan.blade" not in text and "com.blade" not in text and "Blade.create()" not in text and "Blade.of()" not in text:
        return []
    return [_e("blade", m.group(1).upper(), m.group(2), rel, text, m.start())
            for m in re.finditer(r"\.(get|post|put|delete|patch)\(\s*\"(/[^\"]*)\"", text)]


def finatra(text: str, rel: str) -> list[dict]:
    if "com.twitter.finatra" not in text and "com.twitter.finagle" not in text:
        return []
    return [_e("finatra", m.group(1).upper(), m.group(2), rel, text, m.start())
            for m in re.finditer(r"^[ \t]+(get|post|put|delete|patch|head|options)\(\s*\"(/[^\"]*)\"", text, re.M)]


def tapir(text: str, rel: str) -> list[dict]:
    if "sttp.tapir" not in text:
        return []
    out = []
    for m in re.finditer(r"\bendpoint((?:\s*\.\s*\w+(?:\[[^\]]*\])?(?:\([^()]*(?:\([^()]*\)[^()]*)*\))?)+)", text):
        chain = m.group(1)
        verb = re.search(r"\.(get|post|put|delete|patch|head|options)\b(?!\()", chain)
        if not verb:
            continue
        segs = []
        for part in re.finditer(r"\.in\(\s*(?:\"([^\"]*)\"|path\[[^\]]*\]\(\s*\"(\w+)\"\s*\)|paths\b)", chain):
            if part.group(1) is not None:
                segs.extend(s for s in part.group(1).split("/") if s)
            elif part.group(2):
                segs.append("{" + part.group(2) + "}")
        base = re.findall(r"\.in\(\s*\"([^\"]*)\"\s*\)", chain)
        out.append(_e("tapir", verb.group(1).upper(), "/" + "/".join(segs), rel, text, m.start(), note=None if segs else "the endpoint has no path input"))
    return out


def cask(text: str, rel: str) -> list[dict]:
    if "cask" not in text:
        return []
    out = [_e("cask", m.group(1).upper(), m.group(2), rel, text, m.start()) for m in re.finditer(r"@cask\.(get|post|put|delete|patch)\(\s*\"([^\"]*)\"", text)]
    for m in re.finditer(r"@cask\.route\(\s*\"([^\"]*)\"\s*,\s*methods\s*=\s*Seq\(([^)]*)\)", text):
        for verb in re.findall(r"\"(\w+)\"", m.group(2)):
            out.append(_e("cask", verb.upper(), m.group(1), rel, text, m.start()))
    return out


def zio_http(text: str, rel: str) -> list[dict]:
    if "zio.http" not in text:
        return []
    out = []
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
        out.append(_e("zio_http", m.group(1), "/" + "/".join(segs), rel, text, m.start()))
    return out


# ---- .NET --------------------------------------------------------------------------------------------------------------------------
def servicestack(text: str, rel: str) -> list[dict]:
    if "ServiceStack" not in text:
        return []
    out = []
    for m in re.finditer(r"\[Route\(\s*\"([^\"]+)\"(?:\s*,\s*\"([^\"]*)\")?([^\]]*)\)\]", text):
        verbs = m.group(2) or (re.search(r"Verbs\s*=\s*\"([^\"]*)\"", m.group(3)).group(1) if re.search(r"Verbs\s*=\s*\"([^\"]*)\"", m.group(3)) else "")
        path = re.sub(r"\{(\w+)\*\}", r"{\1}", m.group(1))
        for verb in (re.split(r"[,\s]+", verbs.strip()) if verbs.strip() else ["ANY"]):
            out.append(_e("servicestack", verb.upper(), path, rel, text, m.start()))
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
    if giraffe or suave:
        fw = "giraffe" if giraffe else "suave"
        verbs = r"GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS"
        spans: list[tuple[int, int, str, str]] = []  # start, end, kind, value
        for m in re.finditer(r"\b(" + verbs + r")\s*>=>\s*(?:choose\s*)?\[", text):
            spans.append((m.end() - 1, _fs_bracket_end(text, m.end() - 1), "verb", m.group(1)))
        for m in re.finditer(r"\bsubRoute(?:Ci)?\s+\"([^\"]*)\"\s*(?:>=>)?\s*\(?\s*choose\s*\[", text):
            spans.append((m.end() - 1, _fs_bracket_end(text, m.end() - 1), "prefix", m.group(1)))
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
            if m.group(1).endswith(("StartsWith", "Starts")) :
                path += "/*"
            out.append(_e(fw, verb, path, rel, text, pos, note=None if verb != "ANY" else "no verb filter on this route; it answers every verb"))
    if saturn:
        for m in re.finditer(r"^[ \t]+(get|post|put|delete|patch)f?\s+\"(/[^\"]*)\"", text, re.M):
            out.append(_e("saturn", m.group(1).upper(), re.sub(r"%[sdiucbOxXfFeEgG]", "{}", m.group(2)), rel, text, m.start(),
                          unresolved="forward" in text, note="a forward in this router adds a prefix elsewhere" if "forward" in text else None))
    return out


# ---- Go ----------------------------------------------------------------------------------------------------------------------------
def goa(text: str, rel: str) -> list[dict]:
    if "goa.design" not in text:
        return []
    out = []
    first_method = text.find("Method(")
    head = text[: first_method if first_method != -1 else len(text)]
    prefix = re.findall(r"\bPath\(\s*\"([^\"]*)\"\s*\)", head)
    for m in re.finditer(r"\b(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\(\s*\"([^\"]*)\"\s*\)", text):
        path = re.sub(r"\{(\w+):[^}]*\}", r"{\1}", m.group(2))
        out.append(_e("goa", m.group(1), _join(prefix[0] if prefix else "", path), rel, text, m.start()))
    return out


def fuego(text: str, rel: str) -> list[dict]:
    if "go-fuego/fuego" not in text:
        return []
    groups = {m.group(1): m.group(2) for m in re.finditer(r"(\w+)\s*:?=\s*fuego\.Group\(\s*\w+\s*,\s*\"([^\"]*)\"", text)}
    out = []
    for m in re.finditer(r"\bfuego\.(Get|Post|Put|Delete|Patch|Options|Head|All)\(\s*(\w+)\s*,\s*\"([^\"]*)\"", text):
        path = _join(groups.get(m.group(2), ""), m.group(3))
        out.append(_e("fuego", "ANY" if m.group(1) == "All" else m.group(1).upper(), re.sub(r"\{(\w+)\.\.\.\}", r"{\1}", path), rel, text, m.start()))
    return out


def huma(text: str, rel: str) -> list[dict]:
    if "danielgtaylor/huma" not in text:
        return []
    out = []
    for m in re.finditer(r"\bhuma\.(Get|Post|Put|Delete|Patch|Head|Options)\(\s*\w+\s*,\s*\"([^\"]*)\"", text):
        out.append(_e("huma", m.group(1).upper(), m.group(2), rel, text, m.start()))
    for m in re.finditer(r"huma\.Operation\{([^}]*)\}", text):
        verb = re.search(r"Method\s*:\s*(?:http\.Method(\w+)|\"(\w+)\")", m.group(1))
        path = re.search(r"Path\s*:\s*\"([^\"]*)\"", m.group(1))
        if verb and path:
            out.append(_e("huma", (verb.group(1) or verb.group(2)).upper(), path.group(1), rel, text, m.start()))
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
def rust_verbs(text: str, rel: str) -> list[dict]:
    fw = "nickel" if "nickel" in text else "thruster" if "thruster" in text else None
    if not fw:
        return []
    return [_e(fw, m.group(1).upper(), m.group(2), rel, text, m.start())
            for m in re.finditer(r"\b\w+\.(get|post|put|delete|patch|options)\(\s*\"(/[^\"]*)\"\s*,\s*(?:middleware!|async_middleware!|\w)", text)]


def rouille(text: str, rel: str) -> list[dict]:
    if "rouille" not in text:
        return []
    out = []
    for m in re.finditer(r"\(\s*(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\s*\)\s*\(\s*([^)]*?)\s*\)\s*=>", text):
        path = re.sub(r"\{(\w+)\s*:[^}]*\}", r"{\1}", m.group(2)).replace(" ", "")
        out.append(_e("rouille", m.group(1), path or "/", rel, text, m.start()))
    return out


# ---- Ruby --------------------------------------------------------------------------------------------------------------------------
def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def roda(text: str, rel: str) -> list[dict]:
    if "Roda" not in text:
        return []
    out, stack = [], []
    lines = text.split("\n")
    pos = 0
    for raw in lines:
        offset, pos = pos, pos + len(raw) + 1
        line = raw.strip()
        m = re.match(r"(?:r|request)\.(on|is|get|post|put|delete|patch|root|hash_branch)\b\s*(.*)", line)
        if not m:
            continue
        ind = _indent(raw)
        while stack and stack[-1][0] >= ind:
            stack.pop()
        call, rest = m.group(1), m.group(2)
        rest = re.sub(r"\s+do\b.*$|\s*\{.*$", "", rest)
        segs = []
        for tok in [t.strip() for t in rest.split(",") if t.strip()]:
            lit = re.fullmatch(r"['\"]([^'\"]*)['\"]", tok)
            if lit:
                segs.append(lit.group(1))
            elif tok in ("Integer", "String", "Numeric") or tok.startswith(":") or re.fullmatch(r"[A-Z]\w+", tok):
                segs.append("{param}")
        prefix = [s for _, ss in stack for s in ss]
        if call == "root":
            out.append(_e("roda", "GET", "/" + "/".join(prefix), rel, text, offset))
        elif call in ("on", "is"):
            stack.append((ind, segs))
        elif call == "hash_branch":
            continue
        else:
            verb_path = prefix + segs
            if rest.strip() == "true" or rest.strip() == "":
                verb_path = prefix
            out.append(_e("roda", call.upper(), "/" + "/".join(verb_path), rel, text, offset, note="Roda routes are a tree; the path is read from the nesting by indentation"))
    return out


def padrino(text: str, rel: str) -> list[dict]:
    if "controllers" not in text and "controller " not in text:
        return []
    out = []
    for blk in re.finditer(r"\.?controllers?\s+(?::(\w+)|['\"]([^'\"]*)['\"])?[^\n]*\bdo\b(.*?)^end\b", text, re.S | re.M):
        name = blk.group(1) or (blk.group(2) or "").strip("/")
        base = "/" + name if name else ""
        for m in re.finditer(r"^[ \t]+(get|post|put|delete|patch|head|options)\s+(?::(\w+)|['\"]([^'\"]*)['\"])([^\n]*?)\bdo\b", blk.group(3), re.M):
            args = m.group(4)
            mapped = re.search(r":map\s*=>\s*['\"]([^'\"]+)['\"]|map:\s*['\"]([^'\"]+)['\"]", args)
            with_ = re.findall(r":(\w+)", re.search(r":with\s*=>\s*(\[[^\]]*\]|:\w+)|with:\s*(\[[^\]]*\]|:\w+)", args).group(0)) if re.search(r":with\s*=>|with:", args) else []
            if mapped:
                path = mapped.group(1) or mapped.group(2)
            elif m.group(2):
                path = base + ("" if m.group(2) == "index" else "/" + m.group(2))
            else:
                path = base + "/" + m.group(3).lstrip("/")
            for w in with_:
                if w != "with":
                    path += "/{" + w + "}"
            out.append(_e("padrino", m.group(1).upper(), path or "/", rel, text, blk.start(3) + m.start()))
    return out


def cuba(text: str, rel: str) -> list[dict]:
    if "Cuba" not in text:
        return []
    out = []
    nodes = []  # (indent, kind, value, offset)
    stack: list[tuple[int, str, str]] = []
    pos = 0
    for raw in text.split("\n"):
        offset, pos = pos, pos + len(raw) + 1
        m = re.match(r"\s*on\s+(.*?)\s+do\b", raw)
        if not m:
            continue
        ind = _indent(raw)
        while stack and stack[-1][0] >= ind:
            stack.pop()
        arg = m.group(1)
        if arg in ("get", "post", "put", "delete", "patch"):
            kind, value = "verb", arg.upper()
        elif arg == "root":
            kind, value = "root", ""
        elif re.fullmatch(r"['\"]([^'\"]*)['\"]", arg):
            kind, value = "seg", arg.strip("'\"")
        elif re.fullmatch(r":\w+|param\(.*\)|\w+", arg):
            kind, value = "seg", "{" + re.sub(r"\W", "", arg.split("(")[-1]) + "}" if arg.startswith(("param", ":")) else "{param}"
        else:
            continue
        stack.append((ind, kind, value))
        nodes.append((list(stack), offset))
    leaves = []
    for i, (chain, offset) in enumerate(nodes):
        deeper = any(len(other[0]) > len(chain) and other[0][: len(chain)] == chain for other, _ in nodes[i + 1:])
        if chain[-1][1] in ("seg", "root", "verb") and not deeper:
            leaves.append((chain, offset))
    for chain, offset in leaves:
        verbs = [v for _, k, v in chain if k == "verb"]
        segs = [v for _, k, v in chain if k == "seg"]
        if not segs and not any(k == "root" for _, k, _ in chain):
            continue
        out.append(_e("cuba", verbs[-1] if verbs else "ANY", "/" + "/".join(segs), rel, text, offset, note="Cuba routes are nested `on` blocks; the path is read from the nesting by indentation"))
    return out


# ---- PHP ---------------------------------------------------------------------------------------------------------------------------
def fuelphp(text: str, rel: str) -> list[dict]:
    m = re.search(r"class\s+Controller_(\w+)\s+extends\s+(\w+)", text)
    if not m or "action_" not in text and "Controller_Rest" not in text and "Controller_Hybrid" not in text:
        return []
    path = "/".join(part.lower() for part in m.group(1).split("_"))
    out = []
    rest = m.group(2) in ("Controller_Rest", "Controller_Hybrid") or "_Rest" in m.group(2)
    for f in re.finditer(r"public\s+function\s+(action|get|post|put|delete|patch)_(\w+)\s*\(", text):
        kind, name = f.group(1), f.group(2)
        if kind == "action":
            out.append(_e("fuelphp", "ANY", _join(path, "" if name == "index" else name), rel, text, f.start(), name,
                          "a FuelPHP action answers every verb; /controller/action is the default routing"))
        elif rest:
            out.append(_e("fuelphp", kind.upper(), _join(path, "" if name == "index" else name), rel, text, f.start(), name))
    return out


def laminas_config(text: str, rel: str) -> list[dict]:
    if "'routes'" not in text or not re.search(r"Literal|Segment|Regex|Hostname|Zend|Laminas|Method::class", text):
        return []
    out = []
    for m in re.finditer(r"'route'\s*=>\s*'(/[^']*)'", text):
        path = re.sub(r"\[/:(\w+)\]", r"/{\1}", m.group(1))
        path = re.sub(r"/:(\w+)", r"/{\1}", path)
        out.append(_e("laminas", "ANY", path, rel, text, m.start(), note="a Zend/Laminas route answers every verb unless a Method child route limits it"))
    return out


def spiral(text: str, rel: str) -> list[dict]:
    if "Spiral\\" not in text:
        return []
    out = []
    for m in re.finditer(r"#\[\s*Route\(([^\]]*?)\)\s*\]", text, re.S):
        args = m.group(1)
        path = re.search(r"(?:route\s*:\s*)?['\"](/?[^'\"]*)['\"]", args)
        if not path:
            continue
        methods = re.search(r"methods\s*:\s*(\[[^\]]*\]|['\"][^'\"]*['\"])", args)
        verbs = [v.upper() for v in re.findall(r"[A-Za-z]+", methods.group(1))] if methods else ["ANY"]
        for verb in verbs:
            out.append(_e("spiral", verb, re.sub(r"<(\w+)(?::[^>]*)?>", r"{\1}", path.group(1)), rel, text, m.start()))
    return out


def api_platform(text: str, rel: str) -> list[dict]:
    if "ApiPlatform\\" not in text:
        return []
    out = []
    for m in re.finditer(r"new\s+(Get|GetCollection|Post|Put|Patch|Delete)\s*\(([^)]*)\)", text):
        uri = re.search(r"uriTemplate\s*:\s*'([^']+)'", m.group(2))
        if uri:
            out.append(_e("api_platform", {"GetCollection": "GET"}.get(m.group(1), m.group(1).upper()), re.sub(r"\.\{_format\}", "", uri.group(1)), rel, text, m.start()))
    if not out and re.search(r"#\[ApiResource\b", text):
        cls = re.search(r"\bclass\s+(\w+)", text)
        if cls:
            base = "/" + re.sub(r"(?<!^)(?=[A-Z])", "_", cls.group(1)).lower() + "s"
            for verb, sub in (("GET", ""), ("POST", ""), ("GET", "/{id}"), ("PUT", "/{id}"), ("PATCH", "/{id}"), ("DELETE", "/{id}")):
                out.append(_e("api_platform", verb, base + sub, rel, text, 0, unresolved=True,
                              note="the default API Platform operations of this resource; the real path depends on its pluralisation and route prefix"))
    return out


def yii_actions(text: str, rel: str) -> list[dict]:
    p = PurePosixPath(rel)
    if "controllers" not in p.parts or not p.name.endswith("Controller.php") or not re.search(r"extends\s+\\?(?:yii\\\w+\\)?\w*Controller", text) or "yii" not in text.lower():
        return []
    ctrl = re.sub(r"(?<!^)(?=[A-Z])", "-", p.name[: -len("Controller.php")]).lower()
    out = []
    for m in re.finditer(r"public\s+function\s+action([A-Z]\w*)\s*\(", text):
        action = re.sub(r"(?<!^)(?=[A-Z])", "-", m.group(1)).lower()
        out.append(_e("yii2", "ANY", _join(ctrl, action), rel, text, m.start(), m.group(1),
                      "the default Yii route `controller/action`; a urlManager rule can change it and the verb is decided in the action"))
    return out


# ---- Dart / Swift ------------------------------------------------------------------------------------------------------------------
def dart_frog(text: str, rel: str) -> list[dict]:
    p = PurePosixPath(rel)
    if "routes" not in p.parts or p.suffix != ".dart" or p.stem.startswith("_") or "onRequest" not in text:
        return []
    root = p.parts.index("routes")
    segs = _fs_segments(list(p.parts[root + 1:-1]) + ([] if p.stem == "index" else [p.stem]))
    return [_e("dart_frog", "ANY", "/" + "/".join(segs), rel, text, text.find("onRequest"), "onRequest",
               "a Dart Frog route handler answers every verb unless it switches on the request method")]


def serverpod(text: str, rel: str) -> list[dict]:
    if "serverpod" not in text or "extends Endpoint" not in text:
        return []
    out = []
    for cls in re.finditer(r"class\s+(\w+?)(?:Endpoint)?\s+extends\s+Endpoint\s*\{", text):
        name = cls.group(1)
        name = name[:1].lower() + name[1:]
        for m in re.finditer(r"^\s+Future<[^\n]*?>\s+(\w+)\s*\(\s*Session\s+\w+", text[cls.end():], re.M):
            out.append(_e("serverpod", "RPC", f"/{name}/{m.group(1)}", rel, text, cls.end() + m.start(), m.group(1),
                          "a Serverpod endpoint method is called with an RPC body (endpoint and method names) sent to the server root"))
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


def extract_extra_routes(text: str, rel_path: str, suffix: str) -> list[dict]:
    found: list[dict] = []
    for reader in _READERS.get(suffix.lower(), ()):
        try:
            found.extend(reader(text, rel_path))
        except (re.error, RecursionError, ValueError):
            continue
    return found
