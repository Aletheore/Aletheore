"""Persistence in the code-graph index database.

The table is separate from the code-graph schema and created on first save, so an index built before this existed
still opens, and the code graph's schema version (and its read-only open check) is untouched."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from aletheore.code_graph.store import default_code_graph_path

from .model import FileFacts, file_from_dict, file_to_dict

_DDL = "CREATE TABLE IF NOT EXISTS function_facts (path TEXT PRIMARY KEY, language TEXT NOT NULL, partial INTEGER NOT NULL, data TEXT NOT NULL, sha TEXT NOT NULL DEFAULT '')"


def save(repo: Path, files: list[FileFacts], fingerprints: dict[str, str] | None = None) -> None:
    """Replace the stored facts with `files`: files no longer listed are removed. `fingerprints` maps a path to the
    content hash its facts came from, so the next scan can skip unchanged files."""
    fingerprints = fingerprints or {}
    db = default_code_graph_path(repo)
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db, timeout=30)
    try:
        conn.execute(_DDL)
        with conn:
            conn.execute("DELETE FROM function_facts")
            conn.executemany(
                "INSERT INTO function_facts (path, language, partial, data, sha) VALUES (?, ?, ?, ?, ?)",
                [(f.file, f.language, int(f.partial), json.dumps(file_to_dict(f), separators=(",", ":")), fingerprints.get(f.file, "")) for f in files],
            )
    finally:
        conn.close()


def clear(repo: Path) -> None:
    """Drop every stored fact, so a scan that could not rebuild them does not leave the previous scan's facts
    answering for files that have changed since. Never raises."""
    db = default_code_graph_path(repo)
    if not db.exists():
        return
    try:
        conn = sqlite3.connect(db, timeout=30)
    except sqlite3.Error:
        return
    try:
        with conn:
            conn.execute("DELETE FROM function_facts")
    except sqlite3.Error:
        pass  # no table: nothing stored
    finally:
        conn.close()


def load(repo: Path, file: str | None = None) -> list[FileFacts]:
    db = default_code_graph_path(repo)
    if not db.exists():
        return []
    try:
        conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    except sqlite3.Error:
        return []
    try:
        sql, args = "SELECT data FROM function_facts", ()
        if file is not None:
            sql, args = sql + " WHERE path = ?", (file,)
        rows = conn.execute(sql + " ORDER BY path", args).fetchall()
    except sqlite3.Error:
        return []  # no table yet: an index from before function facts
    finally:
        conn.close()
    return [file_from_dict(json.loads(r[0])) for r in rows]


def fingerprints(repo: Path) -> dict[str, str]:
    db = default_code_graph_path(repo)
    if not db.exists():
        return {}
    try:
        conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    except sqlite3.Error:
        return {}
    try:
        return {p: sha for p, sha in conn.execute("SELECT path, sha FROM function_facts") if sha}
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
