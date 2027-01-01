from __future__ import annotations

from pathlib import Path

from aletheore.council.marks import VerifiedMarks


def test_verified_marks_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "marks.json"
    marks = VerifiedMarks(path)
    assert marks.status("alice", ["d1"]) == "none"
    marks.mark("alice", "d1")
    assert VerifiedMarks(path).status("alice", ["d1"]) == "compared"
    assert VerifiedMarks(path).status("alice", ["d2"]) == "changed"


def test_verified_marks_handles_non_dict_json(tmp_path: Path) -> None:
    path = tmp_path / "marks.json"
    for payload in ("[]", '"text"', "123", "null"):
        path.write_text(payload, encoding="utf-8")
        marks = VerifiedMarks(path)
        assert marks.status("alice", ["d1"]) == "none"
        marks.mark("alice", "d1")
        assert marks.status("alice", ["d1"]) == "compared"


def test_verified_marks_filters_non_list_entries(tmp_path: Path) -> None:
    path = tmp_path / "marks.json"
    path.write_text('{"alice": null, "bob": "dev1", "carol": ["d1", 2]}', encoding="utf-8")
    marks = VerifiedMarks(path)
    assert marks.status("alice", ["d1"]) == "none"
    assert marks.status("bob", ["d"]) == "none"
    assert marks.status("carol", ["d1"]) == "compared"
