from aletheore.change_impact import Seed, coverage_summary, risk_summary, seed_languages


def _call_graph(**overrides):
    section = {"checked": True, "version": 2, "languages": ["python"], "files": [], "edges": [], "truncated": False,
               "stats": {"call_sites": 100, "edges": 70, "external": 10, "unresolved": 20,
                         "by_language": {"python": {"call_sites": 100, "edges": 70, "external": 10, "unresolved": 20}}}}
    section.update(overrides)
    return {"repository": {"call_graph": section}}


def _result(*, callers=0, endpoints=(), untested=(), signatures=(), changed=("a.py",), coverage=None):
    return {"changed": [{"file": f} for f in changed], "callers": {"total_found": callers},
            "endpoints": list(endpoints), "tests": {"untested": list(untested)},
            "signature_changes": list(signatures), "coverage": coverage if coverage is not None else coverage_summary(_call_graph(), ["python"])}


def _tiers(risk):
    return {(r["tier"], r["text"]) for r in risk["reasons"]}


# ---- risk ----
# The level is two calibrated signals (a high-risk file, and callers reached) plus severity floors; everything else is a note.

def _risky(*pairs):
    return {**_call_graph(), "git": {"available": True, "high_risk_files": [{"path": p, "risk_score": sc, "churn_count": 50} for p, sc in pairs]}}


def _kinds(risk):
    return {(r["kind"], r["tier"]) for r in risk["reasons"]}


def test_no_signals_is_low_with_no_reasons_and_the_thresholds_and_provenance_listed():
    risk = risk_summary(_result(), _call_graph())

    assert risk["level"] == "low" and risk["reasons"] == [] and risk["notes"] == [] and risk["file_risk"] is None
    assert risk["thresholds"]["file_risk_medium"] == 0.6 and risk["thresholds"]["file_risk_high"] == 0.9
    assert "fixed again" in risk["calibration"] and "fresh" in risk["calibration"]


def test_the_level_is_the_changed_files_risk_score_banded_at_the_calibrated_cuts():
    def level(score):
        return risk_summary(_result(changed=("a.py",)), _risky(("a.py", score)))["level"]

    assert [level(0.59), level(0.6), level(0.89), level(0.9)] == ["low", "medium", "medium", "high"]


def test_the_raw_score_and_its_file_are_reported_whatever_the_level():
    low = risk_summary(_result(changed=("a.py", "b.py")), _risky(("a.py", 0.2), ("b.py", 0.45)))
    high = risk_summary(_result(changed=("a.py",)), _risky(("a.py", 0.95)))

    assert low["level"] == "low" and low["file_risk"] == {"file": "b.py", "score": 0.45}
    assert high["file_risk"] == {"file": "a.py", "score": 0.95}
    assert any("a.py" in r["text"] and "0.95" in r["text"] and r["kind"] == "attention" for r in high["reasons"])


def test_a_file_the_scan_has_no_score_for_does_not_count():
    risk = risk_summary(_result(changed=("a.py",)), _risky(("other.py", 0.99)))

    assert risk["level"] == "low" and risk["file_risk"] is None


def test_the_risk_score_is_read_from_the_hotspot_list_too_and_the_highest_wins():
    evidence = {**_call_graph(), "git": {"available": True, "hotspots": [{"path": "a.py", "churn_count": 90, "risk_score": 0.9}],
                                         "high_risk_files": [{"path": "a.py", "risk_score": 0.6, "churn_count": 90}]}}

    assert risk_summary(_result(changed=("a.py",)), evidence)["level"] == "high"


def test_callers_reached_do_not_move_the_level_below_the_severity_floors():
    for callers in (0, 3, 20):
        assert risk_summary(_result(callers=callers), _call_graph())["level"] == "low"


def test_a_very_wide_reach_raises_the_level_by_severity():
    wide = risk_summary(_result(callers=101), _call_graph())
    big = risk_summary(_result(callers=25), _call_graph())

    assert wide["level"] == "high" and ("severity", "high") in _kinds(wide)
    assert big["level"] == "medium" and ("severity", "medium") in _kinds(big)


def test_an_incompatible_signature_change_is_a_high_severity_floor_even_with_no_callers():
    risk = risk_summary(_result(signatures=[{"file": "a.py", "function": "f"}]), _call_graph())

    assert risk["level"] == "high" and ("severity", "high") in _kinds(risk) and any("signature" in r["text"] for r in risk["reasons"])


def test_an_endpoint_with_observed_traffic_is_a_high_severity_floor_and_one_without_is_not():
    seen = {"handler": "get", "method": "GET", "path": "/x", "observed_traffic": {"observed": True, "spans": 5}}
    unseen = {"handler": "get", "observed_traffic": {"observed": False, "spans": 0}}

    assert risk_summary(_result(endpoints=[seen]), _call_graph())["level"] == "high"
    assert risk_summary(_result(endpoints=[unseen, {"handler": "x", "observed_traffic": None}]), _call_graph())["level"] == "low"


def test_the_level_is_the_higher_of_the_file_band_and_the_severity_floor():
    only_file = risk_summary(_result(changed=("a.py",), callers=25), _risky(("a.py", 0.65)))  # file medium, severity medium
    both = risk_summary(_result(changed=("a.py",), signatures=[{"file": "a.py", "function": "f"}]), _risky(("a.py", 0.65)))  # file medium, severity high
    hot = risk_summary(_result(changed=("a.py",), callers=25), _risky(("a.py", 0.95)))  # file high beats severity medium

    assert (only_file["level"], both["level"], hot["level"]) == ("medium", "high", "high")


def test_signals_with_no_calibrated_signal_are_notes_and_never_move_the_level():
    thin = _call_graph(stats={"call_sites": 100, "edges": 20, "external": 0, "unresolved": 80,
                              "by_language": {"python": {"call_sites": 100, "edges": 20, "external": 0, "unresolved": 80}}})
    risk = risk_summary(_result(untested=[{"file": "a.py", "symbol": "f", "kind": "changed"}], coverage=coverage_summary(thin, ["python"])), thin)

    assert risk["level"] == "low" and risk["reasons"] == []
    assert any("no test" in n for n in risk["notes"]) and any("call graph coverage is thin" in n and "see limits" in n for n in risk["notes"])
    assert not any("only 20%" in n for n in risk["notes"])  # the warning itself lives in limits, once


def test_an_unavailable_call_graph_is_a_note_and_the_level_rests_on_the_file_alone():
    evidence = {"repository": {"call_graph": {"checked": False, "reason": "skipped"}}, "git": {"high_risk_files": [{"path": "a.py", "risk_score": 0.7, "churn_count": 9}]}}
    coverage = coverage_summary(evidence, ["python"])

    unrelated = risk_summary(_result(coverage=coverage, changed=("other.py",)), evidence)
    risky_file = risk_summary(_result(coverage=coverage, changed=("a.py",)), evidence)

    assert unrelated["level"] == "low" and any("call graph is not available" in n for n in unrelated["notes"])
    assert risky_file["level"] == "medium"  # the file signal still counts


# ---- coverage ----

def test_coverage_reports_rates_per_language_the_change_involves():
    coverage = coverage_summary(_call_graph(), ["python"])

    assert coverage["call_graph_available"] is True
    assert (coverage["edges"], coverage["unresolved"], coverage["external"]) == (70, 20, 10)
    assert coverage["by_language"]["python"]["resolved_rate"] == 0.78  # (100 - 10 - 20) / (100 - 10)
    assert coverage["warnings"] == []


def test_a_low_resolved_rate_adds_a_warning_naming_the_language():
    thin = _call_graph(stats={"call_sites": 100, "edges": 20, "external": 0, "unresolved": 80,
                              "by_language": {"python": {"call_sites": 100, "edges": 20, "external": 0, "unresolved": 80}}})

    warnings = coverage_summary(thin, ["python"])["warnings"]

    assert any("python" in w and "20%" in w for w in warnings)


def test_failed_languages_and_truncation_warn():
    evidence = _call_graph(truncated=True, failed_languages=["go"])

    warnings = coverage_summary(evidence, ["python", "go"])["warnings"]

    assert any("150,000" in w or "cap" in w for w in warnings) and any("go" in w and "failed" in w for w in warnings)


def test_a_missing_call_graph_reports_unavailable_not_zero_edges():
    for evidence in ({}, {"repository": {}}, {"repository": {"call_graph": {"checked": False, "reason": "skipped (ALETHEORE_NO_CALL_GRAPH)"}}}):
        coverage = coverage_summary(evidence, ["python"])

        assert coverage["call_graph_available"] is False
        assert coverage["edges"] is None
        assert any("not computed" in w or "not available" in w for w in coverage["warnings"])


def test_a_scan_without_per_language_stats_says_to_rescan():
    old = _call_graph(stats={"call_sites": 10, "edges": 8, "external": 0, "unresolved": 2})

    coverage = coverage_summary(old, ["python"])

    assert coverage["by_language"] == {} and any("rescan" in w for w in coverage["warnings"])


def test_a_language_with_no_call_sites_has_no_rate_and_no_warning():
    evidence = _call_graph(stats={"call_sites": 0, "edges": 0, "external": 0, "unresolved": 0,
                                  "by_language": {"python": {"call_sites": 0, "edges": 0, "external": 0, "unresolved": 0}}})

    coverage = coverage_summary(evidence, ["python"])

    assert coverage["by_language"]["python"]["resolved_rate"] is None and coverage["warnings"] == []


def test_seed_languages_maps_files_to_extractor_languages():
    seeds = [Seed("a.py", "f", "f", "symbol", None), Seed("web/app.tsx", None, None, "file", None), Seed("b.js", None, None, "file", None),
             Seed("README.md", None, None, "file", None), Seed("m.go", None, None, "new_code", None)]

    assert seed_languages(seeds) == ["python", "typescript", "go"]


# ---- a coverage warning is read once ----

def test_the_thin_coverage_note_points_to_limits_instead_of_repeating_the_warning():
    thin = _call_graph(stats={"call_sites": 100, "edges": 20, "external": 0, "unresolved": 80,
                              "by_language": {"python": {"call_sites": 100, "edges": 20, "external": 0, "unresolved": 80}}})
    coverage = coverage_summary(thin, ["python"])

    risk = risk_summary(_result(coverage=coverage), thin)

    [note] = [n for n in risk["notes"] if "call graph" in n]
    assert coverage["warnings"][0] not in note and "only 20%" not in note and "limits" in note


# ---- change size (a separate signal: a later fix rewriting this change's own lines) ----

def test_the_change_size_is_banded_with_its_measured_rate_and_never_moves_the_level():
    def size(lines):
        result = {**_result(), "lines_added": lines}
        risk = risk_summary(result, _call_graph())
        return risk["level"], risk["change_size"]

    assert size(4) == ("low", {"lines_added": 4, "band": "small", "later_traced_fix_rate": 0.046})
    assert size(5)[1]["band"] == "medium" and size(5)[1]["later_traced_fix_rate"] == 0.105
    assert size(29)[1]["band"] == "medium"
    assert size(30) == ("low", {"lines_added": 30, "band": "large", "later_traced_fix_rate": 0.172})  # a large change alone leaves the level low


def test_a_target_with_no_diff_has_no_change_size():
    assert risk_summary(_result(), _call_graph())["change_size"] is None
    assert risk_summary({**_result(), "lines_added": None}, _call_graph())["change_size"] is None


def test_the_calibration_text_names_both_outcomes_and_their_separate_signals():
    from aletheore.change_impact import RISK_CALIBRATION

    assert "traced" in RISK_CALIBRATION and "lines added" in RISK_CALIBRATION
