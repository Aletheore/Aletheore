"""`--json` on dependents, tests-for, usages, cycles, healthcheck, locate and verify.

Two things are pinned here: the flag prints the structured answer the text report renders from, and
the text mode is unchanged by its presence (the report functions keep their own renderer).
"""

import http.server
import json
import threading
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from aletheore.cli import app
from aletheore.code_locator import locate_data, locate_result
from aletheore.cycles import cycles_data, cycles_report
from aletheore.dependents import dependents_data as dep_data, dependents_report as dep_report
from aletheore.evidence import EVIDENCE_VERSION
from aletheore.tests_for import tests_for_data as tf_data, tests_for_report as tf_report
from aletheore.usages import usages_data as us_data, usages_report as us_report
from tests.air_fixtures import minimal_air_evidence


def _ev(graph: dict[str, list[str]], unparseable: int = 0) -> dict:
    return {
        "scanned_at": "2999-01-01T00:00:00+00:00",
        "repository": {
            "modules": [{"path": p, "language": "python", "imported_by": by, "imports": []} for p, by in graph.items()],
            "unparseable_files": ["x"] * unparseable,
        },
    }


# a <- b <- c <- d ; a <- e
GRAPH = {"a.py": ["b.py", "e.py"], "b.py": ["c.py"], "c.py": ["d.py"], "d.py": [], "e.py": []}


def _invoke(*args: str, evidence: dict):
    with patch("aletheore.cli.load_evidence", return_value=evidence):
        return CliRunner().invoke(app, list(args))


def test_dependents_json_is_the_data_the_text_report_renders(tmp_path: Path):
    ev = _ev(GRAPH, unparseable=2)
    res = _invoke("dependents", "a.py", str(tmp_path), "--exclude", "d.py", "--json", evidence=ev)
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload == dep_data(ev, tmp_path, "a.py", ["d.py"])
    assert payload["target"] == "a.py" and payload["unit"] == "file"
    assert payload["dependents"] == ["b.py", "c.py", "e.py"]
    assert payload["count"] == 3 and payload["left_out"] == 1
    assert payload["direct"] == ["b.py", "e.py"] and payload["transitive_only"] == 2
    assert payload["coverage"]["language"] == "python" and payload["coverage"]["unparseable"] == 2


def test_dependents_json_packages_mode_groups_by_directory(tmp_path: Path):
    ev = _ev({"pkg/a.py": ["pkg/b.py", "other/x.py"], "pkg/b.py": [], "other/x.py": []})
    payload = json.loads(_invoke("dependents", "pkg/a.py", str(tmp_path), "--packages", "--json", evidence=ev).output)
    assert payload["packages"] == ["other", "pkg"] and payload["dependents"] == [] and payload["count"] == 2


def test_tests_for_json_keeps_the_two_confidence_tiers(tmp_path: Path):
    ev = _ev({"pkg/a.py": ["test_a.py", "helper.py"], "test_a.py": [], "helper.py": []})
    payload = json.loads(_invoke("tests-for", "pkg/a.py", str(tmp_path), "--json", evidence=ev).output)
    assert payload == tf_data(ev, tmp_path, "pkg/a.py")
    assert payload["likely"] == ["test_a.py"] and payload["transitive_only"] == []
    assert payload["signals"]["direct_imports"] == 1 and payload["all"] == ["test_a.py"]


def test_usages_json_lists_definitions_and_hits(tmp_path: Path):
    (tmp_path / "mod.py").write_text("def helper():\n    return 1\n")
    (tmp_path / "use.py").write_text("value = helper()\n")
    ev = {
        "scanned_at": "2999-01-01T00:00:00+00:00",
        "repository": {
            "modules": [
                {
                    "path": "mod.py",
                    "language": "python",
                    "imported_by": [],
                    "symbols": {"functions": [{"name": "helper", "start_line": 1, "end_line": 2}]},
                },
                {"path": "use.py", "language": "python", "imported_by": []},
            ],
            "unparseable_files": [],
        },
    }
    payload = json.loads(_invoke("usages", "helper", str(tmp_path), "--json", evidence=ev).output)
    assert payload == us_data(ev, tmp_path, "helper")
    assert payload["definitions"] == [{"path": "mod.py", "line": 1, "kind": "function"}]
    assert payload["usages"] == [{"path": "use.py", "line": 1, "text": "value = helper()"}]
    assert payload["total"] == 1 and payload["truncated"] == 0 and payload["search"] == "evidence"


def test_json_flag_does_not_change_the_text_report(tmp_path: Path):
    ev = _ev(GRAPH)
    plain = _invoke("dependents", "a.py", str(tmp_path), evidence=ev)
    assert plain.exit_code == 0
    assert plain.output.strip() == dep_report(ev, tmp_path, "a.py")
    assert tf_report(ev, tmp_path, "a.py").startswith("No test file imports a.py")
    assert "No test file imports a.py" in _invoke("tests-for", "a.py", str(tmp_path), evidence=ev).output


def test_json_error_still_exits_nonzero_without_payload(tmp_path: Path):
    res = _invoke("dependents", "nope.py", str(tmp_path), "--json", evidence=_ev(GRAPH))
    assert res.exit_code == 1 and "error:" in res.output and not res.output.strip().startswith("{")
    res = _invoke("usages", "nope", str(tmp_path), "--json", evidence=_ev(GRAPH))
    assert res.exit_code == 1 and "error:" in res.output


def _cycle_ev(scanned_at: str = "2999-01-01T00:00:00+00:00") -> dict:
    mods = {"pkg/a.py": ["pkg/b.py"], "pkg/b.py": ["other/c.py"], "other/c.py": ["pkg/a.py"], "pkg/d.py": []}
    return {
        "scanned_at": scanned_at,
        "repository": {"modules": [{"path": p, "language": "python", "imports": i} for p, i in mods.items()]},
    }


def test_cycles_json_is_the_data_the_text_report_describes(tmp_path: Path):
    ev = _cycle_ev()
    res = _invoke("cycles", str(tmp_path), "--json", evidence=ev)
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload == cycles_data(ev, tmp_path)
    assert payload["cycles"] == [["other/c.py", "pkg/a.py", "pkg/b.py"]] and payload["count"] == 1
    assert payload["count"] == len(payload["cycles"]) + payload["truncated"] and "repo_count" not in payload
    assert payload["example_chains"] == [["other/c.py", "pkg/a.py", "pkg/b.py", "other/c.py"]]
    text = cycles_report(ev, tmp_path)
    assert ", ".join(payload["cycles"][0]) in text
    assert " -> ".join(payload["example_chains"][0]) in text
    assert f"{payload['coverage']['modules']} modules considered" in text


def test_cycles_json_without_a_cycle_is_empty_not_an_error(tmp_path: Path):
    ev = _ev({"a.py": [], "b.py": []})
    for m in ev["repository"]["modules"]:
        m["imports"] = []
    res = _invoke("cycles", str(tmp_path), "--json", evidence=ev)
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload["cycles"] == [] and payload["example_chains"] == [] and payload["count"] == 0
    assert payload["count"] == len(payload["cycles"]) + payload["truncated"]
    assert payload["freshness"] == "fresh" and "No circular import" in cycles_report(ev, tmp_path)


def test_cycles_json_carries_coverage_and_staleness(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("x")
    payload = json.loads(_invoke("cycles", str(tmp_path), "--json", evidence=_cycle_ev("2000-01-01T00:00:00+00:00")).output)
    assert payload["freshness"] == "stale" and "pkg/a.py" in payload["changed_since_scan"]
    assert payload["coverage"]["static_imports_only"] is True and payload["coverage"]["not_tracked"]
    ev = _cycle_ev()
    del ev["scanned_at"]
    payload = json.loads(_invoke("cycles", str(tmp_path), "--json", evidence=ev).output)
    assert payload["freshness"] == "unknown" and payload["changed_since_scan"] is None


def test_cycles_json_honours_scope_flags(tmp_path: Path):
    ev = _cycle_ev()
    payload = json.loads(_invoke("cycles", str(tmp_path), "--under", "pkg", "--json", evidence=ev).output)
    assert payload["in_scope"] == ["pkg/a.py", "pkg/b.py"]
    assert payload["cycles"] == [["other/c.py", "pkg/a.py", "pkg/b.py"]]
    assert payload["count"] == len(payload["cycles"]) + payload["truncated"] == 1 and payload["repo_count"] == 1
    out = json.loads(_invoke("cycles", str(tmp_path), "--exclude", "pkg", "--exclude", "other", "--json", evidence=ev).output)
    assert out["cycles"] == [] and out["count"] == 0 and out["truncated"] == 0 and out["repo_count"] == 1


def test_cycles_json_counts_groups_past_the_display_cap(tmp_path: Path, monkeypatch):
    import aletheore.cycles as cycles_mod

    monkeypatch.setattr(cycles_mod, "CYCLES_MAX_GROUPS", 1)
    mods = {"a.py": ["b.py"], "b.py": ["a.py"], "c.py": ["d.py"], "d.py": ["c.py"]}
    ev = {
        "scanned_at": "2999-01-01T00:00:00+00:00",
        "repository": {"modules": [{"path": p, "language": "python", "imports": i} for p, i in mods.items()]},
    }
    payload = json.loads(_invoke("cycles", str(tmp_path), "--json", evidence=ev).output)
    assert payload["count"] == 2 and len(payload["cycles"]) == 1 and payload["truncated"] == 1
    assert payload["count"] == len(payload["cycles"]) + payload["truncated"]
    assert "2 circular dependency group(s) found (showing first 1)" in cycles_mod.cycles_report(ev, tmp_path)


def test_cycles_text_output_is_unchanged_by_the_json_option(tmp_path: Path):
    ev = _cycle_ev()
    plain = _invoke("cycles", str(tmp_path), evidence=ev)
    assert plain.exit_code == 0 and plain.output.strip() == cycles_report(ev, tmp_path)


def _locate_ev(tmp_path: Path, body_lines: int = 1, scanned_at: str = "2999-01-01T00:00:00+00:00") -> dict:
    (tmp_path / "mod.py").write_text("def helper():\n" + "    x = 1\n" * body_lines)
    function = {"name": "helper", "start_line": 1, "end_line": body_lines + 1}
    return {
        "scanned_at": scanned_at,
        "repository": {"modules": [{"path": "mod.py", "language": "python", "symbols": {"functions": [function]}}]},
    }


def test_locate_json_lists_the_matches_the_text_report_shows(tmp_path: Path):
    ev = _locate_ev(tmp_path)
    res = _invoke("locate", "helper", str(tmp_path), "--json", evidence=ev)
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload == locate_data(ev, tmp_path, "helper")
    assert payload["matches"] == [
        {
            "path": "mod.py",
            "name": "helper",
            "kind": "function",
            "start_line": 1,
            "end_line": 2,
            "source": "def helper():\n    x = 1",
            "lines_omitted": 0,
        }
    ]
    assert payload["truncated"] is False and payload["changed_since_scan"] == []
    assert "mod.py::helper L1-2\ndef helper():\n    x = 1" == locate_result(ev, tmp_path, "helper")[0]


def test_locate_json_without_a_match_is_empty_and_exits_nonzero(tmp_path: Path):
    res = _invoke("locate", "nope", str(tmp_path), "--json", evidence=_locate_ev(tmp_path))
    assert res.exit_code == 1
    assert json.loads(res.output) == {"query": "nope", "matches": [], "truncated": False, "changed_since_scan": []}


def test_locate_json_says_when_source_is_cut_or_stale(tmp_path: Path):
    ev = _locate_ev(tmp_path, body_lines=49, scanned_at="2000-01-01T00:00:00+00:00")
    payload = json.loads(_invoke("locate", "helper", str(tmp_path), "--json", evidence=ev).output)
    assert payload["matches"][0]["lines_omitted"] == 10
    assert len(payload["matches"][0]["source"].splitlines()) == 40
    assert payload["changed_since_scan"] == ["mod.py"]
    text = locate_result(ev, tmp_path, "helper")[0]
    assert "... (10 more lines;" in text and "mod.py changed since the last scan" in text


def test_locate_text_output_is_unchanged_by_the_json_option(tmp_path: Path):
    ev = _locate_ev(tmp_path)
    plain = _invoke("locate", "helper", str(tmp_path), evidence=ev)
    assert plain.exit_code == 0 and plain.output.strip() == locate_result(ev, tmp_path, "helper")[0]
    missing = _invoke("locate", "nope", str(tmp_path), evidence=ev)
    assert missing.exit_code == 1 and "no match for 'nope'" in missing.output


# --- healthcheck ------------------------------------------------------------------------------------------------


class _HealthHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response({"/ok": 200, "/missing": 404}.get(self.path, 200))
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def health_server():
    server = http.server.HTTPServer(("127.0.0.1", 0), _HealthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _health_repo(tmp_path: Path, endpoints: list[tuple[str, str]]) -> Path:
    repo = tmp_path / "hc"
    (repo / ".aletheore").mkdir(parents=True)
    evidence = minimal_air_evidence()
    evidence["repository"]["api_endpoints"] = {
        "checked": True,
        "endpoints": [
            {"method": m, "path": p, "framework": "flask", "file": "app.py", "line": 1, "handler": "h", "unresolved": False}
            for m, p in endpoints
        ],
    }
    (repo / ".aletheore" / "air.json").write_text(json.dumps(evidence))
    return repo


def test_healthcheck_json_reports_every_probed_endpoint(tmp_path: Path, health_server: str):
    repo = _health_repo(tmp_path, [("GET", "/ok"), ("GET", "/missing")])
    res = CliRunner().invoke(app, ["healthcheck", str(repo), "--base-url", health_server, "--json"])
    assert res.exit_code == 1
    payload = json.loads(res.output)
    assert payload["base_url"] == health_server and payload["checked_at"]
    entries = {e["path"]: e for e in payload["results"]}
    assert entries["/ok"]["status_code"] == 200 and entries["/ok"]["healthy"] is True
    assert entries["/missing"]["status_code"] == 404 and entries["/missing"]["healthy"] is False
    assert all("latency_ms" in e for e in payload["results"])
    assert payload["summary"] == {"checked": 2, "healthy": 1, "unhealthy": 1, "unreachable": 0, "skipped": 0}


def test_healthcheck_json_reports_an_unreachable_endpoint(tmp_path: Path):
    repo = _health_repo(tmp_path, [("GET", "/ok")])
    with patch("aletheore.healthcheck._NO_REDIRECT_OPENER.open", side_effect=ConnectionRefusedError(111, "refused")):
        res = CliRunner().invoke(app, ["healthcheck", str(repo), "--base-url", "http://localhost:5000", "--json"])
    assert res.exit_code == 1
    payload = json.loads(res.output)
    assert payload["results"][0]["reachable"] is False and payload["results"][0]["status_code"] is None
    assert payload["summary"] == {"checked": 1, "healthy": 0, "unhealthy": 0, "unreachable": 1, "skipped": 0}


def test_healthcheck_json_leaves_the_text_report_unchanged(tmp_path: Path, health_server: str):
    repo = _health_repo(tmp_path, [("GET", "/ok")])
    plain = CliRunner().invoke(app, ["healthcheck", str(repo), "--base-url", health_server])
    assert plain.exit_code == 0 and "1 of 1 endpoint(s) healthy" in plain.output
    res = CliRunner().invoke(app, ["healthcheck", str(repo), "--base-url", health_server, "--json"])
    assert res.exit_code == 0 and json.loads(res.output)["summary"]["healthy"] == 1
    assert "endpoint(s) healthy" not in res.output


def test_healthcheck_json_with_no_mapped_endpoints(tmp_path: Path):
    repo = _health_repo(tmp_path, [])
    res = CliRunner().invoke(app, ["healthcheck", str(repo), "--base-url", "http://localhost:5000", "--json"])
    assert res.exit_code == 0
    payload = json.loads(res.output)
    assert payload["results"] == [] and payload["summary"]["checked"] == 0


def test_healthcheck_json_counts_skipped_endpoints_in_the_summary(tmp_path: Path, health_server: str):
    repo = _health_repo(tmp_path, [("GET", "/ok")])
    air = repo / ".aletheore" / "air.json"
    evidence = json.loads(air.read_text())
    evidence["repository"]["api_endpoints"]["endpoints"].append(
        {"method": "GET", "path": "<dynamic>", "framework": "flask", "file": "app.py", "line": 2, "handler": "h", "unresolved": True}
    )
    air.write_text(json.dumps(evidence))
    res = CliRunner().invoke(app, ["healthcheck", str(repo), "--base-url", health_server, "--json"])
    assert res.exit_code == 0
    payload = json.loads(res.output)
    assert len(payload["results"]) == 2
    assert payload["summary"] == {"checked": 1, "healthy": 1, "unhealthy": 0, "unreachable": 0, "skipped": 1}


def _verify_repo(tmp_path: Path, files: dict[str, str] | None = None) -> Path:
    repo = tmp_path / "repo"
    (repo / ".aletheore").mkdir(parents=True)
    files = files if files is not None else {"app.py": "one\ntwo\nthree\n"}
    for rel, content in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    evidence = {
        "aletheore_version": EVIDENCE_VERSION,
        "repository": {"modules": [{"path": p} for p in files]},
    }
    (repo / ".aletheore" / "air.json").write_text(json.dumps(evidence), encoding="utf-8")
    return repo


def test_verify_json_lists_all_verified_citations_and_exits_zero(tmp_path: Path):
    repo = _verify_repo(tmp_path)
    report = tmp_path / "report.md"
    report.write_text("Bug at `app.py:2` and range `app.py:1-3`.\n", encoding="utf-8")

    res = CliRunner().invoke(app, ["verify", str(report), "--path", str(repo), "--json"])

    assert res.exit_code == 0, res.output
    payload = json.loads(res.stdout)
    assert payload == {
        "report": str(report),
        "citations": [
            {"file": "app.py", "line": 2, "verified": True},
            {"file": "app.py", "line": 1, "end_line": 3, "verified": True},
        ],
        "total": 2,
        "verified": 2,
        "unverified": 0,
        "all_verified": True,
        "line_bounds_checked": 2,
    }


def test_verify_json_lists_mixed_results_with_reasons_and_exits_one(tmp_path: Path):
    repo = _verify_repo(tmp_path)
    report = tmp_path / "report.md"
    report.write_text(
        "Valid `app.py:2`, missing `ghost.py:1`, out-of-bounds `app.py:99`, "
        "reversed `app.py:3-1`, outside `../../etc/passwd:1`, zero `app.py:0`.\n",
        encoding="utf-8",
    )

    res = CliRunner().invoke(app, ["verify", str(report), "--path", str(repo), "--json"])

    assert res.exit_code == 1, res.output
    payload = json.loads(res.stdout)
    assert payload["report"] == str(report)
    assert payload["total"] == 6
    assert payload["verified"] == 1
    assert payload["unverified"] == 5
    assert payload["all_verified"] is False
    assert payload["line_bounds_checked"] == 2
    assert payload["citations"] == [
        {"file": "app.py", "line": 2, "verified": True},
        {"file": "ghost.py", "line": 1, "verified": False, "reason": "file not found in the scan"},
        {"file": "app.py", "line": 99, "verified": False, "reason": "file has 3 lines"},
        {"file": "app.py", "line": 3, "end_line": 1, "verified": False, "reason": "reversed line range"},
        {"file": "../../etc/passwd", "line": 1, "verified": False, "reason": "path outside the repository"},
        {"file": "app.py", "line": 0, "verified": False, "reason": "line numbers start at 1"},
    ]


def test_verify_json_empty_report_exits_zero_with_empty_citations(tmp_path: Path):
    repo = _verify_repo(tmp_path)
    report = tmp_path / "empty.md"
    report.write_text("General commentary with no file references.\n", encoding="utf-8")

    res = CliRunner().invoke(app, ["verify", str(report), "--path", str(repo), "--json"])

    assert res.exit_code == 0, res.output
    assert json.loads(res.stdout) == {
        "report": str(report),
        "citations": [],
        "total": 0,
        "verified": 0,
        "unverified": 0,
        "all_verified": True,
        "line_bounds_checked": 0,
    }


def test_verify_json_handles_non_ascii_report_path(tmp_path: Path):
    repo = _verify_repo(tmp_path)
    report = tmp_path / "rapport-é-报告.md"
    report.write_text("See `app.py:1`.\n", encoding="utf-8")

    res = CliRunner().invoke(app, ["verify", str(report), "--path", str(repo), "--json"])

    assert res.exit_code == 0, res.output
    payload = json.loads(res.stdout)
    assert payload["report"] == str(report)
    assert payload["verified"] == 1


def test_verify_text_output_and_exit_codes_are_unchanged(tmp_path: Path):
    repo = _verify_repo(tmp_path)

    ok_report = tmp_path / "ok.md"
    ok_report.write_text("See `app.py:2`.\n", encoding="utf-8")
    ok_res = CliRunner().invoke(app, ["verify", str(ok_report), "--path", str(repo)])
    assert ok_res.exit_code == 0
    assert "1 of 1" in ok_res.output and "All citations verified." in ok_res.output
    assert not ok_res.output.lstrip().startswith("{")

    bad_report = tmp_path / "bad.md"
    bad_report.write_text("See `ghost.py:1`.\n", encoding="utf-8")
    bad_res = CliRunner().invoke(app, ["verify", str(bad_report), "--path", str(repo)])
    assert bad_res.exit_code == 1
    assert "0 of 1" in bad_res.output and "Unverified citations:" in bad_res.output and "ghost.py:1" in bad_res.output
    assert not bad_res.output.lstrip().startswith("{")

    empty_report = tmp_path / "none.md"
    empty_report.write_text("No citations here.\n", encoding="utf-8")
    empty_res = CliRunner().invoke(app, ["verify", str(empty_report), "--path", str(repo)])
    assert empty_res.exit_code == 0
    assert "No `file:line` citations found" in empty_res.output
    assert not empty_res.output.lstrip().startswith("{")


def test_verify_json_errors_exit_nonzero_without_json_payload(tmp_path: Path):
    repo = _verify_repo(tmp_path)

    missing = CliRunner().invoke(app, ["verify", str(tmp_path / "nope.md"), "--path", str(repo), "--json"])
    assert missing.exit_code == 1
    assert "not found" in " ".join(missing.output.split()) and missing.stdout == ""

    empty_repo = tmp_path / "no_ev"
    empty_repo.mkdir()
    report = tmp_path / "r.md"
    report.write_text("See `app.py:1`.\n", encoding="utf-8")
    no_ev = CliRunner().invoke(app, ["verify", str(report), "--path", str(empty_repo), "--json"])
    assert no_ev.exit_code == 1
    assert "aletheore scan" in " ".join(no_ev.output.split()) and no_ev.stdout == ""

    report_dir = tmp_path / "dir_report.md"
    report_dir.mkdir()
    unreadable = CliRunner().invoke(app, ["verify", str(report_dir), "--path", str(repo), "--json"])
    assert unreadable.exit_code == 1
    assert "could not read" in " ".join(unreadable.output.split()) and unreadable.stdout == ""

    bad_utf8 = tmp_path / "bad_utf8.md"
    bad_utf8.write_bytes(b"\xff\xfe invalid")
    invalid = CliRunner().invoke(app, ["verify", str(bad_utf8), "--path", str(repo), "--json"])
    assert invalid.exit_code == 1
    assert "not valid UTF-8" in " ".join(invalid.output.split()) and invalid.stdout == ""


def test_verify_json_keeps_report_order_and_gives_every_failure_a_reason(tmp_path: Path):
    repo = _verify_repo(tmp_path)
    report = tmp_path / "order.md"
    report.write_text("First `ghost.py:1`, then `app.py:2`, then `app.py:0`, then `app.py:3`.\n", encoding="utf-8")

    res = CliRunner().invoke(app, ["verify", str(report), "--path", str(repo), "--json"])

    assert res.exit_code == 1, res.output
    citations = json.loads(res.stdout)["citations"]
    assert [(c["file"], c["line"], c["verified"]) for c in citations] == [
        ("ghost.py", 1, False),
        ("app.py", 2, True),
        ("app.py", 0, False),
        ("app.py", 3, True),
    ]
    assert all(c.get("reason") for c in citations if not c["verified"])
