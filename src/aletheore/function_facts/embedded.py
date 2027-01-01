"""Code inside components, templates and notebooks.

A template becomes code in one language with everything else blanked, so every line keeps its number. A component and a notebook are
rebuilt from pieces, with a map from each line of code to its line in the file. Columns can move: statements that shared a line are
given the separators the grammar needs. Every search for a closing bracket, quote or tag is counted, see `work.py`."""
from __future__ import annotations

import json
import re
from bisect import bisect_right
from dataclasses import dataclass, fields, is_dataclass, replace

from .work import allow, spend

EMBEDDED_SUFFIXES = (".vue", ".svelte", ".erb", ".cshtml", ".razor", ".jsp", ".blade.php", ".ipynb")
MAX_NOTEBOOK_BYTES = 20_000_000          # most of a notebook is pictures; its code is measured on its own
SUFFIX_OF = {"javascript": ".js", "typescript": ".ts", "tsx": ".tsx", "ruby": ".rb", "csharp": ".cs", "java": ".java", "php": ".php", "python": ".py"}


@dataclass(frozen=True)
class Inside:
    """How to read a file that holds code among other things."""
    alias: str                            # a path whose suffix is the one of the code's language
    lines: list[int] | None = None        # the file's line for each line of code, when they differ
    scripts: bytes | None = None          # the JavaScript of a server-side template
    cut: bool = False                     # there are scripts that could not be read


def is_embedded(path: str) -> bool:
    return path.lower().endswith(EMBEDDED_SUFFIXES)


def _blank(source: bytes) -> bytes:
    return re.sub(rb"[^\r\n]", b" ", source)


def _stem(path: str) -> bytes:
    name = re.sub(r"\W", "_", path.rsplit("/", 1)[-1].split(".")[0])
    return (name if name[:1].isalpha() else "_" + name).encode()


# ---- brackets -----------------------------------------------------------------------------------------------------
_CLOSES = {b"(": b")", b"[": b"]", b"{": b"}"}
_QUIET = re.compile(rb"""@"(?:[^"]|"")*"|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|//[^\n]*|`(?:[^`\\]|\\.)*`""", re.S)
_CHAR = re.compile(rb"""'(?:[^'\\\n]|\\.)'""")
_TO_QUOTE = {b'"': re.compile(rb'(?:[^"\\\n]|\\.)*', re.S), b"'": re.compile(rb"(?:[^'\\\n]|\\.)*", re.S)}
_STOP = re.compile(rb"[\"'/@`(){}\[\]]")


def _find(src: bytes, what: bytes, at: int) -> int:
    """`src.find`, counted when there is nothing to find: that is the search a file can make us repeat."""
    i = src.find(what, at)
    if i == -1:
        spend(len(src) - at)
    return i


def _quiet(src: bytes, i: int, chars: bool = False) -> int:
    """Where the string or comment that starts at `i` ends, or -1. `chars`: a lone ' is an apostrophe in text."""
    ch = src[i:i + 1]
    if src.startswith(b"/*", i):
        end = _find(src, b"*/", i + 2)
        return -1 if end == -1 else end + 2
    if chars and (ch == b"'" or src.startswith(b"//", i)):
        m = _CHAR.match(src, i)
        return -1 if m is None else m.end()
    m = _QUIET.match(src, i)
    if m is not None:
        return m.end()
    if ch in _TO_QUOTE:
        spend(_TO_QUOTE[ch].match(src, i + 1).end() - i)
    elif ch == b"`" or src.startswith(b'@"', i):
        spend(len(src) - i)
    return -1


def _end(src: bytes, start: int, chars: bool = False) -> int:
    """Where the bracket at `start` closes (the index after it), or -1. `chars`: a lone ' is an apostrophe in text."""
    opens, closes = src[start:start + 1], _CLOSES[src[start:start + 1]]
    depth, i = 0, start
    while (m := _STOP.search(src, i)) is not None:
        spend(m.end() - i)
        i, ch = m.start(), m[0]
        if ch in b"\"'/@`":
            end = _quiet(src, i, chars)
            i = end if end != -1 else i + 1
            continue
        depth += (ch == opens) - (ch == closes)
        i += 1
        if depth == 0:
            return i
    spend(len(src) - i)
    return -1


_TAG_STOP = re.compile(rb"""[>"'{<]""")


def _tag_end(src: bytes, i: int, braces: bool = True) -> int:
    """Where the tag whose name ends at `i` closes (the index after its `>`), or -1. `braces`: `{...}` may hold a `>`."""
    while (m := _TAG_STOP.search(src, i)) is not None:
        spend(m.end() - i)
        i, ch = m.end(), m[0]
        if ch == b">":
            return i
        if ch == b"<":
            return -1
        if ch == b"{":
            end = _end(src, i - 1) if braces else -1
            i = end if end != -1 else i
        else:
            end = _find(src, ch, i)
            if end == -1:
                return -1
            i = end + 1
    spend(len(src) - i)
    return -1


# ---- components ---------------------------------------------------------------------------------------------------
_BLOCK = re.compile(rb"<!--|<(style|script)\b", re.I)
_LANG = re.compile(rb"""\blang\s*=\s*["']?(\w+)""", re.I)
_TYPE = re.compile(rb"""(?<![\w-])type\s*=\s*["']?([\w/+.\-]+)""", re.I)


_TAG_OR_COMMENT = re.compile(rb"<!--|<(/?)([A-Za-z][\w:.\-]*)")
_ATTR = re.compile(rb"""([^\s=>"'/{][^\s=>"'/]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'))?""", re.S)
_PATH = re.compile(rb"\s*[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*\s*")
_FOR = re.compile(rb"\s*(\(.*?\)|\{.*?\}|\[.*?\]|[\w$]+)\s+(?:in|of)\s", re.S)
_NOTHING_TO_READ = frozenset(b" class for default new in if switch".split(b" "))       # `:class="class"`: a prop named like a keyword
_ENTITIES = ((b"&quot;", b'"'), (b"&#39;", b"'"), (b"&lt;", b"<"), (b"&gt;", b">"), (b"&amp;", b"&"))


def _handler(code: bytes) -> bytes:
    """What an event runs. It runs later, so it is a function; a bare name there is called."""
    return b"(()=>{" + code + (b"()" if _PATH.fullmatch(code) else b"") + b"});"


# A component is put together from pieces, each with the place in the file it comes from. Each piece starts a line of its own.
_Pieces = list[tuple[bytes, int]]


def _joined(pieces: _Pieces, source: bytes) -> tuple[bytes, list[int]]:
    """(the code, the file's line for each of its lines)."""
    breaks = [m.start() for m in re.finditer(rb"\n", source)]
    lines: list[int] = []
    for code, at in pieces:
        first = bisect_right(breaks, at - 1) + 1
        lines += range(first, first + code.count(b"\n") + 1)
    return b"\n".join(code for code, _ in pieces), lines or [1]


def _loop(names: bytes, names_at: int, over: bytes, over_at: int) -> _Pieces:
    """`(item, index) in items` as a loop that JavaScript has."""
    return [(b"for (const", names_at), (b"[" + names[1:-1] + b"]" if names.startswith(b"(") else names, names_at), (b"of", names_at), (over, over_at), (b") {", over_at)]


def _vue(source: bytes, start: int, stop: int) -> _Pieces:
    """The template between two offsets as statements: `v-if` and `v-for` hold what is inside their element."""
    out: _Pieces = []

    def words(at: int, end: int) -> None:
        while (i := source.find(b"{{", at, end)) != -1:
            close = source.find(b"}}", i + 2, end)
            if close == -1:
                spend(end - i)
                return
            out.append((b"(" + source[i + 2:close] + b");", i + 2))
            at = close + 2

    at = start
    open_tags: list[tuple[bytes, bytes]] = []
    while (m := _TAG_OR_COMMENT.search(source, at, stop)) is not None:
        words(at, m.start())
        at = m.end()
        if m[2] is None:
            close = _find(source, b"-->", at)
            at = close + 3 if close != -1 else at
            continue
        end = _tag_end(source, at)
        if end == -1:
            continue
        attributes, at = source[m.end():end - 1], end
        if m[1]:
            if any(name == m[2] for name, _ in open_tags):
                while open_tags:
                    name, close_with = open_tags.pop()
                    out.append((close_with, m.start()))
                    if name == m[2]:
                        break
            spend(len(open_tags))
            continue
        head: _Pieces = []
        rest: _Pieces = []
        ends, other = b"", False
        for a in _ATTR.finditer(attributes):
            name, group = a[1], 2 if a[2] is not None else 3
            value, place = a[group], m.end() + a.start(group)
            if value is not None:
                for entity, char in _ENTITIES:
                    value = value.replace(entity, char)
            if name == b"v-else":
                other, ends = True, ends + b"}"
            elif value is None or value.strip() in _NOTHING_TO_READ:
                continue
            elif name in (b"v-if", b"v-else-if"):
                head = [(b"else if (" if name != b"v-if" else b"if (", place), (value, place), (b") {", place), *head]
                ends += b"}"
            elif name == b"v-for" and (loop := _FOR.match(value)) is not None:
                head += _loop(loop[1], place + loop.start(1), value[loop.end():], place + loop.end())
                ends += b"}"
            elif name.startswith((b"@", b"v-on:")):
                rest.append((_handler(value), place))
            elif name.startswith((b":", b"v-bind", b"v-show", b"v-model", b"v-html", b"v-text", b"v-memo")):
                rest.append((b"(" + value + b");", place))
        if other:
            head.insert(0, (b"else {", m.start()))
        out += head + rest
        if attributes.rstrip().endswith(b"/") or m[2].lower() in _VOID:
            out.append((ends, m.start()))
        else:
            open_tags.append((m[2], ends))
    words(at, stop)
    return out + [(close_with, stop) for _, close_with in reversed(open_tags)]


_AS = re.compile(rb"(?<=\s)as(?=[\s{\[])")
_THEN = re.compile(rb"(?<=\s)(?:then|catch)\b")
_SVELTE_ON = re.compile(rb"(?:\bon:?[\w|:]+)\s*=\s*[\"']?$")


def _each(code: bytes, place: int) -> _Pieces | None:
    """`#each items as item, i (item.id)` as a loop."""
    found = _AS.search(code)
    if found is None:
        return None
    at = found.end() + len(code[found.end():]) - len(code[found.end():].lstrip())
    end = _end(code, at) if code[at:at + 1] in (b"{", b"[") else re.compile(rb"[\w$]*").match(code, at).end()
    over = code.index(b"#each") + 5
    return _loop(code[at:end], place + at, code[over:found.start()], place + over) if end > at else None


def _svelte(source: bytes, start: int, stop: int) -> _Pieces:
    """Everything in braces between two offsets, with the block tags as the statements they stand for."""
    out: _Pieces = []
    blocks: list[bytes] = []
    at = start
    while (i := source.find(b"{", at, stop)) != -1:
        end = _end(source, i)
        if end == -1 or end > stop:
            at = i + 1
            continue
        place, code = i + 1, source[i + 1:end - 1]
        at = end
        word = code.lstrip()
        if word.startswith(b"#"):
            kind = re.match(rb"#(\w*)", word)[1]
            blocks.append(kind)
            loop = _each(code, place) if kind == b"each" else None
            if kind == b"if":
                out += [(b"if (", place), (code.replace(b"#if", b"", 1), place), (b") {", place)]
            elif loop is not None:
                out += loop
            elif kind == b"snippet":
                out.append((b"{", place))
            else:                                 # await, key
                then = _THEN.search(code)
                body = code[:then.start()] if then is not None else code
                out += [(b"{ (", place), (body.replace(b"#" + kind, b"", 1), place), (b");", place)]
        elif word.startswith(b":"):
            other = re.match(rb"\s*:else\s+if\b", code)
            if other is not None:
                out += [(b"} else if (", place), (code[other.end():], place + other.end()), (b") {", place)]
            else:                                 # the `else` of an `each`, and the parts of an `await`, are plain blocks
                out.append((b"} else {" if blocks and blocks[-1] == b"if" else b"} {", place))
        elif word.startswith(b"/") and word[1:2] not in (b"/", b"*"):
            if blocks:
                blocks.pop()
                out.append((b"}", place))
        elif word.startswith(b"@"):
            tag = re.match(rb"\s*@(\w*)", code)
            body, place = code[tag.end():], place + tag.end()
            if tag[1] == b"const":
                out += [(b"const", place), (body, place), (b";", place)]
            elif body.strip() and tag[1] != b"debug":
                out.append((b"(" + body + b");", place))
        elif word:
            spread = b"(" + code.replace(b"...", b"", 1) + b");" if word.startswith(b"...") else b"(" + code + b");"
            out.append((_handler(code) if _SVELTE_ON.search(source, max(start, i - 60), i) is not None else spread, place))
    return out + [(b"}" * len(blocks), stop)]


def _scripts(source: bytes) -> tuple[list[tuple[int, int]], set[bytes], bytes]:
    """(where each script's code is, the languages named, the source without scripts, styles and comments)."""
    spans, langs, rest, low, at = [], set(), bytearray(source), source.lower(), 0
    while (m := _BLOCK.search(source, at)) is not None:
        at = m.end()
        if m[1] is None:
            close = _find(source, b"-->", at)
            if close == -1:
                continue
            end = close + 3
        else:
            code = _tag_end(source, at, braces=False)
            close = _find(low, b"</" + m[1].lower(), code) if code != -1 else -1
            end = source.find(b">", close) + 1 if close != -1 else 0
            if not end:
                continue
            attributes = source[at:code - 1]
            kind = _TYPE.search(attributes)
            if m[1].lower() == b"script" and (kind is None or re.search(rb"module|javascript|ecmascript|babel|typescript", kind[1], re.I)):
                lang = _LANG.search(attributes)
                langs.add(lang[1].lower() if lang is not None else b"js")
                spans.append((code, close))
        rest[m.start():end] = _blank(source[m.start():end])
        at = end
    return spans, langs, bytes(rest)


def _component(source: bytes, svelte: bool) -> tuple[bytes, str, list[int]]:
    spans, langs, markup = _scripts(source)
    start, stop = 0, len(source)
    if not svelte:                                # only the template is markup; other blocks hold docs or translations
        low = markup.lower()
        found = re.search(rb"<template\b", low)
        start = _tag_end(markup, found.end()) if found is not None else -1
        stop = low.rfind(b"</template") if start != -1 else -1
        if stop < start or start == -1 or re.search(rb"\blang\s*=\s*[\"']?pug", low[found.end():start]) is not None:
            start = stop = 0
    read = _svelte if svelte else _vue
    pieces: _Pieces = []
    for code, end in spans:                       # a script stands between two pieces of markup
        if start < min(code, stop):
            pieces += read(markup, start, min(code, stop))
            start = end
        pieces.append((source[code:end], code))
    if start < stop:
        pieces += read(markup, start, stop)
    language = "tsx" if langs & {b"tsx", b"jsx"} else "typescript" if langs & {b"ts", b"typescript"} else "javascript"
    code, lines = _joined(pieces, source)
    return code, language, lines


# ---- <% %> --------------------------------------------------------------------------------------------------------
_COMMENT_START = re.compile(rb"(?<!\S)#(?!\{)")


def _erb_code(code: bytes) -> bytes:
    """The code of one tag, without a Ruby comment at its end: it would hide the separator put after it."""
    last = max(code.rfind(b"\n"), code.rfind(b'"'), code.rfind(b"'")) + 1
    found = _COMMENT_START.search(code, last)
    return code[:found.start()] if found is not None else code


def _erb(source: bytes) -> bytes:
    out, at = [], 0
    while (i := source.find(b"<%", at)) != -1:
        out.append(_blank(source[at:i]))
        end = -1 if source.startswith(b"<%%", i) else _find(source, b"%>", i + 2)
        if end == -1:
            out.append(b"  ")
            at = i + 2
            continue
        code = source[i + 2:end]
        out.append(_blank(code) if code.startswith(b"#") else _erb_code(code.lstrip(b"=-") if code[:1] in (b"=", b"-") else code).removesuffix(b"-") + b" ;")
        at = end + 2
    return b"".join(out) + _blank(source[at:])


def _jsp(source: bytes, name: bytes) -> bytes:
    out, at = [], 0
    while (i := source.find(b"<%", at)) != -1:
        out.append(_blank(source[at:i]))
        closer = b"--%>" if source.startswith(b"<%--", i) else b"%>"
        end = _find(source, closer, i + 2)
        if end == -1:
            at = i + 2
            continue
        code, kind = source[i + 2:end], source[i + 2:i + 3]
        at = end + len(closer)
        if kind == b"@" or len(closer) == 4:
            out.append(_blank(code))
        else:
            out.append(b"class " + name + b" {" + code[1:] + b"}" if kind == b"!" else code[1:] + b";" if kind == b"=" else code + b" ")
    return b"".join(out) + _blank(source[at:])


# ---- Blade --------------------------------------------------------------------------------------------------------
_BLADE = re.compile(
    rb"\{\{--|@verbatim\b|@\{\{|@\{!!|(?P<echo>\{\{)|(?P<raw>\{!!)|<\?(?:php\b|=)|@php\b(?!\s*\()|(?<![\w@])@(?P<name>[A-Za-z]+)")
_CLOSE_BLADE = {b"{{--": b"--}}", b"@verbatim": b"@endverbatim", b"@{{": b"}}", b"@{!!": b"!!}", b"{{": b"}}", b"{!!": b"!!}", b"@php": b"@endphp"}
_IF = {b"if": b"%s", b"unless": b"!(%s)", b"isset": b"isset(%s)", b"empty": b"empty(%s)"}
_CHECKS = (b"can", b"cannot", b"canany", b"auth", b"guest", b"env", b"production", b"error", b"hasSection", b"sectionMissing", b"session")
_ELSE_CHECKS = {b"elsecan": b"can", b"elsecannot": b"cannot", b"elsecanany": b"canany", b"elseauth": b"auth", b"elseguest": b"guest"}
_PLAIN = {
    b"else": b"else:", b"endforeach": b"endforeach;", b"endfor": b"endfor;", b"endwhile": b"endwhile;", b"endswitch": b"endswitch;", b"default": b"default:",
    b"break": b"break;", b"continue": b"continue;", b"empty": b"endforeach; {", b"endforelse": b"}",
    **{b"end" + n: b"endif;" for n in (*_IF, *_CHECKS)},
}
_WITH = {
    b"elseif": b"elseif (%s):", b"foreach": b"foreach (%s):", b"forelse": b"foreach (%s):", b"for": b"for (%s):", b"while": b"while (%s):", b"switch": b"switch (%s):", b"case": b"case (%s):",
    b"break": b"if (%s) { break; }", b"continue": b"if (%s) { continue; }", b"php": b"%s;",
    # the calls these compile to
    **{n: b"$__env->make(%s);" for n in (b"include", b"includeIf", b"extends", b"component")},
    b"includeWhen": b"$__env->renderWhen(%s);", b"includeUnless": b"$__env->renderUnless(%s);", b"includeFirst": b"$__env->first(%s);", b"each": b"$__env->renderEach(%s);",
    b"json": b"json_encode(%s);", b"js": b"Js::from(%s);", b"dd": b"dd(%s);", b"dump": b"dump(%s);", b"lang": b"__(%s);", b"choice": b"trans_choice(%s);",
    **{n: b"if (" + form + b"):" for n, form in _IF.items()}, **{n: b"if (" + n + b"(%s)):" for n in _CHECKS}, **{n: b"elseif (" + c + b"(%s)):" for n, c in _ELSE_CHECKS.items()},
}


def _blade(source: bytes) -> bytes:
    out, at = [b"<?php "], 0
    while (m := _BLADE.search(source, at)) is not None:
        out.append(_blank(source[at:m.start()]))
        at = m.end()
        name = m["name"]
        if m[0].startswith(b"<?"):
            end = source.find(b"?>", at)
            end = len(source) if end == -1 else end
            out.append(source[at:end] + b" ;")
            at = min(end + 2, len(source))
        elif name is None:
            closer = _CLOSE_BLADE[m[0]]
            end = _find(source, closer, at)
            if end != -1:
                shown = m["echo"] or m["raw"] or m[0] == b"@php"
                out.append(source[at:end] + b" ;" if shown else _blank(source[at:end]))
                at = end + len(closer)
        else:
            gap = re.compile(rb"[ \t]*\(").match(source, at)
            end = _end(source, gap.end() - 1) if gap is not None else -1
            if end != -1 and name in _WITH:
                before, _, after = _WITH[name].partition(b"%s")
                out.append(b" " + before + source[gap.end():end - 1] + after + b" ")
                at = end
            elif name in _PLAIN:
                out.append(b" " + _PLAIN[name] + b" ")
            elif name in _CHECKS:
                out.append(b" if (" + name + b"()): ")
            elif name in _ELSE_CHECKS:
                out.append(b" elseif (" + _ELSE_CHECKS[name] + b"()): ")
    return b"".join(out) + _blank(source[at:])


# ---- Razor --------------------------------------------------------------------------------------------------------
_RAZOR = re.compile(rb"@@|@\*|(?<![\w@])@(?=[A-Za-z_({])")
_DIRECTIVE = re.compile(
    rb"(?:model|page|inject|inherits|implements|namespace|layout|addTagHelper|removeTagHelper|tagHelperPrefix|attribute|typeparam|preservewhitespace|rendermode|using(?!\s*\())\b[^\n]*")
_MEMBERS = re.compile(rb"(?:code|functions)\s*(?=\{)")
_SECTION = re.compile(rb"section\s+\w+\s*(?=\{)")
_CONTROL = re.compile(rb"(?:if|for|foreach|while|switch|using|lock|try|do)\b")
_FOLLOWS = re.compile(rb"\s*(?:else\s+if|else|catch|finally|while)\b")
_HANDLER = re.compile(rb"""[\w:\-]+\s*=\s*(["'])(?P<code>.*?)\1|[\w:\-]+\s*=""", re.S)
_HEAD = re.compile(rb"(?:await\s+)?[A-Za-z_]\w*")
_MEMBER = re.compile(rb"(?:!?\.|\?\.)[A-Za-z_]\w*")
_TAG = re.compile(rb"<([A-Za-z][\w:.\-]*)|</|<!--")
_VOID = frozenset(b"area base br col embed hr img input link meta source track wbr".split())


def _razor(src: bytes, name: bytes) -> bytes:
    """Markup, with the code after each `@`."""
    out, at = [], 0
    while (m := _RAZOR.search(src, at)) is not None:
        out.append(_blank(src[at:m.start()]))
        at = m.end()
        if m[0] != b"@":
            end = _find(src, b"*@", at) if m[0] == b"@*" else -1
            if end != -1:
                out.append(_blank(src[at:end]))
                at = end + 2
            continue
        code, at = _razor_code(src, at, name)
        out.append(code)
    return b"".join(out) + _blank(src[at:])


def _razor_code(src: bytes, at: int, name: bytes) -> tuple[bytes, int]:
    first = src[at:at + 1]
    if first in (b"{", b"("):
        end = _end(src, at, chars=first == b"{")
        if end == -1:
            return b"", at
        inner = src[at + 1:end - 1]
        return (b"{" + _razor_block(inner, name) + b"}" if first == b"{" else b"_=" + inner + b";"), end
    if (m := _DIRECTIVE.match(src, at)) is not None:
        return _blank(m[0]), m.end()
    if (m := _MEMBERS.match(src, at)) is not None and (end := _end(src, m.end())) != -1:
        return b"class " + name + b" " + _blank(m[0]) + src[m.end():end], end
    if (m := _SECTION.match(src, at)) is not None and (end := _end(src, m.end(), chars=True)) != -1:
        return _blank(m[0]) + b" " + _razor(src[m.end() + 1:end - 1], name) + b" ", end
    if (m := _CONTROL.match(src, at)) is not None:
        return _razor_control(src, at, m.end(), name)
    if (m := _HANDLER.match(src, at)) is not None:
        value = m["code"] or b""
        if m["code"] is None or b"(" not in value or b"@" in value:
            return b"", at                        # an attribute name; what follows is markup
        return _blank(src[at:m.start("code")]) + b"_=" + value + b";", m.end()
    head = _HEAD.match(src, at)
    if head is None:
        return b"", at
    end = head.end()
    while True:
        member = _MEMBER.match(src, end)
        if member is not None:
            end = member.end()
        elif src[end:end + 1] in (b"(", b"[") and (close := _end(src, end)) != -1:
            end = close
        else:
            break
    text = src[at:end]
    return (text if text.endswith(b")") else b"_=" + text) + b";", end


def _razor_control(src: bytes, at: int, after: int, name: bytes) -> tuple[bytes, int]:
    """`if (...) { ... } else { ... }`: the heads as written, each body read as code with markup in it."""
    out = []
    while True:
        i = after
        while i < len(src) and src[i:i + 1] not in (b"{", b";"):
            end = _end(src, i) if src[i:i + 1] == b"(" else i + 1
            if end == -1:
                return b"".join(out), after
            i = end
        if src[i:i + 1] != b"{":
            out.append(src[at:i + 1])
            return b"".join(out), min(i + 1, len(src))
        end = _end(src, i, chars=True)
        if end == -1:
            return b"".join(out), after
        out.append(src[at:i + 1] + _razor_block(src[i + 1:end - 1], name) + b"}")
        at = end
        more = _FOLLOWS.match(src, end)
        if more is None:
            return b"".join(out), end
        after = more.end()


def _razor_block(src: bytes, name: bytes) -> bytes:
    """Code in which a statement may be markup: `<p>...</p>` or `@: text`."""
    spend(len(src))
    out, at, i, start = [], 0, 0, True
    while i < len(src):
        ch = src[i:i + 1]
        if start and (src[i:i + 2] == b"@:" or _TAG.match(src, i)):
            end = _element_end(src, i) if ch == b"<" else (src.find(b"\n", i) if b"\n" in src[i:] else len(src))
            out += [src[at:i], _razor(src[i + (2 if ch == b"@" else 0):end], name)]
            at = i = end
            continue
        if start and ch == b"@" and src[i + 1:i + 2] not in (b'"', b"*"):
            code, end = _razor_code(src, i + 1, name)
            out += [src[at:i], code]
            at = i = end
            continue
        quiet = (_quiet(src, i) if ch != b"'" else _quiet(src, i, chars=True)) if ch in b"\"'/@" else -1
        if quiet != -1:
            i = quiet
            continue
        if not ch.isspace():
            start = ch in b"{};"
        i += 1
    return b"".join(out) + src[at:]


def _element_end(src: bytes, start: int) -> int:
    tag = _TAG.match(src, start)
    if tag[1] is None:                            # a comment or a stray closing tag
        end = _find(src, b"-->" if tag[0] == b"<!--" else b">", start)
        return len(src) if end == -1 else end + (3 if tag[0] == b"<!--" else 1)
    depth, at = 0, start
    same = re.compile(rb"<(/?)" + re.escape(tag[1]) + rb"(?![\w:.\-])")
    while (m := same.search(src, at)) is not None:
        spend(m.end() - at)
        at = m.end()
        end = _tag_end(src, at, braces=False)
        if end == -1:
            continue
        at = end
        depth += -1 if m[1] else 0 if src[end - 2:end - 1] == b"/" or tag[1].lower() in _VOID else 1
        if depth <= 0:
            return end
    spend(len(src) - at)
    line = src.find(b"\n", start)
    return len(src) if line == -1 else line


# ---- notebooks ----------------------------------------------------------------------------------------------------
_STRING = re.compile(r'"(?:[^"\\]|\\.)*"', re.S)
_MARK = "\ue000"
_SAME_LANGUAGE = re.compile(r"%%(?:time|timeit|capture|prun|python3?)\b")
_NOT_PYTHON = re.compile(r"[%!?]|\S+\?{1,2}\s*$|[\w, ]+=\s*[!%]|(?:pip3?|conda|mamba)\s+(?:un)?install\b")
_PYTHON_PIECE = re.compile(r"""\"{3}|'{3}|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|#.*|[()\[\]{}]|\\.""")


def _without_magics(rows: list[str]) -> list[str]:
    """A cell's lines, with `pass` for each one that is for the notebook and not for Python. Only a line that starts a statement can
    be: `% name)` may be the end of an expression."""
    out, depth, quote, goes_on = [], 0, "", False
    for row in rows:
        text = row.strip()
        if not (depth or quote or goes_on) and _NOT_PYTHON.match(text):
            out.append(row[:len(row) - len(row.lstrip())] + "pass")
            continue
        out.append(row)
        at = 0
        while True:
            if quote:
                end = row.find(quote, at)
                if end == -1:
                    break
                quote, at = "", end + 3
            m = _PYTHON_PIECE.search(row, at)
            if m is None:
                break
            at = m.end()
            if m[0] in ('"""', "'''"):
                quote = m[0]
            elif m[0] in "()[]{}":
                depth = max(0, depth + (1 if m[0] in "([{" else -1))
        goes_on = not quote and row.endswith("\\")
    return out


def _notebook(source: bytes) -> tuple[bytes, str, list[int]] | None:
    text = source.decode("utf-8")
    json.loads(text)                               # what follows relies on every string being closed
    line, at, marked = 1, 0, []
    for m in _STRING.finditer(text):               # each string is given the line it stands on
        line += text.count("\n", at, m.start())
        marked += [text[at:m.start()], f'"{line}{_MARK}', m[0][1:]]
        line += m[0].count("\n")
        at = m.end()
    book = json.loads("".join((*marked, text[at:])))

    def key(k: str) -> str:
        return k.split(_MARK, 1)[-1]

    def get(obj, name: str):
        return next((v for k, v in obj.items() if key(k) == name), None) if isinstance(obj, dict) else None
    meta = get(book, "metadata")
    raw_lang = get(get(meta, "kernelspec"), "language") or get(get(meta, "language_info"), "name")
    language = key(raw_lang if isinstance(raw_lang, str) else "python").lower()
    language = {"c#": "csharp", ".net (c#)": "csharp", "ipython": "python"}.get(language, language)
    if language not in SUFFIX_OF:
        return None
    code: list[str] = []
    lines: list[int] = []
    cells = get(book, "cells") or [c for sheet in get(book, "worksheets") or [] for c in get(sheet, "cells") or []]
    for cell in cells:
        if key(get(cell, "cell_type") or "") != "code":
            continue
        given = get(cell, "source") or get(cell, "input") or []
        own: list[tuple[str, int]] = []
        for part in [given] if isinstance(given, str) else given:
            number, _, body = part.partition(_MARK)
            own += [(row, int(number)) for row in body.splitlines()]
        magic = own[0][0].startswith("%%") if own else False
        foreign = magic and _SAME_LANGUAGE.match(own[0][0]) is None
        rows = [""] * len(own) if foreign else [row for row, _ in own]
        code += _without_magics(rows) if language == "python" else rows
        lines += [number for _, number in own]
    return "\n".join(code).encode(), language, lines or [1]


# ---- entry points -------------------------------------------------------------------------------------------------
def embedded_source(path: str, source: bytes) -> tuple[bytes, str, list[int] | None] | None:
    """(the code, its language, the file's line for each line of code when they differ), or None when the language is not one that is
    read. Raises when a notebook is not valid JSON and when a file would take too long to read."""
    allow(len(source))
    low = path.lower()
    if low.endswith((".vue", ".svelte")):
        return _component(source, low.endswith(".svelte"))
    if low.endswith(".erb"):
        return _erb(source), "ruby", None
    if low.endswith(".jsp"):
        return _jsp(source, _stem(path)), "java", None
    if low.endswith(".blade.php"):
        return _blade(source), "php", None
    if low.endswith((".cshtml", ".razor")):
        return _razor(source, _stem(path)), "csharp", None
    if low.endswith(".ipynb"):
        return _notebook(source)
    return None


_HOLES = {
    ".erb": re.compile(rb"<%"), ".jsp": re.compile(rb"<%"), ".php": re.compile(rb"<\?"), ".cshtml": _RAZOR, ".razor": _RAZOR,
    ".blade.php": re.compile(rb"\{\{|\{!!|<\?|@php\b(?!\s*\()|(?<![\w@])@[a-zA-Z]+(?P<args>\s*\()?"),
}
_CLOSE_HOLE = {b"<%": b"%>", b"<?": b"?>", b"{{": b"}}", b"{!!": b"!!}", b"@php": b"@endphp", b"@*": b"*@"}


def page_scripts(path: str, source: bytes) -> bytes | None:
    """The JavaScript in the `<script>` blocks of a server-side template, or None. What the server fills in becomes `_`."""
    low = path.lower()
    kind = next((k for k in (".blade.php", ".erb", ".jsp", ".cshtml", ".razor") if low.endswith(k)), ".php" if low.endswith((".php", ".phtml")) else None)
    if kind is None or b"<script" not in source.lower():
        return None
    allow(len(source))
    out, at = [], 0
    while (m := _HOLES[kind].search(source, at)) is not None:
        out.append(source[at:m.start()])
        opens, end, value = m[0], m.end(), b"_"
        if opens in _CLOSE_HOLE:
            close = source.find(b"?>", end) if opens == b"<?" else _find(source, _CLOSE_HOLE[opens], end)
            if close == -1 and opens != b"<?":
                out.append(opens)
                at = end
                continue
            if opens in (b"@php", b"@*") or (opens == b"<%" and source[end:end + 1] not in (b"=", b"-")) or (opens == b"<?" and source[end:end + 1] != b"="):
                value = b""                       # a statement or a comment fills in nothing
            end = close + len(_CLOSE_HOLE[opens]) if close != -1 else len(source)
        elif opens == b"@":
            code, end = _razor_code(source, end, b"_")
            value = b"" if code[:1] in (b"{", b"c", b"i", b"f") and code.rstrip().endswith(b"}") else b"_"
        elif opens != b"@@":
            close = _end(source, end - 1) if m["args"] else -1
            end = close if close != -1 else end
            value = b"_" if opens.rstrip(b"( \t") in (b"@json", b"@js") else b""
        out += [value, _blank(source[m.start():end])[len(value):]]
        at = end
    page = b"".join((*out, source[at:]))
    spans, _, _ = _scripts(page)
    code = bytearray(_blank(page))
    for start, end in spans:
        code[start:end] = page[start:end]
    return bytes(code) if code.strip() else None


_LINE_FIELDS = frozenset({"line", "start_line", "end_line"})


def on_real_lines(facts, lines: list[int] | None):
    """The same facts with each line number moved from the code to the file it came from."""
    if lines is None:
        return facts
    if isinstance(facts, tuple):
        return tuple(on_real_lines(x, lines) for x in facts)
    if not is_dataclass(facts):
        return facts
    return replace(facts, **{
        f.name: lines[min(max(value, 1), len(lines)) - 1] if f.name in _LINE_FIELDS and isinstance(value, int) else on_real_lines(value, lines)
        for f in fields(facts) if isinstance(value := getattr(facts, f.name), tuple) or f.name in _LINE_FIELDS})
