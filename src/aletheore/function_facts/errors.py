"""What happens to errors: raised, returned as a value, swallowed, turned into another, retried, or handled in some other way.

A `catch` says which errors it takes; its body says what becomes of them. Languages without exceptions return errors, so there
the returned value and the ignored result are read instead."""
from __future__ import annotations

import re
from typing import Callable, Iterator

from tree_sitter import Node

from .cut import digest, one_line
from .forms import loose
from .model import ErrorFact, Raise
from .redact import redact_text
from .spec import LanguageSpec

DISCARDED = "discarded"        # Go: a result nobody looks at. `resolve.py` keeps it only when the function called returns an error

_BODIES = frozenset({"block", "statement_block", "compound_statement", "statements", "then", "body_statement"})
_COMMENTS = frozenset({"comment", "line_comment", "block_comment", "multiline_comment"})
_NOTHING = re.compile(r"(?:pass|\.\.\.|return|continue|next|nil|null|(?:return\s+)?(?:None|nil|null|undefined))?\s*;?")
_WAIT = re.compile(r"(?i)[\w.:$>-]*(?:sleep|delay|wait|backoff)\w*\s*\(.*")
_LOOPS = frozenset({
    "for_statement", "while_statement", "do_statement", "do_while_statement", "repeat_while_statement", "enhanced_for_statement", "foreach_statement", "for_range_loop",
    "for_in_statement", "while", "until", "for", "loop_expression", "while_expression", "for_expression",
})
_NAMES = frozenset({"identifier", "simple_identifier", "variable_name"})
_TRY = frozenset({"try_statement", "try_expression", "do_statement", "try_with_resources_statement"})
_ERRNO = r"E(?:[A-Z]+[0-9]*|M_[A-Z]+)"          # `EINVAL`, `E2BIG` has its digit first
_NEGATIVE = re.compile(rf"-\s*({_ERRNO}|E2BIG)\b")
_GO_ERROR = re.compile(r"(?:errors\.\w+|fmt\.Errorf|(?:\w+\.)*Err[A-Z_]\w*|(?:\w+\.)*new\w*Err(?:or)?|(?:\w+\.)*\w*Error)", re.ASCII)

KindOf = Callable[[Node, LanguageSpec, bytes], "str | None"]
RaiseOf = Callable[[Node, LanguageSpec, bytes], Raise]


def _text(node: Node | None, src: bytes) -> str:
    return one_line(src[node.start_byte:node.end_byte]) if node is not None else ""


def _named(node: Node) -> list[Node]:
    return [c for c in node.named_children if c.type not in _COMMENTS]


def _inside(node: Node, spec: LanguageSpec) -> Iterator[Node]:
    """Everything under `node` that runs with it, so not the functions written there."""
    stack = list(reversed(node.named_children))
    while stack:
        cur = stack.pop()
        if cur.type in spec.function_nodes:
            continue
        yield cur
        stack.extend(reversed(cur.named_children))


def _statements(body: Node | None) -> list[Node]:
    out: list[Node] = []
    for c in _named(body) if body is not None else ():
        out += _statements(c) if c.type in _BODIES else [c]
    return out


def _head(node: Node | None, src: bytes) -> str:
    """The name of an error value: `MyErr::Bad` for `MyErr::Bad(1)`, `NotFound` for `&NotFound{}`."""
    text = _text(node, src).lstrip("&*").removeprefix("new ")
    m = re.match(r"[\w.:$]+!?", text)
    return m.group() if m else text[:60]


def caught(node: Node, body: Node | None, src: bytes) -> str:
    """The error types a catch clause names, as written."""
    for name in ("type", "exceptions"):
        found = node.child_by_field_name(name)
        if found is not None:
            return _text(found, src)
    for c in _named(node):
        if c == body or c.type in _BODIES:
            break
        if c.type == "catch_formal_parameter":
            return _text(next((k for k in c.named_children if k.type == "catch_type"), None), src)
        if c.type == "catch_declaration":
            return _text(c.child_by_field_name("type"), src)
        if c.type == "user_type":
            return _text(c, src)
        if c.type == "parameter_list":
            param = next((k for k in c.named_children if k.type == "parameter_declaration"), None)
            return _text(param.child_by_field_name("type"), src) if param is not None else _text(c, src).strip("() ")
        if c.type == "pattern":                                   # Swift
            text = _text(c, src)
            named = re.fullmatch(r"(?:let|var)\s+\w+(?:\s+as\s+(.+))?", text)
            return (named.group(1) or "") if named else text.removeprefix("is ")
        if c.type == "as_pattern":
            return _text(c.named_children[0], src).strip("() ")
        if c.type not in ("catch_keyword", "exception_variable", "identifier") or node.type.startswith("except"):
            return _text(c, src).strip("() ")
    return ""


def _retries(node: Node, body: Node | None, spec: LanguageSpec, src: bytes, kind_of: KindOf) -> bool:
    if any(n.type == "retry" for n in _inside(node, spec)):
        return True                                               # Ruby
    whole = node.parent
    while whole is not None and whole.type not in _TRY:
        whole = whole.parent
    around = whole.parent if whole is not None else None
    loops = _LOOPS - {"do_statement"} if spec.name == "swift" else _LOOPS
    while around is not None and around.type not in loops and around.type not in spec.function_nodes:
        around = around.parent
    if whole is None or around is None or around.type not in loops:
        return False
    if any((kind := kind_of(s, spec, src)) and not (kind == "jump" and _text(s, src).startswith(("continue", "next"))) for s in _leaves(body, spec)):
        return False
    tried = next((c for c in whole.named_children if c.type in _BODIES), None)
    if tried is None:
        return False
    return any((kind := kind_of(n, spec, src)) == "return" or (kind == "jump" and _text(n, src).startswith("break")) for n in _inside(tried, spec))


def _leaves(body: Node | None, spec: LanguageSpec) -> list[Node]:
    return [k for s in _statements(body) for k in ([s, *s.named_children] if s.type == "expression_statement" else [s])]


def _what_becomes(node: Node, body: Node | None, spec: LanguageSpec, src: bytes, kind_of: KindOf, raise_of: RaiseOf) -> tuple[str, str]:
    """(how, to) for a handler `node` with this body."""
    if body is not None and _retries(node, body, spec, src, kind_of):
        return "retried", ""
    header = set(re.findall(r"\$?\w+", _text(node, src)[: (body.start_byte - node.start_byte)] if body is not None else ""))
    again = False
    for n in (body, *_inside(body, spec)) if body is not None else ():
        if n.type == "identifier" and n.text == b"raise" and spec.name == "ruby" and (n.parent is None or n.parent.type != "call"):
            again = True
        if kind_of(n, spec, src) != "raise":
            continue
        parts = [c for c in n.named_children if not c.type.endswith("_keyword")]
        if not parts and n.type != "call":
            again = True                                          # `raise`, `throw;`
            continue
        expr = parts[-1] if parts else n
        expr = expr.named_children[0] if expr.type == "argument_list" and expr.named_children else parts[0] if parts else n
        if expr.type in _NAMES and _text(expr, src) in header:
            again = True                                          # `throw e`
            continue
        fact = raise_of(n, spec, src)
        return "translated", fact.exc_type if len(fact.exc_type) < 80 else f"{fact.exc_type}\n{fact.sha}"        # it was cut
    if again:
        return "rethrown", ""
    statements = _statements(body)
    quiet = all(_NOTHING.fullmatch(_text(s, src)) or _WAIT.fullmatch(_text(s, src)) for s in statements)
    return "swallowed" if quiet else "handled", ""


def _catch(node: Node, spec: LanguageSpec, src: bytes, kind_of: KindOf, raise_of: RaiseOf) -> tuple[str, str, str]:
    body = node.child_by_field_name("body") or next((c for c in reversed(node.named_children) if c.type in _BODIES), None)
    how, to = _what_becomes(node, body, spec, src, kind_of, raise_of)
    return caught(node, body, src), how, to


def _in_catch(node: Node, spec: LanguageSpec) -> bool:
    cur = node.parent
    while cur is not None and cur.type not in spec.function_nodes:
        if cur.type in HANDLER_NODES or cur.type in spec.catch_nodes:
            return True
        cur = cur.parent
    return False


def _go_return(node: Node, src: bytes) -> Iterator[tuple[str, str, str]]:
    values = [v for c in _named(node) for v in (c.named_children if c.type == "expression_list" else [c])]
    for value in values:
        head = _head(value, src)
        if value.type in ("identifier", "selector_expression", "call_expression", "composite_literal", "unary_expression") and _GO_ERROR.fullmatch(head):
            yield head, "returned", ""
        elif value.type == "identifier" and _is_checked(value, head, src):
            yield head, "returned", ""


def _is_checked(node: Node, name: str, src: bytes) -> bool:
    cur = node.parent
    while cur is not None and cur.type != "function_declaration":
        if cur.type == "if_statement" and re.search(rf"\b{re.escape(name)}\s*!=\s*nil\b", _text(cur.child_by_field_name("condition"), src)):
            return True
        cur = cur.parent
    return False


def _go_discard(node: Node, src: bytes) -> Iterator[tuple[str, str, str]]:
    if node.type == "expression_statement":
        call = node.named_children[0] if node.named_children else None
    else:
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        call = right.named_children[0] if left is not None and right is not None and len(right.named_children) == 1 and _text(left, src).split(",")[-1].strip() == "_" else None
    if call is not None and call.type == "call_expression":
        yield "", DISCARDED, _text(call.child_by_field_name("function"), src)[:120]


def _rust(node: Node, src: bytes) -> Iterator[tuple[str, str, str]]:
    kind = node.type
    if kind == "try_expression":
        yield "", "returned", ""
    elif kind == "macro_invocation":
        name = _text(node.child_by_field_name("macro"), src)
        if name.split("::")[-1] in ("bail", "ensure"):
            yield f"{name}!", "returned", ""
    elif kind == "let_declaration":
        value = node.child_by_field_name("value")
        if _text(node.child_by_field_name("pattern"), src) == "_" and value is not None and value.type in ("call_expression", "await_expression"):
            yield "", "swallowed", ""
    elif kind == "match_arm":
        if _text(node.child_by_field_name("pattern"), src).startswith("Err(") and re.fullmatch(r"\{\s*\}|\(\s*\)", _text(node.child_by_field_name("value"), src)):
            yield "", "swallowed", ""
    elif kind == "call_expression":
        fn, args = node.child_by_field_name("function"), node.child_by_field_name("arguments")
        given = _named(args) if args is not None else []
        if _text(fn, src) == "Err" and given:
            yield _head(given[0], src), "returned", ""
        elif fn is not None and fn.type == "field_expression":
            method = _text(fn.child_by_field_name("field"), src)
            if method == "ok" and not given:
                yield "", "swallowed", ""
            elif method == "map_err" and given:
                made = given[0].child_by_field_name("body") if given[0].type == "closure_expression" else given[0]
                made = _named(made)[-1] if made is not None and made.type == "block" and _named(made) else made
                yield "", "translated", _head(made, src)


def _c(node: Node, src: bytes) -> Iterator[tuple[str, str, str]]:
    if node.type == "return_statement":
        for m in _NEGATIVE.finditer(_text(node, src)):
            yield m.group(1), "returned", ""
    elif _text(node.child_by_field_name("left"), src) == "errno":
        right = _text(node.child_by_field_name("right"), src)
        if re.fullmatch(rf"{_ERRNO}|E2BIG", right):
            yield right, "returned", ""


HANDLER_NODES = frozenset({"catch_clause", "catch_block", "except_clause", "except_group_clause", "rescue"})
_OTHER: dict[str, frozenset[str]] = {
    "python": frozenset({"with_item"}),
    "ruby": frozenset({"rescue_modifier"}),
    "swift": frozenset({"try_expression"}),
    "php": frozenset({"error_suppression_expression"}),
    "typescript": frozenset({"call_expression"}),
    "go": frozenset({"return_statement", "expression_statement", "assignment_statement", "short_var_declaration"}),
    "rust": frozenset({"try_expression", "macro_invocation", "let_declaration", "match_arm", "call_expression"}),
    "c": frozenset({"return_statement", "assignment_expression"}),
    "cpp": frozenset({"return_statement", "assignment_expression"}),
}


_NODES = {language: HANDLER_NODES | nodes for language, nodes in _OTHER.items()}


def error_nodes(spec: LanguageSpec) -> frozenset[str]:
    return _NODES.get(spec.name, HANDLER_NODES)


def _other(node: Node, spec: LanguageSpec, src: bytes, kind_of: KindOf, raise_of: RaiseOf) -> Iterator[tuple[str, str, str]]:
    language = spec.name
    if language == "go":
        yield from _go_return(node, src) if node.type == "return_statement" else _go_discard(node, src)
    elif language == "rust":
        yield from _rust(node, src)
    elif language in ("c", "cpp"):
        yield from _c(node, src)
    elif language == "php":
        yield "", "swallowed", ""
    elif language == "ruby":
        quiet = _NOTHING.fullmatch(_text(node.child_by_field_name("handler"), src))
        yield "", "swallowed" if quiet else "handled", ""
    elif language == "swift":
        if any(c.type == "try_operator" and _text(c, src) == "try?" for c in node.children):
            yield "", "swallowed", ""
    elif language == "python":
        call = node.child_by_field_name("value")
        if call is not None and call.type == "call" and _text(call.child_by_field_name("function"), src) in ("suppress", "contextlib.suppress"):
            yield _text(call.child_by_field_name("arguments"), src).strip("() "), "swallowed", ""
    elif language == "typescript":
        fn, args = node.child_by_field_name("function"), node.child_by_field_name("arguments")
        if fn is None or fn.type != "member_expression" or _text(fn.child_by_field_name("property"), src) != "catch" or args is None or not args.named_children:
            return
        handler = args.named_children[0]
        body = handler.child_by_field_name("body")
        if body is None or body.type != "statement_block":
            yield "", "swallowed" if body is not None and _NOTHING.fullmatch(_text(body, src)) else "handled", ""
        else:
            yield "", *_what_becomes(handler, body, spec, src, kind_of, raise_of)


def errors_of(node: Node, spec: LanguageSpec, src: bytes, kind_of: KindOf, raise_of: RaiseOf) -> Iterator[ErrorFact]:
    found = [_catch(node, spec, src, kind_of, raise_of)] if node.type in HANDLER_NODES else _other(node, spec, src, kind_of, raise_of)
    for kind, how, to in found:
        yield ErrorFact(node.start_point[0] + 1, kind[:120], how, to.split("\n")[0][:120], digest(redact_text(f"{loose(kind)}\n{loose(to)}")))


def raised(node: Node, fact: Raise, spec: LanguageSpec) -> ErrorFact | None:
    """The raise as an error fact, unless a catch around it already says what it does."""
    return None if _in_catch(node, spec) else ErrorFact(fact.line, fact.exc_type, "raised", sha=fact.sha)
