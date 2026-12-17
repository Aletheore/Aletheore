import inspect
import tempfile
from pathlib import Path

from aletheore.code_graph.mcp_coverage import MCP_COVERAGE, READS_CALL_GRAPH
from aletheore.mcp_server import build_server
from tests.test_mcp_server import make_repo_with_evidence


def _tools():
    repo = make_repo_with_evidence(Path(tempfile.mkdtemp()))
    server = build_server(repo, profile="full", allow=frozenset({"exec", "external", "network", "write"}))
    return {t.name: t for t in server._tool_manager.list_tools()}


def test_every_registered_tool_has_a_decision_and_none_is_stale():
    names = set(_tools())
    assert names - set(MCP_COVERAGE) == set(), "undecided tools: add them to code_graph/mcp_coverage.py"
    assert set(MCP_COVERAGE) - names == set(), "stale entries"


def test_the_decision_matches_what_the_tool_code_does():
    for name, tool in _tools().items():
        entry = MCP_COVERAGE[name]
        try:
            body = inspect.getsource(tool.fn)
        except (OSError, TypeError):
            body = ""
        reads_evidence = "read_evidence" in body
        if entry["status"] in ("index-fed", "air-json"):
            assert reads_evidence, f"{name} is marked as reading evidence but does not call read_evidence"
        if entry["status"] == "index-direct":
            assert "SQLiteCodeGraphStore" in body or "calls_from_index" in body, f"{name} is marked direct but uses no index query"
        if entry["status"] in ("not-graph", "history"):
            assert not reads_evidence, f"{name} is marked {entry['status']} but now calls read_evidence: decide its status again"
        if entry["status"] in ("air-json",) and entry["step"] is None:
            assert entry["note"], f"{name} is left on air.json without a reason"


def test_only_the_tools_that_walk_calls_ask_for_the_call_graph():
    tools = _tools()
    assert READS_CALL_GRAPH <= set(tools), "stale entries in READS_CALL_GRAPH"
    for name, tool in tools.items():
        try:
            body = inspect.getsource(tool.fn)
        except (OSError, TypeError):
            body = ""
        asks = "read_evidence(repo_path, calls=True)" in body
        assert asks == (name in READS_CALL_GRAPH), f"{name}: calls=True and READS_CALL_GRAPH disagree"


def test_nothing_in_the_server_reads_the_scan_file_around_the_index_reader():
    import aletheore.mcp_server as m

    src = inspect.getsource(m)
    # the one reader, and the snapshot comparison in aletheore_changes (older scans: history, not the current index)
    assert src.count("load_evidence_file(") == 2  # read_evidence, and the snapshots
