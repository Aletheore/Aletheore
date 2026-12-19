"""Where ingested trace observations live: `<repo>/.aletheore/otel-traces.json`.

One file per repository, replaced by each `ingest-traces` run (observations are a view of the files named in
that run, not an accumulating log), so what `query observed` reports always has a stated source.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from aletheore.evidence import _atomic_write_text

from .mapper import build_observations
from .otlp import ReadReport, read_spans

SCHEMA_VERSION = 1
FILE_NAME = "otel-traces.json"

FORMAT = {
    "read": "OTLP JSON or binary protobuf; HTTP server spans for endpoint mapping; parent-child spans for code-linked observed edges; exception event type names",
    "not_read": "Jaeger, Zipkin, length-delimited protobuf streams; metrics and logs; non-HTTP server endpoint mapping (gRPC, messaging)",
}


class TraceStoreError(Exception):
    pass


def store_path(repo: Path) -> Path:
    return Path(repo) / ".aletheore" / FILE_NAME


def _write(repo: Path, observations: dict, sources: list[str], read: dict) -> dict:
    doc = {
        "schema_version": SCHEMA_VERSION,
        "ingested_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sources": sources,  # names only: this file may be shared, absolute paths would leak home directories
        "format": FORMAT,
        "read": read,
        **observations,
    }
    path = store_path(repo)
    if path.parent.is_symlink() or path.is_symlink():
        raise OSError("the .aletheore folder or the trace file is a link; refusing to write through it")
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(path, json.dumps(doc, indent=1) + "\n")
    return doc


def ingest(repo: Path, evidence: dict, sources: list[Path]) -> dict:
    """Read, map and store. Returns the stored document. Raises TraceStoreError when nothing usable was read."""
    report = ReadReport()
    observations = build_observations(evidence, read_spans(sources, report))
    if report.spans == 0:
        detail = []
        if report.not_otlp_json:
            detail.append(f"{len(report.not_otlp_json)} file(s) held no `resourceSpans` (not OTLP traces)")
        if report.unreadable_files:
            detail.append(f"{len(report.unreadable_files)} file(s) could not be parsed as JSON")
        if report.files == 0:
            detail.append("no .json, .jsonl, .ndjson, .pb or .binpb files found")
        raise TraceStoreError("no spans read: " + ("; ".join(detail) or "the files held no spans"))
    read = {
        "files": report.files, "exports": report.exports, "spans": report.spans,
        "skipped_lines": report.skipped_lines,
        "not_otlp_json": [Path(f).name for f in report.not_otlp_json],
        "unreadable_files": [Path(f).name for f in report.unreadable_files],
    }
    return _write(repo, observations, [p.name for p in sources], read)


def ingest_spans(repo: Path, evidence: dict, spans: list, exports: int, dropped: int = 0) -> dict:
    """Map and store spans that were received live rather than read from files."""
    if not spans:
        raise TraceStoreError("no spans received")
    read = {"files": 0, "exports": exports, "spans": len(spans), "skipped_lines": 0, "not_otlp_json": [], "unreadable_files": [],
            "received_live": True, "dropped_over_cap": dropped}
    return _write(repo, build_observations(evidence, spans), ["live OTLP receiver"], read)


def load(repo: Path) -> dict | None:
    """The stored observations, or None when nothing has been ingested. A file this version cannot read is an error."""
    path = store_path(repo)
    if not path.exists():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TraceStoreError(f"{path} is unreadable ({exc}); re-run `aletheore ingest-traces`") from exc
    if not isinstance(doc, dict) or doc.get("schema_version") != SCHEMA_VERSION:
        raise TraceStoreError(f"{path} was written by a different version; re-run `aletheore ingest-traces`")
    return doc
