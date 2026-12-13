"""Regression tests for the minor findings of the whole-branch review of the architecture map."""

import json
import subprocess

from starlette.testclient import TestClient

from aletheore.dashboard import build_app
from aletheore.map_model import build_map
from tests.test_dashboard import make_repo_with_evidence


def _git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def _mod(path, funcs=(), **extra):
    return {"path": path, "language": "python", "imports": [], "imported_by": [],
            "symbols": {"functions": list(funcs), "classes": []}, **extra}


# ---------------------------------------------------------------- older evidence without line numbers
def test_function_impact_survives_functions_without_line_numbers(tmp_path):
    from aletheore.map_detail import impact

    (tmp_path / "a.py").write_text("def helper():\n    pass\n")
    (tmp_path / "b.py").write_text("from a import helper\nhelper()\n")
    ev = {"repository": {"modules": [_mod("a.py", [{"name": "helper"}]), _mod("b.py")]}}
    got = impact(ev, tmp_path, kind="function", target="helper", direction="breaks")
    assert "b.py" in {c["path"] for c in got["callers"]}          # no crash; without line numbers the definition cannot be excluded


def test_search_skips_entries_without_a_name_or_path():
    from aletheore.map_search import search_map as search

    ev = {"repository": {"modules": [{"language": "python"}, _mod("a/b.py", [{"start_line": 1}, {"name": "run"}])],
                         "dependency_graph": {"edges": []}}}
    assert [h["label"] for h in search(ev, "run")] == ["run"]


def test_overlay_skips_functions_without_line_numbers(tmp_path):
    from aletheore.map_changes import overlay_for_diff

    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t.io")
    _git(repo, "config", "user.name", "t")
    (repo / "x.py").write_text("def f():\n    return 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "checkout", "-qb", "feature")
    (repo / "x.py").write_text("def f():\n    return 2\n")
    _git(repo, "commit", "-qam", "change")
    ev = {"repository": {"modules": [_mod("x.py", [{"name": "f"}])], "dependency_graph": {"edges": []}}}
    assert overlay_for_diff(repo, ev, "main", "feature")["functions"] == {}


# ---------------------------------------------------------------- labels and renames
def test_two_packages_with_the_same_name_get_different_labels():
    mods = [_mod(f"{pkg}/f{i}.py") for pkg in ("apps/web/utils", "libs/utils", "libs/other") for i in range(3)]
    ev = {"repository": {"modules": mods, "dependency_graph": {"edges": []},
                         "monorepo": {"packages": [{"path": "apps/web/utils", "name": "utils"},
                                                   {"path": "libs/utils", "name": "utils"},
                                                   {"path": "libs/other", "name": "other"}]}}}
    names = {n["id"]: n["name"] for n in build_map(ev)["nodes"]}
    assert names["apps/web/utils"] != names["libs/utils"]


def test_a_renamed_and_edited_file_still_lists_its_changed_functions(tmp_path):
    from aletheore.map_changes import overlay_for_diff

    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t.io")
    _git(repo, "config", "user.name", "t")
    body = "".join(f"def f{i}():\n    return {i}\n\n\n" for i in range(8))
    (repo / "old.py").write_text(body)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "checkout", "-qb", "feature")
    _git(repo, "mv", "old.py", "new.py")
    (repo / "new.py").write_text(body.replace("return 3", "return 33"))
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "rename and edit")
    funcs = [{"name": f"f{i}", "start_line": 1 + 4 * i, "end_line": 2 + 4 * i, "params": "()"} for i in range(8)]
    ev = {"repository": {"modules": [_mod("new.py", funcs)], "dependency_graph": {"edges": []}}}
    got = overlay_for_diff(repo, ev, "main", "feature")
    assert got["files"] == {"new.py": "renamed"} and got["functions"] == {"new.py": ["f3"]}


# ---------------------------------------------------------------- response size
def test_function_callers_are_capped_with_a_total(tmp_path, monkeypatch):
    import aletheore.map_detail as detail

    callers = [{"path": f"c{i}.py", "line": 1, "text": "x"} for i in range(500)]
    monkeypatch.setattr(detail, "usage_hits", lambda *a, **k: {"callers": callers, "definitions": [{"path": "a.py"}]})
    ev = {"repository": {"modules": [_mod("a.py", [{"name": "get", "start_line": 1, "end_line": 2}])] + [_mod(f"c{i}.py") for i in range(500)]}}
    got = detail.impact(ev, tmp_path, kind="function", target="get", direction="breaks")
    assert len(got["callers"]) == 200 and got["callers_total"] == 500


def test_findings_route_is_capped_with_a_total(tmp_path, monkeypatch):
    import aletheore.dashboard as dash

    monkeypatch.setattr(dash, "findings_list", lambda ev: [{"kind": "code", "severity": "minor", "title": str(i),
                                                            "path": "a.py", "line": i, "node": None} for i in range(1500)])
    client = TestClient(build_app(make_repo_with_evidence(tmp_path)), base_url="http://127.0.0.1")
    body = client.get("/api/findings").json()
    assert len(body["findings"]) == 1000 and body["total"] == 1500


# ---------------------------------------------------------------- export
def test_export_has_no_dead_links_or_favicon(tmp_path):
    from aletheore.map_export import export_html

    html = export_html(make_repo_with_evidence(tmp_path), tmp_path / "m.html").read_text(encoding="utf-8")
    assert "/classic" not in html and "/favicon.ico" not in html


def test_export_spends_its_source_budget_on_the_hottest_nodes_first():
    from aletheore.map_export import _hottest_first

    nodes = [{"id": "calm", "churn": 0, "secrets": 0}, {"id": "hot", "churn": 9, "secrets": 0},
             {"id": "leaky", "churn": 1, "secrets": 3}]
    assert [n["id"] for n in _hottest_first(nodes)] == ["leaky", "hot", "calm"]


def test_export_never_names_a_scanner_even_when_a_finding_carries_one(tmp_path):
    from aletheore.map_export import export_html

    repo = make_repo_with_evidence(tmp_path)
    air = repo / ".aletheore" / "air.json"
    ev = json.loads(air.read_text())
    ev["security"]["static_analysis"]["findings"] = [
        {"tool": "semgrep", "rule_id": "python.lang.security.audit.exec-detected", "type": "code", "path": "m0.py",
         "line": 3, "severity": "major", "message": "Use of exec detected"}]
    air.write_text(json.dumps(ev))
    html = export_html(repo, tmp_path / "m.html").read_text(encoding="utf-8")
    assert "Use of exec detected" in html                       # the finding is really there...
    assert "semgrep" not in html.lower() and "exec-detected" not in html     # ...and neither the tool nor its rule id is


def test_export_embeds_real_source_only_for_scanned_files(tmp_path):
    from urllib.parse import unquote

    from aletheore.map_export import export_html
    from tests.test_map_export import snapshot_of

    repo = make_repo_with_evidence(tmp_path)
    scanned = [m["path"] for m in json.loads((repo / ".aletheore/air.json").read_text())["repository"]["modules"]]
    for p in scanned:
        (repo / p).write_text("print('scanned')\n")
    (repo / "secret.txt").write_text("TOP-SECRET-NOT-SCANNED")
    snap = snapshot_of(export_html(repo, tmp_path / "m.html").read_text(encoding="utf-8"))
    keys = [unquote(k.split("=", 1)[1]) for k in snap if k.startswith("/api/source?path=")]
    assert keys and set(keys) <= set(scanned)


def test_capping_callers_does_not_turn_all_exact_callers_approximate(tmp_path, monkeypatch):
    import aletheore.map_detail as detail

    n = 250
    callers = [{"path": f"c{i}.py", "line": 3, "text": "get()"} for i in range(n)]
    monkeypatch.setattr(detail, "usage_hits", lambda *a, **k: {"callers": callers, "definitions": [{"path": "a.py"}]})
    mods = [_mod("a.py", [{"name": "get", "start_line": 1, "end_line": 2}])] + [_mod(f"c{i}.py") for i in range(n)]
    files = ["a.py"] + [f"c{i}.py" for i in range(n)]
    graph = {"checked": True, "files": files, "edges": [[i + 1, "run", 3, 0, "get", 1, 0] for i in range(n)]}
    got = detail.impact({"repository": {"modules": mods, "call_graph": graph}}, tmp_path, kind="function", target="get", direction="breaks")
    assert len(got["callers"]) == 200 and got["callers_total"] == n
    assert got["exact"] is True and got["confidence"] == "exact" and got["exact_callers"] == n
