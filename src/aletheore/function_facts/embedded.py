"""Code inside components, templates and notebooks.

Each file becomes code in one language with everything else blanked. Every line keeps its number, so facts point at the real
file; a notebook also gets a map, because its code sits inside JSON. In a template, columns can move: statements that shared a
line are given the separators the grammar needs."""
from __future__ import annotations

import json
import re
from dataclasses import fields, is_dataclass, replace

EMBEDDED_SUFFIXES = (".vue", ".svelte", ".erb", ".cshtml", ".razor", ".jsp", ".blade.php", ".ipynb")
MAX_NOTEBOOK_BYTES = 20_000_000          # most of a notebook is pictures; its code is measured on its own
SUFFIX_OF = {"javascript": ".js", "typescript": ".ts", "tsx": ".tsx", "ruby": ".rb", "csharp": ".cs", "java": ".java", "php": ".php", "python": ".py"}


def is_embedded(path: str) -> bool:
    return path.lower().endswith(EMBEDDED_SUFFIXES)


def _blank(source: bytes) -> bytes:
    return re.sub(rb"[^\r\n]", b" ", source)


def _stem(path: str) -> bytes:
    name = re.sub(r"\W", "_", path.rsplit("/", 1)[-1].split(".")[0])
    return (name if name[:1].isalpha() else "_" + name).encode()


# ---- brackets -----------------------------------------------------------------------------------------------------
_CLOSES = {b"(": b")", b"[": b"]", b"{": b"}"}
_QUIET = re.compile(rb"""@"(?:[^"]|"")*"|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|//[^\n]*|/\*.*?\*/""", re.S)
_CHAR = re.compile(rb"""'(?:[^'\\\n]|\\.)'""")


def _end(src: bytes, start: int, chars: bool = False) -> int:
    """Where the bracket at `start` closes (the index after it), or -1. `chars`: a lone ' is an apostrophe in text."""
    opens, closes = src[start:start + 1], _CLOSES[src[start:start + 1]]
    depth, i = 0, start
    while i < len(src):
        ch = src[i:i + 1]
        if ch in b"\"'/@":
            quiet = (_CHAR if chars and ch == b"'" else _QUIET).match(src, i)
            if quiet is not None and not (chars and quiet.group().startswith(b"//")):
                i = quiet.end()
                continue
        depth += (ch == opens) - (ch == closes)
        i += 1
        if depth == 0:
            return i
    return -1


# ---- components ---------------------------------------------------------------------------------------------------
_SCRIPT = re.compile(rb"""<!--.*?-->|<style\b[^>]*>.*?</style\b[^>]*>|<script\b((?:[^>"']|"[^"]*"|'[^']*')*)>(.*?)</script\b[^>]*>""", re.I | re.S)
_LANG = re.compile(rb"""\blang\s*=\s*["']?(\w+)""", re.I)
_TYPE = re.compile(rb"""(?<![\w-])type\s*=\s*["']?([\w/+.\-]+)""", re.I)


def _component(source: bytes) -> tuple[bytes, str]:
    out = bytearray(_blank(source))
    langs = set()
    for m in _SCRIPT.finditer(source):
        if m[2] is None:
            continue
        kind = _TYPE.search(m[1])
        if kind is not None and not re.search(rb"module|javascript|ecmascript|babel|typescript", kind[1], re.I):
            continue
        lang = _LANG.search(m[1])
        langs.add(lang[1].lower() if lang is not None else b"js")
        out[m.start(2):m.end(2)] = m[2]
    language = "tsx" if langs & {b"tsx", b"jsx"} else "typescript" if langs & {b"ts", b"typescript"} else "javascript"
    return bytes(out), language


# ---- <% %> --------------------------------------------------------------------------------------------------------
_ERB = re.compile(rb"<%%|<%#.*?%>|<%(?:==|=|-)?(.*?)-?%>", re.S)
_RUBY_COMMENT = re.compile(rb"(?:^|(?<=\s))#(?!\{)[^\n\"']*$")
_JSP = re.compile(rb"<%--.*?--%>|<%@.*?%>|<%([!=]?)(.*?)%>", re.S)


def _erb(source: bytes) -> bytes:
    out, at = [], 0
    for m in _ERB.finditer(source):
        out.append(_blank(source[at:m.start()]))
        at = m.end()
        out.append(_blank(m[0]) if m[1] is None else _RUBY_COMMENT.sub(b"", m[1]) + b" ;")
    return b"".join(out) + _blank(source[at:])


def _jsp(source: bytes, name: bytes) -> bytes:
    out, at = [], 0
    for m in _JSP.finditer(source):
        out.append(_blank(source[at:m.start()]))
        at = m.end()
        if m[2] is None:
            out.append(_blank(m[0]))
        else:
            out.append(b"class " + name + b" {" + m[2] + b"}" if m[1] == b"!" else m[2] + (b";" if m[1] == b"=" else b" "))
    return b"".join(out) + _blank(source[at:])


# ---- Blade --------------------------------------------------------------------------------------------------------
_BLADE = re.compile(
    rb"\{\{--.*?--\}\}|@verbatim\b.*?@endverbatim\b|@\{\{.*?\}\}|@\{!!.*?!!\}|\{\{(?P<echo>.*?)\}\}|\{!!(?P<raw>.*?)!!\}|<\?(?:php\b|=)(?P<php>.*?)(?:\?>|\Z)|"
    rb"@php\b(?!\s*\()(?P<block>.*?)@endphp\b|(?<![\w@])@(?P<name>[A-Za-z]+)", re.S)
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
        code = next((m[g] for g in ("echo", "raw", "php", "block") if m[g] is not None), None)
        name = m["name"]
        if code is not None:
            out.append(code + b" ;")
        elif name is None:
            out.append(_blank(m[0]))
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
_RAZOR = re.compile(rb"@@|@\*.*?\*@|(?<![\w@])@(?=[A-Za-z_({])", re.S)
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
            out.append(_blank(m[0]))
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
        quiet = (_CHAR if ch == b"'" else _QUIET).match(src, i) if ch in b"\"'/@" else None
        if quiet is not None:
            i = quiet.end()
            continue
        if not ch.isspace():
            start = ch in b"{};"
        i += 1
    return b"".join(out) + src[at:]


def _element_end(src: bytes, start: int) -> int:
    tag = _TAG.match(src, start)
    if tag[1] is None:                            # a comment or a stray closing tag
        end = src.find(b"-->" if tag[0] == b"<!--" else b">", start)
        return len(src) if end == -1 else end + (3 if tag[0] == b"<!--" else 1)
    depth = 0
    for m in re.finditer(rb"<(/?)" + re.escape(tag[1]) + rb"""(?![\w:.\-])(?:[^>"']|"[^"]*"|'[^']*')*?(/?)>""", src[start:]):
        depth += -1 if m[1] else 0 if m[2] or tag[1].lower() in _VOID else 1
        if depth <= 0:
            return start + m.end()
    line = src.find(b"\n", start)
    return len(src) if line == -1 else line


# ---- notebooks ----------------------------------------------------------------------------------------------------
_STRING = re.compile(r'"(?:[^"\\]|\\.)*"', re.S)
_MARK = "\ue000"
_SAME_LANGUAGE = re.compile(r"%%(?:time|timeit|capture|prun|python3?)\b")
_NOT_PYTHON = re.compile(r"^\s*(?:[%!?]|\S+\?{1,2}\s*$|[\w, ]+=\s*[!%]|(?:pip3?|conda|mamba)\s+(?:un)?install\b)")


def _notebook(source: bytes) -> tuple[bytes, str, list[int]] | None:
    text = source.decode("utf-8")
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
    language = key(get(get(meta, "kernelspec"), "language") or get(get(meta, "language_info"), "name") or "python").lower()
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
        for row, number in own:
            if foreign:
                row = ""
            elif language == "python" and _NOT_PYTHON.match(row):
                row = row[:len(row) - len(row.lstrip())] + "pass"
            code.append(row)
            lines.append(number)
    return "\n".join(code).encode(), language, lines or [1]


# ---- entry points -------------------------------------------------------------------------------------------------
def embedded_source(path: str, source: bytes) -> tuple[bytes, str, list[int] | None] | None:
    """(the code, its language, for a notebook the file's line for each line of code), or None when the language is not one
    that is read. Raises when a notebook is not valid JSON."""
    low = path.lower()
    if low.endswith((".vue", ".svelte")):
        return (*_component(source), None)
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


_LINE_FIELDS = frozenset({"line", "start_line", "end_line"})


def on_real_lines(facts, lines: list[int]):
    """The same facts with each line number moved from the code to the notebook it came from."""
    if isinstance(facts, tuple):
        return tuple(on_real_lines(x, lines) for x in facts)
    if not is_dataclass(facts):
        return facts
    return replace(facts, **{
        f.name: lines[min(max(value, 1), len(lines)) - 1] if f.name in _LINE_FIELDS and isinstance(value, int) else on_real_lines(value, lines)
        for f in fields(facts) if isinstance(value := getattr(facts, f.name), tuple) or f.name in _LINE_FIELDS})
