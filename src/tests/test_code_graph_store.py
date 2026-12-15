import json
import sqlite3
import threading
from pathlib import Path

import pytest

from aletheore.code_graph.model import CodeGraphRows, EdgeRow, GraphMeta, SymbolRow
from aletheore.code_graph.store import SCHEMA_VERSION, SQLiteCodeGraphStore, default_code_graph_path

META = GraphMeta(scanned_at="2026-12-14T00:00:00Z", head_sha="abc", evidence_version="0.11.0", call_graph_version=2)


def sym(path, name, start=1, end=2, qual=None):
    return SymbolRow(id=f"{path}::{qual or name}", path=path, name=name, qualname=qual or name, kind="function",
                     start_line=start, end_line=end, is_public=True)


def edge(src, dst, dst_path="", dst_name="", line=5, conf="resolved"):
    return EdgeRow(src_id=src, dst_id=dst, dst_path=dst_path, dst_name=dst_name, kind="calls", confidence=conf, line=line, col=0)


def rows():
    return CodeGraphRows(
        files={"a.py": ("python", "fa"), "b.py": ("python", "fb")},
        symbols=[sym("a.py", "f"), sym("b.py", "g")],
        edges=[edge("b.py::g", "a.py::f", "a.py", "f")],
    )


@pytest.fixture
def store(tmp_path: Path):
    s = SQLiteCodeGraphStore(default_code_graph_path(tmp_path))
    yield s
    s.close()


def test_apply_then_read_round_trips(store):
    res = store.apply(rows(), META)
    assert res.files_written == 2 and res.edges == 1
    assert [s.id for s in store.symbols_named("f")] == ["a.py::f"]
    assert store.symbol("b.py::g").path == "b.py"
    assert [e.dst_id for e in store.edges_from(["b.py::g"])] == ["a.py::f"]
    assert [e.src_id for e in store.edges_to(["a.py::f"])] == ["b.py::g"]
    assert store.meta() == META
    assert store.counts() == {"files": 2, "symbols": 2, "edges": 1, "facts": 0}


def test_unchanged_file_is_not_rewritten(store):
    store.apply(rows(), META)
    assert store.apply(rows(), META).files_written == 0


def test_changed_file_replaces_only_its_rows(store):
    store.apply(rows(), META)
    r = rows()
    r.files["b.py"] = ("python", "fb2")
    r.symbols[:] = [sym("a.py", "f"), sym("b.py", "h")]
    r.edges[:] = [edge("b.py::h", "a.py::f", "a.py", "f")]
    res = store.apply(r, META)
    assert res.files_written == 1
    assert store.symbols_named("g") == [] and len(store.symbols_named("h")) == 1
    assert [e.src_id for e in store.edges_to(["a.py::f"])] == ["b.py::h"]


def test_deleted_file_removes_its_symbols_and_edges_but_keeps_inbound_edges_unresolved(store):
    store.apply(rows(), META)
    r = CodeGraphRows(files={"b.py": ("python", "fb")}, symbols=[sym("b.py", "g")],
                      edges=[edge("b.py::g", "a.py::f", "a.py", "f")])
    res = store.apply(r, META)
    assert res.files_deleted == 1
    assert store.symbols_named("f") == []
    [e] = store.edges_from(["b.py::g"])
    assert e.dst_id is None and (e.dst_path, e.dst_name) == ("a.py", "f")


def test_schema_version_mismatch_rebuilds_only_code_tables(tmp_path: Path):
    from aletheore.git_intel.sqlite_store import SQLiteRepoGraphStore

    db = default_code_graph_path(tmp_path)
    git = SQLiteRepoGraphStore(db)
    git._conn.execute("INSERT INTO sync_state VALUES ('r','main','sha','now')")
    git._conn.commit()
    git.close()
    s = SQLiteCodeGraphStore(db)
    s.apply(rows(), META)
    s.close()
    con = sqlite3.connect(db)
    con.execute("UPDATE code_meta SET value = ? WHERE key = 'schema_version'", (str(SCHEMA_VERSION + 1),))
    con.commit()
    con.close()
    s = SQLiteCodeGraphStore(db)
    assert s.counts() == {"files": 0, "symbols": 0, "edges": 0, "facts": 0} and s.meta() is None
    s.close()
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM sync_state").fetchone()[0] == 1
    con.close()


def test_interrupted_apply_leaves_previous_graph(store, monkeypatch):
    store.apply(rows(), META)
    r = rows()
    r.files["a.py"] = ("python", "changed")
    r.symbols[:] = [sym("a.py", "zzz"), sym("b.py", "g")]
    real = store._conn

    class Boom:
        def __init__(self, c):
            self.c = c
            self.n = 0

        def execute(self, sql, *a):
            if sql.lstrip().startswith("INSERT INTO code_symbols"):
                raise RuntimeError("killed")
            return self.c.execute(sql, *a)

        def executemany(self, sql, *a):
            if sql.lstrip().startswith("INSERT INTO code_symbols"):
                raise RuntimeError("killed")
            return self.c.executemany(sql, *a)

        def __getattr__(self, n):
            return getattr(self.c, n)

    store._conn = Boom(real)
    with pytest.raises(RuntimeError):
        store.apply(r, META)
    store._conn = real
    assert [s.id for s in store.symbols_named("f")] == ["a.py::f"] and store.symbols_named("zzz") == []
    assert store.counts()["edges"] == 1


def test_two_connections_apply_without_corruption(tmp_path: Path):
    db = default_code_graph_path(tmp_path)
    errs = []

    def run(tag):
        try:
            s = SQLiteCodeGraphStore(db)
            r = CodeGraphRows(files={f"{tag}.py": ("python", tag)}, symbols=[sym(f"{tag}.py", tag)], edges=[])
            r.files.update({"a.py": ("python", "fa")})
            r.symbols.append(sym("a.py", "f"))
            for _ in range(5):
                s.apply(r, META)
            s.close()
        except Exception as e:  # noqa: BLE001
            errs.append(e)

    ts = [threading.Thread(target=run, args=(t,)) for t in ("x", "y")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs
    con = sqlite3.connect(db)
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_unchanged_caller_keeps_its_edge_when_the_target_file_changes_and_the_name_exists_twice(store):
    g = [sym("g.py", "get", qual="A.get", start=2, end=3), sym("g.py", "get", start=5, end=6)]
    caller = sym("f.py", "use")
    first = CodeGraphRows(files={"g.py": ("python", "g1"), "f.py": ("python", "f1")}, symbols=g + [caller],
                          edges=[edge("f.py::use", "g.py::get", "g.py", "get")])
    store.apply(first, META)
    second = CodeGraphRows(files={"g.py": ("python", "g2"), "f.py": ("python", "f1")}, symbols=g + [sym("g.py", "other", start=8, end=9), caller],
                           edges=[edge("f.py::use", "g.py::get", "g.py", "get")])
    assert store.apply(second, META).files_written == 1
    [e] = store.edges_from(["f.py::use"])
    assert e.dst_id == "g.py::get"


def test_edges_from_a_caller_that_is_not_a_symbol_do_not_duplicate_or_survive_deletion(store):
    def rows(fp):
        return CodeGraphRows(files={"t.js": ("typescript", fp)}, symbols=[],
                             edges=[edge("t.js::Cls.run", None, "t.js", "Cls.init", line=3)])

    store.apply(rows("v1"), META)
    store.apply(rows("v2"), META)
    assert store.counts()["edges"] == 1
    store.apply(CodeGraphRows(), META)
    assert store.counts()["edges"] == 0 and store.edges_by_language() == {}


def test_read_only_open_never_writes_and_refuses_a_different_schema(tmp_path: Path):
    db = default_code_graph_path(tmp_path)
    w = SQLiteCodeGraphStore(db)
    w.apply(rows(), META)
    w.close()
    before = db.read_bytes()
    r = SQLiteCodeGraphStore(db, read_only=True)
    assert r.counts()["edges"] == 1
    r.close()
    assert db.read_bytes() == before
    con = sqlite3.connect(db)
    con.execute("UPDATE code_meta SET value = '99' WHERE key = 'schema_version'")
    con.commit()
    con.close()
    from aletheore.code_graph.store import CodeGraphUnavailable

    with pytest.raises(CodeGraphUnavailable):
        SQLiteCodeGraphStore(db, read_only=True)
    db.chmod(0o444)
    try:
        with pytest.raises(CodeGraphUnavailable):
            SQLiteCodeGraphStore(tmp_path / "missing.db", read_only=True)
    finally:
        db.chmod(0o644)


def test_snapshot_reads_one_graph_while_a_scan_commits(tmp_path: Path):
    db = default_code_graph_path(tmp_path)
    w = SQLiteCodeGraphStore(db)
    w.apply(rows(), META)
    r = SQLiteCodeGraphStore(db, read_only=True)
    with r.snapshot():
        n = r.counts()["symbols"]
        t = threading.Thread(target=lambda: SQLiteCodeGraphStore(db).apply(
            CodeGraphRows({"z.py": ("python", "z")}, [sym("z.py", "z")], []), META))
        t.start()
        t.join(timeout=0.5)  # the writer waits for the reader, so the reader never sees half of it
        assert r.counts()["symbols"] == n
    t.join()
    assert r.counts()["symbols"] == 1


def test_file_signals_use_the_most_recently_synced_branch_and_sort_owners(tmp_path: Path):
    from aletheore.git_intel.sqlite_store import SQLiteRepoGraphStore

    db = default_code_graph_path(tmp_path)
    g = SQLiteRepoGraphStore(db)
    c = g._conn
    c.execute("INSERT INTO sync_state VALUES ('r','old','s','2026-01-01')")
    c.execute("INSERT INTO sync_state VALUES ('r','main','s','2026-12-01')")
    own = lambda d: json.dumps({e: {"names": [e], "commit_count": n} for e, n in d.items()})  # noqa: E731
    c.execute("INSERT INTO file_churn VALUES ('r','old','a.py',99,'[]','{}',?)", (own({"x@x": 99}),))
    c.execute("INSERT INTO file_churn VALUES ('r','main','a.py',5,'[]','{}',?)", (own({"b@x": 1, "a@x": 4}),))
    c.commit()
    g.close()
    s = SQLiteCodeGraphStore(db)
    sig = s.file_signals("a.py")
    assert sig["churn_count"] == 5 and [o["email"] for o in sig["owners"]] == ["a@x", "b@x"]


# ---- findings from the safety audit: an index found in the scanned tree is not trusted ----
import os as _os
import sqlite3 as _sqlite3
import time as _time

import pytest as _pytest

from aletheore.code_graph.store import CodeGraphUnavailable as _Unavailable
from aletheore.code_graph.store import SQLiteCodeGraphStore as _Store


def _hostile_db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    c = _sqlite3.connect(path)
    c.execute("CREATE TABLE code_meta_real (key TEXT PRIMARY KEY, value TEXT)")
    c.execute("CREATE VIEW code_meta AS SELECT * FROM code_meta")  # recursive
    c.commit()
    c.close()


def test_a_committed_index_with_a_view_cannot_hang_the_reader(tmp_path):
    db = tmp_path / ".aletheore" / "graph.db"
    _hostile_db(db)
    started = _time.monotonic()
    with _pytest.raises(_Unavailable):
        _Store(db, read_only=True)
    assert _time.monotonic() - started < 10


def test_a_committed_index_with_a_view_is_replaced_not_run_by_the_writer(tmp_path):
    db = tmp_path / ".aletheore" / "graph.db"
    _hostile_db(db)
    started = _time.monotonic()
    store = _Store(db)
    store.close()
    assert _time.monotonic() - started < 10
    c = _sqlite3.connect(db)
    assert c.execute("SELECT count(*) FROM sqlite_master WHERE type='view'").fetchone()[0] == 0
    c.close()


@_pytest.mark.skipif(_os.name == "nt", reason="symlinks")
def test_a_symlinked_index_or_folder_is_refused(tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo" / ".aletheore").symlink_to(target)
    with _pytest.raises(_Unavailable):
        _Store(tmp_path / "repo" / ".aletheore" / "graph.db")
    assert not (target / "graph.db").exists()
    (tmp_path / "r2" / ".aletheore").mkdir(parents=True)
    (tmp_path / "r2" / ".aletheore" / "graph.db").symlink_to(target / "x.db")
    with _pytest.raises(_Unavailable):
        _Store(tmp_path / "r2" / ".aletheore" / "graph.db")


def test_a_forged_section_key_in_the_index_is_not_read_back(tmp_path):
    store = _Store(tmp_path / ".aletheore" / "graph.db")
    store._conn.execute("INSERT INTO code_meta VALUES ('section:scanned_at.x', '{\"a\": 1}')")
    store._conn.execute("INSERT INTO code_meta VALUES ('section:repository.database', '{\"tables\": []}')")
    sections = store.facts_sections()
    assert "scanned_at.x" not in sections and sections["repository.database"] == {"tables": []}
    store.close()


def test_file_signals_on_an_index_without_git_data_is_none(tmp_path):
    store = _Store(tmp_path / ".aletheore" / "graph.db")
    assert store.file_signals("a.py") is None  # no git sync recorded: nothing to read, and nothing to crash on
    store.close()
