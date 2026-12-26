"""Calls to a function that a name holds: a parameter, a loop variable, a value picked from a table or returned by a call.

`cb(1)` looks like a call to a library function when nothing in the repository is named `cb`, but the source does not say what runs."""
from __future__ import annotations

import re

from tree_sitter import Node

from .settings import DECLARES, sides
from .spec import LanguageSpec

DYNAMIC = "?"                 # nothing says what the name holds
_NAMES = frozenset({"identifier", "simple_identifier", "shorthand_property_identifier_pattern", "variable_name"})
_NOT_NAMES = frozenset({"type", "right", "default", "default_value", "return_type", "external_name", "annotation"})
_PARAMETERS = frozenset({
    "parameters", "formal_parameters", "parameter_list", "function_value_parameters", "method_parameters", "block_parameters", "lambda_parameters", "closure_parameters",
    "lambda_function_type_parameters", "inferred_parameters", "parameter",
})
_LITERALS = frozenset({"lambda", "arrow_function", "function_expression", "func_literal", "lambda_expression", "closure_expression", "lambda_literal", "anonymous_function", "anonymous_method_expression", "function", "generator_function"})
_WRAPPERS = frozenset({"await_expression", "await", "try_expression", "parenthesized_expression", "expression_list", "as_expression", "non_null_expression", "satisfies_expression", "equals_value_clause", "type_cast_expression"})
_MEMBERS = frozenset({"attribute", "member_expression", "field_access", "navigation_expression", "selector_expression", "field_expression", "member_access_expression", "scoped_identifier", "qualified_identifier"})
_LOOPS = frozenset({"for_statement", "for_in_statement", "for_in_clause", "range_clause", "foreach_statement", "for_each_statement", "enhanced_for_statement", "for_expression", "for_range_loop"})
_CHOICES = frozenset({"conditional_expression", "ternary_expression", "subscript", "subscript_expression", "index_expression", "element_access_expression", "boolean_operator", "binary_expression", "if_expression", "when_expression", "match_expression", "elvis_expression"})

_NAME = r"[A-Za-z_$][\w$]*"
_DOT = re.compile(r"\s*(\??\.)\s*")
_BARE = re.compile(rf"(?:new )?({_NAME})(?:\?\.)?")
_THROUGH = {"typescript": re.compile(rf"({_NAME})\??\.(?:call|apply)"), "ruby": re.compile(rf"({_NAME})&?\.(?:call|yield|\(\))?")}
_FUNCTIONAL = re.compile(r"(?:.*\.)?(?:Runnable|Callable|Comparator|\w*(?:Consumer|Supplier|Function|Predicate|Operator))\s*(?:<.*>)?")
_FUNCTIONAL_CALL = re.compile(rf"({_NAME})\.(?:run|call|accept|get|apply|test|compare|(?:apply|get)As(?:Int|Long|Double|Boolean))")
_NEVER = frozenset({"self", "cls", "this", "super"})


def _names(node: Node, src: bytes) -> list[Node]:
    """The names a parameter or a pattern binds, without its types and default values."""
    out, stack = [], [node]
    while stack:
        cur = stack.pop()
        if cur.type in _NAMES:
            out.append(cur)
            continue
        first_only = cur.type == "parameter" and cur.child_by_field_name("name") is None and cur.child_by_field_name("pattern") is None      # Kotlin
        for i, c in enumerate(cur.children):
            field = cur.field_name_for_child(i)
            if not c.is_named or c.type.endswith(("type", "annotation", "modifiers", "type_list")) or field in _NOT_NAMES or c.type in ("decorator", "attribute_list"):
                continue
            if field == "value" and cur.type not in ("pair_pattern", "for_statement") or field == "parameters":
                continue
            stack.append(c)
            if first_only:
                break
    return out


def _text(node: Node, src: bytes) -> str:
    return src[node.start_byte:node.end_byte].decode("utf-8", errors="replace").strip()


def _held(value: Node | None, pattern: Node, src: bytes, spec: LanguageSpec) -> str | None:
    """What a name is given: DYNAMIC, the text of the call or name it comes from, or None when it is a function written there."""
    while value is not None and value.type in _WRAPPERS and value.named_children:
        value = value.named_children[0]
    if value is None or value.type in _LITERALS:
        return None
    if value.type in _CHOICES:
        return DYNAMIC
    if value.type in spec.call_nodes:
        callee = value.child_by_field_name("function") or value.child_by_field_name("method") or value.child_by_field_name("name") or value.child_by_field_name("constructor") or (value.named_children[0] if value.named_children else value)
        return "call " + _text(callee, src)[-200:]
    if value.type in _NAMES:
        return ("part " if pattern.type not in _NAMES else "name ") + _text(value, src)
    if value.type in _MEMBERS:
        return "call " + _text(value, src)[-200:]
    return None


def _made_for_a_promise(function: Node, src: bytes) -> bool:
    call = function.parent.parent if function.parent is not None else None
    return call is not None and call.type == "new_expression" and _text(call, src).startswith("new Promise")


def _scope(function: Node, src: bytes, spec: LanguageSpec) -> dict[str, tuple[str | None, str]]:
    """name -> (what it holds, its type as written) for each name the function binds itself."""
    held: dict[str, tuple[str | None, str]] = {}

    def bind(name: Node, value: str | None, kind: str = "") -> None:
        text = _text(name, src)
        if text not in _NEVER and (text not in held or held[text][0] != DYNAMIC):
            held[text] = (value, kind)

    promise = _made_for_a_promise(function, src)
    single = function.child_by_field_name("parameter")          # `cb => cb(1)`
    if single is not None and single.type in _NAMES:
        bind(single, None if promise else DYNAMIC)
    stack = list(reversed(function.children))
    while stack:
        cur = stack.pop()
        kind = cur.type
        if kind in spec.function_nodes:
            continue
        if kind in _PARAMETERS:
            for part in ([cur] if kind == "parameter" else cur.named_children):
                if part.type == "function_declarator":
                    continue
                given = part.child_by_field_name("type")
                for name in _names(part, src):
                    bind(name, None if promise else DYNAMIC, " ".join(_text(given, src).split()) if given is not None else "")
            continue
        if kind in ("function_declarator", "function_definition") and spec.name in ("c", "cpp"):
            stack.extend(reversed(cur.children))
            continue
        if kind in _LOOPS:
            left = cur.child_by_field_name("left") or cur.child_by_field_name("pattern") or cur.child_by_field_name("name") or cur.child_by_field_name("declarator") \
                or next((c for c in cur.named_children if c.type == "variable_declaration"), None)
            for name in _names(left, src) if left is not None else ():
                bind(name, DYNAMIC)
        elif kind in DECLARES and not (cur.parent is not None and cur.parent.type == "initializer_expression"):       # C#: `new D { Text = x }`
            for left, value in sides(cur, src):
                for name in _names(left, src):
                    bind(name, _held(value, left, src, spec))
        stack.extend(reversed(cur.children))
    return held


def held_by(node: Node, callee: str, spec: LanguageSpec, src: bytes, shared: dict) -> str:
    """For a call through a name that a function binds: DYNAMIC, or the callee the name's value came from. "" for any other call."""
    if spec.name == "swift" and b"[" == src[(at := node.start_byte + len(callee.encode())):at + 1]:
        return ""                                               # `xs[1]`
    callee = _DOT.sub(r"\1", callee)
    through = _THROUGH.get(spec.name)
    if spec.name == "java":
        m = _FUNCTIONAL_CALL.fullmatch(callee)
    else:
        m = through.fullmatch(callee) if through is not None else None
        if m is None and spec.name not in ("ruby", "php"):
            m = _BARE.fullmatch(callee)
    if m is None:
        return ""
    name = m.group(1)
    for _ in range(4):                                          # `a = b; a()`
        found, cur = None, node.parent
        while cur is not None and found is None:
            if cur.type in spec.function_nodes or cur.parent is None:
                key = ("held", cur.id)
                if key not in shared:
                    shared[key] = _scope(cur, src, spec)
                found = shared[key].get(name)
            cur = cur.parent
        if found is None:
            return ""
        value, kind = found
        if spec.name == "java" and not _FUNCTIONAL.fullmatch(kind):
            return ""
        if value is None or value == DYNAMIC:
            return value or ""
        how, _, source = value.partition(" ")
        if how == "call":
            return "" if source in ("require", "import") or source.endswith(name) else source
        if source == name:
            return ""
        name = source
    return ""
