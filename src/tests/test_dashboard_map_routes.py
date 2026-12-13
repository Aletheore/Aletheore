from starlette.testclient import TestClient

from aletheore.dashboard import build_app
from tests.test_dashboard import make_repo_with_evidence


def test_api_map_returns_nodes(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")

    response = client.get("/api/map")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"scanned_at", "nodes", "edges", "totals"}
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
