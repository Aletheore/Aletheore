"""`aletheore watch` - keep evidence and the search index current while you work.

A scan is only true at the moment it ran. Between scans, every consumer -
`query`, the MCP server an agent is driving, the dashboard - is answering
from a snapshot of a repository that has since moved. This closes that gap
without asking anyone to remember a command.

Why OS file events rather than polling: measured on this repository, walking
and stat-ing the tree costs 841 ms for 644 files. A two-second poll would
burn roughly 40% of a core, continuously, on a laptop that is also running a
compiler and an editor - and worse on a monorepo. watchdog uses FSEvents on
macOS and inotify on Linux, so idle cost is essentially zero and cost scales
with edits rather than repository size.
"""

import errno
import os
import subprocess  # nosec B404
import threading
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

# Every aletheore and watchdog import in this module is deliberately inside a
# function. cli.py imports DEBOUNCE_SECONDS at module scope to use as a typer
# default, and search_index pulls in lancedb, pyarrow and pandas - importing
# any of that here would drag the whole stack into `aletheore --help` and
# every other command. test_cli.py guards exactly this.

# How long the tree must be quiet before a rebuild starts. A single save in
# an editor is one event; "format on save" across a package, a branch
# checkout, or a rebase is hundreds within a second or two. Debouncing turns
# any of those into one rebuild instead of hundreds of overlapping ones.
DEBOUNCE_SECONDS = 2.0

# Held for the whole of a rebuild, and by the MCP server's aletheore_scan and
# aletheore_index tools for the whole of theirs, so a background rebuild and an
# agent-triggered scan never write .aletheore/ at the same time. Re-entrant so
# a holder that calls back into another holder cannot deadlock itself.
EVIDENCE_WRITE_LOCK = threading.RLock()

# The MCP server's background watcher is slower to react than the foreground
# command on purpose. A rebuild costs seconds of CPU (about 9.5 s measured on a
# 424-source-file repository), and an agent editing files all afternoon would
# otherwise keep one running almost constantly. Edits that land while a rebuild
# is running are not lost: they accumulate in the handler and become the next one.
MCP_DEBOUNCE_SECONDS = 5.0

# Above this many parseable source files the background watcher declines to start
# rather than quietly burn a core on every edit burst. Measured in the same units
# the watcher itself tracks (files the scanner can parse), so the number in the
# message means what it says. A foreground `aletheore watch` has no such limit:
# whoever typed it asked for it.
MCP_MAX_WATCHED_FILES = 5000

WATCH_ENV_VAR = "ALETHEORE_MCP_WATCH"
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


def watching_disabled_by_env(environ: dict[str, str] | None = None) -> bool:
    """Whether ALETHEORE_MCP_WATCH turns the background watcher off.

    Only an explicit falsy value disables it (0, false, no, off, any case).
    Unset, empty, or anything else leaves the default in force, so a typo
    cannot silently switch behaviour in either direction.
    """
    value = (environ if environ is not None else os.environ).get(WATCH_ENV_VAR)
    return value is not None and value.strip().lower() in _FALSE_VALUES

@lru_cache(maxsize=1)
def _watched_suffixes() -> frozenset[str]:
    """Extensions the scanner can parse.

    Read from the scanner's own table rather than restated, so a language
    added there is watched without anyone remembering to update this. Cached
    and lazy: the import is not cheap and must not happen at module scope.
    """
    from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION

    return frozenset(LANGUAGE_BY_EXTENSION)


@lru_cache(maxsize=1)
def _ignored_dirs() -> frozenset[str]:
    from aletheore.scanner.detect import IGNORED_DIRS

    return frozenset(IGNORED_DIRS)


def _is_watched_file(path: Path) -> bool:
    """A source file the scanner parses, or a manifest or lock file it reads dependencies from."""
    from aletheore.manifests import is_dependency_file

    return path.suffix in _watched_suffixes() or is_dependency_file(path)


@lru_cache(maxsize=4096)
def _git_ignores(root: Path, rel: str) -> bool:
    """Whether git ignores this path. Remembered until the next rebuild or .gitignore edit: a bundler can write thousands of
    files into one ignored folder."""
    from aletheore.git_exec import git_executable

    try:
        return subprocess.run(  # nosec B603 - absolute git path, fixed argv
            [git_executable(), "check-ignore", "-q", "--", rel], cwd=root, capture_output=True, timeout=10
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _skips_dir(repo_path: Path, rel_dir: str, name: str, siblings=None) -> bool:
    """Whether the scan skips the directory `name` directly under `rel_dir` ("." for the root).

    `build`, `out`, `dist` and `release` are build output in most repositories and real source in some. The scan tells
    them apart (is_ignored_dir_name) and drops what .gitignore covers; skipping them all by name here left edits to
    source it does read unnoticed. The list of files git sees is the one the last scan read, so git is asked about a folder
    that is not in it: it may have been created since."""
    if name not in _ignored_dirs():
        return False
    from aletheore.scanner.detect import AMBIGUOUS_OUTPUT_DIRS, git_visible_paths, is_ignored_dir_name, visible_key

    if name not in AMBIGUOUS_OUTPUT_DIRS:
        return True
    visible = git_visible_paths(repo_path)
    if visible is not None:
        rel = name if rel_dir == "." else f"{rel_dir}/{name}"
        return visible_key(rel) not in visible[1] and _git_ignores(repo_path, rel)
    if siblings is None:
        try:
            siblings = os.listdir(repo_path / rel_dir)
        except OSError:
            siblings = ()
    return is_ignored_dir_name(name, rel_dir, siblings=siblings)


def _is_ignored_output_file(root: Path, parts: tuple[str, ...]) -> bool:
    """Whether git ignores this file inside a `build`, `out`, `dist` or `release` folder that is otherwise source.

    Asked only there, so an ordinary edit costs no git run. A file the cached list does not know may simply be new."""
    from aletheore.scanner.detect import AMBIGUOUS_OUTPUT_DIRS, git_visible_paths, visible_key

    if not AMBIGUOUS_OUTPUT_DIRS.intersection(parts[:-1]):
        return False
    visible = git_visible_paths(root)
    rel = "/".join(parts)
    if visible is None or visible_key(rel) in visible[0]:
        return False
    return _git_ignores(root, rel)


def _is_relevant(repo_path: Path, changed: Path) -> bool:
    """Whether a filesystem event's path is even a candidate for a rebuild.

    `.aletheore/` is excluded first and deliberately: a scan writes
    air.json, air.toon, scan-cache.json, a history snapshot and the LanceDB
    index into it, and without this exclusion those writes would themselves
    be candidates. This is necessary but not sufficient to stop a rebuild
    retriggering itself, though - a path outside `.aletheore/` can still be
    a false positive: `rebuild()` reads every watched file's content, and on
    Linux that read alone generates a real filesystem event (see
    _DebouncedHandler). Path is all this function can judge; _real_changes
    is what catches the rest.
    """
    if not _is_watched_file(changed):
        return False
    root = repo_path.resolve()
    try:
        parts = changed.resolve().relative_to(root).parts
    except ValueError:
        return False
    return ".aletheore" not in parts and not any(
        _skips_dir(root, "/".join(parts[:i]) or ".", part) for i, part in enumerate(parts[:-1])
    ) and not _is_ignored_output_file(root, parts)


def _current_mtimes(repo_path: Path, limit: int | None = None) -> dict[Path, float] | None:
    """mtime for every currently-relevant file, walked once at startup.

    This is the baseline _DebouncedHandler compares new events against - see
    _real_changes for why that comparison exists at all. os.walk with
    dirnames pruned in place, matching the scanner's own convention, rather
    than Path.rglob("*") + a post-filter: this way node_modules or .git is
    never descended into at all, not walked and thrown away.

    Paid once, not per rebuild. This is the same walk+stat this module's own
    docstring already costs at 841 ms for 644 files - the number that ruled
    out polling in the first place. Doing it once at startup rather than
    every debounce cycle is the entire point; it does not reintroduce what
    was rejected above.

    limit: give up and return None as soon as more than this many relevant
    files have been seen, instead of finishing the walk. The background
    watcher uses it to refuse a huge repository without first paying to
    enumerate all of it.
    """
    mtimes: dict[Path, float] = {}
    root = repo_path.resolve()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        dirnames[:] = [d for d in dirnames if not _skips_dir(root, rel_dir, d, filenames)]
        for filename in filenames:
            path = Path(dirpath) / filename
            if not _is_watched_file(path) or path.is_symlink():
                continue
            if _is_ignored_output_file(root, path.relative_to(root).parts):
                continue
            try:
                resolved = path.resolve()
                mtimes[resolved] = resolved.stat().st_mtime
            except OSError:
                continue
            if limit is not None and len(mtimes) > limit:
                return None
    return mtimes


class _DebouncedHandler:
    """Records that something changed; the run loop decides when to act.

    Deliberately not a FileSystemEventHandler subclass, so this module needs
    no watchdog import at module scope and the collapsing logic is testable
    without an observer. watchdog calls `dispatch`, not `on_any_event`, so
    _observer_handler below adapts this to the real interface rather than
    duck-typing it - relying on the observer to call the method we happen to
    have defined is how this silently stopped receiving events once.

    A settled batch is filtered against on-disk mtimes before it is handed
    back - see _real_changes. `.aletheore/` writes are not the only way a
    rebuild retriggers itself: `rebuild()` reads every watched file's
    content (scan_repository, and build_chunks for an existing index), and
    on Linux that read alone is a real filesystem event - inotify's IN_OPEN,
    and often IN_ATTRIB from the atime update, both indistinguishable from a
    genuine write once watchdog turns them into a FileModifiedEvent /
    FileOpenedEvent. Path-based filtering alone cannot catch this, since the
    path is legitimately a watched source file; only content actually having
    changed can.
    """

    def __init__(self, repo_path: Path, known_mtimes: dict[Path, float] | None = None) -> None:
        self.repo_path = repo_path
        self._lock = threading.Lock()
        self._last_event_at: float | None = None
        self._changed: set[Path] = set()
        # Built once, synchronously, before the observer starts - see
        # _current_mtimes for why this is a one-time cost rather than the
        # per-cycle poll this module exists to avoid. A caller that already
        # walked the tree (start_background_watch, to size-check it) hands
        # its result in rather than paying for the walk twice.
        self._known_mtimes: dict[Path, float] = (
            known_mtimes if known_mtimes is not None else _current_mtimes(repo_path)
        )

    def on_any_event(self, event) -> None:  # noqa: ANN001 - watchdog event, kept untyped to avoid the import
        if event.is_directory:
            return
        # A move reports both ends; both matter, since one file left a path
        # and another arrived at one.
        candidates = [Path(str(event.src_path))]
        destination = getattr(event, "dest_path", None)
        if destination:
            candidates.append(Path(str(destination)))
        if any(path.name == ".gitignore" for path in candidates):
            _git_ignores.cache_clear()
        self._add([path for path in candidates if _is_relevant(self.repo_path, path)])

    def add_existing(self, directory: Path) -> None:
        """Take the files already in a directory whose watch has just started: they were saved before it could see them."""
        root = self.repo_path.resolve()
        found: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(directory.resolve(), followlinks=False):
            rel_dir = Path(dirpath).relative_to(root).as_posix()
            dirnames[:] = [d for d in dirnames if not _skips_dir(root, rel_dir, d, filenames)]
            paths = (Path(dirpath) / name for name in filenames)
            found += [path for path in paths if not path.is_symlink() and _is_relevant(root, path)]
        self._add(found)

    def _add(self, relevant: list[Path]) -> None:
        if not relevant:
            return
        with self._lock:
            self._changed.update(relevant)
            self._last_event_at = time.monotonic()

    def take_settled_batch(self, debounce_seconds: float) -> set[Path] | None:
        """The pending changes, once the tree has been quiet long enough.

        Empty and non-empty are different outcomes here: an event batch that
        turns out, on inspection, to be entirely read-triggered noise still
        settles and clears - it must not sit in `_changed` holding the
        debounce timer hostage - it just produces no rebuild.
        """
        with self._lock:
            if self._last_event_at is None:
                return None
            if time.monotonic() - self._last_event_at < debounce_seconds:
                return None
            batch, self._changed = self._changed, set()
            self._last_event_at = None
        return self._real_changes(batch) or None

    def _real_changes(self, batch: set[Path]) -> set[Path]:
        """batch, minus any path whose mtime did not actually move.

        Reading a file - an open(), or an atime-only metadata update -
        changes neither its mtime nor its content, only a real write does.
        A path missing from disk (deleted, or a transient temp file already
        gone by the time this runs) has nothing to compare and is trusted as
        a real change; its stale baseline is dropped either way so a file
        recreated later is judged fresh rather than against a deleted
        version's mtime.
        """
        real: set[Path] = set()
        for path in batch:
            resolved = path.resolve()
            try:
                mtime = resolved.stat().st_mtime
            except OSError:
                self._known_mtimes.pop(resolved, None)
                real.add(path)
                continue
            if self._known_mtimes.get(resolved) != mtime:
                real.add(path)
            self._known_mtimes[resolved] = mtime
        return real


def _watchable_top_level_dirs(repo_path: Path) -> list[Path]:
    root = repo_path.resolve()
    try:
        entries = sorted(repo_path.iterdir())
    except OSError:
        return []
    return [
        e for e in entries
        if e.is_dir() and not e.is_symlink() and e.name != ".aletheore" and not _skips_dir(root, ".", e.name)
    ]


def _schedule_watches(observer, adapter, repo_path: Path) -> None:
    """Register OS watches without descending into node_modules, .git, venvs.

    A single recursive watch on the repo root registers an inotify watch for
    every directory under it, ignored ones included, which exhausts the Linux
    watch limit on large JS/Python repos. The root is watched non-recursively
    and each non-ignored top-level directory recursively instead.
    """
    observer.schedule(adapter, str(repo_path), recursive=False)
    for directory in _watchable_top_level_dirs(repo_path):
        observer.schedule(adapter, str(directory), recursive=True)


def _reconcile_watches(
    current: set[Path], watched: set[Path], schedule: Callable[[Path], None]
) -> None:
    """Bring `watched` in line with `current` top-level dirs, in place.

    A dir that is deleted and later recreated under the same name must be
    treated as new again - `watched` only ever recording additions, never
    pruning ones that disappeared, left it unwatched forever after
    recreation. `schedule` is tried before a dir is recorded as watched, so
    a dir that vanishes again between the triggering event and this call
    (schedule raising) is simply retried on the next event instead of
    crashing the watcher thread or being wrongly marked watched anyway.
    """
    for path in current - watched:
        try:
            schedule(path)
        except OSError:
            continue
        watched.add(path)
    watched.intersection_update(current)


def _observer_handler(handler: "_DebouncedHandler", on_new_top_level_dir=None):
    """Adapt _DebouncedHandler to watchdog's real handler interface.

    Built here rather than at module scope so the watchdog import stays
    inside watch(), and subclassed rather than duck-typed because the
    observer dispatches through FileSystemEventHandler.dispatch - a plain
    object with on_any_event is accepted by schedule() and then never
    called, which is a failure that looks exactly like "no file events".
    """
    from watchdog.events import FileSystemEventHandler

    class _Adapter(FileSystemEventHandler):
        def on_any_event(self, event) -> None:  # noqa: ANN001 - watchdog event type
            handler.on_any_event(event)
            # Any directory event, not just "created": FSEvents (macOS) reports
            # a new directory only as a "modified" event on its parent.
            if on_new_top_level_dir is not None and event.is_directory:
                on_new_top_level_dir()

    return _Adapter()


def _carry_forward_skipped_analysis(evidence: dict, repo_path: Path) -> None:
    """Replace scan_repository's skipped-analysis placeholders (clusters,
    cross_cluster_edges, layer_violations, git.hotspots, and - as of this
    fix - dependency_vulnerabilities/dependency_licenses/git-history secret
    findings) with the last real full scan's values, in place.

    Flash review on #517 caught the architecture/hotspots half of this gap
    (this function was named _carry_forward_architecture for exactly that
    scope). The backward PR-gap audit that followed found the other half
    the same day: vulnerabilities and licenses are ALSO skipped by every
    `rebuild()` call (see below) but were never carried forward, so a
    dashboard or MCP server reading evidence mid-watch-session saw "0
    vulnerabilities" / "no license data" for the whole session even when
    the last real scan found real findings - verified directly: a repo
    with 32 real vulnerability findings from a full scan showed all 32
    silently vanish (checked: False, findings: []) after one incremental
    rebuild, before this fix. Same failure shape as the architecture gap,
    same fix shape: only ever improves on the placeholder - no prior
    evidence, or a read failure, leaves the placeholder standing exactly
    as before this function existed.
    """
    from aletheore.evidence import load_evidence

    try:
        previous = load_evidence(repo_path)
    except Exception:  # noqa: BLE001
        return

    previous_architecture = previous.get("architecture")
    if previous_architecture:
        evidence.setdefault("architecture", {}).update(
            clusters=previous_architecture.get("clusters", []),
            cross_cluster_edges=previous_architecture.get("cross_cluster_edges", []),
            layer_violations=previous_architecture.get("layer_violations")
            or evidence.get("architecture", {}).get("layer_violations"),
        )

    previous_hotspots = previous.get("git", {}).get("hotspots")
    if previous_hotspots is not None:
        evidence.setdefault("git", {})["hotspots"] = previous_hotspots
    previous_high_risk = previous.get("git", {}).get("high_risk_files")
    if previous_high_risk is not None:
        evidence.setdefault("git", {})["high_risk_files"] = previous_high_risk

    _carry_forward_call_rescues(evidence, previous, repo_path)
    _carry_forward_call_graph(evidence, previous, repo_path)

    previous_security = previous.get("security") or {}
    previous_vulnerabilities = previous_security.get("dependency_vulnerabilities")
    if previous_vulnerabilities and previous_vulnerabilities.get("checked"):
        evidence.setdefault("security", {})["dependency_vulnerabilities"] = previous_vulnerabilities
    previous_licenses = previous_security.get("dependency_licenses")
    if previous_licenses and previous_licenses.get("checked"):
        evidence.setdefault("security", {})["dependency_licenses"] = previous_licenses
    previous_static_analysis = previous_security.get("static_analysis")
    if previous_static_analysis and previous_static_analysis.get("checked"):
        evidence.setdefault("security", {})["static_analysis"] = previous_static_analysis

    # scan_git_history=False resets history_findings/history_scanned_commits
    # to empty on every rebuild (evidence.py: history_data defaults to
    # {"history_scanned_commits": 0, "history_findings": []} when the check
    # is skipped) - same failure shape as vulnerabilities/licenses above,
    # just nested under security.secrets instead of its own top-level key.
    # Only the history half is carried forward, not the whole secrets dict:
    # this rebuild's own secrets_data["findings"] (the working-tree scan)
    # is real and fresh every time - scan_git_history never gates it - so
    # overwriting the whole dict would discard THIS run's real results to
    # reuse an OLDER run's, backwards from what carry-forward is for.
    #
    # Flash Review on this PR caught a real gap: gating on non-empty
    # history_findings treats "scanned and found nothing" the same as
    # "never scanned" - a real prior scan that found zero secrets in
    # history (a normal, common outcome) would leave the placeholder's
    # history_scanned_commits: 0 standing, falsely implying history was
    # never scanned. Gate on history_scanned_commits > 0 instead - that's
    # only ever positive after a real scan actually walked commits.
    previous_secrets = previous_security.get("secrets", {})
    previous_history_scanned_commits = previous_secrets.get("history_scanned_commits", 0)
    if previous_history_scanned_commits > 0:
        current_secrets = evidence.setdefault("security", {}).setdefault("secrets", {})
        current_secrets["history_findings"] = previous_secrets.get("history_findings", [])
        current_secrets["history_scanned_commits"] = previous_history_scanned_commits


def _carry_forward_call_graph(evidence: dict, previous: dict, repo_path: Path) -> None:
    """Keep the last full scan's call graph, moved along with the code. A rebuild extracts no calls (it would take half as
    long again), and without this the first edit in a session left `impact`, `usages`, `tests-for` and the MCP calls tool
    with no callers at all until the next full scan."""
    from aletheore.call_edges.store import CALL_GRAPH_VERSION, carry_forward

    repository, before = evidence.get("repository") or {}, previous.get("repository") or {}
    section = before.get("call_graph") or {}
    if (repository.get("call_graph") or {}).get("checked") or not section.get("checked") or section.get("version") != CALL_GRAPH_VERSION:
        return
    repository["call_graph"] = carry_forward(
        section, previous.get("scanned_at"), before.get("modules") or [], repository.get("modules") or [], repo_path)


def _carry_forward_call_rescues(evidence: dict, previous: dict, repo_path: Path) -> None:
    """A rebuild maps no call edges, so it reports again the files the last full scan found to be called.
    Keep that answer while the file it was called from still exists."""
    current = evidence.get("dead_code")
    before = previous.get("dead_code") or {}
    if not current:
        return

    def still_there(at: str) -> bool:
        return (repo_path / at.rsplit(":", 1)[0]).is_file()

    called = {e["path"]: e for e in before.get("reachable_by_call", []) if still_there(e["called_from"])}
    inferred = {e["path"]: e["inferred_caller"] for e in before.get("unreachable_modules", [])
                if "inferred_caller" in e and still_there(e["inferred_caller"])}
    kept, rescued = [], []
    for entry in current.get("unreachable_modules", []):
        path = entry["path"]
        if path in called:
            rescued.append(called[path])
        else:
            kept.append({**entry, "inferred_caller": inferred[path]} if path in inferred else entry)
    current["unreachable_modules"] = kept
    current["reachable_by_call"] = sorted(rescued, key=lambda e: e["path"])


def rebuild(
    repo_path: Path, report: Callable[[str], None], allow_hosted: bool = True, edit_gitignore: bool = True
) -> None:
    """One scan-and-reindex cycle.

    Vulnerability, license, git-history, architecture-analysis, hotspot, and
    static-analysis checks are skipped. Vulnerability/license/history are
    network-bound and history-bound; architecture analysis (clustering +
    layer violations) and hotspots are driven by the import graph and
    commit history respectively, neither of which moves when a function
    body is edited. Static analysis is the one exception to "doesn't move
    on a body edit" - Semgrep/Bearer/gosec/Bandit/Trivy/PMD very much care about
    changed code - but each is a real subprocess spawn (seconds at best,
    SonarQube minutes), and running five-plus external tools on every
    keystroke-triggered save would make the loop unusable regardless of
    relevance. All take seconds to minutes - clustering alone measured at
    1.9s on a 42-module repo, the dominant cost of an incremental rebuild by
    far (confirmed by direct profiling) - and running any of them on every
    save would make the loop unusable while adding nothing. A full
    `aletheore scan` still does all of them. The skipped fields
    (architecture, hotspots, vulnerabilities, licenses, git-history secrets,
    static analysis) aren't left blank in the meantime -
    _carry_forward_skipped_analysis reuses the last real full scan's
    values for each, so a dashboard or MCP server reading evidence written
    mid-session sees the last known-good state rather than "nothing"
    until the next full scan recomputes it for real. The watch loop checks
    vulnerabilities and licenses again itself when a manifest or lock file
    changed (dependency_refresh.py).

    The index is only refreshed if one already exists. Building a first
    index means embedding every chunk, which needs a provider and real time;
    starting that unasked because someone edited a file would be a surprise.

    allow_hosted defaults to True to preserve the CLI `aletheore watch`
    command's existing behavior, but an MCP-server-started watcher always
    passes the operator's actual `external` effect grant through here - see
    build_server's watching setup (Strix security review, 2026-10-15: this
    used to always default True regardless of the MCP effect policy, so an
    operator who denied `external` still had edited files silently
    hosted-embedded on every watcher-triggered reindex).

    edit_gitignore defaults to True (the watch command and the MCP server add
    `.aletheore/` to .gitignore as a scan does); Shield's detached refresh
    passes False, because Shield promises never to touch .gitignore.
    """
    from aletheore.evidence import scan_repository, write_evidence

    evidence = scan_repository(
        repo_path,
        check_vulnerabilities=False,
        check_licenses=False,
        scan_git_history=False,
        analyze_architecture=False,
        check_hotspots=False,
        map_call_edges=False,
        check_static_analysis=False,
        edit_gitignore=edit_gitignore,
    )
    _carry_forward_skipped_analysis(evidence, repo_path)
    write_evidence(evidence, repo_path, edit_gitignore=edit_gitignore)
    report("evidence updated")

    if not (repo_path / ".aletheore" / "index.lancedb").exists():
        return
    from aletheore.search_index import build_index

    try:
        count = build_index(repo_path, evidence, allow_hosted=allow_hosted)
    except Exception as exc:  # noqa: BLE001
        # An unreachable embedding provider must not end the watch. Evidence
        # is already current, which is most of the value, and the next edit
        # retries.
        report(f"index not updated ({type(exc).__name__}: {exc})")
        return
    report(f"index updated ({count} chunks)")


def watch(
    repo_path: Path,
    report: Callable[[str], None],
    debounce_seconds: float = DEBOUNCE_SECONDS,
    stop: threading.Event | None = None,
    poll_seconds: float = 0.25,
    announce: str | None = None,
    initial_mtimes: dict[Path, float] | None = None,
    allow_hosted: bool = True,
    allow_network: bool = True,
) -> None:
    """Rebuild evidence whenever watched source files settle after changing.

    Returns when `stop` is set, so a caller (and a test) can end it without
    depending on a signal.

    announce replaces the opening line, whose "Ctrl-C to stop" is only true
    for the foreground command. initial_mtimes is a baseline the caller already
    walked (see _DebouncedHandler). allow_network=False keeps the vulnerability and
    license checks from running again after a dependency change.
    """
    from watchdog.observers import Observer

    from aletheore.dependency_refresh import DependencyRefresher
    from aletheore.evidence import EvidenceWriteError
    from aletheore.manifests import is_dependency_file

    stop = stop or threading.Event()
    # Printed before building the mtime baseline (_DebouncedHandler.__init__
    # walks the tree once - see _current_mtimes) so a large repo shows
    # something immediately instead of an apparent hang.
    report(announce if announce is not None else f"watching {repo_path} - Ctrl-C to stop")
    handler = _DebouncedHandler(repo_path, known_mtimes=initial_mtimes)
    dependencies = DependencyRefresher(repo_path, report, stop, allow_network)
    observer = Observer()
    watched: set[Path] = set()

    def watch_new_dir() -> None:
        # A top-level directory created after startup is not covered by the
        # non-recursive root watch, so register it as it appears.
        def start(path: Path) -> None:
            observer.schedule(adapter, str(path), recursive=True)
            handler.add_existing(path)

        _reconcile_watches(set(_watchable_top_level_dirs(repo_path)), watched, start)

    adapter = _observer_handler(handler, watch_new_dir)
    watched.update(_watchable_top_level_dirs(repo_path))
    _schedule_watches(observer, adapter, repo_path)
    observer.start()
    dependencies_changed = False

    try:
        while not stop.is_set():
            batch = handler.take_settled_batch(debounce_seconds)
            if batch:
                names = sorted(path.name for path in batch)
                shown = ", ".join(names[:3]) + (f" +{len(names) - 3} more" if len(names) > 3 else "")
                report(f"{len(names)} file(s) changed ({shown})")
                _git_ignores.cache_clear()
                # Kept until a rebuild succeeds: one that fails must not lose the change.
                dependencies_changed = dependencies_changed or any(is_dependency_file(path) for path in batch)
                try:
                    with EVIDENCE_WRITE_LOCK:
                        rebuild(repo_path, report, allow_hosted=allow_hosted)
                    if dependencies_changed or dependencies.needs_retry:
                        dependencies.request()
                        dependencies_changed = False
                except EvidenceWriteError as exc:
                    # Read-only .aletheore/: say so once per edit, in the message
                    # the scan command gives, not as a class name and a traceback.
                    report(f"rebuild failed: {exc}")
                except Exception as exc:  # noqa: BLE001
                    # A scan that fails on one bad edit - a half-written
                    # file, a syntax error mid-keystroke - should not end a
                    # session that the next save would fix.
                    report(f"rebuild failed ({type(exc).__name__}: {exc})")
                # The rebuild read git's file list again, so a new `build/` with source in it can be watched now.
                watch_new_dir()
            stop.wait(poll_seconds)
    finally:
        observer.stop()
        observer.join(timeout=5)
        dependencies.join(timeout=1)


# Outcomes of _lock_repo. Kept as plain strings so a test can name them.
_LOCK_HELD = "held"  # this process now owns the repository's watcher lock
_LOCK_BUSY = "busy"  # another process owns it
_LOCK_UNSUPPORTED = "unsupported"  # the filesystem cannot lock; proceed without exclusion
_LOCK_UNWRITABLE = "unwritable"  # .aletheore/ cannot be created or written

# errno values that mean "somebody else holds the lock", as opposed to "this
# filesystem cannot lock at all". POSIX flock(LOCK_NB) reports contention as
# EAGAIN/EWOULDBLOCK (EACCES on some systems); Windows' LK_NBLCK reports it as
# EACCES, or EDEADLK after its own internal retries.
_CONTENTION_ERRNOS = frozenset({errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES, errno.EDEADLK})


def _os_lock(fileno: int) -> None:
    """Take a non-blocking exclusive lock on an open file, per operating system.

    The only OS-specific code in the watcher. Raises OSError: contention as one
    of _CONTENTION_ERRNOS, anything else meaning locking is not available here.
    """
    if os.name == "nt":
        import msvcrt

        os.lseek(fileno, 0, os.SEEK_SET)
        msvcrt.locking(fileno, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fileno, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _lock_repo(repo_path: Path):
    """Try to become the one watcher for this repository: (status, handle).

    Several agent sessions can have an MCP server open on the same repository
    at once, and each would otherwise run its own watcher and rebuild the same
    evidence in parallel. The lock is an OS-level advisory lock on
    .aletheore/watch.lock, held by an open file for the life of the process,
    so it is released by the kernel when the holder exits or crashes: there is
    no pid file to go stale and nothing to clean up.

    Only errors that mean contention read as "another watcher exists". A
    filesystem that cannot lock at all (NFS without a lock daemon, some container
    bind mounts, WSL's Windows drives) reports a different error on POSIX, and
    then the status is _LOCK_UNSUPPORTED and the caller watches anyway, which is
    safe because evidence writes are atomic and the worst case is a duplicate
    rebuild. On Windows a held region and some restricted filesystems can both
    surface as EACCES and cannot be told apart by errno; there the ambiguity
    resolves to the safe outcome (no second watcher) at worst at the cost of
    this process not watching.
    """
    lock_path = repo_path / ".aletheore" / "watch.lock"
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(lock_path, "ab")  # noqa: SIM115 - held open on purpose
    except OSError:
        return _LOCK_UNWRITABLE, None
    try:
        _os_lock(handle.fileno())
    except OSError as exc:
        handle.close()
        # BlockingIOError is Python's own "would block", whatever errno the
        # platform used for it. PermissionError is deliberately not matched by
        # type: only its errno (EACCES, in the set above) means contention.
        if exc.errno in _CONTENTION_ERRNOS or isinstance(exc, BlockingIOError):
            return _LOCK_BUSY, None
        return _LOCK_UNSUPPORTED, None
    return _LOCK_HELD, handle


class BackgroundWatcher:
    """A `watch()` loop on a daemon thread, with a way to stop it.

    Everything that costs time (walking the tree to size it, building the
    mtime baseline) happens on that thread, never in the caller: the MCP
    server starts one before it is ready to answer its client, and a huge
    repository must not turn that into a startup timeout.
    """

    def __init__(
        self,
        repo_path: Path,
        report: Callable[[str], None],
        debounce_seconds: float,
        max_files: int,
        lock_handle,
        allow_hosted: bool = True,
        allow_network: bool = True,
    ) -> None:
        self.repo_path = repo_path
        self._report = report
        self._debounce_seconds = debounce_seconds
        self._max_files = max_files
        self._allow_hosted = allow_hosted
        self._allow_network = allow_network
        self._stop = threading.Event()
        self._lock_handle = lock_handle
        self._thread: threading.Thread | None = None
        # Set once the repository proved too large to watch. A caller that
        # restarts watchers after each scan checks it so it does not re-walk
        # and re-announce the same refusal every time. An Event, not a bare
        # bool, so the cross-thread hand-off is explicit rather than resting on
        # the GIL.
        self._declined = threading.Event()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def declined(self) -> bool:
        return self._declined.is_set()

    def _run(self) -> None:
        try:
            mtimes = _current_mtimes(self.repo_path, limit=self._max_files)
            if mtimes is None:
                self._declined.set()
                self._report(
                    f"file watching not started: more than {self._max_files} source files is over the limit "
                    "for automatic re-scans (run `aletheore watch` yourself, or re-scan when you need fresh evidence)"
                )
                return
            watch(
                self.repo_path,
                self._report,
                debounce_seconds=self._debounce_seconds,
                stop=self._stop,
                announce=(
                    f"watching {self.repo_path} ({len(mtimes)} source files): evidence re-scans "
                    f"{self._debounce_seconds:g}s after edits settle. Turn off with --no-watch or {WATCH_ENV_VAR}=0"
                ),
                initial_mtimes=mtimes,
                allow_hosted=self._allow_hosted,
                allow_network=self._allow_network,
            )
        except Exception as exc:  # noqa: BLE001
            # The likely causes are environmental (an exhausted inotify watch
            # limit, watchdog unavailable). Losing live updates must never take
            # the MCP server down with it, so say so and end the thread.
            self._report(f"file watching stopped ({type(exc).__name__}: {exc}); evidence will no longer refresh on edits")
        finally:
            self._release()

    def _release(self) -> None:
        handle, self._lock_handle = self._lock_handle, None
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass

    def stop(self, timeout: float = 6.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        # A rebuild can outlast the join timeout (about 9.5 s measured on a
        # 424-file repository). Releasing the repository lock now would let
        # another process start rebuilding while this thread is still writing
        # .aletheore/, which is exactly what the lock is for. If the thread is
        # still alive it releases the lock itself when it exits (_run's finally).
        if self._thread is None or not self._thread.is_alive():
            self._release()


def start_background_watch(
    repo_path: Path,
    report: Callable[[str], None],
    *,
    debounce_seconds: float = MCP_DEBOUNCE_SECONDS,
    max_files: int = MCP_MAX_WATCHED_FILES,
    allow_hosted: bool = True,
    allow_network: bool = True,
) -> BackgroundWatcher | None:
    """Start keeping this repository's evidence current in the background.

    Returns immediately with a watcher whose thread does the rest, or None
    when it cannot start at all (no evidence yet, or another process already
    watching); each of those is reported rather than silent, because the caller
    told the user watching was on by default and a quiet no-op would make that
    false. A repository over `max_files` is only discovered on the thread, which
    reports it and sets `declined`.
    """
    evidence_path = repo_path / ".aletheore" / "air.json"
    if not evidence_path.exists():
        # Nothing to keep current yet. rebuild() carries forward the last full
        # scan's slow-check results, so it needs one to exist.
        report("file watching not started: no evidence yet (run a scan first)")
        return None

    lock_status, lock_handle = _lock_repo(repo_path)
    if lock_status == _LOCK_BUSY:
        report("file watching not started here: another aletheore process is already watching this repository")
        return None
    if lock_status == _LOCK_UNWRITABLE:
        report("file watching not started: cannot write to .aletheore/ in this repository")
        return None
    # _LOCK_UNSUPPORTED falls through with no handle: watch without exclusion.

    watcher = BackgroundWatcher(
        repo_path, report, debounce_seconds, max_files, lock_handle, allow_hosted=allow_hosted, allow_network=allow_network
    )
    watcher._thread = threading.Thread(target=watcher._run, name="aletheore-mcp-watch", daemon=True)
    watcher._thread.start()
    return watcher
