"""Check each SCIP document against the checkout before trusting it."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .reader import Occurrence, ScipIndex


@dataclass(frozen=True)
class Rejection:
    path: str
    reason: str


def _inside(lengths: list[int], o: Occurrence) -> bool:
    """Every position of the occurrence is on a real line, at or before that line's end. A column is compared with the
    line's byte length: whatever the position encoding, a column beyond it cannot be inside the line."""
    positions = [(o.line, o.col), (o.end_line, o.end_col)]
    if o.enclosing:
        positions += [(o.enclosing[0], o.enclosing[1]), (o.enclosing[2], o.enclosing[3])]
    return all(0 <= line < len(lengths) and 0 <= col <= lengths[line] for line, col in positions)


def validate_documents(index: ScipIndex, repo: Path, index_mtime: float) -> tuple[set[str], list[Rejection], bool]:
    """(accepted document paths, rejections, stale).

    A document is rejected when its path leaves the repository, the file is missing or unreadable, or an occurrence
    points past the file's last line (an index of a different checkout). `stale` is true when an accepted file was
    modified after the index file was written."""
    root = repo.resolve()
    accepted: set[str] = set()
    rejected: list[Rejection] = []
    stale = False
    seen: set[str] = set()
    for d in index.documents:
        if d.path in seen:
            rejected.append(Rejection(d.path, "listed more than once"))
            continue
        seen.add(d.path)
        if not d.path or "\x00" in d.path or Path(d.path).is_absolute():
            rejected.append(Rejection(d.path.replace("\x00", "?"), "path outside repository"))
            continue
        try:
            full = (root / d.path).resolve()
        except (OSError, ValueError, RuntimeError):
            rejected.append(Rejection(d.path, "path outside repository"))
            continue
        if root != full and root not in full.parents:
            rejected.append(Rejection(d.path, "path outside repository"))
            continue
        if not full.is_file():
            rejected.append(Rejection(d.path, "missing file"))
            continue
        try:
            # split on "\n" so the empty text after a final newline is a valid position (line N, column 0): indexers end
            # whole-file and whole-module ranges there
            lengths = [len(line.rstrip("\r").encode("utf-8")) for line in full.read_text(encoding="utf-8", errors="replace").split("\n")]
            mtime = full.stat().st_mtime
        except OSError:
            rejected.append(Rejection(d.path, "unreadable"))
            continue
        if not all(_inside(lengths, o) for o in d.occurrences):
            rejected.append(Rejection(d.path, "range outside file"))
            continue
        accepted.add(d.path)
        stale = stale or mtime > index_mtime
    return accepted, rejected, stale
