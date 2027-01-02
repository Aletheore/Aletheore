import json
import subprocess
from pathlib import Path

import pytest

from aletheore.air_schema import (
    AIR_JSON_SCHEMA,
    schema_fingerprint,
    validate_evidence,
)
from aletheore.evidence import (
    EVIDENCE_VERSION,
    MalformedEvidenceError,
    load_evidence_file,
    scan_repository,
)
from tests.air_fixtures import minimal_air_evidence

# Bump both of these together, never one alone. If a schema change lands
# without a matching EVIDENCE_VERSION bump, every already-written air.json
# stays "compatible" by version check while actually having a different
# shape - which is exactly the silent drift the version field exists to
# prevent. See docs/AIR-SCHEMA.md for the migration rules.
EXPECTED_SCHEMA_FINGERPRINT = "4c8ef6111664a51a"
EXPECTED_EVIDENCE_VERSION = "0.32.0"


def test_schema_changes_require_an_evidence_version_bump():
    assert schema_fingerprint() == EXPECTED_SCHEMA_FINGERPRINT, (
        "The AIR schema changed. If this was deliberate: bump EVIDENCE_VERSION's "
        "MINOR in aletheore/evidence.py, update EXPECTED_EVIDENCE_VERSION and "
        "EXPECTED_SCHEMA_FINGERPRINT here, and record the change in "
        "docs/AIR-SCHEMA.md. Do not update the fingerprint alone."
    )
    assert EVIDENCE_VERSION == EXPECTED_EVIDENCE_VERSION


def test_schema_is_serializable_as_published_json_schema():
    # It is handed to external consumers verbatim, so it has to survive a
    # round trip through plain JSON.
    assert json.loads(json.dumps(AIR_JSON_SCHEMA)) == AIR_JSON_SCHEMA
    assert AIR_JSON_SCHEMA["$schema"] == "https://json-schema.org/draft/2020-12/schema"


def _valid_evidence(**overrides) -> dict:
    """A valid document with `overrides` replacing whole sections, so each
    test can state the one malformed thing it is about.
    """
    return {**minimal_air_evidence(), **overrides}


def test_the_minimal_instance_helper_is_itself_valid():
    # Every test below rests on this, so it gets asserted rather than assumed.
    assert validate_evidence(_valid_evidence(), deep=True) == []


def test_cloud_posture_is_optional_and_valid_when_present():
    evidence = _valid_evidence(aletheore_version=EVIDENCE_VERSION)
    assert "cloud_posture" not in evidence["security"]
    assert validate_evidence(evidence, deep=True) == []
    evidence["security"]["cloud_posture"] = {
        "schema_version": 1,
        "source": "Prowler JSON-OCSF import",
        "summary": {
            "records_total": 1,
            "status_counts": {"FAIL": 1},
            "provider_record_counts": {"aws": 1},
            "failed_checks_imported": 1,
        },
        "findings": [{
            "tool": "aletheore_cloud_posture", "provider": "aws",
            "check_id": "s3_bucket_public_access_block", "severity": "high",
            "status": "FAIL", "resource_types": ["AwsS3Bucket"],
            "hint": True, "evidence_type": "external_cloud_posture",
        }],
    }
    assert validate_evidence(evidence, deep=True) == []
    del evidence["security"]["cloud_posture"]["findings"][0]["check_id"]
    assert any("cloud_posture.findings[0].check_id" in p for p in validate_evidence(evidence, deep=True))


def test_new_schema_reader_accepts_the_previous_additive_minor():
    from aletheore.evidence import is_evidence_version_compatible

    assert is_evidence_version_compatible("0.24.0")
    assert is_evidence_version_compatible("0.23.9")
    assert not is_evidence_version_compatible("0.7.9")


def test_load_previous_optional_cloud_posture_schema_minor(tmp_path):
    evidence = _valid_evidence(aletheore_version="0.24.0")
    path = tmp_path / "air.json"
    path.write_text(json.dumps(evidence), encoding="utf-8")
    assert load_evidence_file(path)["aletheore_version"] == "0.24.0"


def test_coverage_is_optional_but_valid_when_present():
    evidence = _valid_evidence()
    assert validate_evidence(evidence, deep=True) == []

    evidence["coverage"] = {
        "format": "lcov",
        "report_path": "coverage/lcov.info",
        "files": [
            {
                "path": "src/app.py",
                "covered_lines": [1],
                "missed_lines": [2],
                "covered_branches": None,
                "missed_branches": None,
            }
        ],
        "totals": {
            "covered_lines": 1,
            "total_lines": 2,
            "line_percent": 50.0,
            "covered_branches": None,
            "total_branches": None,
            "branch_percent": None,
        },
        "reported_totals": {
            "covered_lines": None,
            "total_lines": None,
            "covered_branches": None,
            "total_branches": None,
        },
    }
    assert validate_evidence(evidence, deep=True) == []


@pytest.fixture(scope="module")
def scanned_repo(tmp_path_factory):
    """A real scan of a real git repo - the schema is a claim about what
    scan_repository actually emits, so checking it against a hand-built dict
    would only prove the fixture matches the schema.
    """
    repo = tmp_path_factory.mktemp("air_schema_repo")
    (repo / "pkg").mkdir()
    (repo / "pkg" / "__init__.py").write_text("")
    (repo / "pkg" / "core.py").write_text("import os\n\n\ndef run():\n    return os.getcwd()\n")
    (repo / "pkg" / "app.py").write_text("from pkg.core import run\n\n\ndef main():\n    return run()\n")
    (repo / "README.md").write_text("# fixture\n")

    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

    return repo, scan_repository(
        repo,
        check_vulnerabilities=False,
        scan_git_history=False,
        check_licenses=False,
    )


def test_scan_output_conforms_to_the_schema(scanned_repo):
    _repo, evidence = scanned_repo
    assert validate_evidence(evidence, deep=True) == []


def test_scan_without_static_analysis_keeps_the_schema_shape(tmp_path):
    evidence = scan_repository(
        tmp_path,
        check_vulnerabilities=False,
        check_licenses=False,
        check_static_analysis=False,
        scan_git_history=False,
    )

    assert validate_evidence(evidence, deep=True) == []
    static_analysis = evidence['security']['static_analysis']
    assert static_analysis['checked'] is False
    assert static_analysis['dataflow_paths'] == []


def test_schema_accepts_path_sensitive_guarded_flow_evidence(scanned_repo):
    _repo, evidence = scanned_repo
    evidence['security']['static_analysis']['guarded_flows'] = [{
        'rule_id': 'python-graph-cross-file-path-traversal',
        'guard': {'status': 'proven', 'checks': []},
    }]

    assert validate_evidence(evidence, deep=True) == []


def test_schema_covers_every_path_consumers_index(scanned_repo):
    """Guards the other direction: a schema that omitted a key consumers
    depend on would pass every conformance check while protecting nothing.

    These are the two-level paths found across the CLI, MCP server, and
    dashboard modules.
    """
    _repo, evidence = scanned_repo
    consumer_paths = [
        ("repository", "languages"),
        ("repository", "modules"),
        ("repository", "dependency_graph"),
        ("repository", "api_endpoints"),
        ("repository", "dead_code"),
        ("repository", "database"),
        ("repository", "monorepo"),
        ("repository", "infrastructure"),
        ("repository", "environment_variables"),
        ("git", "branches"),
        ("git", "commit_cadence"),
        ("git", "ownership"),
        ("git", "total_commits"),
        ("security", "secrets"),
        ("security", "dependency_vulnerabilities"),
        ("security", "dependency_licenses"),
        ("architecture", "clusters"),
        ("architecture", "layer_violations"),
    ]
    for section, key in consumer_paths:
        section_schema = AIR_JSON_SCHEMA["properties"][section]
        assert key in section_schema["properties"], (
            f"consumers read evidence['{section}']['{key}'] but the schema does not declare it"
        )
        assert key in evidence[section], f"scan output is missing {section}.{key}"


def test_validate_reports_a_missing_section_by_path():
    evidence = _valid_evidence()
    del evidence["repository"]
    del evidence["security"]

    problems = validate_evidence(evidence)

    assert any("evidence.repository: required key missing" in p for p in problems)
    assert any("evidence.security: required key missing" in p for p in problems)


def test_old_air_endpoint_without_new_metadata_validates_and_loads(tmp_path):
    evidence = _valid_evidence()
    evidence["aletheore_version"] = "0.24.0"
    evidence["repository"]["api_endpoints"]["endpoints"] = [
        {"file": "api.py", "line": 3, "method": "GET", "path": "/users"}
    ]
    assert validate_evidence(evidence, deep=True) == []

    path = tmp_path / "air.json"
    path.write_text(json.dumps(evidence), encoding="utf-8")
    assert load_evidence_file(path)["repository"]["api_endpoints"]["endpoints"][0]["path"] == "/users"


def test_validate_reports_a_wrong_container_type():
    problems = validate_evidence(_valid_evidence(repository=[]))

    assert any(p.startswith("evidence.repository: expected object, got list") for p in problems)


def test_validate_rejects_a_boolean_where_a_count_belongs():
    # bool subclasses int in Python, so a naive isinstance check would let a
    # counter that started returning True through.
    problems = validate_evidence(_valid_evidence(git={"available": True, "total_commits": True}))

    assert any("evidence.git.total_commits" in p for p in problems)


def test_shallow_validation_ignores_array_items_but_deep_does_not():
    evidence = _valid_evidence()
    evidence["repository"]["languages"] = [{"name": "python"}]

    assert validate_evidence(evidence, deep=False) == []
    deep_problems = validate_evidence(evidence, deep=True)
    assert any("evidence.repository.languages[0].loc" in p for p in deep_problems)


def test_git_unavailable_repo_is_valid_with_only_the_available_flag():
    # A repo with no commits yields {"available": False} and nothing else.
    assert validate_evidence(_valid_evidence(git={"available": False})) == []


def test_previous_evidence_minor_without_new_protocol_fields_stays_readable():
    evidence = _valid_evidence()
    evidence["aletheore_version"] = "0.21.0"
    evidence["repository"].pop("api_protocol_clients", None)
    evidence["repository"]["http_clients"] = {
        "checked": True, "routes_checked": True, "calls": [], "matches": [],
        "websocket_calls": [], "websocket_matches": [], "coverage": {},
    }
    evidence["repository"]["http_clients"].pop("websocket_calls")
    evidence["repository"]["http_clients"].pop("websocket_matches")

    assert validate_evidence(evidence, deep=True) == []


def test_load_evidence_file_rejects_malformed_evidence(tmp_path):
    path = tmp_path / "air.json"
    evidence = _valid_evidence(aletheore_version=EVIDENCE_VERSION, repository="not-an-object")
    path.write_text(json.dumps(evidence))

    with pytest.raises(MalformedEvidenceError) as excinfo:
        load_evidence_file(path)

    assert "does not match the AIR schema" in str(excinfo.value)
    assert "evidence.repository" in str(excinfo.value)


def test_load_evidence_file_accepts_a_real_scan(scanned_repo, tmp_path):
    _repo, evidence = scanned_repo
    path = tmp_path / "air.json"
    path.write_text(json.dumps(evidence))

    assert load_evidence_file(path)["aletheore_version"] == EVIDENCE_VERSION


def test_published_schema_file_matches_the_module():
    """The checked-in schema file is what external consumers fetch. If it
    drifts from AIR_JSON_SCHEMA it is worse than not shipping one.
    """
    published = Path(__file__).resolve().parents[2] / "schemas" / "air.schema.json"
    assert published.exists(), f"{published} is missing - regenerate it from AIR_JSON_SCHEMA"
    assert json.loads(published.read_text()) == AIR_JSON_SCHEMA


def test_http_client_unresolved_metadata_is_optional_and_typed():
    evidence = _valid_evidence()
    http_clients = {
        "checked": True, "routes_checked": True, "calls": [], "matches": [],
        "coverage": {"unresolved_calls": [
            {"file": "app.py", "line": 2, "reason": "dynamic or unsupported URL"},
            {"method": "GET", "client": "get", "reason": "dynamic or unsupported URL"},
            {"method": None, "client": "request"},
        ]},
    }
    evidence["repository"]["http_clients"] = http_clients
    assert validate_evidence(evidence, deep=True) == []
    http_clients["coverage"]["unresolved_calls"][1]["method"] = 7
    assert any("unresolved_calls" in error and "method" in error
               for error in validate_evidence(evidence, deep=True))
