"""Resource-bounded reads for source files in repository-controlled trees."""

from pathlib import Path

MAX_SOURCE_FILE_BYTES = 64 * 1024 * 1024


class FileTooLargeError(OSError):
    """A repository-controlled file exceeded its per-file read budget."""


def read_source_bytes(path: Path, limit: int | None = None) -> bytes:
    """Read at most ``limit + 1`` bytes, catching growth after discovery/stat."""
    if limit is None:
        limit = MAX_SOURCE_FILE_BYTES
    if limit < 0:
        raise ValueError("source read limit must be non-negative")
    with path.open("rb") as source_file:
        data = source_file.read(limit + 1)
    if len(data) > limit:
        raise FileTooLargeError(f"file exceeds {limit}-byte read limit")
    return data
