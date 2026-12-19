"""Question-kind routing and lexical ranking over stored function facts. No embeddings, no model."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

from . import store
from .model import FunctionFacts

KINDS = ("route", "behavior", "data", "impact", "navigation", "cross")

# Checked in order: the first rule that matches decides the kind.
_RULES: tuple[tuple[str, re.Pattern], ...] = (
    ("cross", re.compile(r"\b(front[- ]?end|client (?:call|send|request)|web (?:app|client)|react app|calls? the backend|backend (?:handler|route)|which service|service endpoint|consumer|consumes)\b", re.I)),
    ("impact", re.compile(r"\b(who|what|which \w+) calls\b|\bcallers? of\b|\bwould break\b|\bwhat breaks\b|\bdepends? on\b|\bdepend on\b|\bis affected\b|\bimpact\b|\bused by\b|\bwho uses\b|\bblast radius\b", re.I)),
    ("route", re.compile(r"\b(endpoints?|routes?|http method|url|handler (?:for|serves)|serves? (?:get|post|put|patch|delete)|(?:get|post|put|patch|delete)\s+/\S*|authenticat\w+|middleware)\b", re.I)),
    ("data", re.compile(r"\b(fields?|columns?|schema|tables?|model|entity|entities|json keys?|keys are in|response (?:shape|json|body)|stored|required in|database|settings?|configuration|config|environment variables?|defaults?|migrations?|constraints?)\b", re.I)),
    ("navigation", re.compile(r"\b(where (?:is|are|does|do)|which file|defined|located|find the (?:code|function|class)|locate|what file)\b", re.I)),
)


def classify_question(question: str) -> str:
    for kind, pattern in _RULES:
        if pattern.search(question):
            return kind
    return "behavior"


_STOP = frozenset("""a an the of to in on at for from by with and or is are was were be been do does did what which who whom
whose when where why how if then that this these those it its as into out up down not no can could should would will
function method code file class""".split())
_SPLIT = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")


def tokens(text: str) -> list[str]:
    out: list[str] = []
    for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*|\d+", text):
        parts = [p.lower() for p in _SPLIT.findall(word)]
        out.extend(p for p in parts if p and p not in _STOP and len(p) > 1)
    return out


@dataclass(frozen=True)
class Candidate:
    function: FunctionFacts
    score: float


def _fn_fields(fn: FunctionFacts) -> list[tuple[float, set[str]]]:
    return [
        (3.0, set(tokens(fn.qualified_name))),
        (1.5, set(tokens(fn.file))),
        (2.5, set(tokens(" ".join(fn.decorators)))),
        (1.0, set(tokens(fn.docstring or ""))),
        (1.0, set(tokens(" ".join(c.callee_text for c in fn.calls)))),
        (1.0, set(tokens(" ".join(r.exc_type for r in fn.raises)))),
        (0.7, set(tokens(" ".join(g.condition for g in fn.guards)))),
    ]


_CACHE: dict[tuple[str, float], list[FunctionFacts]] = {}


def load_functions(repo: Path) -> list[FunctionFacts]:
    from aletheore.code_graph.store import default_code_graph_path

    db = default_code_graph_path(repo)
    try:
        key = (str(db), db.stat().st_mtime)
    except OSError:
        return []
    if key not in _CACHE:
        _CACHE.clear()
        _CACHE[key] = [fn for f in store.load(repo) for fn in f.functions]
    return _CACHE[key]


_TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|e2e|spec|specs)(/|$)|(^|/)test_[^/]*$|[._-](test|spec)\.\w+$|Tests?\.\w+$", re.I)


def _is_test_path(path: str) -> bool:
    return bool(_TEST_PATH.search(path))


def referenced_functions(fn: FunctionFacts, repo: Path, limit: int = 6) -> list[FunctionFacts]:
    """Functions the repository defines that `fn` hands on without calling: `Depends(get_user)`, middleware in a route
    registration, callbacks. Matched by a name that is defined exactly once."""
    by_name: dict[str, list[FunctionFacts]] = {}
    for other in load_functions(repo):
        by_name.setdefault(other.qualified_name.split(".")[-1], []).append(other)
    called = {c.resolved_name for c in fn.calls if c.resolved_name}
    out: list[FunctionFacts] = []
    for c in fn.calls:
        for name in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", c.args_text):
            hits = by_name.get(name, [])
            if len(hits) == 1 and hits[0] is not fn and hits[0].qualified_name not in called and hits[0] not in out:
                out.append(hits[0])
    return out[:limit]


def _paths_in(question: str) -> list[str]:
    return [m.rstrip("?.,") for m in re.findall(r"(/[\w\-./:{}]+)", question)]


def rank(question: str, repo: Path, k: int = 8) -> list[Candidate]:
    fns = load_functions(repo)
    q_tokens = set(tokens(question))
    paths = _paths_in(question)
    words = set(re.findall(r"[A-Za-z_]\w*", question))
    if not fns or not (q_tokens or paths or words):
        return []
    df: dict[str, int] = {}
    fields = [_fn_fields(fn) for fn in fns]
    for fs in fields:
        seen = set().union(*(s for _, s in fs))
        for t in q_tokens & seen:
            df[t] = df.get(t, 0) + 1
    n = len(fns)
    scored: list[tuple[float, FunctionFacts]] = []
    for fn, fs in zip(fns, fields):
        score = 0.0
        for weight, toks in fs:
            for t in q_tokens & toks:
                score += weight * math.log(1 + n / (1 + df.get(t, 0)))
        if fn.qualified_name.split(".")[-1] in words and fn.qualified_name.split(".")[-1] not in _STOP:
            score += 6.0          # the question names this function exactly (also covers one-letter names)
        deco = " ".join(fn.decorators)
        for p in paths:
            if p.rstrip("/") and p.rstrip("/") in deco:
                score += 8.0
        if score > 0:
            scored.append((score, fn))
    if not re.search(r"\btests?\b|\bspec\b|\bfixtures?\b", question, re.I):
        scored = [(score * (0.35 if _is_test_path(fn.file) else 1.0), fn) for score, fn in scored]
    scored.sort(key=lambda t: (-t[0], t[1].file, t[1].start_line))
    # call-graph proximity: a function the best match calls (or is called by) gets a little of its score
    if scored:
        top_score, top = scored[0]
        near = {(c.resolved_file, c.resolved_name) for c in top.calls if c.resolved_name}
        boosted = []
        for score, fn in scored:
            if (fn.file, fn.qualified_name) in near:
                score += 0.25 * top_score
            elif any(c.resolved_file == top.file and c.resolved_name == top.qualified_name for c in fn.calls):
                score += 0.2 * top_score
            boosted.append((score, fn))
        scored = sorted(boosted, key=lambda t: (-t[0], t[1].file, t[1].start_line))
    return [Candidate(fn, round(score, 4)) for score, fn in scored[:k]]


def callers_of(fn: FunctionFacts, repo: Path) -> list[tuple[FunctionFacts, int]]:
    """Functions with a resolved call to `fn`, each with the line of the call."""
    out: list[tuple[FunctionFacts, int]] = []
    for other in load_functions(repo):
        for c in other.calls:
            if c.resolved_file == fn.file and c.resolved_name == fn.qualified_name:
                out.append((other, c.line))
                break
    return sorted(out, key=lambda t: (t[0].file, t[0].start_line))


_TYPE_CACHE: dict[tuple[str, float], list] = {}


def load_types(repo: Path) -> list:
    from aletheore.code_graph.store import default_code_graph_path

    db = default_code_graph_path(repo)
    try:
        key = (str(db), db.stat().st_mtime)
    except OSError:
        return []
    if key not in _TYPE_CACHE:
        _TYPE_CACHE.clear()
        _TYPE_CACHE[key] = [t for f in store.load(repo) for t in f.types]
    return _TYPE_CACHE[key]


def rank_types(question: str, repo: Path, k: int = 4, min_score: float = 0.0) -> list:
    """Types (classes, structs, interfaces, enums) whose name, file or field names match the question."""
    types = load_types(repo)
    q_tokens = set(tokens(question))
    words = set(re.findall(r"[A-Za-z_]\w*", question))
    if not types or not (q_tokens or words):
        return []
    scored = []
    for t in types:
        fields = [(3.0, set(tokens(t.name))), (1.5, set(tokens(t.file))), (1.5, set(tokens(" ".join(f.name for f in t.fields)))),
                  (1.0, set(tokens(" ".join(t.bases)))), (0.7, set(tokens(" ".join(f.type_text for f in t.fields)))),
                  (0.5, set(tokens(" ".join((f.default or "") for f in t.fields))))]
        score = sum(w * 1.0 for w, toks in fields for _ in q_tokens & toks)
        if t.name.split(".")[-1] in words:
            score += 6.0
        if _is_test_path(t.file) and not re.search(r"\btests?\b|\bspec\b", question, re.I):
            score *= 0.35
        if score > 0:
            scored.append((score, t))
    scored.sort(key=lambda x: (-x[0], x[1].file, x[1].start_line))
    return [t for score, t in scored[:k] if score >= min_score]


def tests_for(fn: FunctionFacts, repo: Path, limit: int = 5) -> list:
    """Test facts whose target is `fn`, or that call the route `fn` is registered at."""
    out = []
    for f in store.load(repo):
        for t in f.tests:
            if t.target_file == fn.file and t.target_name == fn.qualified_name:
                out.append(t)
    return out[:limit]
