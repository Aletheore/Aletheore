"""What code tests, reads by key and deletes.

A guard is recorded only for a branch that leaves. Here every condition is: `if`, ternary, loop, `switch` and its cases. Each has a
normal form in which formatting does not show, so two versions of a condition compare equal exactly when their code is the same.
The node types are shared by the 13 grammars; no two of them use one name for different things here."""
from __future__ import annotations

import re
from typing import Iterator

from tree_sitter import Node

from .cut import HASHED, digest, one_line
from .model import Condition, FieldAccess
from .redact import redact_text
from .settings import _ASSIGN, _LISTS, _WRAPPERS, _field
from .spec import LanguageSpec

TEXT_CAP = 160

_IF = frozenset({"if_statement", "if_expression", "elif_clause", "else_if_clause", "if", "unless", "elsif", "if_modifier", "unless_modifier", "guard_statement"})
_FILTER = frozenset({"if_clause", "catch_filter_clause"})                       # `for q in xs if q`, `catch (E) when (x)`
TERNARY_NODES = frozenset({"conditional_expression", "ternary_expression", "conditional"})
LOOP_NODES = frozenset({
    "while_statement", "while_expression", "do_statement", "do_while_statement", "repeat_while_statement", "for_statement", "for_expression", "enhanced_for_statement",
    "foreach_statement", "for_range_loop", "for_in_statement", "while", "until", "for", "while_modifier", "until_modifier",
})
_SWITCH = frozenset({
    "switch_statement", "match_statement", "switch_expression", "when_expression", "expression_switch_statement", "type_switch_statement", "match_expression", "case", "case_match",
})
CASE_NODES = frozenset({
    "case_clause", "switch_case", "switch_default", "switch_block_statement_group", "switch_rule", "when_entry", "switch_section", "switch_expression_arm", "expression_case",
    "default_case", "type_case", "communication_case", "match_arm", "case_statement", "default_statement", "match_conditional_expression", "match_default_expression", "when",
    "in_clause", "switch_entry",
})
_SHORT_CIRCUIT = frozenset({"binary_expression", "boolean_operator", "binary"})
_AS_STATEMENT = frozenset({"expression_statement", "body_statement", "then", "else", "do"})
_NEGATED = frozenset({"unless", "unless_modifier", "guard_statement", "until", "until_modifier"})
CONDITION_NODES = _IF | _FILTER | TERNARY_NODES | LOOP_NODES | _SWITCH | CASE_NODES | _SHORT_CIRCUIT | {"let_declaration"}

_KEYED = frozenset({"subscript", "subscript_expression", "array_access", "index_expression", "element_access_expression", "element_reference"})
_DELETE = frozenset({"delete_statement", "unset_statement", "delete_expression"})
ACCESS_NODES = _KEYED | _DELETE | {"unary_expression", "conditional_access_expression", "call_expression"}

_COMMENTS = frozenset({"comment", "line_comment", "block_comment", "multiline_comment"})
_STRINGS = frozenset({
    "string", "string_literal", "template_string", "interpreted_string_literal", "raw_string_literal", "encapsed_string", "line_string_literal", "multi_line_string_literal",
    "verbatim_string_literal", "interpolated_string_expression",
})
_OPEN, _CLOSE = "([{", ")]}"
_PLAIN_NAMES = frozenset({"identifier", "variable_name"})

Token = tuple[str, int, int]


def _string(raw: str) -> str:
    """A string as written, except that `'a'` is `"a"` when the quotes cannot change what it holds."""
    inner = raw[1:-1]
    return f'"{inner}"' if len(raw) > 1 and raw[0] == raw[-1] == "'" and not any(c in inner for c in "\\$#`\"'") else raw


def _tokens(node: Node, src: bytes, start: int, end: int, spec: LanguageSpec | None) -> list[Token]:
    """The code between two offsets inside `node` as its smallest pieces, without comments and line breaks."""
    out: list[Token] = []

    def add(s: int, e: int) -> None:
        s, e = max(s, start), min(e, end)
        text = one_line(src[s:e]) if s < e else ""
        if text and not (text == "\\" and b"\n" in src[s:e + 2]):        # a line continuation is a line break
            out.append((text, s, e))

    stack: list[Node | tuple[int, int]] = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, tuple):
            add(*cur)
            continue
        if cur.end_byte <= start or cur.start_byte >= end or cur.type in _COMMENTS:
            continue
        if cur.type in _STRINGS:
            out.append((_string(src[cur.start_byte:cur.end_byte].decode("utf-8", errors="replace")), cur.start_byte, cur.end_byte))
            continue
        kids = cur.children
        if not kids:
            add(cur.start_byte, cur.end_byte)
            continue
        body = cur.child_by_field_name("body") if spec is not None and cur.type in spec.function_nodes else None
        single = cur.type in ("tuple", "tuple_expression") and len(cur.named_children) == 1
        parts: list[Node | tuple[int, int]] = []
        at = cur.start_byte
        for kid in kids:
            if kid.start_byte > at:
                parts.append((at, kid.start_byte))          # text that the grammar gives no node: usually only spaces
            if body is None or kid != body:                 # a function written here has facts of its own
                parts.append(kid)
            at = max(at, kid.end_byte)
        parts.append((at, cur.end_byte))
        if single:
            out.append(("tuple", cur.start_byte, cur.start_byte))       # `(1,)` is not `(1)`
        stack.extend(reversed(parts))
    return out


def _trim(tokens: list[Token]) -> list[Token]:
    """Without the brackets around the whole, and the punctuation that ends a statement."""
    while tokens and tokens[-1][0] in (";", ":"):
        tokens = tokens[:-1]
    while len(tokens) > 2 and tokens[0][0] == "(" and tokens[-1][0] == ")":
        depth = 0
        for i, (text, _, _) in enumerate(tokens):
            depth += (text == "(") - (text == ")")
            if depth == 0:
                break
        if i != len(tokens) - 1:
            break
        tokens = tokens[1:-1]
    return tokens


def _join(tokens: list[Token]) -> str:
    texts = [t for t, _, _ in tokens]
    return " ".join(t for i, t in enumerate(texts) if not (t == "," and i + 1 < len(texts) and texts[i + 1] in _CLOSE))


def normal_form(node: Node, src: bytes, spec: LanguageSpec | None = None) -> str:
    return _join(_trim(_tokens(node, src, node.start_byte, node.end_byte, spec)))


def _between(node: Node) -> tuple[int, int] | None:
    """What a `for` without a condition says it goes over: `q in xs`."""
    kids = node.children
    body = node.child_by_field_name("body")
    end = body.start_byte if body is not None else node.end_byte
    opened = next((k for k in kids if k.type == "("), None)
    if opened is not None:
        if any(k.type == ";" and k.start_byte < end for k in kids):      # not the one after `endforeach`
            return None                                     # `for (;;)`
        closed = next((k for k in reversed(kids) if k.type == ")" and k.end_byte <= end), None)
        return (opened.end_byte, closed.start_byte) if closed is not None else None
    end = next((k.start_byte for k in kids if k.type in ("{", ":", "block", "statements") and k.start_byte < end), end)
    first = next((k for k in node.named_children if k.type != "label"), None)
    return (first.start_byte, end) if first is not None and first.start_byte < end else None


def _case_label(node: Node) -> tuple[int, int]:
    body = _field(node, "body", "consequence")
    ends = [k.start_byte for k in node.children if k.type in (":", "->", "=>", "then")]
    if node.type in ("switch_block_statement_group", "switch_section") and ends:
        return node.start_byte, ends[-1]                    # `case 1: case 2:` are one clause
    return node.start_byte, ends[0] if ends else body.start_byte if body is not None else node.end_byte


def label_text(node: Node, src: bytes) -> tuple[str, int]:
    """(the label of a case as written, where the label ends)."""
    start, end = _case_label(node)
    return re.sub(r"^(?:case|when|in)\b\s*", "", one_line(src[start:end])).rstrip(" :"), end


def loop_text(node: Node, src: bytes) -> str:
    span = _span(node, src)
    if span is None:
        return ""
    text = one_line(src[span[0]:span[1]])
    text = text[1:-1] if text.startswith("(") and text.endswith(")") else text
    return f"not ({text})" if span[3] else text


def _span(node: Node, src: bytes) -> tuple[int, int, str, bool] | None:
    """(start, end, form, negated) of the condition `node` tests, or None."""
    kind = node.type
    if kind in _SHORT_CIRCUIT:
        if node.parent is None or node.parent.type not in _AS_STATEMENT or len(node.named_children) < 2:
            return None
        op = next((k.type for k in node.children if not k.is_named and k.type in ("&&", "||", "and", "or")), None)
        left = node.named_children[0]
        return (left.start_byte, left.end_byte, "if", op in ("||", "or")) if op else None       # `ready && start()`
    if kind == "if_clause" and node.parent is not None and node.parent.type in CASE_NODES:
        return None                                         # Python: part of the case's own label
    if kind == "let_declaration":                                                               # Rust: `let Some(v) = o else { return }`
        left, right = _field(node, "pattern"), _field(node, "value")
        return (left.start_byte, right.end_byte, "if", True) if node.child_by_field_name("alternative") is not None and left is not None and right is not None else None
    if kind in CASE_NODES:
        return (*_case_label(node), "case", False)
    if kind in _SWITCH:
        subject = _field(node, "condition", "value", "subject", "expr")
        if subject is None and node.named_children and kind in ("switch_expression", "when_expression"):
            subject = node.named_children[0]
        if subject is None or subject.type in CASE_NODES:
            return None
        return subject.start_byte, subject.end_byte, "switch", False
    form = "loop" if kind in LOOP_NODES else "ternary" if kind in TERNARY_NODES else "if"
    holder = next((k for k in node.named_children if k.type == "for_clause"), node) if form == "loop" else node
    conds = [c for c in holder.children_by_field_name("condition") if c.type not in (";", "empty_statement")]
    if conds:
        return conds[0].start_byte, conds[-1].end_byte, form, kind in _NEGATED
    if holder is not node:
        return None
    if form == "loop":
        between = _between(node)
        return (*between, form, False) if between is not None else None
    kids = [k for k in node.named_children if k.type not in _COMMENTS]
    only = kids[1] if form == "ternary" and len(kids) > 2 else kids[0] if kind in _FILTER and kids else None        # Python does not name them
    return (only.start_byte, only.end_byte, form, False) if only is not None else None


def condition_of(node: Node, spec: LanguageSpec, src: bytes, exits: bool) -> Condition | None:
    span = _span(node, src)
    if span is None:
        return None
    start, end, form, negated = span
    tokens = _tokens(node, src, start, end, spec)
    if form == "case" and tokens and tokens[0][0] in ("case", "when", "in"):
        tokens = tokens[1:]
    tokens = _trim(tokens)
    if not tokens:
        return None
    text, normal = one_line(src[tokens[0][1]:tokens[-1][2]]), _join(tokens)
    if negated:
        text, normal = f"not ({text})", f"not ({normal})"
    text, normal = redact_text(text[:HASHED]), redact_text(normal[:HASHED])
    sha = digest(normal) if max(len(text), len(normal)) > TEXT_CAP else ""
    return Condition(node.start_point[0] + 1, _cut(text), _cut(normal), form, exits, sha)


def _cut(text: str) -> str:
    return text if len(text) <= TEXT_CAP else text[: TEXT_CAP - 1] + "…"


def _is_keyed(node: Node, src: bytes) -> bool:
    if node.type == "call_expression":                      # Swift writes `d["k"]` as a call
        last = node.named_children[-1] if node.named_children else None
        return last is not None and last.type == "call_suffix" and src[last.start_byte:last.start_byte + 1] == b"["
    if node.type == "conditional_access_expression":        # C#: `d?["k"]`
        return node.named_children[-1].type == "element_binding_expression"
    return node.type in _KEYED


def _is_written(node: Node) -> bool:
    cur, parent = node, node.parent
    while parent is not None and (parent.type in _LISTS or parent.type in _WRAPPERS):
        cur, parent = parent, parent.parent
    return parent is not None and parent.type in _ASSIGN and _field(parent, "left", "target") in (cur, node)


def _deleted(node: Node) -> list[Node]:
    if node.type == "unary_expression":
        return [node.named_children[-1]] if node.children[0].type == "delete" and node.named_children else []
    kids = [k for k in node.named_children if k.type not in _COMMENTS]
    if len(kids) == 1 and kids[0].type in _LISTS:
        kids = kids[0].named_children
    return [k for k in kids if node.type == "delete_expression" or k.type not in _PLAIN_NAMES]      # `del x` only ends a name


def accesses_of(node: Node, src: bytes, taken: set[int]) -> Iterator[FieldAccess]:
    """Reads by key and deletes. `taken` holds the ids of nodes already recorded as deleted."""
    line = node.start_point[0] + 1

    def access(n: Node, mode: str) -> FieldAccess:
        return FieldAccess(line, _cut(redact_text(one_line(src[n.start_byte:n.end_byte])[:HASHED])), mode)

    if node.type in _DELETE or node.type == "unary_expression":
        for target in _deleted(node):
            taken.add(target.id)
            yield access(target, "delete")
        return
    if not _is_keyed(node, src) or node.id in taken or _is_written(node):
        return
    parent = node.parent
    if parent is not None and (parent.type == "type" or (_is_keyed(parent, src) and parent.named_children[0] == node)):
        return                                              # a type such as `dict[str, int]`, or the `a["b"]` of `a["b"]["c"]`
    yield access(node, "key_read")
