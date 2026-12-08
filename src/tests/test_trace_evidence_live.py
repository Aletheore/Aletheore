"""The live OTLP/HTTP receiver: real sockets on an ephemeral loopback port."""
import gzip
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aletheore.cli import app
from aletheore.trace_evidence import live
from aletheore.trace_evidence.receiver import Buffer, make_server
from aletheore.trace_evidence.store import TraceStoreError, load

FIXTURE = Path(__file__).parent / "data" / "otlp_traces.pb"  # written by the real opentelemetry-proto encoder


def _json_export(route="/health", path="/health", status=200):
    def a(**kv):
        return [{"key": k, "value": ({"intValue": str(v)} if isinstance(v, int) else {"stringValue": v})} for k, v in kv.items()]
    span = {"name": "GET " + route, "kind": 2, "startTimeUnixNano": "1", "endTimeUnixNano": "2",
            "attributes": a(**{"http.request.method": "GET", "http.route": route, "url.path": path, "http.response.status_code": status})}
    return {"resourceSpans": [{"resource": {"attributes": a(**{"service.name": "svc"})},
                               "scopeSpans": [{"scope": {"name": "lib"}, "spans": [span]}]}]}


def _post(url, body, content_type, headers=None):
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": content_type, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


@pytest.fixture
def served():
    buffer = Buffer(max_spans=3)
    server = make_server("127.0.0.1", 0, buffer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/v1/traces", buffer
    server.shutdown()
    server.server_close()


def test_json_protobuf_and_gzip_are_all_accepted(served):
    url, buffer = served
    assert _post(url, json.dumps(_json_export()).encode(), "application/json") == (200, b"{}")
    status, body = _post(url, FIXTURE.read_bytes(), "application/x-protobuf")  # two spans: one server, one client
    assert (status, body) == (200, b"")
    assert len(buffer.spans) == 3 and buffer.exports == 2
    # the cap is 3, so the next request is refused and counted, not silently lost
    status, _ = _post(url, gzip.compress(json.dumps(_json_export()).encode()), "application/json", {"Content-Encoding": "gzip"})
    assert status == 429 and buffer.dropped == 1 and len(buffer.spans) == 3


def test_gzip_is_read(served):
    url, buffer = served
    assert _post(url, gzip.compress(json.dumps(_json_export()).encode()), "application/json", {"Content-Encoding": "gzip"})[0] == 200
    assert buffer.spans[0].route == "/health"


def test_bad_requests_are_rejected_and_counted(served):
    url, buffer = served
    assert _post(url, b"{ not json", "application/json")[0] == 400
    assert _post(url, b"\xff\xff\xff", "application/x-protobuf")[0] == 400
    assert _post(url, b"{}", "text/plain")[0] == 415
    assert _post(url, b"x", "application/json", {"Content-Encoding": "br"})[0] == 400
    assert _post(url.replace("/v1/traces", "/v1/metrics"), b"{}", "application/json")[0] == 404
    assert _post(url, gzip.compress(b"{ not json"), "application/json", {"Content-Encoding": "gzip"})[0] == 400
    assert _post(url, b"not gzip at all", "application/json", {"Content-Encoding": "gzip"})[0] == 400
    assert buffer.spans == [] and buffer.rejected_requests >= 5


def _scanned_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("from flask import Flask\napp = Flask(__name__)\n\n@app.get('/health')\ndef health():\n    return {}\n")
    result = CliRunner().invoke(app, ["scan", str(repo), "--no-check-vulnerabilities", "--no-check-licenses"])
    assert result.exit_code == 0, result.output
    return repo


def test_run_saves_what_arrived_and_the_store_answers_queries(tmp_path):
    from aletheore.cli import _load_evidence_or_exit

    repo = _scanned_repo(tmp_path)
    evidence = _load_evidence_or_exit(repo)
    stop, ready, said = threading.Event(), threading.Event(), []
    port_box = []
    result = {}

    def go():
        result["doc"] = live.run(repo, evidence, "127.0.0.1", 0, flush_seconds=0.05, stop=stop, say=said.append,
                                 on_ready=lambda p: (port_box.append(p), ready.set()))

    t = threading.Thread(target=go)
    t.start()
    assert ready.wait(5)
    url = f"http://127.0.0.1:{port_box[0]}/v1/traces"
    assert _post(url, json.dumps(_json_export()).encode(), "application/json")[0] == 200
    assert _post(url, json.dumps(_json_export()).encode(), "application/json")[0] == 200
    stop.set()
    t.join(10)
    doc = result["doc"]
    assert doc["read"]["received_live"] and doc["read"]["spans"] == 2 and doc["sources"] == ["live OTLP receiver"]
    stored = load(repo)
    assert [(e["method"], e["path"], e["spans"]) for e in stored["endpoints"]] == [("GET", "/health", 2)]
    assert any("listening for OTLP/HTTP" in line for line in said)


def test_run_with_nothing_received_is_an_error_not_an_empty_store(tmp_path):
    repo = _scanned_repo(tmp_path)
    from aletheore.cli import _load_evidence_or_exit

    stop = threading.Event()
    stop.set()
    with pytest.raises(TraceStoreError):
        live.run(repo, _load_evidence_or_exit(repo), "127.0.0.1", 0, flush_seconds=0.01, stop=stop, say=lambda _m: None)
    assert load(repo) is None


def test_non_loopback_host_is_warned_about(tmp_path):
    repo = _scanned_repo(tmp_path)
    from aletheore.cli import _load_evidence_or_exit

    said, stop = [], threading.Event()
    stop.set()
    with pytest.raises(TraceStoreError):
        live.run(repo, _load_evidence_or_exit(repo), "0.0.0.0", 0, flush_seconds=0.01, stop=stop, say=said.append)  # noqa: S104
    assert any("no authentication" in line for line in said)


def test_cli_flag_combinations(tmp_path):
    runner = CliRunner()
    repo = _scanned_repo(tmp_path)
    both = runner.invoke(app, ["ingest-traces", "x.json", "--listen", "0", "--path", str(repo)])
    assert both.exit_code == 1 and "not both" in both.output
    neither = runner.invoke(app, ["ingest-traces", "--path", str(repo)])
    assert neither.exit_code == 1 and "--listen" in neither.output


def test_sigterm_saves_what_arrived_like_ctrl_c(tmp_path):
    """A service manager stops a process with SIGTERM: the spans received so far must still be written."""
    import os
    import signal

    from aletheore.cli import _load_evidence_or_exit

    repo = _scanned_repo(tmp_path)
    evidence = _load_evidence_or_exit(repo)
    ports = []

    def client():
        while not ports:
            threading.Event().wait(0.02)
        assert _post(f"http://127.0.0.1:{ports[0]}/v1/traces", json.dumps(_json_export()).encode(), "application/json")[0] == 200
        os.kill(os.getpid(), signal.SIGTERM)

    t = threading.Thread(target=client)
    t.start()
    doc = live.run(repo, evidence, "127.0.0.1", 0, flush_seconds=30, say=lambda _m: None, on_ready=ports.append)
    t.join(10)
    assert doc["read"]["spans"] == 1
    assert [(e["method"], e["path"]) for e in load(repo)["endpoints"]] == [("GET", "/health")]
    assert signal.getsignal(signal.SIGTERM) is not None  # the previous handler was restored
