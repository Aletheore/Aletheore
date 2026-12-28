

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


def test_recent_activity_names_files_as_the_scan_does(tmp_path):
    import subprocess

    from aletheore.symbol_intent import _recent_activity

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "café.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "other.py").write_text("x = 1\n")
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.email=a@example.com", "-c", "user.name=A", "commit", "-q", "-m", "one"]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    assert _recent_activity(tmp_path) == {"pkg/café.py": 1, "other.py": 1}
    assert _recent_activity(tmp_path / "pkg") == {"café.py": 1}  # relative to the folder being scanned


def test_symbols_rejects_bool_lines_and_parse_blame_guards_committer_time():
    from aletheore.symbol_intent import _parse_blame, _symbols

    modules = [{"path": "a.py", "symbols": {"functions": [
        {"name": "bad", "start_line": True, "end_line": 2},
        {"name": "good", "start_line": 3, "end_line": 5},
    ]}}]
    assert [s["symbol"] for s in _symbols(modules)] == ["good"]

    blame = f"{'a' * 40} 1 1 1\ncommitter-time not-a-number\nsummary test\n\tline\n"
    parsed = _parse_blame(blame)
    assert parsed[1]["committer_time"] == 0
