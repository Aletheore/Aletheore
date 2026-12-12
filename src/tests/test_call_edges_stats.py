from pathlib import Path

from aletheore.call_edges.query import find_calls
from aletheore.call_edges.store import map_call_graph

PY = "def helper():\n    return 1\n\n\ndef run():\n    return helper() + missing_name()\n"
GO = "package main\n\nfunc helper() int { return 1 }\n\nfunc run() int { return helper() }\n\nfunc main() { run() }\n"


def _repo(tmp_path: Path, files: dict) -> Path:
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def test_by_language_counts_sum_to_the_totals(tmp_path):
    section = map_call_graph(_repo(tmp_path, {"a.py": PY, "go.mod": "module demo\n\ngo 1.21\n", "main.go": GO}))
    stats = section["stats"]

    by = stats["by_language"]
    assert set(by) == {"python", "go"}
    for key in ("call_sites", "edges", "external", "unresolved"):
        assert sum(row[key] for row in by.values()) == stats[key], key
    assert by["python"]["edges"] >= 1 and by["go"]["edges"] >= 1


def test_by_language_lists_only_languages_present(tmp_path):
    section = map_call_graph(_repo(tmp_path, {"a.py": PY}))

    assert list(section["stats"]["by_language"]) == ["python"]


def test_a_failing_extractor_is_listed_in_failed_languages_and_its_partial_counts_stay_attributed(tmp_path, monkeypatch):
    def boom(repo, graph):
        graph.call_sites += 3
        graph.unresolved += 3
        raise RuntimeError("parser bug")

    monkeypatch.setattr("aletheore.call_edges.go.extract_go", boom)
    section = map_call_graph(_repo(tmp_path, {"a.py": PY, "go.mod": "module demo\n\ngo 1.21\n", "main.go": GO}))

    assert section["failed_languages"] == ["go"]
    by = section["stats"]["by_language"]
    assert by["go"]["call_sites"] == 3 and by["go"]["unresolved"] == 3  # kept in the totals, so attributed
    for key in ("call_sites", "edges", "external", "unresolved"):
        assert sum(row[key] for row in by.values()) == section["stats"][key], key


def test_find_calls_note_names_ruby_and_php_as_covered(tmp_path):
    note = find_calls(_repo(tmp_path, {"a.py": PY}), "a.py")["note"]

    assert "Ruby" in note and "PHP" in note
    assert "Ruby, PHP and unresolved" not in note  # the old wording said they were not listed
