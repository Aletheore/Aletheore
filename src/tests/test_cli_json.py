"""`--json` on dependents, tests-for, usages, cycles and locate.

Two things are pinned here: the flag prints the structured answer the text report renders from, and
the text mode is unchanged by its presence (the report functions keep their own renderer).
"""

import json
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from aletheore.cli import app
from aletheore.code_locator import locate_data, locate_result
from aletheore.cycles import cycles_data, cycles_report
from aletheore.dependents import dependents_data as dep_data, dependents_report as dep_report
from aletheore.tests_for import tests_for_data as tf_data, tests_for_report as tf_report
from aletheore.usages import usages_data as us_data, usages_report as us_report


def _ev(graph: dict[str, list[str]], unparseable: int = 0) -> dict:
    return {
        "scanned_at": "2999-01-01T00:00:00+00:00",
        "repository": {
            "modules": [{"path": p, "language": "python", "imported_by": by, "imports": []} for p, by in graph.items()],
            "unparseable_files": ["x"] * unparseable,
        },
    }


# a <- b <- c <- d ; a <- e
GRAPH = {"a.py": ["b.py", "e.py"], "b.py": ["c.py"], "c.py": ["d.py"], "d.py": [], "e.py": []}


def _invoke(*args: str, evidence: dict):
    with patch("aletheore.cli.load_evidence", return_value=evidence):
        return CliRunner().invoke(app, list(args))


def test_dependents_json_is_the_data_the_text_report_renders(tmp_path: Path):
    ev = _ev(GRAPH, unparseable=2)
    res = _invoke("dependents", "a.py", str(tmp_path), "--exclude", "d.py", "--json", evidence=ev)
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload == dep_data(ev, tmp_path, "a.py", ["d.py"])
    assert payload["target"] == "a.py" and payload["unit"] == "file"
    assert payload["dependents"] == ["b.py", "c.py", "e.py"]
    assert payload["count"] == 3 and payload["left_out"] == 1
    assert payload["direct"] == ["b.py", "e.py"] and payload["transitive_only"] == 2
    assert payload["coverage"]["language"] == "python" and payload["coverage"]["unparseable"] == 2


def test_dependents_json_packages_mode_groups_by_directory(tmp_path: Path):
    ev = _ev({"pkg/a.py": ["pkg/b.py", "other/x.py"], "pkg/b.py": [], "other/x.py": []})
    payload = json.loads(_invoke("dependents", "pkg/a.py", str(tmp_path), "--packages", "--json", evidence=ev).output)
    assert payload["packages"] == ["other", "pkg"] and payload["dependents"] == [] and payload["count"] == 2


def test_tests_for_json_keeps_the_two_confidence_tiers(tmp_path: Path):
    ev = _ev({"pkg/a.py": ["test_a.py", "helper.py"], "test_a.py": [], "helper.py": []})
    payload = json.loads(_invoke("tests-for", "pkg/a.py", str(tmp_path), "--json", evidence=ev).output)
    assert payload == tf_data(ev, tmp_path, "pkg/a.py")
    assert payload["likely"] == ["test_a.py"] and payload["transitive_only"] == []
    assert payload["signals"]["direct_imports"] == 1 and payload["all"] == ["test_a.py"]


def test_usages_json_lists_definitions_and_hits(tmp_path: Path):
    (tmp_path / "mod.py").write_text("def helper():\n    return 1\n")
    (tmp_path / "use.py").write_text("value = helper()\n")
    ev = {
        "scanned_at": "2999-01-01T00:00:00+00:00",
        "repository": {
            "modules": [
                {
                    "path": "mod.py",
                    "language": "python",
                    "imported_by": [],
                    "symbols": {"functions": [{"name": "helper", "start_line": 1, "end_line": 2}]},
                },
                {"path": "use.py", "language": "python", "imported_by": []},
            ],
            "unparseable_files": [],
        },
    }
    payload = json.loads(_invoke("usages", "helper", str(tmp_path), "--json", evidence=ev).output)
    assert payload == us_data(ev, tmp_path, "helper")
    assert payload["definitions"] == [{"path": "mod.py", "line": 1, "kind": "function"}]
    assert payload["usages"] == [{"path": "use.py", "line": 1, "text": "value = helper()"}]
    assert payload["total"] == 1 and payload["truncated"] == 0 and payload["search"] == "evidence"


def test_json_flag_does_not_change_the_text_report(tmp_path: Path):
    ev = _ev(GRAPH)
    plain = _invoke("dependents", "a.py", str(tmp_path), evidence=ev)
    assert plain.exit_code == 0
    assert plain.output.strip() == dep_report(ev, tmp_path, "a.py")
    assert tf_report(ev, tmp_path, "a.py").startswith("No test file imports a.py")
    assert "No test file imports a.py" in _invoke("tests-for", "a.py", str(tmp_path), evidence=ev).output


def test_json_error_still_exits_nonzero_without_payload(tmp_path: Path):
    res = _invoke("dependents", "nope.py", str(tmp_path), "--json", evidence=_ev(GRAPH))
    assert res.exit_code == 1 and "error:" in res.output and not res.output.strip().startswith("{")
    res = _invoke("usages", "nope", str(tmp_path), "--json", evidence=_ev(GRAPH))
    assert res.exit_code == 1 and "error:" in res.output


def _cycle_ev(scanned_at: str = "2999-01-01T00:00:00+00:00") -> dict:
    mods = {"pkg/a.py": ["pkg/b.py"], "pkg/b.py": ["other/c.py"], "other/c.py": ["pkg/a.py"], "pkg/d.py": []}
    return {
        "scanned_at": scanned_at,
        "repository": {"modules": [{"path": p, "language": "python", "imports": i} for p, i in mods.items()]},
    }


def test_cycles_json_is_the_data_the_text_report_describes(tmp_path: Path):
    ev = _cycle_ev()
    res = _invoke("cycles", str(tmp_path), "--json", evidence=ev)
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload == cycles_data(ev, tmp_path)
    assert payload["cycles"] == [["other/c.py", "pkg/a.py", "pkg/b.py"]] and payload["count"] == 1
    assert payload["count"] == len(payload["cycles"]) + payload["truncated"] and "repo_count" not in payload
    assert payload["example_chains"] == [["other/c.py", "pkg/a.py", "pkg/b.py", "other/c.py"]]
    text = cycles_report(ev, tmp_path)
    assert ", ".join(payload["cycles"][0]) in text
    assert " -> ".join(payload["example_chains"][0]) in text
    assert f"{payload['coverage']['modules']} modules considered" in text


def test_cycles_json_without_a_cycle_is_empty_not_an_error(tmp_path: Path):
    ev = _ev({"a.py": [], "b.py": []})
    for m in ev["repository"]["modules"]:
        m["imports"] = []
    res = _invoke("cycles", str(tmp_path), "--json", evidence=ev)
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload["cycles"] == [] and payload["example_chains"] == [] and payload["count"] == 0
    assert payload["count"] == len(payload["cycles"]) + payload["truncated"]
    assert payload["freshness"] == "fresh" and "No circular import" in cycles_report(ev, tmp_path)


def test_cycles_json_carries_coverage_and_staleness(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("x")
    payload = json.loads(_invoke("cycles", str(tmp_path), "--json", evidence=_cycle_ev("2000-01-01T00:00:00+00:00")).output)
    assert payload["freshness"] == "stale" and "pkg/a.py" in payload["changed_since_scan"]
    assert payload["coverage"]["static_imports_only"] is True and payload["coverage"]["not_tracked"]
    ev = _cycle_ev()
    del ev["scanned_at"]
    payload = json.loads(_invoke("cycles", str(tmp_path), "--json", evidence=ev).output)
    assert payload["freshness"] == "unknown" and payload["changed_since_scan"] is None


def test_cycles_json_honours_scope_flags(tmp_path: Path):
    ev = _cycle_ev()
    payload = json.loads(_invoke("cycles", str(tmp_path), "--under", "pkg", "--json", evidence=ev).output)
    assert payload["in_scope"] == ["pkg/a.py", "pkg/b.py"]
    assert payload["cycles"] == [["other/c.py", "pkg/a.py", "pkg/b.py"]]
    assert payload["count"] == len(payload["cycles"]) + payload["truncated"] == 1 and payload["repo_count"] == 1
    out = json.loads(_invoke("cycles", str(tmp_path), "--exclude", "pkg", "--exclude", "other", "--json", evidence=ev).output)
    assert out["cycles"] == [] and out["count"] == 0 and out["truncated"] == 0 and out["repo_count"] == 1


def test_cycles_json_counts_groups_past_the_display_cap(tmp_path: Path, monkeypatch):
    import aletheore.cycles as cycles_mod

    monkeypatch.setattr(cycles_mod, "CYCLES_MAX_GROUPS", 1)
    mods = {"a.py": ["b.py"], "b.py": ["a.py"], "c.py": ["d.py"], "d.py": ["c.py"]}
    ev = {
        "scanned_at": "2999-01-01T00:00:00+00:00",
        "repository": {"modules": [{"path": p, "language": "python", "imports": i} for p, i in mods.items()]},
    }
    payload = json.loads(_invoke("cycles", str(tmp_path), "--json", evidence=ev).output)
    assert payload["count"] == 2 and len(payload["cycles"]) == 1 and payload["truncated"] == 1
    assert payload["count"] == len(payload["cycles"]) + payload["truncated"]
    assert "2 circular dependency group(s) found (showing first 1)" in cycles_mod.cycles_report(ev, tmp_path)


def test_cycles_text_output_is_unchanged_by_the_json_option(tmp_path: Path):
    ev = _cycle_ev()
    plain = _invoke("cycles", str(tmp_path), evidence=ev)
    assert plain.exit_code == 0 and plain.output.strip() == cycles_report(ev, tmp_path)


def _locate_ev(tmp_path: Path, body_lines: int = 1, scanned_at: str = "2999-01-01T00:00:00+00:00") -> dict:
    (tmp_path / "mod.py").write_text("def helper():\n" + "    x = 1\n" * body_lines)
    function = {"name": "helper", "start_line": 1, "end_line": body_lines + 1}
    return {
        "scanned_at": scanned_at,
        "repository": {"modules": [{"path": "mod.py", "language": "python", "symbols": {"functions": [function]}}]},
    }


def test_locate_json_lists_the_matches_the_text_report_shows(tmp_path: Path):
    ev = _locate_ev(tmp_path)
    res = _invoke("locate", "helper", str(tmp_path), "--json", evidence=ev)
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload == locate_data(ev, tmp_path, "helper")
    assert payload["matches"] == [
        {
            "path": "mod.py",
            "name": "helper",
            "kind": "function",
            "start_line": 1,
            "end_line": 2,
            "source": "def helper():\n    x = 1",
            "lines_omitted": 0,
        }
    ]
    assert payload["truncated"] is False and payload["changed_since_scan"] == []
    assert "mod.py::helper L1-2\ndef helper():\n    x = 1" == locate_result(ev, tmp_path, "helper")[0]


def test_locate_json_without_a_match_is_empty_and_exits_nonzero(tmp_path: Path):
    res = _invoke("locate", "nope", str(tmp_path), "--json", evidence=_locate_ev(tmp_path))
    assert res.exit_code == 1
    assert json.loads(res.output) == {"query": "nope", "matches": [], "truncated": False, "changed_since_scan": []}


def test_locate_json_says_when_source_is_cut_or_stale(tmp_path: Path):
    ev = _locate_ev(tmp_path, body_lines=49, scanned_at="2000-01-01T00:00:00+00:00")
    payload = json.loads(_invoke("locate", "helper", str(tmp_path), "--json", evidence=ev).output)
    assert payload["matches"][0]["lines_omitted"] == 10
    assert len(payload["matches"][0]["source"].splitlines()) == 40
    assert payload["changed_since_scan"] == ["mod.py"]
    text = locate_result(ev, tmp_path, "helper")[0]
    assert "... (10 more lines;" in text and "mod.py changed since the last scan" in text


def test_locate_text_output_is_unchanged_by_the_json_option(tmp_path: Path):
    ev = _locate_ev(tmp_path)
    plain = _invoke("locate", "helper", str(tmp_path), evidence=ev)
    assert plain.exit_code == 0 and plain.output.strip() == locate_result(ev, tmp_path, "helper")[0]
    missing = _invoke("locate", "nope", str(tmp_path), evidence=ev)
    assert missing.exit_code == 1 and "no match for 'nope'" in missing.output
