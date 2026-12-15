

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
