import json
from pathlib import Path

import pytest

from aletheore.code_graph.store import default_code_graph_path
from aletheore.mcp_server import build_server, read_evidence
from tests.test_code_graph_scan import make, scan
from tests.test_mcp_server import tool_result_body


def _scanned(tmp_path: Path) -> Path:
    repo = make(tmp_path)
    ev = scan(repo)
    (repo / ".aletheore").mkdir(exist_ok=True)
    (repo / ".aletheore" / "air.json").write_text(json.dumps(ev, default=str))
    return repo


def test_read_evidence_takes_imports_and_calls_from_the_index_of_the_same_scan(tmp_path):
    repo = _scanned(tmp_path)
    air = json.loads((repo / ".aletheore" / "air.json").read_text())
    for m in air["repository"]["modules"]:
        m["imports"], m["imported_by"] = [], []
    air["repository"]["call_graph"]["edges"] = []
    (repo / ".aletheore" / "air.json").write_text(json.dumps(air))
    ev = read_evidence(repo)
    assert any(m["imports"] for m in ev["repository"]["modules"])
    assert ev["repository"]["call_graph"]["edges"] == []  # the call graph is rebuilt only when a tool asks for it
    assert read_evidence(repo, calls=True)["repository"]["call_graph"]["edges"]


def test_read_evidence_follows_a_new_index_and_the_kill_switch(tmp_path, monkeypatch):
    repo = _scanned(tmp_path)
    first = read_evidence(repo)
    assert read_evidence(repo) is first  # cached while nothing changed
    monkeypatch.setenv("ALETHEORE_NO_CODE_GRAPH_READS", "1")
    assert read_evidence(repo) is not first
    monkeypatch.delenv("ALETHEORE_NO_CODE_GRAPH_READS")
    default_code_graph_path(repo).unlink()
    assert read_evidence(repo)["repository"]["call_graph"]["edges"]  # back to air.json, unchanged


@pytest.mark.asyncio
async def test_aletheore_explain_answers_from_the_index(tmp_path):
    repo = _scanned(tmp_path)
    server = build_server(repo)
    body = tool_result_body(await server.call_tool("aletheore_explain", {"symbol": "a.py:g"}))["result"]
    assert body["symbol"]["id"] == "a.py::g" and body["callees"]["total"] == 1 and body["callers"]["total"] == 1


@pytest.mark.asyncio
async def test_aletheore_explain_lists_definitions_for_an_ambiguous_name_and_says_when_there_is_no_index(tmp_path):
    repo = _scanned(tmp_path)
    (repo / "c.py").write_text("def f():\n    return 2\n")
    scan_ev = scan(repo)
    (repo / ".aletheore" / "air.json").write_text(json.dumps(scan_ev, default=str))
    server = build_server(repo)
    amb = tool_result_body(await server.call_tool("aletheore_explain", {"symbol": "f"}))["result"]
    assert sorted(d["id"] for d in amb["definitions"]) == ["a.py::f", "c.py::f"]
    default_code_graph_path(repo).unlink()
    gone = tool_result_body(await server.call_tool("aletheore_explain", {"symbol": "a.py:g"}))["result"]
    assert "aletheore scan" in gone["error"]


@pytest.mark.asyncio
async def test_aletheore_explain_says_when_the_index_is_older_than_the_last_scan(tmp_path):
    repo = _scanned(tmp_path)
    air = json.loads((repo / ".aletheore" / "air.json").read_text())
    air["scanned_at"] = "2099-01-01T00:00:00+00:00"  # a later scan whose index refresh did not happen
    (repo / ".aletheore" / "air.json").write_text(json.dumps(air))
    server = build_server(repo)
    body = tool_result_body(await server.call_tool("aletheore_explain", {"symbol": "a.py:g"}))["result"]
    assert body["stale"] is True and "older" in body["stale_reason"]


@pytest.mark.asyncio
async def test_aletheore_explain_on_an_empty_index_says_to_scan(tmp_path):
    repo = _scanned(tmp_path)
    import sqlite3
    c = sqlite3.connect(default_code_graph_path(repo))
    c.execute("DELETE FROM code_meta WHERE key NOT IN ('schema_version')")
    c.commit(); c.close()
    server = build_server(repo)
    body = tool_result_body(await server.call_tool("aletheore_explain", {"symbol": "a.py:g"}))["result"]
    assert "aletheore scan" in body["error"]


def _strip(r):
    return {k: v for k, v in r.items() if k not in ("source",)}


@pytest.mark.asyncio
@pytest.mark.parametrize("args", [{"file": "a.py"}, {"file": "a.py", "symbol": "g"}, {"file": "a.py", "symbol": "f", "direction": "callers"},
                                  {"file": "a.py", "symbol": "g", "direction": "callees", "limit": 1}, {"file": "nope.py"}])
async def test_aletheore_calls_from_the_index_equals_the_air_json_answer(tmp_path, monkeypatch, args):
    repo = _scanned(tmp_path)
    server = build_server(repo)
    via = tool_result_body(await server.call_tool("aletheore_calls", args))["result"]
    monkeypatch.setenv("ALETHEORE_NO_CODE_GRAPH_READS", "1")
    plain = tool_result_body(await build_server(repo).call_tool("aletheore_calls", args))["result"]
    assert _strip(via) == _strip(plain)
    monkeypatch.delenv("ALETHEORE_NO_CODE_GRAPH_READS")
    assert via["source"].startswith("scan")


def test_calls_do_not_load_the_whole_evidence_when_the_index_serves_them(tmp_path, monkeypatch):
    import asyncio

    import aletheore.mcp_server as m

    repo = _scanned(tmp_path)
    loaded = []
    monkeypatch.setattr(m, "read_evidence", lambda *a: loaded.append(a) or {})
    r = asyncio.run(build_server(repo).call_tool("aletheore_calls", {"file": "a.py", "symbol": "g"}))
    body = tool_result_body(r)["result"]
    assert body["total_callees"] == 1 and body["source"].startswith("scan") and loaded == []


def _count_call_graph_rebuilds(monkeypatch) -> list:
    from aletheore.code_graph.store import SQLiteCodeGraphStore

    real = SQLiteCodeGraphStore.call_graph_section
    rebuilds: list = []
    monkeypatch.setattr(SQLiteCodeGraphStore, "call_graph_section", lambda self: rebuilds.append(1) or real(self))
    return rebuilds


def test_read_evidence_rebuilds_the_call_graph_only_when_asked_and_once_per_scan(tmp_path, monkeypatch):
    from aletheore.code_graph.source import evidence_on_index
    from aletheore.evidence import load_evidence_file

    repo = _scanned(tmp_path)
    rebuilds = _count_call_graph_rebuilds(monkeypatch)
    plain = read_evidence(repo)
    assert rebuilds == []
    air = load_evidence_file(repo / ".aletheore" / "air.json")
    assert plain["repository"]["call_graph"] == air["repository"]["call_graph"]
    with_calls = read_evidence(repo, calls=True)
    assert len(rebuilds) == 1
    assert read_evidence(repo, calls=True) is with_calls and read_evidence(repo) is plain and len(rebuilds) == 1
    # the lazy pair gives exactly what the eager read gave
    eager = evidence_on_index(load_evidence_file(repo / ".aletheore" / "air.json"), repo, calls=True, sections=True)
    assert json.dumps(with_calls, sort_keys=True, default=str) == json.dumps(eager, sort_keys=True, default=str)
    assert {k: v for k, v in with_calls["repository"].items() if k != "call_graph"} == {
        k: v for k, v in plain["repository"].items() if k != "call_graph"}


def test_lazy_call_graph_follows_the_kill_switch_and_a_missing_index(tmp_path, monkeypatch):
    repo = _scanned(tmp_path)
    air = json.loads((repo / ".aletheore" / "air.json").read_text())
    air["repository"]["call_graph"]["edges"] = []
    (repo / ".aletheore" / "air.json").write_text(json.dumps(air))
    assert read_evidence(repo, calls=True)["repository"]["call_graph"]["edges"]  # from the index
    monkeypatch.setenv("ALETHEORE_NO_CODE_GRAPH_READS", "1")
    assert read_evidence(repo, calls=True)["repository"]["call_graph"]["edges"] == []  # air.json, as written
    monkeypatch.delenv("ALETHEORE_NO_CODE_GRAPH_READS")
    default_code_graph_path(repo).unlink()
    assert read_evidence(repo, calls=True)["repository"]["call_graph"]["edges"] == []


@pytest.mark.asyncio
async def test_tools_that_do_not_walk_calls_skip_the_call_graph_rebuild(tmp_path, monkeypatch):
    repo = _scanned(tmp_path)
    rebuilds = _count_call_graph_rebuilds(monkeypatch)
    server = build_server(repo)
    await server.call_tool("aletheore_overview", {})
    await server.call_tool("aletheore_imports", {"target": "b.py"})
    await server.call_tool("aletheore_ask", {"question": "what does b.py import", "target": "b.py"})
    assert rebuilds == []
    await server.call_tool("aletheore_ask", {"question": "which tests cover this file", "target": "a.py"})
    assert len(rebuilds) == 1
    await server.call_tool("aletheore_change_impact", {"target": "a.py:f"})
    assert len(rebuilds) == 1  # rebuilt once, then cached
