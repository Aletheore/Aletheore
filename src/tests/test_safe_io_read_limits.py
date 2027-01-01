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


def test_small_source_is_copied_so_a_concurrent_truncate_cannot_fault(tmp_path):
    from aletheore.safe_io import mapped_or_read

    path = tmp_path / "volatile.py"
    path.write_bytes(b"value = 'x'\n" * 100)
    with path.open("rb") as source_file, mapped_or_read(source_file) as source:
        # Another process rewriting the file truncates it first. A mapping
        # would raise SIGBUS on the next read; the copy keeps its bytes.
        path.write_bytes(b"")
        assert isinstance(source, bytes)
        assert source[-12:] == b"value = 'x'\n"


def test_large_source_is_mapped(tmp_path, monkeypatch):
    import mmap

    from aletheore import safe_io

    monkeypatch.setattr(safe_io, "MAP_SOURCE_MIN_BYTES", 8)
    path = tmp_path / "large.py"
    path.write_bytes(b"x = 1\n" * 4)
    with path.open("rb") as source_file, safe_io.mapped_or_read(source_file) as source:
        assert isinstance(source, mmap.mmap)
        assert source[:6] == b"x = 1\n"
