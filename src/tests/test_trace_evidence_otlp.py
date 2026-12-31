import json

from aletheore.trace_evidence.otlp import ReadReport, flatten_attributes, read_spans


def _export(spans, service="svc", scope="lib"):
    return {"resourceSpans": [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]},
        "scopeSpans": [{"scope": {"name": scope}, "spans": spans}],
    }]}


def _span(attrs, kind=2, name="GET /x", start="100", end="200"):
    return {"name": name, "kind": kind, "startTimeUnixNano": start, "endTimeUnixNano": end,
            "attributes": [{"key": k, "value": v} for k, v in attrs.items()]}


S = lambda v: {"stringValue": v}  # noqa: E731
I = lambda v: {"intValue": str(v)}  # noqa: E741,E731


def test_typed_attribute_values_flatten():
    attrs = flatten_attributes([
        {"key": "a", "value": {"stringValue": "x"}}, {"key": "b", "value": {"intValue": "5"}},
        {"key": "c", "value": {"doubleValue": 1.5}}, {"key": "d", "value": {"boolValue": True}},
        {"key": "e", "value": {"arrayValue": {"values": [{"stringValue": "p"}, {"intValue": "2"}]}}},
        {"key": "f", "value": {"intValue": "not-a-number"}}, {"value": {"stringValue": "no key"}},
    ])
    assert attrs == {"a": "x", "b": 5, "c": 1.5, "d": True, "e": ["p", 2], "f": None}


def test_stable_semconv_server_span(tmp_path):
    f = tmp_path / "t.json"
    f.write_text(json.dumps(_export([_span({
        "http.request.method": S("get"), "http.route": S("/users/{id}"), "url.path": S("/users/7"),
        "http.response.status_code": I(200)})])))
    (span,) = read_spans([f])
    assert (span.method, span.route, span.path, span.status, span.is_http_server) == ("GET", "/users/{id}", "/users/7", 200, True)
    assert (span.service, span.scope, span.start_ns, span.end_ns) == ("svc", "lib", 100, 200)


def test_old_semconv_server_span_uses_target_without_query(tmp_path):
    f = tmp_path / "t.json"
    f.write_text(json.dumps(_export([_span({
        "http.method": S("POST"), "http.target": S("/orders?x=1"), "http.status_code": I(201)}, kind="SPAN_KIND_SERVER")])))
    (span,) = read_spans([f])
    assert (span.method, span.path, span.status, span.is_server) == ("POST", "/orders", 201, True)


def test_path_falls_back_to_full_url(tmp_path):
    f = tmp_path / "t.json"
    f.write_text(json.dumps(_export([_span({"http.method": S("GET"), "http.url": S("http://h:80/a/b?q=1")})])))
    (span,) = read_spans([f])
    assert span.path == "/a/b"


def test_non_server_and_non_http_spans_are_not_http_server(tmp_path):
    f = tmp_path / "t.json"
    f.write_text(json.dumps(_export([
        _span({"http.method": S("GET")}, kind=3),  # CLIENT
        _span({"rpc.system": S("grpc")}, kind=2),  # server, no HTTP method
        _span({"http.method": S("_OTHER")}, kind=2),
    ])))
    spans = list(read_spans([f]))
    assert [s.is_http_server for s in spans] == [False, False, False]


def test_code_attributes_including_qualified_function_name(tmp_path):
    f = tmp_path / "t.json"
    f.write_text(json.dumps(_export([
        _span({"code.function": S("show"), "code.namespace": S("UsersController")}, kind=1),
        _span({"code.function.name": S("app.users.get_user"), "code.file.path": S("app/users.py")}, kind=1),
    ])))
    a, b = read_spans([f])
    assert (a.code_function, a.code_namespace) == ("show", "UsersController")
    assert (b.code_function, b.code_namespace, b.code_filepath) == ("get_user", "app.users", "app/users.py")


def test_ndjson_pretty_document_and_directory(tmp_path):
    one = _export([_span({"http.method": S("GET"), "http.route": S("/a")})])
    (tmp_path / "lines.jsonl").write_text(json.dumps(one) + "\n\n" + json.dumps(one) + "\n")
    (tmp_path / "pretty.json").write_text(json.dumps(one, indent=2))
    (tmp_path / "ignored.txt").write_text("not read")
    report = ReadReport()
    spans = list(read_spans([tmp_path], report))
    assert len(spans) == 3
    assert (report.files, report.exports, report.spans) == (2, 3, 3)


def test_bad_lines_are_counted_not_fatal(tmp_path):
    good = json.dumps(_export([_span({"http.method": S("GET")})]))
    f = tmp_path / "t.jsonl"
    f.write_text(good + "\n{not json\n[1, 2]\n" + good + "\n")
    report = ReadReport()
    assert len(list(read_spans([f], report))) == 2
    assert report.skipped_lines == 2


def test_file_that_is_not_otlp_is_reported(tmp_path):
    (tmp_path / "metrics.json").write_text(json.dumps({"resourceMetrics": []}))
    (tmp_path / "garbage.json").write_text("this is not json at all")
    report = ReadReport()
    assert list(read_spans([tmp_path], report)) == []
    assert len(report.not_otlp_json) == 1 and len(report.unreadable_files) == 1


def test_snake_case_keys_are_accepted(tmp_path):
    f = tmp_path / "t.json"
    f.write_text(json.dumps({"resource_spans": [{"scope_spans": [{"spans": [
        {"name": "x", "kind": 2, "attributes": [{"key": "http.method", "value": {"string_value": "GET"}}]}]}]}]}))
    (span,) = read_spans([f])
    assert span.method == "GET" and span.is_http_server


def test_one_malformed_url_does_not_stop_the_ingest(tmp_path):
    f = tmp_path / "t.json"
    f.write_text(json.dumps(_export([
        _span({"http.method": S("GET"), "http.url": S("http://[::1")}),
        _span({"http.method": S("GET"), "http.route": S("/ok"), "url.path": S("/ok")}),
    ])))
    bad, good = read_spans([f])
    assert bad.path == "" and good.path == "/ok"


def test_ndjson_with_leading_blank_lines_and_a_bom_is_still_ndjson(tmp_path):
    export = json.dumps(_export([_span({"http.method": S("GET")})]))
    f = tmp_path / "t.jsonl"
    f.write_text("﻿\n\n" + export + "\n" + export + "\n", encoding="utf-8")
    report = ReadReport()
    assert len(list(read_spans([f], report))) == 2
    assert report.unreadable_files == []


# --- binary protobuf -------------------------------------------------------------------------------------------

from pathlib import Path as _P

from aletheore.trace_evidence.protobuf import decode_export

_FIXTURE = _P(__file__).parent / "data" / "otlp_traces.pb"  # written by the real opentelemetry-proto encoder


def test_a_protobuf_export_written_by_the_real_encoder_reads_like_json():
    report = ReadReport()
    spans = list(read_spans([_FIXTURE], report))
    server, db = spans
    assert (server.method, server.route, server.path, server.status) == ("GET", "/users/{id}", "/users/7", 200)
    assert (server.service, server.scope, server.is_server) == ("orders", "demo.http", True)
    assert (server.code_function, server.code_filepath) == ("get_user", "app.py")
    assert (server.start_ns, server.end_ns) == (1_700_000_000_000_000_000, 1_700_000_000_050_000_000)
    assert not db.is_http_server
    assert (report.exports, report.spans, report.unreadable_files) == (1, 2, [])


def test_protobuf_attribute_types_decode():
    doc = decode_export(_FIXTURE.read_bytes())
    attrs = flatten_attributes(doc["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"])
    assert attrs["ratio"] == 0.5 and attrs["flag"] is True and attrs["neg"] == -5 and attrs["http.response.status_code"] == 200


def test_malformed_protobuf_is_unreadable_not_guessed(tmp_path):
    good = _FIXTURE.read_bytes()
    for name, data in {"truncated.pb": good[:-7], "garbage.pb": b"\xff\xff\xff\xff\xff\xff\xff\xff\xff\xff\xff", "empty.pb": b"", "other.binpb": b"\x08\x01"}.items():
        f = tmp_path / name
        f.write_bytes(data)
        report = ReadReport()
        assert list(read_spans([f], report)) == [], name
        assert report.unreadable_files == [str(f)], name


def test_a_directory_picks_up_protobuf_files(tmp_path):
    (tmp_path / "a.pb").write_bytes(_FIXTURE.read_bytes())
    assert len(list(read_spans([tmp_path]))) == 2


def test_trace_parent_ids_and_exception_types_are_read_without_messages(tmp_path):
    f = tmp_path / "events.json"
    raw = _span({"code.function": S("work"), "code.filepath": S("app.py")})
    raw.update({"traceId": "a" * 32, "spanId": "b" * 16, "parentSpanId": "c" * 16,
                "events": [{"name": "exception", "attributes": [
                    {"key": "exception.type", "value": S("ValueError")},
                    {"key": "exception.message", "value": S("password-secret")},
                    {"key": "exception.stacktrace", "value": S("private stack")},
                ]}]})
    f.write_text(json.dumps(_export([raw])))
    (span,) = read_spans([f])
    assert (span.trace_id, span.span_id, span.parent_span_id) == ("a" * 32, "b" * 16, "c" * 16)
    assert span.exception_types == ["ValueError"]
    assert "password-secret" not in repr(span) and "private stack" not in repr(span)


def _vint(value):
    out = bytearray()
    while value > 127:
        out.append((value & 127) | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def _bytes_field(number, value):
    return _vint((number << 3) | 2) + _vint(len(value)) + value


def test_protobuf_parent_ids_and_exception_type_are_decoded_without_payload(tmp_path):
    value = _bytes_field(1, b"ValueError")
    attribute = _bytes_field(1, b"exception.type") + _bytes_field(2, value)
    event = _bytes_field(2, b"exception") + _bytes_field(3, attribute)
    span = (_bytes_field(1, bytes.fromhex("a" * 32)) + _bytes_field(2, bytes.fromhex("b" * 16))
            + _bytes_field(4, bytes.fromhex("c" * 16)) + _bytes_field(11, event))
    scope_spans = _bytes_field(2, span)
    resource_spans = _bytes_field(2, scope_spans)
    path = tmp_path / "parent_exception.pb"
    path.write_bytes(_bytes_field(1, resource_spans))
    (decoded,) = read_spans([path])
    assert (decoded.trace_id, decoded.span_id, decoded.parent_span_id) == ("a" * 32, "b" * 16, "c" * 16)
    assert decoded.exception_types == ["ValueError"]


def test_multiline_otlp_json_with_utf8_bom_is_decoded(tmp_path):
    f = tmp_path / "pretty_bom.json"
    pretty = json.dumps(_export([_span({"http.method": S("GET"), "http.route": S("/ok")})]), indent=2)
    f.write_bytes(b"\xef\xbb\xbf" + pretty.encode("utf-8"))
    report = ReadReport()
    spans = list(read_spans([f], report))
    assert len(spans) == 1
    assert spans[0].method == "GET" and spans[0].route == "/ok"
    assert report.unreadable_files == []


def test_malformed_otlp_structures_and_non_string_code_function_are_safe(tmp_path):
    f = tmp_path / "malformed.json"
    doc = {
        "resourceSpans": [
            "bad",
            {"resource": "bad", "scopeSpans": "bad"},
            {"resource": {"attributes": []}, "scopeSpans": [
                "bad",
                {"scope": 123, "spans": "bad"},
                {"scope": {"name": "ok"}, "spans": [
                    _span({"http.method": S("GET"), "http.status_code": {"boolValue": True}, "code.function.name": {"boolValue": True}}),
                ]},
            ]},
        ]
    }
    f.write_text(json.dumps(doc), encoding="utf-8")
    (span,) = read_spans([f])
    assert span.method == "GET"
    assert span.status is None
    assert span.code_function == "True"


def test_otlp_value_rejects_bool_int_and_non_list_array():
    from aletheore.trace_evidence.otlp import _value

    assert _value({"intValue": True}) is None
    assert _value({"int_value": False}) is None
    assert _value({"arrayValue": {"values": "abc"}}) == []
