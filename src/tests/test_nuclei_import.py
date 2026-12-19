import json

import pytest

from aletheore.nuclei_import import import_nuclei_jsonl


def _record(template_id, matched_at, *, severity="high", name="Finding", **extra):
    return {
        "template-id": template_id,
        "matched-at": matched_at,
        "info": {"name": name, "severity": severity},
        **extra,
    }


def test_imports_deduplicated_same_origin_findings_without_payloads(tmp_path):
    report = tmp_path / "nuclei.jsonl"
    rows = [
        _record(
            "http/exposed-panel",
            "https://app.example.test:443/app/admin?token=do-not-retain",
            curl="curl -H 'Authorization: secret' https://app.example.test/app/admin",
            **{"extracted-results": ["secret-value"]},
        ),
        _record(
            "http/exposed-panel",
            "https://app.example.test/app/admin?another=payload",
        ),
        _record("http/other", "https://elsewhere.example.test/app/admin"),
        _record("http/outside-prefix", "https://app.example.test/application/admin"),
        {"template-id": "http/no-location", "info": {"severity": "info"}},
    ]
    report.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")

    result = import_nuclei_jsonl(report, "https://app.example.test/app")

    assert result["summary"]["findings_imported"] == 1
    assert result["summary"]["duplicates_ignored"] == 1
    assert result["summary"]["out_of_scope_ignored"] == 2
    assert result["summary"]["records_without_usable_location_or_template"] == 1
    finding = result["findings"][0]
    assert finding["path"] == "/app/admin"
    assert finding["severity"] == "major"
    assert finding["tool"] == "aletheore_dast"
    assert finding["hint"] is True
    assert finding["evidence_type"] == "external_scanner_match"
    assert "secret" not in json.dumps(result)
    assert "token=" not in json.dumps(result)
    assert "payload" not in json.dumps(result)

    from aletheore.dast import dast_to_sarif

    sarif_result = dast_to_sarif({"base_url": "https://app.example.test/app", **result})[
        "runs"
    ][0]["results"][0]
    assert sarif_result["properties"]["hint"] is True
    assert sarif_result["properties"]["evidenceType"] == "external_scanner_match"
    assert "Nuclei" not in json.dumps(sarif_result)


@pytest.mark.parametrize(
    "base_url",
    [
        "file:///tmp/app",
        "https://user:password@app.example.test",
        "https://app.example.test/?secret=1",
        "https://app.example.test/#fragment",
        "https://app.example.test:invalid",
    ],
)
def test_rejects_invalid_base_urls(tmp_path, base_url):
    report = tmp_path / "empty.jsonl"
    report.write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        import_nuclei_jsonl(report, base_url)


def test_rejects_malformed_jsonl_instead_of_silently_dropping_records(tmp_path):
    report = tmp_path / "malformed.jsonl"
    report.write_text('{"template-id":"x"}\nnot-json\n', encoding="utf-8")

    with pytest.raises(ValueError, match="line 2"):
        import_nuclei_jsonl(report, "https://app.example.test")


def test_rejects_non_object_jsonl_records(tmp_path):
    report = tmp_path / "array.jsonl"
    report.write_text("[]\n", encoding="utf-8")

    with pytest.raises(ValueError, match="must be an object"):
        import_nuclei_jsonl(report, "https://app.example.test")


def test_rejects_non_utf8_report(tmp_path):
    report = tmp_path / "non-utf8.jsonl"
    report.write_bytes(b"\xff\xfe")

    with pytest.raises(ValueError, match="UTF-8"):
        import_nuclei_jsonl(report, "https://app.example.test")


def test_requires_report_file(tmp_path):
    with pytest.raises(ValueError, match="regular file"):
        import_nuclei_jsonl(tmp_path / "missing.jsonl", "https://app.example.test")


def test_enforces_report_byte_limit(tmp_path, monkeypatch):
    import aletheore.nuclei_import as importer

    report = tmp_path / "large.jsonl"
    report.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(importer, "MAX_REPORT_BYTES", 1)

    with pytest.raises(ValueError, match="size limit"):
        import_nuclei_jsonl(report, "https://app.example.test")


def test_enforces_per_record_byte_limit(tmp_path, monkeypatch):
    import aletheore.nuclei_import as importer

    report = tmp_path / "large-line.jsonl"
    report.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(importer, "MAX_JSONL_RECORD_BYTES", 1)

    with pytest.raises(ValueError, match="record.*size limit"):
        import_nuclei_jsonl(report, "https://app.example.test")


def test_enforces_record_count_limit(tmp_path, monkeypatch):
    import aletheore.nuclei_import as importer

    report = tmp_path / "too-many.jsonl"
    report.write_text("{}\n{}\n", encoding="utf-8")
    monkeypatch.setattr(importer, "MAX_REPORT_FINDINGS", 1)

    with pytest.raises(ValueError, match="record limit"):
        import_nuclei_jsonl(report, "https://app.example.test")


def test_dast_cli_imports_nuclei_report_into_saved_result(tmp_path, monkeypatch):
    from aletheore import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    report = tmp_path / "nuclei.jsonl"
    report.write_text(
        json.dumps(_record("http/test", "https://app.example.test/admin")),
        encoding="utf-8",
    )
    saved = {}
    monkeypatch.setattr(
        cli,
        "load_evidence",
        lambda _repo: {"repository": {"api_endpoints": {"endpoints": []}}},
    )
    monkeypatch.setattr(
        cli,
        "run_dast",
        lambda *_args, **_kwargs: {"findings": [], "truncated": False, "results": []},
    )
    monkeypatch.setattr(
        cli,
        "save_dast",
        lambda result, _repo, **_kwargs: saved.update(result=result) or tmp_path / "result.json",
    )

    status = cli._dast(
        str(repo), "https://app.example.test", 5.0,
        nuclei_report_path=str(report),
    )

    assert status == 0
    assert saved["result"]["nuclei_import"]["findings_imported"] == 1
    assert saved["result"]["findings"][0]["tool"] == "aletheore_dast"


def test_invalid_nuclei_report_prevents_live_dast_requests(tmp_path, monkeypatch):
    from aletheore import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    report = tmp_path / "bad.jsonl"
    report.write_text("not-json\n", encoding="utf-8")
    monkeypatch.setattr(
        cli,
        "load_evidence",
        lambda _repo: {"repository": {"api_endpoints": {"endpoints": []}}},
    )
    monkeypatch.setattr(
        cli,
        "run_dast",
        lambda *_args, **_kwargs: pytest.fail("live requests must not run for invalid report input"),
    )

    status = cli._dast(
        str(repo), "https://app.example.test", 5.0,
        nuclei_report_path=str(report),
    )

    assert status == 1


def test_dast_command_exposes_nuclei_report_option(tmp_path, monkeypatch):
    from aletheore import cli
    from typer.testing import CliRunner

    repo = tmp_path / "repo"
    repo.mkdir()
    seen = {}

    def fake_dast(*args):
        seen["args"] = args
        return 0

    monkeypatch.setattr(cli, "_dast", fake_dast)
    result = CliRunner().invoke(
        cli.app,
        ["dast", str(repo), "--base-url", "https://app.example.test", "--nuclei-report", str(tmp_path / "scan.jsonl")],
    )

    assert result.exit_code == 0, result.output
    assert seen["args"][-1] == str(tmp_path / "scan.jsonl")
