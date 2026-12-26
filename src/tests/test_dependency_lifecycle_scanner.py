from datetime import datetime, timezone
from unittest.mock import patch

from aletheore.static_analysis import dependency_lifecycle_scanner as scanner


def test_json_refuses_non_allowlisted_registry_urls(monkeypatch):
    def unexpected_open(*_args, **_kwargs):
        raise AssertionError("non-HTTPS/untrusted URL reached urlopen")

    monkeypatch.setattr(scanner.urllib.request, "urlopen", unexpected_open)
    assert scanner._json("file:///etc/passwd") is None
    assert scanner._json("https://example.invalid/package") is None
    assert scanner._json("https://user:secret@pypi.org/package") is None


def _status(latest, **extra):
    return {
        "latest_release": latest,
        "deprecated_versions": set(),
        "yanked_versions": set(),
        **extra,
    }


def test_reports_stale_and_registry_deprecated_pins_with_manifest_paths(monkeypatch, tmp_path):
    old = datetime(2020, 1, 1, tzinfo=timezone.utc)
    now = datetime(2026, 12, 18, tzinfo=timezone.utc)
    pins = [
        ("old-python", "1.0.0", "PyPI"),
        ("@acme/retired", "2.0.0", "npm"),
        ("current-js", "3.0.0", "npm"),
        ("local-sdk", "0.4.0", "LocalRegistry"),
    ]
    owners = {pin: ["."] for pin in pins}
    info = {"dependency_tree_truncation_reasons": []}
    statuses = {
        ("PyPI", "old-python"): _status(old),
        ("npm", "@acme/retired"): _status(now, deprecated_versions={"2.0.0"}),
        ("npm", "current-js"): _status(now),
    }
    monkeypatch.setattr(scanner, "_now", lambda: now)
    monkeypatch.setattr(scanner, "_package_status", lambda ecosystem, name, _bucket: statuses.get((ecosystem, name)))

    (tmp_path / "requirements.txt").write_text("old-python==1.0.0\n")
    (tmp_path / "package.json").write_text('{"dependencies":{"@acme/retired":"2.0.0","current-js":"3.0.0"}}')
    with patch.object(scanner, "collect_pins", return_value=(pins, owners, info)):
        result = scanner.check_dependency_lifecycle(tmp_path)

    assert {finding["rule_id"] for finding in result["findings"]} == {
        "dependency-no-release-for-years", "dependency-deprecated-or-yanked",
    }
    assert {finding["path"] for finding in result["findings"]} == {"requirements.txt", "package.json"}
    assert "LocalRegistry" in result["note"]


def test_reports_unavailable_and_unsupported_lifecycle_coverage(monkeypatch, tmp_path):
    now = datetime(2026, 12, 18, tzinfo=timezone.utc)
    pins = [("private-pkg", "1.0", "npm"), ("unknown-pkg", "1.0", "Conan")]
    monkeypatch.setattr(scanner, "_now", lambda: now)
    monkeypatch.setattr(scanner, "_package_status", lambda *_args: None)
    with patch.object(scanner, "collect_pins", return_value=(pins, {}, {"dependency_tree_truncation_reasons": []})):
        result = scanner.check_dependency_lifecycle(tmp_path)

    assert result["findings"] == []
    assert "metadata unavailable" in result["note"]
    assert "Conan" in result["note"]


def test_npm_provider_extracts_latest_release_and_deprecated_versions(monkeypatch):
    data = {
        "time": {"created": "2018-01-01T00:00:00Z", "modified": "2025-01-01T00:00:00Z",
                 "1.0.0": "2019-01-01T00:00:00Z", "2.0.0": "2025-01-01T00:00:00Z"},
        "versions": {"1.0.0": {"deprecated": "unsupported"}, "2.0.0": {}},
    }
    monkeypatch.setattr(scanner, "_json", lambda *_args, **_kwargs: data)

    status = scanner._npm_status("example")

    assert status["latest_release"] == datetime(2025, 1, 1, tzinfo=timezone.utc)
    assert status["deprecated_versions"] == {"1.0.0"}


def test_pypi_provider_extracts_release_dates_yanks_and_inactive_classifier(monkeypatch):
    data = {
        "info": {"classifiers": ["Development Status :: 7 - Inactive"]},
        "releases": {
            "1.0": [{"upload_time_iso_8601": "2020-01-01T00:00:00Z", "yanked": True}],
            "2.0": [{"upload_time_iso_8601": "2022-01-01T00:00:00Z", "yanked": False}],
        },
    }
    monkeypatch.setattr(scanner, "_json", lambda *_args, **_kwargs: data)

    status = scanner._pypi_status("example")

    assert status["latest_release"] == datetime(2022, 1, 1, tzinfo=timezone.utc)
    assert status["yanked_versions"] == {"1.0"}
    assert status["deprecated"] is True


def test_nuget_provider_distinguishes_deprecated_and_unlisted_versions(monkeypatch):
    data = {"items": [{"items": [
        {"catalogEntry": {"version": "1.0.0", "published": "2021-01-01T00:00:00Z", "deprecation": {"reasons": ["Legacy"]}}},
        {"catalogEntry": {"version": "2.0.0", "published": "2025-01-01T00:00:00Z", "listed": False}},
    ]}]}
    monkeypatch.setattr(scanner, "_json", lambda *_args, **_kwargs: data)

    status = scanner._nuget_status("Example")

    assert status["deprecated_versions"] == {"1.0.0"}
    assert status["unlisted_versions"] == {"2.0.0"}
    assert status["latest_release"] == datetime(2021, 1, 1, tzinfo=timezone.utc)
