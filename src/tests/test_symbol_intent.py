

def test_adr_symlink_to_a_file_outside_the_repository_is_not_read(tmp_path):
    import os
    from aletheore.symbol_intent import _adr_documents

    if os.name == "nt":
        return
    outside = tmp_path / "secret.md"
    outside.write_text("# private notes\n")
    repo = tmp_path / "repo"
    (repo / "docs" / "adr").mkdir(parents=True)
    (repo / "docs" / "adr" / "0001.md").symlink_to(outside)
    documents, coverage = _adr_documents(repo)
    assert documents == [] and coverage["skipped"][0]["reason"] == "not a regular file"


def test_openapi_entry_count_is_capped():
    from aletheore import contract_routes

    paths = "".join(f"  /p{i}:\n    get: {{operationId: o{i}}}\n    post: {{operationId: q{i}}}\n" for i in range(15000))
    out = contract_routes.extract_openapi_routes("openapi: 3.0.0\npaths:\n" + paths, "a.yaml")
    assert len(out) <= contract_routes._MAX_ENTRIES + 2
