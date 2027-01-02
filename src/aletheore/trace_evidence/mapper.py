"""Maps spans onto the scanner's endpoints and symbols, and says why when it cannot.

Per HTTP server span the outcome is one of:
  mapped     the evidence names one endpoint. `confidence` says how:
               exact          the span's http.route is the endpoint's path (up to a leading slash and case)
               template       the same route written in another framework's syntax (`<int:id>` vs `{id}`)
               path_inferred  no usable route: the concrete path matched exactly one endpoint, or the most
                              specific of several
  ambiguous  more than one endpoint fits equally well; `candidates` lists them and none is chosen
  unmapped   `reason` says why:
               no_route_or_path        the span carries neither http.route nor a path
               route_contradicts_path  http.route cannot match the span's own path (some frameworks stamp a
                                       fallback route on unmatched requests); the path was tried instead
               method_not_allowed      the response was 405: the framework refused the method before any handler ran
               method_mismatch         endpoints exist for the path, but not for this method
               no_route_matched        the instrumentation sets http.route on this service's other requests, so a
                                       span without one reached no route (404/405); its path is not guessed
               no_matching_endpoint    nothing in the evidence has this route or path (the scanner may not
                                       see it, or the request hit no route)
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field, replace

from .otlp import Span
from .routes import Shape, matches, parse_template, path_segments, specificity

_ANY_METHODS = {"", "ANY", "ALL", "*"}
_MAX_EXAMPLES = 25
_MAX_OBSERVED_RELATIONSHIPS = 5000


def _method_ok(endpoint_method: str, span_method: str) -> bool:
    em = (endpoint_method or "").upper()
    if em in _ANY_METHODS or em == span_method:
        return True
    return span_method == "HEAD" and em == "GET"


def _slashless(path: str) -> str:
    return "/" + "/".join(p for p in (path or "").split("/") if p).lower()

_MAX_TEXT = 300
_MAX_CANDIDATES = 20
_MAX_AMBIGUOUS_ROWS = 500


@dataclass
class Endpoint:
    index: int
    data: dict
    shape: Shape | None


def index_endpoints(evidence: dict) -> list[Endpoint]:
    raw = [e for e in (((evidence.get("repository") or {}).get("api_endpoints") or {}).get("endpoints") or []) if not e.get("is_test")]
    return [Endpoint(i, e, parse_template(e.get("path") or "")) for i, e in enumerate(raw)]


@dataclass
class Mapping:
    status: str  # mapped | ambiguous | unmapped
    confidence: str = ""
    reason: str = ""
    endpoint: Endpoint | None = None
    candidates: list[Endpoint] = field(default_factory=list)
    note: str = ""


def _pick(cands: list[Endpoint], confidence: str, note: str = "") -> Mapping:
    if len(cands) == 1:
        return Mapping("mapped", confidence, endpoint=cands[0], note=note)
    return Mapping("ambiguous", confidence, "multiple_candidates", candidates=cands, note=note)


def _relaxed_key(shape) -> tuple:
    """The shape's key with a trailing catch-all read as one parameter."""
    key = shape.key
    return key[:-1] + (("param",),) if key and key[-1] == ("rest",) else key


def _relaxed(endpoints: list[Endpoint], rshape, span: Span) -> list[Endpoint]:
    """Endpoints whose shape equals the route's once a trailing catch-all is read as one parameter."""
    return [e for e in endpoints if e.shape is not None and _relaxed_key(e.shape) == rshape.key and _method_ok(e.data.get("method", ""), span.method)]


def _slash_agrees(request_path: str, declared: str) -> bool:
    asked = (request_path or "").split("?", 1)[0]
    return len(asked) <= 1 or len(declared or "") <= 1 or asked.endswith("/") == declared.endswith("/")


def map_endpoint(span: Span, endpoints: list[Endpoint], emits_routes: bool = False) -> Mapping:
    """`emits_routes`: this span's service and instrumentation set `http.route` on other server spans, so a span
    without one reached no route (a 404 or 405) and its path must not be matched to an endpoint."""
    if span.status == 405:
        # Some frameworks stamp the route they partially matched on a 405; no handler ran.
        return Mapping("unmapped", reason="method_not_allowed")
    path = path_segments(span.path) if span.path else None
    route = span.route.strip()
    note = ""
    if route:
        rshape = parse_template(route)
        if rshape is not None and path is not None and not matches(rshape, path):
            # An instrumentation that prints a route without its regex constraints (aiohttp `/files/{name}` for
            # `/files/{name:.*}`) reads as a contradiction for a multi-segment path; the endpoint it names still fits.
            relaxed = [e for e in _relaxed(endpoints, rshape, span) if e.shape is not None and matches(e.shape, path)]
            if relaxed:
                return _pick(relaxed, "template")
            note, route, rshape = "route_contradicts_path", "", None
    else:
        rshape = None
    if route and rshape is not None:
        same = [e for e in endpoints if e.shape is not None and e.shape.key == rshape.key and _method_ok(e.data.get("method", ""), span.method)]
        if same:
            exact = [e for e in same if _slashless(e.data.get("path", "")) == _slashless(route)]
            return _pick(exact or same, "exact" if exact else "template")
        relaxed = _relaxed(endpoints, rshape, span)
        if relaxed:
            return _pick(relaxed, "template")
        # The instrumentation named a route the evidence does not have: report that, never guess from the path.
        return Mapping("unmapped", reason="no_matching_endpoint")
    if path is None:
        return Mapping("unmapped", reason="no_route_or_path" if not route else "no_matching_endpoint")
    if emits_routes and not route and not note:
        return Mapping("unmapped", reason="no_route_matched")
    # The framework did not say which route matched, so a catch-all must have something to catch: whether
    # `/files/` reaches `/files/*name` depends on the framework and version.
    # An endpoint the scanner could only partly resolve (`unresolved`: a prefix supplied at run time, a mount under a
    # non-literal path) has a path that is not the real one, so a request path must never be inferred onto it.
    fits = [e for e in endpoints if e.shape is not None and not e.data.get("unresolved")
            and matches(e.shape, path, strict_rest=True, strict_int=True)]
    ok = [e for e in fits if _method_ok(e.data.get("method", ""), span.method)]
    # `/items/` for a route declared `/items` (or the reverse) is a redirect or a 404 in many frameworks and
    # served in others; the path alone cannot say which, so only an agreeing trailing slash is inferred.
    ok = [e for e in ok if _slash_agrees(span.path, e.data.get("path", ""))]
    if not ok:
        if fits:
            return Mapping("unmapped", reason="method_mismatch", note=note)
        reason = "route_contradicts_path" if note else "no_matching_endpoint"
        return Mapping("unmapped", reason=reason, note=note)
    best = max(specificity(e.shape) for e in ok)
    top = [e for e in ok if specificity(e.shape) == best]
    return _pick(top, "path_inferred", note)


# ---------------------------------------------------------------- symbols


def _functions(evidence: dict):
    for module in (evidence.get("repository") or {}).get("modules") or []:
        symbols = module.get("symbols") or {}
        for fn in symbols.get("functions") or []:
            yield module, fn
    return


def _class_names(module: dict) -> set[str]:
    return {c.get("name") for c in (module.get("symbols") or {}).get("classes") or []}


def _last(name: str) -> str:
    return re.split(r"[#.:]+", name or "")[-1]


def _camel(word: str) -> str:
    return "".join(p.capitalize() for p in word.split("_"))


def _same_file(span_path: str, repo_path: str) -> bool:
    """One path ends with the other on a directory boundary (`views.py` is not `legacy_views.py`)."""
    a, b = span_path.strip("/"), repo_path.strip("/")
    return bool(a and b) and (a == b or a.endswith("/" + b) or b.endswith("/" + a))


class SymbolIndex:
    """Function definitions by name, to resolve handler names and `code.*` attributes."""

    def __init__(self, evidence: dict):
        self.by_name: dict[str, list[tuple[dict, dict]]] = {}
        for module, fn in _functions(evidence):
            self.by_name.setdefault(fn.get("name") or "", []).append((module, fn))

    def _row(self, module: dict, fn: dict) -> dict:
        return {"file": module.get("path"), "name": fn.get("name"), "line": fn.get("start_line")}

    def handler_of(self, endpoint: dict) -> dict | None:
        """The function an endpoint's handler names: in the endpoint's own file first, then (Rails
        `users#show`) in the file defining the matching controller class."""
        handler = endpoint.get("handler") or ""
        if not handler or handler.startswith("<") or handler == "unknown":
            return None
        name = _last(handler)
        cands = self.by_name.get(name, [])
        here = [c for c in cands if c[0].get("path") == endpoint.get("file")]
        if len(here) == 1:
            return self._row(*here[0])
        if "#" in handler:
            controller = handler.split("#")[0].split("/")[-1]
            wanted = _camel(controller) + "Controller"
            in_class = [c for c in cands if wanted in _class_names(c[0])]
            if len(in_class) == 1:
                return self._row(*in_class[0])
        if not here and len(cands) == 1:
            return self._row(*cands[0])
        return None

    def from_code_attributes(self, span: Span) -> dict | None:
        """`code.filepath` + `code.function`, or `code.namespace` (a class) + `code.function`."""
        name = _last(span.code_function)
        if not name:
            return None
        cands = self.by_name.get(name, [])
        if span.code_filepath:
            tail = span.code_filepath.replace("\\", "/")
            cands = [c for c in cands if _same_file(tail, c[0].get("path") or "")]
        elif span.code_namespace:
            klass = _last(span.code_namespace)
            cands = [c for c in cands if klass in _class_names(c[0])]
        else:
            return None
        return self._row(*cands[0]) if len(cands) == 1 else None


# ---------------------------------------------------------------- aggregation


@dataclass
class _Seen:
    spans: int = 0
    statuses: Counter = field(default_factory=Counter)
    confidence: Counter = field(default_factory=Counter)
    services: set = field(default_factory=set)
    first: int | None = None
    last: int | None = None

    def add(self, span: Span, confidence: str = "") -> None:
        self.spans += 1
        if span.status is not None:
            self.statuses[str(span.status)] += 1
        if confidence:
            self.confidence[confidence] += 1
        if span.service:
            self.services.add(span.service)
        for t in (span.start_ns, span.end_ns):
            if t is not None:
                self.first = t if self.first is None else min(self.first, t)
                self.last = t if self.last is None else max(self.last, t)

    def row(self) -> dict:
        return {
            "spans": self.spans,
            "status_codes": dict(sorted(self.statuses.items())),
            "confidence": dict(sorted(self.confidence.items())),
            "services": sorted(self.services),
            "first_seen_unix_nano": self.first,
            "last_seen_unix_nano": self.last,
        }


def route_emitters(spans: list[Span]) -> set[tuple[str, str]]:
    """(service, instrumentation scope) pairs that set `http.route` on at least one HTTP server span."""
    return {(s.service, s.scope) for s in spans if s.is_http_server and s.route.strip()}


def _is_root_catch_all(shape: Shape | None) -> bool:
    return shape is not None and tuple(shape.segments) == (("rest",),)


def uninformative_scopes(spans: list[Span], endpoints: list[Endpoint]) -> set[tuple[str, str]]:
    """(service, scope) pairs whose every reported `http.route` is a bare root catch-all (`/*`) that no listed endpoint
    declares. That is the route of a middleware or the instrumentation's own span (`@hono/otel` starts its span before
    routing), not the outcome of dispatch, so it says nothing about which handler ran."""
    routes: dict[tuple[str, str], set[str]] = {}
    for s in spans:
        if s.is_http_server and s.route.strip():
            routes.setdefault((s.service, s.scope), set()).add(s.route.strip())
    declared = any(_is_root_catch_all(e.shape) for e in endpoints)
    return {key for key, seen in routes.items() if not declared and all(_is_root_catch_all(parse_template(r)) for r in seen)}


def map_spans(spans: list[Span], endpoints: list[Endpoint]) -> list[Mapping | None]:
    """One mapping per span, in order; None for spans that are not HTTP server spans."""
    quiet = uninformative_scopes(spans, endpoints)
    spans = [replace(s, route="") if (s.service, s.scope) in quiet and s.is_http_server else s for s in spans]
    emitters = route_emitters(spans)
    return [map_endpoint(s, endpoints, (s.service, s.scope) in emitters) if s.is_http_server else None for s in spans]


def _symbol_identity(row: dict | None) -> tuple[dict | None, tuple | None]:
    if not row or not row.get("file") or not row.get("name"):
        return None, None
    public = {"file": row["file"], "symbol": row["name"], "line": row.get("line")}
    return public, (row["file"], row["name"])


def _observed_call_edges(spans: list[Span], symbols: SymbolIndex, mappings: list[Mapping | None]) -> tuple[list[dict], dict]:
    by_span: dict[tuple[str, str], list[Span]] = {}
    mapping_by_identity = {id(span): mapping for span, mapping in zip(spans, mappings)}
    for span in spans:
        if span.trace_id and span.span_id:
            by_span.setdefault((span.trace_id, span.span_id), []).append(span)
    counts: Counter = Counter()
    services: dict[tuple, set] = {}
    identities: dict[tuple, dict] = {}
    parented = resolved = 0
    for child in spans:
        if not child.trace_id or not child.parent_span_id:
            continue
        parented += 1
        parents = by_span.get((child.trace_id, child.parent_span_id), [])
        if len(parents) != 1:
            continue
        parent = parents[0]
        parent_symbol = symbols.from_code_attributes(parent)
        child_symbol = symbols.from_code_attributes(child)
        parent_mapping = mapping_by_identity.get(id(parent))
        child_mapping = mapping_by_identity.get(id(child))
        if parent_symbol is None and parent_mapping and parent_mapping.status == "mapped":
            parent_symbol = symbols.handler_of(parent_mapping.endpoint.data)
        if child_symbol is None and child_mapping and child_mapping.status == "mapped":
            child_symbol = symbols.handler_of(child_mapping.endpoint.data)
        parent_row, parent_key = _symbol_identity(parent_symbol)
        child_row, child_key = _symbol_identity(child_symbol)
        if not parent_key or not child_key:
            continue
        resolved += 1
        key = (parent_key, child_key)
        counts[key] += 1
        identities.setdefault(parent_key, parent_row)
        identities.setdefault(child_key, child_row)
        services.setdefault(key, set()).update(service for service in (parent.service, child.service) if service)
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    rows = []
    for (parent_key, child_key), count in ordered[:_MAX_OBSERVED_RELATIONSHIPS]:
        rows.append({"from": identities[parent_key], "to": identities[child_key], "spans": count,
                     "services": sorted(services[(parent_key, child_key)]),
                     "edge_kind": "OBSERVED_CALLS", "evidence_type": "observed", "source": "otlp",
                     "confidence": "exact"})
    return rows, {"parented_spans": parented, "symbol_linked_spans": resolved,
                  "unlinked_parented_spans": max(parented - resolved, 0),
                  "relationships_total": len(counts), "relationships_returned": len(rows),
                  "truncated": len(counts) > _MAX_OBSERVED_RELATIONSHIPS}


def _exception_observations(spans: list[Span], mappings: list[Mapping | None], symbols: SymbolIndex) -> dict:
    grouped: dict[tuple, dict] = {}
    for span, mapping in zip(spans, mappings):
        if not span.exception_types:
            continue
        symbol = symbols.from_code_attributes(span)
        endpoint = None
        if mapping and mapping.status == "mapped":
            data = mapping.endpoint.data
            endpoint = {k: data.get(k) for k in ("method", "path", "file", "line")}
            if symbol is None:
                symbol = symbols.handler_of(data)
        symbol_row, _ = _symbol_identity(symbol)
        for exception_type in span.exception_types:
            key = (exception_type, span.service, (symbol_row or {}).get("file"),
                   (symbol_row or {}).get("symbol"), (endpoint or {}).get("method"), (endpoint or {}).get("path"))
            row = grouped.setdefault(key, {"type": exception_type, "events": 0, "service": span.service or None,
                                           "symbol": symbol_row, "endpoint": endpoint,
                                           "source": "otlp", "evidence_type": "observed"})
            row["events"] += 1
    rows = sorted(grouped.values(), key=lambda row: (-row["events"], row["type"], row["service"] or ""))
    return {"total_events": sum(row["events"] for row in rows), "groups": rows[:_MAX_OBSERVED_RELATIONSHIPS],
            "truncated": len(rows) > _MAX_OBSERVED_RELATIONSHIPS,
            "privacy": "Exception messages and stack traces are discarded; only exception type names are retained."}


def build_observations(evidence: dict, spans) -> dict:
    """Maps every span and aggregates: per endpoint, per symbol, and the reasons spans stayed unmapped."""
    spans = list(spans)
    endpoints = index_endpoints(evidence)
    symbols = SymbolIndex(evidence)
    total = http_server = 0
    status_counts: Counter = Counter()
    confidence_counts: Counter = Counter()
    reasons: Counter = Counter()
    examples: dict[tuple, dict] = {}
    ep_seen: dict[int, _Seen] = {}
    sym_seen: dict[tuple, tuple[_Seen, dict, set]] = {}
    ambiguous: dict[tuple, dict] = {}
    ambiguous_overflow = 0
    services: set[str] = set()
    low = high = None
    handler_cache: dict[int, dict | None] = {}
    mappings = map_spans(spans, endpoints)

    def note_symbol(row: dict | None, span: Span, via: str, counted: set) -> None:
        """One span counts once per symbol even when both its endpoint handler and its code.* attributes name it."""
        if row is None:
            return
        key = (row["file"], row["name"])
        seen, _, vias = sym_seen.setdefault(key, (_Seen(), row, set()))
        if key not in counted:
            counted.add(key)
            seen.add(span)
        vias.add(via)

    for span, mapping in zip(spans, mappings):
        total += 1
        if span.service:
            services.add(span.service)
        for t in (span.start_ns, span.end_ns):
            if t is not None:
                low = t if low is None else min(low, t)
                high = t if high is None else max(high, t)
        code_symbol = symbols.from_code_attributes(span)
        counted: set = set()
        if not span.is_http_server:
            note_symbol(code_symbol, span, "code_attributes", counted)
            continue
        http_server += 1
        status_counts[mapping.status] += 1
        if mapping.status == "mapped":
            ep = mapping.endpoint
            confidence_counts[mapping.confidence] += 1
            ep_seen.setdefault(ep.index, _Seen()).add(span, mapping.confidence)
            if ep.index not in handler_cache:
                handler_cache[ep.index] = symbols.handler_of(ep.data)
            note_symbol(handler_cache[ep.index], span, "endpoint_handler", counted)
            note_symbol(code_symbol, span, "code_attributes", counted)
        elif mapping.status == "ambiguous":
            key = (span.method, (span.route or span.path or "")[:_MAX_TEXT], tuple(c.index for c in mapping.candidates[:_MAX_CANDIDATES]))
            if key not in ambiguous and len(ambiguous) >= _MAX_AMBIGUOUS_ROWS:
                ambiguous_overflow += 1  # counted, not listed: a hostile feed of distinct paths must not grow the store
                note_symbol(code_symbol, span, "code_attributes", counted)
                continue
            row = ambiguous.setdefault(key, {
                "method": span.method, "route": (span.route or "")[:_MAX_TEXT] or span.route, "path": (span.path or "")[:_MAX_TEXT] or span.path, "spans": 0,
                "candidates": [{"method": c.data.get("method"), "path": c.data.get("path"), "file": c.data.get("file"),
                                "line": c.data.get("line")} for c in mapping.candidates[:_MAX_CANDIDATES]]})
            row["spans"] += 1
            note_symbol(code_symbol, span, "code_attributes", counted)
        else:
            reasons[mapping.reason] += 1
            key = (span.method, span.route or span.path, mapping.reason)
            row = examples.get(key)
            if row is None and len(examples) < _MAX_EXAMPLES:
                row = examples[key] = {"method": span.method, "route": span.route, "path": span.path,
                                       "reason": mapping.reason, "spans": 0}
            if row is not None:
                row["spans"] += 1
            note_symbol(code_symbol, span, "code_attributes", counted)

    ep_rows = []
    for index, seen in sorted(ep_seen.items()):
        e = endpoints[index].data
        ep_rows.append({"method": e.get("method"), "path": e.get("path"), "file": e.get("file"), "line": e.get("line"),
                        "handler": e.get("handler"), **seen.row()})
    sym_rows = [{"file": row["file"], "name": row["name"], "line": row["line"], "via": sorted(vias), **seen.row()}
                for _, (seen, row, vias) in sorted(sym_seen.items(), key=lambda kv: (str(kv[0][0]), str(kv[0][1])))]
    observed_calls, call_coverage = _observed_call_edges(spans, symbols, mappings)
    exception_events = _exception_observations(spans, mappings, symbols)
    return {
        "spans": {"total": total, "http_server": http_server, **{k: status_counts.get(k, 0) for k in ("mapped", "ambiguous", "unmapped")}},
        "mapped_confidence": dict(sorted(confidence_counts.items())),
        "unmapped_reasons": dict(sorted(reasons.items())),
        "unmapped_examples": sorted(examples.values(), key=lambda r: (-r["spans"], r["reason"], r["path"] or r["route"])),
        "ambiguous": sorted(ambiguous.values(), key=lambda r: -r["spans"]),
        "ambiguous_not_listed": ambiguous_overflow,
        "services": sorted(services),
        "window": {"start_unix_nano": low, "end_unix_nano": high},
        "endpoints": ep_rows,
        "symbols": sym_rows,
        "observed_call_edges": observed_calls,
        "observed_call_coverage": call_coverage,
        "exception_events": exception_events,
    }
