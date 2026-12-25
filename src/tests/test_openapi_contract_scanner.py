import json
import os
import random
from pathlib import Path

import pytest

from aletheore.static_analysis.openapi_contract_scanner import check_openapi_contracts


def test_openapi_loader_survives_deterministic_malformed_input_mutations():
    """Exercise parser boundaries with a small reproducible mutation corpus."""
    from aletheore.static_analysis.openapi_contract_scanner import _load_spec

    valid = [
        ("openapi.json", '{"openapi":"3.0.0","paths":{"/x":{"get":{"responses":{}}}}}'),
        ("openapi.yaml", "openapi: 3.0.0\npaths:\n  /x:\n    get:\n      responses: {}\n"),
    ]
    mutations: list[tuple[str, str]] = []
    rng = random.Random(1942)
    for name, seed in valid:
        # Truncation boundaries catch incomplete UTF-8-independent JSON/YAML
        # tokens. Deterministic edits add delimiter, scalar, and alias noise.
        mutations.extend((name, seed[:offset]) for offset in range(0, len(seed), max(1, len(seed) // 40)))
        for _ in range(80):
            offset = rng.randrange(len(seed) + 1)
            replacement = rng.choice(("[", "]", "{", "}", "*x", "&x", "\u0000", "\ud800", "\n:"))
            mutations.append((name, seed[:offset] + replacement + seed[offset:]))
        mutations.extend((name, seed + ("[" * depth) + ("0" if name.endswith("json") else "x") + ("]" * depth)) for depth in (8, 32, 80, 120))

    for name, text in mutations:
        payload, reason = _load_spec(Path(name), text)
        assert (payload is None and isinstance(reason, str)) or (
            isinstance(payload, dict) and reason is None
        ), f"loader returned an inconsistent result for {name} mutation"


def test_openapi_loader_rejects_deep_json_and_yaml_with_clear_reasons():
    from aletheore.static_analysis.openapi_contract_scanner import _load_spec

    json_payload, json_reason = _load_spec(
        Path("openapi.json"), '{"openapi":"3.0.0","paths":' + "[" * 10_000 + "0" + "]" * 10_000
    )
    assert json_payload is None
    assert json_reason == "invalid JSON"

    # This stays syntactically valid but exceeds the explicit depth budget.
    yaml_payload, yaml_reason = _load_spec(
        Path("openapi.yaml"),
        "openapi: 3.0.0\npaths:\n  /x:\n    get:\n"
        + "".join(" " * (6 + depth * 2) + "x:\n" for depth in range(82))
        + " " * 172 + "value: 1\n",
    )
    assert yaml_payload is None
    assert yaml_reason is not None and "depth" in yaml_reason


def _endpoint(path, method="GET", file="app/routes.py", line=2):
    return {"path": path, "method": method, "file": file, "line": line}


def test_matches_path_parameters_and_reports_missing_and_undocumented_operations(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "openapi.yaml").write_text(
        "openapi: 3.0.0\npaths:\n  /users/{user_id}:\n    get:\n      responses: {}\n"
        "  /orphan:\n    get:\n      responses: {}\n"
    )
    (tmp_path / "app" / "pyproject.toml").write_text("[project]\nname='app'\n")
    endpoints = [
        _endpoint("/users/<id>", "GET"),
        _endpoint("/health", "GET"),
    ]

    findings = check_openapi_contracts(tmp_path, endpoints)["findings"]

    assert [finding["rule_id"] for finding in findings] == [
        "openapi-path-parameter-name-drift",
        "openapi-route-unimplemented",
        "openapi-route-undocumented",
    ]
    assert findings[0]["path"] == "app/routes.py"
    assert findings[0]["hint"] is True
    assert findings[1]["path"] == "app/openapi.yaml"
    assert findings[2]["path"] == "app/routes.py"


def test_matching_path_parameter_names_do_not_create_shape_hints(tmp_path):
    (tmp_path / "openapi.json").write_text(
        '{"openapi":"3.0.0","paths":{"/users/{user_id}":{"get":{"responses":{}}}}}'
    )
    assert check_openapi_contracts(
        tmp_path, [_endpoint("/users/{user_id}", "GET", "routes.py")]
    )["findings"] == []


def test_keeps_service_specs_and_implementations_separate(tmp_path):
    (tmp_path / "service_a").mkdir()
    (tmp_path / "service_b").mkdir()
    (tmp_path / "service_a" / "package.json").write_text("{}")
    (tmp_path / "service_b" / "package.json").write_text("{}")
    (tmp_path / "service_a" / "openapi.json").write_text(
        '{"openapi":"3.0.0","paths":{"/users":{"get":{"responses":{}}}}}'
    )
    (tmp_path / "service_b" / "routes.py").write_text("def health(): pass\n")

    findings = check_openapi_contracts(
        tmp_path, [_endpoint("/users", "GET", "service_b/routes.py")]
    )["findings"]

    assert len(findings) == 1
    assert findings[0]["rule_id"] == "openapi-route-unimplemented"
    assert findings[0]["path"] == "service_a/openapi.json"


def test_any_method_route_satisfies_declared_operation(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "package.json").write_text("{}")
    (tmp_path / "app" / "openapi.json").write_text(
        '{"openapi":"3.0.0","paths":{"/hooks":{"post":{"responses":{}}}}}'
    )
    assert check_openapi_contracts(tmp_path, [_endpoint("/hooks", "ANY", "app/routes.py")])["findings"] == []


def test_reports_malformed_spec_as_skipped_without_failing(tmp_path):
    (tmp_path / "openapi.yaml").write_text("openapi: [\n")
    result = check_openapi_contracts(tmp_path, [])
    assert result["findings"] == []
    assert result["tools_skipped"]
    assert "invalid YAML" in result["tools_skipped"][0]


def test_rejects_symlinked_spec(tmp_path):
    outside = tmp_path.parent / "openapi.json"
    outside.write_text('{"openapi":"3.0.0","paths":{"/x":{"get":{}}}}')
    (tmp_path / "openapi.json").symlink_to(outside)
    assert check_openapi_contracts(tmp_path, [_endpoint("/x")])["findings"] == []


def test_reports_directory_inventory_cap(tmp_path, monkeypatch):
    from aletheore.static_analysis import openapi_contract_scanner

    (tmp_path / "one").mkdir()
    (tmp_path / "one" / "two").mkdir()
    monkeypatch.setattr(openapi_contract_scanner, "_MAX_DIRECTORIES", 1)

    result = check_openapi_contracts(tmp_path, [])

    assert any("directory cap" in reason for reason in result["tools_skipped"])


def test_inventory_reports_os_walk_errors_instead_of_silently_dropping_directories(tmp_path, monkeypatch):
    from aletheore.static_analysis import openapi_contract_scanner

    spec = tmp_path / "openapi.json"
    spec.write_text('{"openapi":"3.0.0","paths":{}}')

    def walk_with_error(root, *, followlinks, onerror):
        assert followlinks is False
        onerror(PermissionError(13, "permission denied", str(Path(root) / "blocked")))
        yield str(root), [], ["openapi.json"]

    monkeypatch.setattr(openapi_contract_scanner.os, "walk", walk_with_error)

    files, skipped = openapi_contract_scanner._inventory(tmp_path)

    assert files == [spec]
    assert any("blocked: directory traversal failed (PermissionError)" in reason for reason in skipped)


def test_inventory_reports_python_recursion_limit_instead_of_crashing(tmp_path, monkeypatch):
    from aletheore.static_analysis import openapi_contract_scanner

    spec = tmp_path / "openapi.json"
    spec.write_text('{"openapi":"3.0.0","paths":{}}')

    def walk_then_recurse(root, *, followlinks, onerror):
        assert followlinks is False
        yield str(root), [], ["openapi.json"]
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(openapi_contract_scanner.os, "walk", walk_then_recurse)

    files, skipped = openapi_contract_scanner._inventory(tmp_path)

    assert files == [spec]
    assert any("directory traversal failed (RecursionError)" in reason for reason in skipped)


@pytest.mark.skipif(os.name != "posix", reason="deep directory setup uses dirfd syscalls")
def test_inventory_reports_and_skips_paths_exceeding_os_path_limits(tmp_path):
    (tmp_path / "openapi.json").write_text('{"openapi":"3.0.0","paths":{}}')
    # Deep enough to pass the platform's path limit (1024 on macOS, 4096 on Linux): 500 levels of "d/"
    # only exceeded the macOS limit, so on Linux nothing failed to inspect and the test could not pass.
    try:
        path_max = os.pathconf(tmp_path, "PC_PATH_MAX")
    except (AttributeError, OSError, ValueError):
        path_max = 4096
    depth = path_max // 2 + 16
    directory_fd = os.open(tmp_path, os.O_RDONLY)
    try:
        for _ in range(depth):
            os.mkdir("d", dir_fd=directory_fd)
            child_fd = os.open("d", os.O_RDONLY, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = child_fd
    finally:
        os.close(directory_fd)

    from aletheore.static_analysis.openapi_contract_scanner import _inventory

    files, skipped = _inventory(tmp_path)

    assert [path.name for path in files] == ["openapi.json"]
    # Python 3.13 reports the over-long path when checking it for a symlink; 3.14 only when walking into it.
    assert any("could not inspect directory" in reason or "directory traversal failed" in reason for reason in skipped)


def test_matches_route_evidence_from_every_supported_source_language(tmp_path):
    from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION

    languages = sorted({language for language, _grammar in LANGUAGE_BY_EXTENSION.values()})
    extension_by_language = {
        language: extension
        for extension, (language, _grammar) in LANGUAGE_BY_EXTENSION.items()
    }
    (tmp_path / "openapi.json").write_text(
        '{"openapi":"3.0.0","paths":{' + ",".join(
            f'"/{language}/{{item_id}}":{{"get":{{"responses":{{}}}}}}' for language in languages
        ) + "}}"
    )
    endpoints = [
        _endpoint(f"/{language}/{{item_id}}", "GET", f"route.{extension_by_language[language]}")
        for language in languages
    ]

    assert check_openapi_contracts(tmp_path, endpoints)["findings"] == []


_CLIENT_PAYLOADS = [
    ("python", ".py", 'requests.post("/create", json={"other": "x"})\n'),
    ("javascript", ".js", 'axios.post("/create", {other: "x"});\n'),
    ("typescript", ".ts", 'client.post("/create", {other: "x"});\n'),
    ("go", ".go", 'package p\nimport "net/http"\nfunc f(){ http.NewRequest("POST", "/create", json.Marshal(map[string]string{"other": "x"})) }\n'),
    ("rust", ".rs", 'fn f(){ client.post("/create").json(&serde_json::json!({"other": "x"})); }\n'),
    ("java", ".java", 'class Client { void f(){ rest.postForObject("/create", Map.of("other", "x"), Object.class); } }\n'),
    ("kotlin", ".kt", 'fun f(){ client.post("/create", mapOf("other" to "x")) }\n'),
    ("ruby", ".rb", 'RestClient.post("/create", {other: "x"})\n'),
    ("php", ".php", '<?php Http::post("/create", ["other" => "x"]);\n'),
    ("c", ".c", 'void f(){ curl_easy_setopt(c, CURLOPT_URL, "/create"); curl_easy_setopt(c, CURLOPT_POST, 1); curl_easy_setopt(c, CURLOPT_POSTFIELDS, "{\\"other\\":\\"x\\"}"); }\n'),
    ("cpp", ".cpp", 'auto r = cpr::Post(cpr::Url{"/create"}, cpr::Payload{{"other", "x"}});\n'),
    ("csharp", ".cs", 'class Client { void F(){ client.PostAsJsonAsync("/create", new { other = "x" }); } }\n'),
    ("swift", ".swift", 'let url = URL(string: "/create"); request.httpMethod = "POST"; request.httpBody = try JSONEncoder().encode(["other": "x"]);\n'),
]


def test_openapi_required_and_closed_request_shapes_cover_every_supported_language(tmp_path):
    from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION

    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    (tmp_path / "openapi.json").write_text(
        '{"openapi":"3.0.0","paths":{"/create":{"post":{"requestBody":'
        '{"content":{"application/json":{"schema":{"type":"object",'
        '"properties":{"name":{"type":"string"}},'
        '"required":["name"],"additionalProperties":false}}}},"responses":{}}}}}'
    )
    (tmp_path / "routes.py").write_text("def create(): pass\n")
    endpoints = [{"method": "POST", "path": "/create", "file": "routes.py", "line": 1}]

    for language, extension, source in _CLIENT_PAYLOADS:
        assert language in supported
        (tmp_path / f"client{extension}").write_text(source)

    result = check_openapi_contracts(tmp_path, endpoints)
    findings = [finding for finding in result["findings"] if finding["rule_id"].startswith("api-client-")]

    assert len(findings) == 2 * len(_CLIENT_PAYLOADS), sorted({finding["path"] for finding in findings})
    assert {finding["rule_id"] for finding in findings} == {
        "api-client-required-request-field-omitted",
        "api-client-undocumented-request-field",
    }
    assert {finding["path"] for finding in findings} == {
        f"client{extension}" for _language, extension, _source in _CLIENT_PAYLOADS
    }


def test_does_not_guess_request_shape_without_closed_or_required_contract(tmp_path):
    (tmp_path / "openapi.json").write_text(
        '{"openapi":"3.0.0","paths":{"/create":{"post":{"requestBody":'
        '{"content":{"application/json":{"schema":{"type":"object",'
        '"properties":{"name":{"type":"string"}}}}}},"responses":{}}}}}'
    )
    (tmp_path / "routes.py").write_text("def create(): pass\n")
    (tmp_path / "client.py").write_text('requests.post("/create", json={"other": "x"})\n')

    result = check_openapi_contracts(
        tmp_path, [{"method": "POST", "path": "/create", "file": "routes.py", "line": 1}]
    )

    assert not [finding for finding in result["findings"] if finding["rule_id"].startswith("api-client-")]


@pytest.mark.parametrize("swagger", [False, True])
def test_reads_required_request_fields_from_openapi_local_schema_refs(tmp_path, swagger):
    if swagger:
        document = json.dumps({
            "swagger": "2.0",
            "paths": {"/create": {"post": {
                "parameters": [{"in": "body", "name": "body", "schema": {"$ref": "#/definitions/Create"}}],
                "responses": {},
            }}},
            "definitions": {"Create": {
                "type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"],
            }},
        })
    else:
        document = json.dumps({
            "openapi": "3.0.0",
            "paths": {"/create": {"post": {
                "requestBody": {"$ref": "#/components/requestBodies/CreateBody"}, "responses": {},
            }}},
            "components": {
                "requestBodies": {"CreateBody": {"content": {"application/json": {
                    "schema": {"$ref": "#/components/schemas/Create"},
                }}}},
                "schemas": {"Create": {
                    "type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"],
                }},
            },
        })
    (tmp_path / "openapi.json").write_text(document)
    (tmp_path / "routes.py").write_text("def create(): pass\n")
    (tmp_path / "client.py").write_text('requests.post("/create", json={"other": "x"})\n')

    findings = check_openapi_contracts(
        tmp_path, [{"method": "POST", "path": "/create", "file": "routes.py", "line": 1}]
    )["findings"]

    assert [finding["rule_id"] for finding in findings if finding["rule_id"].startswith("api-client-")] == [
        "api-client-required-request-field-omitted"
    ]


def test_dynamic_request_body_is_not_treated_as_a_literal_shape(tmp_path):
    (tmp_path / "openapi.json").write_text(
        '{"openapi":"3.0.0","paths":{"/create":{"post":{"requestBody":'
        '{"content":{"application/json":{"schema":{"type":"object",'
        '"properties":{"name":{"type":"string"}},"required":["name"]}}}},'
        '"responses":{}}}}}'
    )
    (tmp_path / "routes.py").write_text("def create(): pass\n")
    (tmp_path / "client.py").write_text('requests.post("/create", json=payload)\n')

    result = check_openapi_contracts(
        tmp_path, [{"method": "POST", "path": "/create", "file": "routes.py", "line": 1}]
    )

    assert not [finding for finding in result["findings"] if finding["rule_id"].startswith("api-client-")]
    assert any("literal body shape not found" in reason for reason in result["tools_skipped"])


_CLIENT_RESPONSE_READS = [
    ("python", ".py", 'response = requests.get("/read")\nvalue = response.json()["ghost"]\n'),
    ("javascript", ".js", 'const response = await axios.get("/read"); console.log(response.data.ghost);\n'),
    ("typescript", ".ts", 'const response = await client.get("/read"); console.log(response.data.ghost);\n'),
    ("go", ".go", 'package p\nimport "net/http"\nfunc f(){ response, err := http.Get("/read"); _ = err; _ = response.Ghost }\n'),
    ("rust", ".rs", 'fn f(){ let response = client.get("/read"); println!("{}", response.ghost); }\n'),
    ("java", ".java", 'class Client { void f(){ var response = rest.getForObject("/read", Foo.class); response.getGhost(); } }\n'),
    ("kotlin", ".kt", 'fun f(){ val response = client.get("/read"); println(response.ghost) }\n'),
    ("ruby", ".rb", 'response = RestClient.get("/read"); response["ghost"]\n'),
    ("php", ".php", '<?php $response = Http::get("/read"); echo $response["ghost"];\n'),
    ("c", ".c", 'void f(){ curl_easy_setopt(c, CURLOPT_URL, "/read"); cJSON_GetObjectItem(response, "ghost"); }\n'),
    ("cpp", ".cpp", 'auto response = cpr::Get(cpr::Url{"/read"}); auto value = response["ghost"];\n'),
    ("csharp", ".cs", 'class Client { async Task F(){ var response = await client.GetFromJsonAsync<Foo>("/read"); Console.Write(response.Ghost); } }\n'),
    ("swift", ".swift", 'let response = try await URLSession.shared.data(from: URL(string: "/read")!); print(response.ghost)\n'),
]


def test_openapi_response_shape_hints_cover_every_supported_client_language(tmp_path):
    from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION

    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    document = {
        "openapi": "3.0.0",
        "paths": {"/read": {"get": {"responses": {"200": {
            "description": "ok",
            "content": {"application/json": {"schema": {
                "type": "object", "properties": {"known": {"type": "string"}},
            }}},
        }}}}},
    }
    (tmp_path / "openapi.json").write_text(json.dumps(document))
    (tmp_path / "routes.py").write_text("def read(): pass\n")
    endpoints = [{"method": "GET", "path": "/read", "file": "routes.py", "line": 1}]

    for language, extension, source in _CLIENT_RESPONSE_READS:
        assert language in supported
        (tmp_path / f"response{extension}").write_text(source)

    result = check_openapi_contracts(tmp_path, endpoints)
    findings = [finding for finding in result["findings"] if finding["rule_id"] == "api-client-reads-undocumented-response-field"]

    assert len(findings) == len(_CLIENT_RESPONSE_READS), sorted({finding["path"] for finding in findings})
    assert {finding["path"] for finding in findings} == {
        f"response{extension}" for _language, extension, _source in _CLIENT_RESPONSE_READS
    }


def test_response_shape_scanner_ignores_transport_wrappers_and_reports_unknown_schema(tmp_path):
    (tmp_path / "openapi.json").write_text(json.dumps({
        "openapi": "3.0.0",
        "paths": {
            "/read": {"get": {"responses": {"200": {"content": {
                "application/json": {"schema": {
                    "type": "object", "properties": {"known": {"type": "string"}},
                }},
            }}}}},
            "/unknown": {"get": {"responses": {"200": {"description": "dynamic"}}}},
        },
    }))
    (tmp_path / "routes.py").write_text("def read(): pass\ndef unknown(): pass\n")
    (tmp_path / "client.js").write_text(
        'const response = await axios.get("/read"); console.log(response.data.known);\n'
    )

    result = check_openapi_contracts(tmp_path, [
        {"method": "GET", "path": "/read", "file": "routes.py", "line": 1},
        {"method": "GET", "path": "/unknown", "file": "routes.py", "line": 2},
    ])

    assert not [finding for finding in result["findings"] if finding["rule_id"] == "api-client-reads-undocumented-response-field"]
    assert any("success response schema is unresolved" in reason for reason in result["tools_skipped"])


_HANDLER_SHAPES = [
    ("python", 'def handle(request):\n request.json().get("accepted")\n return {"known": True}\n', "handle"),
    ("javascript", 'function handle(req) { const x = req.body.accepted; return {known: x}; }', "handle"),
    ("typescript", 'function handle(req) { const x = req.body.accepted; return {known: x}; }', "handle"),
    ("go", 'func handle(w, r) { body.Accepted; return map[string]any{"known": 1} }', "handle"),
    ("rust", 'fn handle(body: Body) { body.accepted; return Json({"known": 1}); }', "handle"),
    ("java", 'Response handle(Request request) { request.getAccepted(); return new Response(){known = 1}; }', "handle"),
    ("kotlin", 'fun handle(request: Request): Response = Response(known = 1).also { request.getAccepted() }', "handle"),
    ("ruby", 'def handle\n params[:accepted]\n return {known: 1}\nend\n', "handle"),
    ("php", '<?php\nfunction handle($request) { $request->input("accepted"); return ["known" => 1]; }', "handle"),
    ("c", 'void handle() { cJSON_GetObjectItem(body, "accepted"); cJSON_AddStringToObject(response, "known", "x"); }', "handle"),
    ("cpp", 'void handle() { body["accepted"]; response["known"] = 1; }', "handle"),
    ("csharp", 'IResult Handle(Request request) { request.Accepted; return Results.Json(new { known = 1 }); }', "Handle"),
    ("swift", 'func handle(request: Request) { request.accepted; return ["known": true] }', "handle"),
]


def test_named_handler_request_and_return_shape_extraction_covers_supported_languages():
    from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
    from aletheore.static_analysis.openapi_contract_scanner import (
        _handler_body,
        _handler_request_fields,
        _handler_return_fields,
    )

    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    assert {language for language, _source, _handler in _HANDLER_SHAPES} == supported
    for language, source, handler in _HANDLER_SHAPES:
        body = _handler_body(language, source, handler)
        assert body is not None, language
        assert "accepted" in _handler_request_fields(language, body), language
        assert "known" in _handler_return_fields(body), language


def test_openapi_request_and_response_shapes_compare_client_with_mapped_handler(tmp_path):
    from aletheore.static_analysis.openapi_contract_scanner import check_openapi_contracts

    (tmp_path / "openapi.json").write_text(json.dumps({
        "openapi": "3.0.0",
        "paths": {
            "/create": {"post": {
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object", "properties": {"accepted": {"type": "string"}},
                    "required": ["accepted"],
                }}}},
                "responses": {},
            }},
            "/read": {"get": {"responses": {"200": {"content": {
                "application/json": {"schema": {
                    "type": "object", "properties": {"ghost": {"type": "string"}},
                }},
            }}}}},
        },
    }))
    (tmp_path / "routes.py").write_text(
        'def create(request):\n    request.json().get("accepted")\n    return {"ok": True}\n\n'
        'def read(request):\n    return {"actual": True}\n'
    )
    (tmp_path / "client.py").write_text(
        'requests.post("/create", json={"other": "x"})\n'
        'response = requests.get("/read")\nresponse.json()["ghost"]\n'
    )
    endpoints = [
        {"method": "POST", "path": "/create", "file": "routes.py", "line": 1, "handler": "create"},
        {"method": "GET", "path": "/read", "file": "routes.py", "line": 5, "handler": "read"},
    ]

    findings = check_openapi_contracts(tmp_path, endpoints)["findings"]
    rules = {finding["rule_id"] for finding in findings}

    assert "api-client-field-not-read-by-handler" in rules
    assert "api-client-omits-handler-read-field" in rules
    assert "api-client-reads-field-not-returned-by-handler" in rules


def test_openapi_spec_is_scanned_past_one_megabyte(tmp_path):
    (tmp_path / "openapi.json").write_text(
        '{"openapi":"3.0.0","padding":"' + ("x" * 1_000_001)
        + '","paths":{"/health":{"get":{"responses":{}}}}}',
        encoding="utf-8",
    )
    result = check_openapi_contracts(tmp_path, [_endpoint("/health", "GET", "routes.py")])
    assert result["findings"] == []
    assert result["tools_skipped"] == []


def test_handler_body_extraction_reads_past_old_byte_limit():
    from aletheore.static_analysis.openapi_contract_scanner import _handler_body

    text = "#" + ("x" * 600_000) + '\ndef create(request):\n    return {"accepted": request.json()["accepted"]}\n'
    body = _handler_body("python", text, "create")
    assert body is not None and 'request.json()["accepted"]' in body
