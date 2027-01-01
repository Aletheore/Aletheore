"""Tolerant file reads for scan stages.

An unreadable file (permission denied, removed mid-scan, a path past the
Windows length limit) or an undecodable one must never crash a scan. Every
stage that reads scanned source goes through these helpers (or an equivalent
try/except) so the file is skipped, and the skip is recorded here so the
evidence can list it (`repository.unreadable_files`) instead of hiding it.
"""

from __future__ import annotations

import codecs
import mmap
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

_lock = threading.Lock()
_records: dict[str, str] = {}

# UTF-32 first: its little-endian mark starts with the UTF-16 one. These codecs drop the mark they read.
_BYTE_ORDER_MARKS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)


# Files below this size are read into memory instead of mapped. A mapping of a
# file that another process truncates mid-scan raises SIGBUS on the next read
# past the new end, which kills the whole scan; a copy cannot fault. Mapping
# is kept for large files, where it saves holding the whole file in memory.
MAP_SOURCE_MIN_BYTES = 16 * 1024 * 1024


@contextmanager
def mapped_or_read(source_file: BinaryIO) -> Iterator[bytes | mmap.mmap]:
    """Expose an open file's bytes: copied when small, mapped when large."""
    size = os.fstat(source_file.fileno()).st_size
    if size < MAP_SOURCE_MIN_BYTES:
        yield source_file.read(size)
        return
    with mmap.mmap(source_file.fileno(), 0, access=mmap.ACCESS_READ) as source:
        yield source


def reset_unreadable() -> None:
    """Forget everything recorded so far (start of a scan)."""
    with _lock:
        _records.clear()


def record_unreadable(path: Path | str, reason: str) -> None:
    with _lock:
        _records.setdefault(str(path), reason)


def _relative_to_root(raw: str, roots: list[str]) -> str:
    """raw as a repo-relative POSIX path. Comparison goes through
    os.path.normcase: on Windows that folds case and separators, so a drive
    letter or directory in a different case still matches; on POSIX it is the
    identity, so matching is exact (case-sensitive) there. A path equal to the
    root, with or without a trailing separator, is "."; a path outside every
    root is returned with forward slashes, otherwise unchanged."""
    seps = "/" + os.sep
    trimmed = raw.rstrip(seps)
    is_root_slash = not trimmed and bool(raw)
    folded = os.path.normcase(trimmed or raw)
    for root in roots:
        folded_root = os.path.normcase(root).rstrip(seps)
        if not folded_root:
            if is_root_slash:
                return "."
            if raw[:1] in {"/", os.sep}:
                return raw.lstrip(seps).replace(os.sep, "/")
            continue
        if folded == folded_root:
            return "."
        for sep in {"/", os.sep}:
            prefix = folded_root + sep
            if folded.startswith(prefix):
                for idx, ch in enumerate(raw):
                    if ch in {"/", os.sep} and os.path.normcase(raw[:idx]) == folded_root:
                        return raw[idx + 1:].replace(os.sep, "/")
                return raw[len(prefix):].replace(os.sep, "/")
    return raw.replace(os.sep, "/")


def collect_unreadable(repo_path: Path) -> list[dict]:
    """Recorded skips as repo-relative {"path", "reason"} entries, sorted by path."""
    roots = [str(repo_path)]
    resolved = str(Path(repo_path).resolve())
    if resolved not in roots:
        roots.append(resolved)
    with _lock:
        items = list(_records.items())
    entries = [{"path": _relative_to_root(raw, roots), "reason": reason} for raw, reason in items]
    entries.sort(key=lambda entry: entry["path"])
    return entries


def read_bytes_or_none(path: Path, *, max_bytes: int | None = None) -> bytes | None:
    """File bytes, or None (and a recorded skip) when unreadable or oversized.

    ``max_bytes`` bounds the read itself, including files that grow after
    discovery. One extra byte is enough to detect and record an oversized
    input without allocating the rest of it.
    """
    try:
        if max_bytes is None:
            return path.read_bytes()
        if max_bytes < 0:
            raise ValueError("max_bytes must be non-negative")
        with path.open("rb") as source_file:
            raw = source_file.read(max_bytes + 1)
        if len(raw) > max_bytes:
            record_unreadable(path, f"file exceeds {max_bytes}-byte read limit")
            return None
        return raw
    except OSError as exc:
        record_unreadable(path, f"could not read file: {exc.strerror or exc.__class__.__name__}")
        return None


def read_text_or_none(
    path: Path,
    encoding: str = "utf-8",
    errors: str = "ignore",
    *,
    max_bytes: int | None = None,
) -> str | None:
    """File text, or None (and a recorded skip) when it cannot be read.

    With the default errors="ignore" undecodable bytes are dropped silently and
    never raise; pass errors="strict" to have an undecodable file skipped and
    recorded as "could not decode file" instead. ``max_bytes`` bounds the read
    itself, including files that grow after discovery, and records oversized
    inputs as skipped."""
    try:
        if max_bytes is None:
            return path.read_text(encoding=encoding, errors=errors)
        if max_bytes < 0:
            raise ValueError("max_bytes must be non-negative")
        with path.open("rb") as source_file:
            raw = source_file.read(max_bytes + 1)
        if len(raw) > max_bytes:
            record_unreadable(path, f"file exceeds {max_bytes}-byte read limit")
            return None
        # Path.read_text opens in text mode, which turns \r\n and a lone \r into \n; decoding the bytes
        # ourselves must do the same, or CRLF files (every checkout on Windows with autocrlf) keep a
        # trailing \r on each line and line-based callers report it in source and search results.
        return raw.decode(encoding, errors=errors).replace("\r\n", "\n").replace("\r", "\n")
    except OSError as exc:
        record_unreadable(path, f"could not read file: {exc.strerror or exc.__class__.__name__}")
        return None
    except UnicodeDecodeError:
        record_unreadable(path, "could not decode file")
        return None


def read_text_lenient(
    path: Path,
    encoding: str = "utf-8",
    errors: str = "ignore",
    *,
    max_bytes: int | None = None,
) -> str:
    """Like read_text_or_none but returns "" for an unreadable file, for
    manifest/config parsers that already treat empty text as "nothing declared".
    Pass ``max_bytes`` to enforce a byte budget during the read."""
    text = read_text_or_none(path, encoding=encoding, errors=errors, max_bytes=max_bytes)
    return "" if text is None else text


_BYTE_ORDER_MARKS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)


def dict_or_empty(value: object) -> dict:
    """value if it is a dict, else {}. A manifest can parse and still hold anything where a section should be
    (`"dependencies": "models"`); such a section declares nothing."""
    return value if isinstance(value, dict) else {}


def list_or_empty(value: object) -> list:
    """value if it is a list, else []. See dict_or_empty."""
    return value if isinstance(value, list) else []


def decode_requirements(data: bytes) -> str:
    """Text of a pip requirements file: decoded as its byte order mark says, else UTF-8.

    pip reads these files the same way. It matters on Windows, where `pip freeze > requirements.txt`
    in PowerShell 5.1 writes UTF-16: read as UTF-8, "flask==2.0.0" becomes a package called "f".
    It takes the bytes, not the path, so the mark and the text come from one read. Line endings become "\\n",
    as read_text makes them, so a pattern that looks at line starts also sees lines that end in a lone "\\r"."""
    encoding = next((encoding for mark, encoding in _BYTE_ORDER_MARKS if data.startswith(mark)), "utf-8")
    return data.decode(encoding, errors="ignore").replace("\r\n", "\n").replace("\r", "\n")
