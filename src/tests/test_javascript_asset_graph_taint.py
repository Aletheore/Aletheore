"""Native graph taint remains active for browser JavaScript asset files."""

from aletheore.call_edges import build_call_graph
from aletheore.static_analysis.graph_taint_javascript import find_javascript_graph_sql_candidates


def test_javascript_graph_keeps_browser_xss_coverage_for_asset_files(tmp_path):
    assets = tmp_path / "web" / "assets" / "js"
    assets.mkdir(parents=True)
    (assets / "app.js").write_text(
        'const { render } = require("./render");\n'
        'function onLoad() { render(window.location.search); }\n',
        encoding="utf-8",
    )
    (assets / "render.js").write_text(
        'function render(value) { document.getElementById("out").innerHTML = value; }\n'
        'module.exports = { render };\n',
        encoding="utf-8",
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["javascript"]), [],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-reflected-xss"
    assert finding["flow_source"]["file"] == "web/assets/js/app.js"
    assert finding["path"] == "web/assets/js/render.js"


def test_javascript_graph_keeps_browser_redos_coverage_for_asset_files(tmp_path):
    assets = tmp_path / "web" / "assets" / "js"
    assets.mkdir(parents=True)
    (assets / "app.js").write_text(
        'const { check } = require("./validation");\n'
        'function onLoad() { check(window.location.search); }\n',
        encoding="utf-8",
    )
    (assets / "validation.js").write_text(
        'function check(value) { return /(a+)+$/.test(value); }\n'
        'module.exports = { check };\n',
        encoding="utf-8",
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["javascript"]), [],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-redos"
    assert finding["flow_source"]["file"] == "web/assets/js/app.js"
    assert finding["path"] == "web/assets/js/validation.js"
