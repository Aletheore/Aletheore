import zlib
from pathlib import PurePosixPath

MAX_ENTRY_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024


def unpack(archive, destination):
    total = 0
    for entry in archive.infolist():
        member = PurePosixPath(entry.filename.replace("\\", "/"))
        if member.is_absolute() or ".." in member.parts:
            raise ValueError("unsafe archive path")
        if entry.file_size > MAX_ENTRY_BYTES:
            raise ValueError("entry too large")
        total += entry.file_size
        if total > MAX_TOTAL_BYTES:
            raise ValueError("archive too large")
        with archive.open(entry) as source, open(destination.joinpath(*member.parts), "wb") as target:  # ok: unbounded-archive-extraction
            remaining = MAX_ENTRY_BYTES
            while remaining:
                chunk = source.read(min(64 * 1024, remaining))
                if not chunk:
                    break
                target.write(chunk)
                remaining -= len(chunk)


def decompress_bounded(compressed):
    decompressor = zlib.decompressobj()
    return decompressor.decompress(compressed, max_length=MAX_ENTRY_BYTES)  # ok: unbounded-archive-extraction
