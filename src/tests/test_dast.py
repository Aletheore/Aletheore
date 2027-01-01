from email.message import Message
import html
import json
import sys
import types
from urllib.parse import parse_qs, urlsplit

import pytest
from typer.testing import CliRunner

from aletheore.cli import app
from aletheore.dast import (
    MAX_DAST_TIMEOUT_SECONDS,
    dast_to_sarif,
    discover_web_routes,
    load_request_bodies,
    load_openapi_endpoints,
    load_access_rules,
    merge_endpoints,
    run_dast,
    save_dast,
    save_dast_sarif,
)

runner = CliRunner()


class _Response:
    def __init__(self, headers=None, body=b"", status=200):
        self.status = status
        self.headers = Message()
        response_headers = {"Content-Type": "application/json", **(headers or {})}
        for key, value in response_headers.items():
            self.headers[key] = value
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _limit):
        return self.body


class _FakeOpener:
    def __init__(self, cors_origin="reflect", database_error=False, baseline_database_error=False, status=200):
        self.cors_origin = cors_origin
        self.database_error = database_error
        self.baseline_database_error = baseline_database_error
        self.status = status
        self.requests = []

    def open(self, request, timeout):
        assert timeout > 0
        self.requests.append(request)
        if request.get_method() == "OPTIONS":
            allowed_origin = request.get_header("Origin") if self.cors_origin == "reflect" else self.cors_origin
            return _Response({
                "Access-Control-Allow-Origin": allowed_origin,
                "Access-Control-Allow-Credentials": "true",
                "Access-Control-Allow-Methods": "GET",
            })
        query = parse_qs(urlsplit(request.full_url).query)
        if self.database_error and query or self.baseline_database_error:
            return _Response(body=b"sqlite3.OperationalError: near quote: syntax error")
        body = next((value for values in query.values() for value in values if value.startswith("aletheore_")), "").encode()
        response_headers = {}
        if request.get_header("Origin"):
            response_headers = {
                "Access-Control-Allow-Origin": (
                    request.get_header("Origin") if self.cors_origin == "reflect" else self.cors_origin
                ),
                "Access-Control-Allow-Credentials": "true",
            }
        return _Response(response_headers, body=body, status=self.status)


class _HtmlProbeOpener(_FakeOpener):
    def __init__(self, *, escape_input=False):
        super().__init__()
        self.escape_input = escape_input

    def open(self, request, timeout):
        if request.get_method() == "OPTIONS":
            return super().open(request, timeout)
        self.requests.append(request)
        query = parse_qs(urlsplit(request.full_url).query)
        value = query.get("aletheore_probe", query.get("q", [""]))[0]
        if self.escape_input:
            value = html.escape(value)
        return _Response({"Content-Type": "text/html; charset=utf-8"}, f"<html><body>{value}</body></html>".encode())


class _PolicyOpener(_FakeOpener):
    def __init__(self, policy):
        super().__init__()
        self.policies = policy if isinstance(policy, list) else [policy]

    def open(self, request, timeout):
        if request.get_method() == "OPTIONS":
            return super().open(request, timeout)
        self.requests.append(request)
        response = _Response(
            {"Content-Type": "text/html; charset=utf-8"},
            b"<html><script>ready()</script></html>",
        )
        for policy in self.policies:
            response.headers.add_header("Content-Security-Policy", policy)
        return response


class _CookieOpener(_FakeOpener):
    def __init__(self, cookies):
        super().__init__(cors_origin="https://other.example")
        self.cookies = cookies

    def open(self, request, timeout):
        response = super().open(request, timeout)
        for cookie in self.cookies:
            response.headers.add_header("Set-Cookie", cookie)
        return response


class _CrawlOpener(_FakeOpener):
    root_html = (
        '<a href="/app/same?x=1">same</a>'
        '<a href="/app/same?y=2">same with another query</a>'
        '<a href="https://outside.example/never">external</a>'
        '<a href="/outside-prefix">outside base path</a>'
        '<a href="/app/%2e%2e/escape">encoded traversal</a>'
        '<a href="/app/%252525252e%252525252e%252525252fescape">nested encoded traversal</a>'
        '<a href="/app/static.js">asset</a>'
        '<form action="/app/search" method="get"><input name="q"><input name="category"><input type="file" name="upload"></form>'
        '<form action="/app/delete?id=1" method="post"><input name="id"><input name="note"></form>'
    ).encode()

    def open(self, request, timeout):
        if request.get_method() == "OPTIONS":
            return super().open(request, timeout)
        self.requests.append(request)
        path = urlsplit(request.full_url).path
        body = self.root_html if path == "/app" else b"<html><body>child</body></html>"
        return _Response({"Content-Type": "text/html"}, body)


def test_run_dast_checks_reflection_and_real_cors_origin_reflection(monkeypatch):
    import aletheore.dast as dast

    opener = _FakeOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast([{"method": "GET", "path": "/api/users"}], "http://example.test")
    rule_ids = {finding["rule_id"] for finding in result["findings"]}

    assert result["mode"] == "low-impact GET/OPTIONS checks"
    assert result["results"][0]["status_code"] == 200
    assert "reflected-input" in rule_ids
    assert "cors-reflected-origin-credentials" in rule_ids
    findings_by_rule = {finding["rule_id"]: finding for finding in result["findings"]}
    assert findings_by_rule["cors-reflected-origin-credentials"]["cwe"] == ["CWE-942"]
    assert "cwe" not in findings_by_rule["reflected-input"]
    # JSON APIs do not need browser document policies such as CSP or framing controls.
    assert "missing-csp" not in rule_ids
    assert "missing-frame-protection" not in rule_ids
    assert [request.get_method() for request in opener.requests] == ["GET", "OPTIONS", "GET", "GET"]
    assert result["requests_attempted"] == 4
    assert result["query_probes_planned"] == result["query_probes_attempted"] == 1
    assert result["active_check_routes_skipped"] == 0


def test_dast_flags_unsafe_script_csp_but_accepts_nonce_policy(monkeypatch):
    import aletheore.dast as dast

    endpoint = [{"method": "GET", "path": "/page"}]
    monkeypatch.setattr(
        dast, "_NO_REDIRECT_OPENER",
        _PolicyOpener("default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' *"),
    )
    unsafe = run_dast(endpoint, "http://example.test")
    unsafe_findings = {finding["rule_id"]: finding for finding in unsafe["findings"]}
    assert "weak-script-csp" in unsafe_findings
    assert "unsafe-eval" in unsafe_findings["weak-script-csp"]["message"]
    assert "wildcard script source" in unsafe_findings["weak-script-csp"]["evidence"]

    monkeypatch.setattr(
        dast, "_NO_REDIRECT_OPENER",
        _PolicyOpener("default-src 'self'; script-src 'self' 'nonce-abc123'"),
    )
    safe = run_dast(endpoint, "http://example.test")
    assert not any(finding["rule_id"] == "weak-script-csp" for finding in safe["findings"])

    monkeypatch.setattr(
        dast, "_NO_REDIRECT_OPENER",
        _PolicyOpener("script-src 'unsafe-eval'; script-src-elem 'self'"),
    )
    eval_policy = run_dast(endpoint, "http://example.test")
    eval_finding = next(finding for finding in eval_policy["findings"] if finding["rule_id"] == "weak-script-csp")
    assert eval_finding["evidence"] == "unsafe-eval"

    monkeypatch.setattr(
        dast, "_NO_REDIRECT_OPENER",
        _PolicyOpener("object-src 'none'; base-uri 'self'"),
    )
    missing_script_policy = run_dast(endpoint, "http://example.test")
    missing_finding = next(
        finding for finding in missing_script_policy["findings"]
        if finding["rule_id"] == "weak-script-csp"
    )
    assert "no effective script directive" in missing_finding["evidence"]

    monkeypatch.setattr(
        dast, "_NO_REDIRECT_OPENER",
        _PolicyOpener("script-src-elem 'self'; script-src-attr 'unsafe-inline'"),
    )
    inline_attribute_policy = run_dast(endpoint, "http://example.test")
    inline_finding = next(
        finding for finding in inline_attribute_policy["findings"]
        if finding["rule_id"] == "weak-script-csp"
    )
    assert "unsafe-inline" in inline_finding["evidence"]

    monkeypatch.setattr(
        dast, "_NO_REDIRECT_OPENER",
        _PolicyOpener("script-src 'self'; script-src-elem 'self'; script-src-attr 'unsafe-inline' 'nonce-abc123'"),
    )
    nonce_attribute_policy = run_dast(endpoint, "http://example.test")
    nonce_attribute_finding = next(
        finding for finding in nonce_attribute_policy["findings"]
        if finding["rule_id"] == "weak-script-csp"
    )
    assert nonce_attribute_finding["evidence"] == "unsafe-inline"

    monkeypatch.setattr(
        dast, "_NO_REDIRECT_OPENER",
        _PolicyOpener("script-src 'unsafe-inline' 'nonce-abc123'"),
    )
    nonce_fallback_policy = run_dast(endpoint, "http://example.test")
    nonce_fallback_finding = next(
        finding for finding in nonce_fallback_policy["findings"]
        if finding["rule_id"] == "weak-script-csp"
    )
    assert nonce_fallback_finding["evidence"] == "unsafe-inline"

    monkeypatch.setattr(
        dast, "_NO_REDIRECT_OPENER",
        _PolicyOpener(["script-src 'self'", "script-src 'unsafe-inline' *"]),
    )
    multiple_policies = run_dast(endpoint, "http://example.test")
    assert not any(finding["rule_id"] == "weak-script-csp" for finding in multiple_policies["findings"])


@pytest.mark.parametrize(
    "policies,weak",
    [
        (["base-uri *"], True),
        (["base-uri https:"], True),
        (["base-uri 'self'"], False),
        (["base-uri *", "base-uri 'self'"], False),
        (["script-src 'self'; base-uri *", "default-src 'self'"], True),
    ],
)
def test_dast_reports_only_effectively_broad_base_uri_csp(monkeypatch, policies, weak):
    import aletheore.dast as dast

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", _PolicyOpener(policies))
    result = run_dast([{"method": "GET", "path": "/page"}], "http://example.test")
    findings = [finding for finding in result["findings"] if finding["rule_id"] == "weak-base-uri-csp"]

    assert bool(findings) is weak
    if weak:
        assert findings[0]["cwe"] == ["CWE-693"]


def test_dast_checks_host_and_secure_cookie_prefix_constraints(monkeypatch):
    import aletheore.dast as dast

    valid_cookies = [
        "__Host-session=abc; Secure; HttpOnly; SameSite=Lax; Path=/",
        "__Secure-session=abc; Secure; HttpOnly; SameSite=None; Path=/app",
    ]
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", _CookieOpener(valid_cookies))
    valid = run_dast([{"method": "GET", "path": "/api"}], "http://example.test")
    assert not any(finding["rule_id"] == "cookie-flags" for finding in valid["findings"])

    invalid_cookies = [
        "__Host-bad=abc; Secure; HttpOnly; SameSite=Lax; Path=/app; Domain=example.test",
        "__Secure-bad=abc; HttpOnly; SameSite=Strict; Path=/",
        "session=abc; Secure; HttpOnly; SameSite=Default",
    ]
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", _CookieOpener(invalid_cookies))
    invalid = run_dast([{"method": "GET", "path": "/api"}], "http://example.test")
    findings = [finding for finding in invalid["findings"] if finding["rule_id"] == "cookie-flags"]

    assert len(findings) == 3
    assert any("__Host- cookies must not set Domain" in item["evidence"] for item in findings)
    assert any("__Host- cookies require Path=/" in item["evidence"] for item in findings)
    assert any("missing secure" in item["evidence"] for item in findings)
    assert any("SameSite must be Lax, Strict, or None" in item["evidence"] for item in findings)
    assert next(item for item in findings if "missing secure" in item["evidence"])["cwe"] == ["CWE-614"]
    assert next(item for item in findings if "SameSite must" in item["evidence"])["cwe"] == ["CWE-1275"]
    assert "cwe" not in next(item for item in findings if "must not set Domain" in item["evidence"])

@pytest.mark.parametrize(
    "policies,missing",
    [
        (["frame-ancestors *"], True),
        (["frame-ancestors https:"], True),
        (["frame-ancestors 'self'"], False),
        (["frame-ancestors https://trusted.example"], False),
        (["frame-ancestors *", "frame-ancestors 'none'"], False),
        (["frame-ancestors *", "frame-ancestors http:"], True),
    ],
)
def test_dast_requires_effective_restrictive_frame_ancestors(monkeypatch, policies, missing):
    import aletheore.dast as dast

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", _PolicyOpener(policies))
    result = run_dast([{"method": "GET", "path": "/page"}], "http://example.test")

    assert any(finding["rule_id"] == "missing-frame-protection" for finding in result["findings"]) is missing


def test_dast_frame_protection_validates_x_frame_options_values():
    from email.message import Message

    from aletheore.dast import _has_frame_protection

    headers = Message()
    headers["X-Frame-Options"] = "ALLOWALL"
    assert not _has_frame_protection(headers)
    headers.replace_header("X-Frame-Options", "SAMEORIGIN")
    assert _has_frame_protection(headers)


def test_csp_uses_first_duplicate_directive_and_reports_missing_policy(monkeypatch):
    import aletheore.dast as dast

    assert dast._weak_script_csp(["script-src 'unsafe-inline'; script-src 'self'"]) == ["unsafe-inline"]
    assert dast._weak_script_csp(["script-src 'self'; script-src 'unsafe-inline'"]) == []
    assert dast._weak_script_csp([]) == ["no effective script directive"]

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", _HtmlProbeOpener())
    result = run_dast([{"method": "GET", "path": "/page"}], "http://example.test")
    findings = {finding["rule_id"]: finding for finding in result["findings"]}

    assert "missing-csp" in findings
    assert findings["weak-script-csp"]["evidence"] == "no effective script directive"


def test_dast_substitutes_route_parameters_and_keeps_original_path(monkeypatch):
    import aletheore.dast as dast

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", _FakeOpener())
    result = run_dast([{"method": "GET", "path": "/users/<int:user_id>"}], "http://example.test")
    entry = result["results"][0]

    assert entry["endpoint"]["path"] == "/users/<int:user_id>"
    assert entry["url"].endswith("/users/1")


def test_crawler_follows_only_same_origin_links_and_get_forms(monkeypatch):
    import aletheore.dast as dast

    opener = _CrawlOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    discovery = discover_web_routes("http://example.test/app", max_pages=10)
    by_path = {endpoint["path"]: endpoint for endpoint in discovery["endpoints"]}
    requested_hosts = {urlsplit(request.full_url).hostname for request in opener.requests}

    assert {"/", "/same", "/search"}.issubset(by_path)
    assert by_path["/same"]["query_parameters"] == ["x", "y"]
    assert by_path["/search"]["query_parameters"] == ["q", "category"]
    assert "/delete" not in by_path
    assert "/outside-prefix" not in by_path
    assert "/escape" not in by_path
    assert "/../escape" not in by_path
    assert "/static.js" not in by_path
    assert requested_hosts == {"example.test"}
    assert "query_value_hints" not in json.dumps(discovery)


def test_crawler_discovers_post_forms_only_when_write_form_opt_in_is_enabled(monkeypatch):
    import aletheore.dast as dast

    opener = _CrawlOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    default_routes = discover_web_routes("http://example.test/app", max_pages=10)
    write_routes = discover_web_routes(
        "http://example.test/app", max_pages=10, include_write_forms=True,
    )

    assert not any(route["method"] == "POST" for route in default_routes["endpoints"])
    post = next(route for route in write_routes["endpoints"] if route["method"] == "POST")
    assert post["path"] == "/delete"
    assert post["form_parameters"] == ["id", "note"]
    assert post["query_parameters"] == ["id", "note"]
    assert "query_value_hints" not in json.dumps(write_routes)
    assert write_routes["requests_attempted"] == write_routes["pages_visited"]


def _fake_browser(monkeypatch, pages, *, redirects=None, subresources=()):
    """Stand in for Playwright. Returns the (url, method, action) decisions and the (url, headers) actually requested."""
    redirects = redirects or {}
    decisions = []

    fetched_headers = []

    class BrowserRequest:
        frame = types.SimpleNamespace(parent_frame=None)

        def __init__(self, url, method="GET", page=False):
            self.url = url
            self.method = method
            self.headers = {"accept": "*/*", "user-agent": "browser"}
            self.page = page

        def is_navigation_request(self):
            return self.page

    class BrowserRoute:
        def __init__(self, url, method="GET", page=False):
            self.request = BrowserRequest(url, method, page)
            self.action = None

        def fetch(self, *, url, headers, max_redirects, timeout):
            assert max_redirects == 0
            fetched_headers.append((url, headers))
            target = redirects.get(urlsplit(url).path)
            return types.SimpleNamespace(status=302 if target else 200, headers={"location": target} if target else {})

        def fulfill(self, *, response):
            self.action = "continue"
            decisions.append((self.request.url, self.request.method, self.action))

        def abort(self, error_code):
            assert error_code == "aborted"
            self.action = "abort"
            decisions.append((self.request.url, self.request.method, self.action))

    class BrowserResponse:
        status = 200

        def all_headers(self):
            return {"content-type": "text/html; charset=utf-8"}

    class BrowserPage:
        def route(self, _pattern, handler):
            self.route_handler = handler

        def set_default_navigation_timeout(self, _timeout):
            pass

        def goto(self, url, wait_until):
            assert wait_until == "domcontentloaded"
            self.current_url = url
            document = BrowserRoute(url, page=True)
            self.route_handler(document)
            if document.action == "abort":
                raise RuntimeError("net::ERR_ABORTED")
            for subresource in subresources:
                self.route_handler(BrowserRoute(subresource))
            self.route_handler(BrowserRoute("https://cdn.example.test/app.js"))
            self.route_handler(BrowserRoute("http://example.test/outside"))
            self.route_handler(BrowserRoute("http://example.test/app/api", "POST"))
            self.route_handler(BrowserRoute("http://example.test/app/assets/app.js"))
            return BrowserResponse()

        def wait_for_timeout(self, _milliseconds):
            pass

        def content(self):
            return pages.get(urlsplit(self.current_url).path, "<html><body>page</body></html>")

    class BrowserContext:
        def route(self, _pattern, handler):
            self.route_handler = handler

        def new_page(self):
            self.page = BrowserPage()
            self.page.route_handler = self.route_handler
            return self.page

    class Browser:
        def new_context(self, **kwargs):
            assert "extra_http_headers" not in kwargs  # they would follow a redirect to another origin
            assert kwargs["user_agent"] == "Aletheore-DAST/1"
            assert kwargs["service_workers"] == "block"
            self.context = BrowserContext()
            return self.context

        def close(self):
            pass

    class Chromium:
        def launch(self, *, headless):
            assert headless is True
            self.browser = Browser()
            return self.browser

    class PlaywrightManager:
        chromium = Chromium()

        def stop(self):
            pass

    class PlaywrightContext:
        def start(self):
            return PlaywrightManager()

    fake_playwright = types.ModuleType("playwright")
    fake_playwright.__path__ = []
    fake_sync_api = types.ModuleType("playwright.sync_api")
    fake_sync_api.Error = RuntimeError
    fake_sync_api.sync_playwright = PlaywrightContext
    monkeypatch.setitem(sys.modules, "playwright", fake_playwright)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync_api)
    return decisions, fetched_headers


def test_javascript_crawler_finds_client_rendered_routes_and_filters_browser_requests(monkeypatch):
    import aletheore.dast as dast

    monkeypatch.setattr(dast, "MAX_DAST_BROWSER_REQUESTS", 5)
    decisions, fetched = _fake_browser(
        monkeypatch, {"/app": '<html><body><a href="/app/client?from=render">loaded by JS</a></body></html>'},
    )

    discovery = dast.discover_web_routes(
        "http://example.test/app", render_javascript=True, max_pages=5,
    )

    routes = {endpoint["path"] for endpoint in discovery["endpoints"]}
    assert routes == {"/", "/client"}
    assert discovery["javascript_rendering"] is True
    assert discovery["pages_visited"] == 2
    assert ("https://cdn.example.test/app.js", "GET", "abort") in decisions
    assert ("http://example.test/outside", "GET", "abort") in decisions
    assert ("http://example.test/app/api", "POST", "abort") in decisions
    assert ("http://example.test/app/assets/app.js", "GET", "continue") in decisions
    assert ("http://example.test/app/client?from=render", "GET", "abort") in decisions
    assert discovery["browser_requests_truncated"] is True
    assert discovery["truncated"] is True
    assert {url for url, _headers in fetched} == {"http://example.test/app", "http://example.test/app/assets/app.js"}


def test_javascript_crawler_keeps_credentials_on_the_target_origin_across_redirects(monkeypatch):
    import aletheore.dast as dast

    decisions, fetched = _fake_browser(
        monkeypatch,
        {"/app": '<a href="/app/go">1</a><a href="/app/old">2</a>', "/app/new/": '<a href="relative">r</a>'},
        redirects={
            "/app/go": "http://other.test/app", "/app/pixel": "//other.test/pixel", "/app/old": "/app/new/",
            "/app/malformed": "http://[bad",
        },
        subresources=("http://example.test/app/pixel", "http://example.test/app/malformed"),
    )
    discovery = dast.discover_web_routes(
        "http://example.test/app", render_javascript=True, headers={"Authorization": "Bearer test-only"},
    )

    assert fetched and all(url.startswith("http://example.test/app") for url, _headers in fetched)
    assert all(headers["Authorization"] == "Bearer test-only" for _url, headers in fetched)
    assert ("http://example.test/app/go", "GET", "abort") in decisions
    assert ("http://example.test/app/pixel", "GET", "abort") in decisions
    assert ("http://example.test/app/malformed", "GET", "abort") in decisions
    # a same-origin redirect is followed, and relative links resolve against the page it led to
    assert "/new/relative" in {endpoint["path"] for endpoint in discovery["endpoints"]}


def test_javascript_crawler_does_not_send_a_state_changing_request_a_page_script_makes(monkeypatch):
    import aletheore.dast as dast

    _decisions, fetched = _fake_browser(
        monkeypatch, {"/app": "<p>x</p>"}, redirects={"/app/leave": "/app/logout"},
        subresources=("http://example.test/app/signout", "http://example.test/app/leave"),
    )
    discovery = dast.discover_web_routes("http://example.test/app", render_javascript=True)

    assert {urlsplit(url).path for url, _headers in fetched} == {"/app", "/app/leave", "/app/assets/app.js"}
    assert discovery["state_changing_links_skipped"] == ["/logout", "/signout"]


@pytest.mark.parametrize("path,query,expected", [
    ("/logout", "", True), ("/log-out", "", True), ("/auth/signOut", "", True), ("/items/1/delete", "", True),
    ("/deleteUser", "", True), ("/items", "action=remove", True), ("/items", "_method=DELETE", True),
    ("/unsubscribe", "u=1", True), ("/", "", False), ("/deleted-items", "", False), ("/catalogout", "", False),
    ("/search", "q=delete", False), ("/assets/remove.js", "", False), ("/items/1", "", False),
])
def test_links_that_end_the_session_or_destroy_data_are_recognised(path, query, expected):
    from aletheore.dast import _link_changes_state

    assert _link_changes_state(path, query) is expected


def test_crawler_neither_requests_nor_returns_state_changing_links(monkeypatch):
    import aletheore.dast as dast

    requested = []

    def fake_open(request, _timeout):
        requested.append(urlsplit(request.full_url).path)
        return 200, {"Content-Type": "text/html"}, b'<a href="/logout">o</a><a href="/items/1/delete">d</a><a href="/ok">k</a>', False

    monkeypatch.setattr(dast, "_open", fake_open)
    discovery = dast.discover_web_routes("http://example.test")

    assert requested == ["/", "/ok"]
    assert {endpoint["path"] for endpoint in discovery["endpoints"]} == {"/", "/ok"}
    assert discovery["state_changing_links_skipped"] == ["/items/1/delete", "/logout"]


def test_javascript_crawler_reports_missing_chromium_and_stops_playwright(monkeypatch):
    import sys
    import types

    stopped = []

    class Chromium:
        def launch(self, *, headless):
            raise RuntimeError("browser binary unavailable")

    class Manager:
        chromium = Chromium()

        def stop(self):
            stopped.append(True)

    class PlaywrightContext:
        def start(self):
            return Manager()

    fake_playwright = types.ModuleType("playwright")
    fake_playwright.__path__ = []
    fake_sync_api = types.ModuleType("playwright.sync_api")
    fake_sync_api.Error = RuntimeError
    fake_sync_api.sync_playwright = PlaywrightContext
    monkeypatch.setitem(sys.modules, "playwright", fake_playwright)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync_api)

    with pytest.raises(ValueError, match="playwright install chromium"):
        discover_web_routes("http://example.test", render_javascript=True)
    assert stopped == [True]


def test_crawl_probe_preserves_existing_query_values_without_saving_them(monkeypatch):
    import aletheore.dast as dast

    class QueryContextOpener(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            if request.get_method() == "OPTIONS":
                return _Response()
            path = urlsplit(request.full_url).path
            if path == "/app":
                body = b'<a href="/app/item?id=QUERY-VALUE-SECRET-9f3a&amp;locale=PRIVATE-LOCALE-SECRET">item</a>'
                return _Response({"Content-Type": "text/html"}, body)
            return _Response({"Content-Type": "application/json"})

    opener = QueryContextOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast([], "http://example.test/app", crawl=True, max_pages=5)
    route_requests = [
        request for request in opener.requests
        if urlsplit(request.full_url).path == "/app/item" and request.get_method() == "GET"
    ]
    queries = [parse_qs(urlsplit(request.full_url).query) for request in route_requests]

    assert any(query == {"id": ["QUERY-VALUE-SECRET-9f3a"], "locale": ["PRIVATE-LOCALE-SECRET"]} for query in queries)
    assert any(query.get("id", [""])[0].startswith("aletheore_") and query.get("locale") == ["PRIVATE-LOCALE-SECRET"] for query in queries)
    assert any(query.get("id") == ["QUERY-VALUE-SECRET-9f3a"] and query.get("locale", [""])[0].startswith("aletheore_") for query in queries)
    assert "QUERY-VALUE-SECRET-9f3a" not in json.dumps(result)
    assert "PRIVATE-LOCALE-SECRET" not in json.dumps(result)


def test_public_endpoint_redacts_values_embedded_in_caller_supplied_path():
    from aletheore.dast import _public_endpoint

    public = _public_endpoint({
        "method": "GET", "path": "/items?id=customer-secret&locale=private",
    })

    assert public == {
        "method": "GET", "path": "/items?id=%5Bredacted%5D&locale=%5Bredacted%5D",
    }
    assert "customer-secret" not in json.dumps(public)
    assert "private" not in json.dumps(public)


def test_dast_scans_a_real_local_http_application_end_to_end():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    class AppHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlsplit(self.path)
            if parsed.path == "/":
                body = b'<html><a href="/search?q=CRAWL-CONTEXT-SECRET">search</a></html>'
                content_type = "text/html; charset=utf-8"
                status = 200
            elif parsed.path == "/search":
                value = parse_qs(parsed.query).get("q", [""])[0]
                body = f"<html><main>{value}</main></html>".encode()
                content_type = "text/html; charset=utf-8"
                status = 200
            else:
                body = b"not found"
                content_type = "text/plain"
                status = 404
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "https://dast-probe.invalid")
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Access-Control-Allow-Methods", "GET")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        result = run_dast([], f"http://127.0.0.1:{server.server_port}", crawl=True, max_pages=5)
    finally:
        server.shutdown()
        worker.join(timeout=2)
        server.server_close()

    search = next(entry for entry in result["results"] if entry["endpoint"]["path"] == "/search")
    rule_ids = {finding["rule_id"] for finding in result["findings"]}
    assert search["status_code"] == 200
    assert "reflected-input" in rule_ids
    assert "untrusted-html-element" in rule_ids
    assert result["crawl"]["pages_visited"] == 2
    assert result["requests_attempted"] >= 8
    assert "CRAWL-CONTEXT-SECRET" not in json.dumps(result)


def test_run_dast_includes_crawled_routes_in_security_checks(monkeypatch):
    import aletheore.dast as dast

    opener = _CrawlOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast([], "http://example.test/app", crawl=True, max_pages=10)
    checked_paths = {entry["endpoint"]["path"] for entry in result["results"]}

    assert {"/", "/same", "/search"}.issubset(checked_paths)
    assert result["crawl"] == {
        "enabled": True, "pages_visited": 4, "javascript_rendering": False,
        "truncated": False, "response_truncations": 0,
        "browser_requests_truncated": False,
        "state_changing_links_skipped": [],
    }
    assert all(request.get_method() != "POST" for request in opener.requests)


def test_crawled_post_form_requires_body_map_and_uses_form_encoding(monkeypatch):
    import aletheore.dast as dast

    class FormPostOpener(_CrawlOpener):
        def open(self, request, timeout):
            if request.get_method() == "POST":
                self.requests.append(request)
                return _Response(body=b"ok")
            return super().open(request, timeout)

    opener = FormPostOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast(
        [],
        "http://example.test/app",
        crawl=True,
        max_pages=5,
        allow_write_methods=True,
        request_bodies={
            "POST /delete": {
                "content_type": "application/x-www-form-urlencoded",
                "body": {"id": "BODY-ID-SECRET", "note": "BODY-NOTE-SECRET"},
            }
        },
    )

    posts = [request for request in opener.requests if request.get_method() == "POST"]
    assert len(posts) == 2
    assert all(urlsplit(request.full_url).path == "/app/delete" for request in posts)
    assert all(parse_qs(urlsplit(request.full_url).query) == {"id": ["1"]} for request in posts)
    assert all(request.get_header("Content-type") == "application/x-www-form-urlencoded" for request in posts)
    form_payloads = [parse_qs(request.data.decode()) for request in posts]
    assert len(form_payloads) == 2
    assert all(set(payload) == {"id", "note"} for payload in form_payloads)
    assert any(payload["id"][0].startswith("aletheore_") for payload in form_payloads)
    assert any(payload["note"][0].startswith("aletheore_") for payload in form_payloads)
    assert result["write_request_count"] == 2
    assert "BODY-ID-SECRET" not in json.dumps(result)
    assert "BODY-NOTE-SECRET" not in json.dumps(result)
    assert "id=1" not in json.dumps(result)


def test_crawled_post_form_is_skipped_when_exact_body_map_entry_is_missing(monkeypatch):
    import aletheore.dast as dast

    opener = _CrawlOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast(
        [],
        "http://example.test/app",
        crawl=True,
        max_pages=5,
        allow_write_methods=True,
        request_bodies={"POST /somewhere-else": {"no_body": True}},
    )

    assert all(request.get_method() != "POST" for request in opener.requests)
    skipped = next(entry for entry in result["results"] if entry["endpoint"].get("method") == "POST")
    assert skipped["skipped"] is True
    assert "body missing" in skipped["reason"]


def test_lowercase_post_form_still_requires_form_encoded_body(monkeypatch):
    import aletheore.dast as dast

    opener = _FakeOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast(
        [{"method": "post", "path": "/submit", "source": "crawl", "is_form": True}],
        "http://example.test",
        allow_write_methods=True,
        request_bodies={
            "POST /submit": {
                "body": {"name": "sample"},
                "content_type": "application/json",
            }
        },
    )

    entry = result["results"][0]
    assert entry["skipped"] is True
    assert "application/x-www-form-urlencoded" in entry["reason"]
    assert all(request.get_method() != "POST" for request in opener.requests)


def test_mapped_route_cannot_escape_supplied_base_path(monkeypatch):
    import aletheore.dast as dast

    opener = _FakeOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast([{"path": "/../outside"}], "http://example.test/app")

    assert result["results"][0]["skipped"] is True
    assert "escapes" in result["results"][0]["reason"]
    assert opener.requests == []


def test_nested_encoded_mapped_route_cannot_escape_supplied_base_path(monkeypatch):
    import aletheore.dast as dast

    opener = _FakeOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast(
        [{"path": "/%252525252e%252525252e%252525252foutside"}],
        "http://example.test/app",
    )

    assert result["results"][0]["skipped"] is True
    assert "escapes" in result["results"][0]["reason"]
    assert opener.requests == []


def test_crawl_limits_are_validated():
    with pytest.raises(ValueError, match="max_pages"):
        discover_web_routes("http://example.test", max_pages=0)
    with pytest.raises(ValueError, match="max_depth"):
        discover_web_routes("http://example.test", max_depth=6)


@pytest.mark.parametrize(
    "allowed_origin, expected_major, expected_vary_warning",
    [
        ("*", False, False),
        ("https://app.example.test", False, False),
    ],
)
def test_cors_does_not_mislabel_wildcard_or_static_origin_as_exploitable(
    monkeypatch, allowed_origin, expected_major, expected_vary_warning
):
    import aletheore.dast as dast

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", _FakeOpener(allowed_origin))
    result = run_dast([{"path": "/api"}], "http://example.test")
    rule_ids = {finding["rule_id"] for finding in result["findings"]}

    assert ("cors-reflected-origin-credentials" in rule_ids) is expected_major
    assert ("cors-vary-origin-missing" in rule_ids) is expected_vary_warning
    if allowed_origin == "*":
        assert "cors-wildcard-credentials-config" in rule_ids


def test_cors_preflight_reflection_without_actual_get_permission_is_not_major(monkeypatch):
    import aletheore.dast as dast

    class PreflightOnlyOpener(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            if request.get_method() == "OPTIONS":
                return _Response({
                    "Access-Control-Allow-Origin": request.get_header("Origin"),
                    "Access-Control-Allow-Credentials": "true",
                    "Access-Control-Allow-Methods": "GET",
                })
            # The actual response has no Access-Control-Allow-Origin header.
            return _Response()

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", PreflightOnlyOpener())
    result = run_dast([{"path": "/private"}], "http://example.test")
    rule_ids = {finding["rule_id"] for finding in result["findings"]}

    assert "cors-reflected-origin-credentials" not in rule_ids
    assert "cors-reflected-origin-incomplete-preflight" not in rule_ids


def test_cors_actual_get_reflection_requires_a_successful_auth_preflight(monkeypatch):
    import aletheore.dast as dast

    class DeniedAuthPreflightOpener(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            if request.get_method() == "OPTIONS":
                return _Response({
                    "Access-Control-Allow-Origin": request.get_header("Origin"),
                    "Access-Control-Allow-Credentials": "true",
                    "Access-Control-Allow-Methods": "GET",
                    "Access-Control-Allow-Headers": "content-type",
                })
            headers = {}
            if request.get_header("Origin"):
                headers = {
                    "Access-Control-Allow-Origin": request.get_header("Origin"),
                    "Access-Control-Allow-Credentials": "true",
                }
            return _Response(headers)

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", DeniedAuthPreflightOpener())
    result = run_dast(
        [{"path": "/private"}],
        "http://example.test",
        headers={"Authorization": "Bearer test-token"},
    )
    rule_ids = {finding["rule_id"] for finding in result["findings"]}

    assert "cors-reflected-origin-incomplete-preflight" in rule_ids
    assert "cors-reflected-origin-credentials" not in rule_ids


def test_unresolved_routes_are_skipped():
    result = run_dast([{"path": "/mounted", "unresolved": True}], "http://example.test")

    assert result["results"][0]["skipped"] is True
    assert result["results"][0]["reason"]


@pytest.mark.parametrize("status", [404, 405, 410])
def test_missing_routes_skip_further_probes(monkeypatch, status):
    import aletheore.dast as dast

    opener = _FakeOpener(status=status)
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast([{"path": "/missing"}], "http://example.test")

    entry = result["results"][0]
    assert entry["status_code"] == status
    assert entry["active_checks_skipped"] is True
    assert entry["request_count"] == 1
    assert entry["findings"] == []
    assert len(opener.requests) == 1
    assert result["active_check_routes_skipped"] == 1
    assert result["query_probes_attempted"] == 0


def test_endpoint_cap_is_reported_without_scanning_extra_routes(monkeypatch):
    import aletheore.dast as dast

    opener = _FakeOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    endpoints = [{"path": f"/route/{i}"} for i in range(205)]
    result = run_dast(endpoints, "http://example.test")

    assert result["truncated"] is True
    assert len(result["results"]) == 200
    assert len(opener.requests) == 800


@pytest.mark.parametrize(
    "url, message",
    [
        ("file:///etc/passwd", "http or https"),
        ("http://user:secret@example.com", "credentials"),
        ("http://example.com/path?token=secret", "query string"),
        ("http://example.com/#fragment", "fragment"),
    ],
)
def test_dast_rejects_unsafe_or_ambiguous_base_urls(url, message):
    with pytest.raises(ValueError, match=message):
        run_dast([], url)


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf"), 30.1, True])
def test_dast_rejects_nonfinite_nonpositive_and_unbounded_timeouts(timeout):
    with pytest.raises(ValueError, match="timeout"):
        run_dast([], "http://localhost", timeout=timeout)


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf"), 30.1, True])
def test_crawler_rejects_nonfinite_nonpositive_and_unbounded_timeouts(timeout):
    with pytest.raises(ValueError, match="timeout"):
        discover_web_routes("http://localhost", timeout=timeout)


def test_dast_accepts_the_maximum_finite_timeout_without_requests():
    result = run_dast([], "http://localhost", timeout=MAX_DAST_TIMEOUT_SECONDS)
    assert result["requests_attempted"] == 0


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), 31])
def test_dast_rejects_nonfinite_or_unbounded_timeout(timeout):
    with pytest.raises(ValueError, match="timeout"):
        run_dast([], "http://localhost", timeout=timeout)


def test_crawler_rejects_unbounded_timeout():
    with pytest.raises(ValueError, match="timeout"):
        discover_web_routes("http://example.test", timeout=31)


def test_malformed_endpoint_route_is_skipped_without_aborting_scan(monkeypatch):
    import aletheore.dast as dast

    opener = _FakeOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast([{"path": "/safe\r\nInjected: yes"}], "http://example.test")

    assert result["results"][0]["skipped"] is True
    assert result["results"][0]["reason"] == "route contains control characters"
    assert opener.requests == []


def test_transport_exception_text_is_not_saved(monkeypatch):
    import urllib.error
    import aletheore.dast as dast

    class FailingOpener:
        def open(self, *_args, **_kwargs):
            raise urllib.error.URLError("private-secret-sentinel")

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", FailingOpener())
    result = run_dast([{"path": "/unavailable"}], "http://example.test")

    assert result["results"][0]["error"] == "request failed"
    assert result["results"][0]["request_count"] == 1
    assert result["requests_attempted"] == 1
    assert "private-secret-sentinel" not in json.dumps(result)


def test_oversized_response_is_bounded_and_marked_truncated(monkeypatch):
    import aletheore.dast as dast

    class LargeBodyOpener(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            return _Response(body=b"x" * (dast.MAX_RESPONSE_BYTES + 10))

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", LargeBodyOpener())
    result = run_dast([{"path": "/large"}], "http://example.test")

    assert result["results"][0]["status_code"] == 200
    assert result["results"][0]["response_truncated"] is True
    assert result["response_truncations"] >= 1
    assert "x" * 1000 not in json.dumps(result)


def test_truncated_cors_preflight_is_included_in_coverage_summary(monkeypatch):
    import aletheore.dast as dast

    class LargeOptionsOpener(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            if request.get_method() == "OPTIONS":
                return _Response(body=b"x" * (dast.MAX_RESPONSE_BYTES + 10))
            return _Response()

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", LargeOptionsOpener())
    result = run_dast([{"path": "/api"}], "http://example.test")

    assert result["results"][0]["cors_preflight_response_truncated"] is True
    assert result["response_truncations"] == 1


def test_incomplete_response_body_preserves_http_status(monkeypatch):
    import http.client
    import aletheore.dast as dast

    class PartialResponse(_Response):
        def read(self, _limit):
            raise http.client.IncompleteRead(b"partial-diagnostic")

    class PartialBodyOpener(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            return PartialResponse(status=503)

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", PartialBodyOpener())
    result = run_dast([{"path": "/partial"}], "http://example.test")

    assert result["results"][0]["status_code"] == 503
    assert result["results"][0]["response_truncated"] is True
    assert "active_checks_skipped" not in result["results"][0]
    assert result["response_truncations"] >= 1


def test_custom_auth_header_is_used_but_not_recorded(monkeypatch):
    import aletheore.dast as dast

    opener = _FakeOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast(
        [{"path": "/private"}],
        "http://example.test",
        headers={"Authorization": "Bearer secret-test-token"},
    )

    get_requests = [req for req in opener.requests if req.get_method() == "GET"]
    assert all(req.get_header("Authorization") == "Bearer secret-test-token" for req in get_requests)
    assert "secret-test-token" not in repr(result)
    options = next(req for req in opener.requests if req.get_method() == "OPTIONS")
    assert options.get_header("Authorization") is None
    assert "authorization" in options.get_header("Access-control-request-headers")


def test_cookie_credentials_are_not_listed_as_cors_preflight_headers(monkeypatch):
    import aletheore.dast as dast

    opener = _FakeOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    run_dast([{"path": "/private"}], "http://example.test", headers={"Cookie": "session=secret"})
    options = next(req for req in opener.requests if req.get_method() == "OPTIONS")

    assert "cookie" not in options.get_header("Access-control-request-headers")
    assert "session=secret" not in options.get_header("Access-control-request-headers")


@pytest.mark.parametrize(
    "headers",
    [
        {"Bad Header": "value"},
        {"Authorization": "Bearer good\r\nX-Injected: yes"},
        {"Host": "attacker.example"},
        {"Authorization": "first", "authorization": "second"},
        {"X-Name": "snowman-\u2603"},
    ],
)
def test_dast_rejects_malformed_or_transport_control_headers(headers):
    with pytest.raises(ValueError, match="header"):
        run_dast([], "http://localhost", headers=headers)


def test_save_dast_uses_separate_rotated_directory(tmp_path):
    result = {
        "checked_at": "2026-12-18T00:00:00+00:00",
        "base_url": "http://localhost",
        "results": [],
        "findings": [],
    }
    output = save_dast(result, tmp_path)

    assert output.exists()
    assert output.parent == tmp_path / ".aletheore" / "dast"


def test_dast_to_sarif_maps_severity_and_source_location():
    sarif = dast_to_sarif(
        {
            "base_url": "https://service.test",
            "checked_at": "now",
            "findings": [
                {
                    "rule_id": "cors-reflected-origin-credentials",
                    "severity": "major",
                    "message": "Reflected origin allows credentials.",
                    "method": "GET",
                    "path": "/users",
                    "file": "src/routes.py",
                    "line": 12,
                    "evidence": "preflight reflected origin",
                }
            ],
        }
    )
    run = sarif["runs"][0]

    assert sarif["version"] == "2.1.0"
    assert run["tool"]["driver"]["name"] == "Aletheore DAST"
    sarif_rule = next(rule for rule in run["tool"]["driver"]["rules"] if rule["id"] == "cors-reflected-origin-credentials")
    assert sarif_rule["properties"]["cwe"] == ["CWE-942"]
    assert run["results"][0]["level"] == "warning"
    assert run["results"][0]["properties"]["cwe"] == ["CWE-942"]
    assert run["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] == "src/routes.py"
    assert run["results"][0]["locations"][0]["physicalLocation"]["region"]["startLine"] == 12


def test_save_dast_sarif_writes_custom_output(tmp_path):
    result = {
        "checked_at": "2026-12-18T00:00:00+00:00",
        "base_url": "http://localhost",
        "findings": [],
    }
    output = save_dast_sarif(result, tmp_path, tmp_path / "reports" / "dast.sarif")

    assert output.exists()
    assert '"version": "2.1.0"' in output.read_text(encoding="utf-8")


def test_save_default_sarif_rotates_old_results(tmp_path):
    for second in range(3):
        save_dast_sarif(
            {
                "checked_at": f"2026-12-18T00:00:0{second}+00:00",
                "base_url": "http://localhost",
                "findings": [],
            },
            tmp_path,
            keep=2,
        )

    assert len(list((tmp_path / ".aletheore" / "dast").glob("*.sarif"))) == 2


def test_dast_cli_requires_an_explicit_target(tmp_path):
    result = runner.invoke(app, ["dast", str(tmp_path)])

    assert result.exit_code == 1
    assert "--base-url is required" in result.output


def test_dast_cli_help_exposes_openapi_auth_and_timeout_options():
    result = runner.invoke(app, ["dast", "--help"])

    assert result.exit_code == 0
    assert "--openapi" in result.output
    assert "--header" in result.output
    assert "--timeout" in result.output
    assert "--format" in result.output
    assert "--output" in result.output
    assert "--crawl" in result.output
    assert "--render-javascript" in result.output
    assert "--max-pages" in result.output
    assert "--role-header" in result.output
    assert "--access-rules" in result.output


def test_interactive_dast_route_prompts_for_target_and_crawls():
    from aletheore.cli import _command_args

    assert _command_args("dast", ["https://staging.example.test/app"]) == [
        "dast", ".", "--base-url", "https://staging.example.test/app", "--crawl"
    ]


def test_load_openapi_uses_get_routes_and_ignores_mutations(tmp_path):
    spec = tmp_path / "openapi.yaml"
    spec.write_text(
        "openapi: 3.1.0\npaths:\n"
        "  /users:\n    get: {}\n    post: {}\n"
        "  /users/{user_id}:\n    get: {}\n    delete: {}\n"
    )

    endpoints = load_openapi_endpoints(spec)

    assert endpoints == [
        {"method": "GET", "path": "/users", "source": "openapi"},
        {"method": "GET", "path": "/users/{user_id}", "source": "openapi"},
    ]
    write_endpoints = load_openapi_endpoints(spec, include_write_methods=True)
    assert [(ep["method"], ep["path"]) for ep in write_endpoints] == [
        ("GET", "/users"), ("POST", "/users"), ("GET", "/users/{user_id}"),
        ("DELETE", "/users/{user_id}"),
    ]


def test_openapi_path_parameter_examples_drive_probe_url(monkeypatch, tmp_path):
    import aletheore.dast as dast

    spec = tmp_path / "path-params.yaml"
    spec.write_text(
        "openapi: 3.1.0\npaths:\n  /users/{user_id}:\n    get:\n"
        "      parameters:\n        - name: user_id\n          in: path\n"
        "          required: true\n          schema:\n            type: string\n"
        "            format: uuid\n            example: 00000000-0000-4000-8000-000000000001\n"
    )
    endpoints = load_openapi_endpoints(spec)
    opener = _FakeOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)

    result = run_dast(endpoints, "http://example.test")

    assert result["results"][0]["url"].endswith("/users/00000000-0000-4000-8000-000000000001")
    assert endpoints[0]["path"] == "/users/{user_id}"


def test_openapi_resolves_local_path_item_and_parameter_refs(tmp_path):
    spec = tmp_path / "refs.yaml"
    spec.write_text(
        "openapi: 3.1.0\npaths:\n  /users/{user_id}:\n"
        "    $ref: '#/components/pathItems/User'\n"
        "components:\n  pathItems:\n    User:\n"
        "      get:\n        parameters:\n"
        "          - name: user_id\n            in: path\n"
        "            required: true\n            schema:\n"
        "              type: integer\n              example: 42\n"
        "          - $ref: '#/components/parameters/Locale'\n"
        "      responses: {}\n  parameters:\n"
        "    Locale:\n      name: locale\n      in: query\n"
        "      schema:\n        type: string\n"
    )

    endpoints = load_openapi_endpoints(spec)

    assert endpoints == [{
        "method": "GET",
        "path": "/users/{user_id}",
        "source": "openapi",
        "query_parameters": ["locale"],
        "path_parameter_values": {"user_id": 42},
    }]


def test_opt_in_json_body_probes_report_reflection_without_saving_values(monkeypatch):
    import aletheore.dast as dast

    class BodyEcho(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            if request.get_method() == "OPTIONS":
                return _Response()
            payload = json.loads(request.data.decode())
            return _Response(body=json.dumps(payload).encode())

    opener = BodyEcho()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    body = {"name": "PRIVATE-ORIGINAL", "nested": {"description": "ALSO-PRIVATE"}, "count": 3}
    result = run_dast(
        [{"method": "POST", "path": "/api/items", "source": "openapi"}],
        "http://example.test",
        allow_write_methods=True,
        request_bodies={"POST /api/items": {"body": body, "content_type": "application/json"}},
    )

    entry = result["results"][0]
    assert [request.get_method() for request in opener.requests] == ["OPTIONS", "POST", "POST", "POST"]
    preflight = opener.requests[0]
    assert preflight.get_header("Access-control-request-method") == "POST"
    assert "content-type" in preflight.get_header("Access-control-request-headers")
    assert entry["body_fields_tested"] == ["name", "nested.description", "count"]
    assert entry["request_body_values_saved"] is False
    assert result["write_request_count"] == 3
    serialized = json.dumps(result)
    assert "PRIVATE-ORIGINAL" not in serialized and "ALSO-PRIVATE" not in serialized
    assert any(item["rule_id"] == "reflected-input" for item in result["findings"])


def test_body_probe_limit_reports_fields_left_untested(monkeypatch):
    import aletheore.dast as dast

    opener = _FakeOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast(
        [{"method": "POST", "path": "/api/items", "source": "openapi"}],
        "http://example.test",
        allow_write_methods=True,
        request_bodies={
            "POST /api/items": {
                "body": {"next": "/home", "a": "x", "b": "y", "c": "z", "d": "w"},
                "content_type": "application/json",
            }
        },
    )

    entry = result["results"][0]
    assert entry["body_fields_tested"] == ["next", "a", "b"]
    assert entry["body_fields_unprobed"] == 2
    assert entry["body_probe_limit_reached"] is True
    assert result["body_fields_unprobed"] == 2


def test_body_probe_limit_is_not_reported_when_all_fields_are_tested(monkeypatch):
    import aletheore.dast as dast

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", _FakeOpener())
    result = run_dast(
        [{"method": "POST", "path": "/api/items", "source": "openapi"}],
        "http://example.test",
        allow_write_methods=True,
        request_bodies={
            "POST /api/items": {
                "body": {"a": "x", "b": "y"},
                "content_type": "application/json",
            }
        },
    )

    entry = result["results"][0]
    assert entry["body_fields_unprobed"] == 0
    assert entry["body_probe_limit_reached"] is False


def test_post_cors_check_requires_and_confirms_matching_preflight(monkeypatch):
    import aletheore.dast as dast

    class CorsOpener(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            if request.get_method() == "OPTIONS":
                assert request.get_header("Access-control-request-method") == "POST"
                assert "content-type" in request.get_header("Access-control-request-headers")
                return _Response({
                    "Access-Control-Allow-Origin": request.get_header("Origin"),
                    "Access-Control-Allow-Credentials": "true",
                    "Access-Control-Allow-Methods": "POST",
                    "Access-Control-Allow-Headers": "content-type",
                })
            return _Response()

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", CorsOpener())
    result = run_dast(
        [{"method": "POST", "path": "/items", "source": "openapi"}],
        "http://example.test",
        allow_write_methods=True,
        request_bodies={"POST /items": {"body": {"name": "sample"}, "content_type": "application/json"}},
    )

    assert any(item["rule_id"] == "cors-preflight-reflected-origin-credentials" for item in result["findings"])
    assert not any(item["rule_id"] == "cors-reflected-origin-credentials" for item in result["findings"])
    assert not any(item["rule_id"] == "cors-reflected-origin-incomplete-preflight" for item in result["findings"])


def test_body_probes_require_both_opt_ins():
    with pytest.raises(ValueError, match="both allow_write_methods"):
        run_dast([], "http://example.test", allow_write_methods=True)
    with pytest.raises(ValueError, match="both allow_write_methods"):
        run_dast([], "http://example.test", request_bodies={"POST /x": {"body": {"a": "b"}, "content_type": "application/json"}})
    with pytest.raises(ValueError, match="content_type"):
        run_dast(
            [], "http://example.test", allow_write_methods=True,
            request_bodies={"POST /x": {"body": {}, "content_type": "text/plain+json"}},
        )


def test_static_write_route_never_falls_through_to_get(monkeypatch):
    import aletheore.dast as dast

    opener = _FakeOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast([{"method": "POST", "path": "/submit"}], "http://example.test")

    assert result["results"][0]["skipped"] is True
    assert opener.requests == []


def test_access_rules_report_2xx_for_disallowed_role_without_saving_response(monkeypatch):
    import aletheore.dast as dast

    class RoleOpener(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            return _Response(body=b"SENSITIVE-RESPONSE-CONTENT")

    opener = RoleOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast(
        [{"method": "GET", "path": "/admin", "source": "openapi"}],
        "http://example.test",
        role_headers={
            "admin": {"Authorization": "Bearer admin-secret"},
            "guest": {"Authorization": "Bearer guest-secret"},
        },
        access_rules={"GET /admin": ["admin"]},
    )

    role_result = next(entry for entry in result["results"] if "role_statuses" in entry)
    finding = next(item for item in role_result["findings"] if item["rule_id"] == "authorization-boundary-violation")
    assert [entry["status_code"] for entry in role_result["role_statuses"]] == [200, 200]
    assert finding["severity"] == "major"
    assert finding["cwe"] == ["CWE-862"]
    assert result["routes_considered"] == 1
    assert result["route_results_count"] == 1
    assert result["authorization_rules_checked"] == 1
    assert result["authorization_role_requests"] == 2
    assert result["requests_attempted"] >= result["authorization_role_requests"]
    serialized = json.dumps(result)
    assert "admin-secret" not in serialized and "guest-secret" not in serialized
    assert "SENSITIVE-RESPONSE-CONTENT" not in serialized
    assert [request.get_method() for request in opener.requests] == ["GET", "OPTIONS", "GET", "GET", "GET", "GET"]


def test_access_rules_validate_role_names_and_pairing():
    with pytest.raises(ValueError, match="both role_headers and access_rules"):
        run_dast([], "http://example.test", role_headers={"admin": {}})
    with pytest.raises(ValueError, match="undefined role"):
        run_dast(
            [], "http://example.test",
            role_headers={"admin": {"Authorization": "token"}},
            access_rules={"GET /admin": ["guest"]},
        )


def test_access_rules_flag_allowlisted_role_rejected_by_server(monkeypatch):
    import aletheore.dast as dast

    class DeniedAllowedOpener(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            if request.get_method() == "OPTIONS":
                return _Response()
            token = request.get_header("Authorization") or ""
            return _Response(status=403 if token == "Bearer admin" else 200)

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", DeniedAllowedOpener())
    result = run_dast(
        [{"method": "GET", "path": "/admin"}],
        "http://example.test",
        role_headers={"admin": {"Authorization": "Bearer admin"}, "guest": {"Authorization": "Bearer guest"}},
        access_rules={"GET /admin": ["admin"]},
    )

    role_result = next(entry for entry in result["results"] if "role_statuses" in entry)
    assert any(finding["rule_id"] == "authorization-allowed-role-denied" for finding in role_result["findings"])


def test_load_access_rules_reads_json_map(tmp_path):
    rule_file = tmp_path / "access.json"
    rule_file.write_text('{"GET /admin":["admin"]}')
    assert load_access_rules(rule_file) == {"GET /admin": ["admin"]}


def test_load_request_bodies_reads_local_json_map(tmp_path):
    source = tmp_path / "bodies.json"
    source.write_text('{"post /items": {"body": {"name": "sample"}}}')
    assert load_request_bodies(source) == {
        "POST /items": {"body": {"name": "sample"}, "content_type": "application/json"}
    }


def test_no_body_write_operation_sends_exactly_one_explicit_request(monkeypatch, tmp_path):
    import aletheore.dast as dast

    opener = _FakeOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    body_file = tmp_path / "bodyless.json"
    body_file.write_text('{"POST /trigger":{"no_body":true}}')
    bodies = load_request_bodies(body_file)
    result = run_dast(
        [{"method": "POST", "path": "/trigger", "source": "openapi"}],
        "http://example.test",
        allow_write_methods=True,
        request_bodies=bodies,
    )

    writes = [request for request in opener.requests if request.get_method() == "POST"]
    assert len(writes) == 1 and writes[0].data is None
    assert result["write_operations_probed"] == 1
    assert result["write_request_count"] == 1


def test_delete_operation_requires_explicit_map_and_sends_only_one_request(monkeypatch):
    import aletheore.dast as dast

    opener = _FakeOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast(
        [{"method": "DELETE", "path": "/items/123", "source": "openapi"}],
        "http://example.test",
        allow_write_methods=True,
        request_bodies={"DELETE /items/123": {"no_body": True}},
    )

    deletes = [request for request in opener.requests if request.get_method() == "DELETE"]
    assert len(deletes) == 1
    assert deletes[0].data is None
    assert result["write_request_count"] == 1


def test_scalar_and_array_json_roots_probe_primitive_values(monkeypatch):
    import aletheore.dast as dast

    class Capture(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            if request.get_method() == "OPTIONS":
                return _Response()
            return _Response()

    for body, expected in [(42, ["$"]), ([1, True, None, "extra"], ["[0]", "[1]", "[2]"])]:
        opener = Capture()
        monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
        result = run_dast(
            [{"method": "PATCH", "path": "/values", "source": "openapi"}],
            "http://example.test",
            allow_write_methods=True,
            request_bodies={"PATCH /values": {"body": body, "content_type": "application/json"}},
        )
        assert result["results"][0]["body_fields_tested"] == expected
        payloads = [json.loads(request.data.decode()) for request in opener.requests if request.get_method() == "PATCH"]
        assert len(payloads) == len(expected)


def test_openapi_query_parameters_are_probed_by_name(monkeypatch, tmp_path):
    import aletheore.dast as dast

    spec = tmp_path / "params.yaml"
    spec.write_text(
        "openapi: 3.1.0\npaths:\n  /search:\n    get:\n"
        "      parameters:\n        - name: q\n          in: query\n"
        "          schema:\n            type: string\n"
    )
    endpoints = load_openapi_endpoints(spec)
    opener = _FakeOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)

    result = run_dast(endpoints, "http://example.test")
    query = parse_qs(urlsplit(opener.requests[-1].full_url).query)

    assert query.keys() == {"q"}
    assert result["results"][0]["findings"][-1]["parameter"] == "q"


def test_quote_probe_reports_database_error_without_claiming_confirmed_sqli(monkeypatch):
    import aletheore.dast as dast

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", _FakeOpener(database_error=True))
    result = run_dast(
        [{"path": "/search", "query_parameters": ["term"]}],
        "http://example.test",
    )
    finding = next(
        item for item in result["findings"]
        if item["rule_id"] == "database-error-after-quote-probe"
    )

    assert finding["severity"] == "minor"
    assert finding["parameter"] == "term"
    assert "sqlite-error" in finding["evidence"]
    assert "confirmed" not in finding["message"].lower()


def test_query_probe_reports_new_server_error_status_without_claiming_injection(monkeypatch):
    import aletheore.dast as dast

    class StatusDifferential(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            if request.get_method() == "OPTIONS":
                return _Response()
            if "aletheore_" in urlsplit(request.full_url).query:
                return _Response(status=500)
            return _Response(status=200)

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", StatusDifferential())
    result = run_dast([{"path": "/search", "query_parameters": ["term"]}], "http://example.test")
    finding = next(item for item in result["findings"] if item["rule_id"] == "server-error-after-query-probe")

    assert finding["severity"] == "minor"
    assert finding["evidence"] == "baseline HTTP 200; probe HTTP 500"
    assert "SQL injection" not in finding["message"]


def test_quote_probe_does_not_relabel_a_database_error_already_in_baseline(monkeypatch):
    import aletheore.dast as dast

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", _FakeOpener(baseline_database_error=True))
    result = run_dast(
        [{"path": "/search", "query_parameters": ["term"]}],
        "http://example.test",
    )

    assert not any(
        item["rule_id"] == "database-error-after-quote-probe"
        for item in result["findings"]
    )


def test_external_redirect_probe_detects_location_without_following_it(monkeypatch):
    import aletheore.dast as dast

    class RedirectOpener(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            if request.get_method() == "OPTIONS":
                return _Response()
            query = parse_qs(urlsplit(request.full_url).query)
            if query.get("next", [""])[0].startswith("https://aletheore-redirect.invalid/"):
                return _Response({"Location": query["next"][0]}, status=302)
            return _Response()

    opener = RedirectOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast(
        [{"method": "GET", "path": "/login", "query_parameters": ["next"]}],
        "http://example.test",
    )

    finding = next(item for item in result["findings"] if item["rule_id"] == "external-open-redirect")
    assert finding["parameter"] == "next"
    assert finding["cwe"] == ["CWE-601"]
    assert "redirect-probe.invalid" not in json.dumps(result)
    assert len(opener.requests) == 5
    assert all(urlsplit(request.full_url).netloc == "example.test" for request in opener.requests)


def test_redirect_probe_does_not_flag_an_existing_oauth_redirect(monkeypatch):
    import aletheore.dast as dast

    class OAuthRedirectOpener(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            if request.get_method() == "OPTIONS":
                return _Response()
            # Authorization state is intentionally different on every response;
            # the origin remains the application's configured identity provider.
            return _Response(
                {"Location": f"https://identity.example.test/authorize?state={len(self.requests)}"},
                status=302,
            )

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", OAuthRedirectOpener())
    result = run_dast(
        [{"method": "GET", "path": "/login", "query_parameters": ["next"]}],
        "http://example.test",
    )

    assert not any(item["rule_id"] == "external-open-redirect" for item in result["findings"])


def test_body_redirect_probe_detects_reflected_external_location_without_following(monkeypatch):
    import aletheore.dast as dast

    class BodyRedirectOpener(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            if request.get_method() == "OPTIONS":
                return _Response()
            payload = json.loads(request.data.decode())
            target = payload.get("next", "")
            if target.startswith("https://aletheore-redirect.invalid/"):
                return _Response({"Location": target}, status=302)
            return _Response()

    opener = BodyRedirectOpener()
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", opener)
    result = run_dast(
        [{"method": "POST", "path": "/login", "source": "openapi"}],
        "http://example.test",
        allow_write_methods=True,
        request_bodies={
            "POST /login": {
                "body": {"name": "sample", "description": "sample", "count": 1, "next": "/home"},
                "content_type": "application/json",
            }
        },
    )

    finding = next(item for item in result["findings"] if item["rule_id"] == "external-open-redirect")
    assert finding["parameter"] == "next"
    assert finding["cwe"] == ["CWE-601"]
    assert "redirect-probe.invalid" not in json.dumps(result)
    assert result["results"][0]["body_fields_tested"] == ["next", "name", "description"]
    redirect_probe = next(
        probe for probe in result["results"][0]["probes"] if probe.get("probe_kind") == "external_redirect"
    )
    assert redirect_probe["status_code"] == 302
    assert len(opener.requests) == 5
    assert all(urlsplit(request.full_url).netloc == "example.test" for request in opener.requests)


def test_body_redirect_probe_does_not_flag_fixed_external_oauth_location(monkeypatch):
    import aletheore.dast as dast

    class FixedOAuthOpener(_FakeOpener):
        def open(self, request, timeout):
            self.requests.append(request)
            if request.get_method() == "OPTIONS":
                return _Response()
            return _Response({"Location": "https://identity.example.test/authorize"}, status=302)

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", FixedOAuthOpener())
    result = run_dast(
        [{"method": "POST", "path": "/login", "source": "openapi"}],
        "http://example.test",
        allow_write_methods=True,
        request_bodies={"POST /login": {"body": {"next": "/home"}, "content_type": "application/json"}},
    )

    assert not any(item["rule_id"] == "external-open-redirect" for item in result["findings"])
    redirect_probe = next(
        probe for probe in result["results"][0]["probes"] if probe.get("probe_kind") == "external_redirect"
    )
    assert redirect_probe["status_code"] == 302


@pytest.mark.parametrize("escape_input, expected", [(False, True), (True, False)])
def test_html_probe_detects_parsed_markup_but_not_escaped_text(monkeypatch, escape_input, expected):
    import aletheore.dast as dast

    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", _HtmlProbeOpener(escape_input=escape_input))
    result = run_dast(
        [{"path": "/search", "query_parameters": ["q"]}],
        "http://example.test",
    )

    found = any(item["rule_id"] == "untrusted-html-element" for item in result["findings"])
    assert found is expected


def test_merge_endpoints_deduplicates_and_keeps_static_location():
    merged = merge_endpoints(
        [{"method": "GET", "path": "/users/{id}", "source": "openapi", "path_parameter_values": {"id": "sample"}}],
        [{"method": "GET", "path": "/users/{id}", "file": "routes.py", "line": 8,
          "query_value_hints": {"tenant": "crawl-context-secret"}}],
    )

    assert len(merged) == 1
    assert merged[0]["file"] == "routes.py"
    assert merged[0]["line"] == 8
    assert merged[0]["path_parameter_values"] == {"id": "sample"}
    assert merged[0]["query_value_hints"] == {"tenant": "crawl-context-secret"}


def test_merge_endpoints_prefers_concrete_openapi_route_over_unresolved_static_route():
    merged = merge_endpoints(
        [{"method": "GET", "path": "/users", "unresolved": True, "file": "router.py", "line": 4}],
        [{"method": "GET", "path": "/users", "source": "openapi"}],
    )

    assert len(merged) == 1
    assert merged[0].get("unresolved") is not True
    assert merged[0]["file"] == "router.py"


def test_merge_endpoints_preserves_crawl_form_metadata_for_static_post_route():
    merged = merge_endpoints(
        [{"method": "POST", "path": "/search", "file": "routes.py"}],
        [{"method": "POST", "path": "/search", "source": "crawl", "is_form": True,
          "form_parameters": ["q"], "query_value_hints": {"locale": "en"}}],
    )

    assert len(merged) == 1
    assert merged[0]["is_form"] is True
    assert merged[0]["form_parameters"] == ["q"]
    assert merged[0]["query_value_hints"] == {"locale": "en"}


def test_dast_cli_can_scan_local_openapi_without_existing_air(tmp_path, monkeypatch):
    import aletheore.cli as cli

    spec = tmp_path / "openapi.json"
    spec.write_text('{"openapi":"3.0.0","paths":{"/health":{"get":{}}}}')
    captured = {}

    def fake_run_dast(endpoints, base_url, timeout, **kwargs):
        captured.update(
            endpoints=endpoints, base_url=base_url, timeout=timeout, **kwargs,
        )
        return {"checked_at": "now", "truncated": False, "results": [], "findings": []}

    monkeypatch.setattr(cli, "run_dast", fake_run_dast)
    monkeypatch.setattr(cli, "save_dast", lambda *_args, **_kwargs: tmp_path / "result.json")
    result = runner.invoke(
        app,
        [
            "dast", str(tmp_path), "--base-url", "http://example.test",
            "--openapi", str(spec), "--header", "Authorization: Bearer test-token",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["endpoints"] == [{"method": "GET", "path": "/health", "source": "openapi"}]
    assert captured["headers"] == {"Authorization": "Bearer test-token"}


def test_dast_cli_requires_and_loads_explicit_write_body_map(tmp_path, monkeypatch):
    import aletheore.cli as cli

    spec = tmp_path / "openapi.json"
    spec.write_text('{"openapi":"3.0.0","paths":{"/items":{"post":{}}}}')
    body_file = tmp_path / "bodies.json"
    body_file.write_text('{"POST /items":{"body":{"name":"sample"}}}')
    captured = {}

    def fake_run_dast(endpoints, base_url, timeout, **kwargs):
        captured.update(endpoints=endpoints, kwargs=kwargs)
        return {"checked_at": "now", "truncated": False, "results": [], "findings": []}

    monkeypatch.setattr(cli, "run_dast", fake_run_dast)
    monkeypatch.setattr(cli, "save_dast", lambda *_args, **_kwargs: tmp_path / "result.json")
    result = runner.invoke(
        app,
        ["dast", str(tmp_path), "--base-url", "http://example.test", "--openapi", str(spec),
         "--allow-write-methods", "--request-bodies", str(body_file)],
    )

    assert result.exit_code == 0, result.output
    assert captured["endpoints"] == [{"method": "POST", "path": "/items", "source": "openapi"}]
    assert captured["kwargs"]["allow_write_methods"] is True
    assert captured["kwargs"]["request_bodies"] == {
        "POST /items": {"body": {"name": "sample"}, "content_type": "application/json"}
    }


def test_dast_cli_loads_role_headers_and_access_rules(tmp_path, monkeypatch):
    import aletheore.cli as cli

    spec = tmp_path / "openapi.json"
    spec.write_text('{"openapi":"3.0.0","paths":{"/admin":{"get":{}}}}')
    rules = tmp_path / "rules.json"
    rules.write_text('{"GET /admin":["admin"]}')
    captured = {}

    def fake_run_dast(endpoints, base_url, timeout, **kwargs):
        captured.update(endpoints=endpoints, kwargs=kwargs)
        return {"checked_at": "now", "truncated": False, "results": [], "findings": []}

    monkeypatch.setattr(cli, "run_dast", fake_run_dast)
    monkeypatch.setattr(cli, "save_dast", lambda *_args, **_kwargs: tmp_path / "result.json")
    result = runner.invoke(
        app,
        ["dast", str(tmp_path), "--base-url", "http://example.test", "--openapi", str(spec),
         "--role-header", "admin=Authorization: Bearer ADMINSECRET",
         "--role-header", "guest=Authorization: Bearer GUESTSECRET",
         "--role-header", "anonymous=",
         "--access-rules", str(rules)],
    )

    assert result.exit_code == 0, result.output
    assert captured["kwargs"]["role_headers"] == {
        "admin": {"Authorization": "Bearer ADMINSECRET"},
        "guest": {"Authorization": "Bearer GUESTSECRET"},
        "anonymous": {},
    }
    assert captured["kwargs"]["access_rules"] == {"GET /admin": ["admin"]}
    assert "ADMINSECRET" not in result.output and "GUESTSECRET" not in result.output


def test_dast_cli_reports_route_write_and_authorization_counts(tmp_path, monkeypatch):
    import aletheore.cli as cli

    spec = tmp_path / "openapi.json"
    spec.write_text('{"openapi":"3.0.0","paths":{"/admin":{"get":{},"post":{}}}}')
    bodies = tmp_path / "bodies.json"
    bodies.write_text('{"POST /admin":{"body":{"name":"sample"}}}')
    rules = tmp_path / "rules.json"
    rules.write_text('{"GET /admin":["admin"]}')
    monkeypatch.setattr(
        cli,
        "run_dast",
        lambda *_args, **_kwargs: {
            "checked_at": "now", "truncated": False, "results": [{}, {}, {}], "findings": [],
            "routes_considered": 2, "routes_skipped": 1, "route_results_count": 2,
            "requests_attempted": 7, "query_probes_planned": 3, "query_probes_attempted": 2,
            "active_check_routes_skipped": 1, "response_truncations": 1,
            "write_methods_enabled": True, "write_operations_probed": 1, "write_request_count": 2,
            "body_fields_unprobed": 2,
            "authorization_rules_checked": 1, "authorization_role_requests": 2,
        },
    )
    monkeypatch.setattr(cli, "save_dast", lambda *_args, **_kwargs: tmp_path / "result.json")
    result = runner.invoke(
        app,
        ["dast", str(tmp_path), "--base-url", "http://example.test", "--openapi", str(spec),
         "--allow-write-methods", "--request-bodies", str(bodies),
         "--role-header", "admin=Authorization: admin", "--role-header", "guest=Authorization: guest",
         "--access-rules", str(rules)],
    )

    assert result.exit_code == 0, result.output
    assert "Checked 2 route(s); 1 skipped; 0 observations." in result.output
    assert "Request body probe limit left 2 field(s) untested" in result.output
    assert "Requests attempted: 7; query probes: 2/3; active checks skipped after missing-method responses: 1; response truncations: 1." in result.output
    assert "Explicit write probes: 1 operation(s), 2 request(s)." in result.output
    assert "Authorization checks: 1 rule(s), 2 role request(s)." in result.output


def test_dast_cli_can_crawl_without_preexisting_air(tmp_path, monkeypatch):
    import aletheore.cli as cli

    captured = {}

    def fake_run_dast(endpoints, base_url, timeout, **kwargs):
        captured.update(endpoints=endpoints, base_url=base_url, kwargs=kwargs)
        return {
            "checked_at": "now", "truncated": False,
            "crawl": {
                "enabled": True,
                "pages_visited": 2,
                "truncated": True,
                "browser_requests_truncated": True,
            },
            "results": [{"endpoint": {"path": "/"}}], "findings": [],
        }

    monkeypatch.setattr(cli, "run_dast", fake_run_dast)
    monkeypatch.setattr(cli, "save_dast", lambda *_args, **_kwargs: tmp_path / "result.json")
    result = runner.invoke(
        app,
        ["dast", str(tmp_path), "--base-url", "http://example.test", "--crawl"],
    )

    assert result.exit_code == 0, result.output
    assert captured["endpoints"] == []
    assert captured["kwargs"]["crawl"] is True
    assert "Crawled 2 same-origin HTML page(s)" in result.output
    assert "Crawl stopped at a configured page, link, or browser-request limit." in result.output
    assert "Rendered browser request limit reached." in result.output


def test_dast_cli_writes_valid_sarif_output(tmp_path, monkeypatch):
    import aletheore.cli as cli

    spec = tmp_path / "openapi.yaml"
    spec.write_text("openapi: 3.0.0\npaths:\n  /health:\n    get: {}\n")
    output = tmp_path / "reports" / "dast.sarif"
    monkeypatch.setattr(
        cli,
        "run_dast",
        lambda *_args, **_kwargs: {
            "checked_at": "2026-12-18T00:00:00+00:00",
            "base_url": "https://staging.example.test",
            "truncated": False,
            "routes_considered": 1,
            "results": [],
            "findings": [
                {
                    "rule_id": "reflected-input",
                    "severity": "info",
                    "message": "Query parameter q was reflected.",
                    "method": "GET",
                    "path": "/search",
                    "parameter": "q",
                    "evidence": "marker found",
                }
            ],
        },
    )
    result = runner.invoke(
        app,
        [
            "dast", str(tmp_path), "--base-url", "https://staging.example.test",
            "--openapi", str(spec), "--format", "sarif", "--output", str(output),
        ],
    )

    assert result.exit_code == 0, result.output
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["version"] == "2.1.0"
    assert report["runs"][0]["results"][0]["ruleId"] == "reflected-input"
    assert report["runs"][0]["properties"]["routesConsidered"] == 1


@pytest.mark.parametrize(
    "url",
    ["http://localhost:3000", "http://127.0.0.1", "http://127.8.0.2:9", "http://[::1]:8000/app", "http://api.localhost"],
)
def test_require_agent_dast_target_allows_loopback(url):
    from aletheore.dast import require_agent_dast_target

    require_agent_dast_target(url, environ={})


@pytest.mark.parametrize(
    "url",
    ["http://169.254.169.254/", "http://192.168.1.1", "https://example.com", "http://localhost.evil.com", "http://0.0.0.0:80"],
)
def test_require_agent_dast_target_refuses_other_hosts(url):
    from aletheore.dast import require_agent_dast_target

    with pytest.raises(ValueError, match="ALETHEORE_DAST_ALLOWED_HOSTS"):
        require_agent_dast_target(url, environ={})


def test_require_agent_dast_target_matches_allowed_hosts_case_insensitively():
    from aletheore.dast import require_agent_dast_target

    require_agent_dast_target("https://Staging.Example.com:8443/x", environ={"ALETHEORE_DAST_ALLOWED_HOSTS": "staging.example.com."})
    with pytest.raises(ValueError):
        require_agent_dast_target("https://other.example.com", environ={"ALETHEORE_DAST_ALLOWED_HOSTS": "staging.example.com"})
