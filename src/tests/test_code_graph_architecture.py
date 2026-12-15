"""The architecture sections (clusters, cross-cluster edges, layer violations) computed from the code graph index."""
import json
from pathlib import Path

from aletheore.architecture import analyze_architecture, architecture_fingerprint, build_clusters, detect_layer_violations
from aletheore.code_graph.source import architecture_from_index, evidence_on_index
from aletheore.code_graph.store import SQLiteCodeGraphStore, default_code_graph_path
from aletheore.evidence import scan_repository


def _layered(tmp_path: Path) -> Path:
    files = {
        "app/domain/model.py": "from app.infrastructure.db import save\n\n\ndef make():\n    return save()\n",
        "app/domain/rules.py": "from app.domain.model import make\n\n\ndef check():\n    return make()\n",
        "app/services/orders.py": "from app.domain.model import make\nfrom app.domain.rules import check\n\n\ndef order():\n    return make(), check()\n",
        "app/infrastructure/db.py": "def save():\n    return 1\n",
        "app/api/routes.py": "from app.services.orders import order\n\n\ndef route():\n    return order()\n",
        "app/api/views.py": "from app.api.routes import route\n\n\ndef view():\n    return route()\n",
        "tests/test_orders.py": "from app.services.orders import order\n\n\ndef test_order():\n    assert order()\n",
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    return tmp_path


def _scan(repo: Path, analyze: bool = True) -> dict:
    return scan_repository(repo, check_vulnerabilities=False, scan_git_history=False, check_licenses=False, map_endpoints=False,
                           map_schema=False, check_static_analysis=False, analyze_architecture=analyze, check_hotspots=False)


def _stored(repo: Path) -> dict | None:
    st = SQLiteCodeGraphStore(default_code_graph_path(repo), read_only=True)
    try:
        return st.architecture()
    finally:
        st.close()


def test_the_index_stores_the_inputs_and_computes_the_scans_own_sections(tmp_path):
    repo = _layered(tmp_path)
    (repo / ".aletheore.json").write_text(json.dumps({"cluster_resolution": 0.5, "layer_markers": {"services": 1}}))
    ev = _scan(repo)
    arch = ev["architecture"]
    assert arch["layer_violations"]["convention_detected"] and arch["layer_violations"]["violations"]
    stored = _stored(repo)
    assert stored["inputs"] == {"analyzed": True, "resolution": 0.5, "layer_markers": arch["config_applied"]["layer_markers"],
                                "extra_edges": []}
    # nothing about the architecture is stored as a scan section any more
    st = SQLiteCodeGraphStore(default_code_graph_path(repo), read_only=True)
    try:
        assert not [k for k in st.facts_sections() if k.startswith("architecture.")]
    finally:
        st.close()
    on = evidence_on_index(ev, repo, sections=True)
    for key in ("clusters", "cross_cluster_edges", "layer_violations", "config_applied"):
        assert on["architecture"][key] == arch[key], key
    # computed again from the index's edges (no reuse of the scan's sections), the same answer
    dep = on["repository"]["dependency_graph"]
    assert architecture_from_index(dep, stored, use_cache=False) == {k: arch[k] for k in ("clusters", "cross_cluster_edges", "layer_violations")}


def test_the_shared_function_is_what_the_scan_ran_before(tmp_path):
    repo = _layered(tmp_path)
    ev = _scan(repo)
    dep = ev["repository"]["dependency_graph"]
    clusters, cross = build_clusters(dep, resolution=1.0, extra_edges=[])
    assert ev["architecture"]["clusters"] == clusters and ev["architecture"]["cross_cluster_edges"] == cross
    assert ev["architecture"]["layer_violations"] == detect_layer_violations(dep, custom_markers=None)


def test_the_scans_sections_are_reused_only_while_the_fingerprint_matches(tmp_path, monkeypatch):
    repo = _layered(tmp_path)
    ev = _scan(repo)
    stored = _stored(repo)
    dep = evidence_on_index(ev, repo, sections=True)["repository"]["dependency_graph"]
    assert stored["fingerprint"] == architecture_fingerprint(dep, stored["inputs"])
    runs = []
    import aletheore.architecture as architecture

    real = architecture.build_clusters
    monkeypatch.setattr(architecture, "build_clusters", lambda *a, **k: runs.append(1) or real(*a, **k))
    architecture_from_index(dep, stored)
    assert runs == []  # same graph, same inputs: the stored sections, no clustering
    changed = dict(dep, edges=[e for e in dep["edges"] if e != ["app/domain/model.py", "app/infrastructure/db.py"]])
    got = architecture_from_index(changed, stored)
    assert runs == [1] and got == analyze_architecture(changed, stored["inputs"])
    assert not got["layer_violations"]["violations"]  # the one inner-to-outer import is gone


def test_a_scan_without_architecture_analysis_gives_the_skipped_shape_from_the_index(tmp_path):
    repo = _layered(tmp_path)
    ev = _scan(repo, analyze=False)
    assert _stored(repo)["inputs"]["analyzed"] is False
    on = evidence_on_index(ev, repo, sections=True)
    assert on["architecture"] == ev["architecture"]
    assert on["architecture"]["layer_violations"]["checked"] is False and on["architecture"]["clusters"] == []


def test_an_index_without_stored_inputs_leaves_the_evidence_architecture_alone(tmp_path):
    repo = _layered(tmp_path)
    ev = _scan(repo)
    st = SQLiteCodeGraphStore(default_code_graph_path(repo))
    try:
        st._conn.execute("DELETE FROM code_meta WHERE key = 'architecture'")
        st._conn.commit()
    finally:
        st.close()
    poisoned = dict(ev, architecture=dict(ev["architecture"], clusters=[{"id": 99, "modules": [], "internal_edges": 0}]))
    assert evidence_on_index(poisoned, repo, sections=True)["architecture"]["clusters"] == [{"id": 99, "modules": [], "internal_edges": 0}]
