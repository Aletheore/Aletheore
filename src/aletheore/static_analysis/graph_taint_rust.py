"""Bounded Aletheore-native Rust cross-file SQL candidates."""

from __future__ import annotations

import ast as python_ast
import re
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from tree_sitter import Parser

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import RUST_LANGUAGE, _iter_source_files
from aletheore.static_analysis.graph_taint import (
    trusted_call_edges,
    _taint_binding_name,
    _Function,
    _MAX_AST_NODES_PER_FILE,
    _MAX_CALL_EDGES,
    _MAX_FLOW_STATES,
    _MAX_PYTHON_FILES,
    _SQL_LITERAL,
    _contains_identifier_base,
    _route_parameter_names, _route_endpoint_index,
    _route_functions,
    _text,
    _walk,
)
from aletheore.static_analysis.graph_guard_facts import attach_inferred, guard_annotation
from aletheore.static_analysis.graph_taint_flow import (
    Binding, ClassModel, Flow, LanguageAdapter, conditional_write_may_skip, fx_contains, fx_event, fx_steps,
    make_base_of, make_path_of, use_fx,
)
from aletheore.static_analysis.graph_taint_models import (
    is_header_log_sanitizer, is_html_sanitizer, is_path_containment_guard, is_sensitive_request_source,
    is_sensitive_value_text, request_source_text,
)

_contains_identifier = fx_contains(_contains_identifier_base)
_RUST_FUNCTIONS = {"function_item"}
_RUST_SQL_SINKS = {"query", "query_as", "query_one", "query_opt", "execute", "execute_many", "raw", "from_sql"}
_RUST_HTTP_SINKS = {"get", "post", "put", "patch", "delete"}
_RUST_NOSQL_METHODS = {
    "find", "find_one", "count_documents", "distinct", "aggregate", "update_one",
    "update_many", "replace_one", "delete_one", "delete_many", "find_one_and_update",
    "find_one_and_replace", "find_one_and_delete",
}


def _walk_rust_scope(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current is not node and current.type in {"function_item", "closure_expression", "async_block"}:
            continue
        stack.extend(reversed(current.named_children))


def _rust_function_name(node, source: bytes) -> str:
    name = _text(source, node.child_by_field_name("name"))
    parent = node.parent
    while parent is not None and parent.type not in {"impl_item", "trait_item", "mod_item", "source_file"}:
        parent = parent.parent
    if parent is not None and parent.type in {"impl_item", "trait_item"}:
        owner = parent.child_by_field_name("type") if parent.type == "impl_item" else parent.child_by_field_name("name")
        if owner is not None:
            owner_text = _text(source, owner).split("<", 1)[0].strip()
            owner_text = owner_text.rsplit("::", 1)[-1]
            return f"{owner_text}::{name}"
    return name


def _rust_pattern_bindings(pattern, source: bytes) -> tuple[str, ...]:
    """Collect value bindings from a Rust parameter pattern without treating extractor types as variables."""
    if pattern.type == "identifier":
        return (_text(source, pattern),)
    type_node = pattern.child_by_field_name("type") if pattern.type in {"tuple_struct_pattern", "struct_pattern"} else None
    names: list[str] = []
    stack = [pattern]
    while stack:
        current = stack.pop()
        if current.type == "identifier":
            names.append(_text(source, current))
            continue
        stack.extend(
            child for child in reversed(current.named_children)
            if child is not type_node and not (type_node is not None and type_node.start_byte <= child.start_byte < type_node.end_byte)
        )
    return tuple(dict.fromkeys(names))


def _rust_parameters(node, source: bytes) -> tuple[str, ...]:
    params = node.child_by_field_name("parameters")
    if params is None:
        return ()
    names = []
    for parameter in params.named_children:
        if parameter.type != "parameter":
            continue
        pattern = parameter.child_by_field_name("pattern")
        if pattern is not None and pattern.type == "identifier":
            names.append(_text(source, pattern))
    return tuple(names)


def _rust_scope_key(repo_path: Path, path: Path) -> str:
    """Use the nearest Cargo package root as the conservative macro scope."""
    current = path.parent
    while True:
        if (current / "Cargo.toml").is_file():
            return current.relative_to(repo_path).as_posix() or "."
        if current == repo_path:
            return "."
        if repo_path not in current.parents:
            return "."
        current = current.parent


# Extractor types and the modules that export them, per framework crate.
_RUST_EXTRACTORS = r"(?:Query|Path|Form|Json)"
_RUST_EXTRACTOR_MODULES = {"axum": ("axum", ("extract",)), "actix": ("actix_web", ("web", "extract"))}
_RUST_USE = re.compile(rb"\buse\s+(?:::)?([^;]+);")
_RUST_COMMENT = re.compile(rb"//[^\n]*|/\*.*?\*/", re.DOTALL)


def _rust_use_paths(tree: str, prefix: tuple[str, ...] = ()) -> list[tuple[tuple[str, ...], str | None]]:
    """Flatten a ``use`` tree such as ``axum::{extract::{Path, Query}, Router}``."""
    paths: list[tuple[tuple[str, ...], str | None]] = []
    depth = 0
    start = 0
    parts: list[str] = []
    for index, char in enumerate(tree + ","):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(tree[start:index])
            start = index + 1
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if "{" in part:
            head, _, rest = part.partition("{")
            segments = tuple(item.strip() for item in head.split("::") if item.strip())
            paths.extend(_rust_use_paths(rest.rsplit("}", 1)[0], prefix + segments))
            continue
        pieces = re.split(r"\s+as\s+", part, maxsplit=1)
        imported = pieces[0]
        alias = pieces[1] if len(pieces) > 1 else None
        segments = tuple(item.strip() for item in imported.split("::") if item.strip())
        if segments and segments[-1] == "self":
            segments = segments[:-1]
        if prefix + segments:
            paths.append((prefix + segments, alias.strip() if alias else None))
    return paths


@lru_cache(maxsize=256)
def _rust_extractor_imports(
    source: bytes,
) -> tuple[
    tuple[tuple[str, tuple[str, ...]], ...],
    tuple[tuple[str, tuple[str, ...]], ...],
    tuple[tuple[str, tuple[tuple[str, str], ...]], ...],
]:
    """Return frameworks whose extractors a file imports, and those it reaches only by module.

    An extractor or a glob imported from ``axum::extract`` or ``actix_web::web``
    counts for every parameter, as does a fully qualified extractor path. A file
    that imports only the module, as in ``use actix_web::{web, App}``, counts
    only for a parameter written ``web::Query<...>``.
    """
    text = _RUST_COMMENT.sub(b" ", source)
    paths = [
        _rust_use_paths(match.group(1).decode("utf-8", errors="replace"))
        for match in _RUST_USE.finditer(text)
    ]
    flat = [item for group in paths for item in group]
    imported: dict[str, set[str]] = {}
    qualified: dict[str, set[str]] = {}
    aliases: dict[str, list[tuple[str, str]]] = {}
    for framework, (crate, modules) in _RUST_EXTRACTOR_MODULES.items():
        for path, alias in flat:
            if len(path) < 2 or path[0] != crate or path[1] not in modules:
                continue
            if len(path) == 2:
                qualified.setdefault(framework, set()).add(alias or path[1])
            elif path[2] == "*" and alias is None:
                imported.setdefault(framework, set()).add("*")
            elif re.fullmatch(_RUST_EXTRACTORS, path[2]):
                if alias is None:
                    imported.setdefault(framework, set()).add(path[2])
                else:
                    aliases.setdefault(framework, []).append((alias, path[2]))
    return (
        tuple((framework, tuple(names)) for framework, names in imported.items()),
        tuple((framework, tuple(modules)) for framework, modules in qualified.items()),
        tuple((framework, tuple(names)) for framework, names in aliases.items()),
    )


def _rust_request_parameter_sources(function: _Function) -> tuple[set[str], list[int]]:
    params = function.node.child_by_field_name("parameters")
    if params is None:
        return set(), []
    sources: set[str] = set()
    lines: list[int] = []
    imported, qualified, aliases = _rust_extractor_imports(function.source)
    for parameter in params.named_children:
        pattern = parameter.child_by_field_name("pattern")
        if parameter.type != "parameter" or pattern is None:
            continue
        parameter_text = _text(function.source, parameter)
        frameworks = {
            framework for framework, names in imported
            if "*" in names or any(
                re.search(rf"\b{re.escape(name)}\b", parameter_text)
                for name in names
            )
        }
        frameworks.update(
            framework for framework, modules in qualified
            if re.search(rf"\b(?:{'|'.join(modules)})::{_RUST_EXTRACTORS}\b", parameter_text)
        )
        frameworks.update(
            framework
            for framework, (crate, modules) in _RUST_EXTRACTOR_MODULES.items()
            if re.search(
                rf"\b{re.escape(crate)}\s*::\s*(?:{'|'.join(modules)})\s*::\s*{_RUST_EXTRACTORS}\b",
                parameter_text,
            )
        )
        frameworks.update(
            framework for framework, names in aliases
            if any(re.search(rf"\b{re.escape(alias)}\b", parameter_text) for alias, _ in names)
        )
        model_text_by_framework = {
            framework: parameter_text for framework in frameworks
        }
        for framework, names in aliases:
            if framework not in frameworks:
                continue
            model_text_by_framework[framework] = parameter_text
            for alias, extractor in names:
                model_text_by_framework[framework] = re.sub(
                    rf"\b{re.escape(alias)}\b", extractor, model_text_by_framework[framework],
                )
        framework_extractor_source = any(
            request_source_text("rust", model_text_by_framework[framework], framework)
            for framework in sorted(frameworks)
        )
        actix_request_object = (
            b"actix_web" in function.source
            and bool(re.search(r"\b(?:actix_web::)?HttpRequest\b", parameter_text))
        )
        if not framework_extractor_source and not actix_request_object:
            continue
        bindings = set(_rust_pattern_bindings(pattern, function.source))
        if bindings:
            sources.update(bindings)
            lines.append(parameter.start_point[0] + 1)
    return sources, lines


def _rust_functions(repo_path: Path):
    indexed: dict[tuple[str, str], list[_Function]] = {}
    skipped: list[dict] = []
    macro_uncertain_scopes: set[str] = set()
    scope_by_path: dict[str, str] = {}
    all_macro_scopes_uncertain = False
    parser = Parser(RUST_LANGUAGE)
    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix != ".rs":
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"Rust graph-taint pass reached its {_MAX_PYTHON_FILES}-file limit"})
            all_macro_scopes_uncertain = True
            break
        scope_key = _rust_scope_key(repo_path, path)
        scope_by_path[relative] = scope_key
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "Rust file was unreadable"})
            macro_uncertain_scopes.add(scope_key)
            continue
        tree = parser.parse(source)
        if tree.root_node.has_error:
            macro_uncertain_scopes.add(scope_key)
        if sum(1 for _ in _walk(tree.root_node)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"Rust AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            macro_uncertain_scopes.add(scope_key)
            continue
        nodes = tuple(_walk(tree.root_node))
        if tree.root_node.has_error:
            macro_lines = sorted({
                node.start_point[0] + 1
                for node in nodes
                if node.type in {"macro_definition", "macro_invocation"} and node.has_error
            })
            skipped.extend({
                "path": relative,
                "line": line,
                "reason": "Rust macro syntax could not be parsed for graph-taint analysis",
            } for line in macro_lines)
            unmodeled_syntax_lines = set()
            for node in nodes:
                if node.type != "ERROR" and not node.is_missing:
                    continue
                parent = node
                inside_modeled_construct = False
                while parent is not None and parent is not tree.root_node:
                    if parent.type in _RUST_FUNCTIONS or parent.type in {"macro_definition", "macro_invocation"}:
                        inside_modeled_construct = True
                        break
                    parent = parent.parent
                if not inside_modeled_construct:
                    unmodeled_syntax_lines.add(node.start_point[0] + 1)
            skipped.extend({
                "path": relative,
                "line": line,
                "reason": "Rust syntax outside functions and macros could not be parsed for graph-taint analysis",
            } for line in sorted(unmodeled_syntax_lines))
        if re.search(rb"#\s*\[\s*macro_use(?:\s*\([^]]*\))?\s*\]", source) or any(
            (node.type == "macro_definition" and any(
                _text(source, child) in {"panic", "unreachable"} for child in node.named_children[:1]
            )) or (node.type == "use_declaration" and re.search(r"\b(?:panic|unreachable)\b", _text(source, node)))
            for node in nodes
        ):
            macro_uncertain_scopes.add(scope_key)
        for node in nodes:
            if node.type not in _RUST_FUNCTIONS:
                continue
            if node.has_error:
                skipped.append({
                    "path": relative,
                    "line": node.start_point[0] + 1,
                    "reason": "Rust function did not parse cleanly for graph-taint analysis",
                })
                continue
            body = node.child_by_field_name("body")
            scoped = tuple(_walk_rust_scope(body)) if body is not None else ()
            fn = _Function(
                relative, _rust_function_name(node, source), node.start_point[0] + 1,
                node, source, _rust_parameters(node, source),
                tuple(sorted((item for item in scoped if item.type in {"let_declaration", "assignment_expression"}), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped if item.type in {"call_expression", "macro_invocation"}), key=lambda item: item.start_byte)),
            )
            indexed.setdefault(fn.key, []).append(fn)
    if all_macro_scopes_uncertain or macro_uncertain_scopes:
        indexed = {
            key: [replace(fn, rust_exit_macro_scope_uncertain=(
                all_macro_scopes_uncertain or scope_by_path.get(fn.path, ".") in macro_uncertain_scopes
            )) for fn in values]
            for key, values in indexed.items()
        }
    return indexed, skipped


def _rust_is_source(node, source: bytes) -> bool:
    return request_source_text("rust", _text(source, node))


def _rust_is_structured_source(node, source: bytes) -> bool:
    if node.type != "call_expression":
        return False
    if _rust_call_name(node, source) not in {"from_str", "from_slice", "from_document", "from_reader"}:
        return False
    return any(_rust_is_source(item, source) for argument in _rust_arguments(node) for item in _walk(argument))


def _rust_structured_parameter_sources(function: _Function) -> set[str]:
    parameters = function.node.child_by_field_name("parameters")
    if parameters is None:
        return set()
    names: set[str] = set()
    for parameter in parameters.named_children:
        if parameter.type != "parameter":
            continue
        pattern = parameter.child_by_field_name("pattern")
        type_node = parameter.child_by_field_name("type")
        if pattern is None or type_node is None:
            continue
        type_text = _text(function.source, type_node)
        if not re.search(r"(?:^|::)Json\s*<", type_text) and not re.search(r"\bJson\s*<", type_text):
            continue
        # Only open document/map types are modeled as query structure. Typed
        # application structs and scalar Json<T> values stay ordinary taint.
        if not re.search(
            r"(?:^|::|<|,)\s*(?:Document|Value)\b|\b(?:HashMap|BTreeMap)\s*<[^>]*(?:Document|Bson|Value)",
            type_text,
        ):
            continue
        names.update(_rust_pattern_bindings(pattern, function.source))
    return names


def _rust_structured_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        if assignment.type == "let_declaration":
            left, right = assignment.child_by_field_name("pattern"), assignment.child_by_field_name("value")
        else:
            left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        if left is None or right is None:
            continue
        targets = _rust_store_targets(left, function.source)
        if (fx.flows(right, names) if fx is not None else (
            _rust_is_structured_source(right, function.source)
            or _contains_identifier_base(right, function.source, names)
        )):
            names.update(name for name, _strong in targets)
        elif assignment.type != "compound_assignment_expr":
            names.difference_update(name for name, _strong in targets)
    return names


def _rust_is_mongodb_collection_receiver(function: _Function, call) -> bool:
    expression = call.child_by_field_name("function")
    receiver = expression.child_by_field_name("value") if expression is not None else None
    if receiver is None:
        return False
    receiver_text = _text(function.source, receiver)
    names = set(re.findall(r"[A-Za-z_]\w*", receiver_text)) - {"self", "Self"}
    if not names:
        return False
    source = function.source.decode("utf-8", errors="replace")
    type_names = {"mongodb::Collection", "mongodb::sync::Collection"}
    for match in re.finditer(
        r"(?m)^\s*use\s+mongodb(?:::(?:sync::)?Collection)(?:\s+as\s+([A-Za-z_]\w*))?\s*;",
        source,
    ):
        type_names.add(match.group(1) or "Collection")
    for match in re.finditer(r"(?m)^\s*use\s+mongodb(?:::sync)?::\{([^}]+)\}\s*;", source):
        for imported in match.group(1).split(","):
            imported = imported.strip()
            if imported.rsplit("::", 1)[-1].split(" as ", 1)[0].strip() != "Collection":
                continue
            type_names.add(imported.split(" as ", 1)[-1].strip() if " as " in imported else "Collection")
    for name in names:
        for type_name in type_names:
            if re.search(rf"\b{re.escape(name)}\s*:\s*{re.escape(type_name)}\s*<", source):
                return True
    return False


def _rust_is_nosql_sink(function: _Function, call, structured_names: set[str]) -> bool:
    method = _rust_call_name(call, function.source)
    if method not in _RUST_NOSQL_METHODS or not _rust_is_mongodb_collection_receiver(function, call):
        return False
    arguments = _rust_arguments(call)
    if not arguments:
        return False
    query = arguments[0]
    return _rust_is_structured_source(query, function.source) or _contains_identifier_base(
        query, function.source, structured_names,
    )


def _rust_sensitive_request_source(node, source: bytes) -> bool:
    return is_sensitive_request_source("rust", _text(source, node))


def _rust_sensitive_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("pattern")
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
        if left is None or right is None:
            continue
        targets = _rust_store_targets(left, function.source)
        if _rust_flows(fx, right, function.source, names) and (
            _rust_sensitive_request_source(right, function.source)
            or _contains_identifier_base(right, function.source, names)
        ):
            names.update(name for name, _strong in targets)
        elif assignment.type != "compound_assignment_expr":
            names.difference_update(name for name, _strong in targets)
    return names


def _rust_call_name(call, source: bytes) -> str:
    function = call.child_by_field_name("function")
    return _text(source, function).rsplit("::", 1)[-1].rsplit(".", 1)[-1] if function is not None else ""


def _rust_arguments(call):
    arguments = call.child_by_field_name("arguments")
    return list(arguments.named_children) if arguments is not None else []


def _rust_header_log_sanitized(node, source: bytes) -> bool:
    current = node
    controls: set[str] = set()
    while current.type == "call_expression":
        function = current.child_by_field_name("function")
        args = _rust_arguments(current)
        name = _rust_call_name(current, source)
        if function is None or name != "replace" or len(args) != 2:
            return False
        if not is_header_log_sanitizer("rust", name):
            return False
        try:
            control = python_ast.literal_eval(_text(source, args[0]))
            replacement = python_ast.literal_eval(_text(source, args[1]))
        except (RecursionError, SyntaxError, ValueError):
            return False
        if control not in {"\r", "\n"} or replacement != "":
            return False
        controls.add(control)
        receiver = function.child_by_field_name("value") or (function.named_children[0] if function.named_children else None)
        if receiver is None:
            return False
        current = receiver
    return controls == {"\r", "\n"}


def _rust_macro_log_sanitized(text: str, names: set[str]) -> bool:
    if not names:
        return True
    for name in names:
        pattern = re.compile(
            rf"\b{re.escape(name)}\s*\.\s*replace\s*\(\s*(['\"])\\r\1\s*,\s*\"\"\s*\)"
            rf"\s*\.\s*replace\s*\(\s*(['\"])\\n\2\s*,\s*\"\"\s*\)"
        )
        hits = list(re.finditer(rf"\b{re.escape(name)}\b", text))
        if not hits or not any(match.start() <= hits[0].start() and match.end() >= hits[-1].end() for match in pattern.finditer(text)):
            return False
    return True


def _rust_header_log_sink(function: _Function, call, tainted: set[str]) -> str | None:
    if call.type == "macro_invocation":
        macro = next((child for child in call.named_children if child.type in {"scoped_identifier", "identifier"}), None)
        token_tree = next((child for child in call.named_children if child.type == "token_tree"), None)
        macro_name = _text(function.source, macro).casefold() if macro is not None else ""
        method = macro_name.rsplit("::", 1)[-1]
        if token_tree is None or not macro_name.startswith(("log::", "tracing::")) or method not in {
            "trace", "debug", "info", "warn", "error",
        }:
            return None
        names = {name for name in tainted if re.search(rf"\b{re.escape(name)}\b", _text(function.source, token_tree))}
        if not names or not _contains_identifier(token_tree, function.source, names):
            return None
        return None if _rust_macro_log_sanitized(_text(function.source, token_tree), names) else "log"
    function_node = call.child_by_field_name("function")
    qualified = _text(function.source, function_node).casefold()
    method = _rust_call_name(call, function.source).casefold()
    receiver = qualified.rsplit(".", 1)[0] if "." in qualified else ""
    args = _rust_arguments(call)
    if method in {"trace", "debug", "info", "warn", "error", "log"} and re.search(r"(?:^|\.)(?:logger|logging|log)$", receiver):
        values, kind = (args[1:2] if method == "log" and len(args) > 1 else args[:1]), "log"
    else:
        return None
    return kind if any(
        not _rust_header_log_sanitized(value, function.source)
        and (_rust_is_source(value, function.source) or _contains_identifier(value, function.source, tainted))
        for value in values
    ) else None


def _rust_sensitive_log_sink(function: _Function, call, names: set[str]) -> bool:
    if call.type == "macro_invocation":
        macro = next((child for child in call.named_children if child.type in {"scoped_identifier", "identifier"}), None)
        token_tree = next((child for child in call.named_children if child.type == "token_tree"), None)
        macro_name = _text(function.source, macro).casefold() if macro is not None else ""
        method = macro_name.rsplit("::", 1)[-1]
        if token_tree is None or not macro_name.startswith(("log::", "tracing::")) or method not in {
            "trace", "debug", "info", "warn", "error",
        }:
            return False
        return _rust_sensitive_request_source(token_tree, function.source) or any(
            re.search(rf"\b{re.escape(name)}\b", _text(function.source, token_tree))
            and _contains_identifier(token_tree, function.source, {name})
            for name in names
        )
    if call.type != "call_expression":
        return False
    function_node = call.child_by_field_name("function")
    qualified = _text(function.source, function_node).casefold()
    method = _rust_call_name(call, function.source).casefold()
    receiver = qualified.rsplit(".", 1)[0] if "." in qualified else ""
    if method not in {"trace", "debug", "info", "warn", "error", "log"} or not re.search(
        r"(?:^|\.)(?:logger|logging|log)$", receiver,
    ):
        return False
    args = _rust_arguments(call)
    values = args[1:] if method == "log" and len(args) > 1 else args
    return any(
        _rust_sensitive_request_source(value, function.source)
        or _contains_identifier(value, function.source, names)
        for value in values
    )


def _rust_flows(fx, node, source: bytes, names: set[str]) -> bool:
    if fx is None:
        return _rust_is_source(node, source) or _contains_identifier_base(node, source, names)
    return fx.flows(node, names)


def _rust_tainted_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
    preserve_conditional: bool = False,
) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        if assignment.type == "let_declaration":
            left, right = assignment.child_by_field_name("pattern"), assignment.child_by_field_name("value")
        else:
            left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        name = _text(function.source, left)
        if _rust_flows(fx, right, function.source, names):
            names.add(name)
        elif not (preserve_conditional and name in names and conditional_write_may_skip(assignment, function.node)):
            names.discard(name)
    return names


def _rust_is_html_sanitized(node, source: bytes) -> bool:
    if node.type != "call_expression":
        return False
    return is_html_sanitizer("rust", _text(source, node.child_by_field_name("function")))


def _rust_html_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        if assignment.type == "let_declaration":
            left, right = assignment.child_by_field_name("pattern"), assignment.child_by_field_name("value")
        else:
            left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        name = _text(function.source, left)
        if _rust_is_html_sanitized(right, function.source):
            names.discard(name)
        elif _rust_flows(fx, right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _rust_is_xss_sink(function: _Function, call, tainted: set[str]) -> bool:
    qualified = _text(function.source, call.child_by_field_name("function")).casefold()
    name = _rust_call_name(call, function.source).casefold()
    if name not in {"html", "rawhtml"} or not (qualified in {"html", "rawhtml"} or qualified.endswith(("::html", "::rawhtml"))):
        return False
    args = _rust_arguments(call)
    if not args or _rust_is_html_sanitized(args[0], function.source):
        return False
    return _rust_is_source(args[0], function.source) or _contains_identifier(args[0], function.source, tainted)


def _rust_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        if assignment.type == "let_declaration":
            left, right = assignment.child_by_field_name("pattern"), assignment.child_by_field_name("value")
        else:
            left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if right.type == "call_expression" and _rust_is_path_sanitizer(right, function.source):
            names.discard(name)
        elif _rust_flows(fx, right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _rust_assignment_name_value(statement, source: bytes):
    if statement.type == "let_declaration":
        left, right = statement.child_by_field_name("pattern"), statement.child_by_field_name("value")
    else:
        left, right = statement.child_by_field_name("left"), statement.child_by_field_name("right")
    return (_taint_binding_name(left, source) if left is not None else None), right


def _rust_path_declared_or_canonical(function: _Function, name: str, before_byte: int) -> bool:
    for statement in function.assignments:
        if statement.start_byte >= before_byte:
            break
        bound_name, value = _rust_assignment_name_value(statement, function.source)
        if bound_name != name:
            continue
        if statement.type == "let_declaration":
            type_node = next((item for item in statement.named_children if item.type in {"type_identifier", "scoped_type_identifier"}), None)
            if type_node is not None and _text(function.source, type_node).rsplit("::", 1)[-1] in {"Path", "PathBuf"}:
                return True
        if value is not None and any(
            item.type == "call_expression" and _rust_call_name(item, function.source) == "canonicalize"
            for item in _walk(value)
        ):
            return True
    parameters = function.node.child_by_field_name("parameters")
    if parameters is not None:
        for parameter in parameters.named_children:
            pattern, type_node = parameter.child_by_field_name("pattern"), parameter.child_by_field_name("type")
            if (
                pattern is not None and type_node is not None
                and _taint_binding_name(pattern, function.source) == name
                and _text(function.source, type_node).rsplit("::", 1)[-1] in {"Path", "PathBuf"}
            ):
                return True
    return False


def _rust_path_has_containment_guard(function: _Function, candidate_name: str, sink, tainted: set[str]) -> bool:
    def terminal_exit(branch) -> bool:
        if branch is None:
            return False
        if branch.type in {"return_expression", "break_expression", "continue_expression"}:
            return True
        if branch.type in {"block", "expression_statement", "else_clause"} and branch.named_children:
            return terminal_exit(branch.named_children[-1])
        return False

    def within(node, ancestor) -> bool:
        current = node
        while current is not None:
            if current.start_byte == ancestor.start_byte and current.end_byte == ancestor.end_byte:
                return True
            current = current.parent
        return False

    definitions = []
    for statement in function.assignments:
        name, value = _rust_assignment_name_value(statement, function.source)
        if name == candidate_name and value is not None and statement.start_byte < sink.start_byte:
            definitions.append((statement.start_byte, value))
    for control in _walk_rust_scope(function.node):
        if control.type != "if_expression" or control.start_byte >= sink.start_byte:
            continue
        condition = control.child_by_field_name("condition")
        consequence = control.child_by_field_name("consequence")
        alternative = control.child_by_field_name("alternative")
        if condition is None or consequence is None:
            continue
        condition_text = re.sub(r"\s+", "", _text(function.source, condition))
        match = re.fullmatch(r"(!?)([A-Za-z_]\w*)\.starts_with\(&?([A-Za-z_]\w*)\)", condition_text)
        if match is None or not is_path_containment_guard("rust", "starts_with"):
            continue
        negated, checked_name, root_name = match.groups()
        if checked_name != candidate_name or root_name in tainted:
            continue
        root_node = next(
            (item for item in _walk(condition) if item.type == "identifier" and _text(function.source, item) == root_name),
            None,
        )
        if root_node is None or _rust_is_source(root_node, function.source):
            continue
        if not _rust_path_declared_or_canonical(function, root_name, control.start_byte):
            continue
        if negated:
            if not terminal_exit(consequence):
                continue
            container = control.parent.parent if control.parent is not None and control.parent.type == "expression_statement" else control.parent
            if (
                container is None or container.type != "block"
                or not container.start_byte <= sink.start_byte < container.end_byte
                or control.end_byte >= sink.start_byte
            ):
                continue
        elif not terminal_exit(alternative) or not within(sink, consequence):
            continue
        prior = [(offset, value) for offset, value in definitions if offset < control.start_byte]
        if not prior:
            continue
        definition_start, value = max(prior, key=lambda item: item[0])
        calls = [item for item in _walk(value) if item.type == "call_expression"]
        if not any(_rust_call_name(item, function.source) == "canonicalize" for item in calls):
            continue
        joins = [item for item in calls if _rust_call_name(item, function.source) == "join"]
        if not joins:
            continue
        join_function = joins[0].child_by_field_name("function")
        receiver = join_function.child_by_field_name("value") if join_function is not None else None
        if receiver is None or receiver.type != "identifier" or _text(function.source, receiver) != root_name:
            continue
        if not _rust_arguments(joins[0]):
            continue
        changed = False
        for statement in function.assignments:
            if statement.start_byte <= definition_start or statement.start_byte >= sink.start_byte:
                continue
            name, _value = _rust_assignment_name_value(statement, function.source)
            if name in {candidate_name, root_name}:
                changed = True
                break
        if not changed:
            return True
    return False


def _rust_path_expr_is_tainted(function: _Function, path, tainted: set[str], sink) -> bool:
    for node in _walk(path):
        if node.type == "identifier":
            name = _text(function.source, node)
            if name in tainted and not _rust_path_has_containment_guard(function, name, sink, tainted):
                return True
    return False


def _rust_is_path_sink(function: _Function, call, tainted: set[str]) -> bool:
    qualified = _text(function.source, call.child_by_field_name("function")).casefold()
    name = _rust_call_name(call, function.source)
    if name not in {
        "read", "read_to_string", "read_dir", "write", "remove_file", "remove_dir",
        "remove_dir_all", "metadata", "symlink_metadata", "open",
        "copy", "rename", "hard_link",
    }:
        return False
    if not any(prefix in qualified for prefix in ("std::fs::", "fs::", "file::", "file.")):
        return False
    args = _rust_arguments(call)
    if not args:
        return False
    paths = args[:2] if name in {"copy", "rename", "hard_link"} else args[:1]
    return any(
        not (path.type == "call_expression" and _rust_is_path_sanitizer(path, function.source))
        and (_rust_is_source(path, function.source) or _rust_path_expr_is_tainted(function, path, tainted, call))
        for path in paths
    )


def _rust_edge_call(function: _Function, edge: CallEdge):
    possible = []
    for call in function.calls:
        fn = call.child_by_field_name("function")
        if fn is None or fn.start_point[0] + 1 != edge.line or _rust_call_name(call, function.source) != edge.callee.rsplit("::", 1)[-1].rsplit(".", 1)[-1]:
            continue
        leaf = fn
        if fn.type == "field_expression":
            leaf = fn.child_by_field_name("field")
        elif fn.type == "scoped_identifier":
            leaf = fn.child_by_field_name("name") or fn.named_children[-1]
        if edge.col and leaf is not None and leaf.start_point[1] != edge.col:
            continue
        possible.append(call)
    return possible[0] if len(possible) == 1 else None


def _rust_is_sql_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _rust_call_name(call, function.source) not in _RUST_SQL_SINKS:
        return False
    args = _rust_arguments(call)
    if not args or not _contains_identifier(args[0], function.source, tainted):
        return False
    return any(node.type in {"string_literal", "raw_string_literal", "string_content"} and _SQL_LITERAL.search(_text(function.source, node)) for node in _walk(args[0]))


def _rust_is_open_redirect_sink(function: _Function, call, tainted: set[str]) -> bool:
    function_node = call.child_by_field_name("function")
    qualified = _text(function.source, function_node) if function_node is not None else ""
    if not re.search(r"(?:^|::)Redirect::(?:to|temporary|permanent|see_other)$", qualified, re.IGNORECASE):
        return False
    args = _rust_arguments(call)
    return bool(args) and (
        _rust_is_source(args[0], function.source)
        or _contains_identifier(args[0], function.source, tainted)
    )


def _rust_is_ssrf_sink(function: _Function, call, tainted: set[str]) -> bool:
    function_node = call.child_by_field_name("function")
    qualified = _text(function.source, function_node).casefold()
    if _rust_call_name(call, function.source).casefold() not in _RUST_HTTP_SINKS:
        return False
    if "reqwest" not in qualified and "client." not in qualified:
        return False
    args = _rust_arguments(call)
    return bool(args) and _contains_identifier(args[0], function.source, tainted)


def _rust_is_command_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Match tainted arguments only when the same statement invokes a shell with -c."""
    if _rust_call_name(call, function.source) not in {"arg", "args"}:
        return False
    args = _rust_arguments(call)
    if not args or not any(_contains_identifier(arg, function.source, tainted) for arg in args):
        return False
    statement = call
    while statement is not None and statement.type not in {"expression_statement", "let_declaration"}:
        statement = statement.parent
    text = _text(function.source, statement or call)
    launches_shell = re.search(
        r"(?:Command|ProcessCommand)::new\s*\(\s*\"(?:sh|bash|zsh|dash|ksh|fish|cmd|powershell|pwsh)\"\s*\)",
        text,
        re.IGNORECASE,
    )
    invokes_command_mode = re.search(
        r"\.arg\s*\(\s*\"(?:-c|/c|-command)\"\s*\)"
        r"|\.args\s*\(\s*(?:&\s*)?(?:vec!\s*)?\[\s*\"(?:-c|/c|-command)\"\s*,",
        text,
        re.IGNORECASE,
    )
    return launches_shell is not None and invokes_command_mode is not None


# -- return-value and alias flow adapter ---------------------------------------

_RUST_MUTATORS = frozenset({
    "push", "push_str", "extend", "insert", "append", "write_str", "write_all", "set", "add", "push_back",
    "push_front", "extend_from_slice", "put", "send", "or_insert", "replace_range",
})
_rust_path = make_path_of({"field_expression"}, {"identifier", "self"})
_rust_base = make_base_of(
    {"identifier", "self"},
    {"field_expression": "value", "index_expression": None, "unary_expression": None, "reference_expression": "value",
     "call_expression": "function", "parenthesized_expression": None, "try_expression": None, "await_expression": None,
     "dereference_expression": None},
    path_of=_rust_path,
)


def _rust_call_parts(call, source: bytes):
    if call.type != "call_expression":
        return "", None
    function = call.child_by_field_name("function")
    if function is None:
        return "", None
    if function.type == "field_expression":
        return _text(source, function.child_by_field_name("field")), function.child_by_field_name("value")
    return _rust_call_name(call, source), None


def _rust_return_expressions(function: _Function):
    body = function.node.child_by_field_name("body")
    if body is None:
        return None
    expressions = [
        node.named_children[0] for node in _walk_rust_scope(body)
        if node.type == "return_expression" and node.named_children
    ]
    children = [child for child in body.named_children if child.type not in {"line_comment", "block_comment"}]
    if children:
        last = children[-1]
        if last.type == "expression_statement":
            inner = last.named_children[0] if last.named_children else None
            if inner is not None and inner.type == "return_expression":
                inner = None
            # a diverging tail like ``panic!()`` or a bare ``return`` returns nothing
            last = None
        elif last.type in {"let_declaration", "empty_statement", "function_item", "use_declaration"}:
            last = None
        if last is not None:
            expressions.append(last)
    return expressions


def _rust_pattern_names(node, source: bytes) -> list[str]:
    if node is None:
        return []
    if node.type == "identifier":
        name = _text(source, node)
        return [name] if name and name[0].islower() or name.startswith("_") else []
    if node.type in {
        "tuple_pattern", "tuple_struct_pattern", "struct_pattern", "slice_pattern", "reference_pattern",
        "mut_pattern", "ref_pattern", "field_pattern", "or_pattern", "captured_pattern", "match_pattern",
        "shorthand_field_identifier",
    }:
        names: list[str] = []
        for child in node.named_children:
            if node.type == "tuple_struct_pattern" and child is node.child_by_field_name("type"):
                continue
            if node.type == "struct_pattern" and child is node.child_by_field_name("type"):
                continue
            names.extend(_rust_pattern_names(child, source))
        return names
    if node.type == "shorthand_field_identifier":
        return [_text(source, node)]
    return []


def _rust_store_targets(left, source: bytes) -> list[tuple[str, bool]]:
    if left.type == "identifier":
        return [(_text(source, left), False)]
    if left.type == "field_expression":
        path = _rust_path(left, source)
        if path is not None:
            return [(path, True)]
    base = _rust_base(left, source)
    return [(base, False)] if base else []


def _rust_bindings(function: _Function) -> list[Binding]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return []
    source = function.source
    found: list[Binding] = []
    for node in _walk_rust_scope(body):
        kind = node.type
        if kind == "struct_expression":
            fields = _rust_object_fields(node, source)
            variable = _rust_constructed_variable(node, source)
            if fields and variable:
                for field, value in fields.items():
                    found.append(Binding(node.start_byte, (f"{variable}.{field}",), (value,), strong=True))
            continue
        if kind == "let_declaration":
            pattern, value = node.child_by_field_name("pattern"), node.child_by_field_name("value")
            if pattern is not None and value is not None and pattern.type != "identifier":
                names = _rust_pattern_names(pattern, source)
                if names:
                    found.append(Binding(node.start_byte, tuple(names), (value,)))
        elif kind == "let_condition":
            pattern, value = node.child_by_field_name("pattern"), node.child_by_field_name("value")
            if pattern is not None and value is not None:
                names = _rust_pattern_names(pattern, source)
                if names:
                    found.append(Binding(node.start_byte, tuple(names), (value,)))
        elif kind == "match_expression":
            value = node.child_by_field_name("value")
            arms = node.child_by_field_name("body")
            if value is not None and arms is not None:
                for arm in arms.named_children:
                    if arm.type != "match_arm":
                        continue
                    pattern = arm.child_by_field_name("pattern")
                    names = _rust_pattern_names(pattern, source)
                    if names:
                        found.append(Binding(arm.start_byte, tuple(names), (value,)))
        elif kind in {"assignment_expression", "compound_assignment_expr"}:
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is None or right is None:
                continue
            compound = kind == "compound_assignment_expr"
            if left.type == "identifier" and not compound:
                continue
            targets = _rust_store_targets(left, source)
            if targets:
                found.append(Binding(
                    node.start_byte, tuple(name for name, _ in targets), (right,),
                    strong=not compound and len(targets) == 1 and targets[0][1],
                ))
        elif kind == "for_expression":
            pattern, value = node.child_by_field_name("pattern"), node.child_by_field_name("value")
            if pattern is not None and value is not None:
                names = _rust_pattern_names(pattern, source)
                if names:
                    found.append(Binding(node.start_byte, tuple(names), (value,)))
        elif kind == "macro_invocation":
            macro = node.child_by_field_name("macro")
            tree = next((child for child in node.named_children if child.type == "token_tree"), None)
            if macro is not None and tree is not None and _text(source, macro) in {"write", "writeln"}:
                first = next((child for child in tree.named_children if child.type == "identifier"), None)
                if first is not None:
                    found.append(Binding(node.start_byte, (_text(source, first),), (tree,)))
    return found


def _rust_receiver_parameters(function: _Function) -> frozenset[str]:
    params = function.node.child_by_field_name("parameters")
    if params is not None and any(child.type == "self_parameter" for child in params.named_children):
        return frozenset({"self"})
    return frozenset()


def _rust_plain_targets(function: _Function) -> frozenset[str]:
    return frozenset(
        _text(function.source, left)
        for item in function.assignments
        if item.type == "assignment_expression"
        and (left := item.child_by_field_name("left")) is not None and left.type == "identifier"
    )


def _rust_resolve(edge: CallEdge, by_key: dict):
    target = by_key.get((edge.callee_file, edge.callee))
    if target is None:
        matches = [item for (path, name), item in by_key.items() if path == edge.callee_file and name.rsplit("::", 1)[-1] == edge.callee.rsplit("::", 1)[-1]]
        target = matches[0] if len(matches) == 1 else None
    return target


def _rust_literal(node):
    """Strip ``&``/parentheses around a struct literal; None when the node is not one."""
    while node is not None and node.type in {"reference_expression", "parenthesized_expression"} and node.named_children:
        node = node.named_children[-1]
    return node if node is not None and node.type == "struct_expression" else None


def _rust_object_fields(node, source: bytes):
    literal = _rust_literal(node)
    body = literal.child_by_field_name("body") if literal is not None else None
    if body is None:
        return None
    fields = {}
    for item in body.named_children:
        if item.type == "field_initializer":
            name, value = item.child_by_field_name("field"), item.child_by_field_name("value")
            if name is not None and value is not None:
                fields[_text(source, name)] = value
        elif item.type == "shorthand_field_initializer" and item.named_children:
            fields[_text(source, item.named_children[0])] = item.named_children[0]
    return fields


def _rust_constructed_variable(call, source: bytes):
    parent = call.parent
    while parent is not None and parent.type in {"reference_expression", "parenthesized_expression", "try_expression"}:
        call, parent = parent, parent.parent
    if parent is None:
        return None
    if parent.type == "let_declaration" and parent.child_by_field_name("value") == call:
        pattern = parent.child_by_field_name("pattern")
        if pattern is not None and pattern.type == "mut_pattern" and pattern.named_children:
            pattern = pattern.named_children[0]
        return _text(source, pattern) if pattern is not None and pattern.type == "identifier" else None
    if parent.type == "assignment_expression" and parent.child_by_field_name("right") == call:
        left = parent.child_by_field_name("left")
        return _rust_path(left, source) if left is not None else None
    return None


_RUST_ORIGIN_SOURCE = re.compile(
    r"\b(?:request|req)\s*\.\s*headers\s*\(\s*\)\s*\.\s*get\s*\(\s*(['\"])Origin\1\s*\)",
    re.IGNORECASE,
)


def _rust_is_origin_source(node, source: bytes) -> bool:
    return bool(_RUST_ORIGIN_SOURCE.search(_text(source, node)))


def _rust_cors_reflection_sink(function: _Function, call, origin_names: set[str], origin_fx=None) -> bool:
    """Match Origin aliases copied to a response header with credentials enabled."""
    if call.type != "call_expression" or _rust_call_name(call, function.source) != "insert":
        return False
    called = _text(function.source, call.child_by_field_name("function"))
    receiver = called.rsplit(".", 1)[0].replace(" ", "").casefold() if "." in called else ""
    if not receiver.endswith(".headers_mut()"):
        return False
    args = _rust_arguments(call)
    if len(args) != 2:
        return False
    header_text = _text(function.source, args[0])
    header_match = re.search(r"(?:from_static\s*\(\s*)?(['\"])(.*?)\1", header_text, re.DOTALL)
    if header_match is None or header_match.group(2).casefold() != "access-control-allow-origin":
        return False
    origin_node = args[1]
    if not _rust_is_origin_source(origin_node, function.source) and not _contains_identifier_base(
        origin_node, function.source, origin_names,
    ) and not (origin_fx is not None and origin_fx.flows(origin_node, origin_names)):
        return False
    for other in function.calls:
        if other == call or other.type != "call_expression" or _rust_call_name(other, function.source) != "insert":
            continue
        other_called = _text(function.source, other.child_by_field_name("function"))
        other_receiver = other_called.rsplit(".", 1)[0].replace(" ", "").casefold() if "." in other_called else ""
        other_args = _rust_arguments(other)
        if other_receiver != receiver or len(other_args) != 2:
            continue
        other_header = re.search(r"(?:from_static\s*\(\s*)?(['\"])(.*?)\1", _text(function.source, other_args[0]), re.DOTALL)
        if other_header is None or other_header.group(2).casefold() != "access-control-allow-credentials":
            continue
        credential_text = _text(function.source, other_args[1])
        if re.search(r"\bfrom_static\s*\(\s*(['\"])true\1\s*\)", credential_text, re.IGNORECASE):
            return True
    return False


def _rust_literal_bound(node, source: bytes) -> bool:
    """A struct literal stored straight into a variable: its fields are tracked on that variable."""
    literal = _rust_literal(node)
    return literal is not None and _rust_constructed_variable(literal, source) is not None


_RUST_ADAPTER = LanguageAdapter(
    language="rust",
    walk_scope=_walk_rust_scope,
    return_expressions=_rust_return_expressions,
    arguments=lambda call, source: (_rust_arguments(call), {}),
    edge_call=lambda function, edge: _rust_edge_call(function, edge),
    bindings=_rust_bindings,
    call_parts=_rust_call_parts,
    path_types=frozenset({"field_expression"}),
    identifier_types=frozenset({"identifier", "self"}),
    mutators=_RUST_MUTATORS,
    state_pattern=re.compile(r"\bself\b"),
    this_names=frozenset({"self"}),
    state_reads=True,
    constructed_variable=_rust_constructed_variable,
    object_fields=_rust_object_fields,
    receiver_parameters=_rust_receiver_parameters,
    path_of=_rust_path,
    base_of=_rust_base,
    resolve_target=_rust_resolve,
    plain_targets=_rust_plain_targets,
    transparent_types=frozenset({"reference_expression", "parenthesized_expression"}),
)


def _rust_path_clean(node, source: bytes) -> bool:
    return node.type == "call_expression" and _rust_is_path_sanitizer(node, source)


def _rust_is_path_sanitizer(call, source: bytes) -> bool:
    """A basename does not prove path containment for `.` or `..`."""
    return False

def _rust_models() -> dict[str, ClassModel]:
    return {
        "general": ClassModel("general", _rust_tainted_names_at, _rust_is_source, _contains_identifier_base, _rust_literal_bound),
        "structured": ClassModel(
            "structured", _rust_structured_names_at, _rust_is_structured_source,
            _contains_identifier_base, lambda _node, _source: False,
        ),
        "sensitive": ClassModel(
            "sensitive", _rust_sensitive_names_at, _rust_sensitive_request_source,
            _contains_identifier_base, _rust_literal_bound,
        ),
        "html": ClassModel(
            "html", _rust_html_tainted_names_at, _rust_is_source, _contains_identifier_base,
            lambda node, source: _rust_is_html_sanitized(node, source) or _rust_literal_bound(node, source),
        ),
        "path": ClassModel(
            "path", _rust_path_tainted_names_at, _rust_is_source, _contains_identifier_base,
            lambda node, source: _rust_path_clean(node, source) or _rust_literal_bound(node, source),
        ),
    }


def find_rust_graph_sql_candidates(repo_path: Path, call_graph: CallGraph | None, endpoints: list[dict]) -> tuple[list[dict], list[dict]]:
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for Rust graph-taint analysis"}]
    if "rust" in set(getattr(call_graph, "failed_languages", ())):
        return [], [{"reason": "Aletheore Rust call-graph extraction failed"}]
    edges = trusted_call_edges(call_graph)
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"Rust graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skipped = _rust_functions(repo_path)
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    models = _rust_models()
    origin_model = ClassModel(
        "request_origin", _rust_tainted_names_at, _rust_is_origin_source,
        _contains_identifier_base, lambda _node, _source: False,
    )
    models[origin_model.name] = origin_model
    flow = Flow(_RUST_ADAPTER, unique, outgoing, models)
    attach_inferred(flow, call_graph)
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    route_endpoints = _route_endpoint_index(endpoints)
    for root in _route_functions(functions, endpoints):
        body = root.node.child_by_field_name("body")
        sources = [node for node in _walk_rust_scope(body) if node.type in {"call_expression", "field_expression", "index_expression"} and _rust_is_source(node, root.source)] if body is not None else []
        sensitive_sources = [
            node for node in _walk_rust_scope(body)
            if node.type in {"call_expression", "field_expression", "index_expression"}
            and _rust_sensitive_request_source(node, root.source)
        ] if body is not None else []
        route_params = _route_parameter_names(root, route_endpoints)
        framework_params, framework_source_lines = _rust_request_parameter_sources(root)
        sensitive_parameter_names: set[str] = set()
        sensitive_parameter_lines: list[int] = []
        params_node = root.node.child_by_field_name("parameters")
        if params_node is not None:
            for parameter in params_node.named_children:
                text = _text(root.source, parameter)
                name = parameter.child_by_field_name("pattern")
                name_text = _text(root.source, name) if name is not None else ""
                if name_text and (
                    is_sensitive_value_text(text)
                    or re.search(r"\b(?:Json|Bytes|Body|String)\s*<", text)
                    or re.search(r"\b(?:body|payload)\b", text, re.IGNORECASE)
                ):
                    sensitive_parameter_names.add(name_text)
                    sensitive_parameter_lines.append(parameter.start_point[0] + 1)
        seeds = route_params | framework_params
        returned_sources = flow.returned_sources(root)
        if not sources and not seeds and not returned_sources:
            continue
        source_line = min(
            [node.start_point[0] + 1 for node in sources] + framework_source_lines,
            default=root.line,
        )
        sensitive_source_line = min(
            [node.start_point[0] + 1 for node in sensitive_sources] + sensitive_parameter_lines,
            default=root.line,
        )
        flow_source_file = root.path
        if not sources and not seeds and returned_sources:
            flow_source_file = returned_sources[0].source_file or root.path
            source_line = returned_sources[0].source_line or root.line
        root_origin_names = _rust_tainted_names_at(
            root, set(), None, flow.effects(root, origin_model), preserve_conditional=True,
        )
        structured_model = models["structured"]
        structured_root_names = _rust_structured_parameter_sources(root)
        structured_root_names = _rust_structured_names_at(
            root, structured_root_names, None, flow.effects(root, structured_model),
        )
        pending: list[tuple[_Function, frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(seeds), frozenset(seeds), frozenset(seeds), frozenset(structured_root_names), frozenset(root_origin_names), frozenset(sensitive_parameter_names), flow.returned_source_hops(root, flow_source_file))
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, path_seed_names, structured_seed_names, origin_names, sensitive_seed_names, hops = pending.pop()
            fx = {name: flow.effects(current, model) for name, model in models.items()}
            state = (current.key, seed_names, html_seed_names, path_seed_names, structured_seed_names, origin_names, sensitive_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            cross_file = flow_source_file != root.path or current.path != root.path or any(hop["file"] != root.path for hop in hops)
            if cross_file or current.key == root.key:
                for sink in current.calls:
                    cors_flow = _rust_cors_reflection_sink(
                        current, sink, set(origin_names), fx["request_origin"],
                    )
                    tainted = _rust_tainted_names_at(current, set(seed_names), sink.start_byte, fx["general"])
                    structured_names = _rust_structured_names_at(
                        current, set(structured_seed_names), sink.start_byte, fx["structured"],
                    )
                    sensitive_names = _rust_sensitive_names_at(
                        current, set(sensitive_seed_names), sink.start_byte, fx["sensitive"],
                    )
                    html_tainted = _rust_html_tainted_names_at(current, set(html_seed_names), sink.start_byte, fx["html"])
                    with use_fx(fx["general"]):
                        sql_flow = (cross_file or current.key == root.key) and _rust_is_sql_sink(current, sink, tainted)
                        nosql_flow = (cross_file or current.key == root.key) and _rust_is_nosql_sink(
                            current, sink, structured_names,
                        )
                        ssrf_flow = cross_file and _rust_is_ssrf_sink(current, sink, tainted)
                        command_flow = (cross_file or current.key == root.key) and _rust_is_command_sink(
                            current, sink, tainted,
                        )
                    path_tainted = _rust_path_tainted_names_at(current, set(path_seed_names), sink.start_byte, fx["path"])
                    with use_fx(fx["path"]):
                        path_flow = (cross_file or current.key == root.key) and _rust_is_path_sink(
                            current, sink, path_tainted,
                        )
                    with use_fx(fx["html"]):
                        xss_flow = cross_file and _rust_is_xss_sink(current, sink, html_tainted)
                    redirect_flow = (cross_file or current.key == root.key) and _rust_is_open_redirect_sink(
                        current, sink, tainted,
                    )
                    header_log_flow = _rust_header_log_sink(current, sink, tainted) if cross_file else None
                    with use_fx(fx["sensitive"]):
                        sensitive_log_flow = _rust_sensitive_log_sink(current, sink, sensitive_names)
                    if not sql_flow and not nosql_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow and not redirect_flow and not header_log_flow and not cors_flow and not sensitive_log_flow:
                        continue
                    line = sink.start_point[0] + 1
                    cors_args = _rust_arguments(sink) if cors_flow else []
                    cors_value = cors_args[1] if cors_args else None
                    candidate_source_file = current.path if cors_flow else flow_source_file
                    candidate_source_line = cors_value.start_point[0] + 1 if cors_value is not None else source_line
                    if sensitive_log_flow:
                        candidate_source_file = root.path
                        candidate_source_line = sensitive_source_line
                    rule_id = (
                        "rust-graph-sensitive-data-in-logs" if sensitive_log_flow else
                        "rust-graph-cors-origin-reflection" if cors_flow else
                        ("rust-graph-cross-file-nosql-injection" if cross_file else "rust-graph-route-nosql-injection") if nosql_flow else
                        "rust-graph-cross-file-ssrf" if ssrf_flow else
                        ("rust-graph-cross-file-command-injection" if cross_file else "rust-graph-route-command-injection") if command_flow else
                        ("rust-graph-cross-file-path-traversal" if cross_file else "rust-graph-route-path-traversal") if path_flow else
                        "rust-graph-cross-file-reflected-xss" if xss_flow else
                        ("rust-graph-cross-file-open-redirect" if cross_file else "rust-graph-route-open-redirect") if redirect_flow else
                        "rust-graph-cross-file-header-log-injection" if header_log_flow else
                        ("rust-graph-cross-file-sql-injection" if cross_file else "rust-graph-route-sql-injection")
                    )
                    identity = (current.path, line, root.path, source_line, rule_id)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    guard = guard_annotation(
                        "rust", flow, root, hops, current, sink,
                        set(tainted | structured_names | sensitive_names | html_tainted | path_tainted), rule_id,
                    )
                    findings.append({
                        "tool": "aletheore_graph", "rule_id": rule_id,
                        "rule_name": (
                            "Sensitive request data may reach a Rust logger through Aletheore's resolved call graph"
                            if sensitive_log_flow else
                            "Request Origin may be reflected into a credentialed Rust CORS response"
                            if cors_flow else
                            "Structured request-controlled JSON may reach a typed MongoDB query through Aletheore's native Rust graph"
                            if nosql_flow else
                            "Request input may reach an outbound HTTP URL through a resolved cross-file call path"
                            if ssrf_flow else "Request input may reach shell execution through a resolved cross-file call path"
                            if command_flow else "Request input may reach a filesystem operation through a resolved cross-file call path"
                            if path_flow else "Request input may reach unsafe HTML output through a resolved cross-file call path"
                            if xss_flow else "Request input may reach an HTTP redirect destination through the native Rust graph"
                            if redirect_flow else "Request input may reach dynamic SQL through Aletheore's native Rust graph"
                            if not header_log_flow else "Request input may reach an HTTP response header or log message through a resolved cross-file call path"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-532" if sensitive_log_flow else "CWE-942" if cors_flow else "CWE-943" if nosql_flow else "CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-601" if redirect_flow else "CWE-113" if header_log_flow == "header" else "CWE-117" if header_log_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "column": sink.start_point[1] + 1,
                        "message": (
                            "Sensitive request data reaches a Rust logger through Aletheore's resolved call graph; redact credentials and avoid logging request bodies."
                            if sensitive_log_flow else
                            "Request-derived Rust Origin is copied to Access-Control-Allow-Origin while credentials are enabled; validate the Origin against an explicit allowlist."
                            if cors_flow else
                            "Request-controlled Rust JSON reaches a typed MongoDB filter or pipeline through Aletheore's native call graph; construct filters from server-owned operators and validate scalar fields."
                            if nosql_flow else
                            "Request-derived Rust input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived Rust input reaches shell execution through Aletheore's resolved cross-file call graph; avoid shell interpreters or pass validated arguments separately."
                            if command_flow else "Request-derived Rust input reaches a filesystem operation through Aletheore's resolved cross-file call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived Rust input reaches an Html or RawHtml response wrapper through Aletheore's resolved cross-file call graph; escape it or sanitize markup first."
                            if xss_flow else "Request-derived Rust input reaches an HTTP redirect destination through Aletheore's graph; allow only local paths or validate external origins."
                            if redirect_flow else "Request-derived Rust input reaches dynamic SQL through Aletheore's native graph; bind values with the database API."
                            if not header_log_flow else "Request-derived Rust input reaches an HTTP header or log message through Aletheore's resolved cross-file call graph; remove both carriage returns and line feeds before emitting it."
                        ),
                        "flow_source": {"file": candidate_source_file, "line": candidate_source_line}, "flow_hops": list(hops),
                    })
                    findings[-1]["guard"] = guard
            for edge in outgoing.get(current.key, ()):
                target = _rust_resolve(edge, unique)
                if target is None or target.line != edge.callee_line:
                    continue
                call = _rust_edge_call(current, edge)
                if call is None:
                    continue
                tainted = _rust_tainted_names_at(current, set(seed_names), call.start_byte, fx["general"])
                structured_names = _rust_structured_names_at(
                    current, set(structured_seed_names), call.start_byte, fx["structured"],
                )
                sensitive_names = _rust_sensitive_names_at(
                    current, set(sensitive_seed_names), call.start_byte, fx["sensitive"],
                )
                html_tainted = _rust_html_tainted_names_at(current, set(html_seed_names), call.start_byte, fx["html"])
                path_tainted = _rust_path_tainted_names_at(current, set(path_seed_names), call.start_byte, fx["path"])
                origin_tainted = _rust_tainted_names_at(
                    current, set(origin_names), call.start_byte, fx["request_origin"], preserve_conditional=True,
                )
                transferred = flow.transfer(current, call, target, tainted, models["general"])
                structured_transferred = flow.transfer(
                    current, call, target, structured_names, models["structured"],
                )
                sensitive_transferred = flow.transfer(
                    current, call, target, sensitive_names, models["sensitive"],
                )
                html_transferred = flow.transfer(current, call, target, html_tainted, models["html"])
                path_transferred = flow.transfer(current, call, target, path_tainted, models["path"])
                origin_transferred = flow.transfer(current, call, target, origin_tainted, origin_model)
                if transferred or structured_transferred or html_transferred or path_transferred or origin_transferred or sensitive_transferred:
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), frozenset(path_transferred), frozenset(structured_transferred), frozenset(origin_transferred), frozenset(sensitive_transferred), (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"Rust graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped
