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


def _skip(source: bytes) -> str:
    """Why a file is not worth reading, or ""."""
    if len(source) > MAX_FILE_BYTES:
        return "too_large"
    lines = source.count(b"\n") + 1
    return "minified" if len(source) / lines > MAX_LINE_BYTES / 4 and len(source) > 20_000 else ""


def skipped_file(rel: str, reason: str) -> FileFacts:
    """A file nothing was read from. It is kept, so that no facts is never taken for nothing there."""
    spec = spec_for(rel)
    return FileFacts(rel, spec.name if spec is not None else "", (), skipped=reason)


def read_sources(repo: Path) -> tuple[dict[str, bytes], dict[str, str]]:
    """(the source of each file to extract, the reason for each one left out), by repo-relative path."""
    from aletheore.call_edges.model import source_files

    spec_for("x.py")  # registers the language modules before the registry is read
    sources: dict[str, bytes] = {}
    skipped: dict[str, str] = {}
    for path in source_files(repo, set(_REGISTRY)):
        rel = path.relative_to(repo).as_posix()
        try:
            data = path.read_bytes()
        except OSError:
            skipped[rel] = "unreadable"
            continue
        reason = _skip(data)
        if reason:
            skipped[rel] = reason
        else:
            sources[rel] = data
    return sources, skipped


def extract_repo(repo: Path, only: set[str] | None = None) -> list[FileFacts]:
    """Facts for each source file, in path order. `only` limits the walk to those repo-relative paths (the grammar and macro
    choices for C and C++ still look at the whole repository). Credential values are redacted, as in a scan."""
    from . import cpp_prep

    sources, skipped = read_sources(repo)
    specs, ctx, _ = cpp_prep.plan(sources)
    out: list[FileFacts] = []
    for rel, source in sources.items():
        spec = specs.get(rel)
        if spec is None or (only is not None and rel not in only):
            continue
        try:
            src, root = cpp_prep.parse(rel, source, spec, ctx if rel.lower().endswith(cpp_prep.C_FAMILY) else None)
            out.append(redact_facts(replace(extract_file(rel, src, spec, root), types=tuple(extract_types(rel, src, spec, root)))))
        except Exception:  # noqa: BLE001 - a file the grammar chokes on must not stop the scan
            skipped[rel] = "failed"
    out += [skipped_file(rel, reason) for rel, reason in skipped.items() if only is None or rel in only]
    return sorted(out, key=lambda f: f.file)
