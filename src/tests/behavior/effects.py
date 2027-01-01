"""The effect matrix: what each sample file really does, written beside the line that does it.

A line ending in `effect: <operation> <target>` is a real use that must be found; one ending in `not an effect` looks like a use
and must not be reported. The kind is the first word of the file name, so `python/event_sqs.py` holds events."""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from tests.behavior.constructs import LANGUAGES

DIR = Path(__file__).parents[1] / "fixtures" / "behavior" / "testdata" / "effects"        # Go tools, and so CodeQL, skip `testdata`
KINDS = (
    "db", "transaction", "cache", "http", "rpc", "event", "file", "process", "service", "access_check", "input_rule", "response",
    "error", "crypto", "telemetry", "flag", "concurrency", "exit", "shared_state",
)

# Pairs with no sample, because the language has no common library or built-in for them.
ABSENT_KINDS: dict[tuple[str, str], str] = {
    ("c", "rpc"): "no widely used client library",
    ("c", "service"): "no widely used mail, payment or model client",
    ("c", "input_rule"): "no declarative validation",
    ("c", "flag"): "no widely used flag library",
    ("cpp", "service"): "no widely used mail, payment or model client",
    ("cpp", "input_rule"): "no declarative validation",
    ("cpp", "flag"): "no widely used flag library",
}

_NOTE = re.compile(r"(?:#|//)\s+(?:effect: (?P<operation>\S+)(?: (?P<target>.+))?|(?P<none>not an effect))$")


@dataclass(frozen=True)
class Row:
    language: str
    file: str          # relative to DIR
    line: int
    kind: str
    operation: str     # "" for a lookalike
    target: str

    @property
    def expected(self) -> bool:
        return bool(self.operation)


def kind_of(path: Path) -> str:
    return next(k for k in KINDS if path.stem == k or path.stem.startswith(k + "_"))


@lru_cache(maxsize=1)
def rows() -> tuple[Row, ...]:
    out: list[Row] = []
    for path in sorted(DIR.rglob("*.*")):
        rel = path.relative_to(DIR)
        for number, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            m = _NOTE.search(text)
            if m:
                out.append(Row(rel.parts[0], rel.as_posix(), number, kind_of(path), m.group("operation") or "", m.group("target") or ""))
    return tuple(out)


def missing_pairs() -> list[tuple[str, str]]:
    have = {(r.language, r.kind) for r in rows() if r.expected}
    return [(lang, kind) for lang in LANGUAGES for kind in KINDS if ((lang, kind) in have) == ((lang, kind) in ABSENT_KINDS)]
