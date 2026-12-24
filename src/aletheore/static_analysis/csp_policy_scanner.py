"""Native parsing of Content-Security-Policy values in HTML meta elements."""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

from aletheore.safe_io import read_bytes_or_none
from aletheore.scope_filter import is_test_path
from aletheore.scanner.graph import _iter_source_files

_MAX_HTML_BYTES = 1_000_000
_HTML_SUFFIXES = {".html", ".htm"}
_HASH_SOURCES = ("'sha256-", "'sha384-", "'sha512-")


class _PolicyElements(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.policies: list[tuple[int, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() != "meta":
            return
        values = {key.casefold(): value or "" for key, value in attrs}
        if values.get("http-equiv", "").strip().casefold() != "content-security-policy":
            return
        policy = values.get("content", "").strip()
        if policy:
            self.policies.append((self.getpos()[0], policy))


def _weak_directives(policy: str) -> list[str]:
    """Return script or framing directives whose sources are broadly unsafe."""
    directives: dict[str, list[str]] = {}
    for raw in policy.split(";"):
        parts = raw.strip().split()
        if parts:
            # CSP ignores later occurrences of the same directive.
            directives.setdefault(parts[0].casefold(), [item.casefold() for item in parts[1:]])

    checked: list[tuple[str, list[str]]] = []
    for name in ("script-src", "script-src-elem"):
        if name in directives:
            checked.append((name, directives[name]))
    if "script-src" not in directives and "script-src-elem" not in directives and "default-src" in directives:
        checked.append(("default-src", directives["default-src"]))
    if "frame-ancestors" in directives:
        checked.append(("frame-ancestors", directives["frame-ancestors"]))

    weak: list[str] = []
    for name, sources in checked:
        broad_source = any(source == "*" or source in {"http:", "https:"} for source in sources)
        eval_enabled = "'unsafe-eval'" in sources
        inline_enabled = "'unsafe-inline'" in sources
        nonce_or_hash = any(source.startswith("'nonce-") or source.startswith(_HASH_SOURCES) for source in sources)
        if broad_source or eval_enabled or inline_enabled and not nonce_or_hash:
            weak.append(name)
    return weak


def _finding(relative: str, line: int, directives: list[str]) -> dict:
    return {
        "tool": "aletheore_csp_policy",
        "rule_id": "csp-weak-policy",
        "rule_name": "Content Security Policy has a broad script or framing source",
        "severity": "warning",
        "type": "security",
        "category": "security",
        "cwe": ["CWE-693"],
        "confidence": "MEDIUM",
        "test_code": is_test_path(relative),
        "path": relative,
        "line": line,
        "evidence_type": "parsed_security_policy",
        "weak_directives": directives,
        "message": (
            "This Content-Security-Policy directive allows a broad script or framing source "
            f"({', '.join(directives)}). Restrict it to trusted origins or nonce/hash sources."
        ),
    }


def check_csp_policies(repo_path: Path) -> dict:
    findings: list[dict] = []
    skipped: list[str] = []
    seen: set[tuple[str, int, tuple[str, ...]]] = set()
    for path in _iter_source_files(repo_path):
        if path.suffix.casefold() not in _HTML_SUFFIXES:
            continue
        relative = path.relative_to(repo_path).as_posix()
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append(f"{relative}: file was unreadable")
            continue
        if len(source) > _MAX_HTML_BYTES:
            skipped.append(f"{relative}: HTML file exceeded the {_MAX_HTML_BYTES}-byte CSP parsing limit")
            continue
        try:
            parser = _PolicyElements()
            parser.feed(source.decode("utf-8", errors="replace"))
            parser.close()
        except (RecursionError, ValueError):
            skipped.append(f"{relative}: HTML did not parse cleanly for CSP analysis")
            continue
        for line, policy in parser.policies:
            directives = _weak_directives(policy)
            identity = (relative, line, tuple(directives))
            if directives and identity not in seen:
                seen.add(identity)
                findings.append(_finding(relative, line, directives))
    findings.sort(key=lambda item: (item["path"], item["line"], item["weak_directives"]))
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
