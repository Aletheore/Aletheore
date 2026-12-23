"""Source text as a fact stores it: on one line, capped, and with a hash when it was cut so that a change past the cut still shows."""
from __future__ import annotations

import hashlib
from typing import Callable

from tree_sitter import Node

from .redact import redact_text
from .spec import LanguageSpec

_HASHED = 20_000       # characters of a cut text that are redacted and hashed; more is generated code


def one_line(raw: bytes) -> str:
    return " ".join(raw.decode("utf-8", errors="replace").split())


def own_text(node: Node, spec: LanguageSpec, src: bytes) -> str:
    """The node's text without the bodies of functions written inside it: those have facts of their own, and a change in a
    callback is not a change in the call that takes it."""
    out, at = b"", node.start_byte
    stack = [node]
    while stack:
        cur = stack.pop()
        body = cur.child_by_field_name("body") if cur.type in spec.function_nodes and cur != node else None
        if body is not None:
            out += src[at:body.start_byte] + b"{}"
            at = body.end_byte
        else:
            stack.extend(reversed(cur.named_children))
    return one_line(out + src[at:node.end_byte])


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def text_and_sha(node: Node, spec: LanguageSpec, src: bytes, cap: int, redact: Callable[[str], str] = redact_text) -> tuple[str, str]:
    """The node's text within `cap`, and a hash of all of it when it had to be cut ("" otherwise). Credentials are replaced
    before cutting and hashing: a value cut in half would no longer be recognised as one."""
    text = one_line(src[node.start_byte:node.end_byte])
    if len(text) <= cap:
        return text, ""
    own = redact(own_text(node, spec, src)[:_HASHED])
    shown = redact(text[:_HASHED])
    return (shown if len(shown) <= cap else shown[: cap - 1] + "…"), digest(own)
