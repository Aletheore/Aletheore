"""Bounded C/C++ graph-backed input-to-unsafe-buffer candidates."""

from __future__ import annotations

import ast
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
from aletheore.static_analysis.graph_taint import _Function
from aletheore.static_analysis.graph_guard_facts import attach_inferred, guard_annotation
from aletheore.static_analysis.graph_taint_flow import (
    Binding, ClassModel, Flow, LanguageAdapter, fx_contains, fx_event, fx_steps, make_base_of, make_path_of, use_fx, constructor_suffix, pick_constructor,
)

from aletheore.static_analysis.graph_taint_models import (
    is_header_log_sanitizer,
    is_html_sanitizer,
    is_sql_output_sanitizer,
    is_sensitive_request_source,
    request_source_text,
)

_SQL_HINT_RULE_IDS = {"sql-injection-c-hint", "sql-injection-cpp-hint"}
_C_EXTENSIONS = {".c", ".h"}
_CPP_EXTENSIONS = {".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx"}
_INPUT_CALLS = {"getenv", "secure_getenv", "read", "pread", "readv", "recv", "recvfrom", "recvmsg", "fgets", "fread", "gets", "scanf", "fscanf", "sscanf", "getline"}
_BUFFER_SINKS = {
    "strcpy", "strncpy", "strcat", "strncat", "sprintf", "vsprintf", "snprintf", "vsnprintf",
    "memcpy", "memmove", "memset", "bcopy", "bzero", "gets", "read", "pread", "recv",
    "recvfrom", "fgets", "fread",
}
_FORMAT_SINK_ARGUMENTS = {
    "printf": 0, "vprintf": 0, "fprintf": 1, "vfprintf": 1,
    "sprintf": 1, "vsprintf": 1, "snprintf": 2, "vsnprintf": 2,
}
_SHELL_SINKS = {"system", "popen"}
_PATH_SINKS = {
    "fopen", "freopen", "open", "openat", "creat", "remove", "unlink", "rename",
    "stat", "lstat", "access", "opendir", "copy", "copy_file", "remove_all",
    "create_directory", "create_directories",
}
_SQL_SINK_ARGUMENTS = {
    "sqlite3_exec": 1, "sqlite3_prepare": 1, "sqlite3_prepare_v2": 1,
    "sqlite3_prepare_v3": 1, "sqlite3_prepare16": 1,
    "sqlite3_prepare16_v2": 1, "sqlite3_prepare16_v3": 1,
    "mysql_query": 1, "mysql_real_query": 1, "mysql_stmt_prepare": 1,
    "PQexec": 1, "PQexecParams": 1, "PQprepare": 2,
    "SQLExecDirect": 1, "SQLExecDirectA": 1, "SQLExecDirectW": 1,
    "SQLPrepare": 1, "SQLPrepareA": 1, "SQLPrepareW": 1,
}
_XML_ENTITY_OPTIONS = {"XML_PARSE_NOENT", "XML_PARSE_DTDLOAD", "XML_PARSE_DTDATTR", "XML_PARSE_DTDVALID"}
_SQL_STRING_BUILDERS = {"sprintf", "snprintf", "vsprintf", "vsnprintf", "strcat", "strncat"}


def _c_input_output_index(call, source: bytes) -> int | None:
    """Return the buffer argument for a recognized C/C++ input API call."""
    name = _call_name(call, source)
    function = call.child_by_field_name("function")
    qualified = re.sub(r"\s+", "", _text(source, function)).removeprefix("::")
    if name == "read" and qualified in {"std::cin.read", "std::wcin.read"}:
        return 0
    if name == "getline":
        if qualified in {"std::cin.getline", "std::wcin.getline"}:
            return 0
        if qualified == "std::getline":
            return 1
    if name in {"scanf", "fscanf", "sscanf"} and qualified.startswith("std::"):
        if qualified != f"std::{name}":
            return None
        return {"scanf": 1, "fscanf": 2, "sscanf": 2}[name]
    if name in {"fgets", "fread", "gets"} and qualified == f"std::{name}":
        return {"fgets": 0, "fread": 0, "gets": 0}[name]
    if "." in qualified or "->" in qualified:
        return None
    if "::" in qualified and not qualified.startswith("::"):
        return None
    return {
        "read": 1,
        "pread": 1,
        "readv": 1,
        "recv": 1,
        "recvfrom": 1,
        "recvmsg": 1,
        "fgets": 0,
        "fread": 0,
        "gets": 0,
        "scanf": 1,
        "fscanf": 2,
        "sscanf": 2,
        "getline": 0,
    }.get(name)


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


def _error_count(root) -> int:
    return sum(1 for item in _walk(root) if item.type == "ERROR" or item.is_missing) if root.has_error else 0


def _parse_header(parsers: dict, source: bytes):
    """A ``.h`` file is C or C++: the C grammar unless it misreads the file and the C++ grammar reads it better
    (templates, namespaces, trailing return types), which is how the C++ call graph already reads headers."""
    c_root = parsers["c"].parse(source).root_node
    if not c_root.has_error:
        return "c", c_root
    cpp_root = parsers["cpp"].parse(source).root_node
    return ("cpp", cpp_root) if _error_count(cpp_root) < _error_count(c_root) else ("c", c_root)


def header_language(source: bytes) -> str:
    """``"c"`` or ``"cpp"``: the grammar the function index reads a ``.h`` file with."""
    return _parse_header({"c": Parser(C_LANGUAGE), "cpp": Parser(CPP_LANGUAGE)}, source)[0]


def _functions(repo_path: Path, only_paths: set[str] | None = None):
    indexed: dict[tuple[str, str], list[dict]] = {}
    skipped: list[dict] = []
    parsers = {"c": Parser(C_LANGUAGE), "cpp": Parser(CPP_LANGUAGE)}
    extensions = {**{ext: "c" for ext in _C_EXTENSIONS}, **{ext: "cpp" for ext in _CPP_EXTENSIONS}}
    files_seen = 0
    for path in _iter_source_files(repo_path):
        language = extensions.get(path.suffix)
        if language is None:
            continue
        relative = path.relative_to(repo_path).as_posix()
        if only_paths is not None and relative not in only_paths:
            continue
        files_seen += 1
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"C/C++ graph-memory pass reached its {_MAX_PYTHON_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "C/C++ file was unreadable"})
            continue
        if path.suffix == ".h":
            language, root = _parse_header(parsers, source)
        else:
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
            parts = name.split(".")
            if len(parts) >= 2 and parts[-1] == parts[-2]:
                name += constructor_suffix(_c_parameter_types(node, source))  # overloads differ by arity and types
            functions = {
                "path": relative, "name": name, "line": node.start_point[0] + 1,
                "node": node, "source": source, "parameters": _function_parameters(node, source),
                "calls": tuple(item for item in _walk(body) if item.type == "call_expression") if body is not None else (),
                "assignments": tuple(item for item in _walk(body) if item.type in {"assignment_expression", "init_declarator", "update_expression"}) if body is not None else (),
            }
            functions["fn"] = _Function(
                relative, name, functions["line"], node, source, functions["parameters"],
                tuple(sorted(functions["assignments"], key=lambda item: item.start_byte)),
                tuple(sorted(functions["calls"], key=lambda item: item.start_byte)),
            )
            indexed.setdefault((relative, name), []).append(functions)
    return indexed, skipped


def _call_name(call, source: bytes) -> str:
    function = call.child_by_field_name("function")
    return _text(source, function).rsplit("::", 1)[-1].rsplit("->", 1)[-1].rsplit(".", 1)[-1] if function is not None else ""


def _c_cpp_is_path_sanitizer(call, source: bytes) -> bool:
    """Trust filename only on std::filesystem::path values."""
    if _call_name(call, source) != "filename":
        return False
    function = call.child_by_field_name("function")
    qualified = _text(source, function).replace(" ", "") if function is not None else ""
    return bool(re.fullmatch(r"(?:std::)?filesystem::path\(.*\)\.filename", qualified))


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
        condition_text = _text(source, condition).strip()
        while condition_text.startswith("(") and condition_text.endswith(")"):
            condition_text = condition_text[1:-1].strip()
        nul_terminated_loop = re.search(
            rf"\b{re.escape(parameter)}\s*\[\s*{re.escape(index)}\s*\]\s*!=\s*'\\0'",
            condition_text,
        ) is not None
        length_bounded_loop = re.fullmatch(
            rf"\s*{re.escape(index)}\s*<\s*strlen\s*\(\s*{re.escape(parameter)}\s*\)\s*",
            condition_text,
        ) is not None
        if not nul_terminated_loop and not length_bounded_loop:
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
            check_text = _text(source, check_condition).strip()
            while check_text.startswith("(") and check_text.endswith(")"):
                check_text = check_text[1:-1].strip()
            digit = rf"\b{re.escape(parameter)}\s*\[\s*{re.escape(index)}\s*\]"
            explicit_range_check = (
                "||" in check_text
                and re.search(rf"{digit}\s*<\s*'0'", check_text)
                and re.search(rf"{digit}\s*>\s*'9'", check_text)
            )
            isdigit_check = re.fullmatch(rf"\s*!\s*(?:std::)?isdigit\s*\(\s*{digit}\s*\)\s*", check_text)
            if not explicit_range_check and isdigit_check is None:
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


def _proven_alphabetic_validator(function: dict) -> bool:
    """Recognize a whole-string C validator that rejects non-letters."""
    if not function["parameters"]:
        return False
    parameter = function["parameters"][0]
    declaration = _function_declarator(function["node"])
    parameters = declaration.child_by_field_name("parameters") if declaration is not None else None
    first = next((item for item in parameters.named_children if item.type == "parameter_declaration"), None) if parameters is not None else None
    if (
        first is None
        or _decl_identifier(first.child_by_field_name("declarator")) is None
        or _text(function["source"], _decl_identifier(first.child_by_field_name("declarator"))) != parameter
        or not re.search(r"\bchar\s*\*", _text(function["source"], first))
    ):
        return False
    text = _text(function["source"], function["node"])
    escaped = re.escape(parameter)
    return re.search(
        rf"for\s*\(\s*(?:int\s+)?([A-Za-z_]\w*)\s*=\s*0\s*;\s*\1\s*<\s*strlen\s*\(\s*{escaped}\s*\)\s*;\s*\1\s*\+\+\s*\)\s*"
        rf"\{{\s*if\s*\(\s*!\s*isalpha\s*\(\s*{escaped}\s*\[\s*\1\s*\]\s*\)\s*\)\s*"
        r"(?:\{\s*)?return\s+(?:0|false)\s*;\s*(?:\}\s*)?\}\s*"
        r"return\s+(?:1|true)\s*;",
        text,
    ) is not None


def _validated_format_arguments(
    function: dict, sink, validators: set[tuple[str, int, int]],
) -> bool:
    """Prove a printf format expression passed an exiting alphabetic guard."""
    source = function["source"]
    sink_args = _arguments(sink)
    format_index = _FORMAT_SINK_ARGUMENTS.get(_call_name(sink, source))
    if format_index is None or format_index >= len(sink_args):
        return False
    format_text = _text(source, sink_args[format_index]).strip()
    if function["name"].rsplit(".", 1)[-1] != "main" or not re.fullmatch(r"argv\[\s*\d+\s*\]", format_text):
        return False
    for statement in (item for item in _walk(function["node"]) if item.type == "if_statement"):
        condition = statement.child_by_field_name("condition")
        consequence = statement.child_by_field_name("consequence")
        if condition is None or consequence is None or statement.end_byte >= sink.start_byte:
            continue
        if not re.search(r"\breturn\s+[^;]*;", _text(source, consequence)):
            continue
        for call in function["calls"]:
            if not condition.start_byte <= call.start_byte < condition.end_byte:
                continue
            args = _arguments(call)
            validator_name = _call_name(call, source)
            if validator_name not in {item[0] for item in validators} or not args:
                continue
            if _text(source, args[0]).strip() != format_text:
                continue
            condition_text = _text(source, condition)
            if re.fullmatch(
                rf"\s*\(*\s*!\s*{re.escape(validator_name)}\s*\(\s*{re.escape(format_text)}\s*\)\s*\)*\s*",
                condition_text,
            ) is None:
                continue
            function_node = call.child_by_field_name("function")
            column = function_node.start_point[1] if function_node is not None else call.start_point[1]
            if (validator_name, call.start_point[0] + 1, column) in validators:
                return True
    return False


def _proven_shell_allowlist_cleanup(function: dict) -> bool:
    """Prove a helper overwrites its whole char buffer with shell-safe bytes."""
    if not function["parameters"]:
        return False
    parameter = function["parameters"][0]
    declaration = _function_declarator(function["node"])
    parameters = declaration.child_by_field_name("parameters") if declaration is not None else None
    first = next((item for item in parameters.named_children if item.type == "parameter_declaration"), None) if parameters is not None else None
    if (
        first is None
        or _decl_identifier(first.child_by_field_name("declarator")) is None
        or _text(function["source"], _decl_identifier(first.child_by_field_name("declarator"))) != parameter
        or not re.search(r"\bchar\s*\*", _text(function["source"], first))
    ):
        return False
    body = function["node"].child_by_field_name("body")
    if body is None:
        return False
    text = re.sub(r"\s+", " ", _text(function["source"], body)).strip()
    escaped = re.escape(parameter)
    return re.fullmatch(
        rf"\{{ char \w+\s*\[[^]]+\]\s*=\s*\"\"\s*; "
        rf"char \*([A-Za-z_]\w*)\s*=\s*{escaped}\s*,\s*\*([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)\s*; "
        rf"for\s*\(\s*;\s*\*\1\s*!=\s*'\\0'\s*;\s*\1\+\+\s*\)\s*\{{ "
        rf"if\s*\(\s*isalnum\s*\(\s*\*\1\s*\)\s*\|\|\s*\*\1\s*==\s*'/'\s*"
        rf"\|\|\s*\*\1\s*==\s*'_'\s*\|\|\s*\*\1\s*==\s*'\.'\s*\)\s*"
        rf"\*\2\+\+\s*=\s*\*\1\s*; \}} \*\2\s*=\s*'\\0'\s*; "
        rf"strcpy\s*\(\s*{escaped}\s*,\s*\3\s*\)\s*; \}}",
        text,
    ) is not None


def _control_ancestors(node) -> set[int]:
    controls = set()
    current = node.parent
    while current is not None:
        if current.type in {"if_statement", "switch_statement", "for_statement", "while_statement", "do_statement"}:
            controls.add(current.id)
        current = current.parent
    return controls


def _if_branch_ancestors(node) -> dict[int, str]:
    branches = {}
    current = node
    while current.parent is not None:
        parent = current.parent
        if parent.type == "if_statement":
            branch = "condition"
            for field_name in ("consequence", "alternative"):
                field = parent.child_by_field_name(field_name)
                if field is not None and field.start_byte <= current.start_byte and current.end_byte <= field.end_byte:
                    branch = field_name
                    break
            branches[parent.id] = branch
        current = parent
    return branches


def _proven_shell_allowlist_at_sink(function: dict, sink, tainted: set[str], definitions: dict) -> bool:
    """Prove a filtered suffix is the only untrusted part of a shell command."""
    source = function["source"]
    sink_args = _arguments(sink)
    if (
        function["name"].rsplit(".", 1)[-1] != "main"
        or _call_name(sink, source) not in _SHELL_SINKS
        or not sink_args
        or sink_args[0].type != "identifier"
    ):
        return False
    command_name = _text(source, sink_args[0])
    text = source.decode("utf-8", errors="replace")
    cleanup_calls = [
        call for call in function["calls"]
        if call.start_byte < sink.start_byte and _call_name(call, source) == "cleanup"
    ]
    candidates = []
    for call in cleanup_calls:
        args = _arguments(call)
        if len(args) != 1:
            continue
        match = re.fullmatch(
            r"\s*([A-Za-z_]\w*)\s*\+\s*([A-Za-z_]\w*)\s*-\s*1\s*",
            _text(source, args[0]),
        )
        if match is None or match.group(1) != command_name:
            continue
        callee_definitions = definitions.get((function["path"], "cleanup"), ())
        if len(callee_definitions) != 1 or not _proven_shell_allowlist_cleanup(callee_definitions[0]):
            continue
        size_name = match.group(2)
        size_match = re.search(rf"#\s*define\s+{re.escape(size_name)}\s+(\d+)\b", text)
        declaration = re.search(
            rf"const\s+char\s+([A-Za-z_]\w*)\s*\[\s*{re.escape(size_name)}\s*\]\s*=\s*(\"[^\"\n]*\")\s*;",
            text,
        )
        if size_match is None or declaration is None:
            continue
        try:
            prefix = ast.literal_eval(declaration.group(2))
        except (SyntaxError, ValueError):
            continue
        if not isinstance(prefix, str) or len(prefix) != int(size_match.group(1)) - 1:
            continue
        prefix_name = declaration.group(1)
        first_concat = next((item for item in function["calls"] if item.start_byte < call.start_byte and _call_name(item, source) == "strcat" and len(_arguments(item)) == 2 and _text(source, _arguments(item)[0]).strip() == command_name and _text(source, _arguments(item)[1]).strip() == prefix_name), None)
        tainted_concat = next((item for item in function["calls"] if first_concat is not None and first_concat.start_byte < item.start_byte < call.start_byte and _call_name(item, source) == "strcat" and len(_arguments(item)) == 2 and _text(source, _arguments(item)[0]).strip() == command_name and _contains(_arguments(item)[1], source, tainted)), None)
        if first_concat is None or tainted_concat is None:
            continue
        if not re.search(rf"\b{re.escape(command_name)}\s*\[\s*0\s*\]\s*=\s*'\\0'\s*;", text[:first_concat.start_byte]):
            continue
        if not (first_concat.start_byte < tainted_concat.start_byte < call.start_byte < sink.start_byte):
            continue
        if any(
            first_concat.start_byte < item.start_byte < call.start_byte
            and item.start_byte not in {first_concat.start_byte, tainted_concat.start_byte}
            and any(_contains(argument, source, {command_name}) for argument in _arguments(item))
            for item in function["calls"]
        ):
            continue
        if any(
            first_concat.start_byte < item.start_byte < call.start_byte
            and item.type in {"assignment_expression", "init_declarator"}
            and (
                (left := item.child_by_field_name("left") or item.child_by_field_name("declarator")) is not None
                and _text(source, left).strip() == command_name
                or (right := item.child_by_field_name("right") or item.child_by_field_name("value")) is not None
                and _contains(right, source, {command_name})
            )
            for item in _walk(function["node"])
        ):
            continue
        if any(
            call.end_byte < item.start_byte < sink.start_byte
            and any(_contains(argument, source, {command_name}) for argument in _arguments(item))
            for item in function["calls"]
        ):
            continue
        if any(
            item.start_byte > call.end_byte and item.start_byte < sink.start_byte
            and item.type in {"assignment_expression", "init_declarator"}
            and (
                (left := item.child_by_field_name("left") or item.child_by_field_name("declarator")) is not None
                and _text(source, left).strip() == command_name
                or (right := item.child_by_field_name("right") or item.child_by_field_name("value")) is not None
                and _contains(right, source, {command_name})
            )
            for item in _walk(function["node"])
        ):
            continue
        if not _control_ancestors(call).issubset(_control_ancestors(sink)):
            continue
        candidates.append(call)
    return len(candidates) == 1


def _shell_sink_unreachable_after_fixed_prefix_guard(function: dict, sink) -> bool:
    """Prove a prior full-string guard always exits on a fixed prefix byte."""
    if function["name"].rsplit(".", 1)[-1] != "main" or _call_name(sink, function["source"]) not in _SHELL_SINKS:
        return False
    if any(item.type == "goto_statement" for item in _walk(function["node"])):
        return False
    source = function["source"]
    source_text = source.decode("utf-8", errors="replace")
    for loop in (item for item in _walk(function["node"]) if item.type == "for_statement" and item.end_byte < sink.start_byte):
        initializer = loop.child_by_field_name("initializer")
        condition = loop.child_by_field_name("condition")
        update = loop.child_by_field_name("update")
        body = loop.child_by_field_name("body")
        if initializer is None or condition is None or update is None or body is None:
            continue
        init_match = re.fullmatch(r"\s*(?:int\s+)?([A-Za-z_]\w*)\s*=\s*0\s*;?\s*", _text(source, initializer))
        if init_match is None:
            continue
        index = init_match.group(1)
        condition_match = re.fullmatch(
            rf"\s*{re.escape(index)}\s*<\s*strlen\s*\(\s*([A-Za-z_]\w*)\s*\)\s*",
            _text(source, condition),
        )
        if condition_match is None or re.fullmatch(rf"\s*{re.escape(index)}\s*\+\+\s*", _text(source, update)) is None:
            continue
        scanned_name = condition_match.group(1)
        statements = body.named_children if body.type == "compound_statement" else [body]
        if len(statements) != 1 or statements[0].type != "if_statement":
            continue
        check = statements[0]
        check_condition = check.child_by_field_name("condition")
        consequence = check.child_by_field_name("consequence")
        if check_condition is None or consequence is None or check.child_by_field_name("alternative") is not None:
            continue
        character = rf"{re.escape(scanned_name)}\s*\[\s*{re.escape(index)}\s*\]"
        check_text = _text(source, check_condition).strip()
        while check_text.startswith("(") and check_text.endswith(")"):
            check_text = check_text[1:-1].strip()
        guard_pattern = rf"\s*!\s*isalpha\s*\(\s*{character}\s*\)\s*&&\s*(?:!\s*isdigit\s*\(\s*{character}\s*\)\s*&&\s*)?{character}\s*!=\s*'\.'\s*"
        if re.fullmatch(guard_pattern, check_text) is None:
            continue
        if not any(item.type == "return_statement" for item in (consequence.named_children if consequence.type == "compound_statement" else [consequence])):
            continue
        def constant_text(name: str) -> str | None:
            match = re.search(
                rf"const\s+char\s+{re.escape(name)}\s*(?:\[[^]]*\])?\s*=\s*(\"[^\"\n]*\")\s*;",
                source_text,
            )
            if match is None:
                return None
            try:
                value = ast.literal_eval(match.group(1))
            except (SyntaxError, ValueError):
                return None
            return value if isinstance(value, str) else None

        prefix = None
        prefix_copy = None
        for candidate in function["calls"]:
            if candidate.start_byte >= loop.start_byte:
                continue
            args = _arguments(candidate)
            name = _call_name(candidate, source)
            if name == "strcpy" and len(args) == 2 and _text(source, args[0]).strip() == scanned_name:
                prefix_copy = candidate
                prefix_name = _text(source, args[1]).strip()
                prefix = constant_text(prefix_name)
                if prefix is not None:
                    break
            if name == "snprintf" and len(args) >= 4 and _text(source, args[0]).strip() == scanned_name:
                try:
                    format_value = ast.literal_eval(_text(source, args[2]))
                except (SyntaxError, ValueError):
                    continue
                if not isinstance(format_value, str):
                    continue
                prefix_copy = candidate
                if format_value.startswith("/"):
                    prefix = format_value
                elif format_value.startswith("%s"):
                    first_value = _text(source, args[3]).strip()
                    prefix = constant_text(first_value)
                if prefix is not None:
                    break
        if not isinstance(prefix, str) or not prefix or prefix[0] != "/":
            continue
        if any(
            prefix_copy.start_byte < call.start_byte < loop.start_byte
            and _call_name(call, source) not in {"strcat", "strncat"}
            and _arguments(call)
            and _text(source, _arguments(call)[0]).strip() == scanned_name
            for call in function["calls"]
        ):
            continue
        if any(
            prefix_copy.start_byte < item.start_byte < loop.start_byte
            and item.type in {"assignment_expression", "init_declarator"}
            and (
                (left := item.child_by_field_name("left") or item.child_by_field_name("declarator")) is not None
                and _text(source, left).strip() == scanned_name
                or (right := item.child_by_field_name("right") or item.child_by_field_name("value")) is not None
                and _contains(right, source, {scanned_name})
            )
            for item in _walk(function["node"])
        ):
            continue
        if any(
            loop.end_byte < call.start_byte < sink.start_byte
            and _call_name(call, source) in {"strcpy", "strcat", "strncat", "sprintf", "snprintf", "memcpy", "memmove"}
            and _arguments(call)
            and _text(source, _arguments(call)[0]).strip() == scanned_name
            for call in function["calls"]
        ):
            continue
        if any(
            loop.end_byte < item.start_byte < sink.start_byte
            and item.type in {"assignment_expression", "init_declarator"}
            and (
                (left := item.child_by_field_name("left") or item.child_by_field_name("declarator")) is not None
                and _text(source, left).strip() == scanned_name
                or (right := item.child_by_field_name("right") or item.child_by_field_name("value")) is not None
                and _contains(right, source, {scanned_name})
            )
            for item in _walk(function["node"])
        ):
            continue
        loop_branches = _if_branch_ancestors(loop)
        sink_branches = _if_branch_ancestors(sink)
        if (
            _control_ancestors(loop).issubset(_control_ancestors(sink))
            and all(loop_branches[key] == sink_branches[key] for key in loop_branches.keys() & sink_branches.keys())
        ):
            return True
    return False


def _proven_slash_rejecting_validator(function: dict) -> bool:
    """Prove a direct validator loop rejects a leading slash and returns."""
    if len(function["parameters"]) != 1:
        return False
    parameter = function["parameters"][0]
    source = function["source"]
    body = function["node"].child_by_field_name("body")
    if body is None:
        return False
    for loop in (item for item in body.named_children if item.type == "for_statement"):
        initializer = loop.child_by_field_name("initializer")
        condition = loop.child_by_field_name("condition")
        update = loop.child_by_field_name("update")
        loop_body = loop.child_by_field_name("body")
        if initializer is None or condition is None or update is None or loop_body is None:
            continue
        index_match = re.fullmatch(r"\s*int\s+([A-Za-z_]\w*)\s*=\s*0\s*;?\s*", _text(source, initializer))
        if index_match is None:
            continue
        index = index_match.group(1)
        if re.fullmatch(
            rf"\s*{re.escape(index)}\s*<\s*strlen\s*\(\s*{re.escape(parameter)}\s*\)\s*",
            _text(source, condition),
        ) is None or re.fullmatch(rf"\s*{re.escape(index)}\s*\+\+\s*", _text(source, update)) is None:
            continue
        statements = loop_body.named_children if loop_body.type == "compound_statement" else [loop_body]
        if len(statements) != 1 or statements[0].type != "if_statement":
            continue
        check = statements[0]
        check_condition = check.child_by_field_name("condition")
        consequence = check.child_by_field_name("consequence")
        if check_condition is None or consequence is None or check.child_by_field_name("alternative") is not None:
            continue
        value = rf"{re.escape(parameter)}\s*\[\s*{re.escape(index)}\s*\]"
        check_text = _text(source, check_condition).strip()
        while check_text.startswith("(") and check_text.endswith(")"):
            check_text = check_text[1:-1].strip()
        if re.fullmatch(
            rf"!\s*isalpha\s*\(\s*{value}\s*\)\s*&&\s*!\s*isdigit\s*\(\s*{value}\s*\)\s*&&\s*{value}\s*!=\s*'\.'",
            check_text,
        ) is None:
            continue
        direct = consequence.named_children if consequence.type == "compound_statement" else [consequence]
        if any(
            item.type == "return_statement" and re.search(r"\breturn\s+(?:0|false)\s*;", _text(source, item))
            for item in direct
        ):
            return True
    return False


def _shell_sink_unreachable_after_rejecting_validator(function: dict, sink, definitions: dict) -> bool:
    """Prove a negated local path validator always returns before a shell sink."""
    if function["name"].rsplit(".", 1)[-1] != "main" or any(item.type == "goto_statement" for item in _walk(function["node"])):
        return False
    source = function["source"]
    source_text = source.decode("utf-8", errors="replace")
    for guard in (item for item in _walk(function["node"]) if item.type == "if_statement"):
        condition = guard.child_by_field_name("condition")
        consequence = guard.child_by_field_name("consequence")
        if condition is None or consequence is None or guard.end_byte >= sink.start_byte or guard.child_by_field_name("alternative") is not None:
            continue
        if not any(item.type == "return_statement" for item in (consequence.named_children if consequence.type == "compound_statement" else [consequence])):
            continue
        for call in function["calls"]:
            if not condition.start_byte <= call.start_byte < condition.end_byte:
                continue
            validator = _call_name(call, source)
            args = _arguments(call)
            callee_definitions = definitions.get((function["path"], validator), ())
            if len(args) != 1 or len(callee_definitions) != 1 or not _proven_slash_rejecting_validator(callee_definitions[0]):
                continue
            condition_text = _text(source, condition).strip()
            while condition_text.startswith("(") and condition_text.endswith(")"):
                condition_text = condition_text[1:-1].strip()
            argument = _text(source, args[0]).strip()
            if re.fullmatch(rf"!\s*{re.escape(validator)}\s*\(\s*{re.escape(argument)}\s*\)", condition_text) is None:
                continue
            if args[0].type != "identifier":
                continue
            path_name = argument
            path_builders = [
                builder for builder in function["calls"]
                if builder.start_byte < call.start_byte and _call_name(builder, source) == "snprintf"
                and len(_arguments(builder)) >= 5 and _text(source, _arguments(builder)[0]).strip() == path_name
            ]
            path_proven = False
            for builder in path_builders:
                builder_args = _arguments(builder)
                try:
                    format_value = ast.literal_eval(_text(source, builder_args[2]))
                except (SyntaxError, ValueError):
                    continue
                if format_value != "%s/%s":
                    continue
                root_name = _text(source, builder_args[3]).strip()
                root_declaration = re.search(
                    rf"const\s+char\s+{re.escape(root_name)}\s*(?:\[[^]]*\])?\s*=\s*(\"[^\"\n]*\")\s*;",
                    source_text,
                )
                if root_declaration is None:
                    continue
                try:
                    root_value = ast.literal_eval(root_declaration.group(1))
                except (SyntaxError, ValueError):
                    continue
                if not isinstance(root_value, str) or not root_value.startswith("/"):
                    continue
                if any(
                    builder.end_byte < item.start_byte < call.start_byte
                    and item.type in {"assignment_expression", "init_declarator"}
                    and (left := item.child_by_field_name("left") or item.child_by_field_name("declarator")) is not None
                    and re.sub(r"\s+", "", _text(source, left)).startswith(path_name)
                    for item in _walk(function["node"])
                ):
                    continue
                path_proven = True
                break
            if not path_proven:
                continue
            guard_branches = _if_branch_ancestors(guard)
            sink_branches = _if_branch_ancestors(sink)
            if all(guard_branches[key] == sink_branches[key] for key in guard_branches.keys() & sink_branches.keys()):
                return True
    return False


def _proven_contained_path_validator(function: dict) -> bool:
    """Prove a local C validator canonicalizes input and checks path boundaries.

    `realpath` removes trailing slashes, so a prefix comparison alone accepts
    sibling names such as `/root-evil` under `/root`. Require an explicit
    descendant-or-exact-match check after the canonical prefix comparison.
    """
    if not function["parameters"]:
        return False
    parameter = function["parameters"][0]
    source = function["source"]
    declaration = _function_declarator(function["node"])
    parameters = declaration.child_by_field_name("parameters") if declaration is not None else None
    first = next((item for item in parameters.named_children if item.type == "parameter_declaration"), None) if parameters is not None else None
    if (
        first is None
        or _decl_identifier(first.child_by_field_name("declarator")) is None
        or _text(source, _decl_identifier(first.child_by_field_name("declarator"))) != parameter
        or not re.search(r"\bchar\s*\*", _text(source, first))
    ):
        return False
    realpath_calls = [call for call in function["calls"] if _call_name(call, source) == "realpath"]
    input_realpaths = [
        call for call in realpath_calls
        if len(_arguments(call)) >= 2
        and _text(source, _arguments(call)[0]).strip() == parameter
        and _arguments(call)[1].type == "identifier"
    ]
    if len(input_realpaths) != 1:
        return False
    resolved_name = _text(source, _arguments(input_realpaths[0])[1])
    base_realpaths = [
        call for call in realpath_calls
        if len(_arguments(call)) >= 2
        and _arguments(call)[1].type == "identifier"
        and _text(source, _arguments(call)[1]) != resolved_name
    ]
    if len(base_realpaths) != 1:
        return False
    base_name = _text(source, _arguments(base_realpaths[0])[1])
    base_expression = _text(source, _arguments(base_realpaths[0])[0]).strip()
    source_text = source.decode("utf-8", errors="replace")
    trusted_base = (
        re.fullmatch(r'"[^"\n]*"', base_expression) is not None
        or (
            re.fullmatch(r"[A-Za-z_]\w*", base_expression) is not None
            and re.search(
                rf"#\s*define\s+{re.escape(base_expression)}\s+\"[^\"\n]*\"",
                source_text,
            ) is not None
        )
    )
    if not trusted_base:
        return False
    for realpath_call in (input_realpaths[0], base_realpaths[0]):
        failure_checked = any(
            statement.type == "if_statement"
            and (condition := statement.child_by_field_name("condition")) is not None
            and condition.start_byte <= realpath_call.start_byte < condition.end_byte
            and re.search(r"==\s*(?:NULL|0)", _text(source, condition))
            and (consequence := statement.child_by_field_name("consequence")) is not None
            and re.search(r"\breturn\s+(?:0|false)\s*;", _text(source, consequence))
            for statement in _walk(function["node"])
        )
        if not failure_checked:
            return False
    comparisons = []
    for call in function["calls"]:
        if _call_name(call, source) != "strncmp":
            continue
        args = _arguments(call)
        if len(args) != 3:
            continue
        if (
            _text(source, args[0]).strip() == resolved_name
            and _text(source, args[1]).strip() == base_name
            and args[2].type == "call_expression"
            and _call_name(args[2], source) == "strlen"
            and _arguments(args[2])
            and _text(source, _arguments(args[2])[0]).strip() == base_name
        ):
            comparisons.append(call)
    if len(comparisons) != 1:
        return False
    for statement in (item for item in _walk(function["node"]) if item.type == "if_statement"):
        condition = statement.child_by_field_name("condition")
        consequence = statement.child_by_field_name("consequence")
        if condition is None or consequence is None:
            continue
        condition_text = _text(source, condition)
        if not re.search(r"\bstrncmp\s*\(", condition_text):
            continue
        if not re.search(r"\breturn\s+(?:0|false)\s*;", _text(source, consequence)):
            continue
        boundary_index = (
            rf"{re.escape(resolved_name)}\s*\[\s*strlen\s*\(\s*{re.escape(base_name)}\s*\)\s*\]"
        )
        has_separator_check = re.search(
            boundary_index + r"\s*!=\s*'/'", condition_text
        ) is not None
        has_exact_match_check = re.search(
            boundary_index + r"\s*!=\s*'\\0'", condition_text
        ) is not None
        if not (has_separator_check and has_exact_match_check and "||" in condition_text):
            continue
        body = function["node"].child_by_field_name("body")
        final = body.named_children[-1] if body is not None and body.named_children else None
        if final is not None and re.search(r"\breturn\s+(?:1|true)\s*;", _text(source, final)):
            return True
    return False


def _validated_path_guards(function: dict, validators: set[tuple[str, int, int]]) -> list[tuple[int, str]]:
    """Return exact values protected by a proven local path validator."""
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
        match = re.fullmatch(r"\s*\(*\s*!\s*([A-Za-z_]\w*)\s*\(\s*([A-Za-z_]\w*)\s*\)\s*\)*\s*", _text(source, condition))
        if match is None:
            continue
        validator, name = match.groups()
        resolved = False
        for call in function["calls"]:
            if not condition.start_byte <= call.start_byte < condition.end_byte or _call_name(call, source) != validator:
                continue
            args = _arguments(call)
            if not args or _text(source, args[0]).strip() != name:
                continue
            function_node = call.child_by_field_name("function")
            column = function_node.start_point[1] if function_node is not None else call.start_point[1]
            if (validator, call.start_point[0] + 1, column) in validators:
                resolved = True
                break
        if not resolved or not re.search(
            r"\breturn\b[^;]*;|\b(?:exit|_Exit|abort)\s*\([^;]*\)\s*;",
            _text(source, consequence),
        ):
            continue
        guards.append((statement.end_byte, name))
    return guards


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


def _contains_base(node, source: bytes, names: set[str]) -> bool:
    return any(
        (item.type == "identifier" or (item.type == "type_identifier" and _is_vexing_argument(item)))
        and _text(source, item) in names
        for item in _walk(node)
    )


def _is_vexing_argument(node) -> bool:
    parent = node.parent
    return parent is not None and parent.type == "parameter_declaration" and parent.child_by_field_name("declarator") is None \
        and parent.parent is not None and parent.parent.parent is not None and _c_vexing(parent.parent.parent)


_contains = fx_contains(_contains_base)


def _node_is_source(node, source: bytes) -> bool:
    return _is_external_source(_text(source, node))


def _c_sensitive_source(node, source: bytes) -> bool:
    return is_sensitive_request_source("c_cpp", _text(source, node))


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
        if name in {"scanf", "fscanf", "sscanf"}:
            format_index = {"scanf": 0, "fscanf": 1, "sscanf": 1}[name]
            if format_index >= len(args):
                continue
            format_text = None
            try:
                value = ast.literal_eval(_text(function["source"], args[format_index]))
                if isinstance(value, str):
                    format_text = value
            except (SyntaxError, ValueError):
                pass
            first_output = format_index + 1
            if format_text is None:
                output_indexes = range(first_output, len(args))
            else:
                output_indexes = (
                    first_output + index for index in _scanf_output_argument_indexes(format_text)
                )
            for output_index in output_indexes:
                if output_index >= len(args):
                    break
                first_line = min(first_line or call.start_point[0] + 1, call.start_point[0] + 1)
                names.update(
                    _text(function["source"], item)
                    for item in _walk(args[output_index])
                    if item.type == "identifier"
                )
            continue
        output_index = _c_input_output_index(call, function["source"])
        if output_index is not None and output_index < len(args):
            first_line = min(first_line or call.start_point[0] + 1, call.start_point[0] + 1)
            names.update(_text(function["source"], item) for item in _walk(args[output_index]) if item.type == "identifier")
        elif name in {"getenv", "secure_getenv"}:
            first_line = min(first_line or call.start_point[0] + 1, call.start_point[0] + 1)
    body = function["node"].child_by_field_name("body")
    if body is not None:
        for expression in _walk(body):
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
            first_line = min(first_line or assignment.start_point[0] + 1, assignment.start_point[0] + 1)
            if assignment.type == "init_declarator" and assignment in _c_constructor_nodes_of(function):
                continue  # `Box b(getenv(..))`: the constructor summary decides which fields carry it
            names.add(_text(function["source"], ident))
    return names, first_line


def _c_constructor_nodes_of(function: dict):
    by_key = function.get("repo_by_key")
    if not by_key:
        return ()
    return tuple(
        node for node in _c_constructor_nodes(function["fn"])
        if _c_constructor_target(node, function["fn"], by_key) is not None
    )


def _is_constructor_entry(fx, node) -> bool:
    entry = fx.entries().get((node.start_byte, node.end_byte))
    return entry is not None and entry.constructor and entry.constructed is not None


def _tainted_names(
    function: dict,
    seeds: set[str],
    before: int | None = None,
    numeric_validators: set[str] | None = None,
    fx=None,
    proven_safe: set[str] | None = None,
    path_sanitizers: bool = False,
    path_validators: set[tuple[str, int, int]] | None = None,
) -> set[str]:
    names = set(seeds)
    proofs = proven_safe if proven_safe is not None else set()
    events = [(item.start_byte, "assignment", item) for item in fx_steps(function["fn"], fx)]
    events.extend((item.start_byte, "call", item) for item in function["calls"])
    events.extend(
        (position, "numeric_guard", name)
        for position, name in _validated_numeric_guards(function, numeric_validators or set())
    )
    if path_sanitizers:
        events.extend(
            (position, "path_guard", name)
            for position, name in _validated_path_guards(function, path_validators or set())
        )
    for position, kind, item in sorted(events, key=lambda event: event[0]):
        if before is not None and position >= before:
            break
        if kind == "assignment":
            if fx_event(item, names, fx):
                continue
            if fx is not None and item.type == "init_declarator" and _is_constructor_entry(fx, item):
                continue  # `Box b(x)`: the constructor summary decides which fields carry x
            left = item.child_by_field_name("left") or item.child_by_field_name("declarator")
            right = item.child_by_field_name("right") or item.child_by_field_name("value")
            if left is not None and left.type == "structured_binding_declarator":
                continue
            ident = _decl_identifier(left)
            if ident is None or right is None:
                continue
            name = _text(function["source"], ident)
            if left.type != "identifier" and item.type == "assignment_expression":
                continue  # member, element and pointer stores are alias bindings
            flowing = fx.flows(right, names) if fx is not None else (
                _is_external_source(_text(function["source"], right)) or _contains_base(right, function["source"], names)
            )
            if path_sanitizers and right.type == "call_expression":
                if _c_cpp_is_path_sanitizer(right, function["source"]):
                    flowing = False
            safely_flowing = _contains_base(right, function["source"], proofs)
            if _is_compound(item, function["source"]):
                if flowing:
                    names.add(name)
                    proofs.discard(name)
            elif flowing:
                names.add(name)
                proofs.discard(name)
            elif safely_flowing:
                names.discard(name)
                proofs.add(name)
            else:
                names.discard(name)
                proofs.discard(name)
            continue
        if kind in {"numeric_guard", "path_guard"}:
            names.discard(item)
            proofs.add(item)
            continue
        builder = _call_name(item, function["source"])
        if is_sql_output_sanitizer("c_cpp", builder):
            args = _arguments(item)
            if len(args) >= 3 and (
                _is_external_source(_text(function["source"], args[2]))
                or _contains(args[2], function["source"], names)
                or _contains_base(args[2], function["source"], proofs)
            ):
                destination = _decl_identifier(args[1])
                if destination is not None:
                    destination_name = _text(function["source"], destination)
                    # Escaping produces a safe *value*, not safe SQL text. Keep
                    # it tainted until a format builder proves it is inserted
                    # inside a quoted SQL literal. Passing the escaped bytes as
                    # the complete query still lets an attacker supply SQL.
                    names.add(destination_name)
                    proofs.add(destination_name)
            continue
        if builder not in _SQL_STRING_BUILDERS:
            continue
        args = _arguments(item)
        if len(args) < 2:
            continue
        if builder in {"strcat", "strncat"}:
            value_args = args[1:]
        elif builder == "snprintf":
            value_args = args[3:]
        elif builder in {"sprintf", "vsprintf", "vsnprintf"}:
            value_args = args[2:]
        else:
            value_args = args[2:]
        destination = _decl_identifier(args[0])
        if destination is not None:
            destination_name = _text(function["source"], destination)
            escaped_values = [arg for arg in value_args if _contains_base(arg, function["source"], proofs)]
            format_index = 2 if builder == "snprintf" else 1
            quoted_sql_value = builder in {"sprintf", "snprintf"} and _sql_format_quotes_arguments(
                args[format_index] if len(args) > format_index else None,
                function["source"],
                function["node"],
                value_args,
                escaped_values,
            )
            if quoted_sql_value and escaped_values and all(
                _contains_base(arg, function["source"], proofs) for arg in value_args
            ):
                names.discard(destination_name)
                proofs.add(destination_name)
            elif any(_is_external_source(_text(function["source"], arg)) or _contains(arg, function["source"], names) for arg in value_args):
                names.add(destination_name)
                proofs.discard(destination_name)
            elif any(_contains_base(arg, function["source"], proofs) for arg in value_args):
                names.discard(destination_name)
                proofs.add(destination_name)
            elif builder in {"sprintf", "snprintf", "vsprintf", "vsnprintf"}:
                names.discard(destination_name)
                proofs.discard(destination_name)
    return names


def _sql_format_quotes_arguments(format_node, source: bytes, function_node, value_args: list, escaped_values: list) -> bool:
    """Prove each escaped value occupies a single-quoted %s SQL literal.

    C escaping alone does not make arbitrary SQL text safe. Resolve only a
    direct string literal or an immutable local initialized from one, then
    account for printf positional consumption and escaped percent signs.
    Unknown formats stay tainted.
    """
    if format_node is None or not escaped_values:
        return False
    format_text = _text(source, format_node)
    if format_node.type != "string_literal":
        name = _text(source, format_node)
        body = function_node.child_by_field_name("body")
        if body is None:
            return False
        body_text = _text(source, body)
        declaration = re.search(
            rf"\b(?:(?:const\s+char|char\s+const)\s*|char\s*)\*\s*{re.escape(name)}\s*=\s*(\"(?:\\.|[^\"\\])*\")\s*;",
            body_text,
        )
        if declaration is None:
            return False
        assignment_pattern = re.compile(rf"(?:\+\+|--)\s*{re.escape(name)}\b|\b{re.escape(name)}\s*(?:=(?!=)|\+\+|--)")
        assignments = list(assignment_pattern.finditer(body_text))
        if len(assignments) != 1 or not declaration.start() <= assignments[0].start() < declaration.end():
            return False
        format_text = declaration.group(1)
    if len(format_text) < 2 or format_text[0] != '"' or format_text[-1] != '"':
        return False
    fmt = format_text[1:-1]
    # Decode the only escapes relevant to SQL quote-boundary proof. An
    # escaped C quote is data in the SQL string, not a delimiter in the
    # source-level format pattern.
    tokens: list[tuple[int, int]] = []
    cursor = 0
    arg_index = 0
    while cursor < len(fmt):
        if fmt[cursor] != "%":
            cursor += 1
            continue
        if cursor + 1 < len(fmt) and fmt[cursor + 1] == "%":
            cursor += 2
            continue
        match = re.match(r"%[-+#0 ']*\d*(?:\.\d*)?(?:hh|ll|h|l|z|j|t|L)?([diuoxXfFeEgGaAcspn%])", fmt[cursor:])
        if match is None:
            return False
        specifier = match.group(1)
        end = cursor + match.end()
        if specifier != "%":
            tokens.append((arg_index, cursor))
            arg_index += 1
        cursor = end
    if arg_index != len(value_args):
        return False
    for value in escaped_values:
        try:
            index = next(i for i, candidate in enumerate(value_args) if candidate.id == value.id)
        except StopIteration:
            return False
        if index >= len(tokens):
            return False
        _, offset = tokens[index]
        if offset == 0 or offset + 2 >= len(fmt) or fmt[offset - 1] != "'" or fmt[offset + 2] != "'":
            return False
    return True


def proven_c_cpp_sql_sinks(repo_path: Path, only_paths: set[str] | None = None) -> set[tuple[str, int]]:
    """Return C/C++ SQL sinks whose local external input has an explicit proof.

    Only the same function is considered. The proof must be a validated digit
    guard with an exiting invalid branch or a modeled MySQL escaping call, and
    the proof must flow through assignments/builders to the SQL text argument.
    Unknown and cross-function flows are deliberately left untouched.
    """
    functions, _skipped = _functions(repo_path, only_paths)
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    validators: dict[tuple[str, str], set[tuple[str, int, int]]] = {}
    for (path, name), definitions in functions.items():
        if len(definitions) == 1 and _proven_digit_validator(definitions[0]):
            validators.setdefault((path, name.rsplit(".", 1)[-1]), set())
    for function in unique.values():
        body = function["node"].child_by_field_name("body")
        direct_guards = [
            statement.child_by_field_name("condition")
            for statement in (body.named_children if body is not None else ())
            if statement.type == "if_statement"
        ]
        for condition in direct_guards:
            if condition is None:
                continue
            for call in function["calls"]:
                if not condition.start_byte <= call.start_byte < condition.end_byte:
                    continue
                callee = _call_name(call, function["source"])
                if (function["path"], callee) not in validators:
                    continue
                fn_node = call.child_by_field_name("function")
                column = fn_node.start_point[1] if fn_node is not None else call.start_point[1]
                validators[(function["path"], callee)].add((callee, call.start_point[0] + 1, column))

    proven: set[tuple[str, int]] = set()
    for function in unique.values():
        seeds, source_line = _source_buffers(function)
        if not seeds:
            continue
        if source_line is None:
            # `argv` and `envp` enter at the function boundary rather than at
            # an input call, so use the function declaration as their source.
            source_line = function["line"]
        numeric = {
            (name, line, column)
            for (path, _callee), calls in validators.items()
            if path == function["path"]
            for name, line, column in calls
        } if _source_is_nul_terminated(function) else set()
        for sink in function["calls"]:
            argument_index = _SQL_SINK_ARGUMENTS.get(_call_name(sink, function["source"]))
            args = _arguments(sink)
            if argument_index is None or argument_index >= len(args) or source_line > sink.start_point[0] + 1:
                continue
            safe_names: set[str] = set()
            tainted = _tainted_names(
                function, set(seeds), sink.start_byte, numeric, proven_safe=safe_names,
            )
            argument = args[argument_index]
            if not _contains_base(argument, function["source"], tainted) and _contains_base(
                argument, function["source"], safe_names,
            ):
                proven.add((function["path"], sink.start_point[0] + 1))
                for builder_call in function["calls"]:
                    if builder_call.start_byte >= sink.start_byte:
                        continue
                    builder = _call_name(builder_call, function["source"])
                    if builder not in _SQL_STRING_BUILDERS:
                        continue
                    builder_args = _arguments(builder_call)
                    destination = _decl_identifier(builder_args[0]) if builder_args else None
                    if destination is None:
                        continue
                    destination_name = _text(function["source"], destination)
                    if not _contains_base(argument, function["source"], {destination_name}):
                        continue
                    input_index = 1 if builder in {"strcat", "strncat"} else 3 if builder == "snprintf" else 2
                    if input_index >= len(builder_args):
                        continue
                    prior_safe: set[str] = set()
                    prior_tainted = _tainted_names(
                        function, set(seeds), builder_call.start_byte, numeric,
                        proven_safe=prior_safe,
                    )
                    inputs = builder_args[input_index:]
                    format_index = 2 if builder == "snprintf" else 1
                    escaped_inputs = [value for value in inputs if _contains_base(value, function["source"], prior_safe)]
                    escaped_in_quoted_sql = builder in {"sprintf", "snprintf"} and _sql_format_quotes_arguments(
                        builder_args[format_index] if len(builder_args) > format_index else None,
                        function["source"], function["node"], inputs, escaped_inputs,
                    ) and bool(escaped_inputs) and all(
                        _contains_base(value, function["source"], prior_safe) for value in inputs
                    )
                    if escaped_in_quoted_sql or (
                        any(_contains_base(value, function["source"], prior_safe) for value in inputs)
                        and not any(_contains_base(value, function["source"], prior_tainted) for value in inputs)
                    ):
                        proven.add((function["path"], builder_call.start_point[0] + 1))
    return proven


def filter_proven_c_cpp_sql_findings(findings: list[dict], repo_path: Path) -> list[dict]:
    """Remove only C/C++ SQL hints at exact sinks or builders with local proof."""
    root = repo_path.resolve()
    candidate_paths: set[str] = set()
    for item in findings:
        rule_id = str(item.get("rule_id") or item.get("check_id") or "").rsplit(".", 1)[-1]
        raw_path = item.get("path")
        if rule_id not in _SQL_HINT_RULE_IDS or not isinstance(raw_path, str):
            continue
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            candidate_paths.add(candidate.resolve().relative_to(root).as_posix())
        except (OSError, ValueError):
            continue
    proven = proven_c_cpp_sql_sinks(repo_path, candidate_paths)
    retained = []
    for item in findings:
        rule_id = str(item.get("rule_id") or item.get("check_id") or "").rsplit(".", 1)[-1]
        raw_path = item.get("path")
        line = item.get("line")
        if isinstance(item.get("start"), dict):
            line = item["start"].get("line", line)
        if rule_id not in _SQL_HINT_RULE_IDS or not isinstance(raw_path, str) or not isinstance(line, int):
            retained.append(item)
            continue
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            relative = candidate.resolve().relative_to(root).as_posix()
        except (OSError, ValueError):
            retained.append(item)
            continue
        if (relative, line) not in proven:
            retained.append(item)
    return retained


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


def _sink_tainted(
    function: dict,
    call,
    tainted: set[str],
    bindings: list[dict] | None = None,
) -> tuple[bool, str | None]:
    name = _call_name(call, function["source"])
    args = _arguments(call)

    def tainted_count(count_index: int, destination_index: int) -> bool:
        if len(args) <= max(count_index, destination_index):
            return False
        count = args[count_index]
        return _contains(count, function["source"], tainted) and not _count_is_destination_sizeof(
            function, call, count, args[destination_index], bindings,
        )

    format_index = _FORMAT_SINK_ARGUMENTS.get(name)
    if format_index is not None and format_index < len(args) and _contains(args[format_index], function["source"], tainted):
        return True, "CWE-134"
    if name not in _BUFFER_SINKS:
        return False, None
    if name == "gets":
        return bool(args and _contains(args[0], function["source"], tainted)), "CWE-120"
    if name in {"snprintf", "vsnprintf"}:
        return tainted_count(1, 0), "CWE-120"
    if name == "read":
        function_node = call.child_by_field_name("function")
        qualified = re.sub(r"\s+", "", _text(function["source"], function_node))
        if qualified in {"std::cin.read", "std::wcin.read"}:
            return tainted_count(1, 0), "CWE-787"
        return tainted_count(2, 1), "CWE-787"
    if name in {"pread", "recv", "recvfrom"}:
        return tainted_count(2, 1), "CWE-787"
    if name in {"fgets", "bzero"}:
        return tainted_count(1, 0), "CWE-787"
    if name in {"memset"}:
        return tainted_count(2, 0), "CWE-787"
    if name == "fread":
        return any(tainted_count(index, 0) for index in (1, 2)), "CWE-787"
    if name in {"strcpy", "strncpy", "strcat", "strncat", "memcpy", "memmove", "bcopy"}:
        source_index = 0 if name == "bcopy" else 1
        source_tainted = len(args) > source_index and _contains(args[source_index], function["source"], tainted)
        count_tainted = name in {"strncpy", "strncat", "memcpy", "memmove", "bcopy"} and tainted_count(
            2, 1 if name == "bcopy" else 0,
        )
        return (source_tainted or count_tainted), "CWE-120"
    if name in {"sprintf", "vsprintf"}:
        if len(args) < 2:
            return False, None
        if _contains(args[1], function["source"], tainted):
            return True, "CWE-134"
        return any(_contains(arg, function["source"], tainted) for arg in args[2:]), "CWE-120"
    return False, None


def _known_safe_bounded_copy(function: dict, call, bindings: list[dict] | None = None) -> bool:
    """Prove a byte copy fits in a visible local character array.

    A tainted source is not by itself a destination overflow: memcpy, memmove,
    and strncpy are safe with respect to CWE-120 when their constant byte
    count, including any constant destination offset, fits the destination array.
    Unknown counts and pointer capacities deliberately remain candidates.
    """
    source = function["source"]
    name = _call_name(call, source)
    if name in {"memcpy", "memmove", "strncpy"}:
        destination_index, count_index = 0, 2
    elif name == "bcopy":
        destination_index, count_index = 1, 2
    else:
        return False
    args = _arguments(call)
    if len(args) <= max(destination_index, count_index):
        return False
    destination_text = _text(source, args[destination_index]).strip()
    offset = 0
    destination_name = destination_text
    offset_match = re.fullmatch(r"([A-Za-z_]\w*)\s*\+\s*(\d+)", destination_text)
    if offset_match is not None:
        destination_name = offset_match.group(1)
        offset = int(offset_match.group(2))
    elif re.fullmatch(r"[A-Za-z_]\w*", destination_text) is None:
        return False
    binding = _c_visible_binding(function, call, destination_name, bindings)
    if (
        binding is None or not binding.get("array")
        or binding.get("element_type", "").replace("const", "").strip() not in {"char", "signed char", "unsigned char"}
        or not isinstance(binding.get("capacity"), int)
    ):
        return False
    count_node = args[count_index]
    count = _constant_c_integer(_text(source, count_node))
    if count is None and offset == 0 and _count_is_destination_sizeof(
        function, call, count_node, args[destination_index], bindings,
    ):
        binding = _c_visible_binding(function, call, destination_name, bindings)
        count = binding.get("capacity") if binding is not None else None
    return count is not None and count >= 0 and offset + count <= binding["capacity"]


def _count_is_destination_sizeof(function: dict, call, count_node, destination_node, bindings: list[dict] | None = None) -> bool:
    """Recognize sizeof of the exact visible local character-array destination."""
    destination = _text(function["source"], destination_node).strip()
    if re.fullmatch(r"[A-Za-z_]\w*", destination) is None:
        return False
    count = re.sub(r"\s+", "", _text(function["source"], count_node))
    if count not in {f"sizeof({destination})", f"sizeof{destination}"}:
        return False
    binding = _c_visible_binding(function, call, destination, bindings)
    return bool(
        binding is not None and binding.get("array")
        and binding.get("element_type", "").replace("const", "").strip() in {"char", "signed char", "unsigned char"}
        and isinstance(binding.get("capacity"), int)
    )


def _scanf_conversions(format_text: str) -> list[tuple[int, str, int | None, bool]]:
    """Return (argument index, conversion, width, allocated) for scanf formats."""
    conversions = []
    next_argument = 0
    position = 0
    while position < len(format_text):
        if format_text[position] != "%":
            position += 1
            continue
        position += 1
        if position < len(format_text) and format_text[position] == "%":
            position += 1
            continue
        suppressed = position < len(format_text) and format_text[position] == "*"
        if suppressed:
            position += 1
        digits_start = position
        while position < len(format_text) and format_text[position].isdigit():
            position += 1
        digits = format_text[digits_start:position]
        positional_argument = None
        if digits and position < len(format_text) and format_text[position] == "$":
            positional_argument = int(digits) - 1
            position += 1
            width_start = position
            while position < len(format_text) and format_text[position].isdigit():
                position += 1
            width = int(format_text[width_start:position]) if position > width_start else None
        else:
            width = int(digits) if digits else None
        allocated = position < len(format_text) and format_text[position] == "m"
        if allocated:
            position += 1
        while position < len(format_text) and format_text[position] in "hljztL":
            position += 1
        if position >= len(format_text):
            break
        conversion = format_text[position]
        if conversion == "[":
            position += 1
            if position < len(format_text) and format_text[position] in "^]":
                position += 1
            while position < len(format_text) and format_text[position] != "]":
                position += 1
            if position < len(format_text):
                position += 1
        else:
            position += 1
        if not suppressed:
            conversions.append((positional_argument if positional_argument is not None else next_argument,
                                conversion, width, allocated))
            next_argument += 1
    return conversions


def _scanf_string_writes(format_text: str) -> list[tuple[int, int | None, bool]]:
    """Return (argument index, field width, terminates) for string reads."""
    writes = []
    for argument_index, conversion, width, allocated in _scanf_conversions(format_text):
        if conversion in {"s", "["} and not allocated:
            writes.append((argument_index, width, True))
        elif conversion == "c" and width is not None:
            writes.append((argument_index, width, False))
    return writes


def _scanf_output_argument_indexes(format_text: str) -> list[int]:
    """Return variadic argument indexes written by scanf-family conversions."""
    return [index for index, _conversion, _width, _allocated in _scanf_conversions(format_text)]

def _char_array_capacity(function: dict, expression: str) -> int | None:
    normalized = re.sub(r"\s+", "", expression)
    match = re.fullmatch(r"(?:&)?([A-Za-z_]\w*)(?:\[0\])?", normalized)
    if match is None:
        return None
    name = match.group(1)
    source_text = function["source"].decode("utf-8", errors="replace")
    declaration = re.search(
        rf"\bchar\b[^;{{}}]*?\b{re.escape(name)}\s*\[\s*(\d+)\s*\]",
        source_text,
    )
    return int(declaration.group(1)) if declaration is not None else None


_C_TYPE_SIZES = {"char": 1, "short": 2, "int": 4, "long": 8, "long long": 8, "float": 4, "double": 8}


def _eval_c_integer(expression: str, values: dict[str, int]) -> int | None:
    """Evaluate a small integer-only C expression without executing code."""
    normalized = re.sub(r"(?<=\d)[uUlL]+\b", "", expression.strip())
    try:
        root = ast.parse(normalized, mode="eval").body
    except SyntaxError:
        return None

    def visit(node) -> int | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, int):
            return node.value
        if isinstance(node, ast.Name):
            return values.get(node.id)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = visit(node.operand)
            if value is None:
                return None
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and isinstance(
            node.op,
            (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift),
        ):
            left, right = visit(node.left), visit(node.right)
            if left is None or right is None or (isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0):
                return None
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, (ast.Div, ast.FloorDiv)):
                return int(left / right)
            if isinstance(node.op, ast.BitAnd):
                return left & right
            if isinstance(node.op, ast.BitOr):
                return left | right
            if isinstance(node.op, ast.BitXor):
                return left ^ right
            if isinstance(node.op, ast.LShift):
                return left << right if 0 <= right < 128 else None
            if isinstance(node.op, ast.RShift):
                return left >> right if 0 <= right < 128 else None
            return left % right
        return None

    return visit(root)


def _c_array_info(function: dict, name: str, values: dict[str, int]) -> tuple[int, str] | None:
    source_text = function["source"].decode("utf-8", errors="replace")
    pattern = rf"\b(char|short|int|long\s+long|long|float|double)\s+[^;{{}}]*?\b{re.escape(name)}\s*\[\s*([^\]]*)\s*\]([^;]*);"
    declaration = re.search(pattern, source_text)
    if declaration is None:
        return None
    type_name = re.sub(r"\s+", " ", declaration.group(1)).strip()
    dimension = declaration.group(2).strip()
    if dimension:
        capacity = _eval_c_integer(dimension, values)
    elif type_name == "char":
        literals = re.findall(r'"(?:\\.|[^"\\])*"', declaration.group(3))
        try:
            capacity = sum(len(ast.literal_eval(literal)) for literal in literals) + 1
        except (SyntaxError, ValueError):
            capacity = None
    else:
        capacity = None
    return (capacity, type_name) if capacity is not None and capacity >= 0 else None


def _integer_return_max(function: dict, values: dict[str, int]) -> int | None:
    returns = []
    for node in _walk(function["node"]):
        if node.type != "return_statement":
            continue
        expression = next(iter(node.named_children), None)
        if expression is None:
            continue
        value = _eval_c_integer(_text(function["source"], expression), values)
        if value is None:
            return None
        returns.append(value)
    return max(returns) if returns else None


def _heap_array_capacity(function: dict, local_definitions: dict) -> int | None:
    """Infer a same-file returned heap-array count from its malloc/calloc."""
    returns = [
        next(iter(node.named_children), None)
        for node in _walk(function["node"])
        if node.type == "return_statement"
    ]
    returned_names = {
        _text(function["source"], node).strip()
        for node in returns
        if node is not None and node.type == "identifier"
    }
    if len(returned_names) != 1:
        return None
    returned_name = next(iter(returned_names))
    values: dict[str, int] = {}
    for macro, expression in re.findall(
        r"^\s*#\s*define\s+([A-Za-z_]\w*)\s+([^\n]+)",
        function["source"].decode("utf-8", errors="replace"),
        re.MULTILINE,
    ):
        value = _eval_c_integer(expression, values)
        if value is not None:
            values[macro] = value
    capacities = []
    for call in function["calls"]:
        call_name = _call_name(call, function["source"])
        args = _arguments(call)
        if call_name not in {"malloc", "calloc"} or not args:
            continue
        assigned = False
        for node in _walk(function["node"]):
            if node.type not in {"init_declarator", "assignment_expression"}:
                continue
            value = node.child_by_field_name("value") or node.child_by_field_name("right")
            left = node.child_by_field_name("declarator") or node.child_by_field_name("left")
            if value is None or left is None or not (value.start_byte <= call.start_byte < value.end_byte):
                continue
            if _text(function["source"], _decl_identifier(left) or left).strip() == returned_name:
                assigned = True
                break
        if not assigned:
            continue
        if call_name == "calloc":
            count = _eval_c_integer(_text(function["source"], args[0]), values)
            if count is not None:
                capacities.append(count)
            continue
        allocation = _text(function["source"], args[0]).strip()
        match = re.fullmatch(
            r"sizeof\s*\([^)]*\)\s*\*\s*(.+)|(.+)\s*\*\s*sizeof\s*\([^)]*\)",
            allocation,
        )
        if match is None:
            continue
        count_expression = match.group(1) or match.group(2)
        count = _eval_c_integer(count_expression, values)
        if count is not None:
            capacities.append(count)
    return min(capacities) if capacities else None


def _c_integer_values(
    function: dict,
    before: int,
    arrays: dict[str, tuple[int, str]],
    call_returns: dict[str, int] | None = None,
) -> dict[str, int]:
    source_text = function["source"].decode("utf-8", errors="replace")
    values: dict[str, int] = {}
    for name, expression in re.findall(r"^\s*#\s*define\s+([A-Za-z_]\w*)\s+([^\n]+)", source_text, re.MULTILINE):
        value = _eval_c_integer(expression, values)
        if value is not None:
            values[name] = value
    for item in sorted(
        (node for node in _walk(function["node"]) if node.type == "init_declarator" and node.start_byte < before),
        key=lambda node: node.start_byte,
    ):
        declarator = item.child_by_field_name("declarator")
        value_node = item.child_by_field_name("value")
        name_node = _decl_identifier(declarator)
        if name_node is None or value_node is None:
            continue
        name = _text(function["source"], name_node)
        value_text = _text(function["source"], value_node).strip()
        if value_node.type == "call_expression":
            returned = (call_returns or {}).get(_call_name(value_node, function["source"]))
            if returned is not None:
                values[name] = returned
                continue
        size_match = re.fullmatch(r"sizeof\s*\(\s*([A-Za-z_]\w*)\s*\)\s*/\s*sizeof\s*\(\s*([A-Za-z_]\w*)\s*\)", value_text)
        if size_match is not None:
            array = arrays.get(size_match.group(1))
            denominator = size_match.group(2)
            numerator_type_size = _C_TYPE_SIZES.get(array[1]) if array is not None else None
            denominator_size = _C_TYPE_SIZES.get(denominator)
            if array is not None and numerator_type_size is not None and denominator_size:
                values[name] = array[0] * numerator_type_size // denominator_size
                continue
        value = _eval_c_integer(value_text, values)
        if value is not None:
            values[name] = value
    return values


def _c_signed_integer_overflow_findings(function: dict) -> list[dict]:
    """Find arithmetic that provably exceeds a local signed integer type."""
    source = function["source"]
    findings: list[dict] = []
    seen: set[tuple[int, str]] = set()
    for expression in _walk(function["node"]):
        if expression.type != "binary_expression":
            continue
        left = expression.child_by_field_name("left")
        right = expression.child_by_field_name("right")
        if left is None or right is None:
            continue
        operator_node = expression.child_by_field_name("operator")
        operator = _text(source, operator_node) if operator_node is not None else source[left.end_byte:right.start_byte].decode("utf-8", errors="replace").strip()
        if operator not in {"+", "-", "*"}:
            continue

        declaration = expression.parent
        while declaration is not None and declaration.type not in {"declaration", "function_definition"}:
            declaration = declaration.parent
        if declaration is None or declaration.type != "declaration":
            continue
        type_node = declaration.child_by_field_name("type")
        type_text = _text(source, type_node) if type_node is not None else ""
        if "unsigned" in type_text or "size_t" in type_text or "float" in type_text or "double" in type_text:
            continue
        width = 64 if re.search(r"\blong\s+long\b|\bint64_t\b", type_text) else 32 if re.search(r"\bint\b|\bshort\b|int32_t", type_text) else None
        if width is None:
            continue
        values = _c_integer_values(function, expression.start_byte, {})
        left_value = _eval_c_integer(_text(source, left), values)
        right_value = _eval_c_integer(_text(source, right), values)
        if left_value is None or right_value is None:
            continue
        result = left_value + right_value if operator == "+" else left_value - right_value if operator == "-" else left_value * right_value
        minimum, maximum = -(1 << (width - 1)), (1 << (width - 1)) - 1
        if minimum <= result <= maximum:
            continue
        line = expression.start_point[0] + 1
        identity = (line, _text(source, expression))
        if identity in seen:
            continue
        seen.add(identity)
        findings.append({
            "tool": "aletheore_graph", "rule_id": "c-cpp-graph-signed-integer-overflow",
            "rule_name": "Signed C/C++ arithmetic exceeds the destination integer range",
            "severity": "warning", "type": "vulnerability", "category": "security",
            "cwe": ["CWE-190"], "confidence": "HIGH", "hint": False,
            "evidence_type": "constant_arithmetic_range_proof", "path": function["path"],
            "line": line,
            "message": f"Constant signed arithmetic evaluates to {result}, outside the {width}-bit signed integer range; use checked arithmetic or a wider type.",
            "proof": {"operator": operator, "left": left_value, "right": right_value, "result": result, "bits": width},
        })
    for call in _walk(function["node"]):
        if call.type != "call_expression" or _call_name(call, source) != "atoi":
            continue
        args = _arguments(call)
        if len(args) != 1:
            continue
        literal = re.fullmatch(r'\s*"([+-]?\d+)"\s*', _text(source, args[0]))
        if literal is None:
            continue
        value = int(literal.group(1), 10)
        if -(1 << 31) <= value <= (1 << 31) - 1:
            continue
        line = call.start_point[0] + 1
        findings.append({
            "tool": "aletheore_graph", "rule_id": "c-cpp-graph-signed-integer-overflow",
            "rule_name": "Signed C/C++ arithmetic exceeds the destination integer range",
            "severity": "warning", "type": "vulnerability", "category": "security",
            "cwe": ["CWE-190"], "confidence": "HIGH", "hint": False,
            "evidence_type": "constant_arithmetic_range_proof", "path": function["path"],
            "line": line,
            "message": f"atoi is given the constant {value}, outside the 32-bit signed integer range; use strtol and check errno and the full conversion.",
            "proof": {"operation": "atoi", "input": value, "bits": 32},
        })
    return findings


def _c_tainted_allocation_size_findings(function: dict, flow: Flow, model) -> list[dict]:
    """Surface untrusted multiplication used as a heap allocation size."""
    seeds, source_line = _source_buffers(function)
    if not seeds:
        return []
    fx = flow.effects(function["fn"], model)
    findings: list[dict] = []
    for call in function["calls"]:
        allocator = _call_name(call, function["source"])
        if allocator not in {"malloc", "realloc"}:
            continue
        names = _tainted_names(function, seeds, call.start_byte, fx=fx)
        if not names:
            continue
        args = _arguments(call)
        size_index = 0 if allocator == "malloc" else 1
        if len(args) <= size_index:
            continue
        multiplication = next(
            (
                node for node in _walk(args[size_index])
                if node.type == "binary_expression"
                and node.child_by_field_name("operator") is not None
                and _text(function["source"], node.child_by_field_name("operator")) == "*"
                and any(
                    _contains_base(operand, function["source"], names)
                    for operand in (node.child_by_field_name("left"), node.child_by_field_name("right"))
                    if operand is not None
                )
            ),
            None,
        )
        if multiplication is None:
            continue
        line = call.start_point[0] + 1
        findings.append({
            "tool": "aletheore_graph", "rule_id": "c-cpp-graph-untrusted-allocation-size-overflow",
            "rule_name": "External input controls a multiplied heap allocation size",
            "severity": "info", "type": "vulnerability", "category": "security",
            "cwe": ["CWE-190", "CWE-131"], "confidence": "MEDIUM", "hint": True,
            "evidence_type": "internal_graph_taint_candidate", "path": function["path"],
            "line": line,
            "message": f"External input reaches a multiplied {allocator} size; validate the count and use checked multiplication before allocating.",
            "flow_source": {"file": function["path"], "line": source_line or function["line"]},
            "proof": {"allocation": allocator, "size_expression": _text(function["source"], multiplication)},
        })
    return findings


def _c_loop_index_range(function: dict, access, index_name: str, values: dict[str, int]) -> tuple[int, int] | None:
    parent = access.parent
    while parent is not None and parent.type != "function_definition":
        if parent.type == "for_statement":
            initializer = parent.child_by_field_name("initializer")
            condition = parent.child_by_field_name("condition")
            update = parent.child_by_field_name("update")
            if initializer is not None and condition is not None and update is not None:
                init_match = re.fullmatch(
                    rf"\s*(?:int|long|short|size_t|unsigned\s+int|long\s+long(?:\s+int)?)?\s*{re.escape(index_name)}\s*=\s*(.+?)\s*;?\s*",
                    _text(function["source"], initializer),
                )
                condition_match = re.fullmatch(
                    rf"\s*{re.escape(index_name)}\s*(<=|<|>=|>)\s*(.+?)\s*",
                    _text(function["source"], condition),
                )
                if init_match is not None and condition_match is not None:
                    start = _eval_c_integer(init_match.group(1), values)
                    bound = _eval_c_integer(condition_match.group(2), values)
                    update_text = re.sub(r"\s+", "", _text(function["source"], update))
                    if start is None or bound is None:
                        pass
                    elif update_text in {f"{index_name}++", f"++{index_name}"}:
                        if condition_match.group(1) in {"<", "<="}:
                            end = bound - 1 if condition_match.group(1) == "<" else bound
                            return (start, end) if start <= end else None
                    elif update_text in {f"{index_name}--", f"--{index_name}"}:
                        if condition_match.group(1) in {">", ">="}:
                            end = bound + 1 if condition_match.group(1) == ">" else bound
                            return (end, start) if end <= start else None
        parent = parent.parent
    return None


def _c_out_of_bounds_read_findings(function: dict, local_definitions: dict) -> list[dict]:
    """Find constant or loop-bounded reads beyond known fixed C arrays."""
    findings = []
    deduplicated = set()
    source = function["source"]
    call_returns = {}
    for (file_path, helper_name), candidates in local_definitions.items():
        if file_path != function["path"] or len(candidates) != 1:
            continue
        maximum = _integer_return_max(candidates[0], {})
        if maximum is not None:
            call_returns[helper_name] = maximum
    heap_capacities = {}
    for node in _walk(function["node"]):
        if node.type not in {"init_declarator", "assignment_expression"}:
            continue
        value = node.child_by_field_name("value") or node.child_by_field_name("right")
        left = node.child_by_field_name("declarator") or node.child_by_field_name("left")
        if value is None or left is None or value.type != "call_expression":
            continue
        pointer_name = _decl_identifier(left)
        if pointer_name is None:
            continue
        callee_name = _call_name(value, source)
        candidates = local_definitions.get((function["path"], callee_name), ())
        if len(candidates) == 1:
            capacity = _heap_array_capacity(candidates[0], local_definitions)
            if capacity is not None:
                heap_capacities[_text(source, pointer_name)] = (capacity, "heap")
    for access in (node for node in _walk(function["node"]) if node.type == "subscript_expression"):
        if access.child_by_field_name("argument") is None:
            index_node = access.named_children[1] if len(access.named_children) > 1 else None
            array_node = access.named_children[0] if access.named_children else None
        else:
            index_node = access.child_by_field_name("argument")
            array_node = access.child_by_field_name("argument")
        if index_node is None or array_node is None:
            continue
        # C grammars expose the indexed base and index as the first two named children.
        if len(access.named_children) < 2:
            continue
        array_node, index_node = access.named_children[0], access.named_children[1]
        if array_node.type != "identifier":
            continue
        parent = access.parent
        if parent is not None and parent.type == "assignment_expression" and parent.child_by_field_name("left") == access:
            continue
        array_name = _text(source, array_node)
        base_values = _c_integer_values(function, access.start_byte, {}, call_returns)
        array_info = _c_array_info(function, array_name, base_values) or heap_capacities.get(array_name)
        if array_info is None:
            continue
        capacity, _type_name = array_info
        arrays = {array_name: array_info}
        values = _c_integer_values(function, access.start_byte, arrays, call_returns)
        index_text = _text(source, index_node).strip()
        offending_index = None
        if index_node.type == "identifier":
            bounds = _c_loop_index_range(function, access, index_text, values)
            if bounds is not None and (bounds[0] < 0 or bounds[1] >= capacity):
                offending_index = bounds[0] if bounds[0] < 0 else bounds[1]
            elif bounds is None:
                index = _eval_c_integer(index_text, values)
                if index is not None and (index < 0 or index >= capacity):
                    offending_index = index
        else:
            index = _eval_c_integer(index_text, values)
            if index is not None and (index < 0 or index >= capacity):
                offending_index = index
        if offending_index is None:
            continue
        identity = (access.start_point[0], array_name, index_text)
        if identity in deduplicated:
            continue
        deduplicated.add(identity)
        line = access.start_point[0] + 1
        findings.append({
            "tool": "aletheore_graph",
            "rule_id": "c-cpp-graph-out-of-bounds-read",
            "title": "Out-of-bounds array read",
            "message": f"Read from `{array_name}[{index_text}]` can exceed the known {capacity}-element array bounds (example index {offending_index}).",
            "path": function["path"],
            "line": line,
            "column": access.start_point[1] + 1,
            "severity": "warning",
            "confidence": "HIGH",
            "type": "vulnerability",
            "category": "security",
            "cwe": ["CWE-125"],
            "evidence_type": "internal_graph_memory_candidate",
            "proof": {
                "array_capacity": capacity,
                "example_index": offending_index,
                "expression": f"{array_name}[{index_text}]",
            },
        })
    return findings


def _unbounded_scan_write_findings(function: dict) -> list[dict]:
    """Find scanf-family string writes whose format can exceed char arrays."""
    layouts = {"scanf": 0, "fscanf": 1, "sscanf": 1}
    findings = []
    for call in function["calls"]:
        name = _call_name(call, function["source"])
        args = _arguments(call)
        if name == "gets" and args:
            capacity = _char_array_capacity(function, _text(function["source"], args[0]))
            if capacity is not None:
                findings.append(_unbounded_scan_finding(function, call, "gets", capacity, None))
            continue
        format_index = layouts.get(name)
        if format_index is None or format_index >= len(args):
            continue
        try:
            format_text = ast.literal_eval(_text(function["source"], args[format_index]))
        except (SyntaxError, ValueError):
            continue
        if not isinstance(format_text, str):
            continue
        for argument_index, width, terminates in _scanf_string_writes(format_text):
            output_index = format_index + 1 + argument_index
            if output_index >= len(args):
                break
            capacity = _char_array_capacity(function, _text(function["source"], args[output_index]))
            if capacity is None:
                continue
            if width is None or width + int(terminates) > capacity:
                findings.append(_unbounded_scan_finding(function, call, name, capacity, width))
                break
    return findings


def _unbounded_scan_finding(function: dict, call, api: str, capacity: int, width: int | None) -> dict:
    line = call.start_point[0] + 1
    width_description = "without a field width" if width is None else f"with width {width}"
    return {
        "rule_id": "c-cpp-graph-unbounded-input-buffer-write",
        "title": f"Unbounded {api} write into a fixed C buffer",
        "message": f"{api} writes a string into a {capacity}-byte buffer {width_description}; reserve space for the terminating NUL and apply a smaller field width.",
        "path": function["path"],
        "line": line,
        "severity": "warning",
        "confidence": "HIGH",
        "type": "vulnerability",
        "category": "security",
        "cwe": ["CWE-787"],
        "evidence_type": "unbounded_input_conversion",
        "request_input_flow": True,
    }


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
    if name in {"copy", "copy_file", "remove_all", "create_directory", "create_directories"}:
        qualified = _text(function["source"], call.child_by_field_name("function"))
        if not re.search(r"(?:^|::)std::filesystem::(?:copy|copy_file|remove_all|create_directory|create_directories)$", qualified):
            return False
    args = _arguments(call)
    paths = args[:2] if name in {"rename", "copy", "copy_file"} else args[:1]
    return any(_contains(arg, function["source"], tainted) for arg in paths)


def _path_sink_uses_zeroed_argv_value(function: dict, sink) -> bool:
    """Prove a fixed-root path uses argv[1] only after it was emptied."""
    if function["name"].rsplit(".", 1)[-1] != "main":
        return False
    source = function["source"]
    source_text = source.decode("utf-8", errors="replace")
    sink_args = _arguments(sink)
    sink_name = _call_name(sink, source)
    paths = sink_args[:2] if sink_name == "rename" else sink_args[:1]
    if not paths or paths[0].type != "identifier":
        return False
    destination = _text(source, paths[0]).strip()
    zero_assignments = [
        item for item in _walk(function["node"])
        if item.type == "assignment_expression"
        and (left := item.child_by_field_name("left")) is not None
        and re.sub(r"\s+", "", _text(source, left)) == "argv[1][0]"
        and (right := item.child_by_field_name("right")) is not None
        and _text(source, right).strip() in {"'\\0'", "0"}
        and item.start_byte < sink.start_byte
    ]
    for zero in zero_assignments:
        builders = [
            call for call in function["calls"]
            if zero.end_byte < call.start_byte < sink.start_byte
            and _call_name(call, source) == "snprintf"
            and len(_arguments(call)) >= 5
            and _text(source, _arguments(call)[0]).strip() == destination
        ]
        for builder in builders:
            args = _arguments(builder)
            try:
                format_value = ast.literal_eval(_text(source, args[2]))
            except (SyntaxError, ValueError):
                continue
            root_name = _text(source, args[3]).strip()
            if format_value != "%s/%s" or _text(source, args[4]).strip() != "argv[1]":
                continue
            root_declaration = re.search(
                rf"const\s+char\s+{re.escape(root_name)}\s*(?:\[[^]]*\])?\s*=\s*(\"[^\"\n]*\")\s*;",
                source_text,
            )
            if root_declaration is None:
                continue
            try:
                root_value = ast.literal_eval(root_declaration.group(1))
            except (SyntaxError, ValueError):
                continue
            if not isinstance(root_value, str) or not root_value:
                continue
            if any(
                zero.end_byte < item.start_byte < sink.start_byte
                and item.type in {"assignment_expression", "init_declarator"}
                and (
                    (left := item.child_by_field_name("left") or item.child_by_field_name("declarator")) is not None
                    and re.sub(r"\s+", "", _text(source, left)).startswith("argv[1]")
                    or (right := item.child_by_field_name("right") or item.child_by_field_name("value")) is not None
                    and "argv[1]" in _text(source, right)
                )
                for item in _walk(function["node"])
            ):
                continue
            if any(
                zero.end_byte < call.start_byte < sink.start_byte
                and call is not builder
                and any(re.sub(r"\s+", "", _text(source, arg)) == "argv[1]" for arg in _arguments(call))
                for call in function["calls"]
            ):
                continue
            if any(
                builder.end_byte < call.start_byte < sink.start_byte
                and any(re.sub(r"\s+", "", _text(source, arg)) == destination for arg in _arguments(call))
                for call in function["calls"]
            ):
                continue
            if not (
                _control_ancestors(zero).issubset(_control_ancestors(builder))
                and _control_ancestors(builder).issubset(_control_ancestors(sink))
                and all(
                    _if_branch_ancestors(zero).get(key) == _if_branch_ancestors(builder).get(key)
                    for key in _if_branch_ancestors(zero).keys() & _if_branch_ancestors(builder).keys()
                )
                and all(
                    _if_branch_ancestors(builder).get(key) == _if_branch_ancestors(sink).get(key)
                    for key in _if_branch_ancestors(builder).keys() & _if_branch_ancestors(sink).keys()
                )
            ):
                continue
            return True
    return False


def _sql_sink_tainted(function: dict, call, tainted: set[str]) -> bool:
    """Check only SQL-text arguments; separately bound values stay quiet."""
    index = _SQL_SINK_ARGUMENTS.get(_call_name(call, function["source"]))
    args = _arguments(call)
    return index is not None and index < len(args) and _contains(args[index], function["source"], tainted)

def _xml_entity_sink_tainted(function: dict, call, tainted: set[str]) -> bool:
    """Match tainted XML text parsed with libxml2 entity/DTD processing enabled."""
    name = _call_name(call, function["source"])
    layouts = {
        "xmlReadMemory": (0, 4),
        "xmlCtxtReadMemory": (1, 5),
        "xmlReadDoc": (0, 3),
        "xmlCtxtReadDoc": (1, 4),
    }
    layout = layouts.get(name)
    args = _arguments(call)
    if layout is None or max(layout) >= len(args):
        return False
    input_index, options_index = layout
    options = _text(function["source"], args[options_index])
    return (
        not re.search(r"\bXML_PARSE_NO_XXE\b", options)
        and any(re.search(rf"\b{option}\b", options) for option in _XML_ENTITY_OPTIONS)
        and _contains(args[input_index], function["source"], tainted)
    )


def _log_sink_tainted(function: dict, call, tainted: set[str]) -> bool:
    """Match tainted message data at C logging APIs, not arbitrary output calls."""
    name = _call_name(call, function["source"])
    args = _arguments(call)
    if name in {"syslog", "vsyslog"}:
        # syslog(priority, format, ...); the format itself is handled as CWE-134.
        return name == "syslog" and len(args) > 2 and any(
            _contains(arg, function["source"], tainted)
            and not _c_cpp_header_log_sanitized(arg, function["source"], tainted, function, call.start_byte)
            for arg in args[2:]
        )
    if name in {"fprintf", "vfprintf"}:
        if len(args) < 3 or _text(function["source"], args[0]).strip() not in {"stderr", "::stderr"}:
            return False
        # fprintf(stderr, format, ...); a tainted format is CWE-134, while
        # tainted substitutions can inject line breaks into the log record.
        return name == "fprintf" and any(
            _contains(arg, function["source"], tainted)
            and not _c_cpp_header_log_sanitized(arg, function["source"], tainted, function, call.start_byte)
            for arg in args[2:]
        )
    return name == "fputs" and len(args) >= 2 and _text(
        function["source"], args[1]
    ).strip() in {"stderr", "::stderr"} and _contains(args[0], function["source"], tainted) and not _c_cpp_header_log_sanitized(
        args[0], function["source"], tainted, function, call.start_byte,
    )


def _sensitive_log_sink_tainted(function: dict, call, tainted: set[str]) -> bool:
    """Match visibly sensitive values sent to the same C logging APIs as log-flow analysis."""
    name = _call_name(call, function["source"])
    args = _arguments(call)
    if name in {"syslog", "vsyslog"}:
        values = args[2:]
    elif name in {"fprintf", "vfprintf"}:
        if len(args) < 3 or _text(function["source"], args[0]).strip() not in {"stderr", "::stderr"}:
            return False
        values = args[2:]
    elif name == "fputs" and len(args) >= 2 and _text(function["source"], args[1]).strip() in {"stderr", "::stderr"}:
        values = args[:1]
    else:
        return False
    return any(
        (_c_sensitive_source(value, function["source"]) or _contains(value, function["source"], tainted))
        and not _c_cpp_header_log_sanitized(value, function["source"], tainted, function, call.start_byte)
        for value in values
    )


def _c_cpp_header_log_sanitized(
    node, source: bytes, tainted: set[str], function: dict | None = None, before_byte: int | None = None,
) -> bool:
    """Prove direct C++ regex removal, a C truncation, or one resolved safe wrapper."""
    if is_header_log_sanitizer("c_cpp", "std::regex_replace"):
        for call in _walk(node):
            if call.type != "call_expression":
                continue
            called = re.sub(r"\s+", "", _text(source, call.child_by_field_name("function")))
            args = _arguments(call)
            if called != "std::regex_replace" or len(args) != 3 or not _contains(args[0], source, tainted):
                continue
            tainted_identifiers = [
                item for item in _walk(node)
                if item.type in {"identifier", "field_identifier"} and _text(source, item) in tainted
            ]
            if any(
                item.start_byte < args[0].start_byte or item.end_byte > args[0].end_byte
                for item in tainted_identifiers
            ):
                continue
            regex_call = args[1]
            regex_name = re.sub(r"\s+", "", _text(source, regex_call.child_by_field_name("function"))) if regex_call.type == "call_expression" else ""
            regex_args = _arguments(regex_call) if regex_call.type == "call_expression" else []
            if regex_name != "std::regex" or len(regex_args) != 1:
                continue
            try:
                pattern = ast.literal_eval(_text(source, regex_args[0]))
                replacement = ast.literal_eval(_text(source, args[2]))
            except (RecursionError, SyntaxError, ValueError):
                continue
            if not isinstance(pattern, str) or not isinstance(replacement, str):
                continue
            normalized = pattern.replace(r"\r", "\r").replace(r"\n", "\n")
            normalized = normalized.replace("\\r", "\r").replace("\\n", "\n")
            if normalized not in {"[\r\n]", "[\r\n]+"}:
                continue
            if any(char in replacement for char in ("\r", "\n")) or r"\r" in replacement or r"\n" in replacement:
                continue
            return True
    if function is None or before_byte is None:
        return False
    if _c_cpp_sanitizer_wrapper_proven(node, source, tainted, function):
        return True
    names = {
        _text(source, item) for item in _walk(node)
        if item.type == "identifier" and _text(source, item) in tainted
    }
    return bool(names) and all(
        _c_cpp_strcspn_crlf_truncation_proven(function, name, source, before_byte)
        for name in names
    )


def _c_cpp_sanitizer_wrapper_proven(node, source: bytes, tainted: set[str], function: dict) -> bool:
    """Follow a resolved single-argument helper only when its sole return is sanitized."""
    resolved = function.get("_resolved_callees")
    if not isinstance(resolved, dict):
        return False
    for call in _walk(node):
        if call.type != "call_expression":
            continue
        target = resolved.get(call.start_byte)
        args = _arguments(call)
        if not isinstance(target, dict) or len(args) != 1 or len(target.get("parameters", ())) != 1:
            continue
        if not _contains(args[0], source, tainted):
            continue
        body = target["node"].child_by_field_name("body")
        if body is None:
            continue
        returns = [item for item in _walk(body) if item.type == "return_statement"]
        if len(returns) != 1:
            continue
        return_node = returns[0]
        return_value = return_node.child_by_field_name("value")
        if return_value is None:
            return_value = next(iter(return_node.named_children), None)
        if return_value is None:
            continue
        parameter = target["parameters"][0]
        if _c_cpp_header_log_sanitized(
            return_value, target["source"], {parameter}, target, return_node.start_byte,
        ):
            return True
    return False


def _c_cpp_strcspn_crlf_truncation_proven(
    function: dict, name: str, source: bytes, before_byte: int,
) -> bool:
    """Prove an unconditional latest write truncates a C string at its first CR or LF."""
    if not is_header_log_sanitizer("c_cpp", "strcspn"):
        return False
    writes = []
    for assignment in function["assignments"]:
        if assignment.start_byte >= before_byte:
            continue
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("declarator")
        if _text(source, _decl_identifier(left)).strip() != name:
            continue
        writes.append(assignment)
    if not writes:
        return False
    latest = max(writes, key=lambda item: item.start_byte)
    if latest.type != "assignment_expression" or _text(source, latest.child_by_field_name("operator")) != "=":
        return False
    body = function["node"].child_by_field_name("body")
    if latest.parent is None or latest.parent.type != "expression_statement" or latest.parent.parent != body:
        return False
    left = latest.child_by_field_name("left")
    right = latest.child_by_field_name("right")
    if left is None or right is None or left.type != "subscript_expression":
        return False
    base = left.child_by_field_name("argument")
    index = left.child_by_field_name("index")
    if base is None or index is None or _text(source, base).strip() != name:
        return False
    try:
        terminal = ast.literal_eval(_text(source, right))
    except (RecursionError, SyntaxError, ValueError):
        return False
    if terminal not in {"\0", 0}:
        return False
    for call in _walk(index):
        if call.type != "call_expression" or _call_name(call, source) != "strcspn":
            continue
        args = _arguments(call)
        if len(args) != 2 or _text(source, args[0]).strip() != name:
            continue
        try:
            rejected = ast.literal_eval(_text(source, args[1]))
        except (RecursionError, SyntaxError, ValueError):
            continue
        if isinstance(rejected, str) and "\r" in rejected and "\n" in rejected:
            return True
    return False


def _pointer_swap_summary(function: dict) -> tuple[str, str] | None:
    """Return the two output parameters for a proven, straight-line pointer swap."""
    source = function["source"]
    fn_decl = _function_declarator(function["node"])
    params = fn_decl.child_by_field_name("parameters") if fn_decl is not None else None
    pointer_to_pointer = []
    for param in params.named_children if params is not None else ():
        if param.type != "parameter_declaration" or "**" not in _text(source, param):
            continue
        ident = _decl_identifier(param.child_by_field_name("declarator"))
        if ident is not None:
            pointer_to_pointer.append(_text(source, ident))
    if len(pointer_to_pointer) != 2:
        return None
    left, right = pointer_to_pointer
    body = function["node"].child_by_field_name("body")
    text = _text(source, body) if body is not None else ""
    # Deliberately accept only the canonical temp-based swap. Other helpers remain unknown.
    pattern = (
        rf"\b(?:char|void|int|unsigned|long|struct\s+\w+)\s*\*\s*\w+\s*=\s*\*\s*{re.escape(left)}\s*;"
        rf"\s*\*\s*{re.escape(left)}\s*=\s*\*\s*{re.escape(right)}\s*;"
        rf"\s*\*\s*{re.escape(right)}\s*=\s*\w+\s*;"
    )
    return (left, right) if re.fullmatch(rf"\{{\s*{pattern}\s*\}}", text, re.S) else None


def _addressed_identifier(node, source: bytes) -> str | None:
    text = _text(source, node).strip()
    match = re.fullmatch(r"&\s*([A-Za-z_]\w*)", text)
    return match.group(1) if match else None


def _pointer_parameter_reassigned_before(function: dict, parameter: str, byte_position: int) -> bool:
    for assignment in function["assignments"]:
        if assignment.start_byte >= byte_position:
            continue
        if assignment.type == "assignment_expression":
            target = assignment.child_by_field_name("left")
        elif assignment.type == "update_expression":
            target = assignment.child_by_field_name("argument")
            if target is None and assignment.named_children:
                target = assignment.named_children[0]
        else:
            continue
        if target is not None and target.type == "identifier" and _text(function["source"], target) == parameter:
            return True
    return False


def _unconditional_top_level_calls(function: dict) -> tuple:
    """Calls that execute as direct statements on every normally returning path.

    Calls nested in branches, boolean/conditional expressions, returns, or
    other expressions are not unconditional effects. Stop at a terminal
    top-level statement so dead code after an unconditional exit cannot
    contribute a summary.
    """
    body = function["node"].child_by_field_name("body")
    if body is None:
        return ()
    calls = []
    terminal = {"return_statement", "co_return_statement", "goto_statement"}
    nested_scopes = {
        "function_definition", "lambda_expression", "lambda", "class_specifier", "struct_specifier",
    }
    for statement in body.named_children:
        if statement.type == "expression_statement":
            expressions = statement.named_children
            expression = expressions[0] if len(expressions) == 1 else None
            while expression is not None and expression.type == "parenthesized_expression":
                children = expression.named_children
                expression = children[0] if len(children) == 1 else None
            if expression is not None and expression.type == "call_expression":
                calls.append(expression)
        pending = [statement]
        has_terminal = False
        while pending:
            item = pending.pop()
            if item is not statement and item.type in nested_scopes:
                continue
            if item.type in terminal:
                has_terminal = True
                break
            pending.extend(item.named_children)
        if has_terminal:
            break
    return tuple(calls)


_FreeParameterSummary = tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]]


def _direct_free_parameter_summary(
    function: dict,
    resolved_callees_by_call: dict[int, dict] | None = None,
    known_summaries: dict[tuple[str, str], _FreeParameterSummary] | None = None,
) -> _FreeParameterSummary:
    """Summarize formal raw pointers or unique_ptr references released by a helper.

    Direct frees and unique_ptr resets must be unconditional top-level
    statements. Helper summaries compose only through a direct formal-parameter
    argument. Branches, aliases, unknown calls, and reassigned formals remain
    unresolved.
    """
    parameters = _function_parameters(function["node"], function["source"])
    body = function["node"].child_by_field_name("body")
    if body is None:
        return (), (), ()
    events: list[tuple[int, str, int]] = []
    unconditional_calls = _unconditional_top_level_calls(function)
    unconditional_call_ids = {call.id for call in unconditional_calls}
    for call in unconditional_calls:
        if _call_name(call, function["source"]) not in {"free", "cfree"}:
            continue
        args = _arguments(call)
        pointer = _decl_identifier(args[0]) if args else None
        if pointer is None or _text(function["source"], pointer) not in parameters:
            continue
        index = parameters.index(_text(function["source"], pointer))
        events.append((call.end_byte, "free", index))
    for call in unconditional_calls:
        name, receiver = _c_call_parts(call, function["source"])
        pointer = _decl_identifier(receiver) if receiver is not None else None
        args = _arguments(call)
        if name == "reset" and pointer is not None:
            parameter_name = _text(function["source"], pointer)
            if parameter_name in _unique_ptr_reference_names(function) and parameter_name in parameters:
                null_reset = not args or (
                    len(args) == 1 and _text(function["source"], args[0]).strip() in {"nullptr", "NULL", "0"}
                )
                fresh_reset = len(args) == 1 and args[0].type == "new_expression"
                if null_reset or fresh_reset:
                    index = parameters.index(parameter_name)
                    events.append((call.end_byte, "free", index))
                    if fresh_reset:
                        events.append((call.end_byte, "replace", index))
    for call in function["calls"]:
        if call.id not in unconditional_call_ids:
            continue
        target = (resolved_callees_by_call or {}).get(call.start_byte)
        summary = (known_summaries or {}).get((target["path"], target["name"])) if target else None
        if summary is None:
            continue
        args = _arguments(call)
        child_freed, child_used_before_free, child_replaced = summary
        for child_index in child_used_before_free:
            if child_index < len(args) and args[child_index].type == "identifier":
                name = _text(function["source"], args[child_index])
                if name in parameters:
                    events.append((call.start_byte, "use", parameters.index(name)))
        for child_index in child_freed:
            if child_index < len(args) and args[child_index].type == "identifier":
                name = _text(function["source"], args[child_index])
                if name in parameters:
                    index = parameters.index(name)
                    events.append((call.end_byte, "free", index))
                    if child_index in child_replaced:
                        events.append((call.end_byte, "replace", index))
    for node in _walk(body):
        if node.type not in {"pointer_expression", "subscript_expression", "field_expression"}:
            continue
        text = _text(function["source"], node)
        dereferences = (
            node.type == "pointer_expression" and not text.lstrip().startswith("&")
        ) or node.type == "subscript_expression" or "->" in text
        if not dereferences:
            continue
        identifiers = {_text(function["source"], item) for item in _walk(node) if item.type == "identifier"}
        for index, parameter in enumerate(parameters):
            if parameter in identifiers:
                events.append((node.start_byte, "use", index))
    freed: list[int] = []
    used_before_free: list[int] = []
    replaced: list[int] = []
    for index, parameter in enumerate(parameters):
        frees = [position for position, kind, event_index in events if kind == "free" and event_index == index]
        if not frees:
            continue
        first_free = min(frees)
        if _pointer_parameter_reassigned_before(function, parameter, first_free):
            continue
        freed.append(index)
        if any(position < first_free and kind == "use" and event_index == index for position, kind, event_index in events):
            used_before_free.append(index)
        final_event = max(
            ((position, kind) for position, kind, event_index in events
             if kind in {"free", "replace"} and event_index == index),
            default=(first_free, "free"),
        )
        if final_event[1] == "replace":
            replaced.append(index)
    return tuple(freed), tuple(used_before_free), tuple(replaced)


def _unique_ptr_names(function: dict) -> set[str]:
    """Find parameters and locals explicitly declared as ``std::unique_ptr``."""
    source = function["source"]
    fn_decl = _function_declarator(function["node"])
    params = fn_decl.child_by_field_name("parameters") if fn_decl is not None else None
    body = function["node"].child_by_field_name("body")
    nodes = [*(params.named_children if params is not None else ())]
    nodes.extend(
        node for node in (_walk_c_scope(body) if body is not None else ())
        if node.type in {"parameter_declaration", "declaration"}
    )
    names = set()
    for node in nodes:
        kind = node.child_by_field_name("type")
        if kind is None or not re.search(r"\bstd\s*::\s*unique_ptr\s*<", _text(source, kind)):
            continue
        for declarator in node.children_by_field_name("declarator"):
            if declarator.type == "init_declarator":
                declarator = declarator.child_by_field_name("declarator")
            name = _decl_identifier(declarator)
            if name is not None:
                names.add(_text(source, name))
    return names


def _unique_ptr_reference_names(function: dict) -> set[str]:
    """Find formal unique_ptr references whose pointee can be reset by a callee."""
    source = function["source"]
    fn_decl = _function_declarator(function["node"])
    params = fn_decl.child_by_field_name("parameters") if fn_decl is not None else None
    names = set()
    for parameter in params.named_children if params is not None else ():
        kind = parameter.child_by_field_name("type")
        if kind is None or "&" not in _text(source, parameter):
            continue
        if not re.search(r"\bstd\s*::\s*unique_ptr\s*<", _text(source, kind)):
            continue
        declarator = parameter.child_by_field_name("declarator")
        name = _decl_identifier(declarator)
        if name is not None:
            names.add(_text(source, name))
    return names


def _use_after_free_candidate(
    function: dict,
    local_definitions_by_name: dict | None = None,
    resolved_callees_by_call: dict[int, dict] | None = None,
    free_summaries: dict[tuple[str, str], _FreeParameterSummary] | None = None,
) -> dict | None:
    body = function["node"].child_by_field_name("body")
    if body is None:
        return None
    events = []
    unique_ptr_names = _unique_ptr_names(function)
    exiting_scopes: dict[tuple[int, str], tuple[object, tuple[dict, dict]]] = {}
    for scope_id, statement in enumerate(_walk(body)):
        if statement.type != "if_statement":
            continue
        for branch_name in ("consequence", "alternative"):
            branch = statement.child_by_field_name(branch_name)
            if branch is not None and branch.type == "else_clause":
                branch = next((item for item in branch.named_children if item.type == "compound_statement"), None)
            if branch is None or branch.type != "compound_statement":
                continue
            statements = [item for item in branch.named_children if item.type != "comment"]
            if statements and statements[-1].type == "return_statement":
                # A path that frees during cleanup cannot reach code after this block.
                # Restore the pre-branch state at the join, while still checking uses
                # that occur inside the cleanup block itself.
                scope_key = (scope_id, branch_name)
                exiting_scopes[scope_key] = (branch, ({}, {}))
                events.append((branch.start_byte, "scope_enter", scope_key, None))
                events.append((branch.end_byte, "scope_exit", scope_key, None))
    for call in function["calls"]:
        name = _call_name(call, function["source"])
        args = _arguments(call)
        reset_name, reset_receiver = _c_call_parts(call, function["source"])
        if reset_name == "reset" and reset_receiver is not None:
            receiver = _decl_identifier(reset_receiver)
            receiver_name = _text(function["source"], receiver) if receiver is not None else None
            if receiver_name in unique_ptr_names:
                null_reset = not args or (
                    len(args) == 1 and _text(function["source"], args[0]).strip() in {"nullptr", "NULL", "0"}
                )
                fresh_reset = len(args) == 1 and args[0].type == "new_expression"
                if null_reset or fresh_reset:
                    events.append((call.end_byte, "free", receiver_name, call))
                    if fresh_reset:
                        # `reset(new T(...))` frees the old pointee and installs
                        # a distinct live one. Raw `.get()` aliases retain the
                        # old identity; direct owner uses see the new identity.
                        events.append((call.end_byte, "assign", receiver_name, call))
        target = (resolved_callees_by_call or {}).get(call.start_byte)
        if target is None:
            definitions = (local_definitions_by_name or {}).get((function["path"], name), ())
            target = definitions[0] if len(definitions) == 1 else None
        summary = (free_summaries or {}).get((target["path"], target["name"])) if target else None
        if summary is None:
            macro = re.search(
                rf"#\s*define\s+{re.escape(name)}\s*\(\s*([A-Za-z_]\w*)\s*\)\s*([A-Za-z_]\w*)\s*\(\s*\1\s*\)",
                function["source"].decode("utf-8", errors="replace"),
            )
            if macro is not None:
                helper = macro.group(2)
                helper_definitions = (local_definitions_by_name or {}).get((function["path"], helper), ())
                if len(helper_definitions) == 1:
                    target = helper_definitions[0]
                    summary = (free_summaries or {}).get((target["path"], target["name"]))
        if summary is not None:
            freed_parameters, used_parameters, replaced_parameters = summary
            for index in used_parameters:
                if index < len(args):
                    pointer = _decl_identifier(args[index])
                    if pointer is not None:
                        events.append((call.start_byte, "use", _text(function["source"], pointer), call))
            for index in freed_parameters:
                if index < len(args):
                    pointer = _decl_identifier(args[index])
                    if pointer is not None:
                        pointer_name = _text(function["source"], pointer)
                        events.append((call.end_byte, "free", pointer_name, call))
                        if index in replaced_parameters:
                            events.append((call.end_byte, "assign", pointer_name, call))
        if name in {"free", "cfree"} and args:
            pointer = _decl_identifier(args[0])
            if pointer is not None:
                events.append((call.start_byte, "free", _text(function["source"], pointer), call))
            continue
        definitions = (local_definitions_by_name or {}).get((function["path"], name), ())
        if len(definitions) == 1:
            summary = _pointer_swap_summary(definitions[0])
            if summary is not None and len(args) >= 2:
                first = _addressed_identifier(args[0], function["source"])
                second = _addressed_identifier(args[1], function["source"])
                if first is not None and second is not None:
                    events.append((call.start_byte, "swap", first, (second, call)))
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
        elif name in {"read", "pread", "readv", "recv", "recvfrom", "recvmsg", "fgets", "fread"}:
            index = 1 if name in {"read", "pread", "readv", "recv", "recvfrom", "recvmsg"} else 0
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
            is_deref = (
                (node.type == "pointer_expression" and not text.lstrip().startswith("&"))
                or node.type == "subscript_expression" or "->" in text
            )
            if is_deref:
                identifiers = [item for item in _walk(node) if item.type == "identifier"]
                if identifiers:
                    events.append((node.start_byte, "use", _text(function["source"], identifiers[0]), node))
    for assignment in function["assignments"]:
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("declarator")
        if assignment.type == "assignment_expression" and left is not None and left.type != "identifier":
            continue
        identifier = _decl_identifier(left)
        if identifier is not None:
            target_name = _text(function["source"], identifier)
            events.append((assignment.start_byte, "assign", target_name, assignment))
            right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
            if right is not None and right.type == "identifier":
                events.append((assignment.start_byte, "alias", target_name, _text(function["source"], right)))
            elif right is not None and right.type == "call_expression" and _call_name(right, function["source"]) == "get":
                _method, receiver = _c_call_parts(right, function["source"])
                owner = _decl_identifier(receiver) if receiver is not None else None
                if owner is not None and _text(function["source"], owner) in unique_ptr_names:
                    events.append((assignment.start_byte, "alias", target_name, _text(function["source"], owner)))
    freed: dict[tuple[str, int], tuple[int, object]] = {}
    aliases: dict[str, tuple[str, int]] = {}
    generation = 0
    for position, kind, name, node in sorted(events, key=lambda item: item[0]):
        if kind == "free":
            identity = aliases.setdefault(name, (name, 0))
            if identity in freed:
                first_free_line, _first_free_node = freed[identity]
                return {
                    "tool": "aletheore_graph",
                    "rule_id": "c-cpp-graph-double-free",
                    "rule_name": "A C/C++ allocation may be released more than once",
                    "severity": "info",
                    "type": "vulnerability",
                    "category": "security",
                    "cwe": ["CWE-415"],
                    "confidence": "MEDIUM",
                    "hint": True,
                    "evidence_type": "internal_graph_memory_candidate",
                    "request_input_flow": False,
                    "path": function["path"],
                    "line": node.start_point[0] + 1,
                    "message": f"Pointer `{name}` may be freed again after its allocation was released on line {first_free_line}.",
                    "flow_source": {"file": function["path"], "line": first_free_line},
                    "flow_hops": [],
                }
            freed[identity] = (node.start_point[0] + 1, node)
        elif kind == "assign":
            generation += 1
            aliases[name] = (name, generation)
        elif kind == "alias":
            aliases[name] = aliases.setdefault(node, (node, 0))
        elif kind == "swap":
            other, _call = node
            left_state, right_state = aliases.setdefault(name, (name, 0)), aliases.setdefault(other, (other, 0))
            aliases[name], aliases[other] = right_state, left_state
        elif kind == "scope_enter":
            scope_key = name
            exiting_scopes[scope_key] = (exiting_scopes[scope_key][0], (dict(freed), dict(aliases)))
        elif kind == "scope_exit":
            scope_key = name
            freed, aliases = exiting_scopes[scope_key][1]
        else:
            identity = aliases.setdefault(name, (name, 0))
            if identity not in freed:
                continue
            free_line, _free_node = freed[identity]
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


# -- return-value and alias flow adapter ---------------------------------------

_C_SCOPE_BOUNDARIES = {"function_definition", "lambda_expression", "class_specifier", "struct_specifier"}
_C_MUTATORS = frozenset({
    "push_back", "push_front", "append", "insert", "emplace_back", "emplace", "emplace_front", "assign", "push",
    "replace", "add", "put", "write", "concat",
})
# (destination argument index, first value argument index) for functions that copy into a buffer
_C_COPY_CALLS = {
    "strcpy": (0, 1), "strncpy": (0, 1), "stpcpy": (0, 1), "strcat": (0, 1), "strncat": (0, 1),
    "memcpy": (0, 1), "memmove": (0, 1), "wcscpy": (0, 1), "wcsncpy": (0, 1), "bcopy": (1, 0),
    "sprintf": (0, 1), "snprintf": (0, 2), "vsprintf": (0, 1), "vsnprintf": (0, 2),
    "strlcpy": (0, 1), "strlcat": (0, 1),
}
_c_path = make_path_of({"field_expression"}, {"identifier", "this"})
_c_base = make_base_of(
    {"identifier", "this"},
    {"field_expression": "argument", "subscript_expression": "argument", "pointer_expression": "argument",
     "parenthesized_expression": None, "cast_expression": "value", "call_expression": None,
     "qualified_identifier": None, "unary_expression": "argument", "binary_expression": "left"},
    path_of=_c_path,
)


def _walk_c_scope(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current is not node and current.type in _C_SCOPE_BOUNDARIES:
            continue
        stack.extend(reversed(current.named_children))


_C_LEXICAL_SCOPES = {
    "compound_statement", "for_statement", "for_range_loop", "range_based_for_statement",
    "if_statement", "switch_statement", "catch_clause",
}


def _c_scope_bindings(function: dict) -> list[dict]:
    """Collect function-local bindings and fixed-array sizes with lexical scope."""
    body = function["node"].child_by_field_name("body")
    if body is None:
        return []
    bindings = [
        {"name": name, "scope_id": body.id, "start": body.start_byte, "array": False}
        for name in function["parameters"]
    ]
    for declaration in _walk_c_scope(body):
        if declaration.type != "declaration":
            continue
        type_node = declaration.child_by_field_name("type")
        if type_node is None:
            continue
        scope = declaration.parent
        while scope is not None and scope.type not in _C_LEXICAL_SCOPES:
            scope = scope.parent
        if scope is None:
            scope = body
        for item in declaration.named_children:
            if item.id == type_node.id:
                continue
            declarator = item.child_by_field_name("declarator") if item.type == "init_declarator" else item
            array = next((child for child in _walk(declarator) if child.type == "array_declarator"), None)
            named_declarator = array.child_by_field_name("declarator") if array is not None else declarator
            ident = _decl_identifier(named_declarator)
            if ident is None:
                continue
            size = array.child_by_field_name("size") if array is not None else None
            capacity = _constant_c_integer(_text(function["source"], size)) if size is not None else None
            bindings.append({
                "name": _text(function["source"], ident),
                "scope_id": scope.id,
                "start": declarator.start_byte,
                "array": array is not None,
                "capacity": capacity if capacity and capacity > 0 else None,
                "element_type": _text(function["source"], type_node).strip(),
            })
    return bindings


def _c_visible_binding(function: dict, call, name: str, bindings: list[dict] | None = None) -> dict | None:
    """Resolve a simple local identifier to its nearest visible lexical binding."""
    bindings = _c_scope_bindings(function) if bindings is None else bindings
    scopes = []
    current = call
    while current is not None:
        if current.type in _C_LEXICAL_SCOPES:
            scopes.append(current.id)
        current = current.parent
    for scope_id in scopes:
        matches = [
            binding for binding in bindings
            if binding["name"] == name and binding["scope_id"] == scope_id and binding["start"] <= call.start_byte
        ]
        if matches:
            nearest = max(item["start"] for item in matches)
            latest = [item for item in matches if item["start"] == nearest]
            return latest[0] if len(latest) == 1 else None
    return None


def _tainted_write_to_fixed_char_array(function: dict, call) -> dict | None:
    """Describe an unbounded write whose destination is a known local char array.

    This is a stronger signal than a tainted call to a generally unsafe API:
    the destination's finite capacity is established from the declaration.
    It still does not prove that this particular input exceeds that capacity,
    so callers should report it as a MEDIUM candidate, not a confirmed overflow.
    """
    name = _call_name(call, function["source"])
    if call.start_byte in function.get("_resolved_callees", {}):
        return None
    destination_index = {"strcpy": 0, "strcat": 0, "sprintf": 0, "vsprintf": 0,
                         "memcpy": 0, "memmove": 0, "bcopy": 1}.get(name)
    called = call.child_by_field_name("function")
    if called is not None and any(mark in _text(function["source"], called) for mark in (".", "->", "::")):
        return None
    args = _arguments(call)
    if destination_index is None or len(args) <= destination_index:
        return None
    destination_node = args[destination_index]
    if destination_node.type != "identifier":
        return None
    destination = _text(function["source"], destination_node).strip()
    binding = _c_visible_binding(function, call, destination)
    if (
        binding is None or not binding.get("array")
        or binding.get("element_type") != "char"
        or not isinstance(binding.get("capacity"), int)
    ):
        return None
    if name in {"memcpy", "memmove", "bcopy"}:
        count_index = 2
        if len(args) <= count_index:
            return None
        count = _constant_c_integer(_text(function["source"], args[count_index]))
        if count is not None:
            return None
    return {
        "write_api": name,
        "destination": destination,
        "capacity_bytes": binding["capacity"],
    }


def _constant_string_copy_overflows(function: dict, bindings: list[dict] | None = None) -> list[dict]:
    """Prove a literal strcpy/memcpy/memmove exceeds a local char array."""
    body = function["node"].child_by_field_name("body")
    if body is None:
        return []

    bindings = _c_scope_bindings(function) if bindings is None else bindings

    findings = []
    for call in function["calls"]:
        name = _call_name(call, function["source"])
        if name not in {"strcpy", "memcpy", "memmove"}:
            continue
        args = _arguments(call)
        if len(args) < 2 or args[0].type != "identifier" or args[1].type != "string_literal":
            continue
        destination = _text(function["source"], args[0])
        binding = _c_visible_binding(function, call, destination, bindings)
        if (
            binding is None or not binding.get("array") or binding.get("element_type") != "char"
            or binding.get("capacity") is None
        ):
            continue
        literal = _text(function["source"], args[1])
        if len(literal) < 2 or literal[0] != '"' or literal[-1] != '"':
            continue
        contents = literal[1:-1]
        if any(not (0x20 <= ord(char) <= 0x7E) or char in {'"', "\\"} for char in contents):
            continue
        literal_bytes = len(contents.encode("ascii")) + 1
        capacity = binding["capacity"]
        if name == "strcpy":
            if literal_bytes <= capacity:
                continue
            message = (
                f"This string literal needs {literal_bytes} bytes including its terminator, "
                f"but {destination} has a fixed capacity of {capacity} bytes."
            )
            proof = {
                "destination": destination,
                "capacity_bytes": capacity,
                "literal_bytes_with_terminator": literal_bytes,
            }
        else:
            if len(args) != 3:
                continue
            copy_bytes = _constant_c_integer(_text(function["source"], args[2]))
            if copy_bytes is None or copy_bytes > literal_bytes or copy_bytes <= capacity:
                continue
            message = (
                f"This copy writes {copy_bytes} bytes, but {destination} has a fixed "
                f"capacity of {capacity} bytes."
            )
            proof = {
                "destination": destination,
                "capacity_bytes": capacity,
                "copy_bytes": copy_bytes,
                "source_literal_bytes_with_terminator": literal_bytes,
            }
        literal_line = args[1].start_point[0] + 1
        findings.append({
            "tool": "aletheore_graph",
            "rule_id": "c-cpp-graph-constant-buffer-overflow",
            "rule_name": "A string literal copied into a fixed C/C++ character array exceeds its capacity",
            "severity": "error",
            "type": "vulnerability",
            "category": "security",
            "cwe": ["CWE-120"],
            "confidence": "HIGH",
            "hint": False,
            "evidence_type": "confirmed_static_overflow",
            "request_input_flow": False,
            "path": function["path"],
            "line": call.start_point[0] + 1,
            "message": message,
            "proof": proof,
            "flow_source": {"file": function["path"], "line": literal_line},
            "flow_hops": [],
        })
    return findings


def _constant_write_buffer_overflows(
    function: dict,
    local_api_names: set[str] | None = None,
    resolved_call_starts: set[int] | None = None,
    bindings: list[dict] | None = None,
) -> list[dict]:
    """Find bounded write calls whose literal byte cap exceeds a local char array."""
    body = function["node"].child_by_field_name("body")
    if body is None:
        return []
    bindings = _c_scope_bindings(function) if bindings is None else bindings

    findings = []
    for call in function["calls"]:
        if call.start_byte in (resolved_call_starts or set()):
            continue  # an exact repository callee may define different semantics
        name = _call_name(call, function["source"])
        function_node = call.child_by_field_name("function")
        qualified_name = _text(function["source"], function_node).replace(" ", "") if function_node is not None else ""
        unqualified = not any(separator in qualified_name for separator in ("::", ".", "->"))
        if name in (local_api_names or set()) and unqualified:
            continue  # a project definition may replace the standard API semantics
        args = _arguments(call)
        if name in {"read", "pread", "recv", "recvfrom"}:
            destination_index, count_index = 1, 2
            count = (
                _constant_c_integer(_text(function["source"], args[count_index]))
                if len(args) > count_index else None
            )
        elif name == "fgets":
            destination_index, count_index = 0, 1
            count = (
                _constant_c_integer(_text(function["source"], args[count_index]))
                if len(args) > count_index else None
            )
        elif name == "fread":
            destination_index = 0
            size = _constant_c_integer(_text(function["source"], args[1])) if len(args) > 2 else None
            items = _constant_c_integer(_text(function["source"], args[2])) if len(args) > 2 else None
            count = size * items if size is not None and items is not None else None
        elif name in {"memcpy", "memmove", "memset", "strncpy", "snprintf", "vsnprintf"}:
            destination_index, count_index = 0, 1 if name in {"snprintf", "vsnprintf"} else 2
            count = (
                _constant_c_integer(_text(function["source"], args[count_index]))
                if len(args) > count_index else None
            )
        elif name == "bzero":
            destination_index, count_index = 0, 1
            count = (
                _constant_c_integer(_text(function["source"], args[count_index]))
                if len(args) > count_index else None
            )
        elif name == "bcopy":
            destination_index, count_index = 1, 2
            count = (
                _constant_c_integer(_text(function["source"], args[count_index]))
                if len(args) > count_index else None
            )
        else:
            continue
        if len(args) <= destination_index or args[destination_index].type != "identifier" or count is None:
            continue
        destination = _text(function["source"], args[destination_index])
        binding = _c_visible_binding(function, call, destination, bindings)
        if (
            binding is None or not binding.get("array") or binding.get("element_type") != "char"
            or binding.get("capacity") is None
        ):
            continue
        capacity = binding["capacity"]
        if count <= capacity:
            continue
        findings.append({
            "tool": "aletheore_graph",
            "rule_id": "c-cpp-graph-constant-write-buffer-overflow",
            "rule_name": "A fixed-size C/C++ character array is smaller than a constant write limit",
            "severity": "warning",
            "type": "vulnerability",
            "category": "security",
            "cwe": ["CWE-787"],
            "confidence": "MEDIUM",
            "hint": True,
            "evidence_type": "bounded_write_candidate",
            "request_input_flow": False,
            "path": function["path"],
            "line": call.start_point[0] + 1,
            "message": (
                f"This input call can write up to {count} bytes into {destination}, "
                f"which has a fixed capacity of {capacity} bytes."
            ),
            "proof": {
                "destination": destination,
                "capacity_bytes": capacity,
                "write_limit_bytes": count,
                "write_api": name,
                "literal_source": len(args) > 1 and args[1].type == "string_literal",
            },
            "flow_source": {"file": function["path"], "line": call.start_point[0] + 1},
            "flow_hops": [],
        })
    return findings


def _constant_c_integer(text: str) -> int | None:
    """Parse a non-negative C/C++ integer literal with standard suffixes."""
    digits = re.sub(r"[uUlL]+$", "", text.strip())
    if re.fullmatch(r"0[xX][0-9a-fA-F]+", digits):
        return int(digits, 16)
    if re.fullmatch(r"0[0-7]*", digits):
        return int(digits, 8)
    if re.fullmatch(r"[1-9][0-9]*", digits):
        return int(digits, 10)
    return None


def _sizeof_element_count_mismatch(
    caller: dict, call, callee: dict, bindings: list[dict] | None = None,
) -> dict | None:
    """Flag a helper count derived from the wrong floating element type.

    This is deliberately a hint: C implementations may give ``float`` and
    ``double`` equal storage sizes. The common larger-double ABI makes the
    mismatch an over-count, so report the source-level defect without claiming
    a portable proof of an out-of-bounds write.
    """
    args = _arguments(call)
    target_params = _function_parameters(callee["node"], callee["source"])
    if len(args) < 2 or len(target_params) < 2:
        return None

    # The helper must write pointer[index] while its loop is bounded by the
    # second parameter. Restrict the signal to a direct for-loop and a simple
    # indexed assignment so a helper that merely forwards the count is quiet.
    body = callee["node"].child_by_field_name("body")
    if body is None:
        return None
    destination_param, count_param = target_params[:2]
    indexed_write = False
    for loop in _walk_c_scope(body):
        if loop.type != "for_statement":
            continue
        condition = loop.child_by_field_name("condition")
        initializer = loop.child_by_field_name("initializer")
        update = loop.child_by_field_name("update")
        loop_body = loop.child_by_field_name("body")
        if condition is None or initializer is None or update is None or loop_body is None:
            continue
        condition_text = _text(callee["source"], condition)
        condition_match = re.fullmatch(
            rf"\s*([A-Za-z_]\w*)\s*(<|<=)\s*{re.escape(count_param)}\s*", condition_text,
        )
        if condition_match is None:
            continue
        index = condition_match.group(1)
        initializer_text = _text(callee["source"], initializer).rstrip("; \t\r\n")
        update_text = _text(callee["source"], update).strip()
        if re.fullmatch(rf"(?:(?:int|size_t)\s+)?{re.escape(index)}\s*=\s*0", initializer_text) is None:
            continue
        if update_text not in {f"++{index}", f"{index}++", f"{index} += 1", f"{index}+=1"}:
            continue
        for assignment in _walk_c_scope(loop_body):
            if assignment.type != "assignment_expression":
                continue
            left = assignment.child_by_field_name("left")
            if left is None or left.type != "subscript_expression":
                continue
            array = left.child_by_field_name("argument")
            subscript = left.child_by_field_name("index")
            if subscript is None and len(left.named_children) >= 2:
                subscript = left.named_children[1]
            if subscript is not None and subscript.type == "subscript_argument_list":
                subscript = next(iter(subscript.named_children), None)
            if (
                array is not None
                and _text(callee["source"], array).strip() == destination_param
                and subscript is not None
                and _text(callee["source"], subscript).strip() == index
            ):
                indexed_write = True
                break
        if indexed_write:
            break
    if not indexed_write:
        return None

    parameter_declarator = _function_declarator(callee["node"])
    parameters = parameter_declarator.child_by_field_name("parameters") if parameter_declarator is not None else None
    destination_decl = next(
        (item for item in parameters.named_children if item.type == "parameter_declaration"
         and (_decl_identifier(item.child_by_field_name("declarator")) is not None)
         and _text(callee["source"], _decl_identifier(item.child_by_field_name("declarator"))) == destination_param),
        None,
    ) if parameters is not None else None
    destination_type = _text(callee["source"], destination_decl.child_by_field_name("type")).strip() if destination_decl else ""
    if destination_type not in {"float", "double", "long double"}:
        return None

    destination_name = _text(caller["source"], args[0]).strip()
    binding = _c_visible_binding(caller, call, destination_name, bindings)
    if binding is None or not binding.get("array") or binding.get("element_type") != destination_type:
        return None

    count_text = _text(caller["source"], args[1]).strip()
    match = re.fullmatch(
        r"sizeof\s*\(\s*([A-Za-z_]\w*)\s*\)\s*/\s*sizeof\s*\(\s*(float|double|long\s+double)\s*\)",
        count_text,
    )
    if match is None or match.group(1) != destination_name:
        return None
    divisor_type = re.sub(r"\s+", " ", match.group(2))
    floating_rank = {"float": 0, "double": 1, "long double": 2}
    if floating_rank[divisor_type] >= floating_rank[destination_type]:
        return None

    return {
        "tool": "aletheore_graph",
        "rule_id": "c-cpp-graph-array-element-count-mismatch",
        "rule_name": "Array helper count uses a different floating element type",
        "severity": "info",
        "type": "vulnerability",
        "category": "security",
        "cwe": ["CWE-787"],
        "confidence": "LOW",
        "hint": True,
        "evidence_type": "array_element_count_type_mismatch",
        "request_input_flow": False,
        "path": caller["path"],
        "line": call.start_point[0] + 1,
        "message": (
            f"{destination_name} is an array of {destination_type}, but the helper count divides its byte size "
            f"by sizeof({divisor_type}); this can overstate the number of writable elements."
        ),
        "proof": {
            "array": destination_name,
            "array_element_type": destination_type,
            "count_divisor_type": divisor_type,
            "callee": callee["name"],
            "indexed_destination_parameter": destination_param,
            "loop_count_parameter": count_param,
            "portable_size_order_proven": False,
        },
    }


def _is_compound(node, source: bytes) -> bool:
    if node.type != "assignment_expression":
        return False
    operator = node.child_by_field_name("operator")
    return operator is not None and _text(source, operator) != "="


def _c_arguments(call, source: bytes):
    if call.type == "init_declarator":
        value = call.child_by_field_name("value")
        return (list(value.named_children) if value is not None else []), {}
    if call.type == "identifier":
        return [], {}
    if call.type == "function_declarator":
        return [item.child_by_field_name("type") for item in call.child_by_field_name("parameters").named_children], {}
    return _arguments(call), {}


def _c_call_parts(call, source: bytes):
    if call.type in {"init_declarator", "identifier", "function_declarator"}:
        return "", None
    if call.type != "call_expression":
        return "", None
    function = call.child_by_field_name("function")
    if function is not None and function.type == "field_expression":
        return _call_name(call, source), function.child_by_field_name("argument")
    return _call_name(call, source), None


def _c_declared_names(function: _Function) -> set[str]:
    names = set(function.parameters)
    body = function.node.child_by_field_name("body")
    for node in _walk_c_scope(body) if body is not None else ():
        if node.type in {"init_declarator", "for_range_loop", "declaration", "parameter_declaration"}:
            for field in ("declarator",):
                target = node.child_by_field_name(field)
                if target is None:
                    continue
                for item in _walk(target):
                    if item.type == "identifier":
                        names.add(_text(function.source, item))
    return names


def _c_return_expressions(function: _Function):
    body = function.node.child_by_field_name("body")
    if body is None:
        return None
    expressions = [
        node.named_children[0] for node in _walk_c_scope(body)
        if node.type == "return_statement" and node.named_children
    ]
    if "." in function.name:
        known = _c_declared_names(function) | _c_implicit_fields(function)
        # tree-sitter hands out a new wrapper per visit, so a node is compared by its span, never by id()
        call_names = {
            (item.start_byte, item.end_byte) for expression in expressions for call in _walk(expression)
            if call.type == "call_expression" for item in _walk(call.child_by_field_name("function") or call)
        }
        for expression in expressions:
            for item in _walk(expression):
                if (item.type == "identifier" and (item.start_byte, item.end_byte) not in call_names
                        and _text(function.source, item) not in known):
                    return None  # an unqualified member of the instance: stay on the conservative rule
    return expressions


def _c_pattern_names(node, source: bytes) -> list[str]:
    if node is None:
        return []
    if node.type == "structured_binding_declarator":
        return [_text(source, item) for item in node.named_children if item.type == "identifier"]
    ident = _decl_identifier(node)
    return [_text(source, ident)] if ident is not None else []


def _c_input_targets(call, source: bytes) -> list:
    name = _call_name(call, source)
    args = _arguments(call)
    if name not in _INPUT_CALLS or not args:
        return []
    output_index = _c_input_output_index(call, source)
    if output_index is None:
        return []
    return [args[output_index]] if output_index < len(args) else []


def _c_bindings(function: _Function) -> list[Binding]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return []
    source = function.source
    found: list[Binding] = []
    for initializers in (item for item in function.node.children if item.type == "field_initializer_list"):
        for item in initializers.named_children:
            if item.type == "field_initializer" and len(item.named_children) >= 2:
                values = tuple(item.named_children[1].named_children)
                found.append(Binding(item.start_byte, (_text(source, item.named_children[0]),), values, strong=True))
    for node in _walk_c_scope(body):
        kind = node.type
        if kind == "assignment_expression":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is None or right is None or left.type == "identifier":
                continue
            compound = _is_compound(node, source)
            path = _c_path(left, source)
            base = path or _c_base(left, source)
            if base:
                found.append(Binding(node.start_byte, (base,), (right,), strong=bool(path) and not compound))
        elif kind == "init_declarator":
            declarator, value = node.child_by_field_name("declarator"), node.child_by_field_name("value")
            if declarator is not None and value is not None and declarator.type == "structured_binding_declarator":
                names = _c_pattern_names(declarator, source)
                if names:
                    found.append(Binding(node.start_byte, tuple(names), (value,)))
        elif kind == "for_range_loop":
            declarator, right = node.child_by_field_name("declarator"), node.child_by_field_name("right")
            if declarator is not None and right is not None:
                names = _c_pattern_names(declarator, source)
                if names:
                    found.append(Binding(node.start_byte, tuple(names), (right,)))
        elif kind == "call_expression":
            name = _call_name(node, source)
            args = _arguments(node)
            copy = _C_COPY_CALLS.get(name)
            if copy is not None and len(args) > copy[0]:
                destination = _c_path(args[copy[0]], source) or _c_base(args[copy[0]], source)
                values = tuple(args[copy[1]:]) if copy[1] > copy[0] else tuple(args[:copy[0]])
                if destination and values:
                    found.append(Binding(node.start_byte, (destination,), values))
            for output in _c_input_targets(node, source):
                destination = _c_path(output, source) or _c_base(output, source)
                if destination:
                    found.append(Binding(node.start_byte, (destination,), (), always=True))
    return found


def _c_plain_targets(function: _Function) -> frozenset[str]:
    return frozenset(
        _text(function.source, left)
        for item in function.assignments
        if item.type == "assignment_expression" and not _is_compound(item, function.source)
        and (left := item.child_by_field_name("left")) is not None and left.type == "identifier"
    )


def _c_reference_parameters(function: _Function) -> frozenset[str]:
    fn_decl = _function_declarator(function.node)
    params = fn_decl.child_by_field_name("parameters") if fn_decl is not None else None
    found = set()
    for param in params.named_children if params is not None else ():
        declarator = param.child_by_field_name("declarator")
        if declarator is not None and declarator.type == "reference_declarator":
            ident = _decl_identifier(declarator)
            if ident is not None:
                found.add(_text(function.source, ident))
    return frozenset(found)


def _c_receiver_parameters(function: _Function) -> frozenset[str]:
    return frozenset({"this"}) if "." in function.name else frozenset()


def _c_edge_call(function: _Function, edge: CallEdge):
    return _edge_call({"calls": function.calls, "source": function.source}, edge)


def _c_parameter_types(node, source: bytes) -> list[str | None]:
    declarator = _function_declarator(node)
    params = declarator.child_by_field_name("parameters") if declarator is not None else None
    found = []
    for parameter in params.named_children if params is not None else ():
        kind = parameter.child_by_field_name("type")
        label = _text(source, kind) if kind is not None else None
        inner = parameter.child_by_field_name("declarator")
        if label and inner is not None and inner.type == "pointer_declarator":
            label += "*"
        found.append(label)
    return found


def _c_declaration_type(node):
    declaration = node.parent if node.type != "declaration" else node
    while declaration is not None and declaration.type != "declaration":
        declaration = declaration.parent
    kind = declaration.child_by_field_name("type") if declaration is not None else None
    return kind if kind is not None and kind.type == "type_identifier" else None


def _c_vexing(node) -> bool:
    """``Box b(x);`` where tree-sitter reads ``b`` as a function and ``x`` as a parameter type."""
    if node.type != "function_declarator" or (name := node.child_by_field_name("declarator")) is None or name.type != "identifier":
        return False
    params = node.child_by_field_name("parameters")
    return params is not None and params.named_children and all(
        item.type == "parameter_declaration" and item.child_by_field_name("declarator") is None
        and (kind := item.child_by_field_name("type")) is not None and kind.type == "type_identifier"
        and len(item.named_children) == 1
        for item in params.named_children
    )


def _c_constructor_nodes(function: _Function) -> tuple:
    """``Box b(x);``, ``Box b{x};`` and ``Box b;`` declarations stand in for a constructor call."""
    body = function.node.child_by_field_name("body")
    found = []
    for node in _walk_c_scope(body) if body is not None else ():
        if node.type == "init_declarator":
            value, declarator = node.child_by_field_name("value"), node.child_by_field_name("declarator")
            if value is not None and value.type in {"argument_list", "initializer_list"} \
                    and declarator is not None and declarator.type == "identifier" and _c_declaration_type(node) is not None:
                found.append(node)
        elif node.type == "declaration":
            declarator = node.child_by_field_name("declarator")
            if declarator is not None and declarator.type == "identifier" and _c_declaration_type(node) is not None:
                found.append(declarator)
            elif declarator is not None and _c_vexing(declarator) and _c_declaration_type(node) is not None:
                found.append(declarator)
    return tuple(found)


def _c_constructor_target(call, function, by_key):
    if call.type == "call_expression":
        fn = call.child_by_field_name("function")
        if fn is None or fn.type != "identifier":
            return None
        name, arguments = _text(function.source, fn), _arguments(call)
    elif call.type in {"init_declarator", "identifier", "function_declarator"}:
        kind = _c_declaration_type(call)
        if kind is None:
            return None
        name = _text(function.source, kind)
        value = call.child_by_field_name("value") if call.type == "init_declarator" else None
        arguments = list(value.named_children) if value is not None else []
        if call.type == "function_declarator":
            arguments = [item.child_by_field_name("type") for item in call.child_by_field_name("parameters").named_children]
    else:
        return None
    return pick_constructor(by_key, name, arguments, function.source, _c_declared_types(function))


def _c_constructed_variable(call, source: bytes):
    if call.type == "init_declarator":
        declarator = call.child_by_field_name("declarator")
        return _text(source, declarator) if declarator is not None and declarator.type == "identifier" else None
    if call.type == "identifier":
        return _text(source, call)
    if call.type == "function_declarator":
        return _text(source, call.child_by_field_name("declarator"))
    parent = call.parent
    if parent is not None and parent.type == "init_declarator" and parent.child_by_field_name("value") == call:
        declarator = parent.child_by_field_name("declarator")
        return _text(source, declarator) if declarator is not None and declarator.type == "identifier" else None
    return None


def _c_class_node(function: _Function):
    if "." not in function.name:
        return None
    owner = function.node.parent
    while owner is not None and owner.type not in {"class_specifier", "struct_specifier"}:
        owner = owner.parent
    return owner


def _c_implicit_fields(function: _Function) -> frozenset[str]:
    owner = _c_class_node(function)
    body = owner.child_by_field_name("body") if owner is not None else None
    found = set()
    for item in body.named_children if body is not None else ():
        if item.type != "field_declaration":
            continue
        for declarator in item.children_by_field_name("declarator"):
            ident = _decl_identifier(declarator)
            if ident is not None:
                found.add(_text(function.source, ident))
    return frozenset(found - _c_declared_names(function))


def _c_declared_types(function: _Function) -> dict[str, str]:
    source = function.source
    found: dict[str, str] = {}
    fn_decl = _function_declarator(function.node)
    params = fn_decl.child_by_field_name("parameters") if fn_decl is not None else None
    body = function.node.child_by_field_name("body")
    nodes = [*(params.named_children if params is not None else ()), *(_walk_c_scope(body) if body is not None else ())]
    for node in nodes:
        if node.type not in {"parameter_declaration", "declaration"}:
            continue
        kind = node.child_by_field_name("type")
        label = _text(source, kind) if kind is not None else None
        if not label:
            continue
        for declarator in node.children_by_field_name("declarator"):
            if declarator.type == "init_declarator" and declarator.child_by_field_name("declarator") is not None:
                declarator = declarator.child_by_field_name("declarator")
            ident = _decl_identifier(declarator)
            if ident is not None:
                found[_text(source, ident)] = label + ("*" if declarator.type == "pointer_declarator" else "")
    return found


_C_ADAPTER = LanguageAdapter(
    language="c_cpp",
    walk_scope=_walk_c_scope,
    return_expressions=_c_return_expressions,
    arguments=_c_arguments,
    edge_call=_c_edge_call,
    bindings=_c_bindings,
    call_parts=_c_call_parts,
    path_types=frozenset({"field_expression"}),
    identifier_types=frozenset({"identifier", "this", "type_identifier"}),
    mutators=_C_MUTATORS,
    state_pattern=re.compile(r"\bthis\b"),
    this_names=frozenset({"this"}),
    receiver_parameters=_c_receiver_parameters,
    state_reads=True,
    implicit_fields=_c_implicit_fields,
    declared_types=_c_declared_types,
    constructor_nodes=_c_constructor_nodes,
    resolve_target=lambda edge, by_key: by_key.get((edge.callee_file, edge.callee.replace("::", "."))),
    constructor_target=_c_constructor_target,
    constructed_variable=_c_constructed_variable,
    path_of=_c_path,
    base_of=_c_base,
    plain_targets=_c_plain_targets,
    reference_parameters=_c_reference_parameters,
    transparent_types=frozenset({"pointer_expression", "parenthesized_expression", "cast_expression"}),
)


def _c_model(index: dict[tuple[str, str], dict]) -> ClassModel:
    def names_at(function, seeds, before_byte=None, fx=None):
        return _tainted_names(index[function.key], seeds, before_byte, None, fx)

    return ClassModel("general", names_at, _node_is_source, _contains_base, lambda node, source: False)


def _c_path_model(index: dict[tuple[str, str], dict]) -> ClassModel:
    def names_at(function, seeds, before_byte=None, fx=None):
        return _tainted_names(index[function.key], seeds, before_byte, None, fx, path_sanitizers=True)

    def clean(node, source: bytes) -> bool:
        return node.type == "call_expression" and _c_cpp_is_path_sanitizer(node, source)

    return ClassModel("path", names_at, _node_is_source, _contains_base, clean)


def _c_html_model(index: dict[tuple[str, str], dict]) -> ClassModel:
    def names_at(function, seeds, before_byte=None, fx=None):
        return _tainted_names(index[function.key], seeds, before_byte, None, fx)

    def clean(node, source: bytes) -> bool:
        if node.type != "call_expression":
            return False
        function = node.child_by_field_name("function")
        return function is not None and is_html_sanitizer("c_cpp", _text(source, function))

    return ClassModel("html", names_at, _node_is_source, _contains_base, clean)


def _c_models(index: dict[tuple[str, str], dict]) -> dict[str, ClassModel]:
    def sensitive_names_at(function, seeds, before_byte=None, fx=None):
        return _tainted_names(index[function.key], seeds, before_byte, None, fx)

    sensitive = ClassModel(
        "sensitive", sensitive_names_at, _c_sensitive_source, _contains_base,
        lambda _node, _source: False,
    )
    return {"general": _c_model(index), "sensitive": sensitive, "html": _c_html_model(index)}


def _c_origin_model(index: dict[tuple[str, str], dict]) -> ClassModel:
    """Track only the HTTP Origin header, including values returned by helpers."""
    def names_at(function, seeds, before_byte=None, fx=None):
        return _tainted_names(index[function.key], seeds, before_byte, None, fx)

    def is_origin_source(node, source: bytes) -> bool:
        return _c_is_origin_source(_text(source, node))

    return ClassModel("request_origin", names_at, is_origin_source, _contains_base, lambda _node, _source: False)


def _c_html_response_header_before(function: dict, sink) -> bool:
    """Return the latest statically visible CGI Content-Type before ``sink``."""
    source = function["source"]
    html_response = False
    output_names = {"printf", "puts", "fputs"}
    for prior in sorted(function["calls"], key=lambda item: item.start_byte):
        if prior.start_byte >= sink.start_byte:
            continue
        called = re.sub(r"\s+", "", _text(source, prior.child_by_field_name("function")))
        if called not in output_names | {f"std::{name}" for name in output_names}:
            continue
        args = _arguments(prior)
        if not args:
            continue
        if called.rsplit("::", 1)[-1] == "fputs":
            if len(args) < 2 or _text(source, args[1]).strip() not in {"stdout", "::stdout"}:
                continue
        # printf/puts/fputs all put their format or string in argument zero.
        # Only literal, explicit Content-Type declarations establish context.
        declaration = _text(source, args[0])
        if "Content-Type:" not in declaration:
            continue
        html_response = bool(
            re.search(r"Content-Type:[ \t]*text/html(?=$|[\\\";\s])", declaration, re.IGNORECASE)
        )
    return html_response


def _c_html_sink_tainted(function: dict, call, tainted: set[str], fx) -> bool:
    """Match tainted printf output in a visible CGI HTML response context."""
    called = _text(function["source"], call.child_by_field_name("function"))
    if re.sub(r"\s+", "", called) not in {"printf", "std::printf"}:
        return False
    args = _arguments(call)
    if len(args) < 2:
        return False
    template = _text(function["source"], args[0])
    has_html_context = "Content-Type: text/html" in template or _c_html_response_header_before(function, call)
    if not has_html_context or "%s" not in template:
        return False
    return any(fx.flows(argument, tainted) for argument in args[1:])

def _c_header_sink_tainted(function: dict, call, tainted: set[str]) -> bool:
    """Match tainted substitutions in a literal CGI header block before its body."""
    called = re.sub(r"\s+", "", _text(function["source"], call.child_by_field_name("function")))
    if called not in {"printf", "std::printf"}:
        return False
    args = _arguments(call)
    if len(args) < 2:
        return False
    template = _text(function["source"], args[0])
    boundary = re.search(r"\\r\\n\\r\\n|\\n\\n", template)
    if boundary is None:
        return False
    header = template[:boundary.start()]
    header_field = any(
        re.search(r"^\s*[\"']?[A-Za-z][A-Za-z0-9-]*:.*%s", line) is not None
        for line in re.split(r"\\r\\n|\\n", header)
    )
    if not header_field:
        return False
    value_index = 0
    cursor = 0
    while cursor < boundary.start():
        marker = template.find("%", cursor, boundary.start())
        if marker < 0:
            break
        if marker + 1 >= boundary.start():
            return False
        conversion = template[marker + 1]
        if conversion == "%":
            cursor = marker + 2
            continue
        if conversion != "s":
            return False
        if value_index < len(args) - 1:
            value = args[value_index + 1]
            if _contains(value, function["source"], tainted) and not _c_cpp_header_log_sanitized(
                value, function["source"], tainted, function, call.start_byte,
            ):
                return True
        value_index += 1
        cursor = marker + 2
    return False


_C_ORIGIN_SOURCE = re.compile(
        r"(?:\bMHD_lookup_connection_value\s*\([^;]*\bMHD_HEADER_KIND\b[^;]*,\s*[\"']Origin[\"']\s*\)|"
        r"\b(?:req|request)\s*\.\s*get_header_value\s*\(\s*[\"']Origin[\"']\s*\))",
        re.IGNORECASE,
)


def _c_is_origin_source(text: str) -> bool:
    return bool(_C_ORIGIN_SOURCE.search(text))



def _c_origin_names(function: dict) -> set[str]:
    """Collect same-function aliases initialized from a modeled Origin header."""
    source = function["source"]
    names: set[str] = set()
    for assignment in sorted(function["assignments"], key=lambda item: item.start_byte):
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
        if right is None:
            continue
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("declarator")
        ident = _decl_identifier(left)
        if ident is None:
            continue
        expression = _text(source, right)
        if _c_is_origin_source(expression) or (names and _contains(right, source, names)):
            names.add(_text(source, ident))
    return names


def _c_cors_origin_sink_tainted(
    function: dict, call, tainted: set[str], incoming_origin_names: set[str] | None = None,
) -> bool:
    """Match modeled C/C++ Origin reflection with credentials on one response.

    This intentionally requires the concrete libmicrohttpd header API and an
    explicit Origin lookup in the same function. It avoids turning arbitrary
    external input or a header on another response into a CORS finding.
    """
    source = function["source"]
    called = re.sub(r"\s+", "", _text(source, call.child_by_field_name("function")))
    mhd_api = called.rsplit("::", 1)[-1] == "MHD_add_response_header"
    crow_api = called.rsplit(".", 1)[-1] == "add_header"
    if not mhd_api and not crow_api:
        return False
    args = _arguments(call)
    if (mhd_api and len(args) < 3) or (crow_api and len(args) < 2):
        return False

    def literal(node) -> str:
        return _text(source, node).strip().strip("\"'").lower()

    origin_index, value_index = (1, 2) if mhd_api else (0, 1)
    if literal(args[origin_index]) != "access-control-allow-origin":
        return False

    origin_names: set[str] = set(incoming_origin_names or ())
    origin_lookup = re.compile(
        r"\bMHD_lookup_connection_value\s*\([^;]*\bMHD_HEADER_KIND\b[^;]*,\s*[\"']Origin[\"']\s*\)",
        re.IGNORECASE,
    )
    crow_origin_lookup = re.compile(
        r"\b(?:req|request)\s*\.\s*get_header_value\s*\(\s*[\"']Origin[\"']\s*\)",
        re.IGNORECASE,
    )
    if crow_api:
        origin_lookup = crow_origin_lookup
    for assignment in sorted(function["assignments"], key=lambda item: item.start_byte):
        if assignment.start_byte >= call.start_byte:
            break
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
        if right is None:
            continue
        expression = _text(source, right)
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("declarator")
        ident = _decl_identifier(left)
        if ident is None:
            continue
        if origin_lookup.search(expression):
            origin_names.add(_text(source, ident))
        elif origin_names and _contains(right, source, origin_names):
            # Preserve Origin identity through ordinary local aliases. The
            # taint state at the sink removes aliases overwritten by constants.
            origin_names.add(_text(source, ident))

    value = args[value_index]
    direct_origin = bool(origin_lookup.search(_text(source, value)))
    if not direct_origin and (not origin_names or not _contains(value, source, origin_names & tainted)):
        return False

    response = _text(source, args[0]).strip() if mhd_api else called.rsplit(".", 1)[0]
    if not response:
        return False
    for other in function["calls"]:
        if other.start_byte == call.start_byte:
            continue
        other_name = re.sub(r"\s+", "", _text(source, other.child_by_field_name("function")))
        other_mhd = other_name.rsplit("::", 1)[-1] == "MHD_add_response_header"
        other_crow = other_name.rsplit(".", 1)[-1] == "add_header"
        if (mhd_api and not other_mhd) or (crow_api and not other_crow):
            continue
        other_args = _arguments(other)
        header_index, value_index = (1, 2) if other_mhd else (0, 1)
        if (
            len(other_args) > value_index
            and (_text(source, other_args[0]).strip() if other_mhd else other_name.rsplit(".", 1)[0]) == response
            and literal(other_args[header_index]) == "access-control-allow-credentials"
            and literal(other_args[value_index]) == "true"
        ):
            return True
    return False


def _c_cpp_html_candidates(
    call_graph: CallGraph,
    unique: dict[tuple[str, str], dict],
    outgoing: dict[tuple[str, str], list[CallEdge]],
) -> tuple[list[dict], list[dict]]:
    """Follow CGI request data to the exact HTML response sink across files."""
    model = _c_html_model(unique)
    by_fn = {value["fn"].key: value["fn"] for value in unique.values()}
    flow = Flow(_C_ADAPTER, by_fn, outgoing, {"html": model})
    attach_inferred(flow, call_graph, lambda caller: caller.replace("::", "."))
    findings: list[dict] = []
    skipped: list[dict] = []
    seen: set[tuple[str, int, str, int]] = set()
    states_seen: set[tuple[str, str, frozenset[str], str, int | None]] = set()
    for root in unique.values():
        seeds, source_line = _source_buffers(root)
        if source_line is None:
            modeled_sources = [
                call for call in root["calls"]
                if _is_external_source(_text(root["source"], call))
            ]
            if modeled_sources:
                source_line = min(call.start_point[0] + 1 for call in modeled_sources)
        returned = flow.returned_sources(root["fn"])
        if not seeds and source_line is None:
            if not returned:
                continue
            source_line = returned[0].source_line
        source_file = returned[0].source_file if not seeds and returned else root["path"]
        pending = [(root, frozenset(seeds), ())]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, tainted_names, hops = pending.pop()
            fx = flow.effects(current["fn"], model)
            state = (current["path"], current["name"], tainted_names, root["path"], source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            for sink in current["calls"]:
                tainted = _tainted_names(current, set(tainted_names), sink.start_byte, fx=fx)
                if not _c_html_sink_tainted(current, sink, tainted, fx):
                    continue
                line = sink.start_point[0] + 1
                identity = (current["path"], line, root["path"], source_line or root["line"])
                if identity in seen:
                    continue
                seen.add(identity)
                findings.append({
                    "tool": "aletheore_graph",
                    "rule_id": "c-cpp-graph-cross-file-xss",
                    "rule_name": "External CGI input may reach an HTML response through resolved C/C++ calls",
                    "severity": "info", "type": "vulnerability", "category": "security",
                    "cwe": ["CWE-79"], "confidence": "LOW", "hint": True,
                    "evidence_type": "internal_graph_taint_candidate",
                    "request_input_flow": True, "path": current["path"], "line": line,
                    "message": "External CGI input reaches a text/html response through Aletheore's resolved C/C++ call graph; encode it for HTML before writing the response.",
                    "flow_source": {"file": source_file or root["path"], "line": source_line or root["line"]},
                    "flow_hops": list(hops),
                })
                findings[-1]["guard"] = guard_annotation(
                    "c_cpp", flow, root["fn"], hops, current["fn"], sink, set(tainted),
                    "c-cpp-graph-cross-file-xss",
                )
            for edge in outgoing.get((current["path"], current["name"]), ()):
                target = unique.get((edge.callee_file, edge.callee))
                if target is None or target["line"] != edge.callee_line:
                    continue
                call = _edge_call(current, edge)
                if call is None:
                    continue
                caller_taint = _tainted_names(current, set(tainted_names), call.start_byte, fx=fx)
                transferred = flow.transfer(current["fn"], call, target["fn"], caller_taint, model)
                if transferred:
                    pending.append((target, frozenset(transferred), (*hops, {
                        "file": current["path"], "line": edge.line, "callee": edge.callee,
                    })))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"C/C++ graph-XSS pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped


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
        outgoing.setdefault((edge.caller_file, edge.caller.replace("::", ".")), []).append(edge)
    repo_by_key = {key: value["fn"] for key, value in unique.items()}
    for value in unique.values():
        value["repo_by_key"] = repo_by_key
    numeric_validators_by_caller: dict[tuple[str, str], set[tuple[str, int, int]]] = {}
    path_validators_by_caller: dict[tuple[str, str], set[tuple[str, int, int]]] = {}
    format_validators_by_caller: dict[tuple[str, str], set[tuple[str, int, int]]] = {}
    local_definitions_by_name: dict[tuple[str, str], list[dict]] = {}
    for (file_path, name), definitions in functions.items():
        local_definitions_by_name.setdefault((file_path, name.rsplit(".", 1)[-1]), []).extend(definitions)
    resolved_callees_by_call: dict[tuple[str, str], dict[int, dict]] = {}
    for edge in edges:
        caller = unique.get((edge.caller_file, edge.caller))
        target = unique.get((edge.callee_file, edge.callee))
        if caller is None or target is None or target["line"] != edge.callee_line:
            continue
        call = _edge_call(caller, edge)
        if call is not None:
            resolved_callees_by_call.setdefault((caller["path"], caller["name"]), {})[call.start_byte] = target
    free_summaries: dict[tuple[str, str], _FreeParameterSummary] = {}
    for _ in range(len(unique) + 1):
        changed = False
        for key, function in unique.items():
            summary = _direct_free_parameter_summary(
                function, resolved_callees_by_call.get(key), free_summaries,
            )
            if summary[0] and free_summaries.get(key) != summary:
                free_summaries[key] = summary
                changed = True
        if not changed:
            break
    for caller in unique.values():
        caller_key = (caller["path"], caller["name"])
        for call in caller["calls"]:
            callee_name = _call_name(call, caller["source"])
            local_definitions = local_definitions_by_name.get((caller["path"], callee_name), [])
            if len(local_definitions) == 1 and _proven_contained_path_validator(local_definitions[0]):
                function_node = call.child_by_field_name("function")
                callee_column = function_node.start_point[1] if function_node is not None else call.start_point[1]
                path_validators_by_caller.setdefault(caller_key, set()).add(
                    (callee_name, call.start_point[0] + 1, callee_column)
                )
            if len(local_definitions) == 1 and _proven_alphabetic_validator(local_definitions[0]):
                function_node = call.child_by_field_name("function")
                callee_column = function_node.start_point[1] if function_node is not None else call.start_point[1]
                format_validators_by_caller.setdefault(caller_key, set()).add(
                    (callee_name, call.start_point[0] + 1, callee_column)
                )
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
        caller_key = (edge.caller_file, edge.caller)
        caller = unique.get(caller_key)
        call = _edge_call(caller, edge) if caller is not None else None
        if call is None:
            continue
        function_node = call.child_by_field_name("function")
        callee_column = function_node.start_point[1] if function_node is not None else call.start_point[1]
        numeric_validators_by_caller.setdefault(caller_key, set()).add(
            (edge.callee.rsplit(".", 1)[-1], call.start_point[0] + 1, callee_column)
        )
    models = _c_models(unique)
    models["path"] = _c_path_model(unique)
    models["request_origin"] = _c_origin_model(unique)
    model = models["general"]
    by_fn = {value["fn"].key: value["fn"] for value in unique.values()}
    flow = Flow(_C_ADAPTER, by_fn, outgoing, models)
    attach_inferred(flow, call_graph, lambda caller: caller.replace("::", "."))
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    for function in unique.values():
        findings.extend(_unbounded_scan_write_findings(function))
        findings.extend(_c_out_of_bounds_read_findings(function, local_definitions_by_name))
        findings.extend(_c_signed_integer_overflow_findings(function))
        findings.extend(_c_tainted_allocation_size_findings(function, flow, model))
        resolved = resolved_callees_by_call.get((function["path"], function["name"]), {})
        function["_resolved_callees"] = resolved
        bindings = _c_scope_bindings(function)
        candidate = _use_after_free_candidate(function, local_definitions_by_name, resolved, free_summaries)
        if candidate is not None:
            findings.append(candidate)
        constant_copy_findings = _constant_string_copy_overflows(function, bindings)
        findings.extend(constant_copy_findings)
        literal_copy_lines = {item["line"] for item in constant_copy_findings}
        local_api_names = {
            name for file_path, name in local_definitions_by_name
            if file_path == function["path"]
        }
        findings.extend(
            item for item in _constant_write_buffer_overflows(function, local_api_names, set(resolved), bindings)
            if item["line"] not in literal_copy_lines
            or item["proof"]["write_api"] not in {"memcpy", "memmove"}
            or not item["proof"]["literal_source"]
        )
        for call in function["calls"]:
            callee = resolved.get(call.start_byte)
            if callee is not None and (candidate := _sizeof_element_count_mismatch(function, call, callee, bindings)) is not None:
                findings.append(candidate)
    for (path, _name), roots in unique.items():
        root = roots
        seeds, source_line = _source_buffers(root)
        root_has_nul_terminated_source = _source_is_nul_terminated(root)
        returned_sources = flow.returned_sources(root["fn"])
        flow_source_file = root["path"]
        if not seeds and source_line is None:
            if not returned_sources:
                continue
            flow_source_file = returned_sources[0].source_file or root["path"]
            source_line = returned_sources[0].source_line
        root_origin_fx = flow.effects(root["fn"], models["request_origin"])
        root_origin_names = _tainted_names(root, set(), None, None, root_origin_fx)
        pending: list[
            tuple[dict, frozenset[str], frozenset[str], frozenset[str], frozenset[str], tuple[dict, ...]]
        ] = [
            (root, frozenset(seeds), frozenset(seeds), frozenset(), frozenset(root_origin_names), ())
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, tainted_names, path_names, sensitive_seed_names, origin_names, hops = pending.pop()
            fx = flow.effects(current["fn"], model)
            sensitive_fx = flow.effects(current["fn"], models["sensitive"])
            path_fx = flow.effects(current["fn"], models["path"])
            state = (current["path"], current["name"], tainted_names, path_names, sensitive_seed_names, origin_names, root["path"], source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            if current is root or current["path"] != root["path"] or hops:
                for sink in current["calls"]:
                    numeric_validators = numeric_validators_by_caller.get(
                        (current["path"], current["name"]), set()
                    ) if root_has_nul_terminated_source else set()
                    tainted = _tainted_names(current, set(tainted_names), sink.start_byte, numeric_validators, fx)
                    sensitive_names = _tainted_names(
                        current, set(sensitive_seed_names), sink.start_byte, None, sensitive_fx,
                    )
                    path_tainted = _tainted_names(
                        current, set(path_names), sink.start_byte, None, path_fx,
                        path_sanitizers=True,
                        path_validators=path_validators_by_caller.get((current["path"], current["name"]), set()),
                    )
                    with use_fx(fx):
                        vulnerable, cwe = _sink_tainted(current, sink, tainted)
                        if vulnerable and cwe == "CWE-120" and _known_safe_bounded_copy(current, sink, bindings):
                            vulnerable, cwe = False, None
                        ssrf = _ssrf_sink_tainted(current, sink, tainted)
                        command = _command_sink_tainted(current, sink, tainted)
                        if command and _proven_shell_allowlist_at_sink(
                            current, sink, tainted, local_definitions_by_name,
                        ):
                            command = False
                        if command and _shell_sink_unreachable_after_fixed_prefix_guard(current, sink):
                            command = False
                        if command and _shell_sink_unreachable_after_rejecting_validator(
                            current, sink, local_definitions_by_name,
                        ):
                            command = False
                        if cwe == "CWE-134" and _validated_format_arguments(
                            current, sink,
                            format_validators_by_caller.get((current["path"], current["name"]), set()),
                        ):
                            vulnerable, cwe = False, None
                        path_flow = _path_sink_tainted(current, sink, path_tainted)
                        if path_flow and _path_sink_uses_zeroed_argv_value(current, sink):
                            path_flow = False
                        sql = _sql_sink_tainted(current, sink, tainted)
                        xxe = _xml_entity_sink_tainted(current, sink, tainted)
                        log_flow = _log_sink_tainted(current, sink, tainted)
                        sensitive_log_flow = _sensitive_log_sink_tainted(current, sink, sensitive_names)
                        header_flow = _c_header_sink_tainted(current, sink, tainted)
                        cors_flow = _c_cors_origin_sink_tainted(current, sink, tainted, set(origin_names))
                    if not vulnerable and not ssrf and not command and not path_flow and not sql and not xxe and not log_flow and not header_flow and not sensitive_log_flow and not cors_flow:
                        continue
                    line = sink.start_point[0] + 1
                    rule_id = (
                        "c-cpp-graph-sensitive-data-in-logs" if sensitive_log_flow and not log_flow else
                        "c-cpp-graph-untrusted-ssrf-url" if ssrf else
                        "c-cpp-graph-cross-file-command-injection" if command else
                        "c-cpp-graph-external-input-path-traversal" if path_flow else
                        "c-cpp-graph-cross-file-sql-injection" if sql else
                        "c-cpp-graph-cors-origin-reflection" if cors_flow else
                        "c-cpp-graph-xxe" if xxe else
                        "c-cpp-graph-header-injection" if header_flow else
                        "c-cpp-graph-log-injection" if log_flow else
                        "c-cpp-graph-untrusted-format-string" if cwe == "CWE-134" else
                        "c-cpp-graph-untrusted-buffer-operation"
                    )
                    identity = (current["path"], line, root["path"], source_line, rule_id)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    guard = guard_annotation("c_cpp", flow, root["fn"], hops, current["fn"], sink, set(tainted | sensitive_names), rule_id)
                    fixed_buffer = (
                        _tainted_write_to_fixed_char_array(current, sink)
                        if vulnerable and cwe == "CWE-120" else None
                    )
                    findings.append({
                        "tool": "aletheore_graph", "rule_id": rule_id,
                        "rule_name": (
                            "Sensitive external data may reach a C/C++ log sink through resolved calls"
                            if sensitive_log_flow and not log_flow else
                            "External input may reach an outbound HTTP URL through resolved C/C++ calls"
                            if ssrf else "External input may reach shell execution through resolved C/C++ calls"
                            if command else "External input may reach a C/C++ filesystem path through resolved calls"
                            if path_flow else "External input may reach a C/C++ SQL text argument through resolved calls"
                            if sql else "External XML input may reach a libxml2 parser with DTD or entity processing enabled"
                            if xxe else "The request Origin may be reflected into a credentialed CORS response"
                            if cors_flow else "External input may reach a CGI response header through resolved C/C++ calls"
                            if header_flow else "External input may reach a C/C++ log message through resolved calls"
                            if log_flow else "External input may reach an unbounded C/C++ buffer operation through resolved calls"
                            if cwe != "CWE-134" else "External input may control a C/C++ format string through resolved calls"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-532" if sensitive_log_flow and not log_flow else "CWE-918" if ssrf else "CWE-78" if command else "CWE-22" if path_flow else "CWE-89" if sql else "CWE-942" if cors_flow else "CWE-611" if xxe else "CWE-113" if header_flow else "CWE-117" if log_flow else (cwe or "CWE-120")],
                        "confidence": "LOW", "hint": True,
                        "evidence_type": "internal_graph_taint_candidate" if ssrf or command or path_flow or sql or xxe or log_flow or header_flow or cors_flow or cwe == "CWE-134" else "internal_graph_memory_candidate",
                        "request_input_flow": True, "path": current["path"], "line": line,
                        "message": (
                            "Sensitive external data reaches a C/C++ log sink through Aletheore's resolved call graph; redact credentials and avoid logging request bodies."
                            if sensitive_log_flow and not log_flow else
                            "External C/C++ input reaches an outbound HTTP URL setting through Aletheore's resolved call graph; validate the destination against an explicit allowlist."
                            if ssrf else "External C/C++ input reaches shell execution through Aletheore's resolved call graph; avoid system/popen or pass validated arguments to a fixed executable."
                            if command else "External C/C++ input reaches a filesystem path through Aletheore's resolved call graph; validate it against an approved base directory."
                            if path_flow else "External C/C++ input reaches a SQL text argument through Aletheore's resolved call graph; bind values as parameters and keep query structure fixed."
                            if sql else "External XML input reaches a libxml2 parser with DTD or entity processing enabled; disable those options or use XML_PARSE_NO_XXE."
                            if xxe else "The request Origin is reflected into Access-Control-Allow-Origin while credentials are enabled on the same response; validate Origin against an explicit allowlist."
                            if cors_flow else "External C/C++ input reaches a CGI response header through Aletheore's resolved call graph; reject or encode CR and LF before writing header values."
                            if header_flow else "External C/C++ input reaches a C/C++ log message through Aletheore's resolved call graph; remove or encode CR and LF before logging untrusted values."
                            if log_flow else "External C/C++ input may reach an unbounded buffer operation through Aletheore's resolved call graph; validate lengths and use bounded APIs."
                            if cwe != "CWE-134" else "External C/C++ input may control a printf-family format string through Aletheore's resolved call graph; use a fixed format such as %s."
                        ),
                        "flow_source": {"file": flow_source_file, "line": source_line or root["line"]}, "flow_hops": list(hops),
                    })
                    if fixed_buffer:
                        findings[-1].update({
                            "rule_name": "External input may be copied into a fixed C/C++ character buffer without a bound",
                            "severity": "warning",
                            "confidence": "MEDIUM",
                            "hint": False,
                            "evidence_type": "tainted_fixed_buffer_write_candidate",
                            "message": (
                                f"External input reaches `{fixed_buffer['write_api']}` writing into "
                                f"`{fixed_buffer['destination']}`, a fixed {fixed_buffer['capacity_bytes']}-byte "
                                "char array. The input length is not proven to exceed the capacity, but this "
                                "unbounded write should be replaced with a capacity-aware operation."
                            ),
                            "buffer_candidate": fixed_buffer,
                        })
                    findings[-1]["guard"] = guard
                    if sensitive_log_flow and log_flow:
                        sensitive_finding = dict(findings[-1])
                        sensitive_finding.update({
                            "rule_id": "c-cpp-graph-sensitive-data-in-logs",
                            "rule_name": "Sensitive external data may reach a C/C++ log sink through resolved calls",
                            "cwe": ["CWE-532"],
                            "message": "Sensitive external data reaches a C/C++ log sink through Aletheore's resolved call graph; redact credentials and avoid logging request bodies.",
                        })
                        findings.append(sensitive_finding)
            for edge in outgoing.get((current["path"], current["name"]), ()):
                target = unique.get((edge.callee_file, edge.callee))
                if target is None or target["line"] != edge.callee_line:
                    continue
                call = _edge_call(current, edge)
                if call is None:
                    continue
                tainted = _tainted_names(current, set(tainted_names), call.start_byte, None, fx)
                transferred = flow.transfer(current["fn"], call, target["fn"], tainted, model)
                sensitive_names = _tainted_names(
                    current, set(sensitive_seed_names), call.start_byte, None, sensitive_fx,
                )
                sensitive_transferred = flow.transfer(
                    current["fn"], call, target["fn"], sensitive_names, models["sensitive"],
                )
                path_tainted = _tainted_names(
                    current, set(path_names), call.start_byte, None, path_fx, path_sanitizers=True,
                )
                path_transferred = flow.transfer(current["fn"], call, target["fn"], path_tainted, models["path"])
                origin_tainted = (
                    _tainted_names(current, set(origin_names), call.start_byte, None, fx)
                    if origin_names else set()
                )
                direct_origin_argument = any(
                    _c_is_origin_source(_text(current["source"], argument))
                    for argument in _arguments(call)
                )
                origin_transferred = (
                    flow.transfer(current["fn"], call, target["fn"], origin_tainted, model)
                    if origin_tainted or direct_origin_argument else frozenset()
                )
                if transferred or path_transferred or sensitive_transferred or origin_transferred:
                    pending.append((
                        target, frozenset(transferred), frozenset(path_transferred),
                        frozenset(sensitive_transferred), frozenset(origin_transferred),
                        (*hops, {"file": current["path"], "line": edge.line, "callee": edge.callee}),
                    ))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"C/C++ graph-memory pass reached its {_MAX_FLOW_STATES}-state limit"})
            break

    html_findings, html_skipped = _c_cpp_html_candidates(
        call_graph, unique, outgoing
    )
    findings.extend(html_findings)
    skipped.extend(html_skipped)
    return findings, skipped
