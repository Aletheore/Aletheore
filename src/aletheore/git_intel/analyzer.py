import os
import re
import subprocess  # nosec B404 - only invokes fixed git commands with shell=False
from datetime import datetime, timezone
from pathlib import Path

from aletheore.git_exec import git_executable
from aletheore.git_intel.graph_store import FileChurnTotal, GraphSnapshot, RepoGraphStore
from aletheore.git_intel.history_meta import cached_ahead_behind, history_facts
from aletheore.git_intel.incremental import (
    CO_CHANGE_PARTNERS_RETURNED,
    GitLogStreamError,
    _EPOCH_UTC,
    compute_repo_key,
    parse_commit_date,
    stream_commit_touches,
)
from aletheore.git_intel.sqlite_store import SQLiteRepoGraphStore, default_graph_db_path

HOTSPOT_LIMIT = 30
# A file is "high risk" at or above this score; the list is capped so a huge repository's
# evidence stays small.
HIGH_RISK_THRESHOLD = 0.8
HIGH_RISK_LIMIT = 500
# Scores are percentiles within the repository, so in a tiny one nearly every file lands above the threshold; below this
# many files there is no meaningful "high risk" subset.
HIGH_RISK_MIN_FILES = 10
RECENTLY_UPDATED_LIMIT = 10
CADENCE_WEEKS_RETURNED = 52

# Distinct from the generic exit code 1 other scan failures use, so callers
# that only see a subprocess exit code (scan_worker/jobs.py) can tell "the
# repo is likely too large for the memory available" apart
# from "something else went wrong" without parsing stderr text.
GIT_ANALYSIS_RESOURCE_EXIT_CODE = 2
_BUGFIX_SUBJECT = re.compile(r"\b(?:bug(?:s|fix)?|fix(?:ed|es|ing)?|hotfix(?:es)?|patch(?:ed|es)?|regression|CVE-\d{4}-\d+|GHSA-[0-9a-z-]+)\b", re.IGNORECASE)


class GitAnalysisError(RuntimeError):
    """A git subprocess this module depends on failed or was killed - most
    commonly the OS OOM killer on a repository whose history is too large
    to walk in the memory available (confirmed directly: a full scan of
    torvalds/linux under a 1GB cgroup limit got OOM-killed here). Raised
    instead of letting execution continue with truncated/empty output,
    which previously surfaced many call sites downstream as a confusing,
    unrelated IndexError/ValueError instead of one clear signal.
    """


def _run_git(repo_path: Path, *args: str) -> subprocess.CompletedProcess:
    # errors="ignore" (matching secrets.py's git-log subprocess) - real commit
    # history, especially anything spanning many years/contributors, isn't
    # guaranteed to be valid UTF-8 (confirmed on Linux's own history: strict
    # decoding crashed with UnicodeDecodeError on a non-UTF-8 byte in an old
    # commit's author name). A handful of unparseable bytes in one field
    # shouldn't take down the whole git analysis.
    return subprocess.run(  # nosec B603 - argv[0] is git_executable()'s absolute path, args are fixed
        [git_executable(), *args],
        cwd=repo_path,
        capture_output=True,
        text=True, encoding="utf-8",
        errors="ignore",
    )


def _run_git_or_raise(repo_path: Path, *args: str) -> subprocess.CompletedProcess:
    # For call sites past _has_commits() that assume success and parse the
    # output unconditionally - a negative returncode means the process was
    # killed by a signal (subprocess.run's documented convention), which for
    # a `git log` over a huge history is almost always the OOM killer.
    result = _run_git(repo_path, *args)
    if result.returncode != 0:
        command = " ".join(args)
        if result.returncode < 0:
            raise GitAnalysisError(
                f"git {command} was killed (likely out of memory) - this repository's "
                "history may be too large to analyze with the memory available"
            )
        raise GitAnalysisError(f"git {command} failed with exit code {result.returncode}")
    return result


def _has_commits(repo_path: Path) -> bool:
    result = _run_git(repo_path, "rev-parse", "--git-dir")
    if result.returncode != 0:
        return False
    result = _run_git(repo_path, "rev-list", "-1", "HEAD")
    return result.returncode == 0 and result.stdout.strip() != ""


def _unavailable(repo_path: Path) -> dict:
    """{"available": False, "reason": ...} saying why there is no git data."""
    if _run_git(repo_path, "rev-parse", "--git-dir").returncode != 0:
        return {"available": False, "reason": "not a git repository"}
    return {"available": False, "reason": "no commits yet"}


def _remote_names(repo_path: Path) -> set[str]:
    result = _run_git(repo_path, "remote")
    return set(result.stdout.strip().splitlines())


def _default_branch_ref(repo_path: Path) -> str | None:
    result = _run_git(repo_path, "symbolic-ref", "refs/remotes/origin/HEAD")
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip().removeprefix("refs/remotes/")
    result = _run_git(repo_path, "rev-parse", "--abbrev-ref", "HEAD")
    branch = result.stdout.strip()
    if result.returncode == 0 and branch and branch != "HEAD":
        return branch
    return None


def _ahead_behind(repo_path: Path, ref: str, branch: str) -> tuple[int, int]:
    result = _run_git(repo_path, "rev-list", "--left-right", "--count", f"{ref}...{branch}")
    if result.returncode != 0:
        return 0, 0
    parts = result.stdout.strip().split()
    if len(parts) != 2:
        return 0, 0
    behind, ahead = int(parts[0]), int(parts[1])
    return ahead, behind


def _ahead_behind_all(repo_path: Path, default_ref: str) -> dict[str, tuple[int, int]] | None:
    """Every branch's (ahead, behind) vs default_ref in one subprocess, via
    for-each-ref's %(ahead-behind:) atom (git >= 2.41). None if unsupported,
    so the caller falls back to one rev-list per branch."""
    result = _run_git(
        repo_path,
        "for-each-ref",
        f"--format=%(refname:short)\t%(ahead-behind:{default_ref})",
        "refs/heads",
        "refs/remotes",
    )
    if result.returncode != 0:
        return None
    counts: dict[str, tuple[int, int]] = {}
    for line in result.stdout.splitlines():
        name, _, pair = line.partition("\t")
        parts = pair.split()
        if len(parts) != 2:
            return None
        counts[name] = (int(parts[0]), int(parts[1]))
    return counts


def _parse_branches(repo_path: Path, now: datetime) -> list[dict]:
    result = _run_git(
        repo_path,
        "for-each-ref",
        "--format=%(refname:short)\t%(committerdate:iso-strict)",
        "refs/heads",
        "refs/remotes",
    )
    remotes = _remote_names(repo_path)
    default_ref = _default_branch_ref(repo_path)
    batched = (
        cached_ahead_behind(repo_path, default_ref, lambda: _ahead_behind_all(repo_path, default_ref))
        if default_ref is not None
        else None
    )
    branches = []
    for line in result.stdout.strip().splitlines():
        if not line.strip():
            continue
        name, date_str = line.split("\t")
        if name in remotes or name.endswith("/HEAD"):
            continue
        branch_type = "remote" if name.startswith("origin/") or (
            "/" in name and name.split("/")[0] in remotes
        ) else "local"
        last_commit_at = parse_commit_date(date_str)
        stale_days = (now - last_commit_at).days

        ahead, behind = 0, 0
        if default_ref is not None and name != default_ref:
            if batched is not None and name in batched:
                ahead, behind = batched[name]
            else:
                ahead, behind = _ahead_behind(repo_path, default_ref, name)

        branches.append(
            {
                "name": name,
                "type": branch_type,
                "last_commit_at": last_commit_at.isoformat(),
                "stale_days": stale_days,
                "ahead_of_main": ahead,
                "behind_main": behind,
            }
        )
    return branches


def _current_branch(repo_path: Path) -> str:
    # Keys the persisted graph - a checkout on a different branch between
    # scans must not be treated as "the same sync state", or commits unique
    # to the new branch would look like they'd already been analyzed.
    # Detached HEAD (bare "HEAD") is a known, accepted gap: multiple
    # different detached checkouts share one bucket rather than each
    # getting isolated sync state - rare in practice, since analyze_git
    # almost always runs against a real checked-out branch.
    result = _run_git(repo_path, "rev-parse", "--abbrev-ref", "HEAD")
    branch = result.stdout.strip()
    return branch if result.returncode == 0 and branch else "HEAD"


def _sha_exists(repo_path: Path, sha: str) -> bool:
    return _run_git(repo_path, "cat-file", "-e", sha).returncode == 0


def _is_ancestor_of_head(repo_path: Path, sha: str) -> bool:
    """True only if `sha` is still reachable from HEAD.

    Existence alone is not enough: git keeps orphaned objects (amend, rebase,
    force-push) until gc, so a rewritten-away sync pointer still "exists" and
    an `old..HEAD` range against it re-returns the whole rewritten branch.
    """
    return _sha_exists(repo_path, sha) and (
        _run_git(repo_path, "merge-base", "--is-ancestor", sha, "HEAD").returncode == 0
    )


def default_store(repo_path: Path) -> RepoGraphStore:
    return SQLiteRepoGraphStore(default_graph_db_path(repo_path))


def _sync_graph(
    repo_path: Path,
    store: RepoGraphStore,
    now: datetime,
    depth_cap: int | None,
    branch: str | None = None,
) -> tuple[GraphSnapshot, bool]:
    """Brings the persisted graph up to date with HEAD and returns the
    resulting snapshot, plus whether this was a full (re)baseline rather
    than an incremental delta - only a baseline can be depth-limited, so
    callers use this to decide whether to flag history as partial.

    `branch` defaults to auto-detecting the repo's current checkout, which
    is right for a normal local clone but wrong for a hosted scan clone
    checked out at a bare SHA (detached HEAD) - every such clone would
    otherwise collapse onto the same literal "HEAD" bucket regardless of
    which actual branch/PR it came from, corrupting deltas across unrelated
    scans. Hosted callers must pass an explicit, stable branch key instead.
    """
    repo_key = compute_repo_key(repo_path)
    branch = branch if branch is not None else _current_branch(repo_path)
    snapshot = store.load(repo_key, branch)

    if snapshot.last_synced_sha is None or not _is_ancestor_of_head(
        repo_path, snapshot.last_synced_sha
    ):
        # No prior state, or the sync pointer no longer exists in this repo
        # or is no longer an ancestor of HEAD (history was rewritten, e.g. a
        # rebase/amend/force-push) -
        # either way, prior aggregates can't be trusted to merge into.
        rev_range = "HEAD"
        reset = True
        max_commits = depth_cap
    else:
        rev_range = f"{snapshot.last_synced_sha}..HEAD"
        reset = False
        max_commits = None  # a delta is already bounded by however much landed since last sync

    try:
        commits = list(stream_commit_touches(repo_path, rev_range, max_commits=max_commits))
    except GitLogStreamError as exc:
        raise GitAnalysisError(str(exc)) from exc

    new_head = _run_git_or_raise(repo_path, "rev-parse", "HEAD").stdout.strip()
    store.apply_commits(repo_key, branch, commits, new_sync_sha=new_head, new_sync_at=now, reset=reset)
    return store.load(repo_key, branch), reset


def _ownership_summary(snapshot: GraphSnapshot) -> list[dict]:
    total = sum(o.commit_count for o in snapshot.ownership.values())
    if total == 0:
        return []
    return [
        {
            "email": o.email,
            "names": sorted(o.names),
            "commit_count": o.commit_count,
            "percent": round(o.commit_count / total, 4),
        }
        for o in sorted(snapshot.ownership.values(), key=lambda o: -o.commit_count)
    ]


def _file_ownership_summary(snapshot: GraphSnapshot, modules: list[dict]) -> dict[str, list[dict]]:
    current_paths = {module["path"] for module in modules}
    result = {}
    for path, churn in snapshot.file_churn.items():
        if path not in current_paths or not churn.owners:
            continue
        total = sum(owner.commit_count for owner in churn.owners.values())
        result[path] = [
            {
                "email": owner.email,
                "names": sorted(owner.names),
                "commit_count": owner.commit_count,
                "percent": round(owner.commit_count / total, 4),
            }
            for owner in sorted(churn.owners.values(), key=lambda owner: -owner.commit_count)
        ]
    return result


def _cadence_summary(snapshot: GraphSnapshot, now: datetime) -> dict:
    if not snapshot.cadence_weekly_counts:
        return {"weekly_counts": [], "trend": "flat", "most_recent_week_partial": False}

    sorted_weeks = sorted(snapshot.cadence_weekly_counts.items())
    weekly_counts = [count for _week, count in sorted_weeks[-CADENCE_WEEKS_RETURNED:]]

    if len(weekly_counts) < 2:
        trend = "flat"
    else:
        midpoint = len(weekly_counts) // 2
        first_half = sum(weekly_counts[:midpoint]) / max(midpoint, 1)
        second_half = sum(weekly_counts[midpoint:]) / max(len(weekly_counts) - midpoint, 1)
        if second_half > first_half * 1.2:
            trend = "increasing"
        elif second_half < first_half * 0.8:
            trend = "decreasing"
        else:
            trend = "flat"

    last_week_start = sorted_weeks[-1][0]
    days_into_last_bucket = (now.date() - last_week_start).days
    most_recent_week_partial = days_into_last_bucket < 7

    return {
        "weekly_counts": weekly_counts,
        "trend": trend,
        "most_recent_week_partial": most_recent_week_partial,
    }


def _last_commit_at(churn: FileChurnTotal) -> datetime | None:
    # recent_commits is already newest-first (see FileChurnTotal's own
    # docstring) - this is a lookup into data already computed while
    # streaming git log, never a fresh git call.
    return churn.recent_commits[0].committed_at if churn.recent_commits else None


def _bugfix_history(churn: FileChurnTotal) -> tuple[int, bool]:
    """Count bug-fix-like subjects in the retained recent history window."""
    recent = churn.recent_commits
    count = sum(bool(_BUGFIX_SUBJECT.search(commit.subject)) for commit in recent)
    return count, len(recent) < churn.churn_count


def _average_rank_percentiles(values: list[float]) -> list[float]:
    """Percentile rank in (0, 1] of each value among `values`, ties sharing
    their average rank so equal inputs never get an arbitrary ordering."""
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    start = 0
    while start < len(order):
        end = start
        while end + 1 < len(order) and values[order[end + 1]] == values[order[start]]:
            end += 1
        for position in range(start, end + 1):
            ranks[order[position]] = ((start + end) / 2 + 1) / len(values)
        start = end + 1
    return ranks


def file_risk_scores(churn_by_path: dict[str, int], size_by_path: dict[str, int]) -> dict[str, float]:
    """Per-file risk in (0, 1]: the mean of the file's churn percentile and
    size percentile within this repository. Covers every file given, not a
    capped top-N, so a PR reviewer can look up any changed file.

    Churn alone ranked Repowise's published 21-repository benchmark files
    at 0.734 mean AUC; adding size lifted it to 0.762 (chosen on a dev half of
    the repos, 0.737 vs 0.713 on the held-out half). With no size data it falls back to churn
    alone."""
    paths = sorted(churn_by_path)
    if not paths:
        return {}
    churn_pct = _average_rank_percentiles([churn_by_path[path] for path in paths])
    if not size_by_path:
        return {path: round(value, 4) for path, value in zip(paths, churn_pct)}
    size_pct = _average_rank_percentiles([size_by_path.get(path, 0) for path in paths])
    return {path: round((c + s) / 2, 4) for path, c, s in zip(paths, churn_pct, size_pct)}


def _file_size(repo_path: Path, path: str) -> int:
    try:
        return os.path.getsize(repo_path / path)
    except OSError:
        return 0


def _live_files_and_risk(
    snapshot: GraphSnapshot, repo_path: Path | None
) -> tuple[dict[str, FileChurnTotal], dict[str, float]]:
    live = {
        path: churn
        for path, churn in snapshot.file_churn.items()
        # deleted/renamed away: churn history for a file no longer in the tree
        if repo_path is None or (repo_path / path).exists()
    }
    sizes = {path: _file_size(repo_path, path) for path in live} if repo_path is not None else {}
    return live, file_risk_scores({path: churn.churn_count for path, churn in live.items()}, sizes)


def _high_risk_summary(snapshot: GraphSnapshot, repo_path: Path | None, live_risk=None) -> list[dict]:
    live, risk = live_risk or _live_files_and_risk(snapshot, repo_path)
    if len(live) < HIGH_RISK_MIN_FILES:
        return []
    flagged = [
        {"path": path, "risk_score": score, "churn_count": live[path].churn_count}
        for path, score in risk.items()
        if score >= HIGH_RISK_THRESHOLD
    ]
    flagged.sort(key=lambda item: (-item["risk_score"], -item["churn_count"], item["path"]))
    return flagged[:HIGH_RISK_LIMIT]


def live_risk_from_snapshot(snapshot: GraphSnapshot, repo_path: Path):
    """The live files and their risk scores, computed once so hotspots and the high-risk list share one pass over the tree."""
    return _live_files_and_risk(snapshot, repo_path)


def high_risk_from_snapshot(snapshot: GraphSnapshot, repo_path: Path, live_risk=None) -> list[dict]:
    """The files whose risk score is at or above HIGH_RISK_THRESHOLD, from a snapshot the
    caller already synced. Unlike the capped hotspots list this is what a PR review looks
    changed files up in."""
    return _high_risk_summary(snapshot, repo_path, live_risk)


def compute_high_risk_files(
    repo_path: Path,
    *,
    store: RepoGraphStore | None = None,
    depth_cap: int | None = None,
    branch: str | None = None,
) -> list[dict]:
    owns_store = store is None
    store = store or default_store(repo_path)
    try:
        snapshot, _reset = _sync_graph(repo_path, store, datetime.now(timezone.utc), depth_cap, branch)
    finally:
        if owns_store and isinstance(store, SQLiteRepoGraphStore):
            store.close()
    return _high_risk_summary(snapshot, repo_path)


def _hotspots_summary(
    snapshot: GraphSnapshot, modules: list[dict], repo_path: Path | None = None, live_risk=None
) -> list[dict]:
    dependents_by_path = {module["path"]: len(module.get("imported_by", [])) for module in modules}
    live, risk = live_risk or _live_files_and_risk(snapshot, repo_path)
    hotspots = []
    for path, churn in live.items():
        partners = sorted(
            churn.co_change_counts.items(), key=lambda item: (-item[1], item[0])
        )[:CO_CHANGE_PARTNERS_RETURNED]
        last_commit_at = _last_commit_at(churn)
        hotspots.append(
            {
                "path": path,
                "churn_count": churn.churn_count,
                "risk_score": risk[path],
                "co_change_partners": [
                    {"path": partner, "co_occurrences": count} for partner, count in partners
                ],
                "dependents_count": dependents_by_path.get(path, 0),
                "last_commit_at": last_commit_at.isoformat() if last_commit_at else None,
                "recent_bugfix_commit_count": _bugfix_history(churn)[0],
                "bugfix_history_truncated": _bugfix_history(churn)[1],
            }
        )
    # Still ordered by churn, as before: risk_score is an added field, so which files make the list does not change.
    return sorted(hotspots, key=lambda item: (-item["churn_count"], item["path"]))[:HOTSPOT_LIMIT]


def _recently_updated_summary(snapshot: GraphSnapshot, repo_path: Path | None = None) -> list[dict]:
    """The most recently touched files repo-wide, ranked by recency rather
    than churn - a high-churn hotspot and a file edited five minutes ago are
    different questions, and HOTSPOT_LIMIT's churn-ranked top 30 can easily
    exclude a low-churn file that was just touched."""
    dated = []
    for path, churn in snapshot.file_churn.items():
        last_commit_at = _last_commit_at(churn)
        if last_commit_at is not None:
            dated.append((last_commit_at, path))
    # Sort on the real datetime, not its isoformat() string: committed_at
    # keeps each commit's own original UTC offset (`--date=iso-strict`,
    # see incremental.py), and two offset-preserving isoformat strings do
    # not string-compare in real chronological order - e.g.
    # '...23:00:00-08:00' (actual UTC 07:00 the next day) sorts as earlier
    # than '...01:00:00+00:00' (actual UTC 01:00) even though it's the
    # later real instant. Found in a backward audit: ships despite
    # passing tests because the existing tests' commits all share one
    # local timezone offset and never exercise a cross-offset comparison.
    dated.sort(key=lambda item: item[0], reverse=True)
    if repo_path is not None:
        # Filter after ranking and before the cut, so deleted files don't
        # occupy slots a real, existing file should have.
        dated = [item for item in dated if (repo_path / item[1]).exists()]
    return [
        {"path": path, "last_commit_at": last_commit_at.isoformat()}
        for last_commit_at, path in dated[:RECENTLY_UPDATED_LIMIT]
    ]


def compute_hotspots(
    repo_path: Path,
    modules: list[dict],
    *,
    store: RepoGraphStore | None = None,
    depth_cap: int | None = None,
    branch: str | None = None,
) -> list[dict]:
    owns_store = store is None
    store = store or default_store(repo_path)
    try:
        snapshot, _reset = _sync_graph(repo_path, store, datetime.now(timezone.utc), depth_cap, branch)
    finally:
        if owns_store and isinstance(store, SQLiteRepoGraphStore):
            store.close()
    return _hotspots_summary(snapshot, modules, repo_path)


def hotspots_from_snapshot(snapshot: GraphSnapshot, modules: list[dict], repo_path: Path, live_risk=None) -> list[dict]:
    """compute_hotspots for a snapshot the caller already synced to HEAD."""
    return _hotspots_summary(snapshot, modules, repo_path, live_risk)


def recently_updated_from_snapshot(snapshot: GraphSnapshot, repo_path: Path) -> list[dict]:
    """compute_recently_updated for a snapshot the caller already synced."""
    return _recently_updated_summary(snapshot, repo_path)


def compute_recently_updated(
    repo_path: Path,
    *,
    store: RepoGraphStore | None = None,
    depth_cap: int | None = None,
    branch: str | None = None,
) -> list[dict]:
    """The most recently touched files repo-wide - see
    _recently_updated_summary's docstring for why this is a separate ranking
    from compute_hotspots' churn-ranked list, not a slice of it. A second
    _sync_graph call, same as compute_hotspots' own - cheap here since the
    incremental store already has this scan's commits synced by the time
    both are called in the same evidence build (see evidence.py), so this
    resolves to a cache read, not a second history walk."""
    owns_store = store is None
    store = store or default_store(repo_path)
    try:
        snapshot, _reset = _sync_graph(repo_path, store, datetime.now(timezone.utc), depth_cap, branch)
    finally:
        if owns_store and isinstance(store, SQLiteRepoGraphStore):
            store.close()
    return _recently_updated_summary(snapshot, repo_path)


def _first_commit_at(repo_path: Path) -> datetime:
    # `git log --reverse HEAD` walks and formats the *entire* history just to
    # read its first line - confirmed as the exact query that got OOM-killed
    # scanning torvalds/linux's 1.46M commits under a 1GB limit. Root commits
    # are directly enumerable without touching anything in between: normally
    # there's exactly one, but a repo with merged unrelated histories can
    # have several, so take the oldest of whichever `--max-parents=0` finds -
    # still O(root commits), never O(total commits).
    facts = history_facts(repo_path)
    if facts is not None:
        root_shas = list(facts.root_shas)
    else:
        roots_result = _run_git_or_raise(repo_path, "rev-list", "--max-parents=0", "HEAD")
        root_shas = [line for line in roots_result.stdout.strip().splitlines() if line]
    dates = []
    for sha in root_shas:
        date_result = _run_git_or_raise(repo_path, "log", "-1", "--format=%ad", "--date=iso-strict", sha)
        dates.append(parse_commit_date(date_result.stdout.strip()))
    # parse_commit_date's own epoch fallback is deliberately "very old" so a
    # malformed date never skews a *most-recent* ranking as if it just
    # happened (see incremental.py's _EPOCH_UTC comment) - but that same
    # "very old" value is exactly wrong to feed into this min(), where it's
    # the *oldest* value that wins. A repo with several root commits (a
    # merged unrelated history) had a single malformed one silently set the
    # whole repo's founding date to 1970-01-01, reporting it as ~56 years
    # old, regardless of what every other root commit's real date said.
    # Excluding epoch-fallback dates here means one bad commit no longer
    # poisons a min() across otherwise-good ones; only degrades back to the
    # epoch value in the genuinely-unrecoverable case where every root
    # commit's date is unparseable.
    real_dates = [d for d in dates if d != _EPOCH_UTC]
    return min(real_dates) if real_dates else min(dates)


def analyze_git(
    repo_path: Path,
    modules: list[dict] | None = None,
    now: datetime | None = None,
    *,
    store: RepoGraphStore | None = None,
    depth_cap: int | None = None,
    branch: str | None = None,
) -> dict:
    prepared = prepare_git_analysis(repo_path, now, store=store, depth_cap=depth_cap, branch=branch)
    return finish_git_analysis(prepared, modules)


def prepare_git_analysis(
    repo_path: Path,
    now: datetime | None = None,
    *,
    store: RepoGraphStore | None = None,
    depth_cap: int | None = None,
    branch: str | None = None,
) -> dict:
    """Everything in analyze_git except the per-module ownership summary, so
    the slow part (walking history into the graph store) can run while the
    module graph is still being built. Pair with finish_git_analysis."""
    if now is None:
        now = datetime.now(timezone.utc)

    if not _has_commits(repo_path):
        return _unavailable(repo_path)

    facts = history_facts(repo_path)
    if facts is not None:
        total_commits = facts.total_commits
    else:
        total_commits_result = _run_git_or_raise(repo_path, "rev-list", "--count", "HEAD")
        total_commits = int(total_commits_result.stdout.strip())

    repo_age_days = (now - _first_commit_at(repo_path)).days

    owns_store = store is None
    store = store or default_store(repo_path)
    try:
        snapshot, _was_full_rebuild = _sync_graph(repo_path, store, now, depth_cap, branch)
    finally:
        if owns_store and isinstance(store, SQLiteRepoGraphStore):
            store.close()

    # Not derived from depth_cap at all, deliberately: that parameter only
    # describes what THIS call asked for, not what the persisted store
    # actually holds. A store rebuilt under an earlier, different cap (or
    # whose cap was later raised/removed via
    # ALETHEORE_GIT_HISTORY_DEPTH_CAP) stays capped - incremental syncs
    # never backfill older history - so comparing against the current
    # call's depth_cap could silently flip back to "complete" the moment a
    # later call's cap no longer matches the one the store was actually
    # built under. commit_count is incremented exactly once per commit per
    # author while folding (incremental.py), so summing it across every
    # owner is an exact count of how many distinct commits this store has
    # actually folded in - comparing that against the real total directly
    # answers "does the store hold full history", independent of any cap
    # bookkeeping across calls.
    stored_commit_count = sum(owner.commit_count for owner in snapshot.ownership.values())
    history_depth_limited = stored_commit_count < total_commits
    # A shallow clone's boundary commit looks like a root commit, so repo age
    # and total_commits describe the clone, not the project. There is no way
    # to recover the real values locally; flag the history as partial so the
    # fields are not read as authoritative.
    if _run_git(repo_path, "rev-parse", "--is-shallow-repository").stdout.strip() == "true":
        history_depth_limited = True

    return {
        "available": True,
        "_snapshot": snapshot,
        "branches": _parse_branches(repo_path, now),
        "commit_cadence": _cadence_summary(snapshot, now),
        "ownership": _ownership_summary(snapshot),
        "repo_age_days": repo_age_days,
        "total_commits": total_commits,
        "history_depth_limited": history_depth_limited,
    }


def finish_git_analysis(prepared: dict, modules: list[dict] | None) -> dict:
    if not prepared.get("available"):
        reason = prepared.get("reason")
        return {"available": False, **({"reason": reason} if reason else {})}
    return {
        "available": True,
        "branches": prepared["branches"],
        "commit_cadence": prepared["commit_cadence"],
        "ownership": prepared["ownership"],
        "file_ownership": _file_ownership_summary(prepared["_snapshot"], modules or []),
        "repo_age_days": prepared["repo_age_days"],
        "total_commits": prepared["total_commits"],
        "history_depth_limited": prepared["history_depth_limited"],
    }
