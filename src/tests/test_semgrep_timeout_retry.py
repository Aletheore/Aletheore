"""Semgrep timeout retries retain a larger isolated rule budget."""

from pathlib import Path
from unittest.mock import patch

import yaml

from aletheore.static_analysis.semgrep_scanner import (
    _retry_local_fixpoint_timeout_files,
    _semgrep_command,
)


def test_semgrep_command_supports_a_per_rule_timeout_override(tmp_path):
    command = _semgrep_command(
        "/usr/bin/semgrep", ["rules.yaml"], ["src"], tmp_path,
        rule_timeout_seconds=60,
    )

    assert command[command.index("--timeout") + 1] == "60"


def test_fixpoint_retry_isolates_rule_with_larger_budget(tmp_path):
    source = tmp_path / "src" / "app.js"
    source.parent.mkdir()
    source.write_text("fetch('/api');\n", encoding="utf-8")
    config = tmp_path / "combined.yaml"
    config.write_text(
        "rules:\n"
        "  - id: ssrf-javascript-hint\n"
        "    languages: [javascript]\n"
        "    severity: WARNING\n"
        "    message: SSRF\n"
        "    pattern: fetch(...)\n",
        encoding="utf-8",
    )
    timeout_error = {
        "type": "Timeout", "rule_id": "local.ssrf-javascript-hint", "path": str(source),
        "message": "fixpoint timed out",
    }
    calls = []

    def run_payload(binary, configs, targets, repo_path, timeout, **kwargs):
        calls.append((configs, targets, kwargs))
        if configs == [str(config)]:
            return {"results": [], "errors": [timeout_error], "paths": {"scanned": []}}, None
        isolated = yaml.safe_load(Path(configs[0]).read_text(encoding="utf-8"))
        assert [rule["id"] for rule in isolated["rules"]] == ["ssrf-javascript-hint"]
        assert kwargs == {"rule_timeout_seconds": 60}
        finding = {
            "check_id": "local.ssrf-javascript-hint", "path": str(source),
            "start": {"line": 1}, "extra": {"metadata": {}},
        }
        return {"results": [finding], "errors": [], "paths": {"scanned": [str(source)]}}, None

    with patch("aletheore.static_analysis.semgrep_scanner._run_semgrep_payload", side_effect=run_payload):
        recovered = _retry_local_fixpoint_timeout_files(
            "/usr/bin/semgrep", config, tmp_path, None,
            {"results": [], "errors": [timeout_error], "paths": {"scanned": []}},
            {"ssrf-javascript-hint"},
        )

    assert len(calls) == 2
    assert recovered["errors"] == []
    assert len(recovered["results"]) == 1
