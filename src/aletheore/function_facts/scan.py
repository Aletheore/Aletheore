"""The facts pass of a scan: extract (skipping files whose content did not change), resolve callees, fold constants, store.

Never raises into the scan: the facts are an extra, like the code-graph index itself."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, replace
from pathlib import Path

from . import assertions, constants, cpp_prep, resolve, store
from .build import MAX_FILE_BYTES, _skip
from .datamodel import extract_types
from .engine import EXTRACTOR_VERSION, extract_file
from .model import FileFacts
from .redact import redact_facts
from .spec import _REGISTRY, spec_for, spec_named


@dataclass
class ScanStats:
    parsed: int = 0
    reused: int = 0
    failed: int = 0
    functions: int = 0
    failed_languages: tuple[str, ...] = ()


PARALLEL_MIN_FILES = 40          # below this a process pool costs more than it saves
MAX_WORKERS = 8


def _workers() -> int:
    """ALETHEORE_FACTS_WORKERS: unset or 0 or 1 = one process; "auto" = up to 8; a number = that many. The `aletheore scan`
    command sets "auto". Library callers stay in one process, because a spawn-based pool re-imports the caller's `__main__`,
    which is only safe when that script guards its entry point."""
    raw = os.environ.get("ALETHEORE_FACTS_WORKERS", "").strip().lower()
    if raw == "auto":
        return min(MAX_WORKERS, os.cpu_count() or 1)
    return max(1, min(int(raw), 32)) if raw.isdigit() else 1


def _extract_one(job: tuple) -> tuple[str, FileFacts | None, str]:
    rel, source, spec_name, ctx = job
    spec = spec_named(spec_name)
    try:
        src, root = cpp_prep.parse(rel, source, spec, ctx)
        facts = extract_file(rel, src, spec, root)
        return rel, redact_facts(replace(facts, types=tuple(extract_types(rel, src, spec, root)))), spec.name
    except Exception:  # noqa: BLE001 - one file or language failing must not block the rest
        return rel, None, spec_name


def _extract_all(pending: list[tuple]) -> dict[str, tuple[FileFacts | None, str]]:
    """Facts for each changed file. Large batches run in a process pool; any trouble starting it falls back to one process."""
    workers = _workers()
    if workers > 1 and len(pending) >= PARALLEL_MIN_FILES:
        try:
            from concurrent.futures import ProcessPoolExecutor

            with ProcessPoolExecutor(max_workers=workers) as pool:
                return {rel: (facts, lang) for rel, facts, lang in pool.map(_extract_one, pending, chunksize=16)}
        except Exception:  # noqa: BLE001 - a daemonized worker, a broken pool or a missing fork: do it here instead  # nosec B110
            pass
    return {rel: (facts, lang) for rel, facts, lang in map(_extract_one, pending)}


def refresh(repo: Path, graph) -> ScanStats | None:
    """Rebuild the stored facts for `repo` using the scan's call graph. None when disabled or on any failure."""
    if os.environ.get("ALETHEORE_NO_FUNCTION_FACTS") or os.environ.get("ALETHEORE_NO_CODE_GRAPH"):
        # Facts from an earlier scan would describe code that may have changed since; with the pass off, drop them.
        store.clear(repo)
        return None
    try:
        return _refresh(repo, graph)
    except Exception:  # noqa: BLE001 - facts must never fail a scan
        # The same for a failed rebuild: stale facts read as current ones in `facts`, explain and ask packs.
        store.clear(repo)
        return None


def _refresh(repo: Path, graph) -> ScanStats:
    from aletheore.call_edges.model import source_files

    spec_for("x.py")
    previous = {f.file: f for f in store.load(repo)}
    old_sha = store.fingerprints(repo)
    stats = ScanStats()
    failed_langs: set[str] = set()
    shas: dict[str, str] = {}
    sources: dict[str, bytes] = {}
    for path in source_files(repo, set(_REGISTRY)):
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if len(data) <= MAX_FILE_BYTES and not _skip(data):
            sources[path.relative_to(repo).as_posix()] = data
    specs, ctx, ctx_digest = cpp_prep.plan(sources)
    order: list[str] = []
    reused: dict[str, FileFacts] = {}
    pending: list[tuple] = []
    for rel, source in sources.items():
        spec = specs.get(rel)
        if spec is None:
            continue
        in_family = rel.lower().endswith(cpp_prep.C_FAMILY)
        # the stored facts of a C or C++ file also depend on the grammar chosen for it and on the macros defined elsewhere
        sha = hashlib.sha256(EXTRACTOR_VERSION.encode() + b"\0" + source + (spec.name.encode() + ctx_digest.encode() if in_family else b"")).hexdigest()
        shas[rel] = sha
        order.append(rel)
        if old_sha.get(rel) == sha and rel in previous:
            reused[rel] = previous[rel]
            stats.reused += 1
        else:
            pending.append((rel, source, spec.name, ctx if in_family else None))
    results = _extract_all(pending)
    files: list[FileFacts] = []
    for rel in order:
        if rel in reused:
            files.append(reused[rel])
            continue
        facts, failed_lang = results[rel]
        if facts is None:
            stats.failed += 1
            failed_langs.add(failed_lang)
        else:
            files.append(facts)
            stats.parsed += 1
    files = assertions.attach_tests(resolve.attach_callees(files, graph), sources)
    # Extraction redacted each file's own facts and the constant table redacts its values; test routes are read here.
    files = [replace(f, tests=redact_facts(f.tests)) for f in files]
    table = constants.build_constant_table(repo, files, sources)
    files = constants.attach_constant_cards(constants.apply_to_facts(files, table), table)
    store.save(repo, files, shas)
    stats.functions = sum(len(f.functions) for f in files)
    stats.failed_languages = tuple(sorted(failed_langs))
    return stats
