import json

from aletheore.contract_routes import extract_openapi_routes


def test_extract_openapi_routes_falls_back_to_root_when_servers_are_non_http_or_missing_url():
    spec_wss = json.dumps(
        {
            "openapi": "3.0.3",
            "servers": [{"url": "wss://stream.example.com/v1"}],
            "paths": {"/users": {"get": {"operationId": "listUsers"}}},
        }
    )
    spec_missing_url = json.dumps(
        {
            "openapi": "3.0.3",
            "servers": [{"description": "default"}],
            "paths": {"/health": {"get": {"operationId": "healthCheck"}}},
        }
    )

    assert [r["path"] for r in extract_openapi_routes(spec_wss, "openapi.json")] == ["/users"]
    assert [r["path"] for r in extract_openapi_routes(spec_missing_url, "openapi.json")] == ["/health"]
