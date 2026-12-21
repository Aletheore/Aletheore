"""Bounded C/C++ graph-backed input-to-unsafe-buffer candidates."""

from __future__ import annotations

import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import C_LANGUAGE, CPP_LANGUAGE, _iter_source_files
from aletheore.static_analysis.graph_taint import (
    trusted_call_edges,
    _MAX_AST_NODES_PER_FILE,
    _MAX_CALL_EDGES,
    _MAX_FLOW_STATES,
    _MAX_PYTHON_FILES,
    _text,
    _walk,
)
from aletheore.static_analysis.graph_taint_models import is_sql_output_sanitizer, request_source_text

_C_EXTENSIONS = {".c", ".h"}
_CPP_EXTENSIONS = {".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx"}
_INPUT_CALLS = {"getenv", "secure_getenv", "read", "pread", "recv", "recvfrom", "fgets", "fread", "gets", "scanf", "fscanf", "sscanf", "getline"}
_BUFFER_SINKS = {"strcpy", "strcat", "sprintf", "vsprintf", "memcpy", "memmove", "bcopy", "gets"}
_FORMAT_SINK_ARGUMENTS = {
    "printf": 0, "vprintf": 0, "fprintf": 1, "vfprintf": 1,
    "sprintf": 1, "vsprintf": 1, "snprintf": 2, "vsnprintf": 2,
}
_SHELL_SINKS = {"system", "popen"}
_PATH_SINKS = {"fopen", "freopen", "open", "openat", "creat", "remove", "unlink", "rename", "stat", "lstat", "access", "opendir"}
_SQL_SINK_ARGUMENTS = {
    "sqlite3_exec": 1, "sqlite3_prepare": 1, "sqlite3_prepare_v2": 1,
    "sqlite3_prepare_v3": 1, "mysql_query": 1, "mysql_real_query": 1,
    "PQexec": 1, "PQexecParams": 1, "SQLExecDirect": 1,
}
_SQL_STRING_BUILDERS = {"sprintf", "snprintf", "vsprintf", "vsnprintf", "strcat", "strncat"}


def _is_external_source(text: str) -> bool:
    return request_source_text("c_cpp", text)


def _function_declarator(node):
    return next((item for item in _walk(node.child_by_field_name("declarator")) if item.type == "function_declarator"), None)


def _decl_identifier(node):
    if node is None:
        return None
    for item in reversed(list(_walk(node))):
        if item.type in {"identifier", "field_identifier"}:
            return item
    return None


def _function_name(node, source: bytes) -> str:
    function_declarator = _function_declarator(node)
    declarator = function_declarator.child_by_field_name("declarator") if function_declarator is not None else node.child_by_field_name("declarator")
    ident = _decl_identifier(declarator)
    name = _text(source, ident)
    current = node.parent
    while current is not None and current.type not in {"class_specifier", "struct_specifier", "namespace_definition", "translation_unit"}:
        current = current.parent
    if current is not None and current.type in {"class_specifier", "struct_specifier"}:
        type_name = current.child_by_field_name("name")
        if type_name is not None:
            return f"{_text(source, type_name)}.{name}"
    return name


def _function_parameters(node, source: bytes) -> tuple[str, ...]:
    fn_decl = _function_declarator(node)
    params = fn_decl.child_by_field_name("parameters") if fn_decl is not None else None
    names = []
    if params is None:
        return ()
    for param in params.named_children:
        if param.type not in {"parameter_declaration", "optional_parameter_declaration"}:
            continue
        ident = _decl_identifier(param.child_by_field_name("declarator"))
        if ident is not None:
            names.append(_text(source, ident))
    return tuple(names)


def _functions(repo_path: Path):
    indexed: dict[tuple[str, str], list[dict]] = {}
    skipped: list[dict] = []
    parsers = {"c": Parser(C_LANGUAGE), "cpp": Parser(CPP_LANGUAGE)}
    extensions = {**{ext: "c" for ext in _C_EXTENSIONS}, **{ext: "cpp" for ext in _CPP_EXTENSIONS}}
    files_seen = 0
    for path in _iter_source_files(repo_path):
        language = extensions.get(path.suffix)
        if language is None:
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"C/C++ graph-memory pass reached its {_MAX_PYTHON_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "C/C++ file was unreadable"})
            continue
        root = parsers[language].parse(source).root_node
        if sum(1 for _ in _walk(root)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"C/C++ AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-memory limit"})
            continue
        for node in _walk(root):
            if node.type != "function_definition":
                continue
            name = _function_name(node, source)
            if not name:
                continue
            body = node.child_by_field_name("body")
            functions = {
                "path": relative, "name": name, "line": node.start_point[0] + 1,
                "node": node, "source": source, "parameters": _function_parameters(node, source),
                "calls": tuple(item for item in _walk(body) if item.type == "call_expression") if body is not None else (),
                "assignments": tuple(item for item in _walk(body) if item.type in {"assignment_expression", "init_declarator"}) if body is not None else (),
            }
            indexed.setdefault((relative, name), []).append(functions)
    return indexed, skipped


def _call_name(call, source: bytes) -> str:
    function = call.child_by_field_name("function")
    return _text(source, function).rsplit("::", 1)[-1].rsplit(".", 1)[-1] if function is not None else ""


def _arguments(call):
    args = call.child_by_field_name("arguments")
    return list(args.named_children) if args is not None else []


def _proven_digit_validator(function: dict) -> bool:
    """Recognize a narrow loop that rejects every non-ASCII digit."""
    if not function["parameters"]:
        return False
    parameter = function["parameters"][0]
    source = function["source"]
    body = function["node"].child_by_field_name("body")
    if body is None:
        return False
    fn_decl = _function_declarator(function["node"])
    parameters = fn_decl.child_by_field_name("parameters") if fn_decl is not None else None
    first_parameter = next((item for item in parameters.named_children if item.type == "parameter_declaration"), None) if parameters is not None else None
    if (
        first_parameter is None
        or _decl_identifier(first_parameter.child_by_field_name("declarator")) is None
        or _text(source, _decl_identifier(first_parameter.child_by_field_name("declarator"))) != parameter
        or not re.search(r"\bchar\s*\*", _text(source, first_parameter))
    ):
        return False
    body_statements = body.named_children
    if len(body_statements) != 2 or body_statements[0].type != "for_statement":
        return False
    for loop in (body_statements[0],):
        init = loop.child_by_field_name("initializer")
        condition = loop.child_by_field_name("condition")
        update = loop.child_by_field_name("update")
        loop_body = loop.child_by_field_name("body")
        if init is None or condition is None or update is None or loop_body is None:
            continue
        init_text = _text(source, init).rstrip("; \t\r\n")
        index_match = re.search(r"\b([A-Za-z_]\w*)\s*=\s*0\s*$", init_text)
        if index_match is None:
            continue
        index = index_match.group(1)
        condition_text = _text(source, condition)
        if not re.search(
            rf"\b{re.escape(parameter)}\s*\[\s*{re.escape(index)}\s*\]\s*!=\s*'\\0'",
            condition_text,
        ):
            continue
        if not re.search(rf"(?:\b{re.escape(index)}\s*\+\+|\+\+\s*{re.escape(index)}\b)", _text(source, update)):
            continue
        loop_statements = loop_body.named_children if loop_body.type == "compound_statement" else [loop_body]
        if len(loop_statements) != 1 or loop_statements[0].type != "if_statement":
            continue
        for check in (loop_statements[0],):
            check_condition = check.child_by_field_name("condition")
            consequence = check.child_by_field_name("consequence")
            if check_condition is None or consequence is None:
                continue
            check_text = _text(source, check_condition)
            digit = rf"\b{re.escape(parameter)}\s*\[\s*{re.escape(index)}\s*\]"
            if "||" not in check_text or not re.search(rf"{digit}\s*<\s*'0'", check_text) or not re.search(rf"{digit}\s*>\s*'9'", check_text):
                continue
            direct = consequence.named_children if consequence.type == "compound_statement" else [consequence]
            if not any(
                item.type == "return_statement" and re.search(r"\breturn\s+(?:0|false)\s*;", _text(source, item))
                for item in direct
            ):
                continue
            last = body.named_children[-1] if body.named_children else None
            if last is not None and last.type == "return_statement" and re.search(
                r"\breturn\s+(?:1|true)\s*;", _text(source, last)
            ):
                return True
    return False


def _validated_numeric_guards(function: dict, validators: set[tuple[str, int, int]]) -> list[tuple[int, str]]:
    """Return names guarded by a proven validator whose invalid branch exits."""
    source = function["source"]
    body = function["node"].child_by_field_name("body")
    if body is None:
        return []
    guards = []
    for statement in (item for item in _walk(body) if item.type == "if_statement"):
        condition = statement.child_by_field_name("condition")
        consequence = statement.child_by_field_name("consequence")
        alternative = statement.child_by_field_name("alternative")
        if condition is None or consequence is None or alternative is not None:
            continue
        match = re.fullmatch(
            r"\s*\(*\s*!\s*([A-Za-z_]\w*)\s*\(\s*([A-Za-z_]\w*)\s*\)\s*\)*\s*",
            _text(source, condition),
        )
        if match is None:
            continue
        validator, name = match.groups()
        resolved_validator_call = False
        for call in function["calls"]:
            if not condition.start_byte <= call.start_byte < condition.end_byte:
                continue
            if _call_name(call, source) != validator:
                continue
            args = _arguments(call)
            if not args or _text(source, _decl_identifier(args[0]) or args[0]) != name:
                continue
            function_node = call.child_by_field_name("function")
            callee_column = function_node.start_point[1] if function_node is not None else call.start_point[1]
            if (validator, call.start_point[0] + 1, callee_column) in validators:
                resolved_validator_call = True
                break
        if not resolved_validator_call:
            continue
        direct = consequence.named_children if consequence.type == "compound_statement" else [consequence]
        if not any(item.type == "return_statement" for item in direct):
            continue
        guards.append((statement.end_byte, name))
    return guards


def _source_is_nul_terminated(function: dict) -> bool:
    """Allow C-string digit proofs only for sources known to end in NUL."""
    argv_source = function["name"].rsplit(".", 1)[-1] == "main" and any(
        name in {"argv", "envp"} for name in function["parameters"]
    )
    sources = [
        _call_name(call, function["source"])
        for call in function["calls"]
        if _call_name(call, function["source"]) in _INPUT_CALLS
    ]
    nul_terminated = {"getenv", "secure_getenv", "fgets", "gets", "getline"}
    return (bool(sources) or argv_source) and all(name in nul_terminated for name in sources)


def _contains(node, source: bytes, names: set[str]) -> bool:
    return any(
        item.type in {"identifier", "field_expression"} and _text(source, item) in names
        for item in _walk(node)
    )


def _source_buffers(function: dict) -> tuple[set[str], int | None]:
    names = {name for name in function["parameters"] if name in {"argv", "envp"} and function["name"].rsplit(".", 1)[-1] == "main"}
    first_line = None
    for call in function["calls"]:
        name = _call_name(call, function["source"])
        if name not in _INPUT_CALLS:
            continue
        args = _arguments(call)
        if not args:
            continue
        first_line = min(first_line or call.start_point[0] + 1, call.start_point[0] + 1)
        qualified_name = _text(function["source"], call.child_by_field_name("function"))
        output_index = {"read": 1, "pread": 1, "recv": 1, "recvfrom": 1, "fgets": 0, "fread": 0, "gets": 0}.get(name)
        if name == "getline":
            # POSIX getline and std::cin.getline write through their first
            # argument; std::getline(stream, string) writes through its second.
            output_index = 1 if qualified_name.endswith("std::getline") else 0
        elif name == "sscanf":
            output_index = 2
        if output_index is None:
            output_index = 1 if name == "fscanf" else 1
            if name == "fscanf":
                output_index = 2
        if output_index < len(args):
            names.update(_text(function["source"], item) for item in _walk(args[output_index]) if item.type == "identifier")
    for expression in _walk(function["node"].child_by_field_name("body")):
        if expression.type != "binary_expression" or _text(function["source"], expression.child_by_field_name("operator")) != ">>":
            continue
        left = expression.child_by_field_name("left")
        right = expression.child_by_field_name("right")
        if left is None or right is None:
            continue
        left_text = _text(function["source"], left).strip()
        input_stream = bool(re.fullmatch(r"(?:std\s*::\s*)?cin", left_text))
        if left.type == "binary_expression":
            input_stream = (
                _text(function["source"], left.child_by_field_name("operator")) == ">>"
                and bool(re.match(r"^\s*(?:std\s*::\s*)?cin\b", _text(function["source"], left)))
            )
        if input_stream:
            names.update(_text(function["source"], item) for item in _walk(right) if item.type == "identifier")
            first_line = min(first_line or expression.start_point[0] + 1, expression.start_point[0] + 1)
    for assignment in function["assignments"]:
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
        if right is None or not _is_external_source(_text(function["source"], right)):
            continue
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("declarator")
        ident = _decl_identifier(left)
        if ident is not None:
            names.add(_text(function["source"], ident))
            first_line = min(first_line or assignment.start_point[0] + 1, assignment.start_point[0] + 1)
    return names, first_line


def _tainted_names(
    function: dict,
    seeds: set[str],
    before: int | None = None,
    numeric_validators: set[str] | None = None,
) -> set[str]:
    names = set(seeds)
    events = [(item.start_byte, "assignment", item) for item in function["assignments"]]
    events.extend((item.start_byte, "call", item) for item in function["calls"])
    events.extend(
        (position, "numeric_guard", name)
        for position, name in _validated_numeric_guards(function, numeric_validators or set())
    )
    for position, kind, item in sorted(events, key=lambda event: event[0]):
        if before is not None and position >= before:
            break
        if kind == "assignment":
            left = item.child_by_field_name("left") or item.child_by_field_name("declarator")
            right = item.child_by_field_name("right") or item.child_by_field_name("value")
            ident = _decl_identifier(left) if item.type == "init_declarator" else None
            if right is None:
                continue
            if ident is not None:
                name = _text(function["source"], ident)
            elif left is not None and left.type in {"identifier", "field_expression"}:
                name = _text(function["source"], left)
            else:
                continue
            if _is_external_source(_text(function["source"], right)) or _contains(right, function["source"], names):
                names.add(name)
            else:
                names.discard(name)
            continue
        if kind == "numeric_guard":
            names.discard(item)
            continue
        builder = _call_name(item, function["source"])
        if is_sql_output_sanitizer("c_cpp", builder):
            args = _arguments(item)
            if len(args) >= 3 and (
                _is_external_source(_text(function["source"], args[2]))
                or _contains(args[2], function["source"], names)
            ):
                destination = _decl_identifier(args[1])
                if destination is not None:
                    names.discard(_text(function["source"], destination))
            continue
        if builder not in _SQL_STRING_BUILDERS:
            continue
        args = _arguments(item)
        if len(args) < 2:
            continue
        value_args = args[1:] if _call_name(item, function["source"]) in {"strcat", "strncat"} else args[2:]
        destination = _decl_identifier(args[0])
        if destination is not None:
            destination_name = _text(function["source"], destination)
            if any(_is_external_source(_text(function["source"], arg)) or _contains(arg, function["source"], names) for arg in value_args):
                names.add(destination_name)
            elif builder in {"sprintf", "snprintf", "vsprintf", "vsnprintf"}:
                names.discard(destination_name)
    return names


def _edge_call(function: dict, edge: CallEdge):
    possible = []
    for call in function["calls"]:
        fn = call.child_by_field_name("function")
        name_node = fn
        if fn is not None and fn.type in {"field_expression", "qualified_identifier", "scoped_identifier"}:
            name_node = fn.child_by_field_name("field") or fn.child_by_field_name("name") or fn.named_children[-1]
        if name_node is None or name_node.start_point[0] + 1 != edge.line or _call_name(call, function["source"]) != edge.callee.rsplit("::", 1)[-1].rsplit(".", 1)[-1]:
            continue
        if edge.col and name_node.start_point[1] != edge.col:
            continue
        possible.append(call)
    return possible[0] if len(possible) == 1 else None


def _sink_tainted(function: dict, call, tainted: set[str]) -> tuple[bool, str | None]:
    name = _call_name(call, function["source"])
    args = _arguments(call)
    format_index = _FORMAT_SINK_ARGUMENTS.get(name)
    if format_index is not None and format_index < len(args) and _contains(args[format_index], function["source"], tainted):
        return True, "CWE-134"
    if name not in _BUFFER_SINKS:
        return False, None
    if name == "gets":
        return bool(args and _contains(args[0], function["source"], tainted)), "CWE-120"
    if name in {"strcpy", "strcat", "memcpy", "memmove", "bcopy"}:
        return (len(args) > 1 and any(_contains(arg, function["source"], tainted) for arg in args[1:])), "CWE-120"
    if name in {"sprintf", "vsprintf"}:
        if len(args) < 2:
            return False, None
        if _contains(args[1], function["source"], tainted):
            return True, "CWE-134"
        return any(_contains(arg, function["source"], tainted) for arg in args[2:]), "CWE-120"
    return False, None


def _ssrf_sink_tainted(function: dict, call, tainted: set[str]) -> bool:
    name = _call_name(call, function["source"])
    args = _arguments(call)
    if name == "curl_easy_setopt" and len(args) >= 3:
        option = _text(function["source"], args[1])
        return "CURLOPT_URL" in option and _contains(args[2], function["source"], tainted)
    qualified = _text(function["source"], call.child_by_field_name("function"))
    return bool(args) and name.casefold() in {"get", "post", "put", "delete"} and "cpr::" in qualified and _contains(args[0], function["source"], tainted)


def _command_sink_tainted(function: dict, call, tainted: set[str]) -> bool:
    return _call_name(call, function["source"]) in _SHELL_SINKS and bool(
        _arguments(call) and _contains(_arguments(call)[0], function["source"], tainted)
    )


def _path_sink_tainted(function: dict, call, tainted: set[str]) -> bool:
    name = _call_name(call, function["source"])
    if name not in _PATH_SINKS:
        return False
    args = _arguments(call)
    paths = args[:2] if name == "rename" else args[:1]
    return any(_contains(arg, function["source"], tainted) for arg in paths)


def _sql_sink_tainted(function: dict, call, tainted: set[str]) -> bool:
    """Check only SQL-text arguments; separately bound values stay quiet."""
    index = _SQL_SINK_ARGUMENTS.get(_call_name(call, function["source"]))
    args = _arguments(call)
    return index is not None and index < len(args) and _contains(args[index], function["source"], tainted)


def _use_after_free_candidate(function: dict) -> dict | None:
    body = function["node"].child_by_field_name("body")
    if body is None:
        return None
    events = []
    for call in function["calls"]:
        name = _call_name(call, function["source"])
        args = _arguments(call)
        if name in {"free", "cfree"} and args:
            pointer = _decl_identifier(args[0])
            if pointer is not None:
                events.append((call.start_byte, "free", _text(function["source"], pointer), call))
            continue
        if name in {"strlen", "strnlen", "puts", "fputs", "strcmp", "strncmp", "strstr", "memchr", "memcpy", "memmove", "printf", "fprintf", "sprintf", "snprintf"}:
            for index, argument in enumerate(args):
                if name in {"printf", "sprintf"} and index == 0:
                    continue
                if name in {"fprintf", "snprintf"} and index < (1 if name == "fprintf" else 2):
                    continue
                if name in {"printf", "fprintf", "sprintf", "snprintf"}:
                    format_index = 0 if name in {"printf", "sprintf"} else (1 if name == "fprintf" else 2)
                    if format_index < len(args) and "%s" not in _text(function["source"], args[format_index]):
                        continue
                pointer = _decl_identifier(argument)
                if pointer is not None:
                    events.append((call.start_byte, "use", _text(function["source"], pointer), call))
        elif name in {"read", "pread", "recv", "recvfrom", "fgets", "fread"}:
            index = 1 if name in {"read", "pread", "recv", "recvfrom"} else 0
            if index < len(args):
                pointer = _decl_identifier(args[index])
                if pointer is not None:
                    events.append((call.start_byte, "use", _text(function["source"], pointer), call))
    for node in _walk(body):
        if node.type == "delete_expression":
            identifiers = [item for item in _walk(node) if item.type == "identifier"]
            if identifiers:
                events.append((node.start_byte, "free", _text(function["source"], identifiers[-1]), node))
        elif node.type in {"pointer_expression", "subscript_expression", "field_expression"}:
            text = _text(function["source"], node)
            is_deref = node.type in {"pointer_expression", "subscript_expression"} or "->" in text
            if is_deref:
                identifiers = [item for item in _walk(node) if item.type == "identifier"]
                if identifiers:
                    events.append((node.start_byte, "use", _text(function["source"], identifiers[0]), node))
    for assignment in function["assignments"]:
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("declarator")
        identifier = _decl_identifier(left)
        if identifier is not None:
            events.append((assignment.start_byte, "assign", _text(function["source"], identifier), assignment))
    freed: dict[str, tuple[int, object]] = {}
    for position, kind, name, node in sorted(events, key=lambda item: item[0]):
        if kind == "free":
            freed[name] = (node.start_point[0] + 1, node)
        elif kind == "assign":
            freed.pop(name, None)
        elif name in freed:
            free_line, _free_node = freed[name]
            return {
                "tool": "aletheore_graph", "rule_id": "c-cpp-graph-use-after-free",
                "rule_name": "A freed C/C++ pointer may be read or dereferenced later in the same function",
                "severity": "info", "type": "vulnerability", "category": "security",
                "cwe": ["CWE-416"], "confidence": "LOW", "hint": True,
                "evidence_type": "internal_graph_memory_candidate", "request_input_flow": False,
                "path": function["path"], "line": node.start_point[0] + 1,
                "message": "A pointer is used after free or delete before a visible reassignment; clear it or establish a new valid allocation before use.",
                "flow_source": {"file": function["path"], "line": free_line}, "flow_hops": [],
            }
    return None


def find_c_cpp_memory_candidates(repo_path: Path, call_graph: CallGraph | None) -> tuple[list[dict], list[dict]]:
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for C/C++ graph-memory analysis"}]
    edges = trusted_call_edges(call_graph)
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"C/C++ graph-memory pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skipped = _functions(repo_path)
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    numeric_validators_by_caller: dict[tuple[str, str], set[tuple[str, int, int]]] = {}
    local_definitions_by_name: dict[tuple[str, str], list[dict]] = {}
    for (file_path, name), definitions in functions.items():
        local_definitions_by_name.setdefault((file_path, name.rsplit(".", 1)[-1]), []).extend(definitions)
    for caller in unique.values():
        caller_key = (caller["path"], caller["name"])
        for call in caller["calls"]:
            callee_name = _call_name(call, caller["source"])
            local_definitions = local_definitions_by_name.get((caller["path"], callee_name), [])
            if len(local_definitions) == 1 and _proven_digit_validator(local_definitions[0]):
                function_node = call.child_by_field_name("function")
                callee_column = function_node.start_point[1] if function_node is not None else call.start_point[1]
                numeric_validators_by_caller.setdefault(caller_key, set()).add(
                    (callee_name, call.start_point[0] + 1, callee_column)
                )
    for edge in edges:
        definitions = functions.get((edge.callee_file, edge.callee), ())
        target_definitions = [item for item in definitions if item["line"] == edge.callee_line]
        if len(target_definitions) != 1 or not _proven_digit_validator(target_definitions[0]):
            continue
        caller = (edge.caller_file, edge.caller)
        caller_function = unique.get(caller)
        call = _edge_call(caller_function, edge) if caller_function is not None else None
        if call is None:
            continue
        function_node = call.child_by_field_name("function")
        callee_column = function_node.start_point[1] if function_node is not None else call.start_point[1]
        numeric_validators_by_caller.setdefault(caller, set()).add(
            (edge.callee.rsplit(".", 1)[-1], call.start_point[0] + 1, callee_column)
        )
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    for function in unique.values():
        candidate = _use_after_free_candidate(function)
        if candidate is not None:
            findings.append(candidate)
    for (path, _name), roots in unique.items():
        root = roots
        seeds, source_line = _source_buffers(root)
        root_has_nul_terminated_source = _source_is_nul_terminated(root)
        if not seeds and source_line is None:
            continue
        pending: list[tuple[dict, frozenset[str], tuple[dict, ...]]] = [(root, frozenset(seeds), ())]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, tainted_names, hops = pending.pop()
            state = (current["path"], current["name"], tainted_names, root["path"], source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            if current is root or current["path"] != root["path"] or hops:
                for sink in current["calls"]:
                    tainted = _tainted_names(
                        current,
                        set(tainted_names),
                        sink.start_byte,
                        numeric_validators_by_caller.get((current["path"], current["name"]), set())
                        if root_has_nul_terminated_source else set(),
                    )
                    vulnerable, cwe = _sink_tainted(current, sink, tainted)
                    ssrf = _ssrf_sink_tainted(current, sink, tainted)
                    command = _command_sink_tainted(current, sink, tainted)
                    path_flow = _path_sink_tainted(current, sink, tainted)
                    sql = _sql_sink_tainted(current, sink, tainted)
                    if not vulnerable and not ssrf and not command and not path_flow and not sql:
                        continue
                    line = sink.start_point[0] + 1
                    rule_id = (
                        "c-cpp-graph-untrusted-ssrf-url" if ssrf else
                        "c-cpp-graph-cross-file-command-injection" if command else
                        "c-cpp-graph-external-input-path-traversal" if path_flow else
                        "c-cpp-graph-cross-file-sql-injection" if sql else
                        "c-cpp-graph-untrusted-format-string" if cwe == "CWE-134" else
                        "c-cpp-graph-untrusted-buffer-operation"
                    )
                    identity = (current["path"], line, root["path"], source_line, rule_id)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    findings.append({
                        "tool": "aletheore_graph", "rule_id": rule_id,
                        "rule_name": (
                            "External input may reach an outbound HTTP URL through resolved C/C++ calls"
                            if ssrf else "External input may reach shell execution through resolved C/C++ calls"
                            if command else "External input may reach a C/C++ filesystem path through resolved calls"
                            if path_flow else "External input may reach a C/C++ SQL text argument through resolved calls"
                            if sql else "External input may reach an unbounded C/C++ buffer operation through resolved calls"
                            if cwe != "CWE-134" else "External input may control a C/C++ format string through resolved calls"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-918" if ssrf else "CWE-78" if command else "CWE-22" if path_flow else "CWE-89" if sql else (cwe or "CWE-120")],
                        "confidence": "LOW", "hint": True,
                        "evidence_type": "internal_graph_taint_candidate" if ssrf or command or path_flow or sql or cwe == "CWE-134" else "internal_graph_memory_candidate",
                        "request_input_flow": True, "path": current["path"], "line": line,
                        "message": (
                            "External C/C++ input reaches an outbound HTTP URL setting through Aletheore's resolved call graph; validate the destination against an explicit allowlist."
                            if ssrf else "External C/C++ input reaches shell execution through Aletheore's resolved call graph; avoid system/popen or pass validated arguments to a fixed executable."
                            if command else "External C/C++ input reaches a filesystem path through Aletheore's resolved call graph; validate it against an approved base directory."
                            if path_flow else "External C/C++ input reaches a SQL text argument through Aletheore's resolved call graph; bind values as parameters and keep query structure fixed."
                            if sql else "External C/C++ input may reach an unbounded buffer operation through Aletheore's resolved call graph; validate lengths and use bounded APIs."
                            if cwe != "CWE-134" else "External C/C++ input may control a printf-family format string through Aletheore's resolved call graph; use a fixed format such as %s."
                        ),
                        "flow_source": {"file": root["path"], "line": source_line or root["line"]}, "flow_hops": list(hops),
                    })
            for edge in outgoing.get((current["path"], current["name"]), ()):
                target = unique.get((edge.callee_file, edge.callee))
                if target is None or target["line"] != edge.callee_line:
                    continue
                call = _edge_call(current, edge)
                if call is None:
                    continue
                args = _arguments(call)
                tainted = _tainted_names(current, set(tainted_names), call.start_byte)
                transferred = {
                    parameter for index, parameter in enumerate(target["parameters"])
                    if index < len(args) and (
                        _contains(args[index], current["source"], tainted)
                        or _is_external_source(_text(current["source"], args[index]))
                    )
                }
                if transferred:
                    pending.append((target, frozenset(transferred), (*hops, {"file": current["path"], "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"C/C++ graph-memory pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped
