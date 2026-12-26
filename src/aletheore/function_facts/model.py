"""Fact records. All frozen, so a stored fact and a freshly extracted one compare equal."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, fields
from typing import Iterable

FLAGS = frozenset({"truncated", "partial_parse", "unresolved_calls", "dynamic"})


SCRIPT = "<script>"        # and that of the loose code in a page's `<script>` blocks
MODULE = "<module>"        # the qualified name of a file's code outside every function, as the call graph names it


@dataclass(frozen=True)
class Context:
    kind: str          # "if" | "else" | "case" | "loop" | "transaction" | "lock" | "cleanup" | "try" | "catch" | "spawn"
    text: str = ""
    sha: str = ""      # hash of the whole (redacted) text without its formatting: see `compared`


@dataclass(frozen=True)
class Call:
    line: int
    callee_text: str
    args_text: str
    resolved_file: str | None = None
    resolved_name: str | None = None
    confidence: str = "unresolved"  # "resolved" | "inferred" | "unresolved" | "external"
    col: int = 0                    # 0-based column of the callee name, to match call-edge rows
    when: str = ""                  # the nearest enclosing branch the call sits in: `if x != null`, `else of if x != null`
    sha: str = ""                   # as on Context, over the callee and the arguments. A call that the callee is reached through has its own
    context: tuple[Context, ...] = ()   # everything around the call, outermost first
    mode: str = ""                  # "awaited" | "spawned" | "deferred" | "detached" (async, and nobody waits for it)
    made_by: str = ""               # the callee whose result is called, when the call is through a name that holds it: `h = make(); h()`


@dataclass(frozen=True)
class Guard:
    line: int
    condition: str
    action: str
    action_line: int
    sha: str = ""                   # as on Context, over the condition and the action


@dataclass(frozen=True)
class Ret:
    line: int
    text: str
    status: str | None = None
    sha: str = ""                   # as on Context


@dataclass(frozen=True)
class Raise:
    line: int
    exc_type: str
    message: str | None = None
    status: str | None = None
    sha: str = ""                   # as on Context, over the whole statement


@dataclass(frozen=True)
class FieldAccess:
    line: int
    target: str
    mode: str  # "read" | "write" for a field of `self`; "key_read" (`d["k"]`) | "delete" in `accesses`
    sha: str = ""      # as on Context


@dataclass(frozen=True)
class Setting:
    """Something the code sets: `client.timeout = 30`, `Client(timeout=30)`, `{timeout: 30}` or a plain local value."""
    line: int
    target: str        # what it is set on: "client", or the call or type an option goes to; "" for a local
    key: str           # "timeout"; dotted for nested options: "retry.max"
    value: str         # as written; "+= n" and "++" for an update
    form: str          # "assign" | "option" | "local"
    sha: str = ""      # as on Context, over what is set and the value


@dataclass(frozen=True)
class Condition:
    line: int
    text: str
    normal: str        # the same with its formatting removed
    form: str          # "if" | "ternary" | "loop" | "switch" (what is matched on) | "case"
    exits: bool        # the branch leaves the function or the loop
    sha: str = ""      # as on Context


@dataclass(frozen=True)
class ErrorFact:
    line: int
    type: str          # as written; "" when the code does not name one
    how: str           # "raised" | "returned" | "swallowed" | "translated" | "rethrown" | "retried" | "handled"
    to: str = ""       # for "translated": the error it becomes
    sha: str = ""      # as on Context, over the type and what it becomes


@dataclass(frozen=True)
class FunctionFacts:
    file: str
    qualified_name: str
    start_line: int
    end_line: int
    signature: str
    decorators: tuple[str, ...] = ()
    docstring: str | None = None
    calls: tuple[Call, ...] = ()
    guards: tuple[Guard, ...] = ()
    returns: tuple[Ret, ...] = ()
    raises: tuple[Raise, ...] = ()
    fields: tuple[FieldAccess, ...] = ()
    flags: tuple[str, ...] = ()
    omitted: tuple[tuple[str, int], ...] = ()   # (kind, how many were dropped by the per-function caps)
    settings: tuple[Setting, ...] = ()
    conditions: tuple[Condition, ...] = ()
    accesses: tuple[FieldAccess, ...] = ()
    errors: tuple[ErrorFact, ...] = ()
    is_async: bool = False
    signature_sha: str = ""                     # as on Context
    decorators_sha: str = ""


@dataclass(frozen=True)
class FieldFacts:
    name: str
    type_text: str = ""
    constraints: tuple[str, ...] = ()     # annotations, attributes, struct tags, `Field(...)` and modifiers such as `static final`
    default: str | None = None
    line: int = 0


@dataclass(frozen=True)
class TypeFacts:
    file: str
    name: str
    kind: str                              # class, interface, struct, enum, record, type
    start_line: int
    fields: tuple[FieldFacts, ...] = ()
    bases: tuple[str, ...] = ()
    relations: tuple[str, ...] = ()        # `author: User (ManyToOne)`: fields that point at another type
    annotations: tuple[str, ...] = ()      # on the type itself: `@Entity`, `#[derive(...)]`, `@dataclass`
    end_line: int = 0
    truncated: int = 0                     # fields dropped by the per-type cap


@dataclass(frozen=True)
class TestFact:
    __test__ = False                       # not a pytest class
    test_file: str
    test_name: str
    line: int
    target_file: str | None
    target_name: str | None
    route: str | None                      # `PUT /api/user` when the test calls a route by its literal path
    expectation: str                       # the test's name in words, then the statuses and exceptions it asserts


@dataclass(frozen=True)
class FileFacts:
    file: str
    language: str
    functions: tuple[FunctionFacts, ...]
    partial: bool = False
    types: tuple[TypeFacts, ...] = ()
    tests: tuple[TestFact, ...] = ()
    skipped: str = ""          # why the file was not read: "" | "too_large" | "minified" | "unreadable" | "failed"


def gaps(fn: FunctionFacts) -> tuple[str, ...]:
    """Why these facts may not be all the function does. Empty means they are complete."""
    return tuple(sorted(set(fn.flags) & FLAGS))


_MOST_PAIRS = 250_000    # above this, functions that share a name and have changed are matched in order
_REPEAT = re.compile(r"#\d+")      # the second `<anonymous>` of a function is `<anonymous>#2`
_AS_WRITTEN = frozenset(("made_by", "line", "col", "action_line", "text", "normal", "callee_text", "args_text", "when", "condition", "action", "exc_type", "message", "target", "key", "value", "type", "to"))


def compared(fn: FunctionFacts) -> dict[str, tuple]:
    """What two versions of a function are compared by: for each kind of fact, everything but its line and its text as written. Text
    is cut and keeps its formatting; its hash covers all of it and does not, so a formatter changes nothing here."""
    def of(fact) -> tuple:
        names = [f.name for f in fields(fact) if f.name not in _AS_WRITTEN]
        return tuple(tuple(map(of, getattr(fact, n))) if n == "context" else getattr(fact, n) for n in names)

    kinds = ("calls", "guards", "returns", "raises", "fields", "settings", "conditions", "accesses", "errors")
    return {"signature": (fn.signature_sha, fn.is_async), "decorators": (fn.decorators_sha,), "flags": fn.flags, "omitted": fn.omitted,
            **{kind: tuple(of(x) for x in getattr(fn, kind)) for kind in kinds}}


def paired(old: Iterable[FunctionFacts], new: Iterable[FunctionFacts]) -> list[tuple[FunctionFacts | None, FunctionFacts | None]]:
    """The functions of two versions of a file, matched by name. Overloads and callbacks passed to the same call share a name: those are
    matched by what they do: exactly, then by signature and by how much they have in common, then in order. A function in one version only has None beside it."""
    def name(fn: FunctionFacts) -> str:
        return _REPEAT.sub("", fn.qualified_name)

    waiting: dict[str, list[FunctionFacts]] = {}
    for fn in new:
        waiting.setdefault(name(fn), []).append(fn)
    olds: dict[str, list[tuple[int, FunctionFacts]]] = {}
    match: dict[int, FunctionFacts] = {}
    everything = list(old)
    for i, fn in enumerate(everything):
        olds.setdefault(name(fn), []).append((i, fn))
    for shared, ones in olds.items():
        twos = waiting.get(shared, [])
        if len(ones) == len(twos) == 1:
            match[ones[0][0]] = twos.pop()
            continue
        found = _matched([_parts(fn) for _, fn in ones], [_parts(fn) for fn in twos]) if twos else {}
        match.update((ones[a][0], twos[b]) for a, b in found.items())
        taken = set(found.values())
        waiting[shared] = [fn for b, fn in enumerate(twos) if b not in taken]
    return [(fn, match.get(i)) for i, fn in enumerate(everything)] + [(None, fn) for left in waiting.values() for fn in left]


def _parts(fn: FunctionFacts) -> tuple[dict, str, frozenset]:
    facts = compared(fn)
    return facts, fn.signature_sha, frozenset((kind, fact) for kind, many in facts.items() if kind not in ("signature", "decorators", "flags", "omitted") for fact in many)


def _matched(ones: list, twos: list) -> dict[int, int]:
    """Which of `twos` each of `ones` is: the same facts first, then the same signature, then the most facts in common, then order."""
    out: dict[int, int] = {}
    same: dict[str, list[int]] = {}
    for b, (facts, _, _) in enumerate(twos):
        same.setdefault(repr(facts), []).append(b)
    for a, (facts, _, _) in enumerate(ones):
        if left := same.get(repr(facts)):
            out[a] = left.pop(0)
    taken = set(out.values())
    rest_a, rest_b = [a for a in range(len(ones)) if a not in out], [b for b in range(len(twos)) if b not in taken]
    if len(rest_a) * len(rest_b) > _MOST_PAIRS:
        return out | dict(zip(rest_a, rest_b))
    ranked = sorted((ones[a][1] != twos[b][1], -len(ones[a][2] & twos[b][2]), abs(i - j), a, b) for i, a in enumerate(rest_a) for j, b in enumerate(rest_b))
    for *_, a, b in ranked:
        if a not in out and b not in taken:
            out[a] = b
            taken.add(b)
    return out


def file_to_dict(f: FileFacts) -> dict:
    return asdict(f)


def file_from_dict(d: dict) -> FileFacts:
    fns = []
    for fd in d["functions"]:
        fns.append(FunctionFacts(
            file=fd["file"], qualified_name=fd["qualified_name"], start_line=fd["start_line"], end_line=fd["end_line"],
            signature=fd["signature"], decorators=tuple(fd["decorators"]), docstring=fd["docstring"],
            calls=tuple(Call(**{**c, "context": tuple(Context(**x) for x in c.get("context", ()))}) for c in fd["calls"]), guards=tuple(Guard(**g) for g in fd["guards"]),
            returns=tuple(Ret(**r) for r in fd["returns"]), raises=tuple(Raise(**r) for r in fd["raises"]),
            fields=tuple(FieldAccess(**a) for a in fd["fields"]), flags=tuple(fd["flags"]), omitted=tuple((k, n) for k, n in fd.get("omitted", ())),
            settings=tuple(Setting(**s) for s in fd.get("settings", ())),
            conditions=tuple(Condition(**c) for c in fd.get("conditions", ())), accesses=tuple(FieldAccess(**a) for a in fd.get("accesses", ())),
            errors=tuple(ErrorFact(**e) for e in fd.get("errors", ())), is_async=bool(fd.get("is_async", False)),
            signature_sha=fd.get("signature_sha", ""), decorators_sha=fd.get("decorators_sha", ""),
        ))
    types = tuple(
        TypeFacts(
            file=t["file"], name=t["name"], kind=t["kind"], start_line=t["start_line"],
            fields=tuple(FieldFacts(name=f["name"], type_text=f["type_text"], constraints=tuple(f["constraints"]), default=f["default"], line=f["line"]) for f in t["fields"]),
            bases=tuple(t["bases"]), relations=tuple(t["relations"]), annotations=tuple(t["annotations"]), end_line=t["end_line"], truncated=t["truncated"],
        )
        for t in d.get("types", ())
    )
    tests = tuple(TestFact(**t) for t in d.get("tests", ()))
    return FileFacts(d["file"], d["language"], tuple(fns), bool(d["partial"]), types, tests, d.get("skipped", ""))
