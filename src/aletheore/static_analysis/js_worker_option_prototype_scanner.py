"""Native hints for prototype-polluted options forwarded into Node workers."""

from __future__ import annotations

from pathlib import Path

import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files

_JS = Language(tree_sitter_javascript.language())
_TS = Language(tree_sitter_typescript.language_typescript())
_TSX = Language(tree_sitter_typescript.language_tsx())
_EXTENSIONS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
_SENSITIVE_WORKER_OPTIONS = {"execArgv", "env"}
_RELEVANT_MARKERS = (b"worker_threads", b"Worker", b"execArgv", b"NODE_OPTIONS")


def _text(source: bytes, node: Node | None) -> str:
    return "" if node is None else source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(root: Node):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def _member_chain(node: Node | None, source: bytes) -> str:
    if node is None:
        return ""
    if node.type in {"identifier", "this", "super", "property_identifier", "private_property_identifier"}:
        return _text(source, node)
    if node.type in {"member_expression", "subscript_expression", "optional_member_expression"}:
        children = node.named_children
        if len(children) >= 2:
            return f"{_member_chain(children[0], source)}.{_member_chain(children[-1], source)}"
    return _text(source, node).strip()


def _args(call: Node) -> list[Node]:
    arguments = call.child_by_field_name("arguments")
    return arguments.named_children if arguments is not None else []


def _imported_workers(root: Node, source: bytes) -> set[str]:
    names: set[str] = set()
    for node in _walk(root):
        if node.type != "import_statement" or "worker_threads" not in _text(source, node):
            continue
        for item in _walk(node):
            if item.type != "import_specifier":
                continue
            value = _text(source, item).replace("type ", "").strip()
            parts = [part.strip() for part in value.split(" as ", 1)]
            if parts[0] == "Worker":
                names.add(parts[-1])
    return names


def _class_methods(class_node: Node) -> list[Node]:
    body = class_node.child_by_field_name("body")
    return [node for node in body.named_children if node.type == "method_definition"] if body is not None else []


def _method_name(method: Node, source: bytes) -> str:
    return _text(source, method.child_by_field_name("name"))


def _parameter_names(method: Node, source: bytes) -> list[str]:
    parameters = method.child_by_field_name("parameters")
    if parameters is None:
        return []
    names: list[str] = []
    for item in parameters.named_children:
        if item.type == "identifier":
            names.append(_text(source, item))
        elif item.type in {"required_parameter", "optional_parameter", "rest_parameter"}:
            child = item.child_by_field_name("pattern") or (item.named_children[0] if item.named_children else None)
            if child is not None and child.type == "identifier":
                names.append(_text(source, child))
    return names


def _worker_forwarder_classes(root: Node, source: bytes, worker_names: set[str]) -> set[str]:
    classes: set[str] = set()
    if not worker_names:
        return classes
    for class_node in _walk(root):
        if class_node.type not in {"class_declaration", "class"}:
            continue
        for method in _class_methods(class_node):
            if _method_name(method, source) != "initialize":
                continue
            params = _parameter_names(method, source)
            if not params:
                continue
            for node in _walk(method):
                if node.type != "new_expression":
                    continue
                constructor = node.child_by_field_name("constructor")
                args = _args(node)
                if constructor is None or _member_chain(constructor, source) not in worker_names or len(args) < 2:
                    continue
                if args[1].type == "identifier" and _text(source, args[1]) in params:
                    class_name = class_node.child_by_field_name("name")
                    if class_name is not None:
                        classes.add(_text(source, class_name))
    return classes


def _resolve_module_path(importer: str, module: str, available: set[str]) -> str | None:
    if not module.startswith("."):
        return None
    base = Path(importer).parent / module
    base = Path(str(base))
    candidates = [base.as_posix()]
    if base.suffix:
        fallbacks = {
            ".js": (".ts", ".tsx"),
            ".jsx": (".tsx",),
            ".mjs": (".mts", ".ts"),
            ".cjs": (".cts", ".ts"),
        }.get(base.suffix, ())
        candidates.extend(base.with_suffix(extension).as_posix() for extension in fallbacks)
    else:
        candidates.extend(
            base.with_suffix(extension).as_posix()
            for extension in (".ts", ".tsx", ".js", ".jsx", ".mts", ".cts", ".mjs", ".cjs")
        )
        candidates.extend(
            (base / f"index{extension}").as_posix()
            for extension in (".ts", ".tsx", ".js", ".jsx", ".mts", ".cts", ".mjs", ".cjs")
        )
    return next((candidate for candidate in candidates if candidate in available), None)


def _imported_worker_bindings(root: Node, source: bytes, importer: str, implementations: set[str]) -> set[str]:
    bindings: set[str] = set()
    for statement in _walk(root):
        if statement.type != "import_statement":
            continue
        module_node = statement.child_by_field_name("source")
        if module_node is None:
            continue
        module = _text(source, module_node).strip("'\"`")
        target = _resolve_module_path(importer, module, implementations)
        if target is None:
            continue
        clause = next((child for child in statement.named_children if child.type == "import_clause"), None)
        if clause is None:
            continue
        for item in clause.named_children:
            if item.type == "identifier":
                bindings.add(_text(source, item))
            elif item.type == "namespace_import":
                names = [child for child in item.named_children if child.type == "identifier"]
                if names:
                    bindings.add(_text(source, names[-1]))
            elif item.type == "named_imports":
                for specifier in item.named_children:
                    if specifier.type != "import_specifier":
                        continue
                    pieces = _text(source, specifier).replace("type ", "").split(" as ", 1)
                    bindings.add(pieces[-1].strip())
    return bindings


def _new_worker_instances(method: Node, source: bytes, worker_bindings: set[str]) -> set[str]:
    instances: set[str] = set()
    for node in _walk(method):
        if node.type == "variable_declarator":
            target = node.child_by_field_name("name")
            value = node.child_by_field_name("value")
        elif node.type == "assignment_expression":
            target = node.child_by_field_name("left")
            value = node.child_by_field_name("right")
        else:
            continue
        if target is None or value is None:
            continue
        receiver = _member_chain(target, source)
        constructed = any(
            child.type == "new_expression"
            and child.child_by_field_name("constructor") is not None
            and _member_chain(child.child_by_field_name("constructor"), source) in worker_bindings
            for child in _walk(value)
        )
        if constructed:
            instances.add(receiver)
        else:
            instances.discard(receiver)
    return instances


def _is_null_prototype(node: Node, source: bytes) -> bool:
    if node.type == "call_expression":
        callee = node.child_by_field_name("function")
        args = _args(node)
        name = _member_chain(callee, source)
        if name == "Object.create" and args and _text(source, args[0]).strip() == "null":
            return True
        if name == "Object.assign" and args and _is_null_prototype(args[0], source):
            return True
    if node.type == "object":
        return any(
            pair.type == "pair"
            and _text(source, pair.child_by_field_name("key")).strip("'\"`") == "__proto__"
            and _text(source, pair.child_by_field_name("value")).strip() == "null"
            for pair in node.named_children
        )
    return False


def _inside_conditional(node: Node) -> bool:
    current = node.parent
    while current is not None:
        if current.type in {
            "if_statement", "switch_statement", "ternary_expression", "try_statement",
            "for_statement", "for_in_statement", "while_statement", "do_statement",
        }:
            return True
        current = current.parent
    return False


def _class_options_assignments(class_node: Node, source: bytes) -> list[tuple[str, int]]:
    unsafe: tuple[str, int] | None = None
    for method in _class_methods(class_node):
        if _method_name(method, source) != "constructor":
            continue
        for node in _walk(method):
            if node.type != "assignment_expression":
                continue
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if _member_chain(left, source) != "this.options" or right is None:
                continue
            if _is_null_prototype(right, source):
                if not _inside_conditional(node):
                    unsafe = None
                continue
            if right.type == "object" and any(child.type == "spread_element" for child in right.named_children):
                unsafe = ("this.options", node.start_point.row + 1)
            elif not _inside_conditional(node):
                unsafe = None
    return [unsafe] if unsafe is not None else []


def _forwards_sensitive_option(class_node: Node, source: bytes, receiver: str, worker_bindings: set[str]) -> set[str]:
    fields: set[str] = set()
    for method in _class_methods(class_node):
        worker_instances = _new_worker_instances(method, source, worker_bindings)
        if not worker_instances:
            continue
        for node in _walk(method):
            if node.type != "call_expression":
                continue
            callee = node.child_by_field_name("function")
            if callee is None or not _member_chain(callee, source).endswith(".initialize"):
                continue
            worker_receiver = _member_chain(callee, source).removesuffix(".initialize")
            if worker_receiver not in worker_instances:
                continue
            for arg in _args(node):
                if arg.type != "object":
                    continue
                for pair in arg.named_children:
                    if pair.type != "pair":
                        continue
                    key = _text(source, pair.child_by_field_name("key")).strip("'\"`")
                    value = pair.child_by_field_name("value")
                    if key in _SENSITIVE_WORKER_OPTIONS and _member_chain(value, source) == f"{receiver}.{key}":
                        fields.add(key)
    return fields


def check_worker_option_prototype_gadgets(repo_path: Path) -> dict:
    """Find spread-built option objects feeding inherited Node worker options."""
    repo = Path(repo_path).resolve()
    sources: dict[str, tuple[Path, bytes, Node]] = {}
    skipped: list[str] = []
    paths = [path for path in _iter_source_files(repo) if path.suffix.lower() in _EXTENSIONS]
    for path in paths:
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append(f"{path.relative_to(repo).as_posix()}: source could not be read")
            continue
        if not any(marker in source for marker in _RELEVANT_MARKERS):
            continue
        extension = path.suffix.lower()
        language = _TSX if extension == ".tsx" else _TS if extension in {".ts", ".mts", ".cts"} else _JS
        tree = Parser(language).parse(source)
        if tree.root_node.has_error:
            skipped.append(f"{path.relative_to(repo).as_posix()}: JavaScript or TypeScript source did not parse cleanly")
            continue
        sources[path.relative_to(repo).as_posix()] = (path, source, tree.root_node)

    worker_classes_by_file: dict[str, set[str]] = {}
    for relative, (_path, source, root) in sources.items():
        classes = _worker_forwarder_classes(root, source, _imported_workers(root, source))
        if classes:
            worker_classes_by_file[relative] = classes
    worker_implementations = set(worker_classes_by_file)

    findings: list[dict] = []
    for relative, (path, source, root) in sources.items():
        worker_bindings = worker_classes_by_file.get(relative, set()) | _imported_worker_bindings(
            root, source, relative, worker_implementations
        )
        if not worker_bindings:
            continue
        for class_node in _walk(root):
            if class_node.type not in {"class_declaration", "class"}:
                continue
            for receiver, line in _class_options_assignments(class_node, source):
                fields = _forwards_sensitive_option(class_node, source, receiver, worker_bindings)
                if fields:
                    findings.append({
                        "tool": "aletheore_worker_option_prototype",
                        "rule_id": "javascript-worker-option-prototype-gadget",
                        "rule_name": "Plain-prototype options flow into Node worker startup",
                        "severity": "info",
                        "type": "security",
                        "category": "security",
                        "cwe": ["CWE-1321"],
                        "confidence": "LOW",
                        "path": relative,
                        "line": line,
                        "message": "This spread-built options object inherits Object.prototype, and sensitive worker startup fields are read from it and forwarded to worker initialization. A prototype-pollution source could materialize inherited execArgv or env values; use a null-prototype options object or own-property checks.",
                        "evidence": {"forwarded_options": sorted(fields), "node_worker_wrapper_present": True},
                    })
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
