"""Byte-preserving source normalizations used by bounded static scans."""

from __future__ import annotations

import re

_TS_TYPE_STAR_EXPORT = re.compile(
    rb"^[ \t]*export[ \t]+type[ \t]+\*[ \t]*(?:as[ \t]+[A-Za-z_$][A-Za-z0-9_$]*[ \t]*)?"
    rb"from[ \t]*(['\"]).*?\1[ \t]*;?[ \t]*(?=\r?$)",
    re.MULTILINE,
)


def mask_typescript_type_star_exports(source: bytes) -> bytes:
    """Blank TS 5 type-only re-exports unsupported by the pinned TS grammar.

    Only complete standalone re-export lines are matched. All newline and
    non-matching bytes are preserved, so parser offsets still refer to the
    original file and no runtime code is removed.
    """
    def blank_line(match: re.Match[bytes]) -> bytes:
        return bytes(byte if byte in (10, 13) else 32 for byte in match.group(0))

    return _TS_TYPE_STAR_EXPORT.sub(blank_line, source)
