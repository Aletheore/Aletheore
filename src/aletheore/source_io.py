"""Shared reads for source files in repository-controlled trees."""

from pathlib import Path

# Source files are scanned regardless of size. Callers can still pass an
# explicit limit when an individual non-source format has its own contract.
MAX_SOURCE_FILE_BYTES: int | None = None


class FileTooLargeError(OSError):
    """A repository-controlled file exceeded its per-file read budget."""


def read_source_bytes(path: Path, limit: int | None = None) -> bytes:
    """Read the complete file unless a caller explicitly supplies a limit."""
    if limit is None:
        limit = MAX_SOURCE_FILE_BYTES
    if limit is None:
        with path.open("rb") as source_file:
            return source_file.read()
    if limit < 0:
        raise ValueError("source read limit must be non-negative")
    with path.open("rb") as source_file:
        data = source_file.read(limit + 1)
    if len(data) > limit:
        raise FileTooLargeError(f"file exceeds {limit}-byte read limit")
    return data
