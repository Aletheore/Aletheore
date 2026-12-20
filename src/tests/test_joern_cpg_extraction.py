import csv

from aletheore.static_analysis.joern_crossfile_taint import (
    extract_javascript_request_sql_flows,
    extract_python_request_sql_flows,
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
    ]
    _write_csv_pair(
        export,
        "nodes_all",
        [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX"],
        [
            (node_id, label, name, code, filename, line,
             "runCommand" if node_id == "4" else "",
             "1" if node_id == "5" else "",
             "child_process.exec" if node_id == "6" else "db.exec" if node_id == "7" else "",
             "1" if node_id in {"8", "9", "10"} else "")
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
        ("1", "2"), ("1", "3"), ("4", "5"), ("4", "6"), ("4", "7"), ("6", "8"), ("7", "9"),
    ])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [
        ("3", "10"), ("6", "8"), ("7", "9"),
    ])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [
        ("2", "10"), ("5", "8"), ("5", "9"),
    ])

    paths = extract_javascript_request_sql_flows(export, repo)

    assert len(paths) == 1
    assert paths[0]["rule_id"] == "javascript-cross-file-command-injection"
    assert paths[0]["cwe"] == "CWE-78"
    assert paths[0]["source"]["file"] == "app.js"
    assert paths[0]["sink"]["file"] == "shell.js"


def test_python_cpg_extracts_cross_file_os_command_and_keeps_sql_cwe(tmp_path):
    export = tmp_path / "export"
    repo = tmp_path / "repo"
    export.mkdir()
    repo.mkdir()
    (repo / "app.py").write_text("@app.route('/run/<command>')\ndef handler(command):\n    helper(command)\n", encoding="utf-8")
    (repo / "helper.py").write_text("def helper(command):\n    os.system(command)\n    db.execute('SELECT * FROM users WHERE name = ?', (command,))\n    unrelated.system(command)\n", encoding="utf-8")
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
    ]
    header = [":ID", ":LABEL", "NAME", "CODE", "FILENAME", "LINE_NUMBER", "FULL_NAME", "INDEX", "METHOD_FULL_NAME", "ARGUMENT_INDEX"]
    rows = [(i, label, name, code, file, line, full, "1" if label == "METHOD_PARAMETER_IN" else "", full if label == "CALL" else "", "1" if label == "IDENTIFIER" else "") for i, label, name, code, file, line, full in nodes]
    _write_csv_pair(export, "nodes_all", header, rows)
    _write_csv_pair(export, "nodes_METHOD", [":ID", "FILENAME", "LINE_NUMBER", "LINE_NUMBER_END", "FULL_NAME"], [
        ("1", "app.py", "2", "3", "handler"), ("5", "helper.py", "1", "4", "helper"),
    ])
    _write_csv_pair(export, "edges_AST", [":START_ID", ":END_ID"], [("1", "2"), ("1", "3"), ("5", "6"), ("5", "7"), ("5", "8"), ("5", "9")])
    _write_csv_pair(export, "edges_ARGUMENT", [":START_ID", ":END_ID"], [("3", "4"), ("7", "10"), ("8", "11"), ("9", "12")])
    _write_csv_pair(export, "edges_REACHING_DEF", [":START_ID", ":END_ID"], [("2", "4"), ("6", "10"), ("6", "11"), ("6", "12")])

    paths = extract_python_request_sql_flows(export, repo)
    assert {path["rule_id"] for path in paths} == {"python-cross-file-command-injection", "python-cross-file-sql-injection"}
    assert {path["cwe"] for path in paths} == {"CWE-78", "CWE-89"}

