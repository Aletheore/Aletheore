import pytest

from aletheore.scip.reader import ROLE_DEFINITION, ScipError, read_index, read_index_bytes
from tests.scip_fixture import doc, encode_index, occ, sym

SYM = "scip-typescript npm pkg 1.0 src/`a.ts`/foo()."


def _one(**kw):
    idx = read_index_bytes(encode_index(documents=[doc("a.ts", [occ(**kw)])]))
    return idx.documents[0].occurrences[0]


def test_reads_typed_single_line_occurrence():
    o = _one(line=3, col=4, end_col=7, symbol=SYM, roles=ROLE_DEFINITION)
    assert (o.line, o.col, o.end_line, o.end_col, o.symbol, o.roles) == (3, 4, 3, 7, SYM, 1)
    assert o.enclosing is None


def test_reads_deprecated_range_and_enclosing_range():
    typed = _one(line=3, col=4, end_col=7, symbol=SYM, enclosing=(2, 0, 9, 1), typed=True)
    legacy = _one(line=3, col=4, end_col=7, symbol=SYM, enclosing=(2, 0, 9, 1), typed=False)
    assert typed == legacy
    assert legacy.enclosing == (2, 0, 9, 1)


def test_multi_line_enclosing_range():
    o = _one(line=5, col=2, end_col=5, symbol=SYM, enclosing=(1, 0, 8, 1))
    assert o.enclosing == (1, 0, 8, 1)


def test_reads_tool_info_documents_and_symbol_kind():
    data = encode_index(tool="scip-typescript", version="0.4.0", documents=[doc("a.ts", [], [sym(SYM, kind=17, implements=["other#"])], language="TypeScript")])
    idx = read_index_bytes(data)
    assert (idx.tool_name, idx.tool_version, idx.project_root) == ("scip-typescript", "0.4.0", "file:///repo")
    d = idx.documents[0]
    assert (d.path, d.language, d.position_encoding) == ("a.ts", "TypeScript", 1)
    assert d.symbols[0].symbol == SYM and d.symbols[0].kind == 17
    assert d.symbols[0].relationships[0].symbol == "other#" and d.symbols[0].relationships[0].is_implementation


def test_truncated_bytes_raise_scip_error():
    data = encode_index(documents=[doc("a.ts", [occ(1, 0, 3, SYM)])])
    with pytest.raises(ScipError):
        read_index_bytes(data[: len(data) // 2])


def test_random_bytes_raise_scip_error():
    with pytest.raises(ScipError):
        read_index_bytes(bytes(range(200, 256)) * 3)


def test_unknown_fields_are_skipped():
    extra = b"\xf8\x07\x05" + b"\xfa\x07\x02hi"  # field 127 varint, field 127 length-delimited
    data = encode_index(documents=[doc("a.ts", [occ(1, 0, 3, SYM)]) + extra])
    assert read_index_bytes(data).documents[0].occurrences[0].symbol == SYM


def test_position_encoding_and_raw_column_preserved_for_utf16():
    idx = read_index_bytes(encode_index(documents=[doc("a.ts", [occ(0, 4, 7, SYM)], encoding=2)]))
    assert idx.documents[0].position_encoding == 2
    assert idx.documents[0].occurrences[0].col == 4


def test_read_index_reads_a_file(tmp_path):
    p = tmp_path / "index.scip"
    p.write_bytes(encode_index(documents=[doc("a.ts", [])]))
    assert read_index(p).documents[0].path == "a.ts"


def test_relationship_ignores_non_int_flag_payload():
    from aletheore.scip.reader import _relationship

    # field 2 (is_reference) encoded as wire type 2 (length-delimited bytes b"x")
    data = bytes([(2 << 3) | 2, 1]) + b"x"
    rel = _relationship(data)
    assert rel.is_reference is False
