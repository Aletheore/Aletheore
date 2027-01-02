import hashlib
import json
import re
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from aletheore.evidence import (
    EVIDENCE_VERSION,
    IncompatibleEvidenceVersionError,
    _hash_file,
    is_evidence_version_compatible,
    load_evidence,
    load_evidence_file,
    scan_repository,
    write_evidence,
)
from aletheore.air_schema import validate_evidence
from tests.air_fixtures import minimal_air_evidence


def test_hash_file_matches_a_plain_blake2b_of_the_full_content(tmp_path):
    # _hash_file streams the file in chunks (to stay memory-bounded on
    # arbitrarily large committed files) instead of reading it all at once -
    # must still produce the exact same digest either way.
    path = tmp_path / "f.py"
    content = b"x = 1\n" * 1000
    path.write_bytes(content)

    assert _hash_file(path) == hashlib.blake2b(content, digest_size=16).hexdigest()


def test_hash_file_returns_none_for_a_missing_file(tmp_path):
    assert _hash_file(tmp_path / "does-not-exist.py") is None


def run(repo: Path, *args: str):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def test_evidence_version_is_0_32_0():
    # docs/AIR-SCHEMA.md migration rules.
    assert EVIDENCE_VERSION == "0.32.0"


def test_evidence_from_the_previous_additive_minor_is_still_readable():
    for version in (
        "0.8.0", "0.8.1", "0.9.0", "0.10.0", "0.11.0", "0.12.0", "0.13.0",
        "0.14.0", "0.15.0", "0.23.0", "0.24.0", "0.25.0", "0.26.0", "0.27.0",
    ):
        assert is_evidence_version_compatible(version) is True
    assert is_evidence_version_compatible("0.7.0") is False
    assert is_evidence_version_compatible("0.22.0") is True
    assert is_evidence_version_compatible("0.23.0") is True
    assert is_evidence_version_compatible("0.24.0") is True
    assert is_evidence_version_compatible("0.25.0") is True
    assert is_evidence_version_compatible("0.26.0") is True
    assert is_evidence_version_compatible("0.27.0") is True
    assert is_evidence_version_compatible("0.28.0") is True
    assert is_evidence_version_compatible("0.29.0") is True
    assert is_evidence_version_compatible("0.30.0") is True
    assert is_evidence_version_compatible("0.33.0") is False


def test_a_0_8_evidence_file_loads_under_the_current_schema(tmp_path):
    from aletheore.evidence import load_evidence_file
    from tests.air_fixtures import minimal_air_evidence

    evidence = minimal_air_evidence()
    evidence["aletheore_version"] = "0.8.1"
    path = tmp_path / "air.json"
    path.write_text(json.dumps(evidence), encoding="utf-8")
    assert load_evidence_file(path)["aletheore_version"] == "0.8.1"


def test_a_0_15_evidence_without_category_fields_loads_under_0_16(tmp_path):
    from tests.air_fixtures import minimal_air_evidence

    evidence = minimal_air_evidence()
    evidence["aletheore_version"] = "0.15.0"
    path = tmp_path / "air-015.json"
    path.write_text(json.dumps(evidence), encoding="utf-8")

    loaded = load_evidence_file(path)

    assert loaded["aletheore_version"] == "0.15.0"
    assert "category_counts" not in loaded["security"]["static_analysis"]


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("def hello():\n    return 1\n")
    (repo / "requirements.txt").write_text("fastapi==0.110.0\n")
    run(repo, "init", "-b", "main")
    run(repo, "config", "user.email", "a@example.com")
    run(repo, "config", "user.name", "Alice")
    run(repo, "add", ".")
    run(repo, "commit", "-m", "init")
    return repo


def test_is_evidence_version_compatible_accepts_the_current_version():
    assert is_evidence_version_compatible(EVIDENCE_VERSION) is True


def test_is_evidence_version_compatible_accepts_a_patch_difference():
    major, minor, _patch = EVIDENCE_VERSION.split(".")
    assert is_evidence_version_compatible(f"{major}.{minor}.99") is True


def test_is_evidence_version_compatible_rejects_a_minor_difference():
    major, minor, _patch = EVIDENCE_VERSION.split(".")
    assert is_evidence_version_compatible(f"{major}.{int(minor) + 1}.0") is False


def test_is_evidence_version_compatible_rejects_missing_or_malformed_versions():
    assert is_evidence_version_compatible(None) is False
    assert is_evidence_version_compatible("") is False
    assert is_evidence_version_compatible("not-a-version") is False
    assert is_evidence_version_compatible(1) is False


def test_load_evidence_file_returns_a_compatible_evidence_dict(tmp_path):
    evidence_path = tmp_path / "air.json"
    evidence = minimal_air_evidence()
    evidence["repository"]["modules"] = [
        {"path": "a.py", "language": "python", "imports": [], "imported_by": []}
    ]
    evidence_path.write_text(json.dumps(evidence))

    assert load_evidence_file(evidence_path)["repository"]["modules"][0]["path"] == "a.py"


def test_load_evidence_file_rejects_an_incompatible_version(tmp_path):
    evidence_path = tmp_path / "air.json"
    evidence_path.write_text(json.dumps({"aletheore_version": "9.9.9", "repository": {}}))

    try:
        load_evidence_file(evidence_path)
        assert False, "expected IncompatibleEvidenceVersionError"
    except IncompatibleEvidenceVersionError as exc:
        assert "9.9.9" in str(exc)
        assert "re-run" in str(exc)


def test_load_evidence_file_rejects_a_missing_version(tmp_path):
    evidence_path = tmp_path / "air.json"
    evidence_path.write_text(json.dumps({"repository": {}}))

    try:
        load_evidence_file(evidence_path)
        assert False, "expected IncompatibleEvidenceVersionError"
    except IncompatibleEvidenceVersionError:
        pass


def test_load_evidence_raises_file_not_found_when_repo_never_scanned(tmp_path):
    try:
        load_evidence(tmp_path)
        assert False, "expected FileNotFoundError"
    except FileNotFoundError as exc:
        assert "aletheore scan" in str(exc)


def test_load_evidence_reads_the_repos_own_air_json(tmp_path):
    (tmp_path / ".aletheore").mkdir()
    (tmp_path / ".aletheore" / "air.json").write_text(json.dumps(minimal_air_evidence()))

    assert load_evidence(tmp_path)["repository"]["modules"] == []


def test_scan_repository_produces_full_schema(tmp_path):
    repo = make_repo(tmp_path)
    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    assert evidence["aletheore_version"] == EVIDENCE_VERSION
    assert "scanned_at" in evidence
    assert evidence["repo_path"] == str(repo)

    assert any(entry["name"] == "python" for entry in evidence["repository"]["languages"])
    assert any(entry["name"] == "fastapi" for entry in evidence["repository"]["frameworks"])
    assert evidence["repository"]["modules"][0]["path"] == "main.py"

    assert evidence["git"]["available"] is True
    assert evidence["git"]["total_commits"] == 1


def test_scan_repository_enriches_go_sca_with_internal_graph_reachability(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "main.go").write_text(
        'package main\nimport "example.com/vuln/parser"\n'
        "func main() { run() }\nfunc run() { parser.Parse() }\n",
        encoding="utf-8",
    )
    finding = {
        "ecosystem": "Go",
        "package": "example.com/vuln",
        "installed_version": "v1.2.3",
        "advisory_id": "GO-2026-1234",
        "go_affected_imports": [{
            "package": "example.com/vuln",
            "path": "example.com/vuln/parser",
            "symbols": ["Parse"],
        }],
    }
    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": [finding]}
        evidence = scan_repository(
            repo,
            check_licenses=False,
            scan_git_history=False,
            map_endpoints=False,
            map_schema=False,
            check_static_analysis=False,
            analyze_architecture=False,
            check_hotspots=False,
        )

    stored = evidence["security"]["dependency_vulnerabilities"]["findings"][0]
    assert stored["reachability"]["status"] == "reachable"


def test_scan_repository_enriches_npm_sca_with_internal_route_graph(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "app.js").write_text(
        'const vulnerable = require("example-vuln");\n'
        "function handler(req, res) { vulnerable.parse(req.body); }\n",
        encoding="utf-8",
    )
    finding = {
        "ecosystem": "npm",
        "package": "example-vuln",
        "installed_version": "1.2.3",
        "advisory_id": "GHSA-test",
    }
    with (
        patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check,
        patch("aletheore.evidence.map_api_endpoints") as mock_endpoints,
    ):
        mock_check.return_value = {"checked": True, "reason": None, "findings": [finding]}
        mock_endpoints.return_value = {
            "checked": True,
            "reason": None,
            "endpoints": [{"file": "app.js", "handler": "handler", "path": "/v"}],
        }
        evidence = scan_repository(
            repo,
            check_licenses=False,
            scan_git_history=False,
            map_schema=False,
            check_static_analysis=False,
            analyze_architecture=False,
            check_hotspots=False,
        )

    stored = evidence["security"]["dependency_vulnerabilities"]["findings"][0]
    assert stored["reachability"]["status"] == "package_call_reachable"
    assert stored["reachability"]["calls"] == [{"path": "app.js", "line": 2}]


def test_scan_repository_enriches_npm_sca_with_affected_export_reachability(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "app.js").write_text(
        'import { quote as shellQuote } from "shell-quote";\n'
        "function handler(req, res) { return shellQuote(req.body); }\n",
        encoding="utf-8",
    )
    finding = {
        "ecosystem": "npm",
        "package": "shell-quote",
        "installed_version": "1.10.0",
        "advisory_id": "GHSA-test",
        "npm_affected_symbols": ["quote"],
    }
    with (
        patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check,
        patch("aletheore.evidence.map_api_endpoints") as mock_endpoints,
    ):
        mock_check.return_value = {"checked": True, "reason": None, "findings": [finding]}
        mock_endpoints.return_value = {
            "checked": True,
            "reason": None,
            "endpoints": [{"file": "app.js", "handler": "handler", "path": "/quote"}],
        }
        evidence = scan_repository(
            repo,
            check_licenses=False,
            scan_git_history=False,
            map_schema=False,
            check_static_analysis=False,
            analyze_architecture=False,
            check_hotspots=False,
        )

    stored = evidence["security"]["dependency_vulnerabilities"]["findings"][0]
    assert stored["reachability"]["status"] == "vulnerable_symbol_reachable"
    assert stored["reachability"]["calls"] == [
        {"path": "app.js", "line": 2, "symbol": "quote"}
    ]


def test_scan_repository_enriches_cargo_sca_with_internal_route_graph(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "Cargo.toml").write_text(
        '[package]\nname = "sample"\nversion = "0.1.0"\n'
        '[dependencies]\nexample-vuln = "1"\n',
        encoding="utf-8",
    )
    (repo / "src").mkdir()
    (repo / "src" / "lib.rs").write_text(
        'use example_vuln::parse;\npub fn handler() { parse(); }\n',
        encoding="utf-8",
    )
    finding = {
        "ecosystem": "crates.io",
        "package": "example-vuln",
        "installed_version": "1.2.3",
        "advisory_id": "RUSTSEC-2026-1234",
    }
    with (
        patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check,
        patch("aletheore.evidence.map_api_endpoints") as mock_endpoints,
    ):
        mock_check.return_value = {"checked": True, "reason": None, "findings": [finding]}
        mock_endpoints.return_value = {
            "checked": True,
            "reason": None,
            "endpoints": [{"file": "src/lib.rs", "handler": "handler", "path": "/v"}],
        }
        evidence = scan_repository(
            repo,
            check_licenses=False,
            scan_git_history=False,
            map_schema=False,
            check_static_analysis=False,
            analyze_architecture=False,
            check_hotspots=False,
        )

    stored = evidence["security"]["dependency_vulnerabilities"]["findings"][0]
    assert stored["reachability"]["status"] == "package_call_reachable"
    assert stored["reachability"]["calls"] == [{"path": "src/lib.rs", "line": 2}]


def test_scan_repository_enriches_pypi_sca_with_internal_route_graph(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "app.py").write_text(
        "import sample_lib.api as api\ndef handler(request):\n    return api.parse(request.data)\n",
        encoding="utf-8",
    )
    finding = {
        "ecosystem": "PyPI",
        "package": "sample-lib",
        "installed_version": "1.2.3",
        "advisory_id": "PYSEC-2026-1234",
    }
    with (
        patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check,
        patch("aletheore.evidence.map_api_endpoints") as mock_endpoints,
    ):
        mock_check.return_value = {"checked": True, "reason": None, "findings": [finding]}
        mock_endpoints.return_value = {
            "checked": True,
            "reason": None,
            "endpoints": [{"file": "app.py", "handler": "handler", "path": "/parse"}],
        }
        evidence = scan_repository(
            repo,
            check_licenses=False,
            scan_git_history=False,
            map_schema=False,
            check_static_analysis=False,
            analyze_architecture=False,
            check_hotspots=False,
        )

    stored = evidence["security"]["dependency_vulnerabilities"]["findings"][0]
    assert stored["reachability"]["status"] == "package_call_reachable"
    assert stored["reachability"]["calls"] == [{"path": "app.py", "line": 3}]


def test_scan_repository_reports_the_same_file_count_across_repeated_scans(tmp_path):
    # _ensure_aletheore_dir_gitignored used to run only in write_evidence,
    # after the file-counting walk below had already happened - so the
    # .gitignore it created was invisible to the scan that created it, but
    # counted by the NEXT scan of the same, otherwise-untouched repo (a real
    # repo scanned twice in a row reported 22 -> 23 -> 23, confirmed
    # empirically). It now runs before any counting, in scan_repository
    # itself, so every scan - including the first - already reflects it.
    repo = make_repo(tmp_path)
    assert not (repo / ".gitignore").exists()

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        first = scan_repository(repo, check_licenses=False)
        assert (repo / ".gitignore").exists()
        second = scan_repository(repo, check_licenses=False)

    first_python = next(e for e in first["repository"]["languages"] if e["name"] == "python")
    second_python = next(e for e in second["repository"]["languages"] if e["name"] == "python")
    assert first_python["file_count"] == second_python["file_count"]


def test_scan_repository_honors_ignored_paths_from_config(tmp_path):
    repo = make_repo(tmp_path)
    vendor = repo / "vendor"
    vendor.mkdir()
    (vendor / "lib.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    (repo / ".aletheore.json").write_text(json.dumps({"ignored_paths": ["vendor/**"]}))
    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    module_paths = {module["path"] for module in evidence["repository"]["modules"]}
    assert "vendor/lib.py" not in module_paths
    secret_paths = {f["path"] for f in evidence["security"]["secrets"]["findings"]}
    assert "vendor/lib.py" not in secret_paths


def test_scan_repository_attributes_a_secret_finding_to_its_containing_function(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text(
        "def get_config():\n"
        '    AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n'
        "    return AWS_KEY\n"
    )
    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False, scan_git_history=False)

    findings = [f for f in evidence["security"]["secrets"]["findings"] if f["path"] == "config.py"]
    assert len(findings) == 1
    assert findings[0]["symbol"] == "get_config"


def test_scan_repository_leaves_a_module_level_secret_finding_with_no_symbol(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False, scan_git_history=False)

    findings = [f for f in evidence["security"]["secrets"]["findings"] if f["path"] == "config.py"]
    assert len(findings) == 1
    assert findings[0]["symbol"] is None


def test_scan_repository_does_not_attach_symbol_to_history_findings(tmp_path):
    # History findings reflect a past commit's diff, not the current
    # working tree the module graph describes - attaching today's symbol
    # name to a bygone line would misdescribe code that may have since
    # moved, been renamed, or been deleted. They also carry no "line" at
    # all (see find_secrets_in_history), so there's nothing to look up.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text("def get_config():\n    return 1\n")
    run(repo, "init", "-b", "main")
    run(repo, "config", "user.email", "a@example.com")
    run(repo, "config", "user.name", "Alice")
    run(repo, "add", ".")
    run(repo, "commit", "-m", "init")
    (repo / "leaked.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    run(repo, "add", ".")
    run(repo, "commit", "-m", "oops")
    run(repo, "rm", "leaked.py")
    run(repo, "commit", "-m", "remove leaked key")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    history_findings = evidence["security"]["secrets"]["history_findings"]
    assert len(history_findings) == 1
    assert "symbol" not in history_findings[0]


def test_scan_repository_handles_no_git_history(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")
    evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)
    assert evidence["git"]["available"] is False
    assert evidence["git"]["reason"] == "not a git repository"
    assert "dead_code" in evidence["repository"]
    assert "hotspots" not in evidence["git"]


def test_scan_repository_includes_dead_code_and_hotspots(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "a@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "A"], cwd=repo, check=True)
    (repo / "main.py").write_text("def run():\n    pass\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=repo, check=True)

    evidence = scan_repository(
        repo,
        check_vulnerabilities=False,
        scan_git_history=False,
        check_licenses=False,
        map_endpoints=False,
    )

    assert "dead_code" in evidence["repository"]
    assert "unreachable_modules" in evidence["repository"]["dead_code"]
    assert "hotspots" in evidence["git"]
    assert evidence["git"]["hotspots"][0]["path"] == "main.py"


def test_scan_repository_skips_architecture_analysis_when_disabled(tmp_path):
    """Clustering (greedy_modularity_communities) is a global graph
    algorithm with no meaningful incremental version, and is driven by the
    import graph, not function bodies - measured at 1.9s on a 42-module
    repo, the dominant cost of watch.py's incremental rebuild by far.
    Skipping it must still leave the shapes dashboard.py/mcp_server.py
    read (architecture.layer_violations.convention_detected/.violations)
    intact rather than absent, so a watch-mode write doesn't crash them."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("import b\n")
    (repo / "b.py").write_text("x = 1\n")

    evidence = scan_repository(
        repo, check_vulnerabilities=False, check_licenses=False, analyze_architecture=False
    )

    assert evidence["architecture"]["clusters"] == []
    assert evidence["architecture"]["cross_cluster_edges"] == []
    assert evidence["architecture"]["layer_violations"]["convention_detected"] is False
    assert evidence["architecture"]["layer_violations"]["violations"] == []
    # A first version of this placeholder omitted "layers" - passed every
    # assertion above (none of them touch that key) but failed AIR schema
    # validation the moment anything called load_evidence() on it, raising
    # MalformedEvidenceError instead of the shape mismatch this comment's
    # docstring warns about. write_evidence + load_evidence is the real
    # round trip a watch session's evidence goes through.
    write_evidence(evidence, repo)
    load_evidence(repo)


def test_scan_repository_skips_hotspots_when_disabled(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "a@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "A"], cwd=repo, check=True)
    (repo / "main.py").write_text("def run():\n    pass\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=repo, check=True)

    evidence = scan_repository(
        repo, check_vulnerabilities=False, check_licenses=False, check_hotspots=False
    )

    assert "hotspots" not in evidence["git"]


def test_scan_repository_honors_git_history_depth_cap_env_var(tmp_path, monkeypatch):
    # Proves the hosted scan-worker's ALETHEORE_GIT_HISTORY_DEPTH_CAP env
    # var (set before invoking `aletheore scan` as a subprocess, see
    # scan_worker/jobs.py's _run_scan) actually reaches analyze_git - this
    # is what keeps a cold sync of an oversized repo from OOMing before any
    # persistence-layer code even runs. Local scans default to the same
    # 50k cap (test below); the env var overrides it.
    repo = make_repo(tmp_path)
    for i in range(4):
        (repo / "main.py").write_text(f"def hello():\n    return {i}\n")
        run(repo, "add", "-A")
        run(repo, "commit", "-q", "-m", f"change {i}")

    monkeypatch.setenv("ALETHEORE_GIT_HISTORY_DEPTH_CAP", "2")
    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    assert evidence["git"]["total_commits"] == 5
    assert evidence["git"]["history_depth_limited"] is True


def test_history_stays_flagged_as_depth_limited_on_a_warm_rescan(tmp_path, monkeypatch):
    # The capped baseline is never backfilled by later incremental syncs, so a
    # second scan of the same repo must still say its history is partial.
    repo = make_repo(tmp_path)
    for i in range(4):
        (repo / "main.py").write_text(f"def hello():\n    return {i}\n")
        run(repo, "add", "-A")
        run(repo, "commit", "-q", "-m", f"change {i}")
    monkeypatch.setenv("ALETHEORE_GIT_HISTORY_DEPTH_CAP", "2")
    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        first = scan_repository(repo, check_licenses=False)
        write_evidence(first, repo)
        (repo / "main.py").write_text("def hello():\n    return 99\n")
        run(repo, "add", "-A")
        run(repo, "commit", "-q", "-m", "one more")
        second = scan_repository(repo, check_licenses=False)
    assert first["git"]["history_depth_limited"] is True
    assert second["git"]["history_depth_limited"] is True


def test_scan_repository_honors_secrets_history_depth_cap_env_var(tmp_path, monkeypatch):
    # Separate env var from the git-graph cap above - `git log -p` (full
    # diffs, used for secrets-in-history) is far more expensive per commit
    # than the graph engine's --name-only walk, so it's tunable
    # independently. Local scans default to the same 20k cap as hosted.
    repo = make_repo(tmp_path)
    monkeypatch.setenv("ALETHEORE_SECRETS_HISTORY_DEPTH_CAP", "7")
    with (
        patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check,
        patch("aletheore.evidence.find_secrets_in_history") as mock_history,
    ):
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        mock_history.return_value = {"history_scanned_commits": 0, "history_findings": []}
        scan_repository(repo, check_licenses=False)


def test_scan_repository_reuses_unchanged_scan_cache_env_var(tmp_path, monkeypatch):
    # Proves the hosted scan-worker's ALETHEORE_UNCHANGED_SCAN_CACHE env var
    # (a JSON file path, set before invoking `aletheore scan` as a
    # subprocess against a persistent per-repo checkout - see
    # scan_worker/jobs.py) actually reaches build_module_graph/
    # map_api_endpoints, so files known unchanged since the last scan are
    # never re-parsed. Unset by default for a developer scanning locally.
    repo = make_repo(tmp_path)
    (repo / "unchanged.py").write_text("def cached():\n    pass\n")
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "add unchanged.py")

    # Deliberately WRONG relative to unchanged.py's real content ("def
    # cached(): pass") - proves the cached dict is used verbatim rather
    # than the file being re-parsed (a real parse would never produce
    # this name).
    cache_path = tmp_path / "cache.json"
    cache_path.write_text(json.dumps({
        "modules": {
            "unchanged.py": {
                "path": "unchanged.py",
                "language": "python",
                "imports": [],
                "imported_by": [],
                "symbols": {
                    "functions": [{"name": "definitely_not_a_real_parse", "start_line": 1, "end_line": 2}],
                    "classes": [],
                },
            }
        },
        "endpoints": {"unchanged.py": []},
    }))
    monkeypatch.setenv("ALETHEORE_UNCHANGED_SCAN_CACHE", str(cache_path))

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    by_path = {m["path"]: m for m in evidence["repository"]["modules"]}
    assert "definitely_not_a_real_parse" in [f["name"] for f in by_path["unchanged.py"]["symbols"]["functions"]]


def test_scan_repository_ignores_missing_unchanged_scan_cache_file(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    monkeypatch.setenv("ALETHEORE_UNCHANGED_SCAN_CACHE", str(tmp_path / "does-not-exist.json"))

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    assert evidence["repository"]["modules"]


def test_scan_repository_writes_a_local_scan_cache(tmp_path):
    # A plain local `aletheore scan` (no hosted-worker env var) had no
    # incremental path at all - every scan re-parsed every file from
    # scratch, even on an unchanged repo. This proves the CLI's own
    # self-contained cache actually gets written after a scan.
    repo = make_repo(tmp_path)
    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        scan_repository(repo, check_licenses=False)

    cache_path = repo / ".aletheore" / "scan-cache.json"
    assert cache_path.exists()
    cache = json.loads(cache_path.read_text())
    assert "main.py" in cache["hashes"]
    assert cache["modules"]["main.py"]["path"] == "main.py"


def test_scan_repository_reuses_local_scan_cache_for_an_unchanged_file(tmp_path):
    # Same "deliberately wrong cached data" proof as the hosted env-var
    # test above, but for the CLI's own automatic local cache: a second
    # scan of an unchanged file must reuse the cached module dict verbatim
    # rather than re-parsing, which a real parse could never produce.
    repo = make_repo(tmp_path)
    (repo / "unchanged.py").write_text("def cached():\n    pass\n")
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "add unchanged.py")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        scan_repository(repo, check_licenses=False)

    cache_path = repo / ".aletheore" / "scan-cache.json"
    cache = json.loads(cache_path.read_text())
    cache["modules"]["unchanged.py"]["symbols"]["functions"] = [
        {"name": "definitely_not_a_real_parse", "start_line": 1, "end_line": 2}
    ]
    cache_path.write_text(json.dumps(cache))

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    by_path = {m["path"]: m for m in evidence["repository"]["modules"]}
    assert "definitely_not_a_real_parse" in [
        f["name"] for f in by_path["unchanged.py"]["symbols"]["functions"]
    ]


def test_scan_repository_reparses_a_file_that_changed_since_the_local_cache(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "changing.py").write_text("def before():\n    pass\n")
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "add changing.py")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        scan_repository(repo, check_licenses=False)

    (repo / "changing.py").write_text("def after():\n    pass\n")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    by_path = {m["path"]: m for m in evidence["repository"]["modules"]}
    assert "after" in [f["name"] for f in by_path["changing.py"]["symbols"]["functions"]]
    assert "before" not in [f["name"] for f in by_path["changing.py"]["symbols"]["functions"]]


def test_scan_repository_reports_no_cache_found_on_a_first_scan(tmp_path):
    # A CLI user who only ever sees "Scanning..." has no way to know a scan
    # is cached at all - a fast repeat scan would otherwise read as
    # suspicious (did it actually check everything?) rather than as the
    # cache working as intended.
    repo = make_repo(tmp_path)
    (repo / "main.py").write_text("x = 1\n")
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "add main.py")

    messages = []
    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        scan_repository(repo, check_licenses=False, progress=messages.append)

    assert any("No previous scan cache found" in m for m in messages)
    assert not any("Reusing cached results" in m for m in messages)


def test_scan_repository_reports_reused_file_count_on_a_cached_scan(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "unchanged.py").write_text("def cached():\n    pass\n")
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "add unchanged.py")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        scan_repository(repo, check_licenses=False)

    messages = []
    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        scan_repository(repo, check_licenses=False, progress=messages.append)

    # make_repo's own main.py + requirements.txt fixture files are also
    # unchanged on this second scan, so the count is >1, not exactly the 1
    # file this test itself adds - assert the message shape, not the exact
    # count, so this doesn't depend on make_repo's fixture contents.
    assert any(
        m.startswith("Reusing cached results for ") and "unchanged file" in m for m in messages
    )
    assert not any("No previous scan cache found" in m for m in messages)


def test_scan_repository_ignores_local_cache_when_hosted_cache_env_var_is_set(tmp_path, monkeypatch):
    # The hosted worker's own cache must always take priority - a plain
    # local cache left over on the same machine (e.g. a developer testing
    # both paths) must never interfere with it.
    repo = make_repo(tmp_path)
    (repo / "unchanged.py").write_text("def cached():\n    pass\n")
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "add unchanged.py")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        scan_repository(repo, check_licenses=False)

    local_cache_path = repo / ".aletheore" / "scan-cache.json"
    local_cache = json.loads(local_cache_path.read_text())
    local_cache["modules"]["unchanged.py"]["symbols"]["functions"] = [
        {"name": "should_never_be_used", "start_line": 1, "end_line": 2}
    ]
    local_cache_path.write_text(json.dumps(local_cache))

    hosted_cache_path = tmp_path / "hosted-cache.json"
    hosted_cache_path.write_text(json.dumps({"modules": {}, "endpoints": {}}))
    monkeypatch.setenv("ALETHEORE_UNCHANGED_SCAN_CACHE", str(hosted_cache_path))

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    by_path = {m["path"]: m for m in evidence["repository"]["modules"]}
    assert "should_never_be_used" not in [
        f["name"] for f in by_path["unchanged.py"]["symbols"]["functions"]
    ]
    assert "cached" in [f["name"] for f in by_path["unchanged.py"]["symbols"]["functions"]]


def test_scan_repository_reparses_when_local_cache_has_no_version_stamp(tmp_path):
    # A cache written before this version stamp existed (or by a scanner
    # upgrade whose parsing logic changed but whose file content hashes
    # happen not to) must not be trusted just because a content hash
    # matches - the content hash alone says nothing about whether the code
    # that produced the cached parse result is still the code that would
    # produce it today.
    repo = make_repo(tmp_path)
    (repo / "unchanged.py").write_text("def cached():\n    pass\n")
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "add unchanged.py")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        scan_repository(repo, check_licenses=False)

    local_cache_path = repo / ".aletheore" / "scan-cache.json"
    local_cache = json.loads(local_cache_path.read_text())
    local_cache.pop("aletheore_version", None)
    local_cache["modules"]["unchanged.py"]["symbols"]["functions"] = [
        {"name": "stale_from_before_a_scanner_upgrade", "start_line": 1, "end_line": 2}
    ]
    local_cache_path.write_text(json.dumps(local_cache))

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    by_path = {m["path"]: m for m in evidence["repository"]["modules"]}
    assert "stale_from_before_a_scanner_upgrade" not in [
        f["name"] for f in by_path["unchanged.py"]["symbols"]["functions"]
    ]
    assert "cached" in [f["name"] for f in by_path["unchanged.py"]["symbols"]["functions"]]


def test_scan_repository_reparses_when_local_cache_version_does_not_match(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "unchanged.py").write_text("def cached():\n    pass\n")
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "add unchanged.py")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        scan_repository(repo, check_licenses=False)

    local_cache_path = repo / ".aletheore" / "scan-cache.json"
    local_cache = json.loads(local_cache_path.read_text())
    local_cache["aletheore_version"] = "0.0.1-different-from-installed"
    local_cache["modules"]["unchanged.py"]["symbols"]["functions"] = [
        {"name": "stale_from_a_different_scanner_version", "start_line": 1, "end_line": 2}
    ]
    local_cache_path.write_text(json.dumps(local_cache))

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    by_path = {m["path"]: m for m in evidence["repository"]["modules"]}
    assert "stale_from_a_different_scanner_version" not in [
        f["name"] for f in by_path["unchanged.py"]["symbols"]["functions"]
    ]
    assert "cached" in [f["name"] for f in by_path["unchanged.py"]["symbols"]["functions"]]


def test_scan_repository_writes_the_current_version_into_the_local_scan_cache(tmp_path):
    from aletheore import __version__

    repo = make_repo(tmp_path)
    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        scan_repository(repo, check_licenses=False)

    cache = json.loads((repo / ".aletheore" / "scan-cache.json").read_text())
    assert cache["aletheore_version"] == __version__


@pytest.mark.parametrize("stamp", [None, "older-parser-build"])
def test_scan_cache_reparses_modules_and_endpoints_after_code_change(tmp_path, stamp):
    # Source bytes and package version stay unchanged: a missing/old code stamp
    # must still invalidate BOTH cached parse products, not just the module graph.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text(
        "from flask import Flask\napp = Flask(__name__)\n"
        "@app.get('/fresh')\ndef handler():\n    return 'ok'\n", encoding="utf-8",
    )
    options = dict(
        check_vulnerabilities=False, check_licenses=False, check_static_analysis=False,
        scan_git_history=False, map_schema=False, analyze_architecture=False, check_hotspots=False,
    )
    first = scan_repository(repo, **options)
    cache_path = repo / ".aletheore" / "scan-cache.json"
    cache = json.loads(cache_path.read_text(encoding="utf-8"))
    assert cache["code_version"]
    assert first["repository"]["api_endpoints"]["endpoints"]
    if stamp is None:
        cache.pop("code_version")
    else:
        cache["code_version"] = stamp
    cache["modules"]["app.py"]["symbols"]["functions"][0]["name"] = "stale_handler"
    cache["endpoints"]["app.py"][0]["path"] = "/stale"
    cache_path.write_text(json.dumps(cache), encoding="utf-8")

    second = scan_repository(repo, **options)

    assert second["repository"]["modules"] == first["repository"]["modules"]
    assert second["repository"]["api_endpoints"] == first["repository"]["api_endpoints"]
    assert json.loads(cache_path.read_text(encoding="utf-8"))["code_version"] not in (None, stamp)


@pytest.mark.parametrize("changed", ["graph", "endpoints", "grammar"])
def test_scan_cache_code_stamp_tracks_parser_and_grammar_changes(tmp_path, monkeypatch, changed):
    from aletheore import endpoints, file_cache
    from aletheore.evidence import _scan_cache_code_version
    from aletheore.scanner import graph

    graph_path, endpoints_path = tmp_path / "graph.py", tmp_path / "endpoints.py"
    graph_path.write_text("parser build 1", encoding="utf-8")
    endpoints_path.write_text("endpoint build 1", encoding="utf-8")
    monkeypatch.setattr(graph, "__file__", str(graph_path))
    monkeypatch.setattr(endpoints, "__file__", str(endpoints_path))
    monkeypatch.setattr(file_cache, "_code_versions", {})
    monkeypatch.setattr(file_cache, "_grammar_versions", lambda: "grammar build 1")
    before = _scan_cache_code_version()

    if changed == "grammar":
        monkeypatch.setattr(file_cache, "_grammar_versions", lambda: "grammar build 2")
    else:
        path = graph_path if changed == "graph" else endpoints_path
        path.write_text("updated parser logic", encoding="utf-8")
    # The shared fingerprint memo is process-local; a new CLI invocation starts empty.
    file_cache._code_versions.clear()

    assert _scan_cache_code_version() != before


def test_scan_repository_ignores_local_cache_when_disabled_via_env_var(tmp_path, monkeypatch):
    # A repo author fully controls both a committed file's content AND a
    # committed .aletheore/scan-cache.json - the cache is only keyed by a
    # plain (unkeyed) content hash, so nothing stops them from shipping a
    # cache entry whose hash matches their real file but whose cached
    # "parse result" claims something else entirely (e.g. hides a real
    # import or a risky call). On the hosted path this cache file never
    # legitimately survives between scans anyway (each scan clones a fresh,
    # throwaway checkout), so ALETHEORE_DISABLE_LOCAL_SCAN_CACHE lets that
    # path opt fully out - proving here that a poisoned committed cache is
    # then completely ignored rather than trusted.
    repo = make_repo(tmp_path)
    (repo / "unchanged.py").write_text("def cached():\n    pass\n")
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "add unchanged.py")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        scan_repository(repo, check_licenses=False)

    # Poison the cache with a fabricated parse result matching the file's
    # real (unforged) content hash - exactly what a malicious repo author
    # can commit themselves.
    local_cache_path = repo / ".aletheore" / "scan-cache.json"
    local_cache = json.loads(local_cache_path.read_text())
    local_cache["modules"]["unchanged.py"]["symbols"]["functions"] = [
        {"name": "should_never_be_used", "start_line": 1, "end_line": 2}
    ]
    local_cache_path.write_text(json.dumps(local_cache))

    monkeypatch.setenv("ALETHEORE_DISABLE_LOCAL_SCAN_CACHE", "1")
    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    by_path = {m["path"]: m for m in evidence["repository"]["modules"]}
    assert "should_never_be_used" not in [
        f["name"] for f in by_path["unchanged.py"]["symbols"]["functions"]
    ]
    assert "cached" in [f["name"] for f in by_path["unchanged.py"]["symbols"]["functions"]]


def test_scan_repository_does_not_write_local_cache_when_disabled_via_env_var(tmp_path, monkeypatch):
    # Writing is skipped too, not just reading - a hosted scan that wrote a
    # fresh (correct) cache file into the throwaway checkout would provide
    # no benefit (the checkout is deleted after the scan) and would only
    # add confusion if that directory were ever inspected or persisted by
    # some future change.
    repo = make_repo(tmp_path)
    monkeypatch.setenv("ALETHEORE_DISABLE_LOCAL_SCAN_CACHE", "1")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        scan_repository(repo, check_licenses=False)

    assert not (repo / ".aletheore" / "scan-cache.json").exists()


def test_write_evidence_creates_aletheore_dir(tmp_path):
    repo = make_repo(tmp_path)
    evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)
    written_path = write_evidence(evidence, repo)

    assert written_path == repo / ".aletheore" / "air.json"
    assert written_path.exists()
    loaded = json.loads(written_path.read_text())
    assert loaded["aletheore_version"] == EVIDENCE_VERSION


def test_write_evidence_also_writes_a_toon_copy(tmp_path):
    import toon

    repo = make_repo(tmp_path)
    evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)
    write_evidence(evidence, repo)

    toon_path = repo / ".aletheore" / "air.toon"
    assert toon_path.exists()
    assert toon.decode(toon_path.read_text()) == evidence


def test_write_evidence_writes_compact_json(tmp_path):
    repo = make_repo(tmp_path)
    evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)
    text = write_evidence(evidence, repo).read_text()
    assert "\n" not in text and ": " not in text.split('"repo_path"')[0]
    assert json.loads(text) == json.loads(json.dumps(evidence))


def test_large_evidence_defers_air_toon_until_audit_needs_it(tmp_path, monkeypatch):
    # Huge repos (the Linux kernel: 199s of TOON encoding) skip air.toon during
    # scan, drop any stale copy, and ensure_air_toon builds it on first use.
    import toon

    import aletheore.evidence as ev

    repo = make_repo(tmp_path)
    evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)
    toon_path = repo / ".aletheore" / "air.toon"
    toon_path.parent.mkdir(parents=True, exist_ok=True)
    toon_path.write_text("stale copy from an earlier scan")

    monkeypatch.setattr(ev, "TOON_INLINE_MAX_JSON_CHARS", 10)
    write_evidence(evidence, repo)
    assert not toon_path.exists()

    assert ev.ensure_air_toon(repo) == toon_path
    assert toon.decode(toon_path.read_text()) == json.loads(json.dumps(evidence))

    built_at = toon_path.stat().st_mtime_ns
    ev.ensure_air_toon(repo)
    assert toon_path.stat().st_mtime_ns == built_at


def test_ensure_air_toon_rebuilds_when_air_json_is_newer(tmp_path):
    import os

    import toon

    from aletheore.evidence import ensure_air_toon

    repo = make_repo(tmp_path)
    evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)
    write_evidence(evidence, repo)
    json_path = repo / ".aletheore" / "air.json"
    toon_path = repo / ".aletheore" / "air.toon"
    toon_path.write_text("outdated")
    os.utime(toon_path, (1, 1))
    ensure_air_toon(repo)
    assert toon.decode(toon_path.read_text()) == json.loads(json_path.read_text())


def test_ensure_air_toon_preserves_pre_encoded_evidence_written_after_the_json_placeholder(tmp_path):
    # Real bug (PR #985): run_managed_audit_api_job's string-evidence path
    # used to write air.toon (the real, pre-encoded evidence) before
    # air.json (a {"managed_evidence": true} placeholder) - air.json's
    # mtime ended up newer, so this function's own staleness check treated
    # air.toon as stale and rebuilt it FROM air.json, clobbering the real
    # evidence with an encoding of the placeholder right before
    # run_reasoning_phase's LLM adapter read it. The fix writes air.json
    # first and air.toon second (same order write_evidence already uses),
    # so air.toon's mtime is never older and never gets rebuilt from it.
    from aletheore.evidence import ensure_air_toon

    repo = make_repo(tmp_path)
    aletheore_dir = repo / ".aletheore"
    aletheore_dir.mkdir(parents=True, exist_ok=True)
    json_path = aletheore_dir / "air.json"
    toon_path = aletheore_dir / "air.toon"

    json_path.write_text(json.dumps({"managed_evidence": True}))
    toon_path.write_text("real pre-encoded evidence")

    ensure_air_toon(repo)

    assert toon_path.read_text() == "real pre-encoded evidence"


def test_write_evidence_pins_utf8_encoding_for_both_air_json_and_air_toon(tmp_path, monkeypatch):
    # Real bug: both write_text() calls in write_evidence() used to omit
    # encoding entirely, falling back to Path.write_text()'s
    # locale-dependent default. On POSIX that default is UTF-8 (so this
    # never surfaced in local dev or CI, both POSIX), but Windows' default
    # text encoding is still the legacy ANSI codepage (e.g. cp1252), not
    # UTF-8 - unlike this same file's own explicit-encoding convention two
    # functions up in _ensure_aletheore_dir_gitignored. Evidence carries
    # arbitrary non-ASCII bytes straight out of the scanned repo's own
    # source (docstrings, string literals, file paths) with no
    # sanitization, so a Windows scan writing air.json/air.toon without a
    # pinned encoding either crashes mid-scan with UnicodeEncodeError or
    # silently writes codepage-mangled bytes that a UTF-8 reader (this MCP
    # server, CI, a different OS) can't decode back correctly.
    #
    # A real cp1252-default Windows environment can't be faithfully
    # simulated here: Path.write_text()'s no-encoding fallback resolves via
    # a C-level locale lookup, not the patchable locale.getpreferredencoding
    # Python function (confirmed directly - patching it has no effect on
    # write_text()'s actual chosen encoding). So this asserts the fix at
    # the level that's actually deterministic across every OS: that both
    # calls pass encoding="utf-8" explicitly, exactly as the codebase's own
    # established convention already does one call above them.
    original_write_text = Path.write_text
    seen_encodings: dict[str, object] = {}

    def spy_write_text(self, data, *args, **kwargs):
        # write_evidence writes to a sibling temp file and renames it over the
        # target (see _atomic_write_text), so the name seen here is
        # "air.json.<pid>.<thread>.tmp"; key it by the final file name.
        final_name = re.sub(r"\.\d+\.\d+\.tmp$", "", self.name)
        seen_encodings[final_name] = kwargs.get("encoding")
        return original_write_text(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", spy_write_text)

    repo = make_repo(tmp_path)
    evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)
    write_evidence(evidence, repo)

    assert seen_encodings["air.json"] == "utf-8"
    assert seen_encodings["air.toon"] == "utf-8"


def test_air_toon_unicode_content_cannot_be_written_with_a_windows_legacy_codepage():
    # Confirmed live on an actual Windows machine: a real scan crashed
    # writing air.toon (after air.json had already been written
    # successfully) because the scanned repo's own source contained U+2220
    # ("angle", the math symbol - not exotic, an ordinary character a
    # comment or docstring can contain). Windows' pre-UTF-8 default text
    # encoding (a legacy codepage, e.g. cp1252) can't represent it at all,
    # so the old write_text(to_toon(evidence)) call with no encoding raised
    # UnicodeEncodeError - which the surrounding try/except here only ever
    # caught for ToonEncodingError (raised inside to_toon() itself), not for
    # exceptions from the write_text() call, so it wasn't caught anywhere
    # and crashed the whole command. UTF-8 (this codebase's now-pinned
    # encoding, see the test above) represents every Unicode codepoint, so
    # pinning it closes this off entirely rather than needing to also widen
    # the except clause to paper over it.
    import pytest

    from aletheore.toon_encoding import to_toon

    evidence = minimal_air_evidence()
    evidence["repo_path"] = "C:/Users/example/\u2220-project"
    encoded = to_toon(evidence)

    with pytest.raises(UnicodeEncodeError):
        encoded.encode("cp1252")

    encoded.encode("utf-8")  # never raises - this is what write_evidence now pins


def test_load_evidence_file_reads_air_json_with_pinned_utf8_encoding(tmp_path, monkeypatch):
    # Same root cause as the write-side test above, on the read path:
    # load_evidence_file's read_text() call used to omit encoding, so on a
    # non-UTF-8-default platform it would decode air.json's UTF-8 bytes
    # (written by the now-fixed write side) using the wrong codepage,
    # corrupting or crashing on any non-ASCII content instead of reading it
    # back correctly.
    evidence_path = tmp_path / "air.json"
    evidence_path.write_text(json.dumps(minimal_air_evidence()), encoding="utf-8")

    original_read_text = Path.read_text
    seen_encodings: dict[str, object] = {}

    def spy_read_text(self, *args, **kwargs):
        seen_encodings[self.name] = kwargs.get("encoding")
        return original_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy_read_text)

    load_evidence_file(evidence_path)

    assert seen_encodings["air.json"] == "utf-8"


def test_write_evidence_survives_a_toon_encoding_failure(tmp_path, monkeypatch):
    import pytest

    from aletheore.toon_encoding import ToonEncodingError

    def _boom(_data):
        raise ToonEncodingError("simulated failure")

    monkeypatch.setattr("aletheore.evidence.to_toon", _boom)

    repo = make_repo(tmp_path)
    evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)

    with pytest.warns(UserWarning, match="could not write .aletheore/air.toon"):
        written_path = write_evidence(evidence, repo)

    # air.json (the file that actually matters) is written regardless -
    # a TOON encoding failure must never take scan down with it.
    assert written_path.exists()
    assert not (repo / ".aletheore" / "air.toon").exists()


def test_write_evidence_adds_aletheore_dir_to_a_missing_gitignore(tmp_path):
    repo = make_repo(tmp_path)
    evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)

    write_evidence(evidence, repo)

    assert (repo / ".gitignore").read_text() == ".aletheore/\n"


def test_write_evidence_appends_to_an_existing_gitignore(tmp_path):
    repo = make_repo(tmp_path)
    (repo / ".gitignore").write_text("*.pyc\n")
    evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)

    write_evidence(evidence, repo)

    assert (repo / ".gitignore").read_text() == "*.pyc\n.aletheore/\n"


def test_write_evidence_does_not_duplicate_an_existing_aletheore_gitignore_entry(tmp_path):
    repo = make_repo(tmp_path)
    (repo / ".gitignore").write_text(".aletheore/\n")
    evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)

    write_evidence(evidence, repo)

    assert (repo / ".gitignore").read_text() == ".aletheore/\n"


def test_write_evidence_does_not_touch_gitignore_outside_a_git_repo(tmp_path):
    repo = tmp_path / "not-a-git-repo"
    repo.mkdir()
    (repo / "main.py").write_text("def hello():\n    return 1\n")
    evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)

    write_evidence(evidence, repo)

    assert not (repo / ".gitignore").exists()


def test_scan_repository_includes_security_block(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    assert "security" in evidence
    assert "secrets" in evidence["security"]
    assert evidence["security"]["secrets"]["scanned_files"] >= 1
    assert evidence["security"]["dependency_vulnerabilities"]["checked"] is True
    mock_check.assert_called_once()


def test_scan_repository_skips_vulnerability_check_when_disabled(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)

    mock_check.assert_not_called()
    assert evidence["security"]["dependency_vulnerabilities"] == {
        "checked": False,
        "reason": "skipped (--no-check-vulnerabilities)",
        "findings": [],
    }


def test_scan_repository_includes_architecture_block(tmp_path):
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "app" / "__init__.py").write_text("")
    (repo / "app" / "a.py").write_text("from app import b\n")
    (repo / "app" / "b.py").write_text("x = 1\n")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    assert "architecture" in evidence
    assert "clusters" in evidence["architecture"]
    assert "cross_cluster_edges" in evidence["architecture"]
    assert "layer_violations" in evidence["architecture"]
    assert evidence["architecture"]["layer_violations"]["convention_detected"] is False


def test_scan_repository_includes_ai_usage_in_repository_block(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("openai==1.30.0\n")
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    assert "ai_usage" in evidence["repository"]
    names = {p["name"] for p in evidence["repository"]["ai_usage"]["providers"]}
    assert "openai" in names


def test_scan_repository_includes_database_in_repository_block(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("sqlalchemy==2.0.0\n")
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    assert "database" in evidence["repository"]
    names = {p["name"] for p in evidence["repository"]["database"]["orm_frameworks"]}
    assert "sqlalchemy" in names


def test_scan_repository_includes_infrastructure_and_environment_variables(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "docker-compose.yml").write_text("services:\n  web:\n    image: nginx\n")
    (repo / ".env.example").write_text("FOO=bar\n")
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    assert evidence["repository"]["infrastructure"]["docker_compose_services"] == [
        {"file": "docker-compose.yml", "services": ["web"]}
    ]
    assert evidence["repository"]["environment_variables"]["declared"] == [
        {"name": "FOO", "source": ".env.example"}
    ]
    assert evidence["repository"]["environment_variables"]["unused"] == [
        {"name": "FOO", "source": ".env.example"}
    ]


def test_scan_repository_includes_policy_docs_in_repository_block(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "LICENSE").write_text("MIT")
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    names = {d["name"] for d in evidence["repository"]["policy_docs"]}
    assert "license" in names


def test_scan_repository_includes_history_findings_in_secrets_block(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    secrets = evidence["security"]["secrets"]
    assert "history_scanned_commits" in secrets
    assert "history_findings" in secrets


def test_scan_repository_skips_history_scan_when_disabled(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        with patch("aletheore.evidence.find_secrets_in_history") as mock_history:
            evidence = scan_repository(repo, scan_git_history=False, check_licenses=False)

    mock_history.assert_not_called()
    secrets = evidence["security"]["secrets"]
    assert secrets["history_scanned_commits"] == 0
    assert secrets["history_findings"] == []


def test_scan_repository_applies_aletheore_json_config(tmp_path):
    repo = tmp_path / "repo"
    (repo / "app" / "biz").mkdir(parents=True)
    (repo / "app" / "routers").mkdir(parents=True)
    (repo / "app" / "biz" / "order.py").write_text("x = 1\n")
    (repo / "app" / "routers" / "orders.py").write_text("from app.biz import order\n")
    (repo / ".aletheore.json").write_text('{"layer_markers": {"biz": 1}}')

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, scan_git_history=False, check_licenses=False)

    assert evidence["architecture"]["config_applied"] == {
        "layer_markers": {"biz": 1},
        "cluster_resolution": 1.0,
    }
    assert evidence["architecture"]["layer_violations"]["convention_detected"] is True


def test_scan_repository_config_applied_is_none_without_aletheore_json(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, scan_git_history=False, check_licenses=False)

    assert evidence["architecture"]["config_applied"] is None


def test_scan_repository_applies_dead_code_entry_points_config(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "worker.py").write_text("def run():\n    pass\n")
    (repo / ".aletheore.json").write_text('{"dead_code_entry_points": ["worker.py"]}')

    evidence = scan_repository(repo, scan_git_history=False, check_licenses=False)

    assert "worker.py" in evidence["repository"]["dead_code"]["entry_points_detected"]
    assert evidence["repository"]["dead_code"]["unreachable_modules"] == []


def test_scan_repository_applies_a_secrets_baseline_end_to_end(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        first_scan = scan_repository(repo, scan_git_history=False, check_licenses=False)

    finding = first_scan["security"]["secrets"]["findings"][0]
    assert finding["accepted"] is False

    (repo / ".aletheore.json").write_text(
        json.dumps(
            {
                "accepted_secrets": [
                    {
                        "path": finding["path"],
                        "pattern": finding["pattern"],
                        "match_preview": finding["match_preview"],
                    }
                ]
            }
        )
    )

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check:
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        second_scan = scan_repository(repo, scan_git_history=False, check_licenses=False)

    assert second_scan["security"]["secrets"]["findings"][0]["accepted"] is True


def test_scan_repository_includes_dependency_licenses_block(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_vuln:
        mock_vuln.return_value = {"checked": True, "reason": None, "findings": []}
        with patch("aletheore.evidence.check_dependency_licenses") as mock_licenses:
            mock_licenses.return_value = {
                "checked": True,
                "reason": None,
                "repo_license": {"category": "permissive", "detected_from": "LICENSE text match"},
                "findings": [],
            }
            evidence = scan_repository(repo)

    mock_licenses.assert_called_once()
    assert evidence["security"]["dependency_licenses"]["checked"] is True
    assert evidence["security"]["dependency_licenses"]["repo_license"]["category"] == "permissive"


def test_scan_repository_skips_license_check_when_disabled(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_vuln:
        mock_vuln.return_value = {"checked": True, "reason": None, "findings": []}
        with patch("aletheore.evidence.check_dependency_licenses") as mock_licenses:
            evidence = scan_repository(repo, check_licenses=False)

    mock_licenses.assert_not_called()
    assert evidence["security"]["dependency_licenses"] == {
        "checked": False,
        "reason": "skipped (--no-check-licenses)",
        "repo_license": {"category": "unknown", "detected_from": None},
        "findings": [],
    }


def test_scan_repository_includes_api_endpoints_block(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text('@app.route("/users")\ndef list_users():\n    pass\n')

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_vuln:
        mock_vuln.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    assert evidence["repository"]["api_endpoints"]["checked"] is True
    paths = {e["path"] for e in evidence["repository"]["api_endpoints"]["endpoints"]}
    assert "/users" in paths


def test_scan_repository_skips_endpoint_mapping_when_disabled(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text('@app.route("/users")\ndef list_users():\n    pass\n')

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_vuln:
        mock_vuln.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False, map_endpoints=False)

    assert evidence["repository"]["api_endpoints"] == {
        "checked": False,
        "reason": "skipped (--no-map-endpoints)",
        "endpoints": [],
    }


def test_scan_repository_reports_progress_through_major_phases(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    messages = []
    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_vuln:
        mock_vuln.return_value = {"checked": True, "reason": None, "findings": []}
        scan_repository(repo, check_licenses=False, progress=messages.append)

    assert any("module dependency graph" in m for m in messages)
    assert any("git history" in m for m in messages)
    assert messages[-1] == "Done"


def test_scan_repository_progress_is_optional(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_vuln:
        mock_vuln.return_value = {"checked": True, "reason": None, "findings": []}
        evidence = scan_repository(repo, check_licenses=False)

    assert evidence["repository"]["languages"]


def test_write_evidence_never_exposes_a_partial_file_to_a_concurrent_reader(tmp_path):
    """A watcher rewriting air.json while an agent's tool call reads it must
    not hand the reader a truncated file. Path.write_text truncates first and
    writes after, so a reader landing in between saw empty or half a JSON
    document; the atomic swap leaves only whole old or whole new files."""
    import json
    import threading
    import time

    from aletheore.evidence import write_evidence

    (tmp_path / ".aletheore").mkdir()
    # Big enough that a non-atomic write spans many filesystem operations.
    big = {"payload": ["x" * 200] * 4000}
    target = tmp_path / ".aletheore" / "air.json"
    write_evidence({**big, "generation": 0}, tmp_path)

    stop = threading.Event()
    partial: list[str] = []
    reads = 0

    def reader() -> None:
        nonlocal reads
        while not stop.is_set():
            try:
                text = target.read_text(encoding="utf-8")
            except OSError:
                # Windows can refuse the open for an instant during the swap;
                # that is a busy file, not a partial one.
                continue
            reads += 1
            try:
                json.loads(text)
            except ValueError:
                partial.append(text[:80])
            # A real reader opens the file for a moment, not in a tight loop. On
            # Windows an open handle blocks the swap, so a reader that never
            # lets go would only test the fallback, not the atomic path.
            time.sleep(0.001)

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    for generation in range(1, 60):
        write_evidence({**big, "generation": generation}, tmp_path)
    stop.set()
    thread.join(timeout=10)

    assert reads > 0
    assert not partial, f"reader saw {len(partial)} partial file(s), e.g. {partial[0]!r}"


def test_write_evidence_leaves_the_old_file_and_no_temp_file_when_the_swap_fails(tmp_path):
    import os
    from unittest.mock import patch

    from aletheore.evidence import write_evidence

    (tmp_path / ".aletheore").mkdir()
    write_evidence({"generation": "old"}, tmp_path)
    target = tmp_path / ".aletheore" / "air.json"

    with patch("aletheore.evidence.os.replace", side_effect=OSError("disk gone")):
        with pytest.raises(OSError):
            write_evidence({"generation": "new"}, tmp_path)

    assert '"old"' in target.read_text(encoding="utf-8")
    leftovers = [p.name for p in (tmp_path / ".aletheore").iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []
    assert os.path.exists(target)


def test_write_evidence_falls_back_to_writing_in_place_when_a_reader_blocks_the_swap(tmp_path):
    """On Windows a reader holding the file open makes os.replace raise
    PermissionError indefinitely. The scan must still land its evidence (the
    behaviour before atomic writes) rather than fail."""
    from aletheore.evidence import write_evidence

    (tmp_path / ".aletheore").mkdir()
    target = tmp_path / ".aletheore" / "air.json"

    with patch("aletheore.evidence.os.replace", side_effect=PermissionError("in use")), patch(
        "aletheore.evidence._REPLACE_RETRY_DELAY_SECONDS", 0
    ):
        write_evidence({"generation": "fallback"}, tmp_path)

    assert '"fallback"' in target.read_text(encoding="utf-8")
    assert [p.name for p in (tmp_path / ".aletheore").iterdir() if p.name.endswith(".tmp")] == []


def testread_text_with_retry_recovers_from_a_transient_windows_permission_error(tmp_path):
    # The reader-side mirror of the write-side retry above: os.replace's
    # Windows implementation briefly holds the destination exclusively while
    # swapping in new content, and a reader's own read() can land in that
    # instant. Confirmed live on CI's pytest-windows job (test_watch.py's own
    # concurrent-writer test) before this existed.
    from aletheore.evidence import read_text_with_retry

    path = tmp_path / "air.json"
    path.write_text('{"real": "content"}', encoding="utf-8")
    real_read_text = Path.read_text
    calls = {"count": 0}

    def flaky_read_text(self, *args, **kwargs):
        calls["count"] += 1
        if calls["count"] <= 2 and self == path:
            raise PermissionError("in use")
        return real_read_text(self, *args, **kwargs)

    with patch("aletheore.evidence.Path.read_text", flaky_read_text), patch(
        "aletheore.evidence._REPLACE_RETRY_DELAY_SECONDS", 0
    ):
        assert read_text_with_retry(path) == '{"real": "content"}'
    assert calls["count"] == 3


def testread_text_with_retry_reraises_a_persistent_permission_error(tmp_path):
    # A genuine, non-transient permission problem must fail exactly as it
    # would without these retries, not hang or silently swallow it.
    from aletheore.evidence import read_text_with_retry

    path = tmp_path / "air.json"
    path.write_text("{}", encoding="utf-8")

    with patch(
        "aletheore.evidence.Path.read_text", side_effect=PermissionError("permanently denied")
    ), patch("aletheore.evidence._REPLACE_RETRY_DELAY_SECONDS", 0):
        with pytest.raises(PermissionError):
            read_text_with_retry(path)


def test_load_evidence_file_recovers_from_a_transient_windows_permission_error(tmp_path):
    # End-to-end: the real caller every CLI/MCP-server code path goes
    # through must benefit from the retry too, not just the helper in
    # isolation.
    evidence = minimal_air_evidence()
    evidence["aletheore_version"] = EVIDENCE_VERSION
    path = tmp_path / "air.json"
    path.write_text(json.dumps(evidence), encoding="utf-8")
    real_read_text = Path.read_text
    calls = {"count": 0}

    def flaky_read_text(self, *args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1 and self == path:
            raise PermissionError("in use")
        return real_read_text(self, *args, **kwargs)

    with patch("aletheore.evidence.Path.read_text", flaky_read_text), patch(
        "aletheore.evidence._REPLACE_RETRY_DELAY_SECONDS", 0
    ):
        loaded = load_evidence_file(path)
    assert loaded["aletheore_version"] == EVIDENCE_VERSION


def test_rails_association_read_has_no_per_file_or_aggregate_byte_budget(tmp_path):
    from unittest.mock import patch

    from aletheore import evidence

    nodes = []
    for index in range(51):
        name = f"model_{index}.rb"
        size = 1_000_001 if index == 0 else 1_000_000
        (tmp_path / name).write_bytes(b"x" * size)
        nodes.append(name)
    graph = {"nodes": nodes, "edges": []}
    with patch.object(evidence, "rails_model_association_edges", return_value=[]) as mock_edges:
        evidence._rails_model_association_edges(tmp_path, graph)

    assert set(mock_edges.call_args.args[0]) == set(nodes)


def test_local_scans_default_to_the_hosted_history_caps(monkeypatch):
    # A first local scan of a huge repo (the Linux kernel, ~1.46M commits)
    # stops at the same depths the hosted worker uses instead of walking
    # all of history; 0 or "none" opts back into full history.
    from aletheore.evidence import _git_history_depth_cap, _secrets_history_depth_cap

    monkeypatch.delenv("ALETHEORE_GIT_HISTORY_DEPTH_CAP", raising=False)
    monkeypatch.delenv("ALETHEORE_SECRETS_HISTORY_DEPTH_CAP", raising=False)
    assert _git_history_depth_cap() == 50_000
    assert _secrets_history_depth_cap() == 20_000

    for full in ("0", "none", "None", "off"):
        monkeypatch.setenv("ALETHEORE_GIT_HISTORY_DEPTH_CAP", full)
        monkeypatch.setenv("ALETHEORE_SECRETS_HISTORY_DEPTH_CAP", full)
        assert _git_history_depth_cap() is None
        assert _secrets_history_depth_cap() is None

    monkeypatch.setenv("ALETHEORE_GIT_HISTORY_DEPTH_CAP", "not-a-number")
    assert _git_history_depth_cap() == 50_000


def _scan_with_overlap(repo, monkeypatch, enabled, **kwargs):
    if enabled:
        monkeypatch.delenv("ALETHEORE_DISABLE_PARALLEL_PARSE", raising=False)
    else:
        monkeypatch.setenv("ALETHEORE_DISABLE_PARALLEL_PARSE", "1")
    # This helper checks orchestration determinism, not live registry state.
    # A PyPI lookup can otherwise make the network audit differ between the
    # two runs even when their scan evidence is identical.
    with (
        patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check,
        patch("aletheore.static_analysis.dependency_lifecycle_scanner._package_status", return_value=None),
    ):
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        return scan_repository(repo, check_licenses=False, **kwargs)


def test_overlapped_and_sequential_scans_give_identical_evidence(tmp_path, monkeypatch):
    # Background stages hand their results back at their original place, so
    # turning the overlap on or off must not change the evidence at all.
    repo = make_repo(tmp_path)
    for i in range(3):
        (repo / "main.py").write_text(f'def hello():\n    return {i}\nTOKEN = "ghp_{"a" * 36}"\n')
        run(repo, "add", "-A")
        run(repo, "commit", "-q", "-m", f"change {i}")
    overlapped = _scan_with_overlap(repo, monkeypatch, True)
    sequential = _scan_with_overlap(repo, monkeypatch, False)
    for evidence in (overlapped, sequential):
        evidence.pop("scanned_at")
    assert overlapped == sequential
    assert overlapped["git"]["available"] is True


def test_openapi_contract_hints_are_merged_into_static_analysis(tmp_path, monkeypatch):
    from aletheore import evidence

    repo = make_repo(tmp_path)
    (repo / "openapi.json").write_text(
        '{"openapi":"3.0.0","paths":{"/documented":{"get":{"responses":{}}}}}'
    )
    monkeypatch.setattr(evidence, "map_api_endpoints", lambda *args, **kwargs: {
        "checked": True,
        "endpoints": [{"method": "GET", "path": "/implemented", "file": "main.py", "line": 1}],
    })
    monkeypatch.setattr(evidence, "run_static_analysis", lambda *args, **kwargs: {
        "checked": True, "tools_run": [], "tools_skipped": [], "findings": [],
    })

    result = scan_repository(
        repo, check_vulnerabilities=False, check_licenses=False,
        check_static_analysis=True, analyze_architecture=False,
        check_hotspots=False, map_schema=False,
    )

    static = result["security"]["static_analysis"]
    assert "openapi_contracts" in static["tools_run"]
    assert {finding["rule_id"] for finding in static["findings"]} == {
        "openapi-route-unimplemented", "openapi-route-undocumented"
    }


def test_findings_in_dead_modules_are_downranked_after_dead_code_analysis(tmp_path, monkeypatch):
    from aletheore import evidence

    repo = make_repo(tmp_path)
    (repo / "orphan.py").write_text("def dangerous():\n    return eval(user_input)\n")
    monkeypatch.setattr(evidence, "run_static_analysis", lambda *args, **kwargs: {
        "checked": True,
        "tools_run": ["semgrep"],
        "tools_skipped": [],
        "tier_counts": {"HIGH": 2, "MEDIUM": 0, "INFO": 0},
        "dataflow_paths": [],
        "findings": [
            {"tool": "semgrep", "rule_id": "unsafe-eval", "path": "orphan.py",
             "line": 2, "severity": "critical", "type": "vulnerability", "message": "danger"},
            {"tool": "semgrep", "rule_id": "unsafe-eval", "path": "main.py",
             "line": 2, "severity": "critical", "type": "vulnerability", "message": "danger"},
        ],
    })

    result = scan_repository(
        repo, check_vulnerabilities=False, check_licenses=False,
        check_static_analysis=True, analyze_architecture=False,
        check_hotspots=False, map_schema=False,
    )

    static = result["security"]["static_analysis"]
    orphan, main = static["findings"]
    assert orphan["path"] == "orphan.py"
    assert orphan["unreachable_module"] is True
    assert orphan["hint"] is True
    assert "unreachable_module" not in main
    assert static["tier_counts"] == {"HIGH": 1, "MEDIUM": 0, "INFO": 1}
    assert validate_evidence(result, deep=True) == []


def test_idor_hints_are_merged_from_mapped_routes(tmp_path, monkeypatch):
    from aletheore import evidence

    repo = make_repo(tmp_path)
    (repo / "main.py").write_text(
        'def detail(request):\n'
        '    user_id = request.path_params.get("user_id")\n'
        '    return User.objects.get(pk=user_id)\n'
    )
    monkeypatch.setattr(evidence, "map_api_endpoints", lambda *args, **kwargs: {
        "checked": True,
        "endpoints": [{
            "method": "GET", "path": "/users/{user_id}",
            "file": "main.py", "line": 1, "handler": "detail",
        }],
    })
    monkeypatch.setattr(evidence, "run_static_analysis", lambda *args, **kwargs: {
        "checked": True, "tools_run": [], "tools_skipped": [], "findings": [],
    })

    result = scan_repository(
        repo, check_vulnerabilities=False, check_licenses=False,
        check_static_analysis=True, analyze_architecture=False,
        check_hotspots=False, map_schema=False,
    )

    static = result["security"]["static_analysis"]
    assert "idor_hints" in static["tools_run"]
    assert [finding["rule_id"] for finding in static["findings"]] == [
        "route-parameter-object-lookup-owner-check"
    ]


def test_security_race_hints_are_merged_from_mapped_routes(tmp_path, monkeypatch):
    from aletheore import evidence

    repo = make_repo(tmp_path)
    (repo / "main.py").write_text(
        "def debit(account, amount):\n"
        "    if account.balance >= amount:\n"
        "        account.balance -= amount\n"
    )
    monkeypatch.setattr(evidence, "map_api_endpoints", lambda *args, **kwargs: {
        "checked": True,
        "endpoints": [{
            "method": "POST", "path": "/accounts/{account_id}/debit",
            "file": "main.py", "line": 1, "handler": "debit",
        }],
    })
    monkeypatch.setattr(evidence, "run_static_analysis", lambda *args, **kwargs: {
        "checked": True, "tools_run": [], "tools_skipped": [], "findings": [],
    })

    result = scan_repository(
        repo, check_vulnerabilities=False, check_licenses=False,
        check_static_analysis=True, analyze_architecture=False,
        check_hotspots=False, map_schema=False,
    )

    static = result["security"]["static_analysis"]
    assert "security_race_hints" in static["tools_run"]
    assert [finding["rule_id"] for finding in static["findings"]] == [
        "route-sensitive-state-check-then-update"
    ]


def test_upload_validation_hints_are_merged_from_mapped_routes(tmp_path, monkeypatch):
    from aletheore import evidence

    repo = make_repo(tmp_path)
    (repo / "main.py").write_text(
        'def upload_file(request):\n'
        '    uploaded = request.files["file"]\n'
        '    uploaded.save(destination)\n'
    )
    monkeypatch.setattr(evidence, "map_api_endpoints", lambda *args, **kwargs: {
        "checked": True,
        "endpoints": [{
            "method": "POST", "path": "/upload", "file": "main.py",
            "line": 1, "handler": "upload_file",
        }],
    })
    monkeypatch.setattr(evidence, "run_static_analysis", lambda *args, **kwargs: {
        "checked": True, "tools_run": [], "tools_skipped": [], "findings": [],
    })

    result = scan_repository(
        repo, check_vulnerabilities=False, check_licenses=False,
        check_static_analysis=True, analyze_architecture=False,
        check_hotspots=False, map_schema=False,
    )

    static = result["security"]["static_analysis"]
    assert "upload_hints" in static["tools_run"]
    assert [finding["rule_id"] for finding in static["findings"]] == [
        "upload-storage-validation-review"
    ]


def test_a_background_stage_error_surfaces_from_the_scan(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    monkeypatch.delenv("ALETHEORE_DISABLE_PARALLEL_PARSE", raising=False)
    with patch("aletheore.evidence.check_dependency_vulnerabilities", side_effect=RuntimeError("osv down")):
        with pytest.raises(RuntimeError, match="osv down"):
            scan_repository(repo, check_licenses=False)


def test_background_license_progress_is_reported_after_its_stage_header(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    monkeypatch.delenv("ALETHEORE_DISABLE_PARALLEL_PARSE", raising=False)
    messages = []

    def fake_licenses(repo_path, on_progress=None):
        on_progress(1, 1, "flask")
        return {"checked": True, "reason": None, "repo_license": {"category": "unknown", "detected_from": None}, "findings": []}

    with (
        patch("aletheore.evidence.check_dependency_licenses", side_effect=fake_licenses),
        patch("aletheore.evidence.check_dependency_vulnerabilities") as mock_check,
    ):
        mock_check.return_value = {"checked": True, "reason": None, "findings": []}
        scan_repository(repo, progress=messages.append)
    header = next(i for i, m in enumerate(messages) if m.startswith("Checking dependency licenses ("))
    progress = next(i for i, m in enumerate(messages) if m.startswith("Checking dependency licenses: 1/1"))
    assert progress > header


def test_hosted_opt_out_starts_no_background_threads(tmp_path, monkeypatch):
    import threading

    repo = make_repo(tmp_path)
    started = []
    real_start = threading.Thread.start

    def spy(self):
        started.append(self.name)
        return real_start(self)

    monkeypatch.setattr(threading.Thread, "start", spy)
    _scan_with_overlap(repo, monkeypatch, False)
    assert not [name for name in started if name.startswith("aletheore-scan-")]
