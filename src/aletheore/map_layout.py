"""Where each subsystem box sat the last time a scan drew the map, so a rescan after a small commit does not shuffle the
page. Only a scan writes this file (the dashboard stays read-only); a missing or damaged file just means a fresh layout."""

from __future__ import annotations

import json
import os
from pathlib import Path

_NAME = "map-layout.json"


def load_layout(repo_path: Path) -> dict | None:
    try:
        data = json.loads((Path(repo_path) / ".aletheore" / _NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    nodes = data.get("nodes") if isinstance(data, dict) else None
    return nodes if isinstance(nodes, dict) and nodes else None


def save_layout(evidence: dict, repo_path: Path) -> None:
    """Lay the map out from `evidence`, keeping the previous scan's positions where they still make sense, and store it."""
    from aletheore.map_model import build_map

    repo_path = Path(repo_path)
    model = build_map(evidence, prior_layout=load_layout(repo_path))
    nodes = {n["id"]: [n["col"], n["row"]] for n in model["nodes"]}
    target = repo_path / ".aletheore" / _NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps({"nodes": nodes}, indent=1), encoding="utf-8")
    os.replace(tmp, target)
