from pathlib import Path
import shutil

from aletheore.static_analysis.linear_membership_scanner import check_linear_membership
import aletheore.static_analysis as static_analysis_module


def test_native_linear_membership_scanner_matches_existing_python_js_and_ts_fixtures(tmp_path):
    fixture_dir = Path(__file__).parent / "fixtures" / "semgrep" / "linear-membership-in-loop"
    for filename in ("python.py", "javascript.js", "typescript.ts"):
        shutil.copyfile(fixture_dir / filename, tmp_path / filename)

    result = check_linear_membership(tmp_path)

    assert result["tools_skipped"] == []
    assert {(item["path"], item["line"]) for item in result["findings"]} == {
        ("python.py", 5),
        ("javascript.js", 2),
        ("typescript.ts", 2),
    }


def test_native_linear_membership_scanner_ignores_untyped_python_and_set_lookups(tmp_path):
    (tmp_path / "worker.py").write_text(
        "for item in incoming:\n"
        "    if item in unknown_values: pass\n"
        "typed_set: set[str] = set()\n"
        "for item in incoming:\n"
        "    if item in typed_set: pass\n",
        encoding="utf-8",
    )
    (tmp_path / "worker.js").write_text(
        "const values = new Set(existingValues);\n"
        "for (const candidate of candidates) {\n"
        "  if (values.has(candidate)) matches.push(candidate);\n"
        "}\n",
        encoding="utf-8",
    )

    assert check_linear_membership(tmp_path)["findings"] == []


def test_native_membership_finding_corroborates_matching_semgrep_rule():
    from aletheore.static_analysis import _deduplicate_native_rule_candidates

    native = {
        "tool": "aletheore_linear_membership", "rule_id": "python-linear-membership-in-loop",
        "path": "worker.py", "line": 6, "category": "performance", "confidence": "LOW",
    }
    semgrep = {
        "tool": "semgrep", "rule_id": "python-linear-membership-in-loop",
        "path": "worker.py", "line": 6, "category": "performance", "confidence": "LOW",
    }

    finding, = _deduplicate_native_rule_candidates([semgrep, native])

    assert finding["tool"] == "aletheore_linear_membership"
    assert finding["corroborating_evidence"][0]["tool"] == "semgrep"


def test_native_linear_membership_scanner_is_wired_into_scan_orchestration(tmp_path, monkeypatch):
    (tmp_path / "worker.py").write_text(
        "def find(candidates, existing_values):\n"
        "    existing_values: list[str]\n"
        "    for candidate in candidates:\n"
        "        if candidate in existing_values: pass\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        static_analysis_module,
        "_SCANNERS",
        (("linear_membership", check_linear_membership),),
    )
    monkeypatch.setattr(static_analysis_module, "_OPTIONAL_SCANNERS", ())

    result = static_analysis_module.check_static_analysis(tmp_path)

    assert result["tools_run"] == ["linear_membership"]
    finding, = result["findings"]
    assert finding["tool"] == "aletheore_linear_membership"
    assert finding["line"] == 4
