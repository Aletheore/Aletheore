"""Change impact: what a change to a symbol, a file or a diff reaches, from the evidence a scan stored.

Everything here is static. It says who calls what and whether a signature changed; it does not say whether
behaviour changed, and an absent caller is not proof that none exists.
"""

import re
import subprocess  # nosec B404 - runs git with literal argument lists, never a shell
import tempfile
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from aletheore.call_edges.store import _EXT_LANG, MAX_STORED_EDGES, carried_note, stored_edges
from aletheore.code_locator import _files_changed_since_scan
from aletheore.dependents import dependents_of
from aletheore.diff_symbols import FileChange, _check_ref
from aletheore.git_exec import git_executable
from aletheore.scanner.cache_scope import LANGUAGE_BY_SUFFIX
from aletheore.scanner.graph import build_module_graph
from aletheore.signature_diff import find_changed_signatures
from aletheore.tests_for import candidate_tests, collected_test_rule
from aletheore.trace_evidence.query import traffic_for_endpoint
from aletheore.trace_evidence.store import TraceStoreError
from aletheore.trace_evidence.store import load as load_traces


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

def _split_target(raw: str, modules: dict[str, dict]) -> tuple[str, str]:
    """`FILE` or `FILE:SYMBOL`, where FILE may itself contain colons: the longest prefix that is a file in the scan wins. A
    target that matches no file comes back whole, so the error names exactly what was typed."""
    target = raw.replace("\\", "/")
    if target in modules:
        return target, ""
    for position in reversed([i for i, ch in enumerate(target) if ch == ":"]):
        if target[:position] in modules:
            return target[:position], target[position + 1:]
    return target, ""


def _target_seeds(modules: dict[str, dict], targets: Sequence[str]) -> list[Seed]:
    seeds: list[Seed] = []
    for target in targets:
        file, symbol = _split_target(target, modules)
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


def _owners(functions: list[dict]) -> list[dict | None]:
    """`owners[line]` is the innermost function containing that line (None outside every function; index 0 is unused). Painted once
    per file, larger functions first so nested ones overwrite them, which makes a hunk of any size O(its lines)."""
    top = max((f["end_line"] for f in functions), default=0)
    owners: list[dict | None] = [None] * (top + 2)
    order = sorted(enumerate(functions), key=lambda p: (p[1]["end_line"] - p[1]["start_line"], p[0]), reverse=True)
    for _index, fn in order:  # equal spans: the earlier function is painted last, so it wins, as it did with min()
        for line in range(max(fn["start_line"], 1), fn["end_line"] + 1):
            owners[line] = fn
    return owners


def _change_seeds(evidence: dict, repo: Path, change: FileChange, base_commit, head_commit) -> tuple[list[Seed], list[str]]:
    modules = _modules(evidence)
    seeds: list[Seed] = []
    warnings: list[str] = []
    old_path = change.old_path or change.path
    if not (_is_source(change.path) or _is_source(old_path)):
        endpoints = ((evidence.get('repository') or {}).get('api_endpoints') or {}).get('endpoints') or []
        contract_files = {e.get('file') for e in endpoints if e.get('framework') == 'openapi'}
        contract_files.update(ref for e in endpoints if e.get('framework') == 'openapi' for ref in e.get('contract_reference_files', []))
        if old_path in contract_files or change.path in contract_files:
            file = old_path if old_path in contract_files else change.path
            return [Seed(file, None, None, 'file', None)], ['Contract changes are reported at file level; operation-level changes are not determined.']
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

    owners = _owners(functions)
    for hunk in change.hunks:
        lo, hi = _hunk_range(hunk, side)
        lo = max(lo, 1)  # an insertion before the first line has no line 0 to report
        within = min(hi, len(owners) - 1)
        touched: dict[str, dict] = {}
        outside: list[int] = []  # the lowest and highest line outside every function
        for line in range(lo, within + 1):
            fn = owners[line]
            if fn is None:
                outside[:] = [line] if not outside else [outside[0], line]
            else:
                touched.setdefault(f"{fn['name']}:{fn['start_line']}", fn)
        if hi > within:  # past the last function in the file: all of it is outside
            first = max(lo, within + 1)
            outside[:] = [first if not outside else outside[0], hi]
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
            seeds.append(Seed(file, None, None, "new_code", (outside[0], outside[-1])))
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
        key = (seed.kind, seed.file, seed.symbol, seed.lines)
        if key not in seen:
            seen.add(key)
            unique.append(seed)
    return unique, list(dict.fromkeys(warnings))


# ---------------------------------------------------------------- the caller index and the walk

# Higher rank = weaker evidence. "exact" is a compiler-grade SCIP edge.
_CONFIDENCE_RANK = {"exact": 0, "resolved": 1, "inferred": 2}


def _weaker(a: str, b: str) -> str:
    return a if _CONFIDENCE_RANK.get(a, 2) >= _CONFIDENCE_RANK.get(b, 2) else b


class CallIndex:
    """Callers by `(callee file, callee qualified name)`, from the call-graph section a scan stored.

    A symbol with no edge may simply never be called, or be called in a way the graph could not resolve; the index
    cannot tell which, so callers read `available`, `truncated` and the coverage numbers before trusting an empty answer."""

    def __init__(self, section: dict | None):
        section = section or {}
        self.available: bool = bool(section.get("checked"))
        self.truncated: bool = bool(section.get("truncated"))
        self.languages: list[str] = list(section.get("languages") or [])
        self._callers: dict[tuple[str, str], list[dict]] = {}
        self._callees: dict[tuple[str, str], list[tuple[str, str]]] = {}  # the same edges, forward: what a symbol calls
        self._defs: dict[str, dict[int, str]] = {}
        if not self.available:
            return
        for edge in stored_edges(section):
            self._callers.setdefault((edge["callee_file"], edge["callee"]), []).append(
                {"caller_file": edge["caller_file"], "caller": edge["caller"], "line": edge["line"], "confidence": edge["confidence"]})
            self._callees.setdefault((edge["caller_file"], edge["caller"]), []).append((edge["callee_file"], edge["callee"]))
            self._defs.setdefault(edge["callee_file"], {}).setdefault(edge["callee_line"], edge["callee"])

    @classmethod
    def from_evidence(cls, evidence: dict) -> "CallIndex":
        return cls(((evidence or {}).get("repository") or {}).get("call_graph"))

    def callers_of(self, file: str, qual: str) -> list[dict]:
        return list(self._callers.get((file, qual), ()))

    def callers_matching(self, wanted_file) -> set[tuple[str, str]]:
        """Every `(file, symbol)` that makes a call and whose file satisfies `wanted_file`."""
        return {key for key in self._callees if wanted_file(key[0])}

    def reachable_from(self, sources: set[tuple[str, str]], depth: int) -> set[tuple[str, str]]:
        """The symbols `sources` reach within `depth` calls (the sources included): one forward pass for any number of
        questions of the form "can anything in `sources` reach this symbol"."""
        reached = set(sources)
        frontier = list(sources)
        for _hop in range(depth):
            following = []
            for key in frontier:
                for callee in self._callees.get(key, ()):
                    if callee not in reached:
                        reached.add(callee)
                        following.append(callee)
            if not following:
                break
            frontier = following
        return reached

    def qual_at(self, file: str, line: int) -> str | None:
        """The callee name defined on exactly `line` of `file`."""
        return self._defs.get(file, {}).get(line)

    def qual_in_range(self, file: str, start: int, end: int, name: str) -> str | None:
        """The qualified callee name `name` (bare, or `Class.name`) defined between `start` and `end`. A decorated function
        starts at its decorator in the scan but is defined on the `def` line below it."""
        for line, qual in sorted(self._defs.get(file, {}).items()):
            if start <= line <= end and (qual == name or qual.endswith("." + name)):
                return qual
        return None


def attach_quals(seeds: Sequence[Seed], index: CallIndex) -> list[Seed]:
    """Seeds with `qual` filled: the call graph's name for the function, else its bare name (it has no callers then)."""
    out = []
    for seed in seeds:
        if seed.symbol is None or seed.lines is None:
            out.append(seed)
            continue
        qual = index.qual_in_range(seed.file, seed.lines[0], seed.lines[1], seed.symbol)
        out.append(replace(seed, qual=qual or seed.symbol))
    return out


def walk_callers(index: CallIndex, seeds: Sequence[Seed], *, depth: int = 3, limit: int = 200) -> dict:
    """Callers of the seeds, breadth first, each listed once at its shortest distance. `confidence` is the weakest edge
    on the path; `seed` is the nearest seed it was reached from. `total_found` is exact within `depth`; `callers` is cut
    to `limit` (`truncated`) and `depth_capped` says callers exist beyond `depth`."""
    empty = {"callers": [], "total_found": 0, "truncated": False, "depth_reached": 0, "depth_capped": False, "available": index.available}
    if not index.available:
        return empty
    frontier: list[tuple[str, str, str, str]] = []  # (file, qual, confidence so far, nearest seed)
    seed_keys: set[tuple[str, str]] = set()
    for seed in seeds:
        if seed.qual is not None and (seed.file, seed.qual) not in seed_keys:
            seed_keys.add((seed.file, seed.qual))
            frontier.append((seed.file, seed.qual, "exact", f"{seed.file}:{seed.qual}"))
    found: dict[tuple[str, str], dict] = {}
    reached = 0
    capped = False
    for level in range(1, depth + 1):
        level_found: dict[tuple[str, str], dict] = {}
        for file, qual, confidence, seed_label in frontier:
            for edge in index.callers_of(file, qual):
                key = (edge["caller_file"], edge["caller"])
                if key in seed_keys or key in found:
                    continue
                strength = _weaker(confidence, edge["confidence"])
                current = level_found.get(key)
                if current is None or _CONFIDENCE_RANK[strength] < _CONFIDENCE_RANK[current["confidence"]]:
                    level_found[key] = {"file": edge["caller_file"], "symbol": edge["caller"], "depth": level,
                                        "call_site": f"{edge['caller_file']}:{edge['line']}", "via": f"{file}:{qual}",
                                        "confidence": strength, "seed": seed_label}
        if not level_found:
            break
        found.update(level_found)
        reached = level
        frontier = [(key[0], key[1], entry["confidence"], entry["seed"]) for key, entry in level_found.items()]
        if level == depth:
            capped = any((e["caller_file"], e["caller"]) not in found and (e["caller_file"], e["caller"]) not in seed_keys
                         for f, q, _c, _s in frontier for e in index.callers_of(f, q))
    ordered = sorted(found.values(), key=lambda e: (e["depth"], _CONFIDENCE_RANK[e["confidence"]], e["file"], e["call_site"], e["symbol"]))
    return {"callers": ordered[:limit], "total_found": len(ordered), "truncated": len(ordered) > limit, "depth_reached": reached,
            "depth_capped": capped, "available": True}


# ---------------------------------------------------------------- endpoints, tests, importers

_CHANGED_KINDS = ("symbol", "modified", "added", "removed")
DEFAULT_CANDIDATE_LIMIT = 25  # import and filename candidates are listed strongest first and cut here; the total is always counted


def _handler_matches(handler: str, qual: str) -> bool:
    return qual == handler or qual.endswith("." + handler)


def _handler_mapped(endpoint: dict) -> bool:
    """Whether the endpoint's handler is a plain function or method name a call-graph symbol can be matched to."""
    handler = endpoint.get("handler") or ""
    return endpoint.get('framework') != 'openapi' and bool(handler) and not endpoint.get("unresolved") and "#" not in handler and not handler.startswith("<") and handler != "unknown"


def _rails_handler_target(endpoint: dict, modules: dict[str, dict]) -> tuple[str, str] | None:
    """Resolve a conventional Rails controller/action only when the scan contains it."""
    if endpoint.get("framework") != "rails" or endpoint.get("unresolved"):
        return None
    handler, route_file = endpoint.get("handler") or "", endpoint.get("file") or ""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:/[A-Za-z_][A-Za-z0-9_]*)*#[A-Za-z_][A-Za-z0-9_]*", handler):
        return None
    parts = route_file.split("/")
    if "config" not in parts:
        return None
    prefix = parts[:parts.index("config")]
    controller, action = handler.split("#", 1)
    path = "/".join([*prefix, "app", "controllers", *controller.split("/")]) + "_controller.rb"
    module = modules.get(path)
    if not module or not any(fn.get("name") == action for fn in _functions(module)):
        return None
    return path, action


def affected_endpoints(evidence: dict, repo: Path, seeds: Sequence[Seed], walk: dict) -> list[dict]:
    """Endpoints whose handler is a changed symbol (`via` "changed") or is reached by the caller walk ("caller", with the
    walk's depth). An endpoint whose handler cannot be matched to a symbol (Rails `users#show`, a lambda, an unresolved
    row) is listed as `handler_mapped: false` when it sits in an affected file, never dropped, so the reach is not
    understated. `observed_traffic` is the ingested traces' view of the endpoint, or None."""
    endpoints = [e for e in (((evidence.get("repository") or {}).get("api_endpoints") or {}).get("endpoints") or []) if not e.get("is_test")]
    changed = {(s.file, s.qual) for s in seeds if s.qual is not None and s.kind in _CHANGED_KINDS}
    reached = [(c["file"], c["symbol"], c["depth"]) for c in walk.get("callers", [])]
    affected_files = {s.file for s in seeds} | {file for file, _q, _d in reached}
    stored, loaded = None, False
    entries = []
    modules = _modules(evidence)
    for index, endpoint in enumerate(endpoints):
        handler = endpoint.get("handler") or ""
        file = endpoint.get("file")
        target = _rails_handler_target(endpoint, modules)
        mapped = _handler_mapped(endpoint) or target is not None
        handler_file, match_handler = target if target else (file, handler)
        via, depth = None, None
        if mapped:
            if any(f == handler_file and _handler_matches(match_handler, q) for f, q in changed):
                via, depth = "changed", 0
            else:
                depths = [d for f, q, d in reached if f == handler_file and _handler_matches(match_handler, q)]
                if depths:
                    via, depth = "caller", min(depths)
            if via is None and target and any(seed.file == file for seed in seeds):
                # Route declarations and Rails controller methods live in
                # different files; editing the former can change the route.
                via, depth = "route file", 0
        elif file in affected_files or affected_files.intersection(endpoint.get('contract_reference_files', [])):
            via = "same file"
        if via is None:
            continue
        if not loaded:
            try:
                stored = load_traces(repo)
            except TraceStoreError:
                stored = None
            loaded = True
        entries.append({"method": endpoint.get("method"), "path": endpoint.get("path"), "file": file, "line": endpoint.get("line"),
                        "handler": handler, "handler_file": handler_file if target else None,
                        "framework": endpoint.get("framework"), "confidence": endpoint.get("confidence"), "note": endpoint.get("note"),
                        **({'contract_reference_files': endpoint['contract_reference_files']} if endpoint.get('contract_reference_files') else {}),
                        "via": via, "depth": depth, "handler_mapped": mapped,
                        "observed_traffic": traffic_for_endpoint(stored, evidence, f"repository.api_endpoints.endpoints[{index}]")})
    order = {"changed": 0, "route file": 1, "caller": 2, "same file": 3}
    return sorted(entries, key=lambda e: (order[e["via"]], e["depth"] if e["depth"] is not None else 0, e["path"] or "", e["method"] or ""))


def affected_tests(evidence: dict, repo: Path, seeds: Sequence[Seed], walk: dict, *, depth: int = 3,
                   candidate_limit: int | None = DEFAULT_CANDIDATE_LIMIT) -> dict:
    """Tests that reach the change through the call graph (`by_call_path`, with their depth), then the import and filename
    candidates from `tests_for` that the call graph did not already show (`candidates`), then changed and reached symbols
    with no test reaching them within `depth` (`untested`). A call path is not coverage: it says a test can reach the code.
    `candidates` is cut to `candidate_limit` (None lists all), strongest first, with `candidates_total` exact."""
    index = CallIndex.from_evidence(evidence)
    is_test = collected_test_rule(repo)
    by_call_path = [{"file": c["file"], "symbol": c["symbol"], "depth": c["depth"], "seed": c.get("seed")}
                    for c in walk.get("callers", []) if is_test(c["file"])]
    found_files = {t["file"] for t in by_call_path}

    candidates: list[dict] = []
    seen = set(found_files)
    for file in sorted({s.file for s in seeds if not is_test(s.file)}):
        high, lower = candidate_tests(evidence, file, repo, is_test)
        for tier, basis in ((high, "imports the changed file, or is named for it"), (lower, "imports it only through other files")):
            for test in tier:
                if test not in seen:
                    seen.add(test)
                    candidates.append({"file": test, "basis": basis})

    considered: list[tuple[str, str, str]] = []
    for seed in seeds:
        if seed.kind in ("symbol", "modified", "added") and seed.qual is not None and not is_test(seed.file):
            considered.append((seed.file, seed.qual, "changed"))
    for caller in walk.get("callers", []):
        if not is_test(caller["file"]):
            considered.append((caller["file"], caller["symbol"], "caller"))
    # One forward pass from every test function answers "does a test reach this symbol within `depth` calls" for all of them.
    tested = index.reachable_from(index.callers_matching(is_test), depth)
    untested = [{"file": file, "symbol": qual, "kind": kind}
                for file, qual, kind in dict.fromkeys(considered) if (file, qual) not in tested]
    shown = candidates if candidate_limit is None else candidates[:candidate_limit]
    return {"by_call_path": by_call_path, "candidates": shown, "candidates_total": len(candidates),
            "candidates_truncated": len(shown) < len(candidates), "untested": untested}


def importers_not_reached(evidence: dict, seeds: Sequence[Seed], walk: dict) -> list[dict]:
    """Files that directly import a changed file but were not reached through a call edge and are not themselves changed.
    The fallback for dynamic dispatch and for languages whose call graph is thin: "imports it", not "calls it"."""
    modules = _modules(evidence)
    reached = {c["file"] for c in walk.get("callers", [])} | {s.file for s in seeds}
    out: list[dict] = []
    seen: set[str] = set()
    # `new_code` seeds count: lines outside any function (a constant, a class body, an import) in a file the scan knows are a
    # change to what the file exposes, and its importers are the only reach the call graph can offer for them. A brand-new
    # file is not in the scan at the diff's start, so it falls out below.
    for file in sorted({s.file for s in seeds}):
        if file not in modules:
            continue
        _all, direct = dependents_of(evidence, file)
        for dependent in sorted(direct):
            if dependent not in reached and dependent not in seen:
                seen.add(dependent)
                out.append({"file": dependent, "imports": file, "basis": "imports a changed file; not shown to call it"})
    return out


# ---------------------------------------------------------------- signature changes

def referenced_by(evidence: dict, repo: Path, seeds: Sequence[Seed], *, limit: int = 200) -> dict | None:
    """One hop of references into what changed, from the code graph index: the classes that inherit from a changed class
    (`subclasses`) and the code that names a changed symbol as a type or hands it on as a value (`type_and_value_users`).
    They are not callers, so the caller walk does not follow them and the risk level does not count them; they are where a
    changed signature, base class or type can still break things. None when the index cannot answer for this scan."""
    from aletheore.code_graph.source import ref_edges_for

    wanted: dict[str, set[str] | None] = {}
    for s in seeds:
        if s.kind in ("added", "new_code"):
            continue
        if s.qual:
            cur = wanted.setdefault(s.file, set())
            if cur is not None:
                cur.add(s.qual)
        elif s.kind == "file":
            wanted[s.file] = None       # the whole file: every reference into it from elsewhere
    if not wanted:
        return {"subclasses": [], "type_and_value_users": [], "total": 0, "truncated": False}
    edges = ref_edges_for(evidence, repo, sorted(wanted))
    if edges is None:
        return None
    rows: dict[tuple, dict] = {}
    for e in edges:
        quals = wanted.get(e["callee_file"], set())
        if quals is not None and e["callee"] not in quals:
            continue
        if quals is None and e["caller_file"] == e["callee_file"]:
            continue
        key = (e["caller_file"], e["caller"], e["kind"], e["callee_file"], e["callee"])
        row = rows.get(key)
        if row is None:
            rows[key] = {"file": e["caller_file"], "symbol": e["caller"], "line": e["line"], "kind": e["kind"],
                         "target": f"{e['callee_file']}:{e['callee']}", "confidence": e["confidence"], "sites": 1}
        else:
            row["sites"] += 1
            row["line"] = min(row["line"], e["line"])
    ordered = sorted(rows.values(), key=lambda r: (r["kind"] != "inherits", r["file"], r["line"], r["symbol"]))
    subclasses = [r for r in ordered if r["kind"] == "inherits"]
    users = [r for r in ordered if r["kind"] != "inherits"]
    return {"subclasses": subclasses[:limit], "type_and_value_users": users[:limit], "total": len(ordered),
            "truncated": len(subclasses) > limit or len(users) > limit}


def _git_output(repo: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(  # nosec B603 - git_executable() is an absolute path; arguments are literals plus a validated ref
            [git_executable(), "-C", str(repo), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def signature_changes(repo: Path, changes: Sequence[FileChange], base_ref: str | None) -> tuple[list[dict], int]:
    """Functions whose parameters changed incompatibly (the existing `signature_diff` rule), and how many changed files
    could not be compared (the old version could not be read, or a version did not parse). Added and deleted files are
    not failures: there is nothing to compare. The old text is HEAD's (working-tree diff) or the merge base's (a
    `base...HEAD` diff); the new text is the working file or HEAD's. Both go to temporary directories under the same
    relative path, so a renamed file compares under one name."""
    old_ref, new_ref = "HEAD", None
    if base_ref is not None:
        _check_ref(base_ref)
        old_ref, new_ref = (_git_output(repo, "merge-base", base_ref, "HEAD") or base_ref).strip(), "HEAD"
    skipped = 0
    compared: list[str] = []
    with tempfile.TemporaryDirectory() as old_dir, tempfile.TemporaryDirectory() as new_dir:
        for change in changes:
            if change.status not in ("modified", "renamed") or not _is_source(change.path):
                continue
            old_text = _git_output(repo, "show", f"{old_ref}:{change.old_path or change.path}")
            if new_ref is None:
                try:
                    new_text = (Path(repo) / change.path).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    new_text = None
            else:
                new_text = _git_output(repo, "show", f"{new_ref}:{change.path}")
            if old_text is None or new_text is None:
                skipped += 1
                continue
            for directory, text in ((old_dir, old_text), (new_dir, new_text)):
                base = Path(directory).resolve()
                target = (base / change.path).resolve()
                if not target.is_relative_to(base):
                    raise ImpactError(f"{change.path!r}: path escapes temporary comparison directory")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
            compared.append(change.path)
        if not compared:
            return [], skipped
        old_modules, _graph, old_bad = build_module_graph(Path(old_dir))
        new_modules, _graph, new_bad = build_module_graph(Path(new_dir))
    unparsed = {item.get("path") for item in list(old_bad) + list(new_bad)} & set(compared)
    skipped += len(unparsed)
    entries = find_changed_signatures({"repository": {"modules": old_modules}}, {"repository": {"modules": new_modules}})
    return [{**entry, "backward_compatible": False} for entry in entries if entry["file"] not in unparsed], skipped


# ---------------------------------------------------------------- coverage and risk

# The two attention thresholds were fitted on 180 real changes from three repositories (benchmarks/change-impact/RESULTS.md): the file's
# churn-and-size risk score and the number of callers reached, each against "was the changed file fixed again within 180 days". The level
# was then scored on a fresh sample of 180 other changes with the thresholds frozen: AUC 0.65 (interval 0.58 to 0.73), and 35%, 50% and
# 69% of the low, medium and high changes were fixed again. The first version of the level scored 0.54 on a comparable sample. The severity
# floors and the resolved-rate floor are stated judgements, not fitted: the outcome says nothing about impact.
RISK_THRESHOLDS = {"file_risk_medium": 0.6, "file_risk_high": 0.9, "size_medium": 5, "size_large": 30, "callers_medium": 20, "callers_high": 100, "resolved_rate_min": 0.5}
# Measured later-traced-fix rate by lines added (1,560 changes from 11 repositories): a later fix that rewrote lines this change introduced.
CHANGE_SIZE_RATES = {"small": 0.046, "medium": 0.105, "large": 0.172}
RISK_CALIBRATION = ("two separate signals, because they predict different outcomes and blending them was worse for both. The level (file risk "
                    "banded at 0.6 and 0.9, plus severity floors) predicts that the file is fixed again within 180 days: cuts fitted on 360 changes from "
                    "three repositories; on 240 fresh changes AUC 0.68 (20% of low, 45% of medium, 63% of high fixed again), and on 960 changes "
                    "from eight other repositories the raw score alone 0.77. The change size (lines added; small under 5, large from 30) predicts "
                    "that a later fix rewrites this change's own lines, traced by git blame: AUC 0.71 on 960 changes from eight repositories and "
                    "0.63 on 600 held-out ones; 4.6%, 10.5% and 17.2% of small, medium and large changes were traced to a fix. Callers reached "
                    "predict neither; severity floors (incompatible signature, observed traffic, very wide reach) are not calibrated and only "
                    "raise the level")


def seed_languages(seeds: Sequence[Seed]) -> list[str]:
    """The call-graph extractor languages of the seeds' files, in first-seen order (JavaScript counts as typescript)."""
    out: list[str] = []
    for seed in seeds:
        language = _EXT_LANG.get(Path(seed.file).suffix.lower())
        if language and language not in out:
            out.append(language)
    return out


def coverage_summary(evidence: dict, languages: Sequence[str]) -> dict:
    """What the call graph could and could not see, so an empty or short caller list is read for what it is. The resolved
    rate of a language is the share of its call sites (outside calls into other packages) that resolved to one definition."""
    section = ((evidence or {}).get("repository") or {}).get("call_graph") or {}
    if not section.get("checked"):
        reason = section.get("reason") or "this scan has no call graph"
        return {"call_graph_available": False, "edges": None, "unresolved": None, "external": None, "call_sites": None,
                "truncated": False, "failed_languages": [], "by_language": {},
                "warnings": [f"the call graph was not computed ({reason}): callers could not be listed, so an empty list means nothing"]}
    stats = section.get("stats") or {}
    raw = stats.get("by_language")
    by_language: dict[str, dict] = {}
    warnings: list[str] = []
    for language in languages:
        row = (raw or {}).get(language)
        if not row:
            continue
        reachable = row["call_sites"] - row["external"]
        rate = round((reachable - row["unresolved"]) / reachable, 2) if reachable > 0 else None
        by_language[language] = {"edges": row["edges"], "unresolved": row["unresolved"], "resolved_rate": rate}
        if rate is not None and rate < RISK_THRESHOLDS["resolved_rate_min"]:
            warnings.append(f"{language}: only {round(rate * 100)}% of call sites resolved to a definition; callers are likely under-reported")
    if raw is None and languages:
        warnings.append("per-language call-graph stats are not in this scan; rescan to see how much of each language resolved")
    if section.get("truncated"):
        warnings.append(f"the call graph hit its {MAX_STORED_EDGES:,}-edge cap, so some callers may be missing")
    failed = sorted(section.get("failed_languages") or [])
    if failed:
        warnings.append(f"call-edge extraction failed for {', '.join(failed)}: its callers are missing, not absent")
    return {"call_graph_available": True, "edges": stats.get("edges"), "unresolved": stats.get("unresolved"),
            "external": stats.get("external"), "call_sites": stats.get("call_sites"), "truncated": bool(section.get("truncated")),
            "failed_languages": failed, "by_language": by_language, "warnings": warnings}


def _file_risk_scores(evidence: dict) -> dict[str, float]:
    """The scan's churn-and-size risk score per file: the high-risk list (score of 0.8 or more) and the hotspot list, highest wins."""
    git = (evidence or {}).get("git") or {}
    scores: dict[str, float] = {}
    for entry in [*(git.get("high_risk_files") or []), *(git.get("hotspots") or [])]:
        if entry.get("path") is not None and entry.get("risk_score") is not None:
            scores[entry["path"]] = max(scores.get(entry["path"], 0.0), float(entry["risk_score"]))
    return scores


def risk_summary(result: dict, evidence: dict) -> dict:
    """The level is the higher of two things. **The file band**: the highest churn-and-size risk score among the changed files, banded at
    the calibrated cuts (0 low, 1 medium, 2 high); the raw score is returned too. **Severity floors**: an incompatible signature change,
    an endpoint with observed traffic, a dropped column that code still uses, or a very wide reach raise the level, never lower it. Signals with no calibrated signal (callers
    below the floors, untested symbols, thin or missing call-graph coverage) are `notes` or nothing: they never move the level."""
    reasons: list[dict] = []
    notes: list[str] = []
    callers = (result.get("callers") or {}).get("total_found", 0)
    changed_files = sorted({c["file"] for c in result.get("changed") or []})
    scores = _file_risk_scores(evidence)
    scored = [(f, scores[f]) for f in changed_files if f in scores]
    top = max(scored, key=lambda p: p[1]) if scored else None
    attention = 0
    if top and top[1] >= RISK_THRESHOLDS["file_risk_medium"]:
        attention = 2 if top[1] >= RISK_THRESHOLDS["file_risk_high"] else 1
        reasons.append({"kind": "attention", "tier": ("medium", "high")[attention - 1],
                        "text": f"{top[0]} is among this repository's riskiest files by churn and size (score {top[1]:.2f}; medium from "
                                f"{RISK_THRESHOLDS['file_risk_medium']:.2f}, high from {RISK_THRESHOLDS['file_risk_high']:.2f})"})

    floor = 0  # 0 none, 1 medium, 2 high
    if callers > RISK_THRESHOLDS["callers_high"]:
        floor = 2
        reasons.append({"kind": "severity", "tier": "high", "text": f"very wide reach: {callers} callers (more than {RISK_THRESHOLDS['callers_high']})"})
    elif callers > RISK_THRESHOLDS["callers_medium"]:
        floor = max(floor, 1)
        reasons.append({"kind": "severity", "tier": "medium", "text": f"wide reach: {callers} callers (more than {RISK_THRESHOLDS['callers_medium']})"})
    if result.get("signature_changes"):
        floor = 2
        reasons.append({"kind": "severity", "tier": "high", "text": "a changed function signature is incompatible with its existing callers"})
    for endpoint in result.get("endpoints") or []:
        if (endpoint.get("observed_traffic") or {}).get("observed"):
            floor = 2
            reasons.append({"kind": "severity", "tier": "high", "text": f"endpoint {endpoint.get('method')} {endpoint.get('path')} has observed traffic"})

    for column in result.get("dropped_columns") or []:
        if column["used"]:
            floor = 2
            reasons.append({"kind": "severity", "tier": "high",
                            "text": f"column {column['table']}.{column['column']} is dropped or renamed, but code still uses it"})

    untested = (result.get("tests") or {}).get("untested") or []
    if untested:
        notes.append(f"{len(untested)} changed or reached symbols have no test reaching them")
    coverage = result.get("coverage") or {}
    if not coverage.get("call_graph_available", True):
        notes.append("the call graph is not available, so callers were not computed and the level rests on the file alone")
    elif coverage.get("warnings"):
        notes.append("call graph coverage is thin for what this change involves (see limits); callers are likely under-reported")
    rank = {"high": 0, "medium": 1}
    reasons.sort(key=lambda r: rank[r["tier"]])
    added = result.get("lines_added")
    size = None
    if added is not None:
        band = "large" if added >= RISK_THRESHOLDS["size_large"] else "medium" if added >= RISK_THRESHOLDS["size_medium"] else "small"
        size = {"lines_added": added, "band": band, "later_traced_fix_rate": CHANGE_SIZE_RATES[band]}
    return {"level": ("low", "medium", "high")[max(attention, floor)], "file_risk": ({"file": top[0], "score": top[1]} if top else None),
            "change_size": size, "reasons": reasons, "notes": notes, "thresholds": dict(RISK_THRESHOLDS), "calibration": RISK_CALIBRATION}


# ---------------------------------------------------------------- the orchestrator

_STATIC_LIMIT = ("static evidence: behaviour change is not inferred, and an absent caller is not proof that none exists "
                 "(dynamic dispatch, reflection, callbacks and other repositories are invisible to it)")


def _commit(repo: Path, ref: str) -> str | None:
    out = _git_output(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return out.strip() if out else None


def _diff_commits(repo: Path, base_ref: str | None) -> tuple[str | None, str | None]:
    """(base commit, head commit) as `scan_side` wants them: base None for a working-tree diff, else the merge base."""
    head = _commit(repo, "HEAD")
    if base_ref is None:
        return None, head
    _check_ref(base_ref)
    merge_base = _git_output(repo, "merge-base", base_ref, "HEAD")
    return (merge_base.strip() if merge_base else _commit(repo, base_ref)), head


def _dropped_columns(repo: Path, changes: Sequence[FileChange], base_ref: str | None, limit: int) -> tuple[list[dict], list[str]]:
    """The columns the diff drops, with the code that still uses them. A failure here is a limit, never an error."""
    from aletheore.column_use import READ_SUFFIXES, dropped_column_uses

    try:
        found = dropped_column_uses(repo, changes)
    except Exception as exc:  # this step is an addition to the report and must not cost the rest of it
        return [], [f"dropped columns were not checked: {type(exc).__name__}: {exc}"]
    limits = found["limits"]
    for column in found["columns"]:
        column["used_total"] = len(column["used"])
        column["used"] = column["used"][:limit]
    edited = (_git_output(repo, "status", "--porcelain") or "").splitlines() if found["columns"] and base_ref is not None else []
    if any(line.strip().strip('"').endswith(READ_SUFFIXES) for line in edited):
        limits = [*limits, "column uses were read from the files on disk, which have uncommitted edits"]
    return found["columns"], limits


def change_impact(evidence: dict, repo: Path, *, targets: Sequence[str] = (), changes: Sequence[FileChange] | None = None,
                  base_ref: str | None = None, depth: int = 3, limit: int = 200,
                  candidate_limit: int | None = DEFAULT_CANDIDATE_LIMIT, check_columns: bool = False) -> dict:
    """What a change reaches: symbols/files named in `targets`, or the parsed diff in `changes` (`base_ref` is the ref the
    diff was taken against, None for the working tree). Raises ImpactError for neither or both, or an unknown target.
    `check_columns` also looks for code that uses a column the diff drops; without it, `dropped_columns` is None."""
    if bool(targets) == (changes is not None):
        raise ImpactError("give targets (FILE or FILE:SYMBOL) or a diff, not neither or both")
    repo = Path(repo)
    base_commit, head_commit = _diff_commits(repo, base_ref) if changes is not None else (None, None)
    seeds, notes = resolve_seeds(evidence, repo, targets=targets, changes=changes, base_commit=base_commit, head_commit=head_commit)
    index = CallIndex.from_evidence(evidence)
    seeds = attach_quals(seeds, index)
    walk = walk_callers(index, seeds, depth=depth, limit=limit)
    endpoints = affected_endpoints(evidence, repo, seeds, walk)
    observed_calls = []
    try:
        observed_store = load_traces(repo)
    except TraceStoreError:
        observed_store = None
    if observed_store is not None:
        affected_symbols = {(seed.file, value) for seed in seeds for value in (seed.qual, seed.symbol) if value}
        affected_symbols.update((caller.get("file"), caller.get("symbol")) for caller in walk.get("callers", []))
        observed_calls = [edge for edge in observed_store.get("observed_call_edges", [])
                          if (edge.get("from", {}).get("file"), edge.get("from", {}).get("symbol")) in affected_symbols
                          or (edge.get("to", {}).get("file"), edge.get("to", {}).get("symbol")) in affected_symbols]
    http_evidence = (evidence.get("repository") or {}).get("http_clients") or {}
    affected_route_keys = {(e.get("file"), e.get("line"), e.get("path"), e.get("method")) for e in endpoints}
    http_clients = [link for link in http_evidence.get("matches", [])
                    if (link.get("endpoint_file"), link.get("endpoint_line"), link.get("endpoint_path"), link.get("endpoint_method")) in affected_route_keys]
    websocket_clients = [link for link in http_evidence.get("websocket_matches", [])
                         if (link.get("endpoint_file"), link.get("endpoint_line"), link.get("endpoint_path"), link.get("endpoint_method")) in affected_route_keys]
    protocol_evidence = (evidence.get("repository") or {}).get("api_protocol_clients") or {}
    grpc_clients = [link for link in protocol_evidence.get("grpc_matches", [])
                    if any(endpoint.get("file") == link.get("contract_file") and endpoint.get("line") == link.get("contract_line") for endpoint in endpoints)]
    graphql_clients = [link for link in protocol_evidence.get("graphql_matches", [])
                       if any(endpoint.get("file") == link.get("contract_file") and endpoint.get("line") == link.get("contract_line") for endpoint in endpoints)]
    tests = affected_tests(evidence, repo, seeds, walk, depth=depth, candidate_limit=candidate_limit)
    importers = importers_not_reached(evidence, seeds, walk)
    references = referenced_by(evidence, repo, seeds, limit=limit)
    signatures, skipped = signature_changes(repo, changes, base_ref) if changes else ([], 0)
    coverage = coverage_summary(evidence, seed_languages(seeds))

    limits = [_STATIC_LIMIT, *notes]
    carried = carried_note(evidence)
    if carried:
        limits.append(carried)
    if not http_evidence.get("checked"):
        limits.append("HTTP client-to-route matches are unavailable; rescan to collect them")
    elif not http_evidence.get("routes_checked"):
        limits.append("HTTP client-to-route matches are unavailable because endpoint mapping was disabled")
    else:
        limits.append("HTTP client links are static path matches; service identity and runtime execution are not established")
    http_coverage = http_evidence.get("coverage") or {}
    if http_coverage.get("skipped_files"):
        limits.append(f"HTTP client analysis was partial for {len(http_coverage['skipped_files'])} files")
    if http_coverage.get("unresolved_calls"):
        limits.append(f"{len(http_coverage['unresolved_calls'])} HTTP calls have unresolved URLs or methods")
    if ((evidence.get("repository") or {}).get("api_endpoints") or {}).get("truncated"):
        limits.append("endpoint mapping was truncated; some HTTP links may be missing")
    if ((evidence.get("repository") or {}).get("api_endpoints") or {}).get("unresolved_includes"):
        limits.append("some route includes could not be resolved; HTTP links may be missing")
    if websocket_clients:
        limits.append("WebSocket client links are static path candidates; origin and runtime connection are unverified")
    if grpc_clients:
        limits.append("gRPC client links are inferred from generated method names; receiver binding and runtime service identity are unverified")
    if graphql_clients:
        limits.append("GraphQL client links match selected root fields to schema contracts; client execution and resolver binding are unverified")
    if index.available:
        silent = [f"{s.file}:{s.symbol}" for s in seeds
                  if s.kind in ("symbol", "modified", "removed") and s.qual and not index.callers_of(s.file, s.qual)]
        if silent:
            shown = ", ".join(silent[:10]) + (f" and {len(silent) - 10} more" if len(silent) > 10 else "")
            limits.append(f"no callers are known for {shown}: they may be uncalled, or called in a way the call graph does not resolve")
    if walk["truncated"]:
        limits.append(f"the caller list was cut to {limit} of {walk['total_found']}; raise --limit to see more")
    if tests["candidates_truncated"]:
        hidden = tests["candidates_total"] - len(tests["candidates"])
        limits.append(f"{hidden} more candidate tests (they import the changed file only through other files, or by filename) "
                      "are not listed; `aletheore impact --candidates 0` lists them all")
    if walk["depth_capped"]:
        limits.append(f"callers exist beyond depth {depth}; raise --depth to follow them")
    impact_modules = _modules(evidence)
    unmapped = sum(1 for e in ((evidence.get("repository") or {}).get("api_endpoints") or {}).get("endpoints") or [] if not e.get("is_test")
                   if not _handler_mapped(e) and _rails_handler_target(e, impact_modules) is None)
    if unmapped:
        limits.append(f"{unmapped} endpoints in this repository have a handler that could not be mapped to a symbol, "
                      "so the call graph cannot say whether they are reached")
    if skipped:
        limits.append(f"{skipped} changed files could not be compared for signature changes")
    limits.extend(w for w in coverage["warnings"] if w not in limits)
    columns, column_limits = _dropped_columns(repo, changes, base_ref, limit) if changes and check_columns else ([] if check_columns else None, [])
    limits.extend(column_limits)

    result = {"changed": [{**asdict(s), "lines": list(s.lines) if s.lines else None} for s in seeds], "callers": walk,
              "importers": importers, "endpoints": endpoints, "http_clients": http_clients,
              "websocket_clients": websocket_clients,
              "grpc_clients": grpc_clients,
              "graphql_clients": graphql_clients,
              "observed_calls": observed_calls[:limit], "observed_calls_total": len(observed_calls),
              "observed_calls_truncated": len(observed_calls) > limit, "tests": tests,
              "referenced_by": references,
              "signature_changes": signatures, "dropped_columns": columns, "coverage": coverage, "limits": limits,
              "lines_added": sum(h.new_len for c in changes for h in c.hunks) if changes is not None else None}
    if not seeds:
        result["message"] = "no changed source files in this diff, so there is nothing to trace"
    result["risk"] = risk_summary(result, evidence)
    return result
