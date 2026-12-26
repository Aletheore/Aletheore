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


def test_calls_matching_a_symbol_suffix_is_case_sensitive_and_literal(tmp_path):
    meta = GraphMeta("2026-12-14T00:00:00+00:00", "abc", "0.11.0", 2)
    syms = [SymbolRow("a.py::Foo.Parse", "a.py", "Parse", "Foo.Parse", "function", 1, 2, True),
            SymbolRow("a.py::Foo.parse", "a.py", "parse", "Foo.parse", "function", 3, 4, True),
            SymbolRow("a.py::Foo.p*", "a.py", "p*", "Foo.p*", "function", 5, 6, True),
            SymbolRow("b.py::caller", "b.py", "caller", "caller", "function", 1, 2, True)]
    edges = [EdgeRow("b.py::caller", "a.py::Foo.Parse", "a.py", "Foo.Parse", "calls", "resolved", 5, 0, "caller", 1),
             EdgeRow("b.py::caller", "a.py::Foo.parse", "a.py", "Foo.parse", "calls", "resolved", 6, 0, "caller", 3),
             EdgeRow("b.py::caller", "a.py::Foo.p*", "a.py", "Foo.p*", "calls", "resolved", 7, 0, "caller", 5)]
    st = SQLiteCodeGraphStore(tmp_path / "g.db")
    try:
        st.apply(CodeGraphRows({"a.py": ("python", "x"), "b.py": ("python", "y")}, syms, edges), meta)
        names = lambda sym: sorted(r["callee"] for r in st.calls_matching("a.py", sym, "callers"))  # noqa: E731
        assert names("parse") == ["Foo.parse"]
        assert names("Parse") == ["Foo.Parse"]
        assert names("p*") == ["Foo.p*"]
        assert names("p?") == []
    finally:
        st.close()


def test_calls_matching_accepts_a_scope_qualified_suffix(tmp_path):
    meta = GraphMeta("2026-12-14T00:00:00+00:00", "abc", "0.11.0", 2)
    syms = [SymbolRow("s.cpp::Server::start", "s.cpp", "start", "Server::start", "function", 1, 2, True),
            SymbolRow("m.cpp::App::run", "m.cpp", "run", "App::run", "function", 1, 2, True)]
    edges = [EdgeRow("m.cpp::App::run", "s.cpp::Server::start", "s.cpp", "Server::start", "calls", "resolved", 1, 0, "App::run", 1)]
    st = SQLiteCodeGraphStore(tmp_path / "g.db")
    try:
        st.apply(CodeGraphRows({"s.cpp": ("cpp", "x"), "m.cpp": ("cpp", "y")}, syms, edges), meta)
        assert [r["callee"] for r in st.calls_matching("s.cpp", "start", "callers")] == ["Server::start"]
        assert [r["caller"] for r in st.calls_matching("m.cpp", "run", "callees")] == ["App::run"]
        assert st.calls_matching("s.cpp", "Start", "callers") == []
        assert st.calls_matching("s.cpp", "start\0suffix", "callers") == []
    finally:
        st.close()


def test_read_only_open_closes_connection_when_code_meta_is_missing(tmp_path: Path):
    from aletheore.code_graph.store import CodeGraphUnavailable

    db = default_code_graph_path(tmp_path)
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE unrelated (id INTEGER)")
    con.close()

    with pytest.raises(CodeGraphUnavailable):
        SQLiteCodeGraphStore(db, read_only=True)

    # Leaking the connection handle inside _open_read_only prevents deleting the file on Windows.
    db.unlink()
    assert not db.exists()
