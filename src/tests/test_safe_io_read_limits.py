from aletheore.safe_io import read_text_lenient, read_text_or_none


def test_bounded_read_translates_newlines_like_read_text(tmp_path):
    path = tmp_path / "crlf.py"
    path.write_bytes(b"def a():\r\n    return 1\r\nold\rmac\n")
    unbounded = read_text_or_none(path)
    bounded = read_text_or_none(path, max_bytes=1_000)
    assert bounded == unbounded == "def a():\n    return 1\nold\nmac\n"
    assert read_text_lenient(path, max_bytes=1_000) == unbounded


def test_bounded_read_refuses_an_oversized_file(tmp_path):
    path = tmp_path / "big.txt"
    path.write_bytes(b"x" * 11)
    assert read_text_or_none(path, max_bytes=10) is None
    assert read_text_or_none(path, max_bytes=11) == "x" * 11
