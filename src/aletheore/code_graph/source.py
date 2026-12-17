"""Where a command reads call edges from: the code graph index when it describes the same scan, else `air.json`."""
from __future__ import annotations

import os
from pathlib import Path

from .store import CodeGraphUnavailable, SQLiteCodeGraphStore, default_code_graph_path


def call_edges_for(evidence: dict, repo_path: Path, target_paths: list[str]) -> tuple[dict, list[dict] | None, str]:
    """(call-graph summary, edges into `target_paths` or None, "index" | "evidence").

    The index is used only when it was written by the very scan the evidence came from (same scan time), so a command
    never mixes two scans. With `ALETHEORE_NO_CODE_GRAPH_READS` set, or on any problem reading it, the evidence's own
    call-graph section is returned and the caller reads its edges as before."""
    air = (evidence.get("repository") or {}).get("call_graph") or {}
    if os.environ.get("ALETHEORE_NO_CODE_GRAPH_READS"):
        return air, None, "evidence"
    try:
        store = SQLiteCodeGraphStore(default_code_graph_path(repo_path), read_only=True)
    except CodeGraphUnavailable:
        return air, None, "evidence"
    try:
        with store.snapshot():
            meta = store.meta()
            if meta is None or not evidence.get("scanned_at") or meta.scanned_at != evidence["scanned_at"]:
                return air, None, "evidence"
            summary = meta.call_summary
            if not summary.get("checked"):
                return air, None, "evidence"
            return summary, store.call_edges_into_files(sorted(set(target_paths))), "index"
    except Exception:  # noqa: BLE001 - an unreadable index means: read air.json, as before
        return air, None, "evidence"
    finally:
        store.close()
