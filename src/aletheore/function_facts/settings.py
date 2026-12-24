"""What code sets: assignments, local values and options, as one kind of fact.

`client.timeout = 30`, `Client(timeout=30)` and `{timeout: 30}` all give the key `timeout` and the value `30`. The node types below
are shared by the 13 grammars; no two of them use one name for different things here."""
from __future__ import annotations

import re
from typing import Callable, Iterator

from tree_sitter import Node

from .cut import HASHED, digest, one_line, shown
from .forms import Forms, loose
from .model import Setting
from .redact import names_credential, redact_args, redact_text, redact_value
from .spec import LanguageSpec

VALUE_CAP = 160
_KEY_CAP = 80
_MAX_DEPTH = 3
_MAX_CLIMB = 60       # nodes between an option and what it is passed to; more is generated or hostile
_QUOTED_KEY = re.compile(r"""(?s)\[\s*(["'`])(.*)\1\s*\]""")

_ASSIGN = frozenset({"assignment", "assignment_expression", "assignment_statement", "augmented_assignment", "augmented_assignment_expression", "compound_assignment_expr", "operator_assignment"})
_UPDATE = frozenset({"update_expression", "inc_statement", "dec_statement", "postfix_unary_expression", "prefix_unary_expression", "unary_expression", "postfix_expression"})
_DECLARE = frozenset({"named_expression", "variable_declarator", "short_var_declaration", "var_spec", "let_declaration", "property_declaration", "init_declarator"})
_PAIR = frozenset({
    "pair", "keyed_element", "field_initializer", "array_element_initializer", "initializer_pair", "keyword_argument", "value_argument", "argument", "infix_expression",
    "shorthand_property_identifier", "shorthand_field_initializer", "dictionary_literal", "anonymous_object_creation_expression",
})
SETTING_NODES = _ASSIGN | _UPDATE | _DECLARE | _PAIR | {"declaration"}

_CONTAINERS = frozenset({
    "dictionary", "object", "hash", "initializer_list", "composite_literal", "literal_value", "struct_expression", "array_creation_expression", "dictionary_literal",
    "object_creation_expression", "implicit_object_creation_expression", "anonymous_object_creation_expression", "compound_literal_expression",
})
_FUNCTIONS = frozenset({"lambda", "arrow_function", "function_expression", "func_literal", "lambda_expression", "closure_expression", "lambda_literal", "anonymous_function", "anonymous_method_expression", "class", "block"})
_WRAPPERS = frozenset({
    "await_expression", "await", "try_expression", "parenthesized_expression", "literal_element", "expression_list", "directly_assignable_expression", "pattern", "reference_expression",
    "as_expression", "non_null_expression", "satisfies_expression", "equals_value_clause",
})
_LISTS = frozenset({"expression_list", "pattern_list", "tuple", "tuple_pattern", "left_assignment_list", "right_assignment_list"})
_NAMES = frozenset({"identifier", "simple_identifier", "variable_name", "constant", "global_variable", "instance_variable", "class_variable", "name", "field_identifier"})
_MEMBERS = frozenset({
    "attribute", "member_expression", "field_access", "navigation_expression", "member_access_expression", "selector_expression", "field_expression", "call",
    "scoped_property_access_expression", "nullsafe_member_access_expression", "conditional_access_expression", "qualified_identifier", "scoped_identifier",
})
_KEYED = re.compile(r"(?s)(.+?)\s*\[(.*)\]")
_NOT_A_VALUE = frozenset({"variable_declaration", "type_annotation", "bracketed_argument_list", "getter", "setter", "property_delegate", "type_constraints", "modifiers", "computed_property", "comment"})

CallParts = Callable[[Node, LanguageSpec, bytes], "tuple | None"]


def _field(node: Node, *names: str) -> Node | None:
    return next((c for n in names if (c := node.child_by_field_name(n)) is not None), None)


def _short(node: Node, src: bytes) -> str:
    return one_line(src[node.start_byte:node.end_byte])


def _key(node: Node, src: bytes) -> str:
    text = _short(node, src)
    quoted = _QUOTED_KEY.fullmatch(text)        # C#: `["key"] = value`
    return quoted.group(2) if quoted is not None else text.strip("\"'`").lstrip(":.")


def _unwrap(node: Node) -> Node:
    while node.type in _WRAPPERS and len(node.named_children) == 1:
        node = node.named_children[0]
    if node.type == "unary_expression" and node.named_children and node.named_children[-1].type in _CONTAINERS:
        return node.named_children[-1]          # Go: &http.Client{...}
    return node


def _is_function(node: Node, spec: LanguageSpec) -> bool:
    return node.type in spec.function_nodes or node.type in _FUNCTIONS


def _place(node: Node, src: bytes) -> tuple[str, str, str]:
    """(target, key, form) of what an assignment writes to."""
    node = _unwrap(node)
    if node.type in _NAMES:
        return "", _short(node, src), "local"
    text = one_line(src[node.start_byte:node.end_byte])
    keyed = _KEYED.fullmatch(text) if text.endswith("]") else None
    if keyed:
        return keyed.group(1), keyed.group(2).strip("\"'`").lstrip(":"), "assign"
    if node.type in _MEMBERS and len(node.named_children) > 1:
        last = node.named_children[-1]
        owner = one_line(src[node.start_byte:last.start_byte]).rstrip(" .->?!:")
        return owner, _short(last, src).lstrip(".?"), "assign"
    return "", text, "assign"


_CHAIN = re.compile(r"(?s)^.*\)")         # the calls a target is reached through are recorded on their own


def _each(node: Node) -> list[Node]:
    return list(node.named_children) if node.type in _LISTS and len(node.named_children) > 1 else [node]


def _written(node: Node, src: bytes) -> Iterator[tuple[tuple[str, str, str], Node | None, str]]:
    """((target, key, form), value, operator) for each place an assignment, update or declaration writes."""
    for left, value, op in _sides(node, src):
        yield _place(left, src), value, op


def _sides(node: Node, src: bytes) -> Iterator[tuple[Node, Node | None, str]]:
    if node.type in _UPDATE:
        op = next((c.type for c in node.children if c.type in ("++", "--")), None)
        if op and node.named_children:
            yield node.named_children[0], None, op
        return
    if node.type in _ASSIGN:
        left, right = _field(node, "left", "target"), _field(node, "right", "result", "value")
        sign = _field(node, "operator")
        op = _short(sign, src) if sign is not None else next((c.type for c in node.children if not c.is_named and c.type.endswith("=")), "=")
    else:
        left, right, op = _field(node, "name", "left", "pattern", "declarator"), _field(node, "value", "right"), "="
        kids = [c for c in node.named_children if c.type != "comment"]
        if left is None:            # Kotlin
            holder = next((c for c in kids if c.type == "variable_declaration"), None)
            left = holder.named_children[0] if holder is not None and holder.named_children else None
        if right is None and len(kids) > 1 and kids[-1].type not in _NOT_A_VALUE and kids[-1] != left:
            right = kids[-1]        # Kotlin and C# do not name the value
        if node.type == "init_declarator":
            while left is not None and (inner := left.child_by_field_name("declarator")) is not None:
                left = inner        # C: `char *name`, `int name[3]`
    if left is None or right is None:
        return
    lefts, rights = _each(left), _each(right)
    for i, part in enumerate(lefts):
        yield part, rights[i] if len(rights) == len(lefts) else right, "" if op in ("=", ":=") else op


DECLARES = _ASSIGN | _DECLARE


def sides(node: Node, src: bytes) -> Iterator[tuple[Node, Node]]:
    """(what is written, value) for each part of an assignment or declaration."""
    for left, right, _op in _sides(node, src):
        if right is not None:
            yield left, right


def _pairs(node: Node, src: bytes) -> Iterator[tuple[str, Node]]:
    """(key, value) for each option the node writes."""
    kind, kids = node.type, node.named_children
    if kind in ("shorthand_property_identifier", "shorthand_field_initializer"):
        yield _key(node, src), node
    elif kind == "dictionary_literal":          # Swift: keys and values are siblings
        keys = node.children_by_field_name("key")
        yield from ((_key(k, src), v) for k, v in zip(keys, node.children_by_field_name("value")))
    elif kind == "anonymous_object_creation_expression":
        for i, c in enumerate(node.children):
            if c.type == "=" and 0 < i < len(node.children) - 1:
                yield _key(node.children[i - 1], src), node.children[i + 1]
    elif kind == "infix_expression":            # Kotlin: "key" to value
        if len(kids) == 3 and _short(kids[1], src) == "to":
            yield _key(kids[0], src), kids[2]
    elif kind in _ASSIGN:                       # C#: new Client { Timeout = 30 }
        left, right = _field(node, "left"), _field(node, "right")
        if left is not None and right is not None:
            yield _key(left, src), right
    elif kind in ("argument", "value_argument"):
        name = node.child_by_field_name("name")
        if name is None and not any(c.type == "=" for c in node.children):
            return                              # a positional argument
        if len(kids) > 1:
            yield _key(name or kids[0], src), kids[-1]
    else:
        key, value = _field(node, "key", "name", "field", "designator"), node.child_by_field_name("value")
        if key is None and value is None and len(kids) == 2:
            key, value = kids
        if key is not None and value is not None:
            yield _key(key, src), value


def _is_pair(node: Node) -> bool:
    return node.type in _PAIR or (node.type in _ASSIGN and node.parent is not None and node.parent.type == "initializer_expression")


def _owner(node: Node, spec: LanguageSpec, src: bytes, top: Node, call_parts: CallParts) -> tuple[str, list[str]]:
    """What an option belongs to (the call or type it is passed to, or the name it is stored under) and the keys around it."""
    around: list[str] = []
    child, cur = node, node.parent
    for _ in range(_MAX_CLIMB):
        if cur is None or cur == top or len(around) >= _MAX_DEPTH:
            break
        if cur.type in spec.call_nodes:
            parts = call_parts(cur, spec, src)
            if parts and len(parts[0]) >= _KEY_CAP and parts[2] is not None and b")" in (chain := src[cur.start_byte:parts[2].start_byte]):
                return "(…)" + one_line(chain[chain.rfind(b")") + 1:]), around         # a long chain is told by its last call
            return (parts[0].removeprefix("new ") if parts else ""), around
        named = cur.child_by_field_name("type") or (cur.child_by_field_name("name") if cur.type == "struct_expression" else None)
        if cur.type in _CONTAINERS and named is not None:
            return _short(named, src), around
        if _is_pair(cur):
            around[:0] = [k for k, v in _pairs(cur, src) if v.start_byte <= child.start_byte and child.end_byte <= v.end_byte]
        elif cur.type in _ASSIGN or cur.type in _DECLARE:
            kind = cur.parent.child_by_field_name("type") if cur.type == "init_declarator" and cur.parent is not None else None
            if kind is not None:
                return _short(kind, src), around
            for (target, key, _form), _value, _op in _written(cur, src):
                return (f"{target}.{key}" if target else key), around
            return "", around
        elif _is_function(cur, spec):
            break
        child, cur = cur, cur.parent
    return "", around


def credential_made(node: Node, spec: LanguageSpec, src: bytes) -> str:
    """The credential-like name that the value `node` is part of is kept under, or ""."""
    if node.end_byte - node.start_byte < 4_000 and not any(q in src[node.start_byte:node.end_byte] for q in (b'"', b"'", b"`")):
        return ""
    child, cur = node, node.parent
    for _ in range(12):
        if cur is None or _is_function(cur, spec):
            return ""
        keys: list[str] = []
        if cur.type in ("dictionary_literal", "anonymous_object_creation_expression"):       # keys and values are siblings
            before = child.prev_named_sibling
            keys = [_key(before, src)] if before is not None else []
        elif _is_pair(cur):
            keys = [k for k, v in _pairs(cur, src) if _holds(v, child)]
        elif cur.type in _ASSIGN or cur.type in _DECLARE:
            return next((key for (_, key, _form), value, _op in _written(cur, src) if value is not None and _holds(value, child) and names_credential(key)), "")
        if keys and names_credential(keys[0]):
            return keys[0]
        child, cur = cur, cur.parent
    return ""


def _holds(outer: Node, inner: Node) -> bool:
    return outer.start_byte <= inner.start_byte and inner.end_byte <= outer.end_byte


def _recorded(value: Node, spec: LanguageSpec, src: bytes, call_parts: CallParts) -> bool:
    """Whether the facts of what is inside `value` say all of it: a call, or options that each have a key."""
    if value.type in spec.call_nodes:
        return call_parts(value, spec, src) is not None
    if value.type not in _CONTAINERS or value.type == "object_creation_expression":
        return value.type in _CONTAINERS
    body = next((c for c in value.named_children if c.type in ("literal_value", "initializer_list")), value)
    kept = [c for c in body.named_children if c.type not in ("comment", "line_comment", "block_comment")]
    if value.type in ("struct_expression", "dictionary_literal", "dictionary", "object", "hash", "anonymous_object_creation_expression", "implicit_object_creation_expression"):
        return True
    return all(_is_pair(c) and any(True for _ in _pairs(c, src)) for c in kept if c != value.child_by_field_name("type"))


def sets_something(node: Node) -> bool:
    """A cheap reading of whether `collect_settings` would find anything, for counting what a limit leaves out."""
    if node.type in ("argument", "value_argument"):
        return node.child_by_field_name("name") is not None
    return node.type not in ("declaration", "infix_expression", "unary_expression", "prefix_unary_expression", "postfix_unary_expression", "postfix_expression")


def collect_settings(node: Node, spec: LanguageSpec, src: bytes, top: Node, call_parts: CallParts, forms: Forms) -> list[Setting]:
    line = node.start_point[0] + 1
    out: list[Setting] = []

    def put(at: int, target: str, key: str, text: str, form: str, op: str, value: Node | None, hide: Callable[[str], str]) -> None:
        name = redact_text("\n".join((_CHAIN.sub("()", loose(target)), loose(key), op)))
        out.append(Setting(at, target[:_KEY_CAP], key[:_KEY_CAP], text, form, digest(name + "\n" + hide(forms.text(value)[:HASHED])) if value is not None else digest(name)))

    def add(target: str, key: str, value: Node, form: str, op: str = "") -> None:
        if value.type in ("argument_list", "initializer_list") and node.type == "init_declarator":      # C++: `Type name(args)`
            kind = _field(node.parent, "type") if node.parent is not None else None
            made = _short(kind, src) if kind is not None else ""
            hide = lambda t: redact_value(key, redact_args(made, t))  # noqa: E731
            text = hide(shown(value, spec, src, VALUE_CAP, hide))
            if value.type == "argument_list" and len(value.named_children) == 1:
                text = text[1:-1].strip() if text.endswith(")") else text
            put(line, made, key, text, form, "", value, hide)
            return
        text = shown(value, spec, src, VALUE_CAP, lambda t: redact_value(key, t))
        put(value.start_point[0] + 1 if form == "option" else line, target, key, f"{op} {text}" if op else text, form, op, value, lambda t: redact_value(key, t))

    if node.type == "declaration":
        # C++: `std::thread t(work);` reads as the declaration of a function `t`; inside a function body it builds an object
        made = _field(node, "declarator")
        if spec.name == "cpp" and made is not None and made.type == "function_declarator" and node.parent is not None and node.parent.type == "compound_statement":
            kind, args = _short(node.child_by_field_name("type"), src), made.child_by_field_name("parameters")
            if args is not None and args.named_children:
                key = _short(made.child_by_field_name("declarator"), src)
                hide = lambda t: redact_value(key, redact_args(kind, t))  # noqa: E731
                put(line, kind, key, hide(shown(args, spec, src, VALUE_CAP, hide)), "local", "", args, hide)
        return out
    if _is_pair(node):
        pairs = list(_pairs(node, src))
        if not pairs:
            return out
        target, around = _owner(node, spec, src, top, call_parts)
        for key, value in pairs:
            path = [*around, key]
            inner = _unwrap(value)
            nested = inner.type in _CONTAINERS and inner.named_children and inner.child_by_field_name("type") is None
            if len(path) > _MAX_DEPTH or _is_function(inner, spec) or (nested and len(path) < _MAX_DEPTH):
                continue
            add(target, ".".join(path), value, "option")
        return out
    for (target, key, form), value, op in _written(node, src):
        if value is None:
            put(line, target, key, op, form, op, None, redact_text)
            continue
        inner = _unwrap(value)
        built = node.type == "init_declarator" and value.type == "initializer_list" and not any(c.type == "=" for c in node.children)       # C++: `Client c{1}`
        if _is_function(inner, spec) or (not built and form == "local" and not op and _recorded(inner, spec, src, call_parts)):
            continue                # the call, its options and the function are recorded on their own
        add(target, key, value, form, op)
    return out
