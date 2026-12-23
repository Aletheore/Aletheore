from pathlib import Path

from aletheore.static_analysis.unbounded_read_scanner import check_unbounded_python_reads


def test_native_unbounded_read_scanner_matches_existing_python_positive_fixtures(tmp_path):
    fixture_dir = Path(__file__).parent / "fixtures" / "semgrep" / "unbounded-whole-file-read"
    names = ("python.py", "python-variable-positive.py")
    for name in names:
        (tmp_path / name).write_bytes((fixture_dir / name).read_bytes())
    (tmp_path / "json_reader.py").write_text("payload = json.load(open(path))\n", encoding="utf-8")

    result = check_unbounded_python_reads(tmp_path)

    assert result["checked"] is True
    assert result["tools_skipped"] == []
    assert {(item["path"], item["line"]) for item in result["findings"]} == {
        ("python.py", 3),
        ("python-variable-positive.py", 2),
        ("python-variable-positive.py", 6),
        ("python-variable-positive.py", 9),
        ("json_reader.py", 1),
    }
    assert all(item["cwe"] == ["CWE-400"] for item in result["findings"])


def test_native_unbounded_read_scanner_stays_quiet_on_bounded_controls(tmp_path):
    fixture_dir = Path(__file__).parent / "fixtures" / "semgrep" / "unbounded-whole-file-read"
    names = ("python-variable-control.py", "python-capped-read-control.py")
    for name in names:
        (tmp_path / name).write_bytes((fixture_dir / name).read_bytes())

    result = check_unbounded_python_reads(tmp_path)

    assert result["findings"] == []


def test_native_unbounded_read_scanner_requires_same_path_size_guard_and_prior_rejection(tmp_path):
    (tmp_path / "reader.py").write_text(
        """def guarded(path, maximum):
    size = path.stat().st_size
    if size > maximum:
        raise ValueError("too large")
    return path.read_bytes()

def wrong_path(path, other, maximum):
    size = other.stat().st_size
    if size > maximum:
        raise ValueError("too large")
    return path.read_bytes()

def check_after_read(path, maximum):
    data = path.read_text()
    if path.stat().st_size > maximum:
        raise ValueError("too large")
    return data
""",
        encoding="utf-8",
    )

    result = check_unbounded_python_reads(tmp_path)

    assert [(item["line"], item["rule_id"]) for item in result["findings"]] == [
        (11, "python-repository-file-read-without-visible-size-cap"),
        (14, "python-repository-file-read-without-visible-size-cap"),
    ]


def test_native_unbounded_read_scanner_distinguishes_bounded_stream_from_zero_arg_read(tmp_path):
    (tmp_path / "stream.py").write_text(
        """def consume(path):
    return open(path).read(4096)

def consume_all(path):
    return open(path).read()
""",
        encoding="utf-8",
    )

    result = check_unbounded_python_reads(tmp_path)

    assert [(item["line"], item["path"]) for item in result["findings"]] == [(5, "stream.py")]


def test_native_unbounded_read_scanner_covers_go_java_and_javascript_with_bounded_controls(tmp_path):
    (tmp_path / "reader.go").write_text(
        'package reader\nimport "io"\nfunc read(r io.Reader) {\n'
        'io.ReadAll(r)\nio.ReadAll(io.LimitReader(r, 2048))\n}\n',
        encoding="utf-8",
    )
    (tmp_path / "Reader.java").write_text(
        "import java.nio.file.Files;\nimport java.nio.file.Path;\n"
        "import java.io.InputStream;\nclass Reader {\n"
        "byte[] load(Path p) throws Exception { return Files.readAllBytes(p); }\n"
        "byte[] load(InputStream in) throws Exception { return in.readAllBytes(); }\n"
        "byte[] bounded(InputStream in) throws Exception { return in.readNBytes(1024); }\n}\n",
        encoding="utf-8",
    )
    (tmp_path / "reader.ts").write_text(
        'import { readFileSync } from "node:fs";\n'
        "const all = readFileSync(path);\nconst stream = fs.createReadStream(path);\n",
        encoding="utf-8",
    )

    result = check_unbounded_python_reads(tmp_path)

    assert result["tools_skipped"] == []
    assert {(item["path"], item["line"]) for item in result["findings"]} == {
        ("reader.go", 4),
        ("Reader.java", 5),
        ("Reader.java", 6),
        ("reader.ts", 2),
    }
    javascript_finding = next(item for item in result["findings"] if item["path"] == "reader.ts")
    assert javascript_finding["rule_id"] == "unbounded-whole-file-read"
    assert javascript_finding["cwe"] == ["CWE-789"]


def test_native_javascript_read_corroborates_the_existing_semgrep_rule_without_a_duplicate():
    from aletheore.static_analysis import _deduplicate_native_rule_candidates

    native = {
        "tool": "aletheore_unbounded_read", "rule_id": "unbounded-whole-file-read",
        "path": "reader.ts", "line": 2, "category": "correctness", "confidence": "LOW",
    }
    semgrep = {
        "tool": "semgrep", "rule_id": "unbounded-whole-file-read",
        "path": "reader.ts", "line": 2, "category": "correctness", "confidence": "LOW",
    }

    finding, = _deduplicate_native_rule_candidates([semgrep, native])

    assert finding["tool"] == "aletheore_unbounded_read"
    assert finding["corroborating_evidence"] == [
        {"tool": "semgrep", "rule_id": "unbounded-whole-file-read", "confidence": "LOW"}
    ]
