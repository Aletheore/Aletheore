"""Review follow-ups for the C# symbol fixes: member visibility, members in every symbol walk, the member rank penalty, and the
interface-directory signal that every language other than PHP, Java and C# still relies on."""
import pytest

from aletheore.evidence_packet import build_evidence_packet
from aletheore.query import find_symbol_source
from aletheore.scanner.graph import build_module_graph
from aletheore.search_index import _is_declaration_only_file, _rrf_fuse, build_chunks
from aletheore.wiki_mapping import _key_symbols


def test_csharp_members_read_their_own_modifiers(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "A.cs").write_text(
        "public class A {\n"
        "  public string Name { get; set; }\n"
        "  private string Secret { get; set; }\n"
        "  protected string Hidden { get; set; }\n"
        "  internal int Shared;\n"
        "  string DefaultPrivate;\n"
        "  public int Open;\n"
        "}\n"
        "interface I { string Id { get; } }\n"
    )
    modules, _, _ = build_module_graph(repo)
    symbols = modules[0]["symbols"]
    by_name = {s["name"]: s for s in symbols["properties"] + symbols["fields"]}
    assert by_name["Name"]["is_public"] is True
    assert by_name["Open"]["is_public"] is True
    assert by_name["Id"]["is_public"] is True              # interface members are public by default
    assert by_name["Secret"]["is_public"] is False
    assert by_name["Hidden"]["is_public"] is False
    assert by_name["Shared"]["is_public"] is False
    assert by_name["DefaultPrivate"]["is_public"] is False  # a class member with no modifier is private


def _csharp_evidence():
    return {
        "repository": {
            "name": "org/repo",
            "modules": [{
                "path": "A.cs",
                "language": "csharp",
                "imports": [],
                "symbols": {
                    "functions": [],
                    "classes": [{"name": "A", "start_line": 1, "end_line": 4}],
                    "constants": [],
                    "properties": [{"name": "Name", "start_line": 2, "end_line": 2, "is_public": True}],
                    "fields": [{"name": "_count", "start_line": 3, "end_line": 3, "is_public": False}],
                },
            }],
        },
        "architecture": {"clusters": [{"id": 0, "modules": ["A.cs"], "internal_edges": 0}]},
    }


def test_find_symbol_source_reaches_a_property_and_a_field(tmp_path):
    (tmp_path / "A.cs").write_text("class A {\n  public string Name { get; set; }\n  int _count;\n}\n")
    assert "Name" in find_symbol_source(_csharp_evidence(), tmp_path, "A.cs", "Name")["source"]
    assert "_count" in find_symbol_source(_csharp_evidence(), tmp_path, "A.cs", "_count")["source"]


def test_evidence_packet_lists_properties_and_fields_among_the_changed_symbols():
    brief = {"cluster_id": 0, "files": [{"path": "A.cs", "key_symbols": []}]}
    packet = build_evidence_packet(_csharp_evidence(), {"id": 0, "modules": ["A.cs"], "internal_edges": 0}, brief, "reason")
    assert {"A", "Name", "_count"} <= set(packet["changed_symbols"])


def test_key_symbols_include_public_members_and_skip_private_ones():
    names = {s["name"]: s["kind"] for s in _key_symbols(_csharp_evidence()["repository"]["modules"][0])}
    assert names["A"] == "class" and names["Name"] == "property"
    assert "_count" not in names                            # a private field is an implementation detail, like a private constant


def test_build_chunks_marks_member_chunks_and_only_member_chunks(tmp_path):
    (tmp_path / "A.cs").write_text("class A {\n  public string Name { get; set; }\n  int _count;\n}\n")
    chunks = build_chunks(_csharp_evidence(), tmp_path)
    flag = {c["symbol_name"]: c["is_member"] for c in chunks if c["symbol_name"]}
    assert flag == {"A": False, "Name": True, "_count": True}
    assert all(c["is_member"] is False for c in chunks if not c["symbol_name"])


def test_rrf_fuse_ranks_a_member_behind_a_declaration_but_still_returns_it():
    def chunk(name, is_member):
        return {"module_path": f"{name}.cs", "symbol_name": name, "start_line": 1, "is_member": is_member}

    member, declaration = chunk("PropertyMap_member", True), chunk("PropertyMap", False)
    fused = _rrf_fuse([member, declaration], [member, declaration])
    assert [h["symbol_name"] for h in fused] == ["PropertyMap", "PropertyMap_member"]
    assert [h["symbol_name"] for h in _rrf_fuse([member], [member])] == ["PropertyMap_member"]


@pytest.mark.parametrize("language, path, source", [
    ("python", "src/interfaces/auth.py", "def login():\n    return True\n"),
    ("go", "contracts/store.go", "package contracts\n"),
    ("typescript", "src/contracts/user.ts", "export const x = 1;\n"),
])
def test_an_interfaces_or_contracts_directory_still_demotes_every_other_language(language, path, source):
    assert _is_declaration_only_file(path, language, source)
    assert not _is_declaration_only_file(path.replace("interfaces/", "core/").replace("contracts/", "core/"), language, source)


def test_a_php_file_in_an_interfaces_directory_is_still_declaration_only():
    assert _is_declaration_only_file("src/Interfaces/Thing.php", "php", "<?php\nclass Thing { function a() { return 1; } }\n")


@pytest.mark.parametrize("language, suffix", [("java", ".java"), ("csharp", ".cs")])
def test_an_interface_next_to_an_enum_is_still_declaration_only(language, suffix):
    assert _is_declaration_only_file(
        f"src/Contract{suffix}", language,
        "public interface Contract { void map(); }\npublic enum Kind { A, B }\n",
    )
