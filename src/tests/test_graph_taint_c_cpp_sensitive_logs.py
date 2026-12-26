from aletheore.call_edges import build_call_graph
from aletheore.scanner.graph import build_module_graph
from aletheore.static_analysis import annotate_route_reachable_findings
from aletheore.static_analysis.graph_taint_c_cpp import find_c_cpp_memory_candidates


def _repo(tmp_path, suffix, language, source, sink):
    (tmp_path / ("main" + suffix)).write_text(
        '#include <stdlib.h>\n#include <syslog.h>\nvoid write_log(const char *); '
        + source,
        encoding="utf-8",
    )
    (tmp_path / ("helper" + suffix)).write_text(
        '#include <syslog.h>\nvoid write_log(const char *value) { ' + sink + ' }\n',
        encoding="utf-8",
    )
    return tmp_path, language


def test_c_cpp_graph_tracks_sensitive_environment_value_to_cross_file_syslog_and_cli(tmp_path):
    repo, language = _repo(
        tmp_path, ".c", "c",
        'int main() { write_log(getenv("PASSWORD")); return 0; }\n',
        'syslog(LOG_INFO, "credential: %s", value);',
    )
    modules, _module_graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [], repo, build_call_graph(repo, [language]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "c-cpp-graph-sensitive-data-in-logs"]
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == "c-cpp-graph-sensitive-data-in-logs"]
    assert finding["cwe"] == ["CWE-532"]
    assert path["category"] == "external-input-to-sensitive-data-in-logs"
    assert path["source"]["file"] == "main.c"
    assert path["sink"]["file"] == "helper.c"
    assert path["hops"]


def test_cpp_graph_tracks_sensitive_values_into_log_sink(tmp_path):
    repo, language = _repo(
        tmp_path, ".cpp", "cpp",
        'int main() { write_log(std::getenv("PASSWORD")); return 0; }\n',
        'syslog(LOG_INFO, "value=%s", value);',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    sensitive, = [item for item in findings if item["rule_id"] == "c-cpp-graph-sensitive-data-in-logs"]
    assert sensitive["cwe"] == ["CWE-532"]


def test_cpp_graph_keeps_query_and_redacted_values_quiet(tmp_path):
    repo, language = _repo(
        tmp_path, ".cpp", "cpp",
        'int main() { write_log(std::getenv("QUERY_STRING")); '
        'const char *secret = std::getenv("API_TOKEN"); secret = "[redacted]"; write_log(secret); return 0; }\n',
        'syslog(LOG_INFO, "value=%s", value);',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-sensitive-data-in-logs" for item in findings)
