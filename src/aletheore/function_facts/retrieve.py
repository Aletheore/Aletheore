"""Question-kind routing and lexical ranking over stored function facts. No embeddings, no model."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

from . import store
from .model import MODULE, SCRIPT, FunctionFacts

KINDS = ("route", "behavior", "data", "impact", "navigation", "cross")

# Checked in order: the first rule that matches decides the kind.
_RULES: tuple[tuple[str, re.Pattern], ...] = (
    ("cross", re.compile(r"\b(front[- ]?end|client (?:call|send|request)|web (?:app|client)|react app|calls? the backend|backend (?:handler|route)|which service|service endpoint|consumer|consumes)\b", re.I)),
    ("impact", re.compile(r"\b(who|what|which \w+) calls\b|\bcallers? of\b|\bwould break\b|\bwhat breaks\b|\bdepends? on\b|\bdepend on\b|\bis affected\b|\bimpact\b|\bused by\b|\bwho uses\b|\bblast radius\b", re.I)),
    ("route", re.compile(r"\b(endpoints?|routes?|http method|url|handler (?:for|serves)|serves? (?:get|post|put|patch|delete)|(?:get|post|put|patch|delete)\s+/\S*|authenticat\w+|middleware)\b", re.I)),
    ("data", re.compile(r"\b(fields?|columns?|schema|tables?|model|entity|entities|json keys?|keys are in|response (?:shape|json|body)|stored|required in|database|settings?|configuration|config|environment variables?|defaults?|migrations?|constraints?)\b", re.I)),
    ("navigation", re.compile(r"\b(where (?:is|are|does|do)|which file|defined|located|find the (?:code|function|class)|locate|what file)\b", re.I)),
)


_EXPLAINS = re.compile(r"\b(how (?:does|do|is|are|can)|what (?:does|do|happens|is the)|why (?:does|do|is)|under what|in what order)\b", re.I)


def classify_question(question: str) -> str:
    for kind, pattern in _RULES:
        if kind == "navigation" and _EXPLAINS.search(question):
            continue          # "how does X work and where is it" asks for the behavior; the location comes with it
        if pattern.search(question):
            return kind
    return "behavior"


_STOP = frozenset("""a an the of to in on at for from by with and or is are was were be been do does did what which who whom
whose when where why how if then that this these those it its as into out up down not no can could should would will
function method code file class""".split())
_SPLIT = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")

# What code abbreviates, in the words a question uses. Both sides are mapped before matching, so `int` in a function name
# meets `integer` in a question.
_ABBR = {
    "int": "integer", "num": "number", "nums": "number", "str": "string", "arg": "argument", "args": "argument", "argv": "argument",
    "spec": "specification", "specs": "specification", "fmt": "format", "idx": "index", "len": "length", "buf": "buffer",
    "ptr": "pointer", "cfg": "configuration", "conf": "configuration", "config": "configuration", "err": "error", "msg": "message",
    "ctx": "context", "param": "parameter", "params": "parameter", "val": "value", "init": "initialize", "alloc": "allocate",
    "dest": "destination", "dst": "destination", "src": "source", "cb": "callback", "req": "request", "resp": "response",
    "res": "response", "auth": "authenticate", "authn": "authenticate", "authenticated": "authenticate", "env": "environment",
    "dir": "directory", "tmp": "temporary", "max": "maximum", "min": "minimum", "ref": "reference", "attr": "attribute",
    "obj": "object", "elem": "element", "iter": "iterator", "cmd": "command", "opt": "option", "opts": "option", "util": "utility",
    "impl": "implementation", "repo": "repository", "db": "database", "uid": "user", "doc": "document", "docs": "document",
}


def stem(word: str) -> str:
    """A crude stem: abbreviations to their long form, then plural, -ing, -ed and -er endings off, a final e and a doubled
    consonant dropped. Applied to both a question and the code, so only consistency matters."""
    w = _ABBR.get(word, word)
    for suffix in ("ing", "ers", "er", "ed", "es", "s"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3 and not (suffix == "s" and w.endswith("ss")):
            w = w[: -len(suffix)]
            break
    if len(w) > 4 and w.endswith("e"):
        w = w[:-1]
    if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "aeiouls":
        w = w[:-1]
    return _ABBR.get(w, w)


def tokens(text: str) -> list[str]:
    out: list[str] = []
    for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*|\d+", text):
        parts = [p.lower() for p in _SPLIT.findall(word)]
        out.extend(stem(p) for p in parts if p and p not in _STOP and len(p) > 1)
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
        (1.0, set(tokens(fn.signature))),
        (1.0, set(tokens(" ".join(c.callee_text for c in fn.calls)))),
        (1.0, set(tokens(" ".join(r.exc_type for r in fn.raises)))),
        (1.5, set(tokens(" ".join(r.message or "" for r in fn.raises)))),       # error messages are what questions quote
        (0.7, set(tokens(" ".join(g.condition for g in fn.guards)))),
        (0.4, set(tokens(" ".join(g.action for g in fn.guards)))),
        (0.5, set(tokens(" ".join(r.text for r in fn.returns)))),
        (0.3, set(tokens(" ".join(c.args_text for c in fn.calls)))),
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


_VENDORED = re.compile(r"(^|/)(vendor|vendored|third[_-]?party|3rdparty|node_modules|deps|external|examples?|samples?|contrib)(/|$)", re.I)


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
    fns = [fn for fn in load_functions(repo) if fn.qualified_name not in (MODULE, SCRIPT)]        # file-level code answers no question about a function
    q_tokens = set(tokens(question))
    paths = _paths_in(question)
    words = set(re.findall(r"[A-Za-z_]\w*", question))
    lowered_words = {w.lower() for w in words}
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
        short = fn.qualified_name.split(".")[-1]
        if short in words and short not in _STOP:
            score += 6.0          # the question names this function exactly (also covers one-letter names)
        elif any(len(w) >= 4 and w not in _STOP and short.lower() != w and len(short) - len(w) in (1, 2) and short.lower().endswith(w) for w in lowered_words):
            score += 10.0         # `main` for `umain`, `real_main` or `_main`: the question's word is the name with a prefix on it
        deco = " ".join(fn.decorators)
        for p in paths:
            if p.rstrip("/") and p.rstrip("/") in deco:
                score += 8.0
        if score > 0:
            scored.append((score, fn))
    if not re.search(r"\btests?\b|\bspec\b|\bfixtures?\b", question, re.I):
        scored = [(score * (0.35 if _is_test_path(fn.file) else 1.0), fn) for score, fn in scored]
    if not re.search(r"\b(vendor(?:ed)?|third[- ]party|examples?|samples?|bundled)\b", question, re.I):
        scored = [(score * (0.5 if _VENDORED.search(fn.file) else 1.0), fn) for score, fn in scored]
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


def rank_types(question: str, repo: Path, k: int = 4, min_score: float = 0.0, hint: str = "") -> list:
    """Types (classes, structs, interfaces, enums) whose name, file, field names or constraints match the question.
    `hint` is text from the best-matching function (its calls): a type that function builds or binds is likely what
    the question is about even when the question never names it."""
    # configuration values and template keys are found line by line (rank_value_lines), not as whole cards
    types = [t for t in load_types(repo) if t.fields and t.kind not in ("value", "template")]
    q_tokens = set(tokens(question))
    words = set(re.findall(r"[A-Za-z_]\w*", question))
    lowered = {w.lower() for w in words}
    hint_lower = hint.lower()
    if not types or not (q_tokens or words):
        return []
    scored = []
    for t in types:
        fields = [(3.0, set(tokens(t.name))), (1.5, set(tokens(t.file))), (1.5, set(tokens(" ".join(f.name for f in t.fields)))),
                  (1.0, set(tokens(" ".join(t.bases)))), (0.7, set(tokens(" ".join(f.type_text for f in t.fields)))),
                  (0.5, set(tokens(" ".join((f.default or "") for f in t.fields)))),
                  (1.0, set(tokens(" ".join(c for f in t.fields for c in f.constraints))))]
        score = sum(w * 1.0 for w, toks in fields for _ in q_tokens & toks)
        short = t.name.split(".")[-1].lower()
        if hint and len(short) >= 6 and short in hint_lower:
            score += 3.0
        if short in lowered or (short.endswith("s") and short[:-1] in lowered) or short + "s" in lowered:
            score += 6.0
        if _is_test_path(t.file) and not re.search(r"\btests?\b|\bspec\b", question, re.I):
            score *= 0.35
        if score > 0:
            scored.append((score, t))
    scored.sort(key=lambda x: (-x[0], x[1].file, x[1].start_line))
    return [t for score, t in scored[:k] if score >= min_score]


_VALUE_KINDS = ("value", "template", "enum")
_VALUE_CACHE: dict = {}


def _value_lines(repo: Path) -> list[tuple]:
    """(type, field, token set) for every configuration value, template key, enum member and named constant."""
    types = load_types(repo)
    key = str(Path(repo).resolve())
    cached = _VALUE_CACHE.get(key)
    # Keep the list the lines were built from and compare identity, not id(): an id can be reused by another repo's list
    # once the first is freed, which would serve one repository's lines for another.
    if cached is None or cached[0] is not types:
        _VALUE_CACHE.clear()
        lines = []
        for t in types:
            for f in t.fields:
                if t.kind in _VALUE_KINDS or any(c in ("const", "constant", "#define", "define", "static") for c in f.constraints):
                    if f.default is None and t.kind != "enum":
                        continue
                    toks = set(tokens(f"{f.name} {f.default or ''}")) | {x for x in tokens(t.name) if t.kind == "enum"}
                    if toks:
                        lines.append((t, f, toks))
        _VALUE_CACHE[key] = (types, lines)
    return _VALUE_CACHE[key][1]


def rank_value_lines(question: str, repo: Path, k: int = 24, min_score: float = 2.2) -> list[tuple]:
    """The configuration values, constants, enum members and template keys that the question's words point at: a question
    about a port, a password rule or an exit code is answered by one line of a config file or an enum, not by a function.
    Rare words weigh more: a word that appears on a few lines says more than one that appears on hundreds."""
    lines = _value_lines(repo)
    q = set(tokens(question))
    if not lines or not q:
        return []
    df: dict[str, int] = {}
    for _, _, toks in lines:
        for w in toks:
            df[w] = df.get(w, 0) + 1
    n = len(lines)
    scored = []
    for t, f, toks in lines:
        hit = q & toks
        if not hit:
            continue
        score = sum(math.log(1 + n / df[w]) for w in hit)
        if _is_test_path(t.file) and not re.search(r"\btests?\b|\bspec\b", question, re.I):
            score *= 0.35
        if _VENDORED.search(t.file) and not re.search(r"\b(vendor(?:ed)?|third[- ]party|examples?|bundled)\b", question, re.I):
            score *= 0.5
        if score >= min_score:
            scored.append((score, t, f))
    scored.sort(key=lambda x: (-x[0], x[1].file, x[2].line))
    # the best-matching cluster: lines far below the best one match only a word or two the best line also has
    picked = [(t, f) for score, t, f in scored[:k] if scored and score >= 0.6 * scored[0][0]]
    # a view template is read whole: one matching key brings the other keys of the same response with it
    seen = {(t.file, t.name, f.name) for t, f in picked}
    for t in {id(t): t for t, _ in picked if t.kind == "template"}.values():
        for f in t.fields[:20]:
            if (t.file, t.name, f.name) not in seen:
                picked.append((t, f))
    return picked


def constants_used_by(fns: list[FunctionFacts], repo: Path, limit: int = 24) -> list[tuple]:
    """The enum members, #defines and named constants that these functions mention by name (`return JQ_ERROR_UNKNOWN`).
    When one member of an enum is used, its siblings come with it: the code reads them as one list of codes."""
    names: set[str] = set()
    for fn in fns:
        text = " ".join([fn.signature, *(g.condition + " " + g.action for g in fn.guards), *(r.text for r in fn.returns),
                         *(c.callee_text + " " + c.args_text for c in fn.calls), *(f"{x.exc_type} {x.message or ''}" for x in fn.raises)])
        names.update(re.findall(r"[A-Za-z_]\w{2,}", text))
    mentioned: dict[int, tuple] = {}
    singles: list[tuple] = []
    for t, f, _ in _value_lines(repo):
        if f.name not in names or t.kind == "template":
            continue
        if t.kind == "enum":
            mentioned.setdefault(id(t), (t, []))[1].append(f)
        elif t.kind == "value" or any(c in ("const", "constant", "#define", "define", "static") for c in f.constraints):
            singles.append((t, f))
    out: list[tuple] = []
    # an enum the functions use several members of is a list of codes they act on; one stray member of a big flag enum is not
    for t, used in sorted(mentioned.values(), key=lambda x: -len(x[1])):
        if len(used) < 2 and len(t.fields) > 4:
            continue
        members = t.fields[:16] if len(t.fields) <= 16 else used
        out.extend((t, m) for m in members)
    out.extend(singles)
    return out[:limit]


def tests_for(fn: FunctionFacts, repo: Path, limit: int = 5) -> list:
    """Test facts whose target is `fn`, or that call the route `fn` is registered at."""
    out = []
    for f in store.load(repo):
        for t in f.tests:
            if t.target_file == fn.file and t.target_name == fn.qualified_name:
                out.append(t)
    return out[:limit]


_CARD_CACHE: dict[tuple[str, float], tuple[list, list]] = {}
_VERB_IN_Q = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b")


def load_cards(repo: Path) -> tuple[list, list]:
    from aletheore.code_graph.store import default_code_graph_path

    from . import route_cards

    db = default_code_graph_path(repo)
    try:
        key = (str(db), db.stat().st_mtime)
    except OSError:
        return [], []
    if key not in _CARD_CACHE:
        _CARD_CACHE.clear()
        _CARD_CACHE[key] = route_cards.load_cards(repo)
    return _CARD_CACHE[key]


def _question_paths(question: str) -> list[str]:
    return [p.strip("`'\"").rstrip("?.,;:)") for p in re.findall(r"(/[\w\-./:{}<>\[\]$]+)", question)]


def rank_routes(question: str, repo: Path, k: int = 3, min_score: float = 2.0) -> list:
    from .route_cards import path_matches

    cards, _ = load_cards(repo)
    if not cards:
        return []
    q_tokens, paths = set(tokens(question)), _question_paths(question)
    verbs = set(_VERB_IN_Q.findall(question))
    scored = []
    for c in cards:
        score = 2.0 * len(q_tokens & set(tokens(c.path))) + 3.0 * len(q_tokens & set(tokens(c.handler_name or ""))) + 0.7 * len(q_tokens & set(tokens(c.handler_file or "")))
        if any(path_matches(c.path, p) for p in paths if len(p) > 1):
            score += 10.0
        if verbs and c.method in verbs:
            score += 2.0
        if c.handler_name and c.handler_name.split(".")[-1] in set(re.findall(r"[A-Za-z_]\w*", question)):
            score += 8.0
        if score >= min_score:
            scored.append((score, c))
    if verbs and any(c.method in verbs for _, c in scored):
        scored = [(s, c) for s, c in scored if c.method in verbs]      # a verb the question names is a filter, not a hint
    scored.sort(key=lambda t: (-t[0], -len(t[1].path), t[1].method))
    out, seen = [], set()
    for _, c in scored:                          # the same handler registered under two prefixes is one answer
        key = (c.method, c.handler_file, c.handler_name) if c.handler_name else (c.method, c.path)
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out[:k]


def rank_services(question: str, repo: Path, k: int = 4, min_score: float = 2.0) -> list:
    from .route_cards import path_matches

    _, services = load_cards(repo)
    q_tokens, paths = set(tokens(question)), _question_paths(question)
    scored = []
    for s in services:
        score = 2.0 * len(q_tokens & set(tokens(s.path))) + 2.0 * len(q_tokens & set(tokens(s.client_function or ""))) + 0.7 * len(q_tokens & set(tokens(s.client_file)))
        if s.route is not None:
            score += 1.5 * len(q_tokens & set(tokens(s.route.handler_name or "")))
        if any(path_matches(s.path, p) for p in paths if len(p) > 1):
            score += 8.0
        if score >= min_score:
            scored.append((score, s))
    scored.sort(key=lambda t: (-t[0], t[1].client_file, t[1].client_line))
    return [s for _, s in scored[:k]]
