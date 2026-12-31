"""A deterministic check of an answer against the index: cited files and lines exist, named functions exist, and status
codes claimed for a function are ones its facts hold. It judges only what the index can settle and says nothing about
whether the answer is right, so a clean result is not a proof. Sentences that say something is not shown, not checked or
unknown are never flagged."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from . import retrieve
from .model import FunctionFacts
from .spec import _REGISTRY, spec_for

_CITE = re.compile(r"(?<![\w/.-])((?:[\w.\-]+/)*[\w\-]+\.\w{1,5}):(\d+)(?:-(\d+))?")
_SYMBOL = re.compile(r"`([A-Za-z_][\w]*(?:(?:\.|::)[A-Za-z_][\w]*)*)\(\)`")
_BACKTICK_NAME = re.compile(r"`([A-Za-z_][\w]*(?:(?:\.|::)[A-Za-z_][\w]*)*)(?:\(\))?`")
_STATUS_WORDS = re.compile(r"\b(status|returns?|responds?|responses?|http|raises?|throws?|answers?)\b", re.I)
_CODE = re.compile(r"(?<![\w.:/-])([1-5]\d\d)(?![\w.:-])")
_HEDGE = re.compile(r"\b(not shown|not checked|not indexed|unknown|cannot tell|can't tell|could not (?:be )?(?:resolved|determined)|no facts)\b", re.I)


@dataclass(frozen=True)
class Violation:
    kind: str      # "missing_file" | "bad_line" | "unknown_symbol" | "unsupported_status"
    text: str
    detail: str


def _sentences(answer: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z`])|\n+", answer) if s.strip()]


def _statuses(fn: FunctionFacts) -> set[str]:
    return {x.status for x in (*fn.returns, *fn.raises) if x.status and x.status.isdigit()}


def _known_names(functions: list[FunctionFacts]) -> set[str]:
    names: set[str] = set()
    for fn in functions:
        parts = fn.qualified_name.split(".")
        names.update(p for p in parts if not p.startswith("<"))
        names.add(fn.qualified_name)
        for c in fn.calls:
            tail = re.search(r"[A-Za-z_$][\w$]*$", c.callee_text)
            if tail:
                names.add(tail.group().removeprefix("new "))
            names.add(c.callee_text.removeprefix("new "))
    return names


def _resolve_file(repo: Path, cited: str, indexed: set[str]) -> Path | None:
    direct = repo / cited
    if direct.is_file():
        return direct
    hits = [p for p in indexed if p.endswith("/" + cited) or p == cited]
    return repo / hits[0] if len(hits) == 1 else None


def check_answer(answer: str, repo: Path) -> list[Violation]:
    functions = retrieve.load_functions(repo)
    indexed = {fn.file for fn in functions}
    known = _known_names(functions)
    by_name: dict[str, list[FunctionFacts]] = {}
    for fn in functions:
        by_name.setdefault(fn.qualified_name, []).append(fn)
        by_name.setdefault(fn.qualified_name.split(".")[-1], []).append(fn)
    out: list[Violation] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, text: str, detail: str) -> None:
        if (kind, text) not in seen:
            seen.add((kind, text))
            out.append(Violation(kind, text, detail))

    for sentence in _sentences(answer):
        if _HEDGE.search(sentence):
            continue
        for m in _CITE.finditer(sentence):
            cited, start, end = m.group(1), int(m.group(2)), int(m.group(3) or m.group(2))
            suffix = cited[cited.rfind("."):].lower()
            if suffix not in _REGISTRY and spec_for(cited) is None:
                continue                      # `host.com:8080` and the like are not source citations
            path = _resolve_file(repo, cited, indexed)
            if path is None:
                add("missing_file", m.group(0), f"{cited} is not a file in the repository")
                continue
            try:
                data = path.read_bytes()
            except OSError:
                add("missing_file", m.group(0), f"{cited} could not be read")
                continue
            # A final newline ends the last line; it does not start another one.
            lines = data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)
            if start < 1 or end > lines or end < start:
                add("bad_line", m.group(0), f"{cited} has {lines} lines")
        if not functions:
            continue
        for m in _SYMBOL.finditer(sentence):
            name = m.group(1)
            if name not in known and re.split(r"\.|::", name)[-1] not in known:
                add("unknown_symbol", f"{name}()", "no function or call with this name in the index")
        seen_mentions: set[frozenset[tuple[str, str]]] = set()
        mentioned: list[list[FunctionFacts]] = []
        for n in _BACKTICK_NAME.findall(sentence):
            if (fns := by_name.get(n)):
                sig_key = frozenset((fn.file, fn.qualified_name) for fn in fns)
                if sig_key not in seen_mentions:
                    seen_mentions.add(sig_key)
                    mentioned.append(fns)
        if len(mentioned) == 1 and _STATUS_WORDS.search(sentence):
            fns = mentioned[0]
            held = set().union(*(_statuses(f) for f in fns))
            for f in fns:                       # one level of callees: a handler often answers through a helper
                for c in f.calls:
                    for g in by_name.get(c.resolved_name or "", []):
                        if not c.resolved_file or g.file == c.resolved_file:
                            held |= _statuses(g)
            if held:
                for code in _CODE.findall(sentence):
                    if code not in held:
                        add("unsupported_status", code, f"the facts for {fns[0].qualified_name} hold statuses {', '.join(sorted(held))}, not {code}")
    return out
