"""The feature under test: aletheore.trace_evidence.mapper, run on the same span attributes the baseline sees."""
from aletheore.trace_evidence.mapper import SymbolIndex, index_endpoints, map_spans as _map_spans
from aletheore.trace_evidence.otlp import Span


def _span(attrs: dict) -> Span:
    method = attrs.get("http.request.method") or attrs.get("http.method") or ""
    path = attrs.get("url.path") or attrs.get("http.target") or ""
    return Span(method=str(method).upper(), route=attrs.get("http.route") or "", path=path.split("?")[0],
                is_server=attrs["_kind"] in (2, "SPAN_KIND_SERVER"), service=attrs.get("_service", ""),
                scope=attrs.get("_scope", ""),
                status=int(attrs["http.response.status_code"] if "http.response.status_code" in attrs else attrs.get("http.status_code", 0)) or None)


def map_spans(spans: list[dict], endpoints: list[dict]) -> list[dict]:
    evidence = {"repository": {"api_endpoints": {"endpoints": endpoints}, "modules": []}}
    out = []
    for m in _map_spans([_span(s) for s in spans], index_endpoints(evidence)):
        if m is None:
            out.append({"status": "unmapped", "reason": "not_http_server_span"})
        elif m.status == "mapped":
            out.append({"status": "mapped", "endpoint": m.endpoint.data, "handler": m.endpoint.data.get("handler"),
                        "confidence": m.confidence})
        else:
            out.append({"status": m.status, "reason": m.reason})
    return out
