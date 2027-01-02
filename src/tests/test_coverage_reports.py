import json

import pytest

from aletheore import coverage_reports
from aletheore.coverage_reports import (
    coverage_report_to_evidence,
    CoverageReportError,
    discover_coverage_reports,
    infer_coverage_format,
    normalize_source_path,
    parse_coverage_report,
    parse_clover,
    parse_cobertura,
    parse_coveragepy_json,
    parse_go_coverprofile,
    parse_jacoco,
    parse_lcov,
    parse_simplecov,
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
    for name, content in [
        ("coverage/coverage.xml", "<unrelated/>"),
        ("coverage.xml", "<coverage><project/></coverage>"),
        ("lcov.info", ""),
        ("coverage/lcov.info", ""),
    ]:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    reports = discover_coverage_reports(repo)

    assert [(path.relative_to(repo).as_posix(), kind) for path, kind in reports] == [
        ("coverage/lcov.info", "lcov"),
        ("lcov.info", "lcov"),
        ("coverage.xml", "clover"),
        ("coverage/coverage.xml", "cobertura"),
    ]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("lcov.info", "lcov"),
        ("lcov.lcov", "lcov"),
        ("coverage.json", "coverage.py-json"),
    ],
)
def test_infer_coverage_format(name, expected):
    assert infer_coverage_format(name) == expected


@pytest.mark.parametrize(
    ("xml", "expected"),
    [
        (
            '<?xml version="1.0"?><!-- coverage report -->'
            '<!DOCTYPE report PUBLIC "-//JACOCO//DTD Report 1.1//EN" "report.dtd"><report/>',
            "jacoco",
        ),
        ('<c:coverage xmlns:c="urn:coverage"><c:project/></c:coverage>', "clover"),
        ("<coverage><sources/><project/></coverage>", "cobertura"),
        ("<coverage/>", "cobertura"),
    ],
)
def test_infer_xml_coverage_format(tmp_path, xml, expected):
    path = tmp_path / "coverage.xml"
    path.write_text(xml, encoding="utf-8")
    assert infer_coverage_format(path) == expected


def test_infer_xml_coverage_format_rejects_unknown_root(tmp_path):
    path = tmp_path / "coverage.xml"
    path.write_text('<testsuites xmlns="urn:junit"/>', encoding="utf-8")
    with pytest.raises(CoverageReportError, match="'testsuites'.*Cobertura, Clover, or JaCoCo") as error:
        infer_coverage_format(path)
    assert str(path) in str(error.value)


@pytest.mark.parametrize("xml", [None, "", "<coverage"])
def test_infer_xml_coverage_format_falls_back_to_cobertura(tmp_path, xml):
    path = tmp_path / "coverage.xml"
    if xml is not None:
        path.write_text(xml, encoding="utf-8")
    assert infer_coverage_format(path) == "cobertura"


def test_infer_xml_coverage_format_does_not_expand_entities(tmp_path):
    path = tmp_path / "coverage.xml"
    path.write_text('<!DOCTYPE coverage [<!ENTITY p "<project/>">]><coverage>&p;</coverage>', encoding="utf-8")
    assert infer_coverage_format(path) == "cobertura"
    with pytest.raises(CoverageReportError, match="unsafe Cobertura XML"):
        parse_coverage_report(path, "cobertura", tmp_path)


def test_infer_xml_coverage_format_bounds_the_probe(tmp_path, monkeypatch):
    path = tmp_path / "jacoco.xml"
    path.write_text(" " * 128 + "<report/>", encoding="utf-8")
    monkeypatch.setattr(coverage_reports, "DEFAULT_MAX_REPORT_BYTES", 64)
    assert infer_coverage_format(path) == "cobertura"


def test_infer_xml_coverage_format_only_reads_the_start(tmp_path, monkeypatch):
    path = tmp_path / "coverage.xml"
    path.write_text("<coverage><project>" + " " * (1024 * 1024) + "</project></coverage>", encoding="utf-8")
    bytes_read = 0
    original_read = coverage_reports._BoundedReader.read

    def count_bytes(reader, size=-1):
        nonlocal bytes_read
        data = original_read(reader, size)
        bytes_read += len(data)
        return data

    monkeypatch.setattr(coverage_reports._BoundedReader, "read", count_bytes)
    assert infer_coverage_format(path) == "clover"
    assert 0 < bytes_read < path.stat().st_size // 10


def test_infer_coverage_format_reads_go_coverprofile_header(tmp_path):
    profile = tmp_path / "coverage.out"
    profile.write_text("mode: set\n", encoding="utf-8")
    assert infer_coverage_format(profile) == "go-coverprofile"


def test_infer_coverage_format_rejects_other_out_files(tmp_path):
    other = tmp_path / "output.out"
    other.write_text("just some output\n", encoding="utf-8")
    with pytest.raises(CoverageReportError, match="cannot infer coverage report format"):
        infer_coverage_format(other)


def test_conventional_report_discovery_finds_go_coverprofiles(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "coverage.out").write_text("mode: set\n", encoding="utf-8")
    (repo / "cover.out").write_text("mode: atomic\n", encoding="utf-8")

    reports = discover_coverage_reports(repo)

    assert [(path.relative_to(repo).as_posix(), kind) for path, kind in reports] == [
        ("coverage.out", "go-coverprofile"),
        ("cover.out", "go-coverprofile"),
    ]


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


def test_parse_lcov_skips_function_mcdc_and_call_graph_records(tmp_path):
    base = "SF:a.c\nDA:1,1\nDA:2,0\nBRDA:1,0,0,1\nLF:2\nLH:1\nBRF:1\nBRH:1\nend_of_record\n"
    extra = (
        "SF:a.c\nFNL:0,1,3\nFNA:0,1,main\nFNM:0,main\nFNF:1\nFNH:1\n"
        "MCDC:1,2,t,1,0,c\nMCF:1\nMCH:1\nFNC:1,0,main\nFNCF:1\nFNCH:1\n"
        "DA:1,1\nDA:2,0\nBRDA:1,0,0,1\nLF:2\nLH:1\nBRF:1\nBRH:1\nend_of_record\n"
    )
    plain = tmp_path / "plain.info"
    rich = tmp_path / "rich.info"
    plain.write_text(base, encoding="utf-8")
    rich.write_text(extra, encoding="utf-8")

    assert parse_lcov(rich, tmp_path).files == parse_lcov(plain, tmp_path).files


def test_parse_lcov_still_rejects_unknown_records(tmp_path):
    report = tmp_path / "lcov.info"
    report.write_text("SF:a.c\nBOGUS:1\nend_of_record\n", encoding="utf-8")

    with pytest.raises(CoverageReportError, match="unsupported LCOV record BOGUS"):
        parse_lcov(report, tmp_path)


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


def test_parse_cobertura_rejects_dtd_and_entity_expansion(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "coverage.xml"
    path.write_text(
        """<!DOCTYPE coverage [
<!ENTITY filename "a.py">
<!ENTITY duplicate "&filename;&filename;">
]>
<coverage><packages><package><classes>
<class filename="&duplicate;"><lines><line number="1" hits="0"/></lines></class>
</classes></package></packages></coverage>""",
        encoding="utf-8",
    )

    with pytest.raises(CoverageReportError, match="unsafe Cobertura XML"):
        parse_cobertura(path, repo)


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


def test_parse_jacoco_reads_line_and_branch_counters_and_paths(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "jacoco.xml"
    path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<report>
  <counter type="LINE" missed="1" covered="2"/>
  <counter type="BRANCH" missed="2" covered="2"/>
  <sourcefiles>
    <sourcefile name="src/mod.py">
      <line nr="1" ci="1" mi="0" cb="1" mb="1"/>
      <line nr="2" ci="0" mi="1" cb="0" mb="1"/>
      <line nr="3" ci="1" mi="0" cb="1" mb="0"/>
    </sourcefile>
  </sourcefiles>
</report>""",
        encoding="utf-8",
    )
    report = parse_jacoco(path, repo)
    assert report.format == "jacoco"
    assert report.files[0].path == "src/mod.py"
    assert report.files[0].covered_lines == (1, 3)
    assert report.files[0].missed_lines == (2,)
    assert report.reported_totals.total_lines == 3
    assert report.reported_totals.covered_lines == 2


def test_parse_jacoco_rejects_wrong_root_and_malformed_xml(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "jacoco.xml"
    path.write_text("<html/>", encoding="utf-8")
    with pytest.raises(CoverageReportError, match="root element must be report"):
        parse_jacoco(path, repo)

    path.write_text("not xml", encoding="utf-8")
    with pytest.raises(CoverageReportError, match="malformed or truncated"):
        parse_jacoco(path, repo)


def test_parse_jacoco_rejects_dtd_and_entities(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "jacoco.xml"
    path.write_text(
        """<!DOCTYPE report [
<!ENTITY filename "src/a.py">
]>
<report><sourcefiles>
<sourcefile name="&filename;"><line nr="1" ci="1" mi="0"/></sourcefile>
</sourcefiles></report>""",
        encoding="utf-8",
    )
    with pytest.raises(CoverageReportError, match="unsafe JaCoCo XML"):
        parse_jacoco(path, repo)


def test_parse_go_coverprofile_reads_mode_set_and_strips_module(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "go.mod").write_text("module example.com/hello\n", encoding="utf-8")
    path = tmp_path / "coverage.out"
    path.write_text(
        "mode: set\n"
        "example.com/hello/src/mod.go:1.2,2.1 1 1\n"
        "example.com/hello/src/mod.go:3.1,3.1 1 0\n"
        "example.com/hello/other.go:1.2,2.1 2 5\n",
        encoding="utf-8",
    )
    report = parse_go_coverprofile(path, repo)
    assert report.format == "go-coverprofile"
    by_path = {f.path: f for f in report.files}
    assert by_path["src/mod.go"].covered_lines == (1, 2)
    assert by_path["src/mod.go"].missed_lines == (3,)
    assert by_path["other.go"].covered_lines == (1, 2)
    assert report.reported_totals.total_lines == 5


def test_parse_go_coverprofile_rejects_bad_header_and_malformed_line(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "coverage.out"
    path.write_text("bad header\n", encoding="utf-8")
    with pytest.raises(CoverageReportError, match="missing mode: header"):
        parse_go_coverprofile(path, repo)

    path.write_text("mode: set\nexample.com/mod.go:1.2,2.1 nope\n", encoding="utf-8")
    with pytest.raises(CoverageReportError, match="malformed Go coverprofile line"):
        parse_go_coverprofile(path, repo)


def test_parse_clover_reads_lines_conditionals_and_files(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "clover.xml"
    path.write_text(
        """<?xml version="1.0"?>
<coverage>
  <project timestamp="0">
    <metric name="lines" count="3" covered="2"/>
    <metric name="conditionals" count="2" covered="1"/>
    <file name="src/mod.py">
      <line num="1" type="stmt" count="1"/>
      <line num="2" type="stmt" count="0"/>
      <line num="3" type="stmt" count="1"/>
      <line num="4" type="cond" truecount="1" falsecount="0"/>
    </file>
  </project>
</coverage>""",
        encoding="utf-8",
    )
    report = parse_clover(path, repo)
    assert report.format == "clover"
    assert report.files[0].path == "src/mod.py"
    assert report.files[0].covered_lines == (1, 3)
    assert report.files[0].missed_lines == (2,)
    assert report.reported_totals.total_lines == 3


def _clover_files(tmp_path, xml):
    path = tmp_path / "clover.xml"
    path.write_text(xml, encoding="utf-8")
    report = parse_coverage_report(path, infer_coverage_format(path), tmp_path)
    return [(f.path, f.covered_lines, f.missed_lines, f.covered_branches, f.missed_branches) for f in report.files]


def test_parse_clover_reads_an_istanbul_report(tmp_path):
    # Files sit in packages, `name` is a base name, and a conditional holds covered and missed branches.
    assert _clover_files(tmp_path, f"""<coverage generated="1" clover="3.2.0"><project timestamp="1" name="All files">
    <package name="lib"><file name="a.js" path="{tmp_path}/lib/a.js">
      <line num="1" count="3" type="stmt"/><line num="2" count="0" type="cond" truecount="0" falsecount="2"/>
    </file></package>
    <package name="src"><file name="a.js" path="{tmp_path}/src/a.js">
      <line num="1" count="7" type="cond" truecount="2" falsecount="0"/>
    </file></package></project></coverage>""") == [
        ("lib/a.js", (1,), (2,), 0, 2), ("src/a.js", (1,), (), 2, 0)]


def test_parse_clover_reads_several_entries_for_a_line_and_hit_counts(tmp_path):
    # Clover itself counts how often a condition was true and false.
    assert _clover_files(tmp_path, f"""<coverage clover="4.5.2"><project>
    <file name="{tmp_path}/helpers.php"><line num="2" type="stmt" count="0"/></file>
    <package name="app"><file name="A.java" path="{tmp_path}/app/A.java">
      <line num="3" type="method" count="1"/><line num="3" type="stmt" count="1"/>
      <line num="4" type="stmt" count="8"/><line num="4" type="cond" truecount="5" falsecount="3"/>
      <line num="5" type="stmt" count="4"/><line num="5" type="cond" truecount="4" falsecount="0"/>
    </file></package></project></coverage>""") == [
        ("app/A.java", (3, 4, 5), (), 3, 1), ("helpers.php", (), (2,), None, None)]


def test_parse_clover_rejects_wrong_root(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "clover.xml"
    path.write_text("<html/>", encoding="utf-8")
    with pytest.raises(CoverageReportError, match="root element must be coverage"):
        parse_clover(path, repo)


def test_parse_simplecov_reads_source_lines_and_null_coverage(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / ".resultset.json"
    path.write_text(
        json.dumps(
            {
                "resultset": {
                    "app.rb": {
                        "source": [
                            {"line": 1, "coverage": 1},
                            {"line": 2, "coverage": 0},
                            {"line": 3, "coverage": None},
                            {"line": 4, "coverage": 1},
                        ]
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    report = parse_simplecov(path, repo)
    assert report.format == "simplecov"
    assert report.files[0].path == "app.rb"
    assert report.files[0].covered_lines == (1, 4)
    assert report.files[0].missed_lines == (2,)
    assert report.reported_totals.total_lines == 3


def test_parse_simplecov_rejects_wrong_top_level(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / ".resultset.json"
    path.write_text('{"files": {}}', encoding="utf-8")
    with pytest.raises(CoverageReportError, match="top-level resultset object"):
        parse_simplecov(path, repo)


def test_parsers_dispatch_new_formats(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "jacoco.xml"
    path.write_text(
        '<report><counter type="LINE" missed="0" covered="1"/>'
        "<sourcefiles><sourcefile name=\"src/a.py\"><line nr=\"1\" ci=\"1\" mi=\"0\"/></sourcefile>"
        "</sourcefiles></report>",
        encoding="utf-8",
    )
    assert parse_coverage_report(path, "jacoco", repo).format == "jacoco"

    path = tmp_path / "coverage.out"
    path.write_text("mode: set\nexample.com/mod.go:1.2,1.1 1 1\n", encoding="utf-8")
    (repo / "go.mod").write_text("module example.com\n", encoding="utf-8")
    assert parse_coverage_report(path, "go-coverprofile", repo).format == "go-coverprofile"

    path = tmp_path / "clover.xml"
    path.write_text(
        '<coverage><project><metric name="lines" count="1" covered="1"/>'
        "<file name=\"src/a.py\"><line num=\"1\" type=\"stmt\" count=\"1\"/></file></project></coverage>",
        encoding="utf-8",
    )
    assert parse_coverage_report(path, "clover", repo).format == "clover"

    path = tmp_path / ".resultset.json"
    path.write_text(
        json.dumps({"resultset": {"app.rb": {"source": [{"line": 1, "coverage": 1}]}}}
    ),
        encoding="utf-8",
    )
    assert parse_coverage_report(path, "simplecov", repo).format == "simplecov"

    with pytest.raises(ValueError, match="unsupported coverage report format"):
        parse_coverage_report(path, "unknown-format", repo)

    path = tmp_path / "cobertura.xml"
    path.write_text(
        '<coverage branches-covered="2" branches-valid="4"><packages><package><classes>'
        '<class filename="src/a.py"><lines><line number="1" hits="1" branch="true" condition-coverage="50% (1/2)"/>'
        "</lines></class></classes></package></packages></coverage>",
        encoding="utf-8",
    )
    report = parse_coverage_report(path, "cobertura", repo, branch_tolerance=2)
    assert (report.covered_branches, report.missed_branches) == (1, 1)
    assert (report.reported_totals.covered_branches, report.reported_totals.total_branches) == (2, 4)


# ---- findings from the safety audit ----

def test_cobertura_with_many_sources_does_not_cost_a_scan_per_class(tmp_path):
    import time
    sources = "".join(f"<source>/nowhere/{i}</source>" for i in range(3000))
    classes = "".join(
        f'<class name="c{i}" filename="f{i}.py"><lines><line number="1" hits="1"/></lines></class>' for i in range(3000)
    )
    report = tmp_path / "coverage.xml"
    report.write_text(f'<coverage><sources>{sources}</sources><packages><package name="p"><classes>{classes}</classes></package></packages></coverage>')
    started = time.monotonic()
    parse_coverage_report(report, "cobertura", tmp_path)
    assert time.monotonic() - started < 10


def test_cobertura_thousand_digit_condition_coverage_is_a_report_error(tmp_path):
    report = tmp_path / "coverage.xml"
    digits = "9" * 5000
    report.write_text(
        f'<coverage><packages><package name="p"><classes><class name="c" filename="a.py"><lines>'
        f'<line number="1" hits="1" branch="true" condition-coverage="50% ({digits}/{digits})"/>'
        f'</lines></class></classes></package></packages></coverage>'
    )
    with pytest.raises(CoverageReportError):
        parse_coverage_report(report, "cobertura", tmp_path)


def test_a_network_path_in_a_report_is_never_resolved(tmp_path, monkeypatch):
    from pathlib import Path as _Path
    seen = []
    real = _Path.resolve
    monkeypatch.setattr(_Path, "resolve", lambda self, *a, **k: (seen.append(str(self)), real(self, *a, **k))[1])
    result = normalize_source_path("//attacker.example/share/x.py", tmp_path)
    assert result.startswith("external/") or result.startswith("external")
    assert not any(p.startswith("//attacker") or p.startswith("/attacker") for p in seen)


def test_lcov_record_that_grows_past_the_location_limit_stops_early(tmp_path):
    report = tmp_path / "lcov.info"
    report.write_text("SF:a.py\n" + "".join(f"DA:{i},1\n" for i in range(1, 50)) + "end_of_record\n")
    with pytest.raises(CoverageReportError, match="location limit"):
        parse_coverage_report(report, "lcov", tmp_path, max_locations=10)


def test_normalize_source_path_prefers_longest_root_suffix_over_nested_same_named_dir(tmp_path):
    root = tmp_path / "acme" / "service"
    root.mkdir(parents=True)
    assert (
        normalize_source_path("/ci/builds/acme/service/packages/service/app.py", root)
        == "packages/service/app.py"
    )
    local_file = root / "packages" / "service" / "app.py"
    assert normalize_source_path(str(local_file), root) == "packages/service/app.py"


@pytest.mark.parametrize(
    "checkout",
    ["/home/runner/work/mysite/mysite", "/__w/mysite/mysite", "D:/a/mysite/mysite", "/opt/actions/_work/mysite/mysite", "/builds/group/mysite"],
)
def test_normalize_source_path_keeps_a_package_named_like_the_repository(tmp_path, checkout):
    root = tmp_path / "mysite"
    (root / "mysite").mkdir(parents=True)
    (root / "mysite" / "settings.py").touch()
    (root / "manage.py").touch()

    assert normalize_source_path(f"{checkout}/mysite/settings.py", root) == "mysite/settings.py"
    assert normalize_source_path(f"{checkout}/manage.py", root) == "manage.py"
    assert normalize_source_path("settings.py", root, report_cwd=f"{checkout}/mysite") == "mysite/settings.py"
    assert normalize_source_path("mysite/settings.py", root, report_cwd=checkout) == "mysite/settings.py"


def test_normalize_source_path_knows_the_github_actions_checkout_without_the_file(tmp_path):
    # The runner checks out to work/<repo>/<repo>, so the root is certain even for a file that is gone,
    # and for one whose name exists in both places.
    root = tmp_path / "mysite"
    (root / "mysite").mkdir(parents=True)
    (root / "conftest.py").touch()
    (root / "mysite" / "conftest.py").touch()
    checkout = "/home/runner/work/mysite/mysite"

    assert normalize_source_path(f"{checkout}/mysite/deleted.py", root) == "mysite/deleted.py"
    assert normalize_source_path(f"{checkout}/conftest.py", root) == "conftest.py"
    assert normalize_source_path(f"{checkout}/mysite/conftest.py", root) == "mysite/conftest.py"


def test_go_coverprofile_uses_the_execution_count_not_the_statement_count(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "coverage.out"
    path.write_text("mode: set\na.go:1.1,1.2 1 0\n", encoding="utf-8")

    report = parse_go_coverprofile(path, repo)

    assert report.files[0].missed_lines == (1,)
    assert report.files[0].covered_lines == ()


@pytest.mark.parametrize("body", [
    "a.go:1.1,1000000000.2 1 0\n",
    "a.go:1.1,6.2 1 0\nb.go:1.1,6.2 1 0\n",
])
def test_go_coverprofile_stops_at_the_location_limit_before_expanding(tmp_path, body):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "coverage.out"
    path.write_text("mode: set\n" + body, encoding="utf-8")

    with pytest.raises(CoverageReportError, match="location limit"):
        parse_go_coverprofile(path, repo, max_locations=10)


def test_discovery_passes_over_an_out_file_that_is_not_a_coverprofile(tmp_path):
    (tmp_path / "coverage.xml").write_text("<coverage/>", encoding="utf-8")
    (tmp_path / "coverage.out").write_text("just some output\n", encoding="utf-8")

    assert [path.name for path, _ in discover_coverage_reports(tmp_path)] == ["coverage.xml"]


def test_go_coverprofile_bounds_the_work_of_repeating_one_range(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "coverage.out"
    path.write_text("mode: set\n" + "a.go:1.1,8.2 1 0\n" * 20, encoding="utf-8")

    with pytest.raises(CoverageReportError, match="expands to more than 100 lines"):
        parse_go_coverprofile(path, repo, max_locations=10)


def test_parse_jacoco_rejects_non_integer_ci_mi(tmp_path):
    from aletheore.coverage_reports import parse_jacoco

    repo = tmp_path / "repo"
    repo.mkdir()
    report = tmp_path / "jacoco.xml"
    report.write_text(
        '<report name="x"><sourcefiles><sourcefile name="A.java">'
        '<line nr="1" mi="bad" ci="0"/>'
        '</sourcefile></sourcefiles></report>',
        encoding="utf-8",
    )
    with pytest.raises(CoverageReportError, match="line counts must be integers"):
        parse_jacoco(report, repo)


def test_parse_jacoco_supports_standard_package_sourcefiles(tmp_path):
    from aletheore.coverage_reports import parse_jacoco

    repo = tmp_path / "repo"
    repo.mkdir()
    report = tmp_path / "jacoco.xml"
    report.write_text(
        '<report name="app"><package name="com/example"><sourcefile name="App.java">'
        '<line nr="1" mi="0" ci="1"/>'
        '</sourcefile></package></report>',
        encoding="utf-8",
    )
    parsed = parse_jacoco(report, repo)
    assert len(parsed.files) == 1
    assert parsed.covered_lines == 1


def test_parse_clover_wraps_defusedxml_exception(tmp_path):
    from aletheore.coverage_reports import parse_clover

    repo = tmp_path / "repo"
    repo.mkdir()
    report = tmp_path / "clover.xml"
    report.write_text('<!DOCTYPE foo [<!ENTITY xxe "boom">]><coverage/>', encoding="utf-8")
    with pytest.raises(CoverageReportError, match="unsafe Clover XML"):
        parse_clover(report, repo)
