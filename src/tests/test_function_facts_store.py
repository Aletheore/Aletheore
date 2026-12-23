from pathlib import Path

from aletheore.code_graph.store import SCHEMA_VERSION, SQLiteCodeGraphStore, default_code_graph_path
from aletheore.function_facts import store
from aletheore.function_facts.model import (
    Call, FieldAccess, FileFacts, FunctionFacts, Guard, Raise, Ret,
)


def _fn(name="Svc.update", file="a.py"):
    return FunctionFacts(
        file=file, qualified_name=name, start_line=3, end_line=20, signature="def update(self, x)",
        decorators=("@router.put('/u')",), docstring="Update it.",
        calls=(Call(5, "repo.save", "x", "b.py", "Repo.save", "resolved"),),
        guards=(Guard(4, "not x", "raise HTTPException(status_code=404)", 4),),
        returns=(Ret(9, "{'ok': True}", "200"),),
        raises=(Raise(4, "HTTPException", None, "404"),),
        fields=(FieldAccess(6, "self.cache", "write"),),
        flags=("truncated",),
    )


def _files():
    return [FileFacts("a.py", "python", (_fn(),), False), FileFacts("c.py", "python", (_fn("f", "c.py"),), True)]


def test_roundtrip_preserves_every_field(tmp_path: Path):
    store.save(tmp_path, _files())
    assert store.load(tmp_path) == _files()


def test_load_single_file_filters(tmp_path: Path):
    store.save(tmp_path, _files())
    got = store.load(tmp_path, "c.py")
    assert [f.file for f in got] == ["c.py"] and got[0].partial is True


def test_store_is_additive_to_existing_index(tmp_path: Path):
    db = default_code_graph_path(tmp_path)
    s = SQLiteCodeGraphStore(db)  # an index built before function facts existed
    s._conn.execute("INSERT INTO code_meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
    s.close()
    assert store.load(tmp_path) == []
    SQLiteCodeGraphStore(db, read_only=True).close()  # still opens read-only
    store.save(tmp_path, _files())
    SQLiteCodeGraphStore(db, read_only=True).close()  # and still does after facts are saved


def test_save_replaces_a_file_and_removes_vanished_ones(tmp_path: Path):
    store.save(tmp_path, _files())
    store.save(tmp_path, [_files()[0]])
    assert [f.file for f in store.load(tmp_path)] == ["a.py"]
