import json
from pathlib import Path

from aletheore.code_graph.build import build_rows
from aletheore.code_graph.facts import FACT_SECTIONS, WHOLE_SECTIONS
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
    (tmp_path / "db" / "migrations").mkdir(parents=True)
    (tmp_path / "db" / "migrations" / "001_init.sql").write_text("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT);\nCREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id));\n")
    (tmp_path / "creds.py").write_text("password = 'hunter2hunter2'\n")
    ev = scan_repository(tmp_path, check_vulnerabilities=False, scan_git_history=False, check_licenses=False, map_schema=True,
                         check_static_analysis=False, analyze_architecture=False, check_hotspots=False)
    on = evidence_on_index(ev, tmp_path, sections=True)
    assert on is not ev
    for name in (*FACT_SECTIONS, *WHOLE_SECTIONS):
        top, key = name.split(".")
        if key not in ev[top]:
            assert key not in on[top]  # not written by this scan (no git here): not invented
            continue
        assert json.dumps(on[top][key], sort_keys=True) == json.dumps(ev[top][key], sort_keys=True), name
    s = SQLiteCodeGraphStore(default_code_graph_path(tmp_path))
    try:
        assert ev["repository"]["database"]["schema"]["tables"], "the test repo must produce schema tables"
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


def test_whole_sections_are_stored_as_the_scan_wrote_them_and_replaced_on_the_next_scan(tmp_path):
    from aletheore.code_graph.facts import whole_sections

    secs = {"repository.infrastructure": {"docker_compose_services": [{"name": "web"}]}, "repository.environment_variables": [{"name": "A"}],
            "security.dependency_licenses": None, "architecture.clusters": [{"id": 0}]}
    # the architecture sections are computed from the index's own edges, never stored whole
    assert whole_sections(secs) == {"repository.infrastructure": secs["repository.infrastructure"],
                                    "repository.environment_variables": [{"name": "A"}]}
    st = SQLiteCodeGraphStore(tmp_path / "g.db")
    rows = build_rows([mod("a.py", [F("f", 1, 2)])], graph(), secs)
    from tests.test_code_graph_queries import META

    st.apply(rows, META)
    assert st.facts_sections()["repository.environment_variables"] == [{"name": "A"}]
    st.apply(build_rows([mod("a.py", [F("f", 1, 2)])], graph(), {"repository.environment_variables": [{"name": "B"}]}), META)
    got = st.facts_sections()
    assert got["repository.environment_variables"] == [{"name": "B"}] and "repository.infrastructure" not in got


def test_extract_rejects_boolean_line_numbers():
    from aletheore.code_graph.facts import extract

    sections = {
        "git.hotspots": [{"path": "a.py", "line": True}],
        "repository.error_handling": {
            "raise_sites": [{"file": "b.py", "line": True, "error_type": "Boom"}],
        },
    }
    facts, _ = extract(sections)
    lines = {f.path: f.line for f, _ in facts}
    assert lines == {"a.py": 0, "b.py": 0}
