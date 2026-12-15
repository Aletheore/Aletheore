from aletheore.trace_evidence.mapper import (
    SymbolIndex,
    build_observations,
    index_endpoints,
    map_endpoint,
    map_spans,
    route_emitters,
)
from aletheore.trace_evidence.otlp import Span


def _ev(endpoints, modules=()):
    return {"repository": {"api_endpoints": {"endpoints": list(endpoints)}, "modules": list(modules)}}


def _ep(method, path, handler="h", file="app.py", line=1):
    return {"method": method, "path": path, "handler": handler, "file": file, "line": line}


def _span(method="GET", route="", path="", status=200, service="svc", scope="lib", server=True, **code):
    return Span(method=method, route=route, path=path, status=status, service=service, scope=scope,
                is_server=server, start_ns=10, end_ns=20, **code)


ENDPOINTS = [
    _ep("GET", "/users/me", "me"),
    _ep("GET", "/users/<int:id>", "get_user"),
    _ep("POST", "/users", "create"),
    _ep("GET", "/files/<path:name>", "get_file"),
    _ep("GET", "/", "index"),
]


def _map(span, endpoints=ENDPOINTS, emits=False):
    return map_endpoint(span, index_endpoints(_ev(endpoints)), emits)


def test_route_in_another_syntax_maps_as_template():
    m = _map(_span(route="/users/{id}", path="/users/7"))
    assert (m.status, m.confidence, m.endpoint.data["handler"]) == ("mapped", "template", "get_user")


def test_identical_route_is_exact_up_to_slash_and_case():
    m = _map(_span(route="users/<int:id>", path="/users/7"))
    assert (m.status, m.confidence) == ("mapped", "exact")


def test_static_route_beats_parameter_route_by_route_attribute_and_by_path():
    assert _map(_span(route="/users/me", path="/users/me")).endpoint.data["handler"] == "me"
    # No route attribute (HTTP-only instrumentation): the more specific endpoint wins.
    m = _map(_span(path="/users/me"))
    assert (m.status, m.confidence, m.endpoint.data["handler"]) == ("mapped", "path_inferred", "me")
    assert _map(_span(path="/users/7")).endpoint.data["handler"] == "get_user"


def test_route_that_cannot_match_the_path_is_distrusted_and_the_path_not_guessed_when_it_fits_nothing():
    # Express stamps http.route "/" on requests that matched no route.
    m = _map(_span(route="/", path="/orders", method="GET"))
    assert (m.status, m.reason) == ("unmapped", "route_contradicts_path")


def test_distrusted_route_falls_back_to_a_path_that_does_fit():
    m = _map(_span(route="/error", path="/users/7"))
    assert (m.status, m.confidence, m.endpoint.data["handler"]) == ("mapped", "path_inferred", "get_user")


def test_named_route_missing_from_evidence_is_never_guessed_from_the_path():
    # Spring stamps "/**" on unmatched requests; a path that merely fits an endpoint must not map.
    m = _map(_span(route="/**", path="/users/7"))
    assert (m.status, m.reason) == ("unmapped", "no_matching_endpoint")


def test_405_means_no_handler_ran():
    m = _map(_span(method="HEAD", route="/", path="/", status=405))
    assert (m.status, m.reason) == ("unmapped", "method_not_allowed")


def test_head_is_served_by_get():
    assert _map(_span(method="HEAD", route="/", path="/")).endpoint.data["handler"] == "index"


def test_method_mismatch_is_reported_for_a_path_that_exists_under_other_methods():
    m = _map(_span(method="DELETE", path="/users"))
    assert (m.status, m.reason) == ("unmapped", "method_mismatch")


def test_any_method_endpoint_serves_every_method():
    m = _map(_span(method="PATCH", route="/h", path="/h"), [_ep("ANY", "/h", "any")])
    assert m.status == "mapped"


def test_no_route_or_path_is_unmapped_with_reason():
    m = _map(_span(method="GET"))
    assert (m.status, m.reason) == ("unmapped", "no_route_or_path")


def test_service_that_emits_routes_does_not_get_path_inference_for_routeless_spans():
    # A 404 under a Flask-style service has no route; the path must not be matched to an endpoint.
    assert _map(_span(path="/users/abc"), emits=True).reason == "no_route_matched"
    spans = [_span(route="/users/{id}", path="/users/7"), _span(path="/users/abc"), _span(path="/users/9", service="other")]
    results = map_spans(spans, index_endpoints(_ev(ENDPOINTS)))
    assert [r.status for r in results] == ["mapped", "unmapped", "mapped"]
    assert results[1].reason == "no_route_matched"
    assert route_emitters(spans) == {("svc", "lib")}


def test_integer_parameter_rejects_a_non_integer_path():
    assert _map(_span(path="/users/abc")).status == "unmapped"


def test_same_shape_in_two_files_is_ambiguous_not_chosen():
    eps = [_ep("GET", "/ping", "a", file="a.py"), _ep("GET", "/ping", "b", file="b.py")]
    m = _map(_span(route="/ping", path="/ping"), eps)
    assert m.status == "ambiguous" and len(m.candidates) == 2


def test_non_server_spans_are_ignored_by_map_spans():
    assert map_spans([_span(server=False)], index_endpoints(_ev(ENDPOINTS))) == [None]


# ------------------------------------------------------------ symbols

MODULES = [
    {"path": "app/users_controller.rb", "symbols": {"functions": [{"name": "show", "start_line": 3}, {"name": "index", "start_line": 8}],
                                                    "classes": [{"name": "UsersController"}]}},
    {"path": "app/pages_controller.rb", "symbols": {"functions": [{"name": "show", "start_line": 3}], "classes": [{"name": "PagesController"}]}},
    {"path": "app.py", "symbols": {"functions": [{"name": "get_user", "start_line": 10}, {"name": "dup", "start_line": 20}], "classes": []}},
    {"path": "other.py", "symbols": {"functions": [{"name": "dup", "start_line": 5}], "classes": []}},
]


def test_handler_resolves_in_the_endpoint_file_then_by_controller_class():
    idx = SymbolIndex(_ev([], MODULES))
    assert idx.handler_of(_ep("GET", "/u", "get_user", file="app.py"))["line"] == 10
    row = idx.handler_of(_ep("GET", "/u/:id", "users#show", file="config/routes.rb"))
    assert (row["file"], row["name"]) == ("app/users_controller.rb", "show")
    assert idx.handler_of(_ep("GET", "/x", "<inline handler>")) is None
    assert idx.handler_of(_ep("GET", "/x", "unknown")) is None


def test_ambiguous_handler_name_resolves_to_nothing():
    idx = SymbolIndex(_ev([], MODULES))
    assert idx.handler_of(_ep("GET", "/x", "dup", file="elsewhere.py")) is None


def test_code_attributes_resolve_by_file_or_by_class():
    idx = SymbolIndex(_ev([], MODULES))
    by_file = idx.from_code_attributes(_span(code_function="get_user", code_filepath="/srv/app/app.py"))
    assert by_file["file"] == "app.py"
    by_class = idx.from_code_attributes(_span(code_function="show", code_namespace="Api::UsersController"))
    assert by_class["file"] == "app/users_controller.rb"
    assert idx.from_code_attributes(_span(code_function="show")) is None  # nothing says which show
    assert idx.from_code_attributes(_span(code_function="dup", code_filepath="missing.py")) is None


# ------------------------------------------------------------ aggregation


def test_build_observations_counts_everything_and_keeps_unmapped_visible():
    evidence = _ev(ENDPOINTS, MODULES)
    spans = [
        _span(route="/users/{id}", path="/users/7", status=200, code_function="get_user", code_filepath="app.py"),
        _span(route="/users/{id}", path="/users/8", status=500),
        _span(route="/", path="/orders", status=404),
        _span(route="/ping", path="/ping", method="GET"),
        _span(server=False, code_function="show", code_namespace="UsersController"),
    ]
    obs = build_observations(evidence, spans)
    assert obs["spans"] == {"total": 5, "http_server": 4, "mapped": 2, "ambiguous": 0, "unmapped": 2}
    (ep,) = obs["endpoints"]
    assert (ep["path"], ep["spans"], ep["status_codes"]) == ("/users/<int:id>", 2, {"200": 1, "500": 1})
    assert obs["unmapped_reasons"] == {"no_matching_endpoint": 1, "route_contradicts_path": 1}
    assert {(s["file"], s["name"]): s["via"] for s in obs["symbols"]} == {
        ("app.py", "get_user"): ["code_attributes", "endpoint_handler"],
        ("app/users_controller.rb", "show"): ["code_attributes"],
    }
    assert obs["window"] == {"start_unix_nano": 10, "end_unix_nano": 20}


def test_ambiguous_spans_are_listed_with_candidates():
    eps = [_ep("GET", "/ping", "a", file="a.py"), _ep("GET", "/ping", "b", file="b.py")]
    obs = build_observations(_ev(eps), [_span(route="/ping", path="/ping")] * 3)
    assert obs["spans"]["ambiguous"] == 3
    assert obs["ambiguous"][0]["spans"] == 3 and len(obs["ambiguous"][0]["candidates"]) == 2
    assert obs["endpoints"] == []


def test_unmapped_examples_are_capped():
    spans = [_span(route=f"/nope{i}", path=f"/nope{i}") for i in range(60)]
    obs = build_observations(_ev(ENDPOINTS), spans)
    assert obs["unmapped_reasons"]["no_matching_endpoint"] == 60
    assert len(obs["unmapped_examples"]) == 25


def test_a_span_counts_once_per_symbol_even_when_handler_and_code_attributes_name_it():
    modules = [{"path": "app.py", "symbols": {"functions": [{"name": "get_user", "start_line": 3}], "classes": []}}]
    evidence = _ev([_ep("GET", "/users/<int:id>", "get_user", file="app.py")], modules)
    spans = [_span(route="/users/{id}", path="/users/7", status=200, code_function="get_user", code_filepath="app.py")]
    (sym,) = build_observations(evidence, spans)["symbols"]
    assert (sym["spans"], sym["status_codes"], sym["via"]) == (1, {"200": 1}, ["code_attributes", "endpoint_handler"])


def test_code_filepath_must_match_on_a_directory_boundary():
    modules = [{"path": "views.py", "symbols": {"functions": [{"name": "index", "start_line": 1}], "classes": []}}]
    idx = SymbolIndex(_ev([], modules))
    assert idx.from_code_attributes(_span(code_function="index", code_filepath="/srv/legacy_views.py")) is None
    assert idx.from_code_attributes(_span(code_function="index", code_filepath="/srv/app/views.py"))["file"] == "views.py"


def test_path_inference_does_not_guess_whether_an_empty_catch_all_matches():
    assert _map(_span(path="/files/")).status == "unmapped"  # Express 5: 404; Gin: served. The span does not say.
    assert _map(_span(path="/files/a/b")).endpoint.data["handler"] == "get_file"
    # With a route attribute the framework did say, so the empty catch-all is believed.
    m = _map(_span(route="/files/<path:name>", path="/files/"))
    assert (m.status, m.confidence, m.endpoint.data["handler"]) == ("mapped", "exact", "get_file")


def test_a_route_printed_without_its_regex_still_names_the_endpoint_that_has_one():
    # aiohttp prints `/files/{name}` for a route declared `/files/{name:.*}`
    eps = [_ep("GET", "/files/{name:.*}", "get_file"), _ep("GET", "/health", "health")]
    m = _map(_span(route="/files/{name}", path="/files/a/b"), eps)
    assert (m.status, m.confidence, m.endpoint.data["handler"]) == ("mapped", "template", "get_file")


def test_the_relaxed_route_match_is_not_used_when_two_endpoints_fit():
    eps = [_ep("GET", "/files/{name:.*}", "a", line=1), _ep("GET", "/files/*rest", "b", line=2)]
    assert _map(_span(route="/files/{name}", path="/files/a"), eps).status == "ambiguous"


def test_a_trailing_slash_the_route_does_not_declare_is_not_inferred_from_the_path():
    # Starlette answers `/items/` for a route declared `/items` with a redirect; the span's route is only a mount prefix
    eps = [_ep("GET", "/api/v1/items", "list_items")]
    redirect = _map(_span(route="/api/v1", path="/api/v1/items/", status=307), eps)
    assert redirect.status == "unmapped"
    served = _map(_span(route="/api/v1", path="/api/v1/items", status=200), eps)
    assert (served.status, served.confidence) == ("mapped", "path_inferred")
    slash_declared = _map(_span(path="/items/"), [_ep("GET", "/items/", "x")])
    assert slash_declared.status == "mapped"


def test_a_negative_number_is_not_inferred_onto_an_integer_parameter_from_the_path_alone():
    eps = [_ep("GET", "/users/<int:id>", "get_user")]
    assert _map(_span(path="/users/-4"), eps).status == "unmapped"
    assert _map(_span(path="/users/4"), eps).status == "mapped"
    # when the framework names the route it is believed, even for `-4` (ASP.NET accepts a signed int)
    assert _map(_span(route="/users/{id:int}", path="/users/-4"), eps).status == "mapped"


def test_a_scope_that_only_ever_reports_a_root_catch_all_is_not_taken_at_its_word():
    # @hono/otel starts its span before routing, so every span says http.route=/*, whatever handler ran.
    eps = [_ep("GET", "/health", "health"), _ep("GET", "/users/<int:id>", "get_user")]
    spans = [_span(route="/*", path="/health"), _span(route="/*", path="/users/7"), _span(route="/*", path="/nope")]
    for s in spans:
        s.service, s.scope = "svc", "hono"
    got = map_spans(spans, index_endpoints(_ev(eps)))
    assert [m.status for m in got] == ["mapped", "mapped", "unmapped"]  # the path decides, strictly
    assert got[0].confidence == "path_inferred"


def test_a_declared_catch_all_route_is_still_believed():
    eps = [_ep("GET", "/*", "not_found"), _ep("GET", "/health", "health")]
    spans = [_span(route="/*", path="/anything")]
    spans[0].service, spans[0].scope = "svc", "hono"
    assert map_spans(spans, index_endpoints(_ev(eps)))[0].endpoint.data["handler"] == "not_found"


def test_a_scope_that_also_reports_real_routes_keeps_its_catch_all_spans_as_they_were():
    eps = [_ep("GET", "/health", "health")]
    spans = [_span(route="/health", path="/health"), _span(route="/*", path="/health")]
    for s in spans:
        s.service, s.scope = "svc", "lib"
    assert [m.status for m in map_spans(spans, index_endpoints(_ev(eps)))] == ["mapped", "unmapped"]  # `/*` names no endpoint, and is not ignored here


def test_a_request_path_is_never_inferred_onto_an_unresolved_endpoint():
    partial = _ep("GET", "/articles", "list")
    partial["unresolved"] = True  # real path is <runtime prefix>/articles
    assert _map(_span(path="/articles"), [partial]).status == "unmapped"
    # but a route the framework itself reports is believed
    assert _map(_span(route="/articles", path="/articles"), [partial]).status == "mapped"


def test_parent_child_code_spans_create_separate_observed_edges_and_private_exception_summaries():
    modules = [
        {"path": "client.py", "symbols": {"functions": [{"name": "load_user", "start_line": 2}], "classes": []}},
        {"path": "app.py", "symbols": {"functions": [{"name": "get_user", "start_line": 3}], "classes": []}},
    ]
    evidence = _ev([_ep("GET", "/users/<int:id>", "get_user", file="app.py")], modules)
    root = _span(server=False, service="web", code_function="load_user", code_filepath="client.py",
                 trace_id="a" * 32, span_id="1" * 16)
    child = _span(route="/users/{id}", path="/users/7", service="api", code_function="get_user", code_filepath="app.py",
                  trace_id="a" * 32, span_id="2" * 16, parent_span_id="1" * 16,
                  exception_types=["ValueError", "ValueError"])
    orphan = _span(server=False, code_function="get_user", code_filepath="app.py",
                   trace_id="b" * 32, span_id="3" * 16, parent_span_id="4" * 16)
    observations = build_observations(evidence, [root, child, orphan])
    edge = observations["observed_call_edges"][0]
    assert (edge["from"]["symbol"], edge["to"]["symbol"], edge["spans"]) == ("load_user", "get_user", 1)
    assert (edge["edge_kind"], edge["evidence_type"], edge["source"]) == ("OBSERVED_CALLS", "observed", "otlp")
    assert observations["observed_call_coverage"]["unlinked_parented_spans"] == 1
    exception = observations["exception_events"]
    assert exception["total_events"] == 2
    assert exception["groups"][0]["endpoint"]["path"] == "/users/<int:id>"
    assert "password-secret" not in str(exception) and "stacktrace" not in str(exception)


def test_observed_query_includes_only_runtime_edges_related_to_target_symbol():
    from aletheore.trace_evidence.query import find_observed
    modules = [
        {"path": "client.py", "symbols": {"functions": [{"name": "load_user", "start_line": 2}], "classes": []}},
        {"path": "app.py", "symbols": {"functions": [{"name": "get_user", "start_line": 3}], "classes": []}},
    ]
    evidence = _ev([_ep("GET", "/users/<int:id>", "get_user", file="app.py")], modules)
    stored = {"schema_version": 1, "observed_call_edges": [
        {"from": {"file": "client.py", "symbol": "load_user"}, "to": {"file": "app.py", "symbol": "get_user"},
         "edge_kind": "OBSERVED_CALLS", "evidence_type": "observed", "source": "otlp", "spans": 2},
        {"from": {"file": "x.py", "symbol": "other"}, "to": {"file": "y.py", "symbol": "elsewhere"},
         "edge_kind": "OBSERVED_CALLS", "evidence_type": "observed", "source": "otlp", "spans": 1},
    ], "exception_events": {"groups": []}}
    result = find_observed(stored, evidence, "client.py:load_user")
    assert len(result["observed_call_edges"]) == 1
    assert result["observed_call_edges"][0]["to"]["symbol"] == "get_user"
