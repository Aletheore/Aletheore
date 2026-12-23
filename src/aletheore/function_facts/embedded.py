"""Code inside components, templates and notebooks.

Each file becomes code in one language with everything else blanked. Every line keeps its number, so facts point at the real
file; a notebook also gets a map, because its code sits inside JSON. In a template, columns can move: statements that shared a
line are given the separators the grammar needs."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, fields, is_dataclass, replace

EMBEDDED_SUFFIXES = (".vue", ".svelte", ".erb", ".cshtml", ".razor", ".jsp", ".blade.php", ".ipynb")
MAX_NOTEBOOK_BYTES = 20_000_000          # most of a notebook is pictures; its code is measured on its own
SUFFIX_OF = {"javascript": ".js", "typescript": ".ts", "tsx": ".tsx", "ruby": ".rb", "csharp": ".cs", "java": ".java", "php": ".php", "python": ".py"}


@dataclass(frozen=True)
class Inside:
    """How to read a file that holds code among other things."""
    alias: str                            # a path whose suffix is the one of the code's language
    lines: list[int] | None = None        # a notebook's line for each line of code
    scripts: bytes | None = None          # the JavaScript of a server-side template


def is_embedded(path: str) -> bool:
    return path.lower().endswith(EMBEDDED_SUFFIXES)


def _blank(source: bytes) -> bytes:
    return re.sub(rb"[^\r\n]", b" ", source)


def _stem(path: str) -> bytes:
    name = re.sub(r"\W", "_", path.rsplit("/", 1)[-1].split(".")[0])
    return (name if name[:1].isalpha() else "_" + name).encode()


# ---- brackets -----------------------------------------------------------------------------------------------------
_CLOSES = {b"(": b")", b"[": b"]", b"{": b"}"}
_QUIET = re.compile(rb"""@"(?:[^"]|"")*"|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|//[^\n]*|/\*.*?\*/|`(?:[^`\\]|\\.)*`""", re.S)
_CHAR = re.compile(rb"""'(?:[^'\\\n]|\\.)'""")


def _end(src: bytes, start: int, chars: bool = False) -> int:
    """Where the bracket at `start` closes (the index after it), or -1. `chars`: a lone ' is an apostrophe in text."""
    opens, closes = src[start:start + 1], _CLOSES[src[start:start + 1]]
    depth, i = 0, start
    while i < len(src):
        ch = src[i:i + 1]
        if ch in b"\"'/@`":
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


_TAGS = re.compile(rb"""<!--.*?-->|<(/?)([A-Za-z][\w:.\-]*)((?:[^>"'{]|"[^"]*"|'[^']*'|\{(?:[^{}]|\{[^{}]*\})*\})*)>""", re.S)
_ATTR = re.compile(rb"""([^\s=>"'/{][^\s=>"'/]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'))?""", re.S)
_PATH = re.compile(rb"\s*[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*\s*")
_FOR = re.compile(rb"\s*(\(.*?\)|\{.*?\}|\[.*?\]|[\w$]+)\s+(?:in|of)\s+(.*)", re.S)
_NOTHING_TO_READ = frozenset(b" class for default new in if switch".split(b" "))       # `:class="class"`: a prop named like a keyword
_ENTITIES = ((b"&quot;", b'"'), (b"&#39;", b"'"), (b"&lt;", b"<"), (b"&gt;", b">"), (b"&amp;", b"&"))


def _handler(code: bytes) -> bytes:
    """What an event runs. It runs later, so it is a function; a bare name there is called."""
    return b"(()=>{" + code + (b"()" if _PATH.fullmatch(code) else b"") + b"});"


def _one_binding(names: bytes) -> bytes:
    """`(item, index)` as something a `for` can bind."""
    return b"[" + names[1:-1] + b"]" if names.startswith(b"(") else names


def _vue(source: bytes) -> bytes:
    """The template as statements: `v-if` and `v-for` hold what is inside their element."""
    text = re.compile(rb"\{\{(.*?)\}\}", re.S)

    def words(part: bytes) -> bytes:
        out, at = [], 0
        for m in text.finditer(part):
            out += [_blank(part[at:m.start()]), b"(", m[1], b");"]
            at = m.end()
        return b"".join(out) + _blank(part[at:])
    out: list[bytes] = []
    at = 0
    open_tags: list[tuple[bytes, bytes]] = []
    for m in _TAGS.finditer(source):
        out.append(words(source[at:m.start()]))
        at = m.end()
        if m[2] is None:
            out.append(_blank(m[0]))
            continue
        if m[1]:
            out.append(_blank(m[0]))
            if any(name == m[2] for name, _ in open_tags):
                while open_tags:
                    name, close = open_tags.pop()
                    out.append(close)
                    if name == m[2]:
                        break
            continue
        head, rest, close, done = b"", [], b"", 0
        for a in _ATTR.finditer(m[3]):
            rest.append(_blank(m[3][done:a.start()]))
            done = a.end()
            name, value = a[1], a[2] if a[2] is not None else a[3]
            for entity, char in _ENTITIES:
                value = value.replace(entity, char) if value is not None else None
            if name == b"v-else":
                head, close = b"else {" + head, close + b"}"
            elif value is None or value.strip() in _NOTHING_TO_READ:
                rest.append(_blank(a[0]))
            elif name in (b"v-if", b"v-else-if"):
                head, close = (b"else " if name != b"v-if" else b"") + b"if (" + value + b") {" + head, close + b"}"
            elif name == b"v-for" and (loop := _FOR.fullmatch(value)) is not None:
                head, close = head + b"for (const " + _one_binding(loop[1]) + b" of " + loop[2] + b") {", close + b"}"
            elif name.startswith((b"@", b"v-on:")):
                rest.append(_handler(value))
            elif name.startswith((b":", b"v-bind", b"v-show", b"v-model", b"v-html", b"v-text", b"v-memo")):
                rest.append(b"(" + value + b");")
            else:
                rest.append(_blank(a[0]))
        out += [head, *rest, _blank(m[3][done:])]
        if m[3].rstrip().endswith(b"/") or m[2].lower() in _VOID:
            out.append(close)
        else:
            open_tags.append((m[2], close))
    out.append(words(source[at:]))
    return b"".join(out) + b"".join(close for _, close in reversed(open_tags))


_EACH = re.compile(rb"#each\s+(.*?)\s+as\s+(\{.*?\}|\[.*?\]|[\w$]+)(.*)", re.S)
_SVELTE_ON = re.compile(rb"(?:\bon:?[\w|:]+)\s*=\s*[\"']?$")


def _svelte(source: bytes) -> bytes:
    """Everything in braces, with the block tags as the statements they stand for."""
    out: list[bytes] = []
    blocks: list[bytes] = []
    at = 0
    while (start := source.find(b"{", at)) != -1:
        end = _end(source, start)
        out.append(_blank(source[at:start]))
        if end == -1:
            out.append(b" ")
            at = start + 1
            continue
        code = source[start + 1:end - 1]
        at = end
        word = code.lstrip()
        if word.startswith(b"#"):
            kind = re.match(rb"#(\w*)", word)[1]
            blocks.append(kind)
            each = _EACH.fullmatch(code) if kind == b"each" else None
            if kind == b"if":
                out.append(b"if (" + code.replace(b"#if", b"", 1) + b") {")
            elif each is not None:
                out.append(b"for (const " + each[2] + b" of " + each[1] + b") {" + _blank(each[3]))
            else:                                 # await, key, snippet
                body = re.split(rb"\s+then\b|\s+catch\b", code.replace(b"#" + kind, b"", 1))[0]
                out.append(b"{" + (b"" if kind == b"snippet" else b"(" + body + b");") + b"\n" * (code.count(b"\n") - body.count(b"\n")))
        elif word.startswith(b":"):
            other = re.match(rb"\s*:else\s+if\b(.*)", code, re.S)
            if other is not None:
                out.append(b"} else if (" + other[1] + b") {")
            else:                                 # the `else` of an `each`, and the parts of an `await`, are plain blocks
                out.append((b"} else {" if blocks and blocks[-1] == b"if" else b"} {") + _blank(code))
        elif word.startswith(b"/") and word[1:2] not in (b"/", b"*"):
            if blocks:
                blocks.pop()
                out.append(b"}")
        elif word.startswith(b"@"):
            tag = re.match(rb"\s*@(\w+)", code)
            body = code[tag.end():] if tag is not None else b""
            out.append(b"const " + body + b";" if tag is not None and tag[1] == b"const" else b"(" + body + b");" if body.strip() and tag[1] != b"debug" else _blank(code))
        elif not word:
            out.append(_blank(code))
        elif _SVELTE_ON.search(source, max(0, start - 60), start) is not None:
            out.append(_handler(code))
        else:
            out.append(b"(" + code.replace(b"...", b"", 1) + b");" if word.startswith(b"...") else b"(" + code + b");")
    return b"".join(out) + _blank(source[at:]) + b"}" * len(blocks)


def _scripts(source: bytes) -> tuple[list[tuple[int, int]], set[bytes], bytes]:
    """(where each script's code is, the languages named, the source without scripts, styles and comments)."""
    spans, langs, rest = [], set(), bytearray(source)
    for m in _SCRIPT.finditer(source):
        rest[m.start():m.end()] = _blank(m[0])
        if m[2] is None:
            continue
        kind = _TYPE.search(m[1])
        if kind is not None and not re.search(rb"module|javascript|ecmascript|babel|typescript", kind[1], re.I):
            continue
        lang = _LANG.search(m[1])
        langs.add(lang[1].lower() if lang is not None else b"js")
        spans.append(m.span(2))
    return spans, langs, bytes(rest)


def _component(source: bytes, svelte: bool) -> tuple[bytes, str]:
    spans, langs, markup = _scripts(source)
    if not svelte:                                # only the template is markup; other blocks hold docs or translations
        template = re.search(rb"<template\b[^>]*>(.*)</template\s*>", markup, re.S | re.I)
        plain = template is not None and re.search(rb"\blang\s*=\s*[\"']?pug", markup[template.start():template.start(1)]) is None
        markup = _blank(markup[:template.start(1)]) + markup[template.start(1):template.end(1)] + _blank(markup[template.end(1):]) if plain else _blank(markup)
    read = _svelte if svelte else _vue
    out, at = [], 0
    for start, end in spans:                      # a script stands between two pieces of markup
        out += [markup[at:start], source[start:end]]
        at = end
    pieces = [*out, markup[at:]]
    pieces[::2] = [read(p) for p in pieces[::2]]
    language = "tsx" if langs & {b"tsx", b"jsx"} else "typescript" if langs & {b"ts", b"typescript"} else "javascript"
    return b"".join(pieces), language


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
        return (*_component(source, low.endswith(".svelte")), None)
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
    ".erb": re.compile(rb"<%.*?%>", re.S), ".jsp": re.compile(rb"<%.*?%>", re.S), ".php": re.compile(rb"<\?.*?(?:\?>|\Z)", re.S),
    ".blade.php": re.compile(rb"\{\{.*?\}\}|\{!!.*?!!\}|<\?.*?(?:\?>|\Z)|@php\b.*?@endphp|(?<![\w@])@[a-zA-Z]+(?P<args>\s*\()?", re.S),
    ".cshtml": re.compile(rb"@\*.*?\*@|(?<![\w@])@(?=[A-Za-z_({])", re.S), ".razor": re.compile(rb"@\*.*?\*@|(?<![\w@])@(?=[A-Za-z_({])", re.S),
}


def page_scripts(path: str, source: bytes) -> bytes | None:
    """The JavaScript in the `<script>` blocks of a server-side template, or None. What the server fills in becomes `_`."""
    low = path.lower()
    kind = next((k for k in (".blade.php", ".erb", ".jsp", ".cshtml", ".razor") if low.endswith(k)), ".php" if low.endswith((".php", ".phtml")) else None)
    if kind is None or b"<script" not in source.lower():
        return None
    out, at = [], 0
    while (m := _HOLES[kind].search(source, at)) is not None:
        out.append(source[at:m.start()])
        end, value = m.end(), b"_"
        if kind == ".blade.php" and m[0].startswith(b"@"):
            close = _end(source, end - 1) if m["args"] else -1
            end = close if close != -1 else m.end()
            value = b"_" if m[0].rstrip(b"( \t") in (b"@json", b"@js") else b""
        elif m[0] == b"@":
            code, end = _razor_code(source, end, b"_")
            value = b"" if code[:1] in (b"{", b"c", b"i", b"f") and code.rstrip().endswith(b"}") else b"_"
        elif re.match(rb"<%(?![=\-])|<\?(?!=)|@php|@\*", m[0]):
            value = b""                           # a statement or a comment fills in nothing
        out += [value, _blank(source[m.start():max(end, m.end())])[len(value):]]
        at = max(end, m.end())
    page = b"".join((*out, source[at:]))
    spans, _, _ = _scripts(page)
    code = bytearray(_blank(page))
    for start, end in spans:
        code[start:end] = page[start:end]
    return bytes(code) if code.strip() else None


_LINE_FIELDS = frozenset({"line", "start_line", "end_line"})


def on_real_lines(facts, lines: list[int] | None):
    """The same facts with each line number moved from the code to the notebook it came from."""
    if lines is None:
        return facts
    if isinstance(facts, tuple):
        return tuple(on_real_lines(x, lines) for x in facts)
    if not is_dataclass(facts):
        return facts
    return replace(facts, **{
        f.name: lines[min(max(value, 1), len(lines)) - 1] if f.name in _LINE_FIELDS and isinstance(value, int) else on_real_lines(value, lines)
        for f in fields(facts) if isinstance(value := getattr(facts, f.name), tuple) or f.name in _LINE_FIELDS})
