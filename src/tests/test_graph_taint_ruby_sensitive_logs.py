from aletheore.call_edges import build_call_graph
from aletheore.scanner.graph import build_module_graph
from aletheore.static_analysis import annotate_route_reachable_findings
from aletheore.static_analysis.graph_taint_ruby import find_ruby_graph_sql_candidates


def _repo(tmp_path, handler, helper):
    (tmp_path / "controller.rb").write_text(handler, encoding="utf-8")
    (tmp_path / "helper.rb").write_text(helper, encoding="utf-8")
    return tmp_path


def _endpoint():
    return [{
        "file": "controller.rb", "handler": "Controller.handler", "path": "/login", "framework": "rails",
    }]


def test_ruby_graph_tracks_sensitive_request_field_to_cross_file_logger_and_cli(tmp_path):
    repo = _repo(
        tmp_path,
        "class Controller\n  def handler\n    Helper.write(params[:password])\n  end\nend\n",
        "class Helper\n  def self.write(value)\n    logger.error(value)\n  end\nend\n",
    )
    modules, _module_graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, _endpoint(), repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [
        item for item in evidence["findings"]
        if item["rule_id"] == "ruby-graph-sensitive-data-in-logs"
    ]
    path, = [
        item for item in evidence["dataflow_paths"]
        if item["rule_id"] == "ruby-graph-sensitive-data-in-logs"
    ]
    assert finding["cwe"] == ["CWE-532"]
    assert finding["confidence"] == "LOW" and finding["hint"] is True
    assert path["category"] == "request-input-to-sensitive-data-in-logs"
    assert path["source"]["file"] == "controller.rb"
    assert path["sink"]["file"] == "helper.rb"
    assert path["hops"]


def test_ruby_graph_tracks_full_request_body_to_logger(tmp_path):
    repo = _repo(
        tmp_path,
        "class Controller\n  def self.handler(request)\n    Helper.write(request.raw_post)\n  end\nend\n",
        "class Helper\n  def self.write(value)\n    logger.error(value)\n  end\nend\n",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]), _endpoint(),
    )

    assert skipped == []
    assert any(item["rule_id"] == "ruby-graph-sensitive-data-in-logs" for item in findings)


def test_ruby_graph_keeps_ordinary_search_and_redacted_credentials_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        "class Controller\n  def self.handler\n"
        "    Helper.write(params[:search])\n"
        "    token = params[:token]\n    token = '[redacted]'\n    Helper.write(token)\n"
        "  end\nend\n",
        "class Helper\n  def self.write(value)\n    logger.error(value)\n  end\nend\n",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]), _endpoint(),
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-sensitive-data-in-logs" for item in findings)
