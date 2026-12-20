"""Top-level configuration values: `val local = AppConfig(port = 9000, jwtConfig = JwtConfig(secret = "..."))`,
`DEFAULTS = Settings(port=9000)`, `export const config = { port: 9000 }`, `var cfg = Config{Port: 9000}`,
`const CFG: Config = Config { port: 9000 }`, `let cfg = Config(port: 9000)`.

These are neither functions nor types, so nothing else records them, yet "what is the port, the secret, the default
timeout" questions are answered by exactly these literals. Each such declaration becomes a TypeFacts of kind "value"
whose fields are the literal leaves, named by their dotted path (`jwtConfig.secret = "Top Secret"`). Only literals are
kept (strings, numbers, booleans, null); a value with no literal leaf is dropped.

Covered: Kotlin, Python, TypeScript/JavaScript, Go, Rust, Swift. The other languages declare such data inside classes
(already recorded as types) or through other syntax this pass does not read."""
from __future__ import annotations

import re

from tree_sitter import Node

from .engine import text_of
from .model import FieldFacts, TypeFacts

_LITERAL_WORDS = ("string", "number", "integer", "int_literal", "float", "boolean", "true", "false", "null", "nil", "none", "char_literal", "real_literal")
_MAX_LEAVES = 200
_MAX_DEPTH = 6


def _is_literal(node: Node) -> bool:
    t = node.type
    if t in ("string_content", "string_fragment", "string_start", "string_end", "line_str_text"):
        return False
    return any(w in t for w in _LITERAL_WORDS) and not t.endswith("_expression") and "type" not in t


def _lit(node: Node, src: bytes) -> str:
    return text_of(node, src, 120).replace("\n", " ")


def _pairs(node: Node, src: bytes, lang: str) -> list[tuple[str, Node]] | None:
    """(name, value node) for the named arguments or members of a call, object or struct literal, or None when `node` is not one."""
    out: list[tuple[str, Node]] = []
    t = node.type
    if lang == "kotlin" and t == "call_expression":
        args = next((c for c in node.children if c.type == "value_arguments"), None)
        for a in (args.named_children if args is not None else []):
            kids = a.named_children
            if len(kids) == 2 and kids[0].type == "identifier":
                out.append((text_of(kids[0], src, 80), kids[1]))
        return out
    if lang == "python" and t == "call":
        args = node.child_by_field_name("arguments")
        for a in (args.named_children if args is not None else []):
            if a.type == "keyword_argument":
                out.append((text_of(a.child_by_field_name("name"), src, 80), a.child_by_field_name("value")))
        return out
    if lang == "python" and t == "dictionary":
        for p in node.named_children:
            if p.type == "pair" and p.child_by_field_name("key") is not None and p.child_by_field_name("key").type == "string":
                out.append((text_of(p.child_by_field_name("key"), src, 80).strip("'\""), p.child_by_field_name("value")))
        return out
    if lang == "typescript" and t == "object":
        for p in node.named_children:
            if p.type == "pair" and p.child_by_field_name("key") is not None:
                out.append((text_of(p.child_by_field_name("key"), src, 80).strip("'\""), p.child_by_field_name("value")))
        return out
    if lang == "typescript" and t in ("call_expression", "new_expression"):
        args = node.child_by_field_name("arguments")
        obj = next((c for c in (args.named_children if args is not None else []) if c.type == "object"), None)
        return _pairs(obj, src, lang) if obj is not None else out
    if lang == "go" and t == "composite_literal":
        body = node.child_by_field_name("body")
        for k in (body.named_children if body is not None else []):
            if k.type == "keyed_element" and len(k.named_children) == 2:
                key, value = k.named_children
                out.append((text_of(key, src, 80), value.named_children[0] if value.type == "literal_element" and value.named_children else value))
        return out
    if lang == "php" and t == "array_creation_expression":
        for i, el in enumerate(node.named_children):
            if el.type != "array_element_initializer":
                continue
            kids = el.named_children
            if len(kids) == 2:
                out.append((text_of(kids[0], src, 80).strip("'\""), kids[1]))
            elif len(kids) == 1:
                out.append((str(i), kids[0]))
        return out
    if lang == "rust" and t == "struct_expression":
        body = next((c for c in node.children if c.type == "field_initializer_list"), None)
        for f in (body.named_children if body is not None else []):
            if f.type == "field_initializer":
                out.append((text_of(f.child_by_field_name("field"), src, 80), f.child_by_field_name("value")))
        return out
    if lang == "swift" and t == "call_expression":
        suffix = next((c for c in node.children if c.type == "call_suffix"), None)
        args = next((c for c in (suffix.children if suffix is not None else []) if c.type == "value_arguments"), None)
        for a in (args.named_children if args is not None else []):
            label = next((c for c in a.children if c.type == "value_argument_label"), None)
            rest = [c for c in a.named_children if c is not label]
            if label is not None and rest:
                out.append((text_of(label, src, 80), rest[0]))
        return out
    return None


def _leaves(node: Node | None, src: bytes, lang: str, prefix: str, out: list[FieldFacts], depth: int = 0) -> None:
    if node is None or len(out) >= _MAX_LEAVES:
        return
    if node.type in ("literal_element",) and node.named_children:
        node = node.named_children[0]
    if _is_literal(node) or (lang == "php" and node.type == "function_call_expression" and text_of(node.child_by_field_name("function"), src, 20) in ("env", "config", "getenv")):
        out.append(FieldFacts(prefix, "", (), _lit(node, src), node.start_point[0] + 1))
        return
    if depth >= _MAX_DEPTH:
        return
    pairs = _pairs(node, src, lang)
    for name, value in pairs or []:
        _leaves(value, src, lang, f"{prefix}.{name}" if prefix else name, out, depth + 1)


def _declarations(root: Node, src: bytes, lang: str):
    """(name, initializer node, line) for each top-level declaration this pass reads."""
    for stmt in root.named_children:
        node = stmt
        if node.type == "export_statement":
            node = next((c for c in node.named_children if c.type in ("lexical_declaration", "variable_declaration")), node)
        if lang == "kotlin" and node.type == "property_declaration":
            decl = next((c for c in node.children if c.type == "variable_declaration"), None)
            init = next((c for c in node.named_children if c.type == "call_expression"), None)
            if decl is not None and init is not None:
                yield text_of(next((k for k in decl.named_children if k.type == "identifier"), None), src, 80), init, node.start_point[0] + 1
        elif lang == "python" and node.type == "expression_statement" and node.named_children and node.named_children[0].type == "assignment":
            a = node.named_children[0]
            left, right = a.child_by_field_name("left"), a.child_by_field_name("right")
            if left is not None and left.type == "identifier" and right is not None:
                yield text_of(left, src, 80), right, node.start_point[0] + 1
        elif lang == "typescript" and node.type in ("lexical_declaration", "variable_declaration"):
            for d in node.named_children:
                if d.type == "variable_declarator" and d.child_by_field_name("name") is not None and d.child_by_field_name("value") is not None:
                    yield text_of(d.child_by_field_name("name"), src, 80), d.child_by_field_name("value"), d.start_point[0] + 1
        elif lang == "go" and node.type in ("var_declaration", "const_declaration"):
            for spec in node.named_children:
                if spec.type in ("var_spec", "const_spec"):
                    name = spec.child_by_field_name("name")
                    value = next((c for c in spec.named_children if c.type == "expression_list"), None)
                    init = value.named_children[0] if value is not None and value.named_children else None
                    if name is not None and init is not None:
                        yield text_of(name, src, 80), init, spec.start_point[0] + 1
        elif lang == "rust" and node.type in ("const_item", "static_item"):
            name, init = node.child_by_field_name("name"), node.child_by_field_name("value")
            if name is not None and init is not None:
                yield text_of(name, src, 80), init, node.start_point[0] + 1
        elif lang == "php" and node.type == "return_statement":
            arr = next((c for c in node.named_children if c.type == "array_creation_expression"), None)
            if arr is not None:
                yield "return", arr, node.start_point[0] + 1
        elif lang == "swift" and node.type == "property_declaration":
            pat = next((c for c in node.named_children if c.type == "pattern"), None)
            init = next((c for c in node.named_children if c.type == "call_expression"), None)
            if pat is not None and init is not None:
                yield text_of(pat, src, 80), init, node.start_point[0] + 1


def _initializer_type(init: Node, src: bytes) -> str:
    head = init.named_children[0] if init.named_children else None
    if init.type in ("composite_literal", "struct_expression") and init.child_by_field_name("type") is not None:
        return text_of(init.child_by_field_name("type"), src, 60)
    if init.type in ("call", "call_expression", "new_expression") and head is not None and head.type in ("identifier", "simple_identifier", "type_identifier"):
        return text_of(head, src, 60)
    return ""


_C_CONTAINERS = ("namespace_definition", "declaration_list", "linkage_specification", "preproc_ifdef", "preproc_if", "preproc_else", "preproc_elif",
                 "template_declaration", "extern_block")
_DEFINE_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")


def _c_top_nodes(root: Node):
    """The declarations at file scope, looking inside namespaces, `extern "C"` blocks and conditional-compilation blocks."""
    stack = [root]
    while stack:
        n = stack.pop()
        for c in n.named_children:
            if c.type in _C_CONTAINERS:
                stack.append(c)
            else:
                yield c


def _c_enum(node: Node, src: bytes, path: str, typedef_name: str = "") -> TypeFacts | None:
    body = next((c for c in node.children if c.type == "enumerator_list"), None)
    if body is None:
        return None
    name = text_of(node.child_by_field_name("name"), src, 80) or typedef_name or f"enum@{node.start_point[0] + 1}"
    fields = [FieldFacts(text_of(e.child_by_field_name("name"), src, 80), "", ("enum member",), (text_of(e.child_by_field_name("value"), src, 80) if e.child_by_field_name("value") is not None else None), e.start_point[0] + 1)
              for e in body.named_children if e.type == "enumerator"]
    if not fields:
        return None
    return TypeFacts(path, name, "enum", node.start_point[0] + 1, tuple(fields[:_MAX_LEAVES]), (), (), (), node.end_point[0] + 1, max(0, len(fields) - _MAX_LEAVES))


def _c_table(decl: Node, src: bytes) -> tuple[str, list[FieldFacts]] | None:
    init = next((c for c in decl.named_children if c.type == "init_declarator"), None)
    if init is None:
        return None
    value = init.child_by_field_name("value")
    target = init.child_by_field_name("declarator")
    if value is None or value.type != "initializer_list" or target is None or "array_declarator" not in {n.type for n in _walk_all(target)}:
        return None
    ident = next((n for n in _walk_all(target) if n.type == "identifier"), None)
    if ident is None:
        return None
    name = text_of(ident, src, 80)
    fields: list[FieldFacts] = []
    for i, el in enumerate(value.named_children):
        if el.type == "initializer_list" or _is_literal(el):
            fields.append(FieldFacts(f"{name}[{i}]", "", (), re.sub(r"\s+", " ", text_of(el, src, 100)), el.start_point[0] + 1))
        if len(fields) >= _MAX_LEAVES:
            break
    return (name, fields) if fields else None


def _walk_all(node: Node):
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(n.named_children))


def _c_values(path: str, src: bytes, root: Node) -> list[TypeFacts]:
    out: list[TypeFacts] = []
    defines: list[FieldFacts] = []
    for node in _c_top_nodes(root):
        if node.type == "enum_specifier":
            t = _c_enum(node, src, path)
            if t:
                out.append(t)
        elif node.type == "type_definition":
            e = next((c for c in node.named_children if c.type == "enum_specifier"), None)
            alias = next((c for c in node.named_children if c.type == "type_identifier"), None)
            if e is not None:
                t = _c_enum(e, src, path, text_of(alias, src, 80) if alias is not None else "")
                if t:
                    out.append(t)
        elif node.type == "preproc_def":
            name, arg = text_of(node.child_by_field_name("name"), src, 80), text_of(node.child_by_field_name("value"), src, 120).strip()
            if _DEFINE_NAME.match(name) and arg and "\\" not in arg and len(arg) <= 80:
                defines.append(FieldFacts(name, "", ("#define",), arg, node.start_point[0] + 1))
        elif node.type == "declaration":
            table = _c_table(node, src)
            if table:
                name, fields = table
                out.append(TypeFacts(path, name, "value", node.start_point[0] + 1, tuple(fields), (), (), (), node.end_point[0] + 1, 0))
    if defines:
        out.append(TypeFacts(path, "#define constants", "value", defines[0].line, tuple(defines[:_MAX_FIELDS_DEFINES]), (), (), (), defines[-1].line, max(0, len(defines) - _MAX_FIELDS_DEFINES)))
    return out


_MAX_FIELDS_DEFINES = 200


def _php_defines(path: str, src: bytes, root: Node) -> list[TypeFacts]:
    """`define('MAX_TRIES', 5);` at file scope."""
    fields = []
    for stmt in root.named_children:
        call = stmt.named_children[0] if stmt.type == "expression_statement" and stmt.named_children else None
        if call is None or call.type != "function_call_expression" or text_of(call.child_by_field_name("function"), src, 20) != "define":
            continue
        args = [a.named_children[0] for a in (call.child_by_field_name("arguments").named_children if call.child_by_field_name("arguments") is not None else []) if a.named_children]
        if len(args) == 2 and _is_literal(args[1]):
            fields.append(FieldFacts(text_of(args[0], src, 80).strip("'\""), "", ("define",), _lit(args[1], src), stmt.start_point[0] + 1))
    return [TypeFacts(path, "define constants", "value", fields[0].line, tuple(fields[:_MAX_LEAVES]), (), (), (), fields[-1].line, 0)] if fields else []


_GENERATED = re.compile(rb"generated by|do not edit|bison|autogenerated|auto-generated|@generated|code generated|machine generated|lex\.yy", re.I)


def is_generated(src: bytes) -> bool:
    """A file a tool wrote (a Bison parser, a protobuf stub): its tables and defines are noise next to the hand-written ones."""
    return bool(_GENERATED.search(src[:1200]))


def extract_values(path: str, src: bytes, root: Node, lang: str) -> list[TypeFacts]:
    if is_generated(src):
        return []
    if lang in ("c", "cpp"):
        return _c_values(path, src, root)
    if lang not in ("kotlin", "python", "typescript", "go", "rust", "swift", "php"):
        return []
    out: list[TypeFacts] = []
    if lang == "php":
        out.extend(_php_defines(path, src, root))
    for name, init, line in _declarations(root, src, lang):
        if name == "return":
            name = path.rsplit("/", 1)[-1]          # a PHP config file: `return [ ... ];`
        if not name:
            continue
        fields: list[FieldFacts] = []
        _leaves(init, src, lang, "", fields)
        fields = [f for f in fields if f.name]
        if not fields:
            continue
        kind_of = _initializer_type(init, src)
        out.append(TypeFacts(path, name, "value", line, tuple(fields[:_MAX_LEAVES]), (kind_of,) if kind_of else (), (), (), init.end_point[0] + 1, max(0, len(fields) - _MAX_LEAVES)))
    return out
