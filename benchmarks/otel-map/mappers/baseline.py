"""Baseline: today's exact method+path match (evidence_resolution.resolve_endpoint)
fed with the span's http.route, or its http.target path when there is no route."""
from aletheore.evidence_resolution import resolve_endpoint


def map_span(span: dict, endpoints: list[dict]) -> dict:
    method = span.get("http.request.method") or span.get("http.method") or ""
    path = span.get("http.route") or (span.get("http.target") or span.get("url.path") or "").split("?")[0]
    evidence = {"repository": {"api_endpoints": {"endpoints": endpoints}}}
    res = resolve_endpoint(evidence, method, path)
    if not res.get("file"):
        return {"status": "unmapped", "reason": "no_exact_match"}
    index = int(res["evidence_path"].rsplit("[", 1)[1].rstrip("]"))
    return {"status": "mapped", "endpoint": endpoints[index], "handler": res.get("symbol")}


def map_spans(spans: list[dict], endpoints: list[dict]) -> list[dict]:
    return [map_span(s, endpoints) for s in spans]
