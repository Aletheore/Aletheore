import json
from pathlib import Path

from typer.testing import CliRunner

from aletheore.cli import app
from tests.test_code_graph_scan import make, scan

runner = CliRunner()


def scanned(tmp_path: Path) -> Path:
    repo = make(tmp_path)
    (repo / "c.py").write_text("def f():\n    return 2\n")
    ev = scan(repo)
    (repo / ".aletheore").mkdir(exist_ok=True)
    (repo / ".aletheore" / "air.json").write_text(json.dumps(ev, default=str))
    return repo


def test_explain_prints_definition_and_counts(tmp_path):
    repo = scanned(tmp_path)
    r = runner.invoke(app, ["explain", "a.py:g", str(repo)])
    assert r.exit_code == 0, r.output
    assert "a.py::g" in r.output and "Callers" in r.output and "Callees" in r.output


def test_path_prints_hops_and_weakest(tmp_path):
    repo = scanned(tmp_path)
    r = runner.invoke(app, ["path", "h", "a.py:f", str(repo)])
    assert r.exit_code == 0, r.output
    assert "b.py::h" in r.output and "a.py::f" in r.output and "Weakest hop" in r.output


def test_no_path_is_an_answer(tmp_path):
    repo = scanned(tmp_path)
    r = runner.invoke(app, ["path", "a.py:f", "h", str(repo)])
    assert r.exit_code == 0 and "No path" in r.output


def test_ambiguous_name_exits_1_and_lists_definitions(tmp_path):
    repo = scanned(tmp_path)
    r = runner.invoke(app, ["explain", "f", str(repo)])
    assert r.exit_code == 1
    assert "a.py::f" in r.output and "c.py::f" in r.output


def test_missing_index_message_once(tmp_path):
    (tmp_path / "x.py").write_text("def f():\n    pass\n")
    r = runner.invoke(app, ["explain", "f", str(tmp_path)])
    assert r.exit_code == 1
    assert r.output.count("aletheore scan") == 1


def test_stale_index_warns(tmp_path):
    repo = scanned(tmp_path)
    ev = repo / ".aletheore" / "air.json"
    data = json.loads(ev.read_text())
    data["scanned_at"] = "2099-01-01T00:00:00+00:00"
    ev.write_text(json.dumps(data))
    r = runner.invoke(app, ["explain", "a.py:g", str(repo)])
    assert r.exit_code == 0 and "warning" in r.output


def test_json_output_is_the_query_dict(tmp_path):
    repo = scanned(tmp_path)
    r = runner.invoke(app, ["neighbors", "a.py:g", str(repo), "--depth", "1", "--down", "--json"])
    assert r.exit_code == 0, r.output
    d = json.loads(r.stdout)
    assert d["symbol"] == "a.py::g" and d["levels"][0]["nodes"][0]["id"] == "a.py::f"


def test_commands_listed_in_help(tmp_path):
    out = runner.invoke(app, ["--help"]).output
    for c in ("explain", "path", "neighbors"):
        assert c in out


def test_path_and_neighbors_reject_non_positive_bounds(tmp_path):
    repo = scanned(tmp_path)
    for args in (
        ["path", "h", "a.py:f", str(repo), "--max-hops", "0"],
        ["path", "h", "a.py:f", str(repo), "--max-hops", "-1"],
        ["neighbors", "a.py:g", str(repo), "--depth", "0"],
        ["neighbors", "a.py:g", str(repo), "--depth", "-2"],
    ):
        res = runner.invoke(app, args)
        assert res.exit_code != 0, f"expected non-zero exit for {args}: {res.output}"
        assert "No path" not in res.output
        assert "nothing within that range" not in res.output
