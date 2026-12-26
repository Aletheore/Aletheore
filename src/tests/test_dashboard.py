import asyncio
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from starlette.testclient import TestClient

from aletheore.dashboard import (
    DASHBOARD_HTML,
    _watch_evidence_mtime,
    build_app,
    build_evidence_summary,
    build_graph_summary,
    build_history_summary,
)
from aletheore.evidence import EVIDENCE_VERSION
from tests.air_fixtures import minimal_air_evidence


def make_evidence(
    scanned_at: str,
    module_count: int = 2,
    secrets_count: int = 0,
    vulnerability_findings: list | None = None,
    license_findings: list | None = None,
    static_analysis_findings: list | None = None,
) -> dict:
    vulnerability_findings = vulnerability_findings or []
    license_findings = license_findings or []
    static_analysis_findings = static_analysis_findings or []
    return {
        "aletheore_version": EVIDENCE_VERSION,
        "scanned_at": scanned_at,
        "repository": {
            "languages": [{"name": "python", "file_count": module_count}],
            "modules": [{"path": f"m{i}.py"} for i in range(module_count)],
            "monorepo": {"detected": False, "workspaces": []},
            "dependency_graph": {"nodes": [], "edges": []},
            "dead_code": {
                "unreachable_modules": [{"path": "old/unused.py", "reason": "no other module imports this file"}],
                "unused_dependencies": [{"ecosystem": "pip", "package": "unused-pkg"}],
            },
            "api_endpoints": {
                "checked": True,
                "endpoints": [
                    {
                        "method": "GET",
                        "path": "/healthz",
                        "framework": "flask_or_fastapi",
                        "file": "app.py",
                        "line": 12,
                        "handler": "healthz",
                        "unresolved": False,
                        "note": None,
                    }
                ],
            },
        },
        "git": {
            "total_commits": 10,
            "commit_cadence": {
                "weekly_counts": [1, 2, 3],
                "trend": "steady",
                "most_recent_week_partial": False,
            },
            "ownership": [{"path": "m0.py", "top_author": "alice"}],
            "branches": [{"name": "main", "ahead_of_main": 0}],
        },
        "security": {
            "secrets": {
                "findings": [
                    {
                        "path": f"s{i}.py",
                        "pattern": "aws_access_key_id",
                        "match_preview": "AKIA...MNOP",
                        "likely_placeholder": i % 2 == 0,
                    }
                    for i in range(secrets_count)
                ],
                "history_findings": [],
            },
            "dependency_vulnerabilities": {
                "checked": True,
                "reason": None,
                "findings": vulnerability_findings,
            },
            "dependency_licenses": {
                "checked": True,
                "reason": None,
                "repo_license": {"category": "permissive", "detected_from": "LICENSE"},
                "findings": license_findings,
            },
            "static_analysis": {
                "checked": True,
                "tools_run": ["semgrep", "gosec", "bandit"],
                "tools_skipped": [{"tool": "bearer", "reason": "skipped (opt-in)"}],
                "findings": static_analysis_findings,
            },
        },
        "architecture": {
            "clusters": [{"id": 0, "modules": ["m0.py"], "internal_edges": 0}],
            "layer_violations": {"convention_detected": True, "layers": [], "violations": []},
        },
    }


def test_build_evidence_summary_shape():
    evidence = make_evidence(
        "2026-07-15T12:00:00+00:00",
        module_count=3,
        secrets_count=2,
        vulnerability_findings=[
            {
                "ecosystem": "PyPI",
                "package": "certifi",
                "installed_version": "2024.0.0",
                "advisory_id": "PYSEC-2024-230",
                "summary": "Certifi root certificate issue",
                "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N"}],
            }
        ],
        static_analysis_findings=[
            {
                "tool": "semgrep",
                "rule_id": "oauth-state-not-random",
                "severity": "critical",
                "type": "vulnerability",
                "path": "app.py",
                "line": 4,
                "message": "state is not freshly random",
            },
            {
                "tool": "semgrep",
                "rule_id": "python-linear-membership-in-loop",
                "severity": "minor",
                "type": "bug",
                "path": "app.py",
                "line": 20,
                "message": "Possible quadratic membership check",
                "hint": True,
            },
        ],
        license_findings=[
            {
                "ecosystem": "PyPI",
                "package": "some-pkg",
                "installed_version": "1.0",
                "license": None,
                "category": "unknown",
            }
        ],
    )

    summary = build_evidence_summary(evidence)

    assert summary["scanned_at"] == "2026-07-15T12:00:00+00:00"
    assert summary["repo_overview"]["module_count"] == 3
    assert summary["repo_overview"]["languages"] == [{"name": "python", "file_count": 3}]
    assert summary["git_activity"]["total_commits"] == 10
    assert summary["git_activity"]["branches"] == [{"name": "main", "ahead_of_main": 0}]
    assert summary["security"]["secrets"]["total_findings"] == 2
    assert summary["security"]["secrets"]["real_findings"] == 1
    assert summary["architecture"]["cluster_count"] == 1
    assert summary["architecture"]["convention_detected"] is True
    assert summary["dead_code"]["unreachable_modules"] == [
        {"path": "old/unused.py", "reason": "no other module imports this file"}
    ]
    assert summary["dead_code"]["unused_dependencies"] == [{"ecosystem": "pip", "package": "unused-pkg"}]
    assert summary["security"]["vulnerabilities"]["finding_count"] == 1
    assert summary["security"]["vulnerabilities"]["findings"][0]["package"] == "certifi"
    assert summary["security"]["vulnerabilities"]["reason"] is None
    assert summary["security"]["licenses"]["finding_count"] == 1
    assert summary["security"]["licenses"]["findings"][0]["package"] == "some-pkg"
    assert summary["security"]["licenses"]["repo_license"]["category"] == "permissive"
    assert summary["security"]["licenses"]["reason"] is None
    assert summary["security"]["static_analysis"]["checked"] is True
    assert summary["security"]["static_analysis"]["finding_count"] == 1
    assert summary["security"]["static_analysis"]["hint_count"] == 1
    assert summary["security"]["static_analysis"]["findings"][0]["rule_id"] == "oauth-state-not-random"
    assert summary["security"]["static_analysis"]["findings"][1]["hint"] is True
    assert summary["security"]["static_analysis"]["tools_run"] == ["semgrep", "gosec", "bandit"]
    assert summary["security"]["static_analysis"]["tools_skipped"] == [{"tool": "bearer", "reason": "skipped (opt-in)"}]
    assert summary["endpoints"]["checked"] is True
    assert summary["endpoints"]["reason"] is None
    assert summary["endpoints"]["endpoints"] == [
        {
            "method": "GET",
            "path": "/healthz",
            "framework": "flask_or_fastapi",
            "file": "app.py",
            "line": 12,
            "handler": "healthz",
            "unresolved": False,
            "note": None,
        }
    ]


def test_dashboard_embedded_javascript_is_valid_with_review_hints():
    node = shutil.which("node")
    if node is None:
        return
    scripts = re.findall(r"<script>(.*?)</script>", DASHBOARD_HTML, re.DOTALL | re.IGNORECASE)
    assert scripts
    for index, script in enumerate(scripts):
        result = subprocess.run([node, "--check", "--input-type=commonjs", "-"], input=script,
                                capture_output=True, text=True, timeout=10, check=False)
        assert result.returncode == 0, f"dashboard script {index} is invalid: {result.stderr}"


def test_build_evidence_summary_preserves_endpoints_checked_false():
    # Real bug found via audit: this used to flatten straight to the bare
    # endpoints list, silently dropping "checked" - a real --no-map-endpoints
    # scan (or its .aletheore.json disabled_checks equivalent) produces
    # exactly this shape, and the dashboard could no longer tell "endpoint
    # mapping was skipped" apart from "mapping ran and found nothing", unlike
    # the vulnerabilities/licenses cards right above it in this same
    # function, which already preserve "checked" for exactly this reason.
    evidence = make_evidence("2026-07-15T12:00:00+00:00")
    evidence["repository"]["api_endpoints"] = {
        "checked": False,
        "reason": "skipped (--no-map-endpoints)",
        "endpoints": [],
    }

    summary = build_evidence_summary(evidence)

    assert summary["endpoints"]["checked"] is False
    assert summary["endpoints"]["endpoints"] == []


def test_build_evidence_summary_preserves_skip_reason_for_all_three_scoped_checks():
    # Flash Review finding on this PR: the endpoints fix above preserved
    # "checked" but dropped "reason" - the actual skip explanation
    # (--no-map-endpoints, --no-check-vulnerabilities, --no-check-licenses
    # all set real "reason" strings in evidence.py) never reached the
    # frontend, which could then only show a generic caption instead of the
    # real one. Fixed for all three at once, since none of them preserved it
    # - not just the one Flash Review happened to flag.
    evidence = make_evidence("2026-07-15T12:00:00+00:00")
    evidence["security"]["dependency_vulnerabilities"] = {
        "checked": False,
        "reason": "Dependency advisory service unreachable or timed out: connection refused",
        "findings": [],
    }
    evidence["security"]["dependency_licenses"] = {
        "checked": False,
        "reason": "skipped (--no-check-licenses)",
        "repo_license": {"category": "unknown", "detected_from": None},
        "findings": [],
    }
    evidence["repository"]["api_endpoints"] = {
        "checked": False,
        "reason": "skipped (--no-map-endpoints)",
        "endpoints": [],
    }

    summary = build_evidence_summary(evidence)

    assert summary["security"]["vulnerabilities"]["reason"] == (
        "Dependency advisory service unreachable or timed out: connection refused"
    )
    assert summary["security"]["licenses"]["reason"] == "skipped (--no-check-licenses)"
    assert summary["endpoints"]["reason"] == "skipped (--no-map-endpoints)"


def test_build_history_summary_reads_all_snapshots(tmp_path):
    repo = tmp_path / "repo"
    history_dir = repo / ".aletheore" / "history"
    history_dir.mkdir(parents=True)
    (history_dir / "2026-07-15T10-00-00.json").write_text(
        json.dumps(make_evidence("2026-07-15T10:00:00+00:00", module_count=2, secrets_count=0))
    )
    (history_dir / "2026-07-15T11-00-00.json").write_text(
        json.dumps(make_evidence("2026-07-15T11:00:00+00:00", module_count=3, secrets_count=1))
    )

    result = build_history_summary(repo)

    assert len(result) == 2
    assert result[0] == {
        "scanned_at": "2026-07-15T10:00:00+00:00",
        "module_count": 2,
        "secrets_findings": 0,
        "vulnerability_findings": 0,
    }
    assert result[1]["module_count"] == 3
    assert result[1]["secrets_findings"] == 1


def test_build_history_summary_skips_corrupt_snapshots(tmp_path):
    repo = tmp_path / "repo"
    history_dir = repo / ".aletheore" / "history"
    history_dir.mkdir(parents=True)
    (history_dir / "2026-07-15T10-00-00.json").write_text("{not valid json")
    (history_dir / "2026-07-15T11-00-00.json").write_text(
        json.dumps(make_evidence("2026-07-15T11:00:00+00:00"))
    )

    result = build_history_summary(repo)

    assert len(result) == 1
    assert result[0]["scanned_at"] == "2026-07-15T11:00:00+00:00"


def test_build_history_summary_empty_when_no_history(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    assert build_history_summary(repo) == []


def test_build_history_summary_skips_an_older_schema_snapshot_instead_of_crashing(tmp_path):
    # Real bug found via audit: this indexed straight into
    # evidence["security"]["dependency_vulnerabilities"]["findings"] with
    # no schema check, unlike load_evidence_file (imported into this same
    # file specifically to guard against this class of gap). An
    # older-schema snapshot - missing a section a newer scan always
    # writes - raised an uncaught KeyError, and with no per-snapshot
    # isolation, one bad snapshot anywhere in history killed the whole
    # summary (this function's only caller, api_history, has no
    # try/except of its own, so it propagated as an unhandled 500).
    repo = tmp_path / "repo"
    history_dir = repo / ".aletheore" / "history"
    history_dir.mkdir(parents=True)
    older_schema_snapshot = make_evidence("2026-07-15T10:00:00+00:00")
    del older_schema_snapshot["security"]["dependency_vulnerabilities"]
    (history_dir / "2026-07-15T10-00-00.json").write_text(json.dumps(older_schema_snapshot))
    (history_dir / "2026-07-15T11-00-00.json").write_text(
        json.dumps(make_evidence("2026-07-15T11:00:00+00:00"))
    )

    result = build_history_summary(repo)

    assert len(result) == 1
    assert result[0]["scanned_at"] == "2026-07-15T11:00:00+00:00"


def test_build_graph_summary_annotates_nodes_with_cluster_id():
    evidence = {
        "repository": {
            "dependency_graph": {
                "nodes": ["a.py", "b.py", "c.py"],
                "edges": [["a.py", "b.py"], ["b.py", "c.py"]],
            }
        },
        "architecture": {
            "clusters": [
                {"id": 0, "modules": ["a.py", "b.py"], "internal_edges": 1},
                {"id": 1, "modules": ["c.py"], "internal_edges": 0},
            ]
        },
    }

    result = build_graph_summary(evidence)

    assert result["nodes"] == [
        {"id": "a.py", "cluster": 0},
        {"id": "b.py", "cluster": 0},
        {"id": "c.py", "cluster": 1},
    ]
    assert result["edges"] == [
        {"source": "a.py", "target": "b.py"},
        {"source": "b.py", "target": "c.py"},
    ]
    assert result["clusters"] == evidence["architecture"]["clusters"]


def test_build_graph_summary_handles_unclustered_node():
    evidence = {
        "repository": {"dependency_graph": {"nodes": ["orphan.py"], "edges": []}},
        "architecture": {"clusters": []},
    }

    result = build_graph_summary(evidence)

    assert result["nodes"] == [{"id": "orphan.py", "cluster": None}]


def test_build_graph_summary_marks_ambiguous_edges_rather_than_excluding_them():
    # Unlike wiki_diagrams.py's static mermaid builders (which exclude these
    # entirely), this graph is interactive - an ambiguous edge is still
    # drawn, just marked so the frontend can dim/dash it instead of
    # presenting it identically to a certain edge.
    evidence = {
        "repository": {
            "modules": [
                {
                    "path": "a.py",
                    "imports": ["b.py", "c.py"],
                    "import_confidence": {"b.py": "ambiguous"},
                }
            ],
            "dependency_graph": {
                "nodes": ["a.py", "b.py", "c.py"],
                "edges": [["a.py", "b.py"], ["a.py", "c.py"]],
            },
        },
        "architecture": {"clusters": []},
    }

    result = build_graph_summary(evidence)

    assert result["edges"] == [
        {"source": "a.py", "target": "b.py", "ambiguous": True},
        {"source": "a.py", "target": "c.py"},
    ]


def _deep_merge(base: dict, overrides: dict) -> dict:
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def make_repo_with_evidence(tmp_path: Path) -> Path:
    # Merged onto minimal_air_evidence() (schema-valid, every collection
    # empty) rather than written as-is - the dashboard API now routes
    # through read_evidence -> load_evidence_file, which validates full AIR
    # schema shape. make_evidence()'s hand-rolled dict, used directly (in
    # memory, never through this file-writing path) by many other tests
    # here, omits several required keys nothing used to check for.
    repo = tmp_path / "repo"
    aletheore_dir = repo / ".aletheore"
    aletheore_dir.mkdir(parents=True)
    evidence = _deep_merge(minimal_air_evidence(), make_evidence("2026-07-15T12:00:00+00:00"))
    (aletheore_dir / "air.json").write_text(json.dumps(evidence))
    return repo


def test_root_serves_html_page(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    app = build_app(repo)
    client = TestClient(app, base_url="http://127.0.0.1")

    response = client.get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert 'id="app"' in response.text


def test_api_evidence_rejects_a_forged_host_header(tmp_path):
    # Real gap found via audit: this server binds only to 127.0.0.1
    # (cli.py's _dashboard) but previously had no Host check at all - a
    # DNS-rebinding page (served from an attacker domain, then re-resolved
    # to 127.0.0.1) could send that domain as its Host header and still
    # reach every route with a normal 200, confirmed directly against the
    # real route before this fix.
    repo = make_repo_with_evidence(tmp_path)
    app = build_app(repo)
    client = TestClient(app, base_url="http://attacker-controlled.example")

    response = client.get("/api/evidence")

    assert response.status_code == 400


def test_api_evidence_accepts_a_localhost_host_header(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    app = build_app(repo)
    client = TestClient(app, base_url="http://localhost")

    response = client.get("/api/evidence")

    assert response.status_code == 200


def test_api_evidence_returns_summary(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    app = build_app(repo)
    client = TestClient(app, base_url="http://127.0.0.1")

    response = client.get("/api/evidence")

    assert response.status_code == 200
    body = response.json()
    assert body["scanned_at"] == "2026-07-15T12:00:00+00:00"
    assert "repo_overview" in body


def test_api_history_returns_list(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    app = build_app(repo)
    client = TestClient(app, base_url="http://127.0.0.1")

    response = client.get("/api/history")

    assert response.status_code == 200
    assert isinstance(response.json(), list)


def test_api_graph_returns_shape(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    app = build_app(repo)
    client = TestClient(app, base_url="http://127.0.0.1")

    response = client.get("/api/graph")

    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == {"nodes", "edges", "clusters"}


def test_api_mcp_tools_reflects_the_configured_consent_posture(tmp_path):
    # The dashboard lists what an agent would actually be offered, so it
    # shows the default posture: everything except the evidence-upload tool,
    # which is withheld until ALETHEORE_MCP_ALLOW opts into `external`.
    repo = make_repo_with_evidence(tmp_path)
    app = build_app(repo)
    client = TestClient(app, base_url="http://127.0.0.1")

    response = client.get("/api/mcp-tools")

    assert response.status_code == 200
    tools = response.json()
    assert len(tools) == 52
    names = {t["name"] for t in tools}
    assert "aletheore_managed_audit" not in names
    assert "aletheore_scan" in names
    assert "aletheore_search" in names
    assert "aletheore_index" in names
    assert "aletheore_search_codebase" in names
    assert "aletheore_endpoints" in names
    assert "aletheore_page" in names  # the shared paging tool the cut evidence results point at
    assert "aletheore_healthcheck" in names
    assert "aletheore_dast" in names
    assert "aletheore_list_skills" in names
    assert "aletheore_search_skills" in names
    assert "aletheore_find_external_skills" in names
    assert "aletheore_get_skill" in names
    assert "aletheore_get_skill_file" in names
    assert "aletheore_add_custom_skill" in names
    assert "aletheore_symbol_source" in names
    assert "aletheore_locate" in names
    assert "aletheore_dead_code" in names
    assert "aletheore_hotspots" in names
    assert "aletheore_database" in names
    assert "aletheore_infrastructure" in names
    assert "aletheore_environment_variables" in names
    assert "aletheore_error_handling" in names


def test_logo_route_serves_the_bundled_png(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    app = build_app(repo)
    client = TestClient(app, base_url="http://127.0.0.1")

    response = client.get("/logo.png")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"


# --- SSE stream: shutdown, cancellation, malformed evidence, browser icons ---


def test_watch_evidence_mtime_ends_promptly_when_shutdown_is_signalled():
    """The stream never ends on its own, so uvicorn sat at "Waiting for
    connections to close" until the user pressed Ctrl-C a second time -
    reproduced live, one SIGINT never exited. sse_starlette's own exit
    listener does not fire (ContextVar bug in 3.0.3), so this event is ours."""

    async def scenario(repo: Path) -> bool:
        shutdown = asyncio.Event()
        agen = _watch_evidence_mtime(repo, shutdown)
        task = asyncio.ensure_future(agen.__anext__())
        await asyncio.sleep(0.1)
        assert not task.done()

        shutdown.set()
        # Well inside the 1.5s poll interval: the stream must react to the
        # event, not merely notice it on the next scheduled wake-up.
        try:
            await asyncio.wait_for(task, timeout=0.5)
            ended = False
        except StopAsyncIteration:
            ended = True
        await agen.aclose()
        return ended

    with tempfile.TemporaryDirectory() as tmp:
        assert asyncio.run(scenario(Path(tmp))) is True


def test_watch_evidence_mtime_swallows_cancellation_instead_of_raising():
    """A forced shutdown cancels this generator mid-flight; an un-caught
    CancelledError propagates through sse_starlette into Starlette's ASGI
    error handler, which is what printed two full tracebacks on Ctrl-C.

    StopAsyncIteration is the assertion that matters - it means the generator
    caught the cancellation and *returned* rather than re-raising."""

    async def scenario(repo: Path) -> BaseException:
        agen = _watch_evidence_mtime(repo)
        task = asyncio.ensure_future(agen.__anext__())
        await asyncio.sleep(0.05)
        task.cancel()
        try:
            await task
            raised: BaseException = RuntimeError("generator yielded instead of stopping")
        except BaseException as exc:  # noqa: BLE001 - the exception type IS the assertion
            raised = exc
        await agen.aclose()
        return raised

    with tempfile.TemporaryDirectory() as tmp:
        assert isinstance(asyncio.run(scenario(Path(tmp))), StopAsyncIteration)


def test_watch_evidence_mtime_skips_malformed_evidence_instead_of_dying(tmp_path):
    """This was the one evidence reader checking neither schema version nor
    shape before indexing evidence["scanned_at"]. It fires on mtime, so it can
    observe a scan mid-write - and a truncated file killed the stream, leaving
    the dashboard silently not auto-refreshing for the rest of the session."""
    aletheore_dir = tmp_path / ".aletheore"
    aletheore_dir.mkdir()
    evidence_path = aletheore_dir / "air.json"
    evidence_path.write_text("placeholder")

    good = minimal_air_evidence()
    good["scanned_at"] = "2026-08-11T00:00:00Z"

    async def scenario() -> str:
        agen = _watch_evidence_mtime(tmp_path)
        task = asyncio.ensure_future(agen.__anext__())
        await asyncio.sleep(0.1)

        evidence_path.write_text('{"aletheore_version": "0.2.0", "trunc')
        await asyncio.sleep(2.0)
        assert not task.done(), "a truncated air.json ended the stream"

        # A valid write still gets through afterwards, so the stream is
        # skipping bad ticks rather than having gone permanently deaf.
        evidence_path.write_text(json.dumps(good))
        event = await asyncio.wait_for(task, timeout=6)
        await agen.aclose()
        return json.loads(event["data"])["scanned_at"]

    assert asyncio.run(scenario()) == "2026-08-11T00:00:00Z"


def test_build_app_exposes_the_shutdown_event_the_cli_signals():
    """cli._dashboard reaches for app.state.shutdown_event in its uvicorn
    handle_exit override, so renaming it would break Ctrl-C silently."""
    with tempfile.TemporaryDirectory() as tmp:
        assert isinstance(build_app(Path(tmp)).state.shutdown_event, asyncio.Event)


def test_browser_icon_requests_are_served_rather_than_404(tmp_path):
    """A page load requests all four unprompted; each 404'd, filling the log
    with errors for a dashboard that had served the page fine."""
    client = TestClient(build_app(tmp_path), base_url="http://127.0.0.1")

    for path in (
        "/favicon.ico", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/logo.png",
    ):
        assert client.get(path).status_code == 200, path


def test_render_mcp_tools_escapes_name_and_description():
    # Real gap found via audit: renderMcpTools was the one render function
    # in this file inserting evidence-derived text (a tool's name/
    # description, from /api/mcp-tools) into innerHTML without calling
    # escapeHtml first - every other render function here (renderDeadCode,
    # renderClusters, renderVulnerabilities, etc.) consistently does.
    # Not reachable through a malicious repo today (every registered
    # tool's name/description is a static, first-party string - see
    # mcp_server.py), but nothing enforces that staying true, and this
    # regression test pins the same escaping discipline the rest of the
    # file already has.
    from aletheore.dashboard import DASHBOARD_HTML

    match = re.search(r"function renderMcpTools\(tools\) \{.*?\n\}", DASHBOARD_HTML, re.DOTALL)
    assert match is not None, "renderMcpTools function not found in DASHBOARD_HTML"
    body = match.group(0)

    assert "escapeHtml(t.name)" in body
    assert "escapeHtml(t.description" in body
    # Guards against a regression back to the original unescaped shape:
    # `t.name` concatenated directly with no escapeHtml() wrapping it.
    assert "+ t.name +" not in body


def test_build_evidence_summary_without_git_history():
    # A folder that is not a git repository, or one with no commits yet, scans to {"git": {"available": False}}.
    evidence = make_evidence("2026-07-15T12:00:00+00:00")
    evidence["git"] = {"available": False}

    summary = build_evidence_summary(evidence)

    assert summary["git_activity"] == {
        "available": False,
        "total_commits": 0,
        "commit_cadence": {"trend": "n/a"},
        "ownership": [],
        "branches": [],
    }


def test_build_evidence_summary_marks_git_available_when_there_is_history():
    evidence = make_evidence("2026-07-15T12:00:00+00:00")

    assert build_evidence_summary(evidence)["git_activity"]["available"] is True


def test_evidence_routes_answer_404_with_a_message_when_there_is_no_scan(tmp_path):
    client = TestClient(build_app(tmp_path), base_url="http://127.0.0.1")

    for route in ("/api/evidence", "/api/graph"):
        response = client.get(route)
        assert response.status_code == 404
        assert "aletheore scan" in response.json()["error"]


def _write_snapshots(repo, specs):
    history_dir = repo / ".aletheore" / "history"
    history_dir.mkdir(parents=True)
    for name, scanned_at, modules in specs:
        (history_dir / name).write_text(json.dumps(make_evidence(scanned_at, module_count=modules)))
    return history_dir


def test_history_summary_parses_each_snapshot_once_not_on_every_request(tmp_path, monkeypatch):
    # Every /api/history request used to parse every snapshot in full (220 MB each on Apache Camel, up to 20 kept).
    from aletheore import history

    repo = tmp_path / "repo"
    _write_snapshots(repo, [("a.json", "2026-07-15T10:00:00+00:00", 2), ("b.json", "2026-07-15T11:00:00+00:00", 3)])
    parsed = []
    real = history._parse_snapshot_summary
    monkeypatch.setattr(history, "_parse_snapshot_summary", lambda path: (parsed.append(path.name), real(path))[1])

    first = build_history_summary(repo)
    second = build_history_summary(repo)
    assert first == second and [e["module_count"] for e in first] == [2, 3]
    assert sorted(parsed) == ["a.json", "b.json"]


def test_history_summary_reparses_a_snapshot_that_changed(tmp_path):
    repo = tmp_path / "repo"
    history_dir = _write_snapshots(repo, [("a.json", "2026-07-15T10:00:00+00:00", 2)])
    assert build_history_summary(repo)[0]["module_count"] == 2
    (history_dir / "a.json").write_text(json.dumps(make_evidence("2026-07-15T10:00:00+00:00", module_count=5)))
    assert build_history_summary(repo)[0]["module_count"] == 5


def test_a_saved_snapshot_never_needs_parsing_for_the_history_summary(tmp_path, monkeypatch):
    from aletheore import history

    repo = tmp_path / "repo"
    history.save_snapshot(make_evidence("2026-07-15T10:00:00+00:00", module_count=4), repo)

    def refuse(path):
        raise AssertionError("parsed a snapshot that was just saved")

    monkeypatch.setattr(history, "_parse_snapshot_summary", refuse)
    assert [e["module_count"] for e in build_history_summary(repo)] == [4]


def test_the_summary_cache_is_not_mistaken_for_a_snapshot(tmp_path):
    from aletheore import history

    repo = tmp_path / "repo"
    history.save_snapshot(make_evidence("2026-07-15T10:00:00+00:00"), repo)
    build_history_summary(repo)
    assert len(history.list_snapshots(repo)) == 1


def test_history_endpoint_does_not_block_the_event_loop(tmp_path, monkeypatch):
    import time

    import httpx

    from aletheore import dashboard

    repo = tmp_path / "repo"
    monkeypatch.setattr(dashboard, "build_history_summary", lambda _repo: (time.sleep(0.6), [])[1])
    app = build_app(repo)

    async def scenario():
        ticks = 0
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
            request = asyncio.create_task(client.get("/api/history"))
            while not request.done():
                await asyncio.sleep(0.05)
                ticks += 1
            assert (await request).status_code == 200
        return ticks

    assert asyncio.run(scenario()) >= 6  # a blocked loop would manage about one tick
