"""`usages` answers from the code graph index when it describes the same scan, and gives the same answer as from air.json."""
import json
from pathlib import Path

from aletheore.call_edges import store as call_store
from aletheore.code_graph.store import default_code_graph_path
from aletheore.usages import usages_data, usages_report
from tests.test_code_graph_scan import scan
from tests.test_usages import _git_repo

FILES = {
    "a.py": "def f():\n    return 1\n\n\ndef g():\n    return f()\n",
    "pkg/__init__.py": "",
    "pkg/b.py": "def f():\n    return 2\n\n\nclass K:\n    def __init__(self):\n        self.x = f()\n\n    def get(self):\n        return f()\n",
    "c.py": "from a import f, g\nfrom pkg.b import K\n\n\ndef main():\n    f()\n    g()\n    return K().get()\n\n\nmain()\n",
}


def _repo(tmp_path: Path):
    repo = _git_repo(tmp_path, FILES)
    return repo, scan(repo)


def _strip(d: dict) -> str:
    d = json.loads(json.dumps(d))
    d["coverage"]["call_graph"].pop("source", None)
    # references live only in the index (air.json has none); the call answer is what both sources must agree on
    for g in d["groups"]:
        for k in ("references", "references_total", "references_by_kind", "references_truncated"):
            g.pop(k, None)
    return json.dumps(d, sort_keys=True)


def test_index_and_air_json_give_the_same_answer_for_every_name(tmp_path):
    repo, ev = _repo(tmp_path)
    for name in ("f", "g", "K", "get", "main"):
        from_index = usages_data(ev, repo, name)
        assert from_index["coverage"]["call_graph"]["source"] == "index"
        default_code_graph_path(repo).rename(repo / ".aletheore" / "moved.db")
        try:
            from_air = usages_data(ev, repo, name)
        finally:
            (repo / ".aletheore" / "moved.db").rename(default_code_graph_path(repo))
        assert from_air["coverage"]["call_graph"]["source"] == "evidence"
        assert _strip(from_index) == _strip(from_air), name
        assert usages_report(ev, repo, name)


def test_an_index_from_another_scan_is_not_used(tmp_path):
    repo, ev = _repo(tmp_path)
    stale = dict(ev, scanned_at="2000-01-01T00:00:00+00:00")
    assert usages_data(stale, repo, "f")["coverage"]["call_graph"]["source"] == "evidence"


def test_kill_switch_reads_air_json(tmp_path, monkeypatch):
    repo, ev = _repo(tmp_path)
    monkeypatch.setenv("ALETHEORE_NO_CODE_GRAPH_READS", "1")
    assert usages_data(ev, repo, "f")["coverage"]["call_graph"]["source"] == "evidence"


def test_the_index_answers_past_the_air_json_edge_cap(tmp_path, monkeypatch):
    repo = _git_repo(tmp_path, FILES)
    monkeypatch.setattr(call_store, "MAX_STORED_EDGES", 2)
    ev = scan(repo)
    assert ev["repository"]["call_graph"]["truncated"] is True
    data = usages_data(ev, repo, "f")
    assert data["coverage"]["call_graph"]["source"] == "index" and data["coverage"]["call_graph"]["truncated"] is False
    resolved = sum(len(g["resolved"]) for g in data["groups"])
    default_code_graph_path(repo).unlink()
    assert resolved > sum(len(g["resolved"]) for g in usages_data(ev, repo, "f")["groups"])


REF_FILES = {
    "models.py": "class Base:\n    pass\n\n\nclass User(Base):\n    pass\n\n\ndef get_db():\n    return 1\n",
    "api.py": (
        "from models import Base, User, get_db\n\n\n"
        "def Depends(x):\n    return x\n\n\n"
        "def route(db=Depends(get_db)) -> User:\n    return db\n\n\n"
        "def check(x):\n    return isinstance(x, Base)\n"
    ),
}


def test_references_come_from_the_index_and_leave_the_text_remainder(tmp_path):
    repo = _git_repo(tmp_path, REF_FILES)
    ev = scan(repo)
    data = usages_data(ev, repo, "get_db")
    (group,) = data["groups"]
    assert group["resolved_total"] == 0
    assert [(r["path"], r["line"], r["kind"], r["holder"]) for r in group["references"]] == [("api.py", 8, "value_ref", "route")]
    # only the import line is left to the text match: imports are file-to-file edges, not references
    assert [(h["path"], h["line"]) for h in data["remainder"]["hits"]] == [("api.py", 1)]
    base = usages_data(ev, repo, "Base")["groups"][0]
    assert sorted((r["line"], r["kind"]) for r in base["references"] if r["path"] == "models.py") == [(5, "inherits")]
    assert [(r["line"], r["kind"]) for r in base["references"] if r["path"] == "api.py"] == [(13, "type_ref")]
    user = usages_data(ev, repo, "User")["groups"][0]
    assert [(r["line"], r["kind"], r["holder"]) for r in user["references"]] == [(8, "type_ref", "route")]
    assert "References, named without a call" in usages_report(ev, repo, "Base")
    # without the index there are no references to read: null, not an empty list
    default_code_graph_path(repo).rename(repo / ".aletheore" / "moved.db")
    try:
        assert usages_data(ev, repo, "get_db")["groups"][0]["references"] is None
    finally:
        (repo / ".aletheore" / "moved.db").rename(default_code_graph_path(repo))
