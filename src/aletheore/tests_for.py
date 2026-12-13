"""`aletheore tests-for <file>`: every test file that actually exercises a file, so an agent can run those test
files instead of the whole suite. Combines three independent signals as one complete answer with a trust footer:

1. import graph - test files that import the file, directly or through other imports (same transitive walk as
   `dependents`, filtered to paths that look like tests).
2. naming convention - test_<name>.py / <name>_test.py / <name>.test.* / <name>.spec.* for the file's own name,
   found even when nothing imports the file directly (pytest fixtures, monkeypatching, and parametrized
   decorators commonly exercise a module without a static import of it).
3. resolved call path - test files whose functions call into a symbol defined in the file, directly or through a
   bounded chain of resolved call edges (`call_edges`), depth-limited. A language with no call edges falls back
   to the two signals above, and the report says which of the two happened instead of implying there are no
   callers.
"""

from __future__ import annotations

import difflib
import re
from datetime import datetime
from pathlib import Path, PurePosixPath

from aletheore.call_edges.store import language_for, stored_edges
from aletheore.scope_filter import ignored_test_patterns, resolve_target

DEFAULT_CALL_DEPTH = 2
"""Hops of resolved call edges followed when looking for a test that calls into the target file. Two keeps the
measured precision (a third hop added recall but cost precision on the click benchmark), and `--call-depth`
raises it when a caller chain is longer."""

# What counts as a test file here is a *name a runner collects*: test_x.py, x_test.go, x.test.ts, x_spec.rb,
# FooTest.java. It used to also count anything under a tests/-style directory, anything named for conftest,
# and anything under testdata/ - but those are support code and fixtures the runner never collects (pytest
# loads conftest.py and test_* files only; helpers under tests/ are neither), so on the tests-for benchmark
# the selection came out larger than the whole collected suite on five of seven pinned repositories
# (benchmarks/tests-for/RESULTS.md) and the "share of the suite" could not be read at face value. `__tests__/`
# stays a directory rule because Jest's testMatch collects every file in it, helpers included.
_TEST_PATH = re.compile(
    r"(^|/)__tests__/|_test\.|_spec\.|\.test\.|\.spec\.|(^|/)test_[^/]*$"
    # PascalCase test files and test projects: FooTests.cs, FooTest.java, UnitTests/, Foo.Tests/
    r"|[A-Za-z0-9]Tests?\.(?:cs|java|kt|kts|php|scala|swift)$|(^|/)[\w.\-]*Tests?/"
)
_EXT = re.compile(r"\.[A-Za-z0-9]+$")


class TestsForError(Exception):
    """The request cannot be answered (unknown file); the message is what the user should see."""

    # Starts with "Test", pytest's default class-collection prefix - this stops it being probed as a test class
    # (it has no no-args __init__ pytest could use anyway, but this keeps the warning out of a clean test run).
    __test__ = False


def _is_test_path(path: str) -> bool:
    directories = path.split("/")[:-1]
    # testdata/ holds fixtures in every ecosystem measured here, and Go ignores the directory outright, so
    # even a collectable-looking name in it (testdata/foo_test.go) is never run as a test.
    if "testdata" in directories:
        return False
    # `go list ./...` ignores directories starting with "." or "_", so a _test.go file under one is never
    # collected either. Scoped to Go paths: pytest happily collects a test_x.py under _helpers/.
    if path.endswith(".go") and any(part.startswith((".", "_")) for part in directories):
        return False
    return bool(_TEST_PATH.search(path))


class CallGraphIndex:
    """Resolved call edges, reversed, so a test file can be found from the symbols a file defines.

    Built once and reused: `tests-for --since` asks about many files at once, and decoding a section of up to
    150k edges per file would dominate the run. `state()` says whether the signal is usable for one file at all,
    so a language without edges reads as "not measured", never as "nothing calls this".
    """

    def __init__(self, section: dict | None):
        self.section = section or {}
        self.checked = bool(self.section.get("checked"))
        self.languages = set(self.section.get("languages") or [])
        self.failed = set(self.section.get("failed_languages") or [])
        self._callers: dict[tuple[str, str], set[tuple[str, str]]] = {}
        self._symbols: dict[str, set[str]] = {}
        if not self.checked:
            return
        for edge in stored_edges(self.section):
            caller = (edge["caller_file"], edge["caller"])
            callee = (edge["callee_file"], edge["callee"])
            # A symbol is "defined" in the file that holds the edge's caller or callee entry; both are indexed so a
            # file whose only edges are outgoing still has symbols to start from.
            self._symbols.setdefault(caller[0], set()).add(caller[1])
            self._symbols.setdefault(callee[0], set()).add(callee[1])
            self._callers.setdefault(callee, set()).add(caller)

    def state(self, target: str) -> str:
        """ok | skipped | unsupported | failed | no-edges: why the call signal is or is not usable for `target`."""
        if not self.checked:
            return "skipped"
        language = language_for(target)
        if language is None:
            return "unsupported"
        if language in self.failed:
            return "failed"
        if language not in self.languages:
            return "no-edges"
        return "ok"

    def tests_reaching(self, target: str, depth: int) -> dict[str, int]:
        """Test files whose functions call into a symbol defined in `target`, with the shortest hop count.

        Depth 1 is a test function that calls into the file itself. Higher depths follow callers of callers, which
        is how a test that goes through a helper is still found - and also where the precision starts to drop.
        """
        if depth < 1 or self.state(target) != "ok":
            return {}
        frontier = {(target, symbol) for symbol in self._symbols.get(target, ())}
        seen = set(frontier)
        found: dict[str, int] = {}
        for hop in range(1, depth + 1):
            following: set[tuple[str, str]] = set()
            for node in frontier:
                for caller in self._callers.get(node, ()):
                    if caller in seen:
                        continue
                    seen.add(caller)
                    following.add(caller)
                    if caller[0] != target and _is_test_path(caller[0]):
                        found.setdefault(caller[0], hop)
            if not following:
                break
            frontier = following
        return found


def call_graph_index(evidence: dict) -> CallGraphIndex:
    """The scan's stored call graph as a reusable index (empty when the scan skipped it)."""
    return CallGraphIndex(((evidence.get("repository") or {}).get("call_graph")) or {})


def _direct_importers(by_path: dict, target: str) -> set[str]:
    return {p for p in (by_path[target].get("imported_by") or []) if p != target}


def _transitive_importers(by_path: dict, target: str) -> list[str]:
    """Every module that imports `target`, directly or through other imports - same walk as `dependents`.

    Measured against a real call-tracer oracle (which test files actually execute a function from the target
    file, not just import something that imports it) on click/marshmallow/attrs/rich: the transitive walk alone
    has perfect recall but terrible precision (as low as 0.06) - a package's own `__init__.py` is both imported
    by nearly every test file AND imports the target, so almost the whole test suite becomes a "transitive
    importer" of almost everything. No fixed depth cap or fan-in cutoff tested fixed this uniformly across repos
    (different repos need different thresholds), so `tests_for_report` reports this set separately, clearly
    labeled as lower-confidence, instead of silently blending it into one undifferentiated list.
    """
    direct = _direct_importers(by_path, target)
    seen = set(direct)
    queue = sorted(direct)
    while queue:
        for dep in by_path.get(queue.pop(), {}).get("imported_by") or []:
            if dep != target and dep not in seen:
                seen.add(dep)
                queue.append(dep)
    return sorted(seen)


def _matches_naming_convention(target_stem: str, path: str) -> bool:
    name = PurePosixPath(path).name
    without_ext = _EXT.sub("", name)
    return without_ext in (f"test_{target_stem}", f"{target_stem}_test", f"{target_stem}.test", f"{target_stem}.spec")


def _files_changed_since_scan(repo_path: Path, paths: list[str], scanned_at: object) -> list[str] | None:
    """Files whose mtime is later than the scan, so a stale answer can say so. None when the scan time is missing
    or unreadable: "nothing changed" and "could not check" must never look the same."""
    try:
        scan_time = datetime.fromisoformat(str(scanned_at)).timestamp()
    except ValueError:
        return None
    changed = []
    for rel in paths:
        try:
            mtime = (Path(repo_path) / rel).stat().st_mtime
        except OSError:
            # Could not check - most commonly because the file (often a listed test file) was deleted after the
            # scan. "Could not check" must never look like "nothing changed", so this counts as changed too.
            changed.append(rel)
            continue
        if mtime > scan_time:
            changed.append(rel)
    return changed


def _test_signals(
    modules: list[dict],
    by_path: dict,
    target: str,
    graph: CallGraphIndex | None = None,
    depth: int = DEFAULT_CALL_DEPTH,
) -> tuple[set[str], set[str], set[str], dict[str, int]]:
    """(test files importing `target` directly, reaching it transitively, named for it, calling into it).

    The call-path result maps each test file to the hop count that found it, so the report can say whether the
    test calls into the file itself or reaches it through a helper.
    """
    via_imports_direct = {p for p in _direct_importers(by_path, target) if _is_test_path(p)}
    via_imports_transitive = {p for p in _transitive_importers(by_path, target) if _is_test_path(p)}
    stem = PurePosixPath(target).stem
    # The naming signal goes through _is_test_path too, so a convention-shaped name in a place no runner
    # collects from (testdata/test_a.py) is not listed as a test either.
    via_naming = {
        m["path"]
        for m in modules
        if m.get("path")
        and m["path"] != target
        and _is_test_path(m["path"])
        and _matches_naming_convention(stem, m["path"])
    }
    via_calls = graph.tests_reaching(target, depth) if graph is not None else {}
    return via_imports_direct, via_imports_transitive, via_naming, via_calls


def _split_confidence(direct: set[str], transitive: set[str], naming: set[str]) -> tuple[list[str], list[str]]:
    # Split into two confidence tiers rather than one blended list: a direct import or a naming match is a strong
    # signal, but a purely transitive import (reachable only through other files, often a package's own
    # __init__.py) is not - see _transitive_importers' docstring for the measured precision gap.
    high_confidence = sorted(direct | naming)
    lower_confidence = sorted(transitive - set(high_confidence))
    return high_confidence, lower_confidence


def candidate_tests(evidence: dict, target: str, repo_path: Path | None = None) -> tuple[list[str], list[str]]:
    """(high_confidence, lower_confidence) test files for `target`; both empty when the scan does not know it."""
    modules = evidence["repository"]["modules"]
    by_path = {m["path"]: m for m in modules if m.get("path")}
    target = resolve_target(target, by_path, repo_path)
    if target not in by_path:
        return [], []
    direct, transitive, naming, _ = _test_signals(modules, by_path, target, None)
    return _split_confidence(direct, transitive, naming)


def _signal_labels(
    direct: set[str], naming: set[str], calls: dict[str, int], transitive: set[str]
) -> dict[str, list[str]]:
    """Which signals found each test file, so one answer never blends a resolved call path with a guess."""
    labels: dict[str, list[str]] = {}
    for path in direct:
        labels.setdefault(path, []).append("direct-import")
    for path in naming:
        labels.setdefault(path, []).append("naming")
    for path, hops in calls.items():
        labels.setdefault(path, []).append(f"call-path-{hops}")
    # A direct importer is also reachable transitively by construction, so the low-confidence label is skipped only
    # for the files a stronger static signal already explains. A resolved call path does not cancel this label: the
    # test both reaches the file through other imports and calls into it, and both are true.
    for path in transitive - direct - naming:
        labels.setdefault(path, []).append("transitive-import")
    return labels


def tests_for_data(
    evidence: dict,
    repo_path: Path,
    target: str,
    *,
    call_depth: int = DEFAULT_CALL_DEPTH,
    graph: CallGraphIndex | None = None,
) -> dict:
    """Structured answer for `tests-for`: the confidence tiers, per-test signals, the counts and the coverage facts.

    tests_for_report() renders this dict and `--json` prints it, so the two cannot disagree about a fact. `graph`
    lets a caller asking about many files at once (`--since`) decode the stored call edges only once.
    """
    modules = evidence["repository"]["modules"]
    by_path = {m["path"]: m for m in modules if m.get("path")}
    target = resolve_target(target, by_path, repo_path)
    if target not in by_path:
        close = difflib.get_close_matches(target, list(by_path), n=3)
        hint = f"; closest: {', '.join(close)}" if close else ""
        raise TestsForError(f"{target!r} is not a module in the scan{hint}")

    index = graph if graph is not None else call_graph_index(evidence)
    direct, transitive, naming, calls = _test_signals(modules, by_path, target, index, call_depth)
    high_confidence, lower_confidence = _split_confidence(direct, transitive, naming)
    everything = sorted({*high_confidence, *lower_confidence, *calls})
    labels = _signal_labels(direct, naming, calls, transitive)
    return {
        "target": target,
        "likely": high_confidence,
        "transitive_only": lower_confidence,
        "via_calls": sorted(calls),
        "all": everything,
        "signals": {
            "direct_imports": len(direct),
            "naming": len(naming),
            "call_graph": len(calls),
            "call_depth": call_depth,
            "call_graph_state": index.state(target),
        },
        "tests": [{"path": p, "signals": labels[p], "call_hops": calls.get(p)} for p in everything],
        "coverage": {
            "changed_since_scan": _files_changed_since_scan(repo_path, [target, *everything], evidence.get("scanned_at")),
        },
        "not_covered": ignored_test_patterns(repo_path),
    }


_CALL_STATE_NOTES = {
    "skipped": "the scan has no call graph (it was skipped, or the evidence predates it), so the two static signals "
    "are the whole answer",
    "unsupported": "no call-edge extractor handles this file's language, so the two static signals are the whole answer",
    "failed": "call-edge extraction failed for this language in the scan, so a call path can be neither ruled in nor out",
    "no-edges": "the scan recorded no call edges for this language, so a call path can be neither ruled in nor out",
}


def tests_for_report(
    evidence: dict,
    repo_path: Path,
    target: str,
    *,
    summary_only: bool = False,
    call_depth: int = DEFAULT_CALL_DEPTH,
    graph: CallGraphIndex | None = None,
) -> str:
    """Report candidate tests; summary_only omits the detailed coverage appendix."""
    data = tests_for_data(evidence, repo_path, target, call_depth=call_depth, graph=graph)
    target = data["target"]
    stem = PurePosixPath(target).stem
    high_confidence = data["likely"]
    lower_confidence = data["transitive_only"]
    via_calls = data["via_calls"]
    call_state = data["signals"]["call_graph_state"]

    changed = data["coverage"]["changed_since_scan"]
    if changed is None:
        fresh = "freshness unknown (the evidence has no readable scan time), so re-scan if the code changed"
    elif not changed:
        fresh = "no listed file changed since the scan (files added after it are not covered)"
    else:
        extra = f", {', '.join(changed[:3])}{', ...' if len(changed) > 3 else ''}"
        who = "the file asked about and " if target in changed else ""
        fresh = f"STALE: {who}{len(changed)} file(s) changed after the scan{extra}; re-scan before relying on this"

    blind = data["not_covered"]
    blind_note = (
        f"Tests under {', '.join(blind)} are excluded by ignored_paths in .aletheore.json, so they were never scanned "
        "and this answer cannot see them; remove those entries and re-scan to include them."
        if blind
        else ""
    )

    if not data["all"]:
        none_found = f"No test file imports {target} (directly or transitively) or matches its naming convention."
        if blind:
            none_found += " That does not mean it is untested: " + blind_note
        if summary_only:
            return none_found
        return (
            f"{none_found}\n\n"
            f"Coverage: {fresh}. A test may still exercise this file through a fixture or integration path this "
            "cannot see; this says only that the signals it checks found nothing, not that the file is untested."
        )

    lines: list[str] = []
    if high_confidence:
        lines.append(
            f"{len(high_confidence)} test file(s) likely exercise {target} (direct import or naming match):"
        )
        lines.extend(high_confidence)
    elif not via_calls:
        lines.append(f"No test file directly imports or is named for {target}, but:")
    if via_calls:
        # A file found by both an import and a call path is listed once, under the stronger signal, so the reader is
        # not asked to diff two lists by eye; the JSON keeps every signal that found each test.
        listed_above = set(high_confidence)
        # `fresh` already names the coverage-freshness sentence used in the footer; this list is a different thing.
        new_calls = [path for path in via_calls if path not in listed_above]
        if high_confidence:
            lines.append("")
        elif not lines:
            lines.append(f"No test file directly imports or is named for {target}; these call into it:")
        already = f", {len(via_calls) - len(new_calls)} of them already listed above" if len(new_calls) != len(via_calls) else ""
        if new_calls:
            lines.append(
                f"{len(via_calls)} test file(s) call into {target} through a resolved call path "
                f"(depth {data['signals']['call_depth']}){already}:"
            )
            lines.extend(new_calls)
        else:
            lines.append(
                f"{len(via_calls)} test file(s) also call into {target} through a resolved call path "
                f"(depth {data['signals']['call_depth']}), all listed above."
            )
    printed = set(high_confidence) | set(via_calls)
    lower_shown = [path for path in lower_confidence if path not in printed]
    if lower_shown:
        if high_confidence or via_calls:
            lines.append("")
        lines.append(
            f"{len(lower_shown)} more test file(s) reach it only through other imports - lower confidence, "
            "some may not actually run code from this file" + (":" if summary_only else " (see Coverage):")
        )
        lines.extend(lower_shown)
    if summary_only:
        if blind_note:
            lines.append(blind_note)
        return "\n".join(lines)
    lines.append("")
    call_note = (
        f"{len(via_calls)} via a resolved call path (depth {data['signals']['call_depth']})"
        if call_state == "ok"
        else f"call path not measured: {_CALL_STATE_NOTES.get(call_state, call_state)}"
    )
    transitive_note = (
        f"{len(lower_shown)} more reachable only transitively (shown separately above - a transitive import, often "
        "through a package's own __init__.py, does not prove the file's code actually runs)"
        if lower_shown
        else "none reachable only through other imports"
    )
    lines.append(
        f"Coverage: {data['signals']['direct_imports']} found via direct import, {data['signals']['naming']} via filename convention "
        f"(test_{stem}, {stem}_test, {stem}.test, {stem}.spec), {call_note}, {transitive_note}. Not tracked: tests that reach this file only through a "
        f"fixture, a dynamic import, or a parametrize id that never names it or matches its filename. {fresh}."
        + (f" {blind_note}" if blind_note else "")
    )
    return "\n".join(lines)


def changed_files(repo_path: Path, ref: str) -> list[str]:
    """Repository-relative paths changed since `ref`, committed or still in the working tree.

    `git diff <ref>` is used rather than `<ref>...HEAD` so uncommitted edits count too: the point of `--since` is
    "which tests should I run for what I have changed", and a local fix is usually not committed yet. Untracked
    files are added explicitly, because `git diff` cannot see them and a brand-new file plus its new test is exactly
    what a `--since` answer must not lose. Deleted files are left out: nothing about them can be scanned or tested.
    `-z` keeps a path with non-ASCII characters unquoted, and a ref starting with `-` would be read as a git option,
    so it is refused instead of producing a confusing git error.
    """
    import subprocess  # nosec B404 - fixed argument list, never a shell

    from aletheore.git_exec import git_executable

    if ref.startswith("-"):
        raise TestsForError(f"a git ref cannot start with '-': {ref!r}")
    git = git_executable()
    commands = {
        "diff": [git, "diff", "--name-only", "-z", "--diff-filter=ACMRTUXB", ref, "--"],
        "ls-files": [git, "ls-files", "--others", "--exclude-standard", "-z"],
    }
    paths: list[str] = []
    for verb, command in commands.items():
        try:
            result = subprocess.run(  # nosec B603 - argv[0] is git_executable()'s absolute path, arguments are fixed
                command,
                cwd=repo_path,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
        except subprocess.TimeoutExpired:
            raise TestsForError(f"git {verb} timed out after 120s") from None
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip().splitlines()
            where = f"diff against {ref!r}" if verb == "diff" else verb
            raise TestsForError(f"git {where} failed{': ' + detail[0] if detail else ''}")
        paths.extend(path for path in result.stdout.split("\0") if path)
    return list(dict.fromkeys(paths))


def tests_for_since_data(
    evidence: dict,
    repo_path: Path,
    ref: str,
    *,
    call_depth: int = DEFAULT_CALL_DEPTH,
    graph: CallGraphIndex | None = None,
) -> dict:
    """Structured answer for `tests-for --since REF`: the test files that cover every file changed since `ref`.

    Each selected test carries the changed files that pulled it in, so a wide selection can be traced back instead of
    being read as one opaque list. A changed file the scan does not know is reported as unscanned, never dropped.
    """
    modules = evidence["repository"]["modules"]
    by_path = {m["path"]: m for m in modules if m.get("path")}
    index = graph if graph is not None else call_graph_index(evidence)
    scanned: list[str] = []
    unscanned: list[str] = []
    selected: dict[str, dict] = {}
    paths = changed_files(repo_path, ref)
    for path in paths:
        if path not in by_path:
            # A changed file with a source extension the scan does not know is worth reporting, because a rescan is
            # what makes it answerable. A file no extractor would ever read (README, .gitignore, a lockfile) is not:
            # telling the reader to rescan after a docs edit is a call to action that cannot change the answer.
            if language_for(path):
                unscanned.append(path)
            continue
        scanned.append(path)
        if _is_test_path(path):
            entry = selected.setdefault(path, {"for": set(), "signals": set(), "hops": None})
            entry["for"].add(path)
            entry["signals"].add("changed-test")
            continue
        direct, transitive, naming, calls = _test_signals(modules, by_path, path, index, call_depth)
        labels = _signal_labels(direct, naming, calls, transitive)
        for test, signals in labels.items():
            entry = selected.setdefault(test, {"for": set(), "signals": set(), "hops": None})
            entry["for"].add(path)
            entry["signals"].update(signals)
            if test in calls:
                hops = calls[test]
                entry["hops"] = hops if entry["hops"] is None else min(entry["hops"], hops)
    suite = sorted(p for p in by_path if _is_test_path(p))
    return {
        "since": ref,
        "changed": len(paths),
        "files": scanned,
        "unscanned": unscanned,
        "tests": [
            {"path": p, "for": sorted(v["for"]), "signals": sorted(v["signals"]), "call_hops": v["hops"]}
            for p, v in sorted(selected.items())
        ],
        "suite": {"test_files_known": len(suite), "selected": len(selected)},
    }


def tests_for_since_report(
    evidence: dict,
    repo_path: Path,
    ref: str,
    *,
    summary_only: bool = False,
    call_depth: int = DEFAULT_CALL_DEPTH,
    graph: CallGraphIndex | None = None,
) -> str:
    """Report the tests that cover the files changed since `ref`; summary_only drops the per-test provenance."""
    data = tests_for_since_data(evidence, repo_path, ref, call_depth=call_depth, graph=graph)
    if not data["changed"]:
        return f"No file changed since {ref!r}."
    total = data["changed"]
    if not data["files"] and not data["unscanned"]:
        # Something changed, but nothing a test selection could act on: say the fact instead of "no file changed".
        return (
            f"{total} file(s) changed since {ref!r}; none is a source file the scan covers, "
            "so no test selection is needed."
        )
    suite = data["suite"]
    share = f"{suite['selected'] * 100 // suite['test_files_known']}% of the {suite['test_files_known']} test file(s) in the scan" if suite["test_files_known"] else "no test files in the scan"
    in_scan = len(data["files"])
    # Say what the rest of the total is made of, so a header that counts a README next to a source file cannot be
    # read as "one of the two files is simply missing from the scan".
    parts = [f"{in_scan} in the scan"] if in_scan != total else []
    if data["unscanned"]:
        parts.append(f"{len(data['unscanned'])} source but unscanned")
    not_source = total - in_scan - len(data["unscanned"])
    if not_source:
        parts.append(f"{not_source} not source files")
    where = f" ({', '.join(parts)})" if parts else ""
    lines = [
        f"{total} file(s) changed since {data['since']}{where}; {suite['selected']} test file(s) cover them "
        f"({share}):"
    ]
    for test in data["tests"]:
        if summary_only:
            lines.append(test["path"])
        else:
            pulled = ", ".join(test["for"])
            lines.append(f"{test['path']}  <- {pulled}")
    if data["unscanned"]:
        extra = f" (showing 5 of {len(data['unscanned'])}: {', '.join(data['unscanned'][:5])})" if len(data["unscanned"]) > 5 else f": {', '.join(data['unscanned'])}"
        lines.append("")
        lines.append(f"{len(data['unscanned'])} changed file(s) are not in the scan{extra}; run `aletheore scan` after those changes.")
    return "\n".join(lines)
