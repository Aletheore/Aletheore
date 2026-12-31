"""Coverage of a change: which added or changed lines did no test run.

A line counts only if the coverage report measured it, so comments, blank lines and other non-executable
code never count against a change. A changed file the report does not mention is listed, not counted:
it may be a document, or code that no test imports.
"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from aletheore.coverage_reports import CoverageReport
from aletheore.diff_symbols import DiffError, FileChange, git_changes, git_prefix


def patch_changes(repo: Path, base: str | None) -> list[FileChange]:
    """The diff to measure, every path named from the top of the repository. With `base` the line numbers are those of
    HEAD, so a changed file with uncommitted edits is refused: the report would be numbering different lines."""
    changes = git_changes(repo, base, untracked_from_top=True)
    if base is not None:
        dirty = {c.path for c in git_changes(repo, None, untracked_from_top=True)}
        both = sorted(dirty & {c.path for c in changes})
        if both:
            raise DiffError(f"uncommitted edits in {', '.join(both)}: commit or stash them, or leave out --base")
    return changes


def patch_coverage(repo: Path, report: CoverageReport, report_path: Path, changes: Sequence[FileChange]) -> dict:
    prefix = git_prefix(repo)          # git names paths from the top of the repository, the report from `repo`
    written = report_path.stat().st_mtime
    measured = {file.path: file for file in report.files}
    files, missing, stale = [], [], []
    for change in sorted(changes, key=lambda c: c.path):
        if change.status == "deleted" or not change.path.startswith(prefix):
            continue
        path = change.path[len(prefix):]
        if repo / path == report_path:
            continue
        source = repo / path
        try:
            if source.is_file() and source.stat().st_mtime > written:
                stale.append(path)
        except OSError:
            pass
        # An untracked file has no hunks: all of it is new.
        added = None if change.status == "added" and not change.hunks else {
            line for hunk in change.hunks for line in range(hunk.new_start, hunk.new_start + hunk.new_len)
        }
        if added is not None and not added:
            continue                   # a rename with no edits, or lines only removed
        file = measured.get(path)
        if file is None:
            missing.append(path)
            continue
        covered = sorted(n for n in file.covered_lines if added is None or n in added)
        uncovered = sorted(n for n in file.missed_lines if added is None or n in added)
        if not covered and not uncovered:
            continue
        files.append({"path": path, "covered_lines": covered, "uncovered_lines": uncovered})
    covered_count = sum(len(f["covered_lines"]) for f in files)
    total = covered_count + sum(len(f["uncovered_lines"]) for f in files)
    return {
        "covered": covered_count,
        "total": total,
        "percent": round(covered_count * 100 / total, 2) if total else None,
        "files": files,
        "not_in_report": missing,
        "changed_after_report": stale,
    }


def line_ranges(lines: Sequence[int]) -> str:
    """[1, 2, 3, 7] -> "1-3, 7"."""
    runs: list[list[int]] = []
    for n in lines:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)
