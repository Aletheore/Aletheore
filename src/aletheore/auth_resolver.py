"""Resolve user-named middleware, guards and dependencies (`requireAuth`, `get_current_user`, `AuthGuard`) to what they do.

A route that lists `requireAuth` says nothing about auth by itself. The scanner finds the definition in the repository and reads its
body: a definition that rejects the request (401/403, `HTTPException`, `UnauthorizedException`, `AbortWithStatus(401)`) after looking
at credentials requires authentication. Anything ambiguous (an optional-auth variant, a definition that cannot be found, two
definitions that disagree) stays unknown, so a claim made here is one the source supports."""
from __future__ import annotations

import re
from pathlib import Path

_SOURCE_SUFFIXES = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".py", ".go", ".php", ".kt", ".java", ".cs", ".rb", ".scala", ".rs", ".swift", ".ex", ".exs", ".dart", ".cr"}
_MAX_FILE_BYTES = 400_000
_MAX_BODY_CHARS = 6000
_MAX_NAMES = 300

# a name that is plainly not authentication: such a definition may reject requests (403 on a bad CSRF token) without requiring a login
_NOT_AUTH_NAME = re.compile(r"csrf|xsrf|cors|rate|throttl|limit|validat|sanitiz|logg(?:er|ing)|(?<![a-z])logs?(?![a-z])|access_?log|helmet|compress|pars|cache|metric|trace|timeout|sentry|i18n|locale", re.I)
_OPTIONAL = re.compile(r"optional|anonymous|allowanonymous|guest|public|maybe|try[_-]?auth|soft", re.I)
_OPTIONAL_BODY = re.compile(r"optional|anonymous|allowanonymous|guest|try[_-]?auth", re.I)  # `public` is a modifier in a body, not a policy
# A bare `HTTPException` or `AbortWithStatus` is not enough: a dependency that loads a record and answers 404 is not
# authentication. The status has to be 401 or 403 (the `\b40[13]\b` alternative still covers `HTTPException(401)`).
_REJECTS = re.compile(
    r"\b40[13]\b|Unauthori[sz]ed|Forbidden|Unauthenticated|NotAuthenticated|AuthenticationFailed|AuthenticationError|PermissionDenied|"
    r"\bhttp\.Status(?:Unauthorized|Forbidden)\b|makeFailedFuture|code\s*:\s*.UNAUTHORIZED.|\breturn\s+(?:Action\.)?LOGIN\b|Results\.Unauthorized|Abort\(\s*\.unauthorized|\.unauthorized\b|HTTP_40[13]_|SC_UNAUTHORIZED|SC_FORBIDDEN|\babort\(\s*40[13]|\bHttpStatus\.(?:UNAUTHORIZED|FORBIDDEN)|StatusCodes?\.(?:Status40[13]|UNAUTHORIZED|FORBIDDEN)|StatusCode::(?:Unauthorized|Forbidden)")
_CREDENTIALS = re.compile(r"authenticat\w*|authorization|bearer|jwt|session|cookie|api[_-]?key|x-auth|auth[_-]?token|access[_-]?token|\btoken\b|credential|principal|current_user|currentUser|\buser\b", re.I)
# the request is let through when credentials are missing: `if (!token) return next()`
_MISSING_PASSES = re.compile(r"if\s*\(?\s*(?:!|not\s+)\s*\w*(?:token|auth|header|user|session)\w*\s*\)?\s*:?\s*\{?\s*return\s+(?:next|None|null|true|await next|handler)", re.I)

_DEFINITIONS = (
    r"function\s+{n}\s*\(",
    r"(?:const|let|var)\s+{n}\s*=\s*(?:async\s*)?(?:function|\(|[\w$]+\s*=>)",
    r"(?:^|[\s,.{{])(?:exports\.)?{n}\s*[:=]\s*(?:async\s*)?(?:function|\([^)]*\)\s*(?::[^=]+)?=>|[\w$]+\s*=>)",
    r"decorate\(\s*['\"]{n}['\"]\s*,",
    r"(?:public\s+|private\s+|async\s+)*{n}\s*\([^)]*\)\s*(?::\s*[\w<>\[\]|, ]+)?\s*\{{",
    r"def\s+{n}\s*\(",
    r"func\s+(?:\([^)]*\)\s*)?{n}\s*\(",
    r"(?:abstract\s+|final\s+|open\s+|public\s+)*(?:class|struct|actor|object)\s+{n}\b",
    r"fun\s+{n}\s*\(",
    r"(?:^|[\s,.{{])(?:exports\.)?{n}\s*[:=]\s*(?:expressjwt|jwt|passport\.authenticate)\s*\(",
)


def _brace_block(text: str, start: int) -> str:
    open_at = text.find("{", start)
    if open_at == -1 or open_at - start > 1500:
        return ""
    depth, i, quote = 0, open_at, ""
    while i < len(text) and i - open_at < _MAX_BODY_CHARS:
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "'\"`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[open_at:i + 1]
        i += 1
    return text[open_at:i]


def _indented_block(text: str, start: int) -> str:
    lines = text[start:].splitlines()
    if not lines:
        return ""
    base = len(lines[0]) - len(lines[0].lstrip())
    body = [lines[0]]
    # a multi-line signature: `) -> str:` sits at the def's own indentation, so skip to where the parentheses close
    depth, first = lines[0].count("(") - lines[0].count(")"), 1
    while depth > 0 and first < len(lines):
        body.append(lines[first])
        depth += lines[first].count("(") - lines[first].count(")")
        first += 1
    for line in lines[first:]:
        if line.strip() and len(line) - len(line.lstrip()) <= base:
            break
        body.append(line)
        if sum(len(x) for x in body) > _MAX_BODY_CHARS:
            break
    return "\n".join(body)


def _bodies(text: str, name: str) -> list[tuple[int, str]]:
    found = []
    for pattern in _DEFINITIONS:
        for match in re.finditer(pattern.format(n=re.escape(name)), text, re.M):
            line_end = text.find("\n", match.start())
            python_style = pattern.startswith("def") or text[match.start():line_end if line_end != -1 else len(text)].rstrip().endswith(":") and "{" not in text[match.start():line_end if line_end != -1 else len(text)]
            body = _indented_block(text, match.start()) if python_style else _brace_block(text, match.end() - 1 if match.group().endswith("{") else match.start())
            if body:
                found.append((text.count("\n", 0, match.start()) + 1, body))
    return found


def classify_body(name: str, body: str) -> bool | None:
    """True when the definition rejects unauthenticated requests; None when that cannot be told."""
    if _OPTIONAL.search(name) or _NOT_AUTH_NAME.search(name):
        return None
    code = re.sub(r"//[^\n]*|#[^\n]*|/\*.*?\*/", "", body, flags=re.S)
    if _OPTIONAL_BODY.search(code) or _MISSING_PASSES.search(code):
        return None
    # `required: jwt({ secret })` (express-jwt) rejects a request without a valid token unless told not to
    if re.match(r"\{?\s*(?:secret|algorithms|getToken|jwksUri)", code) or re.search(r"\b(?:expressjwt|jwt)\s*\(", code):
        return None if re.search(r"credentialsRequired\s*:\s*false", code) else True
    if not _CREDENTIALS.search(code):
        return None
    if _REJECTS.search(code):
        return True
    # `guard let token = ..token else { throw/return a failure }`: missing credentials stop the request
    if re.search(r"guard\s+let\s+\w*(?:token|auth|credential|bearer|session)\w*[^{]*\belse\s*\{\s*(?:throw|return\s+[^\n]*(?:fail|error|Error))", code, re.I):
        return True
    # a Nest/ASP.NET-style guard answers with a boolean computed from the request instead of an explicit status
    if re.search(r"canActivate|CanActivate|IAuthorizationFilter|OnAuthorization", code) and re.search(r"return\s+(?!true\s*;)[^;]+;", code):
        return True
    return None


class AuthResolver:
    def __init__(self, repo_path: Path, source_paths: list[Path]):
        self.repo_path, self.source_paths = repo_path, source_paths
        self.results: dict[str, tuple[bool, str] | None] = {}
        self._depth = 0
        # Every lookup used to re-read every source file, and resolve() recurses (dependencies, factories,
        # implementers, aliases), so one repository could be read dozens of times. Read each file once.
        self._texts: dict[Path, str | None] = {}

    def _text(self, path: Path) -> str | None:
        if path not in self._texts:
            try:
                self._texts[path] = None if path.stat().st_size > _MAX_FILE_BYTES else path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                self._texts[path] = None
        return self._texts[path]

    def resolve(self, names: list[str]) -> dict[str, tuple[bool, str] | None]:
        wanted = {}
        for full in dict.fromkeys(names):
            if re.search(r"\((?:false|conditional)\)$", full):  # `AuthMiddleware(false)`: a lenient mode, anonymous requests pass
                self.results[full] = None
                continue
            leaf = re.split(r"[.:]", re.sub(r"\((?:true)\)$", "", full.strip()).rstrip("()"))[-1]
            if full not in self.results and re.fullmatch(r"[A-Za-z_$][\w$]*", leaf):
                wanted[full] = leaf
        wanted = dict(list(wanted.items())[:_MAX_NAMES])
        if not wanted:
            return self.results
        leaves = set(wanted.values())
        verdicts: dict[str, list[tuple[bool | None, str]]] = {leaf: [] for leaf in leaves}
        factories: dict[str, list[str]] = {}
        dependencies: dict[str, set[str]] = {}
        for path in self.source_paths:
            if path.suffix not in _SOURCE_SUFFIXES:
                continue
            text = self._text(path)
            if text is None:
                continue
            for leaf in leaves:
                if leaf not in text:
                    continue
                for line, body in _bodies(text, leaf):
                    # a factory choosing between two dependencies by a flag that defaults to True: `return strict if required else lenient`
                    factory = re.search(r"return\s+(\w+)\s+if\s+(\w+)\s+else\s+\w+", body)
                    if factory and re.search(rf"\b{factory.group(2)}\s*(?::\s*bool\s*)?=\s*True\b", text[max(0, text.find(body) - 300):text.find(body) + len(body)]):
                        factories.setdefault(leaf, []).append(factory.group(1))
                    try:
                        rel = path.relative_to(self.repo_path).as_posix()
                    except ValueError:
                        rel = path.name
                    verdicts[leaf].append((classify_body(leaf, body), f"{rel}:{line}"))
                    # FastAPI: a dependency that itself depends on a rejecting dependency (`token = Depends(get_authorization_header())`)
                    # a collaborator the body owns (`let useCase = AuthenticateMiddlewareUseCase()`) may be what rejects
                    for owned in re.findall(r"\b(?:let|var|val|lazy\s+val)\s+\w+\s*(?::\s*\w+\s*)?=\s*(?:new\s+)?([A-Z]\w*)\s*\(\s*\)", body):
                        if owned != leaf:
                            dependencies.setdefault(leaf, set()).add(owned)
                    for dependency in re.findall(r"(?:Depends|Security)\(\s*(\w+)\s*(\((?:[^()]|\([^()]*\))*\))?", body):
                        if not re.search(r"required\s*=\s*False|auto_error\s*=\s*False|optional", dependency[1], re.I) and dependency[0] != leaf:
                            dependencies.setdefault(leaf, set()).add(dependency[0])
        for full, leaf in wanted.items():
            found = verdicts.get(leaf, [])
            self.results[full] = (True, found[0][1]) if found and all(v is True for v, _ in found) else None
        self._depth += 1
        try:
            for full, leaf in wanted.items():
                if self.results[full] is None and self._depth <= 3 and dependencies.get(leaf) and verdicts.get(leaf):
                    for dependency in sorted(dependencies[leaf]):
                        resolved = self.resolve([dependency]).get(dependency)
                        if resolved:
                            self.results[full] = resolved
                            break
        finally:
            self._depth -= 1
        for full, leaf in wanted.items():
            if self.results[full] is None and len(set(factories.get(leaf, []))) == 1:
                target = factories[leaf][0]
                resolved = self.resolve([target]).get(target)
                if resolved:
                    self.results[full] = resolved
        # an interface or trait (`trait AuthenticatedActionBuilder`) is judged by the classes that implement it
        for full, leaf in wanted.items():
            if self.results[full] is None and self._depth <= 3:
                implementers = self._implementers(leaf)
                if implementers:
                    self._depth += 1
                    try:
                        found = [self.resolve([name]).get(name) for name in implementers]
                    finally:
                        self._depth -= 1
                    if all(found):
                        self.results[full] = found[0]
        # a registered alias (`'auth.api' => AuthenticateWithJWT::class` in Kernel.php or bootstrap/app.php) resolves through its class
        for full in wanted:
            if self.results[full] is None:
                target = self._alias_class(full)
                if target:
                    self.results[full] = self.resolve([target]).get(target)
        return self.results

    def _implementers(self, name: str) -> list[str]:
        pattern = re.compile(r"(?:class|object)\s+(\w+)[^{;=]*?\b(?:extends|with|implements)\b[^{;=]*?\b" + re.escape(name) + r"\b")
        found: list[str] = []
        for path in self.source_paths:
            if path.suffix not in (".scala", ".java", ".kt", ".cs", ".php", ".ts"):
                continue
            text = self._text(path)
            if text is None:
                continue
            if name in text:
                found.extend(m.group(1) for m in pattern.finditer(text) if m.group(1) != name)
        return list(dict.fromkeys(found))[:5]

    def _alias_class(self, name: str) -> str | None:
        pattern = re.compile(r"['\"]" + re.escape(name) + r"['\"]\s*(?:=>\s*[\\\w]*?(\w+)::class|:\s*(?:\w+\.)*(\w+)\s*[,}\n])")
        for path in self.source_paths:
            if path.suffix not in (".php", ".py"):
                continue
            text = self._text(path)
            if text is None:
                continue
            match = pattern.search(text)
            if match:
                return match.group(1) or match.group(2)
        return None
