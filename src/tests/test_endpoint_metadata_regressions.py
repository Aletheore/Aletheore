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
