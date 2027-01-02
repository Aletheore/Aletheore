import json
import subprocess
from pathlib import Path

import pytest

from aletheore.change_impact import ImpactError, change_impact
from aletheore.diff_symbols import git_changes
from aletheore.evidence import scan_repository

FILES = {
    "app/main.py": (
        "from flask import Flask\nfrom app.billing import Billing\nfrom app.svc import decorated, total\n\napp = Flask(__name__)\n\n\n"
        "@app.get('/orders/<int:oid>')\ndef get_order(oid):\n    return {'total': total(oid)}\n\n\n"
        "@app.get('/decorated')\ndef get_decorated():\n    return {'v': decorated(1)}\n\n\n"
        "@app.get('/charge')\ndef charge():\n    b = Billing()\n    return {'ok': b.apply(5)}\n"
    ),
    "app/svc.py": (
        "import functools\n\n\ndef logged(fn):\n    @functools.wraps(fn)\n    def wrapper(*a, **k):\n        return fn(*a, **k)\n    return wrapper\n\n\n"
        "def total(oid):\n    return oid * 2\n\n\ndef helper(x):\n    return x\n\n\n@logged\ndef decorated(x):\n    return x\n"
    ),
    "app/billing.py": "class Billing:\n    def apply(self, amount):\n        return amount\n",
    "app/cli.py": "from app.svc import helper\n\n\ndef run():\n    return 1\n",
    "tests/test_svc.py": "from app.svc import total\n\n\ndef test_total():\n    assert total(2) == 4\n",
}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                          capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    repo = tmp_path_factory.mktemp("impact")
    for rel, text in FILES.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "one")
    evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False, scan_git_history=False)
    return repo, evidence


def _names(result):
    return {(c["file"], c["symbol"]): c for c in result["callers"]["callers"]}


def test_symbol_target_lists_the_endpoint_and_the_test(project):
    repo, evidence = project

    result = change_impact(evidence, repo, targets=["app/svc.py:total"])

    callers = _names(result)
    assert ("app/main.py", "get_order") in callers and callers[("app/main.py", "get_order")]["depth"] == 1
    assert ("tests/test_svc.py", "test_total") in callers
    assert [(e["method"], e["handler"], e["via"]) for e in result["endpoints"]] == [("GET", "get_order", "caller")]
    assert [t["file"] for t in result["tests"]["by_call_path"]] == ["tests/test_svc.py"]
    assert {u["symbol"] for u in result["tests"]["untested"]} == {"get_order"}  # total has a test; its endpoint caller has none
    assert result["risk"]["level"] == "medium" and result["risk"]["file_risk"] == {"file": "app/svc.py", "score": 0.7}  # the fixture's churned file
    assert any("no test reaching them" in note for note in result["risk"]["notes"])  # an untested caller is a note, not a level


def test_a_decorated_function_is_found_on_a_real_scan(project):
    repo, evidence = project

    result = change_impact(evidence, repo, targets=["app/svc.py:decorated"])

    assert ("app/main.py", "get_decorated") in _names(result)  # the scan's start_line is the decorator, the graph's is the def line


def test_a_method_called_through_a_typed_variable_is_found_on_a_real_scan(project):
    repo, evidence = project

    result = change_impact(evidence, repo, targets=["app/billing.py:Billing.apply"])

    callers = _names(result)
    assert ("app/main.py", "charge") in callers
    assert callers[("app/main.py", "charge")]["confidence"] in ("resolved", "inferred")


def test_file_target_lists_importers_not_reached_by_a_call(project):
    repo, evidence = project

    result = change_impact(evidence, repo, targets=["app/svc.py"])

    assert {i["file"] for i in result["importers"]} == {"app/cli.py"}  # imports helper, never calls it
    assert {c["kind"] for c in result["changed"]} >= {"file", "symbol"}


def test_a_function_with_no_call_edges_says_no_callers_known_and_carries_coverage(project):
    repo, evidence = project

    result = change_impact(evidence, repo, targets=["app/svc.py:helper"])

    assert result["callers"]["callers"] == []
    assert any("no callers are known" in line and "helper" in line for line in result["limits"])
    assert result["coverage"]["call_graph_available"] is True and result["coverage"]["edges"] > 0


def test_diff_target_from_real_git_changes_reports_the_modified_symbol_and_its_callers(project, tmp_path):
    repo, evidence = project
    (repo / "app/svc.py").write_text(FILES["app/svc.py"].replace("return oid * 2", "return oid * 3"), encoding="utf-8")
    try:
        result = change_impact(evidence, repo, changes=git_changes(repo, None))
    finally:
        (repo / "app/svc.py").write_text(FILES["app/svc.py"], encoding="utf-8")

    assert [(c["kind"], c["symbol"]) for c in result["changed"] if c["file"] == "app/svc.py"] == [("modified", "total")]
    assert ("app/main.py", "get_order") in _names(result)
    assert result["lines_added"] == 1 and result["risk"]["change_size"]["band"] == "small"  # one line edited


def test_a_symbol_target_has_no_lines_added(project):
    _repo, evidence = project
    result = change_impact(evidence, project[0], targets=["app/svc.py:total"])

    assert result["lines_added"] is None and result["risk"]["change_size"] is None


def test_a_diff_with_an_incompatible_signature_is_high_risk(project):
    repo, evidence = project
    (repo / "app/svc.py").write_text(FILES["app/svc.py"].replace("def total(oid):", "def total(oid, extra):"), encoding="utf-8")
    try:
        result = change_impact(evidence, repo, changes=git_changes(repo, None))
    finally:
        (repo / "app/svc.py").write_text(FILES["app/svc.py"], encoding="utf-8")

    assert [s["function"] for s in result["signature_changes"]] == ["total"]
    assert result["risk"]["level"] == "high"


def test_a_stale_scan_adds_a_warning_and_a_limits_entry(project):
    repo, evidence = project
    stale = {k: v for k, v in evidence.items() if k != "scan_state"}
    (repo / "app/svc.py").write_text(FILES["app/svc.py"].replace("return oid * 2", "return oid * 3"), encoding="utf-8")
    try:
        result = change_impact(stale, repo, changes=git_changes(repo, None))
    finally:
        (repo / "app/svc.py").write_text(FILES["app/svc.py"], encoding="utf-8")

    assert any("aletheore scan" in line for line in result["limits"])
    assert [c["kind"] for c in result["changed"] if c["file"] == "app/svc.py"] == ["file"]  # no guessed symbols


def test_an_empty_diff_returns_a_clear_message_not_an_error(project):
    repo, evidence = project

    result = change_impact(evidence, repo, changes=[])

    assert "no changed source files" in result["message"]
    assert result["changed"] == [] and result["callers"]["callers"] == [] and result["limits"]


def test_neither_or_both_inputs_raise_impact_error(project):
    repo, evidence = project

    with pytest.raises(ImpactError):
        change_impact(evidence, repo)
    with pytest.raises(ImpactError):
        change_impact(evidence, repo, targets=["app/svc.py"], changes=[])


def test_an_unknown_target_raises_impact_error_naming_it(project):
    repo, evidence = project

    with pytest.raises(ImpactError, match="app/nope.py"):
        change_impact(evidence, repo, targets=["app/nope.py"])


def test_the_result_is_json_serialisable_and_limits_always_says_behaviour_is_not_inferred(project):
    repo, evidence = project

    result = change_impact(evidence, repo, targets=["app/svc.py:total"])

    json.dumps(result)
    assert any("behaviour change is not inferred" in line for line in result["limits"])
    assert set(result) >= {"changed", "callers", "importers", "endpoints", "tests", "signature_changes", "risk", "coverage", "limits"}


def test_a_capped_walk_says_so_in_limits(project):
    repo, evidence = project

    result = change_impact(evidence, repo, targets=["app/svc.py:total"], limit=1)

    assert result["callers"]["truncated"] is True and any("cut to 1" in line for line in result["limits"])


def test_a_cut_candidate_list_says_so_in_limits_and_the_total_stays_exact(project):
    import copy

    repo, evidence = project
    ev = copy.deepcopy(evidence)
    extra = [f"tests/test_extra_{i}.py" for i in range(5)]
    ev["repository"]["modules"].extend({"path": p, "imports": ["app/svc.py"], "imported_by": [], "symbols": {"functions": [], "classes": []}} for p in extra)
    next(m for m in ev["repository"]["modules"] if m["path"] == "app/svc.py")["imported_by"].extend(extra)

    result = change_impact(ev, repo, targets=["app/svc.py:total"], candidate_limit=2)

    assert len(result["tests"]["candidates"]) == 2 and result["tests"]["candidates_total"] == 5
    assert any("3 more candidate tests" in line for line in result["limits"])


def test_change_impact_keeps_observed_trace_edges_separate_from_static_callers(project):
    repo, evidence = project
    trace_path = repo / ".aletheore" / "otel-traces.json"
    trace_path.parent.mkdir(exist_ok=True)
    trace_path.write_text(json.dumps({"schema_version": 1, "observed_call_edges": [
        {"from": {"file": "app/main.py", "symbol": "get_order"},
         "to": {"file": "app/svc.py", "symbol": "total"}, "spans": 4,
         "edge_kind": "OBSERVED_CALLS", "evidence_type": "observed", "source": "otlp"},
        {"from": {"file": "other.py", "symbol": "unrelated"},
         "to": {"file": "x.py", "symbol": "elsewhere"}, "spans": 1,
         "edge_kind": "OBSERVED_CALLS", "evidence_type": "observed", "source": "otlp"},
    ]}))
    result = change_impact(evidence, repo, targets=["app/svc.py:total"])
    assert len(result["observed_calls"]) == 1
    assert result["observed_calls"][0]["evidence_type"] == "observed"
    assert result["callers"]["callers"]  # Static call graph remains a separate section.


def test_signature_changes_rejects_escaping_path(tmp_path, monkeypatch):
    from aletheore import change_impact as ci
    from aletheore.diff_symbols import FileChange

    victim = tmp_path / "victim.py"
    victim.write_text("original", encoding="utf-8")
    monkeypatch.setattr(ci, "_git_output", lambda repo, *args: "def f(a): pass\n")
    bad = FileChange("../victim.py", None, "modified", [])
    with pytest.raises(ci.ImpactError, match="escapes"):
        ci.signature_changes(tmp_path, [bad], "HEAD")
    assert victim.read_text(encoding="utf-8") == "original"
