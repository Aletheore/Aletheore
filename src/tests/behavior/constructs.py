"""The construct matrix: which record must hold each planted marker, in every language.

Each file in `constructs/` holds the same constructs in one language, and each construct holds a marker `M_<NAME>`. A marker
counts as recorded only when the right kind of record holds it: one that merely shows up in a neighbour's text does not."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from aletheore.function_facts.model import FileFacts

DIR = Path(__file__).parent / "constructs"
FILES = {
    "python": "a.py", "javascript": "a.js", "typescript": "a.ts", "java": "A.java", "kotlin": "a.kt", "csharp": "a.cs", "go": "a.go",
    "rust": "a.rs", "php": "a.php", "ruby": "a.rb", "swift": "a.swift", "c": "a.c", "cpp": "a.cpp",
}
LANGUAGES = tuple(FILES)

MARKERS = {
    "TOP": "calls", "CATCH": "calls", "BLOCK": "calls", "LOOP": "calls", "LAMBDA": "calls", "ASYNC": "calls",
    "NESTED": "context",                       # the outer of two conditions around a call
    "ASSIGN": "settings", "LOCAL": "settings", "OBJ": "settings",
    "COND": "conditions", "TERN": "conditions", "WHILE": "conditions",
    "INDEX": "accesses", "DEL": "accesses",
    "EMPTYCATCH": "errors", "RETERR": "errors",
    "RET": "returns", "EXPR": "returns",
    "CONFIG": "types", "FIELD": "types", "CLASSDEC": "types",
    "PARAM": "signature_or_decorators",
}

# Languages that write the construct as an ordinary call: the marker must then be in that call.
AS_CALL = {(lang, "DEL") for lang in ("java", "kotlin", "csharp", "go", "rust", "ruby", "swift", "c", "cpp")} | {("ruby", "CLASSDEC")}

_NO_EXCEPTIONS = "no exceptions: errors are values"
_ERRORS_ARE_THROWN = "errors are thrown, not returned"
_LAMBDA_ONLY = "a lambda belongs to the function around it and has no returns of its own"
ABSENT: dict[tuple[str, str], str] = {
    ("c", "TOP"): "no code runs at file level",
    ("c", "LAMBDA"): "no closures",
    ("c", "FIELD"): "a struct field has no default or annotation",
    ("c", "PARAM"): "no default or annotated parameters",
    ("c", "CLASSDEC"): "no classes",
    ("go", "PARAM"): "no default or annotated parameters",
    ("go", "CLASSDEC"): "no type annotations",
    ("php", "ASYNC"): "no await or spawn in the language",
    ("javascript", "EMPTYCATCH"): "a catch has no type",
    ("typescript", "EMPTYCATCH"): "a catch has no type",
    **{(lang, "EMPTYCATCH"): _NO_EXCEPTIONS for lang in ("go", "rust", "c")},
    **{(lang, "RETERR"): _ERRORS_ARE_THROWN for lang in LANGUAGES if lang not in ("go", "rust", "c")},
    **{(lang, "EXPR"): _LAMBDA_ONLY for lang in ("python", "java", "php", "cpp")},
    **{(lang, "EXPR"): "a function body is always a block" for lang in ("go", "c")},
}

# Constructs the scan does not record yet. The test for each is a strict expected failure, so closing a gap means deleting it here.
_GAPS: dict[str, str] = {
    "TOP": "python javascript typescript java kotlin csharp go rust php ruby swift cpp",
    "NESTED": "python javascript typescript java kotlin csharp go rust php ruby swift c cpp",
    "ASSIGN": "python javascript typescript java kotlin csharp go rust php ruby swift c cpp",
    "LOCAL": "python javascript typescript java kotlin csharp go rust php ruby swift c cpp",
    "OBJ": "python javascript typescript java kotlin csharp go rust php ruby swift c cpp",
    "COND": "python javascript typescript java kotlin csharp go rust php ruby swift c cpp",
    "TERN": "python javascript typescript java kotlin csharp go rust php ruby swift c cpp",
    "WHILE": "python javascript typescript java kotlin csharp go rust php ruby swift c cpp",
    "INDEX": "python javascript typescript java kotlin csharp go rust php ruby swift c cpp",
    "DEL": "python javascript typescript php",
    "EMPTYCATCH": "python java kotlin csharp php ruby swift cpp",
    "CONFIG": "python javascript typescript kotlin go rust php swift c cpp",
    "EXPR": "javascript typescript kotlin csharp ruby swift",
    "CLASSDEC": "javascript typescript csharp php swift cpp",
    "RETERR": "go rust c",
    "RET": "ruby",
}
KNOWN_GAPS = {(lang, marker) for marker, langs in _GAPS.items() for lang in langs.split()}


def source(language: str) -> str:
    return (DIR / FILES[language]).read_text(encoding="utf-8")


def record_for(language: str, marker: str) -> str:
    return "calls" if (language, marker) in AS_CALL else MARKERS[marker]


def _records(facts: FileFacts, record: str) -> list:
    if record == "types":
        return list(facts.types)
    out: list = []
    for fn in facts.functions:
        if record == "signature_or_decorators":
            out += [fn.signature, *fn.decorators]
        elif record == "calls":
            out += [(c.callee_text, c.args_text) for c in fn.calls]
        elif record == "context":
            out += [getattr(c, "context", ()) for c in fn.calls]
        else:
            out += getattr(fn, record, ())
    return out


def holds(facts: FileFacts, record: str, text: str) -> bool:
    """Whether a record of that kind holds `text`. False for a kind of record that does not exist yet."""
    return any(text in repr(r) for r in _records(facts, record))


@lru_cache(maxsize=1)
def all_facts() -> dict[str, FileFacts]:
    """What a scan stores for the fixtures, keyed by language."""
    import shutil
    import tempfile

    from aletheore.call_edges import build_call_graph
    from aletheore.function_facts import scan, store

    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp).resolve()
        shutil.copytree(DIR, repo, dirs_exist_ok=True)
        assert scan.refresh(repo, build_call_graph(repo)) is not None
        by_file = {f.file: f for f in store.load(repo)}
    return {lang: by_file[name] for lang, name in FILES.items()}
