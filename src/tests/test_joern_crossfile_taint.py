"""Real-engine regression for narrowly modeled Python cross-file taint."""

import shutil

import pytest

from aletheore.static_analysis import joern_crossfile_taint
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


@pytest.mark.parametrize(
    ("language", "filename", "handler", "dbfile", "dbcode"),
    [
        (
            "Rust", "src/main.rs",
            'mod db;\nuse axum::extract::Query;\nasync fn handler(Query(params): Query<Params>) { db::run_query(params.id.clone()).await; db::run_safe(params.id).await; }\nstruct Params { id: String }\n',
            "src/db.rs", 'pub async fn run_query(value: String) { sqlx::query(&format!("SELECT * FROM items WHERE id = {}", value)); }\npub async fn run_safe(value: String) { sqlx::query("SELECT * FROM items WHERE id = ?").bind(value); }\n',
        ),
        (
            "Swift", "main.swift",
            'import Vapor\nfunc handler(req: Request) async throws { let id = try req.query.get(String.self, at: "id"); try await runQuery(id); try await runSafe(id) }\n',
            "db.swift", 'func runQuery(_ value: String) async throws { try await db.raw("SELECT * FROM items WHERE id = \\(value)").all() }\nfunc runSafe(_ value: String) async throws { try await db.raw("SELECT * FROM items WHERE id = ?").bind(value).all() }\n',
        ),
    ],
)
def test_joern_rust_and_swift_cross_file_request_sql_candidates(tmp_path, language, filename, handler, dbfile, dbcode):
    repo = tmp_path / f"{language.lower()}-cross-file"
    repo.mkdir()
    if language == "Rust":
        (repo / "Cargo.toml").write_text('[package]\nname = "fixture"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8")
    (repo / "src").mkdir(exist_ok=True)
    (repo / filename).write_text(handler, encoding="utf-8")
    (repo / dbfile).write_text(dbcode, encoding="utf-8")

    result = check_joern(repo, timeout=120)
    assert result["checked"], result["reason"]
    assert language in result["analyzed_languages"]
    assert len(result["dataflow_paths"]) == 1, result["dataflow_paths"]
    assert any(path["source"]["file"] == filename and path["sink"]["file"] == dbfile for path in result["dataflow_paths"]), result["dataflow_paths"]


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


def test_joern_java_servlet_input_reaches_cross_file_sql_but_not_bound_value(tmp_path):
    repo = tmp_path / "java-cross-file"
    repo.mkdir()
    (repo / "Controller.java").write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class Controller {\n"
        "  void handle(HttpServletRequest request) {\n"
        "    Database.run(request.getParameter(\"id\"));\n"
        "    Database.fetch(request.getParameter(\"id\"));\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "Database.java").write_text(
        "class Database {\n"
        "  static void run(String value) throws Exception {\n"
        "    java.sql.Statement stmt = getStatement();\n"
        "    stmt.execute(\"SELECT * FROM items WHERE id = \" + value);\n"
        "  }\n"
        "  static void fetch(String value) throws Exception {\n"
        "    java.sql.PreparedStatement stmt = getConnection().prepareStatement(\"SELECT * FROM items WHERE id = ?\");\n"
        "    stmt.setString(1, value);\n"
        "    stmt.execute();\n"
        "  }\n"
        "  static java.sql.Statement getStatement() { return null; }\n"
        "  static java.sql.Connection getConnection() { return null; }\n"
        "}\n",
        encoding="utf-8",
    )

    result = check_joern(repo, timeout=120)
    assert result["checked"], result["reason"]
    assert len(result["dataflow_paths"]) == 1
    flow = result["dataflow_paths"][0]
    assert flow["source"]["file"] == "Controller.java"
    assert flow["sink"]["file"] == "Database.java"
    assert "SELECT" in flow["sink"]["message"]
    assert result["findings"][0]["hint"] is True


def test_joern_combines_python_and_java_cross_file_paths(tmp_path):
    repo = tmp_path / "mixed-language-cross-file"
    repo.mkdir()
    (repo / "app.py").write_text(
        "from flask import request\n"
        "from py_db import run_query\n"
        "def handler():\n"
        "    run_query(request.args.get('id'))\n",
        encoding="utf-8",
    )
    (repo / "py_db.py").write_text(
        "def run_query(value):\n"
        "    cursor.execute('SELECT * FROM items WHERE id = ' + value)\n",
        encoding="utf-8",
    )
    (repo / "Controller.java").write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class Controller { void handle(HttpServletRequest request) { Database.run(request.getParameter(\"id\")); } }\n",
        encoding="utf-8",
    )
    (repo / "Database.java").write_text(
        "class Database { static void run(String value) throws Exception {\n"
        "  java.sql.Statement stmt = getStatement();\n"
        "  stmt.execute(\"SELECT * FROM items WHERE id = \" + value);\n"
        "} static java.sql.Statement getStatement() { return null; } }\n",
        encoding="utf-8",
    )

    result = check_joern(repo, timeout=120)
    assert result["checked"], result["reason"]
    assert set(result["analyzed_languages"]) == {"Python", "Java"}
    assert len(result["dataflow_paths"]) == 2
    assert {path["source"]["file"] for path in result["dataflow_paths"]} == {"app.py", "Controller.java"}


@pytest.mark.parametrize("extension", ["js", "ts"])
def test_joern_javascript_typescript_cross_file_sql_flow_and_bound_control(tmp_path, extension):
    repo = tmp_path / f"javascript-cross-file-{extension}"
    repo.mkdir()
    if extension == "ts":
        (repo / "app.ts").write_text(
            "import { runQuery, fetchById, runCommand } from './db';\n"
            "function handler(req: any, res: any) {\n"
            "  runQuery(req.query.name);\n"
            "  fetchById(req.query.id);\n"
            "  runCommand(req.query.command);\n"
            "}\n",
            encoding="utf-8",
        )
        (repo / "db.ts").write_text(
            "import { exec } from 'child_process';\n"
            "export function runQuery(name: string) {\n"
            "  return db.query('SELECT * FROM users WHERE name = ' + name);\n"
            "}\n"
            "export function fetchById(id: string) {\n"
            "  return db.query('SELECT * FROM users WHERE id = ?', [id]);\n"
            "}\n"
            "export function runCommand(command: string) {\n"
            "  return exec(command);\n"
            "}\n",
            encoding="utf-8",
        )
    else:
        (repo / "app.js").write_text(
            "const { runQuery, fetchById, runCommand } = require('./db');\n"
            "function handler(req, res) {\n"
            "  runQuery(req.query.name);\n"
            "  fetchById(req.query.id);\n"
            "  runCommand(req.query.command);\n"
            "}\n",
            encoding="utf-8",
        )
        (repo / "db.js").write_text(
            "const { exec } = require('child_process');\n"
            "function runQuery(name) {\n"
            "  return db.query('SELECT * FROM users WHERE name = ' + name);\n"
            "}\n"
            "function fetchById(id) {\n"
            "  return db.query('SELECT * FROM users WHERE id = ?', [id]);\n"
            "}\n"
            "function runCommand(command) {\n"
            "  return exec(command);\n"
            "}\n"
            "module.exports = { runQuery, fetchById, runCommand };\n",
            encoding="utf-8",
        )

    result = check_joern(repo, timeout=120)
    assert result["checked"], result["reason"]
    assert result["analyzed_languages"] == ["JavaScript/TypeScript"]
    assert len(result["dataflow_paths"]) == 2
    sql_flow = next(
        path for path in result["dataflow_paths"]
        if path["rule_id"] == "javascript-cross-file-sql-injection"
    )
    command_flow = next(
        path for path in result["dataflow_paths"]
        if path["rule_id"] == "javascript-cross-file-command-injection"
    )
    assert sql_flow["source"]["file"] == f"app.{extension}"
    assert sql_flow["sink"]["file"] == f"db.{extension}"
    assert "SELECT" in sql_flow["sink"]["message"]
    assert command_flow["source"]["file"] == f"app.{extension}"
    assert command_flow["sink"]["file"] == f"db.{extension}"
    assert command_flow["cwe"] == "CWE-78"
    assert {finding["cwe"][0] for finding in result["findings"]} == {"CWE-78", "CWE-89"}
    assert all(finding["confidence"] == "LOW" for finding in result["findings"])


def test_joern_koa_context_request_reaches_cross_file_sql(tmp_path):
    repo = tmp_path / "koa-cross-file"
    repo.mkdir()
    (repo / "app.js").write_text(
        "const Router = require('@koa/router');\n"
        "const { runQuery } = require('./db');\n"
        "const router = new Router();\n"
        "router.get('/items/:id', async ctx => runQuery(ctx.params.id));\n",
        encoding="utf-8",
    )
    (repo / "db.js").write_text(
        "function runQuery(id) {\n"
        "  return db.query('SELECT * FROM items WHERE id = ' + id);\n"
        "}\n"
        "module.exports = { runQuery };\n",
        encoding="utf-8",
    )

    result = check_joern(repo, timeout=120)

    assert result["checked"], result["reason"]
    assert len(result["dataflow_paths"]) == 1
    assert result["dataflow_paths"][0]["source"]["file"] == "app.js"
    assert result["dataflow_paths"][0]["sink"]["file"] == "db.js"


def test_joern_ruby_rails_params_reach_sql_but_not_bound_find_by_sql(tmp_path):
    repo = tmp_path / "ruby-cross-file"
    repo.mkdir()
    (repo / "controller.rb").write_text(
        "require_relative 'search'\n"
        "class UsersController\n"
        "  def show\n"
        "    UserSearch.run(params[:name])\n"
        "    UserSearch.fetch(params[:id])\n"
        "  end\n"
        "end\n",
        encoding="utf-8",
    )
    (repo / "search.rb").write_text(
        "class UserSearch\n"
        "  def self.run(name)\n"
        "    User.find_by_sql(\"SELECT * FROM users WHERE name = '#{name}'\")\n"
        "  end\n"
        "  def self.fetch(id)\n"
        "    User.find_by_sql([\"SELECT * FROM users WHERE id = ?\", id])\n"
        "  end\n"
        "end\n",
        encoding="utf-8",
    )

    result = check_joern(repo, timeout=120)

    assert result["checked"], result["reason"]
    assert result["analyzed_languages"] == ["Ruby"]
    assert len(result["dataflow_paths"]) == 1
    path = result["dataflow_paths"][0]
    assert path["source"]["file"] == "controller.rb"
    assert path["sink"]["file"] == "search.rb"
    assert "SELECT" in path["sink"]["message"]


def test_joern_kotlin_ktor_request_reaches_cross_file_sql_but_not_bound_query(tmp_path):
    repo = tmp_path / "kotlin-cross-file"
    repo.mkdir()
    (repo / "Controller.kt").write_text(
        "class Controller {\n"
        "  fun handle(call: io.ktor.server.application.ApplicationCall) {\n"
        "    Database.run(call.request.queryParameters[\"name\"]!!)\n"
        "    Database.fetch(call.request.queryParameters[\"id\"]!!)\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "Database.kt").write_text(
        "object Database {\n"
        "  fun run(name: String) {\n"
        "    jdbcTemplate.execute(\"SELECT * FROM users WHERE name = \" + name)\n"
        "  }\n"
        "  fun fetch(id: String) {\n"
        "    jdbcTemplate.queryForObject(\"SELECT * FROM users WHERE id = ?\", String::class.java, id)\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    result = check_joern(repo, timeout=120)

    assert result["checked"], result["reason"]
    assert result["analyzed_languages"] == ["Kotlin"]
    assert len(result["dataflow_paths"]) == 1
    path = result["dataflow_paths"][0]
    assert path["source"]["file"] == "Controller.kt"
    assert path["sink"]["file"] == "Database.kt"
    assert "SELECT" in path["sink"]["message"]


def test_joern_php_superglobal_reaches_cross_file_sql_but_not_prepared_query(tmp_path):
    repo = tmp_path / "php-cross-file"
    repo.mkdir()
    (repo / "controller.php").write_text(
        "<?php\n"
        "require_once 'search.php';\n"
        "function show() {\n"
        "  UserSearch::run($_GET['name']);\n"
        "  UserSearch::fetch($_GET['id']);\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "search.php").write_text(
        "<?php\n"
        "class UserSearch {\n"
        "  public static function run($name) {\n"
        "    $pdo->query('SELECT * FROM users WHERE name = ' . $name);\n"
        "  }\n"
        "  public static function fetch($id) {\n"
        "    $statement = $pdo->prepare('SELECT * FROM users WHERE id = ?');\n"
        "    $statement->execute([$id]);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    result = check_joern(repo, timeout=120)

    assert result["checked"], result["reason"]
    assert result["analyzed_languages"] == ["PHP"]
    assert len(result["dataflow_paths"]) == 1
    path = result["dataflow_paths"][0]
    assert path["source"]["file"] == "controller.php"
    assert path["sink"]["file"] == "search.php"
    assert "SELECT" in path["sink"]["message"]


def test_joern_c_and_cpp_http_inputs_reach_raw_sql_but_not_bound_calls(tmp_path):
    repo = tmp_path / "c-cpp-cross-file"
    repo.mkdir()
    (repo / "controller.c").write_text(
        "const char *MHD_lookup_connection_value(void *conn, int kind, const char *key);\n"
        "void db_run_c(const char *value);\n"
        "void db_safe_c(const char *value);\n"
        "void handle_c(void *conn) {\n"
        "  db_run_c(MHD_lookup_connection_value(conn, 0, \"id\"));\n"
        "  db_safe_c(MHD_lookup_connection_value(conn, 0, \"id\"));\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "database.c").write_text(
        "int sqlite3_exec(void *db, const char *sql, void *cb, void *arg, char **err);\n"
        "int sqlite3_prepare_v2(void *db, const char *sql, int len, void **stmt, const char **tail);\n"
        "void sqlite3_bind_text(void *stmt, int index, const char *value, int len, void *destructor);\n"
        "void db_run_c(const char *value) { sqlite3_exec(db, value, 0, 0, 0); }\n"
        "void db_safe_c(const char *value) { void *stmt; sqlite3_prepare_v2(db, \"SELECT * FROM items WHERE id = ?\", -1, &stmt, 0); sqlite3_bind_text(stmt, 1, value, -1, 0); }\n",
        encoding="utf-8",
    )
    (repo / "controller.cpp").write_text(
        "void db_run_cpp(const char *value);\n"
        "void handle_cpp(const crow::request& req) { db_run_cpp(req.url_params.get(\"id\")); }\n",
        encoding="utf-8",
    )
    (repo / "database.cpp").write_text(
        "int sqlite3_exec(void *db, const char *sql, void *cb, void *arg, char **err);\n"
        "void db_run_cpp(const char *value) { sqlite3_exec(db, value, nullptr, nullptr, nullptr); }\n",
        encoding="utf-8",
    )

    result = check_joern(repo, timeout=120)

    assert result["checked"], result["reason"]
    assert set(result["analyzed_languages"]) == {"C", "C++"}
    assert len(result["dataflow_paths"]) == 2
    assert {path["source"]["file"] for path in result["dataflow_paths"]} == {"controller.c", "controller.cpp"}
    assert {path["sink"]["file"] for path in result["dataflow_paths"]} == {"database.c", "database.cpp"}


def test_joern_csharp_request_query_reaches_ef_sql_but_not_parameterized_sql(tmp_path):
    repo = tmp_path / "csharp-cross-file"
    repo.mkdir()
    (repo / "Controller.cs").write_text(
        "class Controller {\n"
        "  void Handle() {\n"
        "    Database.Run(Request.Query[\"name\"]);\n"
        "    Database.Fetch(Request.Query[\"id\"]);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "Database.cs").write_text(
        "class Database {\n"
        "  static void Run(string value) {\n"
        "    context.Database.ExecuteSqlRaw(\"SELECT * FROM users WHERE name = \" + value);\n"
        "  }\n"
        "  static void Fetch(string value) {\n"
        "    context.Database.ExecuteSqlRaw(\"SELECT * FROM users WHERE id = {0}\", value);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    result = check_joern(repo, timeout=120)

    assert result["checked"], result["reason"]
    assert result["analyzed_languages"] == ["C#"]
    assert len(result["dataflow_paths"]) == 1
    path = result["dataflow_paths"][0]
    assert path["source"]["file"] == "Controller.cs"
    assert path["sink"]["file"] == "Database.cs"
    assert "SELECT" in path["sink"]["message"]


def test_joern_dispatches_each_supported_adapter_in_mixed_go_and_javascript_repo(tmp_path, monkeypatch):
    import aletheore.static_analysis.joern_scanner as joern_scanner

    (tmp_path / "main.go").write_text("package main\nfunc main() {}\n", encoding="utf-8")
    (tmp_path / "app.js").write_text("function handler(req) {}\n", encoding="utf-8")
    monkeypatch.setattr(joern_scanner, "_check_joern_go", lambda *_args: {"checked": True, "findings": [], "dataflow_paths": []})
    monkeypatch.setattr(joern_scanner, "_check_joern_javascript", lambda *_args: {"checked": True, "findings": [], "dataflow_paths": []})

    result = check_joern(tmp_path)

    assert result["checked"] is True
    assert set(result["analyzed_languages"]) == {"Go", "JavaScript/TypeScript"}
    assert result["skipped_languages"] == []


def test_java_cpg_limit_is_reported_instead_of_returning_a_clean_empty_result(tmp_path, monkeypatch):
    export = tmp_path / "cpg-export"
    export.mkdir()
    (export / "nodes_METHOD_header.csv").write_text(":ID,:LABEL\n", encoding="utf-8")
    (export / "nodes_METHOD_data.csv").write_text("1,METHOD\n2,METHOD\n", encoding="utf-8")
    monkeypatch.setattr(joern_crossfile_taint, "_MAX_CPG_NODES", 1)

    with pytest.raises(joern_crossfile_taint.CPGExportLimitExceeded, match="node count exceeded"):
        joern_crossfile_taint.extract_java_request_sql_flows(export, tmp_path)

