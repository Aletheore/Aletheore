import json

from typer.testing import CliRunner

from aletheore.cli import app

runner = CliRunner()


def _valid_sarif() -> dict:
    return {
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "codeql",
                        "rules": [{"id": "py/sql-injection", "name": "SQL injection"}],
                    }
                },
                "results": [
                    {
                        "ruleId": "py/sql-injection",
                        "level": "error",
                        "message": {"text": "User input reaches SQL query"},
                        "codeFlows": [
                            {
                                "threadFlows": [
                                    {
                                        "locations": [
                                            {
                                                "location": {
                                                    "physicalLocation": {
                                                        "artifactLocation": {"uri": "app.py"},
                                                        "region": {"startLine": 3},
                                                    }
                                                }
                                            },
                                            {
                                                "location": {
                                                    "physicalLocation": {
                                                        "artifactLocation": {"uri": "app.py"},
                                                        "region": {"startLine": 12},
                                                    }
                                                }
                                            },
                                        ]
                                    }
                                ]
                            }
                        ],
                    }
                ],
            }
        ],
    }


def test_ingest_sarif_rejects_missing_path_without_creating_it(tmp_path):
    report = tmp_path / "report.sarif"
    report.write_text(json.dumps(_valid_sarif()), encoding="utf-8")
    missing_repo = tmp_path / "does-not-exist"

    out = runner.invoke(app, ["ingest-sarif", str(report), "--path", str(missing_repo)])

    assert out.exit_code != 0
    assert "error: path does not exist:" in out.output
    assert str(missing_repo) in "".join(out.output.splitlines())
    assert not missing_repo.exists()


def test_ingest_sarif_rejects_file_as_path(tmp_path):
    report = tmp_path / "report.sarif"
    report.write_text(json.dumps(_valid_sarif()), encoding="utf-8")
    not_a_dir = tmp_path / "file.txt"
    not_a_dir.write_text("hi", encoding="utf-8")

    out = runner.invoke(app, ["ingest-sarif", str(report), "--path", str(not_a_dir)])

    assert out.exit_code != 0
    assert "error: path is not a directory:" in out.output


def test_query_dataflow_rejects_missing_path_without_creating_it(tmp_path):
    missing_repo = tmp_path / "typo-repo"

    out = runner.invoke(app, ["query-dataflow", "--path", str(missing_repo)])

    assert out.exit_code != 0
    assert "error: path does not exist:" in out.output
    assert str(missing_repo) in "".join(out.output.splitlines())
    assert not missing_repo.exists()


def test_ingest_sarif_names_missing_report_path_without_traceback(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    missing_report = tmp_path / "missing.sarif"

    out = runner.invoke(app, ["ingest-sarif", str(missing_report), "--path", str(repo)])

    assert out.exit_code != 0
    assert str(missing_report) in out.output
    assert "not found" in out.output.lower()
    assert "Traceback" not in out.output


def test_ingest_sarif_and_query_dataflow_valid_roundtrip(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("x = 1\n" * 15, encoding="utf-8")
    report = tmp_path / "report.sarif"
    report.write_text(json.dumps(_valid_sarif()), encoding="utf-8")

    ingest_out = runner.invoke(app, ["ingest-sarif", str(report), "--path", str(repo)])
    assert ingest_out.exit_code == 0, ingest_out.output
    payload = json.loads(ingest_out.output)
    assert payload["paths_imported"] == 1
    assert (repo / ".aletheore" / "dataflow.json").is_file()

    query_out = runner.invoke(app, ["query-dataflow", "--path", str(repo)])
    assert query_out.exit_code == 0, query_out.output
    assert "1 source-to-sink path(s)" in query_out.output
    assert "Aletheore:py/sql-injection app.py:3 -> app.py:12" in query_out.output
