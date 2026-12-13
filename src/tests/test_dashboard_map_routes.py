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
