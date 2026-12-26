"""Where each subsystem box sat the last time a scan drew the map, so a rescan after a small commit does not shuffle the
page. Only a scan writes this file (the dashboard stays read-only); a missing or damaged file just means a fresh layout."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path

_NAME = "map-layout.json"
_IO_LOCK = threading.RLock()


def load_layout(repo_path: Path) -> dict | None:
    try:
        with _IO_LOCK:
            data = json.loads((Path(repo_path) / ".aletheore" / _NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    nodes = data.get("nodes") if isinstance(data, dict) else None
    return nodes if isinstance(nodes, dict) and nodes else None


def prior_for(repo_path: Path, evidence: dict) -> dict | None:
    """The positions to keep: the saved layout, or for a repo scanned before layouts were saved, the layout the
    previous scan's evidence would have drawn (read-only), so even the first rescan after an upgrade stays put."""
    saved = load_layout(repo_path)
    if saved:
        return saved
    from aletheore.map_changes import previous_evidence
    from aletheore.map_model import build_map

    try:
        previous = previous_evidence(Path(repo_path), evidence)
        if previous is None:
            return None
        return {n["id"]: [n["col"], n["row"]] for n in build_map({k: v for k, v in previous.items() if k != "_map_prior"})["nodes"]}
    except Exception:  # noqa: BLE001 - an old or damaged snapshot only means there is nothing to keep still
        return None


def save_layout(evidence: dict, repo_path: Path) -> None:
    """Lay the map out from `evidence`, keeping the previous scan's positions where they still make sense, and store it."""
    from aletheore.map_model import build_map

    repo_path = Path(repo_path)
    evidence = {**evidence, "_map_prior": prior_for(repo_path, evidence)}
    model = build_map(evidence)
    nodes = {n["id"]: [n["col"], n["row"]] for n in model["nodes"]}
    target = repo_path / ".aletheore" / _NAME
    payload = json.dumps({"nodes": nodes}, indent=1)
    with _IO_LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{_NAME}.", suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp, target)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
