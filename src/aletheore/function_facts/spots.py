"""Credentials told by where they stand: `login("admin", "...")`, `"..." == password`, `props.put("password", "...")`,
`--password=...` in a command, what `get_password()` returns. They are taken out of a file's source before anything is read from
it, so that no fact and no hash holds one. What is assigned to a name like `password` is left to redact.py.

A candidate is found by a pattern and settled on the syntax tree; most files hold none, and are parsed once. Where the place alone says
little (a pair of strings, a list), only a value that looks random is taken: `("password", "email")` stays."""
from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Iterator

from tree_sitter import Node

from .redact import REDACTED, _ADDRESS, _RANDOM, _WORD, _is_plain

_NAME = rf"(?<![\w$@.])[$@\w.>:?-]{{0,80}}?{_WORD}(?![\w(-])"
_LIT = r"""[bfru]{0,2}(?P<q>["'`])(?P<val>(?:\\.|(?!(?P=q))[^\\\n]){1,400})(?P=q)"""
_READ = rf"[$@\w.>:?-]{{0,80}}?{_WORD}(?:\(\))?"
_KEY = rf"""["'`][\w.-]{{0,60}}?{_WORD}["'`]"""
# In code: (pattern, whether the value must look random). The value is the group `val`.
_IN_CODE = [(re.compile(p, re.I | re.A), weak) for p, weak in (
    (rf"{_LIT}\s*[=!]==?\s*(?P<name>{_NAME})", False),
    (rf"{_LIT}\.(?:equals|equalsIgnoreCase|eql\?|localeCompare|compareTo)\(\s*(?P<name>{_NAME})\s*\)", False),
    (rf"(?P<name>{_NAME})\??\.(?:equals|equalsIgnoreCase|eql\?|localeCompare|compareTo|contentEquals)\(\s*{_LIT}", False),
    (rf"\b(?:strn?(?:case)?cmp|memcmp|compare_digest|hash_equals|timingSafeEqual|Objects\.equals|ConstantTimeCompare)\(\s*(?P<name>{_NAME})\s*,\s*{_LIT}", False),
    (rf"\b(?:strn?(?:case)?cmp|memcmp|compare_digest|hash_equals|timingSafeEqual|Objects\.equals|ConstantTimeCompare)\(\s*{_LIT}\s*,\s*(?P<name>{_NAME})", False),
    (rf"\b(?:set|put|put_?if_?absent|set_?property|set_?item|set_?default|set_?env|setenv|define|store|add_?property)\(\s*(?P<name>{_KEY})\s*,\s*{_LIT}", False),
    (rf"(?P<name>{_KEY})\s+to\s+{_LIT}", False),
    (rf"(?P<name>{_KEY})\s*,\s*{_LIT}", True),
    (rf"(?P<name>(?<![a-z])(?:pw|pass_?code))\s*(?::\s*\w{{1,20}}\s*)?(?::=|=>|=(?!=)|:)\s*{_LIT}", False),
    (rf"(?P<name>(?<![a-z])(?:pin|salt|pin_?code))\s*(?::\s*\w{{1,20}}\s*)?(?::=|=>|=(?!=)|:)\s*{_LIT}", True),
    (rf"\bexpect\(\s*(?P<name>{_READ})\s*\)\.(?:\w+\.){{0,3}}to\w+\(\s*{_LIT}", True),
    (rf"\bassert\w*!?\(\s*(?P<name>{_READ})\s*,\s*{_LIT}", True),
    (rf"\bassert\w*!?\(\s*{_LIT}\s*,\s*(?P<name>{_READ})\s*[,)]", True),
    (rf"(?:\.|->){_WORD}\(\s*{_LIT}", True),
    (r"""(?P<q>["'])-p(?P<val>[^\s"'\\]{6,200})(?P=q)""", True),
)]
_VALUE = r"""(?P<val>[^\s;&'"`\\,<>{}$%:?@()\[\]][^\s;&'"`\\,<>{}()\[\]]{2,200})"""
# Inside a string or a comment.
_IN_TEXT = [(re.compile(p, re.I | re.A), weak) for p, weak in (
    (rf"(?<![\w-])(?!PublicKeyToken)(?P<name>[\w-]{{0,60}}?{_WORD})={_VALUE}", False),
    (rf"--(?P<name>[\w-]{{0,60}}?{_WORD})\s+{_VALUE}", True),
    (rf"\b(?:with|using)\s+(?:the\s+)?(?P<name>{_WORD})\s+{_VALUE}", True),
    (rf"\b(?P<name>{_WORD})(?:\s+is|:)\s+{_VALUE}", True),
    (r"""\bcurl\b[^\n]{0,200}?\s(?:-u|--user)[ =]?["']?(?:[^\s:'"]|\{[^}\n]*\}){1,80}:(?P<val>[^\s@'"{$<%\\][^\s'"\\]{0,200})""", False),
    (r"""\b(?:user|role|grant|login)\b[^\n]{1,200}?\b(?:identified(?:\s+with\s+\S+)?\s+by|(?:with|set|encrypted)\s+password)\s+(?:=\s*)?\\?["'](?P<val>[^"'\\\n%{$?:][^"'\\\n]{0,200})\\?["']""", False),
    (r"""(?:(?P<name>authorization)["']?\]?\s*[:=,]\s*\\?["'`])?\bBasic (?P<val>[A-Za-z0-9+/]{8,400}={0,2})(?![\w+/=])""", None),
)]
# Calls told by their name: which of the strings handed to them is the credential.
_CALLS = [(re.compile(rf"(?<![\w])(?:{p})\s*(?P<open>\()", re.I | re.A), at, weak) for p, at, weak in (
    (r"log_?in|sign_?in|authenticate|(?:http_?|set_?)?basic_?auth", 1, False),
    (r"get_?connection|mysqli|mysqli_connect|pdo|(?:psycopg\w*|pymysql|mysql\w*|oracledb|cx_oracle|pyodbc)\.connect", 2, False),
    (r"connect", 2, True),
    (r"hmac\.new", 0, False),
    (rf"(?:check|make|verify|validate|hash)_?{_WORD}|{_WORD}_(?:verify|hash)|hash_?pw|check_?pw|bcrypt\.(?:hash|compare)(?:sync)?", 0, True),
    (r"create_?hmac", 1, False),
    (r"jwt\.(?:encode|decode|sign|verify)", 1, False),
)]
_CHOICE = re.compile(rf"\b(?P<word>switch|when|match|case)\s*\(?\s*(?P<name>{_NAME})\s*\)?\s*[:{{\n]", re.I | re.A)
_AMONG = re.compile(rf"(?P<name>{_NAME})\s+(?:not\s+)?in\s*(?P<open>[(\[{{])", re.I | re.A)
_SEVERAL = re.compile(rf"(?P<name>\b\w{{0,60}}?{_WORD}s)\s*(?::\s*[\w\[\], <>]{{1,40}}?)?=\s*(?P<open>[(\[{{])", re.I | re.A)
_INCLUDES = re.compile(rf"(?P<open>\])\s*\.(?:includes|contains|include\?|indexOf)\(\s*(?P<name>{_NAME})\s*\)", re.I | re.A)
_MAKES = re.compile(rf"(?:\b(?:def|func|fun|function|fn|const|let|var|val)\s+|[\w\]>?*]\s+)(?P<name>\w{{0,60}}?{_WORD})\s*(?=[(={{\n])", re.I | re.A)
_ALWAYS = re.compile(r"(?i)(?:get_?|default_?|db_?|database_?|admin_?|root_?)*(?:password|passwd|passphrase|secret)")
_ACTS = re.compile(r"(?i)(?:is|has|check|validate|verify|reset|forgot|change|update|hash|encrypt|parse|next|set|delete|remove|print|log)(?:_|(?-i:[A-Z]))")
# Every pattern above needs one of these near it. Finding them is much faster than trying the patterns on a whole file.
_KEYS = tuple(b"%s%skey" % (kind, sep) for kind in (b"api", b"secret", b"access", b"private", b"signing", b"encryption", b"auth", b"client", b"jwt", b"master", b"service") for sep in (b"", b"_", b"-"))
_STEMS = (b"pass", b"pwd", b"pw", b"_pw", b"pin", b"salt", b"secret", b"token", b"credential", b"login", b"log_in", b"signin", b"sign_in", b"authenticate", b"basic", b"connect", b"mysqli", b"pdo", b"hmac",
          b"jwt", b"bcrypt", b"curl", b"identified", b"'-p", b'"-p')
_STEM = re.compile(rb"pass|pwd|\bpw\b|(?<=hash)pw\b|(?<=check)pw\b|_pw\b|pin(?:_?code)?\b|salt\b|secret|(?<!cancellation)token|credential|(?:api|secret|access|private|signing|encryption|auth|client|jwt|master|service)[_-]?key"
                   rb"|log_?in|sign_?in|authenticate|basic|connect\b|connection|mysqli|\bpdo\b|hmac|jwt|bcrypt|curl|identified|['\"]-p")
_QUOTE = re.compile(rb"[\"'`]")

_TEXT = re.compile(r"string|comment|heredoc|char_literal|template_chars|text")
_HOLES = re.compile(r"interpolat|substitution|variable_name|simple_identifier")
_CASES = re.compile(r"case|when|label|match_arm|switch_entry|pattern")
_CASE_LABEL = re.compile(r"label|pattern|when_condition|parenthesized|string|expression$")
_WRAPS = frozenset({"argument", "value_argument", "parenthesized_expression", "encapsed_string"})
_LAST = frozenset({"body_statement", "block", "function_body", "statements", "statement_block", "arrow_expression_clause", "parenthesized_expression", "expression_list"})
_FUNCTIONS = re.compile(r"function|method|arrow|lambda|closure|func_literal")
_WORDS = frozenset("true false none null nil undefined required optional string text password".split())


def _taken(name: str, value: str, weak: bool) -> bool:
    if REDACTED in value or "\n" in value or (name and re.search(rf"(?i)(?:^|[._]){re.escape(name)}$", value) is not None):
        return False                                                 # `token=t2.token`
    if _RANDOM.fullmatch(value) is not None:
        return _ADDRESS.match(value) is None or not weak
    if weak or value.lower() in _WORDS or " " in value or _is_plain(name, value) or _ADDRESS.match(value) is not None:
        return False
    return name.rsplit(".", 1)[-1].lower() != "token" or bool(re.search(r"\d", value))     # a parser's `"if" == token`


def _basic(value: str) -> bool:
    try:
        return b":" in base64.b64decode(value + "=" * (-len(value) % 4), validate=True)
    except (binascii.Error, ValueError):
        return False


def _leaf(root: Node, at: int) -> Node:
    return root.descendant_for_byte_range(at, at + 1) or root


def _in_text(root: Node, at: int) -> bool:
    node = _leaf(root, at)
    return _TEXT.search(node.type) is not None or (node.parent is not None and _TEXT.search(node.parent.type) is not None and not _HOLES.search(node.parent.type))


def _content(node: Node, src: str) -> tuple[int, int] | None:
    """Where the text of a string literal is, or None for anything else and for a string with code in it."""
    while node.type in _WRAPS and node.named_child_count == 1 and _TEXT.search(node.type) is None:
        node = node.named_children[0]
    m = re.compile(rf"(?s){_LIT}").fullmatch(src, node.start_byte, node.end_byte) if _TEXT.search(node.type) else None
    if m is None or any(_HOLES.search(c.type) for c in node.named_children):
        return None
    return m.span("val")


def _strings_in(node: Node, src: str) -> Iterator[tuple[int, int]]:
    for child in node.named_children:
        span = _content(child, src)
        if span is not None:
            yield span


def _labels(choice: Node, src: str) -> Iterator[tuple[int, int]]:
    """The strings that the branches of a `switch` are chosen by."""
    stack = list(choice.named_children)
    while stack:
        node = stack.pop()
        if _CASES.search(node.type):
            for child in node.named_children:
                span = _content(child, src)
                if span is not None:
                    yield span
                elif _CASE_LABEL.search(child.type) and not _FUNCTIONS.search(child.type):
                    yield from _strings_in(child, src)
        if node.type in _LAST or _CASES.search(node.type) or "body" in node.type or "switch" in node.type:
            stack.extend(node.named_children)


def _given_back(function: Node, src: str) -> Iterator[tuple[int, int]]:
    """The strings that a function returns, those of functions in it left out."""
    stack = [c for c in function.children if c.is_named]
    while stack:
        node = stack.pop()
        span = _content(node, src)
        if span is not None:
            parent, child = node.parent, node
            while parent is not None and parent != function and parent.type in _LAST and parent.named_children[-1] == child:
                parent, child = parent.parent, parent
            if parent is not None and ("return" in parent.type or (parent == function and child != function.child_by_field_name("name"))):
                yield span
        elif not _FUNCTIONS.search(node.type) or node.type in _LAST:
            stack.extend(node.named_children)


def _function_at(root: Node, at: int) -> Node | None:
    """The function whose name is written at `at`."""
    node = _leaf(root, at).parent
    if node is not None and node.type in ("variable_declarator", "property_declaration", "variable_declaration"):
        value = node.child_by_field_name("value")
        return value if value is not None and _FUNCTIONS.search(value.type) else None
    return node if node is not None and (_FUNCTIONS.search(node.type) or node.type == "method") else None


def _near(source: bytes) -> list[tuple[int, int]]:
    """The lines with a word that may lead to a credential, each with the line before it and the two after."""
    low = source.lower()
    found = set()
    for stem in (*_STEMS, *(_KEYS if b"key" in low else ())):
        at = low.find(stem)
        while at >= 0:
            if _STEM.match(low, at) is not None:
                found.add(at)
                at = low.find(b"\n", at)                           # another one in the same line adds nothing
                if at < 0:
                    break
            at = low.find(stem, at + 1)
    parts: list[tuple[int, int]] = []
    done = 0
    for hit in sorted(found):
        if hit < done:
            continue
        start = low.rfind(b"\n", 0, max(0, low.rfind(b"\n", 0, hit))) + 1
        end = hit
        for _ in range(3):
            end = low.find(b"\n", end) + 1 or len(low)
        done = low.find(b"\n", hit) + 1 or len(low)
        if parts and start <= parts[-1][1]:
            parts[-1] = (parts[-1][0], max(end, parts[-1][1]))
        else:
            parts.append((start, end))
    return [(a, b) for a, b in parts if _QUOTE.search(source, a, b) or b"=" in source[a:b]]


def _found(root: Node, src: str, near: list[tuple[int, int]]) -> Iterator[tuple[int, int]]:
    def matches(pattern: re.Pattern) -> Iterator[re.Match]:
        for a, b in near:
            yield from pattern.finditer(src, a, b)

    for pattern, weak in _IN_CODE:
        for m in matches(pattern):
            name = m.groupdict().get("name") or ""
            if _taken(name.strip("\"'`$"), m["val"], weak) and not _in_text(root, max(0, (m.start("name") if name else m.start()) - (name[:1] in ("", '"', "'", "`")))):
                yield m.span("val")
    for pattern, weak in _IN_TEXT:
        for m in matches(pattern):
            value = m["val"].rstrip(".,!")
            taken = _basic(value) or (m["name"] is not None and _RANDOM.fullmatch(value) is not None) if weak is None else _taken(m.groupdict().get("name") or "", value, weak)
            if taken and _in_text(root, m.start("val")):
                yield m.start("val"), m.start("val") + len(value)
    for pattern, at, weak in _CALLS:
        for m in matches(pattern):
            holder = _leaf(root, m.start("open")).parent
            given = [c for c in holder.named_children if "comment" not in c.type] if holder is not None and not _in_text(root, m.start("open")) else []
            span = _content(given[at], src) if len(given) > at else None
            # `login(user, "saml")` names a way to log in
            if span is not None and _taken("", src[slice(*span)], weak or (at == 1 and "jwt" not in m.group().lower() and "hmac" not in m.group().lower() and _content(given[0], src) is None)):
                yield span
    for pattern in (_AMONG, _INCLUDES, _SEVERAL):
        for m in matches(pattern):
            held = _leaf(root, m.start("open")).parent
            if held is not None and not _in_text(root, m.start("open")):
                yield from (s for s in _strings_in(held, src) if _taken(m["name"], src[slice(*s)], True))
    for m in matches(_CHOICE):
        choice = _leaf(root, m.start("word")).parent
        if choice is not None and not _in_text(root, m.start("word")):
            yield from (s for s in _labels(choice, src) if _taken(m["name"], src[slice(*s)], True))
    for m in matches(_MAKES):
        function = _function_at(root, m.start("name"))
        if function is not None and _ACTS.match(m["name"]) is None:
            always = _ALWAYS.fullmatch(m["name"]) is not None
            yield from (s for s in _given_back(function, src) if _taken(m["name"], src[slice(*s)], not always))


class Hidden:
    """`source` without the credentials in it (the same object when there are none). Lines stay; `column` gives back where a column was."""

    def __init__(self, source: bytes, root: Node):
        self.source = source
        self._moved: dict[int, list[tuple[int, int]]] = {}         # by line: (where a hidden value ends now, how much longer the line became)
        near = _near(source)
        spans = sorted(set(_found(root, source.decode("latin-1"), near))) if near else []       # one character for each byte
        out, at, new = [], 0, REDACTED.encode()
        for start, end in spans:
            if start < at:
                continue
            out += [source[at:start], new]
            at = end
            line_start = source.rfind(b"\n", 0, start) + 1
            line = source.count(b"\n", 0, start) + 1
            before = self._moved.setdefault(line, [])
            longer = len(new) - (end - start) + (before[-1][1] if before else 0)
            before.append((end - line_start + longer, longer))
        if out:
            self.source = b"".join((*out, source[at:]))

    def column(self, line: int, column: int) -> int:
        return column - next((longer for end, longer in reversed(self._moved.get(line, ())) if column >= end), 0)

    def __bool__(self) -> bool:
        return bool(self._moved)
