"""Route templates and concrete paths, compared across frameworks.

Flask `<int:id>`, Express `:id`, Spring/ASP.NET/OpenAPI `{id}` / `{id:int}`, Gin `*name`, ASP.NET `{**name}`,
Django `<path:name>` and `re_path` groups all reduce to the same segment shapes, so a span's `http.route` can
be compared with the scanner's endpoint path and a concrete `/users/7` can be tested against either.

Segment kinds: ("lit", text) fixed text, compared case-insensitively (ASP.NET routes are); ("param", type) any one
segment (type "int" when declared integer-only); ("rest",) the remainder of the path, including nothing; ("pat", regex) literal text around parameters,
like `file-{id}.txt`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

Segment = tuple

_DJANGO_GROUP = re.compile(r"\(\?P<\w+>(?:[^()]|\([^()]*\))*\)")
_REST_CONVERTERS = {"path"}


def _unwrap(seg: str) -> str:
    return seg[1:-1] if len(seg) > 1 and seg[0] == "(" and seg[-1] == ")" else seg


_INT_TYPES = {"int", "long", "integer", "number", "digit", "digits"}


def _param_type(seg: str) -> str:
    """"int" for a parameter declared integer-only (`<int:id>`, `{id:int}`), else "" (any one segment)."""
    inner = seg[1:-1]
    parts = inner.replace("?", "").split(":")
    declared = parts[0] if seg[0] == "<" and len(parts) > 1 else parts[-1] if seg[0] == "{" and len(parts) > 1 else ""
    return "int" if declared.split("(")[0].lower() in _INT_TYPES else ""


_REST_BODIES = (".*", ".+", "[^]*", "[\\s\\S]*", "[\\s\\S]+")
_INT_BODIES = ("\\d+", "[0-9]+", "\\d*")
_NAMED_REGEX = re.compile(r"\{\w+:([^{}]*[\\\[\]()*+?.^$|][^{}]*)\}")  # aiohttp/Echo-style `{id:\d+}`, `{name:.*}`


_HONO_PARAM = re.compile(r":\w+\{(.+)\}\??")  # Hono `:id{[0-9]+}`, `:path{.+}`


_MAX_SEGMENT = 200  # a route segment longer than this is not a route: it is matched as any one segment
_MAX_PARAMS_IN_SEGMENT = 6  # `[^/]+` repeated many times in one pattern backtracks exponentially


def _segment(seg: str) -> Segment:
    seg = _unwrap(seg)
    if len(seg) > _MAX_SEGMENT:
        return ("param", "")
    hono = _HONO_PARAM.fullmatch(seg)
    if hono:
        body = hono.group(1)
        return ("rest",) if body in _REST_BODIES else ("param", "int" if body in _INT_BODIES else "")
    named = _NAMED_REGEX.fullmatch(seg)
    if named:
        body = named.group(1)
        return ("rest",) if body in _REST_BODIES else ("param", "int" if body in _INT_BODIES else "")
    inline = re.fullmatch(r":\w+\((.*)\)[?*+]?", seg)  # path-to-regexp: :name(.*) or :id(\d+)
    if inline:
        body = inline.group(1)
        if body in (".*", ".+", "[^]*", "[\\s\\S]*", "[\\s\\S]+"):
            return ("rest",)
        return ("param", "int" if body in ("\\d+", "[0-9]+", "\\d*") else "")
    if seg in ("*", "**", "(.*)", ".*", "{*}", "{**}"):
        return ("rest",)
    # catch-alls: {*name} {**name} {name...} *name <path:name> [...name] [[...name]] :name*
    if re.fullmatch(r"\{\*{1,2}[^}]*\}|\{[^}]*\.\.\.\}|\{\.\.\.\w+\??\}|\*\w+|<path:\w+>|\[\[?\.\.\.\w+\]?\]|:\w+\*|\{[^{}:]+:path\}", seg):
        return ("rest",)
    if re.fullmatch(r"\{[^{}]*\}|<[^<>]*>|:\w+\??|\[\w+\]|\$\w+", seg):
        return ("param", _param_type(seg))
    if re.search(r"\{[^{}]*\}|<[^<>]*>|:\w+", seg):
        matches = list(re.finditer(r"\{[^{}]*\}|<[^<>]*>|:\w+", seg))
        if len(matches) > _MAX_PARAMS_IN_SEGMENT:
            return ("param", "")
        pieces, last = [], 0
        for m in matches:
            if m.start() == last and pieces:  # two parameters back to back: one is enough, and the pair would backtrack
                last = m.end()
                continue
            pieces.append(re.escape(seg[last : m.start()]))
            pieces.append("[^/]+")
            last = m.end()
        pieces.append(re.escape(seg[last:]))
        return ("pat", "".join(pieces))
    return ("lit", seg.lower())


@dataclass(frozen=True)
class Shape:
    segments: tuple[Segment, ...]

    @property
    def key(self) -> tuple:
        """Identity across framework syntaxes: parameter names and declared types are ignored."""
        return tuple(("param",) if s[0] == "param" else s for s in self.segments)

    @property
    def literal_count(self) -> int:
        return sum(1 for s in self.segments if s[0] in ("lit", "pat"))


def _split_template_parts(text: str) -> list[str]:
    """Split `text` on `/` outside regex character classes (`[...]`)."""
    parts: list[str] = []
    start = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "[":
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "]":
                    break
                j += 1
            if j < n and text[j] == "]":
                i = j + 1
                continue
        if ch == "/":
            if i > start:
                parts.append(text[start:i])
            start = i + 1
        i += 1
    if n > start:
        parts.append(text[start:])
    return parts


def parse_template(template: str, *, preserve_middle_rest: bool = False) -> Shape | None:
    """None when the text is not a route template this module understands (a non-string value)."""
    if not isinstance(template, str):
        return None
    text = _DJANGO_GROUP.sub("{}", template.strip())
    text = text.replace("(.:format)", "").replace("(.:ext)", "")
    if text.startswith("^"):
        text = text[1:]
    if text.endswith("$"):
        text = text[:-1]
    segments = []
    parts = _split_template_parts(text)
    for i, part in enumerate(parts):
        if not re.fullmatch(r":\w+\(.*\)[?*+]?", part) and not _NAMED_REGEX.fullmatch(part) and not _HONO_PARAM.fullmatch(part):  # these keep their own regex; others may be re_path remnants
            part = part.replace("[^/]+", "{}").replace("[^/]*", "{}").replace("\\d+", "{}")
        seg = _segment(part)
        if seg[0] == "rest" and i != len(parts) - 1 and not preserve_middle_rest:
            seg = ("param", "")
        segments.append(seg)
    return Shape(tuple(segments))


def path_segments(path: str) -> tuple[str, ...]:
    return tuple(p for p in (path or "").split("?", 1)[0].split("/") if p != "")


def matches(shape: Shape, path: tuple[str, ...], strict_rest: bool = False, strict_int: bool = False) -> bool:
    """Whether a concrete path fits the template. A trailing catch-all matches nothing at all in some frameworks
    (Gin `*name`, Spring `{*name}`, Express 4 `*`) and needs at least one segment in others (Express 5 and Koa 3
    `*name`); `strict_rest` takes the second reading, for callers that cannot know which one applies. Likewise `strict_int`: ASP.NET
    `{id:int}` accepts `-4`, Flask `<int:id>` and a regex `\\d+` do not, so a caller that cannot know accepts digits only."""
    segs = shape.segments
    for i, seg in enumerate(segs):
        kind = seg[0]
        if kind == "rest":
            return not strict_rest or len(path) > i
        if i >= len(path):
            return False
        value = path[i]
        if kind == "lit" and value.lower() != seg[1]:
            return False
        if kind == "param" and seg[1] == "int" and not re.fullmatch(r"\d+" if strict_int else r"-?\d+", value):
            return False
        if kind == "pat" and not re.fullmatch(seg[1], value, re.IGNORECASE):
            return False
    return len(path) == len(segs)


def specificity(shape: Shape) -> tuple[int, int]:
    """Higher is more specific: more fixed text first, then fewer catch-alls."""
    return (shape.literal_count, -sum(1 for s in shape.segments if s[0] == "rest"))
