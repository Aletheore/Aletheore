"""Return-value and alias flow across resolved calls, per language.

Each case writes a tiny repo, builds the real call graph, and runs the real
graph-taint pass.  ``_flows`` returns the set of rule ids found so a case reads
as "this shape is caught" or "this shape stays quiet".
"""

from __future__ import annotations

from pathlib import Path

from aletheore.call_edges import build_call_graph
from aletheore.static_analysis.graph_taint import find_python_graph_sql_candidates
from aletheore.static_analysis.graph_taint_csharp import find_csharp_graph_sql_candidates
from aletheore.static_analysis.graph_taint_go import find_go_graph_sql_candidates
from aletheore.static_analysis.graph_taint_java import find_java_graph_sql_candidates
from aletheore.static_analysis.graph_taint_javascript import find_javascript_graph_sql_candidates
from aletheore.static_analysis.graph_taint_kotlin import find_kotlin_graph_sql_candidates
from aletheore.static_analysis.graph_taint_php import find_php_graph_sql_candidates
from aletheore.static_analysis.graph_taint_ruby import find_ruby_graph_sql_candidates
from aletheore.static_analysis.graph_taint_rust import find_rust_graph_sql_candidates
from aletheore.static_analysis.graph_taint_swift import find_swift_graph_sql_candidates
from aletheore.static_analysis.graph_taint_c_cpp import find_c_cpp_memory_candidates
from aletheore.static_analysis.graph_taint import _SQL_LITERAL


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

DB = 'def run_query(value):\n    cursor.execute("WITH matching AS (SELECT id FROM items WHERE id=" + value + ") SELECT * FROM matching")\n'


def test_shared_sql_shape_detector_covers_common_statement_families_without_plain_text_matches():
    for statement in (
        "WITH matching AS (SELECT id FROM items WHERE id = ",
        "WITH RECURSIVE matching(id) AS (SELECT id FROM items WHERE id = ",
        "MERGE INTO accounts USING updates ON accounts.id = ",
        "TRUNCATE TABLE accounts",
        "EXEC dbo.lookup_account ",
        "PRAGMA foreign_keys = ",
    ):
        assert _SQL_LITERAL.search(statement), statement

    for text in ("with open arms", "merge these results", "truncate this message"):
        assert not _SQL_LITERAL.search(text), text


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


def test_python_rebinding_a_parameter_inside_a_helper_is_not_a_caller_visible_write(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from util import rebind\nfrom db import run_query\n\n"
                  "def handler(request):\n    slot = 'fixed'\n    rebind(slot, request.args.get('id'))\n    run_query(slot)\n",
        "util.py": "def rebind(out, v):\n    out = v\n",
        "db.py": DB,
    })
    assert rules == set()


# -- unresolved and dynamic calls ----------------------------------------------


def test_python_unresolved_dynamic_call_keeps_the_conservative_argument_rule(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "import importlib\nfrom db import run_query\n\n"
                  "def handler(request):\n    mod = importlib.import_module('x')\n"
                  "    value = getattr(mod, 'fn')(request.args.get('id'))\n    run_query(value)\n",
        "db.py": DB,
    })
    assert rules == {SQL}


# =============================== JavaScript / TypeScript =======================

JS_SQL = "javascript-graph-cross-file-sql-injection"
JS_XSS = "javascript-graph-cross-file-reflected-xss"
JS_DB = (
    'function runQuery(value) { db.query("WITH matching AS (SELECT id FROM items WHERE id=" + value + ") SELECT * FROM matching"); }\n'
    'module.exports = { runQuery };\n'
)


def _js(tmp_path: Path, files: dict[str, str], extension: str = ".js") -> set[str]:
    files = {name.replace(".js", extension): text for name, text in files.items()}
    repo = _write(tmp_path, files)
    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": f"app{extension}", "handler": "handler", "path": "/items"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_js_helper_returning_request_source_taints_the_caller(tmp_path):
    rules = _js(tmp_path, {
        "app.js": 'const { readId } = require("./util");\nconst { runQuery } = require("./db");\n'
                  "function handler(req) { const id = readId(req); runQuery(id); }\n",
        "util.js": "function readId(req) { return req.query.id; }\nmodule.exports = { readId };\n",
        "db.js": JS_DB,
    })
    assert rules == {JS_SQL}


def test_js_arrow_expression_body_returns_are_summarized(tmp_path):
    rules = _js(tmp_path, {
        "app.js": 'const { pick } = require("./util");\nconst { runQuery } = require("./db");\n'
                  "function handler(req) { runQuery(pick(req.query.id)); }\n",
        "util.js": "const pick = (v) => v.trim();\nmodule.exports = { pick };\n",
        "db.js": JS_DB,
    })
    assert rules == {JS_SQL}


def test_js_numeric_helper_return_is_a_sql_sanitizer(tmp_path):
    rules = _js(tmp_path, {
        "app.js": 'const { toId } = require("./util");\nconst { runQuery } = require("./db");\n'
                  "function handler(req) { runQuery(toId(req.query.id)); }\n",
        "util.js": "function toId(v) { return parseInt(v, 10); }\nmodule.exports = { toId };\n",
        "db.js": JS_DB,
    })
    assert rules == set()


def test_js_html_helper_return_is_clean_for_html_but_not_for_sql(tmp_path):
    rules = _js(tmp_path, {
        "app.js": 'const { esc } = require("./util");\nconst { runQuery, send } = require("./db");\n'
                  "function handler(req, res) { const v = esc(req.query.id); send(res, v); runQuery(v); }\n",
        "util.js": 'const DOMPurify = require("dompurify");\nfunction esc(v) { return DOMPurify.sanitize(v); }\nmodule.exports = { esc };\n',
        "db.js": JS_DB + 'function send(res, v) { res.send("<p>" + v + "</p>"); }\nmodule.exports.send = send;\n',
    })
    assert rules == {JS_SQL}


def test_js_destructuring_and_spread_aliases_reach_the_sink(tmp_path):
    rules = _js(tmp_path, {
        "app.js": 'const { runQuery } = require("./db");\n'
                  "function handler(req) { const { id } = req.query; runQuery(id); }\n",
        "db.js": JS_DB,
    })
    assert rules == {JS_SQL}


def test_js_object_field_store_and_object_assign_aliases(tmp_path):
    rules = _js(tmp_path, {
        "app.js": 'const { runQuery } = require("./db");\n'
                  "function handler(req) { const ctx = {}; Object.assign(ctx, { id: req.query.id }); runQuery(ctx.id); }\n",
        "db.js": JS_DB,
    })
    assert rules == {JS_SQL}


def test_js_array_push_and_loop_aliases_reach_the_sink(tmp_path):
    rules = _js(tmp_path, {
        "app.js": 'const { runQuery } = require("./db");\n'
                  "function handler(req) { const ids = []; ids.push(req.query.id); for (const id of ids) { runQuery(id); } }\n",
        "db.js": JS_DB,
    })
    assert rules == {JS_SQL}


def test_js_helper_writing_into_an_object_argument_taints_the_caller_field(tmp_path):
    rules = _js(tmp_path, {
        "app.js": 'const { load } = require("./util");\nconst { runQuery } = require("./db");\n'
                  "function handler(req) { const box = {}; load(box, req.query.id); runQuery(box.value); }\n",
        "util.js": "function load(target, v) { target.value = v; }\nmodule.exports = { load };\n",
        "db.js": JS_DB,
    })
    assert rules == {JS_SQL}


def test_js_other_field_after_helper_store_stays_clean(tmp_path):
    rules = _js(tmp_path, {
        "app.js": 'const { load } = require("./util");\nconst { runQuery } = require("./db");\n'
                  "function handler(req) { const box = {}; load(box, req.query.id); runQuery(box.label); }\n",
        "util.js": "function load(target, v) { target.value = v; }\nmodule.exports = { load };\n",
        "db.js": JS_DB,
    })
    assert rules == set()


def test_js_helper_that_ignores_its_argument_stays_clean(tmp_path):
    rules = _js(tmp_path, {
        "app.js": 'const { table } = require("./util");\nconst { runQuery } = require("./db");\n'
                  "function handler(req) { runQuery(table(req.query.id)); }\n",
        "util.js": "function table(v) { return 'items'; }\nmodule.exports = { table };\n",
        "db.js": JS_DB,
    })
    assert rules == set()


def test_ts_typed_helper_return_flow(tmp_path):
    rules = _js(tmp_path, {
        "app.js": 'import { pick } from "./util";\nimport { runQuery } from "./db";\n'
                  "export function handler(req: any) { const id: string = pick(req.query.id); runQuery(id); }\n",
        "util.js": "export function pick(v: string): string { return v.trim(); }\n",
        "db.js": 'export function runQuery(value: string) { db.query("SELECT * FROM items WHERE id=" + value); }\n',
    }, ".ts")
    assert rules == {JS_SQL}


# =============================== Java ==========================================

JAVA_SQL = "java-graph-cross-file-sql-injection"
JAVA_XSS = "java-graph-cross-file-reflected-xss"
JAVA_REQ = "javax.servlet.http.HttpServletRequest request"
JAVA_RESP = "javax.servlet.http.HttpServletResponse response"
JAVA_DB = (
    'class Db { static void run(String value) throws Exception { '
    'java.sql.Statement st = null; st.executeQuery("WITH matching AS (SELECT id FROM items WHERE id=" + value + ") SELECT * FROM matching"); } '
    'static void show(String value, ' + JAVA_RESP + ') throws Exception { response.getWriter().write("<p>" + value + "</p>"); } }\n'
)


def _java(tmp_path: Path, body: str, util: str) -> set[str]:
    repo = _write(tmp_path, {
        "Controller.java": f"class Controller {{ void handler({JAVA_REQ}, {JAVA_RESP}) throws Exception {{ {body} }} }}\n",
        "Util.java": util,
        "Db.java": JAVA_DB,
    })
    findings, skipped = find_java_graph_sql_candidates(
        repo, build_call_graph(repo, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_java_helper_returning_request_source_taints_the_caller(tmp_path):
    rules = _java(
        tmp_path, "String id = Util.readId(request); Db.run(id);",
        "class Util { static String readId(" + JAVA_REQ + ") { return request.getParameter(\"id\"); } }\n",
    )
    assert rules == {JAVA_SQL}


def test_java_returned_parameter_flows_through_a_helper_chain(tmp_path):
    rules = _java(
        tmp_path, 'Db.run(Util.outer(request.getParameter("id")));',
        "class Util { static String inner(String v) { return v.trim(); } static String outer(String v) { return inner(v); } }\n",
    )
    assert rules == {JAVA_SQL}


def test_java_numeric_helper_return_is_a_sql_sanitizer(tmp_path):
    rules = _java(
        tmp_path, 'Db.run(Util.toId(request.getParameter("id")));',
        "class Util { static String toId(String v) { return String.valueOf(Integer.parseInt(v)); } }\n",
    )
    assert rules == set()


def test_java_html_helper_return_is_clean_for_html_not_for_sql(tmp_path):
    rules = _java(
        tmp_path, 'String v = Util.esc(request.getParameter("id")); Db.show(v, response); Db.run(v);',
        "class Util { static String esc(String v) { return org.owasp.encoder.Encode.forHtml(v); } }\n",
    )
    assert rules == {JAVA_SQL}


def test_java_helper_that_ignores_its_argument_stays_clean(tmp_path):
    rules = _java(
        tmp_path, 'Db.run(Util.table(request.getParameter("id")));',
        'class Util { static String table(String v) { return "items"; } }\n',
    )
    assert rules == set()


def test_java_string_builder_and_collection_aliases(tmp_path):
    rules = _java(
        tmp_path,
        'StringBuilder sb = new StringBuilder(); sb.append(request.getParameter("id")); Db.run(sb.toString());',
        "class Util { }\n",
    )
    assert rules == {JAVA_SQL}


def test_java_compound_assignment_keeps_taint_through_a_clean_suffix(tmp_path):
    rules = _java(
        tmp_path,
        'String q = request.getParameter("id"); q += "x"; Db.run(q);',
        "class Util { }\n",
    )
    assert rules == {JAVA_SQL}


def test_java_field_store_and_enhanced_for_aliases(tmp_path):
    rules = _java(
        tmp_path,
        'java.util.List<String> ids = new java.util.ArrayList<>(); ids.add(request.getParameter("id")); '
        "for (String id : ids) { Db.run(id); }",
        "class Util { }\n",
    )
    assert rules == {JAVA_SQL}


def test_java_helper_writing_into_a_collection_argument_taints_it(tmp_path):
    rules = _java(
        tmp_path,
        'java.util.List<String> out = new java.util.ArrayList<>(); Util.fill(out, request.getParameter("id")); Db.run(out.get(0));',
        "class Util { static void fill(java.util.List<String> out, String v) { out.add(v); } }\n",
    )
    assert rules == {JAVA_SQL}


# =============================== Kotlin ========================================

KT_SQL = "kotlin-graph-cross-file-sql-injection"
KT_XSS = "kotlin-graph-cross-file-reflected-xss"
KT_DB = (
    'object Db {\n'
    '  fun run(value: String) { database.execSQL("WITH matching AS (SELECT id FROM items WHERE id=" + value + ") SELECT * FROM matching") }\n'
    '  fun render(value: String) { webView.loadData(value, "text/html", "UTF-8") }\n'
    '}\n'
)


def _kotlin(tmp_path: Path, body: str, util: str, params: str = "itemId: String") -> set[str]:
    repo = _write(tmp_path, {
        "Controller.kt": f"class Controller {{ fun handler({params}) {{ {body} }} }}\n",
        "Util.kt": util,
        "Db.kt": KT_DB,
    })
    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_kotlin_helper_returning_request_source_taints_the_caller(tmp_path):
    rules = _kotlin(
        tmp_path, "val id = Util.readId(call); Db.run(id)",
        'object Util { fun readId(call: Any): String { return call.request.queryParameters["id"] } }\n',
        params="call: Any",
    )
    assert rules == {KT_SQL}


def test_kotlin_expression_body_helper_return_flows(tmp_path):
    rules = _kotlin(
        tmp_path, "Db.run(Util.pick(itemId))",
        "object Util { fun pick(v: String) = v.trim() }\n",
    )
    assert rules == {KT_SQL}


def test_kotlin_helper_that_ignores_its_argument_stays_clean(tmp_path):
    rules = _kotlin(
        tmp_path, "Db.run(Util.table(itemId))",
        'object Util { fun table(v: String): String { return "items" } }\n',
    )
    assert rules == set()


def test_kotlin_html_helper_return_is_clean_for_html_not_for_sql(tmp_path):
    rules = _kotlin(
        tmp_path, "val v = Util.esc(itemId); Db.render(v); Db.run(v)",
        "object Util { fun esc(v: String): String { return Jsoup.clean(v, Safelist.none()) } }\n",
    )
    assert rules == {KT_SQL}


def test_kotlin_property_declarations_chain_taint(tmp_path):
    rules = _kotlin(
        tmp_path, "val a = itemId; val b = a + \"x\"; Db.run(b)",
        "object Util { }\n",
    )
    assert rules == {KT_SQL}


def test_kotlin_mutable_collection_and_for_loop_aliases(tmp_path):
    rules = _kotlin(
        tmp_path,
        "val ids = mutableListOf<String>(); ids.add(itemId); for (id in ids) { Db.run(id) }",
        "object Util { }\n",
    )
    assert rules == {KT_SQL}


def test_kotlin_helper_writing_into_a_collection_argument_taints_it(tmp_path):
    rules = _kotlin(
        tmp_path,
        "val out = mutableListOf<String>(); Util.fill(out, itemId); Db.run(out[0])",
        "object Util { fun fill(out: MutableList<String>, v: String) { out.add(v) } }\n",
    )
    assert rules == {KT_SQL}


def test_kotlin_compound_assignment_keeps_taint(tmp_path):
    rules = _kotlin(
        tmp_path, 'var q = itemId; q += "x"; Db.run(q)',
        "object Util { }\n",
    )
    assert rules == {KT_SQL}


# =============================== C# ============================================

CS_SQL = "csharp-graph-cross-file-sql-injection"
CS_DB = (
    'class Db { public static void Run(string value) { '
    'context.Database.ExecuteSqlRaw("WITH matching AS (SELECT Id FROM Items WHERE Id = " + value + ") SELECT * FROM matching"); } '
    'public static object Render(string value) { return Html.Raw("<p>" + value + "</p>"); } }\n'
)


def _csharp(tmp_path: Path, body: str, util: str, params: str = "[FromRoute] string itemId") -> set[str]:
    repo = _write(tmp_path, {
        "Controller.cs": f"class Controller {{ public void Handler({params}) {{ {body} }} }}\n",
        "Util.cs": util,
        "Db.cs": CS_DB,
    })
    findings, skipped = find_csharp_graph_sql_candidates(
        repo, build_call_graph(repo, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items/{itemId}"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_csharp_helper_returning_request_source_taints_the_caller(tmp_path):
    rules = _csharp(
        tmp_path, "var id = Util.ReadId(request); Db.Run(id);",
        'class Util { public static string ReadId(HttpRequest request) { return request.Query["id"]; } }\n',
        params="HttpRequest request",
    )
    assert rules == {CS_SQL}


def test_csharp_declaration_chains_and_expression_bodied_helpers(tmp_path):
    rules = _csharp(
        tmp_path, 'var a = Util.Pick(itemId); string b = a + "x"; Db.Run(b);',
        "class Util { public static string Pick(string v) => v.Trim(); }\n",
    )
    assert rules == {CS_SQL}


def test_csharp_numeric_helper_return_is_a_sql_sanitizer(tmp_path):
    rules = _csharp(
        tmp_path, "Db.Run(Util.ToId(itemId));",
        "class Util { public static string ToId(string v) { return Convert.ToInt32(v).ToString(); } }\n",
    )
    assert rules == set()


def test_csharp_helper_that_ignores_its_argument_stays_clean(tmp_path):
    rules = _csharp(
        tmp_path, "Db.Run(Util.Table(itemId));",
        'class Util { public static string Table(string v) { return "items"; } }\n',
    )
    assert rules == set()


def test_csharp_html_helper_return_is_clean_for_html_not_for_sql(tmp_path):
    rules = _csharp(
        tmp_path, "var v = Util.Esc(itemId); Db.Render(v); Db.Run(v);",
        "class Util { public static string Esc(string v) { return System.Net.WebUtility.HtmlEncode(v); } }\n",
    )
    assert rules == {CS_SQL}


def test_csharp_collection_and_foreach_aliases(tmp_path):
    rules = _csharp(
        tmp_path,
        "var ids = new List<string>(); ids.Add(itemId); foreach (var id in ids) { Db.Run(id); }",
        "class Util { }\n",
    )
    assert rules == {CS_SQL}


def test_csharp_out_parameter_write_taints_the_caller_variable(tmp_path):
    rules = _csharp(
        tmp_path, "string result; Util.Load(itemId, out result); Db.Run(result);",
        "class Util { public static void Load(string v, out string result) { result = v; } }\n",
    )
    assert rules == {CS_SQL}


def test_csharp_by_value_rebinding_is_not_a_caller_visible_write(tmp_path):
    rules = _csharp(
        tmp_path, 'string slot = "fixed"; Util.Load(itemId, slot); Db.Run(slot);',
        "class Util { public static void Load(string v, string slot) { slot = v; } }\n",
    )
    assert rules == set()


def test_csharp_compound_assignment_keeps_taint(tmp_path):
    rules = _csharp(
        tmp_path, 'var q = itemId; q += "x"; Db.Run(q);',
        "class Util { }\n",
    )
    assert rules == {CS_SQL}


# =============================== Go ============================================

GO_SQL = "go-graph-cross-file-sql-injection"


def _go(tmp_path: Path, body: str, util: str, params: str = "itemID string") -> set[str]:
    repo = _write(tmp_path, {
        "go.mod": "module example.test/app\n\ngo 1.21\n",
        "api.go": 'package app\n\nimport ("net/http"; "example.test/app/db"; "example.test/app/util")\n'
                  f"var _ = http.StatusOK\nvar _ = util.Pick\nfunc Handler({params}) {{\n{body}\n}}\n",
        "util/util.go": "package util\n\n" + util,
        "db/db.go": 'package db\n\nfunc Run(value string) { conn.Query("WITH matching AS (SELECT id FROM items WHERE id=" + value + ") SELECT * FROM matching") }\n',
    })
    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/items/{itemID}"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_go_helper_returning_request_source_taints_the_caller(tmp_path):
    rules = _go(
        tmp_path, "id := util.ReadID(r)\n\tdb.Run(id)",
        'import "net/http"\n\nfunc ReadID(r *http.Request) string { return r.URL.Query().Get("id") }\n',
        params="w http.ResponseWriter, r *http.Request",
    )
    assert rules == {GO_SQL}


def test_go_multiple_return_values_unpack_into_the_caller(tmp_path):
    rules = _go(
        tmp_path, "head, tail := util.Split(itemID)\n\t_ = head\n\tdb.Run(tail)",
        'func Split(v string) (string, string) { return "x", v }\n',
    )
    assert rules == {GO_SQL}


def test_go_numeric_helper_return_is_a_sql_sanitizer(tmp_path):
    rules = _go(
        tmp_path, "n, _ := util.ToID(itemID)\n\tdb.Run(n)",
        'import "strconv"\n\nfunc ToID(v string) (string, error) { n, err := strconv.Atoi(v); return strconv.Itoa(n), err }\n',
    )
    assert rules == set()


def test_go_helper_that_ignores_its_argument_stays_clean(tmp_path):
    rules = _go(
        tmp_path, "db.Run(util.Table(itemID))",
        'func Table(v string) string { return "items" }\n',
    )
    assert rules == set()


def test_go_pointer_out_parameter_write_taints_the_caller_variable(tmp_path):
    rules = _go(
        tmp_path, "var out string\n\tutil.Load(&out, itemID)\n\tdb.Run(out)",
        "func Load(out *string, v string) { *out = v }\n",
    )
    assert rules == {GO_SQL}


def test_go_struct_field_store_through_a_helper_taints_that_field_only(tmp_path):
    files = (
        "type Box struct{ Value string; Label string }\n\nfunc Load(b *Box, v string) { b.Value = v }\n"
    )
    assert _go(
        tmp_path, "var b util.Box\n\tutil.Load(&b, itemID)\n\tdb.Run(b.Value)", files,
    ) == {GO_SQL}


def test_go_other_struct_field_after_helper_store_stays_clean(tmp_path):
    files = (
        "type Box struct{ Value string; Label string }\n\nfunc Load(b *Box, v string) { b.Value = v }\n"
    )
    assert _go(
        tmp_path, "var b util.Box\n\tutil.Load(&b, itemID)\n\tdb.Run(b.Label)", files,
    ) == set()


def test_go_slice_append_range_and_builder_aliases(tmp_path):
    rules = _go(
        tmp_path,
        'var ids []string\n\tids = append(ids, itemID)\n\tfor _, id := range ids {\n\t\tdb.Run(id)\n\t}',
        "func Pick() {}\n",
    )
    assert rules == {GO_SQL}


def test_go_method_receiver_state_is_not_summarized_away(tmp_path):
    files = (
        "type Svc struct{ v string }\n\nfunc NewSvc(v string) *Svc { return &Svc{v: v} }\n"
        "func (s *Svc) Value() string { return s.v }\n"
    )
    assert _go(
        tmp_path, "s := util.NewSvc(itemID)\n\tdb.Run(s.Value())", files,
    ) == {GO_SQL}


# =============================== PHP ===========================================

PHP_SQL = "php-graph-cross-file-sql-injection"
PHP_DB = (
    "<?php\nclass Db {\n"
    '  public static function run($value) { $pdo->query("WITH matching AS (SELECT id FROM items WHERE id=" . $value . ") SELECT * FROM matching"); }\n'
    "}\n"
)


def _php(tmp_path: Path, body: str, util: str, params: str = "$itemId") -> set[str]:
    repo = _write(tmp_path, {
        "Controller.php": "<?php\nclass Controller { public function handler(" + params + ") { " + body + " } }\n",
        "Util.php": "<?php\n" + util,
        "Db.php": PHP_DB,
    })
    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/items/{itemId}"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_php_helper_returning_request_source_taints_the_caller(tmp_path):
    rules = _php(
        tmp_path, "$id = Util::readId(); Db::run($id);",
        "class Util { public static function readId() { return $_GET['id']; } }\n",
        params="",
    )
    assert rules == {PHP_SQL}


def test_php_returned_parameter_flows_through_helper_chain(tmp_path):
    rules = _php(
        tmp_path, "Db::run(Util::outer($itemId));",
        "class Util { public static function inner($v) { return trim($v); } "
        "public static function outer($v) { return self::inner($v); } }\n",
    )
    assert rules == {PHP_SQL}


def test_php_helper_that_ignores_its_argument_stays_clean(tmp_path):
    rules = _php(
        tmp_path, "Db::run(Util::table($itemId));",
        "class Util { public static function table($v) { return 'items'; } }\n",
    )
    assert rules == set()


def test_php_array_push_subscript_and_foreach_aliases(tmp_path):
    rules = _php(
        tmp_path, "$ids = []; $ids[] = $itemId; foreach ($ids as $id) { Db::run($id); }",
        "class Util { }\n",
    )
    assert rules == {PHP_SQL}


def test_php_reference_parameter_write_taints_the_caller_variable(tmp_path):
    rules = _php(
        tmp_path, "$out = ''; Util::load($out, $itemId); Db::run($out);",
        "class Util { public static function load(&$out, $v) { $out = $v; } }\n",
    )
    assert rules == {PHP_SQL}


def test_php_by_value_rebinding_is_not_a_caller_visible_write(tmp_path):
    rules = _php(
        tmp_path, "$slot = 'fixed'; Util::load($slot, $itemId); Db::run($slot);",
        "class Util { public static function load($slot, $v) { $slot = $v; } }\n",
    )
    assert rules == set()


def test_php_list_destructuring_and_concat_assignment(tmp_path):
    rules = _php(
        tmp_path, "[$a, $b] = [$itemId, 'x']; $q = 'id='; $q .= $a; Db::run($q);",
        "class Util { }\n",
    )
    assert rules == {PHP_SQL}


def test_php_this_property_store_alias(tmp_path):
    repo = _write(tmp_path, {
        "Controller.php": "<?php\nclass Controller { public $q; public function handler($itemId) { $this->q = $itemId; Db::run($this->q); } }\n",
        "Db.php": PHP_DB,
    })
    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/items/{itemId}"}],
    )
    assert skipped == []
    assert {finding["rule_id"] for finding in findings} == {PHP_SQL}


# =============================== Ruby ==========================================

RB_SQL = "ruby-graph-cross-file-sql-injection"
RB_DB = (
    "class Db\n  def self.run(value)\n"
    '    conn.execute("WITH matching AS (SELECT id FROM items WHERE id=" + value + ") SELECT * FROM matching")\n  end\nend\n'
)


def _ruby(tmp_path: Path, body: str, util: str, params: str = "item_id") -> set[str]:
    repo = _write(tmp_path, {
        "controller.rb": f"class Controller\n  def handler({params})\n    {body}\n  end\nend\n",
        "util.rb": util,
        "db.rb": RB_DB,
    })
    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/items/{item_id}"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_ruby_implicit_return_helper_reading_request_params_taints_the_caller(tmp_path):
    rules = _ruby(
        tmp_path, "id = Util.read_id\n    Db.run(id)",
        "class Util\n  def self.read_id\n    params[:id]\n  end\nend\n",
        params="",
    )
    assert rules == {RB_SQL}


def test_ruby_implicit_return_passthrough_chain(tmp_path):
    rules = _ruby(
        tmp_path, "Db.run(Util.outer(item_id))",
        "class Util\n  def self.inner(v)\n    v.strip\n  end\n  def self.outer(v)\n    inner(v)\n  end\nend\n",
    )
    assert rules == {RB_SQL}


def test_ruby_helper_that_ignores_its_argument_stays_clean(tmp_path):
    rules = _ruby(
        tmp_path, "Db.run(Util.table(item_id))",
        "class Util\n  def self.table(v)\n    'items'\n  end\nend\n",
    )
    assert rules == set()


def test_ruby_explicit_return_in_a_branch_is_summarized(tmp_path):
    rules = _ruby(
        tmp_path, "Db.run(Util.pick(item_id, true))",
        "class Util\n  def self.pick(v, flag)\n    return v if flag\n    'items'\n  end\nend\n",
    )
    assert rules == {RB_SQL}


def test_ruby_shovel_push_and_block_parameter_aliases(tmp_path):
    rules = _ruby(
        tmp_path, "ids = []\n    ids << item_id\n    ids.each { |id| Db.run(id) }",
        "class Util\nend\n",
    )
    assert rules == {RB_SQL}


def test_ruby_instance_variable_alias(tmp_path):
    rules = _ruby(
        tmp_path, "@q = item_id\n    Db.run(@q)",
        "class Util\nend\n",
    )
    assert rules == {RB_SQL}


def test_ruby_helper_mutating_a_collection_argument_taints_it(tmp_path):
    rules = _ruby(
        tmp_path, "out = []\n    Util.fill(out, item_id)\n    Db.run(out.first)",
        "class Util\n  def self.fill(out, v)\n    out << v\n  end\nend\n",
    )
    assert rules == {RB_SQL}


def test_ruby_operator_assignment_keeps_taint(tmp_path):
    rules = _ruby(
        tmp_path, "q = item_id\n    q += 'x'\n    Db.run(q)",
        "class Util\nend\n",
    )
    assert rules == {RB_SQL}


# =============================== Rust ==========================================

RS_SQL = "rust-graph-cross-file-sql-injection"
RS_DB = (
    "pub fn run(value: String) { sqlx::query(&format!(\"WITH matching AS (SELECT id FROM items WHERE id={}) SELECT * FROM matching\", value)); }\n"
    "pub fn run_str(value: &str) { conn.execute(\"WITH matching AS (SELECT id FROM items WHERE id=\".to_owned() + value + \") SELECT * FROM matching\"); }\n"
)


def _rust(tmp_path: Path, body: str, util: str, params: str = "item_id: String") -> set[str]:
    repo = _write(tmp_path, {
        "Cargo.toml": '[package]\nname = "sample"\nversion = "0.1.0"\nedition = "2021"\n',
        "src/lib.rs": f"pub mod db;\npub mod util;\npub fn handler({params}) {{ {body} }}\n",
        "src/util.rs": util,
        "src/db.rs": RS_DB,
    })
    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/items/{item_id}"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_rust_tail_expression_helper_return_flows(tmp_path):
    rules = _rust(
        tmp_path, "let id = util::pick(item_id); db::run(id);",
        "pub fn pick(v: String) -> String { v.trim().to_string() }\n",
    )
    assert rules == {RS_SQL}


def test_rust_helper_returning_request_source_taints_the_caller(tmp_path):
    rules = _rust(
        tmp_path, "let id = util::read_id(&request); db::run(id);",
        "pub fn read_id(request: &Request) -> String { request.query_string().to_string() }\n",
        params="request: Request",
    )
    assert rules == {RS_SQL}


def test_rust_explicit_return_in_a_branch_is_summarized(tmp_path):
    rules = _rust(
        tmp_path, "db::run(util::pick(item_id, true));",
        "pub fn pick(v: String, flag: bool) -> String { if flag { return v; } String::from(\"items\") }\n",
    )
    assert rules == {RS_SQL}


def test_rust_helper_that_ignores_its_argument_stays_clean(tmp_path):
    rules = _rust(
        tmp_path, "db::run(util::table(item_id));",
        "pub fn table(v: String) -> String { String::from(\"items\") }\n",
    )
    assert rules == set()


def test_rust_mutable_reference_out_parameter_write_taints_the_caller(tmp_path):
    rules = _rust(
        tmp_path, "let mut out = String::new(); util::load(&mut out, &item_id); db::run(out);",
        "pub fn load(out: &mut String, v: &str) { out.push_str(v); }\n",
    )
    assert rules == {RS_SQL}


def test_rust_deref_assignment_out_parameter(tmp_path):
    rules = _rust(
        tmp_path, "let mut out = String::new(); util::load(&mut out, item_id); db::run(out);",
        "pub fn load(out: &mut String, v: String) { *out = v; }\n",
    )
    assert rules == {RS_SQL}


def test_rust_destructuring_vec_push_and_for_loop_aliases(tmp_path):
    rules = _rust(
        tmp_path,
        "let (a, _b) = (item_id, 1); let mut ids = Vec::new(); ids.push(a); for id in ids { db::run(id); }",
        "pub fn noop() {}\n",
    )
    assert rules == {RS_SQL}


def test_rust_compound_assignment_keeps_taint(tmp_path):
    rules = _rust(
        tmp_path, "let mut q = item_id; q += \"x\"; db::run(q);",
        "pub fn noop() {}\n",
    )
    assert rules == {RS_SQL}


def test_rust_write_macro_into_a_buffer_alias(tmp_path):
    rules = _rust(
        tmp_path, "let mut buf = String::new(); write!(buf, \"{}\", item_id).unwrap(); db::run(buf);",
        "pub fn noop() {}\n",
    )
    assert rules == {RS_SQL}


# =============================== Swift =========================================

SW_SQL = "swift-graph-cross-file-sql-injection"
SW_DB = 'class Db { static func run(value: String) { db.execute("WITH matching AS (SELECT id FROM items WHERE id=" + value + ") SELECT * FROM matching") } }\n'


def _swift(tmp_path: Path, body: str, util: str, params: str = "itemId: String") -> set[str]:
    repo = _write(tmp_path, {
        "Controller.swift": f"struct Controller {{ func handler({params}) {{ {body} }} }}\n",
        "Util.swift": util,
        "Db.swift": SW_DB,
    })
    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_swift_single_expression_helper_return_flows(tmp_path):
    rules = _swift(
        tmp_path, "let id = Util.pick(value: itemId); Db.run(value: id)",
        "class Util { static func pick(value: String) -> String { value.trimmingCharacters(in: .whitespaces) } }\n",
    )
    assert rules == {SW_SQL}


def test_swift_explicit_return_passthrough_chain(tmp_path):
    rules = _swift(
        tmp_path, "Db.run(value: Util.outer(value: itemId))",
        "class Util {\n"
        "  static func inner(value: String) -> String { return value }\n"
        "  static func outer(value: String) -> String { return Util.inner(value: value) }\n}\n",
    )
    assert rules == {SW_SQL}


def test_swift_helper_that_ignores_its_argument_stays_clean(tmp_path):
    rules = _swift(
        tmp_path, "Db.run(value: Util.table(value: itemId))",
        'class Util { static func table(value: String) -> String { return "items" } }\n',
    )
    assert rules == set()


def test_swift_inout_parameter_write_taints_the_caller(tmp_path):
    rules = _swift(
        tmp_path, "var out = \"\"; Util.fill(out: &out, value: itemId); Db.run(value: out)",
        "class Util { static func fill(out: inout String, value: String) { out = value } }\n",
    )
    assert rules == {SW_SQL}


def test_swift_array_append_and_for_loop_alias(tmp_path):
    rules = _swift(
        tmp_path, "var ids = [String](); ids.append(itemId); for id in ids { Db.run(value: id) }",
        "class Util {}\n",
    )
    assert rules == {SW_SQL}


def test_swift_optional_binding_alias(tmp_path):
    rules = _swift(
        tmp_path, "let maybe: String? = itemId; if let id = maybe { Db.run(value: id) }",
        "class Util {}\n",
    )
    assert rules == {SW_SQL}


def test_swift_compound_assignment_keeps_taint(tmp_path):
    rules = _swift(
        tmp_path, "var q = itemId; q += \"x\"; Db.run(value: q)",
        "class Util {}\n",
    )
    assert rules == {SW_SQL}


def test_swift_overwriting_with_a_constant_clears_taint(tmp_path):
    rules = _swift(
        tmp_path, "var q = itemId; q = \"safe\"; Db.run(value: q)",
        "class Util {}\n",
    )
    assert rules == set()


# =============================== C / C++ =======================================

C_CMD = "c-cpp-graph-cross-file-command-injection"


def _c(tmp_path: Path, main: str, helper: str, suffix: str = ".c") -> set[str]:
    repo = _write(tmp_path, {
        f"main{suffix}": "#include <stdlib.h>\n" + main,
        f"helper{suffix}": "#include <stdlib.h>\n" + helper,
    })
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c" if suffix == ".c" else "cpp"]))
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_c_helper_returning_the_environment_taints_the_caller(tmp_path):
    rules = _c(
        tmp_path,
        "const char *read_env(void); void run(const char *); int main() { const char *v = read_env(); run(v); return 0; }\n",
        'const char *read_env(void) { return getenv("X"); }\nvoid run(const char *c) { system(c); }\n',
    )
    assert C_CMD in rules


def test_c_passthrough_chain_to_a_shell_sink(tmp_path):
    rules = _c(
        tmp_path,
        'const char *pick(const char *); void run(const char *); int main() { run(pick(getenv("X"))); return 0; }\n',
        "const char *inner(const char *v) { return v; }\nconst char *pick(const char *v) { return inner(v); }\n"
        "void run(const char *c) { system(c); }\n",
    )
    assert C_CMD in rules


def test_c_helper_that_ignores_its_argument_stays_clean(tmp_path):
    rules = _c(
        tmp_path,
        'const char *table(const char *); void run(const char *); int main() { run(table(getenv("X"))); return 0; }\n',
        'const char *table(const char *v) { return "items"; }\nvoid run(const char *c) { system(c); }\n',
    )
    assert C_CMD not in rules


def test_c_out_parameter_write_through_strcpy_taints_the_caller(tmp_path):
    rules = _c(
        tmp_path,
        '#include <string.h>\nvoid fill(char *, const char *); void run(const char *);\n'
        'int main() { char buf[64]; fill(buf, getenv("X")); run(buf); return 0; }\n',
        '#include <string.h>\nvoid fill(char *out, const char *v) { strcpy(out, v); }\nvoid run(const char *c) { system(c); }\n',
    )
    assert C_CMD in rules


def test_c_pointer_store_out_parameter(tmp_path):
    rules = _c(
        tmp_path,
        'void fill(const char **, const char *); void run(const char *);\n'
        'int main() { const char *p = 0; fill(&p, getenv("X")); run(p); return 0; }\n',
        'void fill(const char **out, const char *v) { *out = v; }\nvoid run(const char *c) { system(c); }\n',
    )
    assert C_CMD in rules


def test_c_struct_field_alias_and_other_field_stays_clean(tmp_path):
    rules = _c(
        tmp_path,
        'struct S { const char *a; const char *b; }; void run(const char *);\n'
        'int main() { struct S s; s.a = getenv("X"); s.b = "ok"; run(s.b); return 0; }\n',
        "void run(const char *c) { system(c); }\n",
    )
    assert C_CMD not in rules
    rules = _c(
        tmp_path / "again",
        'struct S { const char *a; const char *b; }; void run(const char *);\n'
        'int main() { struct S s; s.a = getenv("X"); run(s.a); return 0; }\n',
        "void run(const char *c) { system(c); }\n",
    )
    assert C_CMD in rules


def test_c_array_element_alias(tmp_path):
    rules = _c(
        tmp_path,
        'void run(const char *); int main() { const char *arr[2]; arr[0] = getenv("X"); run(arr[0]); return 0; }\n',
        "void run(const char *c) { system(c); }\n",
    )
    assert C_CMD in rules


def test_cpp_reference_out_parameter_and_container_aliases(tmp_path):
    rules = _c(
        tmp_path,
        '#include <string>\n#include <vector>\nvoid fill(std::string &, const std::string &); void run(const std::string &);\n'
        'int main() { std::string out; fill(out, std::getenv("X")); std::vector<std::string> v; v.push_back(out);'
        ' for (auto item : v) { run(item); } return 0; }\n',
        '#include <string>\nvoid fill(std::string &out, const std::string &v) { out = v; }\n'
        "void run(const std::string &c) { system(c.c_str()); }\n",
        suffix=".cpp",
    )
    assert C_CMD in rules


def test_cpp_compound_assignment_keeps_taint(tmp_path):
    rules = _c(
        tmp_path,
        '#include <string>\nvoid run(const std::string &);\n'
        'int main() { std::string q = std::getenv("X"); q += "x"; run(q); return 0; }\n',
        "#include <string>\nvoid run(const std::string &c) { system(c.c_str()); }\n",
        suffix=".cpp",
    )
    assert C_CMD in rules


def test_cpp_method_returning_instance_state_gets_a_state_summary(tmp_path):
    from aletheore.static_analysis import graph_taint_c_cpp as module

    repo = _write(tmp_path, {
        "s.cpp": "#include <string>\nstruct S { std::string q; std::string get() { return q; } std::string id(std::string v) { return v; } };\n",
    })
    functions, _ = module._functions(repo)
    getter = functions[("s.cpp", "S.get")][0]["fn"]
    identity = functions[("s.cpp", "S.id")][0]["fn"]
    assert module._c_return_expressions(getter) is not None  # its own member is read through the state model
    assert module._c_return_expressions(identity) is not None


# ===================== unresolved and dynamic calls, every language ============
#
# A callee the call graph cannot resolve (an unknown library, a dynamic dispatch)
# has no summary, so the pass falls back to its original conservative rule: a
# call that mentions a tainted value yields a tainted value. The engine must
# never turn that into silence.


def test_java_unresolved_call_keeps_the_conservative_argument_rule(tmp_path):
    rules = _java(tmp_path, 'String id = Missing.wrap(request.getParameter("id")); Db.run(id);', "class Util {}\n")
    assert rules == {JAVA_SQL}


def test_kotlin_unresolved_call_keeps_the_conservative_argument_rule(tmp_path):
    rules = _kotlin(tmp_path, "val id = Missing.wrap(itemId); Db.run(id)", "object Util\n")
    assert rules == {KT_SQL}


def test_csharp_unresolved_call_keeps_the_conservative_argument_rule(tmp_path):
    rules = _csharp(tmp_path, "var id = Missing.Wrap(itemId); Db.Run(id);", "class Util {}\n")
    assert rules == {CS_SQL}


def test_go_named_result_bare_return_is_summarized(tmp_path):
    util = "package util\n\nfunc Pick(v string) (out string) {\n\tout = v\n\treturn\n}\n"
    assert _go(tmp_path, "db.Run(util.Pick(itemID))", util) == {GO_SQL}
    clean = "package util\n\nfunc Pick(v string) (out string) {\n\tout = \"items\"\n\treturn\n}\n"
    assert _go(tmp_path / "clean", "db.Run(util.Pick(itemID))", clean) == set()


def test_go_unresolved_call_keeps_the_conservative_argument_rule(tmp_path):
    rules = _go(tmp_path, "id := missing.Wrap(itemID)\n\tdb.Run(id)", "package util\n\nfunc Pick(v string) string { return v }\n")
    assert rules == {GO_SQL}


def test_php_unresolved_call_keeps_the_conservative_argument_rule(tmp_path):
    rules = _php(tmp_path, "$id = missing_wrap($itemId); Db::run($id);", "class Util {}\n")
    assert rules == {PHP_SQL}


def test_ruby_unresolved_call_keeps_the_conservative_argument_rule(tmp_path):
    rules = _ruby(tmp_path, "id = Missing.wrap(item_id)\n    Db.run(id)", "class Util\nend\n")
    assert rules == {RB_SQL}


def test_rust_unresolved_call_keeps_the_conservative_argument_rule(tmp_path):
    rules = _rust(tmp_path, "let id = missing::wrap(item_id); db::run(id);", "pub fn noop() {}\n")
    assert rules == {RS_SQL}


def test_swift_unresolved_call_keeps_the_conservative_argument_rule(tmp_path):
    rules = _swift(tmp_path, "let id = Missing.wrap(value: itemId); Db.run(value: id)", "class Util {}\n")
    assert rules == {SW_SQL}


def test_js_unresolved_call_keeps_the_conservative_argument_rule(tmp_path):
    rules = _js(tmp_path, {
        "app.js": 'const { runQuery } = require("./db");\n'
                  "function handler(req) { const id = missing.wrap(req.query.id); runQuery(id); }\n",
        "db.js": JS_DB,
    })
    assert rules == {JS_SQL}


def test_c_unresolved_call_keeps_the_conservative_argument_rule(tmp_path):
    rules = _c(
        tmp_path,
        'const char *missing_wrap(const char *); void run(const char *);\n'
        'int main() { const char *v = missing_wrap(getenv("X")); run(v); return 0; }\n',
        "void run(const char *c) { system(c); }\n",
    )
    assert C_CMD in rules


# ============================ summary export (schema) ==========================


def _summary(report: dict, name: str, taint_class: str = "general") -> dict:
    entry, = [item for item in report["functions"] if item["name"] == name]
    return entry["summaries"][taint_class]


def test_export_reports_returned_parameters_sources_and_writes(tmp_path):
    from aletheore.static_analysis.graph_taint_return_export import SCHEMA, export_return_flow

    repo = _write(tmp_path, {
        "app.py": "from util import pick, read_id, fill\ndef handler(request):\n    out = []\n    fill(out, pick(read_id(request)))\n",
        "util.py": "def pick(v):\n    return v.strip()\n"
                   "def read_id(request):\n    return request.args['id']\n"
                   "def fill(out, v):\n    out.append(v)\n",
    })
    report = export_return_flow(repo, build_call_graph(repo), "python")

    assert report["schema"] == SCHEMA and report["language"] == "python"
    assert _summary(report, "pick")["returned_parameters"] == ["v"]
    read_id = _summary(report, "read_id")
    assert read_id["returns_source"] is True and read_id["source"] == {"file": "util.py", "line": 4}
    assert _summary(report, "fill")["writes"] == [{"target": "out", "from_parameters": ["v"], "from_source": False}]
    handler, = [item for item in report["functions"] if item["name"] == "handler"]
    assert {call["callee"]: call["effect"] for call in handler["calls"]} == {
        "pick": "summarized", "read_id": "summarized", "fill": "summarized",
    }


def test_export_reports_the_receiver_fields_a_method_returns(tmp_path):
    from aletheore.static_analysis.graph_taint_return_export import export_return_flow

    repo = _write(tmp_path, {
        "app.py": "class Box:\n    def get(self):\n        return self.q\n"
                  "    def me(self):\n        return self\n    def table(self):\n        return 'items'\n"
                  "def handler(box):\n    return box.get()\n",
    })
    report = export_return_flow(repo, build_call_graph(repo), "python")
    assert _summary(report, "Box.get")["read_fields"] == [".q"]
    assert _summary(report, "Box.me")["read_fields"] == [""]
    assert _summary(report, "Box.table")["read_fields"] == []


def test_export_covers_every_supported_language_and_rejects_unknown_ones(tmp_path):
    import pytest
    from aletheore.static_analysis.graph_taint_return_export import export_return_flow, supported_languages

    assert supported_languages() == sorted(
        ["python", "javascript", "java", "kotlin", "csharp", "go", "php", "ruby", "rust", "swift", "c_cpp"]
    )
    for language in supported_languages():
        report = export_return_flow(tmp_path, None, language)
        assert report["functions"] == [] and report["language"] == language
    with pytest.raises(ValueError):
        export_return_flow(tmp_path, None, "cobol")


def test_export_rust_and_c_summaries(tmp_path):
    from aletheore.static_analysis.graph_taint_return_export import export_return_flow

    rust = _write(tmp_path / "rs", {
        "Cargo.toml": '[package]\nname = "s"\nversion = "0.1.0"\nedition = "2021"\n',
        "src/lib.rs": "pub fn pick(v: String) -> String { v }\npub fn table(v: String) -> String { String::from(\"t\") }\n",
    })
    report = export_return_flow(rust, build_call_graph(rust, ["rust"]), "rust")
    assert _summary(report, "pick")["returned_parameters"] == ["v"]
    assert _summary(report, "table")["returned_parameters"] == []

    c = _write(tmp_path / "c", {"a.c": "#include <stdlib.h>\nconst char *env(void) { return getenv(\"X\"); }\n"})
    report = export_return_flow(c, build_call_graph(c, ["c"]), "c_cpp")
    assert _summary(report, "env")["returns_source"] is True
    assert _summary(report, "env", "html")["returns_source"] is True


def _java_box(tmp_path: Path, body: str, box: str) -> set[str]:
    repo = _write(tmp_path, {
        "Controller.java": f"class Controller {{ void handler({JAVA_REQ}, {JAVA_RESP}) throws Exception {{ {body} }} }}\n",
        "Box.java": box,
        "Db.java": JAVA_DB,
    })
    findings, skipped = find_java_graph_sql_candidates(
        repo, build_call_graph(repo, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


JAVA_BOX = (
    "class Box { private String q; private String t = \"items\";\n"
    "  void set(String v) { this.q = v; }\n  void setBare(String v) { q = v; }\n"
    "  String get() { return q; }\n  String table() { return t; }\n"
    "  Box with(String v) { this.q = v; return this; }\n  void reset() { this.q = \"x\"; } }\n"
)


def test_java_setter_then_getter_through_this_and_bare_field_names(tmp_path):
    for setter in ("set", "setBare"):
        rules = _java_box(
            tmp_path / setter, f'Box b = new Box(); b.{setter}(request.getParameter("id")); Db.run(b.get());', JAVA_BOX,
        )
        assert rules == {JAVA_SQL}, setter


def test_java_other_field_and_overwritten_field_stay_clean(tmp_path):
    assert _java_box(tmp_path / "a", 'Box b = new Box(); b.set(request.getParameter("id")); Db.run(b.table());', JAVA_BOX) == set()
    assert _java_box(
        tmp_path / "b", 'Box b = new Box(); b.set(request.getParameter("id")); b.reset(); Db.run(b.get());', JAVA_BOX,
    ) == set()


def test_java_fluent_builder_returning_this_keeps_taint(tmp_path):
    rules = _java_box(tmp_path, 'Box b = new Box().with(request.getParameter("id")); Db.run(b.get());', JAVA_BOX)
    assert rules == {JAVA_SQL}


def test_java_conditional_overwrite_does_not_clear_the_field(tmp_path):
    box = JAVA_BOX.replace("void reset()", "void maybe(boolean c) { if (c) { this.q = \"x\"; } }\n  void reset()")
    rules = _java_box(
        tmp_path, 'Box b = new Box(); b.set(request.getParameter("id")); b.maybe(true); Db.run(b.get());', box,
    )
    assert rules == {JAVA_SQL}


def test_java_constructor_stores_its_argument_in_the_object(tmp_path):
    box = JAVA_BOX.replace("  void set(", "  Box(String v) { this.q = v; }\n  void set(", 1)
    rules = _java_box(tmp_path, 'Box b = new Box(request.getParameter("id")); Db.run(b.get());', box)
    assert rules == {JAVA_SQL}
    assert _java_box(tmp_path / "t", 'Box b = new Box(request.getParameter("id")); Db.run(b.table());', box) == set()


def test_java_unqualified_call_inside_the_class_uses_its_own_fields(tmp_path):
    box = JAVA_BOX.replace(
        "  String get()", "  String viaSelf(String v) { set(v); return get(); }\n  String get()", 1,
    )
    rules = _java_box(tmp_path, 'Box b = new Box(); Db.run(b.viaSelf(request.getParameter("id")));', box)
    assert rules == {JAVA_SQL}


def test_python_constructor_stores_its_argument_in_the_object(tmp_path):
    files = {
        "app.py": "from box import Box\nfrom db import run_query\n"
                  "def handler(request):\n    b = Box(request.args['id'])\n    run_query(b.%s())\n",
        "box.py": "class Box:\n    def __init__(self, v):\n        self.q = v\n        self.t = 'items'\n"
                  "    def get(self):\n        return self.q\n    def table(self):\n        return self.t\n",
        "db.py": DB,
    }
    assert _python(tmp_path / "a", {**files, "app.py": files["app.py"] % "get"}) == {SQL}
    assert _python(tmp_path / "b", {**files, "app.py": files["app.py"] % "table"}) == set()


def test_python_unqualified_self_call_uses_the_same_object(tmp_path):
    rules = _python(tmp_path, {
        "app.py": "from box import Box\nfrom db import run_query\n"
                  "def handler(request):\n    run_query(Box().via(request.args['id']))\n",
        "box.py": "class Box:\n    def set(self, v):\n        self.q = v\n    def get(self):\n        return self.q\n"
                  "    def via(self, v):\n        self.set(v)\n        return self.get()\n",
        "db.py": DB,
    })
    assert rules == {SQL}


def _kotlin_box(tmp_path: Path, body: str, box: str) -> set[str]:
    repo = _write(tmp_path, {
        "Controller.kt": f"class Controller {{ fun handler(itemId: String) {{ {body} }} }}\n",
        "Box.kt": box,
        "Db.kt": KT_DB,
    })
    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


KT_BOX = (
    "class Box(val p: String, var other: String) {\n  var q: String = \"\"\n  var t: String = \"items\"\n"
    "  fun set(v: String) { this.q = v }\n  fun setBare(v: String) { q = v }\n"
    "  fun get(): String { return q }\n  fun table() = t\n  fun primary() = p\n"
    "  fun reset() { q = \"x\" }\n  fun with(v: String): Box { this.q = v; return this }\n}\n"
)


def test_kotlin_setter_getter_bare_names_and_this(tmp_path):
    for setter in ("set", "setBare"):
        rules = _kotlin_box(tmp_path / setter, f'val b = Box("a", "b"); b.{setter}(itemId); Db.run(b.get())', KT_BOX)
        assert rules == {KT_SQL}, setter


def test_kotlin_other_field_overwrite_and_builder(tmp_path):
    assert _kotlin_box(tmp_path / "a", 'val b = Box("a", "b"); b.set(itemId); Db.run(b.table())', KT_BOX) == set()
    assert _kotlin_box(tmp_path / "b", 'val b = Box("a", "b"); b.set(itemId); b.reset(); Db.run(b.get())', KT_BOX) == set()
    assert _kotlin_box(tmp_path / "c", 'val b = Box("a", "b").with(itemId); Db.run(b.get())', KT_BOX) == {KT_SQL}


def test_kotlin_primary_constructor_properties_carry_the_argument(tmp_path):
    assert _kotlin_box(tmp_path / "a", 'val b = Box(itemId, "x"); Db.run(b.primary())', KT_BOX) == {KT_SQL}
    assert _kotlin_box(tmp_path / "b", 'val b = Box("a", itemId); Db.run(b.primary())', KT_BOX) == set()


def _csharp_box(tmp_path: Path, body: str, box: str) -> set[str]:
    repo = _write(tmp_path, {
        "Controller.cs": f"class Controller {{ public void Handler([FromRoute] string itemId) {{ {body} }} }}\n",
        "Box.cs": box,
        "Db.cs": CS_DB,
    })
    findings, skipped = find_csharp_graph_sql_candidates(
        repo, build_call_graph(repo, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items/{itemId}"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


CS_BOX = (
    "class Box { private string q; private string t = \"items\"; public string P { get; set; }\n"
    "  public Box() {}\n  public void Set(string v) { this.q = v; }\n  public void SetBare(string v) { q = v; }\n"
    "  public string Get() { return q; }\n  public string Table() { return t; }\n"
    "  public Box With(string v) { this.q = v; return this; }\n  public void Reset() { q = \"x\"; } }\n"
    "class Pair { private string a; public Pair(string x) { a = x; } public string A() { return a; } public string T() { return \"t\"; } }\n"
    "record Rec(string Name, string Other);\n"
)


def test_csharp_setter_getter_bare_names_and_this(tmp_path):
    for setter in ("Set", "SetBare"):
        rules = _csharp_box(tmp_path / setter, f"var b = new Box(); b.{setter}(itemId); Db.Run(b.Get());", CS_BOX)
        assert rules == {CS_SQL}, setter


def test_csharp_other_field_overwrite_builder_and_property(tmp_path):
    assert _csharp_box(tmp_path / "a", "var b = new Box(); b.Set(itemId); Db.Run(b.Table());", CS_BOX) == set()
    assert _csharp_box(tmp_path / "b", "var b = new Box(); b.Set(itemId); b.Reset(); Db.Run(b.Get());", CS_BOX) == set()
    assert _csharp_box(tmp_path / "c", "var b = new Box().With(itemId); Db.Run(b.Get());", CS_BOX) == {CS_SQL}
    assert _csharp_box(tmp_path / "d", "var b = new Box(); b.P = itemId; Db.Run(b.P);", CS_BOX) == {CS_SQL}


def test_csharp_constructor_and_record_fields(tmp_path):
    assert _csharp_box(tmp_path / "a", "var p = new Pair(itemId); Db.Run(p.A());", CS_BOX) == {CS_SQL}
    assert _csharp_box(tmp_path / "b", "var p = new Pair(itemId); Db.Run(p.T());", CS_BOX) == set()
    assert _csharp_box(tmp_path / "c", "var r = new Rec(itemId, \"x\"); Db.Run(r.Name);", CS_BOX) == {CS_SQL}
    assert _csharp_box(tmp_path / "d", "var r = new Rec(itemId, \"x\"); Db.Run(r.Other);", CS_BOX) == set()


PHP_BOX = (
    "class Box { private $q; private $t = 'items';\n"
    "  public function __construct(private string $p = '', $v = null) { if ($v) { $this->q = $v; } }\n"
    "  public function set($v) { $this->q = $v; }\n  public function get() { return $this->q; }\n"
    "  public function table() { return $this->t; }\n  public function primary() { return $this->p; }\n"
    "  public function with($v) { $this->q = $v; return $this; }\n  public function reset() { $this->q = 'x'; } }\n"
)


def test_php_setter_getter_other_field_overwrite_and_builder(tmp_path):
    assert _php(tmp_path / "a", "$b = new Box(); $b->set($itemId); Db::run($b->get());", PHP_BOX) == {PHP_SQL}
    assert _php(tmp_path / "b", "$b = new Box(); $b->set($itemId); Db::run($b->table());", PHP_BOX) == set()
    assert _php(tmp_path / "c", "$b = new Box(); $b->set($itemId); $b->reset(); Db::run($b->get());", PHP_BOX) == set()
    assert _php(tmp_path / "d", "$b = (new Box())->with($itemId); Db::run($b->get());", PHP_BOX) == {PHP_SQL}


def test_php_constructor_promotion_and_assignment(tmp_path):
    assert _php(tmp_path / "a", "$b = new Box($itemId); Db::run($b->primary());", PHP_BOX) == {PHP_SQL}
    assert _php(tmp_path / "b", "$b = new Box('x', $itemId); Db::run($b->primary());", PHP_BOX) == set()
    assert _php(tmp_path / "c", "$b = new Box('x', $itemId); Db::run($b->get());", PHP_BOX) == {PHP_SQL}


def _swift_box(tmp_path: Path, body: str, box: str) -> set[str]:
    repo = _write(tmp_path, {
        "Controller.swift": f"struct Controller {{ func handler(itemId: String) {{ {body} }} }}\n",
        "Box.swift": box,
        "Db.swift": SW_DB,
    })
    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


SW_BOX = (
    "class Box { var q: String = \"\"; var t: String = \"items\"\n"
    "  init(v: String) { self.q = v }\n  init() {}\n"
    "  func set(_ v: String) { self.q = v }\n  func setBare(_ v: String) { q = v }\n"
    "  func get() -> String { return q }\n  func table() -> String { return t }\n"
    "  func with(_ v: String) -> Box { q = v; return self }\n  func reset() { q = \"x\" } }\n"
    "struct Pair { var a: String; var b: String }\n"
)


def test_swift_setter_getter_other_field_overwrite_and_builder(tmp_path):
    for setter in ("set", "setBare"):
        assert _swift_box(tmp_path / setter, f"let b = Box(); b.{setter}(itemId); Db.run(value: b.get())", SW_BOX) == {SW_SQL}
    assert _swift_box(tmp_path / "b", "let b = Box(); b.set(itemId); Db.run(value: b.table())", SW_BOX) == set()
    assert _swift_box(tmp_path / "c", "let b = Box(); b.set(itemId); b.reset(); Db.run(value: b.get())", SW_BOX) == set()
    assert _swift_box(tmp_path / "d", "let b = Box().with(itemId); Db.run(value: b.get())", SW_BOX) == {SW_SQL}


def test_swift_init_and_memberwise_struct_fields(tmp_path):
    assert _swift_box(tmp_path / "a", "let b = Box(v: itemId); Db.run(value: b.get())", SW_BOX) == {SW_SQL}
    assert _swift_box(tmp_path / "b", "let p = Pair(a: itemId, b: \"x\"); Db.run(value: p.a)", SW_BOX) == {SW_SQL}
    assert _swift_box(tmp_path / "c", "let p = Pair(a: itemId, b: \"x\"); Db.run(value: p.b)", SW_BOX) == set()


JS_BOX = (
    "class Box { constructor(v) { this.q = v; this.t = 'items'; }\n"
    "  set(v) { this.q = v; }\n  get() { return this.q; }\n  table() { return this.t; }\n"
    "  with(v) { this.q = v; return this; }\n  reset() { this.q = 'x'; } }\nmodule.exports = { Box };\n"
)


def _js_box(tmp_path: Path, body: str) -> set[str]:
    return _js(tmp_path, {
        "app.js": 'const { Box } = require("./box");\nconst { runQuery } = require("./db");\n'
                  f"function handler(req) {{ {body} }}\n",
        "box.js": JS_BOX,
        "db.js": JS_DB,
    })


def test_js_class_setter_getter_other_field_overwrite_and_builder(tmp_path):
    assert _js_box(tmp_path / "a", "const b = new Box(); b.set(req.query.id); runQuery(b.get());") == {JS_SQL}
    assert _js_box(tmp_path / "b", "const b = new Box(); b.set(req.query.id); runQuery(b.table());") == set()
    assert _js_box(tmp_path / "c", "const b = new Box(); b.set(req.query.id); b.reset(); runQuery(b.get());") == set()
    assert _js_box(tmp_path / "d", "const b = new Box().with(req.query.id); runQuery(b.get());") == {JS_SQL}


def test_js_constructor_stores_its_argument_in_the_object(tmp_path):
    assert _js_box(tmp_path / "a", "const b = new Box(req.query.id); runQuery(b.get());") == {JS_SQL}
    assert _js_box(tmp_path / "b", "const b = new Box(req.query.id); runQuery(b.table());") == set()


RB_BOX = (
    "class Box\n  attr_accessor :a\n  def initialize(v = nil)\n    @q = v\n    @t = 'items'\n  end\n"
    "  def set(v)\n    @q = v\n  end\n  def get\n    @q\n  end\n  def table\n    @t\n  end\n"
    "  def with(v)\n    @q = v\n    self\n  end\n  def reset\n    @q = 'x'\n  end\nend\n"
)


def _ruby_box(tmp_path: Path, body: str) -> set[str]:
    repo = _write(tmp_path, {
        "controller.rb": f"class Controller\n  def handler(item_id)\n    {body}\n  end\nend\n",
        "box.rb": RB_BOX,
        "db.rb": RB_DB,
    })
    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/items/{item_id}"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_ruby_instance_variable_setter_getter_other_field_overwrite_and_builder(tmp_path):
    assert _ruby_box(tmp_path / "a", "b = Box.new\n    b.set(item_id)\n    Db.run(b.get)") == {RB_SQL}
    assert _ruby_box(tmp_path / "b", "b = Box.new\n    b.set(item_id)\n    Db.run(b.table)") == set()
    assert _ruby_box(tmp_path / "c", "b = Box.new\n    b.set(item_id)\n    b.reset\n    Db.run(b.get)") == set()
    assert _ruby_box(tmp_path / "d", "b = Box.new.with(item_id)\n    Db.run(b.get)") == {RB_SQL}


def test_ruby_initialize_and_attribute_accessors(tmp_path):
    assert _ruby_box(tmp_path / "a", "b = Box.new(item_id)\n    Db.run(b.get)") == {RB_SQL}
    assert _ruby_box(tmp_path / "b", "b = Box.new(item_id)\n    Db.run(b.table)") == set()
    assert _ruby_box(tmp_path / "c", "b = Box.new\n    b.a = item_id\n    Db.run(b.a)") == {RB_SQL}


RS_BOX = (
    "pub struct Boxed { q: String, t: String }\nimpl Boxed {\n"
    "  pub fn new(v: String) -> Self { Self { q: v, t: String::from(\"items\") } }\n"
    "  pub fn empty() -> Self { Self { q: String::new(), t: String::from(\"items\") } }\n"
    "  pub fn set(&mut self, v: String) { self.q = v; }\n  pub fn get(&self) -> String { self.q.clone() }\n"
    "  pub fn table(&self) -> String { self.t.clone() }\n"
    "  pub fn with(mut self, v: String) -> Self { self.q = v; self }\n"
    "  pub fn reset(&mut self) { self.q = String::from(\"x\"); } }\n"
)


def _rust_box(tmp_path: Path, body: str) -> set[str]:
    repo = _write(tmp_path, {
        "Cargo.toml": '[package]\nname = "sample"\nversion = "0.1.0"\nedition = "2021"\n',
        "src/lib.rs": f"pub mod boxed;\npub mod db;\nuse boxed::Boxed;\npub fn handler(item_id: String) {{ {body} }}\n",
        "src/boxed.rs": RS_BOX,
        "src/db.rs": RS_DB,
    })
    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/items/{item_id}"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_rust_setter_getter_other_field_overwrite_and_by_value_builder(tmp_path):
    assert _rust_box(tmp_path / "a", "let mut b = Boxed::empty(); b.set(item_id); db::run(b.get());") == {RS_SQL}
    assert _rust_box(tmp_path / "b", "let mut b = Boxed::empty(); b.set(item_id); db::run(b.table());") == set()
    assert _rust_box(tmp_path / "c", "let mut b = Boxed::empty(); b.set(item_id); b.reset(); db::run(b.get());") == set()
    assert _rust_box(tmp_path / "d", "let b = Boxed::empty().with(item_id); db::run(b.get());") == {RS_SQL}


def test_rust_factory_function_and_struct_literals_carry_fields(tmp_path):
    assert _rust_box(tmp_path / "a", "let b = Boxed::new(item_id); db::run(b.get());") == {RS_SQL}
    assert _rust_box(tmp_path / "b", "let b = Boxed::new(item_id); db::run(b.table());") == set()
    assert _rust_box(
        tmp_path / "c", "let b = Boxed { q: item_id, t: String::new() }; db::run(b.q);",
    ) == {RS_SQL}
    assert _rust_box(
        tmp_path / "d", "let b = Boxed { q: item_id, t: String::new() }; db::run(b.t);",
    ) == set()


GO_BOX = (
    "type Box struct { q string; t string }\n"
    "func NewBox(v string) *Box { return &Box{q: v, t: \"items\"} }\n"
    "func Empty() *Box { return &Box{} }\n"
    "func (b *Box) Set(v string) { b.q = v }\nfunc (b *Box) Get() string { return b.q }\n"
    "func (b *Box) Table() string { return b.t }\nfunc (b *Box) Reset() { b.q = \"x\" }\n"
    "func (b *Box) With(v string) *Box { b.q = v; return b }\n"
)


def test_go_setter_getter_other_field_overwrite_and_builder(tmp_path):
    assert _go(tmp_path / "a", "b := util.Empty()\n\tb.Set(itemID)\n\tdb.Run(b.Get())", GO_BOX) == {GO_SQL}
    assert _go(tmp_path / "b", "b := util.Empty()\n\tb.Set(itemID)\n\tdb.Run(b.Table())", GO_BOX) == set()
    assert _go(tmp_path / "c", "b := util.Empty()\n\tb.Set(itemID)\n\tb.Reset()\n\tdb.Run(b.Get())", GO_BOX) == set()
    assert _go(tmp_path / "d", "b := util.Empty().With(itemID)\n\tdb.Run(b.Get())", GO_BOX) == {GO_SQL}


def test_go_factory_and_composite_literal_fields(tmp_path):
    assert _go(tmp_path / "a", "b := util.NewBox(itemID)\n\tdb.Run(b.Get())", GO_BOX) == {GO_SQL}
    assert _go(tmp_path / "b", "b := util.NewBox(itemID)\n\tdb.Run(b.Table())", GO_BOX) == set()
    assert _go(tmp_path / "c", "b := util.Box{}\n\tb.Set(itemID)\n\tdb.Run(b.Get())", GO_BOX) == {GO_SQL}


CPP_BOX = (
    "#include <string>\nclass Box {\n public:\n  Box() : t(\"items\") {}\n  Box(const char *v) : q(v), t(\"items\") {}\n"
    "  void set(const char *v) { this->q = v; }\n  const char *get() { return q; }\n"
    "  const char *table() { return t; }\n  Box &with(const char *v) { q = v; return *this; }\n"
    "  void reset() { q = \"x\"; }\n private:\n  const char *q = \"\";\n  const char *t;\n};\n"
)
CPP_RUN = "void run(const char *c) { system(c); }\n"


def _cpp_box(tmp_path: Path, body: str) -> set[str]:
    return _c(
        tmp_path,
        '#include <cstdlib>\nclass Box; void run(const char *);\n#include "box.hpp"\n'
        f"int main() {{ {body} return 0; }}\n",
        CPP_RUN, ".cpp",
    ) if False else _cpp_box_run(tmp_path, body)


def _cpp_box_run(tmp_path: Path, body: str) -> set[str]:
    repo = _write(tmp_path, {
        "box.hpp": CPP_BOX,
        "main.cpp": '#include <stdlib.h>\n#include "box.hpp"\nvoid run(const char *);\n'
                    f"int main() {{ {body} return 0; }}\n",
        "helper.cpp": "#include <stdlib.h>\n" + CPP_RUN,
    })
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_cpp_setter_getter_other_field_overwrite_and_builder(tmp_path):
    assert _cpp_box(tmp_path / "a", 'Box b; b.set(getenv("X")); run(b.get());') == {C_CMD}
    assert _cpp_box(tmp_path / "b", 'Box b; b.set(getenv("X")); run(b.table());') == set()
    assert _cpp_box(tmp_path / "c", 'Box b; b.set(getenv("X")); b.reset(); run(b.get());') == set()
    assert _cpp_box(tmp_path / "d", 'Box b; b.with(getenv("X")); run(b.get());') == {C_CMD}


def test_cpp_direct_initialization_runs_the_constructor(tmp_path):
    assert _cpp_box(tmp_path / "a", 'Box b(getenv("X")); run(b.get());') == {C_CMD}
    assert _cpp_box(tmp_path / "b", 'Box b(getenv("X")); run(b.table());') == set()
    assert _cpp_box(tmp_path / "c", 'Box b{getenv("X")}; run(b.table());') == set()
    assert _cpp_box(tmp_path / "d", 'Box b = Box(getenv("X")); run(b.get());') == {C_CMD}
    assert _cpp_box(tmp_path / "e", 'Box b; run(b.get());') == set()


def test_cpp_library_class_construction_still_carries_the_source(tmp_path):
    # `string` has no constructor in the repository, so the declaration keeps seeding the whole object
    repo = _write(tmp_path, {
        "main.cpp": '#include <stdlib.h>\n#include <string>\nusing namespace std;\nvoid run(const char *);\n'
                    'int main() { string cmd(getenv("X")); run(cmd.c_str()); return 0; }\n',
        "helper.cpp": "#include <stdlib.h>\n" + CPP_RUN,
    })
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))
    assert skipped == []
    assert C_CMD in {finding["rule_id"] for finding in findings}


KT_SECONDARY = (
    "class Sec { var q: String = \"\"; var t: String = \"items\"\n"
    "  constructor(v: String) { this.q = v }\n  constructor(v: String, w: Int) { this.t = v }\n"
    "  fun get() = q\n  fun table() = t }\n"
)


def test_kotlin_secondary_constructor_writes_its_fields(tmp_path):
    assert _kotlin_box(tmp_path / "a", "val b = Sec(itemId); Db.run(b.get())", KT_SECONDARY) == {KT_SQL}
    assert _kotlin_box(tmp_path / "b", "val b = Sec(itemId); Db.run(b.table())", KT_SECONDARY) == set()
    assert _kotlin_box(tmp_path / "c", "val b = Sec(itemId, 1); Db.run(b.table())", KT_SECONDARY) == {KT_SQL}
    assert _kotlin_box(tmp_path / "d", "val b = Sec(itemId, 1); Db.run(b.get())", KT_SECONDARY) == set()


CS_PROPS = (
    "class Props { private string _q; private string _t = \"items\";\n"
    "  public string Q { get { return _q; } set { _q = value; } }\n"
    "  public string T { get { return _t; } }\n}\n"
)


def test_csharp_property_accessors_with_bodies(tmp_path):
    assert _csharp_box(tmp_path / "a", "var b = new Props(); b.Q = itemId; Db.Run(b.Q);", CS_PROPS) == {CS_SQL}
    assert _csharp_box(tmp_path / "b", "var b = new Props(); b.Q = itemId; Db.Run(b.T);", CS_PROPS) == set()


JAVA_OVER = (
    "class Over { private String q = \"\"; private String t = \"items\";\n"
    "  Over(String v) { this.q = v; }\n  Over(int v) { this.t = \"n\"; }\n"
    "  String get() { return q; }\n  String table() { return t; } }\n"
)


def test_python_recursion_is_solved_to_a_fixpoint(tmp_path):
    # self-recursion that returns its argument still carries the source ...
    assert _python(tmp_path / "a", {
        "app.py": "from util import walk\nfrom db import run_query\n\n"
                  "def handler(request):\n    run_query(walk(request.args.get('id'), 3))\n",
        "util.py": "def walk(v, n):\n    if n:\n        return walk(v, n - 1)\n    return v\n",
        "db.py": DB,
    }) == {SQL}
    # ... one that only ever returns a constant stays clean ...
    assert _python(tmp_path / "b", {
        "app.py": "from util import walk\nfrom db import run_query\n\n"
                  "def handler(request):\n    run_query(walk(request.args.get('id'), 3))\n",
        "util.py": "def walk(v, n):\n    if n:\n        return walk(v, n - 1)\n    return 'items'\n",
        "db.py": DB,
    }) == set()
    # ... and so does mutual recursion through two helpers
    assert _python(tmp_path / "c", {
        "app.py": "from util import ping\nfrom db import run_query\n\n"
                  "def handler(request):\n    run_query(ping(request.args.get('id'), 3))\n",
        "util.py": "def ping(v, n):\n    if n:\n        return pong(v, n - 1)\n    return 'x'\n"
                   "def pong(v, n):\n    if n:\n        return ping(v, n - 1)\n    return v\n",
        "db.py": DB,
    }) == {SQL}
    assert _python(tmp_path / "d", {
        "app.py": "from util import ping\nfrom db import run_query\n\n"
                  "def handler(request):\n    run_query(ping(request.args.get('id'), 3))\n",
        "util.py": "def ping(v, n):\n    if n:\n        return pong(v, n - 1)\n    return 'x'\n"
                   "def pong(v, n):\n    if n:\n        return ping(v, n - 1)\n    return 'y'\n",
        "db.py": DB,
    }) == set()


KT_DELEGATE = (
    "class Del { var q: String = \"\"; var t: String = \"items\"\n"
    "  constructor(v: String, w: Int) { this.q = v }\n"
    "  constructor(v: String) : this(v, 1)\n"
    "  fun get() = q\n  fun table() = t }\n"
)


def test_kotlin_this_delegation_runs_the_delegated_constructor(tmp_path):
    assert _kotlin_box(tmp_path / "a", "val b = Del(itemId); Db.run(b.get())", KT_DELEGATE) == {KT_SQL}
    assert _kotlin_box(tmp_path / "b", "val b = Del(itemId); Db.run(b.table())", KT_DELEGATE) == set()


def _java_over(tmp_path: Path, body: str) -> set[str]:
    repo = _write(tmp_path, {
        "Controller.java": f"class Controller {{ void handler({JAVA_REQ}, {JAVA_RESP}) throws Exception {{ {body} }} }}\n",
        "Over.java": JAVA_OVER,
        "Db.java": JAVA_DB,
    })
    findings, skipped = find_java_graph_sql_candidates(
        repo, build_call_graph(repo, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_java_same_arity_constructor_overloads_are_told_apart_by_argument_type(tmp_path):
    taint = 'String id = request.getParameter("id"); '
    assert _java_over(tmp_path / "a", taint + "Over b = new Over(id); Db.run(b.get());") == {JAVA_SQL}
    assert _java_over(tmp_path / "b", taint + "Over b = new Over(id); Db.run(b.table());") == set()
    assert _java_over(tmp_path / "c", taint + "Over b = new Over(7); Db.run(b.get());") == set()
    # an argument whose type cannot be told keeps the conservative rule
    assert _java_over(tmp_path / "d", 'Over b = new Over(request.getParameter("id")); Db.run(b.table());') == {JAVA_SQL}


CPP_OVER = (
    "class Over {\n public:\n  Over(const char *v) : q(v), t(\"items\") {}\n  Over(int v) : q(\"\"), t(\"n\") {}\n"
    "  const char *get() { return q; }\n  const char *table() { return t; }\n private:\n  const char *q;\n  const char *t;\n};\n"
)


def _cpp_over(tmp_path: Path, body: str) -> set[str]:
    repo = _write(tmp_path, {
        "over.hpp": CPP_OVER,
        "main.cpp": '#include <stdlib.h>\n#include "over.hpp"\nvoid run(const char *);\n'
                    f"int main() {{ {body} return 0; }}\n",
        "helper.cpp": "#include <stdlib.h>\n" + CPP_RUN,
    })
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))
    assert skipped == []
    return {finding["rule_id"] for finding in findings}


def test_cpp_same_arity_constructor_overloads_are_told_apart_by_argument_type(tmp_path):
    assert _cpp_over(tmp_path / "a", 'const char *s = getenv("X"); Over b(s); run(b.get());') == {C_CMD}
    assert _cpp_over(tmp_path / "b", 'const char *s = getenv("X"); Over b(s); run(b.table());') == set()
    assert _cpp_over(tmp_path / "c", 'Over b(7); run(b.get());') == set()


KT_OVER = (
    "class Ov { var q: String = \"\"; var t: String = \"items\"\n"
    "  constructor(v: String) { this.q = v }\n  constructor(v: Int) { this.t = \"n\" }\n"
    "  fun get() = q\n  fun table() = t }\n"
)


def test_kotlin_same_arity_secondary_constructors_by_argument_type(tmp_path):
    assert _kotlin_box(tmp_path / "a", "val s: String = itemId; val b = Ov(s); Db.run(b.get())", KT_OVER) == {KT_SQL}
    assert _kotlin_box(tmp_path / "b", "val s: String = itemId; val b = Ov(s); Db.run(b.table())", KT_OVER) == set()
    assert _kotlin_box(tmp_path / "c", "val b = Ov(7); Db.run(b.get())", KT_OVER) == set()
