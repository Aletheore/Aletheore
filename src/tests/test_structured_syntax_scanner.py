from pathlib import Path

from aletheore.static_analysis.structured_syntax_scanner import check_structured_syntax


def test_structured_syntax_is_a_default_static_analysis_scanner():
    from aletheore.static_analysis import _OPTIONAL_SCANNERS, _SCANNERS

    default_names = [name for name, _scanner in _SCANNERS]
    optional_names = [name for name, _scanner, _reason in _OPTIONAL_SCANNERS]
    assert "structured_syntax" in default_names
    assert "structured_syntax" not in optional_names


def test_structured_syntax_validates_graphql_and_terraform_files(tmp_path: Path):
    (tmp_path / "schema.graphql").write_text("type Query { hello: String! }\n")
    (tmp_path / "schema.graphqls").write_text("type Mutation { update: Boolean! }\n")
    (tmp_path / "query.gql").write_text("query Hello { hello }\n")
    (tmp_path / "main.tf").write_text(
        'resource "aws_s3_bucket" "example" {\n  bucket = "safe-name"\n}\n'
    )
    (tmp_path / "vars.tfvars").write_text('region = "us-east-1"\n')
    (tmp_path / "main.tf.json").write_text('{"resource":{"aws_s3_bucket":{"example":{"bucket":"safe"}}}}')

    result = check_structured_syntax(tmp_path)

    assert result["checked"] is True
    assert result["files_scanned"] == 6
    assert result["tools_skipped"] == []


def test_structured_syntax_reports_malformed_graphql_and_hcl(tmp_path: Path):
    (tmp_path / "schema.graphql").write_text("type Query { hello( }\n")
    (tmp_path / "main.tf").write_text('resource "broken" { value = [ }\n')
    (tmp_path / "main.tf.json").write_text('{"resource": [}\n')

    result = check_structured_syntax(tmp_path)

    assert result["files_scanned"] == 3
    assert any("schema.graphql: invalid GRAPHQL syntax at line" in item for item in result["tools_skipped"])
    assert any("main.tf: invalid HCL syntax at line" in item for item in result["tools_skipped"])
    assert any("main.tf.json: invalid TERRAFORM JSON syntax at line" in item for item in result["tools_skipped"])


def test_structured_syntax_bounds_graphql_token_count(tmp_path: Path, monkeypatch):
    import aletheore.static_analysis.structured_syntax_scanner as scanner

    monkeypatch.setattr(scanner, "_MAX_GRAPHQL_TOKENS", 2)
    (tmp_path / "query.graphql").write_text("{ hello }\n")

    result = scanner.check_structured_syntax(tmp_path)

    assert len(result["tools_skipped"]) == 1
    assert result["tools_skipped"][0].startswith("query.graphql: GraphQL parser stopped (")
    assert "more than 2 tokens" in result["tools_skipped"][0]


def test_structured_syntax_reports_oversized_documents_and_ignores_other_files(tmp_path: Path, monkeypatch):
    import aletheore.static_analysis.structured_syntax_scanner as scanner

    monkeypatch.setattr(scanner, "_MAX_FILE_BYTES", 8)
    (tmp_path / "large.tf").write_text('name = "too large"\n')
    (tmp_path / "notes.txt").write_text("not a parser input")

    result = scanner.check_structured_syntax(tmp_path)

    assert result["files_scanned"] == 0
    assert result["tools_skipped"] == [
        "large.tf: exceeds structured document size limit (8 bytes)"
    ]


def test_structured_syntax_file_count_cap_includes_oversized_documents(tmp_path: Path, monkeypatch):
    import aletheore.static_analysis.structured_syntax_scanner as scanner

    monkeypatch.setattr(scanner, "_MAX_FILES", 1)
    monkeypatch.setattr(scanner, "_MAX_FILE_BYTES", 8)
    (tmp_path / "a-large.tf").write_text('value = "too large"\n')
    (tmp_path / "b-small.tf").write_text("x=1\n")

    result = scanner.check_structured_syntax(tmp_path)

    assert result["files_scanned"] == 0
    assert result["tools_skipped"] == [
        "a-large.tf: exceeds structured document size limit (8 bytes)",
        "structured syntax scan reached its 1-file limit",
    ]


def test_structured_syntax_stops_when_total_byte_budget_is_exhausted(tmp_path: Path, monkeypatch):
    import aletheore.static_analysis.structured_syntax_scanner as scanner

    monkeypatch.setattr(scanner, "_MAX_TOTAL_BYTES", 6)
    (tmp_path / "a.tf").write_text("x=1\n")
    (tmp_path / "b.tf").write_text("y=2\n")

    result = scanner.check_structured_syntax(tmp_path)

    assert result["files_scanned"] == 1
    assert result["tools_skipped"] == [
        "b.tf: structured document scan reached its 6-byte limit"
    ]
