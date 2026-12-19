"""Extract facts for every source file in a repository. One failing file or language never blocks the others."""
from __future__ import annotations

from pathlib import Path

from dataclasses import replace

from .datamodel import extract_types
from .engine import extract_file, parse
from .model import FileFacts
from .spec import _REGISTRY, spec_for

MAX_FILE_BYTES = 1_000_000          # larger files are almost always generated or vendored
MAX_LINE_BYTES = 2_000              # a file whose average line is this long is minified


def _skip(source: bytes) -> bool:
    if len(source) > MAX_FILE_BYTES:
        return True
    lines = source.count(b"\n") + 1
    return len(source) / lines > MAX_LINE_BYTES / 4 and len(source) > 20_000


def extract_repo(repo: Path, only: set[str] | None = None) -> list[FileFacts]:
    """Facts for each source file, in path order. `only` limits the walk to those repo-relative paths."""
    from aletheore.call_edges.model import source_files

    _spec_for = spec_for  # ensures the language modules are registered before reading the registry
    _spec_for("x.py")
    out: list[FileFacts] = []
    for path in source_files(repo, set(_REGISTRY)):
        rel = path.relative_to(repo).as_posix()
        if only is not None and rel not in only:
            continue
        spec = spec_for(rel)
        if spec is None:
            continue
        try:
            source = path.read_bytes()
            if _skip(source):
                continue
            root = parse(rel, source, spec)
            out.append(replace(extract_file(rel, source, spec, root), types=tuple(extract_types(rel, source, spec, root))))
        except Exception:  # noqa: BLE001 - a file the grammar chokes on must not stop the scan
            continue
    return out
