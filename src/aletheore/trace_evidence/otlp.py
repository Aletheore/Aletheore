"""Reads OTLP JSON trace exports into flat spans."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator
from urllib.parse import urlsplit

from .protobuf import decode_export

_SERVER_KINDS = {2, "2", "SPAN_KIND_SERVER", "SERVER"}
_SUFFIXES = {".json", ".jsonl", ".ndjson", ".pb", ".binpb"}
_PROTOBUF_SUFFIXES = {".pb", ".binpb"}


@dataclass
class Span:
    name: str = ""
    kind: str = ""
    is_server: bool = False
    service: str = ""
    scope: str = ""
    method: str = ""
    route: str = ""
    path: str = ""
    status: int | None = None
    start_ns: int | None = None
    end_ns: int | None = None
    code_function: str = ""
    code_namespace: str = ""
    code_filepath: str = ""
    trace_id: str = ""
    span_id: str = ""
    parent_span_id: str = ""
    exception_types: list[str] = field(default_factory=list)

    @property
    def is_http_server(self) -> bool:
        return self.is_server and bool(self.method)


@dataclass
class ReadReport:
    files: int = 0
    exports: int = 0
    spans: int = 0
    skipped_lines: int = 0
    unreadable_files: list[str] = field(default_factory=list)
    not_otlp_json: list[str] = field(default_factory=list)


def _value(v: dict):
    if not isinstance(v, dict):
        return None
    for key in ("stringValue", "string_value"):
        if key in v:
            return v[key]
    for key in ("intValue", "int_value"):
        if key in v:
            raw = v[key]
            if isinstance(raw, bool):
                return None
            try:
                return int(raw)
            except (TypeError, ValueError):
                return None
    for key in ("doubleValue", "double_value"):
        if key in v:
            return v[key]
    for key in ("boolValue", "bool_value"):
        if key in v:
            return v[key]
    arr = v.get("arrayValue") or v.get("array_value")
    if isinstance(arr, dict):
        values = arr.get("values")
        return [_value(x) for x in values] if isinstance(values, list) else []
    return None


def flatten_attributes(attrs) -> dict:
    out = {}
    for item in attrs or []:
        if isinstance(item, dict) and "key" in item:
            out[item["key"]] = _value(item.get("value") or {})
    return out


def _int(v) -> int | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _path_of(attrs: dict) -> str:
    for key in ("url.path", "http.target", "http.path"):
        value = attrs.get(key)
        if isinstance(value, str) and value:
            return value.split("?", 1)[0].split("#", 1)[0]
    for key in ("url.full", "http.url"):
        value = attrs.get(key)
        if isinstance(value, str) and value:
            try:
                return urlsplit(value).path
            except ValueError:  # e.g. "http://[::1": one bad span must not stop the ingest
                return ""
    return ""



def _trace_id(value) -> str:
    """Keep only standard hexadecimal OTLP IDs; never retain arbitrary exporter values."""
    if not isinstance(value, str):
        return ""
    value = value.lower()
    return value if value and len(value) <= 64 and all(c in "0123456789abcdef" for c in value) else ""


def _exception_types(events) -> list[str]:
    """Return exception class names only; event messages and stack traces may contain secrets."""
    found = []
    for event in events or []:
        if not isinstance(event, dict):
            continue
        attrs = flatten_attributes(event.get("attributes"))
        if str(event.get("name") or "").lower() == "exception" or "exception.type" in attrs:
            value = attrs.get("exception.type")
            if isinstance(value, str) and value:
                found.append(value[:256])
            else:
                found.append("unknown")
        if len(found) >= 100:
            break
    return found


def _span(raw: dict, resource: dict, scope: str) -> Span:
    attrs = flatten_attributes(raw.get("attributes"))
    method = attrs.get("http.request.method") or attrs.get("http.method") or ""
    status = _int(attrs.get("http.response.status_code", attrs.get("http.status_code")))
    # `code.function` (older) and `code.function.name` (stable) may hold a qualified name.
    function = attrs.get("code.function.name") or attrs.get("code.function") or ""
    namespace = attrs.get("code.namespace") or ""
    if isinstance(function, str) and "." in function and not namespace and attrs.get("code.function.name"):
        namespace, _, function = function.rpartition(".")
    return Span(
        name=raw.get("name") or "",
        kind=str(raw.get("kind", "")),
        is_server=raw.get("kind") in _SERVER_KINDS,
        service=str(resource.get("service.name") or ""),
        scope=scope,
        method=str(method).upper() if method and method != "_OTHER" else "",
        route=str(attrs.get("http.route") or ""),
        path=_path_of(attrs),
        status=status,
        start_ns=_int(raw.get("startTimeUnixNano", raw.get("start_time_unix_nano"))),
        end_ns=_int(raw.get("endTimeUnixNano", raw.get("end_time_unix_nano"))),
        code_function=str(function),
        code_namespace=str(namespace),
        code_filepath=str(attrs.get("code.filepath") or attrs.get("code.file.path") or ""),
        trace_id=_trace_id(raw.get("traceId", raw.get("trace_id"))),
        span_id=_trace_id(raw.get("spanId", raw.get("span_id"))),
        parent_span_id=_trace_id(raw.get("parentSpanId", raw.get("parent_span_id"))),
        exception_types=_exception_types(raw.get("events")),
    )


def _spans_of_export(doc: dict) -> Iterator[Span]:
    resource_spans = doc.get("resourceSpans") or doc.get("resource_spans") or []
    if not isinstance(resource_spans, list):
        return
    for rs in resource_spans:
        if not isinstance(rs, dict):
            continue
        raw_resource = rs.get("resource")
        resource = flatten_attributes(raw_resource.get("attributes") if isinstance(raw_resource, dict) else None)
        scope_spans = rs.get("scopeSpans") or rs.get("scope_spans") or rs.get("instrumentationLibrarySpans") or []
        if not isinstance(scope_spans, list):
            continue
        for ss in scope_spans:
            if not isinstance(ss, dict):
                continue
            raw_scope = ss.get("scope") or ss.get("instrumentationLibrary")
            scope = raw_scope.get("name") or "" if isinstance(raw_scope, dict) else ""
            raw_spans = ss.get("spans") or []
            if not isinstance(raw_spans, list):
                continue
            for raw in raw_spans:
                if isinstance(raw, dict):
                    yield _span(raw, resource, scope)


def _documents(path: Path, report: ReadReport) -> Iterator[dict]:
    """One export per line when the file is NDJSON, otherwise the whole file as one document. A `.pb` or `.binpb` file
    is one binary protobuf export."""
    if path.suffix.lower() in _PROTOBUF_SUFFIXES:
        try:
            yield decode_export(path.read_bytes())
        except ValueError:
            report.unreadable_files.append(str(path))
        return
    with path.open(encoding="utf-8-sig", errors="replace") as fh:
        first = fh.readline()
        while first and not first.strip():  # a leading blank line does not make the file one document
            first = fh.readline()
        try:
            doc = json.loads(first) if first.strip() else None
        except ValueError:
            doc = None
        if isinstance(doc, dict):
            yield doc
            for line in fh:
                if not line.strip():
                    continue
                try:
                    more = json.loads(line)
                except ValueError:
                    report.skipped_lines += 1
                    continue
                if isinstance(more, dict):
                    yield more
                else:
                    report.skipped_lines += 1
            return
    # A pretty-printed single document (or a file that is not JSON at all).
    try:
        whole = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
    except ValueError:
        report.unreadable_files.append(str(path))
        return
    if isinstance(whole, list):
        yield from (d for d in whole if isinstance(d, dict))
    elif isinstance(whole, dict):
        yield whole


def _files(paths: list[Path]) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        if p.is_dir():
            out.extend(sorted(f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in _SUFFIXES))
        else:
            out.append(p)
    return out


def read_spans(paths: list[Path], report: ReadReport | None = None) -> Iterator[Span]:
    """Every span in the given OTLP JSON files or directories. `report` fills in as the iterator is consumed."""
    report = report if report is not None else ReadReport()
    for path in _files(paths):
        report.files += 1
        found_resource_spans = False
        try:
            for doc in _documents(path, report):
                if "resourceSpans" in doc or "resource_spans" in doc:
                    found_resource_spans = True
                    report.exports += 1
                    for span in _spans_of_export(doc):
                        report.spans += 1
                        yield span
        except OSError:
            report.unreadable_files.append(str(path))
            continue
        if not found_resource_spans and str(path) not in report.unreadable_files:
            report.not_otlp_json.append(str(path))
