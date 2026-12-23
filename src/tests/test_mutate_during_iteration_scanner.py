from pathlib import Path

from aletheore.static_analysis.mutate_during_iteration_scanner import check_mutate_during_iteration


def test_native_mutation_scanner_finds_live_dict_and_set_changes(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "semgrep" / "container-mutation" / "python-positive.py"
    (tmp_path / "positive.py").write_bytes(fixture.read_bytes())

    result = check_mutate_during_iteration(tmp_path)

    assert result["checked"] is True
    assert result["tools_skipped"] == []
    assert [(finding["line"], finding["rule_id"]) for finding in result["findings"]] == [
        (3, "python-container-structurally-mutated-during-iteration"),
        (8, "python-container-structurally-mutated-during-iteration"),
        (13, "python-container-structurally-mutated-during-iteration"),
        (18, "python-container-structurally-mutated-during-iteration"),
    ]


def test_native_mutation_scanner_tracks_simple_container_aliases_and_views(tmp_path):
    (tmp_path / "aliases.py").write_text(
        """def remove_through_alias(mapping):
    alias = mapping
    for key in alias.keys():
        mapping.pop(key)

def delete_through_view(mapping):
    view = mapping.items()
    for key, value in view:
        del mapping[key]
""",
        encoding="utf-8",
    )

    result = check_mutate_during_iteration(tmp_path)

    assert [finding["line"] for finding in result["findings"]] == [4, 9]


def test_native_mutation_scanner_leaves_safe_controls_quiet(tmp_path):
    (tmp_path / "controls.py").write_text(
        """def safe(mapping, unrelated):
    for key in mapping:
        mapping[key] = mapping[key] + 1
        unrelated.pop(key, None)

def snapshot(mapping):
    for key in list(mapping):
        mapping.pop(key)

def overwritten_alias(mapping, other):
    alias = mapping
    alias = other
    for key in alias:
        mapping.pop(key)
""",
        encoding="utf-8",
    )

    assert check_mutate_during_iteration(tmp_path)["findings"] == []


def test_native_mutation_scanner_does_not_cross_nested_function_scope(tmp_path):
    (tmp_path / "nested.py").write_text(
        """def outer(mapping):
    def inner(other):
        for key in other:
            mapping.pop(key)
""",
        encoding="utf-8",
    )

    assert check_mutate_during_iteration(tmp_path)["findings"] == []


def test_native_mutation_scanner_and_semgrep_same_site_merge():
    from aletheore.static_analysis import _deduplicate_native_rule_candidates

    native = {
        "tool": "aletheore_mutate_during_iteration",
        "rule_id": "python-container-structurally-mutated-during-iteration",
        "path": "worker.py", "line": 10, "category": "correctness", "confidence": "MEDIUM",
    }
    semgrep = {**native, "tool": "semgrep"}

    finding, = _deduplicate_native_rule_candidates([semgrep, native])

    assert finding["tool"] == "aletheore_mutate_during_iteration"
    assert finding["corroborating_evidence"] == [{
        "tool": "semgrep", "rule_id": "python-container-structurally-mutated-during-iteration", "confidence": "MEDIUM",
    }]


def test_native_mutation_scanner_runs_in_main_static_analysis(tmp_path, monkeypatch):
    import aletheore.static_analysis as static_analysis

    (tmp_path / "worker.py").write_text("def f(values):\n    for value in values:\n        values.add(value)\n", encoding="utf-8")
    monkeypatch.setattr(static_analysis, "_SCANNERS", (("mutate_during_iteration", check_mutate_during_iteration),))
    monkeypatch.setattr(static_analysis, "_OPTIONAL_SCANNERS", ())

    result = static_analysis.check_static_analysis(tmp_path)

    finding, = result["findings"]
    assert "mutate_during_iteration" in result["tools_run"]
    assert finding["tool"] == "aletheore_mutate_during_iteration"


def test_native_mutation_scanner_reuses_cached_unchanged_file_results(tmp_path, monkeypatch):
    import aletheore.static_analysis.mutate_during_iteration_scanner as scanner

    (tmp_path / ".aletheore").mkdir()
    (tmp_path / "worker.py").write_text(
        "def f(values):\n    for value in values:\n        values.add(value)\n",
        encoding="utf-8",
    )
    original = scanner._analyze
    analyzed = []

    def count_analyze(path, relative):
        analyzed.append(relative)
        return original(path, relative)

    monkeypatch.setattr(scanner, "_analyze", count_analyze)

    first = scanner.check_mutate_during_iteration(tmp_path)
    second = scanner.check_mutate_during_iteration(tmp_path)

    assert first["findings"] == second["findings"]
    assert analyzed == ["worker.py"]


def test_native_mutation_scanner_reanalyzes_a_changed_cached_file(tmp_path, monkeypatch):
    import aletheore.static_analysis.mutate_during_iteration_scanner as scanner

    (tmp_path / ".aletheore").mkdir()
    target = tmp_path / "worker.py"
    target.write_text("def f(values):\n    for value in values:\n        print(value)\n", encoding="utf-8")
    original = scanner._analyze
    analyzed = []

    def count_analyze(path, relative):
        analyzed.append(relative)
        return original(path, relative)

    monkeypatch.setattr(scanner, "_analyze", count_analyze)
    first = scanner.check_mutate_during_iteration(tmp_path)
    target.write_text("def f(values):\n    for value in values:\n        values.add(value)\n", encoding="utf-8")
    second = scanner.check_mutate_during_iteration(tmp_path)

    assert first["findings"] == []
    assert [finding["line"] for finding in second["findings"]] == [3]
    assert analyzed == ["worker.py", "worker.py"]

