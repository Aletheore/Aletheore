"""Fact records. All frozen, so a stored fact and a freshly extracted one compare equal."""
from __future__ import annotations

from dataclasses import asdict, dataclass

FLAGS = frozenset({"truncated", "partial_parse", "unresolved_calls", "dynamic"})


@dataclass(frozen=True)
class Call:
    line: int
    callee_text: str
    args_text: str
    resolved_file: str | None = None
    resolved_name: str | None = None
    confidence: str = "unresolved"  # "resolved" | "inferred" | "unresolved" | "external"
    col: int = 0                    # 0-based column of the callee name, to match call-edge rows


@dataclass(frozen=True)
class Guard:
    line: int
    condition: str
    action: str
    action_line: int


@dataclass(frozen=True)
class Ret:
    line: int
    text: str
    status: str | None = None


@dataclass(frozen=True)
class Raise:
    line: int
    exc_type: str
    message: str | None = None
    status: str | None = None


@dataclass(frozen=True)
class FieldAccess:
    line: int
    target: str
    mode: str  # "read" | "write"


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


@dataclass(frozen=True)
class FileFacts:
    file: str
    language: str
    functions: tuple[FunctionFacts, ...]
    partial: bool = False


def file_to_dict(f: FileFacts) -> dict:
    return asdict(f)


def file_from_dict(d: dict) -> FileFacts:
    fns = []
    for fd in d["functions"]:
        fns.append(FunctionFacts(
            file=fd["file"], qualified_name=fd["qualified_name"], start_line=fd["start_line"], end_line=fd["end_line"],
            signature=fd["signature"], decorators=tuple(fd["decorators"]), docstring=fd["docstring"],
            calls=tuple(Call(**c) for c in fd["calls"]), guards=tuple(Guard(**g) for g in fd["guards"]),
            returns=tuple(Ret(**r) for r in fd["returns"]), raises=tuple(Raise(**r) for r in fd["raises"]),
            fields=tuple(FieldAccess(**a) for a in fd["fields"]), flags=tuple(fd["flags"]), omitted=tuple((k, n) for k, n in fd.get("omitted", ())),
        ))
    return FileFacts(d["file"], d["language"], tuple(fns), bool(d["partial"]))
