"""Change impact: what a change to a symbol, a file or a diff reaches, from the evidence a scan stored.

Everything here is static. It says who calls what and whether a signature changed; it does not say whether
behaviour changed, and an absent caller is not proof that none exists.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from aletheore.code_locator import _files_changed_since_scan
from aletheore.diff_symbols import FileChange
from aletheore.scanner.cache_scope import LANGUAGE_BY_SUFFIX

_MAX_HUNK_LINES = 20_000  # a hunk longer than this is mapped in part; the rest is reported as new code


class ImpactError(ValueError):
    """The request cannot be answered: neither or both inputs, or a target the evidence does not know."""


@dataclass
class Seed:
    """Something the change touches. `kind`: "symbol" and "file" (asked for by name), "modified", "removed" and
    "added" (a function, from a diff), "new_code" (lines outside any function, or a whole new file)."""

    file: str
    symbol: str | None
    qual: str | None
    kind: str
    lines: tuple[int, int] | None


# ---------------------------------------------------------------- evidence lookups

def _modules(evidence: dict) -> dict[str, dict]:
    return {m["path"]: m for m in ((evidence.get("repository") or {}).get("modules") or []) if m.get("path")}


def _functions(module: dict) -> list[dict]:
    return list((module.get("symbols") or {}).get("functions") or [])


def _qualified(module: dict, fn: dict) -> str:
    """`Class.method` when a class's lines enclose the function, else its bare name."""
    inside = [c for c in (module.get("symbols") or {}).get("classes") or []
              if c["start_line"] <= fn["start_line"] <= c["end_line"]]
    if not inside:
        return fn["name"]
    return f"{min(inside, key=lambda c: c['end_line'] - c['start_line'])['name']}.{fn['name']}"


def _is_source(path: str | None) -> bool:
    return bool(path) and Path(path).suffix.lower() in LANGUAGE_BY_SUFFIX


# ---------------------------------------------------------------- which code does the scan describe?

def _scanned_path(evidence: dict, change: FileChange) -> str:
    modules = _modules(evidence)
    if change.path in modules:
        return change.path
    return change.old_path if change.old_path in modules else change.path


def _modified_after_scan(evidence: dict, repo: Path, path: str) -> bool:
    if not (Path(repo) / path).exists():
        return True  # removed since the scan
    return bool(_files_changed_since_scan(repo, [path], evidence.get("scanned_at")))


def scan_side(evidence: dict, repo: Path, change: FileChange, *, base_commit: str | None, head_commit: str | None) -> str:
    """Which code the scan holds for `change`'s file: "old" (the diff's starting point), "new" (its result) or "stale"
    (neither can be shown). `base_commit` is None for a working-tree diff against HEAD, else the resolved base of a
    `base...HEAD` diff; `head_commit` is the resolved HEAD."""
    state = evidence.get("scan_state") or {}
    commit, dirty = state.get("commit"), state.get("dirty")
    if commit is None or dirty is None:
        return "stale"
    if base_commit is None:
        if commit != head_commit:
            return "stale"
        edited = _modified_after_scan(evidence, repo, _scanned_path(evidence, change))
        if not dirty and edited:
            return "old"  # scanned at HEAD, edited since: the scan holds HEAD's version
        if dirty and not edited:
            return "new"  # scanned with the edits in place
        return "stale"
    if dirty:
        return "stale"  # a dirty scan is of code that is in no commit
    if commit == base_commit:
        return "old"
    if commit == head_commit:
        return "new"
    return "stale"


# ---------------------------------------------------------------- seeds

def _target_seeds(modules: dict[str, dict], targets: Sequence[str]) -> list[Seed]:
    seeds: list[Seed] = []
    for target in targets:
        file, _, symbol = target.replace("\\", "/").partition(":")
        module = modules.get(file)
        if module is None:
            raise ImpactError(f"{file}: not in the scan (is the path relative to the repository, and has `aletheore scan` run?)")
        functions = _functions(module)
        if not symbol:
            seeds.append(Seed(file, None, None, "file", None))
            seeds.extend(Seed(file, fn["name"], None, "symbol", (fn["start_line"], fn["end_line"])) for fn in functions)
            continue
        matches = [fn for fn in functions if symbol in (fn["name"], _qualified(module, fn))]
        if not matches:
            raise ImpactError(f"{file}: no function {symbol!r} in the scan")
        if len({_qualified(module, fn) for fn in matches}) > 1:
            raise ImpactError(f"{file}: {symbol!r} is ambiguous; use one of " + ", ".join(sorted({_qualified(module, fn) for fn in matches})))
        fn = matches[0]
        seeds.append(Seed(file, fn["name"], None, "symbol", (fn["start_line"], fn["end_line"])))
    return seeds


def _hunk_range(hunk, side: str) -> tuple[int, int]:
    start, length = (hunk.old_start, hunk.old_len) if side == "old" else (hunk.new_start, hunk.new_len)
    return (start, start + length - 1) if length > 0 else (start, start + 1)  # a pure insertion or deletion touches the lines beside it


def _innermost(functions: list[dict], line: int) -> dict | None:
    inside = [f for f in functions if f["start_line"] <= line <= f["end_line"]]
    return min(inside, key=lambda f: f["end_line"] - f["start_line"]) if inside else None


def _change_seeds(evidence: dict, repo: Path, change: FileChange, base_commit, head_commit) -> tuple[list[Seed], list[str]]:
    modules = _modules(evidence)
    seeds: list[Seed] = []
    warnings: list[str] = []
    old_path = change.old_path or change.path
    if not (_is_source(change.path) or _is_source(old_path)):
        return seeds, warnings
    if change.status == "renamed":
        warnings.append(f"{old_path} was renamed to {change.path}")

    if change.status == "added":
        lines = (min(h.new_start for h in change.hunks), max(h.new_start + h.new_len - 1 for h in change.hunks)) if change.hunks else None
        return [Seed(change.path, None, None, "new_code", lines)], warnings

    side = scan_side(evidence, repo, change, base_commit=base_commit, head_commit=head_commit)
    file = old_path if side == "old" else change.path
    module = modules.get(file)
    if side == "stale":
        state = evidence.get("scan_state") or {}
        known = f"the scan is of {str(state['commit'])[:12]}" if state.get("commit") else "the scan does not record its commit"
        warnings.append(f"{known}, which cannot be shown to be the code this diff starts from or ends at; "
                        "run `aletheore scan` and try again. Only the file is listed, not its symbols.")
        return ([Seed(file if module else change.path, None, None, "file", None)] if (module or change.status == "deleted") else []), warnings
    if module is None:
        warnings.append(f"{file} is in the diff but not in the scan")
        return seeds, warnings

    functions = _functions(module)
    if change.status == "deleted":
        seeds.append(Seed(file, None, None, "file", None))
        seeds.extend(Seed(file, fn["name"], None, "removed", (fn["start_line"], fn["end_line"])) for fn in functions)
        return seeds, warnings

    for hunk in change.hunks:
        lo, hi = _hunk_range(hunk, side)
        capped = min(hi, lo + _MAX_HUNK_LINES)
        outside: list[int] = []
        touched: dict[str, dict] = {}
        for line in range(lo, capped + 1):
            fn = _innermost(functions, line)
            if fn is None:
                outside.append(line)
            else:
                touched.setdefault(f"{fn['name']}:{fn['start_line']}", fn)
        if capped < hi:
            outside.extend((capped + 1, hi))
            warnings.append(f"{file}: a hunk of {hi - lo + 1} lines was mapped in part")
        for fn in touched.values():
            whole = lo <= fn["start_line"] and hi >= fn["end_line"]
            if whole and side == "old" and hunk.new_len == 0:
                kind = "removed"
            elif whole and side == "new" and hunk.old_len == 0:
                kind = "added"
            else:
                kind = "modified"
            seeds.append(Seed(file, fn["name"], None, kind, (fn["start_line"], fn["end_line"])))
        if outside:
            seeds.append(Seed(file, None, None, "new_code", (min(outside), max(outside))))
    return seeds, warnings


def resolve_seeds(evidence: dict, repo: Path, *, targets: Sequence[str] = (), changes: Sequence[FileChange] | None = None,
                  base_commit: str | None = None, head_commit: str | None = None) -> tuple[list[Seed], list[str]]:
    """The symbols and files a request touches, plus warnings. `targets` are `FILE` or `FILE:SYMBOL` (an unknown one
    raises ImpactError); `changes` are a parsed diff, with `base_commit` and `head_commit` as for `scan_side`."""
    seeds = _target_seeds(_modules(evidence), targets)
    warnings: list[str] = []
    for change in changes or []:
        more, notes = _change_seeds(evidence, repo, change, base_commit, head_commit)
        seeds.extend(more)
        warnings.extend(notes)
    seen: set[tuple] = set()
    unique = []
    for seed in seeds:
        key = (seed.kind, seed.file, seed.symbol, seed.lines if seed.kind == "new_code" else None)
        if key not in seen:
            seen.add(key)
            unique.append(seed)
    return unique, list(dict.fromkeys(warnings))
