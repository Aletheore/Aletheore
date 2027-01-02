from copy import deepcopy
from unittest.mock import patch

import aletheore.static_analysis as static_analysis_module
from aletheore.endpoints import map_api_endpoints
from aletheore.scanner.graph import build_module_graph
from aletheore.static_analysis import (
    annotate_route_reachable_findings,
    check_static_analysis,
    downrank_findings_in_unreachable_modules,
    refresh_finding_summary,
)
from aletheore.static_analysis import _deduplicate_graph_candidates


def _checked(findings):
    return {"checked": True, "reason": None, "findings": findings}


def _skipped(reason):
    return {"checked": False, "reason": reason, "findings": []}


def test_cross_engine_same_sink_cwe_merges_graph_path_without_losing_evidence():
    semgrep = {
        "tool": "semgrep", "rule_id": "sql-injection-python", "path": "app.py", "line": 18,
        "category": "security", "cwe": ["CWE-89"], "confidence": "MEDIUM",
    }
    joern = {
        "tool": "joern", "rule_id": "python-cross-file-sql-injection", "path": "app.py", "line": 18,
        "category": "security", "cwe": ["CWE-89"], "confidence": "LOW",
        "evidence_type": "cross_file_candidate", "flow_source": {"file": "route.py", "line": 9},
        "flow_hops": [{"file": "db.py", "line": 4}],
    }

    findings = _deduplicate_graph_candidates([semgrep, joern])

    assert findings == [{
        **semgrep,
        "also_matched_by": ["python-cross-file-sql-injection"],
        "corroborating_evidence": [{
            "tool": "joern", "rule_id": "python-cross-file-sql-injection",
            "evidence_type": "cross_file_candidate", "confidence": "LOW",
            "flow_source": {"file": "route.py", "line": 9},
            "flow_hops": [{"file": "db.py", "line": 4}],
        }],
    }]


def test_internal_graph_candidate_merges_with_semgrep_in_either_order():
    semgrep = {
        "tool": "semgrep", "rule_id": "python-nosql-injection", "path": "app.py", "line": 24,
        "category": "security", "cwe": ["CWE-943"], "confidence": "MEDIUM",
    }
    graph = {
        "tool": "aletheore_graph", "rule_id": "python-graph-cross-file-nosql-injection",
        "path": "app.py", "line": 24, "category": "security", "cwe": ["CWE-943"],
        "confidence": "LOW", "evidence_type": "internal_graph_taint_candidate",
        "request_input_flow": True, "flow_source": {"file": "routes.py", "line": 8},
        "flow_hops": [{"file": "db.py", "line": 12, "callee": "query"}],
        "guard": {"status": "unguarded", "checks": []},
    }

    for inputs in ([deepcopy(semgrep), deepcopy(graph)], [deepcopy(graph), deepcopy(semgrep)]):
        findings = _deduplicate_graph_candidates(inputs)
        finding, = findings
        assert finding["tool"] == "semgrep"
        assert finding["also_matched_by"] == [graph["rule_id"]]
        assert finding["corroborating_evidence"] == [{
            "tool": "aletheore_graph", "rule_id": graph["rule_id"],
            "evidence_type": "internal_graph_taint_candidate", "confidence": "LOW",
            "request_input_flow": True, "flow_source": graph["flow_source"],
            "flow_hops": graph["flow_hops"],
            "guard": graph["guard"],
        }]
        assert finding["guard"] == graph["guard"]


def test_real_python_graph_path_candidate_merges_at_matching_semgrep_sink(tmp_path):
    from aletheore.call_edges import build_call_graph
    from aletheore.static_analysis.graph_taint import find_python_graph_sql_candidates

    (tmp_path / "app.py").write_text(
        'from db import read_file\ndef handler(request):\n'
        '    read_file(request.args.get("name"))\n',
        encoding="utf-8",
    )
    (tmp_path / "db.py").write_text(
        'from flask import request\ndef read_file(value):\n'
        '    return open(value or request.args.get("other")).read()\n',
        encoding="utf-8",
    )
    graph, skipped = find_python_graph_sql_candidates(
        tmp_path,
        build_call_graph(tmp_path, ["python"]),
        [{"file": "app.py", "handler": "handler", "path": "/files"}],
    )
    assert skipped == []
    graph, = [item for item in graph if item["rule_id"] == "python-graph-cross-file-path-traversal"]

    semgrep = {
        "tool": "semgrep", "rule_id": "path-traversal-python-hint", "path": "db.py", "line": 3,
        "column": graph["column"], "category": "security", "cwe": ["CWE-22"], "confidence": "MEDIUM",
    }
    finding, = _deduplicate_graph_candidates([semgrep, graph])

    assert finding["rule_id"] == semgrep["rule_id"]
    assert finding["also_matched_by"] == [graph["rule_id"]]
    evidence, = finding["corroborating_evidence"]
    assert evidence["flow_source"] == {"file": "app.py", "line": 3}
    assert evidence["flow_hops"] == [{"file": "app.py", "line": 3, "callee": "read_file"}]


def test_joern_and_internal_graph_candidates_on_one_sink_become_one_finding():
    joern = {
        "tool": "joern", "rule_id": "python-cross-file-sql-injection", "path": "app.py", "line": 18,
        "category": "security", "cwe": ["CWE-89"], "confidence": "LOW",
        "evidence_type": "cross_file_candidate", "flow_source": {"file": "route.py", "line": 9},
    }
    graph = {
        "tool": "aletheore_graph", "rule_id": "python-graph-cross-file-sql-injection", "path": "app.py",
        "line": 18, "category": "security", "cwe": ["CWE-89"], "confidence": "LOW",
        "evidence_type": "internal_graph_taint_candidate", "flow_source": {"file": "route.py", "line": 9},
    }
    for first, second in ((joern, graph), (graph, joern)):
        finding, = _deduplicate_graph_candidates([deepcopy(first), deepcopy(second)])
        assert finding["tool"] == first["tool"]
        assert finding["also_matched_by"] == [second["rule_id"]]
        assert [item["tool"] for item in finding["corroborating_evidence"]] == [second["tool"]]


def test_two_candidates_from_one_graph_engine_on_one_sink_merge_and_retain_both_rule_ids():
    graph = {
        "tool": "aletheore_graph", "rule_id": "python-graph-cross-file-sql-injection", "path": "app.py",
        "line": 18, "category": "security", "cwe": ["CWE-89"], "evidence_type": "internal_graph_taint_candidate",
        "flow_source": {"file": "route.py", "line": 7},
        "flow_hops": [{"file": "db.py", "line": 18, "callee": "execute"}],
    }
    other = {**graph, "rule_id": "python-graph-cross-file-sql-injection-2"}
    other["flow_source"] = {"file": "admin.py", "line": 12}
    finding, = _deduplicate_graph_candidates([graph, other])
    assert finding["rule_id"] == graph["rule_id"]
    assert finding["also_matched_by"] == [other["rule_id"]]
    assert finding["corroborating_evidence"][0]["rule_id"] == other["rule_id"]
    assert finding["corroborating_evidence"][0]["tool"] == other["tool"]
    assert finding["corroborating_evidence"][0]["flow_source"] == other["flow_source"]
    assert finding["flow_source"] == graph["flow_source"]


def test_two_same_line_graph_sinks_with_distinct_columns_stay_separate():
    first = {
        "tool": "aletheore_graph", "rule_id": "sql-one", "path": "app.py", "line": 18,
        "column": 12, "category": "security", "cwe": ["CWE-89"],
        "evidence_type": "internal_graph_taint_candidate",
    }
    second = {
        **first, "rule_id": "sql-two", "column": 44,
    }

    findings = _deduplicate_graph_candidates([first, second])

    assert len(findings) == 2
    assert [item["column"] for item in findings] == [12, 44]


def test_duplicate_semgrep_rules_on_same_sink_and_cwe_merge_with_both_rule_ids():
    first = {
        "tool": "semgrep", "rule_id": "custom-python-sql", "path": "db.py", "line": 22,
        "category": "security", "cwe": ["CWE-89"], "message": "SQL input reaches execute",
    }
    second = {
        **first, "rule_id": "registry.python.lang.security.sql-injection",
        "message": "Potential SQL injection",
    }

    finding, = _deduplicate_graph_candidates([first, second])

    assert finding["rule_id"] == first["rule_id"]
    assert finding["also_matched_by"] == [second["rule_id"]]
    assert finding["corroborating_evidence"][0]["rule_id"] == second["rule_id"]


def test_cross_engine_dedup_keeps_distinct_same_line_sink_columns():
    semgrep = {
        "tool": "semgrep", "rule_id": "sql-injection-java", "path": "app.java", "line": 18,
        "column": 12, "category": "security", "cwe": ["CWE-89"],
    }
    graph = {
        "tool": "aletheore_graph", "rule_id": "java-graph-cross-file-sql-injection",
        "path": "app.java", "line": 18, "column": 48, "category": "security",
        "cwe": ["CWE-89"], "evidence_type": "internal_graph_taint_candidate",
    }

    findings = _deduplicate_graph_candidates([semgrep, graph])

    assert len(findings) == 2
    assert [item["column"] for item in findings] == [12, 48]


def test_cross_engine_dedup_keeps_column_evidence_separate_from_unknown_column():
    semgrep = {
        "tool": "semgrep", "rule_id": "sql-injection-java", "path": "app.java", "line": 18,
        "column": 12, "category": "security", "cwe": ["CWE-89"],
    }
    graph = {
        "tool": "aletheore_graph", "rule_id": "java-graph-cross-file-sql-injection",
        "path": "app.java", "line": 18, "category": "security", "cwe": ["CWE-89"],
        "evidence_type": "internal_graph_taint_candidate",
    }

    findings = _deduplicate_graph_candidates([semgrep, graph])

    assert len(findings) == 2
    assert findings[0]["column"] == 12
    assert "column" not in findings[1]


def test_same_semgrep_rule_keeps_distinct_same_line_sinks():
    first = {
        "tool": "semgrep", "rule_id": "sql-injection-java", "path": "app.java", "line": 18,
        "column": 12, "category": "security", "cwe": ["CWE-89"],
    }
    second = {**first, "column": 48}

    findings = _deduplicate_graph_candidates([first, second])

    assert len(findings) == 2
    assert [item["column"] for item in findings] == [12, 48]


def test_native_same_rule_keeps_distinct_same_line_sinks():
    first = {
        "tool": "aletheore_saml", "rule_id": "java-saml-signature-validation-disabled",
        "path": "SamlConfig.java", "line": 18, "column": 12, "category": "security",
    }
    second = {**first, "column": 48}

    findings = static_analysis_module._deduplicate_native_rule_candidates([first, second])

    assert len(findings) == 2
    assert [item["column"] for item in findings] == [12, 48]


def test_cross_engine_dedup_merges_matching_sink_columns():
    semgrep = {
        "tool": "semgrep", "rule_id": "sql-injection-java", "path": "app.java", "line": 18,
        "column": 48, "category": "security", "cwe": ["CWE-89"],
    }
    graph = {
        "tool": "aletheore_graph", "rule_id": "java-graph-cross-file-sql-injection",
        "path": "app.java", "line": 18, "column": 48, "category": "security",
        "cwe": ["CWE-89"], "evidence_type": "internal_graph_taint_candidate",
    }

    finding, = _deduplicate_graph_candidates([semgrep, graph])

    assert finding["rule_id"] == semgrep["rule_id"]
    assert finding["also_matched_by"] == [graph["rule_id"]]


def test_joern_column_allows_same_sink_to_merge_without_merging_neighboring_sink():
    semgrep = {
        "tool": "semgrep", "rule_id": "sql-injection-python", "path": "db.py", "line": 12,
        "column": 5, "category": "security", "cwe": ["CWE-89"],
    }
    joern = {
        "tool": "joern", "rule_id": "python-cross-file-sql-injection", "path": "db.py", "line": 12,
        "column": 5, "category": "security", "cwe": ["CWE-89"],
        "evidence_type": "cross_file_candidate",
    }
    other_sink = {**joern, "rule_id": "python-cross-file-sql-injection-2", "column": 42}

    findings = _deduplicate_graph_candidates([semgrep, joern, other_sink])

    assert len(findings) == 2
    merged, = [finding for finding in findings if finding["column"] == 5]
    assert merged["rule_id"] == semgrep["rule_id"]
    assert merged["also_matched_by"] == [joern["rule_id"]]
    assert next(finding for finding in findings if finding["column"] == 42)["rule_id"] == other_sink["rule_id"]


def test_check_static_analysis_keeps_proven_safe_flow_out_of_actionable_findings(tmp_path, monkeypatch):
    proven = {
        "tool": "aletheore_graph", "rule_id": "python-graph-cross-file-path-traversal",
        "path": "files.py", "line": 18, "category": "security", "cwe": ["CWE-22"],
        "evidence_type": "internal_graph_taint_candidate", "confidence": "LOW",
        "guard": {"status": "proven", "checks": [{"kind": "path-containment"}]},
    }
    ordinary = {
        "tool": "semgrep", "rule_id": "python-sql-injection", "path": "db.py", "line": 9,
        "category": "security", "cwe": ["CWE-89"], "confidence": "MEDIUM",
    }
    def scanner(_repo):
        return _checked([proven, ordinary])

    monkeypatch.setattr(static_analysis_module, "_SCANNERS", [("static", scanner)])
    monkeypatch.setattr(static_analysis_module, "_OPTIONAL_SCANNERS", [])

    def run_safely(name, function, *args, **kwargs):
        if name == "sonarqube":
            return _skipped("not configured")
        return function(*args, **kwargs)

    monkeypatch.setattr(static_analysis_module, "_run_scanner_safely", run_safely)

    result = check_static_analysis(tmp_path)

    assert [item["rule_id"] for item in result["findings"]] == ["python-sql-injection"]
    assert [item["rule_id"] for item in result["guarded_flows"]] == [
        "python-graph-cross-file-path-traversal"
    ]
    assert result["tier_counts"] == {"HIGH": 0, "MEDIUM": 1, "INFO": 0}


def test_check_static_analysis_applies_c_sql_proof_filter_before_returning_findings(tmp_path, monkeypatch):
    safe_path = tmp_path / "safe.c"
    safe_code = (
        "int validate_id(const char *id) { for (int i = 0; id[i] != '\\0'; i++) "
        "{ if (id[i] < '0' || id[i] > '9') return 0; } return 1; }\n"
        "int main(int argc, char **argv) { const char *id = argv[1]; "
        "if (!validate_id(id)) return 1; char sql[256]; "
        'snprintf(sql, sizeof sql, "SELECT %s", id); mysql_query(connection, sql); return 0; }\n'
    )
    unsafe_path = tmp_path / "unsafe.c"
    unsafe_code = "int main(int argc, char **argv) { mysql_query(connection, argv[1]); return 0; }\n"
    safe_path.write_text(safe_code, encoding="utf-8")
    unsafe_path.write_text(unsafe_code, encoding="utf-8")
    safe_line = next(index for index, line in enumerate(safe_code.splitlines(), 1) if "snprintf(" in line)
    unsafe_line = next(index for index, line in enumerate(unsafe_code.splitlines(), 1) if "mysql_query(" in line)

    semgrep_findings = [
        {
            "tool": "semgrep", "rule_id": "sql-injection-c-hint", "path": str(safe_path), "line": safe_line,
            "category": "security", "cwe": ["CWE-89"], "confidence": "MEDIUM",
        },
        {
            "tool": "semgrep", "rule_id": "sql-injection-c-hint", "path": str(unsafe_path), "line": unsafe_line,
            "category": "security", "cwe": ["CWE-89"], "confidence": "MEDIUM",
        },
    ]
    monkeypatch.setattr(static_analysis_module, "_SCANNERS", (("semgrep", lambda _repo: _checked(semgrep_findings)),))
    monkeypatch.setattr(static_analysis_module, "_OPTIONAL_SCANNERS", [])

    def run_safely(name, function, *args, **kwargs):
        return _skipped("not configured") if name == "sonarqube" else function(*args, **kwargs)

    monkeypatch.setattr(static_analysis_module, "_run_scanner_safely", run_safely)

    result = check_static_analysis(tmp_path)

    assert [(item["path"], item["line"]) for item in result["findings"]] == [(str(unsafe_path), unsafe_line)]


def test_cross_engine_dedup_keeps_distinct_locations_and_cwes():
    base = {
        "tool": "semgrep", "rule_id": "sql-rule", "path": "app.py", "line": 18,
        "category": "security", "cwe": ["CWE-89"],
    }
    candidates = [
        {**base, "tool": "joern", "rule_id": "joern-sql", "evidence_type": "cross_file_candidate"},
        {**base, "line": 19, "rule_id": "other-line"},
        {**base, "cwe": ["CWE-78"], "rule_id": "other-cwe"},
    ]

    assert len(_deduplicate_graph_candidates(candidates)) == 3


def test_native_archive_bomb_and_semgrep_same_sink_merge_with_native_primary():
    native = {
        "tool": "aletheore_archive_bombs", "rule_id": "python-unbounded-archive-decompression",
        "path": "app.py", "line": 12, "category": "security", "cwe": ["CWE-409"],
    }
    semgrep = {
        "tool": "semgrep", "rule_id": "unbounded-archive-extraction",
        "path": "app.py", "line": 12, "category": "security", "cwe": ["CWE-409"],
    }

    for candidates in ([semgrep, native], [native, semgrep]):
        finding, = _deduplicate_graph_candidates(candidates)

        assert finding["tool"] == "aletheore_archive_bombs"
        assert finding["rule_id"] == "python-unbounded-archive-decompression"
        assert finding["also_matched_by"] == ["unbounded-archive-extraction"]


def test_native_archive_slip_and_semgrep_same_sink_merge_with_native_primary():
    native = {
        "tool": "aletheore_archive_slip", "rule_id": "java-archive-member-path-traversal",
        "path": "Extract.java", "line": 14, "category": "security", "cwe": ["CWE-22"],
    }
    semgrep = {
        "tool": "semgrep", "rule_id": "java-archive-path-traversal",
        "path": "Extract.java", "line": 14, "category": "security", "cwe": ["CWE-22"],
    }

    for candidates in ([semgrep, native], [native, semgrep]):
        finding, = _deduplicate_graph_candidates(candidates)

        assert finding["tool"] == "aletheore_archive_slip"
        assert finding["also_matched_by"] == ["java-archive-path-traversal"]


def test_native_parser_recursion_and_semgrep_same_rule_merge_at_the_try_statement():
    native = {
        "tool": "aletheore_parse_recursion", "rule_id": "python-parse-missing-recursionerror",
        "path": "reader.py", "line": 5, "category": "reliability", "confidence": "MEDIUM",
    }
    semgrep = {
        "tool": "semgrep", "rule_id": "python-parse-missing-recursionerror",
        "path": "reader.py", "line": 5, "category": "reliability", "confidence": "MEDIUM",
    }

    for candidates in ([semgrep, native], [native, semgrep]):
        finding, = _deduplicate_graph_candidates(candidates)

        assert finding["tool"] == "aletheore_parse_recursion"
        assert finding.get("also_matched_by", []) == []
        assert finding["corroborating_evidence"][0]["tool"] == "semgrep"


def test_native_file_read_and_semgrep_same_rule_merge_with_native_primary():
    native = {
        "tool": "aletheore_file_read_in_loop", "rule_id": "python-file-read-in-loop",
        "path": "worker.py", "line": 9, "category": "performance", "confidence": "LOW",
    }
    semgrep = {
        "tool": "semgrep", "rule_id": "python-file-read-in-loop",
        "path": "worker.py", "line": 9, "category": "performance", "confidence": "LOW",
    }

    for candidates in ([semgrep, native], [native, semgrep]):
        finding, = _deduplicate_graph_candidates(candidates)

        assert finding["tool"] == "aletheore_file_read_in_loop"
        assert finding["corroborating_evidence"][0]["tool"] == "semgrep"


def test_native_file_read_in_loop_scanner_runs_in_main_static_analysis(tmp_path, monkeypatch):
    from aletheore.static_analysis.file_read_in_loop_scanner import check_file_reads_in_loops

    (tmp_path / "worker.py").write_text(
        "for item in items:\n    Path(item.path).read_text()\n", encoding="utf-8"
    )
    monkeypatch.setattr(static_analysis_module, "_SCANNERS", (("file_reads_in_loops", check_file_reads_in_loops),))
    monkeypatch.setattr(static_analysis_module, "_OPTIONAL_SCANNERS", ())

    result = static_analysis_module.check_static_analysis(tmp_path)

    finding, = result["findings"]
    assert "file_reads_in_loops" in result["tools_run"]
    assert finding["tool"] == "aletheore_file_read_in_loop"
    assert finding["line"] == 2


def test_native_unbounded_read_scanner_runs_in_main_static_analysis(tmp_path, monkeypatch):
    from aletheore.static_analysis.unbounded_read_scanner import check_unbounded_python_reads

    (tmp_path / "reader.py").write_text("payload = Path(path).read_bytes()\n", encoding="utf-8")
    monkeypatch.setattr(static_analysis_module, "_SCANNERS", (("unbounded_reads", check_unbounded_python_reads),))
    monkeypatch.setattr(static_analysis_module, "_OPTIONAL_SCANNERS", ())

    result = static_analysis_module.check_static_analysis(tmp_path)

    finding, = result["findings"]
    assert "unbounded_reads" in result["tools_run"]
    assert finding["tool"] == "aletheore_unbounded_read"
    assert finding["line"] == 1


def test_native_relative_path_and_semgrep_same_rule_merge_at_the_path():
    native = {
        "tool": "aletheore_relative_path", "rule_id": "python-relative-path-not-normalized",
        "path": "paths.py", "line": 7, "category": "correctness", "confidence": "MEDIUM",
    }
    semgrep = {
        "tool": "semgrep", "rule_id": "python-relative-path-not-normalized",
        "path": "paths.py", "line": 7, "category": "correctness", "confidence": "MEDIUM",
    }

    for candidates in ([semgrep, native], [native, semgrep]):
        finding, = _deduplicate_graph_candidates(candidates)

        assert finding["tool"] == "aletheore_relative_path"
        assert finding["corroborating_evidence"][0]["tool"] == "semgrep"


def test_native_relative_path_scanner_runs_in_main_static_analysis(tmp_path, monkeypatch):
    from aletheore.static_analysis.relative_path_scanner import check_relative_path_normalization

    (tmp_path / "paths.py").write_text(
        "from pathlib import Path\nvalue = (Path(base).parent / ref).as_posix()\n", encoding="utf-8"
    )
    monkeypatch.setattr(static_analysis_module, "_SCANNERS", (("relative_paths", check_relative_path_normalization),))
    monkeypatch.setattr(static_analysis_module, "_OPTIONAL_SCANNERS", ())

    result = static_analysis_module.check_static_analysis(tmp_path)

    finding, = result["findings"]
    assert "relative_paths" in result["tools_run"]
    assert finding["tool"] == "aletheore_relative_path"
    assert finding["line"] == 2


def test_native_crlf_regex_and_semgrep_same_rule_merge_at_the_pattern():
    native = {
        "tool": "aletheore_crlf_regex", "rule_id": "crlf-sensitive-multiline-regex",
        "path": "parser.py", "line": 3, "category": "portability", "confidence": "LOW",
    }
    semgrep = {
        "tool": "semgrep", "rule_id": "crlf-sensitive-multiline-regex",
        "path": "parser.py", "line": 3, "category": "portability", "confidence": "LOW",
    }

    for candidates in ([semgrep, native], [native, semgrep]):
        finding, = _deduplicate_graph_candidates(candidates)

        assert finding["tool"] == "aletheore_crlf_regex"
        assert finding["corroborating_evidence"][0]["tool"] == "semgrep"


def test_native_crlf_regex_scanner_runs_in_main_static_analysis(tmp_path, monkeypatch):
    from aletheore.static_analysis.crlf_regex_scanner import check_crlf_sensitive_regexes

    (tmp_path / "parser.py").write_text(
        "import re\npattern = re.compile(r'^name=.*$', re.MULTILINE)\n", encoding="utf-8"
    )
    monkeypatch.setattr(static_analysis_module, "_SCANNERS", (("crlf_regexes", check_crlf_sensitive_regexes),))
    monkeypatch.setattr(static_analysis_module, "_OPTIONAL_SCANNERS", ())

    result = static_analysis_module.check_static_analysis(tmp_path)

    finding, = result["findings"]
    assert "crlf_regexes" in result["tools_run"]
    assert finding["tool"] == "aletheore_crlf_regex"
    assert finding["line"] == 2


def test_native_subprocess_encoding_and_semgrep_same_rule_merge_at_the_call():
    native = {
        "tool": "aletheore_subprocess_encoding", "rule_id": "python-subprocess-text-no-encoding",
        "path": "worker.py", "line": 5, "category": "portability", "confidence": "HIGH",
    }
    semgrep = {
        "tool": "semgrep", "rule_id": "python-subprocess-text-no-encoding",
        "path": "worker.py", "line": 5, "category": "portability", "confidence": "HIGH",
    }

    for candidates in ([semgrep, native], [native, semgrep]):
        finding, = _deduplicate_graph_candidates(candidates)

        assert finding["tool"] == "aletheore_subprocess_encoding"
        assert finding["corroborating_evidence"][0]["tool"] == "semgrep"


def test_native_subprocess_encoding_scanner_runs_in_main_static_analysis(tmp_path, monkeypatch):
    from aletheore.static_analysis.subprocess_encoding_scanner import check_subprocess_encoding

    (tmp_path / "worker.py").write_text(
        "import subprocess\nsubprocess.run(['tool'], text=True)\n", encoding="utf-8"
    )
    monkeypatch.setattr(static_analysis_module, "_SCANNERS", (("subprocess_encoding", check_subprocess_encoding),))
    monkeypatch.setattr(static_analysis_module, "_OPTIONAL_SCANNERS", ())

    result = static_analysis_module.check_static_analysis(tmp_path)

    finding, = result["findings"]
    assert "subprocess_encoding" in result["tools_run"]
    assert finding["tool"] == "aletheore_subprocess_encoding"
    assert finding["line"] == 2


def test_native_mutable_default_and_semgrep_same_rule_merge_at_the_definition():
    native = {
        "tool": "aletheore_mutable_default", "rule_id": "python-mutable-default",
        "path": "worker.py", "line": 5, "category": "correctness", "confidence": "MEDIUM",
    }
    semgrep = {
        "tool": "semgrep", "rule_id": "python-mutable-default",
        "path": "worker.py", "line": 5, "category": "correctness", "confidence": "MEDIUM",
    }

    for candidates in ([semgrep, native], [native, semgrep]):
        finding, = _deduplicate_graph_candidates(candidates)

        assert finding["tool"] == "aletheore_mutable_default"
        assert finding["corroborating_evidence"][0]["tool"] == "semgrep"


def test_native_mutable_default_scanner_runs_in_main_static_analysis(tmp_path, monkeypatch):
    from aletheore.static_analysis.mutable_default_scanner import check_mutable_defaults

    (tmp_path / "worker.py").write_text("def f(values=[]):\n    return values\n", encoding="utf-8")
    monkeypatch.setattr(static_analysis_module, "_SCANNERS", (("mutable_defaults", check_mutable_defaults),))
    monkeypatch.setattr(static_analysis_module, "_OPTIONAL_SCANNERS", ())

    result = static_analysis_module.check_static_analysis(tmp_path)

    finding, = result["findings"]
    assert "mutable_defaults" in result["tools_run"]
    assert finding["tool"] == "aletheore_mutable_default"
    assert finding["line"] == 1


def test_native_unbounded_read_and_semgrep_same_rule_merge_at_the_call():
    native = {
        "tool": "aletheore_unbounded_read",
        "rule_id": "python-repository-file-read-without-visible-size-cap",
        "path": "reader.py", "line": 7, "category": "correctness", "confidence": "LOW",
    }
    semgrep = {
        "tool": "semgrep",
        "rule_id": "python-repository-file-read-without-visible-size-cap",
        "path": "reader.py", "line": 7, "category": "correctness", "confidence": "LOW",
    }

    for candidates in ([semgrep, native], [native, semgrep]):
        finding, = _deduplicate_graph_candidates(candidates)

        assert finding["tool"] == "aletheore_unbounded_read"
        assert finding["corroborating_evidence"][0]["tool"] == "semgrep"


def test_native_parser_recursion_scanner_runs_in_main_static_analysis(tmp_path, monkeypatch):
    from aletheore.static_analysis.parse_recursion_scanner import check_parse_recursion

    (tmp_path / "reader.py").write_text('''
import json
try:
    data = json.loads(raw)
except ValueError:
    data = None
''', encoding="utf-8")
    monkeypatch.setattr(static_analysis_module, "_SCANNERS", (("parse_recursion", check_parse_recursion),))
    monkeypatch.setattr(static_analysis_module, "_OPTIONAL_SCANNERS", ())

    result = static_analysis_module.check_static_analysis(tmp_path)

    finding, = result["findings"]
    assert "parse_recursion" in result["tools_run"]
    assert finding["tool"] == "aletheore_parse_recursion"
    assert finding["line"] == 3


def test_native_archive_bomb_finding_reaches_static_analysis_output(tmp_path, monkeypatch):
    from aletheore.static_analysis.archive_bomb_scanner import check_archive_bombs

    (tmp_path / "unpack.js").write_text("const output = gunzipSync(upload);\n", encoding="utf-8")
    monkeypatch.setattr(static_analysis_module, "_SCANNERS", (("archive_bombs", check_archive_bombs),))
    monkeypatch.setattr(static_analysis_module, "_OPTIONAL_SCANNERS", ())

    result = static_analysis_module.check_static_analysis(tmp_path)

    finding, = result["findings"]
    assert "archive_bombs" in result["tools_run"]
    assert finding["tool"] == "aletheore_archive_bombs"
    assert finding["rule_id"] == "javascript-unbounded-archive-decompression"


def test_check_static_analysis_merges_same_sink_joern_candidate_into_primary_finding(tmp_path, monkeypatch):
    semgrep = {
        "tool": "semgrep", "rule_id": "sql-injection-python", "severity": "major",
        "type": "vulnerability", "category": "security", "cwe": ["CWE-89"],
        "path": "app.py", "line": 18, "message": "SQL input reaches execute",
    }
    joern = {
        "tool": "joern", "rule_id": "python-cross-file-sql-injection", "severity": "minor",
        "type": "vulnerability", "category": "security", "cwe": ["CWE-89"],
        "path": "app.py", "line": 18, "message": "Cross-file flow reaches SQL",
        "evidence_type": "cross_file_candidate", "flow_source": {"file": "route.py", "line": 9},
        "flow_hops": [{"file": "db.py", "line": 4}],
    }
    _patch_required_scanners(monkeypatch, semgrep=lambda repo_path: _checked([semgrep]))
    _patch_optional_scanners(monkeypatch, joern=lambda repo_path: {
        "checked": True, "reason": None, "findings": [joern],
        "dataflow_paths": [{"rule_id": joern["rule_id"]}],
    })

    result = check_static_analysis(tmp_path, run_joern=True)

    finding, = result["findings"]
    assert finding["tool"] == "semgrep"
    assert finding["also_matched_by"] == [joern["rule_id"]]
    assert finding["corroborating_evidence"][0]["flow_source"] == joern["flow_source"]
    assert result["dataflow_paths"] == [{"rule_id": joern["rule_id"]}]


def test_dead_module_findings_remain_visible_as_hints_and_tier_counts_refresh():
    result = {
        "checked": True,
        "tier_counts": {"HIGH": 1, "MEDIUM": 1, "INFO": 0},
        "findings": [
            {"tool": "semgrep", "path": "src/orphan.py", "severity": "critical"},
            {"tool": "semgrep", "path": "src/route.py", "severity": "major"},
        ],
    }
    dead_code = {
        "unreachable_modules": [
            {"path": "src/orphan.py", "reason": "no other module imports this file"},
        ],
    }

    downrank_findings_in_unreachable_modules(result, dead_code)

    orphan, reachable = result["findings"]
    assert orphan["unreachable_module"] is True
    assert orphan["reachability_basis"] == "no imports or recognized entry point in the module graph"
    assert orphan["hint"] is True
    assert "unreachable_module" not in reachable
    assert "hint" not in reachable
    assert result["tier_counts"] == {"HIGH": 0, "MEDIUM": 1, "INFO": 1}


def test_finding_summary_refresh_includes_evidence_stage_findings():
    result = {
        "findings": [
            {"confidence": "HIGH", "category": "security"},
            {"hint": True, "category": "correctness"},
            {"confidence": "MEDIUM", "category": "supply-chain"},
        ],
        "tier_counts": {"HIGH": 1, "MEDIUM": 0, "INFO": 0},
        "category_counts": {"security": 1},
    }

    refresh_finding_summary(result)

    assert result["tier_counts"] == {"HIGH": 1, "MEDIUM": 1, "INFO": 1}
    assert result["category_counts"] == {
        "security": 1,
        "correctness": 1,
        "supply-chain": 1,
        "performance": 0,
        "portability": 0,
        "reliability": 0,
        "other": 0,
    }


def test_route_reachability_requires_a_unique_handler_and_finding_line_inside_it():
    result = {
        "findings": [
            {"path": "src/routes.py", "line": 5, "rule_id": "sql-injection"},
            {"path": "src/routes.py", "line": 12, "rule_id": "sql-injection"},
            {"path": "src/helpers.py", "line": 4, "rule_id": "ssrf"},
            {"path": "src/helpers.py", "line": 14, "rule_id": "ssrf"},
            {"path": "src/helpers.py", "line": 20, "rule_id": "ssrf"},
        ]
    }
    modules = [
        {
            "path": "src/routes.py",
            "imports": ["src/helpers.py", "src/other.py"],
            "symbols": {"functions": [
                {"name": "show_user", "start_line": 3, "end_line": 8},
                {"name": "unrelated", "start_line": 10, "end_line": 13},
            ]},
        },
        {
            "path": "src/helpers.py",
            "imports": [],
            "symbols": {"functions": [
                {"name": "fetch_remote", "start_line": 2, "end_line": 7},
                {"name": "other", "start_line": 12, "end_line": 16},
                {"name": "ambiguous", "start_line": 18, "end_line": 22},
            ]},
        },
        {
            "path": "src/other.py",
            "imports": [],
            "symbols": {"functions": [
                {"name": "ambiguous", "start_line": 2, "end_line": 8},
            ]},
        },
    ]
    endpoints = [
        {
            "file": "src/routes.py", "handler": "show_user", "method": "GET",
            "path": "/users/{id}", "framework": "flask", "unresolved": False,
        },
        {
            "file": "src/routes.py", "handler": "fetch_remote", "method": "GET",
            "path": "/proxy", "framework": "express", "unresolved": False,
        },
        {
            "file": "src/routes.py", "handler": "ambiguous", "method": "GET",
            "path": "/ambiguous", "framework": "express", "unresolved": False,
        },
    ]

    annotate_route_reachable_findings(result, modules, endpoints)

    assert result["findings"][0]["route_handler_context"] is True
    assert result["findings"][0]["routes"][0]["path"] == "/users/{id}"
    assert "route_handler_context" not in result["findings"][1]
    assert result["findings"][2]["route_handler_context"] is True
    assert result["findings"][2]["routes"][0]["handler"] == "fetch_remote"
    assert "route_handler_context" not in result["findings"][3]
    assert "route_handler_context" not in result["findings"][4]


def test_route_reachable_confirmed_request_flow_is_promoted_and_summary_refreshed():
    result = {
        "findings": [
            {
                "path": "src/routes.py", "line": 5, "rule_id": "sql-injection",
                "confidence": "MEDIUM", "hint": True, "evidence_type": "confirmed_flow",
                "request_input_flow": True, "category": "security", "cwe": ["CWE-89"],
            },
            {
                "path": "src/routes.py", "line": 5, "rule_id": "syntax-hint",
                "confidence": "MEDIUM", "hint": True,
            },
            {
                "path": "src/routes.py", "line": 5, "rule_id": "environment-flow",
                "confidence": "MEDIUM", "hint": True, "evidence_type": "confirmed_flow",
            },
            {
                "path": "src/routes.py", "line": 5, "rule_id": "test-flow",
                "confidence": "MEDIUM", "hint": True, "evidence_type": "confirmed_flow",
                "request_input_flow": True, "test_code": True,
            },
            {
                "tool": "joern", "path": "src/routes.py", "line": 5,
                "rule_id": "joern-sql", "confidence": "LOW", "hint": True,
                "evidence_type": "cross_file_candidate", "request_input_flow": True,
                "category": "security", "cwe": ["CWE-89"],
            },
        ],
        "tier_counts": {"HIGH": 0, "MEDIUM": 0, "INFO": 5},
    }
    modules = [{
        "path": "src/routes.py", "imports": [],
        "symbols": {"functions": [{"name": "get_item", "start_line": 2, "end_line": 8}]},
    }]
    endpoints = [{
        "file": "src/routes.py", "handler": "get_item", "method": "GET",
        "path": "/items/{id}", "framework": "flask", "unresolved": False,
    }]

    annotate_route_reachable_findings(result, modules, endpoints)

    promoted, syntax, environment, test_code, joern = result["findings"]
    assert promoted["route_confirmed_flow"] is True
    assert promoted["confidence"] == "HIGH"
    assert promoted["hint"] is False
    assert promoted["confidence_basis"]
    assert syntax["hint"] is True and "route_confirmed_flow" not in syntax
    assert environment["hint"] is True and "route_confirmed_flow" not in environment
    assert test_code["hint"] is True and "route_confirmed_flow" not in test_code
    assert joern["confidence"] == "MEDIUM" and joern["hint"] is True
    assert joern["route_taint_candidate"] is True and joern["confidence_basis"]
    assert result["tier_counts"] == {"HIGH": 1, "MEDIUM": 0, "INFO": 4}

    downrank_findings_in_unreachable_modules(
        result, {"unreachable_modules": [{"path": "src/routes.py"}]}
    )
    assert promoted["unreachable_module"] is True
    assert promoted["hint"] is True
    assert result["tier_counts"] == {"HIGH": 0, "MEDIUM": 0, "INFO": 5}


def test_route_reachable_native_graph_taint_promotes_to_medium(tmp_path):
    result = {"findings": [{
        "tool": "aletheore_graph", "path": "src/routes.py", "line": 5,
        "rule_id": "python-graph-cross-file-ssrf", "confidence": "LOW", "hint": True,
        "evidence_type": "internal_graph_taint_candidate", "request_input_flow": True,
        "flow_source": {"file": "src/routes.py", "line": 3},
        "flow_hops": [{"file": "src/routes.py", "line": 4, "callee": "fetch"}],
        "category": "security", "cwe": ["CWE-918"],
    }]}
    modules = [{
        "path": "src/routes.py", "imports": [],
        "symbols": {"functions": [{"name": "handler", "start_line": 2, "end_line": 8}]},
    }]
    endpoints = [{"file": "src/routes.py", "handler": "handler", "method": "GET", "path": "/proxy", "unresolved": False}]

    annotate_route_reachable_findings(result, modules, endpoints)

    finding, = result["findings"]
    assert finding["confidence"] == "MEDIUM"
    assert finding["hint"] is False
    assert finding["route_taint_candidate"] is True
    assert finding["route_context_basis"] == "finding line is inside a uniquely mapped HTTP handler"
    assert result["tier_counts"] == {"HIGH": 0, "MEDIUM": 1, "INFO": 0}


def test_route_annotation_preserves_proven_guarded_flows_out_of_actionable_findings():
    proven = {
        "tool": "aletheore_graph", "path": "src/routes.py", "line": 5,
        "rule_id": "python-graph-cross-file-path-traversal", "confidence": "LOW",
        "hint": True, "evidence_type": "internal_graph_taint_candidate",
        "request_input_flow": True, "category": "security", "cwe": ["CWE-22"],
        "guard": {"status": "proven", "checks": [{"kind": "path-containment"}]},
    }
    result = {"findings": [proven], "tier_counts": {"HIGH": 0, "MEDIUM": 0, "INFO": 1}}
    modules = [{
        "path": "src/routes.py", "imports": [],
        "symbols": {"functions": [{"name": "handler", "start_line": 2, "end_line": 8}]},
    }]
    endpoints = [{
        "file": "src/routes.py", "handler": "handler", "method": "GET",
        "path": "/files/{name}", "unresolved": False,
    }]

    annotate_route_reachable_findings(result, modules, endpoints)

    assert result["findings"] == []
    assert result["guarded_flows"] == [proven]
    assert result["tier_counts"] == {"HIGH": 0, "MEDIUM": 0, "INFO": 0}


def test_route_handler_context_uses_real_endpoint_and_import_graph(tmp_path):
    routes = tmp_path / "routes.js"
    routes.write_text(
        'import { search } from "./handlers";\n'
        'app.get("/search", search);\n',
        encoding="utf-8",
    )
    handlers = tmp_path / "handlers.js"
    handlers.write_text(
        'import { runQuery } from "./store";\n'
        "export function search(req, res) {\n"
        "  const query = req.query.q;\n"
        "  runQuery(query);\n"
        "}\n",
        encoding="utf-8",
    )
    store = tmp_path / "store.js"
    store.write_text(
        "export function runQuery(query) {\n"
        "  db.query(`SELECT * FROM records WHERE q = ${query}`);\n"
        "}\n"
        "export function unused() {\n"
        "  db.query(`SELECT * FROM records WHERE q = ${req.query.q}`);\n"
        "}\n",
        encoding="utf-8",
    )
    modules, _graph, _unparseable = build_module_graph(tmp_path)
    endpoints = map_api_endpoints(tmp_path)["endpoints"]
    from aletheore.call_edges import build_call_graph

    resolved_calls = build_call_graph(tmp_path, ["typescript"])
    result = {
        "findings": [
            {
                "path": "store.js", "line": 2, "rule_id": "sql-injection-javascript-hint",
                "confidence": "MEDIUM", "hint": True, "evidence_type": "confirmed_flow",
                "request_input_flow": True, "category": "security", "cwe": ["CWE-89"],
            },
            {"path": "store.js", "line": 5, "rule_id": "sql-injection-javascript-hint"},
        ]
    }

    assert any(endpoint.get("handler") == "search" for endpoint in endpoints)
    annotate_route_reachable_findings(result, modules, endpoints, tmp_path, call_graph=resolved_calls)

    assert result["findings"][0]["route_call_context"] is True
    assert result["findings"][0]["routes"][0]["path"] == "/search"
    assert result["findings"][0]["routes"][0]["call_path"] == ["search", "runQuery"]
    assert result["findings"][0]["route_confirmed_flow"] is True
    assert result["findings"][0]["confidence"] == "HIGH"
    assert "route_call_context" not in result["findings"][1]


def test_route_reachability_uses_internal_graph_for_typed_receiver_calls(tmp_path):
    from aletheore.call_edges import CallEdge, CallGraph

    (tmp_path / "routes.py").write_text(
        "def handler(request):\n    service.run(request.args['q'])\n", encoding="utf-8"
    )
    (tmp_path / "sink.py").write_text("def run(value):\n    execute(value)\n", encoding="utf-8")
    modules, _graph, _unparseable = build_module_graph(tmp_path)
    call_graph = CallGraph(edges={CallEdge(
        caller_file="routes.py", caller="web.handler", line=2,
        callee_file="sink.py", callee="pkg::run", confidence="inferred", callee_line=1,
    )})
    result = {"findings": [{"path": "sink.py", "line": 2, "rule_id": "sql-injection-python-hint"}]}

    annotate_route_reachable_findings(
        result,
        modules,
        [{"file": "routes.py", "handler": "handler", "method": "GET", "path": "/search"}],
        tmp_path,
        call_graph=call_graph,
    )

    finding = result["findings"][0]
    assert finding["route_call_context"] is True
    assert finding["routes"][0]["call_path"] == ["handler", "run"]
    assert "route_confirmed_flow" not in finding


def test_request_flow_findings_in_test_paths_are_kept_as_hints(tmp_path):
    result = {"findings": [{
        "tool": "aletheore_graph", "path": "tests/fixture.cpp", "line": 12,
        "rule_id": "c-cpp-graph-external-input-path-traversal",
        "request_input_flow": True, "confidence": "LOW", "hint": True,
        "category": "security", "cwe": ["CWE-22"],
    }]}

    annotate_route_reachable_findings(
        result,
        [{"path": "tests/fixture.cpp", "imports": [], "symbols": {}}],
        [],
    )

    finding = result["findings"][0]
    assert finding["test_code"] is True
    assert finding["hint"] is True
    assert finding["test_code_basis"] == "finding is in a test, fixture, or spec path"


def test_non_flow_scanner_findings_in_test_paths_are_kept_as_hints():
    result = {"findings": [
        {
            "tool": "bandit", "rule_id": "B603", "type": "vulnerability",
            "category": "security", "path": "tests/test_subprocess.py", "line": 12,
        },
        {
            "tool": "bandit", "rule_id": "B603", "type": "vulnerability",
            "category": "security", "path": "src/cli.py", "line": 12,
        },
    ]}

    annotate_route_reachable_findings(result, [], [])

    test_finding, production_finding = result["findings"]
    assert test_finding["test_code"] is True
    assert test_finding["hint"] is True
    assert test_finding["test_code_basis"] == "finding is in a test, fixture, or spec path"
    assert "hint" not in production_finding


def test_request_flow_with_test_only_source_or_helper_is_marked_test_code(tmp_path):
    result = {"findings": [{
        "tool": "aletheore_graph", "path": "src/cJSON.c", "line": 566,
        "rule_id": "c-cpp-graph-untrusted-buffer-operation",
        "request_input_flow": True, "confidence": "LOW", "hint": True,
        "flow_source": {"file": "fuzzing/afl.c", "line": 85},
        "flow_hops": [{"file": "src/cJSON.c", "line": 1338, "callee": "print_value"}],
        "category": "security", "cwe": ["CWE-120"],
    }]}

    annotate_route_reachable_findings(
        result,
        [{"path": "src/cJSON.c", "imports": [], "symbols": {}}],
        [],
    )

    finding = result["findings"][0]
    assert finding["test_code"] is True
    assert finding["hint"] is True
    assert finding["test_code_basis"] == "flow source or call path uses a test, fixture, spec, or fuzzing path"


def test_request_flow_test_context_is_marked_without_module_graph():
    result = {"findings": [{
        "tool": "aletheore_graph", "path": "src/cJSON.c", "line": 566,
        "rule_id": "c-cpp-graph-untrusted-buffer-operation",
        "request_input_flow": True, "confidence": "LOW", "hint": True,
        "flow_source": {"file": "fuzzing/afl.c", "line": 85},
        "flow_hops": [{"file": "src/cJSON.c", "line": 1338, "callee": "print_value"}],
        "category": "security", "cwe": ["CWE-120"],
    }]}

    annotate_route_reachable_findings(result, [], [])

    finding = result["findings"][0]
    assert finding["test_code"] is True
    assert finding["hint"] is True


def test_route_call_context_resolves_self_calls_within_class_scope(tmp_path):
    source = tmp_path / "Controller.java"
    source.write_text(
        "class Controller {\n"
        "  void handle() { this.execute(); }\n"
        "  void execute() { query.run(); }\n"
        "}\n"
        "class Other {\n"
        "  void execute() { unsafe.run(); }\n"
        "}\n",
        encoding="utf-8",
    )
    modules = [{
        "path": "Controller.java", "language": "java", "imports": [],
        "symbols": {
            "classes": [
                {"name": "Controller", "start_line": 1, "end_line": 4},
                {"name": "Other", "start_line": 5, "end_line": 7},
            ],
            "functions": [
                {"name": "handle", "start_line": 2, "end_line": 2},
                {"name": "execute", "start_line": 3, "end_line": 3},
                {"name": "execute", "start_line": 6, "end_line": 6},
            ],
        },
    }]
    result = {"findings": [
        {"path": "Controller.java", "line": 3, "rule_id": "sql-injection"},
        {"path": "Controller.java", "line": 6, "rule_id": "sql-injection"},
    ]}
    endpoints = [{
        "file": "Controller.java", "handler": "handle", "method": "GET",
        "path": "/search", "framework": "spring", "unresolved": False,
    }]

    annotate_route_reachable_findings(result, modules, endpoints, tmp_path)

    assert result["findings"][0].get("route_call_context") is True
    assert "route_call_context" not in result["findings"][1]


def test_route_call_context_fails_closed_when_ast_budget_is_exhausted(tmp_path, monkeypatch):
    from aletheore.static_analysis import _ROUTE_CALL_AST_NODE_BUDGET

    handler = tmp_path / "routes.js"
    handler.write_text("function handle() { helper(); }\nfunction helper() { sink(); }\n", encoding="utf-8")
    modules = [{
        "path": "routes.js", "language": "javascript", "imports": [],
        "symbols": {"functions": [
            {"name": "handle", "start_line": 1, "end_line": 1},
            {"name": "helper", "start_line": 2, "end_line": 2},
        ]},
    }]
    result = {"findings": [{"path": "routes.js", "line": 2, "rule_id": "sink"}]}
    endpoints = [{
        "file": "routes.js", "handler": "handle", "method": "GET",
        "path": "/", "framework": "express", "unresolved": False,
    }]
    monkeypatch.setattr(
        "aletheore.static_analysis._ROUTE_CALL_AST_NODE_BUDGET",
        min(_ROUTE_CALL_AST_NODE_BUDGET, 1),
    )

    annotate_route_reachable_findings(result, modules, endpoints, tmp_path)

    assert "route_call_context" not in result["findings"][0]
    assert any("AST-node budget" in skip["reason"] for skip in result["tools_skipped"])


def test_route_handler_context_reports_import_graph_budget_exhaustion(monkeypatch):
    monkeypatch.setattr(
        static_analysis_module,
        "_ROUTE_IMPORT_RESOLUTION_NODE_BUDGET",
        1,
    )
    result = {"findings": [{"path": "handlers.js", "line": 3}]}
    modules = [
        {"path": "routes.js", "imports": ["handlers.js"], "symbols": {"functions": []}},
        {"path": "handlers.js", "imports": [], "symbols": {"functions": [
            {"name": "search", "start_line": 1, "end_line": 4},
        ]}},
    ]
    endpoints = [{
        "file": "routes.js", "handler": "search", "method": "GET",
        "path": "/search", "framework": "express", "unresolved": False,
    }]

    annotate_route_reachable_findings(result, modules, endpoints)

    assert "route_handler_context" not in result["findings"][0]
    assert result["tools_skipped"][0]["tool"] == "route_handler_context"


# _SCANNERS/_OPTIONAL_SCANNERS are tuples of function references captured
# at import time - patching the individual check_X names in the module
# namespace (e.g. "aletheore.static_analysis.check_semgrep") does not
# change what's already inside those tuples, so the tuples themselves have
# to be replaced. check_sonarqube is looked up fresh by name on every call
# instead (see check_static_analysis's own body), which is why that one
# still works patched individually - see the last test below.
def _patch_required_scanners(monkeypatch, dependency_lockfiles=None, dependency_lifecycle=None, schema_indexes=None, structured_syntax=None, archive_slip=None, duplicate_code=None, lock_order=None, semantic_hints=None, test_assertions=None, cli_docs=None, semgrep=None, gosec=None, bandit=None, trivy=None, pmd=None, environment_variables=None, vendored_code=None):
    monkeypatch.setattr(
        static_analysis_module,
        "_SCANNERS",
        (
            ("dependency_lockfiles", dependency_lockfiles or (lambda repo_path: _checked([]))),
            ("dependency_lifecycle", dependency_lifecycle or (lambda repo_path: _checked([]))),
            ("schema_indexes", schema_indexes or (lambda repo_path: _checked([]))),
            ("structured_syntax", structured_syntax or (lambda repo_path: _checked([]))),
            ("archive_slip", archive_slip or (lambda repo_path: _checked([]))),
            ("duplicate_code", duplicate_code or (lambda repo_path: _checked([]))),
            ("lock_order", lock_order or (lambda repo_path: _checked([]))),
            ("semantic_hints", semantic_hints or (lambda repo_path: _checked([]))),
            ("test_assertions", test_assertions or (lambda repo_path: _checked([]))),
            ("cli_docs", cli_docs or (lambda repo_path: _checked([]))),
            ("semgrep", semgrep or (lambda repo_path: _checked([]))),
            ("gosec", gosec or (lambda repo_path: _checked([]))),
            ("bandit", bandit or (lambda repo_path: _checked([]))),
            ("trivy", trivy or (lambda repo_path: _checked([]))),
            ("pmd", pmd or (lambda repo_path: _checked([]))),
            ("environment_variables", environment_variables or (lambda repo_path: _checked([]))),
            ("vendored_code", vendored_code or (lambda repo_path: _checked([]))),
        ),
    )


def _patch_optional_scanners(monkeypatch, bearer=None, joern=None):
    monkeypatch.setattr(
        static_analysis_module,
        "_OPTIONAL_SCANNERS",
        (
            (
                "bearer",
                bearer or (lambda repo_path: _checked([])),
                "skipped (opt-in - pass --check-bearer to include it; useful but "
                "can take significantly longer than the other scanners on a large repo)",
            ),
            (
                "joern",
                joern or (lambda repo_path: _checked([])),
                "skipped (opt-in - pass --check-joern to include it; requires Joern installed "
                "separately, and a CPG build is real per-scan JVM/parsing cost, not a fast "
                "stateless subprocess call like the other scanners here)",
            ),
        ),
    )


def test_check_static_analysis_aggregates_tools_run_and_skipped(tmp_path, monkeypatch):
    semgrep_finding = {"tool": "semgrep", "rule_id": "r1", "severity": "major", "type": "bug", "path": "a.py", "line": 1, "message": "m", "category": "security"}
    bandit_finding = {"tool": "bandit", "rule_id": "B602", "severity": "critical", "type": "vulnerability", "path": "b.py", "line": 2, "message": "m"}
    trivy_finding = {"tool": "trivy", "rule_id": "openai-api-key", "severity": "critical", "type": "privacy", "path": "c.env", "line": 1, "message": "m"}
    pmd_finding = {"tool": "pmd", "rule_id": "NullAssignment", "severity": "major", "type": "bug", "path": "d.java", "line": 3, "message": "m"}

    _patch_required_scanners(
        monkeypatch,
        semgrep=lambda repo_path: _checked([semgrep_finding]),
        bandit=lambda repo_path: _checked([bandit_finding]),
        trivy=lambda repo_path: _checked([trivy_finding]),
        pmd=lambda repo_path: _checked([pmd_finding]),
    )
    _patch_optional_scanners(monkeypatch)

    with patch("aletheore.static_analysis.check_sonarqube", return_value=_skipped("SonarQube not configured (set SONARQUBE_HOST_URL to enable)")):
        # run_bearer/run_joern default to False - both are opt-in (real
        # cost gaps found live: Bearer's non-linear-looking full-repo
        # runtime, Joern's real per-scan CPG-build cost). Trivy/PMD are
        # not opt-in - both in _SCANNERS above, on by default like
        # semgrep/gosec/bandit (real timing data justified each: 2026-09-21).
        result = check_static_analysis(tmp_path)

    assert result["checked"] is True
    assert result["tier_counts"] == {"HIGH": 2, "MEDIUM": 2, "INFO": 0}
    assert result["category_counts"] == {
        "security": 1, "correctness": 0, "supply-chain": 0, "performance": 0,
        "portability": 0, "reliability": 0, "other": 3,
    }
    assert sorted(result["tools_run"]) == ["archive_slip", "bandit", "cli_docs", "dependency_lifecycle", "dependency_lockfiles", "duplicate_code", "environment_variables", "gosec", "lock_order", "pmd", "schema_indexes", "semantic_hints", "semgrep", "structured_syntax", "test_assertions", "trivy", "vendored_code"]
    assert result["tools_skipped"] == [
        {
            "tool": "bearer",
            "reason": "skipped (opt-in - pass --check-bearer to include it; useful but "
            "can take significantly longer than the other scanners on a large repo)",
        },
        {
            "tool": "joern",
            "reason": "skipped (opt-in - pass --check-joern to include it; requires Joern installed "
            "separately, and a CPG build is real per-scan JVM/parsing cost, not a fast "
            "stateless subprocess call like the other scanners here)",
        },
        {
            "tool": "language_tools",
            "reason": "skipped (opt-in - pass --check-language-tools; invokes installed isolated compiler and linter front ends)",
        },
        {"tool": "sonarqube", "reason": "SonarQube not configured (set SONARQUBE_HOST_URL to enable)"},
    ]
    assert result["findings"] == [semgrep_finding, bandit_finding, trivy_finding, pmd_finding]


def test_schema_index_orm_coverage_limits_are_reported_as_partial_scanner_coverage(tmp_path, monkeypatch):
    _patch_required_scanners(
        monkeypatch,
        schema_indexes=lambda repo_path: {
            **_checked([]),
            "tools_skipped": ["models.py: Python source could not be parsed for ORM models"],
        },
    )
    _patch_optional_scanners(monkeypatch)

    with patch("aletheore.static_analysis.check_sonarqube", return_value=_skipped("not configured")):
        result = check_static_analysis(tmp_path)

    assert {"tool": "schema_indexes", "reason": "models.py: Python source could not be parsed for ORM models"} in result["tools_skipped"]


def test_check_static_analysis_runs_language_tools_only_when_opted_in(tmp_path, monkeypatch):
    finding = {
        "tool": "language_tools", "rule_id": "mypy", "severity": "major", "type": "bug",
        "path": "a.py", "line": 3, "message": "type mismatch", "hint": True,
    }
    calls = []
    _patch_required_scanners(monkeypatch)
    _patch_optional_scanners(monkeypatch)
    monkeypatch.setattr(
        static_analysis_module,
        "check_language_tools",
        lambda repo_path: calls.append(repo_path) or {
            **_checked([finding]),
            "tools_run": ["python:mypy"],
            "tools_skipped": ["go: staticcheck not installed"],
        },
    )
    with patch("aletheore.static_analysis.check_sonarqube", return_value=_checked([])):
        result = check_static_analysis(tmp_path, run_language_tools=True)
    assert calls == [tmp_path]
    assert "language_tools" in result["tools_run"]
    assert finding in result["findings"]
    assert {"tool": "language_tools", "reason": "go: staticcheck not installed"} in result["tools_skipped"]


def test_check_static_analysis_preserves_language_inventory_skips_when_no_checker_runs(tmp_path, monkeypatch):
    _patch_required_scanners(monkeypatch)
    _patch_optional_scanners(monkeypatch)
    inventory_skip = "large.py: language checker inventory byte budget exceeded"
    monkeypatch.setattr(
        static_analysis_module,
        "check_language_tools",
        lambda _repo_path: {
            "checked": False,
            "reason": inventory_skip,
            "findings": [],
            "tools_skipped": [inventory_skip],
        },
    )
    with patch("aletheore.static_analysis.check_sonarqube", return_value=_checked([])):
        result = check_static_analysis(tmp_path, run_language_tools=True)

    assert {"tool": "language_tools", "reason": inventory_skip} in result["tools_skipped"]


def test_check_static_analysis_preserves_partial_cli_docs_coverage(tmp_path, monkeypatch):
    _patch_required_scanners(monkeypatch, cli_docs=lambda repo_path: {
        **_checked([]), "tools_skipped": ["docs/large.md: exceeds the per-file limit"],
    })
    _patch_optional_scanners(monkeypatch)
    with patch("aletheore.static_analysis.check_sonarqube", return_value=_checked([])):
        result = check_static_analysis(tmp_path)
    assert {"tool": "cli_docs", "reason": "docs/large.md: exceeds the per-file limit"} in result["tools_skipped"]


def test_check_static_analysis_runs_bearer_when_opted_in(tmp_path, monkeypatch):
    bearer_finding = {"tool": "bearer", "rule_id": "python_lang_logger", "severity": "minor", "type": "privacy", "path": "a.py", "line": 1, "message": "m"}
    calls = []

    def bearer_scanner(repo_path):
        calls.append(repo_path)
        return _checked([bearer_finding])

    _patch_required_scanners(monkeypatch)
    _patch_optional_scanners(monkeypatch, bearer=bearer_scanner)

    with patch("aletheore.static_analysis.check_sonarqube", return_value=_checked([])):
        result = check_static_analysis(tmp_path, run_bearer=True)

    assert calls == [tmp_path]
    assert "bearer" in result["tools_run"]
    assert bearer_finding in result["findings"]


def test_check_static_analysis_runs_joern_when_opted_in(tmp_path, monkeypatch):
    joern_finding = {"tool": "joern", "rule_id": "asymmetric-cache-trust-go", "severity": "critical", "type": "vulnerability", "path": "a.go", "line": 1, "message": "m"}
    calls = []

    def joern_scanner(repo_path):
        calls.append(repo_path)
        return _checked([joern_finding])

    _patch_required_scanners(monkeypatch)
    _patch_optional_scanners(monkeypatch, joern=joern_scanner)

    with patch("aletheore.static_analysis.check_sonarqube", return_value=_checked([])):
        result = check_static_analysis(tmp_path, run_joern=True)

    assert calls == [tmp_path]
    assert "joern" in result["tools_run"]
    assert joern_finding in result["findings"]


def test_check_static_analysis_survives_a_scanner_raising_unexpectedly(tmp_path, monkeypatch):
    # Real bug found via audit (2026-09-21): nothing guarded scanner(repo_path)
    # against an unexpected exception (as opposed to the graceful
    # {"checked": False, ...} every scanner already returns for its own
    # EXPECTED failure modes) - one scanner's parsing bug on malformed-but-
    # valid tool output used to abort the whole static-analysis pass,
    # dropping every other scanner's real findings along with it.
    semgrep_finding = {"tool": "semgrep", "rule_id": "r1", "severity": "major", "type": "bug", "path": "a.py", "line": 1, "message": "m"}

    def raising_bandit(repo_path):
        raise AttributeError("'NoneType' object has no attribute 'get'")

    _patch_required_scanners(
        monkeypatch,
        semgrep=lambda repo_path: _checked([semgrep_finding]),
        bandit=raising_bandit,
    )
    _patch_optional_scanners(monkeypatch)

    with patch("aletheore.static_analysis.check_sonarqube", return_value=_skipped("SonarQube not configured (set SONARQUBE_HOST_URL to enable)")):
        result = check_static_analysis(tmp_path)

    assert result["checked"] is True
    assert "semgrep" in result["tools_run"]
    assert semgrep_finding in result["findings"]
    assert "bandit" not in result["tools_run"]
    bandit_skip = next(s for s in result["tools_skipped"] if s["tool"] == "bandit")
    assert "AttributeError" in bandit_skip["reason"]


def test_nested_infrastructure_scanner_skips_are_visible(tmp_path, monkeypatch):
    monkeypatch.setattr(static_analysis_module, "_SCANNERS", (("placeholder", lambda repo_path: _checked([])),))
    monkeypatch.setattr(
        static_analysis_module,
        "_OPTIONAL_SCANNERS",
        (("infrastructure", lambda repo_path: {
            "checked": True, "findings": [],
            "tools_skipped": ["Prowler IaC: Prowler is not installed"],
        }, "skipped"),),
    )

    result = check_static_analysis(tmp_path, run_infrastructure=True)

    assert {entry["tool"]: entry["reason"] for entry in result["tools_skipped"]}["infrastructure"] == (
        "Prowler IaC: Prowler is not installed"
    )


def test_trivy_is_wired_into_the_real_always_on_scanners_tuple():
    # Real regression this guards against: Trivy briefly lived in
    # _OPTIONAL_SCANNERS during development, before real timing data
    # (2026-09-21) justified moving it to always-on like semgrep/gosec/
    # bandit. Every test above patches _SCANNERS away entirely, so none of
    # them would catch Trivy silently sliding back into _OPTIONAL_SCANNERS
    # (or being dropped altogether) - this checks the real, unpatched tuple.
    names = [name for name, _ in static_analysis_module._SCANNERS]
    assert "trivy" in names
    optional_names = [name for name, _, _ in static_analysis_module._OPTIONAL_SCANNERS]
    assert "trivy" not in optional_names


def test_pmd_is_wired_into_the_real_always_on_scanners_tuple():
    # Same regression class as Trivy's own version of this test - real
    # timing data (2.74s/gson, 5.0s/commons-lang, 2026-09-21) justified
    # PMD always-on, not opt-in.
    names = [name for name, _ in static_analysis_module._SCANNERS]
    assert "pmd" in names
    optional_names = [name for name, _, _ in static_analysis_module._OPTIONAL_SCANNERS]
    assert "pmd" not in optional_names


def test_migration_safety_scanner_runs_once_by_default():
    names = [name for name, _ in static_analysis_module._SCANNERS]
    assert names.count("migration_safety") == 1


def test_duplicate_code_scanner_is_enabled_by_default():
    names = [name for name, _ in static_analysis_module._SCANNERS]
    assert names.count("duplicate_code") == 1
    assert "duplicate_code" not in [name for name, _, _ in static_analysis_module._OPTIONAL_SCANNERS]


def test_lock_order_scanner_is_enabled_by_default():
    names = [name for name, _ in static_analysis_module._SCANNERS]
    assert names.count("lock_order") == 1
    assert "lock_order" not in [name for name, _, _ in static_analysis_module._OPTIONAL_SCANNERS]


def test_semantic_hint_scanner_is_enabled_by_default():
    names = [name for name, _ in static_analysis_module._SCANNERS]
    assert names.count("semantic_hints") == 1
    assert "semantic_hints" not in [name for name, _, _ in static_analysis_module._OPTIONAL_SCANNERS]


def test_check_static_analysis_passes_sonarqube_host_url_through(tmp_path, monkeypatch):
    _patch_required_scanners(monkeypatch)
    _patch_optional_scanners(monkeypatch)

    with patch("aletheore.static_analysis.check_sonarqube", return_value=_checked([])) as mock_sonarqube:
        check_static_analysis(tmp_path, sonarqube_host_url="http://localhost:9000")

    mock_sonarqube.assert_called_once_with(tmp_path, host_url="http://localhost:9000")


def test_check_static_analysis_adds_a_content_fingerprint_to_findings_with_a_real_line(tmp_path, monkeypatch):
    # Real gap this closes (PR #888): history.py's diffing keyed a
    # static-analysis finding's identity on its exact line number, so an
    # unrelated edit earlier in the same file that shifts every later line
    # down made every finding below it look "new" (and the old line
    # "resolved") even though nothing about the finding itself changed.
    # A content fingerprint - computed here, once, while the scanner's
    # checkout is on disk - gives history.py something to match on instead
    # of the line number. See history.py's _static_analysis_identity.
    (tmp_path / "a.py").write_text("one\ntwo\nthree\nfour\nfive\n")
    finding = {"tool": "semgrep", "rule_id": "r1", "severity": "major", "type": "bug", "path": "a.py", "line": 3, "message": "m"}

    _patch_required_scanners(monkeypatch, semgrep=lambda repo_path: _checked([finding]))
    _patch_optional_scanners(monkeypatch)

    with patch("aletheore.static_analysis.check_sonarqube", return_value=_checked([])):
        result = check_static_analysis(tmp_path)

    assert len(result["findings"]) == 1
    fingerprint = result["findings"][0]["content_fingerprint"]
    assert isinstance(fingerprint, str) and fingerprint


def test_check_static_analysis_fingerprint_is_stable_across_a_line_shift(tmp_path, monkeypatch):
    # The whole point: the SAME finding (same 3-line window of real source
    # around it) at a DIFFERENT line number must fingerprint identically -
    # that's what lets history.py recognize it as unmoved rather than as a
    # brand new finding plus a resolved old one.
    (tmp_path / "a.py").write_text("one\ntwo\nthree\nfour\nfive\n")
    (tmp_path / "b.py").write_text("zero\nzero\none\ntwo\nthree\nfour\nfive\n")
    finding_at_3 = {"tool": "semgrep", "rule_id": "r1", "severity": "major", "type": "bug", "path": "a.py", "line": 3, "message": "m"}
    finding_at_5 = {"tool": "semgrep", "rule_id": "r1", "severity": "major", "type": "bug", "path": "b.py", "line": 5, "message": "m"}

    _patch_required_scanners(monkeypatch, semgrep=lambda repo_path: _checked([finding_at_3, finding_at_5]))
    _patch_optional_scanners(monkeypatch)

    with patch("aletheore.static_analysis.check_sonarqube", return_value=_checked([])):
        result = check_static_analysis(tmp_path)

    fp_at_3, fp_at_5 = (f["content_fingerprint"] for f in result["findings"])
    assert fp_at_3 == fp_at_5


def test_check_static_analysis_fingerprint_differs_for_different_content(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("one\ntwo\nthree\nfour\nfive\n")
    (tmp_path / "b.py").write_text("one\ntwo\nTHREE-DIFFERENT\nfour\nfive\n")
    finding_a = {"tool": "semgrep", "rule_id": "r1", "severity": "major", "type": "bug", "path": "a.py", "line": 3, "message": "m"}
    finding_b = {"tool": "semgrep", "rule_id": "r1", "severity": "major", "type": "bug", "path": "b.py", "line": 3, "message": "m"}

    _patch_required_scanners(monkeypatch, semgrep=lambda repo_path: _checked([finding_a, finding_b]))
    _patch_optional_scanners(monkeypatch)

    with patch("aletheore.static_analysis.check_sonarqube", return_value=_checked([])):
        result = check_static_analysis(tmp_path)

    fp_a, fp_b = (f["content_fingerprint"] for f in result["findings"])
    assert fp_a != fp_b


def test_check_static_analysis_no_fingerprint_when_line_is_not_real(tmp_path, monkeypatch):
    # Same misconfig-finding-with-no-real-line case jobs.py's
    # _static_analysis_annotations already special-cases: nothing to hash
    # against, so no fingerprint is attached, and history.py's identity
    # falls back to the old (tool, rule_id, path, line) behavior for it.
    finding = {"tool": "trivy", "rule_id": "no-healthcheck", "severity": "minor", "type": "misconfig", "path": "Dockerfile", "line": 0, "message": "m"}

    _patch_required_scanners(monkeypatch, trivy=lambda repo_path: _checked([finding]))
    _patch_optional_scanners(monkeypatch)

    with patch("aletheore.static_analysis.check_sonarqube", return_value=_checked([])):
        result = check_static_analysis(tmp_path)

    assert result["findings"][0].get("content_fingerprint") is None


def test_check_static_analysis_no_fingerprint_when_file_is_unreadable(tmp_path, monkeypatch):
    # The finding's own path doesn't exist on disk at all (e.g. a stale
    # finding from a cache, or a path the scanner reported relative to a
    # different root) - must not crash the whole scan over it.
    finding = {"tool": "semgrep", "rule_id": "r1", "severity": "major", "type": "bug", "path": "missing.py", "line": 3, "message": "m"}

    _patch_required_scanners(monkeypatch, semgrep=lambda repo_path: _checked([finding]))
    _patch_optional_scanners(monkeypatch)

    with patch("aletheore.static_analysis.check_sonarqube", return_value=_checked([])):
        result = check_static_analysis(tmp_path)

    assert result["findings"][0].get("content_fingerprint") is None


def test_typosquat_hint_flows_through_default_dependency_scanner_aggregation(tmp_path, monkeypatch):
    from aletheore.static_analysis.dependency_lockfile_scanner import check_dependency_lockfiles

    manifest = tmp_path / "package.json"
    manifest.write_text('{"dependencies":{"lodahs":"^4.0.0","lodash":"^4.0.0"}}')
    monkeypatch.setattr(
        static_analysis_module,
        "_SCANNERS",
        (("dependency_lockfiles", check_dependency_lockfiles),),
    )

    result = static_analysis_module.check_static_analysis(tmp_path)

    finding, = [
        item for item in result["findings"]
        if item["rule_id"] == "dependency-name-near-popular-package"
    ]
    assert finding["tool"] == "dependency_lockfiles"
    assert finding["path"] == "package.json"
    assert finding["hint"] is True
    assert finding["content_fingerprint"]


def test_content_fingerprint_reads_finding_line_past_two_megabytes(tmp_path):
    from aletheore.static_analysis import _content_fingerprint

    path = tmp_path / "large.py"
    path.write_text("#" + ("x" * (2 * 1024 * 1024)) + "\n# context\nunsafe_call()\n")
    fingerprint = _content_fingerprint(tmp_path, "large.py", 3, {})
    assert fingerprint is not None


def test_default_scanners_run_concurrently_but_report_in_fixed_order(tmp_path, monkeypatch):
    # They overlap (stage time ~ the slowest tool) yet tools_run and
    # findings keep _SCANNERS order, so output matches the sequential path.
    import threading
    import time

    monkeypatch.delenv("ALETHEORE_DISABLE_PARALLEL_PARSE", raising=False)
    started = threading.Barrier(17, timeout=5)

    def scanner(name, delay):
        def run(repo_path):
            started.wait()  # only passes if every required scanner runs at once
            time.sleep(delay)
            return _checked([{"tool": name, "path": "x.py", "line": 1}])
        return run

    _patch_required_scanners(
        monkeypatch, dependency_lockfiles=scanner("dependency_lockfiles", 0.04),
        dependency_lifecycle=scanner("dependency_lifecycle", 0.03),
        schema_indexes=scanner("schema_indexes", 0.035),
        structured_syntax=scanner("structured_syntax", 0.033),
        archive_slip=scanner("archive_slip", 0.027),
        duplicate_code=scanner("duplicate_code", 0.028), cli_docs=scanner("cli_docs", 0.045),
        lock_order=scanner("lock_order", 0.019),
        semantic_hints=scanner("semantic_hints", 0.022),
        test_assertions=scanner("test_assertions", 0.032),
        semgrep=scanner("semgrep", 0.05), gosec=scanner("gosec", 0.0), bandit=scanner("bandit", 0.03),
        trivy=scanner("trivy", 0.01), pmd=scanner("pmd", 0.02),
        environment_variables=scanner("environment_variables", 0.015),
        vendored_code=scanner("vendored_code", 0.025),
    )
    _patch_optional_scanners(monkeypatch)
    result = static_analysis_module.check_static_analysis(tmp_path)
    assert result["tools_run"] == ["dependency_lockfiles", "dependency_lifecycle", "schema_indexes", "structured_syntax", "archive_slip", "duplicate_code", "lock_order", "semantic_hints", "test_assertions", "cli_docs", "semgrep", "gosec", "bandit", "trivy", "pmd", "environment_variables", "vendored_code"]
    assert [f["tool"] for f in result["findings"]] == ["dependency_lockfiles", "dependency_lifecycle", "schema_indexes", "structured_syntax", "archive_slip", "duplicate_code", "lock_order", "semantic_hints", "test_assertions", "cli_docs", "semgrep", "gosec", "bandit", "trivy", "pmd", "environment_variables", "vendored_code"]


def test_default_scanners_stay_sequential_when_parallelism_is_disabled(tmp_path, monkeypatch):
    # The hosted worker's memory-limit opt-out also keeps the external tools
    # from running side by side.
    monkeypatch.setenv("ALETHEORE_DISABLE_PARALLEL_PARSE", "1")
    active = []
    peak = []

    def scanner(repo_path):
        active.append(1)
        peak.append(len(active))
        active.pop()
        return _checked([])

    _patch_required_scanners(monkeypatch, semgrep=scanner, gosec=scanner, bandit=scanner, trivy=scanner, pmd=scanner)
    _patch_optional_scanners(monkeypatch)
    static_analysis_module.check_static_analysis(tmp_path)
    assert max(peak) == 1

