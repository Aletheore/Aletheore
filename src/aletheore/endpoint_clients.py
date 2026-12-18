"""Bounded exact-literal HTTP client matching for API route impact diffs.

Dynamic URL construction and client wrappers are not guessed. Results are evidence
of a same-repository textual call candidate, not a complete runtime call graph.
"""

from __future__ import annotations

import itertools
import re
from pathlib import Path
from urllib.parse import urlsplit

from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files, _rel
from aletheore.safe_io import read_text_or_none
from aletheore.scope_filter import is_test_path

_MAX_SOURCE_FILES = 4_000
_MAX_SOURCE_BYTES = 512_000
_MAX_IMPACTS = 1_000
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "ANY"}

# pattern, literal method (or method capture group), URL capture group
_CALLS: dict[str, tuple[tuple[str, str | int, int], ...]] = {
    "python": (
        (r"\b(?:requests|httpx|session|client)\.(get|post|put|patch|delete|head|options)\s*\(\s*[rubf]*['\"]([^'\"]{1,2048})['\"]", 1, 2),
        (r"\b(?:requests|httpx|session|client)\.request\s*\(\s*['\"](GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)['\"]\s*,\s*[rubf]*['\"]([^'\"]{1,2048})['\"]", 1, 2),
    ),
    "javascript": (
        (r"\b(?:axios|api|client)\.(get|post|put|patch|delete|head|options)\s*\(\s*['\"]([^'\"]{1,2048})['\"]", 1, 2),
        (r"\bfetch\s*\(\s*['\"]([^'\"]{1,2048})['\"]", "ANY", 1),
    ),
    "typescript": (
        (r"\b(?:axios|api|client)\.(get|post|put|patch|delete|head|options)\s*\(\s*['\"]([^'\"]{1,2048})['\"]", 1, 2),
        (r"\bfetch\s*\(\s*['\"]([^'\"]{1,2048})['\"]", "ANY", 1),
    ),
    "go": (
        (r"\bhttp\.(Get|Post|Head)\s*\(\s*`([^`]{1,2048})`", 1, 2),
        (r"\bhttp\.(Get|Post|Head)\s*\(\s*['\"]([^'\"]{1,2048})['\"]", 1, 2),
        (r"\bhttp\.NewRequest\s*\(\s*['\"](GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)['\"]\s*,\s*['\"]([^'\"]{1,2048})['\"]", 1, 2),
    ),
    "rust": (
        (r"\b(?:reqwest::blocking::)?(?:Client::new\(\)\.)?(get|post|put|patch|delete|head)\s*\(\s*['\"]([^'\"]{1,2048})['\"]", 1, 2),
        (r"\.\s*(get|post|put|patch|delete|head)\s*\(\s*['\"]([^'\"]{1,2048})['\"]", 1, 2),
    ),
    "java": (
        (r"\b(?:getForObject|getForEntity)\s*\(\s*['\"]([^'\"]{1,2048})['\"]", "GET", 1),
        (r"\b(?:postForObject|postForEntity)\s*\(\s*['\"]([^'\"]{1,2048})['\"]", "POST", 1),
        (r"\bput\s*\(\s*['\"]([^'\"]{1,2048})['\"]", "PUT", 1),
        (r"\bdelete\s*\(\s*['\"]([^'\"]{1,2048})['\"]", "DELETE", 1),
        (r"\b(?:HttpRequest|Request)\.newBuilder\s*\(\s*(?:URI\.create\s*\()?\s*['\"]([^'\"]{1,2048})['\"]", "ANY", 1),
    ),
    "kotlin": (
        (r"\b(?:client|httpClient)\.(get|post|put|patch|delete|head)\s*\(\s*['\"]([^'\"]{1,2048})['\"]", 1, 2),
    ),
    "ruby": (
        (r"\b(?:RestClient|HTTP)\.(get|post|put|patch|delete|head)\s*\(\s*['\"]([^'\"]{1,2048})['\"]", 1, 2),
        (r"\bNet::HTTP::Get\.new\s*\(\s*['\"]([^'\"]{1,2048})['\"]", "GET", 1),
        (r"\bNet::HTTP::(?:Post|Put|Patch|Delete)\.new\s*\(\s*['\"]([^'\"]{1,2048})['\"]", "ANY", 1),
    ),
    "php": (
        (r"\bcurl_init\s*\(\s*['\"]([^'\"]{1,2048})['\"]", "ANY", 1),
        (r"\b(?:file_get_contents|Http::get)\s*\(\s*['\"]([^'\"]{1,2048})['\"]", "GET", 1),
        (r"\bHttp::post\s*\(\s*['\"]([^'\"]{1,2048})['\"]", "POST", 1),
    ),
    "c": ((r"\bCURLOPT_URL\s*,\s*['\"]([^'\"]{1,2048})['\"]", "ANY", 1),),
    "cpp": (
        (r"\bcpr::Get\s*\(\s*cpr::Url\s*\{\s*['\"]([^'\"]{1,2048})['\"]", "GET", 1),
        (r"\bcpr::Post\s*\(\s*cpr::Url\s*\{\s*['\"]([^'\"]{1,2048})['\"]", "POST", 1),
        (r"\bCURLOPT_URL\s*,\s*['\"]([^'\"]{1,2048})['\"]", "ANY", 1),
    ),
    "csharp": tuple(
        (rf"\b{method}Async\s*\(\s*['\"]([^'\"]{{1,2048}})['\"]", method, 1)
        for method in ("Get", "Post", "Put", "Patch", "Delete")
    ) + (
        (r"\b(Post|Put|Patch)AsJsonAsync\s*\(\s*['\"]([^'\"]{1,2048})['\"]", 1, 2),
        (r"\bGetFromJsonAsync(?:<[^>]+>)?\s*\(\s*['\"]([^'\"]{1,2048})['\"]", "GET", 1),
        (r"\bGetStringAsync\s*\(\s*['\"]([^'\"]{1,2048})['\"]", "GET", 1),
    ),
    "swift": (
        (r"\bURL\s*\(\s*string\s*:\s*['\"]([^'\"]{1,2048})['\"]", "ANY", 1),
    ),
}
_COMPILED_CALLS = {
    language: tuple((re.compile(pattern, re.IGNORECASE), method, url_group) for pattern, method, url_group in entries)
    for language, entries in _CALLS.items()
}


def _route_pattern(route: str) -> re.Pattern[str] | None:
    route_path = urlsplit(route).path if "://" in route else route
    if not route_path.startswith("/"):
        return None
    parameter = r"(?:\{[^/{}]+\}|:[A-Za-z_][A-Za-z0-9_]*|<[^/<>]+>)"
    pieces = re.split(rf"({parameter})", route_path)
    expression = "^" + "".join("[^/?#]+" if re.fullmatch(parameter, part) else re.escape(part) for part in pieces) + r"/?$"
    return re.compile(expression)


def _service_root(repo: Path, file_path: Path, cache: dict[Path, str]) -> str:
    markers = {"package.json", "go.mod", "Cargo.toml", "pyproject.toml", "pom.xml", "build.gradle", "build.gradle.kts", "composer.json", "Gemfile", "Package.swift"}
    start = file_path.parent
    if start in cache:
        return cache[start]
    current = start
    visited = []
    while current != repo and repo in current.parents:
        visited.append(current)
        try:
            names = {entry.name for entry in current.iterdir()}
        except OSError:
            names = set()
        if markers & names or any(name.endswith(".csproj") for name in names):
            result = current.relative_to(repo).as_posix()
            for directory in visited:
                cache[directory] = result
            return result
        current = current.parent
    parts = file_path.relative_to(repo).parts
    result = parts[0] if len(parts) > 1 else "."
    for directory in visited:
        cache[directory] = result
    return result


def find_removed_route_clients(repo_path: Path, endpoints: list[dict]) -> dict:
    """Map removed route contracts to same-repository literal callers.

    The source inventory is read once for the whole route set. If its explicit
    file or impact cap is reached, a reason is included instead of implying
    complete coverage.
    """
    repo = Path(repo_path).resolve()
    skipped: list[str] = []
    service_cache: dict[Path, str] = {}

    def mark_skipped(reason: str) -> None:
        if len(skipped) < 100:
            skipped.append(reason)
        elif len(skipped) == 100:
            skipped.append("additional cross-service scan omissions were capped at 100 reasons")

    targets = []
    for endpoint in endpoints[:500]:
        path = endpoint.get("path")
        file_name = endpoint.get("file")
        if not isinstance(path, str) or not isinstance(file_name, str):
            continue
        matcher = _route_pattern(path)
        if matcher is None:
            continue
        server_path = (repo / file_name).resolve()
        if not server_path.is_relative_to(repo):
            continue
        targets.append((endpoint, matcher, server_path, _service_root(repo, server_path, service_cache)))
    if len(endpoints) > 500:
        mark_skipped("cross-service route impact was capped at 500 changed routes")
    if not targets:
        return {"checked": True, "findings": [], "tools_skipped": skipped}

    findings = []
    source_count = 0
    for path in itertools.islice(_iter_source_files(repo), _MAX_SOURCE_FILES + 1):
        if source_count >= _MAX_SOURCE_FILES:
            mark_skipped(f"cross-service route impact was capped at {_MAX_SOURCE_FILES} source files")
            break
        source_count += 1
        if path.is_symlink():
            continue
        info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
        if info is None:
            continue
        calls = _COMPILED_CALLS.get(info[0], ())
        if not calls:
            continue
        try:
            if path.stat().st_size > _MAX_SOURCE_BYTES:
                mark_skipped(f"{_rel(repo, path)}: exceeds the cross-service source file size limit")
                continue
        except OSError:
            mark_skipped(f"{_rel(repo, path)}: could not stat source file")
            continue
        text = read_text_or_none(path, encoding="utf-8", errors="strict", max_bytes=_MAX_SOURCE_BYTES)
        if text is None:
            mark_skipped(f"{_rel(repo, path)}: could not decode UTF-8 or read source file")
            continue
        relative = _rel(repo, path)
        if relative is None:
            continue
        if is_test_path(relative):
            continue
        caller_service = _service_root(repo, path, service_cache)
        seen_findings: set[tuple[str, str, str, str, int]] = set()
        for pattern, method_spec, url_group in calls:
            for match in pattern.finditer(text):
                raw_url = match.group(url_group)
                method = (match.group(method_spec) if isinstance(method_spec, int) else method_spec).upper()
                if method not in _METHODS:
                    continue
                if any(marker in raw_url for marker in ("{", "}", "${", "#{")):
                    continue
                parsed = urlsplit(raw_url)
                client_path = parsed.path if parsed.scheme else raw_url.split("?", 1)[0].split("#", 1)[0]
                if not client_path.startswith("/"):
                    continue
                line = text.count("\n", 0, match.start()) + 1
                for endpoint, route_match, server_path, server_service in targets:
                    expected_method = str(endpoint.get("method") or "ANY").upper()
                    if server_path == path.resolve():
                        continue
                    if expected_method not in {"ANY", method} and method != "ANY":
                        continue
                    if not route_match.fullmatch(client_path):
                        continue
                    finding_key = (expected_method, endpoint["path"], method, client_path, line)
                    if finding_key in seen_findings:
                        continue
                    seen_findings.add(finding_key)
                    findings.append({
                        "rule_id": "cross-service-route-client",
                        "endpoint_method": expected_method,
                        "endpoint_path": endpoint["path"],
                        "server_service": server_service,
                        "client_method": method,
                        "client_path": client_path,
                        "client_service": caller_service,
                        "cross_service": caller_service != server_service,
                        "hint": True,
                        "file": relative,
                        "line": line,
                    })
                    if len(findings) >= _MAX_IMPACTS:
                        mark_skipped(f"cross-service route impacts were capped at {_MAX_IMPACTS}")
                        return {"checked": True, "findings": findings, "tools_skipped": skipped}

    findings.sort(key=lambda item: (item["endpoint_method"], item["endpoint_path"], item["client_service"], item["file"], item["line"]))
    return {"checked": True, "findings": findings, "tools_skipped": skipped}

