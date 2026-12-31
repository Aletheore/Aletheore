"""SQLite store for the code graph, behind a protocol so a hosted store can implement the same queries."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from collections import defaultdict
from pathlib import Path
from typing import Protocol

from aletheore.git_intel.sqlite_store import default_graph_db_path

from .model import ApplyResult, CodeGraphRows, EdgeRow, GraphMeta, SymbolRow

SCHEMA_VERSION = 3

_TABLES = ("code_facts", "code_edges", "code_symbols", "code_files", "code_meta")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS code_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS code_files (path TEXT PRIMARY KEY, language TEXT NOT NULL, fingerprint TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS code_symbols (
    id TEXT PRIMARY KEY, path TEXT NOT NULL, name TEXT NOT NULL, qualname TEXT NOT NULL, kind TEXT NOT NULL,
    start_line INTEGER NOT NULL, end_line INTEGER NOT NULL, is_public INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS code_symbols_name ON code_symbols(name);
CREATE INDEX IF NOT EXISTS code_symbols_path ON code_symbols(path);
CREATE TABLE IF NOT EXISTS code_edges (
    src_id TEXT NOT NULL, src_path TEXT NOT NULL, dst_id TEXT, dst_path TEXT NOT NULL, dst_name TEXT NOT NULL, kind TEXT NOT NULL,
    confidence TEXT NOT NULL, line INTEGER NOT NULL, col INTEGER NOT NULL, src_name TEXT NOT NULL DEFAULT '',
    dst_line INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS code_facts (
    path TEXT NOT NULL, kind TEXT NOT NULL, ordinal INTEGER NOT NULL, line INTEGER NOT NULL, name TEXT NOT NULL,
    symbol_id TEXT, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS code_facts_path ON code_facts(path);
CREATE INDEX IF NOT EXISTS code_facts_symbol ON code_facts(symbol_id);
CREATE INDEX IF NOT EXISTS code_facts_kind ON code_facts(kind);
CREATE INDEX IF NOT EXISTS code_edges_src ON code_edges(src_id);
CREATE INDEX IF NOT EXISTS code_edges_src_path ON code_edges(src_path);
CREATE INDEX IF NOT EXISTS code_edges_dst ON code_edges(dst_id);
CREATE INDEX IF NOT EXISTS code_edges_dst_name ON code_edges(dst_path, dst_name);
"""


class CodeGraphUnavailable(Exception):
    """The index cannot be read: missing, unreadable, or written by a different version."""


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
    def call_graph_summary(self) -> dict: ...
    def facts_sections(self) -> dict[str, dict]: ...
    def facts_for_symbol(self, symbol_id: str) -> list[dict]: ...
    def architecture(self) -> dict | None: ...
    def import_graph(self) -> dict[str, dict]: ...
    def call_graph_section(self) -> dict | None: ...
    def call_edges_into_files(self, paths: list[str]) -> list[dict]: ...
    def ref_edges_into_files(self, paths: list[str], kinds: list[str] | None = None) -> list[dict]: ...
    def ref_summary(self) -> dict: ...
    def calls_matching(self, file: str, symbol: str | None, direction: str) -> list[dict]: ...
    def snapshot(self): ...
    def close(self) -> None: ...


def default_code_graph_path(repo: Path) -> Path:
    return default_graph_db_path(repo)


_SYM_COLS = "id, path, name, qualname, kind, start_line, end_line, is_public"
_EDGE_COLS = "src_id, dst_id, dst_path, dst_name, kind, confidence, line, col, src_name, dst_line"
_CHUNK = 500


def _sym(r) -> SymbolRow:
    return SymbolRow(r[0], r[1], r[2], r[3], r[4], r[5], r[6], bool(r[7]))


class SQLiteCodeGraphStore:
    def __init__(self, db_path: Path, read_only: bool = False):
        if read_only:
            self._open_read_only(db_path)
            return
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, timeout=30, isolation_level=None)
        self._conn.executescript(_SCHEMA)
        row = self._conn.execute("SELECT value FROM code_meta WHERE key='schema_version'").fetchone()
        if row is not None and row[0] != str(SCHEMA_VERSION):
            self._rebuild()

    def _open_read_only(self, db_path: Path) -> None:
        """Reading never creates, alters or drops anything: a missing, unreadable or other-version index is reported."""
        conn: sqlite3.Connection | None = None
        try:
            if not db_path.exists():
                raise CodeGraphUnavailable("no code graph index")
            conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=30, isolation_level=None)
            row = conn.execute("SELECT value FROM code_meta WHERE key='schema_version'").fetchone()
        except sqlite3.Error as exc:
            if conn is not None:
                conn.close()
            raise CodeGraphUnavailable(f"the code graph index cannot be read ({exc.__class__.__name__})") from exc
        if row is None or row[0] != str(SCHEMA_VERSION):
            conn.close()
            raise CodeGraphUnavailable("the code graph index was written by a different version")
        self._conn = conn

    @contextmanager
    def snapshot(self):
        """Every read inside the block sees one committed graph, even if a scan commits meanwhile."""
        self._conn.execute("BEGIN")
        try:
            yield
        finally:
            self._conn.execute("COMMIT")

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
            # a refresh that carries no facts compares only the symbols-and-edges half of the fingerprint
            part = (lambda fp: fp) if rows.facts_provided else (lambda fp: (fp or "").split(":", 1)[0])
            changed = {p for p, (_, fp) in rows.files.items() if part(stored.get(p)) != part(fp)}
            gone = set(stored) - set(rows.files)
            facts_by: dict[str, list] = defaultdict(list)
            for f in rows.facts:
                facts_by[f.path].append(f)
            syms_by: dict[str, list[SymbolRow]] = defaultdict(list)
            for s in rows.symbols:
                syms_by[s.path].append(s)
            edges_by: dict[str, list[EdgeRow]] = defaultdict(list)
            src_path = {s.id: s.path for s in rows.symbols}
            for e in rows.edges:
                edges_by[src_path.get(e.src_id, e.src_id.split("::", 1)[0])].append(e)
            for p in sorted(changed | gone):
                c.execute("DELETE FROM code_edges WHERE src_path = ?", (p,))
                c.execute("DELETE FROM code_facts WHERE path = ?", (p,))  # a changed file's old facts point at replaced symbols, so they go even when this refresh carries none
                c.execute("DELETE FROM code_symbols WHERE path = ?", (p,))
                c.execute("DELETE FROM code_files WHERE path = ?", (p,))
            for p in sorted(changed):
                lang, fp = rows.files[p]
                c.execute("INSERT INTO code_files VALUES (?,?,?)", (p, lang, fp))
                c.executemany("INSERT INTO code_symbols (id, path, name, qualname, kind, start_line, end_line, is_public) "
                              "VALUES (?,?,?,?,?,?,?,?)",
                              [(s.id, s.path, s.name, s.qualname, s.kind, s.start_line, s.end_line, int(s.is_public)) for s in syms_by[p]])
                c.executemany(f"INSERT INTO code_edges (src_path, {_EDGE_COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,?)",  # nosec B608 - only constant column lists and '?' placeholders are formatted in, values are bound
                              [(p, e.src_id, e.dst_id, e.dst_path, e.dst_name, e.kind, e.confidence, e.line, e.col, e.src_name, e.dst_line)
                               for e in edges_by[p]])
                c.executemany("INSERT INTO code_facts VALUES (?,?,?,?,?,?,?)",
                              [(f.path, f.kind, f.ordinal, f.line, f.name, f.symbol_id, f.data) for f in facts_by[p]])
            # an unchanged caller's edge keeps the target it was built with (its file fingerprint covers it); only an edge
            # whose target symbol is gone loses its pointer and keeps the file and name it was aimed at
            c.execute("UPDATE code_edges SET dst_id = NULL WHERE dst_id IS NOT NULL AND dst_id NOT IN (SELECT id FROM code_symbols) "
                      "AND dst_id NOT IN (SELECT path FROM code_files)")
            by_lang = dict(c.execute("SELECT f.language, COUNT(*) FROM code_edges e JOIN code_files f "
                                     "ON f.path = e.src_path WHERE e.kind = 'calls' GROUP BY f.language").fetchall())
            m = {"edges_by_language": json.dumps(by_lang), "schema_version": str(SCHEMA_VERSION), "scanned_at": meta.scanned_at, "head_sha": json.dumps(meta.head_sha),
                 "evidence_version": meta.evidence_version, "call_graph_version": str(meta.call_graph_version),
                 "call_summary": json.dumps(meta.call_summary)}
            if rows.facts_provided:  # a refresh that did not carry the facts leaves the stored facts, summaries, sections and architecture alone
                m["fact_summaries"] = json.dumps(rows.fact_summaries)
                c.execute("DELETE FROM code_meta WHERE key LIKE 'section:%' OR key = 'architecture' OR key = 'ref_summary'")
                if rows.architecture:
                    m["architecture"] = json.dumps(rows.architecture)
                if rows.ref_summary:
                    m["ref_summary"] = json.dumps(rows.ref_summary)
                m.update({f"section:{name}": json.dumps(value) for name, value in rows.whole.items()})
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
        return GraphMeta(m["scanned_at"], json.loads(m["head_sha"]), m["evidence_version"], int(m["call_graph_version"]),
                         json.loads(m.get("call_summary") or "{}"))

    def symbols_named(self, name: str) -> list[SymbolRow]:
        return [_sym(r) for r in self._conn.execute(f"SELECT {_SYM_COLS} FROM code_symbols WHERE name = ? ORDER BY id", (name,))]  # nosec B608 - only constant column lists and '?' placeholders are formatted in, values are bound

    def symbol(self, symbol_id: str) -> SymbolRow | None:
        r = self._conn.execute(f"SELECT {_SYM_COLS} FROM code_symbols WHERE id = ?", (symbol_id,)).fetchone()  # nosec B608 - only constant column lists and '?' placeholders are formatted in, values are bound
        return _sym(r) if r else None

    def _edges(self, col: str, ids: list[str], kinds: list[str] | None) -> list[EdgeRow]:
        out: list[EdgeRow] = []
        for i in range(0, len(ids), _CHUNK):
            part = ids[i:i + _CHUNK]
            sql = f"SELECT {_EDGE_COLS} FROM code_edges WHERE {col} IN ({','.join('?' * len(part))})"  # nosec B608 - only constant column lists and '?' placeholders are formatted in, values are bound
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
        """Churn and owners for a file, from the branch the git history was last synced for."""
        try:
            b = self._conn.execute("SELECT repo_key, branch FROM sync_state ORDER BY last_synced_at DESC LIMIT 1").fetchone()
            if b is None:
                return None
            r = self._conn.execute("SELECT churn_count, owners FROM file_churn WHERE repo_key = ? AND branch = ? AND path = ?",
                                   (b[0], b[1], path)).fetchone()
        except sqlite3.OperationalError:
            return None
        if r is None:
            return None
        owners = [{"email": e, "commit_count": (o or {}).get("commit_count", 0)} for e, o in json.loads(r[1] or "{}").items()]
        owners.sort(key=lambda o: (-o["commit_count"], o["email"]))
        return {"churn_count": r[0], "owners": owners}

    def names(self) -> list[str]:
        return [r[0] for r in self._conn.execute("SELECT DISTINCT name FROM code_symbols ORDER BY name")]

    def edges_by_language(self) -> dict[str, int]:
        r = self._conn.execute("SELECT value FROM code_meta WHERE key = 'edges_by_language'").fetchone()
        return json.loads(r[0]) if r else {}

    def languages(self) -> dict[str, str]:
        return dict(self._conn.execute("SELECT path, language FROM code_files").fetchall())

    def import_graph(self) -> dict[str, dict]:
        """{path: {"imports": [in source order], "imported_by": [sorted]}} for every file with an import edge."""
        out: dict[str, dict] = {}
        for src, dst in self._conn.execute("SELECT src_path, dst_path FROM code_edges WHERE kind = 'imports' ORDER BY src_path, col"):
            out.setdefault(src, {"imports": [], "imported_by": []})["imports"].append(dst)
            out.setdefault(dst, {"imports": [], "imported_by": []})["imported_by"].append(src)
        for v in out.values():
            v["imported_by"].sort()
        return out

    def calls_matching(self, file: str, symbol: str | None, direction: str) -> list[dict]:
        """Call edges into ("callers") or out of ("callees") a file, optionally one symbol (qualified name equal, or ending
        in ".symbol" or "::symbol"), as dicts shaped like the call-graph rows the `calls` query reads."""
        if direction == "callers":
            path_col, name_col = "dst_path", "dst_name"
        else:
            path_col, name_col = "src_path", "src_name"
        sql = (f"SELECT DISTINCT src_path, src_name, line, dst_path, dst_name, confidence, dst_line FROM code_edges "  # nosec B608
               f"WHERE kind = 'calls' AND {path_col} = ?")
        args: list = [file]
        nul_filter = bool(symbol and "\0" in symbol)
        if symbol and not nul_filter:
            # GLOB, not LIKE: LIKE folds ASCII case and a symbol "parse" must not match "Foo.Parse"
            sql += f" AND ({name_col} = ? OR {name_col} GLOB ? OR {name_col} GLOB ?)"
            literal = "".join(f"[{ch}]" if ch in "*?[" else ch for ch in symbol)
            args += [symbol, "*." + literal, "*::" + literal]
        rows = self._conn.execute(sql, args)
        out = [{"caller_file": r[0], "caller": r[1], "line": r[2], "callee_file": r[3], "callee": r[4], "confidence": r[5], "callee_line": r[6]}
               for r in rows]
        if nul_filter:
            field = "callee" if direction == "callers" else "caller"
            dot_suffix, scope_suffix = "." + symbol, "::" + symbol
            out = [row for row in out if row[field] == symbol or row[field].endswith(dot_suffix) or row[field].endswith(scope_suffix)]
        return out

    def call_graph_section(self) -> dict | None:
        """The call-graph section as `air.json` stores it (file table and edge rows, in the same order), from every stored
        edge; None when the index holds no call-graph summary (the scan skipped call edges)."""
        summary = self.call_graph_summary()
        if not summary.get("checked"):
            return None
        section = {k: v for k, v in summary.items() if k != "air_json_truncated"}
        files: list[str] = []
        index: dict[str, int] = {}

        def fid(name: str) -> int:
            if name not in index:
                index[name] = len(files)
                files.append(name)
            return index[name]

        conf = {"resolved": 0, "inferred": 1, "exact": 2}
        edges = [[fid(r[0]), r[1], r[2], fid(r[3]), r[4], r[5], conf.get(r[6], 1)] for r in self._conn.execute(
            "SELECT src_path, src_name, line, dst_path, dst_name, dst_line, confidence FROM code_edges WHERE kind = 'calls' "
            "ORDER BY src_path, line, col, dst_path, dst_line")]
        section["files"], section["edges"] = files, edges
        return section

    def facts_sections(self) -> dict[str, dict]:
        """The fact-backed scan sections, put back together as the scan wrote them."""
        from .facts import rebuild_sections

        row = self._conn.execute("SELECT value FROM code_meta WHERE key = 'fact_summaries'").fetchone()
        summaries = json.loads(row[0]) if row else {}
        out = rebuild_sections(summaries, list(self._conn.execute("SELECT kind, ordinal, data, path FROM code_facts")))
        for key, value in self._conn.execute("SELECT key, value FROM code_meta WHERE key LIKE 'section:%'"):
            out[key[len("section:"):]] = json.loads(value)
        return out

    def architecture(self) -> dict | None:
        """What the architecture sections are computed from (`inputs`), the inputs' `fingerprint` and the sections the
        scan computed from them; None for an index written before the scan stored them."""
        row = self._conn.execute("SELECT value FROM code_meta WHERE key = 'architecture'").fetchone()
        return json.loads(row[0]) if row else None

    def facts_for_symbol(self, symbol_id: str) -> list[dict]:
        return [{"kind": k, "line": ln, "name": n, "data": json.loads(d)} for k, ln, n, d in self._conn.execute(
            "SELECT kind, line, name, data FROM code_facts WHERE symbol_id = ? ORDER BY kind, line", (symbol_id,))]

    def call_graph_summary(self) -> dict:
        m = self.meta()
        return dict(m.call_summary) if m else {}

    def ref_summary(self) -> dict:
        """Reference edges stored: totals by kind and per language (see CodeGraphRows.ref_summary); {} before step 4."""
        row = self._conn.execute("SELECT value FROM code_meta WHERE key = 'ref_summary'").fetchone()
        return json.loads(row[0]) if row else {}

    def ref_edges_into_files(self, paths: list[str], kinds: list[str] | None = None) -> list[dict]:
        """The reference edges that target any of `paths`, shaped like `call_edges_into_files` rows plus their `kind`."""
        kinds = list(kinds or ("inherits", "type_ref", "value_ref"))
        out: list[dict] = []
        for i in range(0, len(paths), _CHUNK):
            part = paths[i:i + _CHUNK]
            sql = ("SELECT src_path, src_name, line, dst_path, dst_name, dst_line, confidence, kind, col FROM code_edges "  # nosec B608 - '?' placeholders only
                   f"WHERE kind IN ({','.join('?' * len(kinds))}) AND dst_path IN ({','.join('?' * len(part))}) "
                   "ORDER BY src_path, line, col, dst_path, dst_line, kind")
            out += [{"caller_file": r[0], "caller": r[1], "line": r[2], "callee_file": r[3], "callee": r[4], "callee_line": r[5],
                     "confidence": r[6], "kind": r[7], "col": r[8]} for r in self._conn.execute(sql, kinds + part)]
        return out

    def call_edges_into_files(self, paths: list[str]) -> list[dict]:
        """The call edges that target any of `paths`, shaped like `call_edges.store.stored_edges` rows."""
        out: list[dict] = []
        for i in range(0, len(paths), _CHUNK):
            part = paths[i:i + _CHUNK]
            sql = ("SELECT src_path, src_name, line, dst_path, dst_name, dst_line, confidence FROM code_edges "  # nosec B608 - '?' placeholders only
                   f"WHERE kind = 'calls' AND dst_path IN ({','.join('?' * len(part))}) ORDER BY src_path, line, col, dst_path, dst_line")
            out += [{"caller_file": r[0], "caller": r[1], "line": r[2], "callee_file": r[3], "callee": r[4], "callee_line": r[5],
                     "confidence": r[6]} for r in self._conn.execute(sql, part)]
        return out

    def counts(self) -> dict:
        q = self._conn.execute
        return {"files": q("SELECT COUNT(*) FROM code_files").fetchone()[0],
                "symbols": q("SELECT COUNT(*) FROM code_symbols").fetchone()[0],
                "edges": q("SELECT COUNT(*) FROM code_edges").fetchone()[0],
                "facts": q("SELECT COUNT(*) FROM code_facts").fetchone()[0]}

    def edges_by_kind(self) -> dict[str, int]:
        return dict(self._conn.execute("SELECT kind, COUNT(*) FROM code_edges GROUP BY kind ORDER BY kind").fetchall())
