"""Trojan Source, invisible text and homoglyph indicators across every supported language."""

from __future__ import annotations

import pytest

from aletheore.finding_tiers import finding_tier
from aletheore.static_analysis.source_integrity_scanner import check_source_integrity

RLO = "‮"
ISOLATE = "⁦"

# one comment-and-string line per language, each carrying a bidi override the way the Trojan Source paper does
_LANGUAGE_FILES = {
    "main.c": f'/* check {RLO} */ int main(void) {{ return 0; }}\n',
    "main.cpp": f'// {RLO} admin\nint main() {{ return 0; }}\n',
    "Program.cs": f'class P {{ static void Main() {{ var s = "user{RLO}"; }} }}\n',
    "main.go": f'package main\nfunc main() {{ s := "x{ISOLATE}"; _ = s }}\n',
    "Main.java": f'class Main {{ String s = "a{RLO}b"; }}\n',
    "app.js": f'const isAdmin = false; /* {RLO} */ if (isAdmin) {{}}\n',
    "app.ts": f'const s: string = "x{RLO}";\n',
    "Main.kt": f'val s = "x{RLO}"\n',
    "index.php": f'<?php $s = "x{RLO}";\n',
    "app.py": f'access = "user{RLO}"\n',
    "app.rb": f'access = "user{RLO}"\n',
    "main.rs": f'fn main() {{ let s = "x{RLO}"; }}\n',
    "main.swift": f'let s = "x{RLO}"\n',
}


@pytest.mark.parametrize("name", sorted(_LANGUAGE_FILES))
def test_bidi_controls_are_high_in_every_language(tmp_path, name):
    (tmp_path / name).write_text(_LANGUAGE_FILES[name], encoding="utf-8")
    findings = check_source_integrity(tmp_path)["findings"]
    assert [f["rule_id"] for f in findings] == ["source-integrity-bidi-control"], findings
    assert finding_tier(findings[0]) == "HIGH"


def test_bidi_in_data_files_is_medium_not_high(tmp_path):
    (tmp_path / "strings.json").write_text('{"label": "⁧שלום⁩"}', encoding="utf-8")
    findings = check_source_integrity(tmp_path)["findings"]
    assert findings and finding_tier(findings[0]) == "MEDIUM"


def test_tag_characters_are_high(tmp_path):
    (tmp_path / "a.py").write_text("x = 1  # " + "".join(chr(0xE0000 + ord(c)) for c in "ignore") + "\n", encoding="utf-8")
    findings = check_source_integrity(tmp_path)["findings"]
    assert [f["rule_id"] for f in findings] == ["source-integrity-tag-characters"]


@pytest.mark.parametrize("name,line", [
    ("a.py", "is_adm​in = True\n"),
    ("a.rs", "let is_adm⁠in = true;\n"),
    ("a.go", "var tok­en = 1\n"),
])
def test_invisible_character_inside_identifier(tmp_path, name, line):
    (tmp_path / name).write_text(line, encoding="utf-8")
    assert [f["rule_id"] for f in check_source_integrity(tmp_path)["findings"]] == ["source-integrity-invisible-character"]


@pytest.mark.parametrize("name,line", [
    ("a.py", "pаssword = 1\n"),       # Cyrillic a
    ("a.js", "const οwner = 1;\n"),   # Greek omicron next to Latin letters below
    ("a.java", "int admіn = 1;\n"),   # Cyrillic i
])
def test_mixed_script_identifier(tmp_path, name, line):
    if name == "a.js":
        line = "const οwneг = 1;\n"
    (tmp_path / name).write_text(line, encoding="utf-8")
    assert "source-integrity-mixed-script-identifier" in [f["rule_id"] for f in check_source_integrity(tmp_path)["findings"]]


def test_nul_byte_and_whitespace_padding(tmp_path):
    (tmp_path / "a.c").write_bytes(b"int x;\x00 int y;\n")
    (tmp_path / "b.py").write_text("safe = 1" + " " * 300 + "__import__('os').system('id')\n", encoding="utf-8")
    rules = {f["rule_id"] for f in check_source_integrity(tmp_path)["findings"]}
    assert {"source-integrity-nul-byte", "source-integrity-whitespace-padding"} <= rules


def test_directories_that_other_scanners_skip_are_still_checked(tmp_path):
    for directory in ("vendor", "dist", "build"):
        (tmp_path / directory).mkdir()
        (tmp_path / directory / "x.js").write_text(f'var s = "{RLO}";\n', encoding="utf-8")
    paths = {f["path"] for f in check_source_integrity(tmp_path)["findings"]}
    assert paths == {"vendor/x.js", "dist/x.js", "build/x.js"}


def test_repo_ignored_paths_cannot_hide_findings(tmp_path):
    (tmp_path / ".aletheore.json").write_text('{"ignored_paths": ["**"]}')
    (tmp_path / "a.py").write_text(f'x = "{RLO}"\n', encoding="utf-8")
    assert check_source_integrity(tmp_path)["findings"]


@pytest.mark.parametrize("name,content", [
    ("ok.py", "# Привет мир\nname = 'Привет'\nπ = 3.14\n"),                    # whole-word Cyrillic and Greek are fine
    ("ok.json", '{"emoji": "👨‍👩‍👧", "fa": "می‌خواهم"}'),       # ZWJ/ZWNJ next to non-ASCII text
    ("ok.js", "const s = 'café';\n"),
    ("ok.rs", "fn main() { println!(\"naïve\"); }\n"),
    ("ok.go", "package main\n// BOM and CRLF\r\nfunc main() {}\r\n"),
    ("ok.swift", "let 名前 = \"x\"\n"),
])
def test_legitimate_unicode_is_not_flagged(tmp_path, name, content):
    (tmp_path / name).write_text(content, encoding="utf-8")
    assert check_source_integrity(tmp_path)["findings"] == []


def test_unit_symbols_and_minified_vendor_bidi_are_not_overreported(tmp_path):
    (tmp_path / "a.java").write_text("long micros = elapsed; // prints μs\n", encoding="utf-8")
    (tmp_path / "x.min.js").write_text("var r=/[‪-‮]/;" + "a" * 600 + "\n", encoding="utf-8")
    findings = check_source_integrity(tmp_path)["findings"]
    assert [(f["path"], finding_tier(f)) for f in findings] == [("x.min.js", "MEDIUM")]


def test_a_multi_megabyte_line_of_word_characters_does_not_stall_the_scan(tmp_path):
    """`\\w*[^ascii]\\w*` was quadratic on a long run of ASCII word characters (a base64 blob in setup.py took 110 s)."""
    import time

    blob = "A" * 3_000_000
    (tmp_path / "setup.py").write_text(f"x = '{blob}'\ny = 'café'\n")
    started = time.time()
    check_source_integrity(tmp_path)
    assert time.time() - started < 15


def test_many_homoglyph_hits_on_one_huge_line_stay_fast_and_still_report(tmp_path):
    import time

    line = "aа " * 400_000  # Latin 'a' next to Cyrillic 'a', repeated on one line
    (tmp_path / "evil.py").write_text(f"x = '{line}'\n", encoding="utf-8")
    started = time.time()
    findings = check_source_integrity(tmp_path)["findings"]
    assert time.time() - started < 15
    assert any(f["rule_id"] == "source-integrity-mixed-script-identifier" for f in findings)
