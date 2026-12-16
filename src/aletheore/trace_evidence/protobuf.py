"""Reads one binary OTLP trace export (an `ExportTraceServiceRequest`) into the same dict shape as OTLP JSON.

Hand-written wire-format reader so the CLI needs no protobuf dependency. Only the fields spans are mapped from are
decoded (resource and scope names, span name, kind, times, attributes); everything else is skipped by wire type.
A file is one message: this does not read length-delimited streams. Malformed input raises ValueError and the caller
reports the file as unreadable rather than guessing at part of it.
"""
from __future__ import annotations

import threading

import struct

_MAX_DEPTH = 8


def _varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if pos >= len(buf) or shift > 63:
            raise ValueError("truncated or oversized varint")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7


MAX_FIELDS = 3_000_000  # fields decoded for one export; a few KB of nested empty messages must not become gigabytes of dicts
_budget = threading.local()


def _fields(buf: bytes):
    """(field number, wire type, value) for each field; length-delimited values are bytes."""
    pos = 0
    while pos < len(buf):
        tag, pos = _varint(buf, pos)
        number, wire = tag >> 3, tag & 7
        if number == 0:
            raise ValueError("field number 0")
        if wire == 0:
            value, pos = _varint(buf, pos)
        elif wire == 1:
            if pos + 8 > len(buf):
                raise ValueError("truncated fixed64")
            value, pos = buf[pos : pos + 8], pos + 8
        elif wire == 2:
            length, pos = _varint(buf, pos)
            if pos + length > len(buf):
                raise ValueError("truncated length-delimited field")
            value, pos = buf[pos : pos + length], pos + length
        elif wire == 5:
            if pos + 4 > len(buf):
                raise ValueError("truncated fixed32")
            value, pos = buf[pos : pos + 4], pos + 4
        else:
            raise ValueError(f"unsupported wire type {wire}")
        _budget.left = getattr(_budget, "left", MAX_FIELDS) - 1
        if _budget.left < 0:
            raise OverflowError("export has too many fields")
        yield number, wire, value


def _signed(v: int) -> int:
    return v - (1 << 64) if v >= 1 << 63 else v


def _text(b: bytes) -> str:
    return b.decode("utf-8", errors="replace")


def _any_value(buf: bytes, depth: int) -> dict:
    out: dict = {}
    for number, wire, value in _fields(buf):
        if number == 1 and wire == 2:
            out = {"stringValue": _text(value)}
        elif number == 2 and wire == 0:
            out = {"boolValue": bool(value)}
        elif number == 3 and wire == 0:
            out = {"intValue": str(_signed(value))}
        elif number == 4 and wire == 1:
            out = {"doubleValue": struct.unpack("<d", value)[0]}
        elif number == 5 and wire == 2 and depth < _MAX_DEPTH:
            out = {"arrayValue": {"values": [_any_value(v, depth + 1) for n, w, v in _fields(value) if n == 1 and w == 2]}}
        elif number == 6 and wire == 2 and depth < _MAX_DEPTH:
            out = {"kvlistValue": {"values": [_key_value(v, depth + 1) for n, w, v in _fields(value) if n == 1 and w == 2]}}
    return out


def _key_value(buf: bytes, depth: int = 0) -> dict:
    key, value = "", {}
    for number, wire, v in _fields(buf):
        if number == 1 and wire == 2:
            key = _text(v)
        elif number == 2 and wire == 2:
            value = _any_value(v, depth)
    return {"key": key, "value": value}


def _attributes(items: list[bytes]) -> list[dict]:
    return [_key_value(b) for b in items]


def _event(buf: bytes) -> dict:
    event = {}
    attrs = []
    for number, wire, value in _fields(buf):
        if number == 2 and wire == 2:
            event["name"] = _text(value)
        elif number == 3 and wire == 2:
            attrs.append(value)
    event["attributes"] = _attributes(attrs)
    return event


def _span(buf: bytes) -> dict:
    span: dict = {"kind": 0}
    attrs: list[bytes] = []
    events: list[bytes] = []
    for number, wire, value in _fields(buf):
        if number == 1 and wire == 2:
            span["traceId"] = value.hex()
        elif number == 2 and wire == 2:
            span["spanId"] = value.hex()
        elif number == 4 and wire == 2:
            span["parentSpanId"] = value.hex()
        elif number == 5 and wire == 2:
            span["name"] = _text(value)
        elif number == 6 and wire == 0:
            span["kind"] = value
        elif number == 7 and wire == 1:
            span["startTimeUnixNano"] = str(struct.unpack("<Q", value)[0])
        elif number == 8 and wire == 1:
            span["endTimeUnixNano"] = str(struct.unpack("<Q", value)[0])
        elif number == 9 and wire == 2:
            attrs.append(value)
        elif number == 11 and wire == 2:
            events.append(value)
    span["attributes"] = _attributes(attrs)
    span["events"] = [_event(event) for event in events]
    return span


def _scope_spans(buf: bytes) -> dict:
    scope, spans = {}, []
    for number, wire, value in _fields(buf):
        if number == 1 and wire == 2:
            scope = {"name": next((_text(v) for n, w, v in _fields(value) if n == 1 and w == 2), "")}
        elif number == 2 and wire == 2:
            spans.append(_span(value))
    return {"scope": scope, "spans": spans}


def _resource_spans(buf: bytes) -> dict:
    resource_attrs: list[bytes] = []
    scopes = []
    for number, wire, value in _fields(buf):
        if number == 1 and wire == 2:
            resource_attrs = [v for n, w, v in _fields(value) if n == 1 and w == 2]
        elif number == 2 and wire == 2:
            scopes.append(_scope_spans(value))
    return {"resource": {"attributes": _attributes(resource_attrs)}, "scopeSpans": scopes}


def decode_export(data: bytes) -> dict:
    """The export as an OTLP-JSON-shaped dict. Raises ValueError when `data` is not an OTLP trace export."""
    _budget.left = MAX_FIELDS
    resource_spans = [_resource_spans(v) for n, w, v in _fields(data) if n == 1 and w == 2]
    if not resource_spans:
        raise ValueError("no resource_spans: not an OTLP trace export")
    return {"resourceSpans": resource_spans}
