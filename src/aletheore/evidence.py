import errno
import functools
import hashlib
import json
import os
import tempfile
import threading
import time
import warnings
from collections.abc import Callable
from contextvars import copy_context
from datetime import datetime, timezone
from pathlib import Path

from aletheore import __version__, tree_walk
from aletheore.air_schema import validate_evidence
from aletheore.scan_state import scan_state
from aletheore.architecture import (
    analyze_architecture as analyze_architecture_sections,
    architecture_fingerprint,
    architecture_inputs,
    load_architecture_config,
)
from aletheore.dead_code import find_dead_code
from aletheore.dependency_inventory import check_dependency_inventory
from aletheore.endpoints import map_api_endpoints
from aletheore.error_handling import map_error_handling
from aletheore.evidence_resolution import find_symbol_at_location
from aletheore.git_intel.analyzer import (
    finish_git_analysis,
    high_risk_from_snapshot,
    live_risk_from_snapshot,
    hotspots_from_snapshot,
    prepare_git_analysis,
    recently_updated_from_snapshot,
)
from aletheore.licenses import check_dependency_licenses
from aletheore.model_associations import rails_model_association_edges
from aletheore.manifests import clear_manifest_cache
from aletheore.config_suppression import describe_suppressions
from aletheore.repo_config import config_scip_paths, load_repo_config, load_repo_config_warnings
from aletheore.safe_io import collect_unreadable, reset_unreadable
from aletheore.schema_map import extract_schema, skipped_schema
from aletheore.scanner.detect import (
    _nested_git_roots,
    detect_ai_usage,
    detect_build_tools,
    detect_database,
    detect_environment_variables,
    detect_frameworks,
    detect_infrastructure,
    detect_languages,
    detect_monorepo,
    detect_policy_docs,
    git_visible_paths,
)
from aletheore.scanner.graph import _parallel_parse_disabled, build_module_graph
from aletheore.secrets import (
    DEFAULT_SECRETS_HISTORY_TIMEOUT_SECONDS,
    find_secrets,
    find_secrets_in_history,
    load_secrets_baseline,
)
from aletheore.static_analysis import (
    annotate_route_reachable_findings,
    check_static_analysis as run_static_analysis,
    downrank_findings_in_unreachable_modules,
    refresh_finding_summary,
)
from aletheore.static_analysis.openapi_contract_scanner import check_openapi_contracts
from aletheore.static_analysis.idor_scanner import check_idor_hints
from aletheore.static_analysis.upload_scanner import check_upload_handling
from aletheore.static_analysis.webhook_signature_scanner import (
    check_route_auth_siblings,
    check_webhook_signatures,
)
from aletheore.toon_encoding import ToonEncodingError, to_toon
from aletheore.vulnerabilities import check_vulnerabilities as check_dependency_vulnerabilities
from aletheore.network_audit import with_network_audit

EVIDENCE_VERSION = "0.32.0"

# Earlier (major, minor) versions this build still reads, keyed by its own (major, minor).
# A minor goes here only when the bump added optional keys and nothing else: 0.10.0 added the optional
# repository.call_graph, 0.11.0 added the optional scan_state (the commit scanned and whether the tree was dirty), and 0.9.0 declared
# cli_version, config_warnings, repository.unreadable_files, the extra monorepo and
# dependency-check fields and git.reason, all optional, and every reader treats a missing
# one as "not recorded". Version 0.12 adds optional coverage evidence.
# Anything that removes or retypes a key must not be listed.
_READABLE_EARLIER_MINORS: dict[tuple[int, int], frozenset[tuple[int, int]]] = {
    (0, 9): frozenset({(0, 8)}),
    (0, 10): frozenset({(0, 9), (0, 8)}),
    (0, 11): frozenset({(0, 10), (0, 9), (0, 8)}),
    (0, 12): frozenset({(0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 13): frozenset({(0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 14): frozenset({(0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 15): frozenset({(0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 16): frozenset({(0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 17): frozenset({(0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 18): frozenset({(0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 19): frozenset({(0, 18), (0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 20): frozenset({(0, 19), (0, 18), (0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 21): frozenset({(0, 20), (0, 19), (0, 18), (0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 22): frozenset({(0, 21), (0, 20), (0, 19), (0, 18), (0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 23): frozenset({(0, 22), (0, 21), (0, 20), (0, 19), (0, 18), (0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 24): frozenset({(0, 23), (0, 22), (0, 21), (0, 20), (0, 19), (0, 18), (0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 25): frozenset({(0, 24), (0, 23), (0, 22), (0, 21), (0, 20), (0, 19), (0, 18), (0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 26): frozenset({(0, 25), (0, 24), (0, 23), (0, 22), (0, 21), (0, 20), (0, 19), (0, 18), (0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 27): frozenset({(0, 26), (0, 25), (0, 24), (0, 23), (0, 22), (0, 21), (0, 20), (0, 19), (0, 18), (0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 28): frozenset({(0, 27), (0, 26), (0, 25), (0, 24), (0, 23), (0, 22), (0, 21), (0, 20), (0, 19), (0, 18), (0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 29): frozenset({(0, 28), (0, 27), (0, 26), (0, 25), (0, 24), (0, 23), (0, 22), (0, 21), (0, 20), (0, 19), (0, 18), (0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 30): frozenset({(0, 29), (0, 28), (0, 27), (0, 26), (0, 25), (0, 24), (0, 23), (0, 22), (0, 21), (0, 20), (0, 19), (0, 18), (0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 31): frozenset({(0, 30), (0, 29), (0, 28), (0, 27), (0, 26), (0, 25), (0, 24), (0, 23), (0, 22), (0, 21), (0, 20), (0, 19), (0, 18), (0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
    (0, 32): frozenset({(0, 31), (0, 30), (0, 29), (0, 28), (0, 27), (0, 26), (0, 25), (0, 24), (0, 23), (0, 22), (0, 21), (0, 20), (0, 19), (0, 18), (0, 17), (0, 16), (0, 15), (0, 14), (0, 13), (0, 12), (0, 11), (0, 10), (0, 9), (0, 8)}),
}


def _version_compatibility_key(version: str) -> tuple[int, int] | None:
    """(major, minor) of a version string, or None if it can't be parsed.

    Pre-1.0 (major == 0), semver's own convention treats a MINOR bump as
    the potential breaking change, not just MAJOR - 0.1.0 and 0.1.7 are
    the same schema, 0.1.0 and 0.2.0 are not assumed to be. Once this
    project ships EVIDENCE_VERSION >= 1.0.0, this should move to
    comparing MAJOR alone; not needed yet since nothing written has ever
    been >= 1.0.
    """
    parts = version.split(".")
    if len(parts) < 2:
        return None
    try:
        return (int(parts[0]), int(parts[1]))
    except ValueError:
        return None


def is_evidence_version_compatible(version: object) -> bool:
    """Whether an air.json's recorded aletheore_version matches this
    build's schema closely enough to read safely.

    EVIDENCE_VERSION is written into every scan (see scan_repository below)
    but, until this check, nothing ever read it back - a schema change
    between the version that wrote an air.json and the version reading it
    could silently misread or KeyError deep in a consumer instead of
    failing with a clear "re-scan" message at the one place that already
    knows both versions.
    """
    if not isinstance(version, str):
        return False
    current = _version_compatibility_key(EVIDENCE_VERSION)
    given = _version_compatibility_key(version)
    if current is None or given is None:
        return False
    return current == given or given in _READABLE_EARLIER_MINORS.get(current, frozenset())


class IncompatibleEvidenceVersionError(Exception):
    pass


class MalformedEvidenceError(Exception):
    pass


class EvidenceWriteError(OSError):
    """Evidence could not be written to <repo>/.aletheore (read-only folder,
    permission denied, disk full). An OSError subclass, so a caller that
    already catches OSError keeps working; str() is a complete message."""

    def __init__(self, message: str, errno: int | None = None):
        super().__init__(errno, message)
        self.message = message

    def __str__(self) -> str:
        return self.message


def _evidence_write_error(aletheore_dir: Path, exc: OSError) -> EvidenceWriteError:
    reason = (exc.strerror or exc.__class__.__name__).lower()
    return EvidenceWriteError(
        f"cannot write evidence to {aletheore_dir}: {reason}"
        + (" - make the folder writable, or scan a copy of it" if isinstance(exc, PermissionError) else ""),
        exc.errno,
    )


def check_evidence_writable(repo_path: Path) -> None:
    """Raises EvidenceWriteError when <repo>/.aletheore cannot be created or written
    to. Called before a scan starts so a read-only folder fails in a second, not
    after the whole scan has run; the message is the one write_evidence gives.

    Creates `.aletheore/` if it is missing (a scan needs it anyway), so a run that
    stops early can leave that empty folder behind. An existing air.json that this
    user cannot overwrite is reported too."""
    aletheore_dir = Path(repo_path) / ".aletheore"
    try:
        aletheore_dir.mkdir(parents=True, exist_ok=True)
        existing = aletheore_dir / "air.json"
        if existing.exists() and not os.access(existing, os.W_OK):
            raise PermissionError(errno.EACCES, "Permission denied", str(existing))
        handle, probe_name = tempfile.mkstemp(prefix=".write-check-", dir=aletheore_dir)
        os.close(handle)
        os.unlink(probe_name)
    except OSError as exc:
        raise _evidence_write_error(aletheore_dir, exc) from exc


def load_evidence_file(evidence_path: Path) -> dict:
    """Reads and validates a raw air.json or snapshot file, refusing evidence
    written by an incompatible schema version or with the wrong shape.

    Every direct reader of an evidence file (CLI query/index/diff/healthcheck,
    the MCP server) should route through this or load_evidence rather than a
    bare json.loads - see is_evidence_version_compatible for why.

    Two distinct failures are possible and they need different messages. A
    version mismatch means "this file is fine, your build is different" and
    re-scanning fixes it. A schema violation on a *compatible* version means
    the file is truncated, hand-edited, or not AIR at all - re-scanning may
    not help, and the caller needs to know which key is wrong rather than
    discovering it as a KeyError three modules away.
    """
    evidence = json.loads(read_text_with_retry(evidence_path))
    written_version = evidence.get("aletheore_version") if isinstance(evidence, dict) else None
    if not is_evidence_version_compatible(written_version):
        raise IncompatibleEvidenceVersionError(
            f"{evidence_path} was written with evidence schema {written_version!r}, which "
            f"isn't compatible with this build's evidence schema ({EVIDENCE_VERSION}) - "
            "re-run 'aletheore scan' to refresh it"
        )
    problems = validate_evidence(evidence)
    if problems:
        detail = "; ".join(problems[:5])
        if len(problems) > 5:
            detail += f" (and {len(problems) - 5} more)"
        raise MalformedEvidenceError(
            f"{evidence_path} claims a compatible evidence schema version but does not match the "
            f"AIR schema: {detail} - re-run 'aletheore scan' to regenerate it"
        )
    return evidence


def load_evidence(repo_path: Path) -> dict:
    """The repo's own .aletheore/air.json, validated for schema compatibility.

    Raises FileNotFoundError if no evidence has been written yet.
    """
    evidence_path = repo_path / ".aletheore" / "air.json"
    if not evidence_path.exists():
        raise FileNotFoundError(
            f"no evidence found at {evidence_path} - run 'aletheore scan {repo_path}' first"
        )
    return load_evidence_file(evidence_path)

# Unset by default - a developer scanning their own repo locally wants full
# history, and isn't running inside a memory-constrained container. The
# hosted scan-worker sets this (see scan_worker/jobs.py's
# GRAPH_COLD_SYNC_DEPTH_CAP) before invoking `aletheore scan` as a
# subprocess, so a customer's very first scan of an oversized repo (e.g.
# torvalds/linux scale) can't OOM this call before persistence-layer code
# even runs - reproduced directly in a container at the same 1GB limit as
# that worker.
_GIT_HISTORY_DEPTH_CAP_ENV = "ALETHEORE_GIT_HISTORY_DEPTH_CAP"


# Local scans default to the same caps the hosted scan worker sets
# (scan_worker/jobs.py), so a very large repo's first local scan stops at the
# latest 50k commits for hotspots/ownership and 20k for the secrets-history
# sweep instead of walking all of it (the Linux kernel has ~1.46M commits).
# The output flags history_depth_limited when a cap applies. Set either env
# var to 0 or "none" for full history.
DEFAULT_GIT_HISTORY_DEPTH_CAP = 50_000
DEFAULT_SECRETS_HISTORY_DEPTH_CAP = 20_000


def _depth_cap_from_env(name: str, default: int) -> int | None:
    raw = os.environ.get(name)
    if not raw:
        return default
    if raw.strip().lower() in ("0", "none", "off", "unlimited"):
        return None
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else None


def _git_history_depth_cap() -> int | None:
    return _depth_cap_from_env(_GIT_HISTORY_DEPTH_CAP_ENV, DEFAULT_GIT_HISTORY_DEPTH_CAP)


# Separate env var from the git-graph cap above: `git log -p` (full unified
# diffs) is far more expensive per commit than the graph engine's
# `--name-only` walk - confirmed by direct measurement, ~2s/1.4MB per 1000
# commits, meaning a repo at torvalds/linux's scale would take git itself
# ~50 minutes and stream over 2GB of diff text regardless of memory
# bounding. A hosted PR scan can't spend that long on every run, so this
# gets its own, independently tunable cap rather than reusing the graph
# engine's value.
_SECRETS_HISTORY_DEPTH_CAP_ENV = "ALETHEORE_SECRETS_HISTORY_DEPTH_CAP"

# Independent of the depth cap above: this is a wall-clock safety valve for
# when git itself stalls mid-read (e.g. blob reads blocking on a slow or
# network-backed filesystem) rather than a way to bound expected cost -
# reproduced directly (see secrets.py's find_secrets_in_history) as a scan
# that hung for 7+ minutes at ~0% CPU with no user-visible feedback. Always
# on, even for an uncapped local scan, since "no timeout at all" turns a
# slow environment into an indefinite hang rather than a slow-but-bounded
# wait.
_SECRETS_HISTORY_TIMEOUT_SECONDS_ENV = "ALETHEORE_SECRETS_HISTORY_TIMEOUT_SECONDS"


def _secrets_history_timeout_seconds() -> float:
    raw = os.environ.get(_SECRETS_HISTORY_TIMEOUT_SECONDS_ENV)
    if not raw:
        return DEFAULT_SECRETS_HISTORY_TIMEOUT_SECONDS
    try:
        return float(raw)
    except ValueError:
        return DEFAULT_SECRETS_HISTORY_TIMEOUT_SECONDS

# Unset by default - true incremental scanning needs a persistent, kept-up-
# to-date local checkout to diff against (a fresh clone has no "last time"
# to compare to), which only the hosted scan-worker maintains. Points at a
# JSON file: {"modules": {<path>: <build_module_graph module dict>},
# "endpoints": {<path>: [<endpoint dict>, ...]}} for files the worker has
# determined are unchanged since their data was last computed - see
# scan_worker/jobs.py for how that file gets built and where it points.
_UNCHANGED_SCAN_CACHE_ENV = "ALETHEORE_UNCHANGED_SCAN_CACHE"

# Set unconditionally by every hosted scan-worker subprocess (see
# scan_worker/jobs.py's _run_scan) to opt fully out of the local,
# content-hash-keyed scan cache below. That cache is only safe when the
# person reading it also controls (or trusts) the checkout it lives in -
# a plain local `aletheore scan` on your own working copy. On the hosted
# path, the checkout is someone else's repo: they can commit both a file
# AND a matching .aletheore/scan-cache.json entry whose cached "parse
# result" says whatever they want, since the hash has no secret and the
# scanner never re-parses on a hit. It also provides zero legitimate
# caching benefit there anyway - every hosted scan clones a fresh
# checkout that gets deleted afterward, so nothing written ever survives
# to the next scan except what an attacker deliberately committed.
_DISABLE_LOCAL_SCAN_CACHE_ENV = "ALETHEORE_DISABLE_LOCAL_SCAN_CACHE"


def _load_unchanged_scan_cache() -> tuple[dict[str, dict] | None, dict[str, list[dict]] | None]:
    raw_path = os.environ.get(_UNCHANGED_SCAN_CACHE_ENV)
    if not raw_path:
        return None, None
    try:
        data = json.loads(Path(raw_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, None
    return data.get("modules"), data.get("endpoints")


# The hosted worker's cache above requires the persistent-checkout diffing
# only it maintains - a plain local `aletheore scan` had no incremental
# path at all, always re-parsing every file from scratch even when nothing
# changed since the last run. This is a fully self-contained equivalent:
# written by every scan of a given repo, read by the next one. Keyed by
# each file's own content hash rather than mtime - a git checkout that
# touches mtimes without changing content (switching branches back and
# forth) shouldn't cause a false cache miss.
_LOCAL_SCAN_CACHE_FILENAME = "scan-cache.json"


def _local_scan_cache_path(repo_path: Path) -> Path:
    return repo_path / ".aletheore" / _LOCAL_SCAN_CACHE_FILENAME


_HASH_CHUNK_BYTES = 1024 * 1024


def _hash_file(path: Path) -> str | None:
    # Streamed rather than path.read_bytes() - this runs once per module on
    # every scan (cache-hit check), on the shared scan-worker where an
    # unusually large committed file (a data dump, a vendored bundle) read
    # in full would risk OOMing the container for every installation's scan
    # running alongside it. Chunked hashing keeps memory bounded regardless
    # of file size instead of skipping large files outright, so caching
    # still works for them.
    try:
        hasher = hashlib.blake2b(digest_size=16)
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(_HASH_CHUNK_BYTES), b""):
                hasher.update(chunk)
        return hasher.hexdigest()
    except OSError:
        return None


def _scan_cache_code_version() -> str:
    """__version__ plus a hash of the modules whose logic shapes a cached
    module/endpoint entry (parsing, import resolution, route extraction) and
    the installed tree-sitter grammars. __version__ alone doesn't move in an
    editable install or between commits, so a resolver fix would otherwise
    keep serving the old, wrong edges until .aletheore was deleted."""
    from aletheore import endpoints as _endpoints
    from aletheore.file_cache import code_version
    from aletheore.scanner import graph as _graph

    return code_version(_graph.__file__, _endpoints.__file__, parses=True)


def _load_local_scan_cache(
    repo_path: Path,
    signatures_out: dict[str, str] | None = None,
) -> tuple[dict[str, dict] | None, dict[str, list[dict]] | None]:
    cache_path = _local_scan_cache_path(repo_path)
    if not cache_path.exists():
        return None, None
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, None

    # A content hash alone says nothing about whether the *code* that
    # produced a cached parse result is still today's code - a scanner
    # upgrade that changes parsing/detection logic without touching the
    # scanned file's own bytes would otherwise silently keep serving the
    # old version's (possibly wrong) results forever. Treating any
    # version mismatch (including a pre-this-fix cache with no version key
    # at all) the same as a missing cache file forces a full re-parse,
    # which then overwrites the cache with a correctly-stamped one.
    if cache.get("aletheore_version") != __version__:
        return None, None
    if cache.get("code_version") != _scan_cache_code_version():
        return None, None

    if signatures_out is not None:
        # Fingerprints of the cross-file facts the cached import lists were resolved against; an older cache
        # has none, which makes build_module_graph re-extract once instead of trusting stale edges.
        signatures_out.update(cache.get("resolution_sigs") or {})

    cached_hashes = cache.get("hashes", {})
    cached_modules = cache.get("modules", {})
    cached_endpoints = cache.get("endpoints", {})

    unchanged_modules: dict[str, dict] = {}
    unchanged_endpoints: dict[str, list[dict]] = {}
    for rel_path, cached_hash in cached_hashes.items():
        if _hash_file(repo_path / rel_path) != cached_hash:
            continue
        if rel_path in cached_modules:
            unchanged_modules[rel_path] = cached_modules[rel_path]
        if rel_path in cached_endpoints:
            unchanged_endpoints[rel_path] = cached_endpoints[rel_path]

    return (unchanged_modules or None), (unchanged_endpoints or None)


def _write_local_scan_cache(
    repo_path: Path,
    modules: list[dict],
    api_endpoints: list[dict],
    resolution_sigs: dict[str, str] | None = None,
) -> None:
    hashes: dict[str, str] = {}
    modules_by_path: dict[str, dict] = {}
    for module in modules:
        rel_path = module["path"]
        modules_by_path[rel_path] = module
        file_hash = _hash_file(repo_path / rel_path)
        if file_hash is not None:
            hashes[rel_path] = file_hash

    endpoints_by_path: dict[str, list[dict]] = {}
    for endpoint in api_endpoints:
        file_path = endpoint.get("file")
        if file_path is None:
            continue
        endpoints_by_path.setdefault(file_path, []).append(endpoint)
        if file_path not in hashes:
            file_hash = _hash_file(repo_path / file_path)
            if file_hash is not None:
                hashes[file_path] = file_hash

    cache_path = _local_scan_cache_path(repo_path)
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps(
                {
                    "aletheore_version": __version__,
                    "code_version": _scan_cache_code_version(),
                    "resolution_sigs": resolution_sigs or {},
                    "hashes": hashes,
                    "modules": modules_by_path,
                    "endpoints": endpoints_by_path,
                }
            ),
            encoding="utf-8",
        )
    except (OSError, UnicodeEncodeError):
        # Best-effort: a failure to write the cache (disk full, permissions)
        # must never fail the scan itself - it only costs the next run its
        # incremental speedup, not correctness. modules_by_path carries real
        # module data (docstrings, symbol names) straight out of the
        # scanned repo, same non-ASCII exposure as air.json/air.toon, so
        # this needs the same explicit-encoding pin plus catching
        # UnicodeEncodeError alongside OSError.
        pass


def _secrets_history_depth_cap() -> int | None:
    return _depth_cap_from_env(_SECRETS_HISTORY_DEPTH_CAP_ENV, DEFAULT_SECRETS_HISTORY_DEPTH_CAP)


def _noop_progress(_message: str) -> None:
    pass


def _license_progress_reporter(
    report: Callable[[str], None],
) -> Callable[[int, int, str], None]:
    def on_progress(current: int, total: int, name: str) -> None:
        report(f"Checking dependency licenses: {current}/{total} ({name})")

    return on_progress


def _rails_model_association_edges(repo_path: Path, dependency_graph: dict) -> list[tuple[str, str]]:
    """Supplementary clustering edges for Rails model files - see
    architecture.build_clusters' own docstring for why these are needed.
    Cheap no-op on a non-Ruby repo (no .rb nodes, nothing read) and safe on
    a Ruby repo with no ActiveRecord models (model_associations does its
    own real inheritance check per file, so a false-positive .rb read never
    turns into a wrong edge)."""
    rb_paths = [n for n in dependency_graph["nodes"] if n.endswith(".rb")]
    if not rb_paths:
        return []
    sources: dict[str, bytes] = {}
    for rel_path in rb_paths:
        try:
            sources[rel_path] = (repo_path / rel_path).read_bytes()
        except OSError:
            continue
    return rails_model_association_edges(sources)


class _Overlap:
    """Runs a scan stage on a background thread so it overlaps the module-graph
    parse, then hands its result back at the stage's original place in the
    scan - so evidence content, the order stages report in and where an error
    surfaces are all unchanged. One visible difference: a stage's own
    per-item progress (the licenses check's "n/total" lines) is buffered while
    it runs in the background and replayed in one burst at its place, rather
    than streaming live. The stages put here wait on git, the network or
    external tools, not on the parse. Daemon threads, not a ThreadPoolExecutor,
    so a scan that fails elsewhere exits without waiting for them. Disabled
    (fully sequential) under ALETHEORE_DISABLE_PARALLEL_PARSE, which the
    hosted worker sets for its memory limit."""

    def __init__(self, enabled: bool):
        self.enabled = enabled
        self._jobs: dict[str, tuple[threading.Thread, dict]] = {}

    def start(self, name: str, fn: Callable, *args, **kwargs) -> None:
        if not self.enabled:
            return
        box: dict = {}

        def run() -> None:
            try:
                box["value"] = fn(*args, **kwargs)
            except BaseException as exc:  # noqa: BLE001 - re-raised in result()
                box["error"] = exc

        context = copy_context()
        thread = threading.Thread(
            target=context.run,
            args=(run,),
            name=f"aletheore-scan-{name}",
            daemon=True,
        )
        thread.start()
        self._jobs[name] = (thread, box)

    def started(self, name: str) -> bool:
        return name in self._jobs

    def result(self, name: str):
        thread, box = self._jobs.pop(name)
        thread.join()
        if "error" in box:
            raise box["error"]
        return box["value"]


def _in_scan_scope(function):
    """Run a scan with directory listings shared between its stages (see tree_walk): the tree is listed once, not once
    per stage. The scope ends with the call, so the next scan lists the tree afresh."""

    @functools.wraps(function)
    def scoped(*args, **kwargs):
        with tree_walk.scan_scope():
            return function(*args, **kwargs)

    return scoped


@with_network_audit
@_in_scan_scope
def scan_repository(
    repo_path: Path,
    check_vulnerabilities: bool = True,
    scan_git_history: bool = True,
    check_licenses: bool = True,
    map_endpoints: bool = True,
    map_schema: bool = True,
    check_static_analysis: bool = True,
    run_bearer: bool = False,
    run_joern: bool = False,
    sonarqube_host_url: str | None = None,
    run_language_tools: bool = False,
    # Named to avoid shadowing the build_clusters/compute_hotspots imports
    # this function calls - a same-named bool parameter would silently
    # replace the function reference inside this function's own body.
    # Both default True (unchanged `aletheore scan` behavior); watch.py's
    # rebuild() passes both False alongside the other slow-check skips
    # above. Clustering (greedy_modularity_communities, a global graph
    # algorithm with no meaningful incremental version) measured at 1.9s on
    # a 42-module repo - the dominant cost of an incremental rebuild by
    # far, confirmed by direct per-function profiling, not estimated - and
    # is driven by the import graph, which doesn't move when a function
    # body is edited. Hotspots is git-churn data, same "doesn't change
    # because of this edit" reasoning as the already-skipped git-history
    # scan.
    analyze_architecture: bool = True,
    check_hotspots: bool = True,
    map_call_edges: bool = True,
    # SCIP index files (from --scip); `.aletheore.json` scip.index entries are added to them. Used only when map_call_edges.
    scip_paths: list[Path] | None = None,
    trust_repo_indexes: bool = False,
    # Why a caller-supplied reason rather than a fixed literal: this section
    # is skipped for two unrelated causes - an explicit --no-map-schema, or
    # an installation without the entitlement - and a reader who sees
    # `checked: false` needs to know which. Keeping the string out here
    # leaves evidence.py with no knowledge of plans or authentication,
    # matching every other check it runs.
    map_schema_skip_reason: str = "skipped (--no-map-schema)",
    progress: Callable[[str], None] | None = None,
    # Shield's first scan must not edit the user's .gitignore (it hides .aletheore/ through info/exclude instead).
    edit_gitignore: bool = True,
    run_infrastructure: bool = False,
) -> dict:
    report = progress or _noop_progress
    repo_path = repo_path.resolve()
    repo_config = load_repo_config(repo_path)
    ignored_paths = repo_config["ignored_paths"]
    # A typo in .aletheore.json must not pass silently: each problem is
    # warned on stderr and recorded in the evidence (`config_warnings`); the
    # scan itself carries on with the defaults for whatever was invalid.
    config_warnings = load_repo_config_warnings(repo_path)
    reset_unreadable()
    clear_manifest_cache()

    # _nested_git_roots is @lru_cache'd for the life of the process, not one
    # scan - a long-lived scan_worker reuses the same on-disk checkout_dir
    # across many scans of different commits, and a linked worktree or
    # submodule can appear or disappear between two of them. Clearing here
    # keeps the within-scan caching win (it's still called up to 6 times per
    # scan) without carrying a stale answer into the next scan of this path.
    _nested_git_roots.cache_clear()
    git_visible_paths.cache_clear()

    # Must run before any file-counting walk below (detect_languages is the
    # first one), not after the scan in write_evidence as before - creating
    # or appending to .gitignore here is itself a countable file-system
    # change, and doing it post-scan meant THIS scan's counts (e.g.
    # scanned_files) reflected the repo's pre-mutation state while the NEXT
    # scan of the same, otherwise-untouched repo reflected the post-mutation
    # state - a real repo scanned twice in a row, without a single file of
    # its own changing, reported different numbers (22 -> 23 -> 23,
    # confirmed empirically). Running it first makes every scan - including
    # the very first one - already reflect whatever .gitignore state results,
    # so counts are stable and reproducible from the first call onward.
    if edit_gitignore:
        _ensure_aletheore_dir_gitignored(repo_path)

    # The config is read from the scanned tree, so a pull request author controls it: say so when it hides a lot.
    # Suppression warnings go first: the PR comment shows only the first 20.
    config_warnings = [*describe_suppressions(repo_path, repo_config)["warnings"], *config_warnings]
    for problem in config_warnings:
        warnings.warn(problem, UserWarning, stacklevel=2)

    # Created up front (it's gitignored by now) so the per-file cache in
    # file_cache.py can fill on the very first scan rather than the second.
    try:
        (repo_path / ".aletheore").mkdir(exist_ok=True)
    except OSError:
        pass

    report("Detecting languages, frameworks, and build tools")
    languages = detect_languages(repo_path, ignored_paths)
    frameworks = detect_frameworks(repo_path)
    ai_usage = detect_ai_usage(repo_path)
    policy_docs = detect_policy_docs(repo_path)
    build_tools = detect_build_tools(repo_path)
    monorepo = detect_monorepo(repo_path)
    from aletheore.service_catalog import extract_service_catalog
    service_catalog = extract_service_catalog(repo_path, ignored_paths)
    database = detect_database(repo_path)
    infrastructure = detect_infrastructure(repo_path)
    from aletheore.scanner.terraform_refs import detect_terraform_references
    try:
        infrastructure["terraform_references"] = detect_terraform_references(repo_path, ignored_paths)
    except Exception:  # noqa: BLE001 - an evidence extra must never fail the scan
        infrastructure["terraform_references"] = {"edges": [], "skipped_files": [], "limitations": "Terraform references could not be read."}
    environment_variables = detect_environment_variables(repo_path)
    from aletheore.scanner.env_reads import detect_env_reads
    try:
        environment_variables.update(detect_env_reads(repo_path, ignored_paths))
    except Exception:  # noqa: BLE001
        environment_variables.setdefault("reads", [])
    from aletheore.scanner.config_declarations import detect_declarations, join_configuration
    try:
        environment_variables.update(detect_declarations(repo_path, ignored_paths))
    except Exception:  # noqa: BLE001
        environment_variables.setdefault("declaration_sites", [])
    environment_variables["matches"] = join_configuration(environment_variables["reads"], environment_variables["declaration_sites"])
    from aletheore.event_messaging import extract_event_messaging
    event_messaging = extract_event_messaging(repo_path, ignored_paths)

    # The hosted worker's own cache (env var) takes priority when set; a
    # plain local `aletheore scan` has no such env var, so it falls back to
    # the CLI's own self-contained, content-hash-keyed cache from the
    # previous scan of this repo.
    using_hosted_cache = bool(os.environ.get(_UNCHANGED_SCAN_CACHE_ENV))
    local_cache_disabled = bool(os.environ.get(_DISABLE_LOCAL_SCAN_CACHE_ENV))
    unchanged_modules, unchanged_endpoints = _load_unchanged_scan_cache()
    # Saved with the local cache: None (the hosted cache cannot supply them) keeps reuse-always.
    prior_signatures: dict[str, str] | None = None
    current_signatures: dict[str, str] = {}
    if not using_hosted_cache and not local_cache_disabled:
        prior_signatures = {}
        unchanged_modules, unchanged_endpoints = _load_local_scan_cache(repo_path, prior_signatures)
        # Surfaced here, not left implicit: a CLI user who only ever sees
        # "Scanning..." has no way to know a scan is cached at all, so a
        # fast repeat scan reads as suspicious (did it actually check
        # everything?) rather than as the cache working as intended.
        if unchanged_modules:
            report(
                f"Reusing cached results for {len(unchanged_modules)} unchanged "
                "file(s) from the last scan of this repo"
            )
        else:
            report(
                "No previous scan cache found for this repo - this first scan "
                "will take longer. Results are cached automatically, so future "
                "scans only re-parse files that actually changed."
            )

    overlap = _Overlap(enabled=not _parallel_parse_disabled())
    secrets_baseline = load_secrets_baseline(repo_path)
    overlap.start("git", prepare_git_analysis, repo_path, depth_cap=_git_history_depth_cap())
    if scan_git_history:
        overlap.start(
            "secrets_history",
            find_secrets_in_history,
            repo_path,
            baseline=secrets_baseline,
            max_commits=_secrets_history_depth_cap(),
            timeout_seconds=_secrets_history_timeout_seconds(),
        )
    if check_vulnerabilities:
        overlap.start("vulnerabilities", check_dependency_vulnerabilities, repo_path)
    license_progress: list[str] = []
    if check_licenses:
        overlap.start(
            "licenses",
            check_dependency_licenses,
            repo_path,
            on_progress=_license_progress_reporter(license_progress.append),
        )
    schema_dirs = [entry["path"] for entry in database["migration_directories"] if "path" in entry]
    if map_schema:
        overlap.start("schema", extract_schema, repo_path, schema_dirs)

    report("Building module dependency graph (parsing source with tree-sitter)")
    modules, dependency_graph, unparseable_files = build_module_graph(
        repo_path,
        unchanged_modules=unchanged_modules,
        ignored_paths=ignored_paths,
        prior_signatures=prior_signatures,
        signatures_out=current_signatures,
    )

    # CPU-heavy (Trivy alone uses several cores), so it starts after the parse
    # rather than competing with it, and overlaps the lighter stages below.
    if check_static_analysis:
        overlap.start(
            "static_analysis",
            run_static_analysis,
            repo_path,
            run_bearer=run_bearer,
            run_joern=run_joern,
            run_infrastructure=run_infrastructure,
            run_language_tools=run_language_tools,
            sonarqube_host_url=sonarqube_host_url,
        )

    report("Analyzing git history and ownership")
    if overlap.started("git"):
        git_prepared = overlap.result("git")
    else:
        git_prepared = prepare_git_analysis(repo_path, depth_cap=_git_history_depth_cap())
    git_data = finish_git_analysis(git_prepared, modules)

    report("Scanning working tree for secrets")
    secrets_data = find_secrets(repo_path, baseline=secrets_baseline)
    accepted_live = sum(1 for finding in secrets_data.get("findings", []) if finding.get("accepted"))
    if accepted_live:
        # accepted_secrets is repository-controlled, so a hostile change can accept a real credential and have it
        # vanish from the report; make the number visible (and diffable) instead of silent.
        config_warnings = [*config_warnings, f".aletheore.json accepted_secrets marks {accepted_live} live secret finding(s) as accepted; review each entry"]
    # Symbol attribution only applies to the working-tree findings above, not
    # the history_findings merged in below: those have no line number (a
    # historical diff hunk, not a location in the current tree) and, even if
    # they did, this scan's module graph reflects the CURRENT working tree -
    # attaching today's symbol name to a bygone commit's line would describe
    # code that may have since moved, been renamed, or been deleted.
    _symbol_evidence = {"repository": {"modules": modules}}
    for finding in secrets_data["findings"]:
        finding["symbol"] = find_symbol_at_location(_symbol_evidence, finding["path"], finding["line"])
    if scan_git_history:
        report("Scanning git history for secrets (can be slow on large histories)")
        if overlap.started("secrets_history"):
            history_data = overlap.result("secrets_history")
        else:
            history_data = find_secrets_in_history(
                repo_path,
                baseline=secrets_baseline,
                max_commits=_secrets_history_depth_cap(),
                timeout_seconds=_secrets_history_timeout_seconds(),
            )
        if history_data.get("history_scan_timed_out"):
            report(
                "Secrets history scan timed out before finishing - findings above "
                "reflect only the commits reached before the timeout"
            )
    else:
        history_data = {"history_scanned_commits": 0, "history_findings": []}
    secrets_data = {**secrets_data, **history_data}

    architecture_config = load_architecture_config(repo_path)
    if analyze_architecture:
        report("Clustering modules and checking layer conventions")
        extra_edges = _rails_model_association_edges(repo_path, dependency_graph)
    else:
        # analyze_architecture writes the skipped shape (convention_detected/layers/violations plus checked/reason):
        # a shape missing any of the first three fails validate_evidence's schema check, and dashboard.py and
        # mcp_server.py read convention_detected/violations directly, also in evidence a watch session wrote.
        extra_edges = []
    architecture_in = architecture_inputs(architecture_config, extra_edges, analyzed=analyze_architecture)
    architecture_out = analyze_architecture_sections(dependency_graph, architecture_in)
    clusters = architecture_out["clusters"]
    cross_cluster_edges = architecture_out["cross_cluster_edges"]
    layer_violations = architecture_out["layer_violations"]

    if map_endpoints:
        report("Mapping API endpoints")
        api_endpoints_data = map_api_endpoints(
            repo_path, unchanged_endpoints=unchanged_endpoints, ignored_paths=ignored_paths
        )
        # Keep the default evidence route list and client matching production-only.
        all_routes = api_endpoints_data.get("endpoints", [])
        api_endpoints_data["endpoints"] = [route for route in all_routes if not route.get("is_test")]
    else:
        api_endpoints_data = {
            "checked": False,
            "reason": "skipped (--no-map-endpoints)",
            "endpoints": [],
        }

    report("Matching HTTP clients to routes")
    from aletheore.http_client_calls import map_http_clients
    http_clients_data = map_http_clients(repo_path, api_endpoints_data, ignored_paths)
    from aletheore.api_protocol_clients import map_grpc_clients
    api_protocol_clients_data = map_grpc_clients(repo_path, api_endpoints_data, ignored_paths)
    from aletheore.api_protocol_clients import map_graphql_clients
    api_protocol_clients_data.update(map_graphql_clients(repo_path, api_endpoints_data, ignored_paths))

    report("Mapping error handling")
    try:
        error_handling_data = map_error_handling(repo_path, ignored_paths=ignored_paths)
    except Exception:  # noqa: BLE001 - an evidence extra must never fail the scan
        error_handling_data = {"checked": False}

    report("Mapping call edges")
    uncapped_graph = None
    if map_call_edges:
        try:
            from aletheore.call_edges.store import build_call_section

            # an index named by the scanned repository's own .aletheore.json is attacker-controlled input (every edge in it
            # would be marked exact), so it is read only when the user's own scan asks for it
            all_scip = [Path(p) for p in (scip_paths or [])] + (config_scip_paths(repo_path)[0] if trust_repo_indexes else [])
            call_graph_data, uncapped_graph = build_call_section(repo_path, ignored_paths, all_scip or None)
        except Exception:  # noqa: BLE001 - an evidence extra must never fail the scan
            call_graph_data = {"checked": False, "reason": "call edge extraction failed"}
    else:
        call_graph_data = {"checked": False, "reason": "skipped"}

    report("Detecting dead code")
    # api_endpoints computed just above (not re-parsed here) - dead code's
    # Rails/Laravel route-handler resolvers reuse the same extracted route
    # data the API Endpoints feature already produced, rather than paying
    # for a second tree-sitter pass over every route file in the repo.
    dead_code_data = find_dead_code(
        repo_path,
        modules,
        architecture_config,
        ignored_paths,
        api_endpoints=api_endpoints_data["endpoints"],
        call_graph=call_graph_data,
    )

    if check_hotspots and git_data.get("available"):
        report("Computing git hotspots")
        # From the snapshot prepare_git_analysis already synced to HEAD, rather
        # than syncing and loading the graph store twice more.
        live_risk = live_risk_from_snapshot(git_prepared["_snapshot"], repo_path)
        git_data["hotspots"] = hotspots_from_snapshot(git_prepared["_snapshot"], modules, repo_path, live_risk)
        git_data["high_risk_files"] = high_risk_from_snapshot(git_prepared["_snapshot"], repo_path, live_risk)
        git_data["recently_updated"] = recently_updated_from_snapshot(git_prepared["_snapshot"], repo_path)

    try:
        from aletheore.symbol_intent import build_symbol_intent
        git_data["symbol_intent"] = build_symbol_intent(
            repo_path, modules, ignored_paths=ignored_paths,
            enabled=bool(scan_git_history and git_data.get("available")),
            disabled_reason=("git history scan disabled" if not scan_git_history else "git repository is unavailable"),
        )
    except Exception:  # noqa: BLE001 - history links are an optional evidence extra
        git_data["symbol_intent"] = {"checked": False, "reason": "symbol history mapping failed",
                                     "symbols": [], "coverage": {"symbols_total": 0, "symbols_with_links": 0}}

    if check_vulnerabilities:
        report("Checking dependencies for known vulnerabilities")
        if overlap.started("vulnerabilities"):
            vulnerabilities_data = overlap.result("vulnerabilities")
        else:
            vulnerabilities_data = check_dependency_vulnerabilities(repo_path)
    else:
        vulnerabilities_data = {
            "checked": False,
            "reason": "skipped (--no-check-vulnerabilities)",
            "findings": [],
        }

    if vulnerabilities_data.get("checked") and vulnerabilities_data.get("findings"):
        try:
            from .sca_reachability import annotate_sca_reachability

            annotate_sca_reachability(
                vulnerabilities_data,
                repo_path,
                uncapped_graph,
                api_endpoints_data.get("endpoints", []),
            )
        except Exception as exc:  # noqa: BLE001 - reachability enriches but never blocks package advisories
            for finding in vulnerabilities_data.get("findings", []):
                if isinstance(finding, dict):
                    finding.setdefault("reachability", {
                        "status": "unknown",
                        "basis": f"SCA symbol reachability failed: {type(exc).__name__}",
                    })

    dependency_inventory_data = check_dependency_inventory(repo_path)

    if check_licenses:
        report("Checking dependency licenses (one registry lookup per pinned dependency)")
        if overlap.started("licenses"):
            licenses_data = overlap.result("licenses")
            for message in license_progress:
                report(message)
        else:
            licenses_data = check_dependency_licenses(
                repo_path, on_progress=_license_progress_reporter(report)
            )
    else:
        licenses_data = {
            "checked": False,
            "reason": "skipped (--no-check-licenses)",
            "repo_license": {"category": "unknown", "detected_from": None},
            "findings": [],
        }

    if check_static_analysis:
        # Deliberately no vendor names in this progress line - every other
        # customer-facing surface (dashboard, PR comments, docs export;
        # see static_analysis/__init__.py's module comment) already
        # presents these findings as Aletheore's own, and a CLI progress
        # message naming the underlying tools would be the one place that
        # convention didn't hold.
        report("Running static analysis scanners")
        if overlap.started("static_analysis"):
            static_analysis_data = overlap.result("static_analysis")
        else:
            static_analysis_data = run_static_analysis(
                repo_path,
                run_bearer=run_bearer,
                run_joern=run_joern,
                run_infrastructure=run_infrastructure,
                run_language_tools=run_language_tools,
                sonarqube_host_url=sonarqube_host_url,
            )
        if map_endpoints and static_analysis_data.get("checked"):
            try:
                contract_result = check_openapi_contracts(repo_path, api_endpoints_data["endpoints"])
                static_analysis_data.setdefault("tools_run", []).append("openapi_contracts")
                static_analysis_data.setdefault("tools_skipped", []).extend(
                    {"tool": "openapi_contracts", "reason": reason}
                    for reason in contract_result.get("tools_skipped", [])
                )
                from aletheore.static_analysis import _add_content_fingerprints

                static_analysis_data.setdefault("findings", []).extend(
                    _add_content_fingerprints(contract_result.get("findings", []), repo_path)
                )
                try:
                    webhook_result = check_webhook_signatures(
                        repo_path, api_endpoints_data["endpoints"]
                    )
                    static_analysis_data.setdefault("tools_run", []).append("webhook_signature_hints")
                    static_analysis_data.setdefault("tools_skipped", []).extend(
                        {"tool": "webhook_signature_hints", "reason": reason}
                        for reason in webhook_result.get("tools_skipped", [])
                    )
                    static_analysis_data.setdefault("findings", []).extend(
                        _add_content_fingerprints(webhook_result.get("findings", []), repo_path)
                    )
                except Exception as exc:  # noqa: BLE001 - route hints cannot abort a scan
                    static_analysis_data.setdefault("tools_skipped", []).append({
                        "tool": "webhook_signature_hints",
                        "reason": f"scanner raised an unexpected error: {type(exc).__name__}: {exc}",
                    })
                try:
                    auth_result = check_route_auth_siblings(
                        repo_path, api_endpoints_data["endpoints"]
                    )
                    static_analysis_data.setdefault("tools_run", []).append("route_authorization_hints")
                    static_analysis_data.setdefault("tools_skipped", []).extend(
                        {"tool": "route_authorization_hints", "reason": reason}
                        for reason in auth_result.get("tools_skipped", [])
                    )
                    static_analysis_data.setdefault("findings", []).extend(
                        _add_content_fingerprints(auth_result.get("findings", []), repo_path)
                    )
                except Exception as exc:  # noqa: BLE001 - route hints cannot abort a scan
                    static_analysis_data.setdefault("tools_skipped", []).append({
                        "tool": "route_authorization_hints",
                        "reason": f"scanner raised an unexpected error: {type(exc).__name__}: {exc}",
                    })
                try:
                    idor_result = check_idor_hints(repo_path, api_endpoints_data["endpoints"])
                    static_analysis_data.setdefault("tools_run", []).append("idor_hints")
                    static_analysis_data.setdefault("tools_skipped", []).extend(
                        {"tool": "idor_hints", "reason": reason}
                        for reason in idor_result.get("tools_skipped", [])
                    )
                    static_analysis_data.setdefault("findings", []).extend(
                        _add_content_fingerprints(idor_result.get("findings", []), repo_path)
                    )
                except Exception as exc:  # noqa: BLE001 - route hints cannot abort a scan
                    static_analysis_data.setdefault("tools_skipped", []).append({
                        "tool": "idor_hints",
                        "reason": f"scanner raised an unexpected error: {type(exc).__name__}: {exc}",
                    })
                try:
                    from aletheore.static_analysis.security_race_scanner import check_security_race_hints

                    race_result = check_security_race_hints(repo_path, api_endpoints_data["endpoints"])
                    static_analysis_data.setdefault("tools_run", []).append("security_race_hints")
                    static_analysis_data.setdefault("tools_skipped", []).extend(
                        {"tool": "security_race_hints", "reason": reason}
                        for reason in race_result.get("tools_skipped", [])
                    )
                    static_analysis_data.setdefault("findings", []).extend(
                        _add_content_fingerprints(race_result.get("findings", []), repo_path)
                    )
                except Exception as exc:  # noqa: BLE001 - route hints cannot abort a scan
                    static_analysis_data.setdefault("tools_skipped", []).append({
                        "tool": "security_race_hints",
                        "reason": f"scanner raised an unexpected error: {type(exc).__name__}: {exc}",
                    })
                try:
                    upload_result = check_upload_handling(repo_path, api_endpoints_data["endpoints"])
                    static_analysis_data.setdefault("tools_run", []).append("upload_hints")
                    static_analysis_data.setdefault("tools_skipped", []).extend(
                        {"tool": "upload_hints", "reason": reason}
                        for reason in upload_result.get("tools_skipped", [])
                    )
                    static_analysis_data.setdefault("findings", []).extend(
                        _add_content_fingerprints(upload_result.get("findings", []), repo_path)
                    )
                except Exception as exc:  # noqa: BLE001 - route hints cannot abort a scan
                    static_analysis_data.setdefault("tools_skipped", []).append({
                        "tool": "upload_hints",
                        "reason": f"scanner raised an unexpected error: {type(exc).__name__}: {exc}",
                    })
            except Exception as exc:  # noqa: BLE001 - optional evidence must not abort scans
                static_analysis_data.setdefault("tools_skipped", []).append({
                    "tool": "openapi_contracts",
                    "reason": f"scanner raised an unexpected error: {type(exc).__name__}: {exc}",
                })
    else:
        static_analysis_data = {
            "checked": False,
            "reason": "skipped (--no-check-static-analysis)",
            "tools_run": [],
            "tools_skipped": [],
            "findings": [],
            "dataflow_paths": [],
        }

    if check_static_analysis and static_analysis_data.get("checked"):
        if map_endpoints:
            annotate_route_reachable_findings(
                static_analysis_data,
                modules,
                api_endpoints_data.get("endpoints", []),
                repo_path,
                call_graph=uncapped_graph,
            )
        downrank_findings_in_unreachable_modules(static_analysis_data, dead_code_data)
        refresh_finding_summary(static_analysis_data)

    if map_schema:
        report("Mapping database schema from migrations")
        if overlap.started("schema"):
            schema_data = overlap.result("schema")
        else:
            schema_data = extract_schema(repo_path, schema_dirs)
    else:
        schema_data = skipped_schema(map_schema_skip_reason)

    if not using_hosted_cache and not local_cache_disabled:
        # --no-map-endpoints leaves api_endpoints_data["endpoints"] empty for
        # this run only - don't write that as if it were real, or the next
        # normal scan would wrongly treat every file as having zero
        # endpoints instead of re-checking them.
        _write_local_scan_cache(
            repo_path, modules, api_endpoints_data["endpoints"] if map_endpoints else [], current_signatures
        )

    report("Done")

    scanned_at = datetime.now(timezone.utc).isoformat()
    state = scan_state(repo_path)
    if uncapped_graph is not None:
        from aletheore.code_graph.refresh import refresh_code_graph

        # stamped with the evidence's own scan time, so a long scan does not make a fresh index look old
        refresh_code_graph(repo_path, modules, uncapped_graph, scanned_at, EVIDENCE_VERSION, state.get("commit"), call_graph_data, {
            "repository.api_endpoints": api_endpoints_data, "repository.http_clients": http_clients_data,
            "repository.error_handling": error_handling_data,
            "repository.dead_code": dead_code_data, "security.secrets": secrets_data, "security.static_analysis": static_analysis_data,
            "repository.database": {**database, "schema": schema_data}, "repository.infrastructure": infrastructure,
            "repository.environment_variables": environment_variables, "security.dependency_vulnerabilities": vulnerabilities_data,
            "security.dependency_licenses": licenses_data,
            **{f"git.{k}": git_data[k] for k in ("hotspots", "high_risk_files", "file_ownership") if isinstance(git_data, dict) and k in git_data},
        }, architecture={"inputs": architecture_in, "fingerprint": architecture_fingerprint(dependency_graph, architecture_in),
                         **architecture_out})
        from aletheore.function_facts.scan import refresh as refresh_function_facts

        refresh_function_facts(repo_path, uncapped_graph)  # never raises: the facts are an extra, like the index

    return {
        "aletheore_version": EVIDENCE_VERSION,
        # The CLI/library version that wrote this file. aletheore_version above
        # is the evidence SCHEMA version (kept under that name for
        # compatibility), which is not the same thing.
        "cli_version": __version__,
        "config_warnings": config_warnings,
        "scanned_at": scanned_at,
        # The commit this scan describes and whether the working tree had edits on top of it.
        "scan_state": state,
        "repo_path": str(repo_path),
        "repository": {
            "languages": languages,
            "frameworks": frameworks,
            "ai_usage": ai_usage,
            "policy_docs": policy_docs,
            "build_tools": build_tools,
            "monorepo": monorepo,
            "service_catalog": service_catalog,
            "database": {**database, "schema": schema_data},
            "infrastructure": infrastructure,
            "environment_variables": environment_variables,
            "modules": modules,
            "dependency_graph": dependency_graph,
            "unparseable_files": unparseable_files,
            # Files some stage could not read (permission denied, removed
            # mid-scan) and so skipped; the module graph's own entries are
            # also in unparseable_files above.
            "unreadable_files": collect_unreadable(repo_path),
            "api_endpoints": api_endpoints_data,
            "http_clients": http_clients_data,
            "api_protocol_clients": api_protocol_clients_data,
            "event_messaging": event_messaging,
            "error_handling": error_handling_data,
            "call_graph": call_graph_data,
            "dead_code": dead_code_data,
        },
        "git": git_data,
        "security": {
            "secrets": secrets_data,
            "dependency_inventory": dependency_inventory_data,
            "dependency_vulnerabilities": vulnerabilities_data,
            "dependency_licenses": licenses_data,
            "static_analysis": static_analysis_data,
        },
        "architecture": {
            "clusters": clusters,
            "cross_cluster_edges": cross_cluster_edges,
            "layer_violations": layer_violations,
            "config_applied": architecture_config,
        },
    }


_GITIGNORE_ALETHEORE_ENTRIES = (".aletheore/", ".aletheore", "/.aletheore/", "/.aletheore")


def _ensure_aletheore_dir_gitignored(repo_path: Path) -> None:
    # Best-effort, and only inside an actual git checkout - a plain
    # directory has no .gitignore worth creating. Without this, .aletheore/'s
    # scan cache and evidence output (which can include secrets-scan match
    # previews and the absolute repo path) is one `git add .` away from
    # landing in a commit.
    #
    # Hosted and demo scans DO reach this - they run against real `git clone`
    # output, so the .git check does not exclude them - but it is inert there:
    # ephemeral clones are deleted with the job, persistent checkouts are
    # reset by the `git checkout -f` + `git clean -fdx` that precedes every
    # reuse, incremental scans diff commit-to-commit rather than against the
    # working tree, and Docs repo commits are built through the GitHub API
    # from explicit content rather than pushed from this tree. Anything that
    # changes one of those - in particular, committing from the checkout -
    # needs to gate this call rather than assume it never fires server-side.
    if not (repo_path / ".git").exists():
        return
    gitignore_path = repo_path / ".gitignore"
    existing = ""
    if gitignore_path.exists():
        try:
            existing = gitignore_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return
        if any(line.strip() in _GITIGNORE_ALETHEORE_ENTRIES for line in existing.splitlines()):
            return
    separator = "" if not existing or existing.endswith("\n") else "\n"
    try:
        with gitignore_path.open("a", encoding="utf-8") as f:
            f.write(f"{separator}.aletheore/\n")
    except OSError:
        pass


_REPLACE_RETRIES = 20
_REPLACE_RETRY_DELAY_SECONDS = 0.05


def read_text_with_retry(path: Path) -> str:
    """Read `path` as UTF-8 text, retrying briefly on Windows.

    The mirror image of _atomic_write_text's own retry, and a real gap that
    one left open: os.replace's Windows implementation (MoveFileEx) briefly
    holds the destination path exclusively while swapping the new content
    in, and a reader whose own open() lands in that instant gets
    PermissionError too - even though the write itself is atomic and never
    exposes a truncated file, the failure mode on Windows is "the read
    fails" rather than "the read sees a partial file". Confirmed live: CI's
    pytest-windows job hit exactly this reading air.json while a concurrent
    writer held it (test_watch.py's own lock-contention test). POSIX rename
    has no such window - a reader there either gets the whole old file or
    the whole new one, no PermissionError either way - so these retries are
    a no-op in practice on Linux and macOS; harmless to leave unconditional,
    since a genuine, non-transient permission problem fails identically
    after these retries as it would without them.
    """
    for attempt in range(_REPLACE_RETRIES):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if attempt == _REPLACE_RETRIES - 1:
                raise
            time.sleep(_REPLACE_RETRY_DELAY_SECONDS)


def _atomic_write_text(path: Path, text: str) -> None:
    """Write `text` to `path` so a concurrent reader never sees a partial file.

    Path.write_text truncates the target and then writes, so a reader that
    opens it in between (an agent's MCP tool call while the watcher rewrites
    air.json, the dashboard, a second process) gets an empty or half-written
    file and a JSON parse error that has nothing to do with the repository.
    Writing to a sibling temp file and renaming it over the target makes the
    swap a single step: a reader sees the whole old file or the whole new one.

    Encoding is pinned for the same reason it is at the callers (Windows'
    default is a legacy codepage). On Windows os.replace raises PermissionError
    for as long as any reader has the target open (Python opens files without
    FILE_SHARE_DELETE), so it is retried for about a second. If a reader still
    holds it after that, this falls back to writing in place: exactly what
    write_evidence did before this helper existed, so the worst case is the old
    behaviour (a reader could see a partial file) and never a failed scan.
    """
    temp_path = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        temp_path.write_text(text, encoding="utf-8")
        for attempt in range(_REPLACE_RETRIES):
            try:
                os.replace(temp_path, path)
                return
            except PermissionError:
                if attempt < _REPLACE_RETRIES - 1:
                    time.sleep(_REPLACE_RETRY_DELAY_SECONDS)
        path.write_text(text, encoding="utf-8")
    finally:
        # Only present if the replace never happened; after a successful
        # replace the temp path no longer exists.
        temp_path.unlink(missing_ok=True)


# air.toon is written with every scan up to this much compact air.json (well
# under a second of TOON encoding); above it, ensure_air_toon builds it on
# first use by `aletheore audit` instead of slowing down every scan.
TOON_INLINE_MAX_JSON_CHARS = 50_000_000


def ensure_air_toon(repo_path: Path) -> Path:
    """Return .aletheore/air.toon, building it from air.json first if it is
    missing or older than air.json (large repos skip it during scan)."""
    aletheore_dir = Path(repo_path) / ".aletheore"
    json_path = aletheore_dir / "air.json"
    toon_path = aletheore_dir / "air.toon"
    if not json_path.exists():
        return toon_path
    if toon_path.exists() and toon_path.stat().st_mtime >= json_path.stat().st_mtime:
        return toon_path
    evidence = json.loads(json_path.read_text(encoding="utf-8"))
    try:
        _atomic_write_text(toon_path, to_toon(evidence))
    except ToonEncodingError:
        # Same contract as write_evidence: no TOON copy, and the adapter that
        # needs it reports a clean "could not read evidence" error.
        pass
    return toon_path


def write_evidence(evidence: dict, repo_path: Path, edit_gitignore: bool = True) -> Path:
    # Usually already a no-op by the time evidence written via
    # scan_repository() gets here - see the call at the top of
    # scan_repository for why it moved there. Kept here too as a safety net
    # for any caller that writes evidence without going through
    # scan_repository.
    if edit_gitignore:
        _ensure_aletheore_dir_gitignored(repo_path)
    aletheore_dir = repo_path / ".aletheore"
    try:
        aletheore_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise _evidence_write_error(aletheore_dir, exc) from exc
    output_path = aletheore_dir / "air.json"
    # Explicit encoding, not Path.write_text()'s locale-dependent default:
    # Windows' default text encoding is still the legacy ANSI codepage (e.g.
    # cp1252), not UTF-8, unlike every POSIX system this is normally
    # developed and tested on. Evidence routinely carries non-ASCII bytes
    # straight out of the scanned repo's own source (docstrings, string
    # literals, file paths) with no sanitization, so a Windows-run scan
    # writing air.json without a pinned encoding either raises
    # UnicodeEncodeError mid-scan or silently writes codepage-mangled bytes
    # that a UTF-8 reader (this MCP server, CI, a different OS) then can't
    # decode correctly - the same class of bug already handled with an
    # explicit encoding a few lines up in _ensure_aletheore_dir_gitignored.
    # Compact, not indent=2: on the Linux kernel the indented form was 1.3GB
    # and 42s to encode, compact is 720MB and 6s. Every reader parses it.
    evidence_text = json.dumps(evidence, separators=(",", ":"))
    try:
        _atomic_write_text(output_path, evidence_text)
    except OSError as exc:
        raise _evidence_write_error(aletheore_dir, exc) from exc

    # A second, TOON-encoded copy exists specifically for the audit command's
    # coding-agent adapter to read instead of the JSON one - the agent's own
    # token budget is what actually pays for reading this file, and AIR's
    # shape (uniform arrays of same-shaped objects almost everywhere) is
    # exactly TOON's best case. air.json stays the canonical machine-
    # readable copy (the dashboard's JS and any external tooling need real
    # JSON), so this is additive, not a replacement - a TOON encoding
    # failure must never take scan down with it, since air.json (the file
    # that actually matters) is already written by this point.
    toon_path = aletheore_dir / "air.toon"
    if len(evidence_text) > TOON_INLINE_MAX_JSON_CHARS:
        # Too big to encode on every scan (199s on the Linux kernel's evidence
        # for a file only `audit` reads): drop any copy from an earlier scan so
        # it can't go stale, and let ensure_air_toon build it when audit runs.
        toon_path.unlink(missing_ok=True)
        return output_path
    try:
        _atomic_write_text(toon_path, to_toon(evidence))
    except ToonEncodingError as exc:
        warnings.warn(
            f"could not write .aletheore/air.toon ({exc}) - air.json (the canonical "
            "evidence file) was written successfully; only 'aletheore audit' needs "
            "the TOON copy, and it will fail with a clear error if it's missing "
            "when audit next runs",
            stacklevel=2,
        )

    return output_path
