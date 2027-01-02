from pathlib import Path

import pytest

from aletheore.static_analysis.toctou_scanner import check_toctou_paths


@pytest.mark.parametrize(
    "filename,source,expected_rule",
    [
        (
            "app.py",
            "import os\ndef read(path):\n    if os.path.exists(path):\n        return open(path).read()\n",
            "python-check-then-use-race",
        ),
        (
            "app.py",
            "from pathlib import Path\ndef read(path):\n    candidate = Path(path)\n"
            "    if candidate.exists():\n        return candidate.read_text()\n",
            "python-check-then-use-race",
        ),
        (
            "app.go",
            "package app\nfunc read(path string) { if _, err := os.Stat(path); err == nil { os.Open(path) } }\n",
            "go-check-then-use-race",
        ),
        (
            "app.c",
            'int read_file(char *path) { if (access(path, F_OK) == 0) { return fopen(path, "r") != 0; } return 0; }\n',
            "c-check-then-use-race",
        ),
        (
            "app.cpp",
            'int read_file(char *path) { struct stat info; if (stat(path, &info) == 0) { return open(path, 0); } return -1; }\n',
            "c-check-then-use-race",
        ),
    ],
)
def test_native_toctou_detects_same_path_checks_and_uses(tmp_path: Path, filename, source, expected_rule):
    (tmp_path / filename).write_text(source, encoding="utf-8")

    result = check_toctou_paths(tmp_path)

    findings = result["findings"]
    assert len(findings) == 1, result
    assert findings[0]["rule_id"] == expected_rule
    assert findings[0]["cwe"] == ["CWE-367"]
    assert findings[0]["confidence"] == "MEDIUM"
    assert result["tools_skipped"] == []


@pytest.mark.parametrize(
    "filename,source",
    [
        ("app.py", "import os\ndef read(path, other):\n    if os.path.exists(path):\n        return open(other).read()\n"),
        ("app.py", "def read(path):\n    return open(path).read()\n"),
        ("app.go", "package app\nfunc read(path string) { f, err := os.Open(path); _ = f; _ = err }\n"),
        ("app.c", 'int read_file(char *path) { FILE *file = fopen(path, "r"); return file != 0; }\n'),
    ],
)
def test_native_toctou_keeps_different_paths_and_atomic_open_quiet(tmp_path: Path, filename, source):
    (tmp_path / filename).write_text(source, encoding="utf-8")

    result = check_toctou_paths(tmp_path)

    assert result["findings"] == []
    assert result["tools_skipped"] == []


def test_native_toctou_scanner_is_in_the_default_static_analysis_pass():
    from aletheore.static_analysis import _SCANNERS

    assert dict(_SCANNERS)["toctou_paths"] is check_toctou_paths


@pytest.mark.parametrize(
    "filename,source,expected_rule",
    [
        ("app.py", "import os\ndef read(path):\n    if os.path.exists(path):\n        return open(path).read()\n", "python-check-then-use-race"),
        ("app.go", "package app\nfunc read(path string) { if _, err := os.Stat(path); err == nil { os.Open(path) } }\n", "go-check-then-use-race"),
        ("app.c", 'int f(char *path) { if (access(path, F_OK) == 0) { return fopen(path, "r") != 0; } return 0; }\n', "c-check-then-use-race"),
    ],
)
def test_native_toctou_and_semgrep_same_site_merge(tmp_path: Path, filename, source, expected_rule):
    from aletheore.static_analysis import _deduplicate_native_rule_candidates

    (tmp_path / filename).write_text(source, encoding="utf-8")
    native, = check_toctou_paths(tmp_path)["findings"]
    assert native["rule_id"] == expected_rule
    semgrep = {**native, "tool": "semgrep"}

    merged = _deduplicate_native_rule_candidates([semgrep, native])

    finding, = merged
    assert finding["tool"] == "aletheore_toctou"
    assert finding["corroborating_evidence"][0]["tool"] == "semgrep"


@pytest.mark.parametrize(
    "filename,source,expected",
    [
        ("app.py", "import os\ndef read(path):\n    if not os.path.exists(path): return\n    return open(path).read()\n", True),
        ("app.py", "import os\ndef read(path):\n    if os.path.exists(path): return\n    return open(path).read()\n", False),
        ("app.py", "import os\ndef read(path):\n    if not os.path.exists(path): return\n    path = other\n    return open(path).read()\n", False),
        ("app.go", "package app\nfunc read(path string) { if _, err := os.Stat(path); err != nil { return }; os.Open(path) }\n", True),
        ("app.go", "package app\nfunc read(path string) { if _, err := os.Stat(path); err == nil { return }; os.Open(path) }\n", False),
        ("app.c", 'int f(char *path) { if (access(path, F_OK) != 0) return 0; return fopen(path, "r") != 0; }\n', True),
        ("app.cpp", 'int f(char *path) { if (access(path, F_OK) == 0) return 0; return fopen(path, "r") != 0; }\n', False),
    ],
)
def test_native_toctou_recognizes_fail_fast_check_then_use(tmp_path: Path, filename, source, expected):
    (tmp_path / filename).write_text(source, encoding="utf-8")

    result = check_toctou_paths(tmp_path)

    assert bool(result["findings"]) is expected, result
    assert result["tools_skipped"] == []
