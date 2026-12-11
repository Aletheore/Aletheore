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

def test_no_reasons_is_low_and_still_lists_the_thresholds():
    risk = risk_summary(_result(), _call_graph())

    assert risk["level"] == "low" and risk["reasons"] == []
    assert risk["thresholds"]["callers_medium"] == 20 and risk["thresholds"]["callers_high"] == 100


def test_many_callers_is_medium_then_high():
    assert risk_summary(_result(callers=20), _call_graph())["level"] == "low"
    medium = risk_summary(_result(callers=21), _call_graph())
    high = risk_summary(_result(callers=101), _call_graph())

    assert medium["level"] == "medium" and any("21 callers" in r["text"] for r in medium["reasons"])
    assert high["level"] == "high"


def test_an_incompatible_signature_change_is_high():
    risk = risk_summary(_result(signatures=[{"file": "a.py", "function": "f"}]), _call_graph())

    assert risk["level"] == "high" and any("signature" in r["text"] for r in risk["reasons"])


def test_an_endpoint_with_observed_traffic_is_high_and_one_without_is_not():
    seen = {"handler": "get", "observed_traffic": {"observed": True, "spans": 5}}
    unseen = {"handler": "get", "observed_traffic": {"observed": False, "spans": 0}}
    none = {"handler": "get", "observed_traffic": None}

    assert risk_summary(_result(endpoints=[seen]), _call_graph())["level"] == "high"
    assert risk_summary(_result(endpoints=[unseen, none]), _call_graph())["level"] == "low"


def test_an_untested_symbol_is_medium():
    risk = risk_summary(_result(untested=[{"file": "a.py", "symbol": "f", "kind": "changed"}]), _call_graph())

    assert risk["level"] == "medium" and any("no test" in r["text"] for r in risk["reasons"])


def test_a_changed_file_in_git_hotspots_is_medium():
    evidence = {**_call_graph(), "git": {"available": True, "hotspots": [{"path": "a.py", "churn_count": 40, "risk_score": 9}]}}

    risk = risk_summary(_result(), evidence)

    assert risk["level"] == "medium" and any("hotspot" in r["text"] for r in risk["reasons"])


def test_the_level_is_the_highest_tier_among_the_reasons():
    risk = risk_summary(_result(callers=30, signatures=[{"file": "a.py", "function": "f"}]), _call_graph())

    assert risk["level"] == "high" and {r["tier"] for r in risk["reasons"]} == {"medium", "high"}


def test_thin_call_graph_coverage_is_a_medium_reason():
    thin = _call_graph(stats={"call_sites": 100, "edges": 20, "external": 0, "unresolved": 80,
                              "by_language": {"python": {"call_sites": 100, "edges": 20, "external": 0, "unresolved": 80}}})
    coverage = coverage_summary(thin, ["python"])

    risk = risk_summary(_result(coverage=coverage), thin)

    assert risk["level"] == "medium" and any("call graph" in r["text"] for r in risk["reasons"])


def test_an_unavailable_call_graph_is_a_medium_reason_not_a_clean_result():
    evidence = {"repository": {"call_graph": {"checked": False, "reason": "skipped"}}}

    risk = risk_summary(_result(coverage=coverage_summary(evidence, ["python"])), evidence)

    assert risk["level"] == "medium"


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

def test_the_thin_coverage_risk_reason_points_to_limits_instead_of_repeating_the_warning():
    thin = _call_graph(stats={"call_sites": 100, "edges": 20, "external": 0, "unresolved": 80,
                              "by_language": {"python": {"call_sites": 100, "edges": 20, "external": 0, "unresolved": 80}}})
    coverage = coverage_summary(thin, ["python"])
    warning = coverage["warnings"][0]

    risk = risk_summary(_result(coverage=coverage), thin)

    [reason] = [r for r in risk["reasons"] if "call graph" in r["text"]]
    assert warning not in reason["text"] and "only 20%" not in reason["text"]
    assert "limits" in reason["text"]
