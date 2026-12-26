"""Constant folding for facts: named HTTP statuses, module and class constants, and settings defaults.

This reads source lines, not a full parse: it records `NAME = literal` forms at module level, in class bodies and as
`static final` / `const` / `val` members, then folds an expression to a literal when every part is known. The fold
gives up (returns None) on anything computed at runtime, and follows constant-to-constant references at most 4 deep."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from .model import FileFacts, FunctionFacts
from .redact import redact_value

MAX_DEPTH = 4

_PHRASES = {
    "continue": 100, "switchingprotocols": 101, "ok": 200, "created": 201, "accepted": 202, "nocontent": 204,
    "resetcontent": 205, "partialcontent": 206, "movedpermanently": 301, "found": 302, "seeother": 303,
    "notmodified": 304, "temporaryredirect": 307, "permanentredirect": 308, "badrequest": 400, "unauthorized": 401,
    "paymentrequired": 402, "forbidden": 403, "notfound": 404, "methodnotallowed": 405, "notacceptable": 406,
    "requesttimeout": 408, "conflict": 409, "gone": 410, "preconditionfailed": 412, "payloadtoolarge": 413,
    "unsupportedmediatype": 415, "imateapot": 418, "unprocessableentity": 422, "unprocessablecontent": 422,
    "toomanyrequests": 429, "internalservererror": 500, "notimplemented": 501, "badgateway": 502,
    "serviceunavailable": 503, "gatewaytimeout": 504,
}
_STATUS_HOLDERS = {"httpstatus", "httpstatuscode", "httpstatuscodes", "statuscodes", "status", "http", "statuscode", "codes", "response", "httpresponse"}

_ASSIGN = re.compile(
    r"^(?P<indent>[ \t]*)(?P<pre>(?:[\w$\x3c\x3e\[\],.?*&:@]+\s+)*?)[*&]*(?P<name>[A-Za-z_$][\w$]*)\s*(?::\s*[^=]+?)?\s*=(?!=)\s*(?P<val>.+?)\s*;?\s*$"
)
_DEFINE = re.compile(r"^\s*#\s*define\s+([A-Za-z_]\w*)\s+(.+?)\s*$")
_CLASS = re.compile(r"^\s*(?:[\w@()\"',.\s]*?\s)?(?:class|interface|object|struct|enum|trait|impl|module)\s+([A-Za-z_]\w*)")
_DEF = re.compile(r"^\s*(?:async\s+)?(?:def|fun|func|function)\s")
_CONSTISH = re.compile(r"\b(?:static|final|const|val|readonly|let)\b")
_IDENT = re.compile(r"[A-Za-z_$][\w$]*(?:(?:\.|::)[A-Za-z_$][\w$]*)*")
_STR = re.compile(r"""^(?:[rbuRBU]{0,2})(?P<q>["'`])(?P<body>.*)(?P=q)$""")


@dataclass
class ConstantTable:
    by_file: dict[str, dict[str, str]] = field(default_factory=dict)             # file -> bare name -> raw value
    by_class: dict[str, dict[str, tuple[str, str]]] = field(default_factory=dict)  # class -> name -> (file, raw)
    names: dict[str, list[tuple[str, str]]] = field(default_factory=dict)        # bare name -> [(file, raw)] across the repo
    lines: dict[tuple[str, str], int] = field(default_factory=dict)              # (file, bare module-level name) -> 1-based line


def build_constant_table(repo: Path, files: list[FileFacts], sources: dict[str, bytes] | None = None) -> ConstantTable:
    from aletheore.call_edges.model import source_files

    from .spec import _REGISTRY, spec_for

    spec_for("x.py")
    table = ConstantTable()
    wanted = {f.file for f in files} or None
    for path in source_files(repo, set(_REGISTRY)):
        rel = path.relative_to(repo).as_posix()
        if wanted is not None and rel not in wanted:
            continue
        try:
            text = sources[rel].decode("utf-8", errors="replace") if sources and rel in sources else path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if len(text) > 1_000_000:
            continue
        _scan(rel, text, table)
    return table


def _scan(rel: str, text: str, table: ConstantTable) -> None:
    classes: list[tuple[int, str]] = []
    in_def: int | None = None
    pythonic = rel.endswith((".py", ".pyi", ".rb"))
    for number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.rstrip()
        if not line.strip() or line.lstrip().startswith(("//", "#!", "*", "/*")):
            continue
        d = _DEFINE.match(line)
        if d:
            _add(table, rel, None, d.group(1), d.group(2), number)
            continue
        indent = len(line) - len(line.lstrip())
        if line.lstrip().startswith("#") and pythonic:
            continue
        while classes and indent <= classes[-1][0] and not _CLASS.match(line):
            classes.pop()
        if in_def is not None and indent <= in_def and pythonic:
            in_def = None
        if pythonic and _DEF.match(line):
            in_def = indent
        c = _CLASS.match(line)
        if c:
            classes.append((indent, c.group(1)))
            continue
        if in_def is not None and pythonic:
            continue
        m = _ASSIGN.match(line)
        if m is None or m.group("name") in ("return", "else", "self", "this"):
            continue
        pre = m.group("pre")
        if indent == 0:
            _add(table, rel, None, m.group("name"), m.group("val"), number)
        elif classes and (pythonic or _CONSTISH.search(pre)):
            _add(table, rel, classes[-1][1], m.group("name"), m.group("val"))


def _add(table: ConstantTable, rel: str, cls: str | None, name: str, raw: str, line: int = 0) -> None:
    # Redacted here because a folded constant is put into other facts without its name.
    raw = redact_value(name, raw.strip().rstrip(";").strip())
    if cls is None:
        if name not in table.by_file.get(rel, {}):
            table.lines[(rel, name)] = line
        table.by_file.setdefault(rel, {}).setdefault(name, raw)
    else:
        table.by_class.setdefault(cls, {}).setdefault(name, (rel, raw))
    table.names.setdefault(name, []).append((rel, raw))


def _split_plus(expr: str) -> list[str] | None:
    parts, depth, quote, cur = [], 0, "", ""
    for ch in expr:
        if quote:
            cur += ch
            if ch == quote:
                quote = ""
        elif ch in "\"'`":
            quote, cur = ch, cur + ch
        elif ch in "([{":
            depth, cur = depth + 1, cur + ch
        elif ch in ")]}":
            depth, cur = depth - 1, cur + ch
        elif ch == "+" and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return parts if len(parts) > 1 else None


def _literal(expr: str) -> str | None:
    s = expr.strip()
    m = _STR.match(s)
    if m:
        body, quote = m.group("body"), m.group("q")
        if quote in body or (quote == "`" and "${" in body):
            return None            # `"a" + "b"` is two strings, a template with `${}` is computed
        return body
    if re.fullmatch(r"-?\d+", s):
        return s
    if s in ("true", "false", "True", "False"):
        return s.lower()
    return None


def _http_status(expr: str) -> str | None:
    parts = re.split(r"\.|::", expr.strip())
    if len(parts) == 1:
        bare = re.fullmatch(r"HTTP_([1-5]\d\d)_\w+", parts[0])       # `from starlette.status import HTTP_404_NOT_FOUND`
        return bare.group(1) if bare else None
    if parts[-2].lower() not in _STATUS_HOLDERS:
        return None
    attr = parts[-1]
    num = re.search(r"(?<!\d)([1-5]\d\d)(?!\d)", attr)
    if num:
        return num.group(1)
    norm = re.sub(r"[^a-z]", "", attr.lower())
    for prefix in ("status", "http"):
        if norm.startswith(prefix) and norm[len(prefix):] in _PHRASES:
            norm = norm[len(prefix):]
    code = _PHRASES.get(norm)
    return str(code) if code else None


def fold(expr: str, file: str, table: ConstantTable, _depth: int = 0) -> str | None:
    """The literal value of `expr` as seen from `file`, or None when it is not a compile-time constant."""
    if _depth > MAX_DEPTH or not expr:
        return None
    s = expr.strip()
    lit = _literal(s)
    if lit is not None:
        return lit
    status = _http_status(s)
    if status is not None:
        return status
    pieces = _split_plus(s)
    if pieces is not None:
        folded = [fold(p, file, table, _depth + 1) for p in pieces]
        return None if any(f is None for f in folded) else "".join(folded)
    if not _IDENT.fullmatch(s):
        return None
    found = _lookup(s, file, table)
    if found is None:
        return None
    where, raw = found
    return fold(raw, where, table, _depth + 1)


def _lookup(name: str, file: str, table: ConstantTable) -> tuple[str, str] | None:
    parts = re.split(r"\.|::", name)
    if len(parts) >= 2:
        head, attr = parts[-2], parts[-1]
        hit = table.by_class.get(head, {}).get(attr)
        if hit is not None:
            return hit
        modules = [(f, vals[attr]) for f, vals in table.by_file.items() if attr in vals and Path(f).stem == head]
        if len(modules) == 1:        # `strings.USERNAME_TAKEN`: a module-level constant in strings.py
            return modules[0]
        cands = [v for cls, members in table.by_class.items() if head.lower() in cls.lower() for a, v in members.items() if a == attr]
        return cands[0] if len(cands) == 1 else None
    own = table.by_file.get(file, {}).get(name)
    if own is not None:
        return file, own
    defs = table.names.get(name, [])
    return defs[0] if len(defs) == 1 else None


def apply_to_facts(files: list[FileFacts], table: ConstantTable) -> list[FileFacts]:
    """Replace named status constants in returns and raises with their numeric codes where they fold."""
    def code(status: str | None, file: str) -> str | None:
        if not status or status.isdigit():
            return status
        return fold(status, file, table) or status

    def message(msg: str | None, file: str) -> str | None:
        if not msg or not _IDENT.fullmatch(msg):
            return msg
        return fold(msg, file, table) or msg

    out: list[FileFacts] = []
    for f in files:
        fns: list[FunctionFacts] = []
        for fn in f.functions:
            fns.append(replace(
                fn,
                returns=tuple(replace(r, status=code(r.status, fn.file)) for r in fn.returns),
                raises=tuple(replace(r, status=code(r.status, fn.file), message=message(r.message, fn.file)) for r in fn.raises),
            ))
        out.append(replace(f, functions=tuple(fns)))
    return out


def attach_constant_cards(files: list[FileFacts], table: ConstantTable, min_constants: int = 1, cap: int = 40) -> list[FileFacts]:
    """Add a `constants` type to each file that holds module-level literal constants (error strings, settings, limits), so
    a question about them finds the values. Only literals count: `app = FastAPI()` is not a constant."""
    from .model import FieldFacts, TypeFacts

    out: list[FileFacts] = []
    for f in files:
        # A quoted value stays a string ("123" and "true" are text, not a number or a flag), so its quotes are kept.
        consts = [(n, lit, table.lines.get((f.file, n), 0), bool(_STR.match(raw.strip())))
                  for n, raw in table.by_file.get(f.file, {}).items() if (lit := _literal(raw)) is not None]
        if len(consts) >= min_constants and not any(t.kind == "constants" for t in f.types):
            consts.sort(key=lambda c: c[2])
            fields = tuple(FieldFacts(n, "", (), repr(v) if is_text else v, ln) for n, v, ln, is_text in consts[:cap])
            card = TypeFacts(f.file, Path(f.file).name, "constants", consts[0][2], fields, end_line=consts[-1][2], truncated=max(0, len(consts) - cap))
            f = replace(f, types=(*f.types, card))
        out.append(f)
    return out
