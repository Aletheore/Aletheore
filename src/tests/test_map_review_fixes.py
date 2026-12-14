"""Regression tests for the whole-branch review of the architecture map (PR 1626)."""

import ast
import json
import subprocess
import time
from pathlib import Path

from starlette.testclient import TestClient

from aletheore.dashboard import build_app
from aletheore.map_model import assign_nodes, build_map
from tests.test_dashboard import make_repo_with_evidence


def _git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


# ---------------------------------------------------------------- export
def test_export_source_has_no_backslash_inside_an_fstring_expression():
    # Python 3.11 (supported, in the CI matrix) rejects this; only 3.12+ allows it.
    import aletheore.map_export as mod

    tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FormattedValue):
            for inner in ast.walk(node.value):
                assert not (isinstance(inner, ast.Constant) and isinstance(inner.value, str) and "\\" in inner.value), \
                    f"backslash in an f-string expression at line {node.lineno}"


def test_embedded_json_never_contains_a_raw_angle_bracket():
    from aletheore.map_export import _embed_json

    data = {"src": "<!--[if lt IE 9]><script src=x></script><!-- </script>"}
    out = _embed_json(data)
    assert "<" not in out
    assert json.loads(out) == data


# ---------------------------------------------------------------- changed lens / overlay
def test_working_tree_status_does_not_take_git_locks(monkeypatch, tmp_path):
    from aletheore import map_changes

    seen = []

    def fake_run(cmd, **kw):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(map_changes.subprocess, "run", fake_run)
    map_changes._from_working_tree(tmp_path)
    assert any("--no-optional-locks" in cmd for cmd in seen)


def _sub_repo(tmp_path):
    repo = tmp_path / "mono"
    (repo / "sub").mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t.io")
    _git(repo, "config", "user.name", "t")
    (repo / "sub/x.py").write_text("def f():\n    return 1\n")
    (repo / "top.py").write_text("y = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    return repo


def test_changed_lens_uses_paths_relative_to_the_scan_folder(tmp_path):
    from aletheore.map_changes import _from_working_tree

    repo = _sub_repo(tmp_path)
    (repo / "sub/x.py").write_text("def f():\n    return 2\n")
    (repo / "top.py").write_text("y = 2\n")                       # outside the scanned folder
    assert _from_working_tree(repo / "sub")["files"] == {"x.py": "modified"}


def test_overlay_uses_paths_relative_to_the_scan_folder(tmp_path):
    from aletheore.map_changes import overlay_for_diff

    repo = _sub_repo(tmp_path)
    _git(repo, "checkout", "-qb", "feature")
    (repo / "sub/x.py").write_text("def f():\n    return 2\n")
    (repo / "top.py").write_text("y = 2\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "change")
    ev = {"repository": {"modules": [{"path": "x.py", "language": "python", "imports": [], "imported_by": [],
                                      "symbols": {"functions": [{"name": "f", "start_line": 1, "end_line": 2, "params": "()"}]}}],
                         "dependency_graph": {"edges": []}}}
    got = overlay_for_diff(repo / "sub", ev, "main", "feature")
    assert got["files"] == {"x.py": "modified"} and got["functions"] == {"x.py": ["f"]}


def test_changed_ranges_handles_quoted_names_spaces_and_plus_plus_content():
    from aletheore.map_changes import _changed_ranges

    diff = "\n".join([
        'diff --git "a/caf\\303\\251.py" "b/caf\\303\\251.py"',
        '--- "a/caf\\303\\251.py"',
        '+++ "b/caf\\303\\251.py"',
        "@@ -1,0 +2,1 @@",
        "+x",
        "--- a/sp ace.py\t",
        "+++ b/sp ace.py\t",
        "@@ -3,0 +4,1 @@",
        "+++ not a header, just added text",
        "@@ -9,0 +10,1 @@",
        "+y",
    ])
    got = _changed_ranges(diff)
    assert got["café.py"] == [(2, 2)]
    assert got["sp ace.py"] == [(4, 4), (10, 10)]


# ---------------------------------------------------------------- damaged history never takes the map down
def _write_snapshot(repo, name, body):
    hist = repo / ".aletheore" / "history"
    hist.mkdir(parents=True, exist_ok=True)
    (hist / name).write_text(body if isinstance(body, str) else json.dumps(body))


def test_a_damaged_older_snapshot_does_not_500_the_map(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    _write_snapshot(repo, "scan-2026-01-01T00-00-00.json",
                    {"scanned_at": "2026-01-01T00:00:00+00:00", "repository": {"modules": ["not-a-dict", 3]}})
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")
    for url in ("/api/map", "/api/map?lens=changed", "/api/search?q=a", "/api/node?id=other"):
        assert client.get(url).status_code in (200, 400, 404), url


def test_a_snapshot_that_is_a_json_list_does_not_500_the_map(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    _write_snapshot(repo, "scan-2026-01-01T00-00-00.json", "[1, 2, 3]")
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")
    assert client.get("/api/map").status_code == 200


def test_list_valued_params_do_not_break_the_changed_lens(tmp_path):
    from aletheore.map_changes import _from_snapshots

    def mod(params):
        return {"path": "a.py", "symbols": {"functions": [{"name": "f", "start_line": 1, "end_line": 2, "params": params}]}}

    old = {"scanned_at": "1", "repository": {"modules": [mod(["a"])]}}
    new = {"scanned_at": "2", "repository": {"modules": [mod(["a", "b"])]}}
    assert _from_snapshots(new, old)["functions"] == {"a.py": ["f"]}


def test_the_remembered_layout_is_worked_out_once_not_on_every_request(tmp_path, monkeypatch):
    import aletheore.dashboard as dash

    repo = make_repo_with_evidence(tmp_path)
    calls = []
    real = dash.prior_for
    monkeypatch.setattr(dash, "prior_for", lambda *a, **k: calls.append(1) or real(*a, **k))
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")
    client.get("/api/map")
    client.get("/api/map?lens=hot")
    client.get("/api/search?q=a")
    assert len(calls) == 1


# ---------------------------------------------------------------- compare does not invent changes
def _many(sizes):
    mods = [{"path": f"p{name}/core/f{i}.py", "language": "python", "imports": [], "imported_by": [], "symbols": {}}
            for name, n in sizes.items() for i in range(n)]
    return mods


def test_comparing_identical_scans_reports_no_change_even_near_the_node_cap(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    air = repo / ".aletheore" / "air.json"
    evidence = json.loads(air.read_text())
    sizes = {f"s{i:02d}": 30 - i for i in range(22)}           # 22 subsystems: the 21st sits in the cap's slack
    evidence["repository"]["modules"] = _many(sizes)
    evidence["repository"]["dependency_graph"]["edges"] = []
    evidence["scanned_at"] = "2026-12-02T00:00:00+00:00"
    air.write_text(json.dumps(evidence))
    older = {**evidence, "scanned_at": "2026-12-01T00:00:00+00:00"}
    _write_snapshot(repo, "scan-2026-12-01T00-00-00.json", older)
    first = build_map(evidence)
    prior = {n["id"]: [n["col"], n["row"]] for n in first["nodes"]}
    prior["ps20/core"] = [0, 99]                                # the person saw this box last time
    (repo / ".aletheore" / "map-layout.json").write_text(json.dumps({"nodes": prior}))
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")
    name = client.get("/api/snapshots").json()["snapshots"][0]["name"]
    got = client.get(f"/api/compare?snapshot={name}").json()
    assert got["added_nodes"] == [] and got["removed_nodes"] == []


# ---------------------------------------------------------------- layout follows a flipped import
def test_a_flipped_import_redraws_the_arrow_rightward():
    def ev(importer, imported):
        mods = []
        for sub in ("pa/core", "pb/core"):
            for i in range(3):
                mods.append({"path": f"{sub}/f{i}.py", "imports": [], "imported_by": [], "symbols": {}})
        return {"repository": {"modules": mods, "dependency_graph": {"edges": [[f"{importer}/f0.py", f"{imported}/f0.py"]]}}}

    before = {n["id"]: [n["col"], n["row"]] for n in build_map(ev("pa/core", "pb/core"))["nodes"]}
    assert before["pa/core"][0] < before["pb/core"][0]
    after = {n["id"]: n["col"] for n in build_map(ev("pb/core", "pa/core"), prior_layout=before)["nodes"]}
    assert after["pb/core"] < after["pa/core"]                  # b now imports a, so b sits left of a


# ---------------------------------------------------------------- big repos
def test_assigning_forty_thousand_files_across_many_packages_is_fast():
    packages = [f"pkg{i}" for i in range(300)]
    modules = [{"path": f"{packages[i % 300]}/mod{i % 40}/f{i}.py", "imports": [], "imported_by": [], "symbols": {}}
               for i in range(40000)]
    ev = {"repository": {"modules": modules, "dependency_graph": {"edges": []},
                         "monorepo": {"packages": [{"path": p, "name": p} for p in packages]}}}
    start = time.perf_counter()
    assign_nodes(ev)
    assert time.perf_counter() - start < 2.0


# ---------------------------------------------------------------- exact callers name the right definition
def test_exact_callers_must_resolve_to_the_definition_being_asked_about(tmp_path):
    from aletheore.map_detail import impact

    (tmp_path / "a.py").write_text("def get():\n    pass\n")
    (tmp_path / "c.py").write_text("class Cache:\n    def get(self):\n        pass\n")
    (tmp_path / "b.py").write_text("\n\n\n\nCache().get()\n")

    def mod(path, fns):
        return {"path": path, "language": "python", "imports": [], "imported_by": [],
                "symbols": {"functions": [{"name": n, "start_line": a, "end_line": b} for n, a, b in fns], "classes": []}}

    ev = {"repository": {"modules": [mod("a.py", [("get", 1, 2)]), mod("b.py", []), mod("c.py", [("get", 2, 3)])],
                         "call_graph": {"checked": True, "files": ["a.py", "b.py", "c.py"],
                                        "edges": [[1, "<module>", 5, 2, "Cache.get", 2, 0]]}}}
    for_a = impact(ev, tmp_path, kind="function", target="get", direction="breaks", file="a.py")
    for_c = impact(ev, tmp_path, kind="function", target="get", direction="breaks", file="c.py")
    assert {c["path"]: c["confidence"] for c in for_a["callers"]}["b.py"] == "approximate"
    assert {c["path"]: c["confidence"] for c in for_c["callers"]}["b.py"] == "exact"
