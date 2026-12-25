"""Tree-sitter supplement for JWT expiry hints obscured by source comments."""

from __future__ import annotations

from pathlib import Path
from collections.abc import Iterable

import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from aletheore.static_analysis.native_file_cache import cached_findings
from aletheore.safe_io import read_bytes_or_none

_JS = Language(tree_sitter_javascript.language())
_TS = Language(tree_sitter_typescript.language_typescript())
_TSX = Language(tree_sitter_typescript.language_tsx())
_JAVA = Language(tree_sitter_java.language())
_JS_EXTENSIONS = {".js": _JS, ".jsx": _JS, ".mjs": _JS, ".cjs": _JS,
                  ".ts": _TS, ".mts": _TS, ".cts": _TS, ".tsx": _TSX}
_JAVA_EXTENSIONS = {".java": _JAVA}
_RULE_ID = "jwt-inline-claims-missing-expiry-hint"
_MESSAGE = (
    "This JWT signing call uses claims without a visible expiration. Review whether "
    "the token needs an explicit finite lifetime."
)


def _text(source: bytes, node: Node | None) -> str:
    return "" if node is None else source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(node: Node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.children))


def _has_comment(node: Node) -> bool:
    return any("comment" in child.type for child in _walk(node))


def _object_has_key(source: bytes, node: Node, names: set[str]) -> bool:
    for child in node.named_children:
        if child.type == "pair":
            key = child.child_by_field_name("key")
            if _text(source, key).strip("\"'`") in names:
                return True
        elif child.type in {"shorthand_property_identifier", "property_identifier"}:
            if _text(source, child) in names:
                return True
    return False


def _javascript_missing_expiry(source: bytes, relative: str, tree: Node) -> list[dict]:
    found = []
    for node in _walk(tree):
        if node.type != "call_expression":
            continue
        function = node.child_by_field_name("function")
        if function is None or function.type != "member_expression":
            continue
        receiver = _text(source, function.child_by_field_name("object"))
        method = _text(source, function.child_by_field_name("property"))
        if receiver not in {"jwt", "jsonwebtoken"} or method != "sign":
            continue
        arguments = node.child_by_field_name("arguments")
        args = list(arguments.named_children) if arguments is not None else []
        payload = next((arg for arg in args if arg.type == "object"), None)
        if payload is None or not _has_comment(node):
            continue
        if _object_has_key(source, payload, {"exp"}):
            continue
        options = args[2] if len(args) > 2 else None
        if options is not None and options.type == "object" and _object_has_key(source, options, {"expiresIn"}):
            continue
        found.append(_finding(relative, node.start_point.row + 1))
    return found


def _java_jjwt_missing_expiry(source: bytes, relative: str, tree: Node) -> list[dict]:
    found = []
    for node in _walk(tree):
        if node.type != "method_invocation" or _text(source, node.child_by_field_name("name")) != "compact":
            continue
        chain = [part for part in _walk(node) if part.type == "method_invocation"]
        if not any(
            _text(source, part.child_by_field_name("name")) == "builder"
            and _text(source, part.child_by_field_name("object")) == "Jwts"
            for part in chain
        ):
            continue
        if not _has_comment(node):
            continue
        has_expiry = False
        for part in chain:
            method = _text(source, part.child_by_field_name("name"))
            if method in {"expiration", "setExpiration"}:
                has_expiry = True
                break
            if method == "claim":
                args = part.child_by_field_name("arguments")
                first = next(iter(args.named_children), None) if args is not None else None
                if _text(source, first).strip("\"'") in {"exp", "Claims.EXPIRATION"}:
                    has_expiry = True
                    break
        if not has_expiry:
            found.append(_finding(relative, node.start_point.row + 1))
    return found


def _finding(relative: str, line: int) -> dict:
    return {
        "tool": "semgrep",
        "rule_id": _RULE_ID,
        "severity": "info",
        "type": "security",
        "category": "security",
        "cwe": ["CWE-613"],
        "confidence": "LOW",
        "hint": True,
        "path": relative,
        "line": line,
        "message": _MESSAGE,
    }


def _analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_bytes_or_none(path)
    if source is None:
        return [], "source file could not be read"
    language = _JS_EXTENSIONS.get(path.suffix.lower()) or _JAVA_EXTENSIONS.get(path.suffix.lower())
    if language is None:
        return [], None
    try:
        tree = Parser(language).parse(source)
    except (ValueError, RecursionError) as exc:
        return [], f"source parse failed ({type(exc).__name__})"
    if path.suffix.lower() in _JAVA_EXTENSIONS:
        return _java_jjwt_missing_expiry(source, relative, tree.root_node), None
    return _javascript_missing_expiry(source, relative, tree.root_node), None


def check_jwt_expiry_comments(repo_path: Path, scanned_paths: Iterable[str] | None = None) -> dict:
    repo = Path(repo_path).resolve()
    extensions = set(_JS_EXTENSIONS) | set(_JAVA_EXTENSIONS)
    candidates = []
    if scanned_paths is None:
        candidates = [path for path in repo.rglob("*") if path.is_file() and not path.is_symlink()]
    else:
        for value in scanned_paths:
            if not isinstance(value, str) or not value:
                continue
            path = Path(value)
            if not path.is_absolute():
                path = repo / path
            if path.is_symlink():
                continue
            try:
                path = path.resolve()
                path.relative_to(repo)
            except (OSError, ValueError):
                continue
            if path.is_file():
                candidates.append(path)
    unique_candidates = sorted(set(candidates))
    jobs = [
        (path, path.relative_to(repo).as_posix())
        for path in unique_candidates
        if path.suffix.lower() in extensions
    ]
    return cached_findings(
        repo,
        kind="jwt-expiry-comment-proof",
        module_file=__file__,
        jobs=jobs,
        analyze=_analyze,
        failure_label="JWT expiry comment analysis",
    )
