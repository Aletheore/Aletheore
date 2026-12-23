import json

import pytest

from aletheore.endpoint_clients import find_removed_route_clients
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION


_CLIENTS = [
    ("python", ".py", 'import requests\nrequests.get("/v1/items/42")\n'),
    ("javascript", ".js", 'fetch("/v1/items/42");\n'),
    ("typescript", ".ts", 'fetch("/v1/items/42");\n'),
    ("go", ".go", 'package p\nimport "net/http"\nfunc f(){ http.Get("/v1/items/42") }\n'),
    ("rust", ".rs", 'fn f(){ client.get("/v1/items/42"); }\n'),
    ("java", ".java", 'class Client { void f(){ rest.getForObject("/v1/items/42", String.class); } }\n'),
    ("kotlin", ".kt", 'fun f(){ client.get("/v1/items/42") }\n'),
    ("ruby", ".rb", 'RestClient.get("/v1/items/42")\n'),
    ("php", ".php", '<?php Http::get("/v1/items/42");\n'),
    ("c", ".c", 'void f(){ curl_easy_setopt(curl, CURLOPT_URL, "/v1/items/42"); }\n'),
    ("cpp", ".cpp", 'auto r = cpr::Get(cpr::Url{"/v1/items/42"});\n'),
    ("csharp", ".cs", 'class Client { void F(){ client.GetAsync("/v1/items/42"); } }\n'),
    ("swift", ".swift", 'let url = URL(string: "/v1/items/42")\n'),
]


def _write_services(tmp_path, extension, client_source):
    server = tmp_path / "services" / "catalog-api"
    client = tmp_path / "services" / "checkout"
    server.mkdir(parents=True)
    client.mkdir(parents=True)
    (server / "pyproject.toml").write_text("[project]\nname='catalog-api'\n", encoding="utf-8")
    (client / "package.json").write_text(json.dumps({"name": "checkout"}), encoding="utf-8")
    (server / "routes.py").write_text("# removed route was GET /v1/items/{item_id}\n", encoding="utf-8")
    (client / f"client{extension}").write_text(client_source, encoding="utf-8")
    return server, client


@pytest.mark.parametrize(("language", "extension", "client_source"), _CLIENTS)
def test_cross_service_literal_client_is_found_for_every_supported_language(tmp_path, language, extension, client_source):
    supported = {name for name, _grammar in LANGUAGE_BY_EXTENSION.values()}
    assert language in supported
    _write_services(tmp_path, extension, client_source)
    result = find_removed_route_clients(
        tmp_path,
        [{"method": "GET", "path": "/v1/items/{item_id}", "file": "services/catalog-api/routes.py"}],
    )
    assert result["checked"] is True
    assert len(result["findings"]) == 1
    finding = result["findings"][0]
    assert finding["client_service"] == "services/checkout"
    assert finding["server_service"] == "services/catalog-api"
    assert finding["endpoint_path"] == "/v1/items/{item_id}"
    assert finding["client_path"] == "/v1/items/42"


def test_route_impact_records_same_service_callers_without_marking_cross_service(tmp_path):
    service = tmp_path / "service"
    service.mkdir()
    (service / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (service / "routes.py").write_text("def route(): pass\n", encoding="utf-8")
    (service / "client.py").write_text('requests.get("/users")\n', encoding="utf-8")
    result = find_removed_route_clients(
        tmp_path,
        [{"method": "GET", "path": "/users", "file": "service/routes.py"}],
    )
    assert len(result["findings"]) == 1
    assert result["findings"][0]["cross_service"] is False


def test_route_impact_does_not_treat_tests_as_live_clients(tmp_path):
    server = tmp_path / "services" / "server"
    tests = tmp_path / "services" / "client" / "tests"
    server.mkdir(parents=True)
    tests.mkdir(parents=True)
    (server / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (server / "routes.py").write_text("def route(): pass\n", encoding="utf-8")
    (tmp_path / "services" / "client" / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (tests / "test_api.py").write_text('requests.get("/users")\n', encoding="utf-8")
    result = find_removed_route_clients(
        tmp_path,
        [{"method": "GET", "path": "/users", "file": "services/server/routes.py"}],
    )
    assert result["findings"] == []


def test_cross_service_match_rejects_wrong_method_and_dynamic_paths(tmp_path):
    _write_services(tmp_path, ".py", 'requests.post("/v1/items/42")\nrequests.get(f"/v1/items/{item_id}")\n')
    result = find_removed_route_clients(
        tmp_path,
        [{"method": "GET", "path": "/v1/items/{item_id}", "file": "services/catalog-api/routes.py"}],
    )
    assert result["findings"] == []


def test_client_with_configurable_method_matches_route_as_advisory_any(tmp_path):
    _write_services(tmp_path, ".ts", 'fetch("/v1/items/42", { method: "POST" });\n')
    result = find_removed_route_clients(
        tmp_path,
        [{"method": "POST", "path": "/v1/items/{item_id}", "file": "services/catalog-api/routes.py"}],
    )
    assert len(result["findings"]) == 1
    assert result["findings"][0]["client_method"] == "ANY"


def test_cross_service_finding_keeps_exact_source_location(tmp_path):
    _write_services(tmp_path, ".py", 'requests.get("/other")\nrequests.get("/v1/items/42")\n')
    result = find_removed_route_clients(
        tmp_path,
        [{"method": "GET", "path": "/v1/items/{item_id}", "file": "services/catalog-api/routes.py"}],
    )
    assert result["findings"][0]["line"] == 2


def test_dotnet_post_as_json_async_preserves_method_and_route_match(tmp_path):
    _write_services(
        tmp_path, ".cs",
        'class Client { void F(){ client.PostAsJsonAsync("/v1/items/42", new { name = "x" }); } }\n',
    )
    result = find_removed_route_clients(
        tmp_path,
        [{"method": "POST", "path": "/v1/items/{item_id}", "file": "services/catalog-api/routes.py"}],
    )

    assert len(result["findings"]) == 1
    assert result["findings"][0]["client_method"] == "POST"


def test_client_source_past_old_byte_cap_is_scanned_to_end(tmp_path):
    _write_services(tmp_path, ".py", "#" + ("x" * 600_000) + '\nrequests.get("/v1/items/42")\n')
    result = find_removed_route_clients(
        tmp_path,
        [{"method": "GET", "path": "/v1/items/{item_id}", "file": "services/catalog-api/routes.py"}],
    )
    assert len(result["findings"]) == 1
    assert result["findings"][0]["line"] == 2
