"""OpenTelemetry trace evidence: which endpoints and symbols did real traffic actually reach.

`aletheore ingest-traces FILE` reads OTLP trace files (JSON, or one binary protobuf export per file), maps each HTTP server
span onto the scanner's endpoint list and, where the span carries `code.*` attributes, onto symbols, and stores
what it found in `.aletheore/otel-traces.json`. `aletheore query observed` answers from that file.

Scope, stated so a silent gap is never read as coverage:
  read       OTLP JSON: one document, or one export per line (NDJSON), in files or directories of them. Span
             kind SERVER with an HTTP method. Both the old (`http.method`, `http.target`, `http.status_code`)
             and the stable (`http.request.method`, `url.path`, `http.response.status_code`) attribute names.
  also read  one binary protobuf `ExportTraceServiceRequest` per `.pb` / `.binpb` file (no protobuf dependency).
  not read   Jaeger, Zipkin, length-delimited protobuf streams; metrics and logs; non-HTTP server spans (gRPC, messaging).
  mapping    A span is mapped only when the evidence says which endpoint it reached. When it cannot say it
             reports why (`reason`) or lists the candidates (`ambiguous`); it never guesses. Absence from the
             traces is not proof that code is dead: it only says the ingested traffic did not reach it.
"""
