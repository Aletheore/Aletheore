"""Runtime access to shared language/framework taint models.

The YAML registry is also consumed by the Semgrep rule materializer. Keeping
graph source detection on that same data prevents the two scanner paths from
drifting as framework coverage changes.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml


@lru_cache(maxsize=1)
def _runtime_models() -> dict:
    path = Path(__file__).with_name("taint_models.yaml")
    document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    models = document.get("runtime_models")
    if not isinstance(models, dict):
        raise ValueError(f"taint model registry has no runtime_models mapping: {path}")
    return models


def _language_key(language: str) -> str:
    key = language.casefold()
    if key in {"javascript", "typescript", "js", "ts"}:
        return "javascript"
    if key in {"c", "cpp", "c++"}:
        return "c_cpp"
    return key


def request_source_text(language: str, text: str, framework: str | None = None) -> bool:
    """Return whether text contains a modeled request or external input source.

    When framework is absent, every framework model for the language is
    included. This suits graph callers that know a handler is reachable but
    do not have reliable framework metadata.
    """
    models = _runtime_models().get(_language_key(language), {})
    selected = [models.get("common", [])]
    if framework is not None:
        selected.append(models.get(framework.casefold().replace("-", "_"), []))
        selected.append(models.get(f"{framework.casefold().replace('-', '_')}-parameters", []))
    else:
        selected.extend(patterns for name, patterns in models.items()
                        if name != "common"
                        and not name.endswith("-parameters")
                        and not name.endswith("-sanitizers")
                        and name not in {"path-canonicalizers", "path-containment-guards", "sanitizer-receivers"})
    return any(re.search(pattern, text, re.IGNORECASE)
               for patterns in selected for pattern in patterns)


def is_sensitive_value_text(text: str) -> bool:
    """Return whether source text or a binding name denotes a credential-like value."""
    models = _runtime_models().get("sensitive-data-in-logs", {})
    return any(re.search(pattern, text, re.IGNORECASE) for pattern in models.get("value-patterns", []))


def is_sensitive_request_source(language: str, text: str) -> bool:
    """Return whether a modeled external source carries an obvious secret or full body."""
    if not request_source_text(language, text):
        return False
    models = _runtime_models().get("sensitive-data-in-logs", {})
    body_sources = models.get("body-sources", {}).get(_language_key(language), [])
    return is_sensitive_value_text(text) or any(re.search(pattern, text, re.IGNORECASE) for pattern in body_sources)


def is_framework_handler_parameter_source(language: str, text: str, framework: str | None) -> bool:
    """Model request-bound handler parameters that carry values into the graph.

    FastAPI treats ordinary handler parameters as request fields unless they
    are framework services or dependency-injected values. Django supplies its
    request object directly to a view. Other frameworks must use their more
    explicit source models or matched route parameter names.
    """
    if not isinstance(framework, str) or not framework:
        return False
    language_key = _language_key(language)
    framework_key = framework.casefold().replace("-", "_")
    if language_key == "javascript":
        request_names = {
            "express": {"req", "request"},
            "fastify": {"req", "request"},
            "koa": {"ctx", "context"},
            "hono": {"c", "ctx", "context"},
        }.get(framework_key, set())
        match = re.match(r"^\s*(?:\.\.\.)?([A-Za-z_$][\w$]*)\b", text)
        return bool(match and match.group(1) in request_names)
    if language_key == "go":
        context_types = {
            "net_http": {"http.Request", "Request"},
            "net/http": {"http.Request", "Request"},
            "go_net_http": {"http.Request", "Request"},
            "chi": {"http.Request", "Request"},
            "gorilla_mux": {"http.Request", "Request"},
            "httprouter": {"http.Request", "Request"},
            "go_zero": {"http.Request", "Request"},
            "gin": {"gin.Context", "Context"},
            "echo": {"echo.Context", "Context"},
            "fiber": {"fiber.Ctx", "Ctx"},
        }.get(framework_key, set())
        match = re.match(r"^\s*([A-Za-z_]\w*)\s+\*?([\w.]+)\b", text)
        return bool(match and match.group(2) in context_types)
    if language_key == "java":
        if framework_key not in {"spring", "spring_boot", "servlet", "jaxrs"}:
            return False
        return bool(re.search(r"\b(?:javax|jakarta)\.servlet\.http\.HttpServletRequest\b|\bHttpServletRequest\b", text))
    if language_key == "kotlin":
        if framework_key not in {"spring", "spring_boot", "servlet", "jaxrs"}:
            return False
        return bool(re.search(r"\b(?:javax|jakarta)\.servlet\.http\.HttpServletRequest\b|\bHttpServletRequest\b", text))
    if language_key == "csharp":
        if framework_key not in {"aspnet", "aspnet_attribute", "aspnet_minimal"}:
            return False
        return bool(re.search(r"\b(?:Microsoft\.AspNetCore\.Http\.)?HttpRequest\b", text))
    if language_key == "php":
        if framework_key not in {"laravel", "symfony"}:
            return False
        return bool(re.search(
            r"\b(?:Illuminate\\Http\\Request|Symfony\\Component\\HttpFoundation\\Request|Request)\s+\$[A-Za-z_]\w*\b",
            text,
        ))
    if language_key == "swift":
        if framework_key == "vapor":
            return bool(re.search(r"\b(?:Vapor\.)?Request\b", text))
        if framework_key == "kitura":
            return bool(re.search(r"\bRouterRequest\b", text))
    if language_key != "python":
        return False
    if framework_key == "django":
        return bool(re.match(r"^\s*(?:\*{0,2})?(?:request|req)\b", text))
    if framework_key not in {"fastapi", "starlette"}:
        return False
    name_match = re.match(r"^\s*(?:\*{0,2})?([A-Za-z_$][\w$]*)\b", text)
    if name_match and name_match.group(1) in {"self", "cls"}:
        return False
    if re.search(r"\b(?:Depends|Security)\s*\(", text):
        return False
    if re.search(r"\b(?:BackgroundTasks|\w*Response)\b", text):
        return False
    return True


def framework_destructured_parameter_paths(language: str, framework: str | None) -> tuple[tuple[str, ...], ...]:
    """Return shared model paths exposed by destructured route-handler parameters."""
    if not isinstance(framework, str) or not framework:
        return ()
    models = _runtime_models().get(_language_key(language), {})
    framework_key = framework.casefold().replace("-", "_")
    configured = models.get("destructured-handler-sources", {}).get(framework_key, [])
    if not isinstance(configured, list):
        return ()
    paths = []
    for item in configured:
        if not isinstance(item, str):
            continue
        parts = tuple(part for part in item.split(".") if part)
        if parts:
            paths.append(parts)
    return tuple(paths)


def is_numeric_sanitizer(language: str, name: str, receiver: str = "") -> bool:
    """Check a numeric conversion against the language-specific sanitizer model."""
    models = _runtime_models().get(_language_key(language), {})
    if name not in models.get("numeric-sanitizers", []):
        return False
    receiver_models = models.get("sanitizer-receivers", {}).get(name)
    if receiver_models is None:
        return True
    return receiver.rsplit(".", 1)[-1] in receiver_models


def is_path_sanitizer(language: str, name: str) -> bool:
    """Check a path containment or canonicalization helper from the shared registry."""
    models = _runtime_models().get(_language_key(language), {})
    return name.casefold() in {item.casefold() for item in models.get("path-sanitizers", [])}


def is_html_sanitizer(language: str, name: str) -> bool:
    """Return whether a fully qualified call is a modeled HTML sanitizer."""
    models = _runtime_models().get(_language_key(language), {})
    normalized = name.casefold()
    return any(
        normalized == item.casefold() or normalized.endswith("." + item.casefold())
        for item in models.get("html-sanitizers", [])
    )


def is_path_containment_guard(language: str, name: str) -> bool:
    """Check a modeled branch-sensitive path containment primitive."""
    models = _runtime_models().get(_language_key(language), {})
    return name.casefold() in {item.casefold() for item in models.get("path-containment-guards", [])}


def is_path_canonicalizer(language: str, name: str) -> bool:
    """Check whether a call resolves filesystem path components in this language."""
    models = _runtime_models().get(_language_key(language), {})
    return name.casefold() in {item.casefold() for item in models.get("path-canonicalizers", [])}


def is_sql_output_sanitizer(language: str, name: str) -> bool:
    """Return whether a call writes SQL-escaped text to its output buffer."""
    models = _runtime_models().get(_language_key(language), {})
    return name.casefold() in {item.casefold() for item in models.get("sql-output-sanitizers", [])}


def is_header_log_sanitizer(language: str, name: str) -> bool:
    """Check whether a call name is modeled for removing header/log controls."""
    models = _runtime_models().get(_language_key(language), {})
    normalized = name.casefold()
    return any(
        normalized == item.casefold() or normalized.endswith("." + item.casefold())
        for item in models.get("header-log-sanitizers", [])
    )


def is_ldap_filter_sanitizer(language: str, name: str) -> bool:
    """Check whether a call escapes an LDAP filter assertion value."""
    models = _runtime_models().get(_language_key(language), {})
    normalized = name.casefold()
    return any(
        normalized == item.casefold() or normalized.endswith("." + item.casefold())
        for item in models.get("ldap-filter-sanitizers", [])
    )


def is_structured_json_source(language: str, text: str) -> bool:
    """Return whether an expression represents a client-controlled JSON document."""
    models = _runtime_models().get(_language_key(language), {})
    return any(
        re.fullmatch(pattern, text, re.IGNORECASE)
        for pattern in models.get("structured-json-sources", [])
    )

