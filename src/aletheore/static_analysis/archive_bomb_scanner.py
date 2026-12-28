"""Native checks for unbounded archive and decompression output."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files
from aletheore.static_analysis.native_file_cache import cached_findings

_PY_UNBOUNDED_DECOMPRESSORS = {"decompress", "unpack_archive", "extractall", "extract_all"}
_DECOMPRESSOR_MODULES = {"gzip", "zlib", "bz2", "shutil"}
_ARCHIVE_NAME = re.compile(r"(?<!un)(?:zip|archive|gzip|gz|inflater|compressed)", re.IGNORECASE)
_JS_OUTPUT_LIMIT = re.compile(r"\bmaxOutputLength\s*:")
_GO_LIMITED_READER = re.compile(r"\b(?:io\s*\.\s*LimitReader|LimitReader)\s*\(")
_GO_UNBOUNDED_CALLS = {"Copy", "CopyBuffer", "ReadAll"}
_GO_FUNCTION_TYPES = {"function_declaration", "method_declaration", "func_literal"}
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
    unique: dict[tuple[str, str, int], dict] = {}
    for finding in findings:
        unique.setdefault((finding["rule_id"], finding["path"], finding["line"]), finding)
    return list(unique.values()), None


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
    if language == "go":
        findings.extend(_go_archive_reader_copies(tree.root_node, source, relative))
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
            source_index = 0 if name == "ReadAll" else 1
            source_text = _node_text(arguments.named_children[source_index], source) if (
                arguments is not None and len(arguments.named_children) > source_index
            ) else ""
            if name in _GO_UNBOUNDED_CALLS and _ARCHIVE_NAME.search(source_text) and not _GO_LIMITED_READER.search(source_text):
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
    unique: dict[tuple[str, str, int], dict] = {}
    for finding in findings:
        unique.setdefault((finding["rule_id"], finding["path"], finding["line"]), finding)
    return list(unique.values()), None


def _go_archive_reader_copies(root, source: bytes, relative: str) -> list[dict]:
    """Follow archive/decompressor readers through local aliases into copy sinks.

    Go's standard ZIP API commonly uses short local names (``f``, ``rc``), so
    naming heuristics miss real extraction loops. Track ZIP member ``Open``
    calls, archive/tar readers, and standard compressed-reader constructors
    only when the relevant standard-library package is imported.
    """
    zip_aliases: set[str] = set()
    decompressor_aliases: set[str] = set()
    for item in _walk(root):
        if item.type != "import_spec":
            continue
        path_node = next((
            child for child in item.named_children
            if child.type in {"interpreted_string_literal", "raw_string_literal"}
        ), None)
        if path_node is None:
            continue
        import_path = _node_text(path_node, source).strip('"`')
        if import_path not in {
            "archive/zip", "archive/tar", "compress/gzip", "compress/zlib",
            "compress/flate", "compress/bzip2",
        }:
            continue
        alias_node = item.child_by_field_name("name")
        alias = _node_text(alias_node, source) if alias_node is not None else import_path.rsplit("/", 1)[-1]
        if import_path == "archive/zip":
            zip_aliases.add(alias)
        elif import_path in {"archive/tar", "compress/gzip", "compress/zlib", "compress/flate", "compress/bzip2"}:
            decompressor_aliases.add(alias)
    if not zip_aliases and not decompressor_aliases:
        return []

    findings: list[dict] = []
    for function in (node for node in _walk(root) if node.type in _GO_FUNCTION_TYPES):
        body = function.child_by_field_name("body")
        if body is None:
            continue
        entry_names: set[str] = set()
        reader_names: set[str] = set()
        events = sorted(
            (node for node in _walk(body) if node.type in {
                "range_clause", "short_var_declaration", "assignment_statement",
            }),
            key=lambda node: node.start_byte,
        )
        for event in events:
            if event.type == "range_clause":
                values = event.child_by_field_name("right")
                left = event.child_by_field_name("left")
                field = values.child_by_field_name("field") if values is not None else None
                if field is None or _node_text(field, source) != "File" or left is None:
                    continue
                names = left.named_children if left.type == "expression_list" else [left]
                if names:
                    entry_names.add(_node_text(names[-1], source))
                continue

            left = event.child_by_field_name("left")
            right = event.child_by_field_name("right")
            if left is None or right is None:
                continue
            targets = left.named_children if left.type == "expression_list" else [left]
            values = right.named_children if right.type == "expression_list" else [right]
            if len(values) == 1 and len(targets) > 1 and values[0].type == "call_expression":
                pairs = [(targets[0], values[0])]
            elif len(targets) == len(values):
                pairs = list(zip(targets, values))
            else:
                continue
            for target, value in pairs:
                if target.type != "identifier":
                    continue
                target_name = _node_text(target, source)
                value_text = _node_text(value, source)
                conditional_assignment = _go_is_conditional_event(event, body)
                was_entry = target_name in entry_names
                was_reader = target_name in reader_names
                call = next((item for item in _walk(value) if item.type == "call_expression"), None)
                call_function = call.child_by_field_name("function") if call is not None else None
                receiver = call_function.child_by_field_name("operand") if call_function is not None else None
                method = call_function.child_by_field_name("field") if call_function is not None else None
                receiver_name = _node_text(receiver, source) if receiver is not None else ""
                method_name = _node_text(method, source) if method is not None else ""
                opened_zip_entry = method_name == "Open" and receiver_name in entry_names
                new_decompressor_reader = method_name == "NewReader" and receiver_name in decompressor_aliases
                entry_names.discard(target_name)
                reader_names.discard(target_name)
                new_entry = False
                new_reader = False
                if opened_zip_entry or new_decompressor_reader:
                    new_reader = True
                elif any(
                    item.type == "identifier" and _node_text(item, source) in entry_names
                    for item in _walk(value)
                ):
                    new_entry = True
                elif not _GO_LIMITED_READER.search(value_text) and any(
                    item.type == "identifier" and _node_text(item, source) in reader_names
                    for item in _walk(value)
                ):
                    new_reader = True

                # A branch assignment may not execute. Preserve the old fact
                # alongside any new fact so one safe branch cannot erase an
                # unsafe reader that still reaches the copy on another path.
                if conditional_assignment and was_entry:
                    entry_names.add(target_name)
                if new_entry:
                    entry_names.add(target_name)
                if conditional_assignment and was_reader:
                    reader_names.add(target_name)
                if new_reader:
                    reader_names.add(target_name)

        for node in _walk(body):
            if node.type != "call_expression":
                continue
            function_node = node.child_by_field_name("function")
            function_text = _node_text(function_node, source) if function_node is not None else ""
            name = function_text.rsplit(".", 1)[-1]
            if name not in _GO_UNBOUNDED_CALLS:
                continue
            arguments = node.child_by_field_name("arguments")
            args = arguments.named_children if arguments is not None else []
            source_index = 0 if name == "ReadAll" else 1
            if len(args) <= source_index or _GO_LIMITED_READER.search(_node_text(args[source_index], source)):
                continue
            consumed = {
                _node_text(item, source)
                for item in _walk(args[source_index]) if item.type == "identifier"
            }
            if not consumed.intersection(reader_names):
                continue
            findings.append(_finding(
                "go-unbounded-archive-decompression", relative,
                source[:node.start_byte].count(b"\n") + 1,
                "io.Copy consumes a reader opened from a ZIP member without an expanded-byte limit; copy through io.LimitReader and enforce a total archive budget.",
            ))
    return findings


def _go_is_conditional_event(event, body) -> bool:
    conditional_nodes = {
        "expression_switch_statement", "for_statement", "if_statement",
        "select_statement", "type_switch_statement",
    }
    parent = event.parent
    while parent is not None and parent != body:
        if parent.type in conditional_nodes:
            return True
        parent = parent.parent
    return False


def check_archive_bombs(repo_path: Path) -> dict:
    """Find archive/decompression APIs that materialize output without a visible cap."""
    repo = Path(repo_path).resolve()

    def analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
        suffix = path.suffix.lower()
        if suffix == ".py":
            return _python_file(path, relative)
        elif suffix in {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}:
            return _tree_file(path, relative, "javascript")
        elif suffix == ".go":
            return _tree_file(path, relative, "go")
        elif suffix == ".java":
            return _tree_file(path, relative, "java")
        return [], None

    suffixes = {".py", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".go", ".java"}
    jobs = [(path, path.relative_to(repo).as_posix()) for path in _iter_source_files(repo)
            if path.suffix.lower() in suffixes]
    return cached_findings(
        repo, kind="static_archive_bombs", module_file=__file__, jobs=jobs,
        analyze=analyze, failure_label="archive bomb",
    )
