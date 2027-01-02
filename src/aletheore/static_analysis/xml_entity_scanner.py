"""Native checks for parser settings that enable XML external entities."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import tree_sitter_c
import tree_sitter_c_sharp
import tree_sitter_cpp
import tree_sitter_go
import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_kotlin
import tree_sitter_php
import tree_sitter_ruby
import tree_sitter_swift
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files
from aletheore.static_analysis.native_file_cache import cached_findings

_JAVA = Language(tree_sitter_java.language())
_KOTLIN = Language(tree_sitter_kotlin.language())
_CSHARP = Language(tree_sitter_c_sharp.language())
_PHP = Language(tree_sitter_php.language_php())
_RUBY = Language(tree_sitter_ruby.language())
_JS = Language(tree_sitter_javascript.language())
_TS = Language(tree_sitter_typescript.language_typescript())
_TSX = Language(tree_sitter_typescript.language_tsx())
_SWIFT = Language(tree_sitter_swift.language())
_C = Language(tree_sitter_c.language())
_CPP = Language(tree_sitter_cpp.language())
_GO = Language(tree_sitter_go.language())
_JS_EXTENSIONS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
_JAVA_FEATURES = (
    "external-general-entities",
    "external-parameter-entities",
    "load-external-dtd",
    "isSupportingExternalEntities",
    "supportDTD",
    "IS_SUPPORTING_EXTERNAL_ENTITIES",
    "SUPPORT_DTD",
)
_RUBY_OPTIONS = {"NOENT", "DTDLOAD", "DTDATTR", "DTDVALID"}
_GO_XML_UNSAFE_FLAGS = re.compile(r"\bXMLParse(?:NoEnt|DTDLoad|DTDAttr|DTDValid)\b")
_GO_XML_KNOWN_FLAGS = re.compile(r"\bXMLParse[A-Za-z0-9_]+\b")


def _finding(relative: str, line: int, language: str) -> dict:
    high = language in {"python", "java", "kotlin", "php", "javascript", "typescript", "swift"}
    low = language == "go"
    return {
        "tool": "aletheore_xml_entity",
        "rule_id": {
            "python": "python-xml-external-entities-enabled",
            "java": "java-xml-entity-expansion-enabled",
            "kotlin": "kotlin-xml-entity-expansion-enabled",
            "csharp": "csharp-xml-entity-expansion-enabled",
            "php": "php-xml-entity-expansion-enabled",
            "ruby": "ruby-xml-entity-expansion-enabled",
            "javascript": "javascript-xml-external-entities-enabled",
            "typescript": "javascript-xml-external-entities-enabled",
            "swift": "swift-xml-external-entities-enabled",
            "c": "c-xml-external-entities-enabled",
            "cpp": "cpp-xml-external-entities-enabled",
            "go": "go-xml-external-entities-enabled",
        }[language],
        "rule_name": "XML parser enables external entity processing",
        "severity": "warning" if high else "info",
        "type": "security",
        "category": "security",
        "cwe": ["CWE-611"],
        "confidence": "HIGH" if high else "LOW" if low else "MEDIUM",
        "path": relative,
        "line": line,
        "message": "This XML parser setting enables DTD or external-entity processing. Disable it when parsing untrusted XML.",
    }


def _python_findings(source: str, relative: str) -> tuple[list[dict], str | None]:
    try:
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, RecursionError, ValueError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"
    findings = []
    enabled_uris = {
        "http://xml.org/sax/features/external-general-entities",
        "http://xml.org/sax/features/external-parameter-entities",
        "http://apache.org/xml/features/nonvalidating/load-external-dtd",
    }
    for node in (item for item in ast.walk(tree) if isinstance(item, ast.Call)):
        function = node.func
        method = function.attr if isinstance(function, ast.Attribute) else function.id if isinstance(function, ast.Name) else ""
        if method == "XMLParser":
            if any(
                keyword.arg in {"resolve_entities", "load_dtd"}
                and isinstance(keyword.value, ast.Constant)
                and keyword.value.value is True
                for keyword in node.keywords
            ):
                findings.append(_finding(relative, node.lineno, "python"))
        elif method == "setFeature" and len(node.args) >= 2:
            feature, enabled = node.args[:2]
            feature_name = feature.value if isinstance(feature, ast.Constant) and isinstance(feature.value, str) else (
                feature.id if isinstance(feature, ast.Name) else ""
            )
            if feature_name in enabled_uris or feature_name in {"feature_external_ges", "feature_external_pes"}:
                if isinstance(enabled, ast.Constant) and enabled.value is True:
                    findings.append(_finding(relative, node.lineno, "python"))
    return findings, None


def _text(source: bytes, node: Node | None) -> str:
    return "" if node is None else source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(root: Node):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def _jvm_string_literal(value: str) -> str | None:
    literal = value.strip()
    if len(literal) >= 2 and literal[0] in {"'", '"'} and literal[-1] == literal[0]:
        return literal[1:-1]
    return None


def _jvm_string_aliases_before(call: Node, source: bytes, language: str) -> dict[str, str]:
    block_type = "block"
    ancestor = call.parent
    while ancestor is not None and ancestor.type != block_type:
        ancestor = ancestor.parent
    if ancestor is None:
        return {}

    aliases: dict[str, str] = {}

    def assign(name_node: Node | None, value_node: Node | None) -> None:
        if name_node is None:
            return
        name = _text(source, name_node).strip()
        value = _text(source, value_node).strip() if value_node is not None else ""
        literal = _jvm_string_literal(value)
        if literal is None and value in aliases:
            literal = aliases[value]
        if literal is None:
            aliases.pop(name, None)
        else:
            aliases[name] = literal

    for statement in ancestor.named_children:
        if statement.start_byte >= call.start_byte:
            break
        if language == "java" and statement.type == "local_variable_declaration":
            declarators = [node for node in statement.named_children if node.type == "variable_declarator"]
            for declarator in declarators:
                assign(declarator.child_by_field_name("name"), declarator.child_by_field_name("value"))
        elif language == "kotlin" and statement.type == "property_declaration":
            variable = next((node for node in _walk(statement) if node.type == "variable_declaration"), None)
            value = next((node for node in statement.named_children if node.type == "string_literal"), None)
            name = variable.named_children[0] if variable is not None and variable.named_children else None
            assign(name, value)
        elif language == "java" and statement.type == "expression_statement":
            for assignment in _walk(statement):
                if assignment.type == "assignment_expression":
                    assign(assignment.child_by_field_name("left"), assignment.child_by_field_name("right"))
        elif language == "kotlin" and statement.type == "assignment":
            assign(statement.child_by_field_name("left"), statement.child_by_field_name("right"))
    return aliases


def _java_external_access_enabled(key: str, value: str, aliases: dict[str, str]) -> bool:
    normalized_key = re.sub(r"\s+", "", key).casefold()
    is_external_access_property = any(
        name in normalized_key
        for name in ("access_external_dtd", "access_external_schema", "accessexternaldtd", "accessexternalschema")
    )
    literal = _jvm_string_literal(value)
    if literal is None:
        literal = aliases.get(value.strip())
    if not is_external_access_property or literal is None:
        return False
    return bool(literal.strip())


def _java_findings(source: bytes, relative: str) -> tuple[list[dict], str | None]:
    tree = Parser(_JAVA).parse(source)
    if tree.root_node.has_error:
        return [], "Java source did not parse cleanly"
    findings = []
    for node in _walk(tree.root_node):
        if node.type != "method_invocation":
            continue
        name = _text(source, node.child_by_field_name("name"))
        args = node.child_by_field_name("arguments")
        values = args.named_children if args is not None else []
        aliases = _jvm_string_aliases_before(node, source, "java") if name in {"setAttribute", "setProperty"} else {}
        if name == "setXIncludeAware" and values and _text(source, values[-1]).strip() == "true":
            findings.append(_finding(relative, node.start_point.row + 1, "java"))
        elif name in {"setFeature", "setProperty"} and len(values) >= 2:
            key = _text(source, values[0])
            enabled = _text(source, values[-1]).strip()
            if enabled == "true" and any(feature in key for feature in _JAVA_FEATURES):
                findings.append(_finding(relative, node.start_point.row + 1, "java"))
            elif name == "setProperty" and _java_external_access_enabled(key, enabled, aliases):
                findings.append(_finding(relative, node.start_point.row + 1, "java"))
        elif name == "setAttribute" and len(values) >= 2:
            if _java_external_access_enabled(_text(source, values[0]), _text(source, values[-1]), aliases):
                findings.append(_finding(relative, node.start_point.row + 1, "java"))
    return findings, None


def _kotlin_findings(source: bytes, relative: str) -> tuple[list[dict], str | None]:
    """Find explicitly enabled external XML entities in Kotlin/JVM code."""
    tree = Parser(_KOTLIN).parse(source)
    if tree.root_node.has_error:
        return [], "Kotlin source did not parse cleanly"
    findings = []
    for node in _walk(tree.root_node):
        if node.type != "call_expression":
            continue
        callee = node.child_by_field_name("function") or (
            node.named_children[0] if node.named_children else None
        )
        arguments = node.child_by_field_name("arguments") or (
            node.named_children[1] if len(node.named_children) > 1 else None
        )
        if callee is None or arguments is None:
            continue
        method = _text(source, callee).rsplit(".", 1)[-1]
        values = arguments.named_children
        aliases = _jvm_string_aliases_before(node, source, "kotlin") if method in {"setAttribute", "setProperty"} else {}
        if method == "setXIncludeAware" and values and _text(source, values[-1]).strip() == "true":
            findings.append(_finding(relative, node.start_point.row + 1, "kotlin"))
            continue
        if method == "setAttribute" and len(values) >= 2:
            if _java_external_access_enabled(_text(source, values[0]), _text(source, values[-1]), aliases):
                findings.append(_finding(relative, node.start_point.row + 1, "kotlin"))
            continue
        if method == "setProperty" and len(values) >= 2 and _java_external_access_enabled(
            _text(source, values[0]), _text(source, values[-1]), aliases
        ):
            findings.append(_finding(relative, node.start_point.row + 1, "kotlin"))
        if method not in {"setFeature", "setProperty"} or len(values) < 2:
            continue
        key = _text(source, values[0]).strip()
        enabled = _text(source, values[-1]).strip()
        if enabled == "true" and any(feature in key for feature in _JAVA_FEATURES):
            findings.append(_finding(relative, node.start_point.row + 1, "kotlin"))
    return findings, None


def _csharp_findings(source: bytes, relative: str) -> tuple[list[dict], str | None]:
    tree = Parser(_CSHARP).parse(source)
    if tree.root_node.has_error:
        return [], "C# source did not parse cleanly"
    findings = []
    for node in _walk(tree.root_node):
        if node.type != "assignment_expression":
            continue
        left = _text(source, node.child_by_field_name("left"))
        right = _text(source, node.child_by_field_name("right"))
        if left.endswith(".DtdProcessing") and right.endswith(".DtdProcessing.Parse"):
            findings.append(_finding(relative, node.start_point.row + 1, "csharp"))
        elif left.endswith(".XmlResolver") and "XmlUrlResolver" in right:
            findings.append(_finding(relative, node.start_point.row + 1, "csharp"))
    return findings, None


def _php_findings(source: bytes, relative: str) -> tuple[list[dict], str | None]:
    tree = Parser(_PHP).parse(source)
    if tree.root_node.has_error:
        return [], "PHP source did not parse cleanly"
    findings = []
    for node in _walk(tree.root_node):
        if node.type not in {"function_call_expression", "member_call_expression"}:
            continue
        name_node = node.child_by_field_name("function") or node.child_by_field_name("name")
        name = _text(source, name_node).casefold()
        args = node.child_by_field_name("arguments")
        values = args.named_children if args is not None else []
        if name == "libxml_disable_entity_loader" and values and _text(source, values[0]).strip().casefold() == "false":
            findings.append(_finding(relative, node.start_point.row + 1, "php"))
        elif name in {"simplexml_load_string", "simplexml_load_file", "loadxml", "load"} and any(
            "LIBXML_NOENT" in _text(source, arg) or "LIBXML_DTDLOAD" in _text(source, arg)
            for arg in values
        ):
            findings.append(_finding(relative, node.start_point.row + 1, "php"))
    return findings, None


def _ruby_findings(source: bytes, relative: str) -> tuple[list[dict], str | None]:
    tree = Parser(_RUBY).parse(source)
    if tree.root_node.has_error:
        return [], "Ruby source did not parse cleanly"
    findings = []

    def unsafe_options(node: Node | None) -> bool:
        return any(
            item.type == "scope_resolution"
            and _text(source, item).startswith("Nokogiri::XML::ParseOptions::")
            and _text(source, item).rsplit("::", 1)[-1] in _RUBY_OPTIONS
            for item in _walk(node)
        ) if node is not None else False

    def option_aliases_before(call: Node) -> set[str]:
        scope = call.parent
        while scope is not None and scope.type not in {"program", "body_statement"}:
            scope = scope.parent
        if scope is None:
            return set()
        aliases: set[str] = set()
        conditional = {"if", "unless", "conditional", "case", "while", "until", "for", "do_block", "begin"}
        for item in _walk(scope):
            if item == scope or item.start_byte >= call.start_byte or item.type not in {"assignment", "operator_assignment"}:
                continue
            left, right = item.child_by_field_name("left"), item.child_by_field_name("right")
            if left is None or right is None or left.type != "identifier":
                continue
            name = _text(source, left)
            parent = item.parent
            conditional_write = False
            while parent is not None and parent != scope:
                if parent.type in conditional:
                    conditional_write = True
                    break
                parent = parent.parent
            if conditional_write:
                aliases.discard(name)
            elif unsafe_options(right):
                aliases.add(name)
            elif right.type == "identifier" and _text(source, right) in aliases:
                aliases.add(name)
            else:
                aliases.discard(name)
        return aliases

    for node in _walk(tree.root_node):
        if node.type != "call":
            continue
        receiver = _text(source, node.child_by_field_name("receiver"))
        method = _text(source, node.child_by_field_name("method"))
        parser_call = (
            receiver == "Nokogiri" and method == "XML"
            or receiver == "Nokogiri::XML" and method == "parse"
            or receiver in {"Nokogiri::XML::Document", "Nokogiri::XML::DocumentFragment"} and method == "parse"
            or receiver == "Nokogiri::XML::Reader" and method in {"from_memory", "from_io"}
        )
        arguments = node.child_by_field_name("arguments")
        if not parser_call or arguments is None:
            continue
        aliases = option_aliases_before(node)
        if unsafe_options(arguments) or any(
            item.type == "identifier" and _text(source, item) in aliases
            for item in _walk(arguments)
        ):
            findings.append(_finding(relative, node.start_point.row + 1, "ruby"))
    return findings, None


def _js_findings(source: bytes, relative: str, language: str, language_parser: Language) -> tuple[list[dict], str | None]:
    tree = Parser(language_parser).parse(source)
    if tree.root_node.has_error:
        return [], "JavaScript/TypeScript source did not parse cleanly"
    findings = []
    for node in _walk(tree.root_node):
        if node.type != "call_expression":
            continue
        callee = node.child_by_field_name("function")
        args = node.child_by_field_name("arguments")
        if callee is None or args is None or _text(source, callee).rsplit(".", 1)[-1] not in {"parseXml", "parseXmlString"}:
            continue
        values = args.named_children
        options = values[1] if len(values) > 1 else None
        if options is None or options.type != "object":
            continue
        for pair in options.named_children:
            if pair.type != "pair":
                continue
            key = _text(source, pair.child_by_field_name("key")).strip("\"' ")
            value = _text(source, pair.child_by_field_name("value")).strip()
            if key == "noent" and value == "true":
                findings.append(_finding(relative, node.start_point.row + 1, language))
                break
    return findings, None


def _swift_findings(source: bytes, relative: str) -> tuple[list[dict], str | None]:
    tree = Parser(_SWIFT).parse(source)
    if tree.root_node.has_error:
        return [], "Swift source did not parse cleanly"
    findings = []
    for node in _walk(tree.root_node):
        if node.type != "assignment":
            continue
        target = _text(source, node.child_by_field_name("target"))
        value = _text(source, node.child_by_field_name("result")).strip()
        if target.endswith(".shouldResolveExternalEntities") and value == "true":
            findings.append(_finding(relative, node.start_point.row + 1, "swift"))
    return findings, None


_C_XML_OPTION_CALLS = {
    "xmlReadMemory", "xmlReadFile", "xmlReadDoc", "xmlCtxtReadMemory",
    "xmlCtxtReadFile", "xmlCtxtReadDoc", "xmlCtxtSetOptions", "xmlCtxtUseOptions",
}
_C_XML_UNSAFE_FLAGS = {"XML_PARSE_NOENT", "XML_PARSE_DTDLOAD", "XML_PARSE_DTDATTR", "XML_PARSE_DTDVALID"}
_C_XML_GLOBAL_ENABLE_CALLS = {
    "xmlSubstituteEntitiesDefault", "xmlThrDefSubstituteEntitiesDefaultValue",
    "xmlThrDefLoadExtDtdDefaultValue",
}


def _c_cpp_findings(source: bytes, relative: str, language: str) -> tuple[list[dict], str | None]:
    """Find direct libxml2 parser options that enable DTD/entity processing."""
    parser = Parser(_C if language == "c" else _CPP)
    tree = parser.parse(source)
    if tree.root_node.has_error:
        return [], f"{language.upper()} source did not parse cleanly"
    findings: list[dict] = []
    for node in _walk(tree.root_node):
        if node.type != "call_expression":
            continue
        function = node.child_by_field_name("function")
        arguments = node.child_by_field_name("arguments")
        name = _text(source, function).rsplit("::", 1)[-1]
        values = arguments.named_children if arguments is not None else []
        if name in _C_XML_GLOBAL_ENABLE_CALLS and values and _text(source, values[0]).strip() == "1":
            findings.append(_finding(relative, node.start_point.row + 1, language))
        elif name in _C_XML_OPTION_CALLS and values:
            options = _text(source, values[-1])
            if "XML_PARSE_NO_XXE" not in options and any(flag in options for flag in _C_XML_UNSAFE_FLAGS):
                findings.append(_finding(relative, node.start_point.row + 1, language))
    return findings, None


def _go_findings(source: bytes, relative: str) -> tuple[list[dict], str | None]:
    """Report explicit Helium/libxml2 XML settings that relax XXE protections."""
    tree = Parser(_GO).parse(source)
    if tree.root_node.has_error:
        return [], "GO source did not parse cleanly"
    findings: list[dict] = []
    for node in _walk(tree.root_node):
        if node.type != "call_expression":
            continue
        function = node.child_by_field_name("function")
        arguments = node.child_by_field_name("arguments")
        name = _text(source, function).rsplit(".", 1)[-1]
        values = arguments.named_children if arguments is not None else []
        if name == "BlockXXE" and values and _text(source, values[0]).strip() == "false":
            findings.append(_finding(relative, node.start_point.row + 1, "go"))
        elif name == "LoadExternalDTD" and values and _text(source, values[0]).strip() == "true":
            findings.append(_finding(relative, node.start_point.row + 1, "go"))
        elif name in {"New", "ParseString"} and any(
            _GO_XML_UNSAFE_FLAGS.search(_text(source, value))
            for value in values
        ):
            findings.append(_finding(relative, node.start_point.row + 1, "go"))

    function_types = {"function_declaration", "method_declaration", "func_literal"}
    for function in (node for node in _walk(tree.root_node) if node.type in function_types):
        body = function.child_by_field_name("body")
        statement_list = next(
            (child for child in body.named_children if child.type == "statement_list"),
            None,
        ) if body is not None else None
        if statement_list is None:
            continue
        aliases: dict[str, bool] = {}
        events = sorted(
            (
                node for node in _walk(statement_list)
                if node.type in {"call_expression", "assignment_statement", "short_var_declaration"}
                and next(
                    (ancestor for ancestor in _ancestors(node) if ancestor.type in function_types),
                    None,
                ) == function
            ),
            key=lambda node: (node.start_byte, node.end_byte),
        )
        for node in events:
            if node.type == "call_expression":
                function_node = node.child_by_field_name("function")
                arguments = node.child_by_field_name("arguments")
                name = _text(source, function_node).rsplit(".", 1)[-1]
                values = arguments.named_children if arguments is not None else []
                if name in {"New", "ParseString"} and any(
                    _go_xml_option_state(value, source, aliases) is True
                    for value in values
                ):
                    findings.append(_finding(relative, node.start_point.row + 1, "go"))
                continue
            direct_statement = node.parent == statement_list
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            left_values = left.named_children if left is not None else []
            right_values = right.named_children if right is not None else []
            if len(left_values) != len(right_values):
                continue
            for target, value in zip(left_values, right_values):
                if target.type != "identifier":
                    continue
                name = _text(source, target)
                state = _go_xml_option_state(value, source, aliases)
                if name == "_":
                    continue
                if direct_statement and state is not None:
                    aliases[name] = state
                elif direct_statement:
                    aliases.pop(name, None)
                elif aliases.get(name) is True or state is True:
                    # A branch/loop may leave an earlier unsafe value in place
                    # or assign an unsafe option before a later parser call.
                    aliases[name] = True
                elif name in aliases and state is None:
                    aliases[name] = True
                elif name in aliases and state is False:
                    aliases[name] = False

    findings = list({(item["path"], item["line"]): item for item in findings}.values())
    return findings, None


def _ancestors(node: Node):
    current = node.parent
    while current is not None:
        yield current
        current = current.parent


def _go_xml_option_state(node: Node, source: bytes, aliases: dict[str, bool]) -> bool | None:
    """Return known unsafe/safe XML parser option state for one Go expression."""
    text = _text(source, node).strip()
    if _GO_XML_UNSAFE_FLAGS.search(text):
        return True
    if node.type == "identifier":
        return aliases.get(text)
    if node.type == "selector_expression":
        field = node.child_by_field_name("field")
        flag = _text(source, field) if field is not None else ""
        return False if _GO_XML_KNOWN_FLAGS.fullmatch(flag) else None
    if node.type == "parenthesized_expression":
        values = node.named_children
        return _go_xml_option_state(values[0], source, aliases) if len(values) == 1 else None
    if node.type == "binary_expression":
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        operator = next((child for child in node.children if not child.is_named), None)
        if left is None or right is None or operator is None or _text(source, operator) != "|":
            return None
        left_state = _go_xml_option_state(left, source, aliases)
        right_state = _go_xml_option_state(right, source, aliases)
        if left_state is True or right_state is True:
            return True
        if left_state is False and right_state is False:
            return False
        if left_state is False or right_state is False:
            # A recognized flag ORed with an unknown value may still enable
            # entity processing; do not let the safe flag mask that possibility.
            return True
    return None


def _analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_bytes_or_none(path)
    if source is None:
        return [], "source file could not be read"
    suffix = path.suffix.lower()
    if suffix == ".py":
        return _python_findings(source.decode("utf-8", errors="replace"), relative)
    if suffix == ".java":
        return _java_findings(source, relative)
    if suffix == ".kt":
        return _kotlin_findings(source, relative)
    if suffix == ".cs":
        return _csharp_findings(source, relative)
    if suffix == ".php":
        return _php_findings(source, relative)
    if suffix == ".rb":
        return _ruby_findings(source, relative)
    if suffix in _JS_EXTENSIONS:
        language = "typescript" if suffix in {".ts", ".tsx", ".mts", ".cts"} else "javascript"
        language_parser = _TSX if suffix == ".tsx" else _TS if language == "typescript" else _JS
        return _js_findings(source, relative, language, language_parser)
    if suffix == ".swift":
        return _swift_findings(source, relative)
    if suffix == ".go":
        return _go_findings(source, relative)
    if suffix in {".c", ".h"}:
        return _c_cpp_findings(source, relative, "c")
    if suffix in {".cc", ".cpp", ".cxx", ".hh", ".hpp", ".hxx"}:
        return _c_cpp_findings(source, relative, "cpp")
    return [], None


def check_xml_entity_settings(repo_path: Path) -> dict:
    """Find explicit unsafe XML parser settings across supported ecosystems."""
    repo = Path(repo_path).resolve()
    suffixes = _JS_EXTENSIONS | {
        ".py", ".java", ".kt", ".cs", ".php", ".rb", ".swift",
        ".c", ".h", ".cc", ".cpp", ".cxx", ".hh", ".hpp", ".hxx", ".go",
    }
    jobs = [(path, path.relative_to(repo).as_posix()) for path in _iter_source_files(repo)
            if path.suffix.lower() in suffixes]
    return cached_findings(
        repo, kind="static_xml_entity_settings", module_file=__file__, jobs=jobs,
        analyze=_analyze, failure_label="XML entity",
    )
