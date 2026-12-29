import http.server
import threading
import time
import urllib.error

import pytest
from unittest.mock import MagicMock, patch

from aletheore.healthcheck import _substitute_path_params, run_healthcheck, save_healthcheck


def _mock_response(status: int, headers: dict | None = None, body: bytes = b""):
    mock = MagicMock()
    mock.status = status
    mock.headers = headers or {}
    mock.read.return_value = body
    mock.__enter__.return_value = mock
    mock.__exit__.return_value = False
    return mock


def test_run_healthcheck_reports_reachable_get_endpoint():
    endpoints = [
        {
            "method": "GET",
            "path": "/health",
            "framework": "flask",
            "file": "app.py",
            "line": 1,
            "handler": "health",
            "unresolved": False,
        }
    ]

    with patch("aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=_mock_response(200)):
        result = run_healthcheck(endpoints, "http://localhost:5000")

    assert result["base_url"] == "http://localhost:5000"
    assert len(result["results"]) == 1
    entry = result["results"][0]
    assert entry["status_code"] == 200
    assert entry["reachable"] is True
    assert entry["note"] is None


def test_run_healthcheck_checks_endpoints_concurrently():
    # Asserts on the recorded call windows actually overlapping, not a
    # tight total-wall-clock threshold - a fixed cutoff like "elapsed <
    # 0.25" is a condition-based check in disguise (did the checks run
    # concurrently?) expressed as an arbitrary timing number instead, and
    # CI-runner scheduling noise can push even genuinely-overlapped calls
    # past a tight bound. Real, observed failure this fixes: elapsed=0.268
    # against this exact 0.25s cutoff on a loaded CI runner, nowhere near
    # the ~400ms fully-serial floor (8 endpoints x 50ms). Same fix already
    # applied once to test_live_wiki.py's identical anti-pattern (#318) -
    # this sibling test wasn't part of that sweep.
    endpoints = [
        {"method": "GET", "path": f"/health/{index}", "unresolved": False}
        for index in range(8)
    ]

    call_windows: list[tuple[float, float]] = []
    windows_lock = threading.Lock()

    def slow_open(*args, **kwargs):
        call_start = time.monotonic()
        time.sleep(0.05)
        call_end = time.monotonic()
        with windows_lock:
            call_windows.append((call_start, call_end))
        return _mock_response(200)

    with patch("aletheore.healthcheck._NO_REDIRECT_OPENER.open", side_effect=slow_open):
        result = run_healthcheck(endpoints, "http://localhost:5000")

    assert len(result["results"]) == len(endpoints)
    assert all(entry["reachable"] is True for entry in result["results"])
    # Real proof of concurrency: at least two calls' [start, end) windows
    # genuinely intersect - a fully serial implementation could never
    # produce this, regardless of how loaded the machine running the test
    # is.
    assert len(call_windows) == len(endpoints)
    overlapping_pairs = [
        (a, b)
        for i, a in enumerate(call_windows)
        for b in call_windows[i + 1:]
        if a[0] < b[1] and b[0] < a[1]
    ]
    assert overlapping_pairs, f"no overlapping call windows found: {call_windows}"
    # No wall-clock assertion on purpose. This used to also assert
    # elapsed < 0.4, but 8 calls x 50ms is exactly 400ms when fully serial,
    # so that threshold had no margin: macOS CI runners landed at 0.402 and
    # 0.44 and failed unrelated PRs. The overlap check above is the real
    # proof - a serial implementation cannot produce it on any machine.


def test_run_healthcheck_substitutes_path_params_and_notes_it():
    endpoints = [
        {
            "method": "GET",
            "path": "/users/<int:id>",
            "framework": "flask",
            "file": "app.py",
            "line": 1,
            "handler": "get_user",
            "unresolved": False,
        }
    ]

    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=_mock_response(404)
    ) as mock_urlopen:
        result = run_healthcheck(endpoints, "http://localhost:5000")

    called_url = mock_urlopen.call_args[0][0].full_url
    assert called_url == "http://localhost:5000/users/1"
    assert result["results"][0]["note"] == (
        "path contains parameters, tested with placeholder value(s)"
    )


@pytest.mark.parametrize("path", ["/files/*", "/files/**", "/files/*path"])
def test_run_healthcheck_substitutes_wildcard_routes_and_notes_it(path):
    endpoints = [
        {
            "method": "GET",
            "path": path,
            "framework": "express",
            "file": "routes.js",
            "line": 1,
            "handler": "files",
            "unresolved": False,
        }
    ]

    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open",
        side_effect=urllib.error.HTTPError("url", 404, "not found", {}, None),
    ) as mock_urlopen:
        result = run_healthcheck(endpoints, "http://localhost:5000")

    called_url = mock_urlopen.call_args[0][0].full_url
    assert called_url == "http://localhost:5000/files/1"
    assert result["results"][0]["status_code"] == 404
    assert result["results"][0]["note"] == (
        "path contains parameters, tested with placeholder value(s)"
    )


@pytest.mark.parametrize("framework,path", [
    ("express", "/users/:id/files/*path"),
    ("fastify", "/files/*"),
    ("nestjs", "/files/*"),
    ("sails", "/files/*"),
    ("moleculer", "/files/*"),
    ("routing-controllers", "/files/*"),
    ("gin", "/files/*path"),
    ("echo", "/files/*"),
    ("fiber", "/files/*"),
    ("chi", "/files/*"),
    ("httprouter", "/files/*path"),
    ("beego", "/files/*"),
    ("martini", "/files/**"),
    ("macaron", "/files/*"),
    ("goji", "/files/*"),
    ("rails", "/files/*path"),
    ("sinatra", "/files/*"),
    ("pyramid", "/files/*path"),
    ("spring_boot", "/files/**"),
    ("spring_functional", "/files/**"),
    ("javalin", "/files/*"),
    ("spark", "/files/*"),
    ("vertx", "/files/*"),
    ("jooby", "/files/*path"),
    ("servlet", "/files/*"),
    ("ktor", "/files/*"),
    ("axum", "/files/*path"),
    ("loco", "/files/*path"),
    ("tide", "/files/*path"),
    ("poem", "/files/*path"),
    ("iron", "/files/*"),
    ("flight", "/files/*"),
    ("fatfree", "/files/*"),
    ("cakephp", "/files/*"),
    ("vapor", "/files/**"),
    ("kemal", "/files/*path"),
    ("mojolicious", "/files/*path"),
    ("dancer", "/files/**"),
    ("kelp", "/files/*path"),
    ("compojure", "/files/*"),
    ("reitit", "/files/*path"),
    ("pedestal", "/files/*path"),
    ("lapis", "/files/*"),
    ("lor", "/files/*"),
    ("dream", "/files/**"),
    ("plug", "/files/*glob"),
    ("phoenix", "/files/*glob"),
])
def test_run_healthcheck_substitutes_supported_framework_wildcards(framework, path):
    endpoint = {"method": "GET", "path": path, "framework": framework}
    expected = "/users/1/files/1" if framework == "express" else "/files/1"

    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=_mock_response(200)
    ) as mock_urlopen:
        result = run_healthcheck([endpoint], "http://localhost:5000")

    assert mock_urlopen.call_args[0][0].full_url == "http://localhost:5000" + expected
    entry = result["results"][0]
    assert entry["path"] == path
    assert entry["healthy"] is True
    assert entry["note"] == "path contains parameters, tested with placeholder value(s)"


@pytest.mark.parametrize("metadata", [
    {"framework": "flask"},
    {"framework": "flask_or_fastapi"},
    {"framework": "fastapi"},
    {"framework": "quart"},
    {"framework": "starlette"},
    {"framework": "aiohttp"},
    {},
    {"framework": None},
    {"framework": ""},
    {"framework": "unknown"},
])
@pytest.mark.parametrize("path,expected,had_params", [
    ("/files/*archive", "/files/*archive", False),
    ("/files/**", "/files/**", False),
    ("/users/<int:id>/files/*archive", "/users/1/files/*archive", True),
    ("/files/*archive/users/<int:id>", "/files/*archive/users/1", True),
])
def test_run_healthcheck_preserves_literal_asterisks(metadata, path, expected, had_params):
    endpoint = {"method": "GET", "path": path, **metadata}
    expected_url = "http://localhost:5000" + expected

    def serve_literal_route(request, **kwargs):
        if request.full_url != expected_url:
            raise urllib.error.HTTPError(request.full_url, 404, "not found", {}, None)
        return _mock_response(200)

    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open", side_effect=serve_literal_route
    ) as mock_urlopen:
        result = run_healthcheck([endpoint], "http://localhost:5000")

    assert mock_urlopen.call_args[0][0].full_url == expected_url
    entry = result["results"][0]
    assert entry["path"] == path
    assert entry["status_code"] == 200
    assert entry["healthy"] is True
    assert entry["note"] == (
        "path contains parameters, tested with placeholder value(s)" if had_params else None
    )


@pytest.mark.parametrize("path,expected", [
    ("/users/<int:id>/files/*archive", "/users/1/files/*archive"),
    ("/users/{id}/files/*archive", "/users/1/files/*archive"),
    (r"/users/:id(\d+)?/files/*archive", "/users/1/files/*archive"),
    ("/users/:id*/files/*archive", "/users/1/files/*archive"),
    ("/files/*archive/users/{id}", "/files/*archive/users/1"),
])
def test_substitute_path_params_preserves_literal_asterisks_by_default(path, expected):
    assert _substitute_path_params(path) == (expected, True)


@pytest.mark.parametrize("framework", [
    "spring_boot", "spring_functional", "sinatra", "spark", "fiber",
    "fatfree", "compojure", "lapis",
])
@pytest.mark.parametrize("path,expected", [
    ("/files/*archive", "/files/1archive"),
    ("/files/pre*archive", "/files/pre1archive"),
    ("/files/*2026.zip", "/files/12026.zip"),
    ("/users/{id}/files/*archive", "/users/1/files/1archive"),
])
def test_substitute_path_params_preserves_anonymous_wildcard_suffixes(framework, path, expected):
    assert _substitute_path_params(path, framework=framework) == (expected, True)


@pytest.mark.parametrize("framework", ["ktor", "vapor"])
@pytest.mark.parametrize("path,expected,had_params", [
    ("/files/*archive", "/files/*archive", False),
    ("/files/pre*archive", "/files/pre*archive", False),
    ("/files/*/archive", "/files/1/archive", True),
    ("/files/{id}/*archive", "/files/1/*archive", True),
])
def test_substitute_path_params_recognizes_only_whole_segment_wildcards(
    framework, path, expected, had_params
):
    assert _substitute_path_params(path, framework=framework) == (expected, had_params)


@pytest.mark.parametrize("framework,expected,had_params", [
    ("ktor", "/files/**", False),
    ("vapor", "/files/1", True),
    ("dream", "/files/1", True),
])
def test_substitute_path_params_distinguishes_segment_wildcards_from_catchalls(
    framework, expected, had_params
):
    assert _substitute_path_params("/files/**", framework=framework) == (expected, had_params)


@pytest.mark.parametrize("path,expected,had_params", [
    ("/files/*", "/files/*", False),
    ("/files/pre*archive", "/files/pre*archive", False),
    ("/files/:id/*", "/files/1/*", True),
    ("/files/pre**archive", "/files/pre**archive", False),
])
def test_substitute_path_params_preserves_dream_literal_stars(path, expected, had_params):
    assert _substitute_path_params(path, framework="dream") == (expected, had_params)


@pytest.mark.parametrize("status", [200, 404])
@pytest.mark.parametrize("filename,source,framework,path,expected", [
    (
        "Files.java",
        'import org.springframework.web.bind.annotation.*;\n'
        '@RestController class Files { @GetMapping("/files/*archive") '
        'public String files() { return "ok"; } }',
        "spring_boot", "/files/*archive", "/files/1archive",
    ),
    (
        "Files.java",
        'import org.springframework.web.servlet.function.RouterFunctions;\n'
        'class Files { Object routes() { return RouterFunctions.route()'
        '.GET("/users/{id}/files/*archive", this::files).build(); } }',
        "spring_functional", "/users/{id}/files/*archive", "/users/1/files/1archive",
    ),
    (
        "Files.kt",
        'import org.springframework.web.bind.annotation.*\n'
        '@RestController class Files {\n@GetMapping("/files/*archive")\n'
        'fun files(): String = "ok"\n}',
        "spring_boot", "/files/*archive", "/files/1archive",
    ),
    (
        "router.ex",
        'defmodule Router do\n  use Plug.Router\n  plug :match\n  plug :dispatch\n'
        '  get "/files/*glob" do\n    send_resp(conn, 200, "ok")\n  end\nend\n',
        "plug", "/files/*glob", "/files/1",
    ),
    (
        "router.ex",
        'defmodule Router do\n  use Phoenix.Router\n'
        '  get "/files/*glob", FileController, :show\nend\n',
        "phoenix", "/files/*glob", "/files/1",
    ),
    (
        "router.ex",
        'use Plug.Router\nget "/users/:id/files/*glob" do\n'
        '  send_resp(conn, 200, "ok")\nend\n',
        "plug", "/users/:id/files/*glob", "/users/1/files/1",
    ),
    (
        "router.ex",
        'use Phoenix.Router\nget "/users/:id/files/*glob", FileController, :show\n',
        "phoenix", "/users/:id/files/*glob", "/users/1/files/1",
    ),
    (
        "routes.js",
        'const express = require("express");\nconst app = express();\n'
        'app.get("/files/*path", files);\n',
        "express", "/files/*path", "/files/1",
    ),
    (
        "routes.js",
        'module.exports = (app) => { app.get("/files/*path", files); };\n',
        "express", "/files/*path", "/files/1",
    ),
    (
        "routes.go",
        'package main\nimport "github.com/gin-gonic/gin"\n'
        'func routes() { r := gin.Default(); r.GET("/files/*path", files) }\n',
        "gin", "/files/*path", "/files/1",
    ),
    (
        "app.py",
        'from flask import Flask\napp = Flask(__name__)\n'
        '@app.route("/files/*archive")\ndef files():\n    return "ok"\n',
        "flask", "/files/*archive", "/files/*archive",
    ),
    (
        "routes.ml",
        'let routes = Dream.router [Dream.get "/files/*" handler]\n',
        "dream", "/files/*", "/files/*",
    ),
])
def test_run_healthcheck_uses_scanner_wildcard_semantics(
    tmp_path, filename, source, framework, path, expected, status
):
    from aletheore.endpoints import map_api_endpoints

    (tmp_path / filename).write_text(source)
    endpoints = map_api_endpoints(tmp_path)["endpoints"]
    assert len(endpoints) == 1
    assert endpoints[0]["framework"] == framework
    assert endpoints[0]["path"] == path
    expected_url = "http://localhost:5000" + expected

    def serve_matching_route(request, **kwargs):
        if request.full_url != expected_url:
            raise urllib.error.HTTPError(request.full_url, 404, "not found", {}, None)
        if status == 404:
            raise urllib.error.HTTPError(request.full_url, 404, "not found", {}, None)
        return _mock_response(200)

    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open", side_effect=serve_matching_route
    ) as mock_urlopen:
        result = run_healthcheck(endpoints, "http://localhost:5000")

    assert mock_urlopen.call_args[0][0].full_url == expected_url
    entry = result["results"][0]
    assert entry["path"] == path
    assert entry["status_code"] == status
    assert entry["reachable"] is True
    assert entry["healthy"] is (status == 200)
    assert entry["note"] == (
        None if path == expected else "path contains parameters, tested with placeholder value(s)"
    )


@pytest.mark.parametrize("version,major", [
    ("4.21.2", 4), ("^4.21.2", 4), ("~4.21.2", 4), ("4", 4),
    ("4.x", 4), ("4.*", 4), ("4.21.x", 4),
    ("5.1.0", 5), ("^5.1.0", 5),
    ("5.x", 5), ("5.*", 5), ("5.1.x", 5),
])
@pytest.mark.parametrize("imports_express", [True, False])
@pytest.mark.parametrize("path,legacy_path,named_path", [
    ("/ab*cd", "/ab1cd", "/ab1"),
    ("/files/*path", "/files/1path", "/files/1"),
])
def test_run_healthcheck_respects_declared_express_wildcard_dialect(
    tmp_path, version, major, imports_express, path, legacy_path, named_path
):
    from aletheore.endpoints import map_api_endpoints

    (tmp_path / "package.json").write_text('{"dependencies":{"express":"' + version + '"}}')
    source = (
        'const express = require("express");\nconst app = express();\n'
        f'app.get("{path}", handler);\n'
        if imports_express else
        f'module.exports = (app) => {{ app.get("{path}", handler); }};\n'
    )
    filename = "app.js" if imports_express else "routes.js"
    (tmp_path / filename).write_text(source)
    if not imports_express:
        (tmp_path / "app.js").write_text(
            'const express = require("express");\nconst app = express();\n'
            'require("./routes")(app);\n'
        )
    endpoints = map_api_endpoints(tmp_path)["endpoints"]
    assert len(endpoints) == 1
    assert endpoints[0]["file"] == filename
    assert endpoints[0]["framework"] == "express"
    assert endpoints[0]["framework_version"] == major
    expected_url = "http://localhost:5000" + (legacy_path if major == 4 else named_path)

    def serve_matching_route(request, **kwargs):
        if request.full_url != expected_url:
            raise urllib.error.HTTPError(request.full_url, 404, "not found", {}, None)
        return _mock_response(200)

    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open", side_effect=serve_matching_route
    ) as mock_urlopen:
        result = run_healthcheck(endpoints, "http://localhost:5000")

    assert mock_urlopen.call_args[0][0].full_url == expected_url
    assert result["results"][0]["healthy"] is True
    assert result["results"][0]["note"] == "path contains parameters, tested with placeholder value(s)"


@pytest.mark.parametrize("new_version", ["^5.1.0", "latest"])
@pytest.mark.parametrize("imports_express", [True, False])
def test_express_package_version_changes_refresh_cached_route_metadata(tmp_path, new_version, imports_express):
    from aletheore.endpoints import map_api_endpoints

    manifest = tmp_path / "package.json"
    manifest.write_text('{"dependencies":{"express":"^4.21.2"}}')
    source = (
        'import express from "express";\nconst app = express();\napp.get("/ab*cd", handler);\n'
        if imports_express else
        'module.exports = (app) => { app.get("/ab*cd", handler); };\n'
    )
    (tmp_path / "app.js").write_text(source)
    if not imports_express:
        (tmp_path / "server.js").write_text(
            'const express = require("express");\nconst app = express();\n'
            'require("./app")(app);\n'
        )
    previous = map_api_endpoints(tmp_path)["endpoints"]
    assert previous[0]["framework_version"] == 4
    manifest.write_text('{"dependencies":{"express":"' + new_version + '"}}')

    current = map_api_endpoints(tmp_path, unchanged_endpoints={"app.js": previous})["endpoints"]

    assert previous[0]["framework_version"] == 4
    assert current[0].get("framework_version") == (5 if new_version.startswith("^5") else None)


def test_express_version_comes_from_the_nearest_declaring_package(tmp_path):
    from aletheore.endpoints import map_api_endpoints

    (tmp_path / "package.json").write_text('{"dependencies":{"express":"^4.21.2"}}')
    nested = tmp_path / "service"
    nested.mkdir()
    (nested / "package.json").write_text('{"dependencies":{"express":"^5.1.0"}}')
    (nested / "app.js").write_text(
        'import express from "express";\nconst app = express();\napp.get("/files/*path", handler);\n'
        'app.get("/health", handler);\n'
    )

    endpoints = map_api_endpoints(tmp_path)["endpoints"]

    assert len(endpoints) == 2
    wildcard = next(endpoint for endpoint in endpoints if endpoint["path"] == "/files/*path")
    plain = next(endpoint for endpoint in endpoints if endpoint["path"] == "/health")
    assert wildcard["framework_version"] == 5
    assert "framework_version" not in plain


@pytest.mark.parametrize("manifest", [
    "{}",
    '{"dependencies":{"hono":"4.x"}}',
    '{"dependencies":{"express":"latest"}}',
])
@pytest.mark.parametrize("imports_express", [True, False])
def test_express_version_does_not_cross_an_independent_package_boundary(
    tmp_path, manifest, imports_express
):
    from aletheore.endpoints import map_api_endpoints

    (tmp_path / "package.json").write_text('{"dependencies":{"express":"4.x"}}')
    (tmp_path / "app.js").write_text(
        'const express = require("express");\nconst app = express();\n'
        'app.get("/ab*cd", handler);\n'
    )
    nested = tmp_path / "independent"
    nested.mkdir()
    (nested / "package.json").write_text(manifest)
    routes = nested / "src"
    routes.mkdir()
    source = (
        'const express = require("express");\nconst app = express();\n'
        'app.get("/files/*path", handler);\n'
        if imports_express else
        'module.exports = (app) => { app.get("/files/*path", handler); };\n'
    )
    (routes / "routes.js").write_text(source)

    endpoints = map_api_endpoints(tmp_path)["endpoints"]

    assert len(endpoints) == 2
    root = next(endpoint for endpoint in endpoints if endpoint["file"] == "app.js")
    independent = next(endpoint for endpoint in endpoints if endpoint["file"] != "app.js")
    assert root["framework_version"] == 4
    assert "framework_version" not in independent
    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=_mock_response(200)
    ) as mock_urlopen:
        result = run_healthcheck(endpoints, "http://localhost:5000")

    assert {call.args[0].full_url for call in mock_urlopen.call_args_list} == {
        "http://localhost:5000/ab1cd", "http://localhost:5000/files/1",
    }
    assert all(entry["healthy"] for entry in result["results"])


@pytest.mark.parametrize("manifest", [
    "{}", "{invalid json", '{"dependencies":{"express":null}}',
    '{"dependencies":{"express":">=4 <6"}}',
])
def test_express_version_is_not_guessed_from_unusable_metadata(tmp_path, manifest):
    from aletheore.endpoints import map_api_endpoints

    (tmp_path / "package.json").write_text(manifest)
    (tmp_path / "app.js").write_text(
        'import express from "express";\nconst app = express();\napp.get("/files/*path", handler);\n'
    )

    endpoints = map_api_endpoints(tmp_path)["endpoints"]

    assert len(endpoints) == 1
    assert "framework_version" not in endpoints[0]


@pytest.mark.parametrize("source", [
    'import { Hono } from "hono";\nconst app = new Hono();\napp.get("/files/*", handler);\n',
    'import express from "express";\nimport { Hono } from "hono";\n'
    'const app = new Hono();\napp.get("/files/*", handler);\n',
])
def test_express_dependency_does_not_assign_its_version_to_other_routers(tmp_path, source):
    from aletheore.endpoints import map_api_endpoints

    (tmp_path / "package.json").write_text('{"dependencies":{"express":"^4.21.2"}}')
    (tmp_path / "app.js").write_text(source)

    endpoints = map_api_endpoints(tmp_path)["endpoints"]

    assert endpoints
    assert all("framework_version" not in endpoint for endpoint in endpoints)


@pytest.mark.parametrize("sources,expected", [
    (
        {"app.ts": 'import { OpenAPIHono } from "@hono/zod-openapi";\n'
         'const app = new OpenAPIHono(); app.get("/files/*path", handler);\n'},
        {"/files/*path": (None, "/files/1")},
    ),
    (
        {"app.js": 'const { Hono } = require("hono");\nconst app = new Hono();\n'
         'require("./routes")(app);\n',
         "routes.js": 'module.exports = (app) => { app.get("/files/*path", handler); };\n'},
        {"/files/*path": (None, "/files/1")},
    ),
    (
        {"app.js": 'const express = require("express");\nconst { Hono } = require("hono");\n'
         'const app = express(); const hono = new Hono();\n'
         'app.get("/ab*cd", handler); hono.get("/files/*path", handler);\n'},
        {"/ab*cd": (4, "/ab1cd"), "/files/*path": (None, "/files/1")},
    ),
    (
        {"app.js": 'const { Router } = require("express");\n'
         'const { Hono } = require("hono");\n'
         'const router = Router(); const hono = new Hono();\n'
         'router.get("/ab*cd", handler); hono.get("/files/*path", handler);\n'},
        {"/ab*cd": (4, "/ab1cd"), "/files/*path": (None, "/files/1")},
    ),
    (
        {"app.js": 'const express = require("express");\nconst app = express();\n'
         'require("./routes")(app);\n',
         "routes.js": 'module.exports = (app) => { app.get("/ab*cd", handler); };\n'},
        {"/ab*cd": (4, "/ab1cd")},
    ),
    (
        {"app.js": 'import express from "express";\nimport routes from "./routes";\n'
         'const app = express(); routes(app);\n',
         "routes.js": 'export default (app) => { app.get("/ab*cd", handler); };\n'},
        {"/ab*cd": (4, "/ab1cd")},
    ),
    (
        {"app.js": 'const express = require("express");\nconst { Hono } = require("hono");\n'
         'const app = express(); app.get("/ab*cd", handler);\n'
         'function addRoutes(app) { app.get("/files/*path", handler); }\n'
         'addRoutes(new Hono());\n'},
        {"/ab*cd": (4, "/ab1cd"), "/files/*path": (None, "/files/1")},
    ),
    (
        {"routes.js": 'module.exports = (app) => { app.get("/files/*path", handler); };\n'},
        {"/files/*path": (None, "/files/1")},
    ),
    (
        {"app.js": 'const express = require("express");\nconst { Hono } = require("hono");\n'
         'const app = express(); const hono = new Hono();\n'
         'const routes = require("./routes"); routes(app); routes(hono);\n',
         "routes.js": 'module.exports = (app) => { app.get("/files/*path", handler); };\n'},
        {"/files/*path": (None, "/files/1")},
    ),
])
def test_express_wildcard_version_requires_receiver_ownership(tmp_path, sources, expected):
    from aletheore.endpoints import map_api_endpoints

    (tmp_path / "package.json").write_text('{"dependencies":{"express":"4.x"}}')
    for filename, source in sources.items():
        (tmp_path / filename).write_text(source)
    endpoints = map_api_endpoints(tmp_path)["endpoints"]

    assert len(endpoints) == len(expected)
    for endpoint in endpoints:
        assert endpoint.get("framework_version") == expected[endpoint["path"]][0]
    expected_urls = {"http://localhost:5000" + probe for _, probe in expected.values()}

    def serve_matching_route(request, **kwargs):
        if request.full_url not in expected_urls:
            raise urllib.error.HTTPError(request.full_url, 404, "not found", {}, None)
        return _mock_response(200)

    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open", side_effect=serve_matching_route
    ) as mock_urlopen:
        result = run_healthcheck(endpoints, "http://localhost:5000")

    assert {call.args[0].full_url for call in mock_urlopen.call_args_list} == expected_urls
    assert all(entry["healthy"] for entry in result["results"])


def test_express_wildcard_version_refreshes_when_registration_owner_changes(tmp_path):
    from aletheore.endpoints import map_api_endpoints

    (tmp_path / "package.json").write_text('{"dependencies":{"express":"4.x"}}')
    caller = tmp_path / "app.js"
    caller.write_text(
        'const express = require("express"); const app = express(); require("./routes")(app);\n'
    )
    (tmp_path / "routes.js").write_text(
        'module.exports = (app) => { app.get("/files/*path", handler); };\n'
    )
    previous = map_api_endpoints(tmp_path)["endpoints"]
    assert previous[0]["framework_version"] == 4
    caller.write_text(
        'const { Hono } = require("hono"); const app = new Hono(); require("./routes")(app);\n'
    )

    current = map_api_endpoints(tmp_path, unchanged_endpoints={"routes.js": previous})["endpoints"]

    assert "framework_version" not in current[0]
    for endpoints, expected in [(previous, "/files/1path"), (current, "/files/1")]:
        with patch(
            "aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=_mock_response(200)
        ) as mock_urlopen:
            run_healthcheck(endpoints, "http://localhost:5000")
        assert mock_urlopen.call_args[0][0].full_url == "http://localhost:5000" + expected


def test_substitute_path_params_drops_express_regex_suffixes():
    cases = [
        ("/users/:id", "/users/1"),
        (r"/users/:id(\d+)", "/users/1"),
        (r"/users/:id((?:a|b)+)", "/users/1"),
        (r"/users/:id(\d+)/posts/:post_id", "/users/1/posts/1"),
        (r"/users/:id(\(\d+\))", "/users/1"),
        ("/users/<int:id>", "/users/1"),
        ("/users/{id}", "/users/1"),
        ("/users/:id/files/*path", "/users/1/files/1"),
        ("/health", "/health"),
    ]
    for path, expected in cases:
        assert _substitute_path_params(path, framework="express")[0] == expected, path


def test_substitute_path_params_reports_whether_a_parameter_was_replaced():
    assert _substitute_path_params(r"/users/:id(\d+)")[1] is True
    assert _substitute_path_params("/users/{id}")[1] is True
    assert _substitute_path_params("/health")[1] is False


def test_run_healthcheck_drops_the_express_regex_from_the_probed_url():
    endpoints = [
        {
            "method": "GET",
            "path": r"/users/:id(\d+)",
            "framework": "express",
            "file": "routes.js",
            "line": 1,
            "handler": "getUser",
            "unresolved": False,
        }
    ]

    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=_mock_response(404)
    ) as mock_urlopen:
        result = run_healthcheck(endpoints, "http://localhost:3000")

    assert mock_urlopen.call_args[0][0].full_url == "http://localhost:3000/users/1"
    assert result["results"][0]["note"] == (
        "path contains parameters, tested with placeholder value(s)"
    )


def test_run_healthcheck_probes_non_get_methods_via_get_for_reachability_only():
    endpoints = [
        {
            "method": "POST",
            "path": "/users",
            "framework": "flask",
            "file": "app.py",
            "line": 1,
            "handler": "create_user",
            "unresolved": False,
        }
    ]

    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open",
        side_effect=urllib.error.HTTPError("url", 405, "method not allowed", {}, None),
    ) as mock_urlopen:
        result = run_healthcheck(endpoints, "http://localhost:5000")

    mock_urlopen.assert_called_once()
    entry = result["results"][0]
    assert entry.get("skipped") is not True
    assert entry["method"] == "POST"
    assert entry["reachable"] is True
    assert entry["status_code"] == 405
    assert entry["reachability_only"] is True
    assert entry["response_shape"] is None
    assert "probed via GET for reachability only" in entry["note"]


def test_run_healthcheck_reports_non_get_endpoint_unreachable_on_connection_error():
    endpoints = [
        {
            "method": "POST",
            "path": "/webhook",
            "framework": "flask",
            "file": "app.py",
            "line": 1,
            "handler": "webhook",
            "unresolved": False,
        }
    ]

    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open",
        side_effect=urllib.error.URLError("connection refused"),
    ):
        result = run_healthcheck(endpoints, "http://localhost:5000")

    entry = result["results"][0]
    assert entry["reachable"] is False
    assert entry["reachability_only"] is True


def test_run_healthcheck_get_endpoint_is_not_marked_reachability_only():
    endpoints = [
        {
            "method": "GET",
            "path": "/health",
            "framework": "flask",
            "file": "app.py",
            "line": 1,
            "handler": "health",
            "unresolved": False,
        }
    ]

    with patch("aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=_mock_response(200)):
        result = run_healthcheck(endpoints, "http://localhost:5000")

    assert result["results"][0]["reachability_only"] is False


def test_run_healthcheck_treats_any_method_as_get_checkable():
    endpoints = [
        {
            "method": "ANY",
            "path": "/items",
            "framework": "django",
            "file": "urls.py",
            "line": 1,
            "handler": "views.items",
            "unresolved": False,
        }
    ]

    with patch("aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=_mock_response(200)):
        result = run_healthcheck(endpoints, "http://localhost:8000")

    assert result["results"][0].get("skipped") is not True
    assert result["results"][0]["reachable"] is True


def test_run_healthcheck_skips_unresolved_indirection_entries():
    endpoints = [
        {
            "method": None,
            "path": "myapp.urls",
            "framework": "django",
            "file": "urls.py",
            "line": 1,
            "handler": "include(...)",
            "unresolved": True,
        }
    ]

    with patch("aletheore.healthcheck._NO_REDIRECT_OPENER.open") as mock_urlopen:
        result = run_healthcheck(endpoints, "http://localhost:8000")

    mock_urlopen.assert_not_called()
    assert result["results"][0]["skipped"] is True
    assert "unresolved" in result["results"][0]["reason"]


def test_run_healthcheck_reports_http_error_status_as_reachable():
    endpoints = [
        {
            "method": "GET",
            "path": "/missing",
            "framework": "flask",
            "file": "app.py",
            "line": 1,
            "handler": "x",
            "unresolved": False,
        }
    ]

    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open",
        side_effect=urllib.error.HTTPError("url", 404, "not found", {}, None),
    ):
        result = run_healthcheck(endpoints, "http://localhost:5000")

    assert result["results"][0]["status_code"] == 404
    assert result["results"][0]["reachable"] is True


def test_no_redirect_handler_refuses_to_build_a_redirect_request():
    from aletheore.healthcheck import _NoRedirectHandler

    handler = _NoRedirectHandler()
    # Returning None tells urllib's opener not to follow the redirect - it
    # raises HTTPError for the 3xx instead. This is a direct check on that
    # contract, independent of how the opener surfaces it.
    assert (
        handler.redirect_request(
            MagicMock(), MagicMock(), 307, "temporary redirect", {}, "https://internal.example/secret"
        )
        is None
    )


def test_run_healthcheck_reports_redirect_as_reachable_without_following_it():
    endpoints = [
        {
            "method": "GET",
            "path": "/auth/login",
            "framework": "fastapi",
            "file": "auth.py",
            "line": 1,
            "handler": "login",
            "unresolved": False,
        }
    ]

    # A no-redirect opener raises HTTPError for a 3xx rather than chasing
    # it - this is what stands between a monitored endpoint's redirect and
    # this checker being made to probe wherever that redirect points.
    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open",
        side_effect=urllib.error.HTTPError("url", 307, "temporary redirect", {}, None),
    ) as mock_open:
        result = run_healthcheck(endpoints, "http://localhost:5000")

    mock_open.assert_called_once()
    entry = result["results"][0]
    assert entry["status_code"] == 307
    assert entry["reachable"] is True


def test_run_healthcheck_reports_unreachable_on_connection_error():
    endpoints = [
        {
            "method": "GET",
            "path": "/x",
            "framework": "flask",
            "file": "app.py",
            "line": 1,
            "handler": "x",
            "unresolved": False,
        }
    ]

    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open",
        side_effect=urllib.error.URLError("connection refused"),
    ):
        result = run_healthcheck(endpoints, "http://localhost:9999")

    assert result["results"][0]["reachable"] is False
    assert result["results"][0]["status_code"] is None


def test_run_healthcheck_captures_response_shape_for_json_object():
    endpoints = [
        {
            "method": "GET",
            "path": "/users/1",
            "framework": "flask",
            "file": "app.py",
            "line": 1,
            "handler": "get_user",
            "unresolved": False,
        }
    ]

    response = _mock_response(
        200,
        headers={"Content-Type": "application/json"},
        body=b'{"id": 1, "name": "Ada", "email": "ada@example.com"}',
    )

    with patch("aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=response):
        result = run_healthcheck(endpoints, "http://localhost:5000")

    assert result["results"][0]["response_shape"] == ["email", "id", "name"]


def test_run_healthcheck_captures_response_shape_for_json_list_of_objects():
    endpoints = [
        {
            "method": "GET",
            "path": "/users",
            "framework": "flask",
            "file": "app.py",
            "line": 1,
            "handler": "x",
            "unresolved": False,
        }
    ]

    response = _mock_response(
        200,
        headers={"Content-Type": "application/json"},
        body=b'[{"id": 1, "name": "Ada"}, {"id": 2, "name": "Bea"}]',
    )

    with patch("aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=response):
        result = run_healthcheck(endpoints, "http://localhost:5000")

    assert result["results"][0]["response_shape"] == ["id", "name"]


def test_run_healthcheck_response_shape_is_none_for_non_json_content_type():
    endpoints = [
        {
            "method": "GET",
            "path": "/health",
            "framework": "flask",
            "file": "app.py",
            "line": 1,
            "handler": "x",
            "unresolved": False,
        }
    ]

    response = _mock_response(200, headers={"Content-Type": "text/plain"}, body=b"OK")

    with patch("aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=response):
        result = run_healthcheck(endpoints, "http://localhost:5000")

    assert result["results"][0]["response_shape"] is None


def test_run_healthcheck_response_shape_is_none_for_malformed_json():
    endpoints = [
        {
            "method": "GET",
            "path": "/broken",
            "framework": "flask",
            "file": "app.py",
            "line": 1,
            "handler": "x",
            "unresolved": False,
        }
    ]

    response = _mock_response(
        200,
        headers={"Content-Type": "application/json"},
        body=b"not actually json",
    )

    with patch("aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=response):
        result = run_healthcheck(endpoints, "http://localhost:5000")

    assert result["results"][0]["response_shape"] is None


def test_run_healthcheck_response_shape_is_none_on_unreachable():
    endpoints = [
        {
            "method": "GET",
            "path": "/x",
            "framework": "flask",
            "file": "app.py",
            "line": 1,
            "handler": "x",
            "unresolved": False,
        }
    ]

    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open",
        side_effect=urllib.error.URLError("connection refused"),
    ):
        result = run_healthcheck(endpoints, "http://localhost:9999")

    assert result["results"][0]["response_shape"] is None


def test_run_healthcheck_rejects_file_scheme(tmp_path):
    # urllib's default opener retains a FileHandler regardless of which
    # extra handlers build_opener() is given - without this check, a
    # file:// base_url is opened as a local file rather than rejected.
    secret = tmp_path / "secret.json"
    secret.write_text('{"password": "hunter2"}')

    with pytest.raises(ValueError, match="http or https"):
        run_healthcheck([], f"file://{secret}")


def test_run_healthcheck_rejects_ftp_scheme():
    with pytest.raises(ValueError, match="http or https"):
        run_healthcheck([], "ftp://example.com")


def test_run_healthcheck_rejects_missing_scheme():
    with pytest.raises(ValueError, match="http or https"):
        run_healthcheck([], "example.com")


def test_run_healthcheck_accepts_https():
    with patch("aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=_mock_response(200)):
        result = run_healthcheck([], "https://example.com")
    assert result["base_url"] == "https://example.com"


class _OKHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):  # quiet test output
        pass


@pytest.fixture
def local_http_server():
    server = http.server.HTTPServer(("127.0.0.1", 0), _OKHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        thread.join()


# ".invalid" is reserved by RFC 2606 to never resolve - the strongest
# available guarantee that a real network DNS lookup for this hostname
# fails, which is exactly what these tests need to prove: with pinning, the
# request must succeed anyway (proving the connection never asked the
# resolver about the hostname at all); without it, the request must fail
# with the resolver's own error (proving these aren't accidentally passing
# for some unrelated reason).
_UNRESOLVABLE_HOSTNAME = "this-host-does-not-exist.invalid"


def test_run_healthcheck_with_pinned_ip_never_resolves_the_hostname(local_http_server):
    endpoints = [{"method": "GET", "path": "/health", "unresolved": False}]
    base_url = f"http://{_UNRESOLVABLE_HOSTNAME}:{local_http_server}"

    result = run_healthcheck(endpoints, base_url, pinned_ip="127.0.0.1")

    entry = result["results"][0]
    assert entry["reachable"] is True
    assert entry["status_code"] == 200


def test_run_healthcheck_without_pinning_still_resolves_the_hostname_normally(local_http_server):
    # Baseline for the test above: without pinned_ip, the same unresolvable
    # hostname fails exactly as a real DNS-dependent connection should -
    # proving the prior test's success came from pinning, not from
    # something incidental (e.g. the request never actually going out).
    endpoints = [{"method": "GET", "path": "/health", "unresolved": False}]
    base_url = f"http://{_UNRESOLVABLE_HOSTNAME}:{local_http_server}"

    result = run_healthcheck(endpoints, base_url)

    entry = result["results"][0]
    assert entry["reachable"] is False


def test_save_healthcheck_rotates_at_21st_save_keeping_20_newest(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    for hour in range(21):
        save_healthcheck(
            {
                "base_url": "x",
                "checked_at": f"2026-07-16T{hour:02d}:00:00+00:00",
                "results": [],
            },
            repo,
        )

    healthchecks_dir = repo / ".aletheore" / "healthchecks"
    files = sorted(healthchecks_dir.glob("*.json"))
    assert len(files) == 20


def test_response_shape_is_none_when_the_body_read_is_truncated():
    import http.client

    from aletheore.healthcheck import _response_shape

    class _Truncated:
        headers = {"Content-Type": "application/json"}

        def read(self, n):
            raise http.client.IncompleteRead(b"{\"a\"", 100)

    assert _response_shape(_Truncated()) is None


class _PathEchoHandler(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def do_GET(self):
        type(self).seen.append(self.path)
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def path_echo_server():
    _PathEchoHandler.seen = []
    server = http.server.HTTPServer(("127.0.0.1", 0), _PathEchoHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, _PathEchoHandler.seen
    finally:
        server.shutdown()
        thread.join()


def test_run_healthcheck_encodes_unsafe_paths_and_keeps_other_endpoints(path_echo_server):
    port, seen = path_echo_server
    endpoints = [
        {"method": "GET", "path": "/a b"},
        {"method": "GET", "path": "/café"},
        {"method": "GET", "path": "/already%20encoded?x=1&y=2"},
        {"method": "GET", "path": "/health"},
    ]

    result = run_healthcheck(endpoints, f"http://127.0.0.1:{port}")

    assert [r["status_code"] for r in result["results"]] == [200, 200, 200, 200]
    assert sorted(seen) == sorted(
        ["/a%20b", "/caf%C3%A9", "/already%20encoded?x=1&y=2", "/health"]
    )


def test_run_healthcheck_reports_non_http_server_as_unreachable_and_continues():
    import socket

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)

    def serve_garbage():
        conn, _ = server.accept()
        conn.recv(4096)
        conn.sendall(b"not http at all\r\n\r\n")
        conn.close()

    thread = threading.Thread(target=serve_garbage, daemon=True)
    thread.start()
    try:
        result = run_healthcheck(
            [{"method": "GET", "path": "/x"}], f"http://127.0.0.1:{server.getsockname()[1]}"
        )
    finally:
        server.close()
        thread.join()

    entry = result["results"][0]
    assert entry["reachable"] is False
    assert entry["healthy"] is False


@pytest.mark.parametrize("path, expected", [
    (r"/users/:id([1(])/posts", "/users/1/posts"),  # a bracket inside a character class is literal
    (r"/users/:id([)]+)/posts", "/users/1/posts"),
    (r"/users/:id([^<]+)/posts/:post_id([^>]+)", "/users/1/posts/1"),
    (r"/users/:id(\d+)+", "/users/1"),
    (r"/users/:id(\d+)?/posts", "/users/1/posts"),
    ("/users/:id?/posts", "/users/1/posts"),
    ("/files/:path*", "/files/1"),
])
def test_substitute_path_params_reads_the_whole_express_parameter(path, expected):
    assert _substitute_path_params(path) == (expected, True)
