from pathlib import Path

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


def test_go_zip_member_open_flows_to_copy_even_with_short_local_names(tmp_path):
    (tmp_path / "unpack.go").write_text('''
package unpack

import (
    "archive/zip"
    "io"
)

func unpackArchive(zr *zip.Reader, dst io.Writer) error {
    for _, f := range zr.File {
        rc, err := f.Open()
        if err != nil { return err }
        _, err = io.Copy(dst, rc)
        return err
    }
    return nil
}
''', encoding="utf-8")

    result = check_archive_bombs(tmp_path)

    finding, = result["findings"]
    assert finding["rule_id"] == "go-unbounded-archive-decompression"
    assert finding["line"] == 13


def test_go_zip_member_copy_through_limit_reader_is_quiet(tmp_path):
    (tmp_path / "unpack.go").write_text('''
package unpack

import (
    "archive/zip"
    "io"
)

func unpackArchive(zr *zip.Reader, dst io.Writer, maxBytes int64) error {
    for _, f := range zr.File {
        rc, err := f.Open()
        if err != nil { return err }
        _, err = io.Copy(dst, io.LimitReader(rc, maxBytes))
        limited, err := f.Open()
        if err != nil { return err }
        bounded := io.LimitReader(limited, maxBytes)
        _, err = io.Copy(dst, bounded)
        return err
    }
    return nil
}
''', encoding="utf-8")

    result = check_archive_bombs(tmp_path)

    assert result["findings"] == []


def test_go_unrelated_short_reader_copy_is_quiet(tmp_path):
    (tmp_path / "copy.go").write_text('''
package unpack

import "io"

func copyUserFile(src io.Reader, dst io.Writer) error {
    _, err := io.Copy(dst, src)
    return err
}
''', encoding="utf-8")

    result = check_archive_bombs(tmp_path)

    assert result["findings"] == []


def test_go_tar_reader_copy_with_short_names_is_reported(tmp_path):
    (tmp_path / "extract.go").write_text('''
package unpack

import (
    "archive/tar"
    "io"
)

func extract(reader io.Reader, dst io.Writer) error {
    tr := tar.NewReader(reader)
    hdr, err := tr.Next()
    if err != nil { return err }
    _ = hdr
    _, err = io.Copy(dst, tr)
    return err
}
''', encoding="utf-8")

    result = check_archive_bombs(tmp_path)

    finding, = result["findings"]
    assert finding["rule_id"] == "go-unbounded-archive-decompression"
    assert finding["line"] == 14


def test_go_tar_writer_of_uncompressed_files_stays_quiet(tmp_path):
    (tmp_path / "compress.go").write_text('''
package pack

import (
    "archive/tar"
    "io"
    "os"
)

func writeArchive(tw *tar.Writer, path string, uncompressedBytes int64) error {
    f, err := os.Open(path)
    if err != nil { return err }
    _, err = io.Copy(tw, &countingReader{r: f, counter: uncompressedBytes})
    return err
}
''', encoding="utf-8")

    result = check_archive_bombs(tmp_path)

    assert result["findings"] == []


def test_go_archive_reader_alias_stays_traceable_to_copy(tmp_path):
    (tmp_path / "extract.go").write_text('''
package unpack

import (
    "archive/tar"
    "io"
)

func extract(reader io.Reader, dst io.Writer) error {
    tr := tar.NewReader(reader)
    archiveReader := tr
    _, err := io.Copy(dst, archiveReader)
    return err
}
''', encoding="utf-8")

    result = check_archive_bombs(tmp_path)

    finding, = result["findings"]
    assert finding["line"] == 12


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


def test_native_archive_bomb_scanner_matches_existing_four_language_corpus():
    fixture_dir = Path(__file__).parent / "fixtures" / "semgrep" / "decompression-bomb"

    result = check_archive_bombs(fixture_dir)

    expected_paths = {
        "go.go": 3,
        "java-files-copy.java": 1,
        "java.java": 2,
        "javascript.js": 2,
        "python-aliases.py": 2,
        "python.py": 4,
        "typescript.ts": 2,
    }
    observed_paths = {}
    for finding in result["findings"]:
        observed_paths[finding["path"]] = observed_paths.get(finding["path"], 0) + 1

    assert observed_paths == expected_paths
    assert not any("bounded-control" in finding["path"] for finding in result["findings"])
    assert result["tools_skipped"] == []


def test_go_compressed_reader_with_generic_alias_reaches_read_all(tmp_path):
    (tmp_path / "inflate.go").write_text('''
package unpack

import (
    "bytes"
    "compress/gzip"
    "io"
)

func inflate(data []byte) ([]byte, error) {
    reader, err := gzip.NewReader(bytes.NewReader(data))
    if err != nil { return nil, err }
    output, err := io.ReadAll(reader)
    return output, err
}
''', encoding="utf-8")

    result = check_archive_bombs(tmp_path)

    finding, = result["findings"]
    assert finding["rule_id"] == "go-unbounded-archive-decompression"
    assert finding["line"] == 13


def test_go_compressed_reader_limited_alias_stays_quiet(tmp_path):
    (tmp_path / "inflate.go").write_text('''
package unpack

import (
    "bytes"
    "compress/gzip"
    "io"
)

func inflate(data []byte, maxBytes int64) ([]byte, error) {
    reader, err := gzip.NewReader(bytes.NewReader(data))
    if err != nil { return nil, err }
    limited := io.LimitReader(reader, maxBytes)
    output, err := io.ReadAll(limited)
    return output, err
}
''', encoding="utf-8")

    result = check_archive_bombs(tmp_path)

    assert result["findings"] == []


def test_go_conditional_safe_overwrite_does_not_clear_archive_reader_flow(tmp_path):
    (tmp_path / "unpack.go").write_text('''
package unpack

import (
    "archive/zip"
    "io"
    "os"
)

func unpackArchive(zr *zip.Reader, dst io.Writer, useSafe bool, safePath string) error {
    for _, f := range zr.File {
        rc, err := f.Open()
        if err != nil { return err }
        if useSafe {
            rc, err = os.Open(safePath)
            if err != nil { return err }
        }
        _, err = io.Copy(dst, rc)
        return err
    }
    return nil
}
''', encoding="utf-8")

    result = check_archive_bombs(tmp_path)

    finding, = result["findings"]
    assert finding["rule_id"] == "go-unbounded-archive-decompression"
    assert finding["line"] == 18


def test_go_nested_closure_assignment_does_not_clear_enclosing_archive_flow(tmp_path):
    (tmp_path / "unpack.go").write_text('''
package unpack

import (
    "archive/zip"
    "io"
    "os"
)

func unpackArchive(zr *zip.Reader, dst io.Writer, safePath string) error {
    for _, f := range zr.File {
        rc, err := f.Open()
        if err != nil { return err }
        replace := func() {
            rc, err = os.Open(safePath)
            _ = err
        }
        _ = replace
        _, err = io.Copy(dst, rc)
        return err
    }
    return nil
}
''', encoding="utf-8")

    result = check_archive_bombs(tmp_path)

    finding, = result["findings"]
    assert finding["rule_id"] == "go-unbounded-archive-decompression"
    assert finding["line"] == 19
