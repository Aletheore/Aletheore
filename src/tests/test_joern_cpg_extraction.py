import csv
from pathlib import Path

import pytest

from aletheore.static_analysis.joern_crossfile_taint import (
    extract_csharp_request_sql_flows,
    extract_c_cpp_request_sql_flows,
    extract_javascript_request_sql_flows,
    extract_java_request_sql_flows,
    extract_kotlin_request_sql_flows,
    extract_python_request_flows,
    extract_php_request_sql_flows,
    extract_rust_request_sql_flows,
    extract_ruby_request_sql_flows,
    extract_swift_request_sql_flows,
)


def _write_csv_pair(directory, stem, header, rows):
    with (directory / f"{stem}_header.csv").open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerow(header)
    with (directory / f"{stem}_data.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerows(rows)


def test_javascript_cpg_extracts_cross_file_shell_flow_and_ignores_other_exec_methods(tmp_path):
    export = tmp_path / "export"
    repo = tmp_path / "repo"
    export.mkdir()
    repo.mkdir()
    nodes = [
        ("1", "METHOD", "handler", "handler", "app.js", "1"),
        ("2", "CALL", "query", "req.query.command", "app.js", "2"),
        ("3", "CALL", "runCommand", "runCommand(req.query.command)", "app.js", "2"),
        ("4", "METHOD", "runCommand", "runCommand", "shell.js", "1"),
        ("5", "METHOD_PARAMETER_IN", "command", "command", "shell.js", "1"),
        ("6", "CALL", "exec", "exec(command)", "shell.js", "2"),
        ("7", "CALL", "exec", "db.exec(command)", "shell.js", "3"),
        ("8", "IDENTIFIER", "command", "command", "shell.js", "2"),
        ("9", "IDENTIFIER", "command", "command", "shell.js", "3"),
        ("10", "IDENTIFIER", "value", "req.query.command", "app.js", "2"),
        ("11", "CALL", "get", "axios.get(command)", "client.js", "2"),
        ("12", "IDENTIFIER", "command", "command", "client.js", "2"),
        ("13", "CALL", "get", "unrelated.get(command)", "client.js", "3"),
        ("14", "IDENTIFIER", "command", "command", "client.js", "3"),
        ("15", "CALL", "readFile", "fs.readFile(command)", "client.js", "4"),
        ("16", "IDENTIFIER", "command", "command", "client.js", "4"),
        ("17", "CALL", "readFile", "unrelated.readFile(command)", "client.js", "5"),
        ("18", "IDENTIFIER", "command", "command", "client.js", "5"),
    ]
    _write_csv_pair(
        export,
        "nodes_all",
        [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX"],
        [
            (node_id, label, name, code, filename, line,
             "runCommand" if node_id == "4" else "",
             "1" if node_id == "5" else "",
             "child_process.exec" if node_id == "6" else "db.exec" if node_id == "7" else "axios.get" if node_id == "11" else "unrelated.get" if node_id == "13" else "fs.readFile" if node_id == "15" else "unrelated.readFile" if node_id == "17" else "",
             "1" if node_id in {"8", "9", "10", "12", "14", "16", "18"} else "")
            for node_id, label, name, code, filename, line in nodes if node_id not in {"1", "4"}
        ],
    )
    _write_csv_pair(
        export,
        "nodes_METHOD",
        [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME"],
        [
            ("1", "METHOD", "handler", "handler", "app.js", "1", "handler"),
            ("4", "METHOD", "runCommand", "runCommand", "shell.js", "1", "runCommand"),
        ],
    )
    _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [
        ("1", "2"), ("1", "3"), ("4", "5"), ("4", "6"), ("4", "7"), ("4", "11"), ("4", "13"), ("4", "15"), ("4", "17"), ("6", "8"), ("7", "9"),
    ])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [
        ("3", "10"), ("6", "8"), ("7", "9"), ("11", "12"), ("13", "14"), ("15", "16"), ("17", "18"),
    ])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [
        ("2", "10"), ("5", "8"), ("5", "9"), ("5", "12"), ("5", "14"), ("5", "16"), ("5", "18"),
    ])

    paths = extract_javascript_request_sql_flows(export, repo)

    assert {path["rule_id"] for path in paths} == {
        "javascript-cross-file-command-injection", "javascript-cross-file-ssrf", "javascript-cross-file-path-traversal",
    }
    command_path, = [path for path in paths if path["rule_id"] == "javascript-cross-file-command-injection"]
    ssrf_path, = [path for path in paths if path["rule_id"] == "javascript-cross-file-ssrf"]
    assert command_path["cwe"] == "CWE-78"
    assert command_path["source"]["file"] == "app.js"
    assert command_path["sink"]["file"] == "shell.js"
    assert ssrf_path["cwe"] == "CWE-918"
    assert ssrf_path["source"]["file"] == "app.js"
    assert ssrf_path["sink"]["file"] == "client.js"
    path_path, = [path for path in paths if path["rule_id"] == "javascript-cross-file-path-traversal"]
    assert path_path["cwe"] == "CWE-22"
    assert path_path["source"]["file"] == "app.js"
    assert path_path["sink"]["file"] == "client.js"


def test_csharp_cpg_extracts_request_to_process_start_arguments_across_files(tmp_path):
    export = tmp_path / "export"
    repo = tmp_path / "repo"
    export.mkdir()
    repo.mkdir()
    nodes = [
        ("1", "METHOD", "Handle", "Handle", "Controller.cs", "1", "Controller.Handle", ""),
        ("2", "CALL", "Query", "Request.Query[\"command\"]", "Controller.cs", "2", "HttpRequest.Query", ""),
        ("3", "CALL", "Run", "Commands.Run(Request.Query[\"command\"])", "Controller.cs", "2", "Commands.Run", ""),
        ("4", "IDENTIFIER", "command", "Request.Query[\"command\"]", "Controller.cs", "2", "", "1"),
        ("5", "METHOD", "Run", "Run", "Commands.cs", "1", "Commands.Run", ""),
        ("6", "METHOD_PARAMETER_IN", "command", "command", "Commands.cs", "1", "", "1"),
        ("7", "CALL", "Start", "Process.Start(\"cmd.exe\", command)", "Commands.cs", "2", "System.Diagnostics.Process.Start:System.Diagnostics.Process(System.String,System.String)", ""),
        ("8", "IDENTIFIER", "command", "command", "Commands.cs", "2", "", "2"),
        ("9", "CALL", "Start", "custom.Start(command)", "Commands.cs", "3", "Example.Process.Start:System.Diagnostics.Process(System.String)", ""),
        ("10", "IDENTIFIER", "command", "command", "Commands.cs", "3", "", "1"),
    ]
    header = [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX"]
    rows = [
        (node_id, label, name, code, filename, line, full, index,
         full if label == "CALL" else "", arg_index)
        for node_id, label, name, code, filename, line, full, index in nodes
        for arg_index in (["1"] if node_id in {"4", "10"} else ["2"] if node_id == "8" else [""])
    ]
    _write_csv_pair(export, "nodes_all", header, rows)
    _write_csv_pair(export, "nodes_METHOD", [":ID", "FILENAME", "FULL_NAME"], [
        ("1", "Controller.cs", "Controller.Handle"), ("5", "Commands.cs", "Commands.Run"),
    ])
    _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [
        ("1", "2"), ("1", "3"), ("5", "6"), ("5", "7"), ("5", "9"),
    ])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [
        ("3", "4"), ("7", "8"), ("9", "10"),
    ])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [
        ("2", "4"), ("6", "8"), ("6", "10"),
    ])

    paths = extract_csharp_request_sql_flows(export, repo)

    command_paths = [path for path in paths if path["cwe"] == "CWE-78"]
    assert len(command_paths) == 1
    assert command_paths[0]["rule_id"] == "csharp-cross-file-command-injection"
    assert command_paths[0]["source"]["file"] == "Controller.cs"
    assert command_paths[0]["sink"]["file"] == "Commands.cs"


def test_csharp_cpg_extracts_cross_file_httpclient_url_but_ignores_unrelated_getasync(tmp_path):
    export, repo = tmp_path / "export", tmp_path / "repo"
    export.mkdir()
    repo.mkdir()
    nodes = [
        ("1", "METHOD", "Handle", "Handle", "Controller.cs", "1", "Controller.Handle", ""),
        ("2", "CALL", "Query", "Request.Query[\"url\"]", "Controller.cs", "1", "HttpRequest.Query", ""),
        ("3", "CALL", "Run", "Commands.Run(Request.Query[\"url\"])", "Controller.cs", "1", "Commands.Run", ""),
        ("4", "IDENTIFIER", "url", "Request.Query[\"url\"]", "Controller.cs", "1", "", "1"),
        ("5", "METHOD", "Run", "Run", "Commands.cs", "1", "Commands.Run", ""),
        ("6", "METHOD_PARAMETER_IN", "url", "url", "Commands.cs", "1", "", "1"),
        ("7", "CALL", "GetAsync", "client.GetAsync(url)", "Commands.cs", "2", "System.Net.Http.HttpClient.GetAsync:System.Threading.Tasks.Task(System.String)", ""),
        ("8", "IDENTIFIER", "url", "url", "Commands.cs", "2", "", "1"),
        ("9", "CALL", "GetAsync", "custom.GetAsync(url)", "Commands.cs", "3", "Example.Client.GetAsync:System.Threading.Tasks.Task(System.String)", ""),
        ("10", "IDENTIFIER", "url", "url", "Commands.cs", "3", "", "1"),
    ]
    header = [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX"]
    rows = [(node_id, label, name, code, filename, line, full, index, full if label == "CALL" else "", "1" if label in {"IDENTIFIER", "METHOD_PARAMETER_IN"} else "") for node_id, label, name, code, filename, line, full, index in nodes]
    _write_csv_pair(export, "nodes_all", header, rows)
    _write_csv_pair(export, "nodes_METHOD", [":ID", "FILENAME", "FULL_NAME"], [("1", "Controller.cs", "Controller.Handle"), ("5", "Commands.cs", "Commands.Run")])
    _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [("1", "2"), ("1", "3"), ("5", "6"), ("5", "7"), ("5", "9")])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [("3", "4"), ("7", "8"), ("9", "10")])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [("2", "4"), ("6", "8"), ("6", "10")])

    paths = extract_csharp_request_sql_flows(export, repo)
    assert len(paths) == 1
    assert paths[0]["rule_id"] == "csharp-cross-file-ssrf"
    assert paths[0]["cwe"] == "CWE-918"


def test_rust_cpg_extracts_request_controlled_executable_across_files(tmp_path):
    export = tmp_path / "export"
    repo = tmp_path / "repo"
    export.mkdir()
    repo.mkdir()
    nodes = [
        ("1", "METHOD", "handler", "handler", "src/main.rs", "1", "handler", ""),
        ("2", "CALL", "Query", "Query(params)", "src/main.rs", "2", "axum::extract::Query", ""),
        ("3", "CALL", "launch", "launch(params.program)", "src/main.rs", "3", "launch", ""),
        ("4", "IDENTIFIER", "program", "params.program", "src/main.rs", "3", "", "1"),
        ("5", "METHOD", "launch", "launch", "src/worker.rs", "1", "launch", ""),
        ("6", "METHOD_PARAMETER_IN", "program", "program", "src/worker.rs", "1", "", "1"),
        ("7", "CALL", "new", "Command::new(program)", "src/worker.rs", "2", "std::process::Command.new:std::process::Command(String)", ""),
        ("8", "IDENTIFIER", "program", "program", "src/worker.rs", "2", "", "1"),
        ("9", "CALL", "new", "CustomCommand::new(program)", "src/worker.rs", "3", "example::CustomCommand::new:CustomCommand(String)", ""),
        ("10", "IDENTIFIER", "program", "program", "src/worker.rs", "3", "", "1"),
        ("11", "CALL", "get", "reqwest::get(program)", "src/worker.rs", "4", "reqwest::get", ""),
        ("12", "IDENTIFIER", "program", "program", "src/worker.rs", "4", "", "1"),
        ("13", "CALL", "get", "unrelated.get(program)", "src/worker.rs", "5", "example::Unrelated.get", ""),
        ("14", "IDENTIFIER", "program", "program", "src/worker.rs", "5", "", "1"),
    ]
    header = [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX"]
    rows = [
        (node_id, label, name, code, filename, line, full, index,
         full if label == "CALL" else "", arg_index)
        for node_id, label, name, code, filename, line, full, index in nodes
        for arg_index in (["1"] if node_id in {"4", "8", "10", "12", "14"} else [""])
    ]
    _write_csv_pair(export, "nodes_all", header, rows)
    _write_csv_pair(export, "nodes_METHOD", [":ID", "FILENAME", "FULL_NAME"], [
        ("1", "src/main.rs", "handler"), ("5", "src/worker.rs", "launch"),
    ])
    _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [
        ("1", "2"), ("1", "3"), ("5", "6"), ("5", "7"), ("5", "9"), ("5", "11"), ("5", "13"),
    ])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [
        ("3", "4"), ("7", "8"), ("9", "10"), ("11", "12"), ("13", "14"),
    ])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [
        ("2", "4"), ("6", "8"), ("6", "10"), ("6", "12"), ("6", "14"),
    ])

    paths = extract_rust_request_sql_flows(export, repo)

    assert {path["rule_id"] for path in paths} == {
        "rust-cross-file-command-injection", "rust-cross-file-ssrf",
    }
    command_path, = [path for path in paths if path["rule_id"] == "rust-cross-file-command-injection"]
    ssrf_path, = [path for path in paths if path["rule_id"] == "rust-cross-file-ssrf"]
    assert command_path["cwe"] == "CWE-78"
    assert ssrf_path["cwe"] == "CWE-918"
    for path in paths:
        assert path["source"]["file"] == "src/main.rs"
        assert path["sink"]["file"] == "src/worker.rs"


def test_kotlin_cpg_extracts_ktor_request_to_runtime_exec_across_files(tmp_path):
    export = tmp_path / "export"
    repo = tmp_path / "repo"
    export.mkdir()
    repo.mkdir()
    nodes = [
        ("1", "METHOD", "handler", "handler", "Routes.kt", "1", "handler", ""),
        ("2", "CALL", "get", "call.request.queryParameters[\"cmd\"]", "Routes.kt", "2", "io.ktor.request.queryParameters", ""),
        ("3", "CALL", "launch", "Commands.launch(call.request.queryParameters[\"cmd\"])", "Routes.kt", "3", "Commands.launch", ""),
        ("4", "IDENTIFIER", "command", "call.request.queryParameters[\"cmd\"]", "Routes.kt", "3", "", "1"),
        ("5", "METHOD", "launch", "launch", "Commands.kt", "1", "Commands.launch", ""),
        ("6", "METHOD_PARAMETER_IN", "command", "command", "Commands.kt", "1", "", "1"),
        ("7", "CALL", "exec", "Runtime.getRuntime().exec(command)", "Commands.kt", "2", "java.lang.Runtime.exec:java.lang.Process(String)", ""),
        ("8", "IDENTIFIER", "command", "command", "Commands.kt", "2", "", "1"),
        ("9", "CALL", "exec", "unrelated.exec(command)", "Commands.kt", "3", "example.Unrelated.exec(String)", ""),
        ("10", "IDENTIFIER", "command", "command", "Commands.kt", "3", "", "1"),
        ("11", "CALL", "<init>", "ProcessBuilder(command)", "Commands.kt", "4", "java.lang.ProcessBuilder.<init>:ProcessBuilder(String)", ""),
        ("12", "IDENTIFIER", "command", "command", "Commands.kt", "4", "", "1"),
        ("13", "CALL", "get", "client.get(command)", "Commands.kt", "5", "io.ktor.client.request.get", ""),
        ("14", "IDENTIFIER", "command", "command", "Commands.kt", "5", "", "1"),
        ("15", "CALL", "get", "unrelated.get(command)", "Commands.kt", "6", "example.Unrelated.get", ""),
        ("16", "IDENTIFIER", "command", "command", "Commands.kt", "6", "", "1"),
    ]
    header = [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX"]
    rows = [
        (node_id, label, name, code, filename, line, full, index,
         full if label == "CALL" else "", arg_index)
        for node_id, label, name, code, filename, line, full, index in nodes
        for arg_index in (["1"] if node_id in {"4", "8", "10", "12", "14", "16"} else [""])
    ]
    _write_csv_pair(export, "nodes_all", header, rows)
    _write_csv_pair(export, "nodes_METHOD", [":ID", "FILENAME", "FULL_NAME"], [
        ("1", "Routes.kt", "handler"), ("5", "Commands.kt", "Commands.launch"),
    ])
    _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [
        ("1", "2"), ("1", "3"), ("5", "6"), ("5", "7"), ("5", "9"), ("5", "11"), ("5", "13"), ("5", "15"),
    ])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [
        ("3", "4"), ("7", "8"), ("9", "10"), ("11", "12"), ("13", "14"), ("15", "16"),
    ])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [
        ("2", "4"), ("6", "8"), ("6", "10"), ("6", "12"), ("6", "14"), ("6", "16"),
    ])

    paths = extract_kotlin_request_sql_flows(export, repo)

    assert len(paths) == 3
    assert {path["rule_id"] for path in paths} == {"kotlin-cross-file-command-injection", "kotlin-cross-file-ssrf"}
    assert {path["cwe"] for path in paths} == {"CWE-78", "CWE-918"}
    assert {path["source"]["file"] for path in paths} == {"Routes.kt"}
    assert {path["sink"]["file"] for path in paths} == {"Commands.kt"}
    assert {path["sink"]["line"] for path in paths} == {2, 4, 5}


def test_php_cpg_extracts_superglobal_to_shell_function_across_files(tmp_path):
    export = tmp_path / "export"
    repo = tmp_path / "repo"
    export.mkdir()
    repo.mkdir()
    nodes = [
        ("1", "METHOD", "handler", "handler", "Controller.php", "1", "handler", ""),
        ("2", "CALL", "indexAccess", "$_GET[\"command\"]", "Controller.php", "2", "<operator>.indexAccess", ""),
        ("3", "CALL", "launch", "Commands::launch($_GET[\"command\"])", "Controller.php", "3", "Commands::launch", ""),
        ("4", "IDENTIFIER", "command", "$_GET[\"command\"]", "Controller.php", "3", "", "1"),
        ("5", "METHOD", "launch", "launch", "Commands.php", "1", "Commands::launch", ""),
        ("6", "METHOD_PARAMETER_IN", "command", "$command", "Commands.php", "1", "", "1"),
        ("7", "CALL", "system", "system($command)", "Commands.php", "2", "php::system:void(string)", ""),
        ("8", "IDENTIFIER", "command", "$command", "Commands.php", "2", "", "1"),
        ("9", "CALL", "system", "$service->system($command)", "Commands.php", "3", "Example\\Service.system:void(string)", ""),
        ("10", "IDENTIFIER", "command", "$command", "Commands.php", "3", "", "1"),
        ("11", "CALL", "curl_init", "curl_init($command)", "Commands.php", "4", "php::curl_init:void(string)", ""),
        ("12", "IDENTIFIER", "command", "$command", "Commands.php", "4", "", "1"),
        ("13", "CALL", "curl_init", "$service->curl_init($command)", "Commands.php", "5", "Example\\Service.curl_init", ""),
        ("14", "IDENTIFIER", "command", "$command", "Commands.php", "5", "", "1"),
    ]
    header = [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX"]
    rows = [
        (node_id, label, name, code, filename, line, full, index,
         full if label == "CALL" else "", arg_index)
        for node_id, label, name, code, filename, line, full, index in nodes
        for arg_index in (["1"] if node_id in {"4", "8", "10", "12", "14"} else [""])
    ]
    _write_csv_pair(export, "nodes_all", header, rows)
    _write_csv_pair(export, "nodes_METHOD", [":ID", "FILENAME", "FULL_NAME"], [
        ("1", "Controller.php", "Controller::handler"), ("5", "Commands.php", "Commands::launch"),
    ])
    _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [
        ("1", "2"), ("1", "3"), ("5", "6"), ("5", "7"), ("5", "9"), ("5", "11"), ("5", "13"),
    ])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [
        ("3", "4"), ("7", "8"), ("9", "10"), ("11", "12"), ("13", "14"),
    ])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [
        ("2", "4"), ("6", "8"), ("6", "10"), ("6", "12"), ("6", "14"),
    ])

    paths = extract_php_request_sql_flows(export, repo)

    assert {path["rule_id"] for path in paths} == {
        "php-cross-file-command-injection", "php-cross-file-ssrf",
    }
    command_path, = [path for path in paths if path["rule_id"] == "php-cross-file-command-injection"]
    ssrf_path, = [path for path in paths if path["rule_id"] == "php-cross-file-ssrf"]
    assert command_path["cwe"] == "CWE-78"
    assert ssrf_path["cwe"] == "CWE-918"
    for path in paths:
        assert path["source"]["file"] == "Controller.php"
        assert path["sink"]["file"] == "Commands.php"


def test_cpp_cpg_extracts_request_to_std_system_across_files(tmp_path):
    export = tmp_path / "export"
    repo = tmp_path / "repo"
    export.mkdir()
    repo.mkdir()
    nodes = [
        ("1", "METHOD", "handler", "handler", "controller.cpp", "1", "handler", ""),
        ("2", "CALL", "get", "req.url_params.get(\"cmd\")", "controller.cpp", "2", "crow::request.url_params.get", ""),
        ("3", "CALL", "run", "run(req.url_params.get(\"cmd\"))", "controller.cpp", "3", "run", ""),
        ("4", "IDENTIFIER", "command", "req.url_params.get(\"cmd\")", "controller.cpp", "3", "", "1"),
        ("5", "METHOD", "run", "run", "commands.cpp", "1", "run", ""),
        ("6", "METHOD_PARAMETER_IN", "command", "command", "commands.cpp", "1", "", "1"),
        ("7", "CALL", "system", "std::system(command)", "commands.cpp", "2", "std::system:int(const char*)", ""),
        ("8", "IDENTIFIER", "command", "command", "commands.cpp", "2", "", "1"),
        ("9", "CALL", "system", "sandbox.system(command)", "commands.cpp", "3", "example::Sandbox.system:int(const char*)", ""),
        ("10", "IDENTIFIER", "command", "command", "commands.cpp", "3", "", "1"),
        ("11", "CALL", "popen", "popen(\"fixed-tool\", command)", "commands.cpp", "4", "popen:FILE*(const char*,const char*)", ""),
        ("12", "IDENTIFIER", "mode", "command", "commands.cpp", "4", "", "2"),
        ("13", "LITERAL", "fixed-tool", "\"fixed-tool\"", "commands.cpp", "4", "", "1"),
    ]
    header = [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX"]
    rows = [
        (node_id, label, name, code, filename, line, full, index,
         full if label == "CALL" else "", arg_index)
        for node_id, label, name, code, filename, line, full, index in nodes
        for arg_index in (
            ["1"] if node_id in {"4", "8", "10", "13"}
            else ["2"] if node_id == "12"
            else [""]
        )
    ]
    _write_csv_pair(export, "nodes_all", header, rows)
    _write_csv_pair(export, "nodes_METHOD", [":ID", "FILENAME", "FULL_NAME"], [
        ("1", "controller.cpp", "handler"), ("5", "commands.cpp", "run"),
    ])
    _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [
        ("1", "2"), ("1", "3"), ("5", "6"), ("5", "7"), ("5", "9"), ("5", "11"),
    ])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [
        ("3", "4"), ("7", "8"), ("9", "10"), ("11", "12"), ("11", "13"),
    ])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [
        ("2", "4"), ("6", "8"), ("6", "10"), ("6", "12"),
    ])

    paths = extract_c_cpp_request_sql_flows(export, repo)

    assert len(paths) == 1
    assert paths[0]["rule_id"] == "c-cpp-cross-file-command-injection"
    assert paths[0]["cwe"] == "CWE-78"
    assert paths[0]["source"]["file"] == "controller.cpp"
    assert paths[0]["sink"]["file"] == "commands.cpp"


def test_cpp_cpg_extracts_curl_url_option_but_ignores_other_options(tmp_path):
    export, repo = tmp_path / "export", tmp_path / "repo"
    export.mkdir()
    repo.mkdir()
    nodes = [
        ("1", "METHOD", "handler", "handler", "controller.cpp", "1", "Handler", ""),
        ("2", "CALL", "mg_http_get_var", "mg_http_get_var(conn, \"url\", url, sizeof(url))", "controller.cpp", "2", "mg_http_get_var", ""),
        ("3", "CALL", "run", "Commands::run(url)", "controller.cpp", "3", "Commands::run", ""),
        ("4", "IDENTIFIER", "url", "mg_http_get_var(conn, \"url\", url, sizeof(url))", "controller.cpp", "3", "", "1"),
        ("5", "METHOD", "run", "run", "commands.cpp", "1", "Commands::run", ""),
        ("6", "METHOD_PARAMETER_IN", "url", "url", "commands.cpp", "1", "", "1"),
        ("7", "CALL", "curl_easy_setopt", "curl_easy_setopt(curl, CURLOPT_URL, url)", "commands.cpp", "2", "curl_easy_setopt", ""),
        ("8", "IDENTIFIER", "url", "url", "commands.cpp", "2", "", "3"),
        ("9", "CALL", "curl_easy_setopt", "curl_easy_setopt(curl, CURLOPT_TIMEOUT_MS, url)", "commands.cpp", "3", "curl_easy_setopt", ""),
        ("10", "IDENTIFIER", "url", "url", "commands.cpp", "3", "", "3"),
    ]
    header = [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX"]
    rows = [(i, label, name, code, file, line, full, index, full if label == "CALL" else "", arg_index) for i, label, name, code, file, line, full, index in nodes for arg_index in ([index] if label in {"IDENTIFIER", "METHOD_PARAMETER_IN"} else [""])]
    _write_csv_pair(export, "nodes_all", header, rows)
    _write_csv_pair(export, "nodes_METHOD", [":ID", "FILENAME", "FULL_NAME"], [("1", "controller.cpp", "Handler"), ("5", "commands.cpp", "Commands::run")])
    _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [("1", "2"), ("1", "3"), ("5", "6"), ("5", "7"), ("5", "9")])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [("3", "4"), ("7", "8"), ("9", "10")])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [("2", "4"), ("6", "8"), ("6", "10")])

    paths = extract_c_cpp_request_sql_flows(export, repo)
    assert len(paths) == 1
    assert paths[0]["rule_id"] == "c-cpp-cross-file-ssrf"
    assert paths[0]["cwe"] == "CWE-918"
    assert paths[0]["sink"]["line"] == 2


def test_c_cpg_extracts_socket_read_to_system_across_files(tmp_path):
    for index, (source_name, source_call, buffer_index) in enumerate((
        ("recv", "recv(client, command, sizeof(command), 0)", "2"),
        ("read", "read(client, command, sizeof(command))", "2"),
        ("fgets", "fgets(command, sizeof(command), input)", "1"),
        ("fread", "fread(command, 1, sizeof(command), input)", "1"),
    )):
        export = tmp_path / f"export-{index}"
        repo = tmp_path / f"repo-{index}"
        export.mkdir()
        repo.mkdir()
        header = [
            ":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX",
        ]
        _write_csv_pair(export, "nodes_all", header, [
            ("1", "METHOD", "handler", "handler", "server.c", "1", "handler", "", "", ""),
            ("2", "CALL", source_name, source_call, "server.c", "2", source_name, "", source_name, ""),
            ("3", "IDENTIFIER", "command", "command", "server.c", "2", "", "", "", buffer_index),
            ("4", "CALL", "launch", "launch(command)", "server.c", "3", "launch", "", "launch", ""),
            ("5", "IDENTIFIER", "command", "command", "server.c", "3", "", "", "", "1"),
            ("6", "METHOD", "launch", "launch", "commands.c", "1", "launch", "", "", ""),
            ("7", "METHOD_PARAMETER_IN", "command", "command", "commands.c", "1", "", "1", "", ""),
            ("8", "CALL", "system", "system(command)", "commands.c", "2", "system", "", "system", ""),
            ("9", "IDENTIFIER", "command", "command", "commands.c", "2", "", "", "", "1"),
            ("10", "CALL", "system", 'system("fixed-command")', "commands.c", "3", "system", "", "system", ""),
            ("11", "LITERAL", "fixed-command", '"fixed-command"', "commands.c", "3", "", "", "", "1"),
        ])
        _write_csv_pair(export, "nodes_METHOD", [":ID", "FILENAME", "FULL_NAME"], [
            ("1", "server.c", "handler"), ("6", "commands.c", "launch"),
        ])
        _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [
            ("1", "2"), ("1", "4"), ("6", "7"), ("6", "8"), ("6", "10"),
        ])
        _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [
            ("2", "3"), ("4", "5"), ("8", "9"), ("10", "11"),
        ])
        _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [
            ("3", "5"), ("7", "9"),
        ])

        paths = extract_c_cpp_request_sql_flows(export, repo)

        assert len(paths) == 1
        assert paths[0]["rule_id"] == "c-cpp-cross-file-command-injection"
        assert paths[0]["source"]["file"] == "server.c"
        assert paths[0]["sink"]["file"] == "commands.c"


def test_ruby_cpg_extracts_interpolated_shell_command_but_not_separate_argv(tmp_path):
    export = tmp_path / "export"
    repo = tmp_path / "repo"
    export.mkdir()
    repo.mkdir()
    nodes = [
        ("1", "METHOD", "handler", "handler", "app.rb", "1", "handler", ""),
        ("2", "CALL", "[]", "params[:command]", "app.rb", "2", "<operator>.indexAccess", ""),
        ("3", "CALL", "run", "Commands.run(params[:command])", "app.rb", "3", "Commands.run", ""),
        ("4", "IDENTIFIER", "command", "params[:command]", "app.rb", "3", "", "1"),
        ("5", "METHOD", "run", "run", "commands.rb", "1", "Commands.run", ""),
        ("6", "METHOD_PARAMETER_IN", "command", "command", "commands.rb", "1", "", "1"),
        ("7", "CALL", "system", "Kernel.system(command)", "commands.rb", "2", "Kernel.system", ""),
        ("8", "IDENTIFIER", "command", "command", "commands.rb", "2", "", "1"),
        ("9", "CALL", "system", "Kernel.system(\"echo\", command)", "commands.rb", "3", "Kernel.system", ""),
        ("10", "LITERAL", "echo", "\"echo\"", "commands.rb", "3", "", "1"),
        ("11", "IDENTIFIER", "command", "command", "commands.rb", "3", "", "2"),
    ]
    header = [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX"]
    rows = [
        (node_id, label, name, code, filename, line, full, index,
         full if label == "CALL" else "", arg_index)
        for node_id, label, name, code, filename, line, full, index in nodes
        for arg_index in (
            ["1"] if node_id in {"4", "8", "10"}
            else ["2"] if node_id == "11"
            else [""]
        )
    ]
    _write_csv_pair(export, "nodes_all", header, rows)
    _write_csv_pair(export, "nodes_METHOD", [":ID", "FILENAME", "FULL_NAME"], [
        ("1", "app.rb", "Controller.handler"), ("5", "commands.rb", "Commands.run"),
    ])
    _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [
        ("1", "2"), ("1", "3"), ("5", "6"), ("5", "7"), ("5", "9"),
    ])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [
        ("3", "4"), ("7", "8"), ("9", "10"), ("9", "11"),
    ])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [
        ("2", "4"), ("6", "8"), ("6", "11"),
    ])

    paths = extract_ruby_request_sql_flows(export, repo)

    assert len(paths) == 1
    assert paths[0]["rule_id"] == "ruby-cross-file-command-injection"
    assert paths[0]["cwe"] == "CWE-78"
    assert paths[0]["source"]["file"] == "app.rb"
    assert paths[0]["sink"]["file"] == "commands.rb"


def test_ruby_cpg_extracts_cross_file_http_url_but_ignores_unrelated_get(tmp_path):
    export, repo = tmp_path / "export", tmp_path / "repo"
    export.mkdir()
    repo.mkdir()
    (repo / "app.rb").write_text("def route; helper(params[:url]); end\n", encoding="utf-8")
    (repo / "helper.rb").write_text("def helper(url); Net::HTTP.get(URI(url)); unrelated.get(url); end\n", encoding="utf-8")
    nodes = [
        ("1", "METHOD", "route", "route", "app.rb", "1", "Controller.route", ""),
        ("2", "CALL", "[]", "params[:url]", "app.rb", "1", "<operator>.indexAccess", ""),
        ("3", "CALL", "helper", "helper(params[:url])", "app.rb", "1", "Commands.helper", ""),
        ("4", "IDENTIFIER", "url", "params[:url]", "app.rb", "1", "", "1"),
        ("5", "METHOD", "helper", "helper", "helper.rb", "1", "Commands.helper", ""),
        ("6", "METHOD_PARAMETER_IN", "url", "url", "helper.rb", "1", "", "1"),
        ("7", "CALL", "get", "Net::HTTP.get(url)", "helper.rb", "1", "Net::HTTP.get", ""),
        ("8", "IDENTIFIER", "url", "url", "helper.rb", "1", "", "1"),
        ("9", "CALL", "get", "unrelated.get(url)", "helper.rb", "1", "Example.unrelated.get", ""),
        ("10", "IDENTIFIER", "url", "url", "helper.rb", "1", "", "1"),
    ]
    header = [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX"]
    rows = [(i, label, name, code, file, line, full, index, full if label == "CALL" else "", "1" if label in {"IDENTIFIER", "METHOD_PARAMETER_IN"} else "") for i, label, name, code, file, line, full, index in nodes]
    _write_csv_pair(export, "nodes_all", header, rows)
    _write_csv_pair(export, "nodes_METHOD", [":ID", "FILENAME", "FULL_NAME"], [("1", "app.rb", "Controller.route"), ("5", "helper.rb", "Commands.helper")])
    _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [("1", "2"), ("1", "3"), ("5", "6"), ("5", "7"), ("5", "9")])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [("3", "4"), ("7", "8"), ("9", "10")])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [("2", "4"), ("6", "8"), ("6", "10")])

    paths = extract_ruby_request_sql_flows(export, repo)
    assert len(paths) == 1
    assert paths[0]["rule_id"] == "ruby-cross-file-ssrf"
    assert paths[0]["cwe"] == "CWE-918"
    assert paths[0]["source"]["file"] == "app.rb"
    assert paths[0]["sink"]["file"] == "helper.rb"


def test_swift_cpg_extracts_vapor_request_to_darwin_system_across_files(tmp_path):
    export = tmp_path / "export"
    repo = tmp_path / "repo"
    export.mkdir()
    repo.mkdir()
    nodes = [
        ("1", "METHOD", "handler", "handler", "Sources/App/Routes.swift", "1", "handler", ""),
        ("2", "CALL", "get", "req.query.get(String.self, at: \"cmd\")", "Sources/App/Routes.swift", "2", "Vapor.Request.query.get", ""),
        ("3", "CALL", "launch", "launch(req.query.get(String.self, at: \"cmd\"))", "Sources/App/Routes.swift", "3", "launch", ""),
        ("4", "IDENTIFIER", "command", "req.query.get(String.self, at: \"cmd\")", "Sources/App/Routes.swift", "3", "", "1"),
        ("5", "METHOD", "launch", "launch", "Sources/App/Commands.swift", "1", "launch", ""),
        ("6", "METHOD_PARAMETER_IN", "command", "command", "Sources/App/Commands.swift", "1", "", "1"),
        ("7", "CALL", "system", "Darwin.system(command)", "Sources/App/Commands.swift", "2", "Darwin.system:Int32(String)", ""),
        ("8", "IDENTIFIER", "command", "command", "Sources/App/Commands.swift", "2", "", "1"),
        ("9", "CALL", "system", "custom.system(command)", "Sources/App/Commands.swift", "3", "Example.system(Int32)", ""),
        ("10", "IDENTIFIER", "command", "command", "Sources/App/Commands.swift", "3", "", "1"),
        ("11", "CALL", "data", "URLSession.shared.data(from: command)", "Sources/App/Commands.swift", "4", "FoundationNetworking.URLSession.data(from:URL)", ""),
        ("12", "IDENTIFIER", "command", "command", "Sources/App/Commands.swift", "4", "", "1"),
        ("13", "CALL", "data", "custom.data(from: command)", "Sources/App/Commands.swift", "5", "Example.Client.data(from:URL)", ""),
        ("14", "IDENTIFIER", "command", "command", "Sources/App/Commands.swift", "5", "", "1"),
    ]
    header = [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX"]
    rows = [
        (node_id, label, name, code, filename, line, full, index,
         full if label == "CALL" else "", arg_index)
        for node_id, label, name, code, filename, line, full, index in nodes
        for arg_index in (["1"] if node_id in {"4", "8", "10", "12", "14"} else [""])
    ]
    _write_csv_pair(export, "nodes_all", header, rows)
    _write_csv_pair(export, "nodes_METHOD", [":ID", "FILENAME", "FULL_NAME"], [
        ("1", "Sources/App/Routes.swift", "Routes.handler"),
        ("5", "Sources/App/Commands.swift", "Commands.launch"),
    ])
    _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [
        ("1", "2"), ("1", "3"), ("5", "6"), ("5", "7"), ("5", "9"), ("5", "11"), ("5", "13"),
    ])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [
        ("3", "4"), ("7", "8"), ("9", "10"), ("11", "12"), ("13", "14"),
    ])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [
        ("2", "4"), ("6", "8"), ("6", "10"), ("6", "12"), ("6", "14"),
    ])

    paths = extract_swift_request_sql_flows(export, repo)

    assert {path["rule_id"] for path in paths} == {
        "swift-cross-file-command-injection", "swift-cross-file-ssrf",
    }
    command_path, = [path for path in paths if path["rule_id"] == "swift-cross-file-command-injection"]
    ssrf_path, = [path for path in paths if path["rule_id"] == "swift-cross-file-ssrf"]
    assert command_path["cwe"] == "CWE-78"
    assert ssrf_path["cwe"] == "CWE-918"
    for path in paths:
        assert path["source"]["file"] == "Sources/App/Routes.swift"
        assert path["sink"]["file"] == "Sources/App/Commands.swift"


def test_python_cpg_extracts_cross_file_os_command_and_keeps_sql_cwe(tmp_path):
    export = tmp_path / "export"
    repo = tmp_path / "repo"
    export.mkdir()
    repo.mkdir()
    (repo / "app.py").write_text("@app.route('/run/<command>')\ndef handler(command):\n    helper(command)\n", encoding="utf-8")
    (repo / "helper.py").write_text(
        "def helper(command):\n"
        "    os.system(command)\n"
        "    db.execute('SELECT * FROM users WHERE name = ?', (command,))\n"
        "    unrelated.system(command)\n"
        "    requests.get(command)\n"
        "    unrelated.get(command)\n",
        encoding="utf-8",
    )
    nodes = [
        ("1", "METHOD", "handler", "handler", "app.py", "2", "handler"),
        ("2", "METHOD_PARAMETER_IN", "command", "command", "app.py", "2", ""),
        ("3", "CALL", "helper", "helper(command)", "app.py", "3", "helper"),
        ("4", "IDENTIFIER", "command", "command", "app.py", "3", ""),
        ("5", "METHOD", "helper", "helper", "helper.py", "1", "helper"),
        ("6", "METHOD_PARAMETER_IN", "command", "command", "helper.py", "1", ""),
        ("7", "CALL", "system", "os.system(command)", "helper.py", "2", "os.system"),
        ("8", "CALL", "execute", "db.execute(sql, (command,))", "helper.py", "3", "db.execute"),
        ("9", "CALL", "system", "unrelated.system(command)", "helper.py", "4", "unrelated.system"),
        ("10", "IDENTIFIER", "command", "command", "helper.py", "2", ""),
        ("11", "IDENTIFIER", "sql", "sql", "helper.py", "3", ""),
        ("12", "IDENTIFIER", "command", "command", "helper.py", "4", ""),
        ("13", "CALL", "get", "requests.get(command)", "helper.py", "5", "requests.get"),
        ("14", "CALL", "get", "unrelated.get(command)", "helper.py", "6", "unrelated.get"),
        ("15", "IDENTIFIER", "command", "command", "helper.py", "5", ""),
        ("16", "IDENTIFIER", "command", "command", "helper.py", "6", ""),
        ("17", "CALL", "open", "open(command)", "helper.py", "7", "builtins.open"),
        ("18", "IDENTIFIER", "command", "command", "helper.py", "7", ""),
        ("19", "CALL", "open", "unrelated.open(command)", "helper.py", "8", "example.unrelated.open"),
        ("20", "IDENTIFIER", "command", "command", "helper.py", "8", ""),
    ]
    header = [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX", "COLUMN_NUMBER"]
    rows = [(i, label, name, code, file, line, full, "1" if label == "METHOD_PARAMETER_IN" else "", full if label == "CALL" else "", "1" if label == "IDENTIFIER" else "", "5" if i == "8" else "") for i, label, name, code, file, line, full in nodes]
    _write_csv_pair(export, "nodes_all", header, rows)
    _write_csv_pair(export, "nodes_METHOD", [":ID", "FILENAME", "LINE_NUMBER", "LINE_NUMBER_END", "FULL_NAME"], [
        ("1", "app.py", "2", "3", "handler"), ("5", "helper.py", "1", "8", "helper"),
    ])
    _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [("1", "2"), ("1", "3"), ("5", "6"), ("5", "7"), ("5", "8"), ("5", "9"), ("5", "13"), ("5", "14"), ("5", "17"), ("5", "19")])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [("3", "4"), ("7", "10"), ("8", "11"), ("9", "12"), ("13", "15"), ("14", "16"), ("17", "18"), ("19", "20")])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [("2", "4"), ("6", "10"), ("6", "11"), ("6", "12"), ("6", "15"), ("6", "16"), ("6", "18"), ("6", "20")])

    paths = extract_python_request_flows(export, repo)
    assert {path["rule_id"] for path in paths} == {
        "python-cross-file-command-injection", "python-cross-file-sql-injection", "python-cross-file-ssrf",
        "python-cross-file-path-traversal",
    }
    assert {path["cwe"] for path in paths} == {"CWE-22", "CWE-78", "CWE-89", "CWE-918"}
    ssrf_path, = [path for path in paths if path["rule_id"] == "python-cross-file-ssrf"]
    assert ssrf_path["source"]["file"] == "app.py"
    assert ssrf_path["sink"]["file"] == "helper.py"
    assert "HTTP client URL" in ssrf_path["message"]
    path_path, = [path for path in paths if path["rule_id"] == "python-cross-file-path-traversal"]
    assert path_path["source"]["file"] == "app.py"
    assert path_path["sink"]["file"] == "helper.py"
    sql_path, = [path for path in paths if path["rule_id"] == "python-cross-file-sql-injection"]
    assert sql_path["sink"]["column"] == 5
    assert sql_path["sink"]["message"].startswith("db.execute(")


def test_java_cpg_extracts_runtime_exec_but_ignores_unrelated_exec(tmp_path):
    export = tmp_path / "export"
    repo = tmp_path / "repo"
    export.mkdir()
    repo.mkdir()
    (repo / "Controller.java").write_text("class Controller { void route(HttpServletRequest request) { helper(request.getParameter(\"cmd\")); } }\n", encoding="utf-8")
    (repo / "Commands.java").write_text("class Commands { void helper(String command) { Runtime.getRuntime().exec(command); unrelated.exec(command); new URL(command); unrelated.getForObject(command); } }\n", encoding="utf-8")
    nodes = [
        ("1", "METHOD", "route", "route", "Controller.java", "1", "Controller.route", ""),
        ("2", "CALL", "getParameter", "request.getParameter(\"cmd\")", "Controller.java", "1", "javax.servlet.http.HttpServletRequest.getParameter:java.lang.String(java.lang.String)", ""),
        ("3", "CALL", "helper", "helper(request.getParameter(\"cmd\"))", "Controller.java", "1", "Commands.helper:void(java.lang.String)", ""),
        ("4", "IDENTIFIER", "value", "request.getParameter(\"cmd\")", "Controller.java", "1", "", "1"),
        ("5", "METHOD", "helper", "helper", "Commands.java", "1", "Commands.helper:void(java.lang.String)", ""),
        ("6", "METHOD_PARAMETER_IN", "command", "command", "Commands.java", "1", "", "1"),
        ("7", "CALL", "exec", "Runtime.getRuntime().exec(command)", "Commands.java", "1", "java.lang.Runtime.exec:java.lang.Process(java.lang.String)", ""),
        ("8", "CALL", "exec", "unrelated.exec(command)", "Commands.java", "1", "com.example.Unrelated.exec:void(java.lang.String)", ""),
        ("9", "IDENTIFIER", "command", "command", "Commands.java", "1", "", "1"),
        ("10", "IDENTIFIER", "command", "command", "Commands.java", "1", "", "1"),
        ("11", "CALL", "<init>", "new URL(command)", "Commands.java", "1", "java.net.URL.<init>:void(java.lang.String)", ""),
        ("12", "IDENTIFIER", "command", "command", "Commands.java", "1", "", "1"),
        ("13", "CALL", "getForObject", "unrelated.getForObject(command)", "Commands.java", "1", "com.example.Unrelated.getForObject:void(java.lang.String)", ""),
        ("14", "IDENTIFIER", "command", "command", "Commands.java", "1", "", "1"),
        ("15", "CALL", "readString", "Files.readString(Path.of(command))", "Commands.java", "1", "java.nio.file.Files.readString:java.lang.String(java.nio.file.Path)", ""),
        ("16", "IDENTIFIER", "command", "command", "Commands.java", "1", "", "1"),
        ("17", "CALL", "readString", "custom.readString(command)", "Commands.java", "1", "example.Custom.readString:String(String)", ""),
        ("18", "IDENTIFIER", "command", "command", "Commands.java", "1", "", "1"),
    ]
    header = [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "METHOD_FULL_NAME", "ARGUMENT_INDEX", "FULL_NAME", "INDEX"]
    _write_csv_pair(export, "nodes_all", header, [(*row, row[6] if row[1] == "METHOD" else "", "1" if row[1] == "METHOD_PARAMETER_IN" else "") for row in nodes])
    _write_csv_pair(export, "nodes_METHOD", [":ID", "FILENAME", "FULL_NAME"], [
        ("1", "Controller.java", "Controller.route"), ("5", "Commands.java", "Commands.helper:void(java.lang.String)"),
    ])
    _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [("1", "2"), ("1", "3"), ("5", "6"), ("5", "7"), ("5", "8"), ("5", "11"), ("5", "13"), ("5", "15"), ("5", "17")])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [("3", "4"), ("7", "9"), ("8", "10"), ("11", "12"), ("13", "14"), ("15", "16"), ("17", "18")])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [("2", "4"), ("6", "9"), ("6", "10"), ("6", "12"), ("6", "14"), ("6", "16"), ("6", "18")])

    paths = extract_java_request_sql_flows(export, repo)
    assert {path["rule_id"] for path in paths} == {
        "java-cross-file-command-injection", "java-cross-file-ssrf", "java-cross-file-path-traversal",
    }
    command_path, = [path for path in paths if path["rule_id"] == "java-cross-file-command-injection"]
    ssrf_path, = [path for path in paths if path["rule_id"] == "java-cross-file-ssrf"]
    assert command_path["cwe"] == "CWE-78"
    assert ssrf_path["cwe"] == "CWE-918"
    path_path, = [path for path in paths if path["rule_id"] == "java-cross-file-path-traversal"]
    assert path_path["cwe"] == "CWE-22"
    for path in paths:
        assert path["source"]["file"] == "Controller.java"
        assert path["sink"]["file"] == "Commands.java"



@pytest.mark.parametrize("reverse", [False, True], ids=["forward", "reverse"])
def test_extraction_does_not_depend_on_directory_order(tmp_path, monkeypatch, reverse):
    listed = Path.rglob
    monkeypatch.setattr(Path, "rglob", lambda self, pattern: iter(sorted(listed(self, pattern), reverse=reverse)))
    test_csharp_cpg_extracts_request_to_process_start_arguments_across_files(tmp_path)
