"""Extract facts for every source file in a repository. One failing file or language never blocks the others."""
from __future__ import annotations

from pathlib import Path

from dataclasses import replace

from .datamodel import extract_types
from .engine import extract_file
from .model import FileFacts
from .redact import redact_facts
from .spec import _REGISTRY, spec_for

MAX_FILE_BYTES = 1_000_000          # larger files are almost always generated or vendored
MAX_LINE_BYTES = 2_000              # a file whose average line is this long is minified


def _skip(source: bytes) -> bool:
    if len(source) > MAX_FILE_BYTES:
        return True
    lines = source.count(b"\n") + 1
    return len(source) / lines > MAX_LINE_BYTES / 4 and len(source) > 20_000


def extract_repo(repo: Path, only: set[str] | None = None) -> list[FileFacts]:
    """Facts for each source file, in path order. `only` limits the walk to those repo-relative paths (the grammar and macro
    choices for C and C++ still look at the whole repository). Credential values are redacted, as in a scan."""
    from aletheore.call_edges.model import source_files

    from . import cpp_prep

    spec_for("x.py")  # registers the language modules before the registry is read
    sources: dict[str, bytes] = {}
    for path in source_files(repo, set(_REGISTRY)):
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if not _skip(data):
            sources[path.relative_to(repo).as_posix()] = data
    specs, ctx, _ = cpp_prep.plan(sources)
    out: list[FileFacts] = []
    for rel, source in sources.items():
        spec = specs.get(rel)
        if spec is None or (only is not None and rel not in only):
            continue
        try:
            src, root = cpp_prep.parse(rel, source, spec, ctx if rel.lower().endswith(cpp_prep.C_FAMILY) else None)
            out.append(redact_facts(replace(extract_file(rel, src, spec, root), types=tuple(extract_types(rel, src, spec, root)))))
        except Exception:  # noqa: BLE001 - a file the grammar chokes on must not stop the scan  # nosec B112
            continue
    return out
