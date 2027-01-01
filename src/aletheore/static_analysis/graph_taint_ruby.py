"""Bounded Aletheore-native Ruby cross-file SQL candidates."""

from __future__ import annotations

import re
import ast as python_ast
from dataclasses import replace
from pathlib import Path

from tree_sitter import Parser

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import RUBY_LANGUAGE, _iter_source_files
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
    Binding, ClassModel, Flow, LanguageAdapter, conditional_write_may_skip, fx_contains, fx_event, fx_flows, fx_steps,
    make_base_of, make_path_of, use_fx,
)
from aletheore.static_analysis.graph_taint_models import (
    is_header_log_sanitizer,
    is_html_sanitizer,
    is_ldap_filter_sanitizer,
    is_path_containment_guard,
    is_structured_json_source,
    is_sensitive_request_source,
    request_source_text,
)

_contains_identifier = fx_contains(_contains_identifier_base)
_RUBY_FUNCTIONS = {"method", "singleton_method"}
_RUBY_SQL_SINKS = {"execute", "exec_query", "exec_insert", "exec_update", "exec_delete", "select_all", "find_by_sql"}
_RUBY_HTTP_METHODS = {"get", "post", "get_response"}


def _ruby_name(node, source: bytes) -> str:
    name = node.child_by_field_name("name") or node.child_by_field_name("method")
    return _text(source, name) if name is not None else ""


def _ruby_qualified_name(node, source: bytes) -> str:
    method = _ruby_name(node, source)
    owner = _ruby_owner(node, source)
    return f"{owner}.{method}" if owner else method


def _ruby_owner(node, source: bytes) -> str:
    scopes = []
    current = node.parent
    while current is not None:
        if current.type in {"class", "module"}:
            name = current.child_by_field_name("name")
            if name is not None:
                scopes.append(_text(source, name).replace("::", "."))
        current = current.parent
    return _ruby_scope_path(reversed(scopes))


def _ruby_declaration_owner(node, source: bytes) -> str:
    name = node.child_by_field_name("name")
    if name is None:
        return _ruby_owner(node, source)
    scopes = list(reversed([
        _text(source, ancestor.child_by_field_name("name")).replace("::", ".")
        for ancestor in _walk_ancestors(node)
        if ancestor.type in {"class", "module"} and ancestor.child_by_field_name("name") is not None
    ]))
    scopes.append(_text(source, name).replace("::", "."))
    return _ruby_scope_path(scopes)


def _walk_ancestors(node):
    current = node.parent
    while current is not None:
        yield current
        current = current.parent


def _ruby_scope_path(scopes) -> str:
    parts: list[str] = []
    for scope in scopes:
        normalized = [part for part in scope.split(".") if part]
        if not normalized:
            continue
        prefix = ".".join(parts)
        joined = ".".join(normalized)
        if prefix and (joined == prefix or joined.startswith(prefix + ".")):
            parts = normalized
        else:
            parts.extend(normalized)
    return ".".join(parts)


def _ruby_parameters(node, source: bytes) -> tuple[str, ...]:
    params = node.child_by_field_name("parameters")
    if params is None:
        return ()
    return tuple(
        _text(source, item).lstrip("*")
        for item in _walk(params)
        if item.type == "identifier" and item.parent is not None
        and item.parent.type in {"method_parameters", "optional_parameter", "keyword_parameter", "splat_parameter", "hash_splat_parameter", "block_parameter"}
    )


def _ruby_functions(repo_path: Path):
    indexed: dict[tuple[str, str], list[_Function]] = {}
    skipped: list[dict] = []
    exit_overrides: dict[str, set[str]] = {}
    included_modules: dict[str, set[str]] = {}
    superclasses: dict[str, set[str]] = {}
    defined_owners: set[str] = set()
    parser = Parser(RUBY_LANGUAGE)
    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix != ".rb":
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"Ruby graph-taint pass reached its {_MAX_PYTHON_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "Ruby file was unreadable"})
            continue
        tree = parser.parse(source)
        if tree.root_node.has_error:
            skipped.append({"path": relative, "reason": "Ruby file did not parse cleanly for graph-taint analysis"})
            continue
        if sum(1 for _ in _walk(tree.root_node)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"Ruby AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        for node in _walk(tree.root_node):
            if node.type in {"class", "module"}:
                owner = _ruby_declaration_owner(node, source)
                if owner:
                    defined_owners.add(owner)
                    superclass = node.child_by_field_name("superclass")
                    if node.type == "class" and superclass is not None:
                        parent = _text(source, superclass).lstrip("<").strip().replace("::", ".")
                        if parent:
                            superclasses.setdefault(owner, set()).add(parent)
            if node.type in _RUBY_FUNCTIONS:
                method_name = _ruby_name(node, source)
                if method_name in {"exit", "abort", "raise", "fail"}:
                    exit_overrides.setdefault(_ruby_owner(node, source), set()).add(method_name)
            elif node.type == "call":
                method = node.child_by_field_name("method")
                arguments = node.child_by_field_name("arguments")
                if method is not None and _text(source, method) in {"include", "prepend"} and arguments is not None:
                    owner = _ruby_owner(node, source)
                    modules = {_text(source, item).replace("::", ".") for item in arguments.named_children}
                    if owner:
                        included_modules.setdefault(owner, set()).update(modules)
                if method is not None and _text(source, method) in {"define_method", "alias_method"} and arguments is not None:
                    for item in arguments.named_children[:1]:
                        value = _text(source, item).strip(":'\" ")
                        if value in {"exit", "abort", "raise", "fail"}:
                            exit_overrides.setdefault(_ruby_owner(node, source), set()).add(value)
            elif node.type == "alias":
                declared = node.child_by_field_name("name") or (node.named_children[0] if node.named_children else None)
                if declared is not None:
                    value = _text(source, declared).strip(":'\" ")
                    if value in {"exit", "abort", "raise", "fail"}:
                        exit_overrides.setdefault(_ruby_owner(node, source), set()).add(value)
            if node.type not in _RUBY_FUNCTIONS:
                continue
            body = node.child_by_field_name("body")
            scoped = tuple(_walk(body)) if body is not None else ()
            fn = _Function(
                relative, _ruby_qualified_name(node, source), node.start_point[0] + 1,
                node, source, _ruby_parameters(node, source),
                tuple(sorted((item for item in scoped if item.type in {"assignment", "operator_assignment"}), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped if item.type == "call"), key=lambda item: item.start_byte)),
            )
            indexed.setdefault(fn.key, []).append(fn)
    if skipped:
        exit_overrides.setdefault("", set()).update({"exit", "abort", "raise", "fail"})
    def module_exit_overrides(module: str, visited: set[str]) -> set[str]:
        if module == "Kernel" or module in visited:
            return set()
        if module not in defined_owners:
            return {"exit", "abort", "raise", "fail"}
        visited.add(module)
        found = set(exit_overrides.get(module, set()))
        for nested in included_modules.get(module, ()):
            found.update(module_exit_overrides(nested, visited))
        return found

    for owner, modules in included_modules.items():
        for module in modules:
            exit_overrides.setdefault(owner, set()).update(module_exit_overrides(module, set()))
    for _ in range(len(defined_owners)):
        changed = False
        for owner, parents in superclasses.items():
            inherited = exit_overrides.setdefault(owner, set())
            before = len(inherited)
            for parent in parents:
                candidates = {
                    candidate for candidate in defined_owners
                    if candidate == parent
                }
                if not candidates and parent not in {"Object", "BasicObject"}:
                    inherited.update({"exit", "abort", "raise", "fail"})
                for candidate in candidates:
                    inherited.update(exit_overrides.get(candidate, set()))
                    inherited.update(superclass_ancestors(candidate, superclasses, exit_overrides, defined_owners))
            changed = changed or len(inherited) != before
        if not changed:
            break
    global_overrides = exit_overrides.get("", set())
    indexed = {
        key: [
            replace(
                fn,
                ruby_exit_overrides=frozenset(
                    global_overrides | exit_overrides.get(_ruby_owner(fn.node, fn.source), set())
                ),
            )
            for fn in values
        ]
        for key, values in indexed.items()
    }
    return indexed, skipped


def superclass_ancestors(owner, superclasses, exit_overrides, defined_owners, seen=None):
    seen = set() if seen is None else seen
    if owner in seen:
        return set()
    seen.add(owner)
    result = set()
    for parent in superclasses.get(owner, ()):
        candidates = {candidate for candidate in defined_owners if candidate == parent}
        if not candidates and parent not in {"Object", "BasicObject"}:
            result.update({"exit", "abort", "raise", "fail"})
        for candidate in candidates:
            result.update(exit_overrides.get(candidate, set()))
            result.update(superclass_ancestors(candidate, superclasses, exit_overrides, defined_owners, seen))
    return result


def _ruby_is_source(node, source: bytes) -> bool:
    return request_source_text("ruby", _text(source, node))


def _ruby_sensitive_request_source(node, source: bytes) -> bool:
    return is_sensitive_request_source("ruby", _text(source, node))


def _ruby_sensitive_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
) -> set[str]:
    """Track request fields with sensitive names and full request bodies."""
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        name = _text(function.source, left).lstrip("$")
        if fx_flows(
            fx, right, function.source, names,
            _ruby_sensitive_request_source, _contains_identifier_base,
        ):
            names.add(name)
        else:
            names.discard(name)
    return names


def _ruby_sensitive_log_sinks(function: _Function):
    for call in function.calls:
        if call.type != "call":
            continue
        method = _ruby_call_name(call, function.source).casefold()
        receiver = _text(function.source, call.child_by_field_name("receiver")).casefold()
        if method in {"error", "warn", "info", "debug", "trace", "fatal", "log"} and "logger" in receiver:
            for value in _ruby_arguments(call):
                yield call, value


def _ruby_structured_source(node, source: bytes) -> bool:
    return is_structured_json_source("ruby", _text(source, node))


def _ruby_structured_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        name = _text(function.source, left)
        if _ruby_flows(fx, right, function.source, names) or _ruby_structured_source(right, function.source):
            names.add(name)
        else:
            names.discard(name)
    return names


def _ruby_nosql_sink(function: _Function, call, structured_names: set[str]) -> bool:
    method = _ruby_call_name(call, function.source).casefold()
    if method not in {"find", "find_one", "update_one", "update_many", "replace_one", "delete_one", "delete_many", "aggregate"}:
        return False
    receiver = _text(function.source, call.child_by_field_name("receiver")).casefold()
    # Keep this specific to collection APIs; ActiveRecord's User.find(id) is scalar lookup.
    if not re.search(r"(?:collection|mongo|\bcoll\b)", receiver):
        return False
    args = _ruby_arguments(call)
    if not args:
        return False
    query = args[0]
    return _ruby_structured_source(query, function.source) or _contains_identifier(query, function.source, structured_names)


def _ruby_call_name(call, source: bytes) -> str:
    method = call.child_by_field_name("method")
    return _text(source, method).lstrip(":") if method is not None else ""


def _ruby_arguments(call):
    arguments = call.child_by_field_name("arguments")
    return list(arguments.named_children) if arguments is not None else []


def _ruby_is_ssrf_sink(function: _Function, call, tainted: set[str]) -> bool:
    method = _ruby_call_name(call, function.source).casefold()
    receiver = _text(function.source, call.child_by_field_name("receiver")).casefold()
    if method == "open" and receiver.endswith("uri"):
        url_index = 0
    elif method in _RUBY_HTTP_METHODS and "net::http" in receiver:
        url_index = 0
    else:
        return False
    args = _ruby_arguments(call)
    return len(args) > url_index and (
        _ruby_is_source(args[url_index], function.source) or _contains_identifier(args[url_index], function.source, tainted)
    )


def _ruby_is_command_sink(function: _Function, call, tainted: set[str]) -> bool:
    method = _ruby_call_name(call, function.source).casefold()
    receiver = _text(function.source, call.child_by_field_name("receiver")).casefold()
    args = _ruby_arguments(call)
    if method in {"system", "exec"} and receiver not in {"", "kernel", "::kernel"}:
        return False
    if method == "popen" and receiver not in {"io", "::io"}:
        return False
    if method not in {"system", "exec", "popen"} or not args:
        return False
    command = args[0]
    if not (_ruby_is_source(command, function.source) or _contains_identifier(command, function.source, tainted)):
        return False
    if _ruby_command_is_shell_escaped(function, command, tainted):
        return False
    text = _text(function.source, command)
    text = re.sub(
        r"(?:Shellwords(?:::|\.)\s*)?(?:shell)?escape\s*\(\s*[A-Za-z_]\w*\s*\)|\b[A-Za-z_]\w*\.shellescape\b",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return request_source_text("ruby", text) or any(
        re.search(rf"\b{re.escape(name)}\b", text) for name in tainted
    )


def _ruby_command_is_shell_escaped(function: _Function, command, tainted: set[str]) -> bool:
    candidates = [
        node for node in _walk(command)
        if _ruby_is_source(node, function.source)
        or node.type in {"identifier", "instance_variable"}
        and _text(function.source, node) in tainted
    ]
    untrusted_values = [
        node for node in candidates
        if not any(
            other is not node
            and node.start_byte <= other.start_byte and other.end_byte <= node.end_byte
            for other in candidates
        )
    ]
    if not untrusted_values:
        return False
    for value in untrusted_values:
        current = value
        escaped = False
        while current is not None and current.start_byte >= command.start_byte and current.end_byte <= command.end_byte:
            if current.type == "call":
                method = _ruby_call_name(current, function.source).casefold()
                receiver = _text(function.source, current.child_by_field_name("receiver")).casefold()
                if (method == "escape" and receiver in {"shellwords", "shellwords::shellwords"}) or (
                    method == "shellescape" and bool(receiver)
                ):
                    escaped = True
                    break
            current = current.parent
        if not escaped:
            return False
    return True


def _ruby_is_open_redirect_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _ruby_call_name(call, function.source).casefold() != "redirect_to":
        return False
    args = _ruby_arguments(call)
    return bool(args) and (
        _ruby_is_source(args[0], function.source) or _contains_identifier(args[0], function.source, tainted)
    )


def _ruby_is_template_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _ruby_call_name(call, function.source).casefold() not in {"new", "compile"}:
        return False
    receiver = call.child_by_field_name("receiver")
    qualified = _text(function.source, receiver).casefold() if receiver is not None else ""
    if qualified not in {"erb", "haml::engine"}:
        return False
    args = _ruby_arguments(call)
    return bool(args) and (
        _ruby_is_source(args[0], function.source)
        or _contains_identifier(args[0], function.source, tainted)
    )


def _ruby_is_xxe_sink(function: _Function, call, tainted: set[str]) -> bool:
    method = _ruby_call_name(call, function.source).casefold()
    receiver = _text(function.source, call.child_by_field_name("receiver")).casefold()
    direct_nokogiri_parse = method == "xml" and receiver in {"nokogiri", "nokogiri::xml"}
    document_parse = method == "parse" and "nokogiri::xml::document" in receiver
    if not direct_nokogiri_parse and not document_parse:
        return False
    args = _ruby_arguments(call)
    if not args or not (
        _ruby_is_source(args[0], function.source)
        or _contains_identifier(args[0], function.source, tainted)
    ):
        return False
    # Nokogiri keeps entity substitution disabled by default. Require explicit
    # NOENT in the parser options before treating the XML data as entity-enabled.
    options = " ".join(_text(function.source, arg) for arg in args[1:])
    return bool(re.search(r"\b(?:Nokogiri::XML::ParseOptions::)?NOENT\b", options, re.IGNORECASE))


def _ruby_is_ldap_filter_sanitized(function: _Function, expression, tainted: set[str]) -> bool:
    candidates = [
        node for node in _walk(expression)
        if _ruby_is_source(node, function.source)
        or node.type in {"identifier", "instance_variable"}
        and _text(function.source, node) in tainted
    ]
    values = [
        node for node in candidates
        if not any(
            other is not node
            and node.start_byte <= other.start_byte and other.end_byte <= node.end_byte
            for other in candidates
        )
    ]
    if not values:
        return False
    for value in values:
        current = value
        escaped = False
        while current is not None and current.start_byte >= expression.start_byte and current.end_byte <= expression.end_byte:
            if current.type == "call":
                receiver = _text(function.source, current.child_by_field_name("receiver"))
                qualified = f"{receiver}.{_ruby_call_name(current, function.source)}" if receiver else _ruby_call_name(current, function.source)
                if is_ldap_filter_sanitizer("ruby", qualified):
                    escaped = True
                    break
            current = current.parent
        if not escaped:
            return False
    return True


def _ruby_is_ldap_sink(function: _Function, call, tainted: set[str]) -> bool:
    method = _ruby_call_name(call, function.source).casefold()
    receiver = _text(function.source, call.child_by_field_name("receiver")).casefold()
    if method != "construct" or receiver not in {"net::ldap::filter", "ldap::filter"}:
        return False
    args = _ruby_arguments(call)
    if not args:
        return False
    filter_expression = args[0]
    if _ruby_is_ldap_filter_sanitized(function, filter_expression, tainted):
        return False
    return _ruby_is_source(filter_expression, function.source) or _contains_identifier(
        filter_expression, function.source, tainted,
    )


def _ruby_is_xpath_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _ruby_call_name(call, function.source).casefold() not in {"xpath", "at_xpath"}:
        return False
    if call.child_by_field_name("receiver") is None:
        return False
    args = _ruby_arguments(call)
    if not args:
        return False
    expression = args[0]
    return _ruby_is_source(expression, function.source) or _contains_identifier(
        expression, function.source, tainted,
    )


def _ruby_flows(fx, node, source: bytes, names: set[str]) -> bool:
    if fx is None:
        return _ruby_is_source(node, source) or _contains_identifier_base(node, source, names)
    return fx.flows(node, names)


def _ruby_tainted_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
    preserve_conditional: bool = False,
) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        name = _text(function.source, left)
        if assignment.type == "operator_assignment":
            if _ruby_flows(fx, right, function.source, names):
                names.add(name)
            continue
        if _ruby_flows(fx, right, function.source, names):
            names.add(name)
        elif not (preserve_conditional and name in names and conditional_write_may_skip(assignment, function.node)):
            names.discard(name)
    return names


def _ruby_is_html_sanitized(node, source: bytes) -> bool:
    if node.type != "call":
        return False
    receiver = node.child_by_field_name("receiver")
    qualified = _text(source, receiver) + "." if receiver is not None else ""
    return is_html_sanitizer("ruby", qualified + _ruby_call_name(node, source))


def _ruby_html_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        name = _text(function.source, left)
        if assignment.type == "operator_assignment":
            if _ruby_flows(fx, right, function.source, names):
                names.add(name)
            continue
        if _ruby_is_html_sanitized(right, function.source):
            names.discard(name)
        elif _ruby_flows(fx, right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _ruby_is_xss_sink(function: _Function, call, tainted: set[str]) -> bool:
    method = _ruby_call_name(call, function.source).casefold()
    receiver = call.child_by_field_name("receiver")
    args = _ruby_arguments(call)
    if method == "html_safe" and receiver is not None:
        return not _ruby_is_html_sanitized(receiver, function.source) and (
            _ruby_is_source(receiver, function.source) or _contains_identifier(receiver, function.source, tainted)
        )
    if method == "raw" and receiver is None and args:
        value = args[0]
        return not _ruby_is_html_sanitized(value, function.source) and (
            _ruby_is_source(value, function.source) or _contains_identifier(value, function.source, tainted)
        )
    return False


def _ruby_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        name = _text(function.source, left)
        if assignment.type == "operator_assignment":
            if _ruby_flows(fx, right, function.source, names):
                names.add(name)
            continue
        if right.type == "call" and _ruby_is_path_sanitizer(right, function.source):
            names.discard(name)
        elif _ruby_flows(fx, right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _ruby_is_path_sink(function: _Function, call, tainted: set[str]) -> bool:
    method = _ruby_call_name(call, function.source).casefold()
    receiver = _text(function.source, call.child_by_field_name("receiver")).casefold()
    args = _ruby_arguments(call)
    if receiver in {"fileutils", "::fileutils"} and method in {"cp", "cp_r", "mv", "mkdir_p"}:
        paths = args[:2] if method in {"cp", "cp_r", "mv"} else args[:1]
        return any(
            not (path.type == "call" and _ruby_is_path_sanitizer(path, function.source))
            and (_ruby_is_source(path, function.source) or _contains_identifier(path, function.source, tainted))
            and not _ruby_path_is_proven_contained(function, path, call, tainted)
            for path in paths
        )
    if method not in {"read", "binread", "open", "write", "binwrite", "delete", "unlink", "chmod", "chown"}:
        if method not in {"rename", "link", "symlink"}:
            return False
    if receiver not in {"file", "::file", "pathname"}:
        return False
    if not args:
        return False
    paths = args[:2] if method in {"rename", "link", "symlink"} else args[:1]
    return any(
        not (path.type == "call" and _ruby_is_path_sanitizer(path, function.source))
        and (_ruby_is_source(path, function.source) or _contains_identifier(path, function.source, tainted))
        and not _ruby_path_is_proven_contained(function, path, call, tainted)
        for path in paths
    )


def _ruby_path_is_proven_contained(function: _Function, sink_path, sink, tainted: set[str]) -> bool:
    """Prove a realpathed Ruby candidate is under a realpathed fixed root."""
    if sink_path.type != "identifier" or not is_path_containment_guard("ruby", "realpath"):
        return False
    source = function.source
    candidate_name = _text(source, sink_path)
    body = function.node.child_by_field_name("body")
    if body is None:
        return False

    def call_is(node, receiver: str, method: str) -> bool:
        return (
            node is not None and node.type == "call"
            and _text(source, node.child_by_field_name("receiver")) == receiver
            and _ruby_call_name(node, source).casefold() == method.casefold()
        )

    def direct_statement(node, block):
        current = node
        while current is not None and current.parent != block:
            current = current.parent
        return current if current is not None and current.parent == block else None

    assignments = [node for node in _walk(body) if node.type == "assignment"]
    for candidate_assignment in assignments:
        left = candidate_assignment.child_by_field_name("left")
        right = candidate_assignment.child_by_field_name("right")
        if (
            left is None or left.type != "identifier" or _text(source, left) != candidate_name
            or not call_is(right, "::File", "realpath")
        ):
            continue
        if not is_path_containment_guard("ruby", "join"):
            continue
        candidate_args = _ruby_arguments(right)
        join_call = candidate_args[0] if len(candidate_args) == 1 else None
        if not call_is(join_call, "::File", "join"):
            continue
        join_args = _ruby_arguments(join_call)
        if len(join_args) < 2 or join_args[0].type != "identifier":
            continue
        root_name = _text(source, join_args[0])
        if not any(_ruby_is_source(arg, source) or _contains_identifier(arg, source, tainted) for arg in join_args[1:]):
            continue

        root_assignments = []
        for assignment in assignments:
            root_left = assignment.child_by_field_name("left")
            root_right = assignment.child_by_field_name("right")
            if (
                root_left is None or root_left.type != "identifier" or _text(source, root_left) != root_name
                or not call_is(root_right, "::File", "realpath")
            ):
                continue
            root_args = _ruby_arguments(root_right)
            if len(root_args) == 1 and root_args[0].type == "string" and re.match(r'^"/(?:[^"\\]|\\.)*"$', _text(source, root_args[0])):
                root_assignments.append(assignment)
        prior_roots = [item for item in root_assignments if item.start_byte < candidate_assignment.start_byte]
        if not prior_roots:
            continue
        root_assignment = max(prior_roots, key=lambda item: item.start_byte)

        for guard in (item for item in _walk(body) if item.type == "if"):
            condition = guard.child_by_field_name("condition")
            consequence = guard.child_by_field_name("consequence")
            if condition is None or consequence is None or not call_is(condition, candidate_name, "start_with?"):
                continue
            if not is_path_containment_guard("ruby", "start_with?"):
                continue
            guard_args = _ruby_arguments(condition)
            if len(guard_args) != 1 or guard_args[0].type != "binary":
                continue
            prefix = guard_args[0]
            prefix_left, prefix_right = prefix.child_by_field_name("left"), prefix.child_by_field_name("right")
            if (
                prefix_left is None or prefix_left.type != "identifier" or _text(source, prefix_left) != root_name
                or prefix_right is None or _text(source, prefix_right) != "::File::SEPARATOR"
            ):
                continue
            if not (consequence.start_byte <= sink.start_byte < consequence.end_byte):
                continue
            if not (
                direct_statement(root_assignment, body)
                and direct_statement(candidate_assignment, body)
                and root_assignment.end_byte <= candidate_assignment.start_byte < guard.start_byte
            ):
                continue
            changed = False
            for assignment in assignments:
                if not root_assignment.start_byte < assignment.start_byte < sink.start_byte:
                    continue
                changed_left = assignment.child_by_field_name("left")
                if changed_left is None or changed_left.type != "identifier":
                    continue
                changed_name = _text(source, changed_left)
                if changed_name == root_name or (
                    changed_name == candidate_name and assignment.start_byte > candidate_assignment.start_byte
                ):
                    changed = True
                    break
            if not changed:
                return True
    return False


def _ruby_event_stream_writes(function: _Function):
    """Yield writes inside an open stream or an explicit connection fan-out."""
    body = function.node.child_by_field_name("body")
    if body is None:
        return
    for node in _walk(body):
        if node.type != "binary":
            continue
        operator = node.child_by_field_name("operator")
        right = node.child_by_field_name("right")
        if operator is None or _text(function.source, operator) != "<<" or right is None:
            continue
        parent = node.parent
        while parent is not None and parent != body:
            if parent.type in {"call", "call_with_block"}:
                method = _ruby_call_name(parent, function.source).casefold()
                receiver = _text(function.source, parent.child_by_field_name("receiver")).casefold()
                arguments = " ".join(_text(function.source, arg) for arg in _ruby_arguments(parent)).casefold()
                if method == "each" and receiver.endswith("connections"):
                    yield node
                    break
                if method == "stream" and "keep_open" in arguments:
                    yield node
                    break
            parent = parent.parent


def _ruby_event_stream_value(function: _Function, node, tainted: set[str], fx) -> bool:
    value = node.child_by_field_name("right")
    return value is not None and _ruby_flows(fx, value, function.source, tainted)


def _ruby_header_log_sinks(function: _Function):
    body = function.node.child_by_field_name("body")
    if body is None:
        return
    for node in _walk(body):
        if node.type == "assignment":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            obj = left.child_by_field_name("object") if left is not None and left.type == "element_reference" else None
            owner = _text(function.source, obj).casefold() if obj is not None else ""
            if right is not None and re.search(r"(?:^|[.@])headers$", owner):
                yield node, right
        elif node.type == "call":
            method = _ruby_call_name(node, function.source).casefold()
            receiver = _text(function.source, node.child_by_field_name("receiver")).casefold()
            args = _ruby_arguments(node)
            if "logger" in receiver and method in {"error", "warn", "info", "debug", "trace", "fatal", "log"} and args:
                yield node, args[0]


_RUBY_ORIGIN_SOURCE = re.compile(
    r"\b(?:request|req)\s*\.\s*headers\s*\[\s*['\"]Origin['\"]\s*\]",
    re.IGNORECASE,
)


def _ruby_is_origin_source(node, source: bytes) -> bool:
    return bool(_RUBY_ORIGIN_SOURCE.search(_text(source, node)))


def _ruby_cors_reflection_sink(function: _Function, assignment, origin_names: set[str], origin_fx=None) -> bool:
    """Match request Origin aliases and credentials on one header map."""
    if assignment.type != "assignment":
        return False
    target = assignment.child_by_field_name("left")
    value = assignment.child_by_field_name("right")
    if target is None or value is None or target.type != "element_reference" or len(target.named_children) < 2:
        return False
    receiver = _text(function.source, target.named_children[0]).replace(" ", "").casefold()
    try:
        key = python_ast.literal_eval(_text(function.source, target.named_children[1]))
    except (RecursionError, SyntaxError, ValueError):
        return False
    if not isinstance(key, str) or key.casefold() != "access-control-allow-origin":
        return False
    if not _ruby_is_origin_source(value, function.source) and not _contains_identifier_base(
        value, function.source, origin_names,
    ) and not (origin_fx is not None and origin_fx.flows(value, origin_names)):
        return False
    for other in function.assignments:
        if other == assignment or other.type != "assignment":
            continue
        other_target = other.child_by_field_name("left")
        other_value = other.child_by_field_name("right")
        if other_target is None or other_value is None or other_target.type != "element_reference" or len(other_target.named_children) < 2:
            continue
        if _text(function.source, other_target.named_children[0]).replace(" ", "").casefold() != receiver:
            continue
        try:
            other_key = python_ast.literal_eval(_text(function.source, other_target.named_children[1]))
        except (RecursionError, SyntaxError, ValueError):
            continue
        credential_text = _text(function.source, other_value).strip()
        try:
            credential_value = python_ast.literal_eval(credential_text)
        except (RecursionError, SyntaxError, ValueError):
            credential_value = None
        if (
            isinstance(other_key, str)
            and other_key.casefold() == "access-control-allow-credentials"
            and (credential_text.casefold() == "true" or credential_value is True or isinstance(credential_value, str) and credential_value.casefold() == "true")
        ):
            return True
    return False


def _ruby_header_log_sanitized(node, source: bytes) -> bool:
    while node.type in {"parenthesized_statements", "argument_list"} and len(node.named_children) == 1:
        node = node.named_children[0]
    if node.type != "call":
        return False
    method = _ruby_call_name(node, source).casefold()
    args = _ruby_arguments(node)
    if not args:
        return False
    controls = _text(source, args[0]).casefold()
    removes_controls = "\\r" in controls and "\\n" in controls
    if not is_header_log_sanitizer("ruby", method):
        return False
    if method == "delete":
        return removes_controls
    if not removes_controls or len(args) < 2:
        return False
    replacement_node = args[1]
    if replacement_node.type != "string" or any(child.type == "interpolation" for child in _walk(replacement_node)):
        return False
    replacement = _text(source, replacement_node).strip("'\"").casefold()
    return "\\r" not in replacement and "\\n" not in replacement and "\r" not in replacement and "\n" not in replacement


def _ruby_edge_call(function: _Function, edge: CallEdge):
    possible = []
    for call in function.calls:
        method = call.child_by_field_name("method")
        if method is None or method.start_point[0] + 1 != edge.line or _text(function.source, method) != edge.callee.rsplit(".", 1)[-1]:
            continue
        if edge.col and method.start_point[1] != edge.col:
            continue
        possible.append(call)
    return possible[0] if len(possible) == 1 else None


def _ruby_is_sql_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _ruby_call_name(call, function.source).lower() not in _RUBY_SQL_SINKS:
        return False
    args = _ruby_arguments(call)
    if not args or not _contains_identifier(args[0], function.source, tainted):
        return False
    return any(node.type in {"string", "string_content", "interpolation"} and _SQL_LITERAL.search(_text(function.source, node)) for node in _walk(args[0]))


# -- return-value and alias flow adapter ---------------------------------------

_RUBY_SCOPE_BOUNDARIES = {"method", "singleton_method", "class", "module", "lambda"}
_RUBY_MUTATORS = frozenset({
    "push", "append", "add", "concat", "merge!", "update", "store", "insert", "unshift", "prepend", "set",
    "replace", "<<",
})
_ruby_simple_path = make_path_of({"instance_variable"}, {"identifier", "instance_variable", "self"})


def _ruby_path(node, source: bytes):
    """``@q``, ``box``, and zero-argument attribute reads such as ``box.q`` (attr_reader style)."""
    if node.type != "call":
        return _ruby_simple_path(node, source)
    receiver = node.child_by_field_name("receiver")
    method = node.child_by_field_name("method")
    if receiver is None or method is None or node.child_by_field_name("arguments") is not None \
            or node.child_by_field_name("block") is not None:
        return None
    head = _ruby_path(receiver, source)
    return f"{head}.{_text(source, method)}" if head else None

_ruby_base = make_base_of(
    {"identifier", "instance_variable", "self"},
    {"element_reference": "object", "call": "receiver", "parenthesized_statements": None, "argument_list": None},
    path_of=_ruby_path,
)


def _walk_ruby_scope(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current is not node and current.type in _RUBY_SCOPE_BOUNDARIES:
            continue
        stack.extend(reversed(current.named_children))


def _ruby_call_parts(call, source: bytes):
    if call.type != "call":
        return "", None
    return _ruby_call_name(call, source), call.child_by_field_name("receiver")


def _ruby_adapter_arguments(call):
    positional, keywords = [], {}
    for argument in _ruby_arguments(call):
        if argument.type == "pair":
            key, value = argument.child_by_field_name("key"), argument.child_by_field_name("value")
            if key is not None and value is not None:
                keywords[key.text.decode("utf-8", errors="replace").strip(":\"' ")] = value
        else:
            positional.append(argument)
    return positional, keywords


def _ruby_return_expressions(function: _Function):
    body = function.node.child_by_field_name("body")
    if body is None:
        return None
    expressions = []
    statements = [body]
    if body.type == "body_statement":
        if any(child.type in {"rescue", "ensure", "else"} for child in body.named_children):
            return None
        statements = [child for child in body.named_children if child.type != "comment"]
    for node in _walk_ruby_scope(body):
        if node.type == "return":
            argument = next(iter(node.named_children), None)
            if argument is not None:
                expressions.append(argument.named_children[0] if argument.type == "argument_list" and argument.named_children else argument)
    if statements:
        last = statements[-1]
        if last.type != "return":
            expressions.append(last)
    return expressions


def _ruby_pattern_names(node, source: bytes) -> list[str]:
    if node is None:
        return []
    if node.type == "identifier":
        return [_text(source, node)]
    if node.type in {"left_assignment_list", "destructured_left_assignment", "mlhs", "splat_parameter", "block_parameters", "destructured_parameter"}:
        names: list[str] = []
        for child in node.named_children:
            names.extend(_ruby_pattern_names(child, source))
        return names
    return []


def _ruby_store_targets(left, source: bytes) -> list[tuple[str, bool]]:
    if left.type == "identifier":
        return [(_text(source, left), False)]
    if left.type == "instance_variable":
        return [(_text(source, left), True)]
    if left.type == "call":
        path = _ruby_path(left, source)
        if path is not None:
            return [(path, True)]
    base = _ruby_base(left, source)
    if base and left.type in {"element_reference", "call"}:
        return [(base, False)]
    return [(name, False) for name in _ruby_pattern_names(left, source)]


def _ruby_bindings(function: _Function) -> list[Binding]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return []
    source = function.source
    found: list[Binding] = []
    for node in _walk_ruby_scope(body):
        kind = node.type
        if kind in {"assignment", "operator_assignment"}:
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is None or right is None:
                continue
            if left.type == "identifier":
                continue
            targets = _ruby_store_targets(left, source)
            if targets:
                found.append(Binding(
                    node.start_byte, tuple(name for name, _ in targets), (right,),
                    strong=kind == "assignment" and len(targets) == 1 and targets[0][1],
                ))
        elif kind == "binary":
            operator = node.child_by_field_name("operator")
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if operator is not None and _text(source, operator) == "<<" and left is not None and right is not None:
                base = _ruby_base(left, source)
                if base:
                    found.append(Binding(node.start_byte, (base,), (right,)))
        elif kind == "for":
            pattern, value = node.child_by_field_name("pattern"), node.child_by_field_name("value")
            if pattern is not None and value is not None:
                names = _ruby_pattern_names(pattern, source)
                iterable = value.named_children[0] if value.type == "in" and value.named_children else value
                if names:
                    found.append(Binding(node.start_byte, tuple(names), (iterable,)))
        elif kind == "call":
            block = node.child_by_field_name("block")
            parameters = block.child_by_field_name("parameters") if block is not None else None
            if parameters is not None:
                names = _ruby_pattern_names(parameters, source)
                receiver = node.child_by_field_name("receiver")
                values = (receiver,) if receiver is not None else tuple(_ruby_arguments(node))
                if names and values:
                    found.append(Binding(block.start_byte, tuple(names), values))
    return found


_RUBY_CLASS_TYPES = {"class", "module"}


def _ruby_implicit_fields(function: _Function) -> frozenset[str]:
    owner = function.node.parent
    while owner is not None and owner.type not in _RUBY_CLASS_TYPES:
        owner = owner.parent
    if owner is None or function.node.type == "singleton_method":
        return frozenset()
    return frozenset(_text(function.source, node) for node in _walk(owner) if node.type == "instance_variable")


def _ruby_constructor_target(call, function, by_key):
    method = call.child_by_field_name("method")
    receiver = call.child_by_field_name("receiver")
    if call.type != "call" or method is None or receiver is None or _text(function.source, method) != "new":
        return None
    name = _text(function.source, receiver).rsplit("::", 1)[-1]
    count = len(_ruby_arguments(call))
    matches = [
        item for (_path, key), item in by_key.items()
        if key.rsplit(".", 2)[-2:] == [name, "initialize"] and len(item.parameters) >= count
    ]
    return matches[0] if len(matches) == 1 else None


def _ruby_constructed_variable(call, source: bytes):
    parent = call.parent
    if parent is not None and parent.type == "assignment" and parent.child_by_field_name("right") == call:
        left = parent.child_by_field_name("left")
        return _ruby_path(left, source) if left is not None else None
    return None


def _ruby_plain_targets(function: _Function) -> frozenset[str]:
    return frozenset(
        _text(function.source, left)
        for item in function.assignments
        if item.type == "assignment" and (left := item.child_by_field_name("left")) is not None and left.type == "identifier"
    )


def _ruby_resolve(edge: CallEdge, by_key: dict):
    target = by_key.get((edge.callee_file, edge.callee))
    if target is None:
        matches = [item for (path, name), item in by_key.items() if path == edge.callee_file and name.rsplit(".", 1)[-1] == edge.callee.rsplit(".", 1)[-1]]
        target = matches[0] if len(matches) == 1 else None
    return target


_RUBY_ADAPTER = LanguageAdapter(
    language="ruby",
    walk_scope=_walk_ruby_scope,
    return_expressions=_ruby_return_expressions,
    arguments=lambda call, source: _ruby_adapter_arguments(call),
    edge_call=lambda function, edge: _ruby_edge_call(function, edge),
    bindings=_ruby_bindings,
    call_parts=_ruby_call_parts,
    path_types=frozenset({"instance_variable", "call"}),
    identifier_types=frozenset({"identifier", "instance_variable"}),
    mutators=_RUBY_MUTATORS,
    state_pattern=re.compile(r"@\w+|\bself\b"),
    this_names=frozenset({"self"}),
    state_reads=True,
    implicit_fields=_ruby_implicit_fields,
    field_prefix="@",
    constructor_target=_ruby_constructor_target,
    constructed_variable=_ruby_constructed_variable,
    path_of=_ruby_path,
    base_of=_ruby_base,
    resolve_target=_ruby_resolve,
    plain_targets=_ruby_plain_targets,
)


def _ruby_path_clean(node, source: bytes) -> bool:
    return node.type == "call" and _ruby_is_path_sanitizer(node, source)


def _ruby_is_path_sanitizer(call, source: bytes) -> bool:
    """Do not trust basename: it preserves the special components "." and ".."."""
    return False


def _ruby_models() -> dict[str, ClassModel]:
    return {
        "general": ClassModel("general", _ruby_tainted_names_at, _ruby_is_source, _contains_identifier_base, lambda node, source: False),
        "sensitive": ClassModel(
            "sensitive", _ruby_sensitive_names_at, _ruby_sensitive_request_source,
            _contains_identifier_base, lambda _node, _source: False,
        ),
        "html": ClassModel("html", _ruby_html_tainted_names_at, _ruby_is_source, _contains_identifier_base, _ruby_is_html_sanitized),
        "path": ClassModel("path", _ruby_path_tainted_names_at, _ruby_is_source, _contains_identifier_base, _ruby_path_clean),
        "structured": ClassModel("structured", _ruby_structured_names_at, _ruby_structured_source, _contains_identifier_base, lambda node, source: False),
    }


def find_ruby_graph_sql_candidates(repo_path: Path, call_graph: CallGraph | None, endpoints: list[dict]) -> tuple[list[dict], list[dict]]:
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for Ruby graph-taint analysis"}]
    if "ruby" in set(getattr(call_graph, "failed_languages", ())):
        return [], [{"reason": "Aletheore Ruby call-graph extraction failed"}]
    edges = trusted_call_edges(call_graph)
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"Ruby graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skipped = _ruby_functions(repo_path)
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    models = _ruby_models()
    origin_model = ClassModel(
        "request_origin", _ruby_tainted_names_at, _ruby_is_origin_source,
        _contains_identifier_base, lambda _node, _source: False,
    )
    models[origin_model.name] = origin_model
    flow = Flow(_RUBY_ADAPTER, unique, outgoing, models)
    attach_inferred(flow, call_graph)
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    route_endpoints = _route_endpoint_index(endpoints)
    for root in _route_functions(functions, endpoints):
        body = root.node.child_by_field_name("body")
        sources = [node for node in _walk(body) if node.type in {"call", "element_reference", "identifier", "call_with_block"} and _ruby_is_source(node, root.source)] if body is not None else []
        sensitive_sources = [
            node for node in _walk(body)
            if node.type in {"call", "element_reference", "identifier", "call_with_block"}
            and _ruby_sensitive_request_source(node, root.source)
        ] if body is not None else []
        route_params = _route_parameter_names(root, route_endpoints)
        returned_sources = flow.returned_sources(root)
        if not sources and not route_params and not returned_sources:
            continue
        source_line = min((node.start_point[0] + 1 for node in sources), default=root.line)
        sensitive_source_line = min(
            (node.start_point[0] + 1 for node in sensitive_sources), default=root.line,
        )
        flow_source_file = root.path
        if not sources and not route_params and returned_sources:
            flow_source_file = returned_sources[0].source_file or root.path
            source_line = returned_sources[0].source_line or root.line
        root_origin_names = _ruby_tainted_names_at(
            root, set(), None, flow.effects(root, origin_model), preserve_conditional=True,
        )
        pending: list[tuple[_Function, frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(route_params), frozenset(route_params), frozenset(route_params), frozenset(route_params), frozenset(root_origin_names), frozenset(), flow.returned_source_hops(root, flow_source_file))
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, path_seed_names, structured_seed_names, origin_names, sensitive_seed_names, hops = pending.pop()
            fx = {name: flow.effects(current, model) for name, model in models.items()}
            state = (current.key, seed_names, html_seed_names, path_seed_names, structured_seed_names, origin_names, sensitive_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            structured_names = _ruby_structured_names_at(current, set(structured_seed_names), fx=fx["structured"])
            for sink in current.calls:
                if not _ruby_nosql_sink(current, sink, structured_names):
                    continue
                line = sink.start_point[0] + 1
                identity = (current.path, line, root.path, source_line, "ruby-graph-nosql-injection")
                if identity in seen:
                    continue
                seen.add(identity)
                findings.append({
                    "tool": "aletheore_graph", "rule_id": "ruby-graph-nosql-injection",
                    "rule_name": "Structured request input may reach a MongoDB query",
                    "severity": "info", "type": "vulnerability", "category": "security",
                    "cwe": ["CWE-943"], "confidence": "LOW", "hint": True,
                    "evidence_type": "internal_graph_taint_candidate", "request_input_flow": True,
                    "path": current.path, "line": line, "column": sink.start_point[1] + 1,
                    "message": "A structured request document may reach a MongoDB query through Aletheore's route call graph; construct filters from an allowlisted schema and bind scalar values.",
                    "flow_source": {"file": flow_source_file, "line": source_line}, "flow_hops": list(hops),
                })
            if current.key == root.key:
                for sink in current.calls:
                    tainted = _ruby_tainted_names_at(current, set(seed_names), sink.start_byte, fx["general"])
                    with use_fx(fx["general"]):
                        sql_flow = _ruby_is_sql_sink(current, sink, tainted)
                        command_flow = _ruby_is_command_sink(current, sink, tainted)
                        ssrf_flow = _ruby_is_ssrf_sink(current, sink, tainted)
                        redirect_flow = _ruby_is_open_redirect_sink(current, sink, tainted)
                        template_flow = _ruby_is_template_sink(current, sink, tainted)
                        ldap_flow = _ruby_is_ldap_sink(current, sink, tainted)
                        xpath_flow = _ruby_is_xpath_sink(current, sink, tainted)
                        xxe_flow = _ruby_is_xxe_sink(current, sink, tainted)
                        xss_flow = _ruby_is_xss_sink(current, sink, _ruby_html_tainted_names_at(current, set(html_seed_names), sink.start_byte, fx["html"]))
                    path_tainted = _ruby_path_tainted_names_at(current, set(path_seed_names), sink.start_byte, fx["path"])
                    with use_fx(fx["path"]):
                        path_flow = _ruby_is_path_sink(current, sink, path_tainted)
                    if not sql_flow and not command_flow and not ssrf_flow and not redirect_flow and not xss_flow and not path_flow and not template_flow and not xxe_flow and not ldap_flow and not xpath_flow:
                        continue
                    line = sink.start_point[0] + 1
                    for flow_kind, active in (
                        ("sql", sql_flow), ("command", command_flow), ("ssrf", ssrf_flow),
                        ("redirect", redirect_flow),
                        ("xss", xss_flow),
                        ("path", path_flow),
                        ("template", template_flow),
                        ("xxe", xxe_flow),
                        ("ldap", ldap_flow),
                        ("xpath", xpath_flow),
                    ):
                        if not active:
                            continue
                        rule_id = {
                            "sql": "ruby-graph-route-sql-injection",
                            "command": "ruby-graph-route-command-injection",
                            "ssrf": "ruby-graph-route-ssrf",
                            "redirect": "ruby-graph-route-open-redirect",
                            "xss": "ruby-graph-route-reflected-xss",
                            "path": "ruby-graph-route-path-traversal",
                            "template": "ruby-graph-route-template-injection",
                            "xxe": "ruby-graph-route-xxe",
                            "ldap": "ruby-graph-route-ldap-injection",
                            "xpath": "ruby-graph-route-xpath-injection",
                        }[flow_kind]
                        identity = (current.path, line, root.path, source_line, rule_id)
                        if identity in seen:
                            continue
                        seen.add(identity)
                        findings.append({
                            "tool": "aletheore_graph", "rule_id": rule_id,
                            "rule_name": (
                                "Request input may reach dynamic SQL in a route handler"
                                if flow_kind == "sql" else "Request input may reach shell execution in a route handler"
                                if flow_kind == "command" else "Request input may reach an outbound URL in a route handler"
                                if flow_kind == "ssrf" else "Request input may reach a redirect target in a route handler"
                                if flow_kind == "redirect" else "Request input may reach unsafe HTML output in a route handler"
                                if flow_kind == "xss" else "Request input may reach a filesystem path in a route handler"
                                if flow_kind == "path" else "Request input may reach dynamic template compilation in a route handler"
                                if flow_kind == "template" else "Request input may reach entity-enabled XML parsing in a route handler"
                                if flow_kind == "xxe" else "Request input may reach an LDAP filter constructor in a route handler"
                                if flow_kind == "ldap" else "Request input may reach an XPath expression in a route handler"
                            ),
                            "severity": "info", "type": "vulnerability", "category": "security",
                            "cwe": [
                                "CWE-89" if flow_kind == "sql" else "CWE-78" if flow_kind == "command"
                                else "CWE-918" if flow_kind == "ssrf" else "CWE-601" if flow_kind == "redirect"
                                else "CWE-79" if flow_kind == "xss" else "CWE-22" if flow_kind == "path"
                                else "CWE-1336" if flow_kind == "template" else "CWE-611" if flow_kind == "xxe"
                                else "CWE-90" if flow_kind == "ldap" else "CWE-643"
                            ],
                            "confidence": "LOW", "hint": True,
                            "evidence_type": "internal_graph_taint_candidate", "request_input_flow": True,
                            "path": current.path, "line": line, "column": sink.start_point[1] + 1,
                            "message": (
                                "Request-derived Ruby input may be concatenated into SQL in this route handler; use a prepared statement with bound parameters."
                                if flow_kind == "sql" else "Request-derived Ruby input may be concatenated into a shell command in this route handler; pass a fixed executable and validated arguments separately."
                                if flow_kind == "command" else "Request-derived Ruby input may reach an outbound URL in this route handler; validate its scheme and host against an explicit allowlist."
                                if flow_kind == "ssrf" else "Request-derived Ruby input may reach a redirect target in this route handler; allow only local paths or explicitly approved origins."
                                if flow_kind == "redirect" else "Request-derived Ruby input may reach raw or html_safe in this route handler; HTML-escape it before marking it safe."
                                if flow_kind == "xss" else "Request-derived Ruby input may reach a filesystem operation in this route handler; resolve it and enforce containment beneath an approved base directory."
                                if flow_kind == "path" else "Request-derived Ruby input may be compiled as a template in this route handler; keep template source static and pass untrusted values as context data."
                                if flow_kind == "template" else "Request-derived XML reaches Nokogiri with entity substitution enabled; disable NOENT and reject external entity processing."
                                if flow_kind == "xxe" else "Request-derived Ruby input may reach a constructed LDAP filter; escape assertion values with Net::LDAP::Filter.escape and keep filter structure server-controlled."
                                if flow_kind == "ldap" else "Request-derived Ruby input may reach a Nokogiri XPath expression; keep the expression fixed and bind values through Nokogiri's XPath variables."
                            ),
                            "flow_source": {"file": flow_source_file, "line": source_line}, "flow_hops": list(hops),
                        })
            for stream_sink in _ruby_event_stream_writes(current):
                event_tainted = _ruby_tainted_names_at(
                    current, set(seed_names), stream_sink.start_byte, fx["general"]
                )
                if not _ruby_event_stream_value(current, stream_sink, event_tainted, fx["general"]):
                    continue
                line = stream_sink.start_point[0] + 1
                value = stream_sink.child_by_field_name("right")
                direct_sources = [
                    source for source in _walk(value)
                    if _ruby_is_source(source, current.source)
                ] if value is not None else []
                event_source_line = min(
                    (source.start_point[0] + 1 for source in direct_sources),
                    default=source_line,
                )
                rule_id = "ruby-graph-event-stream-injection"
                identity = (current.path, line, root.path, event_source_line, rule_id)
                if identity in seen:
                    continue
                seen.add(identity)
                findings.append({
                    "tool": "aletheore_graph", "rule_id": rule_id,
                    "rule_name": "Request input may reach a server-sent event stream",
                    "severity": "info", "type": "vulnerability", "category": "security",
                    "cwe": ["CWE-93"], "confidence": "LOW", "hint": True,
                    "evidence_type": "internal_graph_taint_candidate", "request_input_flow": True,
                    "path": current.path, "line": line,
                    "message": (
                        "Request-derived Ruby input may add SSE fields or events through an output stream; "
                        "reject or encode CR and LF before writing event data."
                    ),
                    "flow_source": {"file": current.path if direct_sources else flow_source_file, "line": event_source_line},
                    "flow_hops": list(hops),
                })
            for header_log_sink, value in _ruby_header_log_sinks(current):
                if _ruby_header_log_sanitized(value, current.source):
                    continue
                cors_flow = _ruby_cors_reflection_sink(
                    current, header_log_sink, set(origin_names), fx["request_origin"],
                )
                header_log_tainted = _ruby_tainted_names_at(
                    current, set(seed_names), header_log_sink.start_byte, fx["general"]
                )
                if not cors_flow and not _ruby_flows(fx["general"], value, current.source, header_log_tainted):
                    continue
                line = header_log_sink.start_point[0] + 1
                direct_sources = [
                    source for source in _walk(value)
                    if _ruby_is_source(source, current.source)
                ]
                header_source_line = min(
                    (source.start_point[0] + 1 for source in direct_sources),
                    default=source_line,
                )
                rule_id = "ruby-graph-cors-origin-reflection" if cors_flow else "ruby-graph-header-log-injection"
                identity = (current.path, line, root.path, header_source_line, rule_id)
                if identity in seen:
                    continue
                seen.add(identity)
                findings.append({
                    "tool": "aletheore_graph", "rule_id": rule_id,
                    "rule_name": (
                        "Request Origin may be reflected into Access-Control-Allow-Origin while credentials are enabled"
                        if cors_flow else "Request input may reach an HTTP header or log sink"
                    ),
                    "severity": "info", "type": "vulnerability", "category": "security",
                    "cwe": ["CWE-942"] if cors_flow else ["CWE-113", "CWE-117"], "confidence": "LOW", "hint": True,
                    "evidence_type": "internal_graph_taint_candidate", "request_input_flow": True,
                    "path": current.path, "line": line,
                    "message": (
                        "Request-derived Origin is reflected into Access-Control-Allow-Origin while Access-Control-Allow-Credentials is enabled; validate Origin against an explicit allowlist and return only an approved origin."
                        if cors_flow else "Request-derived Ruby input may reach an HTTP header or logger without a recognized "
                        "CR/LF removal check; reject control characters and use structured logging."
                    ),
                    "flow_source": {
                        "file": current.path if cors_flow or direct_sources else flow_source_file,
                        "line": value.start_point[0] + 1 if cors_flow else header_source_line,
                    },
                    "flow_hops": list(hops),
                })
            sensitive_logs: dict[int, tuple[object, list[object]]] = {}
            for sensitive_log_sink, log_value in _ruby_sensitive_log_sinks(current):
                if sensitive_log_sink.start_byte not in sensitive_logs:
                    sensitive_logs[sensitive_log_sink.start_byte] = (sensitive_log_sink, [])
                sensitive_logs[sensitive_log_sink.start_byte][1].append(log_value)
            for sensitive_log_sink, log_values in sensitive_logs.values():
                sensitive_names = _ruby_sensitive_names_at(
                    current, set(sensitive_seed_names), sensitive_log_sink.start_byte, fx["sensitive"],
                )
                with use_fx(fx["sensitive"]):
                    sensitive_log_flow = any(
                        _ruby_sensitive_request_source(value, current.source)
                        or _contains_identifier(value, current.source, sensitive_names)
                        for value in log_values
                    )
                if not sensitive_log_flow:
                    continue
                line = sensitive_log_sink.start_point[0] + 1
                direct_sources = [
                    source for value in log_values for source in _walk(value)
                    if _ruby_sensitive_request_source(source, current.source)
                ]
                source_line = min(
                    (source.start_point[0] + 1 for source in direct_sources),
                    default=sensitive_source_line,
                )
                identity = (current.path, line, root.path, source_line, "ruby-graph-sensitive-data-in-logs")
                if identity in seen:
                    continue
                seen.add(identity)
                guard = guard_annotation(
                    "ruby", flow, root, hops, current, sensitive_log_sink,
                    set(sensitive_names), "ruby-graph-sensitive-data-in-logs",
                )
                findings.append({
                    "tool": "aletheore_graph", "rule_id": "ruby-graph-sensitive-data-in-logs",
                    "rule_name": "Sensitive request data may reach a Ruby logger through Aletheore's resolved call graph",
                    "severity": "info", "type": "vulnerability", "category": "security",
                    "cwe": ["CWE-532"], "confidence": "LOW", "hint": True,
                    "evidence_type": "internal_graph_taint_candidate", "request_input_flow": True,
                    "path": current.path, "line": line,
                    "column": sensitive_log_sink.start_point[1] + 1,
                    "message": "Sensitive request data reaches a Ruby logger through Aletheore's resolved call graph; redact credentials and avoid logging request bodies.",
                    "flow_source": {"file": root.path, "line": source_line},
                    "flow_hops": list(hops), "guard": guard,
                })
            if flow_source_file != root.path or current.path != root.path or any(hop["file"] != root.path for hop in hops):
                for sink in current.calls:
                    tainted = _ruby_tainted_names_at(current, set(seed_names), sink.start_byte, fx["general"])
                    html_tainted = _ruby_html_tainted_names_at(current, set(html_seed_names), sink.start_byte, fx["html"])
                    with use_fx(fx["general"]):
                        sql_flow = _ruby_is_sql_sink(current, sink, tainted)
                        ssrf_flow = _ruby_is_ssrf_sink(current, sink, tainted)
                        command_flow = _ruby_is_command_sink(current, sink, tainted)
                        redirect_flow = _ruby_is_open_redirect_sink(current, sink, tainted)
                        template_flow = _ruby_is_template_sink(current, sink, tainted)
                        ldap_flow = _ruby_is_ldap_sink(current, sink, tainted)
                        xpath_flow = _ruby_is_xpath_sink(current, sink, tainted)
                        xxe_flow = _ruby_is_xxe_sink(current, sink, tainted)
                    path_tainted = _ruby_path_tainted_names_at(current, set(path_seed_names), sink.start_byte, fx["path"])
                    with use_fx(fx["path"]):
                        path_flow = _ruby_is_path_sink(current, sink, path_tainted)
                    with use_fx(fx["html"]):
                        xss_flow = _ruby_is_xss_sink(current, sink, html_tainted)
                    if not sql_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow and not redirect_flow and not template_flow and not ldap_flow and not xpath_flow and not xxe_flow:
                        continue
                    line = sink.start_point[0] + 1
                    rule_id = (
                        "ruby-graph-cross-file-ssrf" if ssrf_flow else
                        "ruby-graph-cross-file-command-injection" if command_flow else
                        "ruby-graph-cross-file-path-traversal" if path_flow else
                        "ruby-graph-cross-file-reflected-xss" if xss_flow else
                        "ruby-graph-cross-file-open-redirect" if redirect_flow else
                        "ruby-graph-cross-file-template-injection" if template_flow else
                        "ruby-graph-cross-file-ldap-injection" if ldap_flow else
                        "ruby-graph-cross-file-xpath-injection" if xpath_flow else
                        "ruby-graph-cross-file-xxe" if xxe_flow else
                        "ruby-graph-cross-file-sql-injection"
                    )
                    identity = (current.path, line, root.path, source_line, rule_id)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    guard = guard_annotation("ruby", flow, root, hops, current, sink, set(tainted | html_tainted | path_tainted), rule_id)
                    findings.append({
                        "tool": "aletheore_graph", "rule_id": rule_id,
                        "rule_name": (
                            "Request input may reach an outbound HTTP URL through a resolved cross-file call path"
                            if ssrf_flow else "Request input may reach shell execution through a resolved cross-file call path"
                            if command_flow else "Request input may reach a filesystem operation through a resolved cross-file call path"
                            if path_flow else "Request input may reach unsafe HTML output through a resolved cross-file call path"
                            if xss_flow else "Request input may reach an HTTP redirect destination through a resolved cross-file call path"
                            if redirect_flow else "Request input may reach dynamic template source through a resolved cross-file call path"
                            if template_flow else "Request input may reach an LDAP filter constructor through a resolved cross-file call path"
                            if ldap_flow else "Request input may reach an XPath expression through a resolved cross-file call path"
                            if xpath_flow else "Request input may reach an XML parser with entity substitution enabled through a resolved cross-file call path"
                            if xxe_flow else "Request input may reach dynamic SQL through a resolved cross-file call path"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-601" if redirect_flow else "CWE-1336" if template_flow else "CWE-90" if ldap_flow else "CWE-643" if xpath_flow else "CWE-611" if xxe_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "column": sink.start_point[1] + 1,
                        "message": (
                            "Request-derived Ruby input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived Ruby input reaches shell execution through Aletheore's resolved cross-file call graph; use Shellwords escaping or pass validated arguments separately."
                            if command_flow else "Request-derived Ruby input reaches a filesystem operation through Aletheore's resolved cross-file call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived Ruby input reaches html_safe or raw through Aletheore's resolved cross-file call graph; HTML-escape it before marking it safe."
                            if xss_flow else "Request-derived Ruby input reaches an HTTP redirect destination through Aletheore's resolved cross-file call graph; accept only local paths or validate against an explicit origin allowlist."
                            if redirect_flow else "Request-derived Ruby input reaches dynamic template source through Aletheore's resolved cross-file call graph; keep template source static and pass untrusted values as context data."
                            if template_flow else "Request-derived Ruby input reaches an LDAP filter constructor through Aletheore's resolved cross-file call graph; escape assertion values with Net::LDAP::Filter.escape and keep filter structure server-controlled."
                            if ldap_flow else "Request-derived Ruby input reaches an XPath expression through Aletheore's resolved cross-file call graph; keep the expression fixed and bind values through Nokogiri's XPath variables."
                            if xpath_flow else "Request-derived Ruby XML reaches Nokogiri with entity substitution enabled through Aletheore's resolved cross-file call graph; disable NOENT and reject external entity processing."
                            if xxe_flow else "Request-derived Ruby input reaches dynamic SQL through Aletheore's resolved cross-file call graph; bind values as query parameters."
                        ),
                        "flow_source": {"file": flow_source_file, "line": source_line}, "flow_hops": list(hops),
                    })
                    findings[-1]["guard"] = guard
            for edge in outgoing.get(current.key, ()):
                target = _ruby_resolve(edge, unique)
                if target is None or target.line != edge.callee_line:
                    continue
                call = _ruby_edge_call(current, edge)
                if call is None:
                    continue
                tainted = _ruby_tainted_names_at(current, set(seed_names), call.start_byte, fx["general"])
                sensitive_names = _ruby_sensitive_names_at(
                    current, set(sensitive_seed_names), call.start_byte, fx["sensitive"],
                )
                html_tainted = _ruby_html_tainted_names_at(current, set(html_seed_names), call.start_byte, fx["html"])
                path_tainted = _ruby_path_tainted_names_at(current, set(path_seed_names), call.start_byte, fx["path"])
                transferred = flow.transfer(current, call, target, tainted, models["general"])
                sensitive_transferred = flow.transfer(
                    current, call, target, sensitive_names, models["sensitive"],
                )
                html_transferred = flow.transfer(current, call, target, html_tainted, models["html"])
                path_transferred = flow.transfer(current, call, target, path_tainted, models["path"])
                structured_transferred = flow.transfer(current, call, target, structured_names, models["structured"])
                origin_tainted = _ruby_tainted_names_at(
                    current, set(origin_names), call.start_byte, fx["request_origin"], preserve_conditional=True,
                )
                origin_transferred = flow.transfer(current, call, target, origin_tainted, origin_model)
                if transferred or html_transferred or path_transferred or structured_transferred or origin_transferred or sensitive_transferred:
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), frozenset(path_transferred), frozenset(structured_transferred), frozenset(origin_transferred), frozenset(sensitive_transferred), (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"Ruby graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped

