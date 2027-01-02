"""Source text as a fact stores it: on one line and capped. `forms.py` makes the hash that covers all of it."""
from __future__ import annotations

import hashlib
from typing import Callable

from tree_sitter import Node

from .redact import redact_text
from .spec import LanguageSpec
from .work import spend

HASHED = 1_000_000    # characters of a text that are redacted and hashed: all of it, as no larger file is read
_SHOWN = 20_000       # enough of a text to redact it before it is cut


def one_line(raw: bytes) -> str:
    return " ".join(raw.decode("utf-8", errors="replace").split())


def heredoc_text(start: Node, src: bytes) -> str:
    """What Ruby's `<<~SQL` stands for, wherever the parser put it."""
    return _heredoc(start, None, src).decode("utf-8", errors="replace")


def _heredoc(start: Node, node: Node | None, src: bytes) -> bytes:
    """The text that Ruby's `<<~SQL` stands for, quoted, when it comes after `node`: the parser puts it at the end of the line."""
    tag = start.text.lstrip(b"<~-").strip(b"\"'`")
    cur: Node | None = start
    while cur is not None:
        after = cur.next_sibling
        for _ in range(60):
            if after is None:
                break
            if after.type == "heredoc_body" and after.children and after.children[-1].text.strip() == tag:
                if node is not None and after.start_byte < node.end_byte:
                    return b""
                text = src[after.start_byte:after.children[-1].start_byte]
                spend(len(text))
                return b' "' + b" ".join(text.split()).replace(b'"', b'\\"') + b'"'
            after = after.next_sibling
        cur = cur.parent
    return b""


def _text(node: Node, src: bytes) -> str:
    """The text of Ruby code with each heredoc's text where it is used."""
    out, at = b"", node.start_byte
    stack = [node]
    spend(node.end_byte - node.start_byte)
    while stack:
        cur = stack.pop()
        if cur.type == "heredoc_beginning":
            out += src[at:cur.end_byte] + _heredoc(cur, node, src)
            at = cur.end_byte
        else:
            stack.extend(reversed(cur.named_children))
    return one_line(out + src[at:node.end_byte])


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def cut_text(text: str, cap: int, redact: Callable[[str], str] = redact_text) -> str:
    """`text` within `cap`. Credentials are replaced before cutting: a value cut in half would no longer be recognised as one."""
    if len(text) <= cap:
        return text
    text = redact(text[:_SHOWN])
    return text if len(text) <= cap else text[: cap - 1] + "…"


def shown(node: Node, spec: LanguageSpec, src: bytes, cap: int, redact: Callable[[str], str] = redact_text) -> str:
    raw = src[node.start_byte:node.end_byte]
    return cut_text(_text(node, src) if spec.name == "ruby" and b"<<" in raw else one_line(raw), cap, redact)
