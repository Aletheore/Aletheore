import sys
from concurrent.futures import ThreadPoolExecutor

from aletheore.air_schema import validate_evidence
from aletheore.evidence import _Overlap, scan_repository
from aletheore.network_audit import ContextPropagatingThreadPoolExecutor, _Capture, with_network_audit
from tests.air_fixtures import minimal_air_evidence


def test_network_audit_records_dns_socket_and_process_events_without_arguments():
    @with_network_audit
    def fake_scan():
        sys.audit("socket.getaddrinfo", "scan.example", 443, 0, 0, 0)
        sys.audit("socket.connect", object(), ("203.0.113.10", 443))
        sys.audit("socket.sendto", object(), b"payload", ("203.0.113.11", 53))
        sys.audit("subprocess.Popen", "/usr/bin/semgrep", ["semgrep", "--token", "secret"], None, None)
        return {"security": {}}

    evidence = fake_scan()
    audit = evidence["security"]["network_access_audit"]
    assert audit["checked"] is True
    assert audit["attempts"] == [
        {"event": "dns_lookup", "host": "scan.example", "port": 443},
        {"event": "socket_connect", "host": "203.0.113.10", "port": 443},
        {"event": "socket_sendto", "host": "203.0.113.11", "port": 53},
    ]
    assert audit["external_processes"] == ["semgrep"]
    assert audit["configured_services"] == []
    assert "Native child-process network traffic" in audit["scope"]
    assert "secret" not in repr(audit)


def test_network_audit_report_is_bounded():
    @with_network_audit
    def fake_scan():
        for _ in range(2_003):
            sys.audit("socket.getaddrinfo", "scan.example", 443, 0, 0, 0)
        return {"security": {}}

    audit = fake_scan()["security"]["network_access_audit"]
    assert len(audit["attempts"]) == 2_000
    assert audit["dropped_attempts"] == 3


def test_network_audit_bounds_concurrent_recording_without_overflow():
    capture = _Capture()
    with ThreadPoolExecutor(max_workers=16) as executor:
        list(executor.map(
            lambda index: capture.network_attempt("dns_lookup", f"host-{index}.example", 443),
            range(5_000),
        ))
        list(executor.map(
            lambda index: capture.process_launch(f"/usr/bin/tool-{index}"),
            range(5_000),
        ))

    report = capture.report()
    assert len(report["attempts"]) == 2_000
    assert report["dropped_attempts"] == 3_000
    assert len(report["external_processes"]) == 2_000
    assert report["dropped_processes"] == 3_000


def test_scan_audit_context_reaches_overlapped_scan_workers():
    @with_network_audit
    def fake_scan():
        overlap = _Overlap(enabled=True)
        overlap.start("network", sys.audit, "socket.getaddrinfo", "worker.example", 443, 0, 0, 0)
        overlap.result("network")
        return {"security": {}}

    audit = fake_scan()["security"]["network_access_audit"]
    assert audit["attempts"] == [
        {"event": "dns_lookup", "host": "worker.example", "port": 443},
    ]


def test_network_audit_includes_enabled_service_plan():
    @with_network_audit
    def fake_scan(check_vulnerabilities=False, check_licenses=False, check_static_analysis=False):
        return {"security": {}}

    audit = fake_scan(check_vulnerabilities=True, check_licenses=True)["security"]["network_access_audit"]
    assert "dependency advisories" in audit["configured_services"]
    assert "Package registries / GitHub license API" in audit["configured_services"]


def test_network_audit_propagates_into_nested_workers_and_marks_unplanned_dns():
    @with_network_audit
    def fake_scan(check_vulnerabilities=True, check_licenses=False, check_static_analysis=False):
        def record(host):
            sys.audit("socket.getaddrinfo", host, 443, 0, 0, 0)

        with ContextPropagatingThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(record, host)
                for host in (
                    "api.osv.dev",
                    "mirror.api.osv.dev",
                    "api.osv.dev.attacker.test",
                    "unexpected.example",
                )
            ]
            for future in futures:
                future.result()
        return {"security": {}}

    audit = fake_scan()["security"]["network_access_audit"]

    assert audit["expected_domains"] == ["api.osv.dev"]
    assert len(audit["attempts"]) == 4
    assert [item["host"] for item in audit["unplanned_dns_lookups"]] == [
        "api.osv.dev.attacker.test",
        "unexpected.example",
    ]
    assert "password" not in repr(audit)


def test_network_audit_classifies_case_trailing_dot_ip_and_suffix_boundary():
    capture = _Capture()
    for host in (
        "API.OSV.DEV.",
        "mirror.api.osv.dev",
        "api.osv.dev.attacker.test",
        "203.0.113.12",
    ):
        capture.network_attempt("dns_lookup", host, 443)

    report = capture.report(expected_domains=["api.osv.dev"])

    assert report["expected_domains"] == ["api.osv.dev"]
    assert [item["host"] for item in report["unplanned_dns_lookups"]] == [
        "api.osv.dev.attacker.test", "203.0.113.12",
    ]


def test_network_audit_reports_are_safe_when_network_plan_cannot_be_resolved(monkeypatch):
    @with_network_audit
    def fake_scan(check_vulnerabilities=False, check_licenses=False, check_static_analysis=False):
        sys.audit("socket.getaddrinfo", "unclassified.example", 443, 0, 0, 0)
        return {"security": {}}

    def fail_plan(**kwargs):
        raise RuntimeError("optional plan unavailable")

    monkeypatch.setattr("aletheore.network_plan.scan_network_plan", fail_plan)
    audit = fake_scan(check_static_analysis=True)["security"]["network_access_audit"]

    assert audit["configured_services"] == []
    assert audit["expected_domains"] == []
    assert audit["unplanned_dns_lookups"] == [
        {"event": "dns_lookup", "host": "unclassified.example", "port": 443},
    ]


def test_scan_network_audit_is_optional_in_older_air_and_valid_when_present():
    evidence = minimal_air_evidence()
    assert validate_evidence(evidence) == []
    evidence["security"]["network_access_audit"] = {
        "checked": True,
        "scope": "python-process audit events; native child-process network traffic is not observed",
        "configured_services": [],
        "expected_domains": [],
        "attempts": [],
        "unplanned_dns_lookups": [],
        "external_processes": [],
        "dropped_attempts": 0,
        "dropped_processes": 0,
    }
    assert validate_evidence(evidence) == []


def test_real_scan_emits_valid_network_audit_evidence(tmp_path):
    (tmp_path / "main.py").write_text("def answer():\n    return 42\n", encoding="utf-8")
    evidence = scan_repository(
        tmp_path,
        check_vulnerabilities=False,
        scan_git_history=False,
        check_licenses=False,
        map_endpoints=False,
        map_schema=False,
        check_static_analysis=False,
    )
    audit = evidence["security"]["network_access_audit"]
    assert audit["checked"] is True
    assert isinstance(audit["attempts"], list)
    assert isinstance(audit["external_processes"], list)
    assert validate_evidence(evidence) == []
