"""Real-engine regression for narrowly modeled Python cross-file taint."""

import shutil
from pathlib import Path

import pytest

from aletheore.static_analysis.joern_scanner import check_joern


JOERN_PARSE = shutil.which("joern-parse")
JOERN_EXPORT = shutil.which("joern-export")
pytestmark = pytest.mark.skipif(
    not JOERN_PARSE or not JOERN_EXPORT,
    reason="Joern CPG parser/exporter are optional local tools",
)


def test_joern_python_cross_file_sql_flow_and_bound_parameter_control(tmp_path):
    repo = tmp_path / "python-cross-file"
    repo.mkdir()
    (repo / "app.py").write_text(
        "from flask import request\n"
        "from unsafe_db import run_query\n"
        "from safe_db import fetch\n"
        "\n"
        "def handler():\n"
        "    run_query(request.args.get('id'))\n"
        "    fetch(request.args.get('id'))\n",
        encoding="utf-8",
    )
    (repo / "unsafe_db.py").write_text(
        "def run_query(value):\n"
        "    cursor.execute('SELECT * FROM users WHERE id = ' + value)\n",
        encoding="utf-8",
    )
    (repo / "safe_db.py").write_text(
        "def fetch(value):\n"
        "    cursor.execute('SELECT * FROM users WHERE id = %s', (value,))\n",
        encoding="utf-8",
    )

    result = check_joern(repo, timeout=120)
    assert result["checked"], result["reason"]
    flows = result["dataflow_paths"]
    assert len(flows) == 1
    flow = flows[0]
    assert flow["source"]["file"] == "app.py"
    assert flow["sink"]["file"] == "unsafe_db.py"
    assert "cursor.execute" not in flow["source"]["message"]
    assert "SELECT" in flow["sink"]["message"]
    assert len(result["findings"]) == 1
    assert result["findings"][0]["hint"] is True
    assert result["findings"][0]["confidence"] == "LOW"

