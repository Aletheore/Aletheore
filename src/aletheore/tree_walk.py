"""`os.walk(top, followlinks=False)` that lists each directory once per scan, however many stages walk the tree.

A scan walks the repository from its root a dozen times (language detection, the module graph, manifests, secrets,
schema, endpoints' source roots, ...). On Apache Camel (36,000 files, 24,000 directories) a bare walk costs 1.7 s, so the
repeats cost about 20 s of a 74 s rebuild. Each stage prunes the walk its own way, so what is shared is the *listing* of
a directory, not any stage's filtered result: every stage still receives its own copies of the names and prunes them as
before. Order, symlink handling and unreadable directories match os.walk.

Listings are only reused inside `scan_scope()`, which a scan opens for its duration. Outside one, each directory is
listed independently, so a long-lived process (the MCP server, `watch`, the dashboard) can never read a listing from
before a file changed. With `followlinks=False`, both paths are iterative and tolerate directory trees deeper than
Python's recursion limit. `followlinks=True` delegates to `os.walk` to preserve link-following behavior."""
from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager

_lock = threading.Lock()
_depth = 0
# directory -> (subdirectory names, file names, subdirectory names that are symlinks, subdirectory names as a set),
# or None if it cannot be listed
_listings: dict[str, tuple[list[str], list[str], frozenset[str], frozenset[str]] | None] = {}
_MISSING = object()


@contextmanager
def scan_scope() -> Iterator[None]:
    """Reuse directory listings for the duration of one scan. Scopes nest; the cache is dropped when the outermost ends."""
    global _depth
    with _lock:
        if _depth == 0:
            _listings.clear()  # a generator resumed after its scope ended may have refilled it
        _depth += 1
    try:
        yield
    finally:
        with _lock:
            _depth -= 1
            if _depth == 0:
                _listings.clear()


def _read_directory(directory: str) -> tuple[list[str], list[str], frozenset[str], frozenset[str]] | None:
    """One uncached listing, classified as os.walk classifies entries; None when the directory cannot be listed."""
    try:
        with os.scandir(directory) as entries:
            found = list(entries)
    except OSError:
        return None  # os.walk skips a directory it cannot list
    dirs: list[str] = []
    files: list[str] = []
    linked: set[str] = set()
    for entry in found:
        try:
            is_dir = entry.is_dir()
        except OSError:
            is_dir = False
        if not is_dir:
            files.append(entry.name)
            continue
        dirs.append(entry.name)
        try:
            if entry.is_symlink():
                linked.add(entry.name)
        except OSError:
            pass
    return dirs, files, frozenset(linked), frozenset(dirs)


def _list(directory: str) -> tuple[list[str], list[str], frozenset[str], frozenset[str]] | None:
    with _lock:
        cached = _listings.get(directory, _MISSING)
    if cached is not _MISSING:
        return cached  # type: ignore[return-value]
    listing = _read_directory(directory)
    with _lock:
        if _depth > 0:
            _listings[directory] = listing
    return listing


def walk(top: str | os.PathLike, followlinks: bool = False) -> Iterator[tuple[str, list[str], list[str]]]:
    """Drop-in for `os.walk(top, followlinks=followlinks)`, top-down, honouring in-place pruning of `dirnames`."""
    with _lock:
        in_scope = _depth > 0
    if followlinks or not in_scope:
        yield from os.walk(top, followlinks=followlinks)
        return
    stack = [os.fspath(top)]
    while stack:
        current = stack.pop()
        listing = _list(current) if in_scope else _read_directory(current)
        if listing is None:
            continue
        known_dirs, files, linked, known_set = listing
        dirs = list(known_dirs)  # the caller may prune these in place; the cached listing must stay whole
        yield current, dirs, list(files)
        for name in reversed(dirs):
            path = os.path.join(current, name)
            is_link = name in linked if name in known_set else os.path.islink(path)
            if not is_link:
                stack.append(path)
