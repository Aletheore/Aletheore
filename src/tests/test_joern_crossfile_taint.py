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
    assert len(flows) == 1, [(flow["source"], flow["sink"]) for flow in flows]
    flow = flows[0]
    assert flow["source"]["file"] == "app.py"
    assert flow["sink"]["file"] == "unsafe_db.py"
    assert "cursor.execute" not in flow["source"]["message"]
    assert "SELECT" in flow["sink"]["message"]
    assert len(result["findings"]) == 1
    assert result["findings"][0]["hint"] is True
    assert result["findings"][0]["confidence"] == "LOW"


def test_joern_python_route_parameter_reaches_cross_file_sql(tmp_path):
    repo = tmp_path / "python-route-cross-file"
    repo.mkdir()
    (repo / "app.py").write_text(
        "from db import run_query\n"
        "from flask import Flask\n"
        "app = Flask(__name__)\n"
        "@app.get('/items/<path:item>')\n"
        "def handler(item):\n"
        "    run_query(item)\n",
        encoding="utf-8",
    )
    (repo / "db.py").write_text(
        "def run_query(value):\n"
        "    cursor.execute('SELECT * FROM items WHERE id = ' + value)\n",
        encoding="utf-8",
    )

    result = check_joern(repo, timeout=120)
    assert result["checked"], result["reason"]
    assert len(result["dataflow_paths"]) == 1
    path = result["dataflow_paths"][0]
    assert path["source"]["file"] == "app.py"
    assert path["source"]["line"] == 6
    assert path["sink"]["file"] == "db.py"


def test_joern_python_fastapi_and_django_parameters_reach_cross_file_sql(tmp_path):
    repo = tmp_path / "python-framework-parameters"
    repo.mkdir()
    (repo / "app.py").write_text(
        "from db import run_query\n"
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        "@app.get(\n"
        "    '/items/{item}'\n"
        ")\n"
        "def fastapi_handler(item: str):\n"
        "    run_query(item)\n"
        "\n"
        "def django_handler(request, slug):\n"
        "    run_query(slug)\n"
        "\n"
        "def django_reassigned_handler(request, slug):\n"
        "    slug = 'fixed'\n"
        "    run_query(slug)\n"
        "\n"
        "def django_kwargs_handler(request, **kwargs):\n"
        "    run_query(kwargs['slug'])\n",
        encoding="utf-8",
    )
    (repo / "db.py").write_text(
        "def run_query(value):\n"
        "    cursor.execute('SELECT * FROM items WHERE id = ' + value)\n",
        encoding="utf-8",
    )

    result = check_joern(repo, timeout=120)
    assert result["checked"], result["reason"]
    sources = [path["source"] for path in result["dataflow_paths"]]
    assert len(sources) == 3
    assert all(source["file"] == "app.py" for source in sources)

