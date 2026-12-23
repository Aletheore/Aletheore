from aletheore.static_analysis.archive_bomb_scanner import check_archive_bombs


def test_python_unbounded_decompression_and_extractall_are_reported(tmp_path):
    (tmp_path / "unpack.py").write_text('''
import gzip
import zipfile

raw = gzip.decompress(upload)
with zipfile.ZipFile(source) as archive:
    archive.extractall(destination)
''', encoding="utf-8")

    result = check_archive_bombs(tmp_path)

    assert [item["rule_id"] for item in result["findings"]] == [
        "python-unbounded-archive-decompression",
        "python-unbounded-archive-extraction",
    ]
    assert all(item["cwe"] == ["CWE-409"] for item in result["findings"])


def test_javascript_output_limit_is_a_quiet_control(tmp_path):
    (tmp_path / "unpack.js").write_text('''
const unsafe = gunzipSync(compressed);
const bounded = gunzipSync(compressed, { maxOutputLength: MAX_BYTES });
archive.extractAllTo(destination);
''', encoding="utf-8")

    result = check_archive_bombs(tmp_path)

    assert [item["rule_id"] for item in result["findings"]] == [
        "javascript-unbounded-archive-decompression",
        "javascript-unbounded-archive-extraction",
    ]
    assert result["findings"][0]["line"] == 2


def test_go_limited_reader_keeps_copy_quiet(tmp_path):
    (tmp_path / "unpack.go").write_text('''
package unpack

import "io"

func copyArchive(dst io.Writer, gzipReader io.Reader) error {
    _, err := io.Copy(dst, gzipReader)
    _, err = io.Copy(dst, io.LimitReader(gzipReader, maxExpandedBytes))
    return err
}
''', encoding="utf-8")

    result = check_archive_bombs(tmp_path)

    finding, = result["findings"]
    assert finding["rule_id"] == "go-unbounded-archive-decompression"
    assert finding["line"] == 7


def test_java_bounded_copy_control_is_quiet(tmp_path):
    (tmp_path / "Unpack.java").write_text('''
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;

class Unpack {
    void copy(InputStream zipInputStream, Path destination) throws Exception {
        Files.copy(zipInputStream, destination);
        copyAtMost(zipInputStream, destination, MAX_BYTES);
    }
}
''', encoding="utf-8")

    result = check_archive_bombs(tmp_path)

    finding, = result["findings"]
    assert finding["rule_id"] == "java-unbounded-archive-decompression"
    assert finding["line"] == 8


def test_archive_bomb_scanner_reports_that_it_ran(tmp_path):
    result = check_archive_bombs(tmp_path)

    assert result["checked"] is True
    assert result["reason"] is None
    assert result["findings"] == []
