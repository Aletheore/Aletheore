"""`aletheore ingest-traces --listen`: receive spans over OTLP/HTTP and keep the stored observations current."""
from __future__ import annotations

import signal
import threading
from pathlib import Path
from typing import Callable

from .receiver import Buffer, make_server
from .store import TraceStoreError, ingest_spans

LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def run(
    repo: Path,
    evidence: dict,
    host: str,
    port: int,
    flush_seconds: float = 10.0,
    stop: threading.Event | None = None,
    say: Callable[[str], None] = print,
    on_ready: Callable[[int], None] | None = None,
    max_spans: int | None = None,
) -> dict | None:
    """Serve until `stop` is set (Ctrl-C in the CLI). Writes the store every `flush_seconds` when new spans arrived and once
    more on the way out. Returns the last stored document, or None when nothing was received."""
    if isinstance(flush_seconds, bool) or not (0 < flush_seconds < float("inf")):
        raise ValueError("flush_seconds must be a finite number greater than zero")
    stop = stop or threading.Event()
    buffer = Buffer(max_spans) if max_spans else Buffer()
    server = make_server(host, port, buffer)
    bound = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    if on_ready:
        on_ready(bound)
    if host not in LOOPBACK:
        say(f"warning: listening on {host} with no authentication; anything that can reach this port can add spans")
    say(f"listening for OTLP/HTTP traces on http://{host}:{bound}/v1/traces (JSON or protobuf)")
    say(f"point an exporter at it: OTEL_EXPORTER_OTLP_ENDPOINT=http://{host}:{bound}  ctrl-c to stop and save")
    doc: dict | None = None
    written = saved_dropped = 0
    previous_term = None
    if threading.current_thread() is threading.main_thread():
        # `kill` (a service manager stopping the process) saves what arrived, like ctrl-c does
        previous_term = signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        while not stop.wait(flush_seconds):
            spans, exports, dropped = buffer.snapshot()
            if len(spans) != written or dropped != saved_dropped:
                doc = ingest_spans(repo, evidence, spans, exports, dropped)
                written, saved_dropped = len(spans), dropped
                say(f"  saved {written} spans so far")
    except KeyboardInterrupt:
        pass
    finally:
        if previous_term is not None:
            signal.signal(signal.SIGTERM, previous_term)
        server.shutdown()
        server.server_close()
    spans, exports, dropped = buffer.snapshot()
    if spans and (len(spans) != written or dropped != saved_dropped):
        doc = ingest_spans(repo, evidence, spans, exports, dropped)
    if dropped:
        say(f"warning: {dropped} span(s) were refused because the buffer was full")
    if buffer.rejected_requests:
        say(f"note: {buffer.rejected_requests} request(s) were not valid OTLP traces and were rejected")
    if not spans:
        raise TraceStoreError("no spans were received")
    return doc
