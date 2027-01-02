"""A small OTLP/HTTP trace receiver, so an exporter can be pointed at Aletheore instead of collecting files first.

Accepts `POST /v1/traces` as OTLP JSON or binary protobuf (optionally gzip-compressed) and keeps the spans in memory until
the caller asks for them. It binds to the loopback interface unless told otherwise, has no authentication, and is a
development tool: it is not a collector (no batching to a backend, no retries, no TLS). The span buffer is capped; spans past
the cap are refused with 429 and counted, never silently dropped.
"""
from __future__ import annotations

import gzip
import ipaddress
import json
import re
import socket
import threading
import zlib
from itertools import islice
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .otlp import Span, _spans_of_export
from .protobuf import decode_export

MAX_BODY_BYTES = 16 * 1024 * 1024
MAX_SPANS = 250_000
MAX_SPANS_PER_REQUEST = 50_000  # spans are counted while decoding, so a small compressed body cannot expand into millions
MAX_CONCURRENT_REQUESTS = 4  # decoding is CPU- and memory-heavy; more than this at once is refused with 503
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}


class Buffer:
    """Thread-safe span buffer with a cap."""

    def __init__(self, max_spans: int = MAX_SPANS):
        self.max_spans = max_spans
        self.spans: list[Span] = []
        self.exports = 0
        self.dropped = 0
        self.rejected_requests = 0
        self._lock = threading.Lock()

    def add(self, spans: list[Span]) -> bool:
        with self._lock:
            if len(self.spans) + len(spans) > self.max_spans:
                self.dropped += len(spans)
                return False
            self.spans.extend(spans)
            self.exports += 1
            return True

    def snapshot(self) -> tuple[list[Span], int, int]:
        with self._lock:
            return list(self.spans), self.exports, self.dropped


MAX_TRAILER_LINES = 100
MAX_LINE = 1024
READ_TIMEOUT_SECONDS = 30  # a client that stalls mid-body must not hold a handler thread forever


def _read_chunked(handler: BaseHTTPRequestHandler) -> bytes:
    """A `Transfer-Encoding: chunked` body (the Node exporter sends one), with the same size cap."""
    out = bytearray()
    while True:
        size_line = handler.rfile.readline(MAX_LINE).split(b";", 1)[0].strip()
        try:
            size = int(size_line, 16)
        except ValueError as exc:
            raise ValueError("invalid chunk size") from exc
        if size < 0:
            raise ValueError("invalid chunk size")
        if size == 0:
            for _ in range(MAX_TRAILER_LINES):  # optional trailers, up to the blank line
                line = handler.rfile.readline(MAX_LINE)
                if not line:
                    raise ValueError("chunked body ended before its final blank line")
                if not line.strip():
                    return bytes(out)
            raise ValueError("too many chunked trailer lines")
        if len(out) + size > MAX_BODY_BYTES:
            raise OverflowError("request body too large")
        chunk = handler.rfile.read(size)
        if len(chunk) != size or handler.rfile.readline(4) != b"\r\n":
            raise ValueError("truncated or malformed chunk")
        out += chunk


_NUL_PADDING = re.compile(rb"\x00*")


def _decompress_gzip(data: bytes) -> bytes:
    """Decompress one or more concatenated gzip members up to MAX_BODY_BYTES."""
    out = bytearray()
    view = memoryview(data)
    pos = 0
    while pos < len(view):
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        # Fed in small pieces: `unused_data` is a copy of what follows a member, so handing over the whole rest of the
        # body each time would be quadratic in the number of members.
        while not decoder.eof:
            if pos >= len(view):
                raise ValueError("truncated gzip stream")
            piece = view[pos:pos + 1024]
            out += decoder.decompress(piece, MAX_BODY_BYTES + 1 - len(out))
            pos += len(piece)
            if len(out) > MAX_BODY_BYTES or decoder.unconsumed_tail:
                raise OverflowError("decompressed body too large")
        pos -= len(decoder.unused_data)
        pos = _NUL_PADDING.match(view, pos).end()  # zero padding after a complete member; no Python loop per byte
    return bytes(out)


def _read_body(handler: BaseHTTPRequestHandler) -> bytes:
    if "chunked" in (handler.headers.get("Transfer-Encoding") or "").lower():
        body = _read_chunked(handler)
    else:
        raw = handler.headers.get("Content-Length")
        try:
            length = int(raw) if raw is not None else 0
        except ValueError as exc:
            raise ValueError("invalid Content-Length") from exc
        if length < 0:
            raise ValueError("invalid Content-Length")  # read(-1) would wait for the connection to close
        if length > MAX_BODY_BYTES:
            raise OverflowError("request body too large")
        body = handler.rfile.read(length)
        if len(body) != length:
            raise ValueError("request body shorter than its Content-Length")
    encoding = (handler.headers.get("Content-Encoding") or "").strip().lower()
    if encoding in ("gzip", "x-gzip"):
        body = _decompress_gzip(body)
    elif encoding not in ("", "identity"):
        raise ValueError(f"unsupported Content-Encoding {encoding!r}")
    return body


def _family(host: str, port: int) -> int:
    """The address family the host name (or literal) resolves to, so an IPv6-only name or `localhost` binds as it should."""
    try:
        families = [info[0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)]
        # A name that resolves to both (`localhost`) binds IPv4: that is what exporters configured with 127.0.0.1 or a
        # bare `localhost` URL reach first. Pass `::1` explicitly for IPv6.
        return socket.AF_INET if socket.AF_INET in families else families[0]
    except socket.gaierror:
        return socket.AF_INET6 if ":" in host else socket.AF_INET


def _host_allowed(header: str | None, bound_host: str) -> bool:
    """A page in the user's browser can be made to resolve its own name to 127.0.0.1 (DNS rebinding) and post here; the
    Host header it sends then names that page, not this machine. Only checked when bound to a loopback address."""
    if bound_host not in ("127.0.0.1", "localhost", "::1"):
        return True
    name = (header or "").rsplit(":", 1)[0] if not (header or "").endswith("]") else (header or "")
    name = name.lower()
    if name in _LOCAL_HOSTS or "." not in name:  # `localhost`, a container's short name, a bare label
        return True
    try:
        ipaddress.ip_address(name)  # a literal address cannot be a rebinding page's name
        return True
    except ValueError:
        return False  # a dotted domain name: the kind a rebinding page uses


def make_server(host: str, port: int, buffer: Buffer) -> ThreadingHTTPServer:
    slots = threading.BoundedSemaphore(MAX_CONCURRENT_REQUESTS)

    class Handler(BaseHTTPRequestHandler):
        timeout = READ_TIMEOUT_SECONDS

        def log_message(self, *args):  # quiet: the CLI prints its own summary
            return

        def _reply(self, code: int, body: bytes = b"", content_type: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):  # noqa: N802 - http.server API
            if not _host_allowed(self.headers.get("Host"), host):
                return self._reply(403, b'{"error":"unexpected Host header"}')
            if not slots.acquire(blocking=False):
                return self._reply(503, b'{"error":"too many exports in flight; retry"}')
            try:
                return self._post()
            finally:
                slots.release()

        def _post(self):
            if self.path.split("?", 1)[0] != "/v1/traces":
                return self._reply(404, b'{"error":"only POST /v1/traces is served"}')
            content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            is_protobuf = content_type in ("application/x-protobuf", "application/protobuf")
            if content_type != "application/json" and not is_protobuf:
                return self._reply(415, b'{"error":"send application/json or application/x-protobuf"}')
            try:
                body = _read_body(self)
                doc = decode_export(body) if is_protobuf else json.loads(body)
                if not isinstance(doc, dict):
                    raise ValueError("not an OTLP export")
                spans = list(islice(_spans_of_export(doc), MAX_SPANS_PER_REQUEST + 1))
                if len(spans) > MAX_SPANS_PER_REQUEST:
                    raise OverflowError(f"more than {MAX_SPANS_PER_REQUEST} spans in one export")
            except OverflowError as exc:
                buffer.rejected_requests += 1
                return self._reply(413, json.dumps({"error": str(exc)}).encode())
            except Exception as exc:  # noqa: BLE001 - whatever a hostile or malformed body raises (RecursionError, TypeError...) is a 400
                buffer.rejected_requests += 1
                return self._reply(400, json.dumps({"error": f"unreadable OTLP trace export: {exc}"}).encode())
            if not buffer.add(spans):
                return self._reply(429, b'{"error":"span buffer is full; restart the receiver or ingest files instead"}')
            # An empty ExportTraceServiceResponse is zero bytes in protobuf and `{}` in JSON.
            if is_protobuf:
                return self._reply(200, b"", "application/x-protobuf")
            return self._reply(200, b"{}")

    class Server(ThreadingHTTPServer):
        address_family = _family(host, port)
        daemon_threads = True

    return Server((host, port), Handler)
