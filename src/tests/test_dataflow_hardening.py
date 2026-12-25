import json
import os
from unittest.mock import patch

import pytest

from aletheore.dataflow_evidence import DataflowError, import_sarif, query_dataflow


def _log(tmp_path, body):
    path = tmp_path / "x.sarif"
    path.write_text(json.dumps(body))
    return path


@pytest.mark.parametrize("runs", [
    [{"tool": "not-a-dict", "results": []}],
    [{"tool": {"driver": {"rules": "nope"}}, "results": "nope"}],
    [{"tool": {"driver": {"name": "t"}}, "results": [{"codeFlows": "nope"}]}],
    [{"tool": {"driver": {"name": "t"}}, "results": [{"codeFlows": [{"threadFlows": [{"locations": [5, None]}]}]}]}],
])
def test_odd_shapes_are_skipped_or_reported_never_a_crash(tmp_path, runs):
    repo = tmp_path / "repo"
    repo.mkdir()
    try:
        import_sarif(_log(tmp_path, {"version": "2.1.0", "runs": runs}), repo)
    except DataflowError:
        pass


def test_deeply_nested_json_is_a_clean_error(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "deep.sarif"
    path.write_text("[" * 100_000 + "]" * 100_000)
    with pytest.raises(DataflowError):
        import_sarif(path, repo)


@pytest.mark.skipif(os.name == "nt", reason="symlinks")
def test_a_symlinked_aletheore_folder_is_not_written_through(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (repo / ".aletheore").symlink_to(elsewhere)
    with pytest.raises(DataflowError, match="link"):
        import_sarif(_log(tmp_path, {"version": "2.1.0", "runs": []}), repo)
    assert list(elsewhere.iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="symlinks")
def test_a_symlinked_output_file_is_not_replaced(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".aletheore").mkdir(parents=True)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    (repo / ".aletheore" / "dataflow.json").symlink_to(victim)
    with pytest.raises(DataflowError):
        import_sarif(_log(tmp_path, {"version": "2.1.0", "runs": []}), repo)
    assert victim.read_text() == "keep"


def test_query_dataflow_combines_native_scan_graph_and_sarif_paths_without_engine_labels(tmp_path):
    repo = tmp_path / "repo"
    store = repo / ".aletheore"
    store.mkdir(parents=True)
    imported_path = {
        "tool": "Semgrep", "rule_id": "sql-injection", "source": {"file": "web.py", "line": 4},
        "hops": [], "sink": {"file": "db.py", "line": 9}, "evidence_type": "static",
    }
    (store / "dataflow.json").write_text(json.dumps({
        "schema_version": 1, "tools": ["Semgrep"], "paths": [imported_path],
        "coverage": {"paths_imported": 1},
    }), encoding="utf-8")
    (store / "air.json").write_text("{}", encoding="utf-8")
    graph_path = {
        "tool": "internal_graph", "rule_id": "python-graph-cross-file-sql-injection",
        "category": "request-input-to-sql", "source": {"file": "routes.py", "line": 2},
        "hops": [{"file": "service.py", "line": 6, "bindings_complete": True, "bindings": [
            {"parameter": "query", "status": "exact", "rule": "positional", "argument": "raw"}]}],
        "sink": {"file": "db.py", "line": 7},
        "evidence_type": "graph_taint", "guard": {"status": "unknown", "checks": []},
    }
    similar_line_path = {
        **graph_path, "rule_id": "python-graph-cross-file-sql-line-70",
        "sink": {"file": "db.py", "line": 70},
    }
    evidence = {"security": {"static_analysis": {"dataflow_paths": [graph_path, similar_line_path]}}}
    with patch("aletheore.evidence.load_evidence", return_value=evidence):
        result = query_dataflow(repo)
        filtered = query_dataflow(repo, "db.py:7")
        from typer.testing import CliRunner
        from aletheore.cli import app

        cli_result = CliRunner().invoke(app, ["query-dataflow", "--path", str(repo)])

    assert result["tools"] == ["Aletheore"]
    assert result["origins"] == ["scan_graph", "sarif_import"]
    assert result["coverage"]["scan_graph_paths"] == 2
    assert result["coverage"]["sarif_paths"] == 1
    assert {path["origin"] for path in result["paths"]} == {"scan_graph", "sarif_import"}
    assert {path["tool"] for path in result["paths"]} == {"Aletheore"}
    assert [path["rule_id"] for path in filtered["paths"]] == [graph_path["rule_id"]]
    assert filtered["paths"][0]["guard"]["status"] == "unknown"
    assert cli_result.exit_code == 0
    assert "Aletheore:python-graph-cross-file-sql-injection" in cli_result.output
    assert "Guard proof: unknown" in cli_result.output
    assert "service.py:6 binds raw -> query [exact]" in cli_result.output
    assert "Semgrep" not in cli_result.output
