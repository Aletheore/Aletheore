from starlette.testclient import TestClient

from aletheore.dashboard import build_app
from tests.test_dashboard import make_repo_with_evidence


def test_api_map_returns_nodes(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")

    response = client.get("/api/map")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"scanned_at", "nodes", "edges", "totals", "pruned"}
    assert body["totals"]["files"] == 2
    assert body["nodes"][0]["col"] == 0


def test_api_map_404_without_scan(tmp_path):
    repo = tmp_path / "empty"
    repo.mkdir()
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")

    response = client.get("/api/map")

    assert response.status_code == 404
    assert "aletheore scan" in response.json()["error"]


def test_api_map_tests_param_controls_hidden_files(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")

    assert client.get("/api/map").json()["totals"]["hidden"] == 0
    assert client.get("/api/map?tests=1").status_code == 200


def test_index_serves_map_page(tmp_path):
    client = TestClient(build_app(make_repo_with_evidence(tmp_path)), base_url="http://127.0.0.1")

    response = client.get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert 'id="stage"' in response.text
    assert "/static/map.js" in response.text and "/static/map.css" in response.text


def test_classic_serves_old_dashboard(tmp_path):
    client = TestClient(build_app(make_repo_with_evidence(tmp_path)), base_url="http://127.0.0.1")

    response = client.get("/classic")

    assert response.status_code == 200
    assert "Repo Overview" in response.text


def test_static_serves_only_whitelisted_files(tmp_path):
    client = TestClient(build_app(make_repo_with_evidence(tmp_path)), base_url="http://127.0.0.1")

    assert client.get("/static/map.js").status_code == 200
    assert "javascript" in client.get("/static/map.js").headers["content-type"]
    assert client.get("/static/map.css").status_code == 200
    assert client.get("/static/map.html").status_code == 404
    assert client.get("/static/secrets.py").status_code == 404
    assert client.get("/static/..%2Fdashboard.py").status_code == 404
    assert client.get("/static/../dashboard.py").status_code == 404


def test_api_map_explains_an_old_scan_instead_of_failing(tmp_path):
    import json

    repo = make_repo_with_evidence(tmp_path)
    path = repo / ".aletheore" / "air.json"
    evidence = json.loads(path.read_text())
    evidence["aletheore_version"] = "0.5.0"
    path.write_text(json.dumps(evidence))
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")

    response = client.get("/api/map")

    assert response.status_code == 409
    assert "aletheore scan" in response.json()["error"]


def test_api_map_explains_an_unreadable_scan_instead_of_failing(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    (repo / ".aletheore" / "air.json").write_text("{ not json")
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")

    response = client.get("/api/map")

    assert response.status_code == 409
    assert response.json()["error"]


def test_api_impact_returns_affected_subsystems(tmp_path):
    import json

    repo = make_repo_with_evidence(tmp_path)
    path = repo / ".aletheore" / "air.json"
    evidence = json.loads(path.read_text())
    evidence["repository"]["modules"] = [{"path": "app/web/a.py"}, {"path": "app/db/b.py"}]
    evidence["repository"]["dependency_graph"]["edges"] = [["app/web/a.py", "app/db/b.py"]]
    path.write_text(json.dumps(evidence))
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")

    body = client.get("/api/impact", params={"id": "app/db", "dir": "breaks"}).json()

    assert body["nodes"] == ["app/web"]
    assert body["exact"] is True


def test_api_impact_rejects_bad_input(tmp_path):
    client = TestClient(build_app(make_repo_with_evidence(tmp_path)), base_url="http://127.0.0.1")

    assert client.get("/api/impact", params={"id": "zzz", "dir": "breaks"}).status_code == 400
    assert client.get("/api/impact", params={"id": "", "dir": "sideways"}).status_code == 400


def test_api_impact_explains_a_missing_scan(tmp_path):
    repo = tmp_path / "empty"
    repo.mkdir()
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")

    assert client.get("/api/impact", params={"id": "a", "dir": "breaks"}).status_code == 404


def _repo_with_source(tmp_path):
    import json

    repo = make_repo_with_evidence(tmp_path)
    (repo / "app" / "web").mkdir(parents=True)
    (repo / "app" / "web" / "a.py").write_text("def f():\n    return 1\n")
    path = repo / ".aletheore" / "air.json"
    evidence = json.loads(path.read_text())
    evidence["repository"]["modules"] = [
        {"path": "app/web/a.py", "imports": [], "imported_by": [],
         "symbols": {"functions": [{"name": "f", "start_line": 1, "end_line": 2, "params": "()"}]}},
    ]
    path.write_text(json.dumps(evidence))
    return repo


def test_api_node_returns_files_and_functions(tmp_path):
    client = TestClient(build_app(_repo_with_source(tmp_path)), base_url="http://127.0.0.1")

    body = client.get("/api/node", params={"id": "app/web"}).json()

    assert body["files"][0]["path"] == "app/web/a.py"
    assert body["files"][0]["funcs"][0]["name"] == "f"


def test_api_node_unknown_id_is_400_and_missing_scan_is_404(tmp_path):
    client = TestClient(build_app(_repo_with_source(tmp_path)), base_url="http://127.0.0.1")
    assert client.get("/api/node", params={"id": "zzz"}).status_code == 400
    empty = tmp_path / "empty"
    empty.mkdir()
    assert TestClient(build_app(empty), base_url="http://127.0.0.1").get("/api/node", params={"id": "a"}).status_code == 404


def test_api_source_returns_lines_for_a_scanned_file(tmp_path):
    client = TestClient(build_app(_repo_with_source(tmp_path)), base_url="http://127.0.0.1")

    body = client.get("/api/source", params={"path": "app/web/a.py"}).json()

    assert body["lines"] == ["def f():", "    return 1"]


def test_api_source_refuses_unscanned_and_traversal_paths(tmp_path):
    repo = _repo_with_source(tmp_path)
    (repo / "notes.txt").write_text("private")
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")

    assert client.get("/api/source", params={"path": "notes.txt"}).status_code == 400
    assert client.get("/api/source", params={"path": "../secret"}).status_code == 400
    assert client.get("/api/source", params={"path": "/etc/passwd"}).status_code == 400


def test_api_map_includes_lens_scores_when_asked_and_rejects_unknown_lens(tmp_path):
    client = TestClient(build_app(make_repo_with_evidence(tmp_path)), base_url="http://127.0.0.1")

    body = client.get("/api/map", params={"lens": "hot"}).json()
    assert body["lens"]["name"] == "hot" and set(body["lens"]["scores"]) == {n["id"] for n in body["nodes"]}
    assert "lens" not in client.get("/api/map").json()
    assert client.get("/api/map", params={"lens": "vibes"}).status_code == 400


def test_map_page_offers_the_four_lenses(tmp_path):
    client = TestClient(build_app(make_repo_with_evidence(tmp_path)), base_url="http://127.0.0.1")
    html = client.get("/").text
    for lens in ("risk", "hot", "dead", "endpoints"):
        assert f'data-lens="{lens}"' in html
    assert "semgrep" not in html.lower() and "bearer" not in html.lower()


def test_api_search_returns_jump_targets_and_rejects_oversized_queries(tmp_path):
    client = TestClient(build_app(make_repo_with_evidence(tmp_path)), base_url="http://127.0.0.1")
    body = client.get("/api/search", params={"q": "a"}).json()
    assert isinstance(body["results"], list)
    assert client.get("/api/search", params={"q": ""}).json() == {"results": []}
    assert client.get("/api/search", params={"q": "x" * 300}).status_code == 400


def test_api_impact_serves_file_and_function_kinds(tmp_path):
    client = TestClient(build_app(make_repo_with_evidence(tmp_path)), base_url="http://127.0.0.1")
    first = client.get("/api/map").json()["nodes"][0]["id"]
    assert client.get("/api/impact", params={"id": first, "dir": "breaks"}).json()["exact"] is True
    bad = client.get("/api/impact", params={"kind": "file", "id": "no/such.py", "dir": "breaks"})
    assert bad.status_code == 400 and "unknown" in bad.json()["error"]
    assert client.get("/api/impact", params={"kind": "repo", "id": "x", "dir": "breaks"}).status_code == 400


def test_changed_lens_compares_with_the_previous_saved_scan(tmp_path):
    import json
    from aletheore.history import save_snapshot

    repo = make_repo_with_evidence(tmp_path)
    current = json.loads((repo / ".aletheore" / "air.json").read_text())
    older = json.loads(json.dumps(current))
    older["scanned_at"] = "2026-07-01T12:00:00+00:00"
    older["repository"]["modules"] = older["repository"]["modules"][1:]  # the first file did not exist yet
    save_snapshot(older, repo)
    save_snapshot(current, repo)
    added = current["repository"]["modules"][0]["path"]

    client = TestClient(build_app(repo), base_url="http://127.0.0.1")
    body = client.get("/api/map", params={"lens": "changed", "tests": "1"}).json()
    assert body["changes"]["source"] == "snapshot" and body["changes"]["files_changed"] == 1
    assert sum(n["changed"] for n in body["nodes"]) == 1
    assert body["lens"]["available"] is True

    node = next(n["id"] for n in body["nodes"] if n["changed"])
    detail = client.get("/api/node", params={"id": node, "tests": "1", "changes": "1"}).json()
    assert {f["path"]: f["change"] for f in detail["files"]}[added] == "added"


def test_overlay_route_reports_bad_refs_as_400_not_500(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")
    bad = client.get("/api/overlay", params={"base": "main; rm -rf /", "head": "x"})
    assert bad.status_code == 400 and "valid" in bad.json()["error"]
    missing = client.get("/api/overlay", params={"base": "main"})
    assert missing.status_code == 400
    assert client.get("/api/overlay", params={"base": "a", "head": "b"}).status_code == 400   # tmp repo is not git


def test_branches_route_lists_local_branches_from_the_scan(tmp_path):
    import json
    repo = make_repo_with_evidence(tmp_path)
    path = repo / ".aletheore" / "air.json"
    ev = json.loads(path.read_text())
    ev.setdefault("git", {})["branches"] = [{"name": "main", "type": "local"}, {"name": "feat/x", "type": "local"}]
    path.write_text(json.dumps(ev))
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")
    assert client.get("/api/branches").json()["branches"] == ["feat/x", "main"]


def test_compare_routes_list_snapshots_and_refuse_paths(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")
    assert client.get("/api/snapshots").json() == {"snapshots": []}
    bad = client.get("/api/compare?snapshot=../air.json")
    assert bad.status_code == 400 and "not a saved scan" in bad.json()["error"]
