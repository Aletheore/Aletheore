"""Source text as a fact stores it: on one line, capped, and with a hash when it was cut so that a change past the cut still shows."""
from __future__ import annotations

import hashlib
from typing import Callable

from tree_sitter import Node

from .redact import redact_text
from .spec import LanguageSpec
from .work import spend

HASHED = 1_000_000    # characters of a cut text that are redacted and hashed: all of it, as no larger file is read
_SHOWN = 20_000       # enough of a text to redact it before it is cut


def one_line(raw: bytes) -> str:
    return " ".join(raw.decode("utf-8", errors="replace").split())


def _heredoc(start: Node, node: Node, src: bytes) -> bytes:
    """The text that Ruby's `<<~SQL` stands for, quoted, when it comes after `node`: the parser puts it at the end of the line."""
    tag = start.text.lstrip(b"<~-").strip(b"\"'`")
    cur: Node | None = start
    while cur is not None:
        after = cur.next_sibling
        for _ in range(60):
            if after is None:
                break
            if after.type == "heredoc_body" and after.children and after.children[-1].text.strip() == tag:
                if after.start_byte < node.end_byte:
                    return b""
                text = src[after.start_byte:after.children[-1].start_byte]
                spend(len(text))
                return b' "' + b" ".join(text.split()).replace(b'"', b'\\"') + b'"'
            after = after.next_sibling
        cur = cur.parent
    return b""


def _text(node: Node, spec: LanguageSpec, src: bytes, own: bool) -> str:
    out, at = b"", node.start_byte
    stack = [node]
    spend(node.end_byte - node.start_byte)
    while stack:
        cur = stack.pop()
        body = cur.child_by_field_name("body") if own and cur.type in spec.function_nodes and cur != node else None
        if body is not None:
            out += src[at:body.start_byte] + b"{}"
            at = body.end_byte
        elif cur.type == "heredoc_beginning" and spec.name == "ruby":
            out += src[at:cur.end_byte] + _heredoc(cur, node, src)
            at = cur.end_byte
        else:
            stack.extend(reversed(cur.named_children))
    return one_line(out + src[at:node.end_byte])


def own_text(node: Node, spec: LanguageSpec, src: bytes) -> str:
    """The node's text without the bodies of functions written inside it: those have facts of their own, and a change in a
    callback is not a change in the call that takes it."""
    return _text(node, spec, src, True)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def text_and_sha(node: Node, spec: LanguageSpec, src: bytes, cap: int, redact: Callable[[str], str] = redact_text) -> tuple[str, str]:
    """The node's text within `cap`, and a hash of all of it when it had to be cut ("" otherwise). Credentials are replaced
    before cutting and hashing: a value cut in half would no longer be recognised as one."""
    raw = src[node.start_byte:node.end_byte]
    text = _text(node, spec, src, False) if spec.name == "ruby" and b"<<" in raw else one_line(raw)
    if len(text) <= cap:
        return text, ""
    own = redact(own_text(node, spec, src)[:HASHED])
    shown = redact(text[:_SHOWN])
    return (shown if len(shown) <= cap else shown[: cap - 1] + "…"), digest(own)
