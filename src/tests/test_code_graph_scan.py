import json
from pathlib import Path
from unittest.mock import patch

import pytest

from aletheore.call_edges import store as call_store
from aletheore.code_graph.store import SQLiteCodeGraphStore, default_code_graph_path
from aletheore.evidence import scan_repository


def make(tmp_path: Path) -> Path:
    (tmp_path / "a.py").write_text("def f():\n    return 1\n\n\ndef g():\n    return f()\n")
    (tmp_path / "b.py").write_text("from a import f, g\n\n\ndef h():\n    f()\n    g()\n    f()\n")
    return tmp_path


def scan(repo: Path) -> dict:
    return scan_repository(repo, check_vulnerabilities=False, scan_git_history=False, check_licenses=False, map_endpoints=False,
                           map_schema=False, check_static_analysis=False, analyze_architecture=False, check_hotspots=False)


def strip(ev: dict) -> str:
    ev = json.loads(json.dumps(ev, default=str))
    ev.pop("scanned_at", None)
    return json.dumps(ev, sort_keys=True)


def test_map_call_graph_output_is_unchanged(tmp_path):
    repo = make(tmp_path)
    section, graph = call_store.build_call_section(repo, None)
    assert section == call_store.map_call_graph(repo, None)
    assert graph is not None and len(graph.edges) == section["stats"]["edges"]


def test_scan_writes_the_store(tmp_path):
    repo = make(tmp_path)
    scan(repo)
    s = SQLiteCodeGraphStore(default_code_graph_path(repo))
    try:
        assert {x.id for x in s.symbols_named("f")} == {"a.py::f"}
        assert s.counts()["edges"] >= 3
        assert s.meta().scanned_at
    finally:
        s.close()


def test_scan_evidence_is_identical_with_and_without_the_store(tmp_path, monkeypatch):
    repo = make(tmp_path)
    with_store = strip(scan(repo))
    monkeypatch.setenv("ALETHEORE_NO_CODE_GRAPH", "1")
    without = strip(scan(repo))
    assert with_store == without


def test_kill_switch_skips_the_write(tmp_path, monkeypatch):
    repo = make(tmp_path)
    monkeypatch.setenv("ALETHEORE_NO_CODE_GRAPH", "1")
    scan(repo)
    assert not default_code_graph_path(repo).exists()


def test_store_failure_does_not_fail_the_scan(tmp_path):
    repo = make(tmp_path)
    with patch("aletheore.code_graph.store.SQLiteCodeGraphStore.apply", side_effect=RuntimeError("disk")):
        ev = scan(repo)
    assert ev["repository"]["call_graph"]["checked"] is True


def test_rescan_unchanged_repo_writes_no_files(tmp_path):
    repo = make(tmp_path)
    scan(repo)
    from aletheore.code_graph import refresh

    results = []
    real = refresh.refresh_code_graph

    def spy(*a, **k):
        results.append(real(*a, **k))
        return results[-1]

    with patch.object(refresh, "refresh_code_graph", spy):
        scan(repo)
    assert results and results[-1].files_written == 0


def test_store_holds_more_edges_than_air_json_cap(tmp_path, monkeypatch):
    repo = make(tmp_path)
    monkeypatch.setattr(call_store, "MAX_STORED_EDGES", 2)
    ev = scan(repo)
    assert ev["repository"]["call_graph"]["truncated"] is True and len(ev["repository"]["call_graph"]["edges"]) == 2
    s = SQLiteCodeGraphStore(default_code_graph_path(repo))
    try:
        assert len(s.call_edges_into_files(["a.py", "b.py"])) == ev["repository"]["call_graph"]["stats"]["edges"] > 2
    finally:
        s.close()


def test_index_is_stamped_with_the_evidence_scan_time(tmp_path):
    repo = make(tmp_path)
    ev = scan(repo)
    s = SQLiteCodeGraphStore(default_code_graph_path(repo))
    try:
        assert s.meta().scanned_at == ev["scanned_at"]
    finally:
        s.close()


def test_rescans_keep_the_store_equal_to_the_call_graph(tmp_path):
    repo = make(tmp_path)
    (repo / "t.py").write_text("class T:\n    def get(self):\n        return 1\n\n\ndef get():\n    return 2\n")
    (repo / "u.py").write_text("from t import get\n\n\ndef use():\n    return get()\n")
    scan(repo)
    (repo / "t.py").write_text((repo / "t.py").read_text() + "\n\ndef extra():\n    return 3\n")
    ev = scan(repo)
    (repo / "a.py").write_text((repo / "a.py").read_text() + "\n\ndef more():\n    return f()\n")
    ev = scan(repo)
    s = SQLiteCodeGraphStore(default_code_graph_path(repo))
    try:
        assert len(s.call_edges_into_files(["a.py", "b.py", "t.py", "u.py"])) == ev["repository"]["call_graph"]["stats"]["edges"]
        assert [e.dst_id for e in s.edges_from(["u.py::use"])] == ["t.py::get"]
    finally:
        s.close()


def test_store_holds_every_field_air_json_holds_for_each_call_edge(tmp_path):
    repo = make(tmp_path)
    ev = scan(repo)
    from aletheore.call_edges.store import stored_edges

    want = {tuple(sorted(e.items())) for e in stored_edges(ev["repository"]["call_graph"])}
    s = SQLiteCodeGraphStore(default_code_graph_path(repo))
    try:
        got = {tuple(sorted(e.items())) for e in s.call_edges_into_files(["a.py", "b.py"])}
        summary = s.call_graph_summary()
    finally:
        s.close()
    assert got == want
    assert summary["checked"] is True and "edges" not in summary and "files" not in summary
    assert summary["languages"] == ev["repository"]["call_graph"]["languages"]
    assert summary["truncated"] is False


def test_summary_says_when_air_json_was_truncated_but_the_index_is_whole(tmp_path, monkeypatch):
    repo = make(tmp_path)
    monkeypatch.setattr(call_store, "MAX_STORED_EDGES", 2)
    scan(repo)
    s = SQLiteCodeGraphStore(default_code_graph_path(repo))
    try:
        assert s.call_graph_summary()["truncated"] is False and s.call_graph_summary()["air_json_truncated"] is True
    finally:
        s.close()


def test_store_holds_the_import_graph_exactly(tmp_path):
    repo = make(tmp_path)
    ev = scan(repo)
    s = SQLiteCodeGraphStore(default_code_graph_path(repo))
    try:
        got = s.import_graph()
        # a language with only import edges is not a language with call edges
        assert s.edges_by_language() == {"python": s.counts()["edges"] - sum(len(v["imports"]) for v in got.values())}
    finally:
        s.close()
    for m in ev["repository"]["modules"]:
        assert got.get(m["path"], {"imports": [], "imported_by": []}) == {"imports": m["imports"], "imported_by": m["imported_by"]}
