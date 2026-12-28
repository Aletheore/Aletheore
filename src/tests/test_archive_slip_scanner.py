from pathlib import Path

from aletheore.static_analysis.archive_slip_scanner import check_archive_slip


def _scan(tmp_path: Path, source: str):
    (tmp_path / "extract.py").write_text(source, encoding="utf-8")
    return check_archive_slip(tmp_path)


def test_manual_zip_member_write_without_containment_is_reported(tmp_path):
    result = _scan(tmp_path, '''
from zipfile import ZipFile

def unpack(archive: ZipFile, destination):
    for member in archive.infolist():
        target = destination / member.filename
        target.write_bytes(archive.read(member))
''')

    finding, = result["findings"]
    assert finding["rule_id"] == "python-archive-member-path-traversal"
    assert finding["cwe"] == ["CWE-22"]
    assert finding["line"] == 7


def test_manual_archive_write_through_path_open_keyword_mode_is_reported(tmp_path):
    result = _scan(tmp_path, '''
from zipfile import ZipFile

def unpack(archive: ZipFile, destination):
    for member in archive.infolist():
        target = destination / member.filename
        with target.open(mode="wb") as output:
            output.write(archive.read(member))
''')

    assert [finding["rule_id"] for finding in result["findings"]] == [
        "python-archive-member-path-traversal"
    ]


def test_resolved_path_containment_keeps_manual_zip_write_quiet(tmp_path):
    result = _scan(tmp_path, '''
from zipfile import ZipFile

def unpack(archive: ZipFile, destination):
    for member in archive.infolist():
        target = destination / member.filename
        target = target.resolve()
        if target.is_relative_to(destination.resolve()):
            target.write_bytes(archive.read(member))
''')

    assert result["findings"] == []


def test_python_rejecting_resolved_containment_guard_keeps_following_write_quiet(tmp_path):
    result = _scan(tmp_path, '''
from zipfile import ZipFile

def unpack(archive: ZipFile, destination):
    for member in archive.infolist():
        root = destination.resolve()
        target = (root / member.filename).resolve()
        if not target.is_relative_to(root):
            raise ValueError("archive member escapes root")
        target.write_bytes(archive.read(member))
''')

    assert result["findings"] == []


def test_python_nested_conditional_exit_does_not_prove_archive_containment(tmp_path):
    result = _scan(tmp_path, '''
from zipfile import ZipFile

def unpack(archive: ZipFile, destination, allow_escape):
    for member in archive.infolist():
        root = destination.resolve()
        target = (root / member.filename).resolve()
        if not target.is_relative_to(root):
            if allow_escape:
                raise ValueError("archive member escapes root")
        target.write_bytes(archive.read(member))
''')

    finding, = result["findings"]
    assert finding["rule_id"] == "python-archive-member-path-traversal"


def test_lexical_containment_without_resolve_does_not_suppress_traversal(tmp_path):
    result = _scan(tmp_path, '''
from zipfile import ZipFile

def unpack(archive: ZipFile, destination):
    for member in archive.infolist():
        target = destination / member.filename
        if target.is_relative_to(destination):
            target.write_bytes(archive.read(member))
''')

    assert [finding["rule_id"] for finding in result["findings"]] == [
        "python-archive-member-path-traversal"
    ]


def test_safe_builtin_extractall_and_unrelated_writes_are_ignored(tmp_path):
    result = _scan(tmp_path, '''
from zipfile import ZipFile

def unpack(archive: ZipFile, destination, content):
    archive.extractall(destination)
    for item in archive.infolist():
        log_path = destination / "manifest.txt"
        log_path.write_text(content)
''')

    assert result["findings"] == []


def test_safe_path_overwrite_kills_prior_archive_member_value(tmp_path):
    result = _scan(tmp_path, '''
from zipfile import ZipFile

def unpack(archive: ZipFile, destination):
    for member in archive.infolist():
        target = destination / member.filename
        target = destination / "manifest.txt"
        target.write_text("done")
''')

    assert result["findings"] == []


def test_unparseable_python_file_is_reported_as_skipped(tmp_path):
    (tmp_path / "broken.py").write_text("def unpack(:\n    archive.infolist()\n", encoding="utf-8")

    result = check_archive_slip(tmp_path)

    assert result["findings"] == []
    assert result["tools_skipped"] == [
        "broken.py: Python source could not be parsed (SyntaxError)"
    ]


def test_archive_slip_result_reports_that_it_ran(tmp_path):
    result = _scan(tmp_path, "print('no archives here')\n")

    assert result["checked"] is True
    assert result["reason"] is None


def test_native_archive_slip_scanner_matches_fixture_corpus():
    fixture_dir = Path(__file__).parent / "fixtures" / "semgrep" / "archive-path-traversal"

    result = check_archive_slip(fixture_dir)

    expected = {
        ("go.go", 3),
        ("go.go", 18),
        ("java.java", 3),
        ("java.java", 20),
        ("javascript.js", 7),
        ("javascript.js", 30),
        ("kotlin.kt", 9),
        ("python.py", 7),
        ("python.py", 22),
        ("typescript.ts", 6),
    }
    observed = {(item["path"], item["line"]) for item in result["findings"]}

    assert observed == expected
    assert result["tools_skipped"] == []


def test_manual_javascript_archive_member_write_is_reported(tmp_path):
    (tmp_path / "extract.js").write_text('''
for (const entry of archive.getEntries()) {
  const target = path.join(destination, entry.entryName);
  fs.createWriteStream(target);
}
''', encoding="utf-8")

    result = check_archive_slip(tmp_path)

    finding, = result["findings"]
    assert finding["rule_id"] == "javascript-archive-member-path-traversal"
    assert finding["cwe"] == ["CWE-22"]
    assert finding["line"] == 4


def test_resolved_javascript_archive_path_containment_stays_quiet(tmp_path):
    (tmp_path / "extract.ts").write_text('''
for (const entry of archive.getEntries()) {
  const target = path.resolve(destination, entry.entryName);
  const root = path.resolve(destination);
  if (target !== root && target.startsWith(root + path.sep)) {
    fs.writeFileSync(target, entry.data);
  }
}
''', encoding="utf-8")

    result = check_archive_slip(tmp_path)

    assert result["findings"] == []


def test_kotlin_archive_member_path_reassignment_to_fixed_name_is_quiet(tmp_path):
    (tmp_path / "extract.kt").write_text('''
class SafeGeneratedArchiveEntry {
    private fun visitFile(details: FileCopyDetails) {
        var path = details.path
        path = "safe.txt"
        details.writeToZip(path)
    }

    private fun FileCopyDetails.writeToZip(entryName: String) {
        val entry = zipEntry(entryName)
        zipOutStream.putNextEntry(entry)
    }
}
''', encoding="utf-8")

    result = check_archive_slip(tmp_path)

    assert result["findings"] == []


def test_javascript_rejecting_containment_guard_keeps_following_write_quiet(tmp_path):
    (tmp_path / "extract.js").write_text('''
for (const entry of archive.getEntries()) {
  const target = path.resolve(destination, entry.entryName);
  const root = path.resolve(destination);
  if (target === root || !target.startsWith(root + path.sep)) {
    throw new Error("archive entry escapes root");
  }
  fs.writeFileSync(target, entry.data);
}
''', encoding="utf-8")

    result = check_archive_slip(tmp_path)

    assert result["findings"] == []


def test_manual_go_archive_member_write_is_reported(tmp_path):
    (tmp_path / "extract.go").write_text('''
package extract

import (
    "archive/zip"
    "os"
    "path/filepath"
)

func unpack(reader *zip.Reader, destination string) error {
    for _, entry := range reader.File {
        target := filepath.Join(destination, entry.Name)
        output, err := os.Create(target)
        if err != nil { return err }
        output.Close()
    }
    return nil
}
''', encoding="utf-8")

    result = check_archive_slip(tmp_path)

    finding, = result["findings"]
    assert finding["rule_id"] == "go-archive-member-path-traversal"
    assert finding["cwe"] == ["CWE-22"]
    assert finding["line"] == 13


def test_go_filepath_rel_rejection_guard_keeps_archive_write_quiet(tmp_path):
    (tmp_path / "extract.go").write_text('''
package extract

import (
    "archive/zip"
    "os"
    "path/filepath"
    "strings"
)

func unpack(reader *zip.Reader, destination string) error {
    for _, entry := range reader.File {
        target := filepath.Join(destination, entry.Name)
        rel, err := filepath.Rel(destination, target)
        if err != nil || rel == ".." || strings.HasPrefix(rel, "../") { return err }
        output, err := os.Create(target)
        if err != nil { return err }
        output.Close()
    }
    return nil
}
''', encoding="utf-8")

    result = check_archive_slip(tmp_path)

    assert result["findings"] == []


def test_go_platform_separator_rejection_guard_keeps_archive_write_quiet(tmp_path):
    (tmp_path / "extract.go").write_text('''
package extract

import (
    "archive/zip"
    "os"
    "path/filepath"
    "strings"
)

func unpack(reader *zip.Reader, destination string) error {
    for _, entry := range reader.File {
        target := filepath.Join(destination, entry.Name)
        rel, err := filepath.Rel(destination, target)
        if err != nil || rel == ".." || strings.HasPrefix(rel, ".."+string(os.PathSeparator)) { return err }
        output, err := os.Create(target)
        if err != nil { return err }
        output.Close()
    }
    return nil
}
''', encoding="utf-8")

    result = check_archive_slip(tmp_path)

    assert result["findings"] == []


def test_manual_java_archive_member_write_is_reported(tmp_path):
    (tmp_path / "Extract.java").write_text('''
import java.io.File;
import java.io.FileOutputStream;
import java.util.Enumeration;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

class Extract {
    void unpack(ZipFile zip, File root) throws Exception {
        Enumeration<? extends ZipEntry> entries = zip.entries();
        while (entries.hasMoreElements()) {
            ZipEntry entry = entries.nextElement();
            File target = new File(root, entry.getName());
            try (FileOutputStream out = new FileOutputStream(target)) {}
        }
    }
}
''', encoding="utf-8")

    result = check_archive_slip(tmp_path)

    finding, = result["findings"]
    assert finding["rule_id"] == "java-archive-member-path-traversal"
    assert finding["cwe"] == ["CWE-22"]
    assert finding["line"] == 14



def test_java_archive_callback_alias_to_wrapped_copy_is_reported(tmp_path):
    (tmp_path / "Extract.java").write_text('''
import java.io.File;
import java.io.InputStream;
import java.util.zip.ZipEntry;
import org.apache.commons.io.FileUtils;

class Extract {
    private final File destination = new File("out");

    public void process(InputStream in, ZipEntry zipEntry) throws Exception {
        String entryName = zipEntry.getName();
        File file = new File(destination, entryName);
        FileUtils.forceMkdir(file.getParentFile());
        file.createNewFile();
        FileUtils.copy(in, file);
    }
}
''', encoding="utf-8")

    result = check_archive_slip(tmp_path)

    finding, = result["findings"]
    assert finding["rule_id"] == "java-archive-member-path-traversal"
    assert finding["cwe"] == ["CWE-22"]
    assert finding["line"] == 14


def test_java_archive_callback_canonical_containment_guard_is_quiet(tmp_path):
    (tmp_path / "Extract.java").write_text('''
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.util.zip.ZipEntry;
import org.apache.commons.io.FileUtils;

class Extract {
    private final File destination = new File("out");

    public void process(InputStream in, ZipEntry zipEntry) throws Exception {
        String entryName = zipEntry.getName();
        File root = destination.getCanonicalFile();
        File file = new File(root, entryName).getCanonicalFile();
        if (!file.getCanonicalPath().startsWith(root.getCanonicalPath() + File.separator)) {
            throw new SecurityException();
        }
        try (FileOutputStream out = new FileOutputStream(file)) {}
    }
}
''', encoding="utf-8")

    result = check_archive_slip(tmp_path)

    assert result["findings"] == []


def test_java_canonical_rejection_guard_keeps_archive_write_quiet(tmp_path):
    (tmp_path / "Extract.java").write_text('''
import java.io.File;
import java.io.FileOutputStream;
import java.util.Enumeration;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

class Extract {
    void unpack(ZipFile zip, File root) throws Exception {
        Enumeration<? extends ZipEntry> entries = zip.entries();
        while (entries.hasMoreElements()) {
            ZipEntry entry = entries.nextElement();
            File target = new File(root, entry.getName());
            if (!target.getCanonicalPath().startsWith(root.getCanonicalPath() + File.separator)) {
                throw new SecurityException();
            }
            try (FileOutputStream out = new FileOutputStream(target)) {}
        }
    }
}
''', encoding="utf-8")

    result = check_archive_slip(tmp_path)

    assert result["findings"] == []
