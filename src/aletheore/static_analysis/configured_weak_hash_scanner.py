"""Resolve Java MessageDigest algorithm values from bundled properties files."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

import tree_sitter_java
from tree_sitter import Language, Node, Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files
from aletheore.static_analysis.native_file_cache import cached_findings

_JAVA = Language(tree_sitter_java.language())
_MAX_SOURCE_BYTES = 2 * 1024 * 1024
_MAX_PROPERTY_BYTES = 1024 * 1024
_MAX_TOTAL_PROPERTY_BYTES = 32 * 1024 * 1024
_MAX_JAVA_FILES = 10_000
_MAX_PROPERTY_FILES = 1_000
_WEAK_DIGESTS = frozenset({"md2", "md4", "md5", "sha", "sha0", "sha-0", "sha1", "sha-1"})
_CONTROL_TYPES = frozenset({
    "if_statement", "switch_expression", "switch_statement", "while_statement", "do_statement",
    "for_statement", "enhanced_for_statement", "catch_clause", "ternary_expression",
    "conditional_expression", "lambda_expression", "synchronized_statement",
})


def _text(source: bytes, node: Node | None) -> str:
    return "" if node is None else source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(root: Node):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def _unescape_property(value: str) -> str:
    result: list[str] = []
    index = 0
    translations = {"t": "\t", "n": "\n", "r": "\r", "f": "\f"}
    while index < len(value):
        char = value[index]
        if char != "\\" or index + 1 >= len(value):
            result.append(char)
            index += 1
            continue
        escaped = value[index + 1]
        if escaped == "u" and index + 5 < len(value):
            digits = value[index + 2:index + 6]
            try:
                result.append(chr(int(digits, 16)))
                index += 6
                continue
            except ValueError:
                pass
        result.append(translations.get(escaped, escaped))
        index += 2
    return "".join(result)


def _parse_properties(data: bytes) -> dict[str, tuple[str, int]]:
    """Parse the Java Properties subset needed for exact algorithm settings."""
    text = data.decode("iso-8859-1")
    physical = text.splitlines()
    logical: list[tuple[str, int]] = []
    buffer = ""
    first_line = 1
    for number, line in enumerate(physical, 1):
        if not buffer:
            first_line = number
        current = buffer + (line.lstrip() if buffer else line)
        trailing = len(current) - len(current.rstrip("\\"))
        if trailing % 2:
            buffer = current[:-1]
            continue
        logical.append((current, first_line))
        buffer = ""
    if buffer:
        logical.append((buffer, first_line))

    values: dict[str, tuple[str, int]] = {}
    for line, number in logical:
        stripped = line.lstrip()
        if not stripped or stripped.startswith(("#", "!")):
            continue
        offset = len(line) - len(stripped)
        escaped = False
        separator = len(line)
        for index in range(offset, len(line)):
            char = line[index]
            if escaped:
                escaped = False
                continue
            if char == "\\":
                escaped = True
                continue
            if char in "=:" or char.isspace():
                separator = index
                break
        key_raw = line[offset:separator]
        index = separator
        while index < len(line) and line[index].isspace():
            index += 1
        if index < len(line) and line[index] in "=:":
            index += 1
        while index < len(line) and line[index].isspace():
            index += 1
        key = _unescape_property(key_raw)
        values[key] = (_unescape_property(line[index:]), number)
    return values


def _resolve_resource(resource: str, properties: dict[str, dict[str, tuple[str, int]]]) -> str | None:
    normalized = PurePosixPath(resource.lstrip("/")).as_posix()
    matches = [
        relative for relative in properties
        if relative == normalized or relative.endswith("/" + normalized)
    ]
    return matches[0] if len(matches) == 1 else None


def _literal(node: Node | None, source: bytes) -> str | None:
    raw = _text(source, node).strip()
    if len(raw) < 2 or raw[0] != '"' or raw[-1] != '"':
        return None
    return bytes(raw[1:-1], "utf-8").decode("unicode_escape")


def _block(node: Node) -> Node | None:
    current = node
    while current is not None and current.type != "block":
        current = current.parent
    return current


def _is_controlled(node: Node, boundary: Node | None) -> bool:
    current = node.parent
    while current is not None and current != boundary:
        if current.type in _CONTROL_TYPES:
            return True
        current = current.parent
    return current is None


def _call_name(node: Node, source: bytes) -> str:
    return _text(source, node.child_by_field_name("name")) if node.type == "method_invocation" else ""


def _receiver(node: Node, source: bytes) -> str:
    return _text(source, node.child_by_field_name("object")).strip() if node.type == "method_invocation" else ""


def _arguments(node: Node) -> list[Node]:
    arguments = node.child_by_field_name("arguments")
    return list(arguments.named_children) if arguments is not None else []


def _loaded_resource(
    method: Node,
    source: bytes,
    resources: dict[str, dict[str, tuple[str, int]]],
) -> dict[str, tuple[str, dict[str, tuple[str, int]], int, Node | None]]:
    loaded: dict[str, tuple[str, dict[str, tuple[str, int]], int, Node | None]] = {}
    method_block = method.child_by_field_name("body")
    if method_block is None:
        return loaded
    invocations = [node for node in _walk(method_block) if node.type == "method_invocation"]
    for call in invocations:
        if _call_name(call, source) != "load" or len(_arguments(call)) != 1:
            continue
        owner = _receiver(call, source)
        if _is_controlled(call, method_block):
            continue
        argument = _arguments(call)[0]
        resource_calls = [
            node for node in _walk(argument)
            if node.type == "method_invocation" and _call_name(node, source) == "getResourceAsStream"
        ]
        if len(resource_calls) != 1:
            continue
        resource_name = _literal(_arguments(resource_calls[0])[0] if _arguments(resource_calls[0]) else None, source)
        resource_path = _resolve_resource(resource_name, resources) if resource_name else None
        if owner and resource_path:
            loaded[owner] = (resource_path, resources[resource_path], call.start_byte, _block(call))
    return loaded


def _property_value(
    call: Node,
    source: bytes,
    loaded: dict[str, tuple[str, dict[str, tuple[str, int]], int, Node | None]],
) -> tuple[str, str, int, str] | None:
    if call.type != "method_invocation" or _call_name(call, source) != "getProperty":
        return None
    owner = _receiver(call, source)
    key = _literal(_arguments(call)[0] if _arguments(call) else None, source)
    if not owner or key is None or owner not in loaded:
        return None
    resource_path, values, loaded_at, loaded_block = loaded[owner]
    if loaded_at >= call.start_byte or key not in values or _block(call) != loaded_block:
        return None
    if _is_controlled(call, loaded_block):
        return None
    value, config_line = values[key]

    method_body = call
    while method_body is not None and method_body.type != "method_declaration" and method_body.type != "constructor_declaration":
        method_body = method_body.parent
    body = method_body.child_by_field_name("body") if method_body is not None else None
    for later in _walk(body) if body is not None else ():
        if later.type != "method_invocation" or not (loaded_at < later.start_byte < call.start_byte):
            continue
        args = _arguments(later)
        owner_name = owner.rsplit(".", 1)[-1]
        if any(
            any(node.type == "identifier" and _text(source, node) == owner_name for node in _walk(argument))
            for argument in args
        ):
            return None
        if _receiver(later, source) != owner:
            continue
        method_name = _call_name(later, source)
        if method_name in {"setProperty", "put"}:
            if _block(later) != loaded_block or _is_controlled(later, loaded_block):
                # A conditional setter may or may not replace the loaded value.
                # Keep the original configured value as a possible path.
                continue
            changed_key = _literal(args[0] if args else None, source)
            if changed_key is None:
                return None
            if changed_key == key:
                changed_value = _literal(args[1] if len(args) > 1 else None, source)
                if changed_value is None:
                    return None
                value = changed_value
                config_line = later.start_point.row + 1
        elif method_name == "load":
            return None
        elif method_name not in {
            "getProperty", "get", "contains", "containsKey", "containsValue", "size",
            "isEmpty", "propertyNames", "stringPropertyNames", "elements", "keys", "entrySet", "values",
        }:
            return None

    for assignment in _walk(body) if body is not None else ():
        if assignment.type not in {"variable_declarator", "assignment_expression"}:
            continue
        if not (loaded_at < assignment.start_byte < call.start_byte):
            continue
        target = (
            assignment.child_by_field_name("name")
            if assignment.type == "variable_declarator"
            else assignment.child_by_field_name("left")
        )
        if target is not None and _text(source, target).strip() == owner:
            return None
    return value, resource_path, config_line, key


def _finding(relative: str, sink_line: int, resource: str, config_line: int, key: str, value: str) -> dict:
    return {
        "tool": "aletheore_configured_crypto",
        "rule_id": "java-configured-weak-message-digest",
        "rule_name": "Java MessageDigest uses a weak bundled algorithm",
        "severity": "warning",
        "type": "security",
        "category": "security",
        "cwe": ["CWE-328"],
        "confidence": "MEDIUM",
        "path": relative,
        "line": sink_line,
        "message": f"MessageDigest resolves to {value} from bundled properties {resource}:{config_line}; use SHA-256 or a stronger digest.",
        "evidence": {
            "source": {"path": resource, "line": config_line, "property": key, "value": value},
            "sink": {"path": relative, "line": sink_line, "api": "MessageDigest.getInstance"},
        },
    }


def _java_findings(source: bytes, relative: str, resources: dict[str, dict[str, tuple[str, int]]]) -> tuple[list[dict], str | None]:
    tree = Parser(_JAVA).parse(source)
    if tree.root_node.has_error:
        return [], "Java source did not parse cleanly"
    findings: list[dict] = []
    seen: set[tuple[int, str, str]] = set()
    for method in (node for node in _walk(tree.root_node) if node.type in {"method_declaration", "constructor_declaration"}):
        loaded = _loaded_resource(method, source, resources)
        if not loaded:
            continue
        body = method.child_by_field_name("body")
        if body is None:
            continue
        assignments = [node for node in _walk(body) if node.type in {"variable_declarator", "assignment_expression"}]
        for call in (node for node in _walk(body) if node.type == "method_invocation" and _call_name(node, source) == "getInstance"):
            if _receiver(call, source).rsplit(".", 1)[-1] != "MessageDigest":
                continue
            if _is_controlled(call, body):
                continue
            args = _arguments(call)
            if not args:
                continue
            algorithm = args[0]
            property_call: Node | None = algorithm if algorithm.type == "method_invocation" else None
            if algorithm.type == "identifier":
                name = _text(source, algorithm)
                declarations = []
                for assignment in assignments:
                    if assignment.start_byte >= call.start_byte or _block(assignment) != _block(call):
                        continue
                    if assignment.type == "variable_declarator":
                        target = assignment.child_by_field_name("name")
                        value_node = assignment.child_by_field_name("value")
                    else:
                        target = assignment.child_by_field_name("left")
                        value_node = assignment.child_by_field_name("right")
                    if target is None or _text(source, target).strip() != name or value_node is None:
                        continue
                    if value_node.type == "method_invocation" and _call_name(value_node, source) == "getProperty":
                        declarations.append(value_node)
                    elif value_node.start_byte < call.start_byte:
                        declarations = []
                if len(declarations) == 1:
                    property_call = declarations[0]
            if property_call is None or _block(property_call) != _block(call):
                continue
            resolved = _property_value(property_call, source, loaded)
            if resolved is None:
                continue
            value, resource_path, config_line, key = resolved
            if value.strip().casefold() not in _WEAK_DIGESTS:
                continue
            identity = (call.start_point.row + 1, resource_path, key)
            if identity in seen:
                continue
            seen.add(identity)
            findings.append(_finding(relative, identity[0], resource_path, config_line, key, value.strip()))
    return findings, None


def _analyze(path: Path, relative: str, resources: dict[str, dict[str, tuple[str, int]]]) -> tuple[list[dict], str | None]:
    source = read_bytes_or_none(path, max_bytes=_MAX_SOURCE_BYTES)
    if source is None:
        return [], "Java source could not be read or exceeded the size limit"
    return _java_findings(source, relative, resources)


def check_configured_weak_hashes(repo_path: Path) -> dict:
    """Find Java digest sinks whose loaded classpath resource pins a weak hash."""
    repo = Path(repo_path).resolve()
    files = list(_iter_source_files(repo))
    java_files = [path for path in files if path.suffix.casefold() == ".java"]
    property_files = [path for path in files if path.suffix.casefold() == ".properties"]
    if len(java_files) > _MAX_JAVA_FILES:
        return {"checked": False, "reason": f"configured weak-hash scan exceeded {_MAX_JAVA_FILES} Java files", "findings": []}
    if len(property_files) > _MAX_PROPERTY_FILES:
        return {"checked": False, "reason": f"configured weak-hash scan exceeded {_MAX_PROPERTY_FILES} properties files", "findings": []}

    raw_resources: dict[str, tuple[Path, str]] = {}
    for path in property_files:
        relative = path.relative_to(repo).as_posix()
        raw_resources[relative] = (path, relative)
    resources: dict[str, dict[str, tuple[str, int]]] = {}
    skipped: list[str] = []
    dependency_files: list[str] = []
    total_property_bytes = 0
    for relative, (path, _name) in raw_resources.items():
        data = read_bytes_or_none(path, max_bytes=_MAX_PROPERTY_BYTES)
        if data is None:
            skipped.append(f"{relative}: properties resource could not be read or exceeded the size limit")
            continue
        if total_property_bytes + len(data) > _MAX_TOTAL_PROPERTY_BYTES:
            skipped.append(f"{relative}: properties scan reached the {_MAX_TOTAL_PROPERTY_BYTES}-byte total limit")
            continue
        total_property_bytes += len(data)
        resources[relative] = _parse_properties(data)
        dependency_files.append(str(path))

    jobs = [(path, path.relative_to(repo).as_posix()) for path in java_files]

    def analyze(path: Path, relative: str):
        return _analyze(path, relative, resources)

    result = cached_findings(
        repo,
        kind="static_configured_weak_hashes",
        module_file=__file__,
        jobs=jobs,
        analyze=analyze,
        failure_label="configured weak-hash",
        dependency_files=tuple(dependency_files),
    )
    result["tools_skipped"].extend(skipped)
    return result
