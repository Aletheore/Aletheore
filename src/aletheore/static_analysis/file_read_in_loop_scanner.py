"""Native file-read-in-loop hints for Python, JavaScript, Go, and Rust."""

from __future__ import annotations

from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files

_LOOPS = {
    "python": {"for_statement", "while_statement"},
    "javascript": {"for_statement", "for_in_statement", "while_statement", "do_statement"},
    "typescript": {"for_statement", "for_in_statement", "while_statement", "do_statement"},
    "go": {"for_statement"},
    "rust": {"for_expression", "while_expression", "loop_expression"},
    "ruby": {"for", "while", "do_block", "block"},
}
_READ_SUFFIXES = {
    "python": {"read_text", "read_bytes"},
    "javascript": {"readFile", "readFileSync"},
    "typescript": {"readFile", "readFileSync"},
    "go": {"ReadFile"},
    "rust": {"read", "read_to_string"},
    "ruby": {"read", "binread", "require_relative"},
}
_CALL_NODES = {"call", "call_expression"}


def _node_text(node, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _read_call(node, language: str, source: bytes) -> bool:
    if language == "ruby":
        method = node.child_by_field_name("method")
        receiver = node.child_by_field_name("receiver")
        method_name = _node_text(method, source).strip() if method is not None else ""
        if method_name == "require_relative" and receiver is None:
            return True
        if method_name in {"read", "binread"} and receiver is not None:
            if _node_text(receiver, source).strip() == "File":
                return True
            if receiver.type == "call":
                open_method = receiver.child_by_field_name("method")
                open_receiver = receiver.child_by_field_name("receiver")
                return (
                    open_method is not None and _node_text(open_method, source).strip() == "open"
                    and open_receiver is not None and _node_text(open_receiver, source).strip() == "File"
                )
        return False
    function = node.child_by_field_name("function")
    if function is None:
        function = node.child_by_field_name("name")
    if function is None:
        return False
    name = _node_text(function, source).strip()
    attribute = function.child_by_field_name("attribute")
    terminal = _node_text(attribute, source).strip() if attribute is not None else name.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
    if terminal in _READ_SUFFIXES.get(language, set()):
        if language == "rust":
            return name in {"std::fs::read", "std::fs::read_to_string", "fs::read", "fs::read_to_string"}
        if language == "go":
            return name in {"os.ReadFile", "ioutil.ReadFile"}
        return True

    # Python's open(path).read() is a nested call: only flag the outer read,
    # and only when its receiver is a direct built-in open() call.
    if language == "python" and terminal == "read":
        receiver = function.child_by_field_name("object")
        if receiver is None or receiver.type != "call":
            return False
        opener = receiver.child_by_field_name("function")
        return opener is not None and _node_text(opener, source).strip() == "open"
    return False


def _body(loop):
    if loop.type in {"do_block", "block"}:
        return loop.child_by_field_name("body")
    body = loop.child_by_field_name("body")
    if body is not None:
        return body
    return next((child for child in reversed(loop.named_children) if child.type in {
        "block", "statement_block", "block_statement", "suite", "compound_statement",
    }), None)


def _loop_reads(loop, language: str, source: bytes) -> list:
    if language == "ruby" and loop.type in {"do_block", "block"}:
        caller = loop.parent
        method = caller.child_by_field_name("method") if caller is not None and caller.type == "call" else None
        if method is None or _node_text(method, source).strip() not in {
            "each", "each_with_index", "each_with_object", "map", "collect", "flat_map", "times", "find_each",
        }:
            return []
    body = _body(loop)
    if body is None:
        return []
    reads = []
    pending = [body]
    while pending:
        node = pending.pop()
        if node is not body and node.type in {"function_definition", "function_declaration", "function_item", "lambda", "arrow_function", "function_expression"}:
            continue
        if node.type in _CALL_NODES and _read_call(node, language, source):
            reads.append(node)
        pending.extend(reversed(node.named_children))
    return reads


def _analyze(path: Path, relative: str, language: str, grammar) -> tuple[list[dict], str | None]:
    source = read_bytes_or_none(path)
    if source is None:
        return [], "source file could not be read"
    parser = Parser()
    parser.language = grammar
    try:
        root = parser.parse(source).root_node
    except (RecursionError, ValueError) as exc:
        return [], f"source parse failed ({type(exc).__name__})"

    findings = []
    seen: set[int] = set()
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type in _LOOPS.get(language, set()):
            for call in _loop_reads(node, language, source):
                if call.start_byte in seen:
                    continue
                seen.add(call.start_byte)
                rule_id = {
                    "python": "python-file-read-in-loop",
                    "javascript": "javascript-file-read-in-loop",
                    "typescript": "javascript-file-read-in-loop",
                    "go": "go-file-read-in-loop",
                    "rust": "rust-file-read-in-loop",
                    "ruby": "ruby-file-read-in-loop",
                }[language]
                findings.append({
                    "tool": "aletheore_file_read_in_loop",
                    "rule_id": rule_id,
                    "rule_name": "File read inside a loop",
                    "severity": "info",
                    "type": "performance",
                    "category": "performance",
                    "cwe": ["CWE-400"],
                    "confidence": "LOW",
                    "hint": True,
                    "path": relative,
                    "line": call.start_point.row + 1,
                    "message": (
                        "Review this file read inside a loop. If the loop is driven by the file's contents, "
                        "read once and reuse the result instead of reopening it per item."
                    ),
                })
        pending.extend(reversed(node.named_children))
    return findings, None


def check_file_reads_in_loops(repo_path: Path) -> dict:
    """Find likely repeated file reads in loops without invoking Semgrep."""
    repo = Path(repo_path).resolve()
    parser_languages = set(_LOOPS)
    findings: list[dict] = []
    skipped: list[str] = []
    for path in _iter_source_files(repo):
        info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
        if info is None or info[0] not in parser_languages:
            continue
        language, grammar = info
        relative = path.relative_to(repo).as_posix()
        try:
            file_findings, reason = _analyze(path, relative, language, grammar)
            findings.extend(file_findings)
            if reason:
                skipped.append(f"{relative}: {reason}")
        except Exception as exc:  # malformed repository input must not abort a scan
            skipped.append(f"{relative}: file-read-in-loop analysis failed ({type(exc).__name__})")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
