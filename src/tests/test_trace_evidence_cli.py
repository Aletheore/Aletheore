import json
from pathlib import Path

import pytest
import toon
from typer.testing import CliRunner

from aletheore.cli import QUERY_KIND_CHOICES, app

runner = CliRunner()


def _attr(k, v):
    return {"key": k, "value": {"intValue": str(v)} if isinstance(v, int) else {"stringValue": v}}


def _server_span(method, route, path, status=200):
    attrs = [_attr("http.request.method", method), _attr("url.path", path), _attr("http.response.status_code", status)]
    if route:
        attrs.append(_attr("http.route", route))
    return {"name": f"{method} {route or path}", "kind": 2, "startTimeUnixNano": "1000", "endTimeUnixNano": "2000", "attributes": attrs}


def _traces(path: Path, spans, service="demo") -> Path:
    doc = {"resourceSpans": [{"resource": {"attributes": [_attr("service.name", service)]},
                              "scopeSpans": [{"scope": {"name": "flask"}, "spans": spans}]}]}
    path.write_text(json.dumps(doc) + "\n")
    return path


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text(
        "from flask import Flask\napp = Flask(__name__)\n\n"
        "@app.get('/users/<int:user_id>')\ndef get_user(user_id):\n    return {}\n\n"
        "@app.get('/health')\ndef health():\n    return {}\n\n"
        "@app.post('/orders')\ndef create_order():\n    return {}\n"
    )
    result = runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities", "--no-check-licenses"])
    assert result.exit_code == 0, result.output
    return repo


def test_observed_is_a_listed_query_kind():
    assert "observed" in QUERY_KIND_CHOICES


def test_ingest_then_query_each_target_kind(repo, tmp_path):
    traces = _traces(tmp_path / "t.jsonl", [
        _server_span("GET", "/users/{user_id}", "/users/7"),
        _server_span("GET", "/users/{user_id}", "/users/8", 500),
        _server_span("GET", "/health", "/health"),
        _server_span("GET", "", "/nope", 404),
    ])
    out = runner.invoke(app, ["ingest-traces", str(traces), "--path", str(repo)])
    assert out.exit_code == 0, out.output
    assert "4 HTTP server spans" in out.output and "3 mapped" in out.output and "no_route_matched" in out.output
    stored_text = (repo / ".aletheore" / "otel-traces.json").read_text()
    assert json.loads(stored_text)["sources"] == ["t.jsonl"]
    assert str(tmp_path) not in stored_text  # no absolute paths in a file that may be shared

    # endpoint, written as a concrete path
    out = runner.invoke(app, ["query", "observed", "GET /users/7", "--path", str(repo)])
    assert out.exit_code == 0, out.output
    result = toon.decode(out.output)["result"]
    (match,) = result["matches"]
    assert (match["observed"], match["spans"], match["status_codes"]) == (True, 2, {"200": 1, "500": 1})

    # an endpoint nobody called is reported as not observed, with the not-dead-code caveat in the answer
    out = runner.invoke(app, ["query", "observed", "POST /orders", "--path", str(repo)])
    result = toon.decode(out.output)["result"]
    assert result["matches"][0]["observed"] is False and "not evidence the code is dead" in result["note"]

    # a symbol, by bare name and as FILE:NAME
    for target in ("get_user", "main.py:get_user"):
        out = runner.invoke(app, ["query", "observed", target, "--path", str(repo)])
        row = toon.decode(out.output)["result"]["matches"][0]
        assert (row["name"], row["observed"], row["spans"]) == ("get_user", True, 2), out.output

    # the whole picture
    out = runner.invoke(app, ["query", "observed", "--path", str(repo)])
    whole = toon.decode(out.output)["result"]
    assert (whole["endpoints_observed"], whole["endpoints_not_observed"]) == (2, 1)
    assert whole["unmapped_reasons"] == {"no_route_matched": 1}


def test_query_before_any_ingest_says_so(repo):
    out = runner.invoke(app, ["query", "observed", "--path", str(repo)])
    assert out.exit_code == 1
    assert "no traces ingested" in out.output


def test_unknown_target_is_an_error_with_a_pointer(repo, tmp_path):
    traces = _traces(tmp_path / "t.jsonl", [_server_span("GET", "/health", "/health")])
    assert runner.invoke(app, ["ingest-traces", str(traces), "--path", str(repo)]).exit_code == 0
    for target in ("GET /nowhere", "no_such_function"):
        out = runner.invoke(app, ["query", "observed", target, "--path", str(repo)])
        assert out.exit_code == 1 and "no " in out.output


def test_ingest_rejects_files_that_are_not_otlp(repo, tmp_path):
    bad = tmp_path / "metrics.json"
    bad.write_text(json.dumps({"resourceMetrics": []}))
    out = runner.invoke(app, ["ingest-traces", str(bad), "--path", str(repo)])
    assert out.exit_code == 1 and "no spans read" in out.output and "resourceSpans" in out.output
    assert not (repo / ".aletheore" / "otel-traces.json").exists()


def test_ingest_missing_file_and_unscanned_repo(repo, tmp_path):
    assert runner.invoke(app, ["ingest-traces", str(tmp_path / "missing.json"), "--path", str(repo)]).exit_code == 1
    traces = _traces(tmp_path / "t.jsonl", [_server_span("GET", "/health", "/health")])
    unscanned = tmp_path / "empty"
    unscanned.mkdir()
    out = runner.invoke(app, ["ingest-traces", str(traces), "--path", str(unscanned)])
    assert out.exit_code == 1 and "aletheore scan" in out.output


def test_second_ingest_replaces_the_first(repo, tmp_path):
    a = _traces(tmp_path / "a.jsonl", [_server_span("GET", "/health", "/health")])
    b = _traces(tmp_path / "b.jsonl", [_server_span("POST", "/orders", "/orders", 201)])
    runner.invoke(app, ["ingest-traces", str(a), "--path", str(repo)])
    runner.invoke(app, ["ingest-traces", str(b), "--path", str(repo)])
    stored = json.loads((repo / ".aletheore" / "otel-traces.json").read_text())
    assert [e["path"] for e in stored["endpoints"]] == ["/orders"]


def test_stale_observation_is_flagged_after_the_endpoint_is_removed(repo, tmp_path):
    traces = _traces(tmp_path / "t.jsonl", [_server_span("GET", "/health", "/health")])
    runner.invoke(app, ["ingest-traces", str(traces), "--path", str(repo)])
    (repo / "main.py").write_text("def other():\n    return 1\n")
    assert runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities", "--no-check-licenses"]).exit_code == 0
    out = runner.invoke(app, ["query", "observed", "--path", str(repo)])
    whole = toon.decode(out.output)["result"]
    assert whole["stale_in_traces"] == [{"method": "GET", "path": "/health", "file": "main.py"}]
    assert whole["endpoints_observed"] == 0


def test_corrupt_store_is_an_error_not_a_traceback(repo):
    (repo / ".aletheore").mkdir(exist_ok=True)
    (repo / ".aletheore" / "otel-traces.json").write_text("{broken")
    out = runner.invoke(app, ["query", "observed", "--path", str(repo)])
    assert out.exit_code == 1 and "unreadable" in out.output


def test_unreadable_files_are_reported_and_stored_by_name_only(repo, tmp_path):
    good = _traces(tmp_path / "good.jsonl", [_server_span("GET", "/health", "/health")])
    broken = tmp_path / "broken.json"
    broken.write_text("{ this is not json")
    out = runner.invoke(app, ["ingest-traces", str(tmp_path), "--path", str(repo)])
    assert out.exit_code == 0, out.output
    assert "could not read: broken.json" in out.output
    stored_text = (repo / ".aletheore" / "otel-traces.json").read_text()
    stored = json.loads(stored_text)
    assert stored["sources"] == [tmp_path.name]  # the directory's name, not its absolute path
    assert stored["read"]["unreadable_files"] == ["broken.json"]
    assert str(tmp_path) not in stored_text


def test_two_endpoints_with_the_same_method_path_and_file_are_told_apart_by_line(tmp_path):
    from aletheore.trace_evidence.query import find_observed

    stored = {"endpoints": [{"method": "GET", "path": "/items", "file": "r.py", "line": 10, "spans": 4}], "symbols": [], "spans": {}}
    evidence = {"repository": {"api_endpoints": {"endpoints": [
        {"method": "GET", "path": "/items", "file": "r.py", "line": 10, "handler": "a"},
        {"method": "GET", "path": "/items", "file": "r.py", "line": 20, "handler": "b"}]}, "modules": []}}
    rows = find_observed(stored, evidence, "GET /items")["matches"]
    assert [(r["line"], r["observed"], r["spans"]) for r in rows] == [(10, True, 4), (20, False, 0)]
    # a lone endpoint whose line shifted after an edit keeps its observation
    shifted = {"repository": {"api_endpoints": {"endpoints": [{"method": "GET", "path": "/items", "file": "r.py", "line": 14}]}, "modules": []}}
    (row,) = find_observed(stored, shifted, "GET /items")["matches"]
    assert row["observed"] and row["spans"] == 4


def test_endpoint_code_evidence_carries_observed_traffic_only_once_traces_are_ingested(repo, tmp_path):
    before = runner.invoke(app, ["query", "evidence-for-endpoint", "GET /health", "--path", str(repo)])
    assert before.exit_code == 0, before.output
    assert "observed_traffic" not in before.output
    traces = _traces(tmp_path / "t.jsonl", [_server_span("GET", "/health", "/health"), _server_span("GET", "/health", "/health", 500)])
    assert runner.invoke(app, ["ingest-traces", str(traces), "--path", str(repo)]).exit_code == 0
    after = runner.invoke(app, ["query", "evidence-for-endpoint", "GET /health", "--path", str(repo)])
    assert after.exit_code == 0, after.output
    traffic = json.loads(after.output)["observed_traffic"]
    assert (traffic["observed"], traffic["spans"], traffic["status_codes"]) == (True, 2, {"200": 1, "500": 1})


def test_ingest_traces_json_outputs_summary_counts_and_unreadable_files(repo, tmp_path):
    traces_dir = tmp_path / "traces"
    traces_dir.mkdir()
    _traces(traces_dir / "good.jsonl", [
        _server_span("GET", "/users/{user_id}", "/users/7"),
        _server_span("GET", "/health", "/health"),
        _server_span("GET", "", "/nope", 404),
    ])
    (traces_dir / "broken.json").write_text("{not json")

    out = runner.invoke(app, ["ingest-traces", str(traces_dir), "--path", str(repo), "--json"])

    assert out.exit_code == 0, out.output
    data = json.loads(out.output)
    assert data["read"]["spans"] == 3
    assert data["read"]["unreadable_files"] == ["broken.json"]
    assert data["spans"]["http_server"] == 3
    assert data["spans"]["mapped"] == 2
    assert data["spans"]["unmapped"] == 1
    assert data["endpoints_observed"] == 2
    assert data["symbols_observed"] == 2
    assert data["unmapped_reasons"] == {"no_route_matched": 1}
    assert "endpoints" not in data
    assert "symbols" not in data


def test_ingest_traces_json_rejects_listen_mode(repo):
    out = runner.invoke(app, ["ingest-traces", "--listen", "0", "--path", str(repo), "--json"])

    assert out.exit_code == 1
    assert "--json" in out.output
    assert "--listen" in out.output
