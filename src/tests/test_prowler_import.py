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


def test_rejects_non_prowler_ocsf_and_unknown_status(tmp_path):
    report = tmp_path / "invalid.json"
    record = _record()
    record["metadata"]["product"]["uid"] = "other-tool"
    report.write_text(json.dumps([record]), encoding="utf-8")
    with pytest.raises(ValueError, match="Prowler product metadata"):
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
