"""Execute the live map's Security page: it counts skipped checks and never names the tools behind them."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import aletheore

MAP_JS = (Path(aletheore.__file__).parent / "static" / "map.js").read_text(encoding="utf-8")


def _security_page(static_analysis: dict) -> str:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to execute the map JavaScript")
    match = re.search(r"  function securityPage\(.*?\n  \}", MAP_JS, re.DOTALL)
    assert match
    script = """const esc = String;
const panelCard = (title, body) => title + body;
const pageRow = (name, value) => `[${name}=${value}]`;
const pageRows = (rows, empty) => rows.join("") || empty;
const pageFindingRow = () => "";
"""
    evidence = {"security": {"static_analysis": static_analysis}}
    script += match[0] + f"\nconsole.log(securityPage({json.dumps(evidence)}, {{}}));"
    return subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60, check=True).stdout


def test_skipped_checks_are_counted_and_not_named():
    page = _security_page({
        "checked": True, "finding_count": 3, "tools_run": ["one", "two"],
        "tools_skipped": [
            {"tool": "semgrep", "reason": "semgrep disabled (ALETHEORE_DISABLE_SEMGREP is set)"},
            {"tool": "bearer", "reason": "bearer is opt-in"},
        ],
    })
    assert "[Checks run=2]" in page and "[Checks skipped=2]" in page
    assert "semgrep" not in page.lower() and "bearer" not in page.lower()


def test_unchecked_reason_does_not_name_the_tool():
    page = _security_page({"checked": False, "reason": "semgrep not found on PATH", "tools_run": [], "tools_skipped": []})
    assert "[Findings=Skipped]" in page and "[Checks skipped=None]" in page
    assert "semgrep" not in page.lower()


def test_partial_advisory_coverage_is_not_shown_as_fully_checked():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to execute the map JavaScript")
    match = re.search(r"  function securityPage\(.*?\n  \}", MAP_JS, re.DOTALL)
    script = ("const esc = String; const panelCard = (t, b) => t + b; const pageRow = (n, v) => `[${n}=${v}]`;"
              "const pageRows = (r, e) => e; const pageFindingRow = () => '';\n" + match[0])
    evidence = {"security": {"vulnerabilities": {"checked": True, "finding_count": 0, "note": "Conan packages were not checked."}}}
    script += f"\nconsole.log(securityPage({json.dumps(evidence)}, {{}}));"
    page = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60, check=True).stdout
    assert "[Status=Limited coverage]" in page and "[Coverage note=Conan packages were not checked.]" in page
