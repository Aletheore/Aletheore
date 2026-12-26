import json

from aletheore.api_protocols import extract_pact_interactions, is_pact_file
from aletheore.service_catalog import extract_service_catalog

PACT = json.dumps({"consumer": {"name": "web"}, "provider": {"name": "api"},
                   "interactions": [{"description": "list users", "request": {"method": "get", "path": "/users"}}]})


def test_pact_files_are_found_outside_a_folder_named_pacts():
    for path in ("pacts/web-api.json", "pact/web-api.json", "build/pacts/web-api.json", "src/web-api.pact.json",
                 "contracts/pact-web-api.json", "regression/v3/filter-by-PACT_DESCRIPTION.json"):
        assert is_pact_file(path), path
    for path in ("package.json", "contracts/openapi.json", "pacts/readme.md", "src/data.json"):
        assert not is_pact_file(path), path
    assert [(o["method"], o["path"], o["service"]) for o in extract_pact_interactions(PACT, "src/web-api.pact.json")] == [
        ("GET", "/users", "api")]


def test_a_catalog_with_many_files_is_read_whole(tmp_path):
    for i in range(150):
        folder = tmp_path / f"svc{i}"
        folder.mkdir()
        (folder / "catalog-info.yaml").write_text(
            f"apiVersion: backstage.io/v1alpha1\nkind: Component\nmetadata:\n  name: svc{i}\nspec:\n  type: service\n  lifecycle: production\n  owner: team-a\n")
    result = extract_service_catalog(tmp_path)
    assert len(result["entities"]) == 150
    assert result["coverage"]["truncated"] is False


def test_large_catalog_file_is_scanned_after_old_byte_limit(tmp_path):
    (tmp_path / "catalog-info.yaml").write_text(
        "#" + ("x" * 1_000_001) + "\napiVersion: backstage.io/v1alpha1\nkind: Component\n"
        "metadata:\n  name: late-service\nspec:\n  type: service\n",
        encoding="utf-8",
    )
    result = extract_service_catalog(tmp_path)
    assert [entity["name"] for entity in result["entities"]] == ["late-service"]
    assert result["coverage"]["truncated"] is False

def test_graphql_directive_arguments_are_not_root_fields():
    from aletheore.api_protocols import extract_graphql_operations
    schema = '''type Query {
  old(id: ID!): String @deprecated(reason: "gone")
  user(id: ID!): User @tag(name: "internal")
  plain: Int
}
'''
    paths = sorted(o["path"] for o in extract_graphql_operations(schema, "schema.graphql"))
    assert paths == ["/Query/old", "/Query/plain", "/Query/user"]
