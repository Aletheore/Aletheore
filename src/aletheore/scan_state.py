"""Which commit a scan describes, and whether the working tree had edits on top of it."""

import subprocess  # nosec B404 - runs git with literal argument lists, never a shell
from pathlib import Path

from aletheore.git_exec import git_executable

_UNKNOWN = {"commit": None, "dirty": None}


def _git(repo_path: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(  # nosec B603 - git_executable() is an absolute path; the arguments are literals
        [git_executable(), "-C", str(repo_path), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )


def scan_state(repo_path: Path) -> dict:
    """`{"commit": <HEAD sha>, "dirty": <bool>}`, or `None` for each value git cannot give (not a repository, no commits).

    `dirty` is true when tracked files differ from HEAD or an untracked file exists, ignoring the `.aletheore/`
    directory and the root `.gitignore`, both of which a scan writes and neither of which can change a symbol or a call
    edge. Evidence of a dirty tree describes code that is in no commit.
    """
    try:
        head = _git(repo_path, "rev-parse", "HEAD")
        if head.returncode != 0:
            return dict(_UNKNOWN)
        status = _git(repo_path, "status", "--porcelain", "--", ".", ":(exclude).aletheore", ":(exclude).gitignore")
    except (OSError, subprocess.SubprocessError):
        return dict(_UNKNOWN)
    return {"commit": head.stdout.strip(), "dirty": bool(status.stdout.strip()) if status.returncode == 0 else None}
