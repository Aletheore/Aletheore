import json
from pathlib import Path

from typer.testing import CliRunner

from aletheore import cli
from aletheore.air_schema import validate_evidence
from aletheore.evidence import EVIDENCE_VERSION
from tests.air_fixtures import minimal_air_evidence

runner = CliRunner()


def _stub_scan(monkeypatch, repo: Path):
    evidence = minimal_air_evidence()
    evidence["repo_path"] = str(repo)
    monkeypatch.setattr(cli, "scan_repository", lambda *args, **kwargs: evidence.copy())
    monkeypatch.setattr(
        cli,
        "save_snapshot",
        lambda *args, **kwargs: repo / ".aletheore" / "history" / "snapshot.json",
    )


def _write_lcov(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "TN:\nSF:src/app.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n",
        encoding="utf-8",
    )


def _write_cobertura(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '<coverage lines-covered="1" lines-valid="2"><packages><package><classes>'
        '<class filename="src/app.py"><lines><line number="1" hits="1"/>'
        '<line number="2" hits="0"/></lines></class></classes></package></packages></coverage>',
        encoding="utf-8",
    )


def _scan(repo: Path, *extra_args: str):
    return runner.invoke(
        cli.app,
        [
            "scan",
            str(repo),
            "--yes",
            "--no-check-vulnerabilities",
            "--no-scan-git-history",
            "--no-check-licenses",
            "--no-map-schema",
            "--no-map-endpoints",
            "--no-check-static-analysis",
            *extra_args,
        ],
    )


def test_scan_explicit_coverage_overrides_auto_report_and_produces_valid_air(
    tmp_path, monkeypatch
):
    _stub_scan(monkeypatch, tmp_path)
    _write_lcov(tmp_path / "coverage" / "lcov.info")
    _write_cobertura(tmp_path / "custom" / "report.xml")

    result = _scan(tmp_path, "--coverage", "custom/report.xml")

    assert result.exit_code == 0, result.output
    assert "Coverage report: explicit" in result.output
    assert "custom/report.xml" in "".join(result.output.split()).replace("\\", "/")  # wrapped lines, Windows separators
    evidence = json.loads((tmp_path / ".aletheore" / "air.json").read_text())
    assert evidence["aletheore_version"] == EVIDENCE_VERSION
    assert evidence["coverage"]["format"] == "cobertura"
    assert evidence["coverage"]["report_path"] == "custom/report.xml"
    assert validate_evidence(evidence, deep=True) == []


def test_scan_auto_selects_conventional_report_and_reports_selection(tmp_path, monkeypatch):
    _stub_scan(monkeypatch, tmp_path)
    _write_lcov(tmp_path / "coverage" / "lcov.info")

    result = _scan(tmp_path)

    assert result.exit_code == 0, result.output
    output = " ".join(result.output.split())
    compact_output = "".join(output.split())
    assert "Coverage report: auto-detected" in output
    assert "coverage/lcov.info" in compact_output.replace("\\", "/")
    evidence = json.loads((tmp_path / ".aletheore" / "air.json").read_text())
    assert evidence["coverage"]["format"] == "lcov"
    assert evidence["coverage"]["totals"] == {
        "covered_lines": 1,
        "total_lines": 2,
        "line_percent": 50.0,
        "covered_branches": None,
        "total_branches": None,
        "branch_percent": None,
    }


def test_scan_without_report_omits_coverage_and_query_explains_how_to_add_it(
    tmp_path, monkeypatch
):
    _stub_scan(monkeypatch, tmp_path)

    scan_result = _scan(tmp_path)

    assert scan_result.exit_code == 0, scan_result.output
    assert "coverage evidence omitted" in scan_result.output
    evidence = json.loads((tmp_path / ".aletheore" / "air.json").read_text())
    assert "coverage" not in evidence

    query_result = runner.invoke(
        cli.app, ["query", "coverage", "src/app.py", "--path", str(tmp_path)]
    )
    assert query_result.exit_code == 1
    assert "no coverage evidence recorded" in query_result.output
    assert "--coverage PATH" in query_result.output


def test_query_coverage_normalizes_paths_formats_result_and_reports_missing_files(
    tmp_path, monkeypatch
):
    _stub_scan(monkeypatch, tmp_path)
    _write_lcov(tmp_path / "coverage" / "lcov.info")
    scan_result = _scan(tmp_path)
    assert scan_result.exit_code == 0, scan_result.output

    query_result = runner.invoke(
        cli.app, ["query", "coverage", r".\src\app.py", "--path", str(tmp_path)]
    )
    assert query_result.exit_code == 0, query_result.output
    assert "src/app.py" in query_result.output
    assert "50.0" in query_result.output
    assert "coverage/lcov.info" in query_result.output

    missing_result = runner.invoke(
        cli.app, ["query", "coverage", "src/ap.py", "--path", str(tmp_path)]
    )
    assert missing_result.exit_code == 1
    assert "no coverage entry" in missing_result.output
    assert "src/app.py" in missing_result.output


def test_malformed_explicit_report_fails_before_writing_evidence(tmp_path, monkeypatch):
    _stub_scan(monkeypatch, tmp_path)
    report_path = tmp_path / "coverage.json"
    report_path.write_text('{"files":', encoding="utf-8")

    result = _scan(tmp_path, "--coverage", "coverage.json")

    assert result.exit_code == 1
    assert "malformed or truncated JSON" in " ".join(result.output.split())
    assert not (tmp_path / ".aletheore" / "air.json").exists()


def test_a_bad_auto_detected_report_does_not_block_the_scan(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lcov.info").write_text("SF:a.py\nDA:1,1\nLF:5\nLH:5\nend_of_record\n", encoding="utf-8")  # totals disagree
    _stub_scan(monkeypatch, repo)
    result = runner.invoke(cli.app, ["scan", str(repo), "--yes", "--no-check-vulnerabilities", "--no-scan-git-history",
                                     "--no-check-licenses", "--no-map-endpoints", "--no-map-schema", "--no-check-static-analysis"])
    assert result.exit_code == 0
    assert "could not be used" in result.output and "coverage evidence omitted" in result.output


def test_a_bad_explicit_report_still_fails_the_scan(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "custom.info").write_text("SF:a.py\nDA:1,1\nLF:5\nLH:5\nend_of_record\n", encoding="utf-8")
    _stub_scan(monkeypatch, repo)
    result = runner.invoke(cli.app, ["scan", str(repo), "--yes", "--coverage", "custom.info", "--no-check-vulnerabilities",
                                     "--no-scan-git-history", "--no-check-licenses", "--no-map-endpoints", "--no-map-schema",
                                     "--no-check-static-analysis"])
    assert result.exit_code == 1
