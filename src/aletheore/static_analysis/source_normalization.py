"""Byte-preserving source normalizations used by bounded static scans."""

from __future__ import annotations

import re

_TS_TYPE_STAR_EXPORT = re.compile(
    rb"^[ \t]*export[ \t]+type[ \t]+\*[ \t]*(?:as[ \t]+[A-Za-z_$][A-Za-z0-9_$]*[ \t]*)?"
    rb"from[ \t]*(['\"]).*?\1[ \t]*;?[ \t]*(?=\r?$)",
    re.MULTILINE,
)
_TS_VARIANCE_ANNOTATION = re.compile(
    rb"(?m)^[ \t]*(?:in|out)(?=[ \t]+[A-Za-z_$])|(?<=[<,])[ \t]*(?:in|out)(?=[ \t]+[A-Za-z_$])"
)


def mask_typescript_variance_annotations(source: bytes) -> bytes:
    """Blank TS generic variance modifiers unsupported by the pinned grammar.

    TypeScript ``in``/``out`` annotations affect only compile-time variance.
    Removing the modifier for graph parsing leaves the type parameter and all
    runtime code intact, and preserves every source byte offset.
    """
    return _TS_VARIANCE_ANNOTATION.sub(lambda match: b" " * len(match.group(0)), source)


def mask_typescript_type_star_exports(source: bytes) -> bytes:
    """Blank TS 5 type-only re-exports unsupported by the pinned TS grammar.

    Only complete standalone re-export lines are matched. All newline and
    non-matching bytes are preserved, so parser offsets still refer to the
    original file and no runtime code is removed.
    """
    def blank_line(match: re.Match[bytes]) -> bytes:
        return bytes(byte if byte in (10, 13) else 32 for byte in match.group(0))

    return _TS_TYPE_STAR_EXPORT.sub(blank_line, source)


def mask_javascript_html_comment_dotall_regexes(source: bytes) -> bytes:
    """Rewrite a parser-hostile HTML-comment regex without changing source offsets.

    Semgrep's JavaScript parser can mistake the literal ``<!--`` in a regex
    argument for an HTML comment. The common ``/<!--[\\s\\S]*?-->/g`` idiom
    is equivalent to ``/\\x3c!--[^]*?-->/g``: ``\\x3c`` is ``<`` and ``[^]``
    matches any JavaScript character, including line terminators. Both forms
    have the same byte length, so findings retain their original locations.
    Only regex literals used directly as call arguments are considered; quoted
    strings and comments are left untouched.
    """
    original = b"/<!--[\\s\\S]*?-->/g"
    normalized = b"/\\x3c!--[^]*?-->/g"
    if len(original) != len(normalized):  # Defensive: offset preservation is required.
        return source

    output = bytearray(source)
    index = 0
    previous_significant: int | None = None
    while index < len(source):
        current = source[index]
        following = source[index + 1] if index + 1 < len(source) else None
        if current in (ord("'"), ord('"'), ord("`")):
            quote = current
            index += 1
            while index < len(source):
                if source[index] == ord("\\"):
                    index += 2
                elif source[index] == quote:
                    index += 1
                    break
                else:
                    index += 1
            previous_significant = quote
            continue
        if current == ord("/") and following == ord("/"):
            newline = source.find(b"\n", index + 2)
            index = len(source) if newline < 0 else newline + 1
            continue
        if current == ord("/") and following == ord("*"):
            closing = source.find(b"*/", index + 2)
            index = len(source) if closing < 0 else closing + 2
            continue
        regex_prefix = False
        if current == ord("/"):
            regex_prefix = previous_significant in b"([{=,:;!&|?+-*%^~<>" if previous_significant is not None else False
            if not regex_prefix:
                prefix = source[max(0, index - 24):index].rstrip()
                regex_prefix = re.search(
                    rb"\b(?:return|throw|case|yield|await|delete|void|typeof)\s*$", prefix,
                ) is not None
        if current == ord("/") and regex_prefix:
            cursor = index + 1
            escaped = False
            in_class = False
            while cursor < len(source):
                char = source[cursor]
                if escaped:
                    escaped = False
                elif char == ord("\\"):
                    escaped = True
                elif char == ord("["):
                    in_class = True
                elif char == ord("]"):
                    in_class = False
                elif char == ord("/") and not in_class:
                    end = cursor + 1
                    while end < len(source) and source[end] in b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ":
                        end += 1
                    if source[index:end] == original:
                        output[index:end] = normalized
                    index = end
                    previous_significant = ord("r")
                    break
                cursor += 1
            else:
                index += 1
            continue
        if current not in b" \t\r\n":
            previous_significant = current
        index += 1
    return bytes(output)
