"""Check each SCIP document against the checkout before trusting it."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .reader import ScipIndex


@dataclass(frozen=True)
class Rejection:
    path: str
    reason: str


def validate_documents(index: ScipIndex, repo: Path, index_mtime: float) -> tuple[set[str], list[Rejection], bool]:
    """(accepted document paths, rejections, stale).

    A document is rejected when its path leaves the repository, the file is missing or unreadable, or an occurrence
    points past the file's last line (an index of a different checkout). `stale` is true when an accepted file was
    modified after the index file was written."""
    root = repo.resolve()
    accepted: set[str] = set()
    rejected: list[Rejection] = []
    stale = False
    for d in index.documents:
        if not d.path or Path(d.path).is_absolute():
            rejected.append(Rejection(d.path, "path outside repository"))
            continue
        full = (root / d.path).resolve()
        if root != full and root not in full.parents:
            rejected.append(Rejection(d.path, "path outside repository"))
            continue
        if not full.is_file():
            rejected.append(Rejection(d.path, "missing file"))
            continue
        try:
            line_count = max(len(full.read_text(encoding="utf-8", errors="replace").splitlines()), 1)
            mtime = full.stat().st_mtime
        except OSError:
            rejected.append(Rejection(d.path, "unreadable"))
            continue
        furthest = max((max(o.line, o.end_line, o.enclosing[2] if o.enclosing else 0) for o in d.occurrences), default=0)
        if furthest >= line_count:
            rejected.append(Rejection(d.path, "range outside file"))
            continue
        accepted.add(d.path)
        stale = stale or mtime > index_mtime
    return accepted, rejected, stale
