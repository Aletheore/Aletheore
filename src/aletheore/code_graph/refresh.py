"""Write the code graph index from a scan. Never raises: the index is an extra, not part of the evidence."""
from __future__ import annotations

import os
from pathlib import Path

from aletheore.call_edges.store import CALL_GRAPH_VERSION
from aletheore.scan_state import scan_state

from .build import build_rows
from .model import ApplyResult, GraphMeta
from .store import SQLiteCodeGraphStore, default_code_graph_path


def refresh_code_graph(repo_path: Path, modules: list[dict], graph, scanned_at: str, evidence_version: str) -> ApplyResult | None:
    if os.environ.get("ALETHEORE_NO_CODE_GRAPH"):
        return None
    try:
        rows = build_rows(modules, graph)
        meta = GraphMeta(scanned_at, scan_state(repo_path).get("commit"), evidence_version, CALL_GRAPH_VERSION)
        store = SQLiteCodeGraphStore(default_code_graph_path(repo_path))
        try:
            return store.apply(rows, meta)
        finally:
            store.close()
    except Exception:  # noqa: BLE001 - an index failure must never fail the scan
        return None
