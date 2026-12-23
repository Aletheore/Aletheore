"""Native checks for unbounded archive and decompression output."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files

_PY_UNBOUNDED_DECOMPRESSORS = {"decompress", "unpack_archive", "extractall", "extract_all"}
_DECOMPRESSOR_MODULES = {"gzip", "zlib", "bz2", "shutil"}
_ARCHIVE_NAME = re.compile(r"(?:zip|archive|gzip|gz|inflater|compressed)", re.IGNORECASE)
_JS_OUTPUT_LIMIT = re.compile(r"\bmaxOutputLength\s*:")
_GO_LIMITED_READER = re.compile(r"\b(?:io\s*\.\s*LimitReader|LimitReader)\s*\(")
_GO_UNBOUNDED_CALLS = {"Copy", "CopyBuffer", "ReadAll"}
_JAVA_STREAM_NAMES = re.compile(r"(?:zip|archive|gzip|inflater|compressed)", re.IGNORECASE)


def _finding(rule_id: str, path: str, line: int, message: str) -> dict:
    return {
        "tool": "aletheore_archive_bombs",
        "rule_id": rule_id,
        "rule_name": "Archive or decompression output has no visible size bound",
        "severity": "info",
        "type": "vulnerability",
        "category": "security",
        "cwe": ["CWE-409"],
        "confidence": "LOW",
        "hint": True,
        "path": path,
        "line": line,
        "message": message,
    }


def _python_file(path: Path, relative: str) -> tuple[list[dict], str | None]:
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source, filename=relative)
    except OSError:
        return [], "file could not be read"
    except (SyntaxError, RecursionError, UnicodeError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"
    module_aliases: dict[str, str] = {}
    imported_functions: dict[str, str] = {}
    for statement in ast.walk(tree):
        if isinstance(statement, ast.Import):
            for alias in statement.names:
                local = alias.asname or alias.name.split(".", 1)[0]
                module_aliases[local] = alias.name if alias.asname else alias.name.split(".", 1)[0]
        elif isinstance(statement, ast.ImportFrom) and statement.module:
            for alias in statement.names:
                imported_functions[alias.asname or alias.name] = f"{statement.module}.{alias.name}"
    findings: list[dict] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        method = function.attr if isinstance(function, ast.Attribute) else function.id if isinstance(function, ast.Name) else ""
        module = (
            module_aliases.get(function.value.id, function.value.id)
            if isinstance(function, ast.Attribute) and isinstance(function.value, ast.Name)
            else ""
        )
        imported = imported_functions.get(method, "")
        if imported:
            module, method = imported.rsplit(".", 1)
        if method in {"decompress"} and module in {"gzip", "zlib", "bz2"}:
            findings.append(_finding(
                "python-unbounded-archive-decompression", relative, node.lineno,
                f"{module}.{method} materializes decompressed output without an output-size bound; use a streaming reader and enforce per-entry and total expanded-byte limits.",
            ))
        elif method in {"extractall", "extract_all"} and isinstance(function, ast.Attribute):
            findings.append(_finding(
                "python-unbounded-archive-extraction", relative, node.lineno,
                "Archive extraction writes all expanded members without a visible per-member or total expanded-byte limit.",
            ))
        elif method == "unpack_archive" and module == "shutil":
            findings.append(_finding(
                "python-unbounded-archive-extraction", relative, node.lineno,
                "shutil.unpack_archive extracts expanded members without a visible per-member or total expanded-byte limit.",
            ))
    return findings, None


def _node_text(node, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(root):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def _tree_file(path: Path, relative: str, language: str) -> tuple[list[dict], str | None]:
    source = read_bytes_or_none(path)
    if source is None:
        return [], "file could not be read"
    language_info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
    if language_info is None:
        return [], None
    parser = Parser()
    parser.language = language_info[1]
    try:
        tree = parser.parse(source)
    except (RecursionError, ValueError) as exc:
        return [], f"{language} source could not be parsed ({type(exc).__name__})"
    if tree.root_node.has_error:
        return [], f"{language} source did not parse cleanly"
    findings: list[dict] = []
    for node in _walk(tree.root_node):
        if node.type not in {"call_expression", "method_invocation"}:
            continue
        call = _node_text(node, source)
        arguments = node.child_by_field_name("arguments")
        args = _node_text(arguments, source) if arguments is not None else ""
        if language == "javascript":
            function = node.child_by_field_name("function")
            function_text = _node_text(function, source) if function is not None else ""
            name = function_text.rsplit(".", 1)[-1]
            if name in {"gunzipSync", "inflateSync", "unzipSync", "brotliDecompressSync"}:
                if not _JS_OUTPUT_LIMIT.search(args):
                    findings.append(_finding(
                        "javascript-unbounded-archive-decompression", relative,
                        source[:node.start_byte].count(b"\n") + 1,
                        f"{name} materializes decompressed output without maxOutputLength; set an explicit expanded-byte cap.",
                    ))
            elif name in {"extractAllTo", "extractAll"}:
                findings.append(_finding(
                    "javascript-unbounded-archive-extraction", relative,
                    source[:node.start_byte].count(b"\n") + 1,
                    "Archive extraction writes expanded members without a visible per-member or total expanded-byte limit.",
                ))
        elif language == "go":
            function = node.child_by_field_name("function")
            function_text = _node_text(function, source) if function is not None else ""
            name = function_text.rsplit(".", 1)[-1]
            if name in _GO_UNBOUNDED_CALLS and _ARCHIVE_NAME.search(args) and not _GO_LIMITED_READER.search(args):
                findings.append(_finding(
                    "go-unbounded-archive-decompression", relative,
                    source[:node.start_byte].count(b"\n") + 1,
                    f"{function_text} consumes an archive or decompression reader without io.LimitReader; bound total expanded bytes.",
                ))
        elif language == "java":
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source) if name_node is not None else ""
            receiver_node = node.child_by_field_name("object")
            receiver = _node_text(receiver_node, source) if receiver_node is not None else ""
            if name == "copy" and "Files.copy" in call and _JAVA_STREAM_NAMES.search(args):
                findings.append(_finding(
                    "java-unbounded-archive-decompression", relative,
                    source[:node.start_byte].count(b"\n") + 1,
                    "Files.copy consumes an archive or decompression stream without a visible expanded-byte limit; copy through a counting bounded stream.",
                ))
            elif name == "transferTo" and _JAVA_STREAM_NAMES.search(receiver):
                findings.append(_finding(
                    "java-unbounded-archive-decompression", relative,
                    source[:node.start_byte].count(b"\n") + 1,
                    "Archive stream transferTo writes all expanded data without a visible output-size limit.",
                ))
    return findings, None


def check_archive_bombs(repo_path: Path) -> dict:
    """Find archive/decompression APIs that materialize output without a visible cap."""
    findings: list[dict] = []
    skipped: list[str] = []
    for path in _iter_source_files(repo_path):
        suffix = path.suffix.lower()
        if suffix == ".py":
            analyzer, language = _python_file, "python"
        elif suffix in {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}:
            analyzer, language = _tree_file, "javascript"
        elif suffix == ".go":
            analyzer, language = _tree_file, "go"
        elif suffix == ".java":
            analyzer, language = _tree_file, "java"
        else:
            continue
        relative = path.relative_to(repo_path).as_posix()
        try:
            if analyzer is _tree_file:
                file_findings, reason = analyzer(path, relative, language)
            else:
                file_findings, reason = analyzer(path, relative)
            findings.extend(file_findings)
            if reason:
                skipped.append(f"{relative}: {reason}")
        except Exception as exc:  # a malformed hostile file must not abort the scan
            skipped.append(f"{relative}: archive bomb analysis failed ({type(exc).__name__})")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
