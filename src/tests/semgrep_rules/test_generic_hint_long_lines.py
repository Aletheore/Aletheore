"""Performance regression coverage for line based generic security rules."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import certifi
import pytest

from aletheore.static_analysis.taint_models import materialize_semgrep_rules

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / "aletheore" / "static_analysis" / "semgrep_rules"


@pytest.mark.skipif(shutil.which("semgrep") is None, reason="optional Semgrep binary is not installed")
def test_generic_security_hints_finish_on_large_minified_lines(tmp_path):
    rule_dir = tmp_path / "rules"
    rule_dir.mkdir()
    for name in ("cors-wildcard-credentials.yaml", "weak-crypto-prng.yaml"):
        shutil.copy2(RULES / name, rule_dir / name)

    source_dir = tmp_path / "source"
    source_dir.mkdir()
    (source_dir / "bundle.js").write_text(
        "/*" + ("x" * 105_000) + "*/ const token = Math.random();\n",
        encoding="utf-8",
    )
    (source_dir / "cors.yaml").write_text(
        ("#" + ("x" * 105_000) + "\n")
        + 'cors: {allow_origins: "*", supports_credentials: true}\n'
        + 'safe: {allow_origins: ["https://app.example.test"], supports_credentials: true}\n',
        encoding="utf-8",
    )

    compiled = materialize_semgrep_rules(
        rule_dir,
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
            "--timeout-threshold", "3", "--max-target-bytes", "0", "--json", str(source_dir),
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
    assert {
        (item["check_id"].rsplit(".", 1)[-1], Path(item["path"]).name, item["start"]["line"])
        for item in payload["results"]
    } == {
        ("weak-crypto-prng", "bundle.js", 1),
        ("cors-wildcard-with-credentials-hint", "cors.yaml", 2),
    }
