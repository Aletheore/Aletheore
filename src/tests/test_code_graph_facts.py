import json
from pathlib import Path

from aletheore.code_graph.build import build_rows
from aletheore.code_graph.facts import FACT_SECTIONS
from aletheore.code_graph.source import evidence_on_index
from aletheore.code_graph.store import SQLiteCodeGraphStore, default_code_graph_path
from aletheore.evidence import scan_repository
from tests.test_code_graph_build import F, graph, mod

SECTIONS = {
    "repository.error_handling": {"checked": True, "truncated": False,
                                  "error_types": [{"name": "Boom", "file": "a.py", "line": 3, "bases": ["Exception"]}],
                                  "raise_sites": [{"file": "a.py", "line": 8, "error_type": "Boom", "function": "f"},
                                                  {"file": "b.py", "line": 2, "error_type": "Boom", "function": ""}],
                                  "handlers": [], "by_error_type": [{"name": "Boom", "defined_in": "a.py", "raised": 2, "caught": 0}]},
    "repository.dead_code": {"unreachable_modules": [{"path": "b.py", "reason": "no other module imports this file"}],
                             "unused_dependencies": [], "entry_points_detected": ["a.py"]},
}


def test_every_item_with_a_path_becomes_a_fact_and_the_rest_stays_in_the_summary():
    r = build_rows([mod("a.py", [F("f", 5, 9)]), mod("b.py")], graph(), SECTIONS)
    kinds = sorted((f.kind, f.path, f.line) for f in r.facts)
    assert kinds == [("repository.dead_code.unreachable_modules", "b.py", 0), ("repository.error_handling.error_types", "a.py", 3),
                     ("repository.error_handling.raise_sites", "a.py", 8), ("repository.error_handling.raise_sites", "b.py", 2)]
    sm = r.fact_summaries["repository.error_handling"]
    assert sm["by_error_type"] == SECTIONS["repository.error_handling"]["by_error_type"] and sm["checked"] is True
    assert r.fact_summaries["repository.dead_code"]["entry_points_detected"] == ["a.py"]


def test_a_fact_inside_a_function_links_to_that_symbol():
    r = build_rows([mod("a.py", [F("f", 5, 9)]), mod("b.py")], graph(), SECTIONS)
    by = {(f.path, f.line): f.symbol_id for f in r.facts}
    assert by[("a.py", 8)] == "a.py::f" and by[("a.py", 3)] is None


def test_scan_round_trips_every_fact_section_exactly(tmp_path: Path):
    (tmp_path / "app.py").write_text(
        "from flask import Flask\napp = Flask(__name__)\n\n\nclass Boom(Exception):\n    pass\n\n\n"
        "@app.route('/x')\ndef x():\n    try:\n        raise Boom()\n    except Boom:\n        return 'e'\n    return 'ok'\n")
    (tmp_path / "unused.py").write_text("def u():\n    return 1\n")
    (tmp_path / "creds.py").write_text("password = 'hunter2hunter2'\n")
    ev = scan_repository(tmp_path, check_vulnerabilities=False, scan_git_history=False, check_licenses=False, map_schema=False,
                         check_static_analysis=False, analyze_architecture=False, check_hotspots=False)
    on = evidence_on_index(ev, tmp_path, sections=True)
    assert on is not ev
    for name in FACT_SECTIONS:
        top, key = name.split(".")
        if key not in ev[top]:
            assert key not in on[top]  # not written by this scan (no git here): not invented
            continue
        assert json.dumps(on[top][key], sort_keys=True) == json.dumps(ev[top][key], sort_keys=True), name
    s = SQLiteCodeGraphStore(default_code_graph_path(tmp_path))
    try:
        assert s.counts()["facts"] > 0
        sym = s.symbols_named("x")[0]
        assert any(f["kind"].endswith("raise_sites") for f in s.facts_for_symbol(sym.id))
    finally:
        s.close()


def test_a_refresh_without_sections_keeps_unchanged_files_facts_and_drops_a_changed_files(tmp_path: Path):
    from aletheore.code_graph.model import GraphMeta

    meta = GraphMeta("2026-12-14T00:00:00+00:00", "abc", "0.11.0", 2)
    st = SQLiteCodeGraphStore(tmp_path / "g.db")
    try:
        st.apply(build_rows([mod("a.py", [F("f", 5, 9)]), mod("b.py")], graph(), SECTIONS), meta)
        facts = st.counts()["facts"]
        assert facts > 0
        st.apply(build_rows([mod("a.py", [F("f", 5, 9)]), mod("b.py")], graph()), meta)
        assert st.counts()["facts"] == facts  # nothing changed, nothing lost
        assert "repository.error_handling" in st.facts_sections()
        st.apply(build_rows([mod("a.py", [F("f", 5, 9), F("g", 20, 22)]), mod("b.py")], graph()), meta)
        assert st.counts()["facts"] < facts  # the changed file's old facts are dropped, not left pointing at replaced symbols
        assert st._conn.execute("SELECT COUNT(*) FROM code_facts WHERE path = 'a.py'").fetchone()[0] == 0
        assert "repository.error_handling" in st.facts_sections()  # the repo-wide summaries stay
        st.apply(build_rows([mod("a.py", [F("f", 5, 9)]), mod("b.py")], graph(), SECTIONS), meta)
        assert st.counts()["facts"] == facts  # handing the sections over again restores the full set
    finally:
        st.close()


def test_a_list_section_and_a_path_keyed_section_round_trip_in_order():
    from aletheore.code_graph.facts import extract, rebuild_sections

    sections = {
        "git.hotspots": [{"path": "b.py", "risk_score": 0.5}, {"path": "a.py", "risk_score": 0.9}],
        "git.file_ownership": {"z.py": [{"email": "x@y", "percent": 1.0}], "a.py": [{"email": "q@y", "percent": 0.5}]},
        "git.high_risk_files": [],
    }
    facts, summaries = extract(sections)
    assert sorted((f.kind, f.path) for f, _ in facts) == [("git.file_ownership", "a.py"), ("git.file_ownership", "z.py"),
                                                           ("git.hotspots", "a.py"), ("git.hotspots", "b.py")]
    back = rebuild_sections(summaries, [(f.kind, f.ordinal, f.data, f.path) for f, _ in facts])
    assert back == sections and list(back["git.file_ownership"]) == ["z.py", "a.py"]  # the scan's order, not sorted
