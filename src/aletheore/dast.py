"""Low-impact dynamic checks for a running application.

The scanner uses GET requests and non-mutating OPTIONS preflights, does not
follow redirects, and bounds response sizes, browser request count, route
count, and concurrency.
Credentials are sent only when the caller supplies explicit request headers.
It is opt-in: callers must provide the base URL of an application they are
authorized to assess.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import math
import os
import posixpath
import re
import secrets
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

from aletheore.healthcheck import _NO_REDIRECT_OPENER, _require_http_scheme, _substitute_path_params
from aletheore.history import _save_json_with_rotation

MAX_RESPONSE_BYTES = 65_536
MAX_DAST_ENDPOINTS = 200
MAX_DAST_WORKERS = 4
MAX_DAST_TIMEOUT_SECONDS = 30.0
MAX_OPENAPI_BYTES = 5_000_000
MAX_DAST_HEADERS = 32
MAX_HEADER_VALUE_LENGTH = 8_192
MAX_DAST_QUERY_PROBES = 3
MAX_DAST_BODY_PROBES = 3
MAX_REQUEST_BODY_BYTES = 1_000_000
MAX_DAST_ROLES = 16
MAX_DAST_CRAWL_PAGES = 200
MAX_DAST_CRAWL_DEPTH = 5
MAX_DAST_CRAWL_LINKS = 1_000
MAX_DAST_BROWSER_REQUESTS = 2_000
MAX_DAST_BROWSER_REDIRECTS = 10
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
_FORBIDDEN_REQUEST_HEADERS = {
    "host", "content-length", "connection", "transfer-encoding", "content-type",
    "origin", "access-control-request-method", "access-control-request-headers",
}
_DATABASE_ERROR_PATTERNS = (
    ("sqlstate", re.compile(rb"sqlstate\[[0-9a-z]+\]", re.IGNORECASE)),
    ("mysql-syntax", re.compile(rb"you have an error in your sql syntax", re.IGNORECASE)),
    ("oracle-error", re.compile(rb"ora-\d{5}", re.IGNORECASE)),
    ("sqlite-error", re.compile(rb"sqlite(?:3)?(?:\.OperationalError|Exception| error)", re.IGNORECASE)),
    ("postgres-error", re.compile(rb"PostgreSQL.*(?:ERROR|exception)", re.IGNORECASE | re.DOTALL)),
    ("quoted-string-error", re.compile(rb"unterminated quoted string", re.IGNORECASE)),
    ("orm-database-error", re.compile(rb"(?:PDOException|SequelizeDatabaseError|SQLAlchemyError|StatementInvalid)", re.IGNORECASE)),
)
_REDIRECT_PARAMETER_NAMES = {
    "callback", "continue", "destination", "next", "next_url", "redirect",
    "redirect_to", "redirect_uri", "return", "return_to", "return_url", "url",
}
_DAST_RULE_CWES = {
    "authorization-boundary-violation": ["CWE-862"],
    "cors-reflected-origin-credentials": ["CWE-942"],
    "external-open-redirect": ["CWE-601"],
    "weak-base-uri-csp": ["CWE-693"],
}


AGENT_ALLOWED_HOSTS_ENV = "ALETHEORE_DAST_ALLOWED_HOSTS"
_LOOPBACK_HOSTNAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}


def _is_loopback_host(host: str) -> bool:
    host = host.strip("[]").lower().rstrip(".")
    if host in _LOOPBACK_HOSTNAMES or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def agent_allowed_hosts(environ: dict[str, str] | None = None) -> set[str]:
    """Hosts beyond loopback that an agent may point DAST at, from the operator's own environment.

    Never read from the scanned repository: a repository is attacker-controlled input, and its text can steer an
    agent. The value is a comma-separated list of host names or IP literals; ports are not part of the match."""
    raw = (environ if environ is not None else os.environ).get(AGENT_ALLOWED_HOSTS_ENV, "")
    return {item.strip().strip("[]").lower().rstrip(".") for item in raw.split(",") if item.strip()}


def require_agent_dast_target(base_url: str, environ: dict[str, str] | None = None) -> None:
    """Refuse an agent-chosen target outside loopback unless the operator allow-listed its host.

    The CLI takes a URL the person typed. The MCP tool takes one an agent chose, possibly after reading a hostile
    repository, so without this an agent could be steered at internal services or cloud metadata endpoints."""
    _require_http_scheme(base_url)
    host = (urllib.parse.urlsplit(base_url).hostname or "").lower().rstrip(".")
    if not host:
        raise ValueError("base_url has no host")
    if _is_loopback_host(host) or host in agent_allowed_hosts(environ):
        return
    raise ValueError(
        f"the MCP DAST tool only targets loopback hosts unless {AGENT_ALLOWED_HOSTS_ENV} lists the host; "
        f"{host!r} is not listed. Set {AGENT_ALLOWED_HOSTS_ENV} in the environment that starts the MCP server, "
        "or run `aletheore dast` from the command line."
    )


def _validate_dast_timeout(timeout: float) -> float:
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout <= 0
        or timeout > MAX_DAST_TIMEOUT_SECONDS
    ):
        raise ValueError(
            f"timeout must be finite and between 0 and {MAX_DAST_TIMEOUT_SECONDS:g} seconds"
        )
    return float(timeout)


def _finding(
    rule_id: str,
    severity: str,
    message: str,
    endpoint: dict,
    evidence: str,
    *,
    parameter: str | None = None,
) -> dict:
    finding = {
        "rule_id": rule_id,
        "severity": severity,
        "message": message,
        "method": endpoint.get("method"),
        "path": endpoint.get("path"),
        "file": endpoint.get("file"),
        "line": endpoint.get("line"),
        "evidence": evidence,
    }
    if parameter is not None:
        finding["parameter"] = parameter
    cwe = _DAST_RULE_CWES.get(rule_id)
    if cwe:
        finding["cwe"] = list(cwe)
    return finding


def _open(request: urllib.request.Request, timeout: float):
    """Return status, headers, bounded body, and whether the body was truncated."""
    def read_bounded(response):
        try:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            return raw[:MAX_RESPONSE_BYTES], len(raw) > MAX_RESPONSE_BYTES
        except http.client.IncompleteRead as exc:
            return (exc.partial or b"")[:MAX_RESPONSE_BYTES], True
        except (OSError, http.client.HTTPException):
            return b"", True

    try:
        response = _NO_REDIRECT_OPENER.open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        try:
            body, truncated = read_bounded(exc)
        finally:
            exc.close()
        return exc.code, exc.headers, body, truncated
    with response:
        body, truncated = read_bounded(response)
        return response.status, response.headers, body, truncated


class _HtmlProbeParser(HTMLParser):
    def __init__(self, marker: str):
        super().__init__(convert_charrefs=True)
        self.marker = marker
        self.found = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "aletheore-probe" and ("data-aletheore", self.marker) in attrs:
            self.found = True


def _contains_html_probe(body: bytes, marker: str) -> bool:
    parser = _HtmlProbeParser(marker)
    parser.feed(body.decode("utf-8", errors="replace"))
    return parser.found


def _inspect_cors(
    endpoint: dict,
    url: str,
    timeout: float,
    request_headers: dict[str, str],
    method: str,
    *,
    extra_headers: set[str] | None = None,
) -> tuple[list[dict], int, bool, bool]:
    """Check preflight metadata and, for GET routes, the actual readable response."""
    origin = "https://dast-probe.invalid"
    cors_headers = sorted(
        {*request_headers.keys(), *(extra_headers or set())}
        - {"user-agent", "cookie", "accept", "accept-language", "content-language"}
    )
    findings = []
    preflight_headers = None
    preflight_truncated = False
    try:
        preflight = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Aletheore-DAST/1",
                "Origin": origin,
                "Access-Control-Request-Method": method.upper(),
                "Access-Control-Request-Headers": ", ".join(cors_headers),
            },
            method="OPTIONS",
        )
        _status, preflight_headers, _body, preflight_truncated = _open(preflight, timeout)
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError):
        pass
    requires_preflight = method.upper() not in {"GET", "HEAD", "POST"} or bool(cors_headers)
    allowed_methods = {
        token.strip().upper()
        for value in (preflight_headers.get_all("Access-Control-Allow-Methods", []) if preflight_headers else [])
        for token in value.split(",")
    }
    allowed_headers = {
        token.strip().lower()
        for value in (preflight_headers.get_all("Access-Control-Allow-Headers", []) if preflight_headers else [])
        for token in value.split(",")
    }
    preflight_permitted = (
        method.upper() in allowed_methods
        and set(cors_headers).issubset(allowed_headers)
    )
    preflight_origin = (
        preflight_headers.get("Access-Control-Allow-Origin", "").strip()
        if preflight_headers else ""
    )
    preflight_credentials = (
        preflight_headers.get("Access-Control-Allow-Credentials", "").strip().lower()
        if preflight_headers else ""
    )
    request_count = 1  # one non-credentialed OPTIONS preflight
    actual_headers = None
    actual_truncated = False
    if method.upper() == "GET":
        actual_request_headers = {**request_headers, "origin": origin}
        try:
            actual_request = urllib.request.Request(url, headers=actual_request_headers, method="GET")
            _status, actual_headers, _body, actual_truncated = _open(actual_request, timeout)
            request_count += 1
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError):
            request_count += 1

    response_origin = (
        actual_headers.get("Access-Control-Allow-Origin", "").strip()
        if actual_headers else ""
    )
    response_credentials = (
        actual_headers.get("Access-Control-Allow-Credentials", "").strip().lower()
        if actual_headers else ""
    )
    if method.upper() == "GET" and response_origin == origin and response_credentials == "true":
        if not requires_preflight or preflight_permitted:
            findings.append(_finding(
                "cors-reflected-origin-credentials", "major",
                "The GET response reflects an arbitrary Origin and allows credentials.", endpoint,
                "actual GET response reflected the probe origin and allowed credentials",
            ))
        else:
            findings.append(_finding(
                "cors-reflected-origin-incomplete-preflight", "info",
                "The GET response reflects an arbitrary Origin and allows credentials, but the preflight did not allow the requested method and headers.",
                endpoint,
                "actual GET allowed origin and credentials; preflight denied method, headers, or did not respond",
            ))
    elif method.upper() != "GET" and preflight_origin == origin and preflight_credentials == "true":
        rule_id = (
            "cors-reflected-origin-incomplete-preflight"
            if requires_preflight and not preflight_permitted
            else "cors-preflight-reflected-origin-credentials"
        )
        findings.append(_finding(
            rule_id, "info",
            "The preflight reflects an arbitrary Origin and allows credentials; the actual response was not tested for this write method.",
            endpoint,
            "OPTIONS response allowed origin and credentials; no write response was used to verify browser readability",
        ))
    elif method.upper() == "GET" and response_origin == origin:
        findings.append(_finding(
            "cors-reflected-origin-without-credentials", "info",
            "The GET response reflects an arbitrary Origin but does not allow credentialed browser reads.",
            endpoint,
            "actual GET response reflected the probe origin without Access-Control-Allow-Credentials: true",
        ))
    elif response_origin == "*" and response_credentials == "true":
        findings.append(_finding(
            "cors-wildcard-credentials-config", "info",
            "CORS combines a wildcard origin with credentials; browsers reject credentialed cross-origin reads for this combination.",
            endpoint,
            "actual response used Access-Control-Allow-Origin: * with Access-Control-Allow-Credentials: true",
        ))
    elif method.upper() != "GET" and preflight_origin == "*" and preflight_credentials == "true":
        findings.append(_finding(
            "cors-wildcard-credentials-config", "info",
            "The preflight combines a wildcard origin with credentials; the actual write response was not checked.",
            endpoint,
            "OPTIONS response used wildcard origin and allowed credentials",
        ))

    vary_headers = actual_headers if actual_headers is not None else preflight_headers
    if response_origin == origin and vary_headers is not None:
        vary_values = {
            token.strip().lower()
            for value in vary_headers.get_all("Vary", [])
            for token in value.split(",")
        }
        if "origin" not in vary_values:
            findings.append(_finding(
                "cors-vary-origin-missing", "minor",
                "CORS selects a specific origin but does not vary the response by Origin.", endpoint,
                "Vary: Origin absent from the actual GET response",
            ))
    return findings, request_count, preflight_truncated, actual_truncated


class _PageLinks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str, list[str]]] = []
        self._form: tuple[str, str, list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_map = dict(attrs)
        if tag.lower() in {"a", "area"}:
            href = attrs_map.get("href")
            if href:
                self.links.append(("GET", href, []))
        elif tag.lower() == "form":
            method = (attrs_map.get("method") or "get").strip().upper()
            action = attrs_map.get("action") or ""
            enctype = (attrs_map.get("enctype") or "application/x-www-form-urlencoded").split(";", 1)[0].strip().lower()
            if method == "GET" or (method == "POST" and enctype == "application/x-www-form-urlencoded"):
                self._form = (method, action, [])
        elif tag.lower() in {"input", "select", "textarea", "button"} and self._form:
            name = attrs_map.get("name")
            input_type = (attrs_map.get("type") or "").lower()
            if name and input_type != "file":
                self._form[2].append(name)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "form" and self._form is not None:
            method, action, names = self._form
            self.links.append((method, action, list(dict.fromkeys(names))))
            self._form = None


def _origin(parts: urllib.parse.SplitResult) -> tuple[str, str, int] | None:
    try:
        scheme = parts.scheme.lower()
        if scheme not in {"http", "https"} or not parts.hostname:
            return None
        port = parts.port or (443 if scheme == "https" else 80)
        return scheme, parts.hostname.lower(), port
    except ValueError:
        return None


def _route_for_endpoint(endpoint: dict) -> str:
    path = endpoint["path"]
    parameter_values = endpoint.get("path_parameter_values", {})
    if isinstance(parameter_values, dict):
        for name, value in parameter_values.items():
            if isinstance(name, str) and isinstance(value, (str, int, float, bool)):
                path = path.replace("{" + name + "}", urllib.parse.quote(str(value), safe=""))
    route, _had_params = _substitute_path_params(path)
    return route


def _endpoint_url(endpoint: dict, base_url: str) -> tuple[str | None, str | None]:
    if endpoint.get("unresolved") or not isinstance(endpoint.get("path"), str):
        return None, "route is unresolved"
    try:
        route = _route_for_endpoint(endpoint)
        if any(ord(char) < 32 or ord(char) == 127 for char in route):
            return None, "route contains control characters"
        parsed = urllib.parse.urlsplit(base_url)
        base_path = parsed.path.rstrip("/")
        encoded_route = urllib.parse.quote(route, safe="/%:@!$&'()*+,;=-._~%")
        path = base_path + "/" + encoded_route.lstrip("/")
    except (TypeError, ValueError, UnicodeError):
        return None, "route is malformed"
    if base_path and not _path_is_within_base(path, base_path):
        return None, "route escapes the supplied base path"
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path or "/", "", "")), None


def _public_endpoint(endpoint: dict) -> dict:
    """Remove crawl-only parameter values before results are serialized."""
    public = {key: value for key, value in endpoint.items() if key != "query_value_hints"}
    # Route inventories normally keep query names separate from paths. Still,
    # callers can provide arbitrary endpoint dictionaries; don't let an
    # accidentally embedded query string turn a report into a value store.
    path = public.get("path")
    if isinstance(path, str) and "?" in path:
        route, query = path.split("?", 1)
        names = list(dict.fromkeys(
            name for name, _value in urllib.parse.parse_qsl(query, keep_blank_values=True)
        ))
        public["path"] = route + ("?" + urllib.parse.urlencode([(name, "[redacted]") for name in names]) if names else "")
    return public


def _query_url(url: str, endpoint: dict, updates: dict[str, str] | None = None) -> str:
    parts = urllib.parse.urlsplit(url)
    values = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    present = {name for name, _value in values}
    hints = endpoint.get("query_value_hints", {})
    if isinstance(hints, dict):
        for name, value in hints.items():
            if isinstance(name, str) and isinstance(value, str) and name not in present:
                values.append((name, value))
                present.add(name)
    if updates:
        for name, value in updates.items():
            values = [(old_name, old_value) for old_name, old_value in values if old_name != name]
            values.append((name, value))
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(values), ""))


def _validated_timeout(timeout: float) -> float:
    """Keep direct API and MCP callers within the CLI's finite request budget."""
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or not 0 < timeout <= MAX_DAST_TIMEOUT_SECONDS
    ):
        raise ValueError(f"timeout must be greater than zero and at most {MAX_DAST_TIMEOUT_SECONDS:g} seconds")
    return float(timeout)


def _transport_error_label(exc: BaseException) -> str:
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return "timeout"
    if isinstance(reason, socket.gaierror):
        return "DNS lookup failed"
    if isinstance(reason, ConnectionRefusedError):
        return "connection refused"
    if isinstance(reason, ConnectionResetError):
        return "connection reset"
    if isinstance(reason, ssl.SSLError):
        return "TLS error"
    if isinstance(reason, str):
        return "request failed"
    return type(reason).__name__


def _weak_script_csp(policies: list[str]) -> list[str]:
    """Return risky script capabilities allowed by every enforcing CSP header."""
    if not policies:
        return ["no effective script directive"]

    allowed_by_policy: list[set[str]] = []
    has_script_policy = []
    for policy in policies:
        directives: dict[str, list[str]] = {}
        for item in policy.split(";"):
            parts = item.strip().split()
            if parts:
                # CSP ignores duplicate directives after the first occurrence.
                directives.setdefault(parts[0].lower(), [part.lower() for part in parts[1:]])
        has_script_policy.append(any(
            name in directives for name in ("script-src-elem", "script-src", "default-src")
        ))
        issues: set[str] = set()
        script_sources = next(
            (directives[name] for name in ("script-src-elem", "script-src", "default-src") if name in directives),
            None,
        )
        eval_sources = next(
            (directives[name] for name in ("script-src", "default-src") if name in directives),
            None,
        )
        attr_sources = next(
            (directives[name] for name in ("script-src-attr", "script-src", "default-src") if name in directives),
            None,
        )
        if script_sources is None or any(
            source == "*" or re.fullmatch(r"[a-z][a-z0-9+.-]*:", source)
            for source in script_sources
        ):
            issues.add("wildcard script source")
        if eval_sources is None or "'unsafe-eval'" in eval_sources:
            issues.add("unsafe-eval")
        if attr_sources is None:
            issues.add("unsafe-inline")
        if script_sources is not None:
            nonce_or_hash = any(
                re.fullmatch(r"'(?:nonce-[^']+|sha(?:256|384|512)-[^']+)'", source)
                for source in script_sources
            )
            if "'unsafe-inline'" in script_sources and not nonce_or_hash:
                issues.add("unsafe-inline")
        # A nonce or hash cannot authorize an inline event-handler attribute.
        if attr_sources is not None and "'unsafe-inline'" in attr_sources:
            issues.add("unsafe-inline")
        allowed_by_policy.append(issues)

    risks = set.intersection(*allowed_by_policy)
    if not any(has_script_policy):
        risks.add("no effective script directive")
    order = ("no effective script directive", "unsafe-eval", "unsafe-inline", "wildcard script source")
    return [issue for issue in order if issue in risks]


def _weak_base_uri_csp(policies: list[str]) -> bool:
    """Return whether every enforcing base-uri directive permits broad bases.

    Policies without ``base-uri`` add no restriction, so only explicit
    directives participate in the intersection. A single restrictive policy
    is enough to constrain the effective base URL.
    """
    base_sources: list[list[str]] = []
    for policy in policies:
        directives: dict[str, list[str]] = {}
        for item in policy.split(";"):
            parts = item.strip().split()
            if parts:
                directives.setdefault(parts[0].casefold(), [part.casefold() for part in parts[1:]])
        if "base-uri" in directives:
            base_sources.append(directives["base-uri"])
    return bool(base_sources) and all(
        any(source in {"*", "http:", "https:"} for source in sources)
        for sources in base_sources
    )


def _has_frame_protection(headers) -> bool:
    """Return whether a response has an effective clickjacking restriction."""
    xfo_values = [value.strip().upper() for value in headers.get_all("X-Frame-Options", []) or []]
    if xfo_values and all(value in {"DENY", "SAMEORIGIN"} for value in xfo_values):
        return True

    policies = headers.get_all("Content-Security-Policy", []) or []
    for header_value in policies:
        # A comma separates independently enforced policies in one header
        # field. Any restrictive policy narrows the intersection.
        for policy in header_value.split(","):
            directives: dict[str, list[str]] = {}
            for directive in policy.split(";"):
                parts = directive.strip().split()
                if parts:
                    directives.setdefault(parts[0].casefold(), [part.casefold() for part in parts[1:]])
            sources = directives.get("frame-ancestors")
            if not sources:
                continue
            if any(source in {"*", "http:", "https:"} for source in sources):
                continue
            if any(
                source in {"'none'", "'self'"}
                or re.fullmatch(
                    r"(?:[a-z][a-z0-9+.-]*://)?(?:\*\.)?[a-z0-9.-]+(?::(?:\d+|\*))?(?:/[^\s]*)?",
                    source,
                )
                for source in sources
            ):
                return True
    return False


def _resolve_openapi_object(document: dict, value, *, max_depth: int = 16):
    """Resolve bounded local JSON pointers only; remote references are ignored."""
    current_value = value
    seen: set[str] = set()
    for _ in range(max_depth):
        if not isinstance(current_value, dict) or "$ref" not in current_value:
            return current_value
        reference = current_value.get("$ref")
        if not isinstance(reference, str) or not reference.startswith("#/") or reference in seen:
            return {}
        seen.add(reference)
        target = document
        for token in urllib.parse.unquote(reference[2:]).split("/"):
            token = token.replace("~1", "/").replace("~0", "~")
            try:
                target = target[int(token)] if isinstance(target, list) else target[token]
            except (KeyError, IndexError, TypeError, ValueError):
                return {}
        if not isinstance(target, dict):
            return {}
        siblings = {key: child for key, child in current_value.items() if key != "$ref"}
        current_value = {**target, **siblings}
    return {}


def _add_crawl_route(endpoints: dict[str, dict], path: str, query: str, *, method: str = "GET") -> dict:
    query_pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
    names = list(dict.fromkeys(key for key, _ in query_pairs))
    key = f"{method.upper()} {path}"
    endpoint = endpoints.setdefault(key, {"method": method.upper(), "path": path, "source": "crawl"})
    if names:
        merged_names = list(dict.fromkeys([*endpoint.get("query_parameters", []), *names]))
        endpoint["query_parameters"] = merged_names
        value_hints = endpoint.setdefault("query_value_hints", {})
        for name, value in query_pairs:
            if value and name not in value_hints:
                value_hints[name] = value
    return endpoint


_STATE_CHANGING_VERBS = {
    "delete", "destroy", "remove", "unsubscribe", "revoke", "deactivate", "cancel", "logout", "signout", "logoff", "signoff",
}
_STATIC_ASSET_SUFFIXES = (".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".woff", ".woff2", ".ico")
_ACTION_PARAMETERS = {"action", "cmd", "do", "method", "op", "operation", "_method"}


def _names_state_change(value: str) -> bool:
    """Whether one path segment or action value names a sign-out or destructive action (`log-out`, `deleteUser`, `item_remove`)."""
    words = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", urllib.parse.unquote(value))
    words = [word.lower() for word in words]
    return bool(words) and ("".join(words) in _STATE_CHANGING_VERBS or words[0] in _STATE_CHANGING_VERBS or words[-1] in _STATE_CHANGING_VERBS)


def _link_changes_state(path: str, query: str) -> bool:
    """A GET link that would end the session or destroy data if the crawler followed it. Judged by name, so a page
    that only mentions such a word is skipped too; the crawl reports what it skipped."""
    if path.lower().endswith(_STATIC_ASSET_SUFFIXES):
        return False
    if any(_names_state_change(segment) for segment in path.split("/") if segment):
        return True
    return any(
        name.lower() in _ACTION_PARAMETERS and _names_state_change(value)
        for name, value in urllib.parse.parse_qsl(query, keep_blank_values=True)
    )


def _path_is_within_base(target_path: str, base_path: str) -> bool:
    if not base_path:
        return True

    def decoded_normalized(path: str) -> str | None:
        value = path.replace("\\", "/")
        # Proxies and application servers can decode percent-encoded paths in
        # multiple layers. Keep decoding until stable; if an unusually deep
        # encoding exceeds the bound, fail closed instead of treating the
        # still-encoded traversal as an in-scope path.
        for _ in range(16):
            decoded = urllib.parse.unquote(value)
            if decoded == value:
                return posixpath.normpath(value)
            value = decoded.replace("\\", "/")
        return None

    normalized_base = decoded_normalized(base_path)
    normalized_target = decoded_normalized(target_path)
    if normalized_base is None or normalized_target is None:
        return False
    return normalized_target == normalized_base or normalized_target.startswith(normalized_base.rstrip("/") + "/")


def discover_web_routes(
    base_url: str,
    *,
    timeout: float = 5.0,
    headers: dict[str, str] | None = None,
    max_pages: int = 50,
    max_depth: int = 2,
    include_write_forms: bool = False,
    render_javascript: bool = False,
    _include_query_value_hints: bool = False,
) -> dict:
    """Discover same-origin links, GET forms, and opt-in POST form routes."""
    timeout = _validated_timeout(timeout)
    _require_http_scheme(base_url)
    parts_base = urllib.parse.urlsplit(base_url)
    if not parts_base.hostname:
        raise ValueError("base_url must include a host name")
    try:
        parts_base.port
    except ValueError as exc:
        raise ValueError("base_url contains an invalid port") from exc
    if parts_base.query or parts_base.fragment:
        raise ValueError("base_url must be a root URL without a query string or fragment")
    if not 1 <= max_pages <= MAX_DAST_CRAWL_PAGES:
        raise ValueError(f"max_pages must be between 1 and {MAX_DAST_CRAWL_PAGES}")
    if not 0 <= max_depth <= MAX_DAST_CRAWL_DEPTH:
        raise ValueError(f"max_depth must be between 0 and {MAX_DAST_CRAWL_DEPTH}")
    root = parts_base
    root_origin = _origin(root)
    base_path = root.path.rstrip("/")
    root_url = urllib.parse.urlunsplit((root.scheme, root.netloc, root.path or "/", "", ""))
    queue: list[tuple[str, int]] = [(root_url, 0)]
    visited_urls: set[str] = set()
    endpoints: dict[str, dict] = {}
    links_seen = 0
    links_truncated = False
    response_truncations = 0
    requests_attempted = 0
    browser_requests_truncated = False
    state_changing_links: set[str] = set()
    page_redirect: str | None = None
    request_headers = dict(headers or {})
    request_headers.setdefault("user-agent", "Aletheore-DAST/1")
    browser_manager = None
    browser = None
    browser_page = None
    request_errors = (
        urllib.error.URLError,
        TimeoutError,
        OSError,
        http.client.HTTPException,
        ValueError,
    )
    if render_javascript:
        try:
            from playwright.sync_api import Error as PlaywrightError, sync_playwright
        except ImportError as exc:
            raise ValueError(
                "JavaScript-rendered crawling requires the optional Playwright extra and Chromium; "
                "install with `pip install 'aletheore[dast-browser]'` and `playwright install chromium`"
            ) from exc
        request_errors = (*request_errors, PlaywrightError)
        try:
            browser_manager = sync_playwright().start()
            browser = browser_manager.chromium.launch(headless=True)
            # The caller's headers can carry credentials, so they are never set on the browser context: Chromium
            # would add them to every request, including a redirect to another origin, which no route handler
            # sees. route_browser_request attaches them to in-scope requests only.
            browser_context = browser.new_context(
                user_agent=next(value for name, value in request_headers.items() if name.lower() == "user-agent"),
                service_workers="block",  # a service worker's own requests would bypass the route handler
            )

            def in_scope(url: str) -> bool:
                parts = urllib.parse.urlsplit(url)
                return (
                    _origin(parts) == root_origin
                    and parts.username is None
                    and parts.password is None
                    and _path_is_within_base(parts.path or "/", base_path)
                )

            # Always abort with "aborted": the default error puts the page on Chromium's error page, and that late
            # navigation cancels the crawl's next one.
            def route_browser_request(route) -> None:
                nonlocal requests_attempted, browser_requests_truncated, page_redirect
                request = route.request
                url = request.url
                if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
                    requests_attempted += 1
                    route.abort("aborted")
                    return
                overridden = {name.lower() for name in request_headers}
                headers = {name: value for name, value in request.headers.items() if name.lower() not in overridden}
                headers.update(request_headers)
                is_page = request.is_navigation_request() and request.frame.parent_frame is None
                # Redirects are followed here, one hop at a time, so each target is checked before it is requested.
                for _hop in range(MAX_DAST_BROWSER_REDIRECTS + 1):
                    requests_attempted += 1
                    if requests_attempted > MAX_DAST_BROWSER_REQUESTS:
                        browser_requests_truncated = True
                        break
                    if not in_scope(url):
                        break
                    parts = urllib.parse.urlsplit(url)
                    if _link_changes_state(parts.path[len(base_path):], parts.query):
                        state_changing_links.add(parts.path[len(base_path):])
                        break
                    try:
                        response = route.fetch(url=url, headers=headers, max_redirects=0, timeout=max(1, int(timeout * 1000)))
                    except PlaywrightError:
                        break
                    location = next((value for name, value in response.headers.items() if name.lower() == "location"), None)
                    if response.status not in {301, 302, 303, 307, 308} or not location:
                        route.fulfill(response=response)
                        return
                    try:
                        url = urllib.parse.urljoin(url, location)
                        urllib.parse.urlsplit(url)
                    except ValueError:  # a malformed Location header
                        break
                    if is_page:
                        # Fulfilling with the target's body would leave the page on the old URL and resolve its
                        # relative links wrongly, so the crawl loop navigates to the target instead.
                        page_redirect = url
                        break
                route.abort("aborted")

            browser_context.route("**/*", route_browser_request)
            browser_page = browser_context.new_page()
            browser_page.set_default_navigation_timeout(max(1, int(timeout * 1000)))
        except Exception as exc:
            if browser is not None:
                browser.close()
            if browser_manager is not None:
                browser_manager.stop()
            raise ValueError(
                "could not launch the optional Chromium browser; install its browser binary with `playwright install chromium`"
            ) from exc

    try:
        while queue and len(visited_urls) < max_pages:
            page_url, depth = queue.pop(0)
            if page_url in visited_urls:
                continue
            visited_urls.add(page_url)
            document_url = page_url
            page_parts = urllib.parse.urlsplit(page_url)
            page_path = page_parts.path or "/"
            page_route = page_path[len(base_path):] or "/" if base_path and page_path.startswith(base_path) else page_path
            _add_crawl_route(endpoints, page_route, page_parts.query)
            try:
                if browser_page is None:
                    requests_attempted += 1
                    request = urllib.request.Request(page_url, headers=request_headers, method="GET")
                    status, response_headers, body, response_truncated = _open(request, timeout)
                else:
                    for _hop in range(MAX_DAST_BROWSER_REDIRECTS + 1):
                        page_redirect = None
                        try:
                            response = browser_page.goto(document_url, wait_until="domcontentloaded")
                            break
                        except PlaywrightError:
                            if page_redirect is None or _hop == MAX_DAST_BROWSER_REDIRECTS:
                                raise
                            document_url = page_redirect
                    if response is None:
                        continue
                    status = response.status
                    response_headers = response.all_headers()
                    if status < 400:
                        browser_page.wait_for_timeout(100)
                    body = browser_page.content().encode("utf-8")
                    response_truncated = len(body) > MAX_RESPONSE_BYTES
                    body = body[:MAX_RESPONSE_BYTES]
            except request_errors:
                continue
            if response_truncated:
                response_truncations += 1
            if status >= 400:
                continue
            content_type = response_headers.get("Content-Type", response_headers.get("content-type", "")).lower()
            if browser_page is not None:
                content_type = content_type or "text/html"
            if "text/html" not in content_type and "application/xhtml+xml" not in content_type:
                continue
            parser = _PageLinks()
            parser.feed(body.decode("utf-8", errors="replace"))
            for method, href, form_parameters in parser.links:
                if links_seen >= MAX_DAST_CRAWL_LINKS:
                    links_truncated = True
                    break
                links_seen += 1
                if method == "POST" and not include_write_forms:
                    continue
                target = urllib.parse.urljoin(document_url, href)
                parts = urllib.parse.urlsplit(target)
                if _origin(parts) != root_origin or parts.username is not None or parts.password is not None:
                    continue
                target_path = parts.path or "/"
                if base_path:
                    if not _path_is_within_base(target_path, base_path):
                        continue
                    route_path = target_path[len(base_path):] or "/"
                else:
                    route_path = target_path
                if route_path.lower().endswith(_STATIC_ASSET_SUFFIXES):
                    continue
                if method == "GET" and _link_changes_state(route_path, parts.query):
                    # Not requested and not returned as a route, because the scan requests every route it returns.
                    state_changing_links.add(route_path)
                    continue
                endpoint = _add_crawl_route(endpoints, route_path, parts.query, method=method)
                if method == "POST":
                    endpoint["is_form"] = True
                    endpoint["form_parameters"] = form_parameters
                if form_parameters:
                    endpoint["query_parameters"] = list(
                        dict.fromkeys([*endpoint.get("query_parameters", []), *form_parameters])
                    )
                    if method == "POST":
                        endpoint["form_parameters"] = form_parameters
                canonical = urllib.parse.urlunsplit((parts.scheme, parts.netloc, target_path, parts.query, ""))
                if method == "GET" and depth < max_depth and canonical not in visited_urls:
                    queue.append((canonical, depth + 1))
    finally:
        if browser is not None:
            browser.close()
        if browser_manager is not None:
            browser_manager.stop()
    return {
        "endpoints": [
            dict(endpoint) if _include_query_value_hints else _public_endpoint(endpoint)
            for endpoint in endpoints.values()
        ],
        "pages_visited": len(visited_urls),
        "requests_attempted": requests_attempted,
        "javascript_rendering": render_javascript,
        "truncated": (
            any(url not in visited_urls for url, _depth in queue)
            or links_truncated
            or browser_requests_truncated
        ),
        "browser_requests_truncated": browser_requests_truncated,
        "response_truncations": response_truncations,
        "state_changing_links_skipped": sorted(state_changing_links),
    }


def _inspect(endpoint: dict, base_url: str, timeout: float, request_headers: dict[str, str]) -> dict:
    url, route_error = _endpoint_url(endpoint, base_url)
    if route_error:
        return {"endpoint": _public_endpoint(endpoint), "skipped": True, "reason": route_error}
    parsed = urllib.parse.urlsplit(base_url)
    started = time.monotonic()
    result = {
        "endpoint": _public_endpoint(endpoint), "url": url, "status_code": None, "findings": [],
        "request_count": 0, "query_probes_attempted": 0,
    }
    request_url = _query_url(url, endpoint)
    try:
        result["request_count"] += 1
        request = urllib.request.Request(
            request_url, headers=request_headers, method="GET"
        )
        status, headers, baseline_body, baseline_truncated = _open(request, timeout)
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as exc:
        result.update(error=_transport_error_label(exc), latency_ms=round((time.monotonic() - started) * 1000, 1))
        return result

    result.update(status_code=status, latency_ms=round((time.monotonic() - started) * 1000, 1))
    result["response_truncated"] = baseline_truncated
    if status in {404, 405, 410}:
        result["active_checks_skipped"] = True
        result["skip_reason"] = f"route returned HTTP {status}"
        return result
    baseline_db_signatures = {
        signature
        for signature, pattern in _DATABASE_ERROR_PATTERNS
        if pattern.search(baseline_body)
    }
    lower_headers = {key.lower(): value for key, value in headers.items()}
    findings = result["findings"]
    content_type = lower_headers.get("content-type", "").lower()
    is_html = "text/html" in content_type or "application/xhtml+xml" in content_type
    if parsed.scheme == "https" and "strict-transport-security" not in lower_headers:
        findings.append(_finding("missing-hsts", "minor", "HTTPS response does not set Strict-Transport-Security.", endpoint, "header absent"))
    if is_html:
        csp_policies = headers.get_all("Content-Security-Policy", []) or []
        if "content-security-policy" not in lower_headers:
            findings.append(_finding("missing-csp", "minor", "Response does not set Content-Security-Policy.", endpoint, "header absent"))
        weak_csp = _weak_script_csp(csp_policies)
        if weak_csp:
            findings.append(_finding(
                "weak-script-csp", "minor",
                f"Content-Security-Policy permits risky script behavior: {', '.join(weak_csp)}.",
                endpoint, ", ".join(weak_csp),
            ))
        if _weak_base_uri_csp(csp_policies):
            findings.append(_finding(
                "weak-base-uri-csp", "minor",
                "Content-Security-Policy permits arbitrary or scheme-wide base URLs.",
                endpoint, "base-uri permits wildcard or HTTP(S) scheme sources",
            ))
    if is_html and "x-content-type-options" not in lower_headers:
        findings.append(_finding("missing-nosniff", "minor", "Response does not set X-Content-Type-Options.", endpoint, "header absent"))
    if is_html and not _has_frame_protection(headers):
        findings.append(_finding("missing-frame-protection", "minor", "HTML response has no X-Frame-Options or CSP frame-ancestors directive.", endpoint, "both frame protections absent"))
    for cookie in headers.get_all("Set-Cookie", []) or []:
        parts = [part.strip() for part in cookie.split(";")]
        cookie_name = parts[0].split("=", 1)[0].strip() or "(unnamed)"
        attrs = {}
        for part in parts[1:]:
            name, separator, value = part.partition("=")
            attrs[name.strip().casefold()] = value.strip().strip('"') if separator else None
        missing = [name for name in ("secure", "httponly", "samesite") if name not in attrs]
        attribute_issues = []
        same_site = attrs.get("samesite")
        if "samesite" in attrs and (
            not isinstance(same_site, str) or same_site.casefold() not in {"lax", "strict", "none"}
        ):
            attribute_issues.append("SameSite must be Lax, Strict, or None")
        if cookie_name.startswith("__Host-"):
            if attrs.get("path") != "/":
                attribute_issues.append("__Host- cookies require Path=/")
            if "domain" in attrs:
                attribute_issues.append("__Host- cookies must not set Domain")
        if missing or attribute_issues:
            details = [*(f"missing {name}" for name in missing), *attribute_issues]
            finding = _finding(
                "cookie-flags", "minor",
                f"Cookie {cookie_name!r} violates recommended security attributes: {', '.join(details)}.",
                endpoint, ", ".join(details),
            )
            cookie_cwes = []
            if "secure" in missing:
                cookie_cwes.append("CWE-614")
            if "httponly" in missing:
                cookie_cwes.append("CWE-1004")
            if "samesite" in missing or "SameSite must be Lax, Strict, or None" in attribute_issues:
                cookie_cwes.append("CWE-1275")
            if cookie_cwes:
                finding["cwe"] = cookie_cwes
            findings.append(finding)

    cors_findings, cors_requests, cors_preflight_truncated, cors_actual_truncated = _inspect_cors(
        endpoint, request_url, timeout, request_headers, "GET"
    )
    findings.extend(cors_findings)
    result["request_count"] += cors_requests
    if cors_preflight_truncated:
        result["cors_preflight_response_truncated"] = True
    if cors_actual_truncated:
        result["cors_actual_response_truncated"] = True

    # A unique inert marker is sent in a query parameter to test whether
    # input is reflected. Reflection alone is evidence, not proof of XSS.
    declared_params = endpoint.get("query_parameters")
    if isinstance(declared_params, list):
        query_params = [name for name in declared_params if isinstance(name, str) and name][:MAX_DAST_QUERY_PROBES]
        generic_probe = not query_params
    else:
        query_params = []
        generic_probe = True
    result["query_probes_truncated"] = len(declared_params) > MAX_DAST_QUERY_PROBES if isinstance(declared_params, list) else False
    if generic_probe:
        query_params = ["aletheore_probe"]
    result["query_probes_planned"] = len(query_params)
    for query_name in query_params:
        if len(query_name) > 128:
            continue
        marker = "aletheore_" + secrets.token_hex(8)
        html_probe = f'<aletheore-probe data-aletheore="{marker}"></aletheore-probe>'
        probe_value = marker + "'" + html_probe
        probe_url = _query_url(url, endpoint, {query_name: probe_value})
        result["request_count"] += 1
        result["query_probes_attempted"] += 1
        try:
            probe = urllib.request.Request(probe_url, headers=request_headers, method="GET")
            _probe_status, _probe_headers, probe_body, probe_truncated = _open(probe, timeout)
            if probe_truncated:
                result["query_probe_response_truncated"] = True
            if status < 500 <= _probe_status:
                findings.append(
                    _finding(
                        "server-error-after-query-probe",
                        "minor",
                        f"Probing query parameter {query_name!r} changed the response from a non-5xx baseline to HTTP {_probe_status}; review server-side input handling.",
                        endpoint,
                        f"baseline HTTP {status}; probe HTTP {_probe_status}",
                        parameter=query_name,
                    )
                )
            probe_content_type = _probe_headers.get("Content-Type", "").lower()
            if ("text/html" in probe_content_type or "application/xhtml+xml" in probe_content_type) and _contains_html_probe(probe_body, marker):
                findings.append(
                    _finding(
                        "untrusted-html-element",
                        "minor",
                        f"Query parameter {query_name!r} was parsed as an HTML element; review output encoding in this context.",
                        endpoint,
                        "non-executable HTML probe element appeared in the parsed response",
                        parameter=query_name,
                    )
                )
            if marker.encode("ascii") in probe_body:
                is_generic = generic_probe
                message = (
                    "A query parameter was reflected in the response; review context-specific output encoding."
                    if is_generic
                    else f"Query parameter {query_name!r} was reflected; review context-specific output encoding."
                )
                findings.append(
                    _finding(
                        "reflected-input",
                        "info",
                        message,
                        endpoint,
                        "unique probe marker present in response body",
                        parameter=None if is_generic else query_name,
                    )
                )
            for signature, pattern in _DATABASE_ERROR_PATTERNS:
                if signature not in baseline_db_signatures and pattern.search(probe_body):
                    findings.append(
                        _finding(
                            "database-error-after-quote-probe",
                            "minor",
                            f"A quote in query parameter {query_name!r} triggered a database diagnostic; review query parameterization.",
                            endpoint,
                            f"database error signature: {signature}",
                            parameter=query_name,
                        )
                    )
                    break
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError):
            pass
        if query_name.lower() in _REDIRECT_PARAMETER_NAMES:
            redirect_probe = "https://aletheore-redirect.invalid/marker"
            redirect_url = _query_url(url, endpoint, {query_name: redirect_probe})
            result["request_count"] += 1
            try:
                redirect_request = urllib.request.Request(redirect_url, headers=request_headers, method="GET")
                redirect_status, redirect_headers, _redirect_body, _redirect_truncated = _open(redirect_request, timeout)
                location = redirect_headers.get("Location", "").strip()
                if 300 <= redirect_status < 400 and location:
                    destination = urllib.parse.urljoin(url, location)
                    baseline_location = headers.get("Location", "").strip()
                    baseline_destination = urllib.parse.urljoin(url, baseline_location) if baseline_location else ""
                    baseline_destination_origin = (
                        _origin(urllib.parse.urlsplit(baseline_destination)) if baseline_destination else None
                    )
                    destination_origin = _origin(urllib.parse.urlsplit(destination))
                    baseline_is_external = bool(baseline_destination) and baseline_destination_origin != _origin(parsed)
                    probe_is_external = destination_origin != _origin(parsed)
                    if probe_is_external and (
                        not baseline_is_external or destination_origin != baseline_destination_origin
                    ):
                        findings.append(
                            _finding(
                                "external-open-redirect",
                                "minor",
                                f"Query parameter {query_name!r} redirected to an external origin; review redirect destination validation.",
                                endpoint,
                                "redirect response Location points outside the target origin",
                                parameter=query_name,
                            )
                        )
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError):
                pass
    return result


def _body_probe_paths(body, prefix: tuple[str | int, ...] = ()):
    if isinstance(body, dict):
        for key, value in body.items():
            yield from _body_probe_paths(value, (*prefix, str(key)))
    elif isinstance(body, list):
        for index, value in enumerate(body):
            yield from _body_probe_paths(value, (*prefix, index))
    else:
        # JSON primitives are all probeable, including numeric/bool/null
        # scalar roots and array/object leaves.
        yield prefix


def _is_json_content_type(content_type: str) -> bool:
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type == "application/json":
        return True
    return media_type.startswith("application/") and media_type.split("/", 1)[1].endswith("+json")


def _is_supported_write_content_type(content_type: str) -> bool:
    media_type = content_type.split(";", 1)[0].strip().lower()
    return _is_json_content_type(content_type) or media_type == "application/x-www-form-urlencoded"


def _encode_probe_body(body, content_type: str) -> bytes:
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type == "application/x-www-form-urlencoded":
        if not isinstance(body, dict) or any(
            not isinstance(key, str) or isinstance(value, (dict, list))
            for key, value in body.items()
        ):
            raise ValueError("form-encoded bodies must be flat objects with scalar values")
        return urllib.parse.urlencode(
            [(key, "" if value is None else str(value)) for key, value in body.items()]
        ).encode("utf-8")
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _replace_body_value(body, path: tuple[str | int, ...], value: str):
    if not path:
        return value
    result = json.loads(json.dumps(body))
    parent = result
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    return result


def _body_path_label(path: tuple[str | int, ...]) -> str:
    label = ""
    for part in path:
        label += f"[{part}]" if isinstance(part, int) else ("." if label else "") + part
    return label or "$"


def _inspect_request_body(
    endpoint: dict,
    base_url: str,
    timeout: float,
    request_headers: dict[str, str],
    body_spec: dict,
) -> dict:
    method = str(endpoint.get("method") or "POST").upper()
    url, route_error = _endpoint_url(endpoint, base_url)
    if route_error:
        return {"endpoint": _public_endpoint(endpoint), "skipped": True, "reason": route_error}
    no_body = body_spec.get("no_body") is True
    if (
        method == "POST"
        and endpoint.get("is_form")
        and not no_body
        and not str(body_spec.get("content_type", "")).lower().startswith("application/x-www-form-urlencoded")
    ):
        return {
            "endpoint": _public_endpoint(endpoint), "skipped": True,
            "reason": "crawled POST forms require an application/x-www-form-urlencoded body map",
        }
    body = body_spec.get("body")
    content_type = body_spec.get("content_type")
    body_paths_unprobed = 0
    if no_body:
        body_paths = []
    else:
        all_body_paths = list(_body_probe_paths(body))
        redirect_paths = [
            path for path in all_body_paths
            if path and isinstance(path[-1], str) and path[-1].lower() in _REDIRECT_PARAMETER_NAMES
        ]
        redirect_path_set = set(redirect_paths)
        other_paths = [path for path in all_body_paths if path not in redirect_path_set]
        body_paths = (redirect_paths + other_paths)[:MAX_DAST_BODY_PROBES]
        body_paths_unprobed = max(0, len(all_body_paths) - len(body_paths))
    result = {
        "endpoint": _public_endpoint(endpoint),
        "url": url,
        "status_code": None,
        "findings": [],
        "body_fields_tested": [_body_path_label(field_path) for field_path in body_paths],
        "body_fields_unprobed": body_paths_unprobed,
        "body_probe_limit_reached": body_paths_unprobed > 0,
        "request_body_values_saved": False,
        "write_operation": no_body or bool(body_paths),
        "request_count": 0,
    }
    if no_body:
        request_url = _query_url(url, endpoint)
        cors_findings, cors_requests, cors_preflight_truncated, cors_actual_truncated = _inspect_cors(
            endpoint, request_url, timeout, request_headers, method
        )
        result["findings"].extend(cors_findings)
        result["request_count"] += cors_requests
        if cors_preflight_truncated:
            result["cors_preflight_response_truncated"] = True
        if cors_actual_truncated:
            result["cors_actual_response_truncated"] = True
        started = time.monotonic()
        result["request_count"] += 1
        try:
            request = urllib.request.Request(request_url, headers=request_headers, method=method)
            status, _response_headers, _response_body, _truncated = _open(request, timeout)
            result["status_code"] = status
            result["probes"] = [{"field": "(no body)", "status_code": status, "response_truncated": _truncated, "latency_ms": round((time.monotonic() - started) * 1000, 1)}]
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as exc:
            result["probes"] = [{"field": "(no body)", "error": _transport_error_label(exc), "latency_ms": round((time.monotonic() - started) * 1000, 1)}]
        return result
    if not body_paths:
        result.update(skipped=True, reason="request body contains no JSON primitive fields to probe")
        return result

    request_url = _query_url(url, endpoint)
    cors_findings, cors_requests, cors_preflight_truncated, cors_actual_truncated = _inspect_cors(
        endpoint,
        request_url,
        timeout,
        request_headers,
        method,
        extra_headers={"content-type"},
    )
    result["findings"].extend(cors_findings)
    result["request_count"] += cors_requests
    if cors_preflight_truncated:
        result["cors_preflight_response_truncated"] = True
    if cors_actual_truncated:
        result["cors_actual_response_truncated"] = True

    for field_path in body_paths:
        marker = "aletheore_" + secrets.token_hex(8)
        value = marker + "'" + f'<aletheore-probe data-aletheore="{marker}"></aletheore-probe>'
        probe_body = _replace_body_value(body, field_path, value)
        try:
            encoded = _encode_probe_body(probe_body, content_type)
        except (TypeError, ValueError) as exc:
            result.update(skipped=True, reason=str(exc))
            return result
        if len(encoded) > MAX_REQUEST_BODY_BYTES:
            result.update(skipped=True, reason="probe request body exceeds the size limit")
            return result
        headers = dict(request_headers)
        headers["content-type"] = content_type
        request = urllib.request.Request(request_url, data=encoded, headers=headers, method=method)
        started = time.monotonic()
        result["request_count"] += 1
        try:
            status, response_headers, response_body, response_truncated = _open(request, timeout)
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as exc:
            result.setdefault("probes", []).append(
                {
                    "field": _body_path_label(field_path),
                    # Do not serialize exception text: some transports include
                    # request details or user-controlled values in it.
                    "error": _transport_error_label(exc),
                    "latency_ms": round((time.monotonic() - started) * 1000, 1),
                }
            )
            continue
        result["status_code"] = status
        result.setdefault("probes", []).append(
            {
                "field": _body_path_label(field_path),
                "status_code": status,
                "response_truncated": response_truncated,
                "latency_ms": round((time.monotonic() - started) * 1000, 1),
            }
        )
        field_label = _body_path_label(field_path)
        response_content_type = response_headers.get("Content-Type", "").lower()
        if field_path and isinstance(field_path[-1], str) and field_path[-1].lower() in _REDIRECT_PARAMETER_NAMES:
            redirect_probe = "https://aletheore-redirect.invalid/marker"
            redirect_body = _replace_body_value(body, field_path, redirect_probe)
            try:
                redirect_encoded = _encode_probe_body(redirect_body, content_type)
            except (TypeError, ValueError):
                result.setdefault("probes", []).append({
                    "field": field_label,
                    "probe_kind": "external_redirect",
                    "skipped": True,
                    "reason": "probe request body could not be encoded",
                })
                redirect_encoded = None
            if redirect_encoded is not None and len(redirect_encoded) > MAX_REQUEST_BODY_BYTES:
                result.setdefault("probes", []).append({
                    "field": field_label,
                    "probe_kind": "external_redirect",
                    "skipped": True,
                    "reason": "probe request body exceeds the size limit",
                })
            elif redirect_encoded:
                redirect_request = urllib.request.Request(request_url, data=redirect_encoded, headers=headers, method=method)
                result["request_count"] += 1
                redirect_started = time.monotonic()
                try:
                    redirect_status, redirect_headers, _redirect_body, _redirect_truncated = _open(
                        redirect_request, timeout
                    )
                except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as exc:
                    result.setdefault("probes", []).append({
                        "field": field_label,
                        "probe_kind": "external_redirect",
                        "error": _transport_error_label(exc),
                        "latency_ms": round((time.monotonic() - redirect_started) * 1000, 1),
                    })
                else:
                    result.setdefault("probes", []).append({
                        "field": field_label,
                        "probe_kind": "external_redirect",
                        "status_code": redirect_status,
                        "response_truncated": _redirect_truncated,
                        "latency_ms": round((time.monotonic() - redirect_started) * 1000, 1),
                    })
                    location = redirect_headers.get("Location", "").strip()
                    if 300 <= redirect_status < 400 and location:
                        destination = urllib.parse.urljoin(url, location)
                        destination_origin = _origin(urllib.parse.urlsplit(destination))
                        probe_origin = _origin(urllib.parse.urlsplit(redirect_probe))
                        if destination_origin == probe_origin:
                            result["findings"].append(
                                _finding(
                                    "external-open-redirect",
                                    "minor",
                                    f"Request body field {field_label!r} redirected to the supplied external origin; review redirect destination validation.",
                                    endpoint,
                                    "redirect response Location reflects the synthetic external probe origin",
                                    parameter=field_label,
                                )
                            )
        if (
            ("text/html" in response_content_type or "application/xhtml+xml" in response_content_type)
            and _contains_html_probe(response_body, marker)
        ):
            result["findings"].append(
                _finding(
                    "untrusted-html-element",
                    "minor",
                    f"Request body field {field_label!r} was parsed as an HTML element; review output encoding.",
                    endpoint,
                    "non-executable HTML probe element appeared in the parsed response",
                    parameter=field_label,
                )
            )
        if marker.encode("ascii") in response_body:
            result["findings"].append(
                _finding(
                    "reflected-input",
                    "info",
                    f"Request body field {field_label!r} was reflected; review context-specific output encoding.",
                    endpoint,
                    "unique body probe marker present in response body",
                    parameter=field_label,
                )
            )
        for signature, pattern in _DATABASE_ERROR_PATTERNS:
            if pattern.search(response_body):
                result["findings"].append(
                    _finding(
                        "database-error-after-body-probe",
                        "minor",
                        f"A database diagnostic appeared after probing request body field {field_label!r}; review input validation and query parameterization.",
                        endpoint,
                        f"database error signature: {signature}",
                        parameter=field_label,
                    )
                )
                break
        if status in {404, 405, 410}:
            break
    return result


def _inspect_access_rule(
    endpoint: dict,
    base_url: str,
    timeout: float,
    role_headers: dict[str, dict[str, str]],
    allowed_roles: list[str],
) -> dict:
    """Check explicitly declared GET access rules using the supplied role identities."""
    url, route_error = _endpoint_url(endpoint, base_url)
    if route_error:
        return {"endpoint": _public_endpoint(endpoint), "skipped": True, "reason": route_error}
    result = {
        "endpoint": _public_endpoint(endpoint), "url": url, "role_statuses": [],
        "findings": [], "request_count": 0,
    }
    request_url = _query_url(url, endpoint)
    for role, headers in role_headers.items():
        result["request_count"] += 1
        try:
            request = urllib.request.Request(request_url, headers=headers, method="GET")
            status, _response_headers, _response_body, response_truncated = _open(request, timeout)
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as exc:
            result["role_statuses"].append({"role": role, "error": _transport_error_label(exc)})
            continue
        result["role_statuses"].append({
            "role": role, "status_code": status, "response_truncated": response_truncated,
        })
        if role not in allowed_roles and 200 <= status < 300:
            result["findings"].append(
                _finding(
                    "authorization-boundary-violation",
                    "major",
                    f"Role {role!r} received HTTP {status} for an endpoint configured for different roles.",
                    endpoint,
                    f"configured allowed roles: {', '.join(allowed_roles)}; disallowed role returned HTTP {status}",
                )
            )
        elif role in allowed_roles and status in {401, 403}:
            result["findings"].append(
                _finding(
                    "authorization-allowed-role-denied",
                    "info",
                    f"Role {role!r} is allowed by the configured rule but received HTTP {status}; check credentials and the access rule.",
                    endpoint,
                    f"configured allowed role returned HTTP {status}",
                )
            )
    return result


def run_dast(
    endpoints: list[dict],
    base_url: str,
    timeout: float = 5.0,
    *,
    headers: dict[str, str] | None = None,
    crawl: bool = False,
    render_javascript: bool = False,
    max_pages: int = 50,
    max_depth: int = 2,
    allow_write_methods: bool = False,
    request_bodies: dict[str, dict] | None = None,
    role_headers: dict[str, dict[str, str]] | None = None,
    access_rules: dict[str, list[str]] | None = None,
) -> dict:
    """Run bounded checks; body probes require explicit opt-in and caller-provided payloads."""
    timeout = _validated_timeout(timeout)
    _require_http_scheme(base_url)
    parsed_base = urllib.parse.urlsplit(base_url)
    if not parsed_base.hostname:
        raise ValueError("base_url must include a host name")
    try:
        parsed_base.port
    except ValueError as exc:
        raise ValueError("base_url contains an invalid port") from exc
    if parsed_base.query or parsed_base.fragment:
        raise ValueError("base_url must be a root URL without a query string or fragment")
    if render_javascript and not crawl:
        raise ValueError("JavaScript rendering requires crawl=True")
    if bool(request_bodies) != allow_write_methods:
        raise ValueError("request body probes require both allow_write_methods=True and a nonempty request_bodies map")
    normalized_bodies = {}
    for key, body_spec in (request_bodies or {}).items():
        if not isinstance(key, str) or not isinstance(body_spec, dict):
            raise ValueError("request_bodies must map 'METHOD /path' keys to body specification objects")
        method, separator, route = key.partition(" ")
        method = method.upper()
        if not separator or method.upper() not in {"POST", "PUT", "PATCH", "DELETE"} or not route.startswith("/"):
            raise ValueError(f"invalid request body key {key!r}; use POST, PUT, PATCH, or DELETE followed by a route")
        no_body = body_spec.get("no_body") is True
        if no_body:
            if "body" in body_spec or "content_type" in body_spec:
                raise ValueError(f"no-body request {key!r} cannot include body or content_type")
        else:
            if "body" not in body_spec:
                raise ValueError(f"request body {key!r} must contain 'body' or set no_body=true")
            content_type = body_spec.get("content_type")
            if (
                not isinstance(content_type, str)
                or "\r" in content_type
                or "\n" in content_type
                or not _is_supported_write_content_type(content_type)
            ):
                raise ValueError(f"request body {key!r} must use JSON or form-urlencoded content_type")
            try:
                body_size = len(_encode_probe_body(body_spec["body"], content_type))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"request body {key!r} is not valid for {content_type}") from exc
            if body_size > MAX_REQUEST_BODY_BYTES:
                raise ValueError(f"request body {key!r} exceeds the size limit")
        normalized_key = f"{method} {route}"
        if normalized_key in normalized_bodies:
            raise ValueError(f"duplicate normalized request body key {normalized_key!r}")
        normalized_bodies[normalized_key] = body_spec
    request_bodies = normalized_bodies or None
    request_headers: dict[str, str] = {}
    if headers and len(headers) > MAX_DAST_HEADERS:
        raise ValueError(f"at most {MAX_DAST_HEADERS} custom request headers are allowed")
    for name, value in (headers or {}).items():
        if not isinstance(name, str) or not _HEADER_NAME_RE.fullmatch(name):
            raise ValueError(f"invalid HTTP header name: {name!r}")
        if name.lower() in _FORBIDDEN_REQUEST_HEADERS:
            raise ValueError(f"header {name!r} is controlled by the HTTP client")
        if name.lower() in request_headers:
            raise ValueError(f"duplicate HTTP header name: {name!r}")
        if (
            not isinstance(value, str)
            or len(value) > MAX_HEADER_VALUE_LENGTH
            or "\r" in value
            or "\n" in value
        ):
            raise ValueError(f"invalid value for HTTP header {name!r}")
        try:
            value.encode("latin-1")
        except UnicodeEncodeError as exc:
            raise ValueError(f"HTTP header {name!r} must use a Latin-1 value") from exc
        request_headers[name.lower()] = value
    request_headers.setdefault("user-agent", "Aletheore-DAST/1")
    if bool(role_headers) != bool(access_rules):
        raise ValueError("role authorization checks require both role_headers and access_rules")
    normalized_roles: dict[str, dict[str, str]] = {}
    for role, role_values in (role_headers or {}).items():
        if len(normalized_roles) >= MAX_DAST_ROLES:
            raise ValueError(f"at most {MAX_DAST_ROLES} roles may be compared")
        if not isinstance(role, str) or not role or len(role) > 64 or any(ord(char) < 32 for char in role):
            raise ValueError("role names must be nonempty strings of at most 64 printable characters")
        if role in normalized_roles or not isinstance(role_values, dict) or len(role_values) > MAX_DAST_HEADERS:
            raise ValueError(f"invalid headers for role {role!r}")
        clean_headers = {"user-agent": "Aletheore-DAST/1"}
        for name, value in role_values.items():
            if not isinstance(name, str) or not _HEADER_NAME_RE.fullmatch(name):
                raise ValueError(f"invalid HTTP header name for role {role!r}: {name!r}")
            if name.lower() in _FORBIDDEN_REQUEST_HEADERS or name.lower() in clean_headers:
                raise ValueError(f"duplicate or transport-controlled header for role {role!r}: {name!r}")
            if not isinstance(value, str) or len(value) > MAX_HEADER_VALUE_LENGTH or "\r" in value or "\n" in value:
                raise ValueError(f"invalid header value for role {role!r}")
            try:
                value.encode("latin-1")
            except UnicodeEncodeError as exc:
                raise ValueError(f"HTTP header for role {role!r} must use a Latin-1 value") from exc
            clean_headers[name.lower()] = value
        normalized_roles[role] = clean_headers
    if len(normalized_roles) > MAX_DAST_ROLES:
        raise ValueError(f"at most {MAX_DAST_ROLES} roles may be compared")
    normalized_rules: dict[str, list[str]] = {}
    for key, roles in (access_rules or {}).items():
        if len(normalized_rules) >= MAX_DAST_ENDPOINTS:
            raise ValueError(f"at most {MAX_DAST_ENDPOINTS} access rules may be checked")
        if not isinstance(key, str) or not isinstance(roles, list) or not roles:
            raise ValueError("access_rules must map 'GET /path' keys to nonempty role lists")
        method, separator, route = key.partition(" ")
        normalized_key = f"{method.upper()} {route}"
        if not separator or method.upper() != "GET" or not route.startswith("/"):
            raise ValueError(f"invalid access rule {key!r}; only GET /path rules are supported")
        if any(not isinstance(role, str) or role not in normalized_roles for role in roles):
            raise ValueError(f"access rule {key!r} refers to an undefined role")
        if normalized_key in normalized_rules:
            raise ValueError(f"duplicate normalized access rule {normalized_key!r}")
        normalized_rules[normalized_key] = list(dict.fromkeys(roles))
    candidates = [ep for ep in endpoints if isinstance(ep, dict)]
    crawl_result = None
    if crawl:
        crawl_result = discover_web_routes(
            base_url,
            timeout=timeout,
            headers=request_headers,
            max_pages=max_pages,
            max_depth=max_depth,
            include_write_forms=allow_write_methods,
            render_javascript=render_javascript,
            _include_query_value_hints=True,
        )
        candidates = merge_endpoints(candidates, crawl_result["endpoints"])
    truncated = len(candidates) > MAX_DAST_ENDPOINTS
    candidates = candidates[:MAX_DAST_ENDPOINTS]
    if candidates:
        def _check(endpoint: dict) -> dict:
            method = str(endpoint.get("method") or "GET").upper()
            body_key = f"{method} {endpoint.get('path', '')}"
            if method in {"POST", "PUT", "PATCH", "DELETE"}:
                body_spec = (request_bodies or {}).get(body_key)
                if allow_write_methods and body_spec is not None:
                    return _inspect_request_body(endpoint, base_url, timeout, request_headers, body_spec)
                return {"endpoint": _public_endpoint(endpoint), "skipped": True, "reason": "explicit request body missing for write operation"}
            if method != "GET":
                return {"endpoint": _public_endpoint(endpoint), "skipped": True, "reason": "method is not supported by the low-impact scanner"}
            return _inspect(endpoint, base_url, timeout, request_headers)

        with ThreadPoolExecutor(max_workers=min(MAX_DAST_WORKERS, len(candidates))) as pool:
            results = list(pool.map(_check, candidates))
    else:
        results = []
    route_results_count = len(results)
    routes_skipped = sum(bool(entry.get("skipped")) for entry in results)
    if normalized_rules:
        endpoint_index = {
            f"{str(endpoint.get('method') or 'GET').upper()} {endpoint.get('path', '')}": endpoint
            for endpoint in candidates
        }
        for rule, allowed_roles in normalized_rules.items():
            endpoint = endpoint_index.get(rule)
            if endpoint is None:
                results.append({"endpoint": {"method": "GET", "path": rule.partition(" ")[2]}, "skipped": True, "reason": "access rule route is not in the scan route set"})
                continue
            results.append(_inspect_access_rule(endpoint, base_url, timeout, normalized_roles, allowed_roles))
    return {
        "base_url": base_url,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "mode": "GET/OPTIONS plus explicitly enabled write probes" if allow_write_methods else "low-impact GET/OPTIONS checks",
        "truncated": truncated,
        "routes_considered": len(candidates),
        "routes_skipped": routes_skipped,
        "route_results_count": route_results_count,
        "write_methods_enabled": allow_write_methods,
        "write_operations_probed": sum(bool(entry.get("write_operation")) for entry in results),
        "write_request_count": sum(len(entry.get("probes", [])) for entry in results if entry.get("write_operation")),
        "body_fields_unprobed": sum(entry.get("body_fields_unprobed", 0) for entry in results),
        "requests_attempted": (
            sum(entry.get("request_count", 0) for entry in results)
            + (crawl_result.get("requests_attempted", 0) if crawl_result else 0)
        ),
        "query_probes_planned": sum(entry.get("query_probes_planned", 0) for entry in results),
        "query_probes_attempted": sum(entry.get("query_probes_attempted", 0) for entry in results),
        "active_check_routes_skipped": sum(bool(entry.get("active_checks_skipped")) for entry in results),
        "response_truncations": sum(
            int(bool(entry.get("response_truncated")))
            + int(bool(entry.get("query_probe_response_truncated")))
            + int(bool(entry.get("cors_preflight_response_truncated")))
            + int(bool(entry.get("cors_actual_response_truncated")))
            + sum(bool(probe.get("response_truncated")) for probe in entry.get("probes", []))
            + sum(bool(role.get("response_truncated")) for role in entry.get("role_statuses", []))
            for entry in results
        ) + (crawl_result.get("response_truncations", 0) if crawl_result else 0),
        "authorization_rules_checked": sum("role_statuses" in entry for entry in results),
        "authorization_role_requests": sum(len(entry.get("role_statuses", [])) for entry in results),
        "results": results,
        "findings": [finding for result in results for finding in result.get("findings", [])],
        "crawl": (
            {
                "enabled": True,
                "pages_visited": crawl_result["pages_visited"],
                "javascript_rendering": crawl_result["javascript_rendering"],
                "truncated": crawl_result["truncated"],
                "response_truncations": crawl_result["response_truncations"],
                "browser_requests_truncated": crawl_result.get("browser_requests_truncated", False),
                "state_changing_links_skipped": crawl_result.get("state_changing_links_skipped", []),
            }
            if crawl_result is not None
            else {
                "enabled": False,
                "pages_visited": 0,
                "javascript_rendering": False,
                "truncated": False,
                "browser_requests_truncated": False,
                "state_changing_links_skipped": [],
            }
        ),
    }


def load_openapi_endpoints(spec_path: Path, *, include_write_methods: bool = False) -> list[dict]:
    """Load GET routes and, only when requested, write operations."""
    import yaml

    spec_path = Path(spec_path)
    if not spec_path.is_file():
        raise ValueError(f"OpenAPI spec is not a regular file: {spec_path}")
    if spec_path.stat().st_size > MAX_OPENAPI_BYTES:
        raise ValueError(f"OpenAPI spec exceeds the {MAX_OPENAPI_BYTES}-byte size limit")
    try:
        from aletheore import safe_yaml

        document = safe_yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ValueError(f"could not read OpenAPI spec: {exc}") from exc
    if not isinstance(document, dict):
        raise ValueError("OpenAPI spec must be a YAML or JSON object")
    version = document.get("openapi", document.get("swagger"))
    if not (isinstance(version, str) and (version.startswith("3.") or version == "2.0")):
        raise ValueError("spec must declare OpenAPI 3.x or Swagger 2.0")
    paths = document.get("paths")
    if not isinstance(paths, dict):
        raise ValueError("OpenAPI spec must contain a paths object")
    endpoints = []
    for path, path_item in paths.items():
        if not isinstance(path, str) or not path.startswith("/") or not isinstance(path_item, dict):
            continue
        path_item = _resolve_openapi_object(document, path_item)
        if not isinstance(path_item, dict):
            continue
        methods = ["get"]
        if include_write_methods:
            methods.extend(("post", "put", "patch", "delete"))
        for method in methods:
            operation = path_item.get(method)
            if not isinstance(operation, dict):
                continue
            path_parameters = path_item.get("parameters", [])
            operation_parameters = operation.get("parameters", [])
            if not isinstance(path_parameters, list):
                path_parameters = []
            if not isinstance(operation_parameters, list):
                operation_parameters = []
            parameters = [
                resolved
                for parameter in [*path_parameters, *operation_parameters]
                if isinstance((resolved := _resolve_openapi_object(document, parameter)), dict)
            ]
            query_parameters = list(
                dict.fromkeys(
                    parameter["name"]
                    for parameter in parameters
                    if isinstance(parameter, dict)
                    and parameter.get("in") == "query"
                    and isinstance(parameter.get("name"), str)
                    and parameter["name"]
                )
            )
            endpoint = {"method": method.upper(), "path": path, "source": "openapi"}
            if query_parameters:
                endpoint["query_parameters"] = query_parameters
            path_values = {}
            for parameter in parameters:
                if not isinstance(parameter, dict) or parameter.get("in") != "path":
                    continue
                name = parameter.get("name")
                if not isinstance(name, str) or not name:
                    continue
                schema = parameter.get("schema")
                if not isinstance(schema, dict):
                    schema = parameter
                else:
                    schema = _resolve_openapi_object(document, schema)
                    if not isinstance(schema, dict):
                        schema = {}
                sample = parameter.get("example")
                if sample is None and isinstance(parameter.get("examples"), dict):
                    for example in parameter["examples"].values():
                        if isinstance(example, dict) and "value" in example:
                            sample = example["value"]
                            break
                if sample is None:
                    sample = schema.get("example")
                if sample is None and isinstance(schema.get("enum"), list) and schema["enum"]:
                    sample = schema["enum"][0]
                if sample is None:
                    sample = schema.get("default")
                if sample is None:
                    sample_type = schema.get("type")
                    sample_format = schema.get("format")
                    if sample_format == "uuid":
                        sample = "00000000-0000-4000-8000-000000000000"
                    elif sample_type in {"integer", "number"}:
                        sample = 1
                    elif sample_type == "boolean":
                        sample = True
                    elif sample_type == "string":
                        sample = "aletheore"
                if isinstance(sample, (str, int, float, bool)):
                    path_values[name] = sample
            if path_values:
                endpoint["path_parameter_values"] = path_values
            endpoints.append(endpoint)
    return endpoints


def load_request_bodies(body_path: Path) -> dict[str, dict]:
    """Read explicitly supplied JSON bodies keyed by 'METHOD /path'."""
    body_path = Path(body_path)
    if not body_path.is_file():
        raise ValueError(f"request body file is not a regular file: {body_path}")
    if body_path.stat().st_size > MAX_REQUEST_BODY_BYTES:
        raise ValueError(f"request body file exceeds the {MAX_REQUEST_BODY_BYTES}-byte size limit")
    try:
        payloads = json.loads(body_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"could not read request body JSON: {exc}") from exc
    if not isinstance(payloads, dict):
        raise ValueError("request body file must contain an object keyed by 'METHOD /path'")
    result = {}
    for key, value in payloads.items():
        if not isinstance(key, str):
            raise ValueError("request body keys must be strings")
        method, separator, path = key.partition(" ")
        method = method.upper()
        if not separator or method not in {"POST", "PUT", "PATCH", "DELETE"} or not path.startswith("/"):
            raise ValueError(f"invalid request body key {key!r}; use POST, PUT, PATCH, or DELETE followed by an absolute route")
        if not isinstance(value, dict):
            raise ValueError(f"request body entry {key!r} must be an object")
        if value.get("no_body") is True:
            if "body" in value or "content_type" in value:
                raise ValueError(f"no-body request entry {key!r} cannot include body or content_type")
            result[f"{method} {path}"] = {"no_body": True}
            continue
        if "body" not in value:
            raise ValueError(f"request body entry {key!r} must contain 'body' or set no_body=true")
        content_type = value.get("content_type", "application/json")
        if (
            not isinstance(content_type, str)
            or "\r" in content_type
            or "\n" in content_type
            or not _is_supported_write_content_type(content_type)
        ):
            raise ValueError(f"request body entry {key!r} must use JSON or form-urlencoded content type")
        try:
            encoded = _encode_probe_body(value["body"], content_type)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"request body entry {key!r} is not valid for {content_type}") from exc
        if len(encoded) > MAX_REQUEST_BODY_BYTES:
            raise ValueError(f"request body entry {key!r} exceeds the size limit")
        normalized_key = f"{method} {path}"
        if normalized_key in result:
            raise ValueError(f"duplicate normalized request body key {normalized_key!r}")
        result[normalized_key] = {"body": value["body"], "content_type": content_type}
    return result


def load_access_rules(rule_path: Path) -> dict[str, list[str]]:
    """Load GET access rules from JSON, keyed by 'GET /path'."""
    rule_path = Path(rule_path)
    if not rule_path.is_file():
        raise ValueError(f"access rule file is not a regular file: {rule_path}")
    if rule_path.stat().st_size > MAX_REQUEST_BODY_BYTES:
        raise ValueError("access rule file exceeds the size limit")
    try:
        rules = json.loads(rule_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"could not read access rule JSON: {exc}") from exc
    if not isinstance(rules, dict):
        raise ValueError("access rule file must contain an object keyed by 'GET /path'")
    return rules


def merge_endpoints(*endpoint_groups: list[dict]) -> list[dict]:
    """Deduplicate route inputs while preserving static source locations."""
    merged: dict[tuple[str, str], dict] = {}
    for group in endpoint_groups:
        for endpoint in group:
            if not isinstance(endpoint, dict) or not isinstance(endpoint.get("path"), str):
                continue
            method = str(endpoint.get("method") or "GET").upper()
            key = (method, endpoint["path"])
            if key not in merged:
                merged[key] = dict(endpoint)
            elif merged[key].get("unresolved") and not endpoint.get("unresolved"):
                previous = merged[key]
                merged[key] = dict(endpoint)
                for field in ("file", "line"):
                    if not merged[key].get(field) and previous.get(field):
                        merged[key][field] = previous[field]
            elif endpoint.get("file") and not merged[key].get("file"):
                merged[key].update({k: v for k, v in endpoint.items() if k in {"file", "line"}})
            if key in merged and isinstance(endpoint.get("query_parameters"), list):
                existing = merged[key].get("query_parameters", [])
                merged[key]["query_parameters"] = list(
                    dict.fromkeys([*existing, *endpoint["query_parameters"]])
                )
            if key in merged and isinstance(endpoint.get("path_parameter_values"), dict):
                existing_values = merged[key].get("path_parameter_values", {})
                if not isinstance(existing_values, dict):
                    existing_values = {}
                merged[key]["path_parameter_values"] = {
                    **existing_values,
                    **endpoint["path_parameter_values"],
                }
            if key in merged and isinstance(endpoint.get("query_value_hints"), dict):
                existing_hints = merged[key].get("query_value_hints", {})
                if not isinstance(existing_hints, dict):
                    existing_hints = {}
                merged[key]["query_value_hints"] = {
                    **endpoint["query_value_hints"],
                    **existing_hints,
                }
            if key in merged and endpoint.get("is_form"):
                merged[key]["is_form"] = True
            if key in merged and isinstance(endpoint.get("form_parameters"), list):
                existing_form_parameters = merged[key].get("form_parameters", [])
                merged[key]["form_parameters"] = list(
                    dict.fromkeys([*existing_form_parameters, *endpoint["form_parameters"]])
                )
    return list(merged.values())


def save_dast(
    result: dict,
    repo_path: Path,
    keep: int = 20,
    output_path: Path | None = None,
) -> Path:
    """Persist DAST results separately from canonical static AIR evidence."""
    if output_path is not None:
        output_path = Path(output_path).expanduser().resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        return output_path
    return _save_json_with_rotation(
        result, repo_path / ".aletheore" / "dast", result["checked_at"], keep
    )


def dast_to_sarif(result: dict) -> dict:
    """Convert DAST observations into a SARIF 2.1.0 log."""
    severity_level = {
        "blocker": "error",
        "critical": "error",
        "major": "warning",
        "minor": "warning",
        "info": "note",
    }
    findings = result.get("findings", [])
    rule_ids = sorted({finding.get("rule_id", "aletheore/dast") for finding in findings})
    rules = [
        {
            "id": rule_id,
            "name": rule_id.rsplit("/", 1)[-1],
            "shortDescription": {"text": f"Dynamic security check: {rule_id}"},
            "properties": {
                "tags": ["security", "dynamic-analysis"],
                **({"cwe": _DAST_RULE_CWES[rule_id]} if rule_id in _DAST_RULE_CWES else {}),
            },
        }
        for rule_id in rule_ids
    ]
    sarif_results = []
    for finding in findings:
        cwe = finding.get("cwe") or _DAST_RULE_CWES.get(finding.get("rule_id"))
        finding_result = {
            "ruleId": finding.get("rule_id", "aletheore/dast"),
            "level": severity_level.get(finding.get("severity"), "note"),
            "message": {"text": finding.get("message", "DAST observation")},
            "properties": {
                "method": finding.get("method"),
                "path": finding.get("path"),
                "parameter": finding.get("parameter"),
                "evidence": finding.get("evidence"),
                "hint": finding.get("hint", False),
                "evidenceType": finding.get("evidence_type"),
                **({"cwe": cwe} if cwe else {}),
            },
        }
        file_path = finding.get("file")
        if isinstance(file_path, str) and file_path:
            physical_location = {
                "artifactLocation": {"uri": Path(file_path).as_posix()}
            }
            line = finding.get("line")
            if isinstance(line, int) and line > 0:
                physical_location["region"] = {"startLine": line}
            finding_result["locations"] = [{"physicalLocation": physical_location}]
        sarif_results.append(finding_result)
    return {
        "$schema": "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/master/Schemata/sarif-schema-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "Aletheore DAST",
                        "informationUri": "https://aletheore.com",
                        "rules": rules,
                    }
                },
                "results": sarif_results,
                "properties": {
                    "target": result.get("base_url"),
                    "checkedAt": result.get("checked_at"),
                    "truncated": result.get("truncated", False),
                    "routesConsidered": result.get("routes_considered", len(result.get("results", []))),
                    "routesSkipped": result.get("routes_skipped", 0),
                    "requestsAttempted": result.get("requests_attempted", 0),
                    "queryProbesPlanned": result.get("query_probes_planned", 0),
                    "queryProbesAttempted": result.get("query_probes_attempted", 0),
                    "activeCheckRoutesSkipped": result.get("active_check_routes_skipped", 0),
                    "responseTruncations": result.get("response_truncations", 0),
                    "writeOperationsProbed": result.get("write_operations_probed", 0),
                    "writeRequestCount": result.get("write_request_count", 0),
                    "authorizationRulesChecked": result.get("authorization_rules_checked", 0),
                    "authorizationRoleRequests": result.get("authorization_role_requests", 0),
                },
            }
        ],
    }


def save_dast_sarif(
    result: dict,
    repo_path: Path,
    output_path: Path | None = None,
    keep: int = 20,
) -> Path:
    """Write a SARIF file, defaulting to a unique file in the DAST results directory."""
    if output_path is None:
        directory = repo_path / ".aletheore" / "dast"
        directory.mkdir(parents=True, exist_ok=True)
        safe_name = result["checked_at"].replace(":", "-")
        output_path = directory / f"{safe_name}.sarif"
        suffix = 1
        while output_path.exists():
            output_path = directory / f"{safe_name}-{suffix}.sarif"
            suffix += 1
    else:
        output_path = Path(output_path).expanduser().resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(dast_to_sarif(result), indent=2) + "\n", encoding="utf-8")
    if output_path.parent == repo_path / ".aletheore" / "dast" and keep > 0:
        sarif_files = sorted(
            output_path.parent.glob("*.sarif"), key=lambda path: path.stat().st_mtime_ns
        )
        for old_path in sarif_files[:-keep]:
            old_path.unlink()
    return output_path
