"""Why a file is built the way it is: decisions from ADRs, commit messages and WHY/NOTE/DECISION comments.

Computed on demand from the working tree and `git log`. No model is called. A decision is `possibly_stale` when the
file has been committed to STALE_AFTER times or more since the decision was recorded; that says the file moved on,
not that the decision is wrong.
"""

from __future__ import annotations

import datetime
import re
import subprocess  # nosec B404 - git with a fixed argv, no shell
from pathlib import Path

from aletheore.git_exec import git_executable
from aletheore.symbol_intent import _adr_documents

STALE_AFTER = 10
_MAX_COMMITS = 5000
_MAX_FILES_PER_COMMIT = 20      # a sweeping commit says nothing about any one file in it
_MAX_FILE_BYTES = 1024 * 1024
_MAX_COMMIT_DECISIONS = 50
_REASON = re.compile(r"\b(because|instead of|rather than|decided|decision|revert(?:s|ed)?|so that|in order to)\b", re.I)
_COMMENT = re.compile(r"^\s*(#|//|--|;|/\*+|\*)\s*((?:WHY|NOTE|DECISION)\b[:\s(].*?)\s*(?:\*/)?\s*$")


def _git(repo: Path, *args: str) -> str | None:
    try:
        result = subprocess.run([git_executable(), "-c", "core.quotePath=false", *args], cwd=repo,  # nosec B603
                                capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def _history(repo: Path) -> list[dict] | None:
    """Newest first: {sha, time, message, files}."""
    out = _git(repo, "log", "--no-merges", "--relative", "-n", str(_MAX_COMMITS), "--name-only",
               "--pretty=format:%x00%x00%H%x00%ct%x00%B%x00")
    if out is None:
        return None
    parts = out.split("\x00")
    records = []
    for i in range(2, len(parts) - 3, 5):
        try:
            timestamp = int(parts[i + 1])
        except ValueError:
            timestamp = 0  # keep the commit: the record count also says whether history was cut short
        records.append({
            "sha": parts[i],
            "time": timestamp,
            "message": parts[i + 2].strip(),
            "files": [line for line in parts[i + 3].splitlines() if line],
        })
    return records


def _mentions(text: str, path: str) -> bool:
    return re.search(rf"(?<![\w/]){re.escape(path)}(?![\w/])", text) is not None


def _date(time: int) -> str:
    return datetime.datetime.fromtimestamp(time, datetime.timezone.utc).date().isoformat()


def _changes_since(repo: Path, sha: str, target: str, counted: dict) -> int | None:
    """Commits after `sha` that changed target, by history rather than clock, merges included."""
    if sha not in counted:
        out = _git(repo, "rev-list", "--count", f"{sha}..HEAD", "--", target)
        try:
            counted[sha] = int(out) if out is not None else None
        except ValueError:
            counted[sha] = None
    return counted[sha]


def _dated(decision: dict, when: tuple[str, int] | None, repo: Path, target: str, counted: dict) -> dict:
    """`when` is (sha, time) of the commit that recorded the decision."""
    changes = _changes_since(repo, when[0], target, counted) if when else None
    return {**decision, "date": _date(when[1]) if when else None, "changes_since": changes,
            "possibly_stale": changes is not None and changes >= STALE_AFTER}


def _added(repo: Path, path: str) -> dict | None:
    """The commit that added `path`, however far back."""
    out = _git(repo, "log", "--diff-filter=A", "--relative", "--pretty=format:%H %ct", "--", path)
    if not out or not out.strip():
        return None
    try:
        sha, raw_time = [line for line in out.splitlines() if line.strip()][-1].split()
        commit_time = int(raw_time)
    except (ValueError, IndexError):
        return None
    names = _git(repo, "show", "--relative", "--name-only", "--pretty=format:", sha) or ""
    return {"sha": sha, "time": commit_time, "files": [line for line in names.splitlines() if line]}


def _adr_link(repo: Path, adr: dict, history: list[dict], target: str) -> tuple[str, tuple[str, int] | None] | None:
    """(how the ADR governs target, the commit that recorded it), or None."""
    added = _added(repo, adr["path"])
    when = (added["sha"], added["time"]) if added else None
    if _mentions(adr["text"], target):
        return "mentioned", when

    def governs(commit: dict) -> bool:
        return target in commit["files"] and len(commit["files"]) <= _MAX_FILES_PER_COMMIT

    if added and governs(added):
        return "same_commit", when
    if any(adr["path"] in c["files"] and governs(c) for c in history if not added or c["sha"] != added["sha"]):
        return "co_change", when
    return None


def _blame(repo: Path, target: str, shallow: bool) -> dict[int, tuple[str, int]]:
    """line -> (sha, time) of the commit that last wrote it; one `git blame` for the whole file."""
    out = _git(repo, "blame", "--porcelain", "--", target) or ""
    times: dict[str, int] = {}
    boundary: set[str] = set()
    lines: dict[int, str] = {}
    sha = ""
    for row in out.split("\n"):
        header = re.match(r"^([0-9a-f]{40,64}) \d+ (\d+)", row)
        if header:
            sha = header.group(1)
            lines[int(header.group(2))] = sha
        elif row.startswith("committer-time "):
            try:
                times[sha] = int(row.split()[1])
            except (ValueError, IndexError):
                pass
        elif row == "boundary":
            boundary.add(sha)
    # in a shallow clone the oldest commit present takes the blame for everything older: its date means nothing
    return {n: (c, times[c]) for n, c in lines.items()
            if c in times and c.strip("0") and not (shallow and c in boundary)}


def find_decisions(repo: Path, target: str) -> dict:
    repo = Path(repo).resolve()
    path = (repo / target).resolve()
    if not path.is_relative_to(repo):
        raise ValueError(f"{target!r} is outside the repository")
    target = path.relative_to(repo).as_posix()
    if not path.is_file():
        raise ValueError(f"{target!r} is not a file in this repository")
    history = _history(repo)
    commits = history or []
    shallow = (_git(repo, "rev-parse", "--is-shallow-repository") or "").strip() == "true"
    counted: dict = {}
    decisions = []

    documents, coverage = _adr_documents(repo)
    for adr in documents:
        link = _adr_link(repo, adr, commits, target)
        if link:
            decisions.append(_dated({"source": "adr", "title": adr["title"], "evidence": adr["path"], "link": link[0]},
                                    link[1], repo, target, counted))

    found = 0
    for commit in commits:
        message = commit["message"]
        if found >= _MAX_COMMIT_DECISIONS or not message or not _REASON.search(message):
            continue
        if _mentions(message, target):
            link = "mentioned"
        elif target in commit["files"] and len(commit["files"]) <= _MAX_FILES_PER_COMMIT:
            link = "same_commit"
        else:
            continue
        found += 1
        decisions.append(_dated({"source": "commit", "title": message.splitlines()[0],
                                 "evidence": commit["sha"], "link": link}, (commit["sha"], commit["time"]),
                                repo, target, counted))

    if path.stat().st_size <= _MAX_FILE_BYTES:
        comments, in_block = [], False
        # split on newlines only, as git counts them: splitlines() also breaks on a form feed
        for number, line in enumerate(path.read_bytes().decode("utf-8", errors="replace").split("\n"), 1):
            match = _COMMENT.match(line.rstrip("\r"))
            # a leading `*` is a comment only inside /* */; elsewhere it is a list bullet
            if match and (match.group(1) != "*" or in_block):
                comments.append((number, match.group(2)))
            opened, closed = line.rfind("/*"), line.rfind("*/")
            if opened != closed:
                in_block = opened > closed
        written = _blame(repo, target, shallow) if comments and history is not None else {}
        for number, title in comments:
            decisions.append(_dated({"source": "comment", "title": title, "evidence": f"{target}:{number}",
                                     "link": "in_file"}, written.get(number), repo, target, counted))

    return {"file": target, "decisions": decisions, "git_history": history is not None,
            "commits_read": len(commits), "history_truncated": len(commits) >= _MAX_COMMITS,
            "history_shallow": shallow, "adr_files_checked": coverage["checked"],
            "adr_documents_skipped": coverage["skipped"][:20]}
