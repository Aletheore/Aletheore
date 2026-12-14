"""SQLite store for the code graph, behind a protocol so a hosted store can implement the same queries."""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Protocol

from aletheore.git_intel.sqlite_store import default_graph_db_path

from .model import ApplyResult, CodeGraphRows, EdgeRow, GraphMeta, SymbolRow

SCHEMA_VERSION = 1

_TABLES = ("code_edges", "code_symbols", "code_files", "code_meta")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS code_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS code_files (path TEXT PRIMARY KEY, language TEXT NOT NULL, fingerprint TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS code_symbols (
    id TEXT PRIMARY KEY, path TEXT NOT NULL, name TEXT NOT NULL, qualname TEXT NOT NULL, kind TEXT NOT NULL,
    start_line INTEGER NOT NULL, end_line INTEGER NOT NULL, is_public INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS code_symbols_name ON code_symbols(name);
CREATE INDEX IF NOT EXISTS code_symbols_path ON code_symbols(path);
CREATE TABLE IF NOT EXISTS code_edges (
    src_id TEXT NOT NULL, dst_id TEXT, dst_path TEXT NOT NULL, dst_name TEXT NOT NULL, kind TEXT NOT NULL,
    confidence TEXT NOT NULL, line INTEGER NOT NULL, col INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS code_edges_src ON code_edges(src_id);
CREATE INDEX IF NOT EXISTS code_edges_dst ON code_edges(dst_id);
CREATE INDEX IF NOT EXISTS code_edges_dst_name ON code_edges(dst_path, dst_name);
"""


class CodeGraphStore(Protocol):
    def apply(self, rows: CodeGraphRows, meta: GraphMeta) -> ApplyResult: ...
    def meta(self) -> GraphMeta | None: ...
    def symbols_named(self, name: str) -> list[SymbolRow]: ...
    def symbol(self, symbol_id: str) -> SymbolRow | None: ...
    def edges_from(self, ids: list[str], kinds: list[str] | None = None) -> list[EdgeRow]: ...
    def edges_to(self, ids: list[str], kinds: list[str] | None = None) -> list[EdgeRow]: ...
    def file_signals(self, path: str) -> dict | None: ...
    def names(self) -> list[str]: ...
    def edges_by_language(self) -> dict[str, int]: ...
    def languages(self) -> dict[str, str]: ...
    def counts(self) -> dict: ...
    def close(self) -> None: ...


def default_code_graph_path(repo: Path) -> Path:
    return default_graph_db_path(repo)


_SYM_COLS = "id, path, name, qualname, kind, start_line, end_line, is_public"
_EDGE_COLS = "src_id, dst_id, dst_path, dst_name, kind, confidence, line, col"
_CHUNK = 500


def _sym(r) -> SymbolRow:
    return SymbolRow(r[0], r[1], r[2], r[3], r[4], r[5], r[6], bool(r[7]))


class SQLiteCodeGraphStore:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, timeout=30, isolation_level=None)
        self._conn.executescript(_SCHEMA)
        row = self._conn.execute("SELECT value FROM code_meta WHERE key='schema_version'").fetchone()
        if row is not None and row[0] != str(SCHEMA_VERSION):
            self._rebuild()

    def _rebuild(self) -> None:
        for t in _TABLES:
            self._conn.execute(f"DROP TABLE IF EXISTS {t}")
        self._conn.executescript(_SCHEMA)

    def close(self) -> None:
        self._conn.close()

    def apply(self, rows: CodeGraphRows, meta: GraphMeta) -> ApplyResult:
        c = self._conn
        c.execute("BEGIN IMMEDIATE")
        try:
            stored = dict(c.execute("SELECT path, fingerprint FROM code_files").fetchall())
            changed = {p for p, (_, fp) in rows.files.items() if stored.get(p) != fp}
            gone = set(stored) - set(rows.files)
            syms_by: dict[str, list[SymbolRow]] = defaultdict(list)
            for s in rows.symbols:
                syms_by[s.path].append(s)
            edges_by: dict[str, list[EdgeRow]] = defaultdict(list)
            src_path = {s.id: s.path for s in rows.symbols}
            for e in rows.edges:
                edges_by[src_path.get(e.src_id, e.src_id.split("::", 1)[0])].append(e)
            for p in sorted(changed | gone):
                ids = [r[0] for r in c.execute("SELECT id FROM code_symbols WHERE path = ?", (p,))]
                c.execute("DELETE FROM code_edges WHERE src_id IN (SELECT id FROM code_symbols WHERE path = ?)", (p,))
                c.execute("DELETE FROM code_symbols WHERE path = ?", (p,))
                c.execute("DELETE FROM code_files WHERE path = ?", (p,))
                # inbound edges keep file and name, but no longer point at a symbol that is gone
                for i in range(0, len(ids), _CHUNK):
                    part = ids[i:i + _CHUNK]
                    c.execute(f"UPDATE code_edges SET dst_id = NULL WHERE dst_id IN ({','.join('?' * len(part))})", part)
            for p in sorted(changed):
                lang, fp = rows.files[p]
                c.execute("INSERT INTO code_files VALUES (?,?,?)", (p, lang, fp))
                c.executemany("INSERT INTO code_symbols (id, path, name, qualname, kind, start_line, end_line, is_public) "
                              "VALUES (?,?,?,?,?,?,?,?)",
                              [(s.id, s.path, s.name, s.qualname, s.kind, s.start_line, s.end_line, int(s.is_public)) for s in syms_by[p]])
                c.executemany(f"INSERT INTO code_edges ({_EDGE_COLS}) VALUES (?,?,?,?,?,?,?,?)",
                              [(e.src_id, e.dst_id, e.dst_path, e.dst_name, e.kind, e.confidence, e.line, e.col) for e in edges_by[p]])
            # a changed file may now define a symbol that edges from unchanged files already pointed at by name
            c.execute("UPDATE code_edges SET dst_id = (SELECT s.id FROM code_symbols s WHERE s.path = code_edges.dst_path "
                      "AND (s.qualname = code_edges.dst_name OR s.name = code_edges.dst_name) LIMIT 1) "
                      "WHERE dst_id IS NULL AND dst_path IN (SELECT path FROM code_files)"
                      " AND (SELECT COUNT(*) FROM code_symbols s WHERE s.path = code_edges.dst_path "
                      "AND (s.qualname = code_edges.dst_name OR s.name = code_edges.dst_name)) = 1")
            by_lang = dict(c.execute("SELECT f.language, COUNT(*) FROM code_edges e JOIN code_files f "
                                     "ON f.path = substr(e.src_id, 1, instr(e.src_id, '::') - 1) GROUP BY f.language").fetchall())
            m = {"edges_by_language": json.dumps(by_lang), "schema_version": str(SCHEMA_VERSION), "scanned_at": meta.scanned_at, "head_sha": json.dumps(meta.head_sha),
                 "evidence_version": meta.evidence_version, "call_graph_version": str(meta.call_graph_version)}
            c.executemany("INSERT OR REPLACE INTO code_meta VALUES (?,?)", list(m.items()))
            n = c.execute("SELECT COUNT(*) FROM code_edges").fetchone()[0]
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        return ApplyResult(files_written=len(changed), files_deleted=len(gone), edges=n)

    def meta(self) -> GraphMeta | None:
        m = dict(self._conn.execute("SELECT key, value FROM code_meta").fetchall())
        if "scanned_at" not in m:
            return None
        return GraphMeta(m["scanned_at"], json.loads(m["head_sha"]), m["evidence_version"], int(m["call_graph_version"]))

    def symbols_named(self, name: str) -> list[SymbolRow]:
        return [_sym(r) for r in self._conn.execute(f"SELECT {_SYM_COLS} FROM code_symbols WHERE name = ? ORDER BY id", (name,))]

    def symbol(self, symbol_id: str) -> SymbolRow | None:
        r = self._conn.execute(f"SELECT {_SYM_COLS} FROM code_symbols WHERE id = ?", (symbol_id,)).fetchone()
        return _sym(r) if r else None

    def _edges(self, col: str, ids: list[str], kinds: list[str] | None) -> list[EdgeRow]:
        out: list[EdgeRow] = []
        for i in range(0, len(ids), _CHUNK):
            part = ids[i:i + _CHUNK]
            sql = f"SELECT {_EDGE_COLS} FROM code_edges WHERE {col} IN ({','.join('?' * len(part))})"
            args = list(part)
            if kinds:
                sql += f" AND kind IN ({','.join('?' * len(kinds))})"
                args += kinds
            out += [EdgeRow(*r) for r in self._conn.execute(sql + " ORDER BY src_id, line, col", args)]
        return out

    def edges_from(self, ids: list[str], kinds: list[str] | None = None) -> list[EdgeRow]:
        return self._edges("src_id", ids, kinds)

    def edges_to(self, ids: list[str], kinds: list[str] | None = None) -> list[EdgeRow]:
        return self._edges("dst_id", ids, kinds)

    def file_signals(self, path: str) -> dict | None:
        try:
            r = self._conn.execute("SELECT churn_count, owners FROM file_churn WHERE path = ? ORDER BY churn_count DESC LIMIT 1",
                                   (path,)).fetchone()
        except sqlite3.OperationalError:
            return None
        if r is None:
            return None
        return {"churn_count": r[0], "owners": json.loads(r[1] or "{}")}

    def names(self) -> list[str]:
        return [r[0] for r in self._conn.execute("SELECT DISTINCT name FROM code_symbols ORDER BY name")]

    def edges_by_language(self) -> dict[str, int]:
        r = self._conn.execute("SELECT value FROM code_meta WHERE key = 'edges_by_language'").fetchone()
        return json.loads(r[0]) if r else {}

    def languages(self) -> dict[str, str]:
        return dict(self._conn.execute("SELECT path, language FROM code_files").fetchall())

    def counts(self) -> dict:
        q = self._conn.execute
        return {"files": q("SELECT COUNT(*) FROM code_files").fetchone()[0],
                "symbols": q("SELECT COUNT(*) FROM code_symbols").fetchone()[0],
                "edges": q("SELECT COUNT(*) FROM code_edges").fetchone()[0]}
