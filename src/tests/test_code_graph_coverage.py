"""A scan section nobody decided about must fail here, so the index and the evidence cannot drift apart unnoticed."""
from aletheore.code_graph.coverage import EVIDENCE_COVERAGE, UNDECIDED
from tests.test_code_graph_scan import make, scan


def _sections(ev: dict) -> set[str]:
    out = set()
    for top, val in ev.items():
        if top in ("repository", "security", "architecture", "git") and isinstance(val, dict):
            out |= {f"{top}.{k}" for k in val}
        else:
            out.add(top)
    return out


def test_every_scan_section_has_a_decision(tmp_path):
    ev = scan(make(tmp_path))
    missing = sorted(s for s in _sections(ev) if s not in EVIDENCE_COVERAGE)
    assert not missing, f"decide for each in code_graph/coverage.py (in the index, or not yet with a step): {missing}"


def test_register_has_no_stale_entries_and_every_status_is_valid(tmp_path):
    ev = scan(make(tmp_path))
    present = _sections(ev)
    stale = sorted(s for s in EVIDENCE_COVERAGE if s not in present and not EVIDENCE_COVERAGE[s].get("optional"))
    assert not stale, f"entries for sections a scan no longer writes: {stale}"
    for name, entry in EVIDENCE_COVERAGE.items():
        assert entry["status"] in ("in-index", "partly", "not-yet", "not-graph"), name
        if entry["status"] in ("partly", "not-yet"):
            assert entry.get("step"), f"{name} says not yet but names no step in TRACKER.md"
    assert UNDECIDED == []
