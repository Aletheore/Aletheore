"""What changed since the last scan, for the dashboard's Changed lens. Prefers comparing the two most recent scans
(exact for files, and for functions by name and size so a pure line shift is not a change); with no earlier scan it
falls back to the git working tree (uncommitted files only, no functions); with neither it says it is unavailable."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from aletheore.code_graph_diff import module_content_hash
from aletheore.git_exec import git_executable
from aletheore.history import list_snapshots


def previous_evidence(repo_path: Path, evidence: dict) -> dict | None:
    """The newest saved scan older than `evidence`; the snapshot of the current scan itself is skipped."""
    current = evidence.get("scanned_at") or ""
    for path in reversed(list_snapshots(Path(repo_path))):
        try:
            snap = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(snap, dict) and (snap.get("scanned_at") or "") < current:
            return snap
    return None


def _modules(evidence: dict) -> dict[str, dict]:
    return {m["path"]: m for m in (evidence.get("repository") or {}).get("modules") or [] if m.get("path")}


def _function_prints(module: dict) -> set[tuple]:
    # Name, size and parameters: editing a function changes these, inserting lines above it does not.
    return {
        (f.get("name"), (f.get("end_line") or 0) - (f.get("start_line") or 0), f.get("params"))
        for f in (module.get("symbols") or {}).get("functions") or []
    }


def _from_snapshots(evidence: dict, previous: dict) -> dict:
    old, new = _modules(previous), _modules(evidence)
    files: dict[str, str] = {}
    functions: dict[str, list[str]] = {}
    for path, mod in new.items():
        if path not in old:
            files[path] = "added"
        elif module_content_hash(mod) != module_content_hash(old[path]):
            files[path] = "modified"
            moved = {p[0] for p in _function_prints(mod) ^ _function_prints(old[path]) if p[0]}
            names = sorted(f["name"] for f in (mod.get("symbols") or {}).get("functions") or []
                           if f.get("name") in moved)
            if names:
                functions[path] = sorted(set(names))
    for path in old:
        if path not in new:
            files[path] = "deleted"
    return {"source": "snapshot", "since": previous.get("scanned_at"), "files": files, "functions": functions}


def _from_working_tree(repo_path: Path) -> dict | None:
    try:
        out = subprocess.run(
            [git_executable(), "status", "--porcelain", "-z", "--untracked-files=all"],
            cwd=repo_path, capture_output=True, text=True, timeout=20, check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return None
    files: dict[str, str] = {}
    entries = [e for e in out.split("\0") if e]
    i = 0
    while i < len(entries):
        code, path = entries[i][:2], entries[i][3:]
        if code[0] in "RC":
            i += 1  # the next entry is the rename's origin
        files[path] = "added" if "?" in code or "A" in code else "deleted" if "D" in code else "modified"
        i += 1
    return {"source": "working-tree", "since": None, "files": files, "functions": {}}


def changed_since_scan(repo_path: Path, evidence: dict, previous: dict | None) -> dict:
    if previous is not None:
        return _from_snapshots(evidence, previous)
    tree = _from_working_tree(Path(repo_path))
    if tree is not None:
        return tree
    return {"unavailable": "There is no earlier scan to compare with and this folder is not a git checkout. "
                           "Scan again after making changes."}


def annotate_detail(detail: dict, changes: dict) -> None:
    """Mark each file (and function) in a /api/node payload with what changed, in place."""
    files = changes.get("files") or {}
    functions = changes.get("functions") or {}
    for f in detail.get("files") or []:
        f["change"] = files.get(f["path"])
        names = set(functions.get(f["path"], []))
        for fn in f.get("funcs") or []:
            fn["changed"] = fn.get("name") in names
