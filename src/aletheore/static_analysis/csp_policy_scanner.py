"""Native parsing of Content-Security-Policy values in HTML meta elements."""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path
import re

from aletheore.safe_io import read_bytes_or_none
from aletheore.scope_filter import is_test_path
from aletheore.scanner.graph import _iter_source_files
from aletheore.static_analysis.native_file_cache import cached_findings

_HTML_SUFFIXES = {".html", ".htm"}
_POLICY_SUFFIXES = {
    ".c", ".cc", ".cpp", ".cs", ".go", ".h", ".hpp", ".java", ".js", ".jsx",
    ".json", ".kt", ".php", ".properties", ".py", ".rb", ".rs", ".swift", ".toml",
    ".ts", ".tsx", ".yml", ".yaml",
}
_HASH_SOURCES = ("'sha256-", "'sha384-", "'sha512-")
_HEADER_DIRECTIVE = re.compile(
    r"(?i)\bcontent-security-policy\s*:\s*(?:\"(?P<double>[^\"\r\n]*)\"|'(?P<single>[^'\r\n]*)'|(?P<plain>[^\r\n#]+))"
)
_HEADER_CALL = re.compile(
    r"(?i)\b(?:setheader|appendheader|header|set|append)\s*\(\s*(?P<keyq>[\"'])content-security-policy(?P=keyq)\s*,\s*(?P<valueq>[\"'])(?P<policy>.*?)(?P=valueq)"
)
_HEADER_ASSIGN = re.compile(
    r"(?i)(?:\[\s*)?(?P<keyq>[\"'])content-security-policy(?P=keyq)\s*\]?\s*=\s*(?P<valueq>[\"'])(?P<policy>.*?)(?P=valueq)"
)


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


def _source_policies(source: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for line_number, line in enumerate(source.splitlines(), 1):
        stripped = line.lstrip()
        if stripped.startswith(("//", "#", "/*", "*", "<!--")):
            continue
        for pattern in (_HEADER_DIRECTIVE, _HEADER_CALL, _HEADER_ASSIGN):
            match = pattern.search(line)
            if match is None:
                continue
            if "plain" in match.groupdict() and match.group("plain") is not None:
                value = match.group("plain")
            elif "double" in match.groupdict() and match.group("double") is not None:
                value = match.group("double")
            elif "single" in match.groupdict() and match.group("single") is not None:
                value = match.group("single")
            else:
                value = match.group("policy")
            policy = value.strip().rstrip(",); ").strip("\"")
            if policy:
                found.append((line_number, policy))
                break
    return found


def _weak_directives(policy: str, *, allow_frame_ancestors: bool = True) -> list[str]:
    """Return script or framing directives whose sources are broadly unsafe."""
    directives: dict[str, list[str]] = {}
    for raw in policy.split(";"):
        parts = raw.strip().split()
        if parts:
            # CSP ignores later occurrences of the same directive.
            directives.setdefault(parts[0].casefold(), [item.casefold() for item in parts[1:]])

    checked: list[tuple[str, list[str]]] = []
    for name in ("script-src", "script-src-elem", "script-src-attr"):
        if name in directives:
            checked.append((name, directives[name]))
    # default-src remains the fallback for script-src (including eval) and
    # script-src-attr when only script-src-elem is present. The latter only
    # replaces the policy for <script> elements.
    if "script-src" not in directives and "default-src" in directives:
        checked.append(("default-src", directives["default-src"]))
    # Browsers ignore frame-ancestors in a policy declared by an HTML meta
    # element. Do not report that ineffective directive as an active weak
    # framing policy.
    if allow_frame_ancestors and "frame-ancestors" in directives:
        checked.append(("frame-ancestors", directives["frame-ancestors"]))

    weak: list[str] = []
    for name, sources in checked:
        broad_sources = {"*", "http:", "https:"}
        if name == "script-src-elem" or name == "script-src" and "script-src-elem" not in directives:
            broad_sources.add("data:")
        elif name == "default-src" and "script-src-elem" not in directives:
            # A specific element directive blocks the default fallback for
            # script elements, where data: would otherwise enable script URLs.
            broad_sources.add("data:")
        broad_source = any(source in broad_sources for source in sources)
        eval_enabled = "'unsafe-eval'" in sources
        inline_enabled = "'unsafe-inline'" in sources
        if name == "script-src-attr":
            # Nonces and hashes do not authorize inline event-handler
            # attributes, so they cannot make unsafe-inline harmless here.
            nonce_or_hash = False
        else:
            nonce_or_hash = any(
                source.startswith(_HASH_SOURCES)
                or source.startswith("'nonce-") and any(marker in source for marker in ("${", "{{", "<%", "#{"))
                for source in sources
            )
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
            "This Content-Security-Policy directive allows a weak script or framing source "
            f"({', '.join(directives)}). Restrict script sources and disable unsafe inline or eval behavior."
        ),
    }


def _analyze_policy_file(path: Path, relative: str) -> tuple[list[dict], str | None]:
    seen: set[tuple[str, int, tuple[str, ...]]] = set()
    suffix = path.suffix.casefold()
    source = read_bytes_or_none(path)
    if source is None:
        return [], "file was unreadable"
    decoded = source.decode("utf-8", errors="replace")
    if suffix in _HTML_SUFFIXES:
        try:
            parser = _PolicyElements()
            parser.feed(decoded)
            parser.close()
        except (RecursionError, ValueError):
            return [], "HTML did not parse cleanly for CSP analysis"
        policies = parser.policies
    else:
        policies = _source_policies(decoded)
    findings: list[dict] = []
    for line, policy in policies:
        directives = _weak_directives(policy, allow_frame_ancestors=suffix not in _HTML_SUFFIXES)
        identity = (relative, line, tuple(directives))
        if directives and identity not in seen:
            seen.add(identity)
            findings.append(_finding(relative, line, directives))
    return findings, None


def check_csp_policies(repo_path: Path) -> dict:
    repo = Path(repo_path).resolve()
    suffixes = _HTML_SUFFIXES | _POLICY_SUFFIXES
    jobs = [(path, path.relative_to(repo).as_posix()) for path in _iter_source_files(repo)
            if path.suffix.casefold() in suffixes]
    result = cached_findings(
        repo, kind="static_csp_policies", module_file=__file__, jobs=jobs,
        analyze=_analyze_policy_file, failure_label="CSP policy",
        dependency_files=(str(Path(__file__).parents[1] / "scope_filter.py"),),
    )
    result["findings"].sort(key=lambda item: (item["path"], item["line"], item["weak_directives"]))
    return result
