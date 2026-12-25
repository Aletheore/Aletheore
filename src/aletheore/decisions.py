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
_COMMENT = re.compile(r"^\s*(?:#|//|--|;|/\*+|\*)\s*((?:WHY|NOTE|DECISION)\b[:\s(].*?)\s*(?:\*/)?\s*$")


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
               "--pretty=format:%x01%H%x00%ct%x00%B%x02")
    if out is None:
        return None
    commits = []
    for chunk in out.split("\x01")[1:]:
        head, _, names = chunk.partition("\x02")
        sha, time, message = head.split("\x00", 2)
        commits.append({"sha": sha, "time": int(time), "message": message.strip(),
                        "files": [line for line in names.splitlines() if line]})
    return commits


def _mentions(text: str, path: str) -> bool:
    return re.search(rf"(?<![\w/]){re.escape(path)}(?![\w/])", text) is not None


def _date(time: int) -> str:
    return datetime.datetime.fromtimestamp(time, datetime.timezone.utc).date().isoformat()


def _dated(decision: dict, time: int | None, history: list[dict], target: str) -> dict:
    if time is None:
        return {**decision, "date": None, "changes_since": None, "possibly_stale": False}
    changes = sum(1 for c in history if c["time"] > time and target in c["files"])
    return {**decision, "date": _date(time), "changes_since": changes, "possibly_stale": changes >= STALE_AFTER}


def _adr_link(adr: dict, history: list[dict], target: str) -> tuple[str, int | None] | None:
    """(how the ADR governs target, when it was recorded), or None."""
    touching = [c for c in history if adr["path"] in c["files"]]
    time = touching[-1]["time"] if touching else None
    if _mentions(adr["text"], target):
        return "mentioned", time
    if touching:
        for link, commits in (("same_commit", touching[-1:]), ("co_change", touching[:-1])):
            if any(target in c["files"] and len(c["files"]) <= _MAX_FILES_PER_COMMIT for c in commits):
                return link, time
    return None


def _comment_time(repo: Path, target: str, line: int) -> int | None:
    out = _git(repo, "blame", "--porcelain", "-L", f"{line},{line}", "--", target)
    if out is None or out.startswith("0" * 40):
        return None
    match = re.search(r"(?m)^committer-time (\d+)$", out)
    return int(match.group(1)) if match else None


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
    decisions = []

    documents, coverage = _adr_documents(repo)
    for adr in documents:
        link = _adr_link(adr, commits, target)
        if link:
            decisions.append(_dated({"source": "adr", "title": adr["title"], "evidence": adr["path"], "link": link[0]},
                                    link[1], commits, target))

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
                                 "evidence": commit["sha"], "link": link}, commit["time"], commits, target))

    if path.stat().st_size <= _MAX_FILE_BYTES:
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            match = _COMMENT.match(line)
            if match:
                decisions.append(_dated({"source": "comment", "title": match.group(1),
                                         "evidence": f"{target}:{number}", "link": "in_file"},
                                        _comment_time(repo, target, number) if history is not None else None,
                                        commits, target))

    return {"file": target, "decisions": decisions, "git_history": history is not None,
            "commits_read": len(commits), "history_truncated": len(commits) >= _MAX_COMMITS,
            "adr_files_checked": coverage["checked"]}
