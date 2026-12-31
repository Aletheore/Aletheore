"""Extract bounded, syntax-based configuration reads without storing values.

Results are syntactic matches, not resolved bindings. Shadowing and similarly
named clients may cause false positives; aliases and dynamic keys are omitted.
"""
import re

from tree_sitter import Language, Parser
import tree_sitter_c as c
import tree_sitter_cpp as cpp
import tree_sitter_c_sharp as csharp
import tree_sitter_kotlin as kotlin
import tree_sitter_php as php
import tree_sitter_ruby as ruby
import tree_sitter_rust as rust
import tree_sitter_swift as swift
import tree_sitter_go as go
import tree_sitter_java as java
import tree_sitter_javascript as javascript
import tree_sitter_python as python
import tree_sitter_typescript as typescript

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.detect import _iter_source_files

_LANGUAGES = {
    ".py": ("python", Language(python.language())),
    **{ext: ("javascript", Language(javascript.language())) for ext in (".js", ".jsx", ".mjs", ".cjs")},
    **{ext: ("typescript", Language(typescript.language_typescript())) for ext in (".ts", ".mts", ".cts", ".vue", ".svelte")},
    ".tsx": ("typescript", Language(typescript.language_tsx())),
    ".go": ("go", Language(go.language())),
    ".java": ("java", Language(java.language())),
    ".kt": ("kotlin", Language(kotlin.language())),
    ".kts": ("kotlin", Language(kotlin.language())),
    ".rs": ("rust", Language(rust.language())),
    ".rb": ("ruby", Language(ruby.language())),
    ".php": ("php", Language(php.language_php())),
    ".swift": ("swift", Language(swift.language())),
    ".cs": ("csharp", Language(csharp.language())),
    ".c": ("c", Language(c.language())),
    **{ext: ("cpp", Language(cpp.language())) for ext in (".h", ".hpp", ".hh", ".hxx", ".cpp", ".cc", ".cxx")},
}
_MAX_BYTES = 2 * 1024 * 1024
_ENV = r"[A-Za-z_][A-Za-z0-9_]*"
_KEY = r"[A-Za-z0-9_][A-Za-z0-9_.:/-]*"


def _rust_name(skip=""):
    # A Rust string literal, plain "X" or raw r"X", r#"X"#. The name is captured in a lookahead so it stays
    # group 1; group 2 holds a raw string's hashes, and the closing quote must be followed by the same hashes,
    # so r#"A",b"# is not read as A.
    return rf'''(?:r|(?="))(?=#*"{skip}({_ENV})")(#*)"[^"]*"\2'''


# Names are matched in syntactic nodes only; defaults are never returned.
_PATTERNS = {
    "python": [
        ("subscript", rf'''os\.environ\[\s*(?P<q>['"])(?P<name>{_ENV})(?P=q)\s*\]''', "environment"),
        ("call", rf'''os\.(?:getenv|environ\.(?:get|setdefault|pop))\(\s*(?P<q>['"])(?P<name>{_ENV})(?P=q)\s*(?:,|\))''', "environment"),
    ],
    "javascript": [
        ("member_expression", rf'''(?:process|Bun)\s*\.\s*env\s*\.\s*({_ENV})$''', "environment"),
        ("subscript_expression", rf'''(?:process|Bun)\s*\.\s*env\s*\[\s*['"]({_ENV})['"]\s*\]$''', "environment"),
        ("call_expression", rf'''Deno\s*\.\s*env\s*\.\s*get\s*\(\s*(?="{_ENV}"|'{_ENV}')['"]({_ENV})['"]\s*(?:,|\))''', "environment"),
        # Vite sets the excluded names itself.
        ("member_expression", rf'''import\s*\.\s*meta\s*\.\s*env\s*\.\s*(?!(?:MODE|DEV|PROD|SSR|BASE_URL)$)({_ENV})$''', "environment"),
    ],
    "go": [
        ("call_expression", rf'''os\.(?:Getenv|LookupEnv)\(\s*"({_ENV})"\s*\)''', "environment"),
        ("call_expression", rf'''viper\.Get(?:String|Bool|Int|Int64|Float64|Duration|StringSlice|StringMap|StringMapString)?\(\s*"({_KEY})"\s*\)''', "setting"),
    ],
    # A leading :: (an absolute path, ::std::env!) names the same item.
    "rust": [("call_expression", rf'''(?:(?:::)?std::)?env::(?:var|var_os)\(\s*"({_ENV})"\s*\)''', "environment"),
             ("call_expression", rf'''(?:::)?dotenvy::var\(\s*{_rust_name()}\s*,?\s*\)''', "environment"),
             # env!/option_env! are read at compile time. Cargo sets CARGO_* itself, so those are not configuration.
             ("macro_invocation", rf'''(?:(?:::)?(?:std|core)::)?(?:env|option_env)\s*!\s*[(\[{{]\s*{_rust_name("(?!CARGO_)")}\s*[,)\]}}]''',
              "environment")],
    "ruby": [("element_reference", rf'''ENV\[\s*['"]({_ENV})['"]\s*\]''', "environment"),
             ("call", rf'''ENV\.(?:fetch|key\?|include\?)\(\s*['"]({_ENV})['"]\s*(?:,|\))''', "environment")],
    "php": [("function_call_expression", rf'''(?:getenv|env)\(\s*['"]({_ENV})['"]\s*(?:,|\))''', "environment"),
            ("subscript_expression", rf'''\$_ENV\[\s*['"]({_ENV})['"]\s*\]''', "environment")],
    "c": [("call_expression", rf'''getenv\(\s*"({_ENV})"\s*\)''', "environment")],
    "cpp": [("call_expression", rf'''(?:std::)?getenv\(\s*"({_ENV})"\s*\)''', "environment")],
    "csharp": [("invocation_expression", rf'''(?:System\.)?Environment\.GetEnvironmentVariable\(\s*"({_ENV})"\s*(?:,|\))''', "environment")],
    "kotlin": [("call_expression", rf'''System\.getenv\(\s*"({_ENV})"\s*\)''', "environment")],
    "swift": [("call_expression", rf'''ProcessInfo\.processInfo\.environment\[\s*"({_ENV})"\s*\]''', "environment")],
    "java": [("method_invocation", rf'''System\.getenv\(\s*"({_ENV})"\s*\)''', "environment")],
}
_PATTERNS["typescript"] = _PATTERNS["javascript"]
_FLAG = re.compile(rf'''(?:\$?[A-Za-z_][\w]*(?:\.|->|::))+(?:variation|Variation|boolVariation|BoolVariation|booleanVariation|BooleanVariation|isEnabled|IsEnabled|is_enabled|has_feature|hasFeature|HasFeature|variation_detail|variationDetail)\(\s*(?:forKey\s*:\s*)?['"]({_KEY})['"]\s*(?:,|\))''')
_PATTERNS = {lang: [(kind, re.compile(pattern), category) for kind, pattern, category in entries]
             for lang, entries in _PATTERNS.items()}
_SYMBOL_NODES = {"function_definition", "class_definition", "function_declaration", "method_definition",
                 "method_declaration", "class_declaration", "function", "generator_function_declaration", "function_item", "method"}


def _symbol(node, source):
    parent = node.parent
    while parent:
        if parent.type in {"arrow_function", "function_expression"} and parent.parent:
            binding = parent.parent
            if binding.type == "variable_declarator":
                name = binding.child_by_field_name("name")
                if name and name.type == "identifier":
                    return source[name.start_byte:name.end_byte].decode("utf-8", "replace")
        if parent.type in _SYMBOL_NODES:
            name = parent.child_by_field_name("name")
            if name:
                return source[name.start_byte:name.end_byte].decode("utf-8", "replace")
            declarator = parent.child_by_field_name("declarator")
            while declarator and declarator.type not in {"identifier", "field_identifier"}:
                declarator = declarator.child_by_field_name("declarator")
            if declarator:
                return source[declarator.start_byte:declarator.end_byte].decode("utf-8", "replace")
        parent = parent.parent
    return None


# Nodes that can sit between a name and the assignment it is the target of.
_TARGET_WRAPPERS = {"parenthesized_expression", "non_null_expression", "as_expression", "satisfies_expression",
                    "type_assertion", "array_pattern", "object_pattern", "rest_pattern"}
_TARGET_FIELDS = {"pair_pattern": "value", "assignment_pattern": "left"}
_DESTRUCTURE_FIELDS = {"variable_declarator": ("name", "value"), "assignment_expression": ("left", "right")}
_ENV_SOURCE_WRAPPERS = {"parenthesized_expression", "as_expression", "satisfies_expression",
                        "non_null_expression", "type_assertion"}


def _is_write(node):
    origin, parent = node, node.parent
    while parent is not None:
        field = _TARGET_FIELDS.get(parent.type)
        if field:
            target = parent.child_by_field_name(field)
            if target is None or target.id != node.id:
                return False
        elif parent.type not in _TARGET_WRAPPERS:
            break
        node, parent = parent, parent.parent
    if parent is None:
        return False
    if parent.type in {"update_expression", "delete_statement"}:
        return True
    if parent.type == "unary_expression":
        # delete removes a property; a call inside its operand still runs.
        operator = parent.child_by_field_name("operator")
        return bool(operator and operator.type == "delete"
                    and origin.type in {"member_expression", "subscript_expression"})
    if parent.type in {"assignment", "assignment_expression", "augmented_assignment", "augmented_assignment_expression",
                       "for_in_statement"}:
        left = parent.child_by_field_name("left")
        return bool(left and left.start_byte <= node.start_byte and left.end_byte >= node.end_byte)
    return False


def _env_destructured_names(node, source):
    """Yield (name, key node) once for each variable a pattern takes from process.env or Bun.env."""
    target_field, source_field = _DESTRUCTURE_FIELDS[node.type]
    target = node.child_by_field_name(target_field)
    if target is None or target.type != "object_pattern":
        return
    value = node.child_by_field_name(source_field)
    while value and value.type in _ENV_SOURCE_WRAPPERS:
        children = [child for child in value.named_children if not child.is_extra]
        if not children:
            return
        value = children[-1] if value.type == "type_assertion" else children[0]
    if value is None or value.type != "member_expression":
        return
    if not re.fullmatch(r"(?:process|Bun)\s*\.\s*env", source[value.start_byte:value.end_byte].decode("utf-8", "replace")):
        return
    seen = set()
    for key in target.named_children:
        if key.type == "pair_pattern":
            key = key.child_by_field_name("key")
        elif key.type == "object_assignment_pattern":
            key = key.child_by_field_name("left")
        if key and not key.has_error and key.type in {"shorthand_property_identifier_pattern", "property_identifier", "string"}:
            name = source[key.start_byte:key.end_byte].decode("utf-8", "replace")
            if key.type == "string":
                name = name[1:-1]
            if name not in seen and re.fullmatch(_ENV, name):
                seen.add(name)
                yield name, key


def _matched_name(match):
    groups = match.groupdict()
    return groups["name"] if groups.get("name") is not None else match.group(1)


def _python_membership_reads(node, source):
    children = [child for child in node.children if child.type not in {"line_continuation", "comment"}]
    for index, operator in enumerate(children):
        if operator.type != "in" or index == 0 or index + 1 >= len(children):
            continue
        left, right = children[index - 1], children[index + 1]
        if left.type != "string" or right.type != "attribute":
            continue
        literal = re.fullmatch(rf'''(?P<q>['"])(?P<name>{_ENV})(?P=q)''', left.text.decode("utf-8", "replace"))
        environment = re.fullmatch(r"os\s*\.\s*environ", right.text.decode("utf-8", "replace"))
        if literal and environment:
            yield literal.group("name"), left.start_point.row + 1


def _read_record(name, node, source, rel, kind, line=None):
    return {"name": name, "source": rel, "line": node.start_point.row + 1 if line is None else line,
            "symbol": _symbol(node, source), "kind": kind, "evidence_type": "static",
            "parser": "tree-sitter", "confidence": "matched"}


def detect_env_reads(repo_path, ignored_paths=None):
    """Return matched reads and explicit coverage; absence is not proof of non-use."""
    reads, skipped = [], []
    for path in _iter_source_files(repo_path, ignored_paths):
        entry = _LANGUAGES.get(path.suffix)
        if entry is None:
            continue
        lang, language = entry
        rel = path.relative_to(repo_path).as_posix()
        try:
            if path.stat().st_size > _MAX_BYTES:
                skipped.append({"path": rel, "reason": "file too large"})
                continue
            source = read_bytes_or_none(path)
        except OSError:
            source = None
        if source is None:
            skipped.append({"path": rel, "reason": "unreadable"})
            continue
        tree = Parser(language).parse(source)
        if tree.root_node.has_error:
            skipped.append({"path": rel, "reason": "parse errors; partial results"})
        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            stack.extend(reversed(node.named_children))
            if lang in {"javascript", "typescript"} and node.type in _DESTRUCTURE_FIELDS:
                for name, key in _env_destructured_names(node, source):
                    reads.append(_read_record(name, key, source, rel, "environment"))
            patterns = [(p, k) for typ, p, k in _PATTERNS[lang] if typ == node.type]
            if node.type in {"call", "call_expression", "method_invocation", "invocation_expression", "function_call_expression", "member_call_expression", "scoped_call_expression"}:
                patterns.append((_FLAG, "flag"))
            if lang == "python" and node.type == "comparison_operator":
                if not _is_write(node):
                    for name, line in _python_membership_reads(node, source):
                        reads.append(_read_record(name, node, source, rel, "environment", line=line))
                continue
            if not patterns or _is_write(node):
                continue
            # An outer call like env::var("X").map(...) starts with the
            # inner call's text. Only the inner call is the environment read.
            function = node.child_by_field_name("function")
            receiver = node.child_by_field_name("receiver")
            obj = node.child_by_field_name("object")
            if any(part and b"(" in source[part.start_byte:part.end_byte] for part in (function, receiver, obj)):
                continue
            text = source[node.start_byte:min(node.end_byte, node.start_byte + 512)].decode("utf-8", "replace")
            for pattern, kind in patterns:
                match = pattern.match(text)
                if match:
                    reads.append(_read_record(_matched_name(match), node, source, rel, kind))
                    break
    reads.sort(key=lambda item: (item["source"], item["line"], item["name"], item["kind"]))
    skipped.sort(key=lambda item: (item["path"], item["reason"]))
    return {"reads": reads, "read_coverage": {"languages": ["python", "javascript", "typescript", "go", "java", "kotlin", "rust", "ruby", "php", "swift", "csharp", "c", "cpp"],
            "skipped_files": skipped, "limitations": "Literal syntax matches only; aliases, dynamic names and shadowed bindings are not resolved."}}
