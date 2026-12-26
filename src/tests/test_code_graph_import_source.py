import json

from aletheore.code_graph.source import evidence_on_index
from aletheore.code_graph.store import default_code_graph_path
from tests.test_code_graph_scan import make, scan


def test_evidence_on_index_carries_the_same_imports(tmp_path):
    repo = make(tmp_path)
    ev = scan(repo)
    on = evidence_on_index(ev, repo)
    assert on is not ev
    assert json.dumps(on["repository"]["modules"], sort_keys=True) == json.dumps(ev["repository"]["modules"], sort_keys=True)
    assert on["repository"]["dependency_graph"] == ev["repository"]["dependency_graph"]


def test_index_imports_win_over_the_file_when_they_differ_proof_of_source(tmp_path):
    repo = make(tmp_path)
    ev = scan(repo)
    tampered = json.loads(json.dumps(ev))
    for m in tampered["repository"]["modules"]:
        m["imports"], m["imported_by"] = [], []
    on = evidence_on_index(tampered, repo)
    assert any(m["imports"] for m in on["repository"]["modules"])


def test_another_scans_index_or_missing_index_leaves_the_evidence_alone(tmp_path):
    repo = make(tmp_path)
    ev = scan(repo)
    assert evidence_on_index(dict(ev, scanned_at="2000-01-01T00:00:00+00:00"), repo) is not None
    stale = dict(ev, scanned_at="2000-01-01T00:00:00+00:00")
    assert evidence_on_index(stale, repo) is stale
    default_code_graph_path(repo).unlink()
    assert evidence_on_index(ev, repo) is ev


def test_call_section_from_the_index_equals_the_evidence_section(tmp_path):
    repo = make(tmp_path)
    ev = scan(repo)
    on = evidence_on_index(ev, repo, calls=True)
    assert on["repository"]["call_graph"] == ev["repository"]["call_graph"]
    assert evidence_on_index(ev, repo)["repository"]["call_graph"] is ev["repository"]["call_graph"]


def test_call_section_is_whole_past_the_air_json_cap(tmp_path, monkeypatch):
    from aletheore.call_edges import store as call_store

    repo = make(tmp_path)
    monkeypatch.setattr(call_store, "MAX_STORED_EDGES", 2)
    ev = scan(repo)
    on = evidence_on_index(ev, repo, calls=True)
    cg = on["repository"]["call_graph"]
    assert ev["repository"]["call_graph"]["truncated"] is True and len(ev["repository"]["call_graph"]["edges"]) == 2
    assert cg["truncated"] is False and len(cg["edges"]) == cg["stats"]["edges"] > 2
