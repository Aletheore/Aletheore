from pathlib import Path

from aletheore.static_analysis.subprocess_encoding_scanner import check_subprocess_encoding


def test_native_subprocess_encoding_scanner_matches_existing_positive_sites_and_respects_encoding_controls(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "semgrep" / "python-subprocess-text-no-encoding.py"
    (tmp_path / "subprocesses.py").write_bytes(fixture.read_bytes())

    result = check_subprocess_encoding(tmp_path)

    assert result["checked"] is True
    assert result["tools_skipped"] == []
    assert [(item["path"], item["line"]) for item in result["findings"]] == [
        ("subprocesses.py", 5),
        ("subprocesses.py", 17),
    ]
    assert all(item["severity"] == "warning" and item["confidence"] == "HIGH" for item in result["findings"])


def test_native_subprocess_encoding_scanner_follows_module_and_function_aliases(tmp_path):
    (tmp_path / "aliases.py").write_text(
        """import subprocess as sp
from subprocess import Popen as spawn
sp.run(["tool"], universal_newlines=True)
spawn(["tool"], text=True, encoding="utf-8")
""",
        encoding="utf-8",
    )

    result = check_subprocess_encoding(tmp_path)

    assert [(item["path"], item["line"]) for item in result["findings"]] == [("aliases.py", 3)]


def test_native_subprocess_encoding_scanner_requires_explicit_true_text_mode(tmp_path):
    (tmp_path / "false.py").write_text(
        "import subprocess\nsubprocess.run([\"tool\"], text=False)\nsubprocess.run([\"tool\"], text=mode)\n",
        encoding="utf-8",
    )

    result = check_subprocess_encoding(tmp_path)

    assert result["findings"] == []
