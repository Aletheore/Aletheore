from pathlib import Path

from aletheore.static_analysis import _SCANNERS, _deduplicate_native_rule_candidates
from aletheore.static_analysis.csp_policy_scanner import _weak_directives, check_csp_policies


FIXTURES = Path(__file__).parent / "fixtures" / "semgrep" / "csp"


def _annotated_lines(path: Path, marker: str) -> set[int]:
    return {
        line_number
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if marker in line
    }


def test_native_csp_parser_matches_html_policy_fixtures_without_safe_case_hits(tmp_path):
    assert ("csp_policies", check_csp_policies) in _SCANNERS
    unsafe = tmp_path / "unsafe.html"
    safe = tmp_path / "safe.html"
    unsafe.write_bytes((FIXTURES / "unsafe.html").read_bytes())
    safe.write_bytes((FIXTURES / "safe.html").read_bytes())

    result = check_csp_policies(tmp_path)

    by_path = {item["path"]: item for item in result["findings"]}
    assert {item["line"] for item in result["findings"] if item["path"] == "unsafe.html"} == _annotated_lines(unsafe, "ruleid:")
    assert "safe.html" not in by_path
    assert result["tools_skipped"] == []


def test_native_csp_parser_reports_broad_base_uri_and_accepts_self(tmp_path):
    page = tmp_path / "page.html"
    page.write_text(
        '<meta http-equiv="Content-Security-Policy" content="base-uri *">\n'
        '<meta http-equiv="Content-Security-Policy" content="base-uri \'self\'">\n',
        encoding="utf-8",
    )

    result = check_csp_policies(tmp_path)

    assert [(item["line"], item["weak_directives"]) for item in result["findings"]] == [
        (1, ["base-uri"]),
    ]


def test_meta_csp_ignores_unsupported_frame_ancestors_but_keeps_script_checks(tmp_path):
    page = tmp_path / "page.html"
    page.write_text(
        '<meta http-equiv="Content-Security-Policy" content="frame-ancestors https:">\n'
        '<meta http-equiv="Content-Security-Policy" content="frame-ancestors https:; script-src https:">\n',
        encoding="utf-8",
    )

    result = check_csp_policies(tmp_path)

    assert [(item["line"], item["weak_directives"]) for item in result["findings"]] == [
        (2, ["script-src"]),
    ]


def test_native_csp_fixture_findings_are_marked_as_test_code(tmp_path):
    fixture = tmp_path / "tests" / "fixtures" / "unsafe.html"
    fixture.parent.mkdir(parents=True)
    fixture.write_bytes((FIXTURES / "unsafe.html").read_bytes())

    result = check_csp_policies(tmp_path)

    assert result["findings"]
    assert all(item["test_code"] is True for item in result["findings"])


def test_native_csp_scanner_reads_literal_headers_across_languages_and_config(tmp_path):
    (tmp_path / "app.py").write_text(
        'response.headers["Content-Security-Policy"] = "default-src https:"\n'
        'response.headers["Content-Security-Policy"] = "default-src \'self\'"\n',
        encoding="utf-8",
    )
    (tmp_path / "app.java").write_text(
        'response.setHeader("Content-Security-Policy", "script-src \'unsafe-inline\'");\n',
        encoding="utf-8",
    )
    (tmp_path / "event-handler.ts").write_text(
        'response.setHeader("Content-Security-Policy", "script-src-attr \'unsafe-inline\'; script-src-elem \'self\'");\n',
        encoding="utf-8",
    )
    (tmp_path / "headers.yaml").write_text(
        'Content-Security-Policy: "frame-ancestors https:"\n',
        encoding="utf-8",
    )

    result = check_csp_policies(tmp_path)

    assert [(item["path"], item["line"], item["weak_directives"]) for item in result["findings"]] == [
        ("app.java", 1, ["script-src"]),
        ("app.py", 1, ["default-src"]),
        ("event-handler.ts", 1, ["script-src-attr"]),
        ("headers.yaml", 1, ["frame-ancestors"]),
    ]


def test_native_csp_scanner_analyzes_files_larger_than_one_megabyte(tmp_path):
    oversized = tmp_path / "large.html"
    policy = '<meta http-equiv="Content-Security-Policy" content="script-src https:">'
    oversized.write_text("<html><body>" + ("x" * 1_000_100) + policy + "</body></html>", encoding="utf-8")

    result = check_csp_policies(tmp_path)

    assert oversized.stat().st_size > 1_000_000
    assert [(item["path"], item["weak_directives"]) for item in result["findings"]] == [
        ("large.html", ["script-src"]),
    ]
    assert result["tools_skipped"] == []


def test_csp_parser_respects_script_fallback_and_nonce_hash_exceptions():
    assert _weak_directives("default-src https:") == ["default-src"]
    assert _weak_directives("default-src https:; script-src 'self'") == []
    assert _weak_directives("default-src 'unsafe-inline'; script-src-elem 'self'") == ["default-src"]
    assert _weak_directives("default-src 'self'; script-src-elem 'self'") == []
    assert _weak_directives("script-src 'unsafe-inline' 'nonce-fixed'; object-src 'none'") == ["script-src"]
    assert _weak_directives("script-src 'unsafe-inline' 'nonce-${nonce}'; object-src 'none'") == []
    assert _weak_directives("script-src 'unsafe-inline' 'sha256-abc'; object-src 'none'") == []
    assert _weak_directives("script-src-attr 'unsafe-inline'") == ["script-src-attr"]
    assert _weak_directives("script-src-attr 'unsafe-inline' 'nonce-fixed'") == ["script-src-attr"]
    assert _weak_directives("script-src-attr 'none'; script-src-elem 'self'") == []
    assert _weak_directives("script-src data:") == ["script-src"]
    assert _weak_directives("script-src data:; script-src-elem 'self'") == []
    assert _weak_directives("script-src-elem data:") == ["script-src-elem"]
    assert _weak_directives("default-src data:; script-src-elem 'self'") == []
    assert _weak_directives("img-src data:; script-src 'self'") == []
    assert _weak_directives("frame-ancestors data:") == []
    assert _weak_directives("img-src *; script-src 'self'; frame-ancestors 'none'") == []
    assert _weak_directives("frame-ancestors https:") == ["frame-ancestors"]


def test_csp_parser_intersects_comma_separated_enforced_policies():
    assert _weak_directives("script-src https:, script-src 'self'") == []
    assert _weak_directives("script-src 'unsafe-inline', script-src 'self'") == []
    assert _weak_directives("default-src https:, default-src 'none'") == []
    assert _weak_directives("script-src https:, script-src https:") == ["script-src"]
    assert _weak_directives("script-src 'unsafe-eval', script-src 'unsafe-eval'") == ["script-src"]


def test_csp_parser_intersects_header_fallback_policies():
    assert _weak_directives("script-src https:, default-src 'self'") == []
    assert _weak_directives("default-src https:, script-src-elem 'self'") == ["default-src"]


def test_csp_parser_detects_broad_base_uri_but_respects_restrictive_policy_intersection():
    assert _weak_directives("base-uri *") == ["base-uri"]
    assert _weak_directives("base-uri https:") == ["base-uri"]
    assert _weak_directives("base-uri * , base-uri 'self'") == []
    assert _weak_directives("base-uri 'self'") == []


def test_native_csp_finding_is_used_as_semgrep_corroboration():
    native = {
        "tool": "aletheore_csp_policy",
        "rule_id": "csp-weak-policy",
        "path": "index.html",
        "line": 4,
        "category": "security",
        "cwe": ["CWE-693"],
    }
    semgrep = {**native, "tool": "semgrep"}
    merged = _deduplicate_native_rule_candidates([semgrep, native])
    assert len(merged) == 1
    assert merged[0]["tool"] == "aletheore_csp_policy"
    assert merged[0]["corroborating_evidence"][0]["tool"] == "semgrep"
