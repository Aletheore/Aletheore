"""Minimal OTLP/HTTP trace receiver that writes OTLP JSON, one export per line.

Apps in any language POST to /v1/traces as protobuf or JSON; both are stored as
OTLP JSON so the mapper only ever sees the file-exporter shape the issue names.
Run standalone: python collector.py PORT OUT.jsonl
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _hex_ids(doc):
    """protobuf's JSON mapping base64-encodes ids; the OTLP JSON spec wants hex."""
    import base64
    if isinstance(doc, dict):
        return {k: (base64.b64decode(v).hex() if k in ("traceId", "spanId", "parentSpanId") and isinstance(v, str) else _hex_ids(v))
                for k, v in doc.items()}
    if isinstance(doc, list):
        return [_hex_ids(v) for v in doc]
    return doc


def make_handler(out_path: str):
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if (self.headers.get("Transfer-Encoding") or "").lower() == "chunked":
                body = b""
                while True:
                    size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                    if size == 0:
                        self.rfile.readline()
                        break
                    body += self.rfile.read(size)
                    self.rfile.readline()
            else:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.headers.get("Content-Encoding") == "gzip":
                import gzip
                body = gzip.decompress(body)
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip()
            try:
                if ctype == "application/json":
                    doc = json.loads(body)
                else:
                    from google.protobuf.json_format import MessageToDict
                    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
                    msg = ExportTraceServiceRequest()
                    msg.ParseFromString(body)
                    doc = _hex_ids(MessageToDict(msg))
            except Exception as exc:  # noqa: BLE001 - report, never crash the run
                sys.stderr.write(f"collector: undecodable export: {exc}\n")
                self.send_response(400)
                self.end_headers()
                return
            with lock, open(out_path, "a") as fh:
                fh.write(json.dumps(doc) + "\n")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    return Handler


def serve(port: int, out_path: str) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(out_path))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    serve(int(sys.argv[1]), sys.argv[2])
    threading.Event().wait()
