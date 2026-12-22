import pytest

from aletheore.source_io import FileTooLargeError, read_source_bytes


def test_read_source_bytes_accepts_exact_limit(tmp_path):
    path = tmp_path / "source.py"
    path.write_bytes(b"x" * 8)

    assert read_source_bytes(path, 8) == b"x" * 8


def test_read_source_bytes_rejects_file_over_limit(tmp_path):
    path = tmp_path / "source.py"
    path.write_bytes(b"x" * 9)

    with pytest.raises(FileTooLargeError, match="8-byte read limit"):
        read_source_bytes(path, 8)


def test_read_source_bytes_detects_growth_after_path_discovery():
    class GrowingFile:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, size):
            assert size == 9
            return b"x" * size

    class GrowingPath:
        def open(self, mode):
            assert mode == "rb"
            return GrowingFile()

    with pytest.raises(FileTooLargeError, match="8-byte read limit"):
        read_source_bytes(GrowingPath(), 8)
