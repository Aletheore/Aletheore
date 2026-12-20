import json

import pytest

from aletheore.prowler_import import import_prowler_ocsf


def _record(check_id="s3_bucket_public_access_block", *, status="FAIL", provider="aws"):
    return {
        "cloud": {"provider": {"uid": provider}},
        "metadata": {
            "event_code": check_id,
            "product": {"uid": "prowler", "name": "Prowler"},
        },
        "status_code": status,
        "severity": "High",
        "message": "Sensitive account 123456789012 and secret material",
        "status_detail": "arn:aws:s3:::private-secret-bucket",
        "finding_info": {"title": "Sensitive account 123456789012"},
        "resources": [{"type": "AwsS3Bucket", "name": "private-secret-bucket", "uid": "arn:aws:s3:::private-secret-bucket"}],
    }


def test_imports_only_failed_checks_and_redacts_account_resource_details(tmp_path):
    report = tmp_path / "prowler.ocsf.json"
    report.write_text(json.dumps([
        _record(),
        _record("iam_user_mfa_enabled", status="PASS"),
        _record("manual_review", status="MANUAL", provider="azure"),
        _record("k8s_pod_security", provider="kubernetes"),
    ]), encoding="utf-8")

    normalized = import_prowler_ocsf(report)

    assert normalized["summary"] == {
        "records_total": 4,
        "status_counts": {"FAIL": 2, "MANUAL": 1, "PASS": 1},
        "provider_record_counts": {"aws": 2, "azure": 1, "kubernetes": 1},
        "failed_checks_imported": 2,
    }
    assert normalized["findings"][0] == {
        "tool": "aletheore_cloud_posture",
        "provider": "aws",
        "check_id": "s3_bucket_public_access_block",
        "severity": "high",
        "status": "FAIL",
        "resource_types": ["AwsS3Bucket"],
        "hint": True,
        "evidence_type": "external_cloud_posture",
    }
    serialized = json.dumps(normalized)
    for secret in ("123456789012", "private-secret-bucket", "arn:aws", "Sensitive account", "secret material"):
        assert secret not in serialized


@pytest.mark.parametrize("contents, message", [
    ("{}", "must be an array"),
    ("not-json", "not valid JSON-OCSF"),
    ("[null]", "must be an object"),
])
def test_rejects_invalid_report_shapes(tmp_path, contents, message):
    report = tmp_path / "invalid.json"
    report.write_text(contents, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        import_prowler_ocsf(report)


def test_rejects_json_exceeding_nesting_limit(tmp_path):
    report = tmp_path / "deep.json"
    report.write_text("[" * 300 + "0" + "]" * 300, encoding="utf-8")
    with pytest.raises(ValueError, match="JSON nesting limit"):
        import_prowler_ocsf(report)


def test_json_depth_guard_ignores_brackets_inside_escaped_strings(tmp_path):
    report = tmp_path / "brackets-in-string.json"
    record = _record()
    record["message"] = "[" * 300 + "\\\"{" + "]" * 300
    report.write_text(json.dumps([record]), encoding="utf-8")
    normalized = import_prowler_ocsf(report)
    assert normalized["summary"]["failed_checks_imported"] == 1


def test_rejects_non_prowler_ocsf_and_unknown_status(tmp_path):
    report = tmp_path / "invalid.json"
    record = _record()
    record["metadata"]["product"]["uid"] = "other-tool"
    report.write_text(json.dumps([record]), encoding="utf-8")
    with pytest.raises(ValueError, match="expected product metadata"):
        import_prowler_ocsf(report)
    record["metadata"]["product"]["uid"] = "prowler"
    record["status_code"] = "UNKNOWN"
    report.write_text(json.dumps([record]), encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported status_code"):
        import_prowler_ocsf(report)


def test_requires_regular_file_and_enforces_report_limits(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="regular file"):
        import_prowler_ocsf(tmp_path / "missing.json")
    report = tmp_path / "large.json"
    report.write_text("[]", encoding="utf-8")
    import aletheore.prowler_import as importer
    monkeypatch.setattr(importer, "MAX_REPORT_BYTES", 1)
    with pytest.raises(ValueError, match="size limit"):
        import_prowler_ocsf(report)
    monkeypatch.setattr(importer, "MAX_REPORT_BYTES", 1024)
    monkeypatch.setattr(importer, "MAX_RECORDS", 0)
    report.write_text(json.dumps([_record()]), encoding="utf-8")
    with pytest.raises(ValueError, match="record limit"):
        import_prowler_ocsf(report)


def test_cloud_report_cli_writes_normalized_output_without_running_a_scan(tmp_path):
    from typer.testing import CliRunner
    from aletheore.cli import app

    report = tmp_path / "prowler.ocsf.json"
    report.write_text(json.dumps([_record()]), encoding="utf-8")
    output = tmp_path / "normalized.json"
    result = CliRunner().invoke(app, ["cloud-report", str(report), "--output", str(output)])
    assert result.exit_code == 0, result.output
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["summary"]["failed_checks_imported"] == 1
    assert "Sensitive account" not in output.read_text(encoding="utf-8")


def test_cloud_report_cli_rejects_output_over_source(tmp_path):
    from typer.testing import CliRunner
    from aletheore.cli import app

    report = tmp_path / "prowler.ocsf.json"
    original = json.dumps([_record()])
    report.write_text(original, encoding="utf-8")
    result = CliRunner().invoke(app, ["cloud-report", str(report), "--output", str(report)])
    assert result.exit_code == 1
    assert report.read_text(encoding="utf-8") == original


def test_scan_attaches_redacted_posture_to_air_evidence(tmp_path, monkeypatch):
    from aletheore import cli
    from tests.air_fixtures import minimal_air_evidence

    repo = tmp_path / "repo"
    repo.mkdir()
    report = tmp_path / "prowler.ocsf.json"
    report.write_text(json.dumps([_record()]), encoding="utf-8")
    monkeypatch.setattr(cli, "check_evidence_writable", lambda _repo: None)
    monkeypatch.setattr(cli, "_coverage_evidence_for_scan", lambda *_args: None)
    monkeypatch.setattr(cli, "_run_scip_indexers", lambda *_args: ([], []))
    monkeypatch.setattr(cli, "_scan_repository_with", lambda *_args, **_kwargs: minimal_air_evidence())
    monkeypatch.setattr(cli, "save_snapshot", lambda *_args: repo / ".aletheore" / "history" / "snapshot.json")
    monkeypatch.setattr(cli, "_print_result", lambda *_args: None)

    status, evidence, _path = cli._scan(
        str(repo), False, False, check_licenses=False, map_endpoints=False,
        map_schema=False, check_static_analysis=False, check_bearer=False,
        check_joern=False, check_infrastructure=False,
        prowler_report_path=str(report),
    )

    assert status == 0
    assert evidence["security"]["cloud_posture"]["summary"]["failed_checks_imported"] == 1
    from aletheore.evidence import load_evidence_file
    persisted = load_evidence_file(_path)
    assert persisted["security"]["cloud_posture"]["findings"][0]["hint"] is True


def test_invalid_prowler_report_fails_before_repository_scan(tmp_path, monkeypatch):
    from aletheore import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    report = tmp_path / "invalid.json"
    report.write_text("not-json", encoding="utf-8")
    monkeypatch.setattr(cli, "_scan_repository_with", lambda *_args, **_kwargs: pytest.fail("scan should not start"))

    status, evidence, _path = cli._scan(
        str(repo), False, False, check_licenses=False, map_endpoints=False,
        map_schema=False, check_static_analysis=False, check_bearer=False,
        check_joern=False, check_infrastructure=False,
        prowler_report_path=str(report),
    )

    assert status == 1
    assert evidence == {}


@pytest.mark.parametrize("command", ["scan", "audit"])
def test_scan_and_audit_commands_expose_generic_cloud_posture_report(command, tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from aletheore import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    report = tmp_path / "prowler.ocsf.json"
    report.write_text("[]", encoding="utf-8")
    captured = {}
    monkeypatch.setattr(cli, "_workspace_guard", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(cli, "_free_pr_review_nudge", lambda: "")
    if command == "scan":
        monkeypatch.setattr(cli, "_scan", lambda *args, **kwargs: captured.update(kwargs) or (0, {}, repo / "air.json"))
    else:
        monkeypatch.setattr(cli, "_audit", lambda *args: captured.update(args=args) or 0)
    result = CliRunner().invoke(
        cli.app, [command, str(repo), "--yes", "--cloud-posture-report", str(report)],
    )
    assert result.exit_code == 0, result.output
    if command == "scan":
        assert captured["prowler_report_path"] == str(report)
    else:
        assert captured["args"][-1] == str(report)
    from typer.main import get_command
    click_command = get_command(cli.app).commands[command]
    option = next(parameter for parameter in click_command.params if parameter.name == "cloud_posture_report")
    assert option.hidden is False
    assert "--cloud-posture-report" in option.opts
    assert "Prowler" not in option.help
    legacy = next(parameter for parameter in click_command.params if parameter.name == "legacy_cloud_posture_report")
    assert legacy.hidden is True


def test_managed_audit_keeps_legacy_report_option_compatible(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from aletheore import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    report = tmp_path / "prowler.ocsf.json"
    report.write_text("[]", encoding="utf-8")
    captured = {}
    monkeypatch.setattr(cli, "_workspace_guard", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(cli, "_managed_audit", lambda *args: captured.update(args=args) or 0)
    result = CliRunner().invoke(
        cli.app,
        ["audit", str(repo), "--yes", "--managed", "--token", "test-token", "--prowler-report", str(report)],
    )
    assert result.exit_code == 0, result.output
    assert captured["args"][-1] == str(report)
