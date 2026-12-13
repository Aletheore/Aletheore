"""Labels for calibrating the risk level: was the changed code later fixed?

A change counts as risky if, within `window_days` after it, a commit whose message reads like a fix touched the same file (or the same
function). This is the usual approximation in defect-prediction research. It is noisy: a fix commit may not fix this change, and a bug
may never be committed as a fix. It is also right-censored, so callers must only label commits older than the window.
"""

import re
import subprocess  # nosec B404 - runs git with literal argument lists, never a shell

from aletheore.git_exec import git_executable

_FIX = re.compile(r"\b(?:fix(?:e[sd]|es)?|bugfix(?:es)?|bugs?|regression|revert(?:ed)?|crash(?:es|ed)?|hotfix)\b", re.IGNORECASE)
_SHA = re.compile(r"^[0-9a-f]{40}$")
DAY = 86400


def is_fix_message(subject: str) -> bool:
    return bool(_FIX.search(subject))


def _git(repo, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([git_executable(), "-C", str(repo), *args],  # nosec B603 - absolute git, literal arguments plus shas and paths
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def commit_time(repo, sha: str) -> int:
    return int(_git(repo, "show", "-s", "--format=%ct", sha).stdout.strip())


def _fix_in(output: str, until: int) -> bool:
    for line in output.splitlines():
        parts = line.split("\t", 2)
        if len(parts) == 3 and _SHA.match(parts[0]) and parts[1].isdigit() and int(parts[1]) <= until and is_fix_message(parts[2]):
            return True
    return False


def later_fix_in_file(repo, sha: str, pinned: str, path: str, *, window_days: int) -> bool:
    """A fix-like commit after `sha` (never `sha` itself), no later than `window_days` on, touched `path`."""
    until = commit_time(repo, sha) + window_days * DAY
    done = _git(repo, "log", "--no-merges", "--format=%H%x09%ct%x09%s", f"{sha}..{pinned}", "--", path)
    return done.returncode == 0 and _fix_in(done.stdout, until)


def later_fix_in_function(repo, sha: str, pinned: str, path: str, names: list[str], *, window_days: int) -> bool | None:
    """As `later_fix_in_file`, but only commits that changed one of the named functions. None when git cannot follow any of them
    (renamed or removed since): the answer is unknown, not 'no fix'."""
    until = commit_time(repo, sha) + window_days * DAY
    resolved = False
    for name in names:
        done = _git(repo, "log", "--no-merges", "-s", "--format=%H%x09%ct%x09%s", f"-L:{name}:{path}", f"{sha}..{pinned}")
        if done.returncode != 0:
            continue
        resolved = True
        if _fix_in(done.stdout, until):
            return True
    return False if resolved else None


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@", re.MULTILINE)
_BLAME_HEAD = re.compile(r"^([0-9a-f]{40}) \d+ \d+", re.MULTILINE)


def later_fix_of_change(repo, sha: str, pinned: str, path: str, *, window_days: int) -> bool:
    """Stricter than `later_fix_in_file`: a fix-like commit within the window rewrote or removed a line that `sha` introduced
    (the fix's removed lines, blamed in its parent, point back at `sha`). A fix to other lines of the same file does not count."""
    until = commit_time(repo, sha) + window_days * DAY
    done = _git(repo, "log", "--no-merges", "--format=%H%x09%ct%x09%s", f"{sha}..{pinned}", "--", path)
    if done.returncode != 0:
        return False
    for line in done.stdout.splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3 or not (_SHA.match(parts[0]) and parts[1].isdigit() and int(parts[1]) <= until and is_fix_message(parts[2])):
            continue
        fix = parts[0]
        diff = _git(repo, "diff", "-U0", f"{fix}^", fix, "--", path)
        if diff.returncode != 0:
            continue
        for hunk in _HUNK.finditer(diff.stdout):
            start, count = int(hunk.group(1)), int(hunk.group(2) if hunk.group(2) is not None else 1)
            if count == 0:
                continue
            blame = _git(repo, "blame", "--porcelain", "-L", f"{start},{start + count - 1}", f"{fix}^", "--", path)
            if blame.returncode == 0 and any(m.group(1) == sha for m in _BLAME_HEAD.finditer(blame.stdout)):
                return True
    return False


def later_revert(repo, sha: str, pinned: str, *, window_days: int) -> bool:
    """A commit within the window whose message says it reverts `sha`."""
    until = commit_time(repo, sha) + window_days * DAY
    done = _git(repo, "log", "--no-merges", f"--grep=This reverts commit {sha}", "--format=%H%x09%ct", f"{sha}..{pinned}")
    return done.returncode == 0 and any(len(p := line.split("\t")) == 2 and p[1].isdigit() and int(p[1]) <= until for line in done.stdout.splitlines())
