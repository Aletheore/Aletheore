"""The code of a file with its formatting removed, for comparing two versions of it.

Two pieces of code have the same form exactly when a formatter could turn one into the other: line breaks, comments, trailing commas, the
kind of quote and brackets that change nothing do not show. Brackets are written by what the parser found, not by what the source has, so
`a and (b)` is `a and b` and `(a && b) || c` is `a && b || c`, while `(a || b) && c` stays itself.

A file is read into one list of pieces once, and each fact takes its part of the list."""
from __future__ import annotations

import re
from bisect import bisect_left
from typing import Callable

from tree_sitter import Node

from .cut import HASHED, digest, heredoc_text, one_line
from .members import body_of
from .redact import redact_text
from .spec import LanguageSpec
from .work import spend

COMMENTS = frozenset({"comment", "line_comment", "block_comment", "multiline_comment"})
STRINGS = frozenset({
    "string", "string_literal", "template_string", "interpreted_string_literal", "raw_string_literal", "encapsed_string", "line_string_literal", "multi_line_string_literal",
    "verbatim_string_literal", "interpolated_string_expression",
})
_PARENS = frozenset({"parenthesized_expression", "parenthesized_statements"})
_ASSIGNS = frozenset({"assignment_expression", "augmented_assignment_expression", "named_expression", "assignment"})
_FUNCTIONS = frozenset({"lambda", "lambda_expression", "arrow_function", "function_expression", "closure_expression"})
# Expressions an operator joins: the ones whose meaning depends on brackets.
_JOINED = frozenset({
    "binary_expression", "binary_operator", "boolean_operator", "comparison_operator", "not_operator", "unary_operator", "conditional_expression", "ternary_expression",
    "conditional", "binary", "unary", "unary_expression", "prefix_expression", "postfix_expression", "prefix_unary_expression", "postfix_unary_expression", "update_expression",
    "additive_expression", "multiplicative_expression", "comparison_expression", "equality_expression", "conjunction_expression", "disjunction_expression", "infix_expression",
    "range_expression", "as_expression", "satisfies_expression", "cast_expression", "type_cast_expression", "is_expression", "instanceof_expression", "elvis_expression",
    "nil_coalescing_expression", "reference_expression", "pointer_expression", "await", "await_expression", "unary_op_expression", "error_suppression_expression",
    "sizeof_expression", "co_await_expression", "clone_expression",
})
_NEEDS = _JOINED | _ASSIGNS | _FUNCTIONS
# What is written straight behind an expression and binds to its last part.
_BEHIND = frozenset({
    "attribute", "member_expression", "member_access_expression", "field_access", "navigation_expression", "selector_expression", "field_expression", "call", "call_expression",
    "invocation_expression", "method_invocation", "member_call_expression", "function_call_expression", "subscript", "subscript_expression", "index_expression", "array_access",
    "element_access_expression", "element_reference", "try_expression", "non_null_expression", "conditional_access_expression", "nullsafe_member_call_expression",
    "nullsafe_member_access_expression", "scoped_call_expression", "slice_expression", "type_assertion_expression", "new_expression",
})
_MADE = frozenset({"new_expression", "object_creation_expression"})
_KEEP = frozenset({"sequence_expression", "comma_expression", "yield", "yield_expression", "generator_expression"})       # `f((a, b))` is not `f(a, b)`
# Python: a tuple needs no brackets here
_BARE_TUPLE = frozenset({"return_statement", "assignment", "augmented_assignment", "for_statement", "for_in_clause", "expression_statement", "yield", "delete_statement"})
_TUPLES = frozenset({"tuple", "tuple_pattern", "tuple_expression"})
_LISTS = frozenset({"expression_list", "pattern_list"})
_QUOTES_EQUAL = frozenset({"python", "typescript"})                 # `'a'` and `"a"` hold the same whatever is inside

_SPECIAL = STRINGS | COMMENTS | _PARENS | _NEEDS | _TUPLES | _LISTS | {"with_clause", "formal_parameters", "concatenated_string", "heredoc_beginning", "heredoc_body"}
_CLOSERS = frozenset(")]}")
_NONE_BEFORE = frozenset((")", "]", ",", ";", ":", ".", "?.", "::", "->"))
_NONE_AFTER = frozenset(("(", "[", ".", "?.", "::", "->", "!", "~", "@", "$", ""))
_WORDS_BEFORE_BRACKET = frozenset("and or not in if is return else elif while".split())
_PYTHON_STRING = re.compile(r"""(?s)([A-Za-z]*)(\"\"\"|'''|"|')(.*)\2""")
_ESCAPED = re.compile(r"""(?s)\\(.)|(")""")
_HALF_ESCAPE = re.compile(r"\\(?:x[0-9a-fA-F]*|[0-7]{1,2}|u[0-9a-fA-F]{0,3})\Z")
_QUOTED_PART = re.compile(r"""("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)""", re.S)
_IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*")

_HOLE = "{\0}"                       # stands for the code inside a string while the text around it is worked on
_TYPE_LISTS = ("type_parameters", "type_arguments", "type_parameter_list", "type_argument_list", "template_parameter_list", "template_argument_list")

Span = tuple[int, int]


def _requote(inner: str) -> str:
    return _ESCAPED.sub(lambda m: '\\"' if m.group(2) or m.group(1) == '"' else "'" if m.group(1) == "'" else m.group(), inner)


def string_form(raw: str, language: str) -> str:
    """A string as written, but with double quotes when the kind of quote cannot change what it holds."""
    if language == "python":
        m = _PYTHON_STRING.fullmatch(raw)
        if m is None:
            return raw
        prefix, quote, inner = m.group(1).lower().replace("u", ""), m.group(2), m.group(3)
        if len(quote) == 3:
            return f'{prefix}"""{inner}"""' if quote == '"""' or ('"' not in inner and "\\" not in inner) else prefix + raw[len(m.group(1)):]
        if "f" in prefix and "r" not in prefix and "{" not in inner and "}" not in inner:
            prefix = prefix.replace("f", "")             # nothing is filled in
        if "r" in prefix:
            return f'{prefix}"{inner}"' if quote == '"' or ('"' not in inner and "'" not in inner) else prefix + raw[len(m.group(1)):]
        return f'{prefix}"{_requote(inner)}"'
    if len(raw) < 2 or raw[0] != raw[-1] or raw[0] not in "'\"":
        return raw
    inner = raw[1:-1]
    if language == "typescript":
        return f'"{_requote(inner)}"'
    return f'"{inner}"' if raw[0] == "'" and not any(c in inner for c in "\\$#`\"'") else raw


def _joined_strings(parts: list[str]) -> list[str]:
    """Adjacent literals are one literal: `"a" "b"`."""
    filled = any(p.startswith('f"') for p in parts)
    out: list[str] = []
    for part in parts:
        if filled and part.startswith('"') and not part.startswith('"""'):
            part = "f" + part.replace("{", "{{").replace("}", "}}")
        head = part[: part.find('"') + 1]
        if out and head and out[-1].startswith(head) and out[-1].endswith('"') and '"""' not in (out[-1][len(head) - 1:len(head) + 2], part[len(head) - 1:len(head) + 2]) \
                and _HALF_ESCAPE.search(out[-1][:-1]) is None:
            out[-1] = out[-1][:-1] + part[len(head):]
        else:
            out.append(part)
    return out


def _holes(node: Node) -> list[Node]:
    """The pieces of code inside a string: `{x}`, `${x}`, `#{x}`, `\\(x)`."""
    out, stack = [], list(reversed(node.named_children))
    while stack:
        cur = stack.pop()
        kind = cur.type
        if "escape" in kind or kind.endswith(("content", "fragment", "string_start", "string_end", "_text")):
            continue
        if "interpolat" in kind and kind not in STRINGS or kind in ("template_substitution", "variable_name", "dynamic_variable_name") or not kind.endswith("string"):
            out.append(cur)
        else:
            stack.extend(reversed(cur.named_children))
    return out


def _with_holes(node: Node, holes: list[Node], src: bytes) -> str:
    out, at = b"", node.start_byte
    for hole in holes:
        if node.start_byte <= hole.start_byte < node.end_byte:
            out += src[at:hole.start_byte] + _HOLE.encode()
            at = hole.end_byte
    return (out + src[at:node.end_byte]).decode("utf-8", errors="replace")


class Forms:
    """The pieces of one parsed file, read when the first one is asked for."""

    def __init__(self, root: Node, src: bytes, spec: LanguageSpec | None) -> None:
        self._root, self._src, self._spec = root, src, spec
        self._at: list[int] | None = None                # where each piece starts, in order
        self._ends: list[int] = []                       # where it ends; the same as its start for a bracket the source does not have
        self._texts: list[str] = []                      # the pieces, each with the space that goes before it
        self._literals: list[int] = [0]                  # how many of the pieces before this one could hold a credential
        self._inner: dict[Span, Span] = {}               # what an expression is without the brackets around it
        self._until: dict[int, int] = {}                 # where an added bracket ends, by the piece that opens it
        self._opener: dict[int, int] = {}                # the other way round
        self._bodies: list[Span] = []                    # the bodies of functions, as ranges of pieces

    # ---- reading a file ------------------------------------------------------------------------------------------
    def _read(self) -> None:
        src, spec = self._src, self._spec
        language = spec.name if spec is not None else ""
        functions = spec.function_nodes if spec is not None else frozenset()
        script, rust, go = language == "typescript", language == "rust", language == "go"
        at, ends, texts, literals, inner = [], self._ends, self._texts, self._literals, self._inner
        before, done = "", 0             # the last piece, and the offset up to which the source was read
        opened: list[int] = []           # where the bodies being read begin

        def put(text: str, start: int, end: int, literal: bool = False) -> None:
            nonlocal before, done
            if text in _CLOSERS:
                for i in range(len(texts) - 1, max(len(texts) - 5, -1), -1):       # a trailing comma; a dropped bracket left an empty piece
                    if texts[i]:
                        if texts[i] == ",":
                            texts[i] = ""
                        break
            if text and text not in _NONE_BEFORE and before not in _NONE_AFTER and not (
                    text[0] in "([" and before not in _WORDS_BEFORE_BRACKET and (before[-1].isalnum() or before[-1] in "_)]\"'!>`")):
                texts.append(text if go and before == "]" and (text[0].isalpha() or text[0] in "[*") else " " + text)         # `[]byte`
            else:
                texts.append(text)
            at.append(start)
            ends.append(end)
            literals.append(literals[-1] + literal)
            before = text or before
            done = max(done, end)

        def exactly(text: str, start: int, end: int) -> None:
            """A part of a string: no space is added to it or taken away."""
            nonlocal before, done
            at.append(start)
            ends.append(end)
            texts.append(text)
            literals.append(literals[-1] + 1)
            before = ""
            done = max(done, end)

        def string(text: str, start: int, end: int, holes: list[Node]) -> None:
            """Puts a string: its text here, and the code inside it as code."""
            parts = text.split(_HOLE)
            if not holes or len(parts) != len(holes) + 1:
                put(text, start, end, True)
                return
            put(parts[0], start, holes[0].start_byte, True)
            stack.append((None, "end", (parts[-1], holes[-1].end_byte, end)))
            for i in range(len(holes) - 1, -1, -1):
                stack.append((holes[i], "", False))
                if i:
                    stack.append((None, "exactly", (parts[i], holes[i - 1].end_byte, holes[i].start_byte)))
            stack.append((None, "glue", None))

        def between(start: int) -> None:
            """Text that the grammar gives no node."""
            if start > done and not (gap := src[done:start]).isspace():
                text = one_line(gap)
                if text not in ("", "\\", ";"):
                    put(text, done, start, True)

        # (node, the type it is part of, whether it is the first part), or (None, what to do, its values)
        stack: list[tuple] = [(self._root, "", False)]
        while stack:
            node, holder, first = stack.pop()
            if node is None:
                if holder == "put":
                    put(*first)
                elif holder == "inner":
                    span, start, same = first
                    inner[span] = inner.get(same) or (start, len(at))
                elif holder in ("exactly", "end"):
                    exactly(*first)
                    before = '"' if holder == "end" else ""
                elif holder == "glue":
                    before = ""
                elif holder == "until":
                    self._until[first[0]] = len(at) + first[1]
                    if first[1]:
                        self._opener[len(at)] = first[0]
                elif holder == "open":
                    opened.append(len(at))
                else:
                    self._bodies.append((opened.pop(), len(at)))
                    before = "}"
                continue
            kind = node.type
            special = kind in _SPECIAL
            if special and (kind in COMMENTS or kind == "heredoc_body"):
                between(node.start_byte)
                done = max(done, node.end_byte)
                continue
            if special and kind in STRINGS:
                start, end = node.start_byte, node.end_byte
                between(start)
                holes = _holes(node) if node.named_child_count else []
                text = string_form(_with_holes(node, holes, src), language)
                if script and first and holder == "pair" and _IDENTIFIER.fullmatch(text[1:-1]):
                    text = text[1:-1]                    # `{"a": 1}`
                string(text, start, end, holes)
                continue
            kids = node.children
            if kind == "format_specifier":
                exactly(src[node.start_byte:node.end_byte].decode("utf-8", errors="replace"), node.start_byte, node.end_byte)
                continue
            if not kids:
                start, end = node.start_byte, node.end_byte
                between(start)
                if start == end:
                    continue
                text = src[start:end].decode("utf-8", errors="replace")
                if len(text) > 1 and not text.isidentifier():
                    text = " ".join(text.split())
                if text == ">" and holder in _TYPE_LISTS:
                    for i in range(len(texts) - 1, max(len(texts) - 5, -1), -1):
                        if texts[i]:
                            if texts[i] == ",":
                                texts[i] = ""
                            break
                if text == "\\" or (text == ";" and not rust) or (first and text in ("|", "&") and holder in ("union_type", "intersection_type")):
                    put("", start, end)
                elif text[:1].isdigit():
                    put(text.lower(), start, end, True)
                elif kind == "heredoc_beginning":
                    put(text + heredoc_text(node, src), start, end, True)
                else:
                    put(text, start, end, len(text) >= 15 or text[:1] in "\"'`%" or kind.endswith(("content", "fragment", "text")))
                continue
            gone: tuple[str, ...] = ()                   # brackets and commas that say nothing here
            inherit = body = None
            if special:
                named = [k for k in node.named_children if k.type not in COMMENTS]
                span = (node.start_byte, node.end_byte)
                if kind in _PARENS or (kind == "tuple_expression" and language == "swift" and len(named) == 1):
                    if len(named) == 1 and _needless(named[0], holder, first, src):
                        gone, inherit = ("(", ")"), named[0]
                        stack.append((None, "inner", (span, len(at), (inherit.start_byte, inherit.end_byte))))
                elif kind in _NEEDS:
                    if holder in _JOINED or (first and holder in _BEHIND and not (kind == "unary_expression" and holder == "navigation_expression")):
                        between(span[0])
                        put("(", span[0], span[0])
                        stack.append((None, "put", (")", span[1], span[1])))
                        stack.append((None, "until", (len(at) - 1, 1)))
                        stack.append((None, "inner", (span, len(at), None)))
                elif kind in _TUPLES or kind in _LISTS:
                    bare = kind in _LISTS or (language == "python" and holder in _BARE_TUPLE)
                    if len(named) == 1 and any(k.type == "," for k in kids):
                        between(span[0])
                        put("tuple", span[0], span[0])   # `(1,)` is not `(1)`
                        stack.append((None, "until", (len(at) - 1, 0)))
                    if bare:
                        gone = ("(", ")")
                        last = next(k for k in reversed(kids) if k.type not in COMMENTS and k.type != ")")
                        if last.type == ",":
                            inherit = last
                elif kind == "with_clause":
                    gone = ("(", ")")
                elif kind == "formal_parameters":
                    if holder == "arrow_function" and len(named) == 1 and _IDENTIFIER.fullmatch(src[named[0].start_byte:named[0].end_byte].decode("utf-8", errors="replace")):
                        gone = ("(", ")")
                elif kind == "concatenated_string" and named and all(k.type in STRINGS for k in named):
                    between(span[0])
                    holes = [h for k in named for h in _holes(k)]
                    string(" ".join(_joined_strings([string_form(_with_holes(k, holes, src), language) for k in named])), *span, holes)
                    continue
            elif kind in functions:
                body = body_of(node)
            for i in range(len(kids) - 1, -1, -1):
                kid = kids[i]
                if gone and (kid.type in gone or (kid.type == "," and kid == inherit)):
                    stack.append((None, "put", ("", kid.start_byte, kid.end_byte)))
                elif kid == inherit:
                    stack.append((kid, holder, first))
                elif body is not None and kid == body:
                    stack += ((None, "body", None), (kid, kind, False), (None, "open", None))
                else:
                    stack.append((kid, kind, i == 0))
        self._bodies.sort()
        self._at = at

    # ---- taking a part of it --------------------------------------------------------------------------------------
    def _range(self, what: Node | Span) -> Span:
        if self._at is None:
            self._read()
        span = what if isinstance(what, tuple) else (what.start_byte, what.end_byte)
        if span in self._inner:
            return self._inner[span]
        lo, hi = bisect_left(self._at, span[0]), bisect_left(self._at, span[1])
        while self._until.get(lo, 0) > hi:
            lo += 1                                      # opened in front of this part, but around more than it
        while self._opener.get(hi, -1) >= lo:
            hi += 1                                      # opened within this part, and closed right behind its last piece
        return lo, hi

    def _join(self, lo: int, hi: int) -> str:
        """The pieces in a range. A function written there has facts of its own, so its body is only `{}`."""
        bodies, texts = self._bodies, self._texts
        k = bisect_left(bodies, (lo, 0))
        out: list[str] = []
        while k < len(bodies) and bodies[k][0] < hi:
            start, end = bodies[k]
            if start >= lo and end <= hi and (start, end) != (lo, hi):
                out += texts[lo:start]
                out.append(" {}")
                lo = end
            k += 1
        text = "".join(out) + "".join(texts[lo:hi]) if out else "".join(texts[lo:hi])
        spend(len(text))
        return text.strip()

    def text(self, what: Node | Span) -> str:
        return self._join(*self._range(what))

    def sha(self, *parts: Node | Span | str, hide: Callable[[str], str] = redact_text) -> str:
        """A hash of code without its formatting, and of any plain text given with it. Credentials are replaced before hashing."""
        out, literal = [], False
        for part in parts:
            if isinstance(part, str):
                out.append(part)
                literal = literal or not part.isidentifier()
            else:
                lo, hi = self._range(part)
                out.append(self._join(lo, hi))
                literal = literal or self._literals[hi] > self._literals[lo]
        text = "\n".join(out)
        return digest(hide(text[:HASHED]) if literal else text)

    def condition(self, span: Span, label: bool) -> tuple[str, str]:
        """(as written, form) of a condition, without brackets around the whole and, for the label of a case, without its keyword."""
        lo, hi = self._range(span)
        src, at, ends, texts = self._src, self._at, self._ends, self._texts
        real = [i for i in range(lo, hi) if ends[i] > at[i]]
        a, b = 0, len(real)
        if label and real and texts[real[0]].strip() in ("case", "when", "in"):
            a = 1

        def raw(k: int) -> bytes:
            return src[at[real[k]]:ends[real[k]]]

        while b > a and raw(b - 1) in (b";", b":", b","):
            b -= 1
        while b - a > 2 and raw(a) == b"(" and raw(b - 1) == b")":
            depth = 0
            for k in range(a, b):
                depth += (raw(k) == b"(") - (raw(k) == b")")
                if depth == 0:
                    break
            if k != b - 1:
                break
            a, b = a + 1, b - 1
        if a >= b:
            return "", ""
        first = real[a]
        while first > lo and ends[first - 1] == at[first - 1] == at[real[a]]:
            first -= 1                                   # the brackets that belong to the first operand
        last = real[b - 1] + 1
        while last < hi and ends[last] == at[last]:
            last += 1
        return one_line(src[at[real[a]]:ends[real[b - 1]]]), self._join(first, last)


def loose(text: str) -> str:
    """Text that has no node of its own, without what a formatter changes."""
    out = []
    for i, part in enumerate(_QUOTED_PART.split(text)):
        if i % 2 == 0:                                   # not in a string
            part = re.sub(r"(?<=\w)[\s;]+(?=\w)", " ", part)
            part = re.sub(r",(?=[)\]}]|$)", "", re.sub(r"(?<!\w)[\s;]+|[\s;]+(?!\w)", "", part))
            part = re.sub(r"(?<![\w)\]])\((\w+)\)", r"\1", part)
        out.append(part)
    return "".join(out).replace("'", '"')


def _needless(node: Node, holder: str, first: bool, src: bytes) -> bool:
    """Whether the brackets around `node` can go: the ones an operator needs are written by what the parser found."""
    kind = node.type
    if kind in _KEEP or (kind == "object" and holder == "arrow_function"):
        return False
    if not first or holder not in _BEHIND:
        return True
    if holder == "new_expression":
        return False
    if kind == "unary_expression" and holder == "navigation_expression":
        return False                                     # the Kotlin grammar reads `-a.b()` as `(-a).b()`
    text = src[node.start_byte:node.end_byte]
    if kind in _MADE:
        return text.endswith((b")", b"}"))               # `(new A).b()` is not `new A.b()`
    return b"?." not in text and b"&." not in text       # `(a?.b).c` fails where `a?.b.c` does not
