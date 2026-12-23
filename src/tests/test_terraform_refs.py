from aletheore.scanner.terraform_refs import detect_terraform_references
import aletheore.scanner.terraform_refs as terraform_refs


def test_terraform_resource_references_are_local_and_exclude_values(tmp_path):
    (tmp_path / 'network.tf').write_text('resource "aws_subnet" "main" {}\n')
    (tmp_path / 'app.tf').write_text('''resource "aws_instance" "web" {\n  subnet_id = aws_subnet.main.id\n  tags = { Name = "${aws_subnet.main.id}" }\n  password = "secret-value"\n}\n''')
    nested = tmp_path / 'module'
    nested.mkdir()
    (nested / 'app.tf').write_text('resource "aws_instance" "other" { subnet_id = aws_subnet.main.id }')
    result = detect_terraform_references(tmp_path)
    assert [(x['from'], x['to'], x['line']) for x in result['edges']] == [
        ('aws_instance.web','aws_subnet.main',2), ('aws_instance.web','aws_subnet.main',3)]
    assert 'secret-value' not in str(result)


def test_nested_resource_block_is_not_a_terraform_declaration(tmp_path):
    (tmp_path / 'main.tf').write_text('''resource "aws_instance" "main" {
  resource "aws_subnet" "not_a_resource" {}
  subnet_id = aws_subnet.not_a_resource.id
}''')
    assert detect_terraform_references(tmp_path)['edges'] == []


def test_terraform_references_scan_files_past_two_megabytes_without_read_bytes(tmp_path, monkeypatch):
    source = tmp_path / "main.tf"
    source.write_text(
        "#" + ("x" * (2 * 1024 * 1024)) + '\nresource "aws_vpc" "main" {}\n'
        'resource "aws_subnet" "app" { vpc_id = aws_vpc.main.id }\n'
    )
    monkeypatch.setattr(
        type(source), "read_bytes",
        lambda _path: (_ for _ in ()).throw(AssertionError("whole-file byte copy used")),
    )
    result = detect_terraform_references(tmp_path)
    assert any(edge["from"] == "aws_subnet.app" and edge["to"] == "aws_vpc.main" for edge in result["edges"])
    assert result["skipped_files"] == []


def test_terraform_reference_edge_limit_stops_opening_later_files(tmp_path, monkeypatch):
    (tmp_path / "a.tf").write_text('''resource "aws_vpc" "main" {}
resource "aws_subnet" "app" {
  vpc_id = aws_vpc.main.id
  route_table_id = aws_vpc.main.default_route_table_id
}
''')
    (tmp_path / "b.tf").write_text('''resource "aws_instance" "web" {
  subnet_id = aws_subnet.app.id
  vpc_id = aws_vpc.main.id
}
''')
    monkeypatch.setattr(terraform_refs, "_MAX_EDGES", 1)
    original = terraform_refs._mapped_source
    opened: list[str] = []

    # Wrap the context manager without changing the scanner's mmap behavior.
    from contextlib import contextmanager

    @contextmanager
    def tracked(path):
        opened.append(path.name)
        with original(path) as source:
            yield source

    monkeypatch.setattr(terraform_refs, "_mapped_source", tracked)
    result = detect_terraform_references(tmp_path)

    assert len(result["edges"]) == 1
    assert result["truncated"] is True
    assert "edge limit (1) reached" in result["truncation_reason"]
    # The directory walk order is filesystem-dependent, so check the shape:
    # every file is opened once to collect resources, then the edge pass
    # reopens the first file, reaches the limit and never opens the second.
    assert sorted(opened[:2]) == ["a.tf", "b.tf"]
    assert opened[2:] == [opened[0]]
