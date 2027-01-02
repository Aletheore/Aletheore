"""Tree-sitter supplement for JWT expiry hints obscured by source comments."""

from __future__ import annotations

from pathlib import Path
from collections.abc import Iterable

import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_kotlin
import tree_sitter_c_sharp
import tree_sitter_go
import tree_sitter_php
import tree_sitter_python
import tree_sitter_ruby
import tree_sitter_rust
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from aletheore.static_analysis.native_file_cache import cached_findings
from aletheore.safe_io import read_bytes_or_none

_JS = Language(tree_sitter_javascript.language())
_TS = Language(tree_sitter_typescript.language_typescript())
_TSX = Language(tree_sitter_typescript.language_tsx())
_JAVA = Language(tree_sitter_java.language())
_KOTLIN = Language(tree_sitter_kotlin.language())
_CSHARP = Language(tree_sitter_c_sharp.language())
_GO = Language(tree_sitter_go.language())
_PHP = Language(tree_sitter_php.language_php())
_PYTHON = Language(tree_sitter_python.language())
_RUBY = Language(tree_sitter_ruby.language())
_RUST = Language(tree_sitter_rust.language())
_JS_EXTENSIONS = {".js": _JS, ".jsx": _JS, ".mjs": _JS, ".cjs": _JS,
                  ".ts": _TS, ".mts": _TS, ".cts": _TS, ".tsx": _TSX}
_JAVA_EXTENSIONS = {".java": _JAVA}
_KOTLIN_EXTENSIONS = {".kt": _KOTLIN, ".kts": _KOTLIN}
_CSHARP_EXTENSIONS = {".cs": _CSHARP}
_PYTHON_EXTENSIONS = {".py": _PYTHON}
_GO_EXTENSIONS = {".go": _GO}
_RUST_EXTENSIONS = {".rs": _RUST}
_RUBY_EXTENSIONS = {".rb": _RUBY}
_PHP_EXTENSIONS = {".php": _PHP}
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


def _kotlin_jjwt_missing_expiry(source: bytes, relative: str, tree: Node) -> list[dict]:
    found = []
    for node in _walk(tree):
        if node.type != "call_expression":
            continue
        callee = next((child for child in node.named_children if child.type == "navigation_expression"), None)
        arguments = next((child for child in node.named_children if child.type == "value_arguments"), None)
        if callee is None or arguments is None or not _has_comment(node):
            continue
        callee_parts = callee.named_children
        if not callee_parts:
            continue
        method = _text(source, callee_parts[-1])
        if method != "compact":
            continue
        chain = [part for part in _walk(node) if part.type == "call_expression"]
        if not any(
            (parts := next((child for child in part.named_children if child.type == "navigation_expression"), None))
            is not None
            and len(parts.named_children) >= 2
            and _text(source, parts.named_children[-2]) == "Jwts"
            and _text(source, parts.named_children[-1]) == "builder"
            for part in chain
        ):
            continue
        has_expiry = False
        for part in chain:
            parts = next((child for child in part.named_children if child.type == "navigation_expression"), None)
            call_args = next((child for child in part.named_children if child.type == "value_arguments"), None)
            if parts is None or not parts.named_children:
                continue
            name = _text(source, parts.named_children[-1])
            values = [child for child in call_args.named_children if "comment" not in child.type] if call_args else []
            if name in {"expiration", "setExpiration"}:
                has_expiry = True
                break
            if name == "claim" and values and _text(source, values[0]).strip("\"'") in {"exp", "Claims.EXPIRATION"}:
                has_expiry = True
                break
        if not has_expiry:
            found.append(_finding(relative, node.start_point.row + 1))
    return found


def _csharp_missing_expiry(source: bytes, relative: str, tree: Node) -> list[dict]:
    found = []
    for node in _walk(tree):
        if node.type != "object_creation_expression":
            continue
        type_node = node.child_by_field_name("type")
        arguments = node.child_by_field_name("arguments")
        if type_node is None or _text(source, type_node).rsplit(".", 1)[-1] != "JwtSecurityToken":
            continue
        if arguments is None or not _has_comment(node):
            continue
        has_expiry = any(
            item.type == "argument"
            and item.child_by_field_name("name") is not None
            and _text(source, item.child_by_field_name("name")) == "expires"
            for item in arguments.named_children
        )
        if not has_expiry:
            found.append(_finding(relative, node.start_point.row + 1))
    return found


def _python_missing_expiry(source: bytes, relative: str, tree: Node) -> tuple[list[dict], str | None]:
    if tree.has_error:
        return [], "Python source did not parse cleanly"
    found = []
    for node in _walk(tree):
        if node.type != "call":
            continue
        function = node.child_by_field_name("function")
        if function is None or function.type != "attribute":
            continue
        if (
            _text(source, function.child_by_field_name("object")) not in {"jwt", "JWT"}
            or _text(source, function.child_by_field_name("attribute")) != "encode"
            or not _has_comment(node)
        ):
            continue
        arguments = node.child_by_field_name("arguments")
        payload = next((item for item in arguments.named_children if item.type == "dictionary"), None) if arguments else None
        if payload is not None and not _object_has_key(source, payload, {"exp"}):
            found.append(_finding(relative, node.start_point.row + 1))
    return found, None


def _go_has_exp_claim(source: bytes, literal: Node) -> bool:
    return any(
        node.type == "keyed_element"
        and _text(source, node.child_by_field_name("key")).strip("\"'`") in {"exp", "ExpiresAt"}
        for node in _walk(literal)
    )


def _go_missing_expiry(source: bytes, relative: str, tree: Node) -> tuple[list[dict], str | None]:
    if tree.has_error:
        return [], "Go source did not parse cleanly"
    found = []
    for node in _walk(tree):
        if node.type != "call_expression" or not _has_comment(node):
            continue
        function = node.child_by_field_name("function")
        if function is None or _text(source, function).rsplit(".", 1)[-1] != "NewWithClaims":
            continue
        arguments = node.child_by_field_name("arguments")
        values = arguments.named_children if arguments is not None else []
        if len(values) < 2:
            continue
        claims = next((item for item in _walk(values[1]) if item.type == "composite_literal"), None)
        if claims is None or _text(source, claims.child_by_field_name("type")).rsplit(".", 1)[-1] not in {
            "MapClaims", "RegisteredClaims", "StandardClaims",
        }:
            continue
        if not _go_has_exp_claim(source, claims):
            found.append(_finding(relative, node.start_point.row + 1))
    return found, None


def _rust_has_exp_claim(source: bytes, claims: Node) -> bool:
    return any(
        node.type == "field_initializer"
        and _text(source, node.child_by_field_name("field")) in {"exp", "exp:", "ExpiresAt"}
        for node in _walk(claims)
    )


def _rust_missing_expiry(source: bytes, relative: str, tree: Node) -> tuple[list[dict], str | None]:
    if tree.has_error:
        return [], "Rust source did not parse cleanly"
    found = []
    for node in _walk(tree):
        if node.type != "call_expression" or not _has_comment(node):
            continue
        function = node.child_by_field_name("function")
        if function is None or _text(source, function).rsplit("::", 1)[-1] != "encode":
            continue
        arguments = node.child_by_field_name("arguments")
        values = arguments.named_children if arguments is not None else []
        claims = next((item for arg in values for item in _walk(arg) if item.type == "struct_expression"), None)
        if claims is None or not _text(source, claims.child_by_field_name("name")).endswith("Claims"):
            continue
        if not _rust_has_exp_claim(source, claims):
            found.append(_finding(relative, node.start_point.row + 1))
    return found, None


def _ruby_has_exp_claim(source: bytes, claims: Node) -> bool:
    for pair in (item for item in claims.named_children if item.type == "pair"):
        key = pair.child_by_field_name("key")
        if _text(source, key).strip("\"' :") == "exp":
            return True
    return False


def _ruby_missing_expiry(source: bytes, relative: str, tree: Node) -> tuple[list[dict], str | None]:
    if tree.has_error:
        return [], "Ruby source did not parse cleanly"
    found = []
    for node in _walk(tree):
        if node.type != "call" or not _has_comment(node):
            continue
        if (
            _text(source, node.child_by_field_name("receiver")) not in {"jwt", "JWT"}
            or _text(source, node.child_by_field_name("method")) != "encode"
        ):
            continue
        arguments = node.child_by_field_name("arguments")
        values = arguments.named_children if arguments is not None else []
        claims = next((item for item in values if item.type == "hash"), None)
        if claims is not None and not _ruby_has_exp_claim(source, claims):
            found.append(_finding(relative, node.start_point.row + 1))
    return found, None


def _php_has_exp_claim(source: bytes, claims: Node) -> bool:
    for pair in (item for item in _walk(claims) if item.type == "array_element_initializer"):
        values = pair.named_children
        key = _text(source, values[0]).strip("\"' ") if values else ""
        if key == "exp":
            return True
    return False


def _php_missing_expiry(source: bytes, relative: str, tree: Node) -> tuple[list[dict], str | None]:
    if tree.has_error:
        return [], "PHP source did not parse cleanly"
    found = []
    for node in _walk(tree):
        if node.type != "scoped_call_expression" or not _has_comment(node):
            continue
        scope = _text(source, node.child_by_field_name("scope")).rsplit("\\", 1)[-1]
        if scope.casefold() != "jwt" or _text(source, node.child_by_field_name("name")).casefold() != "encode":
            continue
        arguments = node.child_by_field_name("arguments")
        values = arguments.named_children if arguments is not None else []
        claims = next((item for arg in values for item in _walk(arg) if item.type == "array_creation_expression"), None)
        if claims is not None and not _php_has_exp_claim(source, claims):
            found.append(_finding(relative, node.start_point.row + 1))
    return found, None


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
    suffix = path.suffix.lower()
    language = (
        _JS_EXTENSIONS.get(suffix)
        or _JAVA_EXTENSIONS.get(suffix)
        or _KOTLIN_EXTENSIONS.get(suffix)
        or _CSHARP_EXTENSIONS.get(suffix)
        or _PYTHON_EXTENSIONS.get(suffix)
        or _GO_EXTENSIONS.get(suffix)
        or _RUST_EXTENSIONS.get(suffix)
        or _RUBY_EXTENSIONS.get(suffix)
        or _PHP_EXTENSIONS.get(suffix)
    )
    if language is None:
        return [], None
    try:
        tree = Parser(language).parse(source)
    except (ValueError, RecursionError) as exc:
        return [], f"source parse failed ({type(exc).__name__})"
    if suffix in _JAVA_EXTENSIONS:
        return _java_jjwt_missing_expiry(source, relative, tree.root_node), None
    if suffix in _KOTLIN_EXTENSIONS:
        return _kotlin_jjwt_missing_expiry(source, relative, tree.root_node), None
    if suffix in _CSHARP_EXTENSIONS:
        return _csharp_missing_expiry(source, relative, tree.root_node), None
    if suffix in _PYTHON_EXTENSIONS:
        return _python_missing_expiry(source, relative, tree.root_node)
    if suffix in _GO_EXTENSIONS:
        return _go_missing_expiry(source, relative, tree.root_node)
    if suffix in _RUST_EXTENSIONS:
        return _rust_missing_expiry(source, relative, tree.root_node)
    if suffix in _RUBY_EXTENSIONS:
        return _ruby_missing_expiry(source, relative, tree.root_node)
    if suffix in _PHP_EXTENSIONS:
        return _php_missing_expiry(source, relative, tree.root_node)
    return _javascript_missing_expiry(source, relative, tree.root_node), None


def check_jwt_expiry_comments(repo_path: Path, scanned_paths: Iterable[str] | None = None) -> dict:
    repo = Path(repo_path).resolve()
    extensions = (
        set(_JS_EXTENSIONS) | set(_JAVA_EXTENSIONS) | set(_KOTLIN_EXTENSIONS) | set(_CSHARP_EXTENSIONS)
        | set(_PYTHON_EXTENSIONS) | set(_GO_EXTENSIONS) | set(_RUST_EXTENSIONS) | set(_RUBY_EXTENSIONS)
        | set(_PHP_EXTENSIONS)
    )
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
    unique_candidates = sorted(set(candidates), key=lambda path: path.as_posix())  # the same order on Windows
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
