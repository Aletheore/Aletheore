"""`aletheore query observed`: was this endpoint or symbol reached by the ingested traces?"""
from __future__ import annotations

import re

from .mapper import _method_ok, _slashless
from .routes import matches, parse_template, path_segments

_LIMIT = 100
NOTE = (
    "Observed means at least one mapped span in the ingested traces reached it. Not observed means the ingested "
    "traffic did not: it is not evidence the code is dead. Spans the evidence could not place are in "
    "`unmapped_reasons`."
)


class ObservedTargetError(Exception):
    pass


def _key(method, path, file) -> tuple:
    return ((method or "").upper(), _slashless(path or ""), file or "")


def _stored_endpoints(stored: dict) -> dict:
    out: dict[tuple, list[dict]] = {}
    for e in stored.get("endpoints", []):
        out.setdefault(_key(e.get("method"), e.get("path"), e.get("file")), []).append(e)
    return out


class _Lookup:
    """Which stored observation belongs to an endpoint in the current evidence.

    Joined on (method, path, file) so a scan that shifts line numbers does not orphan every observation in a file.
    Only when several current endpoints share that key (a router mounted twice, `re_path` variants) is the line used
    to tell them apart; one that matches no stored line is reported as not observed, never given a neighbour's counts.
    """

    def __init__(self, stored: dict, endpoints: list[dict]):
        self.by_key = _stored_endpoints(stored)
        self.sharing: dict[tuple, int] = {}
        for e in endpoints:
            k = _key(e.get("method"), e.get("path"), e.get("file"))
            self.sharing[k] = self.sharing.get(k, 0) + 1

    def hit(self, endpoint: dict) -> dict | None:
        k = _key(endpoint.get("method"), endpoint.get("path"), endpoint.get("file"))
        rows = self.by_key.get(k) or []
        if not rows:
            return None
        if self.sharing.get(k, 1) > 1:
            return next((r for r in rows if r.get("line") == endpoint.get("line")), None)
        return next((r for r in rows if r.get("line") == endpoint.get("line")), rows[0])


def _endpoint_row(endpoint: dict, hit: dict | None) -> dict:
    row = {k: endpoint.get(k) for k in ("method", "path", "file", "line", "handler")}
    row["observed"] = hit is not None
    row["spans"] = hit["spans"] if hit else 0
    if hit:
        for k in ("status_codes", "confidence", "services", "first_seen_unix_nano", "last_seen_unix_nano"):
            row[k] = hit.get(k)
    return row


def _header(stored: dict) -> dict:
    return {
        "traces_ingested": True,
        "ingested_at": stored.get("ingested_at"),
        "sources": stored.get("sources"),
        "spans": stored.get("spans"),
        "window": stored.get("window"),
        "format": stored.get("format"),
        "note": NOTE,
    }


def _stale(stored: dict, evidence_endpoints: list[dict]) -> list[dict]:
    current = {_key(e.get("method"), e.get("path"), e.get("file")) for e in evidence_endpoints}
    return [{k: e.get(k) for k in ("method", "path", "file")} for e in stored.get("endpoints", [])
            if _key(e.get("method"), e.get("path"), e.get("file")) not in current]


def _evidence_endpoints(evidence: dict) -> list[dict]:
    return [e for e in (((evidence.get("repository") or {}).get("api_endpoints") or {}).get("endpoints") or []) if not e.get("is_test")]


_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "ANY"}


def _split_target(target: str) -> tuple[str, str]:
    """('GET', '/users/{id}') for 'GET /users/{id}'; ('', text) otherwise."""
    parts = target.strip().split(None, 1)
    if len(parts) == 2 and parts[0].upper() in _METHODS:
        return parts[0].upper(), parts[1]
    return "", target.strip()


def find_observed(stored: dict | None, evidence: dict, target: str | None) -> dict:
    """Raises ObservedTargetError when the target names nothing in the evidence or the traces."""
    if stored is None:
        return {
            "traces_ingested": False,
            "message": "no traces ingested for this repository; run `aletheore ingest-traces FILE_OR_DIR` with OTLP JSON trace files",
        }
    endpoints = _evidence_endpoints(evidence)
    lookup = _Lookup(stored, endpoints)
    stale = _stale(stored, endpoints)
    if not target or not target.strip():
        rows = [_endpoint_row(e, lookup.hit(e)) for e in endpoints]
        all_exceptions = stored.get("exception_events") or {"total_events": 0, "groups": []}
        exception_groups = all_exceptions.get("groups") or []
        exception_summary = {**all_exceptions, "groups": exception_groups[:_LIMIT],
                             "truncated": bool(all_exceptions.get("truncated") or len(exception_groups) > _LIMIT)}
        seen = sorted((r for r in rows if r["observed"]), key=lambda r: -r["spans"])
        unseen = [r for r in rows if not r["observed"]]
        return {
            **_header(stored),
            "unmapped_reasons": stored.get("unmapped_reasons"),
            "unmapped_examples": stored.get("unmapped_examples", [])[:10],
            "ambiguous": stored.get("ambiguous", [])[:10],
            "endpoints_observed": len(seen),
            "endpoints_not_observed": len(unseen),
            "observed_endpoints": seen[:_LIMIT],
            "not_observed_endpoints": unseen[:_LIMIT],
            "observed_symbols": stored.get("symbols", [])[:_LIMIT],
            "observed_call_edges": stored.get("observed_call_edges", [])[:_LIMIT],
            "observed_call_coverage": stored.get("observed_call_coverage", {}),
            "exception_events": exception_summary,
            "stale_in_traces": stale[:_LIMIT],
            "truncated": (len(seen) > _LIMIT or len(unseen) > _LIMIT or len(stored.get("symbols", [])) > _LIMIT
                          or len(stored.get("observed_call_edges", [])) > _LIMIT
                          or len((stored.get("exception_events") or {}).get("groups", [])) > _LIMIT),
        }
    method, text = _split_target(target)
    if text.startswith("/") or method:
        wanted_shape = parse_template(text)
        concrete = path_segments(text)
        found = []
        for e in endpoints:
            if method and not _method_ok(e.get("method", ""), method):
                continue
            shape = parse_template(e.get("path") or "")
            if shape is None:
                continue
            same_text = _slashless(e.get("path") or "") == _slashless(text)
            if same_text or (wanted_shape is not None and shape.key == wanted_shape.key) or matches(shape, concrete):
                found.append(e)
        if not found:
            raise ObservedTargetError(
                f"no endpoint in the evidence matches {target!r}; `aletheore query endpoints` lists them")
        paths = {(e.get("method"), e.get("path"), e.get("file")) for e in found}
        exceptions = (stored.get("exception_events") or {}).get("groups", [])
        return {**_header(stored), "target": target, "kind": "endpoint",
                "matches": [_endpoint_row(e, lookup.hit(e)) for e in found[:_LIMIT]],
                "exception_events": [row for row in exceptions if any(
                    row.get("endpoint") and row["endpoint"].get("method") == method
                    and row["endpoint"].get("path") == path and row["endpoint"].get("file") == file
                    for method, path, file in paths)][: _LIMIT]}
    file, sep, name = text.rpartition(":")
    if not sep:
        file, name = "", text
    hits = [s for s in stored.get("symbols", []) if s["name"] == name and (not file or s["file"] == file)]
    defined = []
    for module in (evidence.get("repository") or {}).get("modules") or []:
        if file and module.get("path") != file:
            continue
        for fn in (module.get("symbols") or {}).get("functions") or []:
            if fn.get("name") == name:
                defined.append({"file": module.get("path"), "name": name, "line": fn.get("start_line")})
    if not hits and not defined:
        raise ObservedTargetError(f"no function named {name!r} in the evidence; use FILE:NAME or a name from `aletheore query symbols FILE`")
    seen = {(h["file"], h["name"]): h for h in hits}
    rows = []
    for d in defined or [{"file": h["file"], "name": h["name"], "line": h["line"]} for h in hits]:
        h = seen.get((d["file"], d["name"]))
        rows.append({**d, "observed": h is not None, "spans": h["spans"] if h else 0, **({"via": h["via"]} if h else {})})
    symbols = {(row["file"], row["name"]) for row in rows}
    related_calls = [edge for edge in stored.get("observed_call_edges", [])
                     if (edge.get("from", {}).get("file"), edge.get("from", {}).get("symbol")) in symbols
                     or (edge.get("to", {}).get("file"), edge.get("to", {}).get("symbol")) in symbols]
    related_exceptions = [row for row in (stored.get("exception_events") or {}).get("groups", [])
                          if (row.get("symbol") or {}).get("file") and
                          ((row.get("symbol") or {}).get("file"), (row.get("symbol") or {}).get("symbol")) in symbols]
    return {**_header(stored), "target": target, "kind": "symbol", "matches": rows[:_LIMIT],
            "observed_call_edges": related_calls[:_LIMIT], "exception_events": related_exceptions[:_LIMIT]}


def traffic_for_endpoint(stored: dict | None, evidence: dict, evidence_path: str | None) -> dict | None:
    """What ingested traffic did to the endpoint at `repository.api_endpoints.endpoints[N]`, for the code-evidence
    answer about that endpoint. None when no traces were ingested or the path names no endpoint."""
    if stored is None or not evidence_path:
        return None
    m = re.fullmatch(r"repository\.api_endpoints\.endpoints\[(\d+)\]", evidence_path)
    endpoints = _evidence_endpoints(evidence)
    if not m or int(m.group(1)) >= len(endpoints):
        return None
    row = _endpoint_row(endpoints[int(m.group(1))], _Lookup(stored, endpoints).hit(endpoints[int(m.group(1))]))
    return {
        "observed": row["observed"],
        "spans": row["spans"],
        "status_codes": row.get("status_codes", {}),
        "ingested_at": stored.get("ingested_at"),
        "note": "Not observed means the ingested traffic did not reach it; it is not evidence the code is unused.",
    }


def attach_observed_traffic(result, evidence: dict, repo) -> None:
    """Add `observed_traffic` to a code-evidence answer about an endpoint when traces were ingested for `repo`.
    Nothing changes without ingested traces, and an unreadable trace file never breaks the evidence answer."""
    from .store import TraceStoreError, load

    if not isinstance(result, dict):
        return
    try:
        traffic = traffic_for_endpoint(load(repo), evidence, result.get("evidence_path"))
    except TraceStoreError:
        return
    if traffic is not None:
        result["observed_traffic"] = traffic
