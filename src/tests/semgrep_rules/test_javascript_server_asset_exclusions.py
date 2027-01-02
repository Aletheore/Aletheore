"""Server-side JavaScript taint rules should skip browser asset bundles."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import certifi
import pytest
import yaml

from aletheore.static_analysis.taint_models import materialize_semgrep_rules

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / "aletheore" / "static_analysis" / "semgrep_rules"
FIXTURES = ROOT / "tests" / "fixtures" / "semgrep"


@pytest.mark.skipif(shutil.which("semgrep") is None, reason="optional Semgrep binary is not installed")
def test_javascript_server_rules_skip_assets_but_keep_server_findings(tmp_path):
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    selected = {
        "sql-injection.yaml": "sql-injection-javascript-hint",
        "javascript-nosql-injection.yaml": "javascript-nosql-injection",
        "javascript-xss-taint.yaml": "javascript-xss-taint",
        "javascript-exception-text-in-http-response.yaml": "javascript-exception-text-in-http-response",
        "javascript-regex-redos-taint-hint.yaml": "javascript-regex-redos-taint-hint",
        "mass-assignment.yaml": "mass-assignment-javascript-hint",
        "path-traversal.yaml": "path-traversal-javascript-hint",
        "ssrf.yaml": "ssrf-javascript-hint",
        "javascript-ldap-injection.yaml": "javascript-ldap-injection",
        "prototype-pollution.yaml": "prototype-pollution-external-keys-hint",
        "header-log-injection.yaml": "header-log-injection-javascript-hint",
        "javascript-command-injection.yaml": "javascript-command-injection",
        "js-eval-express-request.yaml": "js-eval-express-request",
        "js-open-redirect-express.yaml": "js-open-redirect-express",
        "template-injection.yaml": "template-injection-javascript-hint",
    }
    for filename, rule_id in selected.items():
        document = yaml.safe_load((RULES / filename).read_text(encoding="utf-8"))
        rule = next(item for item in document["rules"] if item["id"] == rule_id)
        (rules_dir / filename).write_text(
            yaml.safe_dump({"rules": [rule]}, sort_keys=False),
            encoding="utf-8",
        )

    source = tmp_path / "project"
    server = source / "src" / "server"
    assets = source / "web" / "assets" / "js"
    server.mkdir(parents=True)
    assets.mkdir(parents=True)
    sql = (FIXTURES / "sql-injection" / "javascript.js").read_text(encoding="utf-8")
    nosql = (FIXTURES / "nosql" / "unsafe.js").read_text(encoding="utf-8")
    xss = (FIXTURES / "xss" / "javascript.js").read_text(encoding="utf-8")
    exception = (FIXTURES / "exception-response" / "javascript.js").read_text(encoding="utf-8")
    redos = (FIXTURES / "redos" / "unsafe-javascript.js").read_text(encoding="utf-8")
    mass_assignment = (FIXTURES / "mass-assignment" / "javascript.js").read_text(encoding="utf-8")
    traversal = (FIXTURES / "path-traversal" / "javascript.js").read_text(encoding="utf-8")
    ssrf = (FIXTURES / "ssrf" / "javascript.js").read_text(encoding="utf-8")
    ldap = (FIXTURES / "ldap" / "unsafe.js").read_text(encoding="utf-8")
    prototype_pollution = (FIXTURES / "prototype-pollution" / "javascript.js").read_text(encoding="utf-8")
    header_log = (FIXTURES / "header-log-injection" / "javascript.js").read_text(encoding="utf-8")
    command = (FIXTURES / "command-injection" / "javascript.js").read_text(encoding="utf-8")
    dynamic_eval = (FIXTURES / "js-eval-express-request.js").read_text(encoding="utf-8")
    redirect = (FIXTURES / "js-open-redirect-express.js").read_text(encoding="utf-8")
    template = (FIXTURES / "template-injection" / "javascript.js").read_text(encoding="utf-8")
    (server / "sql.js").write_text(sql, encoding="utf-8")
    (server / "nosql.js").write_text(nosql, encoding="utf-8")
    (server / "xss.js").write_text(xss, encoding="utf-8")
    (server / "exception.js").write_text(exception, encoding="utf-8")
    (server / "redos.js").write_text(redos, encoding="utf-8")
    (server / "mass-assignment.js").write_text(mass_assignment, encoding="utf-8")
    (server / "traversal.js").write_text(traversal, encoding="utf-8")
    (server / "ssrf.js").write_text(ssrf, encoding="utf-8")
    (server / "ldap.js").write_text(ldap, encoding="utf-8")
    (server / "prototype-pollution.js").write_text(prototype_pollution, encoding="utf-8")
    (server / "header-log.js").write_text(header_log, encoding="utf-8")
    (server / "command.js").write_text(command, encoding="utf-8")
    (server / "eval.js").write_text(dynamic_eval, encoding="utf-8")
    (server / "redirect.js").write_text(redirect, encoding="utf-8")
    (server / "template.js").write_text(template, encoding="utf-8")
    (assets / "sql.js").write_text(sql, encoding="utf-8")
    (assets / "nosql.js").write_text(nosql, encoding="utf-8")
    (assets / "xss.js").write_text(xss, encoding="utf-8")
    (assets / "exception.js").write_text(exception, encoding="utf-8")
    (assets / "redos.js").write_text(redos, encoding="utf-8")
    (assets / "mass-assignment.js").write_text(mass_assignment, encoding="utf-8")
    (assets / "traversal.js").write_text(traversal, encoding="utf-8")
    (assets / "ssrf.js").write_text(ssrf, encoding="utf-8")
    (assets / "ldap.js").write_text(ldap, encoding="utf-8")
    (assets / "prototype-pollution.js").write_text(prototype_pollution, encoding="utf-8")
    (assets / "header-log.js").write_text(header_log, encoding="utf-8")
    (assets / "command.js").write_text(command, encoding="utf-8")
    (assets / "eval.js").write_text(dynamic_eval, encoding="utf-8")
    (assets / "redirect.js").write_text(redirect, encoding="utf-8")
    (assets / "template.js").write_text(template, encoding="utf-8")

    compiled = materialize_semgrep_rules(
        rules_dir,
        ROOT / "aletheore" / "static_analysis" / "taint_models.yaml",
        tmp_path / "compiled",
        combined_config=True,
    )
    env = dict(os.environ)
    env["SEMGREP_LOG_FILE"] = str(tmp_path / "semgrep.log")
    env["SSL_CERT_FILE"] = certifi.where()
    result = subprocess.run(
        [
            shutil.which("semgrep"), "scan", "--config", str(compiled.with_suffix(".yaml")),
            "--metrics=off", "--disable-version-check", "--jobs", "2", "--timeout", "2",
            "--timeout-threshold", "3", "--max-target-bytes", "0", "--json", str(source),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    payload = json.loads(result.stdout)
    assert result.returncode == 0, f"semgrep exited {result.returncode}: {payload.get('errors')}"
    assert payload["errors"] == []
    findings = {
        (item["check_id"].rsplit(".", 1)[-1], Path(item["path"]).relative_to(source).as_posix())
        for item in payload["results"]
    }
    assert ("sql-injection-javascript-hint", "src/server/sql.js") in findings
    assert ("javascript-nosql-injection", "src/server/nosql.js") in findings
    assert ("javascript-xss-taint", "src/server/xss.js") in findings
    assert ("javascript-exception-text-in-http-response", "src/server/exception.js") in findings
    assert ("javascript-regex-redos-taint-hint", "src/server/redos.js") in findings
    assert ("mass-assignment-javascript-hint", "src/server/mass-assignment.js") in findings
    assert ("path-traversal-javascript-hint", "src/server/traversal.js") in findings
    assert ("ssrf-javascript-hint", "src/server/ssrf.js") in findings
    assert ("javascript-ldap-injection", "src/server/ldap.js") in findings
    assert ("prototype-pollution-external-keys-hint", "src/server/prototype-pollution.js") in findings
    assert ("header-log-injection-javascript-hint", "src/server/header-log.js") in findings
    assert ("javascript-command-injection", "src/server/command.js") in findings
    assert ("js-eval-express-request", "src/server/eval.js") in findings
    assert ("js-open-redirect-express", "src/server/redirect.js") in findings
    assert ("template-injection-javascript-hint", "src/server/template.js") in findings
    asset_findings = sorted((rule_id, path) for rule_id, path in findings if path.startswith("web/assets/"))
    assert asset_findings == [], asset_findings
