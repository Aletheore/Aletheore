import json

import pytest
from typer.testing import CliRunner

from aletheore.cli import app
from tests.test_change_impact import FILES, project  # noqa: F401  (module-scoped real repo + scan)

runner = CliRunner()


@pytest.fixture(scope="module")
def scanned(project):  # noqa: F811
    repo, _evidence = project
    result = runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities", "--no-check-licenses"])
    assert result.exit_code == 0, result.output
    return repo


def test_impact_for_a_symbol_prints_callers_endpoint_risk_and_limits(scanned):
    out = runner.invoke(app, ["impact", "app/svc.py:total", "--path", str(scanned)])

    assert out.exit_code == 0, out.output
    assert "app/main.py:get_order" in out.output and "GET /orders/<int:oid>" in out.output
    assert "tests/test_svc.py" in out.output
    assert "risk: medium (file risk 0.70 in app/svc.py)" in out.output
    assert "note: 1 changed or reached symbols have no test reaching them" in out.output
    assert "behaviour change is not inferred" in out.output


def test_impact_diff_reads_the_working_tree(scanned):
    (scanned / "app/svc.py").write_text(FILES["app/svc.py"].replace("return oid * 2", "return oid * 3"), encoding="utf-8")
    try:
        out = runner.invoke(app, ["impact", "--diff", "--path", str(scanned)])
    finally:
        (scanned / "app/svc.py").write_text(FILES["app/svc.py"], encoding="utf-8")

    assert out.exit_code == 0, out.output
    assert "modified" in out.output and "total" in out.output and "app/main.py:get_order" in out.output


def test_impact_json_is_valid_json_with_the_documented_sections(scanned):
    out = runner.invoke(app, ["impact", "app/svc.py:total", "--json", "--path", str(scanned)])

    assert out.exit_code == 0, out.output
    data = json.loads(out.stdout)
    assert set(data) >= {"changed", "callers", "importers", "endpoints", "tests", "signature_changes", "risk", "coverage", "limits"}


def test_impact_depth_and_limit_options_reach_the_walk(scanned):
    out = runner.invoke(app, ["impact", "app/svc.py:total", "--limit", "1", "--json", "--path", str(scanned)])

    data = json.loads(out.stdout)
    assert len(data["callers"]["callers"]) == 1 and data["callers"]["truncated"] is True


def test_impact_exits_1_with_no_scan(tmp_path):
    out = runner.invoke(app, ["impact", "a.py", "--path", str(tmp_path)])

    assert out.exit_code == 1


def test_impact_exits_1_for_an_unknown_target(scanned):
    out = runner.invoke(app, ["impact", "app/nope.py", "--path", str(scanned)])

    assert out.exit_code == 1 and "app/nope.py" in out.output


def test_impact_exits_1_for_a_ref_that_looks_like_a_git_option(scanned):
    out = runner.invoke(app, ["impact", "--diff", "--base", "--output=x", "--path", str(scanned)])

    assert out.exit_code == 1


def test_impact_exits_1_with_neither_a_target_nor_a_diff_and_with_both(scanned):
    assert runner.invoke(app, ["impact", "--path", str(scanned)]).exit_code == 1
    assert runner.invoke(app, ["impact", "app/svc.py", "--diff", "--path", str(scanned)]).exit_code == 1


def test_impact_is_listed_in_the_command_groups():
    from aletheore import cli

    assert "impact" in [name for _group, names in cli._COMMAND_GROUPS for name in names]


def test_impact_candidates_option_caps_or_lifts_the_candidate_list(scanned):
    capped = json.loads(runner.invoke(app, ["impact", "app/svc.py", "--candidates", "1", "--json", "--path", str(scanned)]).stdout)
    everything = json.loads(runner.invoke(app, ["impact", "app/svc.py", "--candidates", "0", "--json", "--path", str(scanned)]).stdout)

    assert len(capped["tests"]["candidates"]) <= 1
    assert len(everything["tests"]["candidates"]) == everything["tests"]["candidates_total"]


def test_a_coverage_warning_is_printed_once_in_the_text_report(scanned, capsys):
    import copy

    from aletheore.change_impact import change_impact
    from aletheore.cli import _print_impact
    from aletheore.evidence import load_evidence

    evidence = copy.deepcopy(load_evidence(scanned))
    evidence["repository"]["call_graph"]["stats"]["by_language"]["python"] = {"call_sites": 100, "edges": 20, "external": 0, "unresolved": 80}
    result = change_impact(evidence, scanned, targets=["app/svc.py:total"])

    _print_impact(result)

    assert capsys.readouterr().out.count("only 20% of call sites resolved") == 1


def test_the_printed_risk_line_carries_the_raw_file_risk_score(capsys):
    from aletheore.cli import _print_impact
    result = {"changed": [], "callers": {"total_found": 0, "depth_reached": 0, "depth_capped": False, "truncated": False, "callers": []},
              "importers": [], "endpoints": [], "tests": {"by_call_path": [], "candidates": [], "candidates_total": 0, "untested": []},
              "signature_changes": [], "limits": [],
              "risk": {"level": "medium", "file_risk": {"file": "a.py", "score": 0.72}, "reasons": [], "notes": [],
                       "change_size": {"lines_added": 42, "band": "large", "later_traced_fix_rate": 0.172}}}
    _print_impact(result)
    out = capsys.readouterr().out

    assert "risk: medium (file risk 0.72 in a.py)" in out
    assert "change size: large, 42 lines added (about 17% of such changes had a later fix rewrite those lines)" in out
