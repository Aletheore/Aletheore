"""Byte-preserving source normalizations used by bounded static scans."""

from __future__ import annotations

import re

_TS_TYPE_STAR_EXPORT = re.compile(
    rb"^[ \t]*export[ \t]+type[ \t]+\*[ \t]*(?:as[ \t]+[A-Za-z_$][A-Za-z0-9_$]*[ \t]*)?"
    rb"from[ \t]*(['\"]).*?\1[ \t]*;?[ \t]*(?=\r?$)",
    re.MULTILINE,
)
_TS_GENERIC_DECLARATION = re.compile(
    rb"(?:(?:export|declare|abstract|default)[ \t\r\n]+)*(?:interface|class|type)"
    rb"[ \t\r\n]+[A-Za-z_$][A-Za-z0-9_$]*[ \t\r\n]*<"
)


def mask_typescript_variance_annotations(source: bytes) -> bytes:
    """Blank TS generic variance modifiers unsupported by the pinned grammar.

    TypeScript ``in``/``out`` annotations affect only compile-time variance.
    Removing the modifier for graph parsing leaves the type parameter and all
    runtime code intact, and preserves every source byte offset.
    """
    output = bytearray(source)
    for declaration in _typescript_generic_declarations(source):
        depth = 1
        segment_start = declaration.end()
        index = segment_start
        paren_depth = bracket_depth = brace_depth = 0
        quote: int | None = None
        line_comment = block_comment = False
        while index < len(source) and depth:
            current = source[index]
            following = source[index + 1] if index + 1 < len(source) else None
            if line_comment:
                if current in (10, 13):
                    line_comment = False
            elif block_comment:
                if current == ord("*") and following == ord("/"):
                    block_comment = False
                    index += 1
            elif quote is not None:
                if current == ord("\\"):
                    index += 1
                elif current == quote:
                    quote = None
            elif current == ord("/") and following == ord("/"):
                line_comment = True
                index += 1
            elif current == ord("/") and following == ord("*"):
                block_comment = True
                index += 1
            elif current in (ord("'"), ord('"'), ord("`")):
                quote = current
            elif current == ord("("):
                paren_depth += 1
            elif current == ord(")"):
                paren_depth = max(paren_depth - 1, 0)
            elif current == ord("["):
                bracket_depth += 1
            elif current == ord("]"):
                bracket_depth = max(bracket_depth - 1, 0)
            elif current == ord("{"):
                brace_depth += 1
            elif current == ord("}"):
                brace_depth = max(brace_depth - 1, 0)
            elif current == ord("<"):
                depth += 1
            elif current == ord(">") and following != ord("="):
                depth -= 1
            elif (
                current == ord(",")
                and depth == 1
                and paren_depth == bracket_depth == brace_depth == 0
            ):
                _mask_variance_marker(output, segment_start, index)
                segment_start = index + 1
            if depth == 0:
                _mask_variance_marker(output, segment_start, index)
            index += 1
    return bytes(output)


def _typescript_generic_declarations(source: bytes) -> list[re.Match[bytes]]:
    """Find generic declarations in code, including namespace and inline forms."""
    declarations = []
    index = 0
    while index < len(source):
        current = source[index]
        following = source[index + 1] if index + 1 < len(source) else None
        if current == ord("/") and following == ord("/"):
            newline = source.find(b"\n", index + 2)
            index = len(source) if newline < 0 else newline + 1
        elif current == ord("/") and following == ord("*"):
            close = source.find(b"*/", index + 2)
            index = len(source) if close < 0 else close + 2
        elif current in (ord("'"), ord('"'), ord("`")):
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
        elif current in b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$":
            declaration = _TS_GENERIC_DECLARATION.match(source, index)
            if declaration:
                declarations.append(declaration)
                index = declaration.end()
            else:
                index += 1
                while index < len(source) and source[index] in b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_$":
                    index += 1
        else:
            index += 1
    return declarations


def _mask_variance_marker(output: bytearray, start: int, end: int) -> None:
    """Blank a leading in/out token in one generic type-parameter segment."""
    index = start
    while index < end:
        if output[index] in b" \t\r\n":
            index += 1
        elif output[index:index + 2] == b"/*":
            close = output.find(b"*/", index + 2, end)
            if close < 0:
                return
            index = close + 2
        elif output[index:index + 2] == b"//":
            newline = output.find(b"\n", index + 2, end)
            if newline < 0:
                return
            index = newline + 1
        else:
            break
    for marker in (b"in", b"out"):
        if output[index:index + len(marker)] == marker and index + len(marker) < end and output[index + len(marker)] in b" \t\r\n":
            output[index:index + len(marker)] = b" " * len(marker)
            return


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


def normalize_javascript_html_comment_regexes(source: bytes) -> tuple[bytes, tuple[int, ...]]:
    """Normalize Semgrep-hostile HTML comment regexes and record byte insertions.

    The common dotall form is byte-length preserving and handled above. A
    smaller literal such as ``/<!--/`` has no redundant regex syntax to trade
    for an equivalent escape, so encode ``<`` as ``\\x3c`` and return its
    original byte position for the scanner's location mapper.
    """
    normalized = mask_javascript_html_comment_dotall_regexes(source)
    if normalized != source:
        source = normalized
    output = bytearray()
    insertions: list[int] = []
    index = 0
    previous_significant: int | None = None
    while index < len(source):
        current = source[index]
        following = source[index + 1] if index + 1 < len(source) else None
        if current in (ord("'"), ord('"'), ord("`")):
            quote = current
            start = index
            index += 1
            while index < len(source):
                if source[index] == ord("\\"):
                    index += 2
                elif source[index] == quote:
                    index += 1
                    break
                else:
                    index += 1
            output.extend(source[start:index])
            previous_significant = quote
            continue
        if current == ord("/") and following == ord("/"):
            newline = source.find(b"\n", index + 2)
            end = len(source) if newline < 0 else newline + 1
            output.extend(source[index:end])
            index = end
            continue
        if current == ord("/") and following == ord("*"):
            closing = source.find(b"*/", index + 2)
            end = len(source) if closing < 0 else closing + 2
            output.extend(source[index:end])
            index = end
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
                    literal = source[index:end]
                    if literal.startswith(b"/<!--"):
                        insertion = index + 1
                        output.extend(source[index:insertion])
                        output.extend(b"\\x3c")
                        output.extend(source[insertion + 1:end])
                        insertions.append(insertion)
                    else:
                        output.extend(literal)
                    index = end
                    previous_significant = ord("r")
                    break
                cursor += 1
            else:
                output.append(current)
                index += 1
            continue
        output.append(current)
        if current not in b" \t\r\n":
            previous_significant = current
        index += 1
    return bytes(output), tuple(insertions)


def escape_jsx_url_attribute_ampersands(source: bytes) -> tuple[bytes, tuple[int, ...]]:
    """Encode raw query separators in JSX URL attributes for older parsers.

    JSX decodes ``&amp;`` back to ``&`` at runtime. Some Semgrep parser
    versions reject otherwise valid quoted URL attributes at the first raw
    ampersand. Only URL-bearing attributes on opening JSX tags are changed;
    existing named and numeric entities, text, comments, and JS strings remain
    intact. Returned positions allow scan results to be mapped to the source.
    """
    tag_pattern = re.compile(rb"<[A-Za-z][^<>]*>")
    attribute_pattern = re.compile(
        rb"\b(?:href|src|action|formAction|poster|cite)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')",
        re.IGNORECASE,
    )
    entity_pattern = re.compile(rb"&(?:[A-Za-z][A-Za-z0-9]+|#[0-9]+|#x[0-9A-Fa-f]+);")
    positions: list[int] = []
    for tag in tag_pattern.finditer(source):
        for attribute in attribute_pattern.finditer(tag.group(0)):
            value_group = 1 if attribute.group(1) is not None else 2
            value_start = tag.start() + attribute.start(value_group)
            value = attribute.group(value_group)
            cursor = 0
            while True:
                amp = value.find(b"&", cursor)
                if amp < 0:
                    break
                entity = entity_pattern.match(value, amp)
                if entity:
                    cursor = entity.end()
                    continue
                positions.append(value_start + amp)
                cursor = amp + 1
    if not positions:
        return source, ()
    output = bytearray()
    cursor = 0
    for position in positions:
        output.extend(source[cursor:position])
        output.extend(b"&amp;")
        cursor = position + 1
    output.extend(source[cursor:])
    return bytes(output), tuple(positions)
