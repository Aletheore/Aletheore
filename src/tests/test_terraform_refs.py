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
