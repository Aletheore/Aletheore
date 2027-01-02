import pytest

from aletheore.endpoints import map_api_endpoints


def _routes(tmp_path, files):
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    return {e["path"]: e for e in map_api_endpoints(tmp_path)["endpoints"]}


def test_hex_status_code_does_not_abort_the_scan(tmp_path):
    got = _routes(tmp_path, {"a.py": 'from fastapi import FastAPI\napp = FastAPI()\n@app.get("/x", status_code=0xC9)\ndef x():\n    return 1\n'})
    assert got["/x"]["status_codes"] == [201]


def test_exponent_http_code_does_not_abort_the_scan(tmp_path):
    got = _routes(tmp_path, {"a.controller.ts": "import { Controller, Get, HttpCode } from '@nestjs/common';\n@Controller('a')\nexport class A {\n  @Get('x')\n  @HttpCode(2e2)\n  x() { return 1; }\n}\n"})
    assert got["/a/x"]["status_codes"] == [200]


def test_an_api_contract_under_specs_is_not_test_code(tmp_path):
    got = _routes(tmp_path, {"specs/openapi.yaml": "openapi: 3.0.0\ninfo: {title: t, version: '1'}\npaths:\n  /users:\n    get:\n      operationId: listUsers\n      responses: {'200': {description: ok}}\n"})
    assert not got["/users"].get("is_test")


def test_method_security_annotation_overrides_the_class_one(tmp_path):
    got = _routes(tmp_path, {"A.java": 'import org.springframework.web.bind.annotation.*;\n@RestController\n@PreAuthorize("permitAll()")\nclass A {\n  @GetMapping("/admin")\n  @PreAuthorize("hasRole(\'ADMIN\')")\n  String admin() { return "x"; }\n}\n'})
    assert got["/admin"]["auth"]["required"] is True


def test_a_neighbouring_registration_does_not_lend_its_auth(tmp_path):
    got = _routes(tmp_path, {"Program.cs": 'var app = WebApplication.Create();\napp.MapGet("/public", () => "ok");\napp.MapGet("/private", () => "ok").RequireAuthorization();\n'})
    assert not got["/public"].get("auth")
    assert got["/private"]["auth"]["evidence"] == ["RequireAuthorization"]


def test_express_handler_is_the_last_argument(tmp_path):
    got = _routes(tmp_path, {"a.js": "const express = require('express');\nconst app = express();\nfunction requireLogin(req, res, next) { next(); }\nfunction list(req, res) { res.status(201).send(); }\napp.get('/a', requireLogin, list);\n"})
    assert got["/a"]["handler"] == "list"
    assert got["/a"]["middleware"] == ["requireLogin"]


def test_middleware_on_one_mount_is_not_reported_for_the_other(tmp_path):
    got = _routes(tmp_path, {"a.js": "const express = require('express');\nconst app = express();\nconst router = express.Router();\nrouter.get('/me', (req, res) => res.send('ok'));\napp.use('/admin', requireLogin, router);\napp.use('/public', router);\n"})
    assert not got["/public/me"].get("middleware") and not got["/public/me"].get("auth")


def test_a_path_query_still_finds_a_call_that_has_a_query_string():
    from aletheore.query import find_http_clients

    call = {"file": "a.js", "line": 1, "column": 0, "method": "GET", "path": "/removed?active={value}"}
    evidence = {"repository": {"http_clients": {"checked": True, "calls": [call], "matches": []}}}
    assert find_http_clients(evidence, "/removed")["unmatched_calls"] == [call]


@pytest.mark.parametrize("path", [
    "app/routers/tests.py", "src/TestResultController.java", "src/lab-tests/lab-tests.controller.ts",
    "routes/speed-test.js", "src/ABTest.java", "app/api/test/route.ts",
])
def test_production_routes_with_test_like_names_are_kept(path):
    from aletheore.endpoints import _looks_like_test_path

    assert not _looks_like_test_path(path)


def test_allow_anonymous_wins_over_the_controller_authorize(tmp_path):
    got = _routes(tmp_path, {"A.cs": '[ApiController]\n[Route("a")]\n[Authorize]\npublic class AController : ControllerBase {\n  [HttpGet("open")]\n  [AllowAnonymous]\n  public string Open() => "x";\n}\n'})
    assert got["/a/open"]["auth"]["required"] is False


def test_auth_after_a_block_bodied_closure_is_read(tmp_path):
    got = _routes(tmp_path, {"Program.cs": 'var app = WebApplication.Create();\napp.MapPost("/items", (Item item) => {\n    return Results.Created();\n}).RequireAuthorization();\napp.MapGet("/public", () => "ok");\n'})
    assert got["/items"]["auth"]["evidence"] == ["RequireAuthorization"]
    assert not got["/public"].get("auth")


def test_a_trailing_comment_is_not_the_express_handler(tmp_path):
    got = _routes(tmp_path, {"a.js": "const express = require('express');\nconst app = express();\nfunction list(req, res) { res.status(201).send(); }\napp.get('/a', list /* handler */);\n"})
    assert got["/a"]["handler"] == "list"


def test_a_query_free_target_keeps_the_match():
    from aletheore.query import find_http_clients

    call = {"file": "a.js", "line": 1, "column": 0, "method": "GET", "path": "/items/42?token={value}"}
    match = {"call_file": "a.js", "call_line": 1, "call_column": 0, "method": "GET", "literal_path": call["path"],
             "endpoint_file": "r.py", "endpoint_path": "/items/{id}", "endpoint_index": 0}
    evidence = {"repository": {"http_clients": {"checked": True, "calls": [call], "matches": [match]}}}
    assert find_http_clients(evidence, "/items/42")["matches"] == [match]


@pytest.mark.parametrize("name, text", [
    ("tapir", "import sttp.tapir._\nval a = endpoint" + "\n .x" * 40 + "\n"),
    ("finatra", "import com.twitter.finatra\n  " + "filter(a" + "a" * 20000 + " "),
    ("finatra", "import com.twitter.finatra\n  " + "filter(new a)." * 24 + "x"),
])
def test_route_patterns_stay_linear_on_unfinished_chains(name, text):
    import time

    from aletheore import extra_routes

    started = time.monotonic()
    getattr(extra_routes, name)(text, "A.scala")
    assert time.monotonic() - started < 2
