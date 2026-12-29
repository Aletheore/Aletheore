"""The live OTLP/HTTP receiver: real sockets on an ephemeral loopback port."""
import gzip
import json
import sys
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


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(SIGTERM) hard-terminates a Windows process; ctrl-c is the way to stop it there")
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


def _raw(port, request: bytes, timeout=3, half_close=False):
    import socket

    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as s:
        try:
            s.sendall(request)
            if half_close:
                s.shutdown(socket.SHUT_WR)  # the client is done sending: a body that is still short is truncated
        except (BrokenPipeError, ConnectionResetError):
            pass  # the server already answered and hung up
        s.settimeout(timeout)
        return s.recv(4096).split(b"\r\n", 1)[0]


def test_a_negative_or_garbage_content_length_is_a_400_not_a_hang(served):
    url, buffer = served
    port = int(url.split(":")[2].split("/")[0])
    head = b"POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
    assert b"400" in _raw(port, head + b"Content-Length: -1\r\n\r\n")
    assert b"400" in _raw(port, head + b"Content-Length: abc\r\n\r\n")
    assert buffer.spans == []


def test_a_chunked_body_is_read(served):
    url, buffer = served
    port = int(url.split(":")[2].split("/")[0])
    body = json.dumps(_json_export()).encode()
    half = len(body) // 2
    chunks = b"".join(b"%x\r\n%s\r\n" % (len(c), c) for c in (body[:half], body[half:])) + b"0\r\n\r\n"
    head = b"POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"
    assert b"200" in _raw(port, head + chunks)
    assert len(buffer.spans) == 1
    assert b"400" in _raw(port, head + b"zz\r\n")  # an invalid chunk size


def test_a_body_that_parses_but_is_not_an_export_gets_a_400_not_a_dropped_connection(served):
    url, buffer = served
    assert _post(url, b"[" * 100000 + b"]" * 100000, "application/json")[0] == 400  # RecursionError in the JSON parser
    assert _post(url, json.dumps({"resourceSpans": [{"scopeSpans": [{"spans": ["not a span", {"attributes": 5}]}]}]}).encode(), "application/json")[0] in (200, 400)
    assert _post(url, json.dumps({"resourceSpans": 7}).encode(), "application/json")[0] in (200, 400)
    assert _post(url, json.dumps(_json_export()).encode(), "application/json")[0] == 200  # still serving


def test_the_receiver_binds_ipv6_loopback():
    import socket

    if not socket.has_ipv6:
        pytest.skip("no IPv6")
    try:
        server = make_server("::1", 0, Buffer())
    except OSError:
        pytest.skip("IPv6 loopback unavailable here")
    server.server_close()
    assert server.address_family == socket.AF_INET6


def test_a_flush_interval_of_zero_is_refused(tmp_path):
    repo = _scanned_repo(tmp_path)
    from aletheore.cli import _load_evidence_or_exit

    with pytest.raises(ValueError):
        live.run(repo, _load_evidence_or_exit(repo), "127.0.0.1", 0, flush_seconds=0, stop=threading.Event(), say=lambda _m: None)
    out = CliRunner().invoke(app, ["ingest-traces", "--listen", "0", "--flush-seconds", "0", "--path", str(repo)])
    assert out.exit_code == 1 and "greater than zero" in out.output


@pytest.mark.parametrize("port", ["-1", "70000"])
def test_out_of_range_listen_port_is_refused(tmp_path, port):
    repo = _scanned_repo(tmp_path)
    out = CliRunner().invoke(app, ["ingest-traces", "--listen", port, "--path", str(repo)])
    assert out.exit_code == 1
    assert isinstance(out.exception, SystemExit)
    assert "error: --listen must be between 0 and 65535" in out.output


def test_refusals_after_the_last_save_still_reach_the_stored_count(tmp_path):
    from aletheore.cli import _load_evidence_or_exit

    repo = _scanned_repo(tmp_path)
    evidence = _load_evidence_or_exit(repo)
    stop, ports, result = threading.Event(), [], {}

    def go():
        result["doc"] = live.run(repo, evidence, "127.0.0.1", 0, flush_seconds=0.05, stop=stop, say=lambda _m: None,
                                 on_ready=ports.append, max_spans=1)

    t = threading.Thread(target=go)
    t.start()
    while not ports:
        threading.Event().wait(0.02)
    url = f"http://127.0.0.1:{ports[0]}/v1/traces"
    assert _post(url, json.dumps(_json_export()).encode(), "application/json")[0] == 200
    threading.Event().wait(0.3)  # the first span is saved
    assert _post(url, json.dumps(_json_export()).encode(), "application/json")[0] == 429
    stop.set()
    t.join(10)
    assert load(repo)["read"]["dropped_over_cap"] == 1


def test_endless_chunk_trailers_are_a_400_not_a_stuck_thread(served):
    url, buffer = served
    port = int(url.split(":")[2].split("/")[0])
    head = b"POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"
    assert b"400" in _raw(port, head + b"0\r\n" + b"X-Trailer: 1\r\n" * 500, half_close=True)
    assert b"400" in _raw(port, head + b"0\r\nX-Trailer: 1\r\n", half_close=True)  # connection ends before the blank line
    assert buffer.spans == []


def test_truncated_bodies_and_a_missing_chunk_crlf_are_rejected(served):
    url, buffer = served
    port = int(url.split(":")[2].split("/")[0])
    body = json.dumps(_json_export()).encode()
    head = b"POST /v1/traces HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
    assert b"400" in _raw(port, head + b"Content-Length: %d\r\n\r\n" % (len(body) + 50) + body, half_close=True)  # fewer bytes than promised
    chunked = head + b"Transfer-Encoding: chunked\r\n\r\n"
    assert b"400" in _raw(port, chunked + b"%x\r\n%sXX0\r\n\r\n" % (len(body), body), half_close=True)  # no CRLF after the chunk
    assert b"400" in _raw(port, chunked + b"%x\r\n%s" % (len(body) + 10, body), half_close=True)  # chunk cut short
    assert buffer.spans == []


def test_the_address_family_follows_what_the_host_resolves_to(monkeypatch):
    import socket

    from aletheore.trace_evidence import receiver

    monkeypatch.setattr(receiver.socket, "getaddrinfo", lambda *a, **k: [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 0, 0, 0))])
    assert receiver._family("ipv6-only.example", 4318) == socket.AF_INET6  # no colon in the name, still IPv6

    def fail(*a, **k):
        raise socket.gaierror("no such host")

    monkeypatch.setattr(receiver.socket, "getaddrinfo", fail)
    assert receiver._family("::1", 4318) == socket.AF_INET6
    assert receiver._family("nowhere.invalid", 4318) == socket.AF_INET


def test_a_name_resolving_to_both_families_binds_ipv4(monkeypatch):
    import socket

    from aletheore.trace_evidence import receiver

    both = [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 0, 0, 0)), (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
    monkeypatch.setattr(receiver.socket, "getaddrinfo", lambda *a, **k: both)
    assert receiver._family("localhost", 4318) == socket.AF_INET


def test_receiver_refuses_a_foreign_host_header_and_oversized_exports():
    import http.client
    import json
    import threading

    from aletheore.trace_evidence import receiver

    buf = receiver.Buffer()
    server = receiver.make_server("127.0.0.1", 0, buf)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request("POST", "/v1/traces", b"{}", {"Content-Type": "application/json", "Host": "evil.example"})
        assert c.getresponse().status == 403
        spans = [{"traceId": "a" * 32, "spanId": "b" * 16, "name": "s"}] * (receiver.MAX_SPANS_PER_REQUEST + 1)
        body = json.dumps({"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}).encode()
        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request("POST", "/v1/traces", body, {"Content-Type": "application/json"})
        assert c.getresponse().status == 413
    finally:
        server.shutdown()


def test_receiver_rejects_truncated_gzip_and_handles_concatenated_members_and_header_whitespace():
    import gzip
    import http.client
    import threading

    from aletheore.trace_evidence import receiver

    payload = json.dumps(_json_export()).encode()
    compressed = gzip.compress(payload)
    truncated = compressed[:-4]

    half = len(payload) // 2
    concatenated = gzip.compress(payload[:half]) + gzip.compress(payload[half:])

    buf = receiver.Buffer()
    server = receiver.make_server("127.0.0.1", 0, buf)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request("POST", "/v1/traces", truncated, {"Content-Type": "application/json", "Content-Encoding": "gzip"})
        assert c.getresponse().status == 400

        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request("POST", "/v1/traces", concatenated, {"Content-Type": "application/json", "Content-Encoding": " gzip "})
        assert c.getresponse().status == 200
        assert len(buf.spans) == 1
    finally:
        server.shutdown()


def test_many_small_gzip_members_decompress_in_linear_time():
    import gzip
    import os
    import time

    from aletheore.trace_evidence import receiver

    large = os.urandom(10_000)          # one member spanning several input pieces
    body = gzip.compress(large) + gzip.compress(b"") * 300_000 + gzip.compress(b"end")
    start = time.monotonic()
    assert receiver._decompress_gzip(body) == large + b"end"
    assert time.monotonic() - start < 5


def test_decompress_gzip_allows_trailing_nul_padding_after_member_but_rejects_all_nuls():
    import gzip
    import zlib

    from aletheore.trace_evidence import receiver

    assert receiver._decompress_gzip(gzip.compress(b"hello") + b"\x00\x00\x00") == b"hello"
    assert receiver._decompress_gzip(gzip.compress(b"a") + b"\x00\x00" + gzip.compress(b"b")) == b"ab"
    with pytest.raises(zlib.error):
        receiver._decompress_gzip(b"\x00\x00\x00")


@pytest.mark.parametrize("bad_flush", [float("nan"), float("inf"), True, -1.0])
def test_run_rejects_non_finite_bool_and_negative_flush_seconds(tmp_path, bad_flush):
    with pytest.raises(ValueError, match="greater than zero"):
        live.run(tmp_path, {}, "127.0.0.1", 0, flush_seconds=bad_flush, stop=threading.Event(), say=lambda _m: None)
