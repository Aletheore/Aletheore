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
    ep = next((e for e in endpoints if e.get("file") == res["file"] and e.get("line") == res.get("line")
               and (e.get("method") or "").upper() in (method.upper(), "ANY")), None)
    return {"status": "mapped", "endpoint": ep, "handler": res.get("symbol")}
