"""The facts pass of a scan: extract (skipping files whose content did not change), resolve callees, fold constants, store.

Never raises into the scan: the facts are an extra, like the code-graph index itself."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, replace
from pathlib import Path

from . import constants, resolve, store
from .build import MAX_FILE_BYTES, _skip
from .datamodel import extract_types
from .engine import extract_file, parse
from .model import FileFacts
from .spec import _REGISTRY, spec_for


@dataclass
class ScanStats:
    parsed: int = 0
    reused: int = 0
    failed: int = 0
    functions: int = 0
    failed_languages: tuple[str, ...] = ()


def refresh(repo: Path, graph) -> ScanStats | None:
    """Rebuild the stored facts for `repo` using the scan's call graph. None when disabled or on any failure."""
    if os.environ.get("ALETHEORE_NO_FUNCTION_FACTS") or os.environ.get("ALETHEORE_NO_CODE_GRAPH"):
        return None
    try:
        return _refresh(repo, graph)
    except Exception:  # noqa: BLE001 - facts must never fail a scan
        return None


def _refresh(repo: Path, graph) -> ScanStats:
    from aletheore.call_edges.model import source_files

    spec_for("x.py")
    previous = {f.file: f for f in store.load(repo)}
    old_sha = store.fingerprints(repo)
    stats = ScanStats()
    failed_langs: set[str] = set()
    files: list[FileFacts] = []
    shas: dict[str, str] = {}
    for path in source_files(repo, set(_REGISTRY)):
        rel = path.relative_to(repo).as_posix()
        spec = spec_for(rel)
        if spec is None:
            continue
        try:
            source = path.read_bytes()
        except OSError:
            continue
        if len(source) > MAX_FILE_BYTES or _skip(source):
            continue
        sha = hashlib.sha256(source).hexdigest()
        shas[rel] = sha
        if old_sha.get(rel) == sha and rel in previous:
            files.append(previous[rel])
            stats.reused += 1
            continue
        try:
            root = parse(rel, source, spec)
            facts = extract_file(rel, source, spec, root)
            files.append(replace(facts, types=tuple(extract_types(rel, source, spec, root))))
            stats.parsed += 1
        except Exception:  # noqa: BLE001 - one file or language failing must not block the rest
            stats.failed += 1
            failed_langs.add(spec.name)
    files = resolve.attach_callees(files, graph)
    table = constants.build_constant_table(repo, files)
    files = constants.attach_constant_cards(constants.apply_to_facts(files, table), table)
    store.save(repo, files, shas)
    stats.functions = sum(len(f.functions) for f in files)
    stats.failed_languages = tuple(sorted(failed_langs))
    return stats
