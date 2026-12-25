"""Native checks for explicitly weakened SAML validation configuration."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_kotlin
import tree_sitter_php
import tree_sitter_ruby
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files
from aletheore.static_analysis.native_file_cache import cached_findings

_JAVA = Language(tree_sitter_java.language())
_KOTLIN = Language(tree_sitter_kotlin.language())
_JS = Language(tree_sitter_javascript.language())
_TS = Language(tree_sitter_typescript.language_typescript())
_TSX = Language(tree_sitter_typescript.language_tsx())
_PHP = Language(tree_sitter_php.language_php())
_RUBY = Language(tree_sitter_ruby.language())
_JS_EXTENSIONS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
_JAVA_SAML_METHODS = {"setSignatureRequired", "setSignaturesRequired", "setWantAssertionsSigned"}


def _finding(relative: str, line: int, rule_id: str) -> dict:
    cwe = "CWE-352" if rule_id == "javascript-saml-inresponse-to-disabled" else "CWE-347"
    return {
        "tool": "aletheore_saml",
        "rule_id": rule_id,
        "rule_name": "SAML validation is explicitly weakened",
        "severity": "info",
        "type": "security",
        "category": "security",
        "cwe": [cwe],
        "confidence": "MEDIUM",
        "path": relative,
        "line": line,
        "message": "SAML validation is explicitly weakened; require signature, response-correlation, and strict message validation appropriate to the configured flow.",
    }


def _text(source: bytes, node: Node | None) -> str:
    return "" if node is None else source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(root: Node):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def _python_findings(source: str, relative: str) -> tuple[list[dict], str | None]:
    try:
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, RecursionError, ValueError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"
    def disables_strict(value: ast.AST) -> bool:
        return isinstance(value, ast.Dict) and any(
            isinstance(key, ast.Constant) and key.value == "strict"
            and isinstance(item, ast.Constant) and item.value is False
            for key, item in zip(value.keys, value.values)
        )

    scope_by_node: dict[int, tuple[int, ...]] = {}

    def record_scopes(node: ast.AST, scopes: tuple[int, ...] = ()) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            scopes = (*scopes, id(node))
        scope_by_node[id(node)] = scopes
        for child in ast.iter_child_nodes(node):
            record_scopes(child, scopes)

    record_scopes(tree)

    assignments = sorted(
        (node for node in ast.walk(tree) if isinstance(node, (ast.Assign, ast.AnnAssign))),
        key=lambda node: (node.lineno, node.col_offset),
    )
    variable_states: dict[tuple[tuple[int, ...], str], list[tuple[tuple[int, int], bool]]] = {}
    for assignment in assignments:
        value = assignment.value
        if value is None:
            continue
        targets = assignment.targets if isinstance(assignment, ast.Assign) else [assignment.target]
        scope = scope_by_node.get(id(assignment), ())
        for target in targets:
            if not isinstance(target, ast.Name):
                continue
            state = disables_strict(value)
            if isinstance(value, ast.Name):
                prior = [flag for position, flag in variable_states.get((scope, value.id), [])
                         if position < (assignment.lineno, assignment.col_offset)]
                state = prior[-1] if prior else False
            variable_states.setdefault((scope, target.id), []).append(
                ((assignment.lineno, assignment.col_offset), state)
            )

    def variable_is_unsafe(name: str, before: tuple[int, int], scope: tuple[int, ...]) -> bool:
        prior = [flag for position, flag in variable_states.get((scope, name), []) if position < before]
        return prior[-1] if prior else False

    findings = []
    calls = sorted((node for node in ast.walk(tree) if isinstance(node, ast.Call)),
                   key=lambda node: (node.lineno, node.col_offset))
    for node in calls:
        function = node.func
        name = function.id if isinstance(function, ast.Name) else function.attr if isinstance(function, ast.Attribute) else ""
        if name != "OneLogin_Saml2_Settings" or not node.args:
            continue
        arg = node.args[0]
        disabled = (
            variable_is_unsafe(arg.id, (node.lineno, node.col_offset), scope_by_node.get(id(node), ()))
            if isinstance(arg, ast.Name) else disables_strict(arg)
        )
        if disabled:
            findings.append(_finding(relative, node.lineno, "python-saml-strict-validation-disabled"))
    return findings, None


def _jvm_findings(source: bytes, relative: str, language: Language) -> tuple[list[dict], str | None]:
    tree = Parser(language).parse(source)
    if tree.root_node.has_error:
        return [], "JVM source did not parse cleanly"
    findings = []
    for node in _walk(tree.root_node):
        if node.type not in {"method_invocation", "call_expression"}:
            continue
        name = _text(source, node.child_by_field_name("name"))
        args = node.child_by_field_name("arguments")
        if node.type == "call_expression":
            callee = node.child_by_field_name("function") or (node.named_children[0] if node.named_children else None)
            name = _text(source, callee).rsplit(".", 1)[-1]
            args = node.child_by_field_name("arguments") or (node.named_children[1] if len(node.named_children) > 1 else None)
        values = args.named_children if args is not None else []
        if name not in _JAVA_SAML_METHODS or not values:
            continue
        value = _text(source, values[-1]).strip()
        aliases = _jvm_boolean_aliases_before(node, source, language)
        explicitly_disabled = value == "false" or (value.isidentifier() and aliases.get(value) is False)
        if explicitly_disabled:
            findings.append(_finding(relative, node.start_point.row + 1, "java-saml-signature-validation-disabled"))
    return findings, None


def _jvm_boolean_aliases_before(call: Node, source: bytes, language: Language) -> dict[str, bool]:
    """Resolve local literal booleans without carrying values across uncertain writes."""
    block = call.parent
    while block is not None and block.type != "block":
        block = block.parent
    if block is None:
        return {}

    aliases: dict[str, bool] = {}

    def boolean_value(node: Node | None) -> bool | None:
        text = _text(source, node).strip()
        return False if text == "false" else True if text == "true" else None

    for statement in block.named_children:
        if statement.start_byte >= call.start_byte:
            break
        if language == _JAVA and statement.type == "local_variable_declaration":
            for declaration in (item for item in _walk(statement) if item.type == "variable_declarator"):
                name = declaration.child_by_field_name("name")
                value = declaration.child_by_field_name("value")
                if name is not None:
                    resolved = boolean_value(value)
                    if resolved is None:
                        aliases.pop(_text(source, name), None)
                    else:
                        aliases[_text(source, name)] = resolved
        elif language == _KOTLIN and statement.type == "property_declaration":
            declaration = next((item for item in _walk(statement) if item.type == "variable_declaration"), None)
            name = declaration.named_children[0] if declaration is not None and declaration.named_children else None
            value = next((item for item in statement.named_children if item.type != "variable_declaration"), None)
            if name is not None:
                resolved = boolean_value(value)
                if resolved is None:
                    aliases.pop(_text(source, name), None)
                else:
                    aliases[_text(source, name)] = resolved

        assignments = [item for item in _walk(statement) if item.type in {"assignment_expression", "assignment"}]
        for assignment in assignments:
            left = assignment.child_by_field_name("left")
            right = assignment.child_by_field_name("right")
            if left is None or right is None:
                children = assignment.named_children
                left = children[0] if children else None
                right = children[1] if len(children) > 1 else None
            if left is None or left.type != "identifier":
                continue
            name = _text(source, left)
            # A direct, unconditional literal write has a known value. Writes
            # nested in branches or other expressions invalidate that proof.
            direct = (
                statement.type == "expression_statement"
                and assignment.parent is statement
            )
            resolved = boolean_value(right) if direct else None
            if resolved is None:
                aliases.pop(name, None)
            else:
                aliases[name] = resolved
    return aliases


def _javascript_findings(source: bytes, relative: str, language: Language) -> tuple[list[dict], str | None]:
    tree = Parser(language).parse(source)
    if tree.root_node.has_error:
        return [], "JavaScript/TypeScript source did not parse cleanly"
    findings = []
    for node in _walk(tree.root_node):
        if node.type != "pair":
            continue
        key = _text(source, node.child_by_field_name("key")).strip("\"' `")
        value = _text(source, node.child_by_field_name("value")).strip("\"' `")
        if key == "validateInResponseTo" and value.casefold() == "never":
            findings.append(_finding(relative, node.start_point.row + 1, "javascript-saml-inresponse-to-disabled"))
    return findings, None


def _php_findings(source: bytes, relative: str) -> tuple[list[dict], str | None]:
    tree = Parser(_PHP).parse(source)
    if tree.root_node.has_error:
        return [], "PHP source did not parse cleanly"

    def is_saml_class(node: Node) -> bool:
        class_name = _text(source, node.named_children[0] if node.named_children else None)
        normalized = re.sub(r"[^a-z0-9]", "", class_name.casefold())
        return normalized in {"oneloginsaml2settings", "oneloginsaml2auth"}

    def config_array(node: Node) -> Node | None:
        args = next((child for child in node.named_children if child.type == "arguments"), None)
        values = args.named_children if args is not None else []
        return next((arg.named_children[0] for arg in values if arg.named_children), None)

    def has_disabled_strict(config: Node | None) -> bool:
        if config is None or config.type not in {"array_creation_expression", "array"}:
            return False
        for item in config.named_children:
            if item.type != "array_element_initializer" or len(item.named_children) < 2:
                continue
            key = _text(source, item.named_children[-2]).strip("\"' ")
            value = _text(source, item.named_children[-1]).strip().casefold()
            if key == "strict" and value == "false":
                return True
        return False

    assignments = sorted(
        (node for node in _walk(tree.root_node) if node.type == "assignment_expression"),
        key=lambda node: node.start_byte,
    )
    variable_states: dict[str, list[tuple[int, bool]]] = {}
    for node in assignments:
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        if left is None or right is None or left.type != "variable_name":
            continue
        name = _text(source, left).lstrip("$")
        creation = next((item for item in _walk(right)
                         if item.type == "object_creation_expression" and is_saml_class(item)), None)
        if creation is not None:
            unsafe = has_disabled_strict(config_array(creation))
        elif right.type == "variable_name":
            alias = _text(source, right).lstrip("$")
            previous = [state for position, state in variable_states.get(alias, []) if position < node.start_byte]
            unsafe = previous[-1] if previous else False
        else:
            unsafe = False
        variable_states.setdefault(name, []).append((node.start_byte, unsafe))

    def variable_is_unsafe(name: str, before: int) -> bool:
        previous = [state for position, state in variable_states.get(name, []) if position < before]
        return previous[-1] if previous else False

    findings = []
    for node in _walk(tree.root_node):
        if node.type != "object_creation_expression" or not is_saml_class(node):
            continue
        config = config_array(node)
        disabled = has_disabled_strict(config)
        if config is not None and config.type == "variable_name":
            disabled = variable_is_unsafe(_text(source, config).lstrip("$"), node.start_byte)
        if disabled:
            findings.append(_finding(relative, node.start_point.row + 1, "php-saml-strict-validation-disabled"))
    return findings, None


def _ruby_findings(source: bytes, relative: str) -> tuple[list[dict], str | None]:
    tree = Parser(_RUBY).parse(source)
    if tree.root_node.has_error:
        return [], "Ruby source did not parse cleanly"
    findings = []
    for node in _walk(tree.root_node):
        if node.type != "assignment" or len(node.named_children) < 2:
            continue
        left, right = (_text(source, child) for child in node.named_children[:2])
        if re.search(r"\.security\s*\[\s*(?::soft|[\"']soft[\"'])\s*\]$", left) and right.strip() == "true":
            findings.append(_finding(relative, node.start_point.row + 1, "ruby-saml-soft-signature-validation"))
    return findings, None


def _analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_bytes_or_none(path)
    if source is None:
        return [], "source file could not be read"
    suffix = path.suffix.lower()
    if suffix == ".py":
        return _python_findings(source.decode("utf-8", errors="replace"), relative)
    if suffix == ".java":
        return _jvm_findings(source, relative, _JAVA)
    if suffix in {".kt", ".kts"}:
        return _jvm_findings(source, relative, _KOTLIN)
    if suffix in _JS_EXTENSIONS:
        lang = _TSX if suffix == ".tsx" else _TS if suffix in {".ts", ".mts", ".cts"} else _JS
        return _javascript_findings(source, relative, lang)
    if suffix == ".php":
        return _php_findings(source, relative)
    if suffix == ".rb":
        return _ruby_findings(source, relative)
    return [], None


def check_saml_security_settings(repo_path: Path) -> dict:
    """Find directly configured SAML validation bypasses through native parsers."""
    repo = Path(repo_path).resolve()
    suffixes = _JS_EXTENSIONS | {".py", ".java", ".kt", ".kts", ".php", ".rb"}
    jobs = [(path, path.relative_to(repo).as_posix()) for path in _iter_source_files(repo)
            if path.suffix.lower() in suffixes]
    return cached_findings(
        repo, kind="static_saml_security_settings", module_file=__file__, jobs=jobs,
        analyze=_analyze, failure_label="SAML security setting",
    )
