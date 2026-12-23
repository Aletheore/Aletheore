from aletheore.scanner.terraform_refs import detect_terraform_references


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
