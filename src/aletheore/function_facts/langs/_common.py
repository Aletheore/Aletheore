"""Helpers shared by the language modules."""
from __future__ import annotations

import re

from tree_sitter import Node


def text(n: Node | None, src: bytes) -> str:
    return src[n.start_byte:n.end_byte].decode("utf-8", errors="replace") if n is not None else ""


def squash(s: str, cap: int = 200) -> str:
    s = " ".join(s.split())
    return s if len(s) <= cap else s[: cap - 1] + "…"


def leading_doc(node: Node, src: bytes, comment_types=("block_comment", "comment", "multiline_comment")) -> str | None:
    """A `/** ... */` comment directly before the node (or before its export/attribute wrappers)."""
    prev = node.prev_sibling
    while prev is not None and prev.type in ("attribute_list", "attributes", "modifiers"):
        prev = prev.prev_sibling
    if prev is not None and prev.type in comment_types:
        raw = text(prev, src)
        if raw.startswith("/**"):
            body = re.sub(r"^/\*\*|\*/$", "", raw)
            return " ".join(re.sub(r"^\s*\*\s?", "", ln) for ln in body.splitlines()).strip() or None
    return None


def children_of_type(node: Node, *types: str) -> list[Node]:
    return [c for c in node.children if c.type in types]
