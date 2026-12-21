"""Return-value and alias flow across resolved calls, per language.

Each case writes a tiny repo, builds the real call graph, and runs the real
graph-taint pass.  ``_flows`` returns the set of rule ids found so a case reads
as "this shape is caught" or "this shape stays quiet".
"""

from __future__ import annotations

from pathlib import Path

from aletheore.call_edges import build_call_graph
from aletheore.static_analysis.graph_taint import find_python_graph_sql_candidates


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def _python(tmp_path: Path, files: dict[str, str], handler: str = "handler") -> set[str]:
    repo = _write(tmp_path, files)
    findings, skipped = find_python_graph_sql_candidates(
        repo, build_call_graph(repo), [{"file": "app.py", "handler": handler, "path": "/items"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


SQL = "python-graph-cross-file-sql-injection"
XSS = "python-graph-cross-file-reflected-xss"
PATH = "python-graph-cross-file-path-traversal"

DB = 'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n'


# -- return value flow ---------------------------------------------------------


def test_python_helper_returning_request_source_taints_the_caller(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from util import read_id\nfrom db import run_query\n\n"
                  "def handler():\n    value = read_id()\n    run_query(value)\n",
        "util.py": "from flask import request\n\ndef read_id():\n    return request.args.get('id')\n",
        "db.py": DB,
    })
    assert rules == {SQL}


def test_python_returned_source_reports_the_helper_as_the_source(tmp_path):
    repo = _write(tmp_path, {
        "app.py": "from util import read_id\nfrom db import run_query\n\n"
                  "def handler():\n    run_query(read_id())\n",
        "util.py": "from flask import request\n\ndef read_id():\n    return request.args.get('id')\n",
        "db.py": DB,
    })
    findings, _ = find_python_graph_sql_candidates(
        repo, build_call_graph(repo), [{"file": "app.py", "handler": "handler", "path": "/"}],
    )
    finding, = findings
    assert finding["flow_source"] == {"file": "util.py", "line": 4}


def test_python_returned_parameter_taints_through_a_helper(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from util import clean\nfrom db import run_query\n\n"
                  "def handler(request):\n    value = clean(request.args.get('id'))\n    run_query(value)\n",
        "util.py": "def clean(v):\n    return v.strip()\n",
        "db.py": DB,
    })
    assert rules == {SQL}


def test_python_numeric_helper_return_is_a_sanitizer_for_sql(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from util import as_number\nfrom db import run_query\n\n"
                  "def handler(request):\n    value = as_number(request.args.get('id'))\n    run_query(value)\n",
        "util.py": "def as_number(v):\n    return int(v)\n",
        "db.py": DB,
    })
    assert rules == set()


def test_python_helper_that_ignores_its_argument_does_not_taint_the_result(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from util import table\nfrom db import run_query\n\n"
                  "def handler(request):\n    value = table(request.args.get('id'))\n    run_query(value)\n",
        "util.py": "def table(v):\n    return 'items'\n",
        "db.py": DB,
    })
    assert rules == set()


def test_python_html_sanitizing_helper_only_cleans_the_html_class(tmp_path):
    files = {
        "app.py": "from util import esc\nfrom views import show\nfrom db import run_query\n\n"
                  "def handler(request):\n    value = esc(request.args.get('id'))\n    show(value)\n    run_query(value)\n",
        "util.py": "import html\n\ndef esc(v):\n    return html.escape(v)\n",
        "views.py": "from markupsafe import Markup\n\ndef show(v):\n    return Markup(v)\n",
        "db.py": DB,
    }
    assert _python(tmp_path, files) == {SQL}


def test_python_nested_helper_returns_compose(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from util import outer\nfrom db import run_query\n\n"
                  "def handler(request):\n    run_query(outer(request.args.get('id')))\n",
        "util.py": "def inner(v):\n    return v + '!'\n\ndef outer(v):\n    return inner(v)\n",
        "db.py": DB,
    })
    assert rules == {SQL}


def test_python_recursive_helper_does_not_hang_or_lose_the_flow(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from util import walk\nfrom db import run_query\n\n"
                  "def handler(request):\n    run_query(walk(request.args.get('id'), 3))\n",
        "util.py": "def walk(v, n):\n    if n:\n        return walk(v, n - 1)\n    return v\n",
        "db.py": DB,
    })
    assert rules == {SQL}


def test_python_returned_tuple_unpacks_into_the_caller(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from util import split\nfrom db import run_query\n\n"
                  "def handler(request):\n    head, tail = split(request.args.get('id'))\n    run_query(tail)\n",
        "util.py": "def split(v):\n    return 'x', v\n",
        "db.py": DB,
    })
    assert rules == {SQL}


# -- alias flow ----------------------------------------------------------------


def test_python_helper_writing_into_a_container_argument_taints_it(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from util import fill\nfrom db import run_query\n\n"
                  "def handler(request):\n    items = []\n    fill(items, request.args.get('id'))\n    run_query(items[0])\n",
        "util.py": "def fill(out, v):\n    out.append(v)\n",
        "db.py": DB,
    })
    assert rules == {SQL}


def test_python_helper_storing_into_an_object_field_taints_the_caller_field(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from util import Box, load\nfrom db import run_query\n\n"
                  "def handler(request):\n    box = Box()\n    load(box, request.args.get('id'))\n    run_query(box.value)\n",
        "util.py": "class Box:\n    pass\n\ndef load(target, v):\n    target.value = v\n",
        "db.py": DB,
    })
    assert rules == {SQL}


def test_python_other_field_of_the_same_object_stays_clean(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from util import Box, load\nfrom db import run_query\n\n"
                  "def handler(request):\n    box = Box()\n    load(box, request.args.get('id'))\n    run_query(box.label)\n",
        "util.py": "class Box:\n    pass\n\ndef load(target, v):\n    target.value = v\n",
        "db.py": DB,
    })
    assert rules == set()


def test_python_local_field_store_alias_reaches_a_cross_file_sink(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from db import run_query\n\n"
                  "def handler(request):\n    ctx = Ctx()\n    ctx.id = request.args.get('id')\n    run_query(ctx.id)\n",
        "db.py": DB,
    })
    assert rules == {SQL}


def test_python_container_store_and_augmented_assignment_aliases(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from db import run_query\n\n"
                  "def handler(request):\n    parts = {}\n    parts['id'] = request.args.get('id')\n"
                  "    query = ''\n    query += parts['id']\n    run_query(query)\n",
        "db.py": DB,
    })
    assert rules == {SQL}


def test_python_loop_and_with_bindings_alias_request_values(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from db import run_query\n\n"
                  "def handler(request):\n    for item in request.args.getlist('id'):\n        run_query(item)\n",
        "db.py": DB,
    })
    assert rules == {SQL}


def test_python_overwriting_a_tainted_field_with_a_constant_clears_it(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from db import run_query\n\n"
                  "def handler(request):\n    ctx = Ctx()\n    ctx.id = request.args.get('id')\n"
                  "    ctx.id = 'fixed'\n    run_query(ctx.id)\n",
        "db.py": DB,
    })
    assert rules == set()


def test_python_receiver_method_return_carries_receiver_field_taint(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from svc import Service\nfrom db import run_query\n\n"
                  "def handler(request):\n    s = Service(request.args.get('id'))\n    run_query(s.value())\n",
        "svc.py": "class Service:\n    def __init__(self, v):\n        self.v = v\n    def value(self):\n        return self.v\n",
        "db.py": DB,
    })
    assert rules == {SQL}


# -- unresolved and dynamic calls ----------------------------------------------


def test_python_unresolved_dynamic_call_keeps_the_conservative_argument_rule(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "import importlib\nfrom db import run_query\n\n"
                  "def handler(request):\n    mod = importlib.import_module('x')\n"
                  "    value = getattr(mod, 'fn')(request.args.get('id'))\n    run_query(value)\n",
        "db.py": DB,
    })
    assert rules == {SQL}
