"""Hint when sibling format parsers visibly use different input caps."""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files
from aletheore.static_analysis.native_file_cache import cached_findings

_MAX_FILES = 5_000
_MAX_FINDINGS = 200
_FUNCTION_NODES = {
    "function_definition", "function_declaration", "function_item", "method_declaration",
    "method", "arrow_function", "function_expression", "function", "constructor_declaration",
}
_BODY_NODES = {"function_body", "block_body", "body_statement", "compound_statement", "statement_block", "block"}
_COMMENT_NODES = {"comment", "line_comment", "block_comment"}
_STRING_NODES = {"string", "string_literal", "raw_string_literal", "template_string", "interpreted_string_literal"}
_FORMATS = "json|yaml|yml|toml|xml|csv|ini|html|plist|proto|graphql|openapi|sql"
_FORMAT_SUFFIX = re.compile(rf"(?i)^(?P<base>.+?)(?:_|-)?(?P<format>{_FORMATS})$")
_PARSER_VERB = re.compile(r"(?i)(?:^|_)(?:parse|load|decode|read|deserialize|walk)(?:_|$)")
_CAP_NAME = re.compile(r"(?i)(?:max|limit|cap|bound)[_-]?(?:depth|size|bytes|nodes|items|entries|records)|(?:depth|size|bytes|nodes|items|entries|records)[_-]?(?:max|limit|cap|bound)")
_CAP_GUARD = re.compile(r"(?i)\b(?:depth|size|length|count|nodes|items|entries)\s*(?:>=|>|==)\s*(?:MAX_\w+|\w*(?:LIMIT|CAP|MAX)\w*|\d+)")


def _node_text(node, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _function_name(node, source: bytes) -> str:
    name = node.child_by_field_name("name")
    if name is None:
        declarator = node.child_by_field_name("declarator")
        if declarator is None:
            return ""
        stack = [declarator]
        while stack:
            current = stack.pop()
            if current.type in {"identifier", "field_identifier", "operator_name"}:
                name = current
                break
            stack.extend(reversed(current.named_children))
    if name is None:
        return ""
    value = _node_text(name, source).strip("`\"'")
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", value)
    return value.lower()


def _body(node):
    body = node.child_by_field_name("body")
    if body is None:
        body = next((child for child in node.named_children if child.type in _BODY_NODES), None)
    return body


def _has_cap(function, source: bytes) -> bool:
    body = _body(function)
    if body is None:
        return False
    tokens: list[str] = []
    stack = [function]
    while stack:
        node = stack.pop()
        if node.type in _COMMENT_NODES | _STRING_NODES:
            continue
        if node.child_count == 0:
            tokens.append(_node_text(node, source))
        else:
            stack.extend(reversed(node.children))
    code = " ".join(tokens)
    if _CAP_NAME.search(code) or _CAP_GUARD.search(code):
        return True
    # Some parsers receive an explicit maximum as an argument without using a
    # conventional name for their guard variable. Treat the comparison as a
    # cap signal only when the function's signature also names a depth/size.
    signature = source[function.start_byte:body.start_byte].decode("utf-8", errors="replace")
    return bool(re.search(r"(?i)\b(?:depth|size|length|count|nodes|items|entries)\b", signature)) and bool(
        re.search(r"(?:>=|>)\s*(?:\d+|[A-Z_]{3,})", code)
    )


def _analyze_file(path: Path, relative: str) -> tuple[list[dict], str | None]:
    info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
    if info is None:
        return [], None
    source = read_bytes_or_none(path)
    if source is None:
        return [], "parser source could not be read"
    language, grammar = info
    records = [{"cache_record": "file", "bytes": len(source), "language": language}]
    try:
        tree = Parser(grammar).parse(source)
    except (RecursionError, ValueError) as exc:
        return records, f"source could not be parsed ({type(exc).__name__})"
    if tree.root_node.has_error:
        return records, "syntax errors prevent parser-cap analysis"
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type in _FUNCTION_NODES:
            name = _function_name(node, source)
            suffix = _FORMAT_SUFFIX.match(name)
            if suffix and _PARSER_VERB.search(suffix.group("base")):
                base = suffix.group("base").strip("_-")
                records.append({
                    "cache_record": "parser",
                    "path": relative,
                    "base": base,
                    "name": name,
                    "line": node.start_point.row + 1,
                    "has_cap": _has_cap(node, source),
                })
        stack.extend(reversed(node.named_children))
    return records, None


def find_sibling_parser_cap_gaps(repo_path: Path) -> dict:
    repo = Path(repo_path).resolve()
    jobs = []
    capped = False
    for path in _iter_source_files(repo):
        if path.suffix.lower() not in LANGUAGE_BY_EXTENSION:
            continue
        if len(jobs) >= _MAX_FILES:
            capped = True
            break
        jobs.append((path, path.relative_to(repo).as_posix()))
    result = cached_findings(
        repo,
        kind="static_parser_cap_hints",
        module_file=__file__,
        jobs=jobs,
        analyze=_analyze_file,
        failure_label="parser-cap hint",
    )
    siblings: dict[tuple[str, str], list[tuple[str, int, bool]]] = defaultdict(list)
    skipped = list(result["tools_skipped"])
    files = total_bytes = 0
    checked_languages: set[str] = set()
    for record in result["findings"]:
        if record.get("cache_record") == "file":
            files += 1
            total_bytes += int(record.get("bytes") or 0)
            if isinstance(record.get("language"), str):
                checked_languages.add(record["language"])
        elif record.get("cache_record") == "parser":
            key = (record["path"], record["base"])
            siblings[key].append((record["name"], record["line"], bool(record["has_cap"])))
    if capped:
        skipped.append(f"parser-cap hint scan reached its {_MAX_FILES}-file cap")
    findings: list[dict] = []
    for (relative, base), parser_group in sorted(siblings.items()):
        capped = sorted(name for name, _line, has_cap in parser_group if has_cap)
        if not capped:
            continue
        for name, line, has_cap in parser_group:
            if has_cap:
                continue
            reference = capped[0]
            findings.append({
                "tool": "semantic_hints",
                "rule_id": "sibling-parser-cap-gap",
                "severity": "minor",
                "type": "code_smell",
                "path": relative,
                "line": line,
                "message": (
                    f"{name} has no obvious input depth or size cap while sibling parser {reference} "
                    f"does; review whether {name} needs equivalent protection."
                ),
                "hint": True,
            })
            if len(findings) >= _MAX_FINDINGS:
                skipped.append(f"parser-cap hint results capped at {_MAX_FINDINGS} findings")
                break
        if len(findings) >= _MAX_FINDINGS:
            break

    return {
        "checked": True,
        "findings": sorted(findings, key=lambda item: (item["path"], item["line"], item["message"])),
        "files_scanned": files,
        "bytes_scanned": total_bytes,
        "languages_checked": sorted(checked_languages),
        "tools_skipped": skipped[:100],
    }
