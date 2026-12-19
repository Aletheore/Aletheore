import json

from starlette.testclient import TestClient

from aletheore.dashboard import build_app
from aletheore.map_evidence import endpoints_list, findings_list
from tests.test_dashboard import make_repo_with_evidence


def evidence():
    mod = lambda p: {"path": p, "imports": [], "imported_by": [], "symbols": {}}
    return {
        "repository": {
            "modules": [mod("app/web/views.py"), mod("app/db/models.py")],
            "api_endpoints": {"checked": True, "endpoints": [
                {"file": "app/web/views.py", "method": "GET", "path": "/ok", "handler": "index", "line": 12},
                {"file": "app/web/views.py", "method": "POST", "path": "/x", "handler": None, "line": 30},
            ]},
        },
        "security": {
            "secrets": {"findings": [
                {"path": "app/db/models.py", "line": 4, "pattern": "stripe_key", "likely_placeholder": False, "accepted": False},
                {"path": "app/db/models.py", "line": 9, "pattern": "aws_key", "likely_placeholder": True, "accepted": False},
            ]},
            "static_analysis": {"findings": [
                {"tool": "semgrep", "rule_id": "vendor.rule.x", "severity": "major", "type": "vulnerability",
                 "path": "app/web/views.py", "line": 7, "message": "Unsafe thing"},
            ]},
            "dependency_vulnerabilities": {"checked": True, "findings": [
                {"ecosystem": "npm", "package": "left-pad", "installed_version": "1.0.0", "advisory_id": "GHSA-1",
                 "summary": "Bad", "manifests": ["."]}]},
        },
    }


def test_findings_list_covers_secrets_code_and_dependencies_with_node_ids():
    items = findings_list(evidence())
    by_kind = {i["kind"]: i for i in items}
    assert by_kind["secret"]["node"] == "app/db" and by_kind["secret"]["line"] == 4
    assert by_kind["code"]["node"] == "app/web" and by_kind["code"]["severity"] == "major"
    assert by_kind["dependency"]["node"] is None and "left-pad" in by_kind["dependency"]["title"]
    assert sum(i["kind"] == "secret" for i in items) == 1          # the placeholder is not a finding


def test_findings_never_expose_scanner_names_or_rule_ids():
    blob = json.dumps(findings_list(evidence())).lower()
    assert "semgrep" not in blob and "vendor.rule" not in blob and '"tool"' not in blob and "rule_id" not in blob


def test_endpoints_list_has_location_handler_node_and_confidence():
    result = endpoints_list(evidence())
    assert result["checked"] is True
    first, second = result["endpoints"]
    assert first["file"] == "app/web/views.py" and first["line"] == 12 and first["node"] == "app/web"
    assert first["confidence"] == "exact" and second["confidence"] == "unresolved"


def test_endpoints_list_hides_test_routes_by_default():
    ev = evidence()
    ev["repository"]["api_endpoints"]["endpoints"].append({
        "method": "GET", "path": "/fixture", "file": "tests/routes.py", "line": 1,
        "handler": "fixture", "is_test": True,
    })
    result = endpoints_list(ev)
    assert all(row["path"] != "/fixture" for row in result["endpoints"])


def test_endpoints_not_checked_is_reported():
    ev = evidence()
    ev["repository"]["api_endpoints"] = {"checked": False, "endpoints": []}
    assert endpoints_list(ev) == {"checked": False, "endpoints": []}


def test_routes(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    client = TestClient(build_app(repo), base_url="http://127.0.0.1")
    assert client.get("/api/findings").status_code == 200
    body = client.get("/api/endpoints").json()
    assert "endpoints" in body and "checked" in body
    assert isinstance(client.get("/api/findings").json()["findings"], list)
