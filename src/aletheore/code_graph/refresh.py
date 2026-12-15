"""Write the code graph index from a scan. Never raises: the index is an extra, not part of the evidence."""
from __future__ import annotations

import os
from pathlib import Path

from aletheore.call_edges.store import CALL_GRAPH_VERSION

from .build import build_rows
from .model import ApplyResult, GraphMeta
from .store import SQLiteCodeGraphStore, default_code_graph_path


def refresh_code_graph(repo_path: Path, modules: list[dict], graph, scanned_at: str, evidence_version: str,
                       head_sha: str | None = None, call_section: dict | None = None,
                       sections: dict[str, dict] | None = None, architecture: dict | None = None) -> ApplyResult | None:
    if os.environ.get("ALETHEORE_NO_CODE_GRAPH"):
        return None
    try:
        rows = build_rows(modules, graph, sections)
        rows.architecture = dict(architecture or {})
        summary = {k: v for k, v in (call_section or {}).items() if k not in ("files", "edges")}
        # the index holds every edge; the evidence file may have cut its copy at the stored-edge cap
        summary["air_json_truncated"] = bool(summary.get("truncated"))
        summary["truncated"] = False
        meta = GraphMeta(scanned_at, head_sha, evidence_version, CALL_GRAPH_VERSION, summary)
        store = SQLiteCodeGraphStore(default_code_graph_path(repo_path))
        try:
            return store.apply(rows, meta)
        finally:
            store.close()
    except Exception:  # noqa: BLE001 - an index failure must never fail the scan
        return None
