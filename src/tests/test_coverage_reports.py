import json

import pytest

from aletheore.coverage_reports import (
    coverage_report_to_evidence,
    CoverageReportError,
    discover_coverage_reports,
    infer_coverage_format,
    normalize_source_path,
    parse_coverage_report,
    parse_coveragepy_json,
    parse_cobertura,
    parse_lcov,
)


@pytest.mark.parametrize(
    ("source", "cwd", "expected"),
    [
        ("src/a.py", None, "src/a.py"),
        ("./src/a.py", None, "src/a.py"),
        ("pkg/../src/a.py", None, "src/a.py"),
        ("src/b.py", None, "src/b.py"),
        ("./src/b.py", None, "src/b.py"),
        ("pkg/../src/b.py", None, "src/b.py"),
        ("tests/c.py", None, "tests/c.py"),
        ("./tests/c.py", None, "tests/c.py"),
        ("pkg/../tests/c.py", None, "tests/c.py"),
        ("missing/d.py", None, "missing/d.py"),
        ("./missing/d.py", None, "missing/d.py"),
        ("pkg/../missing/d.py", None, "missing/d.py"),
        ("src/a.py", "src", "src/src/a.py"),
        ("../src/a.py", "pkg", "src/a.py"),
        ("a.py", "src", "src/a.py"),
        ("missing.py", "src", "src/missing.py"),
        ("src/b.py", "pkg", "pkg/src/b.py"),
        ("../src/b.py", "pkg/sub", "pkg/src/b.py"),
        ("b.py", "src", "src/b.py"),
        ("missing-b.py", "pkg", "pkg/missing-b.py"),
        ("tests/c.py", "pkg", "pkg/tests/c.py"),
        ("../tests/c.py", "pkg/sub", "pkg/tests/c.py"),
        ("c.py", "tests", "tests/c.py"),
        ("missing-c.py", "tests", "tests/missing-c.py"),
        ("/workspace/repo/src/a.py", None, "src/a.py"),
        ("/runner/_work/repo/repo/src/a.py", None, "src/a.py"),
        ("C:\\work\\repo\\src\\a.py", None, "src/a.py"),
        ("D:\\runner\\_work\\repo\\repo\\src\\a.py", None, "src/a.py"),
        ("a.py", "/runner/_work/repo/repo/src", "src/a.py"),
        ("a.py", "C:\\work\\repo\\src", "src/a.py"),
        ("../tests/test.py", "C:\\work\\repo\\pkg", "tests/test.py"),
        ("gone.py", "/workspace/repo/pkg", "pkg/gone.py"),
    ],
)
def test_normalize_source_path_handles_32_working_directory_and_platform_cases(
    tmp_path, source, cwd, expected
):
    root = tmp_path / "repo"
    root.mkdir()
    assert normalize_source_path(source, root, report_cwd=cwd) == expected


def test_normalize_source_path_retains_unmatched_absolute_paths_without_escape(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    assert normalize_source_path("/private/agent/generated.py", root) == (
        "external/private/agent/generated.py"
    )
    assert normalize_source_path("../../outside.py", root) == "external/outside.py"


def test_conventional_report_discovery_uses_documented_priority(tmp_path):
    repo = tmp_path / "repo"
    (repo / "coverage").mkdir(parents=True)
    (repo / "lcov.info").write_text("", encoding="utf-8")
    (repo / "coverage" / "lcov.info").write_text("", encoding="utf-8")
    (repo / "coverage.xml").write_text("", encoding="utf-8")

    reports = discover_coverage_reports(repo)

    assert [(path.relative_to(repo).as_posix(), kind) for path, kind in reports] == [
        ("coverage/lcov.info", "lcov"),
        ("lcov.info", "lcov"),
        ("coverage.xml", "cobertura"),
    ]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("lcov.info", "lcov"),
        ("lcov.lcov", "lcov"),
        ("coverage.xml", "cobertura"),
        ("coverage.json", "coverage.py-json"),
    ],
)
def test_infer_coverage_format(name, expected):
    assert infer_coverage_format(name) == expected


def test_coverage_report_conversion_preserves_normalized_data_and_reported_totals(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    report_path = repo / "coverage.xml"
    report_path.write_text(
        '<coverage lines-covered="1" lines-valid="2"><packages><package><classes>'
        '<class filename="src/mod.py"><lines><line number="1" hits="1"/>'
        '<line number="2" hits="0"/></lines></class></classes></package></packages></coverage>',
        encoding="utf-8",
    )

    normalized = coverage_report_to_evidence(
        parse_cobertura(report_path, repo), report_path, repo
    )

    assert normalized["format"] == "cobertura"
    assert normalized["report_path"] == "coverage.xml"
    assert normalized["files"][0]["path"] == "src/mod.py"
    assert normalized["files"][0]["covered_lines"] == [1]
    assert normalized["files"][0]["missed_lines"] == [2]
    assert normalized["totals"]["line_percent"] == 50.0
    assert normalized["reported_totals"]["total_lines"] == 2


def test_normalize_windows_absolute_path_before_resolving_against_repo_cwd(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.chdir(root)
    assert normalize_source_path("C:/agent/work/repo/src/a.py", root) == "src/a.py"


def test_parse_lcov_normalizes_paths_and_checks_line_and_branch_totals(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    report_path = tmp_path / "lcov.info"
    report_path.write_text(
        "TN:\n"
        "SF:C:\\work\\repo\\src\\mod.py\n"
        "DA:2,3\n"
        "DA:4,0\n"
        "BRDA:2,0,0,1\n"
        "BRDA:2,0,1,-\n"
        "LF:2\nLH:1\nBRF:2\nBRH:1\n"
        "end_of_record\n",
        encoding="utf-8",
    )

    report = parse_lcov(report_path, repo)

    assert report.format == "lcov"
    assert report.files[0].path == "src/mod.py"
    assert report.files[0].covered_lines == (2,)
    assert report.files[0].missed_lines == (4,)
    assert (report.files[0].covered_branches, report.files[0].missed_branches) == (1, 1)
    assert report.reported_totals.covered_lines == 1
    assert report.reported_totals.total_lines == 2
    assert (report.covered_branches, report.missed_branches) == (1, 1)


def test_parse_lcov_merges_repeated_source_records_and_keeps_missing_files(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    report_path = tmp_path / "lcov.info"
    report_path.write_text(
        "SF:src/missing.py\nDA:1,0\nLF:1\nLH:0\nend_of_record\n"
        "SF:src/missing.py\nDA:2,0\nLF:1\nLH:0\nend_of_record\n",
        encoding="utf-8",
    )
    report = parse_lcov(report_path, repo)
    assert report.files[0].path == "src/missing.py"
    assert report.files[0].covered_lines == ()
    assert report.files[0].missed_lines == (1, 2)


def test_parse_coveragepy_json_reads_lines_branches_and_embedded_totals(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    report_path = tmp_path / "coverage.json"
    report_path.write_text(
        json.dumps(
            {
                "meta": {"version": "7.0"},
                "files": {
                    "/runner/work/repo/repo/src/a.py": {
                        "executed_lines": [1, 3],
                        "missing_lines": [2],
                        "executed_branches": [[3, 0]],
                        "missing_branches": [[3, -1]],
                    }
                },
                "totals": {
                    "covered_lines": 2,
                    "num_statements": 3,
                    "covered_branches": 1,
                    "num_branches": 2,
                },
            }
        ),
        encoding="utf-8",
    )
    report = parse_coveragepy_json(report_path, repo)
    assert report.files[0].path == "src/a.py"
    assert report.files[0].covered_lines == (1, 3)
    assert report.files[0].missed_lines == (2,)
    assert (report.covered_branches, report.missed_branches) == (1, 1)
    assert report.reported_totals.total_lines == 3


def test_parse_coveragepy_json_allows_documented_branch_summary_tolerance(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    report_path = tmp_path / "coverage.json"
    report_path.write_text(
        json.dumps(
            {
                "files": {
                    "src/a.py": {
                        "executed_lines": [1],
                        "missing_lines": [],
                        "executed_branches": [[1, 0]],
                        "missing_branches": [[1, 1]],
                    }
                },
                "totals": {
                    "covered_lines": 1,
                    "num_statements": 1,
                    "covered_branches": 2,
                    "num_branches": 3,
                },
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(CoverageReportError):
        parse_coveragepy_json(report_path, repo)

    report = parse_coveragepy_json(report_path, repo, branch_tolerance=1)
    assert (report.covered_branches, report.missed_branches) == (1, 1)
    assert (report.reported_totals.covered_branches, report.reported_totals.total_branches) == (2, 3)


def test_parse_cobertura_uses_class_lines_not_method_duplicates_and_reads_conditions(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    report_path = tmp_path / "coverage.xml"
    report_path.write_text(
        """<?xml version="1.0"?>
<coverage lines-covered="1" lines-valid="2" branches-covered="1" branches-valid="2">
  <packages><package><classes><class filename="src/mod.py">
    <methods><method name="f"><lines><line number="1" hits="4"/></lines></method></methods>
    <lines>
      <line number="1" hits="4" branch="true" condition-coverage="50% (1/2)">
        <conditions><condition number="0" type="jump" coverage="100%"/>
        <condition number="1" type="jump" coverage="0%"/></conditions>
      </line>
      <line number="2" hits="0"/>
    </lines>
  </class></classes></package></packages>
</coverage>""",
        encoding="utf-8",
    )
    report = parse_cobertura(report_path, repo)
    assert report.files[0].path == "src/mod.py"
    assert report.files[0].covered_lines == (1,)
    assert report.files[0].missed_lines == (2,)
    assert (report.covered_branches, report.missed_branches) == (1, 1)
    assert report.reported_totals.total_lines == 2


def test_parse_cobertura_uses_source_roots_for_subdirectory_relative_files(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    report_path = tmp_path / "coverage.xml"
    report_path.write_text(
        '<coverage lines-covered="0" lines-valid="1"><sources>'
        "<source>C:\\\\runner\\\\repo\\\\src</source></sources><packages><package><classes>"
        '<class filename="not-present.py"><lines><line number="3" hits="0"/></lines></class>'
        "</classes></package></packages></coverage>",
        encoding="utf-8",
    )
    report = parse_cobertura(report_path, repo)
    assert report.files[0].path == "src/not-present.py"
    assert report.files[0].missed_lines == (3,)


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("a.py", "pkg/a.py"),
        ("/private/agent/a.py", "external/private/agent/a.py"),
    ],
)
def test_parse_cobertura_does_not_normalize_resolved_paths_twice(tmp_path, filename, expected):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "coverage.xml"
    path.write_text(
        '<coverage lines-covered="0" lines-valid="1"><packages><package><classes>'
        f'<class filename="{filename}"><lines><line number="1" hits="0"/></lines></class>'
        "</classes></package></packages></coverage>",
        encoding="utf-8",
    )

    report = parse_cobertura(path, repo, report_cwd=repo / "pkg")
    assert report.files[0].path == expected


@pytest.mark.parametrize(
    ("report_format", "body", "message"),
    [
        ("lcov", "SF:src/a.py\nDA:1,1\n", "truncated"),
        ("lcov", "not a report\n", "expected TN, VER, or SF"),
        ("lcov", "SF:src/a.py\nDA:1,0\nLF:2\nLH:0\nend_of_record\n", "LF says"),
        ("coverage.py-json", '{"files":', "malformed or truncated JSON"),
        ("coverage.py-json", '{"files": []}', "top-level files object"),
        (
            "coverage.py-json",
            '{"files":{"a.py":{"executed_lines":[1],"missing_lines":[1]}}}',
            "both executed and missing",
        ),
        (
            "cobertura",
            "<coverage><packages><package><class filename='a.py'><lines><line number='1' hits='0'/></lines></class></package>",
            "malformed or truncated",
        ),
        ("cobertura", "<html/>", "root element must be coverage"),
    ],
)
def test_parsers_fail_clearly_on_malformed_or_wrong_format_inputs(
    tmp_path, report_format, body, message
):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "report"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(CoverageReportError, match=message):
        parse_coverage_report(path, report_format, repo)


def test_parsers_reject_reports_over_the_configured_byte_limit(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "report.json"
    path.write_text('{"files": {}}', encoding="utf-8")
    with pytest.raises(CoverageReportError, match="limit is 4 bytes"):
        parse_coveragepy_json(path, repo, max_report_bytes=4)


def test_cobertura_detects_summary_disagreement(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "coverage.xml"
    path.write_text(
        '<coverage lines-covered="2" lines-valid="1"><packages><package><classes>'
        '<class filename="a.py"><lines><line number="1" hits="1"/></lines></class>'
        "</classes></package></packages></coverage>",
        encoding="utf-8",
    )
    with pytest.raises(CoverageReportError, match="lines-covered is 2"):
        parse_cobertura(path, repo)


def test_cobertura_allows_documented_branch_summary_tolerance(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "coverage.xml"
    path.write_text(
        '<coverage lines-covered="1" lines-valid="1" branches-covered="2" branches-valid="4">'
        "<packages><package><classes><class filename=\"src/mod.py\"><lines>"
        '<line number="1" hits="1" branch="true" condition-coverage="50% (1/2)"/>'
        "</lines></class></classes></package></packages></coverage>",
        encoding="utf-8",
    )
    with pytest.raises(CoverageReportError, match="branches-valid 4 differs"):
        parse_cobertura(path, repo)

    report = parse_coverage_report(path, "cobertura", repo, branch_tolerance=2)
    assert (report.covered_branches, report.missed_branches) == (1, 1)
    assert (report.reported_totals.covered_branches, report.reported_totals.total_branches) == (2, 4)
