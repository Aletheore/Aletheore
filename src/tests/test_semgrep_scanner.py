import json
import os
import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import certifi
import pytest

from aletheore.static_analysis.go_ssrf_filter import filter_go_ssrf_non_http_get_findings
from aletheore.static_analysis.semgrep_scanner import (
    _CUSTOM_RULES_DIR,
    _filter_proven_java_crypto_config_findings,
    _filter_proven_python_path_containment_findings,
    _relative_path,
    check_semgrep,
)


def _mock_run(returncode: int, stdout: str = "", stderr: str = "") -> MagicMock:
    result = MagicMock()
    result.returncode = returncode
    result.stdout = stdout
    result.stderr = stderr
    return result


def test_check_semgrep_reports_not_installed(tmp_path):
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value=None):
        result = check_semgrep(tmp_path)

    assert result == {"checked": False, "reason": "semgrep not installed", "findings": []}


def test_java_command_rule_is_loaded_and_normalized(tmp_path):
    rule_id = "java-runtime-exec-command-injection"
    payload = {"results": [{
        "check_id": f"src.aletheore.static_analysis.semgrep_rules.{rule_id}",
        "path": str(tmp_path / "Commands.java"),
        "start": {"line": 7, "col": 19},
        "extra": {"severity": "WARNING", "message": "Review variable command",
                  "metadata": {"category": "security"}},
    }]}
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run",
               return_value=_mock_run(0, stdout=json.dumps(payload))) as run:
        result = check_semgrep(tmp_path)

    assert result["checked"] is True
    assert result["findings"][0] == {
        "tool": "semgrep", "rule_id": rule_id, "severity": "major", "type": "vulnerability",
        "path": "Commands.java", "line": 7, "column": 19, "message": "Review variable command", "category": "security", "hint": True,
    }
    command = run.call_args.args[0]
    assert run.call_args.kwargs["timeout"] is None
    assert "--config" in command
    jobs_index = command.index("--jobs")
    assert command[jobs_index + 1] == str(min(4, os.cpu_count() or 1))


def test_custom_rule_needs_fifty_reviewed_hits_at_eighty_percent_to_leave_hint_view(tmp_path):
    rule_id = "java-runtime-exec-command-injection"

    def run_with_precision(precision_validation):
        payload = {"results": [{
            "check_id": f"local.{rule_id}",
            "path": str(tmp_path / "Commands.java"),
            "start": {"line": 7},
            "extra": {"severity": "WARNING", "message": "Review", "metadata": {
                "precision_validation": precision_validation,
            }},
        }]}
        with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
             patch("aletheore.static_analysis.semgrep_scanner.subprocess.run",
                   return_value=_mock_run(0, stdout=json.dumps(payload))):
            return check_semgrep(tmp_path)["findings"][0]

    assert run_with_precision(None)["hint"] is True
    assert run_with_precision({"sample_size": 49, "precision": 1.0})["hint"] is True
    assert run_with_precision({"sample_size": 50, "precision": 0.79})["hint"] is True
    assert "hint" not in run_with_precision({"sample_size": 50, "precision": 0.8})


def test_taint_rule_marks_flow_evidence_but_precision_gate_keeps_unvalidated_hit_as_hint(tmp_path):
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    (rules_dir / "taint.yaml").write_text(
        "rules:\n  - id: local-taint\n    mode: taint\n    metadata:\n      confidence: MEDIUM\n",
        encoding="utf-8",
    )
    payload = {"results": [{
        "check_id": "local.local-taint", "path": str(tmp_path / "app.py"),
        "start": {"line": 3}, "extra": {"severity": "WARNING", "message": "flow",
        "metadata": {"confidence": "MEDIUM"}},
    }]}
    with patch("aletheore.static_analysis.semgrep_scanner._CUSTOM_RULES_DIR", rules_dir), \
         patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run",
               return_value=_mock_run(0, stdout=json.dumps(payload))):
        finding = check_semgrep(tmp_path)["findings"][0]

    assert finding["evidence_type"] == "confirmed_flow"
    assert finding["hint"] is True


def test_only_request_only_shared_taint_models_mark_request_flow(tmp_path):
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    (rules_dir / "flows.yaml").write_text(
        "rules:\n"
        "  - id: request-flow\n"
        "    languages: [python]\n"
        "    mode: taint\n"
        "    metadata:\n"
        "      taint_source_models: [web.request]\n"
        "    pattern-sinks: [{pattern: sink($X)}]\n"
        "  - id: mixed-flow\n"
        "    languages: [python]\n"
        "    mode: taint\n"
        "    metadata:\n"
        "      taint_source_models: [web.request, cli.input]\n"
        "    pattern-sinks: [{pattern: sink($X)}]\n"
        "  - id: inline-flow\n"
        "    languages: [python]\n"
        "    mode: taint\n"
        "    metadata:\n"
        "      taint_source_models: [web.request]\n"
        '    pattern-sources: [{pattern: "request.form[$KEY]"}]\n'
        "    pattern-sinks: [{pattern: sink($X)}]\n",
        encoding="utf-8",
    )
    models_path = tmp_path / "models.yaml"
    models_path.write_text(
        "models:\n"
        "  web.request:\n"
        "    source_context: request_input\n"
        '    pattern-sources: [{pattern: "request.args[$KEY]"}]\n'
        "  cli.input:\n"
        "    source_context: command_line\n"
        "    pattern-sources: [{pattern: input(...)}]\n",
        encoding="utf-8",
    )
    payload = {"results": [
        {"check_id": f"local.{rule_id}", "path": str(tmp_path / "app.py"),
         "start": {"line": line}, "extra": {"severity": "WARNING", "message": "flow",
         "metadata": {"category": "security", "confidence": "MEDIUM"}}}
        for rule_id, line in (("request-flow", 3), ("mixed-flow", 4), ("inline-flow", 5))
    ]}
    with patch("aletheore.static_analysis.semgrep_scanner._CUSTOM_RULES_DIR", rules_dir), \
         patch("aletheore.static_analysis.semgrep_scanner._TAINT_MODELS_PATH", models_path), \
         patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run",
               return_value=_mock_run(0, stdout=json.dumps(payload))):
        scan_result = check_semgrep(tmp_path)
        findings = scan_result["findings"]

    assert findings, scan_result
    assert findings[0]["request_input_flow"] is True
    assert "request_input_flow" not in findings[1]
    assert "request_input_flow" not in findings[2]


def test_check_semgrep_preserves_custom_rule_fix_and_references(tmp_path):
    rule_id = "python-unbounded-recursion"
    fix = "Add an explicit recursion-depth bound before descending into untrusted data."
    reference = "https://cwe.mitre.org/data/definitions/674.html"
    payload = {"results": [{
        "check_id": f"src.aletheore.static_analysis.semgrep_rules.{rule_id}",
        "path": str(tmp_path / "walker.py"),
        "start": {"line": 12},
        "extra": {
            "severity": "INFO",
            "message": "Unbounded recursion",
            "metadata": {
                "category": "correctness",
                "cwe": ["CWE-674: Uncontrolled Recursion", "CWE-674"],
                "fix": fix,
                "references": [reference],
                "hint": True,
            },
        },
    }]}
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run",
               return_value=_mock_run(1, stdout=json.dumps(payload))):
        result = check_semgrep(tmp_path)

    finding = result["findings"][0]
    assert finding["fix"] == fix
    assert finding["cwe"] == ["CWE-674"]
    assert finding["references"] == [reference]
    assert finding["hint"] is True


def test_check_semgrep_resolves_which_to_an_absolute_path(tmp_path):
    # Real gap found by an independent Strix pentest pass (2026-10-15):
    # shutil.which() can return a path relative to a relative PATH entry,
    # and the subprocess below switches cwd to repo_path - a scanned
    # (untrusted) repo could shadow a bare relative name with its own
    # same-named executable and have it run with this process's privileges.
    mock_result = _mock_run(0, stdout=json.dumps({"results": []}))

    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="relative/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", return_value=mock_result) as mock_run:
        check_semgrep(tmp_path)

    called_cmd = mock_run.call_args[0][0]
    assert os.path.isabs(called_cmd[0])
    assert called_cmd[0] != "relative/semgrep"


def test_semgrep_subprocess_gets_certifi_bundle_when_system_trust_is_unset(tmp_path, monkeypatch):
    import certifi
    from aletheore.static_analysis.semgrep_scanner import _run_semgrep_payload

    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    result = _mock_run(0, stdout=json.dumps({"results": []}))

    with patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", return_value=result) as mock_run:
        payload, error = _run_semgrep_payload("semgrep", ["auto"], [str(tmp_path)], tmp_path, 5)

    assert error is None and payload["results"] == []
    assert mock_run.call_args.kwargs["env"]["SSL_CERT_FILE"] == certifi.where()
    assert mock_run.call_args.kwargs["env"]["SEMGREP_LOG_FILE"] == os.devnull


def test_semgrep_subprocess_preserves_an_explicit_trust_store(tmp_path, monkeypatch):
    from aletheore.static_analysis.semgrep_scanner import _run_semgrep_payload

    monkeypatch.setenv("SSL_CERT_FILE", "/custom/trust-bundle.pem")
    monkeypatch.setenv("SEMGREP_LOG_FILE", "/custom/semgrep.log")
    result = _mock_run(0, stdout=json.dumps({"results": []}))

    with patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", return_value=result) as mock_run:
        payload, error = _run_semgrep_payload("semgrep", ["auto"], [str(tmp_path)], tmp_path, 5)

    assert error is None and payload["results"] == []
    assert mock_run.call_args.kwargs["env"]["SSL_CERT_FILE"] == "/custom/trust-bundle.pem"
    assert mock_run.call_args.kwargs["env"]["SEMGREP_LOG_FILE"] == "/custom/semgrep.log"


def test_native_java_raw_printer_candidate_keeps_its_origin_and_tier(tmp_path, monkeypatch):
    import aletheore.static_analysis.semgrep_scanner as semgrep_scanner
    from aletheore.finding_tiers import finding_tier

    (tmp_path / "XHTMLWikiPrinter.java").write_text(
        "class XHTMLWikiPrinter extends XMLWikiPrinter {\n"
        "  public void printRaw(String raw) { super.printRaw(raw); }\n"
        "}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(semgrep_scanner.shutil, "which", lambda _name: "/usr/bin/semgrep")
    monkeypatch.setattr(semgrep_scanner, "_prepare_semgrep_cache", lambda *_args: None)
    monkeypatch.setattr(
        semgrep_scanner,
        "_run_semgrep_payload",
        lambda *_args, **_kwargs: ({"results": [], "errors": []}, None),
    )

    result = semgrep_scanner.check_semgrep(tmp_path)

    finding, = [item for item in result["findings"] if item["rule_id"] == "java-raw-html-printer-parameter"]
    assert finding["tool"] == "aletheore_graph"
    assert finding["evidence_type"] == "dangerous_api_variable_input"
    assert finding["confidence"] == "MEDIUM"
    assert finding["cwe"] == ["CWE-95"]
    assert finding.get("hint") is not True
    assert finding_tier(finding) == "MEDIUM"


def test_check_semgrep_normalizes_a_real_finding_shape(tmp_path):
    # Real shape confirmed live tonight against a real registry finding -
    # not a guessed schema.
    payload = {
        "results": [
            {
                "check_id": "go.lang.security.audit.xss.import-text-template.import-text-template",
                "path": str(tmp_path / "pkg" / "queries.go"),
                "start": {"line": 6},
                "extra": {
                    "severity": "WARNING",
                    "message": "Importing text/template risks XSS.",
                    "metadata": {"category": "security"},
                },
            }
        ]
    }
    mock_result = _mock_run(1, stdout=json.dumps(payload))

    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", return_value=mock_result):
        result = check_semgrep(tmp_path)

    assert result["checked"] is True
    assert result["findings"] == [
        {
            "tool": "semgrep",
            "rule_id": "go.lang.security.audit.xss.import-text-template.import-text-template",
            "severity": "major",
            "type": "vulnerability",
            "category": "security",
            "path": "pkg/queries.go",
            "line": 6,
            "message": "Importing text/template risks XSS.",
        }
    ]


def test_check_semgrep_adds_ast_proof_when_comments_hide_jwt_expiry(monkeypatch, tmp_path):
    from aletheore.static_analysis import semgrep_scanner

    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    (rules_dir / "jwt.yaml").write_text("rules: []\n", encoding="utf-8")
    compiled = tmp_path / "compiled.yaml"
    compiled.write_text("rules: []\n", encoding="utf-8")
    monkeypatch.setattr(semgrep_scanner, "_CUSTOM_RULES_DIR", rules_dir)
    monkeypatch.setattr(
        semgrep_scanner,
        "_custom_rule_metadata",
        lambda: {"jwt-inline-claims-missing-expiry-hint": {}},
    )
    monkeypatch.setattr(semgrep_scanner, "_prepare_semgrep_cache", lambda *_: None)
    monkeypatch.setattr(
        "aletheore.static_analysis.taint_models.materialize_semgrep_rules",
        lambda *_args, **_kwargs: compiled,
    )
    monkeypatch.setattr(
        semgrep_scanner,
        "_run_semgrep_payload",
        lambda _binary, _configs, _targets, repo, _timeout: (
            {
                "results": [],
                "errors": [],
                "paths": {"scanned": [str(path) for path in repo.rglob("*") if path.is_file()]},
            },
            None,
        ),
    )
    monkeypatch.setattr(
        semgrep_scanner,
        "_retry_local_fixpoint_timeout_files",
        lambda _binary, _config, _repo, _timeout, payload, _ids: payload,
    )
    monkeypatch.setattr(
        semgrep_scanner,
        "_retry_normalized_javascript_partials",
        lambda _binary, _configs, _repo, _timeout, payload: (payload, None),
    )
    (tmp_path / "app.ts").write_text(
        "const missing = jwt.sign({ sub: user, /* exp: example */ }, secret);\n"
        "const safe = jwt.sign({ sub: user, exp: expiry, /* policy note */ }, secret);\n",
        encoding="utf-8",
    )
    (tmp_path / "Tokens.java").write_text(
        'String missing = Jwts.builder().subject("u") /* .expiration(example) */ '
        '.signWith(key).compact();\n'
        'String safe = Jwts.builder().subject("u").expiration(expiry) /* note */ '
        '.signWith(key).compact();\n',
        encoding="utf-8",
    )
    (tmp_path / "Tokens.kt").write_text(
        'val missing = Jwts.builder().claim("sub", /* .expiration(example) */ user) '
        '.signWith(key).compact()\n'
        'val safe = Jwts.builder().expiration(expiry /* .claim("exp", value) */) '
        '.signWith(key).compact()\n',
        encoding="utf-8",
    )
    (tmp_path / "Tokens.cs").write_text(
        "var missing = new JwtSecurityToken(claims: claims, signingCredentials: "
        "/* expires: example */ credentials);\n"
        "var safe = new JwtSecurityToken(claims: claims, expires: expiry "
        "/* expires: null */, signingCredentials: credentials);\n",
        encoding="utf-8",
    )
    (tmp_path / "go.go").write_text(
        "package tokens\nfunc makeToken() {\n"
        'token := jwt.NewWithClaims(jwt.SigningMethodHS256, jwt.MapClaims{"sub": userID, /* "exp": example */})\n'
        'safe := jwt.NewWithClaims(jwt.SigningMethodHS256, jwt.MapClaims{"sub": userID, "exp": expiry /* note */})\n'
        "_ = token\n_ = safe\n}\n",
        encoding="utf-8",
    )
    (tmp_path / "rust.rs").write_text(
        "fn make_token() {\n"
        "let token = jsonwebtoken::encode(&header, &Claims { sub: user_id, /* exp: example */ }, &key);\n"
        "let safe = jsonwebtoken::encode(&header, &Claims { sub: user_id, exp: expiry /* note */ }, &key);\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "python.py").write_text(
        'missing = jwt.encode({"sub": user_id, # "exp": example\n}, key, algorithm="HS256")\n'
        'safe = jwt.encode({"sub": user_id, # note\n"exp": expiry}, key, algorithm="HS256")\n',
        encoding="utf-8",
    )
    (tmp_path / "ruby.rb").write_text(
        'missing = JWT.encode({ sub: user_id, # exp: example\n}, key, "HS256")\n'
        'safe = JWT.encode({ sub: user_id, # note\nexp: expiry }, key, "HS256")\n',
        encoding="utf-8",
    )
    (tmp_path / "php.php").write_text(
        "<?php\n"
        '$missing = JWT::encode(["sub" => $userId, /* "exp" => $example */], $key, "HS256");\n'
        '$safe = JWT::encode(["sub" => $userId, "exp" => $expiry /* note */], $key, "HS256");\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(semgrep_scanner.shutil, "which", lambda _name: "/usr/bin/semgrep")
    monkeypatch.setattr(semgrep_scanner, "_semgrep_disabled", lambda: False)

    result = check_semgrep(tmp_path)

    assert result["checked"] is True
    assert [
        (item["path"], item["line"])
        for item in result["findings"]
        if item["rule_id"] == "jwt-inline-claims-missing-expiry-hint"
    ] == sorted([
        ("Tokens.cs", 1), ("Tokens.java", 1), ("Tokens.kt", 1), ("app.ts", 1),
        ("go.go", 3), ("php.php", 2), ("python.py", 1), ("ruby.rb", 1), ("rust.rs", 2),
    ])


def test_check_semgrep_collapses_overlapping_registry_and_custom_sink_hits(tmp_path):
    line = "strcpy(destination, untrusted);"
    payload = {"results": [
        {
            "check_id": "registry.c.security.audit.strcpy-overflow",
            "path": str(tmp_path / "src" / "copy.c"),
            "start": {"line": 7, "col": 1, "offset": 120},
            "end": {"line": 7, "col": 30, "offset": 149},
            "extra": {"severity": "ERROR", "message": "Unbounded copy.", "lines": line,
                      "metadata": {"category": "security", "cwe": ["CWE-120"]}},
        },
        {
            "check_id": "local.c-buffer-overflow-taint",
            "path": str(tmp_path / "src" / "copy.c"),
            "start": {"line": 7, "col": 1, "offset": 120},
            "end": {"line": 7, "col": 30, "offset": 149},
            "extra": {"severity": "WARNING", "message": "External data reaches strcpy.",
                      "lines": line,
                      "metadata": {"category": "security", "cwe": "CWE-120",
                                   "confidence": "MEDIUM"}},
        },
    ]}
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run",
               return_value=_mock_run(0, stdout=json.dumps(payload))):
        result = check_semgrep(tmp_path)

    assert len(result["findings"]) == 1
    assert result["findings"][0]["rule_id"] == "registry.c.security.audit.strcpy-overflow"
    assert result["findings"][0]["also_matched_by"] == ["c-buffer-overflow-taint"]


def test_check_semgrep_collapses_overlapping_redos_hint_and_taint_finding(tmp_path):
    line = 'return re.search(r"(a+)+$", request.args.get("value", ""))'
    payload = {"results": [
        {
            "check_id": "local.regex-catastrophic-backtracking",
            "path": str(tmp_path / "app.py"),
            "start": {"line": 4, "col": 9, "offset": 8},
            "end": {"line": 4, "col": 29, "offset": 28},
            "extra": {"severity": "INFO", "message": "Regex pattern may backtrack.", "lines": line,
                      "metadata": {"category": "security", "cwe": "CWE-1333", "hint": True}},
        },
        {
            "check_id": "local.python-regex-redos-taint-hint",
            "path": str(tmp_path / "app.py"),
            "start": {"line": 4, "col": 18, "offset": 17},
            "end": {"line": 4, "col": 49, "offset": 48},
            "extra": {"severity": "WARNING", "message": "Request data reaches a nested-quantifier regex.",
                      "lines": line,
                      "metadata": {"category": "security", "cwe": "CWE-1333", "confidence": "MEDIUM"}},
        },
    ]}
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run",
               return_value=_mock_run(0, stdout=json.dumps(payload))):
        result = check_semgrep(tmp_path)

    assert len(result["findings"]) == 1
    assert {result["findings"][0]["rule_id"], *result["findings"][0].get("also_matched_by", [])} == {
        "regex-catastrophic-backtracking", "python-regex-redos-taint-hint",
    }


def test_check_semgrep_keeps_distinct_same_line_sinks(tmp_path):
    payload = {"results": [
        {
            "check_id": "registry.c.security.audit.strcpy-overflow",
            "path": str(tmp_path / "src" / "copy.c"),
            "start": {"line": 7, "col": 1, "offset": 120},
            "end": {"line": 7, "col": 12, "offset": 131},
            "extra": {"severity": "ERROR", "message": "First sink.",
                      "metadata": {"category": "security", "cwe": ["CWE-120"]}},
        },
        {
            "check_id": "local.c-buffer-overflow-taint",
            "path": str(tmp_path / "src" / "copy.c"),
            "start": {"line": 7, "col": 20, "offset": 139},
            "end": {"line": 7, "col": 31, "offset": 150},
            "extra": {"severity": "WARNING", "message": "Second sink.",
                      "metadata": {"category": "security", "cwe": "CWE-120"}},
        },
    ]}
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run",
               return_value=_mock_run(0, stdout=json.dumps(payload))):
        result = check_semgrep(tmp_path)

    assert len(result["findings"]) == 2
    assert all("also_matched_by" not in finding for finding in result["findings"])


def test_python_path_filter_removes_only_resolved_containment_sink(tmp_path):
    source = (
        "import os\n"
        "from pathlib import Path\n"
        "def safe_download(request):\n"
        "    root = Path('/srv/data')\n"
        "    candidate = (root / request.args['file']).resolve()\n"
        "    resolved_root = root.resolve()\n"
        "    if os.path.commonpath([resolved_root, candidate]) == resolved_root:\n"
        "        return open(candidate)\n"
        "def unsafe_download(root, request):\n"
        "    candidate = (root / request.args['file']).resolve()\n"
        "    return open(candidate)\n"
    )
    path = tmp_path / "downloads.py"
    path.write_text(source, encoding="utf-8")
    lines = source.splitlines()
    safe_line = next(index for index, line in enumerate(lines, 1) if "return open(candidate)" in line)
    unsafe_line = next(index for index, line in enumerate(lines, 1) if "return open(candidate)" in line and index > safe_line)
    results = [
        {"check_id": "local.path-traversal-python-hint", "path": str(path), "start": {"line": line}}
        for line in (safe_line, unsafe_line)
    ]

    filtered = _filter_proven_python_path_containment_findings(results, tmp_path)

    assert [item["start"]["line"] for item in filtered] == [unsafe_line]


def test_java_ecb_fallback_filter_requires_unique_safe_properties_override(tmp_path):
    source_dir = tmp_path / "src/main/java/example"
    resources = tmp_path / "src/main/resources"
    source_dir.mkdir(parents=True)
    resources.mkdir(parents=True)
    java = source_dir / "Crypto.java"
    source = (
        "class Crypto {\n"
        "  void encrypt() throws Exception {\n"
        '    java.util.Properties props = new java.util.Properties();\n'
        '    props.load(getClass().getClassLoader().getResourceAsStream("crypto.properties"));\n'
        '    String algorithm = props.getProperty("cipher", "AES/ECB/PKCS5Padding");\n'
        '    javax.crypto.Cipher cipher = javax.crypto.Cipher.getInstance(algorithm);\n'
        "  }\n"
        "}\n"
    )
    java.write_text(source, encoding="utf-8")
    config = resources / "crypto.properties"
    config.write_text("cipher=AES/CCM/NoPadding\n", encoding="utf-8")
    line = 5
    finding = {"check_id": "local.weak-crypto-ecb", "path": str(java), "start": {"line": line}}

    assert _filter_proven_java_crypto_config_findings([finding], tmp_path) == []

    config.write_text("cipher=AES/ECB/PKCS5Padding\n", encoding="utf-8")
    assert _filter_proven_java_crypto_config_findings([finding], tmp_path) == [finding]

    config.write_text("cipher=AES/CCM/NoPadding\n", encoding="utf-8")
    duplicate = tmp_path / "other" / "crypto.properties"
    duplicate.parent.mkdir()
    duplicate.write_text("cipher=AES/GCM/NoPadding\n", encoding="utf-8")
    assert _filter_proven_java_crypto_config_findings([finding], tmp_path) == [finding]

    duplicate.unlink()
    config.write_text("cipher=AES/CCM/NoPadding\n" + ("#" + "x" * 1_000_001), encoding="utf-8")
    assert _filter_proven_java_crypto_config_findings([finding], tmp_path) == [finding]


def test_go_ssrf_filter_removes_request_and_response_getters_but_keeps_http_clients(tmp_path):
    source = '''package p
import "net/http"
func f(r *http.Request, resp *http.Response, client *CustomClient) {
    r.URL.Query().Get("name")
    resp.Header.Get("Content-Type")
    query := r.URL.Query()
    query.Get("name")
    headers := resp.Header
    headers.Get("Content-Type")
    _ = fmt.Sprintf("name=%s", r.URL.Query().Get("name"))
    http.Get(r.URL.Query().Get("url"))
    client.Get(r.URL.Query().Get("url"))
    {
        query := &http.Client{}
        query.Get("shadowed")
    }
}
'''
    path = tmp_path / "handler.go"
    path.write_text(source, encoding="utf-8")
    lines = source.splitlines()
    result_lines = [
        index for index, line in enumerate(lines, 1)
        if 'Get("name")' in line or 'Get("Content-Type")' in line
        or 'http.Get(' in line or 'client.Get(' in line or 'Get("shadowed")' in line
    ]
    results = [
        {"check_id": "local.ssrf-go-hint", "path": str(path), "start": {"line": line}}
        for line in result_lines
    ]

    filtered = filter_go_ssrf_non_http_get_findings(results, tmp_path)

    assert [item["start"]["line"] for item in filtered] == [11, 12, 15]


def test_check_semgrep_preserves_rule_confidence_and_reports_partial_skips(tmp_path):
    payload = {
        "results": [{
            "check_id": "local.sql-injection-python",
            "path": str(tmp_path / "app.py"),
            "start": {"line": 12},
            "extra": {"severity": "WARNING", "message": "Untrusted SQL flow", "metadata": {
                "category": "security", "confidence": "HIGH",
            }},
        }],
        "errors": [
            {"type": ["Timeout", {}], "rule_id": "local.slow-rule",
             "path": "pkg/query.py", "message": "Rule exceeded timeout\nmore detail"},
            {"type": ["PartialParsing", []], "path": "pkg/partial.py",
             "message": "Parser could not read this file\nmore detail"},
        ],
    }
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run",
               return_value=_mock_run(0, stdout=json.dumps(payload))):
        result = check_semgrep(tmp_path)

    assert result["findings"][0]["confidence"] == "HIGH"
    assert len(result["tools_skipped"]) == 2
    assert "slow-rule" in result["tools_skipped"][0]
    assert "pkg/query.py" in result["tools_skipped"][0]
    assert "PartialParsing" in result["tools_skipped"][1]


def test_semgrep_retries_typescript_type_star_partial_and_maps_findings(tmp_path, monkeypatch):
    from aletheore.static_analysis import semgrep_scanner

    source_path = tmp_path / "packages" / "common" / "index.ts"
    source_path.parent.mkdir(parents=True)
    source_path.write_bytes(
        b"export type * from './types.js';\n"
        b"export function handler(value: string) { return value; }\n"
    )
    original_size = source_path.stat().st_size
    config = tmp_path / "rules.yaml"
    original_result = {
        "check_id": "local.test-rule", "path": str(source_path),
        "start": {"line": 2, "col": 3, "offset": 44},
        "end": {"line": 2, "col": 9, "offset": 50},
    }
    payload = {
        # Semgrep can emit useful findings alongside PartialParsing. Retrying
        # must recover the file without reporting the same hit twice.
        "results": [original_result],
        "errors": [{"type": ["PartialParsing", []], "path": str(source_path), "message": "unsupported export"}],
        "paths": {"scanned": [str(source_path)]},
    }
    calls = []

    def run_payload(binary, configs, targets, repo_path, timeout, project_root=None):
        calls.append((configs, targets, project_root))
        assert project_root is not None
        assert configs == [str(config)]
        staged = Path(targets[0])
        assert staged.relative_to(project_root).as_posix() == "packages/common/index.ts"
        normalized = staged.read_bytes()
        assert len(normalized) == original_size
        assert normalized.startswith(b" " * len(b"export type * from './types.js';"))
        return {
            "results": [{
                "check_id": "local.test-rule", "path": str(staged),
                "start": {"line": 2, "col": 3, "offset": 44},
                "end": {"line": 2, "col": 9, "offset": 50},
            }],
            "errors": [],
            "paths": {"scanned": [str(staged)]},
        }, None

    monkeypatch.setattr(semgrep_scanner, "_run_semgrep_payload", run_payload)
    retried, reason = semgrep_scanner._retry_normalized_javascript_partials(
        "/usr/bin/semgrep", [str(config)], tmp_path, 30, payload,
    )

    assert reason is None
    assert len(calls) == 1
    assert retried["errors"] == []
    assert len(retried["results"]) == 1
    assert retried["results"][0]["check_id"] == "local.test-rule"
    assert Path(retried["results"][0]["path"]).resolve() == source_path.resolve()
    assert retried["results"][0]["start"] == {"line": 2, "col": 3, "offset": 44}
    assert retried["paths"]["scanned"] == [str(source_path.resolve())]
    assert source_path.read_bytes().startswith(b"export type *")


def test_semgrep_retry_keeps_one_mapped_partial_error_when_normalization_is_insufficient(tmp_path, monkeypatch):
    from aletheore.static_analysis import semgrep_scanner

    source_path = tmp_path / "src" / "entry.ts"
    source_path.parent.mkdir(parents=True)
    source_path.write_bytes(b"export type * from './types.js';\nconst broken = <>\n")
    original_error = {
        "type": ["PartialParsing", []], "code": 3, "path": str(source_path),
        "start": {"line": 7, "col": 2}, "message": "same parser diagnostic",
    }
    payload = {"results": [], "errors": [original_error], "paths": {"scanned": [str(source_path)]}}

    def run_payload(binary, configs, targets, repo_path, timeout, project_root=None):
        assert project_root is not None
        staged_path = Path(targets[0])
        return {
            "results": [],
            "errors": [{
                "type": ["PartialParsing", []], "code": 3, "path": str(staged_path),
                "start": {"line": 7, "col": 2}, "message": "same parser diagnostic",
            }],
            "paths": {"scanned": [str(staged_path)]},
        }, None

    monkeypatch.setattr(semgrep_scanner, "_run_semgrep_payload", run_payload)
    retried, reason = semgrep_scanner._retry_normalized_javascript_partials(
        "/usr/bin/semgrep", ["/tmp/rules.yaml"], tmp_path, 30, payload,
    )

    assert reason is None
    assert len(retried["errors"]) == 1
    assert semgrep_scanner._semgrep_error_type(retried["errors"][0]) == "partialparsing"
    assert Path(retried["errors"][0]["path"]).resolve() == source_path.resolve()
    assert retried["errors"][0]["message"] == "same parser diagnostic"


@pytest.mark.parametrize(
    ("change",),
    [
        ({"start": {"line": 8, "col": 2}},),
        ({"start": {"line": 7, "col": 3}},),
        ({"message": "different diagnostic"},),
    ],
)
def test_semgrep_error_identity_preserves_distinct_locations_and_messages(tmp_path, change):
    from aletheore.static_analysis.semgrep_scanner import _semgrep_error_identity

    base = {
        "type": ["PartialParsing", []], "code": 3, "path": str(tmp_path / "entry.ts"),
        "start": {"line": 7, "col": 2}, "message": "same parser diagnostic",
    }
    distinct = {**base, **change}
    assert _semgrep_error_identity(base, tmp_path) != _semgrep_error_identity(distinct, tmp_path)


def test_real_semgrep_recovers_typescript_type_star_export_with_same_line_mapping(tmp_path):
    import shutil

    from aletheore.static_analysis import semgrep_scanner

    binary = shutil.which("semgrep")
    if binary is None:
        pytest.skip("real Semgrep is not installed")
    source_path = tmp_path / "packages" / "common" / "index.ts"
    source_path.parent.mkdir(parents=True)
    source_path.write_text(
        "export type * from './types.js';\nconsole.log('type-star-marker');\n",
        encoding="utf-8",
    )
    config = tmp_path / "rules.yaml"
    config.write_text(
        "rules:\n"
        "  - id: type-star-marker\n"
        "    languages: [typescript]\n"
        "    severity: WARNING\n"
        "    message: marker\n"
        "    pattern: console.log(...)\n",
        encoding="utf-8",
    )

    payload, error = semgrep_scanner._run_semgrep_payload(
        binary, [str(config)], [str(source_path)], tmp_path, 180,
    )
    assert error is None and payload is not None
    assert any(
        isinstance(item, dict) and semgrep_scanner._semgrep_error_type(item) == "partialparsing"
        for item in payload.get("errors", [])
    ), payload

    recovered, retry_error = semgrep_scanner._retry_normalized_javascript_partials(
        binary, [str(config)], tmp_path, 180, payload,
    )

    assert retry_error is None
    assert not any(
        isinstance(item, dict) and semgrep_scanner._semgrep_error_type(item) == "partialparsing"
        for item in recovered.get("errors", [])
    )
    assert len(recovered["results"]) == 1
    finding, = recovered["results"]
    assert Path(finding["path"]).resolve() == source_path.resolve()
    assert finding["start"]["line"] == 2


def test_javascript_html_comment_regex_normalization_preserves_offsets_and_non_code_text():
    from aletheore.static_analysis.source_normalization import (
        mask_javascript_html_comment_dotall_regexes,
        escape_jsx_url_attribute_ampersands,
        normalize_javascript_html_comment_regexes,
    )

    source = (
        b'// /<!--[\\s\\S]*?-->/g must stay a comment\n'
        b'const example = "/<!--[\\s\\S]*?-->/g";\n'
        b'const result = input.replace(/<!--[\\s\\S]*?-->/g, " ");\n'
    )

    normalized = mask_javascript_html_comment_dotall_regexes(source)

    assert len(normalized) == len(source)
    assert b'// /<!--[\\s\\S]*?-->/g must stay a comment' in normalized
    assert b'const example = "/<!--[\\s\\S]*?-->/g";' in normalized
    assert b'input.replace(/\\x3c!--[^]*?-->/g, " ")' in normalized

    short_source = b'if (/<!--/.test(value)) return false; // literal remains in the original file\n'
    escaped, insertions = normalize_javascript_html_comment_regexes(short_source)
    assert escaped == b'if (/\\x3c!--/.test(value)) return false; // literal remains in the original file\n'
    assert len(escaped) == len(short_source) + 3
    assert len(insertions) == 1
    assert short_source[insertions[0]:insertions[0] + 1] == b"<"

    jsx = (
        b'<a href="https://example.test/?a=1&b=2&amp;c=3">x</a>\n'
        b"<a href='https://example.test/?x=1&y=2'>y</a>\n"
        b'const text = "a&b";\n'
    )
    encoded, ampersands = escape_jsx_url_attribute_ampersands(jsx)
    assert encoded == (
        b'<a href="https://example.test/?a=1&amp;b=2&amp;c=3">x</a>\n'
        b"<a href='https://example.test/?x=1&amp;y=2'>y</a>\n"
        b'const text = "a&b";\n'
    )
    assert len(ampersands) == 2
    assert all(jsx[position:position + 1] == b"&" for position in ampersands)


def test_typescript_variance_normalization_preserves_offsets_and_parses():
    from tree_sitter import Parser

    from aletheore.scanner.graph import TS_LANGUAGE
    from aletheore.static_analysis.source_normalization import mask_typescript_variance_annotations

    source = (
        b"export interface Box<\n"
        b"  /** variance annotation */\n"
        b"  out T extends object,\n"
        b"  in I = never\n"
        b"> { value: T; accept(value: I): void }\n"
    )
    normalized = mask_typescript_variance_annotations(source)

    assert len(normalized) == len(source)
    assert normalized.count(b"\n") == source.count(b"\n")
    assert not Parser(TS_LANGUAGE).parse(normalized).root_node.has_error


def test_typescript_variance_normalization_does_not_mask_runtime_out_identifier():
    from aletheore.static_analysis.source_normalization import mask_typescript_variance_annotations

    source = (
        b"interface Box<out T> { value: T }\n"
        b"out in objectValue;\n"
        b"const text = out as string;\n"
        b"const matched = f(value, out instanceof Other);\n"
    )

    normalized = mask_typescript_variance_annotations(source)

    assert len(normalized) == len(source)
    assert b"interface Box<    T>" in normalized
    assert b"out in objectValue;" in normalized
    assert b"const text = out as string;" in normalized
    assert b"out instanceof Other" in normalized


def test_typescript_variance_normalization_finds_inline_and_namespace_declarations():
    from tree_sitter import Parser

    from aletheore.scanner.graph import TS_LANGUAGE
    from aletheore.static_analysis.source_normalization import mask_typescript_variance_annotations

    source = (
        b"interface A<in T> {}; export interface B<out U> {};\n"
        b"namespace N { export interface Foo<in V> {} }\n"
        b'const documentation = "interface Ignored<out X>";\n'
    )

    normalized = mask_typescript_variance_annotations(source)

    assert len(normalized) == len(source)
    assert b"interface A<   T>" in normalized
    assert b"interface B<    U>" in normalized
    assert b"interface Foo<   V>" in normalized
    assert b'"interface Ignored<out X>"' in normalized
    assert not Parser(TS_LANGUAGE).parse(normalized).root_node.has_error


def test_real_semgrep_recovers_javascript_html_comment_regex_with_same_line_mapping(tmp_path):
    import shutil

    from aletheore.static_analysis import semgrep_scanner

    binary = shutil.which("semgrep")
    if binary is None:
        pytest.skip("real Semgrep is not installed")
    source_path = tmp_path / "scripts" / "sanitize.mjs"
    source_path.parent.mkdir(parents=True)
    source_path.write_text(
        'const cleaned = html.replace(/<!--[\\s\\S]*?-->/g, " ");\n'
        'const denied = /<!--/.test(question); console.log("html-comment-regex-marker");\n',
        encoding="utf-8",
    )
    config = tmp_path / "rules.yaml"
    config.write_text(
        "rules:\n"
        "  - id: html-comment-regex-marker\n"
        "    languages: [javascript]\n"
        "    severity: WARNING\n"
        "    message: marker\n"
        '    pattern: console.log("html-comment-regex-marker")\n',
        encoding="utf-8",
    )

    payload = {
        "results": [],
        "errors": [{
            "type": ["PartialParsing", []],
            "path": str(source_path),
            "message": "Semgrep parser rejected the HTML-comment regex literal",
        }],
        "paths": {"scanned": []},
    }

    recovered, retry_error = semgrep_scanner._retry_normalized_javascript_partials(
        binary, [str(config)], tmp_path, 180, payload,
    )

    assert retry_error is None
    assert not any(
        isinstance(item, dict) and semgrep_scanner._semgrep_error_type(item) == "partialparsing"
        for item in recovered.get("errors", [])
    )
    assert len(recovered["results"]) == 1
    finding, = recovered["results"]
    assert Path(finding["path"]).resolve() == source_path.resolve()
    assert finding["start"]["line"] == 2
    original = source_path.read_bytes()
    marker_offset = original.index(b"console.log")
    assert finding["start"].get("offset") == marker_offset
    assert finding["start"].get("col") == len(original[original.rfind(b"\n", 0, marker_offset) + 1:marker_offset]) + 1


def test_real_semgrep_recovers_jsx_url_ampersand_with_original_location_mapping(tmp_path):
    import shutil

    from aletheore.static_analysis import semgrep_scanner

    binary = shutil.which("semgrep")
    if binary is None:
        pytest.skip("real Semgrep is not installed")
    source_path = tmp_path / "site" / "footer.tsx"
    source_path.parent.mkdir(parents=True)
    source_path.write_text(
        'const denied = /<!--/.test("x"); export const Footer = () => <a href="https://example.test/?utm_source=badge&utm_medium=referral">Status</a>; console.log("jsx-url-marker");\n',
        encoding="utf-8",
    )
    config = tmp_path / "rules.yaml"
    config.write_text(
        "rules:\n"
        "  - id: jsx-url-marker\n"
        "    languages: [typescript]\n"
        "    severity: WARNING\n"
        "    message: marker\n"
        '    pattern: console.log("jsx-url-marker")\n',
        encoding="utf-8",
    )
    payload = {
        "results": [],
        "errors": [{"type": ["PartialParsing", []], "path": str(source_path), "message": "raw JSX query separator rejected"}],
        "paths": {"scanned": []},
    }

    recovered, retry_error = semgrep_scanner._retry_normalized_javascript_partials(
        binary, [str(config)], tmp_path, 60, payload,
    )

    assert retry_error is None
    assert not any(
        isinstance(item, dict) and semgrep_scanner._semgrep_error_type(item) == "partialparsing"
        for item in recovered.get("errors", [])
    )
    finding, = recovered["results"]
    original = source_path.read_bytes()
    marker_offset = original.index(b"console.log")
    assert finding["start"]["offset"] == marker_offset
    assert finding["start"]["line"] == 1
    assert finding["start"]["col"] == marker_offset + 1


def test_findings_in_conventional_test_sources_are_retained_as_collapsed_hints(tmp_path):
    from aletheore.static_analysis.semgrep_scanner import _is_test_source

    assert _is_test_source("src/test/java/AccountTest.java")
    assert _is_test_source("src/test/routes.test.ts")
    assert not _is_test_source("src/contest_routes.py")
    payload = {"results": [
        {
            "check_id": "registry.security.example-rule",
            "path": str(tmp_path / "tests" / "test_routes.py"),
            "start": {"line": 12},
            "extra": {"severity": "ERROR", "message": "Dangerous API", "metadata": {"category": "security"}},
        },
        {
            "check_id": "registry.security.example-rule",
            "path": str(tmp_path / "src" / "contest_routes.py"),
            "start": {"line": 12},
            "extra": {"severity": "ERROR", "message": "Dangerous API", "metadata": {"category": "security"}},
        },
    ]}
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run",
               return_value=_mock_run(1, stdout=json.dumps(payload))):
        findings = check_semgrep(tmp_path)["findings"]

    assert findings[0]["path"] == "tests/test_routes.py"
    assert findings[0]["test_code"] is True
    assert findings[0]["hint"] is True
    assert "test_code" not in findings[1]
    assert "hint" not in findings[1]


def test_findings_inside_rust_cfg_test_modules_are_collapsed_as_hints(tmp_path):
    source = tmp_path / "src" / "server.rs"
    source.parent.mkdir()
    source.write_text(
        "pub fn serve() {}\n\n"
        "#[cfg(test)]\n"
        "mod checks {\n"
        "    fn helper() { value.unwrap(); }\n"
        "}\n",
        encoding="utf-8",
    )
    payload = {"results": [{
        "check_id": "registry.security.example-rule",
        "path": str(source),
        "start": {"line": 5},
        "extra": {"severity": "ERROR", "message": "Potential panic", "metadata": {"category": "security"}},
    }]}

    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run",
               return_value=_mock_run(1, stdout=json.dumps(payload))):
        findings = check_semgrep(tmp_path)["findings"]

    assert findings[0]["test_code"] is True
    assert findings[0]["hint"] is True


@pytest.mark.parametrize("extension", [
    ".c", ".cpp", ".cs", ".go", ".java", ".js", ".kt", ".php",
    ".py", ".rb", ".rs", ".swift", ".ts",
])
def test_test_source_path_detection_covers_every_supported_language(extension):
    from aletheore.static_analysis.semgrep_scanner import _is_test_source

    assert _is_test_source(f"src/tests/account_test{extension}")
    assert _is_test_source(f"src/test/AccountTest{extension}")
    assert _is_test_source(f"src/specs/account.spec{extension}")
    assert not _is_test_source(f"src/contest/account{extension}")
    assert not _is_test_source(f"src/contest_routes{extension}")


@pytest.mark.parametrize(("extension", "source"), [
    (".c", "void test_example(void) {}\n"),
    (".cpp", "void test_example() {}\n"),
    (".cs", "class Checks { [Fact] public void Example() {} }\n"),
    (".go", "func TestExample(t *testing.T) {}\n"),
    (".java", "class Checks { @Test void example() {} }\n"),
    (".js", "test('example', () => { run(); });\n"),
    (".kt", "class Checks {\n    @Test fun example() { println(\"x\") }\n}\n"),
    (".php", "<?php class Checks { public function testExample(): void {} }\n"),
    (".py", "def test_example():\n    pass\n"),
    (".rb", "describe 'checks' do\n  it 'works' do\n  end\nend\n"),
    (".rs", "#[test]\nfn test_example() {}\n"),
    (".swift", "func testExample() {}\n"),
    (".ts", "it('example', () => { run(); });\n"),
])
def test_inline_test_detection_covers_all_supported_languages(tmp_path, extension, source):
    from aletheore.static_analysis.semgrep_scanner import _inline_test_spans

    relative = f"src/module{extension}"
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")

    spans = _inline_test_spans(tmp_path, relative)

    assert spans, f"inline test marker was not recognized for {extension}"


def test_semgrep_scans_h6_in_default_ignored_test_directories(tmp_path):
    test_source = tmp_path / "tests" / "Clock.py"
    test_source.parent.mkdir()
    test_source.write_text('requests.get("https://example.invalid")\n', encoding="utf-8")
    rule_id = "test-network-or-clock-dependency"

    def fake_run(command, **_kwargs):
        if str(_CUSTOM_RULES_DIR / f"{rule_id}.yaml") in command and "--config=auto" not in command:
            stage_dir = next(arg for arg in command if "aletheore-test-hints-" in arg)
            staged_path = str(Path(stage_dir) / "test_0.py")
            payload = {"results": [{
                "check_id": f"local.{rule_id}", "path": staged_path,
                "start": {"line": 1}, "extra": {"severity": "INFO", "message": "real clock/network",
                "metadata": {"category": "correctness", "confidence": "LOW"}},
            }], "errors": [], "paths": {"scanned": [staged_path]}}
        else:
            payload = {"results": [], "errors": [], "paths": {"scanned": []}}
        return _mock_run(0, stdout=json.dumps(payload))

    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner._prepare_semgrep_cache", return_value=None), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", side_effect=fake_run) as run:
        result = check_semgrep(tmp_path, timeout=10)

    assert run.call_count == 2
    finding = next(item for item in result["findings"] if item["rule_id"] == rule_id)
    assert finding["path"] == "tests/Clock.py"
    assert finding["test_code"] is True
    assert finding["hint"] is True


def test_check_semgrep_reports_fixpoint_timeouts_and_marks_the_file_incomplete(tmp_path):
    source = tmp_path / "pkg" / "view.py"
    payload = {
        "results": [],
        "errors": [],
        "time": {"fixpoint_timeouts": [{
            "error_type": "Fixpoint timeout",
            "severity": "warn",
            "message": (
                f"Fixpoint timeout while performing taint analysis at {source}:20:4 "
                "[rules: 3, first: local.python-xss-taint]"
            ),
            "location": {"path": str(source)},
        }]},
    }
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run",
               return_value=_mock_run(0, stdout=json.dumps(payload))):
        result = check_semgrep(tmp_path)

    assert result["checked"] is True
    assert len(result["tools_skipped"]) == 1
    assert "rule python-xss-taint timed out" in result["tools_skipped"][0]
    assert "pkg/view.py" in result["tools_skipped"][0]
    assert "3 taint rules hit a fixpoint timeout" in result["tools_skipped"][0]


def test_fixpoint_timeout_retry_replaces_partial_local_results_and_clears_recovered_timeout(tmp_path):
    from aletheore.static_analysis.semgrep_scanner import _retry_local_fixpoint_timeout_files

    source = tmp_path / "pkg" / "view.py"
    source.parent.mkdir()
    source.write_text("VALUE = 1\n", encoding="utf-8")
    retry_finding = {
        "check_id": "local.python-xss-taint", "path": str(source), "start": {"line": 1},
        "extra": {"severity": "WARNING", "message": "Recovered finding", "metadata": {}},
    }
    registry_timeout = {
        "type": "Timeout", "rule_id": "registry.rule", "path": str(source),
        "message": "registry timeout stays visible",
    }
    payload = {
        "results": [{
            "check_id": "local.python-xss-taint", "path": str(source), "start": {"line": 2},
            "extra": {"severity": "WARNING", "message": "Partial finding", "metadata": {}},
        }],
        "errors": [{
            "type": "Timeout", "rule_id": "local.python-xss-taint", "path": str(source),
            "message": "fixpoint timed out",
        }, registry_timeout],
        "paths": {"scanned": []},
    }
    retry_payload = {"results": [retry_finding], "errors": [], "paths": {"scanned": [str(source)]}}
    with patch("aletheore.static_analysis.semgrep_scanner._run_semgrep_payload",
               return_value=(retry_payload, None)) as run:
        recovered = _retry_local_fixpoint_timeout_files(
            "/usr/bin/semgrep", tmp_path / "rules.yaml", tmp_path, 30,
            payload, {"python-xss-taint"},
        )

    assert run.call_args.args == (
        "/usr/bin/semgrep", [str(tmp_path / "rules.yaml")], [str(source)], tmp_path, 30,
    )
    assert recovered["results"] == [retry_finding]
    assert recovered["errors"] == [registry_timeout]
    assert recovered["paths"]["scanned"] == [str(source)]


def test_fixpoint_timeout_retry_isolates_the_still_timed_out_rule(tmp_path):
    import yaml

    from aletheore.static_analysis.semgrep_scanner import _retry_local_fixpoint_timeout_files

    source = tmp_path / "map.js"
    source.write_text("fetch('/api/map');\n", encoding="utf-8")
    config = tmp_path / "combined.yaml"
    config.write_text(
        "rules:\n"
        "  - id: ssrf-javascript-hint\n    languages: [javascript]\n    severity: WARNING\n    message: SSRF\n    pattern: fetch(...)\n"
        "  - id: unrelated-rule\n    languages: [javascript]\n    severity: WARNING\n    message: other\n    pattern: console.log(...)\n",
        encoding="utf-8",
    )
    timed_out = {
        "type": "Timeout", "rule_id": "ssrf-javascript-hint", "path": str(source),
        "message": "fixpoint timed out",
    }
    broad_finding = {
        "check_id": "local.unrelated-rule", "path": str(source), "start": {"line": 1},
        "extra": {"severity": "WARNING", "message": "unrelated finding", "metadata": {}},
    }
    isolated_finding = {
        "check_id": "local.ssrf-javascript-hint", "path": str(source), "start": {"line": 1},
        "extra": {"severity": "WARNING", "message": "isolated finding", "metadata": {}},
    }
    calls = []

    def run_payload(binary, configs, targets, repo_path, timeout, **kwargs):
        calls.append((configs, targets))
        if configs == [str(config)]:
            return {
                "results": [broad_finding], "errors": [timed_out],
                "paths": {"scanned": [str(source)]},
            }, None
        isolated = yaml.safe_load(Path(configs[0]).read_text(encoding="utf-8"))
        assert [rule["id"] for rule in isolated["rules"]] == ["ssrf-javascript-hint"]
        assert kwargs == {"rule_timeout_seconds": 60}
        return {"results": [isolated_finding], "errors": [], "paths": {"scanned": [str(source)]}}, None

    with patch("aletheore.static_analysis.semgrep_scanner._run_semgrep_payload", side_effect=run_payload):
        recovered = _retry_local_fixpoint_timeout_files(
            "/usr/bin/semgrep", config, tmp_path, 30,
            {"results": [], "errors": [timed_out], "paths": {"scanned": []}},
            {"ssrf-javascript-hint", "unrelated-rule"},
        )

    assert len(calls) == 2
    assert recovered["results"] == [broad_finding, isolated_finding]
    assert recovered["errors"] == []
    assert recovered["paths"]["scanned"] == [str(source)]


def test_fixpoint_timeout_retry_keeps_retry_timeout_visible(tmp_path):
    from aletheore.static_analysis.semgrep_scanner import _retry_local_fixpoint_timeout_files

    source = tmp_path / "view.py"
    payload = {
        "results": [],
        "errors": [{"type": "Timeout", "rule_id": "local.python-xss-taint", "path": str(source)}],
    }
    retry_error = {"type": "Timeout", "rule_id": "local.python-xss-taint", "path": str(source)}
    with patch("aletheore.static_analysis.semgrep_scanner._run_semgrep_payload",
               return_value=({"results": [], "errors": [retry_error]}, None)):
        recovered = _retry_local_fixpoint_timeout_files(
            "/usr/bin/semgrep", tmp_path / "rules.yaml", tmp_path, 30,
            payload, {"python-xss-taint"},
        )

    assert recovered["errors"] == [retry_error]


def test_fixpoint_timeout_file_is_not_written_to_local_semgrep_cache(tmp_path):
    from aletheore.file_cache import _hash_one, open_cache
    from aletheore.static_analysis.semgrep_scanner import (
        _SEMGREP_CACHE_KIND,
        _cache_custom_results,
        _include_fixpoint_timeouts_as_errors,
    )

    repo = tmp_path / "repo"
    (repo / ".aletheore").mkdir(parents=True)
    source = repo / "view.py"
    source.write_text("VALUE = 'untrusted'\n", encoding="utf-8")
    digest = _hash_one(source)
    payload = {
        "results": [{"check_id": "local.python-xss-taint", "path": str(source)}],
        "errors": [],
        "paths": {"scanned": [str(source)]},
        "time": {"fixpoint_timeouts": [{
            "message": f"Fixpoint timeout at {source}:1:0 [rules: 1, first: local.python-xss-taint]",
            "location": {"path": str(source)},
        }]},
    }
    plan = {
        "version": "test-version",
        "jobs": [(source, "view.py")],
        "hashes": {"view.py": digest},
    }
    _include_fixpoint_timeouts_as_errors(payload)
    _cache_custom_results(repo, plan, payload, {"python-xss-taint"})

    cache = open_cache(repo)
    try:
        assert cache.get_many(_SEMGREP_CACHE_KIND, "test-version", {"view.py": digest}) == {}
    finally:
        cache.close()


def test_low_confidence_custom_rule_is_always_an_info_hint(tmp_path):
    payload = {"results": [{
        "check_id": "local.broad-hint",
        "path": str(tmp_path / "app.py"),
        "start": {"line": 4},
        "extra": {"severity": "WARNING", "message": "Review context", "metadata": {
            "confidence": "LOW",
            "precision_validation": {"sample_size": 50, "precision": 0.95},
        }},
    }]}
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run",
               return_value=_mock_run(0, stdout=json.dumps(payload))):
        finding = check_semgrep(tmp_path)["findings"][0]

    assert finding["confidence"] == "LOW"
    assert finding["hint"] is True


def test_local_semgrep_cache_reuses_custom_findings_for_unchanged_files(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".aletheore").mkdir()
    source = repo / "app.py"
    source.write_text("def walk(node):\n    return walk(node.child)\n", encoding="utf-8")
    rule_id = "python-unbounded-recursion"
    finding = {
        "check_id": f"src.aletheore.static_analysis.semgrep_rules.{rule_id}",
        "path": str(source),
        "start": {"line": 2},
        "extra": {"severity": "WARNING", "message": "Unbounded recursion", "metadata": {
            "category": "correctness", "confidence": "MEDIUM", "hint": True,
        }},
    }
    full_scan = {"results": [finding], "errors": [], "paths": {"scanned": [str(source)]}}
    registry_only = {"results": [], "errors": [], "paths": {"scanned": [str(source)]}}
    mocked_runs = [
        _mock_run(0, stdout="semgrep 1.177.0\n"),  # cache-key tool version
        _mock_run(1, stdout=json.dumps(full_scan)),  # initial combined registry + local run
        _mock_run(0, stdout="semgrep 1.177.0\n"),
        _mock_run(0, stdout=json.dumps(registry_only)),  # unchanged: registry only
    ]
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", side_effect=mocked_runs) as run:
        first = check_semgrep(repo)
        second = check_semgrep(repo)

    assert first["findings"][0]["rule_id"] == rule_id
    assert second["findings"][0]["rule_id"] == rule_id
    assert "--config=auto" in run.call_args_list[-1].args[0]
    assert str(_CUSTOM_RULES_DIR) not in run.call_args_list[-1].args[0]
    assert run.call_count == 4


def test_local_semgrep_cache_rescans_changed_file_and_replaces_old_result(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".aletheore").mkdir()
    source = repo / "app.py"
    source.write_text("def walk(node):\n    return walk(node.child)\n", encoding="utf-8")
    unchanged = repo / "other.py"
    unchanged.write_text("VALUE = 1\n", encoding="utf-8")
    rule_id = "python-unbounded-recursion"

    def result(line):
        return {
            "results": [{
                "check_id": f"local.{rule_id}", "path": str(source), "start": {"line": line},
                "extra": {"severity": "WARNING", "message": "Unbounded recursion", "metadata": {
                    "category": "correctness", "confidence": "MEDIUM", "hint": True,
                }},
            }],
            "errors": [],
            "paths": {"scanned": [str(source), str(unchanged)]},
        }

    mocked_runs = [
        _mock_run(0, stdout="semgrep 1.177.0\n"),
        _mock_run(1, stdout=json.dumps(result(2))),  # seed
        _mock_run(0, stdout="semgrep 1.177.0\n"),
        _mock_run(0, stdout=json.dumps({"results": [], "errors": [], "paths": {"scanned": [str(source), str(unchanged)]}})),
        _mock_run(1, stdout=json.dumps(result(3))),  # changed file's local-only result
    ]
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", side_effect=mocked_runs) as run:
        check_semgrep(repo)
        source.write_text("def walk(node):\n    child = node.child\n    return walk(child)\n", encoding="utf-8")
        changed = check_semgrep(repo)

    assert [item["line"] for item in changed["findings"] if item["rule_id"] == rule_id] == [3]
    local_command = run.call_args_list[-1].args[0]
    assert any(
        Path(value).name.startswith("aletheore-semgrep-rules-")
        for value in local_command
    )
    assert str(source) in local_command


def test_semgrep_cache_is_disabled_for_hosted_untrusted_scans(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".aletheore").mkdir()
    monkeypatch.setenv("ALETHEORE_DISABLE_LOCAL_SCAN_CACHE", "1")
    payload = {"results": [], "errors": [], "paths": {"scanned": []}}
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run",
               return_value=_mock_run(0, stdout=json.dumps(payload))) as run:
        result = check_semgrep(repo)

    assert result["checked"] is True
    assert run.call_count == 1
    command = run.call_args.args[0]
    assert "--config=auto" in command
    custom_config = next(
        command[index + 1]
        for index, value in enumerate(command[:-1])
        if value == "--config" and command[index + 1] != "auto"
    )
    assert Path(custom_config).name.startswith("aletheore-semgrep-rules-")
    assert Path(custom_config).is_file()
    assert Path(custom_config).with_suffix("").joinpath("path-traversal.yaml").is_file()


def test_semgrep_cache_rechecks_a_hit_changed_during_registry_scan(tmp_path):
    from aletheore.file_cache import _hash_one
    from aletheore.static_analysis.semgrep_scanner import _run_incremental_semgrep

    source = tmp_path / "app.py"
    source.write_text("VALUE = 1\n", encoding="utf-8")
    old_digest = _hash_one(source)
    stale = {"check_id": "local.python-unbounded-recursion", "path": "app.py"}
    fresh = {"check_id": "local.python-unbounded-recursion", "path": str(source)}
    calls = []

    def run_payload(_binary, configs, targets, _repo_path, _timeout):
        calls.append((configs, targets, _timeout))
        if configs == ["auto"]:
            source.write_text("VALUE = 2\n", encoding="utf-8")
            return {"results": [], "errors": [], "paths": {"scanned": []}}, None
        return {"results": [fresh], "errors": [], "paths": {"scanned": [str(source)]}}, None

    plan = {
        "jobs": [(source, "app.py")],
        "hashes": {"app.py": old_digest},
        "hits": {"app.py": [stale]},
        "missing": [],
    }
    with patch("aletheore.static_analysis.semgrep_scanner._run_semgrep_payload", side_effect=run_payload):
        payload, error = _run_incremental_semgrep("/usr/bin/semgrep", tmp_path, None, plan)

    assert error is None
    assert payload["results"] == [fresh]
    assert calls[1][1] == [str(source)]
    assert calls[0][2] is None and calls[1][2] is None


def test_relative_path_normalizes_to_forward_slashes_even_on_windows(tmp_path, monkeypatch):
    # Real bug found on Windows CI: _relative_path used str(Path(...)),
    # which renders with the OS's native separator - a backslash-joined
    # path on Windows (confirmed live: a real semgrep finding came back as
    # 'pkg\\queries.go') - while every other path in this codebase's
    # evidence (graph.py's _rel(), secrets.py's iter_all_files,
    # mcp_server.py's _search_files) uses .as_posix() specifically so
    # paths are comparable and joinable regardless of the scanning host's
    # OS. This can't be reproduced by just running on this (POSIX) machine
    # - str(PosixPath(...)) already uses forward slashes here, so the bug
    # is invisible on the exact platform this suite normally runs on.
    # Simulates Windows' real Path.relative_to() return shape directly (a
    # PureWindowsPath, exactly what a real Windows host's pathlib returns)
    # rather than requiring an actual Windows machine to prove the fix.
    from pathlib import Path, PureWindowsPath

    repo = tmp_path / "repo"
    repo.mkdir()
    raw_path = str(repo / "pkg" / "queries.go")
    expected_target = repo.resolve() / "pkg" / "queries.go"
    windows_relative = PureWindowsPath("pkg", "queries.go")
    original_relative_to = Path.relative_to

    def patched_relative_to(self, other):
        # Scoped to this exact call (matching this test's own resolved
        # paths) rather than every Path.relative_to() call process-wide -
        # a global patch also intercepts pytest's own internal path
        # handling, corrupting unrelated test IDs/output.
        if self == expected_target and other == repo.resolve():
            return windows_relative
        return original_relative_to(self, other)

    monkeypatch.setattr(Path, "relative_to", patched_relative_to)

    result = _relative_path(raw_path, repo)

    assert result == "pkg/queries.go"
    assert "\\" not in result


def test_check_semgrep_survives_explicit_null_in_nested_fields(tmp_path):
    # Real bug found via audit (2026-09-21): dict.get(key, default) only
    # ever applies its default when the key is ABSENT, not when it's
    # present with an explicit `null` value - semgrep can and does emit
    # "extra": null or "metadata": null on some result shapes. Before this
    # fix, extra.get("metadata", {}).get("category", "") would raise
    # AttributeError the moment "metadata" was present-but-null (the outer
    # .get returns None, not {}), uncaught anywhere between here and
    # check_static_analysis's per-scanner loop - one malformed finding
    # aborted the whole static-analysis pass instead of just itself.
    payload = {
        "results": [
            {
                "check_id": "go.lang.some-rule",
                "path": str(tmp_path / "a.go"),
                "start": None,
                "extra": {"severity": "WARNING", "message": "m", "metadata": None},
            },
            {
                "check_id": "go.lang.other-rule",
                "path": str(tmp_path / "b.go"),
                "start": {"line": 9},
                "extra": None,
            },
        ]
    }
    mock_result = _mock_run(1, stdout=json.dumps(payload))

    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", return_value=mock_result):
        result = check_semgrep(tmp_path)

    assert result["checked"] is True
    assert len(result["findings"]) == 2
    assert result["findings"][0]["line"] == 0
    assert result["findings"][1]["message"] == ""


def test_check_semgrep_rewrites_a_local_custom_rule_id_to_its_short_form(tmp_path):
    # Real bug found live: Semgrep dot-joins a locally-loaded rule's full
    # load path into check_id (e.g.
    # ".../static_analysis/semgrep_rules/oauth-state-not-random" becomes
    # "static.analysis.semgrep_rules.oauth-state-not-random") - unusable in
    # a PR comment. Only rewritten for rules this package actually ships,
    # never for registry rule ids.
    payload = {
        "results": [
            {
                "check_id": "src.aletheore.static_analysis.semgrep_rules.oauth-state-not-random",
                "path": str(tmp_path / "app.py"),
                "start": {"line": 4},
                "extra": {"severity": "WARNING", "message": "msg", "metadata": {}},
            }
        ]
    }
    mock_result = _mock_run(1, stdout=json.dumps(payload))

    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", return_value=mock_result):
        result = check_semgrep(tmp_path)

    assert result["findings"][0]["rule_id"] == "oauth-state-not-random"


def test_check_semgrep_excludes_ignored_directories(tmp_path):
    (tmp_path / "node_modules").mkdir()
    payload = {
        "results": [
            {
                "check_id": "some.rule",
                "path": str(tmp_path / "node_modules" / "pkg" / "app.py"),
                "start": {"line": 1},
                "extra": {"severity": "INFO", "message": "msg", "metadata": {}},
            },
            {
                "check_id": "some.rule",
                "path": str(tmp_path / "app.py"),
                "start": {"line": 1},
                "extra": {"severity": "INFO", "message": "msg", "metadata": {}},
            },
        ]
    }
    mock_result = _mock_run(0, stdout=json.dumps(payload))

    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", return_value=mock_result):
        result = check_semgrep(tmp_path)

    assert [f["path"] for f in result["findings"]] == ["app.py"]


def test_check_semgrep_treats_a_fatal_exit_code_as_a_real_failure(tmp_path):
    # Real bug found live: --config=auto combined with --metrics=off is a
    # hard Semgrep error (exit 2, empty stdout) - json.loads("{}") on the
    # empty fallback would silently report "checked: True, zero findings"
    # for a scan that never actually ran. Exit 2 with no structured error must
    # surface as a real failure instead.
    mock_result = _mock_run(2, stdout="", stderr="fatal config error")

    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", return_value=mock_result):
        result = check_semgrep(tmp_path)

    assert result["checked"] is False
    assert "fatal config error" in result["reason"]


def test_run_semgrep_payload_retains_structured_partial_parse_from_exit_two(tmp_path, monkeypatch):
    from aletheore.static_analysis import semgrep_scanner

    payload = {
        "results": [],
        "errors": [{"type": ["PartialParsing", []], "path": str(tmp_path / "partial.mjs")}],
        "paths": {"scanned": []},
    }
    monkeypatch.setattr(
        semgrep_scanner.subprocess,
        "run",
        lambda *_args, **_kwargs: _mock_run(2, stdout=json.dumps(payload)),
    )

    actual, error = semgrep_scanner._run_semgrep_payload(
        "/usr/bin/semgrep", ["rules.yaml"], ["partial.mjs"], tmp_path, 30,
    )

    assert error is None
    assert actual == payload


def test_check_semgrep_falls_back_to_local_rules_when_registry_config_fails(tmp_path):
    calls = []

    def run_payload(binary, configs, targets, repo_path, timeout):
        calls.append(configs)
        if "auto" in configs:
            return None, "registry config unavailable"
        return {"results": [{
            "check_id": "local.java-runtime-exec-command-injection",
            "path": str(tmp_path / "Commands.java"),
            "start": {"line": 7},
            "extra": {"severity": "WARNING", "message": "Review variable command",
                      "metadata": {"category": "security"}},
        }], "errors": []}, None

    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner._prepare_semgrep_cache", return_value=None), \
         patch("aletheore.static_analysis.semgrep_scanner._run_semgrep_payload", side_effect=run_payload), \
         patch("aletheore.static_analysis.semgrep_scanner._run_test_directory_hint_scan", return_value=(None, None)):
        result = check_semgrep(tmp_path)

    assert len(calls) == 2
    assert calls[0][0] == "auto"
    assert calls[1] == [calls[0][1]]
    assert result["checked"] is True
    assert [finding["rule_id"] for finding in result["findings"]] == [
        "java-runtime-exec-command-injection"
    ]
    assert any("registry rules unavailable" in reason for reason in result["tools_skipped"])


def test_check_semgrep_does_not_report_a_crash_as_a_clean_scan(tmp_path):
    # Real bug found live (2026-10-22): a Semgrep that dies on import (a Python traceback, here from an
    # mcp 2.x install that removed FastMCP) exits 1 with empty stdout. Exit 1 means "findings present",
    # and the empty output used to be parsed as {}, so the crash was reported as checked:True with no findings.
    traceback = "ModuleNotFoundError: No module named 'mcp.server.fastmcp'"
    for returncode in (0, 1):
        mock_result = _mock_run(returncode, stdout="", stderr=traceback)

        with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
             patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", return_value=mock_result):
            result = check_semgrep(tmp_path)

        assert result["checked"] is False
        assert result["findings"] == []
        assert "without any output" in result["reason"]
        assert "mcp.server.fastmcp" in result["reason"]


def test_check_semgrep_still_accepts_a_real_empty_result_document(tmp_path):
    # The guard above must not turn a genuine clean scan (a JSON document with no results) into a failure.
    mock_result = _mock_run(0, stdout=json.dumps({"results": [], "errors": []}))

    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", return_value=mock_result):
        result = check_semgrep(tmp_path)

    assert result["checked"] is True
    assert result["findings"] == []


def test_check_semgrep_reports_timeout(tmp_path):
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch(
             "aletheore.static_analysis.semgrep_scanner.subprocess.run",
             side_effect=subprocess.TimeoutExpired(cmd="semgrep", timeout=180),
         ):
        result = check_semgrep(tmp_path, timeout=180)

    assert result["checked"] is False
    assert "timed out" in result["reason"]


def _captured_cmd(tmp_path, rules_dir):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return _mock_run(0, stdout="{}")

    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner._CUSTOM_RULES_DIR", rules_dir), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", side_effect=fake_run):
        result = check_semgrep(tmp_path)
    return seen["cmd"], result


def test_check_semgrep_loads_the_custom_rules_when_the_directory_exists(tmp_path):
    rules = tmp_path / "rules"
    rules.mkdir()
    (rules / "r.yaml").write_text("rules: []\n")

    cmd, result = _captured_cmd(tmp_path, rules)

    assert result["checked"] is True
    custom_config = cmd[cmd.index("--config") + 1]
    assert Path(custom_config).name.startswith("aletheore-semgrep-rules-")
    assert Path(custom_config).is_file()
    assert Path(custom_config).with_suffix("").joinpath("r.yaml").is_file()
    assert cmd[cmd.index("--timeout") + 1] == "20"
    assert cmd[cmd.index("--timeout-threshold") + 1] == "3"
    assert cmd[cmd.index("--max-target-bytes") + 1] == "0"
    assert "--disable-version-check" in cmd


def test_semgrep_cache_version_disables_the_unrelated_update_check(tmp_path):
    from aletheore.static_analysis.semgrep_scanner import _semgrep_cache_version

    with patch(
        "aletheore.static_analysis.semgrep_scanner.subprocess.run",
        return_value=_mock_run(0, stdout="1.177.0\n"),
    ) as run:
        assert _semgrep_cache_version("/usr/bin/semgrep", tmp_path) is not None

    command = run.call_args.args[0]
    assert command[:3] == ["/usr/bin/semgrep", "--disable-version-check", "--version"]


def test_semgrep_scans_source_larger_than_default_target_limit(tmp_path):
    binary = shutil.which("semgrep")
    if binary is None:
        pytest.skip("real Semgrep is not installed")
    rules = tmp_path / "large-file-rule.yaml"
    rules.write_text(
        "rules:\n"
        "  - id: large-file-marker\n"
        "    languages: [python]\n"
        "    severity: WARNING\n"
        "    message: marker found\n"
        "    pattern: 'print(\"large_marker\")'\n",
        encoding="utf-8",
    )
    target = tmp_path / "large.py"
    # Keep this above Semgrep's old 1 MB cap without creating a million
    # physical lines; the scanner should prove byte-size coverage, not spend
    # minutes building a tree for empty lines.
    target.write_text('print("large_marker")\n#' + ("x" * 1_100_000), encoding="utf-8")
    assert target.stat().st_size > 1_000_000

    result = subprocess.run(
        [
            binary, "scan", "--config", str(rules), "--disable-version-check",
            "--max-target-bytes", "0", "--metrics=off", "--json", str(target),
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env={
            **os.environ,
                "SSL_CERT_FILE": certifi.where(),
            "SEMGREP_LOG_FILE": str(tmp_path / "semgrep.log"),
            "SEMGREP_SETTINGS_FILE": str(tmp_path / "semgrep-settings.yaml"),
            "SEMGREP_VERSION_CACHE_PATH": str(tmp_path / "semgrep-version-cache"),
        },
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert any(item.get("check_id", "").endswith("large-file-marker") for item in payload["results"])


def test_check_semgrep_still_runs_registry_rules_when_the_custom_rules_directory_is_missing(tmp_path):
    # Regression: the wheel did not package semgrep_rules/, and passing a path that does not
    # exist makes semgrep exit 7 and fail the whole scan (registry rules included), so every
    # pip-installed copy, including the hosted worker, reported "semgrep did not run".
    cmd, result = _captured_cmd(tmp_path, tmp_path / "does-not-exist")

    assert result["checked"] is True
    assert "--config=auto" in cmd
    assert "--config" not in cmd  # no second --config pointing at a missing directory


def test_check_semgrep_is_skipped_with_a_named_reason_when_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("ALETHEORE_DISABLE_SEMGREP", "1")

    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep") as which, \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run") as run:
        result = check_semgrep(tmp_path)

    assert result == {
        "checked": False,
        "reason": "semgrep disabled (ALETHEORE_DISABLE_SEMGREP is set)",
        "findings": [],
    }
    run.assert_not_called()  # it must not even start semgrep
    which.assert_not_called()


def test_check_semgrep_runs_when_the_disable_switch_is_set_to_a_false_value(tmp_path, monkeypatch):
    monkeypatch.setenv("ALETHEORE_DISABLE_SEMGREP", "0")

    cmd, result = _captured_cmd(tmp_path, tmp_path / "does-not-exist")

    assert result["checked"] is True
    assert "--config=auto" in cmd


def test_check_semgrep_rejects_non_object_report_and_handles_malformed_results(tmp_path):
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", return_value=_mock_run(0, stdout="[]")):
        bad = check_semgrep(tmp_path)
    assert bad["checked"] is False
    assert "non-object report" in bad["reason"]

    null_results = _mock_run(0, stdout=json.dumps({"results": None}))
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", return_value=null_results):
        res_null = check_semgrep(tmp_path)
    assert res_null["checked"] is True
    assert res_null["findings"] == []

    mixed = _mock_run(1, stdout=json.dumps({"results": [
        None,
        "bad",
        {
            "check_id": "rule_1",
            "path": "bad\x00path",
            "start": {"line": 2},
            "extra": {"severity": "ERROR", "message": "m", "metadata": {}},
        },
    ]}))
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", return_value=mixed):
        res_mixed = check_semgrep(tmp_path)
    assert res_mixed["checked"] is True
    assert len(res_mixed["findings"]) == 1
    assert res_mixed["findings"][0]["rule_id"] == "rule_1"



def test_check_semgrep_does_not_call_a_report_without_results_a_clean_scan(tmp_path):
    with patch("aletheore.static_analysis.semgrep_scanner.shutil.which", return_value="/usr/bin/semgrep"), \
         patch("aletheore.static_analysis.semgrep_scanner.subprocess.run", return_value=_mock_run(0, stdout='{"results": "oops"}')):
        assert check_semgrep(tmp_path)["checked"] is False
