from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from validate_questions import check_pointer, validate


def test_check_pointer_accepts_valid_ranges_and_utf8(tmp_path: Path):
    target = tmp_path / "src" / "app.py"
    target.parent.mkdir(parents=True)
    target.write_text("# — header —\ndef run():\n    return 1\n", encoding="utf-8")

    assert check_pointer(tmp_path, "src/app.py:1,2-3") is None
    assert check_pointer(tmp_path, "src/app.py:2 ; src/app.py:3") is None


def test_check_pointer_reports_malformed_and_out_of_range_lines(tmp_path: Path):
    target = tmp_path / "a.py"
    target.write_text("one\ntwo\n", encoding="utf-8")

    assert "cannot parse line range" in (check_pointer(tmp_path, "a.py:-5") or "")
    assert "cannot parse line range" in (check_pointer(tmp_path, "a.py:1-") or "")
    assert "outside the file" in (check_pointer(tmp_path, "a.py:3") or "")
    assert "outside the file" in (check_pointer(tmp_path, "a.py:2-1") or "")
    assert "no such file" in (check_pointer(tmp_path, "missing.py:1") or "")


def test_validate_and_cli_handle_utf8_questions_cleanly(tmp_path: Path):
    src = tmp_path / "mod.py"
    src.write_text("x = 'café — ok'\n", encoding="utf-8")
    qfile = tmp_path / "questions.json"
    questions = [
        {
            "id": "q-1",
            "kind": "behavior",
            "difficulty": "easy",
            "question": "What does x hold — value?",
            "gold_facts": [{"fact": "x holds café — ok", "evidence": "mod.py:1"}],
            "files_needed": ["mod.py"],
            "repo": "demo",
            "verified": True,
        }
    ]
    qfile.write_text(json.dumps(questions, ensure_ascii=False), encoding="utf-8")

    assert validate(questions, tmp_path) == []
    script = Path(__file__).resolve().parent / "validate_questions.py"
    proc = subprocess.run(
        [sys.executable, str(script), str(qfile), "--root", str(tmp_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "0 problems" in proc.stdout
