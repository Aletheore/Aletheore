from aletheore.openapi_drift import compare_contract_routes


def test_compare_contract_routes_does_not_stringify_none_method_or_path():
    result = compare_contract_routes(
        [
            {"framework": "openapi", "file": "openapi.yaml", "method": None, "path": None},
            {"framework": "flask", "file": "app.py", "method": "GET", "path": "/items"},
        ]
    )
    assert result["contract_without_code"][0]["method"] == ""
    assert result["contract_without_code"][0]["path"] is None
