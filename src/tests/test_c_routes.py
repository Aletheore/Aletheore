from aletheore.endpoints import map_api_endpoints
from aletheore.http_client_calls import map_http_clients


def test_c_http_server_path_registrations_are_retained_as_any(tmp_path):
    (tmp_path / "server.c").write_text(r'''
#include <event2/http.h>
#include <civetweb.h>
#include "mongoose.h"
void routes(struct mg_context *ctx, struct evhttp *http) {
  mg_set_request_handler(ctx, "/api/users/*", users, NULL);
  evhttp_set_cb(http, "/health", health, NULL);
  if (mg_http_match_uri(hm, "/api/items/#")) handle_items(hm);
}
''')
    result = map_api_endpoints(tmp_path)
    assert {(e["framework"], e["method"], e["path"]) for e in result["endpoints"]} == {
        ("civetweb", "ANY", "/api/users/*"),
        ("libevent", "ANY", "/health"),
        ("mongoose", "ANY", "/api/items/{path}"),
    }
    assert all("method checks are not resolved" in e["note"] for e in result["endpoints"])
    mongoose = next(e for e in result["endpoints"] if e["framework"] == "mongoose")
    assert mongoose["confidence"] == "inferred" and "wildcard normalized" in mongoose["note"]


def test_c_route_registration_ignores_comments_and_non_route_strings(tmp_path):
    (tmp_path / "server.c").write_text(r'''
// kore_route("/comment", handler);
const char *example = "onion_url_add(url, '/example', handler, NULL)";
void routes(void *url) { onion_url_add(url, "/actual", handler, NULL); }
const char *mongoose_example = "mg_http_match_uri(hm, '/fake')";
''')
    result = map_api_endpoints(tmp_path)
    assert [(e["framework"], e["path"]) for e in result["endpoints"]] == [("onion", "/actual")]


def test_common_cpp_server_frameworks_are_mapped(tmp_path):
    (tmp_path / "server.cpp").write_text(r'''
#include <httplib.h>
#include <crow.h>
#include <drogon/drogon.h>
#include <wfrest/HttpServer.h>
#include <cinatra.hpp>
#include <event2/http.h>
httplib::Server svr;
svr.Get("/httplib", handler);
CROW_ROUTE(app, "/crow/<int>").methods("POST"_method);
ENDPOINT("GET", "/oat/{id}", handler);
Routes::Get(router, "/pistache", handler);
ADD_METHOD_TO(Controller::get, "/drogon", Get);
wfrest::HttpServer server;
server.GET("/wfrest", handler);
server.set_http_handler<GET, POST>("/cinatra", handler);
evhttp_set_cb(http, "/cpp-c-api", handler, NULL);
''')
    result = map_api_endpoints(tmp_path)
    assert {(e["framework"], e["method"], e["path"]) for e in result["endpoints"]} == {
        ("cpp_httplib", "GET", "/httplib"),
        ("crow", "POST", "/crow/{int}"),
        ("oatpp", "GET", "/oat/{id}"),
        ("pistache", "GET", "/pistache"),
        ("drogon", "GET", "/drogon"),
        ("wfrest", "GET", "/wfrest"),
        ("cinatra", "GET", "/cinatra"),
        ("cinatra", "POST", "/cinatra"),
        ("libevent", "ANY", "/cpp-c-api"),
    }


def test_cpp_route_examples_inside_strings_are_not_routes(tmp_path):
    (tmp_path / "server.cpp").write_text(r'''
#include <crow.h>
const char *example = "CROW_ROUTE(app, '/fake').methods('POST'_method)";
const char *raw_example = R"code(CROW_ROUTE(app, "/raw-fake");)code";
CROW_ROUTE(app, "/actual");
''')
    result = map_api_endpoints(tmp_path)
    assert [(e["framework"], e["path"]) for e in result["endpoints"]] == [("crow", "/actual")]


def test_mongoose_uri_guard_matches_a_client_path_as_inferred(tmp_path):
    (tmp_path / "server.c").write_text('''#include "mongoose.h"
if (mg_http_match_uri(hm, "/api/items/#")) handle_items(hm);
''')
    (tmp_path / "client.ts").write_text("fetch('/api/items/42');\n")
    routes = map_api_endpoints(tmp_path)
    result = map_http_clients(tmp_path, routes)
    assert len(result["matches"]) == 1
    assert result["matches"][0]["endpoint_framework"] == "mongoose"
    assert result["matches"][0]["confidence"] == "inferred"


def test_quoted_spans_finds_cpp_raw_string_without_slicing():
    from aletheore.text_routes import _quoted_spans

    src = 'const char* s = R"delim(hello /api)delim";'
    spans = _quoted_spans(src)
    assert len(spans) == 1
    assert src[spans[0][0]:spans[0][1]] == 'R"delim(hello /api)delim"'
