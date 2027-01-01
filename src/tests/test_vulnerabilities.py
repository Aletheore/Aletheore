import json
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from aletheore.vulnerabilities import check_vulnerabilities


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("fastapi==0.100.0\nrequests>=2.0\n# comment\n")
    (repo / "package.json").write_text(
        json.dumps({"dependencies": {"left-pad": "^1.3.0"}, "devDependencies": {}})
    )
    return repo


def test_python_dependency_manifest_reads_pin_after_former_two_megabyte_limit(tmp_path):
    from aletheore.vulnerabilities import _parse_pip_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    manifest = repo / "requirements.txt"
    manifest.write_text("# " + ("x" * (2 * 1024 * 1024)) + "\nlate-package==1.2.3\n", encoding="utf-8")

    assert ("late-package", "1.2.3", "PyPI") in _parse_pip_pins(repo)


def _mock_response(payload: dict):
    mock = MagicMock()
    mock.read.return_value = json.dumps(payload).encode("utf-8")
    mock.__enter__.return_value = mock
    mock.__exit__.return_value = False
    return mock


def test_check_vulnerabilities_parses_pinned_pip_and_npm_versions(tmp_path):
    repo = make_repo(tmp_path)
    batch_response = _mock_response({"results": [{}, {}, {}]})

    with patch("aletheore.vulnerabilities.urllib.request.urlopen", return_value=batch_response) as mock_urlopen:
        result = check_vulnerabilities(repo)

    assert result == {"checked": True, "reason": None, "findings": []}
    sent_request = mock_urlopen.call_args[0][0]
    sent_body = json.loads(sent_request.data)
    queries = sent_body["queries"]
    assert {"package": {"name": "fastapi", "ecosystem": "PyPI"}, "version": "0.100.0"} in queries
    assert {"package": {"name": "left-pad", "ecosystem": "npm"}, "version": "1.3.0"} in queries
    # Real bug this guards against regressing: requests>=2.0 (an unpinned,
    # non-"==" specifier) used to be completely invisible to CVE scanning -
    # the old requirements.txt parser required a literal "==" to consider a
    # line at all. See _parse_pip_pins's own comment.
    assert {"package": {"name": "requests", "ecosystem": "PyPI"}, "version": "2.0"} in queries


def test_check_vulnerabilities_reports_a_real_finding(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("fastapi==0.100.0\n")

    batch_response = _mock_response({"results": [{"vulns": [{"id": "PYSEC-2024-38"}]}]})
    detail_response = _mock_response(
        {
            "id": "PYSEC-2024-38",
            "details": "ReDoS in multipart form parsing.",
            "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H"}],
        }
    )

    with patch(
        "aletheore.vulnerabilities.urllib.request.urlopen",
        side_effect=[batch_response, detail_response],
    ):
        result = check_vulnerabilities(repo)

    assert result["checked"] is True
    assert len(result["findings"]) == 1
    finding = result["findings"][0]
    assert finding["package"] == "fastapi"
    assert finding["advisory_id"] == "PYSEC-2024-38"
    assert finding["severity"] == [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H"}]


def test_check_vulnerabilities_fetches_advisory_details_concurrently_not_serially(tmp_path):
    # Same real-world shape as licenses.py's own concurrency fix: one
    # blocking HTTP call per advisory, fully serial, on a repo with many
    # findings. 10 advisories here, each with a simulated 0.1s round-trip:
    # serial would take >= 1.0s; with real concurrency this must complete
    # in a small fraction of that.
    import time

    from aletheore import vulnerabilities

    repo = tmp_path / "repo"
    repo.mkdir()
    requirements = "\n".join(f"pkg{i}==1.0.{i}" for i in range(10))
    (repo / "requirements.txt").write_text(requirements + "\n")

    batch_response = _mock_response(
        {"results": [{"vulns": [{"id": f"PYSEC-2024-{i}"}]} for i in range(10)]}
    )

    def slow_urlopen(request, timeout=None, context=None):
        if request.full_url == vulnerabilities.OSV_BATCH_URL:
            return batch_response
        time.sleep(0.1)
        return _mock_response({"summary": "x", "severity": []})

    with patch("aletheore.vulnerabilities.urllib.request.urlopen", side_effect=slow_urlopen):
        start = time.monotonic()
        result = check_vulnerabilities(repo, cache_path=tmp_path / "cache.json")
        elapsed = time.monotonic() - start

    assert result["checked"] is True
    assert len(result["findings"]) == 10
    assert elapsed < 1.0, f"took {elapsed:.2f}s - advisory detail fetches are not running concurrently"


def test_check_vulnerabilities_degrades_gracefully_on_network_failure(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("fastapi==0.100.0\n")

    with patch(
        "aletheore.vulnerabilities.urllib.request.urlopen",
        side_effect=urllib.error.URLError("connection refused"),
    ):
        result = check_vulnerabilities(repo)

    assert result["checked"] is False
    assert "connection refused" in result["reason"]
    assert result["findings"] == []


@pytest.mark.parametrize("body", [b"<html>login</html>", b"{}", b"[]", b'{"results": null}'])
def test_check_vulnerabilities_degrades_gracefully_on_unreadable_reply(tmp_path, body):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("fastapi==0.100.0\n")
    cache_path = tmp_path / "cache.json"
    response = MagicMock()
    response.read.return_value = body
    response.__enter__.return_value = response
    response.__exit__.return_value = False

    with patch("aletheore.vulnerabilities.urllib.request.urlopen", return_value=response):
        result = check_vulnerabilities(repo, cache_path=cache_path)

    assert result["checked"] is False
    assert "could not be read" in result["reason"]
    assert result["findings"] == []
    assert not cache_path.exists()


def test_check_vulnerabilities_degrades_gracefully_when_a_manifest_read_fails(tmp_path):
    # Real gap found via audit: none of the _parse_*_pins() functions guard
    # their own read_text() against a manifest disappearing between its
    # exists() check and the read (a real TOCTOU race on any OS) or against
    # a path exceeding Windows' legacy MAX_PATH limit - an OSError there
    # used to crash the whole scan instead of degrading just this section,
    # the same way an OSV.dev network failure already degrades gracefully
    # (test above).
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("fastapi==0.100.0\n")

    real_open = Path.open

    def flaky_open(self, *args, **kwargs):
        if self == repo / "requirements.txt":
            raise OSError("simulated: path too long")
        return real_open(self, *args, **kwargs)

    with patch.object(Path, "open", flaky_open), patch(
        "aletheore.vulnerabilities.Path.read_bytes",
        side_effect=OSError("simulated: path too long"),
    ):
        result = check_vulnerabilities(repo)

    assert result["checked"] is False
    assert "path too long" in result["reason"]
    assert result["findings"] == []


def test_check_vulnerabilities_no_pins_short_circuits_without_network_call(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    with patch("aletheore.vulnerabilities.urllib.request.urlopen") as mock_urlopen:
        result = check_vulnerabilities(repo)

    mock_urlopen.assert_not_called()
    assert result == {"checked": True, "reason": None, "findings": []}


def test_check_vulnerabilities_second_scan_skips_network_call_entirely(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("fastapi==0.100.0\n")

    batch_response = _mock_response({"results": [{}]})
    with patch(
        "aletheore.vulnerabilities.urllib.request.urlopen", return_value=batch_response
    ) as mock_urlopen:
        first = check_vulnerabilities(repo)
    assert mock_urlopen.call_count == 1

    # Second scan of the same repo, same pin - the OSV.dev round-trip must
    # not happen again within the cache's TTL, even if the mock would now
    # error if called (proving it really isn't called, not just returning
    # a stale-but-coincidentally-correct answer).
    with patch(
        "aletheore.vulnerabilities.urllib.request.urlopen",
        side_effect=AssertionError("network must not be called on a cache hit"),
    ) as mock_urlopen:
        second = check_vulnerabilities(repo)

    mock_urlopen.assert_not_called()
    assert second == first


def test_check_vulnerabilities_only_queries_the_uncached_subset(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("fastapi==0.100.0\n")
    (repo / "package.json").write_text(
        json.dumps({"dependencies": {"left-pad": "^1.3.0"}})
    )

    # First scan caches both pins.
    batch_response = _mock_response({"results": [{}, {}]})
    with patch("aletheore.vulnerabilities.urllib.request.urlopen", return_value=batch_response):
        check_vulnerabilities(repo)

    # Second scan adds a brand-new dependency - only that one should reach
    # OSV.dev, cached fastapi/left-pad must not be re-queried.
    (repo / "requirements.txt").write_text("fastapi==0.100.0\nrequests==2.31.0\n")
    second_batch_response = _mock_response({"results": [{}]})
    with patch(
        "aletheore.vulnerabilities.urllib.request.urlopen", return_value=second_batch_response
    ) as mock_urlopen:
        check_vulnerabilities(repo)

    sent_request = mock_urlopen.call_args[0][0]
    sent_body = json.loads(sent_request.data)
    queried_names = {q["package"]["name"] for q in sent_body["queries"]}
    assert queried_names == {"requests"}


def test_check_vulnerabilities_expired_cache_entry_is_requeried(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("fastapi==0.100.0\n")

    batch_response = _mock_response({"results": [{}]})
    with patch("aletheore.vulnerabilities.urllib.request.urlopen", return_value=batch_response):
        check_vulnerabilities(repo)

    # Force every cache entry to look 25 hours old - past the 24h TTL.
    import aletheore.vulnerabilities as vulnerabilities_module

    cache_path = vulnerabilities_module.DEFAULT_VULNERABILITY_CACHE_PATH
    cache = json.loads(cache_path.read_text())
    for entry in cache.values():
        entry["cached_at"] -= 25 * 60 * 60
    cache_path.write_text(json.dumps(cache))

    with patch(
        "aletheore.vulnerabilities.urllib.request.urlopen", return_value=batch_response
    ) as mock_urlopen:
        check_vulnerabilities(repo)

    mock_urlopen.assert_called_once()


def test_parse_go_pins_reads_require_block(tmp_path):
    from aletheore.vulnerabilities import _parse_go_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "go.mod").write_text(
        "module example.com/thing\n\n"
        "go 1.21\n\n"
        "require (\n"
        "\tgithub.com/gin-gonic/gin v1.9.0\n"
        "\tgithub.com/pkg/errors v0.9.1 // indirect\n"
        ")\n"
    )

    pins = _parse_go_pins(repo)

    assert ("github.com/gin-gonic/gin", "v1.9.0", "Go") in pins
    assert ("github.com/pkg/errors", "v0.9.1", "Go") in pins


def test_parse_go_pins_reads_single_line_require(tmp_path):
    from aletheore.vulnerabilities import _parse_go_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "go.mod").write_text(
        "module example.com/thing\n\nrequire github.com/gin-gonic/gin v1.9.0\n"
    )

    pins = _parse_go_pins(repo)

    assert pins == [("github.com/gin-gonic/gin", "v1.9.0", "Go")]


def test_parse_go_pins_empty_when_no_go_mod(tmp_path):
    from aletheore.vulnerabilities import _parse_go_pins

    repo = tmp_path / "repo"
    repo.mkdir()

    assert _parse_go_pins(repo) == []


def test_check_vulnerabilities_includes_go_pins(tmp_path):
    from aletheore.vulnerabilities import check_vulnerabilities

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "go.mod").write_text("module x\n\nrequire github.com/gin-gonic/gin v1.9.0\n")

    mock = MagicMock()
    mock.read.return_value = b'{"results": [{}]}'
    mock.__enter__.return_value = mock
    mock.__exit__.return_value = False

    with patch("aletheore.vulnerabilities.urllib.request.urlopen", return_value=mock) as mock_urlopen:
        result = check_vulnerabilities(repo)

    assert result == {"checked": True, "reason": None, "findings": []}
    sent_body = json.loads(mock_urlopen.call_args[0][0].data)
    assert {
        "package": {"name": "github.com/gin-gonic/gin", "ecosystem": "Go"},
        "version": "v1.9.0",
    } in sent_body["queries"]


def test_check_vulnerabilities_attaches_pypi_affected_imports(tmp_path, monkeypatch):
    import aletheore.vulnerabilities as vulnerabilities

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("Pillow==10.0.0\n", encoding="utf-8")
    monkeypatch.setattr(
        vulnerabilities,
        "_query_batch",
        lambda pins, timeout: [{"vulns": [{"id": "PYSEC-2026-1234"}]}],
    )
    monkeypatch.setattr(
        vulnerabilities,
        "_fetch_vuln_detail",
        lambda _advisory_id, _timeout: {
            "summary": "Affected image font loader",
            "affected": [{
                "package": {"name": "pillow", "ecosystem": "PyPI"},
                "ecosystem_specific": {"imports": [
                    {"attribute": "ImageFont", "modules": ["PIL"]}
                ]},
            }],
        },
    )

    result = vulnerabilities.check_vulnerabilities(
        repo, cache_path=tmp_path / "vulnerability-cache.json"
    )

    assert result["findings"][0]["pypi_affected_imports"] == [
        {"module": "PIL", "attribute": "ImageFont", "symbol": "PIL.ImageFont"}
    ]


def test_check_vulnerabilities_attaches_exact_npm_affected_symbols(tmp_path, monkeypatch):
    import aletheore.vulnerabilities as vulnerabilities

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text(
        '{"dependencies":{"shell-quote":"1.10.0"}}', encoding="utf-8"
    )
    monkeypatch.setattr(
        vulnerabilities,
        "_query_batch",
        lambda pins, timeout: [{"vulns": [{"id": "GHSA-test"}]}],
    )
    monkeypatch.setattr(
        vulnerabilities,
        "_fetch_vuln_detail",
        lambda _advisory_id, _timeout: {
            "affected": [
                {
                    "package": {"name": "shell-quote", "ecosystem": "PyPI"},
                    "ecosystem_specific": {"symbols": ["wrong-ecosystem"]},
                },
                {
                    "package": {"name": "another-package", "ecosystem": "npm"},
                    "ecosystem_specific": {"symbols": ["ignored"]},
                },
                {
                    "package": {"name": "shell-quote", "ecosystem": "npm"},
                    "ecosystem_specific": {"symbols": ["quote"], "affects": {"functions": ["quote"]}},
                },
            ],
        },
    )

    result = vulnerabilities.check_vulnerabilities(
        repo, cache_path=tmp_path / "vulnerability-cache.json"
    )

    assert result["findings"][0]["npm_affected_symbols"] == ["quote"]


def test_parse_cargo_pins_reads_package_tables(tmp_path):
    from aletheore.vulnerabilities import _parse_cargo_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Cargo.lock").write_text(
        '# This file is automatically @generated by Cargo.\n'
        "version = 3\n\n"
        "[[package]]\n"
        'name = "serde"\n'
        'version = "1.0.219"\n'
        'source = "registry+https://github.com/rust-lang/crates.io-index"\n\n'
        "[[package]]\n"
        'name = "libc"\n'
        'version = "0.2.169"\n'
        'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
    )

    pins = _parse_cargo_pins(repo)

    assert ("serde", "1.0.219", "crates.io") in pins
    assert ("libc", "0.2.169", "crates.io") in pins


def test_parse_swift_package_resolved_pins_reads_real_v2_schema(tmp_path):
    # Real content from vapor/penny-bot's committed Package.resolved (schema
    # v3, current format at time of writing) - not a hand-invented shape.
    from aletheore.vulnerabilities import _parse_swift_package_resolved_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Package.resolved").write_text(
        """{
          "originHash" : "abc123",
          "pins" : [
            {
              "identity" : "async-http-client",
              "kind" : "remoteSourceControl",
              "location" : "https://github.com/swift-server/async-http-client.git",
              "state" : {
                "revision" : "9544287b9416c0bc71e58b9f3aead8dd14b16103",
                "version" : "1.36.0"
              }
            },
            {
              "identity" : "discordbm",
              "kind" : "remoteSourceControl",
              "location" : "https://github.com/DiscordBM/DiscordBM.git",
              "state" : {
                "branch" : "main",
                "revision" : "b01d40baf434cc968b113ff44c9eecd40bfb6e9e"
              }
            }
          ],
          "version" : 3
        }"""
    )

    pins = _parse_swift_package_resolved_pins(repo)

    assert ("github.com/swift-server/async-http-client", "1.36.0", "SwiftURL") in pins
    # DiscordBM tracks a branch, not a released version - no SEMVER range
    # could ever match it, so it's correctly excluded rather than guessed at.
    assert len(pins) == 1


def test_parse_swift_package_resolved_pins_reads_v1_schema(tmp_path):
    from aletheore.vulnerabilities import _parse_swift_package_resolved_pins

    (tmp_path / "Package.resolved").write_text(json.dumps({
        "object": {
            "pins": [
                {
                    "package": "swift-nio",
                    "repositoryURL": "https://github.com/apple/swift-nio.git",
                    "state": {"branch": None, "revision": "0123abc", "version": "2.10.0"},
                }
            ]
        },
        "version": 1,
    }))

    assert _parse_swift_package_resolved_pins(tmp_path) == [("github.com/apple/swift-nio", "2.10.0", "SwiftURL")]


@pytest.mark.parametrize(
    "location",
    ["git@github.com:apple/swift-nio.git", "ssh://git@github.com/apple/swift-nio.git"],
)
def test_swift_package_url_to_osv_name_reads_ssh_remotes(location):
    from aletheore.vulnerabilities import _swift_package_url_to_osv_name

    assert _swift_package_url_to_osv_name(location) == "github.com/apple/swift-nio"


def test_parse_swift_package_resolved_pins_empty_when_no_manifest(tmp_path):
    from aletheore.vulnerabilities import _parse_swift_package_resolved_pins

    repo = tmp_path / "repo"
    repo.mkdir()

    assert _parse_swift_package_resolved_pins(repo) == []


def test_parse_podfile_lock_pins_maps_released_public_github_sources(tmp_path):
    from aletheore.vulnerabilities import _parse_podfile_lock_pins

    (tmp_path / "Podfile.lock").write_text(
        "PODS:\n"
        "  - Alamofire (5.9.1)\n"
        "  - Alamofire/Features (5.9.1)\n"
        "  - PrivatePod (1.2.3)\n"
        "  - BranchPod (2.0.0)\n"
        "EXTERNAL SOURCES:\n"
        "  Alamofire:\n"
        "    :git: https://github.com/Alamofire/Alamofire.git\n"
        "    :tag: 5.9.1\n"
        "  PrivatePod:\n"
        "    :git: https://git.example.internal/mobile/private-pod.git\n"
        "    :tag: 1.2.3\n"
        "  BranchPod:\n"
        "    :git: https://github.com/example/branch-pod.git\n"
        "    :branch: main\n"
    )

    assert _parse_podfile_lock_pins(tmp_path) == [
        ("github.com/Alamofire/Alamofire", "5.9.1", "SwiftURL")
    ]


def test_cocoapods_vulnerability_scan_reports_partial_mapping_coverage(tmp_path, monkeypatch):
    from aletheore import vulnerabilities

    (tmp_path / "Podfile").write_text("target 'Demo' do\n  pod 'Example'\nend\n")
    (tmp_path / "Podfile.lock").write_text(
        "PODS:\n"
        "  - Alamofire (5.9.1)\n"
        "  - RegistryOnlyPod (1.0.0)\n"
        "EXTERNAL SOURCES:\n"
        "  Alamofire:\n"
        "    :git: https://github.com/Alamofire/Alamofire.git\n"
        "    :tag: 5.9.1\n"
    )
    captured = {}

    def fake_query_batch(pins, timeout):
        captured["pins"] = pins
        return [{"vulns": []} for _ in pins]

    monkeypatch.setattr(vulnerabilities, "_query_batch", fake_query_batch)
    result = vulnerabilities.check_vulnerabilities(tmp_path, cache_path=tmp_path / "cache.json")

    assert captured["pins"] == [("github.com/Alamofire/Alamofire", "5.9.1", "SwiftURL")]
    assert result["checked"] is True
    assert result["partial_advisory_coverage"] is True
    assert "RegistryOnlyPod" not in result["note"]
    assert "packages from Specs repositories" in result["note"]


def test_parse_pubspec_lock_pins_skips_non_registry_and_collects_once(tmp_path):
    from aletheore.vulnerabilities import _parse_pubspec_lock_pins, collect_pins

    (tmp_path / "pubspec.lock").write_text(
        """packages:
  collection:
    dependency: transitive
    source: hosted
    version: "1.19.1"
  private_package:
    dependency: transitive
    description:
      name: private_package
      url: "https://pub.mycorp.example"
    source: hosted
    version: "2.0.0"
  flutter:
    dependency: direct main
    source: sdk
    version: "0.0.0"
  local_package:
    dependency: transitive
    source: path
    version: "1.0.0"
  git_package:
    dependency: transitive
    source: git
    version: "2.0.0"
sdks:
  dart: ">=3.0.0 <4.0.0"
""",
        encoding="utf-8",
    )

    expected = [("collection", "1.19.1", "Pub")]
    assert _parse_pubspec_lock_pins(tmp_path) == expected
    assert collect_pins(tmp_path)[0] == expected


def test_parse_vcpkg_lock_pins_preserves_port_revision_and_deduplicates(tmp_path):
    from aletheore.vulnerabilities import _parse_vcpkg_pins, collect_pins

    (tmp_path / "vcpkg-lock.json").write_text(
        json.dumps({
            "version": 1,
            "dependencies": [
                {"name": "fmt", "version": "11.0.2#3"},
                {"name": "zlib", "version": "1.3.1", "port-version": 2},
                {"name": "fmt", "version": "11.0.2#3"},
                {"name": "Bad_Name", "version": "1.0.0"},
                {"name": "missing-version"},
            ],
        }),
        encoding="utf-8",
    )

    expected = [("fmt", "11.0.2#3", "vcpkg"), ("zlib", "1.3.1#2", "vcpkg")]
    assert _parse_vcpkg_pins(tmp_path) == expected
    assert collect_pins(tmp_path)[0] == expected


def test_vcpkg_pin_limit_is_reported_as_partial_advisory_coverage(tmp_path, monkeypatch):
    from aletheore import vulnerabilities

    (tmp_path / "vcpkg-lock.json").write_text(
        json.dumps({"version": 1, "dependencies": [
            {"name": "fmt", "version": "11.0.2"},
            {"name": "zlib", "version": "1.3.1"},
        ]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(vulnerabilities, "_MAX_LOCKFILE_PACKAGES", 1)

    pins, _manifests, info = vulnerabilities.collect_pins(tmp_path)
    fields = vulnerabilities._pin_info_fields(info)

    assert pins == [("fmt", "11.0.2", "vcpkg")]
    assert "vcpkg-lock.json package count limit exceeded" in fields["note"]


def test_vcpkg_osv_batch_query_uses_purl_port_version_qualifier():
    from aletheore.vulnerabilities import _query_batch

    with patch("aletheore.vulnerabilities.urllib.request.urlopen", return_value=_mock_response({"results": []})) as mock_urlopen:
        assert _query_batch([("fmt", "11.0.2#3", "vcpkg")], timeout=5) == []

    request = mock_urlopen.call_args.args[0]
    assert json.loads(request.data) == {
        "queries": [{
            "package": {"purl": "pkg:vcpkg/fmt?port_version=3"},
            "version": "11.0.2",
        }],
    }


@pytest.mark.parametrize("content", ["", "packages:\n  collection: [unterminated\n"])
def test_parse_pubspec_lock_pins_returns_nothing_for_malformed_yaml(tmp_path, content):
    from aletheore.vulnerabilities import _parse_pubspec_lock_pins

    (tmp_path / "pubspec.lock").write_text(content, encoding="utf-8")

    assert _parse_pubspec_lock_pins(tmp_path) == []


def test_yaml_dependency_lockfiles_stream_past_two_megabytes(tmp_path, monkeypatch):
    from aletheore.vulnerabilities import _parse_podfile_lock_pins, _parse_pubspec_lock_pins

    (tmp_path / "pubspec.lock").write_text(
        "# " + ("large lockfile comment " * 100_000) + "\n"
        "packages:\n  collection:\n    source: hosted\n    version: \"1.19.1\"\n",
        encoding="utf-8",
    )
    (tmp_path / "Podfile.lock").write_text(
        "# " + ("large lockfile comment " * 100_000) + "\n"
        "PODS:\n  - Alamofire (5.9.1)\nEXTERNAL SOURCES:\n"
        "  Alamofire:\n    :git: https://github.com/Alamofire/Alamofire.git\n    :tag: 5.9.1\n",
        encoding="utf-8",
    )
    assert (tmp_path / "pubspec.lock").stat().st_size > 2 * 1024 * 1024
    assert (tmp_path / "Podfile.lock").stat().st_size > 2 * 1024 * 1024

    def reject_whole_file_read(_path):
        raise AssertionError("YAML dependency scanning must parse from a file stream")

    monkeypatch.setattr(Path, "read_text", reject_whole_file_read)

    assert _parse_pubspec_lock_pins(tmp_path) == [("collection", "1.19.1", "Pub")]
    assert _parse_podfile_lock_pins(tmp_path) == [
        ("github.com/Alamofire/Alamofire", "5.9.1", "SwiftURL")
    ]
def test_parse_cargo_pins_skips_workspace_git_and_private_registry_crates(tmp_path):
    from aletheore.vulnerabilities import _parse_cargo_pins

    (tmp_path / "Cargo.toml").write_text('[dependencies]\nfork = { git = "https://github.com/acme/fork", version = "0.2" }\n')
    lock = (
        "version = 4\n\n"
        '[[package]]\nname = "time"\nversion = "0.1.0"\n\n'
        '[[package]]\nname = "fork"\nversion = "0.2.0"\nsource = "git+https://github.com/acme/fork#0123abc"\n\n'
        '[[package]]\nname = "internal"\nversion = "1.0.0"\nsource = "sparse+https://crates.acme.test/index/"\n\n'
    )
    (tmp_path / "Cargo.lock").write_text(lock)
    assert _parse_cargo_pins(tmp_path) == []

    (tmp_path / "Cargo.lock").write_text(
        lock + '[[package]]\nname = "serde"\nversion = "1.0.219"\nsource = "sparse+https://index.crates.io/"\n'
    )
    assert _parse_cargo_pins(tmp_path) == [("serde", "1.0.219", "crates.io")]


def test_parse_cargo_pins_empty_when_no_cargo_lock(tmp_path):
    from aletheore.vulnerabilities import _parse_cargo_pins

    repo = tmp_path / "repo"
    repo.mkdir()

    assert _parse_cargo_pins(repo) == []


def test_parse_maven_pins_reads_direct_dependencies(tmp_path):
    from aletheore.vulnerabilities import _parse_maven_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pom.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<project xmlns="http://maven.apache.org/POM/4.0.0">\n'
        "  <dependencies>\n"
        "    <dependency>\n"
        "      <groupId>org.springframework</groupId>\n"
        "      <artifactId>spring-core</artifactId>\n"
        "      <version>6.1.14</version>\n"
        "    </dependency>\n"
        "    <dependency>\n"
        "      <groupId>com.example</groupId>\n"
        "      <artifactId>interpolated</artifactId>\n"
        "      <version>${some.property}</version>\n"
        "    </dependency>\n"
        "  </dependencies>\n"
        "</project>\n"
    )

    pins = _parse_maven_pins(repo)

    assert ("org.springframework:spring-core", "6.1.14", "Maven") in pins
    assert not any(p[0] == "com.example:interpolated" for p in pins)


def test_parse_maven_pom_rejects_xml_entities(tmp_path):
    from aletheore.vulnerabilities import _parse_maven_pom

    pom = tmp_path / "pom.xml"
    pom.write_text(
        '<!DOCTYPE project [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        "<project><dependencies>&xxe;</dependencies></project>",
        encoding="utf-8",
    )
    assert _parse_maven_pom(pom, set()) == []


def test_parse_maven_pins_reads_dependencies_from_a_pom_with_no_declared_namespace(tmp_path):
    # Real bug found via audit: every lookup in _parse_maven_pom was
    # namespace-prefixed against "http://maven.apache.org/POM/4.0.0", but
    # Maven does not require a pom.xml to declare that xmlns on <project>
    # for a build to work - a real, hand-written or legacy pom.xml commonly
    # omits it, unlike the POMs Maven Central itself serves. Every m:-
    # prefixed lookup silently matched nothing against such a file,
    # returning [] - indistinguishable from "no dependencies" - for a repo
    # whose real pom.xml declares real, potentially vulnerable dependencies.
    from aletheore.vulnerabilities import _parse_maven_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pom.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<project>\n"
        "  <dependencies>\n"
        "    <dependency>\n"
        "      <groupId>com.fasterxml.jackson.core</groupId>\n"
        "      <artifactId>jackson-databind</artifactId>\n"
        "      <version>2.9.8</version>\n"
        "    </dependency>\n"
        "  </dependencies>\n"
        "</project>\n"
    )

    pins = _parse_maven_pins(repo)

    assert ("com.fasterxml.jackson.core:jackson-databind", "2.9.8", "Maven") in pins


def test_parse_maven_pins_ignores_a_foreign_namespaced_dependencies_element(tmp_path):
    # Flash Review finding on PR #599: the original fix stripped every
    # "{uri}" prefix, not just Maven's own POM namespace - a real pom.xml
    # can embed a build plugin's own foreign-namespaced config block (e.g.
    # <vendor:dependencies>), and stripping that too made it
    # indistinguishable from a real Maven <dependencies> element, pulling
    # in a fabricated dependency that isn't part of the project's real
    # Maven dependency set.
    from aletheore.vulnerabilities import _parse_maven_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pom.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<project xmlns="http://maven.apache.org/POM/4.0.0" '
        'xmlns:vendor="http://example.com/vendor-plugin">\n'
        "  <dependencies>\n"
        "    <dependency>\n"
        "      <groupId>com.fasterxml.jackson.core</groupId>\n"
        "      <artifactId>jackson-databind</artifactId>\n"
        "      <version>2.9.8</version>\n"
        "    </dependency>\n"
        "  </dependencies>\n"
        "  <build>\n"
        "    <plugins>\n"
        "      <plugin>\n"
        "        <configuration>\n"
        "          <vendor:dependencies>\n"
        "            <vendor:dependency>fake:not-a-real-maven-dep:9.9.9</vendor:dependency>\n"
        "          </vendor:dependencies>\n"
        "        </configuration>\n"
        "      </plugin>\n"
        "    </plugins>\n"
        "  </build>\n"
        "</project>\n"
    )

    pins = _parse_maven_pins(repo)

    assert pins == [("com.fasterxml.jackson.core:jackson-databind", "2.9.8", "Maven")]


def test_parse_maven_pins_empty_when_no_pom(tmp_path):
    from aletheore.vulnerabilities import _parse_maven_pins

    repo = tmp_path / "repo"
    repo.mkdir()

    assert _parse_maven_pins(repo) == []


def test_parse_gemfile_lock_pins_reads_gem_specs_only(tmp_path):
    from aletheore.vulnerabilities import _parse_gemfile_lock_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Gemfile.lock").write_text(
        "PATH\n"
        "  remote: .\n"
        "  specs:\n"
        "    mygem (1.0.0)\n"
        "      activesupport (= 8.0.0)\n\n"
        "GEM\n"
        "  remote: https://rubygems.org/\n"
        "  specs:\n"
        "    activesupport (8.0.0)\n"
        "      base64\n"
        "    nokogiri (1.16.7)\n"
        "      mini_portile2 (~> 2.8.2)\n\n"
        "PLATFORMS\n"
        "  ruby\n"
    )

    pins = _parse_gemfile_lock_pins(repo)

    assert ("activesupport", "8.0.0", "RubyGems") in pins
    assert ("nokogiri", "1.16.7", "RubyGems") in pins
    assert not any(p[0] == "mygem" for p in pins)
    assert not any(p[0] == "base64" for p in pins)
    assert not any(p[0] == "mini_portile2" for p in pins)


def test_parse_gemfile_lock_pins_drops_the_platform_of_a_precompiled_gem(tmp_path):
    from aletheore.vulnerabilities import _parse_gemfile_lock_pins

    (tmp_path / "Gemfile.lock").write_text(
        "GEM\n"
        "  remote: https://rubygems.org/\n"
        "  specs:\n"
        "    nokogiri (1.15.4-arm64-darwin)\n"
        "      racc (~> 1.4)\n"
        "    nokogiri (1.15.4-x86_64-linux)\n"
        "      racc (~> 1.4)\n"
        "    racc (1.7.1)\n"
        "    rails (7.1.0.rc1)\n"
    )

    assert _parse_gemfile_lock_pins(tmp_path) == [
        ("nokogiri", "1.15.4", "RubyGems"),
        ("racc", "1.7.1", "RubyGems"),
        ("rails", "7.1.0.rc1", "RubyGems"),
    ]


def test_parse_gemfile_lock_pins_empty_when_no_gemfile_lock(tmp_path):
    from aletheore.vulnerabilities import _parse_gemfile_lock_pins

    repo = tmp_path / "repo"
    repo.mkdir()

    assert _parse_gemfile_lock_pins(repo) == []


_BUNDLER_LOCK_TEXT = (
    "PATH\n"
    "  remote: .\n"
    "  specs:\n"
    "    mygem (1.0.0)\n"
    "      rack (>= 3.0)\n\n"
    "GEM\n"
    "  remote: https://rubygems.org/\n"
    "  specs:\n"
    "    nokogiri (1.15.4-x86_64-linux)\n"
    "      racc (~> 1.4)\n"
    "    racc (1.7.1)\n"
    "    rack (3.0.0)\n\n"
    "PLATFORMS\n"
    "  x86_64-linux\n"
)


def test_parse_gemfile_lock_pins_reads_gems_locked_like_gemfile_lock(tmp_path):
    from aletheore.vulnerabilities import _parse_gemfile_lock_pins

    for name in ("Gemfile.lock", "gems.locked"):
        (tmp_path / name).mkdir()
        (tmp_path / name / name).write_text(_BUNDLER_LOCK_TEXT)

    pins = _parse_gemfile_lock_pins(tmp_path / "gems.locked")

    assert pins == [
        ("nokogiri", "1.15.4", "RubyGems"),
        ("racc", "1.7.1", "RubyGems"),
        ("rack", "3.0.0", "RubyGems"),
    ]
    assert pins == _parse_gemfile_lock_pins(tmp_path / "Gemfile.lock")


def test_parse_gemfile_lock_pins_lists_a_gem_once_when_both_lockfiles_exist(tmp_path):
    from aletheore.vulnerabilities import _parse_gemfile_lock_pins

    (tmp_path / "Gemfile.lock").write_text(_BUNDLER_LOCK_TEXT)
    (tmp_path / "gems.locked").write_text(_BUNDLER_LOCK_TEXT)

    assert _parse_gemfile_lock_pins(tmp_path) == [
        ("nokogiri", "1.15.4", "RubyGems"),
        ("racc", "1.7.1", "RubyGems"),
        ("rack", "3.0.0", "RubyGems"),
    ]


def test_parse_gemfile_lock_pins_keeps_a_version_only_one_lockfile_pins(tmp_path):
    from aletheore.vulnerabilities import _parse_gemfile_lock_pins

    (tmp_path / "Gemfile.lock").write_text("GEM\n  remote: https://rubygems.org/\n  specs:\n    rack (3.0.0)\n")
    (tmp_path / "gems.locked").write_text(
        "GEM\n  remote: https://rubygems.org/\n  specs:\n    rack (3.1.8)\n    rake (13.2.1)\n"
    )

    assert _parse_gemfile_lock_pins(tmp_path) == [
        ("rack", "3.0.0", "RubyGems"),
        ("rack", "3.1.8", "RubyGems"),
        ("rake", "13.2.1", "RubyGems"),
    ]


def test_parse_gemfile_lock_pins_prefers_gems_locked_over_gemspec(tmp_path):
    from aletheore.vulnerabilities import _parse_gemfile_lock_pins

    (tmp_path / "mygem.gemspec").write_text('Gem::Specification.new { |s| s.add_dependency "rack", "~> 2.0" }\n')
    (tmp_path / "gems.locked").write_text("GEM\n  remote: https://rubygems.org/\n  specs:\n    rack (3.0.0)\n")

    assert _parse_gemfile_lock_pins(tmp_path) == [("rack", "3.0.0", "RubyGems")]


def test_collect_pins_finds_gems_locked_in_a_subdirectory(tmp_path):
    from aletheore.manifests import clear_manifest_cache
    from aletheore.vulnerabilities import collect_pins

    (tmp_path / "api").mkdir()
    (tmp_path / "api" / "gems.rb").write_text('source "https://rubygems.org"\ngem "rack"\n')
    (tmp_path / "api" / "gems.locked").write_text(_BUNDLER_LOCK_TEXT)
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "Gemfile.lock").write_text(_BUNDLER_LOCK_TEXT)
    (tmp_path / "web" / "gems.locked").write_text(_BUNDLER_LOCK_TEXT)
    clear_manifest_cache()

    pins, manifests_by_pin, _info = collect_pins(tmp_path)

    assert pins == [
        ("nokogiri", "1.15.4", "RubyGems"),
        ("racc", "1.7.1", "RubyGems"),
        ("rack", "3.0.0", "RubyGems"),
    ]
    assert manifests_by_pin[("rack", "3.0.0", "RubyGems")] == ["api", "web"]


def test_parse_composer_pins_reads_packages_array(tmp_path):
    from aletheore.vulnerabilities import _parse_composer_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "composer.lock").write_text(
        json.dumps(
            {
                "packages": [
                    {"name": "laravel/framework", "version": "v11.30.0"},
                    {"name": "symfony/console", "version": "v7.1.6"},
                ]
            }
        )
    )

    pins = _parse_composer_pins(repo)

    assert ("laravel/framework", "11.30.0", "Packagist") in pins
    assert ("symfony/console", "7.1.6", "Packagist") in pins


def test_parse_composer_pins_empty_when_no_composer_lock(tmp_path):
    from aletheore.vulnerabilities import _parse_composer_pins

    repo = tmp_path / "repo"
    repo.mkdir()

    assert _parse_composer_pins(repo) == []


def test_parse_nuget_pins_reads_resolved_versions(tmp_path):
    from aletheore.vulnerabilities import _parse_nuget_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "packages.lock.json").write_text(
        json.dumps(
            {
                "version": 1,
                "dependencies": {
                    "net8.0": {
                        "Newtonsoft.Json": {"type": "Direct", "resolved": "13.0.3"},
                        "Serilog": {"type": "Direct", "resolved": "4.0.1"},
                    }
                },
            }
        )
    )

    pins = _parse_nuget_pins(repo)

    assert ("Newtonsoft.Json", "13.0.3", "NuGet") in pins
    assert ("Serilog", "4.0.1", "NuGet") in pins


def test_parse_packages_config_reads_exact_nuget_versions_and_ignores_incomplete_entries(tmp_path):
    from aletheore.vulnerabilities import _parse_nuget_pins

    (tmp_path / "packages.config").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<packages xmlns="urn:nuget:packages">\n'
        '  <package id="Newtonsoft.Json" version="13.0.3" targetFramework="net472" />\n'
        '  <package id="Serilog" version="4.0.1" />\n'
        '  <package id="No.Version" targetFramework="net472" />\n'
        '  <package version="1.2.3" />\n'
        '  <package id="serilog" version="4.0.1" />\n'
        '  <metadata><package id="Nested.Decoy" version="9.9.9" /></metadata>\n'
        '</packages>\n',
        encoding="utf-8",
    )

    assert _parse_nuget_pins(tmp_path) == [
        ("Newtonsoft.Json", "13.0.3", "NuGet"),
        ("Serilog", "4.0.1", "NuGet"),
    ]


def test_packages_config_is_discovered_for_nested_sca_collection(tmp_path):
    from aletheore.vulnerabilities import collect_pins

    project = tmp_path / "legacy-app"
    project.mkdir()
    (project / "packages.config").write_text(
        '<packages><package id="Example.Package" version="1.2.3" /></packages>',
        encoding="utf-8",
    )

    pins, owners, info = collect_pins(tmp_path)

    pin = ("Example.Package", "1.2.3", "NuGet")
    assert pins == [pin]
    assert owners[pin] == ["legacy-app"]
    assert "legacy-app" in info["manifest_dirs"]


def test_packages_config_and_packages_lock_are_both_retained(tmp_path):
    from aletheore.vulnerabilities import _parse_nuget_pins

    (tmp_path / "packages.lock.json").write_text(
        json.dumps({"dependencies": {"net8.0": {
            "Modern.Package": {"type": "Direct", "resolved": "2.0.0"},
        }}}),
        encoding="utf-8",
    )
    (tmp_path / "packages.config").write_text(
        '<packages><package id="modern.package" version="2.0.0" />'
        '<package id="Legacy.Package" version="1.0.0" /></packages>',
        encoding="utf-8",
    )

    assert _parse_nuget_pins(tmp_path) == [
        ("Modern.Package", "2.0.0", "NuGet"),
        ("Legacy.Package", "1.0.0", "NuGet"),
    ]


def test_packages_config_limit_is_visible_as_partial_advisory_coverage(tmp_path, monkeypatch):
    from aletheore.vulnerabilities import collect_pins

    (tmp_path / "packages.config").write_text(
        '<packages><package id="First.Package" version="1.0.0" />'
        '<package id="Second.Package" version="2.0.0" /></packages>',
        encoding="utf-8",
    )
    monkeypatch.setattr("aletheore.vulnerabilities._MAX_LOCKFILE_PACKAGES", 1)

    pins, _owners, info = collect_pins(tmp_path)

    assert pins == [("First.Package", "1.0.0", "NuGet")]
    assert info["dependency_tree_truncation_reasons"] == [
        ".: packages.config package count limit exceeded",
    ]


def test_parse_paket_lock_reads_resolved_nuget_packages_across_groups(tmp_path):
    from aletheore.vulnerabilities import _parse_paket_lock_pins

    (tmp_path / "paket.lock").write_text(
        "NUGET\n"
        "  remote: https://api.nuget.org/v3/index.json\n"
        "    Newtonsoft.Json (13.0.3)\n"
        "      System.Runtime (>= 4.3.0)\n"
        "    Serilog (4.0.1)\n"
        "GROUP Test\n"
        "NUGET\n"
        "  remote: https://api.nuget.org/v3/index.json\n"
        "    Serilog (4.0.1)\n"
        "    Test.Package (2.1.0-beta.1)\n"
        "GITHUB\n"
        "  remote: fsprojects/example\n"
        "    Source.Package (abcdef1234567890)\n",
        encoding="utf-8",
    )

    assert _parse_paket_lock_pins(tmp_path) == [
        ("Newtonsoft.Json", "13.0.3", "NuGet"),
        ("Serilog", "4.0.1", "NuGet"),
        ("Test.Package", "2.1.0-beta.1", "NuGet"),
    ]


def test_paket_lock_is_discovered_by_repository_advisory_collection(tmp_path):
    from aletheore.vulnerabilities import collect_pins

    (tmp_path / "paket.lock").write_text(
        "NUGET\n  remote: https://api.nuget.org/v3/index.json\n"
        "    Example.Package (1.2.3)\n",
        encoding="utf-8",
    )
    pins, owners, info = collect_pins(tmp_path)

    assert pins == [("Example.Package", "1.2.3", "NuGet")]
    assert owners[pins[0]] == ["."]
    assert info["manifest_dirs"] == ["."]


def test_paket_lock_package_limit_is_visible_as_partial_advisory_coverage(tmp_path, monkeypatch):
    from aletheore.vulnerabilities import collect_pins

    (tmp_path / "paket.lock").write_text(
        "NUGET\n  remote: https://api.nuget.org/v3/index.json\n"
        "    First.Package (1.0.0)\n"
        "    Second.Package (2.0.0)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("aletheore.vulnerabilities._MAX_LOCKFILE_PACKAGES", 1)

    pins, _owners, info = collect_pins(tmp_path)

    assert pins == [("First.Package", "1.0.0", "NuGet")]
    assert info["dependency_tree_truncation_reasons"] == [
        ".: paket.lock package count limit exceeded",
    ]


def test_parse_nuget_pins_empty_when_no_lock_file(tmp_path):
    from aletheore.vulnerabilities import _parse_nuget_pins

    repo = tmp_path / "repo"
    repo.mkdir()

    assert _parse_nuget_pins(repo) == []


def test_parse_pip_pins_reads_pep621_pyproject_dependencies(tmp_path):
    from aletheore.vulnerabilities import _parse_pip_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        "[project]\n"
        "dependencies = [\n"
        '  "asgiref>=3.12.1",\n'
        '  "sqlparse==0.5.0",\n'
        "  \"tzdata; sys_platform == 'win32'\",\n"
        "]\n"
    )

    pins = _parse_pip_pins(repo)

    assert ("asgiref", "3.12.1", "PyPI") in pins
    assert ("sqlparse", "0.5.0", "PyPI") in pins
    # An unpinned, marker-qualified dependency is kept like any other
    # unpinned dependency (queried by name only, see _query_batch) rather
    # than dropped - this test used to assert the opposite, predating #230's
    # explicit "keep unpinned declarations too" fix and left un-reconciled
    # with it. Dropping it would make this exact conditional-platform
    # dependency shape invisible to CVE scanning, license checking, and
    # unused-dependency detection alike.
    assert ("tzdata", "*", "PyPI") in pins


def test_parse_pip_pins_reads_pep621_optional_dependencies(tmp_path):
    # Real gap found via audit: [project.optional-dependencies] (PEP 621
    # extras, e.g. a "test"/"dev" group) is a real, direct, first-party
    # declared dependency set - not a transitive one - yet was never read
    # at all. This function's own two real callers are CVE scanning and
    # license checking: a genuinely vulnerable pinned package declared
    # only under a dev/test extras group was invisible to CVE scanning
    # entirely, regardless of how out of date or risky it actually was.
    from aletheore.vulnerabilities import _parse_pip_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        "[project]\n"
        'dependencies = ["requests>=2.0"]\n\n'
        "[project.optional-dependencies]\n"
        'test = ["pytest==6.0.0"]\n'
        'dev = ["black==20.8b0"]\n'
    )

    pins = _parse_pip_pins(repo)

    assert ("requests", "2.0", "PyPI") in pins
    assert ("pytest", "6.0.0", "PyPI") in pins
    assert ("black", "20.8b0", "PyPI") in pins


def test_parse_pip_pins_reads_pep735_dependency_groups(tmp_path):
    from aletheore.vulnerabilities import _parse_pip_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        "[dependency-groups]\n"
        'lint = ["ruff"]\n'
        'dev = ["pytest==7.0.0", {include-group = "lint"}]\n'
        'broken = "black==20.8b0"\n'
    )

    # ruff appears once: the include-group table is skipped because the lint
    # group is read on its own. The group that is not a list is skipped too.
    assert _parse_pip_pins(repo) == [("ruff", "*", "PyPI"), ("pytest", "7.0.0", "PyPI")]


def test_parse_pip_pins_skips_dependency_groups_when_not_a_table(tmp_path):
    from aletheore.vulnerabilities import _parse_pip_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        'dependency-groups = ["pytest==7.0.0"]\n\n[project]\ndependencies = ["requests==2.32.3"]\n'
    )

    assert _parse_pip_pins(repo) == [("requests", "2.32.3", "PyPI")]


def test_parse_pip_pins_reads_legacy_uv_dev_dependencies(tmp_path):
    from aletheore.vulnerabilities import _parse_pip_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text('[tool.uv]\ndev-dependencies = ["pytest==7.0.0", "ruff"]\n')

    assert _parse_pip_pins(repo) == [("pytest", "7.0.0", "PyPI"), ("ruff", "*", "PyPI")]


def test_parse_pip_pins_reads_poetry_dependency_groups_and_legacy_dev_dependencies(tmp_path):
    # Same gap, Poetry's own two forms of the same thing: [tool.poetry.
    # group.<name>.dependencies] (1.2+) and [tool.poetry.dev-dependencies]
    # (the older, pre-1.2 shape) - both real, direct dependency
    # declarations, neither read at all before this fix.
    from aletheore.vulnerabilities import _parse_pip_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        "[tool.poetry.dependencies]\n"
        'python = "^3.12"\n'
        'django = "^5.1.0"\n\n'
        "[tool.poetry.group.dev.dependencies]\n"
        'pytest = "6.0.0"\n\n'
        "[tool.poetry.dev-dependencies]\n"
        'black = "20.8b0"\n'
    )

    pins = _parse_pip_pins(repo)

    assert ("django", "5.1.0", "PyPI") in pins
    assert ("pytest", "6.0.0", "PyPI") in pins
    assert ("black", "20.8b0", "PyPI") in pins
    assert not any(pin[0] == "python" for pin in pins)


def test_parse_pip_pins_keeps_compound_compatible_and_unpinned_pep508_dependencies(tmp_path):
    from aletheore.vulnerabilities import _parse_pip_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        "[project]\n"
        "dependencies = [\n"
        '  "tree-sitter>=0.24.0,<0.25.0",\n'
        '  "openai~=1.0.0",\n'
        '  "rich",\n'
        "]\n"
    )

    pins = _parse_pip_pins(repo)

    assert ("tree-sitter", "0.24.0", "PyPI") in pins
    assert ("openai", "1.0.0", "PyPI") in pins
    assert ("rich", "*", "PyPI") in pins


def test_parse_pip_pins_keeps_unpinned_and_non_exact_requirements_txt_dependencies(tmp_path):
    # Regression: the requirements.txt branch used a separate, hand-rolled
    # parser that required a literal "==" to even consider a line at all -
    # silently dropping a bare "requests" AND a non-exact specifier like
    # "requests>=2.0", not just the marker-qualified-unpinned shape #335
    # fixed for pyproject.toml's PEP 508 parser. Confirmed as a real, silent
    # false negative: a completely normal requirements.txt line was
    # invisible to both CVE scanning and license checking (this function's
    # only two callers). Now reuses _parse_pep508_dependency directly,
    # rather than a second, independently drifting implementation of the
    # same grammar - pip option lines (-e, -r, --index-url) are explicitly
    # skipped rather than relying on the name regex to reject them, since
    # "-" is itself a valid name character (needed for "typing-extensions"),
    # so a leading "-e"/"-r" would otherwise still match as a bogus package.
    from aletheore.vulnerabilities import _parse_pip_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text(
        "fastapi==0.100.0\n"
        "requests>=2.0\n"
        "rich\n"
        "# a full-line comment\n"
        "typing_extensions; python_version < \"3.10\"\n"
        "-e git+https://example.com/foo.git\n"
        "-r other-requirements.txt\n"
        "--index-url https://pypi.example.com\n"
    )

    pins = _parse_pip_pins(repo)

    assert ("fastapi", "0.100.0", "PyPI") in pins
    assert ("requests", "2.0", "PyPI") in pins
    assert ("rich", "*", "PyPI") in pins
    assert ("typing-extensions", "*", "PyPI") in pins
    assert not any(name.startswith("-") for name, _, _ in pins)


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "utf-32"])
def test_parse_pip_pins_reads_bom_encoded_requirements(tmp_path, encoding):
    from aletheore.vulnerabilities import _parse_pip_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    text = "fastapi==0.100.0\r\nrequests>=2.0\r\n"
    if encoding in {"utf-16-le", "utf-16-be"}:
        text = "\ufeff" + text
    (repo / "requirements.txt").write_bytes(text.encode(encoding))

    pins = _parse_pip_pins(repo)

    assert ("fastapi", "0.100.0", "PyPI") in pins
    assert ("requests", "2.0", "PyPI") in pins


def test_parse_pep508_dependency_keeps_unpinned_marker_qualified_dependency():
    # Regression: an unpinned dependency that also carries an environment
    # marker (e.g. `typing_extensions; python_version < "3.10"` - an
    # idiomatic and common PEP 508 shape) used to be silently dropped
    # entirely, directly contradicting this function's own comment that
    # unpinned declarations are kept rather than treated as absent. This
    # made any marker-qualified unpinned dependency invisible to CVE
    # scanning, license checking, and unused-dependency detection.
    from aletheore.vulnerabilities import _parse_pep508_dependency

    assert _parse_pep508_dependency("typing_extensions") == ("typing-extensions", "*", "PyPI")
    assert _parse_pep508_dependency(
        'typing_extensions; python_version < "3.10"'
    ) == ("typing-extensions", "*", "PyPI")
    assert _parse_pep508_dependency(
        'requests>=2.0; python_version < "3.10"'
    ) == ("requests", "2.0", "PyPI")


def test_parse_pep508_dependency_ignores_the_version_in_an_inline_comment():
    # The version used to be looked for in the whole line, comment included, so
    # a note about a version the project does not use became its pin and the
    # vulnerability and license checks looked that version up.
    from aletheore.vulnerabilities import _parse_pep508_dependency

    assert _parse_pep508_dependency("requests  # was ==2.0.0") == ("requests", "*", "PyPI")
    assert _parse_pep508_dependency("requests<3  # fixed in >=2.31.0") == ("requests", "*", "PyPI")
    assert _parse_pep508_dependency("django==4.2.1  # ok") == ("django", "4.2.1", "PyPI")
    # A ";" in the comment does not cut the declaration short, and a marker
    # before the comment still does.
    assert _parse_pep508_dependency("django==4.2.1  # pinned; see #123") == ("django", "4.2.1", "PyPI")
    assert _parse_pep508_dependency(
        'requests>=2.0; python_version < "3.10"  # old runners'
    ) == ("requests", "2.0", "PyPI")
    # A comment needs whitespace before its "#": the fragment of a direct URL
    # is part of the URL, and such a line is still not a package declaration.
    assert _parse_pep508_dependency("https://example.com/pkg.whl#sha256=abc") is None


def test_parse_pip_pins_reads_poetry_dependencies(tmp_path):
    from aletheore.vulnerabilities import _parse_pip_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        "[tool.poetry.dependencies]\n"
        'python = "^3.12"\n'
        'django = "^5.1.0"\n'
        'requests = { version = ">=2.32.0", optional = true }\n'
    )

    pins = _parse_pip_pins(repo)

    assert ("django", "5.1.0", "PyPI") in pins
    assert ("requests", "2.32.0", "PyPI") in pins
    assert not any(pin[0] == "python" for pin in pins)


@pytest.mark.parametrize(
    ("filename", "contents"),
    [
        ("uv.lock", 'version = 1\n\n[[package]]\nname = "direct-pkg"\nversion = "1.0"\n\n[[package]]\nname = "transitive-pkg"\nversion = "2.0"\n'),
        ("poetry.lock", '[[package]]\nname = "direct-pkg"\nversion = "1.0"\n\n[[package]]\nname = "transitive-pkg"\nversion = "2.0"\n'),
        ("pdm.lock", '[[package]]\nname = "direct-pkg"\nversion = "1.0"\n\n[[package]]\nname = "transitive-pkg"\nversion = "2.0"\n'),
        ("requirements.lock", "direct-pkg==1.0\ntransitive-pkg==2.0\n"),
        ("Pipfile.lock", '{"default":{"direct-pkg":{"version":"==1.0"}},"develop":{"transitive-pkg":{"version":"==2.0"}}}'),
    ],
)
def test_parse_python_pins_prefers_lock_and_includes_transitives(tmp_path, filename, contents):
    from aletheore.vulnerabilities import _parse_python_pins

    (tmp_path / "requirements.txt").write_text("direct-pkg>=0.1\n")
    (tmp_path / filename).write_text(contents)

    pins = _parse_python_pins(tmp_path)

    assert ("direct-pkg", "1.0", "PyPI") in pins
    assert ("transitive-pkg", "2.0", "PyPI") in pins
    assert not any(name == "direct-pkg" and version == "0.1" for name, version, _ecosystem in pins)


def test_parse_pip_pins_is_additive_for_requirements_and_pyproject(tmp_path):
    from aletheore.vulnerabilities import _parse_pip_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("fastapi==0.100.0\n")
    (repo / "pyproject.toml").write_text('[project]\ndependencies = ["asgiref>=3.12.1"]\n')

    pins = _parse_pip_pins(repo)

    assert ("fastapi", "0.100.0", "PyPI") in pins
    assert ("asgiref", "3.12.1", "PyPI") in pins


def test_parse_python_pins_prefers_poetry_lock_over_pyproject(tmp_path):
    from aletheore.vulnerabilities import _parse_python_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text('[tool.poetry.dependencies]\npython = "^3.12"\nrequests = "^2.0"\n')
    (repo / "poetry.lock").write_text(
        "[[package]]\n"
        'name = "requests"\n'
        'version = "2.32.3"\n'
        "\n"
        "[[package]]\n"
        'name = "Charset_Normalizer"\n'
        'version = "3.4.0"\n'
        "\n"
        "[metadata]\n"
        'lock-version = "2.0"\n'
    )

    assert _parse_python_pins(repo) == [
        ("requests", "2.32.3", "PyPI"),
        ("charset-normalizer", "3.4.0", "PyPI"),
    ]


def test_parse_python_pins_reads_uv_lock_and_skips_the_project_itself(tmp_path):
    from aletheore.vulnerabilities import _parse_python_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text('[project]\nname = "myapp"\ndependencies = ["requests>=2.0"]\n')
    (repo / "uv.lock").write_text(
        "version = 1\n"
        "\n"
        "[[package]]\n"
        'name = "myapp"\n'
        'version = "0.1.0"\n'
        'source = { virtual = "." }\n'
        "\n"
        "[[package]]\n"
        'name = "mylib"\n'
        'version = "0.2.0"\n'
        'source = { editable = "." }\n'
        "\n"
        "[[package]]\n"
        'name = "requests"\n'
        'version = "2.32.3"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        "\n"
        "[[package]]\n"
        'name = "urllib3"\n'
        'version = "2.2.3"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
    )

    assert _parse_python_pins(repo) == [
        ("requests", "2.32.3", "PyPI"),
        ("urllib3", "2.2.3", "PyPI"),
    ]


def test_parse_python_lock_pins_skips_git_and_private_registry_entries(tmp_path):
    from aletheore.vulnerabilities import _parse_python_lock_pins

    poetry_lock = tmp_path / "poetry.lock"
    poetry_lock.write_text(
        "[[package]]\n"
        'name = "requests"\n'
        'version = "2.32.3"\n'
        "\n"
        "[[package]]\n"
        'name = "forked-lib"\n'
        'version = "1.0.0"\n'
        "\n"
        "[package.source]\n"
        'type = "git"\n'
        'url = "https://github.com/example/forked-lib.git"\n'
        'reference = "main"\n'
        'resolved_reference = "abc123"\n'
        "\n"
        "[[package]]\n"
        'name = "internal-lib"\n'
        'version = "2.0.0"\n'
        "\n"
        "[package.source]\n"
        'type = "legacy"\n'
        'url = "https://pypi.example.com/simple"\n'
        'reference = "private"\n'
        "\n"
        "[[package]]\n"
        'name = "idna"\n'
        'version = "3.10"\n'
        "\n"
        "[package.source]\n"
        'type = "legacy"\n'
        'url = "https://pypi.org/simple"\n'
        'reference = "pypi-named"\n'
    )
    uv_lock = tmp_path / "uv.lock"
    uv_lock.write_text(
        "version = 1\n"
        "\n"
        "[[package]]\n"
        'name = "urllib3"\n'
        'version = "2.2.3"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        "\n"
        "[[package]]\n"
        'name = "forked-lib"\n'
        'version = "1.0.0"\n'
        'source = { git = "https://github.com/example/forked-lib.git?rev=main#abc123" }\n'
        "\n"
        "[[package]]\n"
        'name = "internal-lib"\n'
        'version = "2.0.0"\n'
        'source = { registry = "https://pypi.example.com/simple" }\n'
    )

    assert _parse_python_lock_pins(poetry_lock) == [
        ("requests", "2.32.3", "PyPI"),
        ("idna", "3.10", "PyPI"),
    ]
    assert _parse_python_lock_pins(uv_lock) == [("urllib3", "2.2.3", "PyPI")]


def test_parse_python_pins_invalid_lockfile_returns_nothing_from_it(tmp_path):
    from aletheore.vulnerabilities import _parse_python_lock_pins, _parse_python_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "poetry.lock").write_text("[[package]\nname = \n")
    (repo / "uv.lock").write_text("not = [valid toml\n")

    assert _parse_python_lock_pins(repo / "poetry.lock") == []
    assert _parse_python_lock_pins(repo / "uv.lock") == []
    assert _parse_python_pins(repo) == []


def test_parse_pip_pins_ignores_lockfiles(tmp_path):
    # dead-code's unused-dependency check reads _parse_pip_pins; transitive
    # lockfile entries must not show up there.
    from aletheore.vulnerabilities import _parse_pip_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("requests==2.32.3\n")
    (repo / "poetry.lock").write_text('[[package]]\nname = "urllib3"\nversion = "2.2.3"\n')

    assert _parse_pip_pins(repo) == [("requests", "2.32.3", "PyPI")]


def test_parse_pipfile_lock_pins_reads_default_and_develop(tmp_path):
    from aletheore.vulnerabilities import _parse_pipfile_lock_pins, _parse_python_pins, collect_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Pipfile.lock").write_text(
        json.dumps(
            {
                "_meta": {"hash": {"sha256": "abc"}},
                "default": {
                    "requests": {"version": "==2.32.3", "hashes": []},
                    "my_git_pkg": {"git": "https://github.com/org/repo.git", "ref": "main"},
                },
                "develop": {
                    "pytest": {"version": "==8.3.4"},
                    "local_pkg": {"path": ".", "editable": True},
                },
            }
        )
    )

    expected = [
        ("requests", "2.32.3", "PyPI"),
        ("pytest", "8.3.4", "PyPI"),
    ]
    assert _parse_pipfile_lock_pins(repo / "Pipfile.lock") == expected
    assert _parse_python_pins(repo) == expected
    pins, _, _ = collect_pins(repo)
    assert pins == expected


def test_parse_pipfile_lock_invalid_json_returns_empty(tmp_path):
    from aletheore.vulnerabilities import _parse_pipfile_lock_pins, _parse_python_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Pipfile.lock").write_text("{not valid json")

    assert _parse_pipfile_lock_pins(repo / "Pipfile.lock") == []
    assert _parse_python_pins(repo) == []


def test_parse_pipfile_lock_pins_skips_non_pypi_entries(tmp_path):
    from aletheore.vulnerabilities import _parse_pipfile_lock_pins, _parse_python_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Pipfile.lock").write_text(
        json.dumps(
            {
                "_meta": {
                    "sources": [
                        {"name": "pypi", "url": "https://pypi.org/simple", "verify_ssl": True},
                        {"name": "private", "url": "https://pypi.example.com/simple", "verify_ssl": True},
                    ]
                },
                "default": {
                    "requests": {"index": "pypi", "version": "==2.32.3"},
                    "internal-lib": {"index": "private", "version": "==1.0.0"},
                    "unknown-index": {"index": "missing", "version": "==9.9.9"},
                    "versioned-git": {
                        "git": "https://github.com/example/versioned-git.git",
                        "ref": "abc",
                        "version": "==1.2.3",
                    },
                    "local-lib": {"path": ".", "editable": True, "version": "==0.0.1"},
                    "vendored": {"file": "https://example.com/vendored.tar.gz", "version": "==1.2.3"},
                    "mercurial-lib": {"hg": "https://example.com/hg", "version": "==0.1.0"},
                },
                "develop": {
                    "pytest": {"version": "==8.3.4"},
                    "svn-lib": {"svn": "svn://example.com/svn", "version": "==1.0.0"},
                    "bzr-lib": {"bzr": "bzr+https://example.com/bzr", "version": "==1.0.0"},
                },
            }
        )
    )

    expected = [
        ("requests", "2.32.3", "PyPI"),
        ("pytest", "8.3.4", "PyPI"),
    ]
    assert _parse_pipfile_lock_pins(repo / "Pipfile.lock") == expected
    assert _parse_python_pins(repo) == expected


def test_parse_pipfile_lock_with_no_pypi_pins_falls_back_to_requirements(tmp_path):
    from aletheore.vulnerabilities import _parse_pipfile_lock_pins, _parse_python_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("requests==2.32.3\n")
    (repo / "Pipfile.lock").write_text(
        json.dumps(
            {
                "_meta": {
                    "sources": [{"name": "private", "url": "https://pypi.example.com/simple"}],
                },
                "default": {"internal-lib": {"version": "==1.0.0"}},
                "develop": {},
            }
        )
    )

    assert _parse_pipfile_lock_pins(repo / "Pipfile.lock") == []
    assert _parse_python_pins(repo) == [("requests", "2.32.3", "PyPI")]


def test_parse_npm_pins_reads_packages_installed_inside_a_workspace(tmp_path):
    # npm keys a dependency it cannot hoist by the workspace that holds it. The workspace's own entry and the
    # link to it are the repository's own code, not packages from the registry.
    from aletheore.vulnerabilities import _parse_npm_pins

    (tmp_path / "package-lock.json").write_text(
        json.dumps(
            {
                "lockfileVersion": 3,
                "packages": {
                    "": {"name": "root", "version": "1.0.0", "workspaces": ["packages/*"]},
                    "node_modules/lodash": {"version": "4.17.21"},
                    "node_modules/web": {"resolved": "packages/web", "link": True},
                    "packages/web": {"name": "web", "version": "1.0.0"},
                    "packages/web/node_modules/lodash": {"version": "4.17.4"},
                    "packages/web/node_modules/a/node_modules/@scope/b": {"version": "2.0.0"},
                },
            }
        )
    )

    assert _parse_npm_pins(tmp_path) == [
        ("lodash", "4.17.21", "npm"),
        ("lodash", "4.17.4", "npm"),
        ("@scope/b", "2.0.0", "npm"),
    ]


def test_parse_npm_pins_prefers_package_lock_resolved_versions(tmp_path):
    from aletheore.vulnerabilities import _parse_npm_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text(json.dumps({"dependencies": {"left-pad": "^1.0.0"}}))
    (repo / "package-lock.json").write_text(
        json.dumps(
            {
                "packages": {
                    "": {"dependencies": {"left-pad": "^1.0.0"}},
                    "node_modules/left-pad": {"version": "1.3.0"},
                }
            }
        )
    )

    assert _parse_npm_pins(repo) == [("left-pad", "1.3.0", "npm")]


def test_parse_npm_pins_reads_npm_shrinkwrap_resolved_tree(tmp_path):
    from aletheore.vulnerabilities import _parse_npm_pins

    (tmp_path / "npm-shrinkwrap.json").write_text(
        json.dumps({
            "lockfileVersion": 3,
            "packages": {
                "node_modules/left-pad": {"version": "1.3.0"},
                "node_modules/plugin/node_modules/lodash": {"version": "4.17.21"},
            },
        }),
        encoding="utf-8",
    )

    assert _parse_npm_pins(tmp_path) == [
        ("left-pad", "1.3.0", "npm"),
        ("lodash", "4.17.21", "npm"),
    ]


def test_npm_shrinkwrap_is_discovered_for_nested_sca_collection(tmp_path):
    from aletheore.vulnerabilities import collect_pins

    project = tmp_path / "cli-app"
    project.mkdir()
    (project / "npm-shrinkwrap.json").write_text(
        json.dumps({"packages": {"node_modules/example": {"version": "2.4.0"}}}),
        encoding="utf-8",
    )

    pins, owners, info = collect_pins(tmp_path)

    pin = ("example", "2.4.0", "npm")
    assert pins == [pin]
    assert owners[pin] == ["cli-app"]
    assert "cli-app" in info["manifest_dirs"]


def test_npm_shrinkwrap_takes_precedence_over_package_lock(tmp_path):
    from aletheore.vulnerabilities import _parse_npm_pins

    (tmp_path / "npm-shrinkwrap.json").write_text(
        json.dumps({"packages": {"node_modules/example": {"version": "1.2.0"}}}),
        encoding="utf-8",
    )
    (tmp_path / "package-lock.json").write_text(
        json.dumps({"packages": {"node_modules/example": {"version": "9.8.0"}}}),
        encoding="utf-8",
    )

    assert _parse_npm_pins(tmp_path) == [("example", "1.2.0", "npm")]


def test_declared_npm_12_uses_package_lock_and_ignores_shrinkwrap(tmp_path):
    from aletheore.vulnerabilities import _parse_npm_pins

    (tmp_path / "package.json").write_text(
        json.dumps({"packageManager": "npm@12.0.1", "dependencies": {"example": "^3.0.0"}}),
        encoding="utf-8",
    )
    (tmp_path / "npm-shrinkwrap.json").write_text(
        json.dumps({"packages": {"node_modules/example": {"version": "1.2.0"}}}),
        encoding="utf-8",
    )
    (tmp_path / "package-lock.json").write_text(
        json.dumps({"packages": {"node_modules/example": {"version": "3.4.0"}}}),
        encoding="utf-8",
    )

    assert _parse_npm_pins(tmp_path) == [("example", "3.4.0", "npm")]


def test_npm_package_manager_read_error_falls_back_to_legacy_lock_precedence(tmp_path, monkeypatch):
    import aletheore.vulnerabilities as vulnerabilities

    package_json = tmp_path / "package.json"
    package_json.write_text('{"packageManager":"npm@12.0.1"}', encoding="utf-8")
    (tmp_path / "npm-shrinkwrap.json").write_text(
        json.dumps({"packages": {"node_modules/example": {"version": "1.2.0"}}}),
        encoding="utf-8",
    )
    (tmp_path / "package-lock.json").write_text(
        json.dumps({"packages": {"node_modules/example": {"version": "9.8.0"}}}),
        encoding="utf-8",
    )

    read_package_json = vulnerabilities._read_package_json

    def unreadable_package_manager(path):
        if path.name == "package.json":
            raise PermissionError("manifest changed during scan")
        return read_package_json(path)

    monkeypatch.setattr(vulnerabilities, "_read_package_json", unreadable_package_manager)
    assert vulnerabilities._parse_npm_pins(tmp_path) == [("example", "1.2.0", "npm")]


def test_declared_npm_12_does_not_treat_shrinkwrap_as_active_lock(tmp_path):
    from aletheore.vulnerabilities import _parse_npm_pins

    (tmp_path / "package.json").write_text(
        json.dumps({"packageManager": "npm@12.0.1", "dependencies": {"example": "^3.0.0"}}),
        encoding="utf-8",
    )
    (tmp_path / "npm-shrinkwrap.json").write_text(
        json.dumps({"packages": {"node_modules/example": {"version": "1.2.0"}}}),
        encoding="utf-8",
    )

    assert _parse_npm_pins(tmp_path) == [("example", "3.0.0", "npm")]


def test_deno_lock_npm_packages_are_checked_and_jsr_gap_is_reported(tmp_path, monkeypatch):
    import aletheore.vulnerabilities as vulnerabilities

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "deno.jsonc").write_text(
        '{\n  // JSR is explicitly visible as partial coverage\n'
        '  "imports": {"npm-lib": "npm:left-pad@^1", "scoped": "npm:@scope/pkg@^2", '
        '"remote": "https://example.test/mod.ts", "assert": "jsr:@std/assert@^1"},\n}\n'
    )
    (repo / "deno.lock").write_text(json.dumps({
        "version": "5",
        "specifiers": {
            "npm:left-pad@^1": "npm:left-pad@1.3.0",
            "npm:@scope/pkg@^2": "npm:@scope/pkg@2.0.1",
        },
        "npm": {
            "left-pad@1.3.0": {"integrity": "sha512-test"},
            "@scope/pkg@2.0.1": {"integrity": "sha512-test"},
        },
        "jsr": {"@std/assert@1.0.0": {"integrity": "sha512-test"}},
    }))
    captured = {}

    def fake_query_batch(pins, timeout):
        captured["pins"] = pins
        return [{"vulns": []} for _ in pins]

    monkeypatch.setattr(vulnerabilities, "_query_batch", fake_query_batch)
    result = vulnerabilities.check_vulnerabilities(repo, cache_path=tmp_path / "cache.json")

    assert captured["pins"] == [("left-pad", "1.3.0", "npm"), ("@scope/pkg", "2.0.1", "npm")]
    assert result["checked"] is True
    assert result["partial_advisory_coverage"] is True
    assert "JSR and direct HTTP(S) imports" in result["note"]


def test_deno_lock_transitive_jsr_and_remote_entries_mark_advisory_coverage_partial(tmp_path):
    from aletheore.vulnerabilities import collect_pins

    (tmp_path / "deno.json").write_text('{"imports":{"npm-lib":"npm:left-pad@^1"}}')
    (tmp_path / "deno.lock").write_text(json.dumps({
        "version": "5",
        "npm": {"left-pad@1.3.0": {"integrity": "sha512-test"}},
        "jsr": {"@scope/transitive@1.0.0": {"integrity": "sha512-test"}},
        "remote": {"https://example.test/transitive.ts": {"integrity": "sha256-test"}},
    }))

    pins, _, info = collect_pins(tmp_path)

    assert pins == [("left-pad", "1.3.0", "npm")]
    assert info["partial_advisory_coverage"] is True
    assert "JSR and direct HTTP(S) imports" in info["partial_advisory_reasons"][0]


def test_parse_cargo_pins_falls_back_to_cargo_toml_when_no_lockfile(tmp_path):
    from aletheore.vulnerabilities import _parse_cargo_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Cargo.toml").write_text(
        "[dependencies]\n"
        'serde = "1.0.219"\n'
        'local-crate = { path = "../local" }\n'
        "[dev-dependencies]\n"
        'tokio = { version = "^1.43.0", features = ["rt"] }\n'
    )

    pins = _parse_cargo_pins(repo)

    assert ("serde", "1.0.219", "crates.io") in pins
    assert ("tokio", "1.43.0", "crates.io") in pins
    assert not any(pin[0] == "local-crate" for pin in pins)


def test_parse_cargo_pins_prefers_lockfile_over_cargo_toml(tmp_path):
    from aletheore.vulnerabilities import _parse_cargo_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Cargo.toml").write_text('[dependencies]\nserde = "1.0.0"\n')
    (repo / "Cargo.lock").write_text(
        '[[package]]\nname = "serde"\nversion = "1.0.219"\n'
        'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
    )

    assert _parse_cargo_pins(repo) == [("serde", "1.0.219", "crates.io")]


def test_parse_maven_pins_resolves_properties_and_dependency_management(tmp_path):
    from aletheore.vulnerabilities import _parse_maven_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pom.xml").write_text(
        '<project xmlns="http://maven.apache.org/POM/4.0.0">'
        "<properties><junit.version>5.10.2</junit.version></properties>"
        "<dependencyManagement><dependencies><dependency>"
        "<groupId>com.example</groupId><artifactId>managed</artifactId><version>1.2.3</version>"
        "</dependency></dependencies></dependencyManagement>"
        "<dependencies>"
        "<dependency><groupId>org.junit.jupiter</groupId><artifactId>junit-jupiter</artifactId>"
        "<version>${junit.version}</version></dependency>"
        "<dependency><groupId>com.example</groupId><artifactId>managed</artifactId></dependency>"
        "</dependencies>"
        "</project>"
    )

    pins = _parse_maven_pins(repo)

    assert ("org.junit.jupiter:junit-jupiter", "5.10.2", "Maven") in pins
    assert ("com.example:managed", "1.2.3", "Maven") in pins


def test_parse_maven_pins_reads_child_modules_and_skips_profile_dependencies(tmp_path):
    from aletheore.vulnerabilities import _parse_maven_pins

    repo = tmp_path / "repo"
    child = repo / "child"
    child.mkdir(parents=True)
    (repo / "pom.xml").write_text(
        '<project xmlns="http://maven.apache.org/POM/4.0.0">'
        "<modules><module>child</module></modules>"
        "<profiles><profile><dependencies><dependency>"
        "<groupId>com.example</groupId><artifactId>profile-only</artifactId><version>9.9.9</version>"
        "</dependency></dependencies></profile></profiles>"
        "</project>"
    )
    (child / "pom.xml").write_text(
        '<project xmlns="http://maven.apache.org/POM/4.0.0">'
        "<dependencies><dependency>"
        "<groupId>com.example</groupId><artifactId>child-lib</artifactId><version>1.0.0</version>"
        "</dependency></dependencies>"
        "</project>"
    )

    pins = _parse_maven_pins(repo)

    assert ("com.example:child-lib", "1.0.0", "Maven") in pins
    assert not any(pin[0] == "com.example:profile-only" for pin in pins)


def test_parse_gemfile_lock_pins_falls_back_to_gemspec_when_no_lockfile(tmp_path):
    from aletheore.vulnerabilities import _parse_gemfile_lock_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "demo.gemspec").write_text(
        'spec.add_dependency "rack", ">= 3.0.0"\n'
        'spec.add_runtime_dependency "thor", "~> 1.3.0"\n'
        'spec.add_dependency "activesupport", version\n'
    )

    pins = _parse_gemfile_lock_pins(repo)

    assert ("rack", "3.0.0", "RubyGems") in pins
    assert ("thor", "1.3.0", "RubyGems") in pins
    assert not any(pin[0] == "activesupport" for pin in pins)


def test_parse_gemfile_lock_pins_prefers_lockfile_over_gemspec(tmp_path):
    from aletheore.vulnerabilities import _parse_gemfile_lock_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "demo.gemspec").write_text('spec.add_dependency "rack", "1.0.0"\n')
    (repo / "Gemfile.lock").write_text("GEM\n  remote: https://rubygems.org/\n  specs:\n    rack (3.0.0)\n")

    assert _parse_gemfile_lock_pins(repo) == [("rack", "3.0.0", "RubyGems")]


def test_parse_composer_pins_falls_back_to_composer_json_when_no_lockfile(tmp_path):
    from aletheore.vulnerabilities import _parse_composer_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "composer.json").write_text(
        json.dumps({"require": {"php": "^8.3", "guzzlehttp/psr7": "^2.7.0"}})
    )

    assert _parse_composer_pins(repo) == [("guzzlehttp/psr7", "2.7.0", "Packagist")]


def test_parse_composer_pins_prefers_lockfile_over_composer_json(tmp_path):
    from aletheore.vulnerabilities import _parse_composer_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "composer.json").write_text(json.dumps({"require": {"guzzlehttp/psr7": "^2.0.0"}}))
    (repo / "composer.lock").write_text(
        json.dumps({"packages": [{"name": "guzzlehttp/psr7", "version": "2.7.1"}]})
    )

    assert _parse_composer_pins(repo) == [("guzzlehttp/psr7", "2.7.1", "Packagist")]


def test_parse_maven_pins_modules_inherit_versions_and_properties_from_their_parent(tmp_path):
    from aletheore.vulnerabilities import _parse_maven_pins

    def dependency(artifact, version=""):
        version = f"<version>{version}</version>" if version else ""
        return f"<dependency><groupId>g</groupId><artifactId>{artifact}</artifactId>{version}</dependency>"

    def module(name, parent, body):
        (tmp_path / name).mkdir()
        (tmp_path / name / "pom.xml").write_text(
            f"<project><parent><groupId>acme</groupId><artifactId>{parent}</artifactId><version>1</version></parent>"
            f"<artifactId>{name}</artifactId>{body}</project>"
        )

    (tmp_path / "pom.xml").write_text(
        "<project><groupId>acme</groupId><artifactId>root</artifactId><version>1</version>"
        "<properties><b.version>2.0</b.version></properties>"
        f"<dependencyManagement><dependencies>{dependency('a', '1.0')}{dependency('b', '${b.version}')}"
        "</dependencies></dependencyManagement>"
        "<modules><module>app</module><module>old</module><module>other</module></modules></project>"
    )
    app = dependency("a") + dependency("b") + dependency("c", "${b.version}")
    module("app", "root", f"<dependencies>{app}</dependencies>")
    # A module's own property also changes the version its parent manages with it.
    module("old", "root", f"<properties><b.version>1.9</b.version></properties><dependencies>{dependency('b')}</dependencies>")
    # Listed as a module, but with another parent: nothing is inherited.
    module("other", "elsewhere", f"<dependencies>{dependency('a')}</dependencies>")

    assert _parse_maven_pins(tmp_path) == [
        ("g:a", "1.0", "Maven"),
        ("g:b", "2.0", "Maven"),
        ("g:c", "2.0", "Maven"),
        ("g:b", "1.9", "Maven"),
    ]


@pytest.mark.parametrize("extension", ["csproj", "fsproj", "vbproj"])
def test_parse_nuget_pins_falls_back_to_project_package_references(tmp_path, extension):
    from aletheore.vulnerabilities import _parse_nuget_pins

    repo = tmp_path / "repo"
    app = repo / "src" / "App"
    app.mkdir(parents=True)
    (app / f"App.{extension}").write_text(
        "<Project><ItemGroup>"
        '<PackageReference Include="Serilog" Version="4.0.1" />'
        "</ItemGroup></Project>"
    )

    assert _parse_nuget_pins(repo) == [("Serilog", "4.0.1", "NuGet")]


@pytest.mark.parametrize("extension", ["csproj", "fsproj", "vbproj"])
def test_parse_nuget_pins_reads_central_package_management_versions(tmp_path, extension):
    from aletheore.vulnerabilities import _parse_nuget_pins

    repo = tmp_path / "repo"
    app = repo / "src" / "App"
    app.mkdir(parents=True)
    (repo / "Directory.Packages.props").write_text(
        "<Project><ItemGroup>"
        '<PackageVersion Include="Newtonsoft.Json" Version="13.0.3" />'
        "</ItemGroup></Project>"
    )
    (app / f"App.{extension}").write_text(
        "<Project><ItemGroup>"
        '<PackageReference Include="Newtonsoft.Json" />'
        "</ItemGroup></Project>"
    )

    assert _parse_nuget_pins(repo) == [("Newtonsoft.Json", "13.0.3", "NuGet")]


@pytest.mark.parametrize("extension", ["csproj", "fsproj", "vbproj"])
def test_nuget_project_manifest_discovery(tmp_path, extension):
    from aletheore.manifests import (
        discover_manifests,
        is_project_manifest,
        manifest_ecosystems,
    )

    app = tmp_path / "app"
    app.mkdir()
    project = f"App.{extension}"
    (app / project).write_text("<Project />")

    assert discover_manifests(tmp_path, [])["files"] == {"app": [project]}
    assert is_project_manifest(project)
    assert manifest_ecosystems([project]) == ["NuGet"]


@pytest.mark.parametrize("extension", ["csproj", "fsproj", "vbproj"])
def test_nuget_nested_projects_use_nearest_props_and_local_lock(tmp_path, extension):
    from aletheore.vulnerabilities import collect_pins

    app = tmp_path / "apps" / "web"
    app.mkdir(parents=True)
    for folder, version in [(tmp_path, "1.0.0"), (app.parent, "2.0.0")]:
        (folder / "Directory.Packages.props").write_text(
            f'<Project><ItemGroup><PackageVersion Include="Example" Version="{version}" /></ItemGroup></Project>'
        )
    (app / f"App.{extension}").write_text(
        '<Project><ItemGroup><PackageReference Include="Example" /></ItemGroup></Project>'
    )
    (app.parent / f"Locked.{extension}").write_text(
        '<Project><ItemGroup><PackageReference Include="Other" Version="3.0.0" /></ItemGroup></Project>'
    )
    (app.parent / "packages.lock.json").write_text(
        json.dumps({"dependencies": {"net8.0": {"Other": {"resolved": "3.1.0"}}}})
    )

    pins, owners, _ = collect_pins(tmp_path)
    assert set(pins) == {("Example", "2.0.0", "NuGet"), ("Other", "3.1.0", "NuGet")}
    assert owners[("Example", "2.0.0", "NuGet")] == ["apps/web"]


def test_nuget_respects_ignored_files_and_directories(tmp_path):
    from aletheore.vulnerabilities import collect_pins

    (tmp_path / ".aletheore.json").write_text('{"ignored_paths": ["skipme", "app/Hidden.fsproj"]}')
    for rel in ["skipme/App.fsproj", "node_modules/App.vbproj", "app/Hidden.fsproj", "app/Visible.csproj"]:
        project = tmp_path / rel
        project.parent.mkdir(exist_ok=True)
        project.write_text(
            f'<Project><ItemGroup><PackageReference Include="{project.stem}" Version="1.0.0" /></ItemGroup></Project>'
        )

    assert collect_pins(tmp_path)[0] == [("Visible", "1.0.0", "NuGet")]


def test_parse_nuget_pins_reads_version_elements_and_overrides(tmp_path):
    from aletheore.vulnerabilities import _parse_nuget_pins

    (tmp_path / "Directory.Packages.props").write_text(
        "<Project><ItemGroup>"
        '<PackageVersion Include="Serilog"><Version>3.1.0</Version></PackageVersion>'
        '<PackageVersion Include="Dapper" Version="2.1.0" />'
        "</ItemGroup></Project>"
    )
    (tmp_path / "App.csproj").write_text(
        "<Project><ItemGroup>"
        '<PackageReference Include="Newtonsoft.Json">\n  <Version>12.0.1</Version>\n</PackageReference>'
        '<PackageReference Include="Serilog" />'
        '<PackageReference Include="Dapper" VersionOverride="2.0.0" />'
        "</ItemGroup></Project>"
    )

    assert _parse_nuget_pins(tmp_path) == [
        ("Newtonsoft.Json", "12.0.1", "NuGet"),
        ("Serilog", "3.1.0", "NuGet"),
        ("Dapper", "2.0.0", "NuGet"),
    ]


def test_parse_nuget_pins_prefers_lockfile_over_project_files(tmp_path):
    from aletheore.vulnerabilities import _parse_nuget_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "App.csproj").write_text(
        '<Project><ItemGroup><PackageReference Include="Serilog" Version="4.0.0" /></ItemGroup></Project>'
    )
    (repo / "packages.lock.json").write_text(
        json.dumps({"dependencies": {"net8.0": {"Serilog": {"resolved": "4.0.1"}}}})
    )

    assert _parse_nuget_pins(repo) == [("Serilog", "4.0.1", "NuGet")]


def test_cvss3_base_score_log4shell_is_10():
    from aletheore.vulnerabilities import _cvss3_base_score

    # CVE-2021-44228 (Log4Shell) - NVD-published base score 10.0
    score = _cvss3_base_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H")
    assert score == 10.0


def test_cvss3_base_score_matches_a_known_critical_vector():
    from aletheore.vulnerabilities import _cvss3_base_score

    # A common unauthenticated-RCE vector shape - NVD publishes 9.8 for this.
    score = _cvss3_base_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H")
    assert score == 9.8


def test_cvss3_base_score_low_impact_vector():
    from aletheore.vulnerabilities import _cvss3_base_score

    score = _cvss3_base_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H")
    assert score == 7.5


def test_cvss3_base_score_returns_none_for_missing_metrics():
    from aletheore.vulnerabilities import _cvss3_base_score

    assert _cvss3_base_score("CVSS:3.1/AV:N/AC:L") is None


def test_cvss3_base_score_returns_none_for_unrecognized_metric_value():
    from aletheore.vulnerabilities import _cvss3_base_score

    assert _cvss3_base_score("CVSS:3.1/AV:X/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H") is None


def test_normalize_severity_buckets_critical():
    from aletheore.vulnerabilities import normalize_severity

    result = normalize_severity(
        [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H"}]
    )
    assert result == "critical"


def test_normalize_severity_buckets_high():
    from aletheore.vulnerabilities import normalize_severity

    result = normalize_severity(
        [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H"}]
    )
    assert result == "high"


def test_normalize_severity_buckets_medium():
    from aletheore.vulnerabilities import normalize_severity

    # Computed base score 4.3 (medium range 4.0-6.9), verified via
    # _cvss3_base_score directly before being used here.
    result = normalize_severity(
        [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:L/I:N/A:N"}]
    )
    assert result == "medium"


def test_normalize_severity_ignores_non_cvss_v3_entries():
    from aletheore.vulnerabilities import normalize_severity

    assert normalize_severity([{"type": "CVSS_V4", "score": "CVSS:4.0/AV:N/..."}]) is None
    assert normalize_severity([{"type": "Ubuntu", "score": "Medium"}]) is None


def test_normalize_severity_returns_none_for_empty_list():
    from aletheore.vulnerabilities import normalize_severity

    assert normalize_severity([]) is None
    assert normalize_severity(None) is None


def test_filter_by_severity_no_threshold_returns_unchanged():
    from aletheore.vulnerabilities import filter_by_severity

    findings = [{"severity": []}, {"severity": [{"type": "CVSS_V3", "score": "bad"}]}]
    assert filter_by_severity(findings, None) == findings


def test_filter_by_severity_keeps_findings_at_or_above_threshold():
    from aletheore.vulnerabilities import filter_by_severity

    critical = {
        "advisory_id": "critical-one",
        "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H"}],
    }
    low = {
        "advisory_id": "low-one",
        "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:L/AC:H/PR:H/UI:R/S:U/C:L/I:N/A:N"}],
    }
    result = filter_by_severity([critical, low], "high")
    assert result == [critical]


def test_filter_by_severity_always_keeps_findings_with_no_derivable_severity():
    from aletheore.vulnerabilities import filter_by_severity

    unknown = {"advisory_id": "no-cvss-data", "severity": []}
    result = filter_by_severity([unknown], "critical")
    assert result == [unknown]


def test_parse_gradle_kts_pins_reads_direct_string_coordinate(tmp_path):
    from aletheore.vulnerabilities import _parse_gradle_kts_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    build_file = repo / "build.gradle.kts"
    build_file.write_text(
        'dependencies {\n    implementation("com.squareup.retrofit2:retrofit:2.9.0")\n}\n'
    )

    pins = _parse_gradle_kts_pins(build_file, {})

    assert pins == [("com.squareup.retrofit2:retrofit", "2.9.0", "Maven")]


def test_parse_gradle_kts_pins_resolves_version_catalog_accessor(tmp_path):
    from aletheore.vulnerabilities import _parse_gradle_kts_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    build_file = repo / "build.gradle.kts"
    build_file.write_text(
        "dependencies {\n    implementation(libs.androidx.annotation)\n}\n"
    )
    catalog = {"androidx-annotation": ("androidx.annotation", "annotation", "1.9.1")}

    pins = _parse_gradle_kts_pins(build_file, catalog)

    assert pins == [("androidx.annotation:annotation", "1.9.1", "Maven")]


def test_parse_gradle_kts_pins_skips_catalog_entry_with_no_resolvable_version(tmp_path):
    # A real libs.versions.toml shape: a BOM-managed entry with no version
    # field of its own - not a bug to invent a version for, a real
    # "cannot resolve without more context" case that must be skipped
    # rather than silently producing a wrong pin.
    from aletheore.vulnerabilities import _parse_gradle_kts_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    build_file = repo / "build.gradle.kts"
    build_file.write_text("dependencies {\n    implementation(libs.compose.bom)\n}\n")
    catalog = {"compose-bom": ("androidx.compose", "compose-bom", None)}

    pins = _parse_gradle_kts_pins(build_file, catalog)

    assert pins == []


def test_parse_gradle_version_catalog_reads_libraries_and_resolves_version_ref(tmp_path):
    from aletheore.vulnerabilities import _parse_gradle_version_catalog

    repo = tmp_path / "repo"
    (repo / "gradle").mkdir(parents=True)
    (repo / "gradle" / "libs.versions.toml").write_text(
        '[versions]\nannotation = "1.9.1"\n\n'
        "[libraries]\n"
        'androidx-annotation = { group = "androidx.annotation", name = "annotation", version.ref = "annotation" }\n'
    )

    catalog = _parse_gradle_version_catalog(repo)

    assert catalog["androidx-annotation"] == ("androidx.annotation", "annotation", "1.9.1")


def test_parse_gradle_version_catalog_handles_bare_module_shape(tmp_path):
    # The other real libs.versions.toml entry shape: a single "module"
    # string ("group:artifact") instead of split group/name fields - both
    # are real and seen in the wild, not a hypothetical.
    from aletheore.vulnerabilities import _parse_gradle_version_catalog

    repo = tmp_path / "repo"
    (repo / "gradle").mkdir(parents=True)
    (repo / "gradle" / "libs.versions.toml").write_text(
        '[versions]\ncoreKtx = "1.15.0"\n\n'
        "[libraries]\n"
        'androidx-core-ktx = { module = "androidx.core:core-ktx", version.ref = "coreKtx" }\n'
    )

    catalog = _parse_gradle_version_catalog(repo)

    assert catalog["androidx-core-ktx"] == ("androidx.core", "core-ktx", "1.15.0")


def test_parse_gradle_groovy_pins_reads_direct_string_coordinate(tmp_path):
    from aletheore.vulnerabilities import _parse_gradle_groovy_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    build_file = repo / "build.gradle"
    build_file.write_text(
        "dependencies {\n    implementation 'com.squareup.okhttp3:okhttp:4.12.0'\n}\n"
    )

    pins = _parse_gradle_groovy_pins(build_file)

    assert pins == [("com.squareup.okhttp3:okhttp", "4.12.0", "Maven")]


def test_parse_gradle_pins_covers_root_and_included_subprojects(tmp_path):
    from aletheore.vulnerabilities import _parse_gradle_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "settings.gradle.kts").write_text('include(":app")\ninclude(":core:data")\n')
    (repo / "build.gradle.kts").write_text(
        'dependencies {\n    implementation("com.example:root-dep:1.0.0")\n}\n'
    )
    app_dir = repo / "app"
    app_dir.mkdir()
    (app_dir / "build.gradle.kts").write_text(
        'dependencies {\n    implementation("com.example:app-dep:2.0.0")\n}\n'
    )
    nested_dir = repo / "core" / "data"
    nested_dir.mkdir(parents=True)
    (nested_dir / "build.gradle.kts").write_text(
        'dependencies {\n    implementation("com.example:data-dep:3.0.0")\n}\n'
    )

    pins = _parse_gradle_pins(repo)

    names = {p[0] for p in pins}
    assert names == {"com.example:root-dep", "com.example:app-dep", "com.example:data-dep"}


@pytest.mark.parametrize(
    "settings_name, settings",
    [
        ("settings.gradle", "include ':app', ':core:data'\n"),
        ("settings.gradle", "include ':app',\n        ':core:data'\n"),
        ("settings.gradle", "include 'app'\ninclude \"core:data\"\nincludeBuild 'tools'\n"),
        ("settings.gradle.kts", 'include(":app", ":core:data")\n'),
        ("settings.gradle", "include ':app', // main\n        ':core:data'\n"),
        ("settings.gradle.kts", 'include(\n    ":app",\n    // data\n    ":core:data",\n)\n'),
        ("settings.gradle", "include ':app' /* x */, ':core:data'\n"),
        ("settings.gradle.kts", 'include(\n    // first\n    ":app", ":core:data")\n'),
        ("settings.gradle", "// include ':tools'\n/* include ':tools'\n*/\ninclude ':app', ':core:data'\n"),
        ("settings.gradle", "maven { url 'https://example.com' }; include ':app', ':core:data'\n"),
    ],
)
def test_parse_gradle_pins_reads_every_project_an_include_names(tmp_path, settings_name, settings):
    from aletheore.vulnerabilities import _parse_gradle_pins

    (tmp_path / settings_name).write_text(settings)
    for project, coordinate in (("app", "g:a:1.0"), ("core/data", "g:b:2.0"), ("tools", "g:c:3.0")):
        (tmp_path / project).mkdir(parents=True)
        (tmp_path / project / "build.gradle").write_text(f"dependencies {{ implementation '{coordinate}' }}\n")

    assert _parse_gradle_pins(tmp_path) == [("g:a", "1.0", "Maven"), ("g:b", "2.0", "Maven")]


def test_parse_gradle_pins_empty_when_no_gradle_files(tmp_path):
    from aletheore.vulnerabilities import _parse_gradle_pins

    repo = tmp_path / "repo"
    repo.mkdir()

    assert _parse_gradle_pins(repo) == []


def test_check_vulnerabilities_splits_a_large_query_into_osv_sized_batches(tmp_path):
    # OSV.dev answers HTTP 400 "too many queries" above 1000 queries in one request.
    repo = tmp_path / "repo"
    repo.mkdir()
    packages = {f"node_modules/pkg-{i}": {"version": "1.0.0"} for i in range(1001)}
    (repo / "package-lock.json").write_text(json.dumps({"packages": packages}))
    batch_sizes = []

    def osv(request, **_kwargs):
        if request.data is None:
            return _mock_response({"summary": "bad", "severity": []})
        queries = json.loads(request.data)["queries"]
        batch_sizes.append(len(queries))
        if len(queries) > 1000:
            raise urllib.error.HTTPError(request.full_url, 400, "Bad Request", {}, None)
        # Only the very last package is vulnerable, so results must stay lined up with their pins.
        return _mock_response(
            {"results": [{"vulns": [{"id": "X-1"}]} if q["package"]["name"] == "pkg-1000" else {} for q in queries]}
        )

    with patch("aletheore.vulnerabilities.urllib.request.urlopen", side_effect=osv):
        result = check_vulnerabilities(repo, cache_path=tmp_path / "cache.json")

    assert result["checked"] is True
    assert batch_sizes == [1000, 1]
    assert [f["package"] for f in result["findings"]] == ["pkg-1000"]


def test_check_vulnerabilities_is_not_checked_when_a_later_batch_fails(tmp_path):
    # A partial answer must not read as "the rest is clean".
    repo = tmp_path / "repo"
    repo.mkdir()
    packages = {f"node_modules/pkg-{i}": {"version": "1.0.0"} for i in range(1001)}
    (repo / "package-lock.json").write_text(json.dumps({"packages": packages}))

    with patch(
        "aletheore.vulnerabilities.urllib.request.urlopen",
        side_effect=[_mock_response({"results": [{}] * 1000}), urllib.error.URLError("offline")],
    ):
        result = check_vulnerabilities(repo, cache_path=tmp_path / "cache.json")

    assert result["checked"] is False
    assert "offline" in result["reason"]


def test_check_vulnerabilities_includes_gradle_pins(tmp_path, monkeypatch):
    from aletheore import vulnerabilities

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "build.gradle.kts").write_text(
        'dependencies {\n    implementation("com.example:foo:1.0.0")\n}\n'
    )

    captured = {}

    def fake_query_batch(pins, timeout):
        captured["pins"] = pins
        return [{"vulns": []} for _ in pins]

    monkeypatch.setattr(vulnerabilities, "_query_batch", fake_query_batch)

    vulnerabilities.check_vulnerabilities(repo, cache_path=tmp_path / "cache.json")

    assert ("com.example:foo", "1.0.0", "Maven") in captured["pins"]


def test_parse_gradle_lockfile_reads_pins_and_skips_comments_and_empty(tmp_path):
    from aletheore.vulnerabilities import _parse_gradle_pins, collect_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "gradle.lockfile").write_text(
        "# This is a Gradle generated file for dependency locking.\n"
        "# Manual edits can break the build and are not advised.\n"
        "com.google.guava:guava:32.1.3-jre=compileClasspath,runtimeClasspath\n"
        "org.slf4j:slf4j-api:2.0.12=compileClasspath\n"
        "malformed-line-without-equals\n"
        "only:two=compileClasspath\n"
        "empty=testCompileClasspath\n"
    )

    expected = [
        ("com.google.guava:guava", "32.1.3-jre", "Maven"),
        ("org.slf4j:slf4j-api", "2.0.12", "Maven"),
    ]
    assert _parse_gradle_pins(repo) == expected
    pins, _, _ = collect_pins(repo)
    assert pins == expected


def test_parse_gradle_lockfile_deduplicates_across_modules_and_dependency_locks(tmp_path):
    from aletheore.vulnerabilities import _parse_gradle_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "settings.gradle.kts").write_text('include(":app")\n')
    (repo / "gradle" / "dependency-locks").mkdir(parents=True)
    (repo / "gradle" / "dependency-locks" / "compileClasspath.lockfile").write_text(
        "com.google.guava:guava:32.1.3-jre=compileClasspath\n"
        "empty=\n"
    )
    (repo / "app").mkdir()
    (repo / "app" / "gradle.lockfile").write_text(
        "com.google.guava:guava:32.1.3-jre=runtimeClasspath\n"
        "com.squareup.okhttp3:okhttp:4.12.0=runtimeClasspath\n"
        "empty=testRuntimeClasspath\n"
    )

    assert _parse_gradle_pins(repo) == [
        ("com.google.guava:guava", "32.1.3-jre", "Maven"),
        ("com.squareup.okhttp3:okhttp", "4.12.0", "Maven"),
    ]


def test_parse_npm_pins_extracts_real_name_for_nested_nonhoisted_dependency(tmp_path):
    from aletheore.vulnerabilities import _parse_npm_pins

    repo = tmp_path
    (repo / "package-lock.json").write_text(
        json.dumps(
            {
                "lockfileVersion": 3,
                "packages": {
                    "": {"name": "app"},
                    "node_modules/lodash": {"version": "4.17.21"},
                    "node_modules/some-plugin/node_modules/lodash": {"version": "4.17.4"},
                    "node_modules/some-plugin/node_modules/@scope/pkg": {"version": "1.0.0"},
                },
            }
        )
    )
    pins = _parse_npm_pins(repo)
    assert ("lodash", "4.17.4", "npm") in pins
    assert ("lodash", "4.17.21", "npm") in pins
    assert ("@scope/pkg", "1.0.0", "npm") in pins
    assert not any("node_modules" in name for name, _, _ in pins)


def test_parse_npm_pins_reads_package_lock_aliases_and_skips_git_and_file_sources(tmp_path):
    from aletheore.vulnerabilities import _parse_npm_pins

    (tmp_path / "package-lock.json").write_text(json.dumps({
        "lockfileVersion": 3,
        "packages": {
            "": {"dependencies": {"old-lodash": "npm:lodash@4.17.20"}},
            "node_modules/old-lodash": {
                "name": "lodash",
                "version": "4.17.20",
                "resolved": "https://registry.npmjs.org/lodash/-/lodash-4.17.20.tgz",
            },
            "node_modules/@acme/fork": {
                "version": "1.0.0",
                "resolved": "git+ssh://git@github.com/acme/fork.git#0123abc",
            },
            "node_modules/local": {"version": "2.0.0", "resolved": "file:local-2.0.0.tgz"},
        },
    }))
    assert _parse_npm_pins(tmp_path) == [("lodash", "4.17.20", "npm")]

    (tmp_path / "package-lock.json").write_text(json.dumps({
        "lockfileVersion": 1,
        "dependencies": {
            "old-core": {"version": "npm:@babel/core@7.20.0"},
            "fork": {
                "version": "git+ssh://git@github.com/acme/fork.git#0123abc",
                "dependencies": {"minimist": {"version": "1.2.5"}},
            },
        },
    }))
    assert _parse_npm_pins(tmp_path) == [("@babel/core", "7.20.0", "npm"), ("minimist", "1.2.5", "npm")]


def test_parse_npm_pins_reads_legacy_lockfile_version_1_tree(tmp_path):
    from aletheore.vulnerabilities import _parse_npm_pins

    (tmp_path / "package-lock.json").write_text(
        json.dumps(
            {
                "lockfileVersion": 1,
                "dependencies": {
                    "express": {
                        "version": "4.17.1",
                        "dependencies": {"qs": {"version": "6.7.0"}},
                    },
                    "lodash": {"version": "4.17.21"},
                },
            }
        )
    )
    pins = _parse_npm_pins(tmp_path)
    assert sorted(pins) == [
        ("express", "4.17.1", "npm"),
        ("lodash", "4.17.21", "npm"),
        ("qs", "6.7.0", "npm"),
    ]


_PNPM_LOCK_V9 = """lockfileVersion: '9.0'

importers:

  .:
    dependencies:
      left-pad:
        specifier: ^1.0.0
        version: 1.3.0

packages:

  '@babel/core@7.24.0':
    resolution: {integrity: sha512-aaa}
    engines: {node: '>=6.9.0'}

  left-pad@1.3.0:
    resolution: {integrity: sha512-bbb}

  local-pkg@file:../local-pkg:
    resolution: {directory: ../local-pkg, type: directory}

  use-sync-external-store@1.2.0:
    resolution: {integrity: sha512-ccc}
    peerDependencies:
      react: ^16.8.0 || ^17.0.0 || ^18.0.0

snapshots:

  '@babel/core@7.24.0': {}

  left-pad@1.3.0: {}

  use-sync-external-store@1.2.0(react@18.2.0):
    dependencies:
      react: 18.2.0
"""

_PNPM_LOCK_V6 = """lockfileVersion: '6.0'

dependencies:
  left-pad:
    specifier: ^1.0.0
    version: 1.3.0

packages:

  /@babel/core@7.24.0:
    resolution: {integrity: sha512-aaa}
    dev: false

  /left-pad@1.3.0:
    resolution: {integrity: sha512-bbb}
    dev: false

  /use-sync-external-store@1.2.0(react@18.2.0):
    resolution: {integrity: sha512-ccc}
    dependencies:
      react: 18.2.0
    dev: false

  /use-sync-external-store@1.2.0(react@17.0.2):
    resolution: {integrity: sha512-ccc}
    dependencies:
      react: 17.0.2
    dev: false
"""

_YARN_LOCK_V1 = """# THIS IS AN AUTOGENERATED FILE. DO NOT EDIT THIS FILE DIRECTLY.
# yarn lockfile v1


"@babel/core@^7.0.0", "@babel/core@^7.24.0":
  version "7.24.0"
  resolved "https://registry.yarnpkg.com/@babel/core/-/core-7.24.0.tgz#aaa"
  integrity sha512-aaa
  dependencies:
    version "^1.0.0"
    left-pad "^1.0.0"

left-pad@^1.0.0, left-pad@^1.3.0:
  version "1.3.0"
  resolved "https://registry.yarnpkg.com/left-pad/-/left-pad-1.3.0.tgz#bbb"

left-pad@1.1.3:
  version "1.1.3"
  resolved "https://registry.yarnpkg.com/left-pad/-/left-pad-1.1.3.tgz#ccc"

version@^1.0.0:
  version "1.0.2"
  resolved "https://registry.yarnpkg.com/version/-/version-1.0.2.tgz#ddd"
"""


def test_parse_npm_pins_reads_pnpm_lock_v9_when_it_is_the_only_lockfile(tmp_path):
    from aletheore.vulnerabilities import _parse_npm_pins

    # package.json only has the range; the lockfile has the resolved tree.
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"left-pad": "^1.0.0"}}))
    (tmp_path / "pnpm-lock.yaml").write_text(_PNPM_LOCK_V9)

    assert sorted(_parse_npm_pins(tmp_path)) == [
        ("@babel/core", "7.24.0", "npm"),
        ("left-pad", "1.3.0", "npm"),
        ("use-sync-external-store", "1.2.0", "npm"),
    ]


def test_parse_pnpm_lock_pins_reads_v6_keys_and_drops_peer_suffixes(tmp_path):
    from aletheore.vulnerabilities import _parse_pnpm_lock_pins

    lock = tmp_path / "pnpm-lock.yaml"
    lock.write_text(_PNPM_LOCK_V6)

    # Two peer variants of one package are one pin.
    assert sorted(_parse_pnpm_lock_pins(lock)) == [
        ("@babel/core", "7.24.0", "npm"),
        ("left-pad", "1.3.0", "npm"),
        ("use-sync-external-store", "1.2.0", "npm"),
    ]


def test_parse_pnpm_lock_pins_reads_v5_slash_separated_keys(tmp_path):
    from aletheore.vulnerabilities import _parse_pnpm_lock_pins

    lock = tmp_path / "pnpm-lock.yaml"
    lock.write_text(
        "lockfileVersion: 5.4\n\npackages:\n\n"
        "  /@babel/core/7.24.0:\n    dev: false\n\n"
        "  /left-pad/1.3.0:\n    dev: false\n\n"
        "  /use-sync-external-store/1.2.0_react@18.2.0:\n    dev: false\n"
    )

    assert sorted(_parse_pnpm_lock_pins(lock)) == [
        ("@babel/core", "7.24.0", "npm"),
        ("left-pad", "1.3.0", "npm"),
        ("use-sync-external-store", "1.2.0", "npm"),
    ]


def test_parse_npm_pins_reads_yarn_lock_v1_when_it_is_the_only_lockfile(tmp_path):
    from aletheore.vulnerabilities import _parse_npm_pins

    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"left-pad": "^1.0.0"}}))
    (tmp_path / "yarn.lock").write_text(_YARN_LOCK_V1)

    # The dependency called "version" under @babel/core is not its version.
    assert sorted(_parse_npm_pins(tmp_path)) == [
        ("@babel/core", "7.24.0", "npm"),
        ("left-pad", "1.1.3", "npm"),
        ("left-pad", "1.3.0", "npm"),
        ("version", "1.0.2", "npm"),
    ]


def test_parse_yarn_lock_pins_reads_yarn_berry_blocks_and_skips_workspaces(tmp_path):
    from aletheore.vulnerabilities import _parse_yarn_lock_pins

    lock = tmp_path / "yarn.lock"
    lock.write_text(
        "__metadata:\n  version: 8\n  cacheKey: 10c0\n\n"
        '"@babel/core@npm:^7.24.0":\n  version: 7.24.0\n  resolution: "@babel/core@npm:7.24.0"\n\n'
        '"app@workspace:.":\n  version: 0.0.0-use.local\n  resolution: "app@workspace:."\n\n'
        '"left-pad@npm:^1.3.0":\n  version: 1.3.0\n  resolution: "left-pad@npm:1.3.0"\n'
    )

    assert sorted(_parse_yarn_lock_pins(lock)) == [
        ("@babel/core", "7.24.0", "npm"),
        ("left-pad", "1.3.0", "npm"),
    ]


def test_parse_yarn_lock_pins_skips_entries_that_do_not_come_from_the_registry(tmp_path):
    from aletheore.vulnerabilities import _parse_yarn_lock_pins

    # A local, git or tarball package has a version of its own, but it is not
    # that version of the registry package with the same name.
    berry = tmp_path / "berry.lock"
    berry.write_text(
        "__metadata:\n  version: 8\n\n"
        '"local-pkg@file:../local-pkg::locator=app%40workspace%3A.":\n  version: 1.0.0\n\n'
        '"linked@link:../linked::locator=app%40workspace%3A.":\n  version: 0.0.0-use.local\n\n'
        '"portal-pkg@portal:../portal-pkg::locator=app%40workspace%3A.":\n  version: 2.0.0\n\n'
        '"git-pkg@https://github.com/user/git-pkg.git#commit=abc":\n  version: 3.0.0\n\n'
        '"tar-pkg@https://example.com/tar-pkg-4.0.0.tgz":\n  version: 4.0.0\n\n'
        '"left-pad@patch:left-pad@npm%3A1.3.0#./left-pad.patch::version=1.3.0&hash=abc":\n  version: 1.3.0\n\n'
        '"left-pad@npm:1.3.0":\n  version: 1.3.0\n  resolution: "left-pad@npm:1.3.0"\n\n'
        '"pad-alias@npm:left-pad@1.1.3":\n  version: 1.1.3\n  resolution: "left-pad@npm:1.1.3"\n\n'
        '"scoped-alias@npm:@babel/core@^7.24.0":\n  version: 7.24.0\n  resolution: "@babel/core@npm:7.24.0"\n'
    )
    assert sorted(_parse_yarn_lock_pins(berry)) == [
        ("@babel/core", "7.24.0", "npm"),
        ("left-pad", "1.1.3", "npm"),
        ("left-pad", "1.3.0", "npm"),
    ]

    v1 = tmp_path / "v1.lock"
    v1.write_text(
        "# yarn lockfile v1\n\n"
        '"local-pkg@file:../local-pkg":\n  version "1.0.0"\n\n'
        '"git-pkg@git+https://github.com/user/git-pkg.git":\n  version "3.0.0"\n\n'
        'short-pkg@user/short-pkg:\n  version "5.0.0"\n\n'
        '"tar-pkg@https://example.com/tar-pkg-4.0.0.tgz":\n  version "4.0.0"\n\n'
        '"pad-alias@npm:left-pad@1.1.3":\n  version "1.1.3"\n\n'
        '"range-pkg@>= 1.0.0 < 2", range-pkg@latest:\n  version "1.4.0"\n'
    )
    assert sorted(_parse_yarn_lock_pins(v1)) == [
        ("left-pad", "1.1.3", "npm"),
        ("range-pkg", "1.4.0", "npm"),
    ]


def test_parse_yarn_lock_pins_reads_an_alias_without_a_range_under_its_real_name(tmp_path):
    from aletheore.vulnerabilities import _parse_yarn_lock_pins

    # "alias@npm:real" has no "@range" after the real name. The block's own
    # resolution line names the package; a dist-tag ("npm:next") is not one.
    berry = tmp_path / "berry.lock"
    berry.write_text(
        "__metadata:\n  version: 8\n\n"
        '"pad-alias@npm:left-pad":\n  version: 1.3.0\n  resolution: "left-pad@npm:1.3.0"\n\n'
        '"scoped-alias@npm:@babel/core":\n  version: 7.24.0\n  resolution: "@babel/core@npm:7.24.0"\n\n'
        '"react@npm:next":\n  version: 19.0.0\n  resolution: "react@npm:19.0.0"\n'
    )
    assert sorted(_parse_yarn_lock_pins(berry)) == [
        ("@babel/core", "7.24.0", "npm"),
        ("left-pad", "1.3.0", "npm"),
        ("react", "19.0.0", "npm"),
    ]

    # Without a resolution line nothing tells an alias from a dist-tag, so
    # the header's own name is kept: "foo@npm:next" is "foo", never "next".
    bare = tmp_path / "bare.lock"
    bare.write_text(
        "__metadata:\n  version: 8\n\n"
        '"foo@npm:next":\n  version: 2.0.0\n\n'
        '"@scope/foo@npm:latest":\n  version: 1.0.0\n\n'
        '"bare-alias@npm:is-odd":\n  version: 3.0.1\n'
    )
    assert sorted(_parse_yarn_lock_pins(bare)) == [
        ("@scope/foo", "1.0.0", "npm"),
        ("bare-alias", "3.0.1", "npm"),
        ("foo", "2.0.0", "npm"),
    ]

    v1 = tmp_path / "v1.lock"
    v1.write_text(
        "# yarn lockfile v1\n\n"
        '"pad-alias@npm:left-pad":\n  version "1.3.0"\n'
        '  resolved "https://registry.yarnpkg.com/left-pad/-/left-pad-1.3.0.tgz#5b8a3a7765dfe001261dde915589e782f8c94d1e"\n\n'
        '"scoped-alias@npm:@babel/core":\n  version "7.24.0"\n'
        '  resolved "https://registry.npmjs.org/@babel%2fcore/-/core-7.24.0.tgz#56cbda6b185ae9d9bed369816a8f4423c5f2ff1b"\n\n'
        'react@next:\n  version "19.0.0"\n'
        '  resolved "https://registry.yarnpkg.com/react/-/react-19.0.0.tgz#6e1969251b9f108870aa4bff37a0ce9ddfaaabdd"\n'
    )
    assert sorted(_parse_yarn_lock_pins(v1)) == [
        ("@babel/core", "7.24.0", "npm"),
        ("left-pad", "1.3.0", "npm"),
        ("react", "19.0.0", "npm"),
    ]


def test_parse_pnpm_lock_pins_reads_an_aliased_dependency_under_its_real_name(tmp_path):
    from aletheore.vulnerabilities import _parse_pnpm_lock_pins

    # Written by `pnpm add pad-alias@npm:left-pad@1.3.0` (pnpm 9): the alias
    # only appears under "importers:", "packages:" is keyed by the real name.
    lock = tmp_path / "pnpm-lock.yaml"
    lock.write_text(
        "lockfileVersion: '9.0'\n\nimporters:\n\n  .:\n    dependencies:\n      pad-alias:\n"
        "        specifier: npm:left-pad@1.3.0\n        version: left-pad@1.3.0\n\n"
        "packages:\n\n  left-pad@1.3.0:\n    resolution: {integrity: sha512-bbb}\n\n"
        "snapshots:\n\n  left-pad@1.3.0: {}\n"
    )

    assert _parse_pnpm_lock_pins(lock) == [("left-pad", "1.3.0", "npm")]


@pytest.mark.parametrize("lockfile", ["pnpm-lock.yaml", "yarn.lock", "bun.lock"])
def test_parse_npm_pins_falls_back_to_package_json_when_the_lockfile_cannot_be_read(tmp_path, lockfile):
    from aletheore.vulnerabilities import _parse_npm_pins

    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"left-pad": "^1.3.0"}}))
    # A directory with the lockfile's name: exists() is true, reading raises.
    (tmp_path / lockfile).mkdir()

    assert _parse_npm_pins(tmp_path) == [("left-pad", "1.3.0", "npm")]


def test_parse_npm_pins_prefers_package_lock_over_pnpm_and_yarn_lockfiles(tmp_path):
    from aletheore.vulnerabilities import _parse_npm_pins

    (tmp_path / "package-lock.json").write_text(
        json.dumps({"packages": {"node_modules/left-pad": {"version": "1.2.0"}}})
    )
    (tmp_path / "pnpm-lock.yaml").write_text(_PNPM_LOCK_V9)
    (tmp_path / "yarn.lock").write_text(_YARN_LOCK_V1)

    assert _parse_npm_pins(tmp_path) == [("left-pad", "1.2.0", "npm")]


@pytest.mark.parametrize("lockfile", ["pnpm-lock.yaml", "yarn.lock", "bun.lock"])
@pytest.mark.parametrize(
    "content",
    ["", "packages:\n  - [unclosed\n", "{{{ not a lockfile", "packages:\n\n  @:\n  /:\n  '':\n", "\x00\xff\x00"],
)
def test_parse_npm_pins_returns_nothing_for_a_malformed_pnpm_or_yarn_lockfile(tmp_path, lockfile, content):
    from aletheore.vulnerabilities import _parse_npm_pins

    (tmp_path / lockfile).write_text(content, encoding="latin-1")

    assert _parse_npm_pins(tmp_path) == []


def test_parse_npm_pins_falls_back_to_package_json_when_the_lockfile_has_no_pins(tmp_path):
    from aletheore.vulnerabilities import _parse_npm_pins

    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"left-pad": "^1.3.0"}}))
    (tmp_path / "yarn.lock").write_text("# yarn lockfile v1\n")

    assert _parse_npm_pins(tmp_path) == [("left-pad", "1.3.0", "npm")]


@pytest.mark.parametrize(
    "lockfile",
    [
        "pnpm-lock.yaml", "yarn.lock", "bun.lock", "deno.lock", "pubspec.lock",
        "Manifest.toml", "manifest.toml", "renv.lock", "rebar.lock", "gems.locked",
    ],
)
def test_a_directory_with_only_a_lockfile_is_a_manifest_directory(tmp_path, lockfile):
    from aletheore.manifests import (
        clear_manifest_cache,
        discover_manifests,
        manifest_ecosystems,
    )

    (tmp_path / "web").mkdir()
    (tmp_path / "web" / lockfile).write_text("")
    clear_manifest_cache()

    assert discover_manifests(tmp_path, [])["files"] == {"web": [lockfile]}
    if lockfile == "pubspec.lock":
        assert manifest_ecosystems([lockfile]) == ["Pub"]


def test_parse_bun_lock_reads_jsonc_and_scoped_packages(tmp_path):
    from aletheore.vulnerabilities import _parse_bun_lock_pins, _parse_npm_pins, collect_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "bun.lock").write_text(
        '{\n'
        '  // Bun 1.2 text lockfile\n'
        '  "lockfileVersion": 1,\n'
        '  "packages": {\n'
        '    "left-pad": ["left-pad@1.3.0", "https://registry.npmjs.org/left-pad/-/left-pad-1.3.0.tgz", {}, "sha512-abc"],\n'
        '    "@scope/pkg": ["@scope/pkg@1.0.0", "", {}, "sha512-def"],\n'
        '    "local-pkg": ["local-pkg@workspace:packages/local"], /* trailing comma */\n'
        '  },\n'
        '}\n'
    )

    expected = [
        ("left-pad", "1.3.0", "npm"),
        ("@scope/pkg", "1.0.0", "npm"),
    ]
    assert _parse_bun_lock_pins(repo / "bun.lock") == expected
    assert _parse_npm_pins(repo) == expected
    pins, _, _ = collect_pins(repo)
    assert pins == expected


def test_parse_bun_lock_prefers_lockfile_and_handles_malformed_and_lockb(tmp_path):
    from aletheore.vulnerabilities import _parse_bun_lock_pins, _parse_npm_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text(json.dumps({"dependencies": {"left-pad": "^1.0.0"}}))
    (repo / "bun.lock").write_text("{not valid jsonc")

    assert _parse_bun_lock_pins(repo / "bun.lock") == []
    # Falls back to package.json when bun.lock is malformed, and ignores binary bun.lockb.
    (repo / "bun.lockb").write_bytes(b"\x00\x01\x02binary-bun-lockb")
    assert _parse_npm_pins(repo) == [("left-pad", "1.0.0", "npm")]


def test_parse_deno_lock_pins_reads_v4_npm_object(tmp_path):
    from aletheore.vulnerabilities import _parse_deno_lock_pins, _parse_npm_pins, collect_pins

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "deno.lock").write_text(
        json.dumps(
            {
                "version": "4",
                "specifiers": {"npm:chalk@5": "5.3.0"},
                "jsr": {"@std/path@1.0.8": {"integrity": "sha256-abc"}},
                "npm": {
                    "chalk@5.3.0": {"integrity": "sha512-abc"},
                    "@tanstack/react-query@5.0.0_react@18.2.0": {
                        "integrity": "sha512-def",
                        "dependencies": ["react"],
                    },
                    "react@18.2.0": {"integrity": "sha512-ghi"},
                    "react@18.2.0_react-dom@18.2.0": {"integrity": "sha512-jkl"},
                },
            }
        )
    )

    expected = [
        ("chalk", "5.3.0", "npm"),
        ("@tanstack/react-query", "5.0.0", "npm"),
        ("react", "18.2.0", "npm"),
    ]
    assert _parse_deno_lock_pins(repo / "deno.lock") == expected
    assert _parse_npm_pins(repo) == expected
    pins, _, _ = collect_pins(repo)
    assert pins == expected


def test_parse_deno_lock_pins_reads_v3_packages_npm(tmp_path):
    from aletheore.vulnerabilities import _parse_deno_lock_pins

    lock = tmp_path / "deno.lock"
    lock.write_text(
        json.dumps(
            {
                "version": "3",
                "packages": {
                    "specifiers": {"jsr:@std/path@1": "1.0.8"},
                    "jsr": {"@std/path@1.0.8": {"integrity": "sha256-abc"}},
                    "npm": {
                        "@scope/pkg@1.2.3": {"integrity": "sha512-def"},
                        "left-pad@1.3.0": {"integrity": "sha512-ghi"},
                    },
                },
            }
        )
    )

    assert _parse_deno_lock_pins(lock) == [
        ("@scope/pkg", "1.2.3", "npm"),
        ("left-pad", "1.3.0", "npm"),
    ]


@pytest.mark.parametrize(
    "content",
    [
        "",
        "{not json",
        "[]",
        '{"npm": []}',
        '{"packages": {"npm": "not an object"}}',
        '{"jsr": {"@std/path@1.0.8": {}}, "npm": {"no-version-here": {}}}',
    ],
)
def test_parse_deno_lock_pins_malformed_returns_empty(tmp_path, content):
    from aletheore.vulnerabilities import _parse_deno_lock_pins

    lock = tmp_path / "deno.lock"
    lock.write_text(content)

    assert _parse_deno_lock_pins(lock) == []


def test_parse_maven_pins_resolves_property_defined_via_another_property(tmp_path):
    from aletheore.vulnerabilities import _parse_maven_pins

    (tmp_path / "pom.xml").write_text(
        '<project xmlns="http://maven.apache.org/POM/4.0.0">\n'
        "  <properties><a>4.0.0</a><b>${a}</b><x>${y}</x><y>${x}</y></properties>\n"
        "  <dependencies>\n"
        "    <dependency><groupId>g</groupId><artifactId>chained</artifactId>"
        "<version>${b}</version></dependency>\n"
        "    <dependency><groupId>g</groupId><artifactId>cyclic</artifactId>"
        "<version>${x}</version></dependency>\n"
        "  </dependencies>\n"
        "</project>\n"
    )

    pins = _parse_maven_pins(tmp_path)

    assert ("g:chained", "4.0.0", "Maven") in pins
    assert not any(p[0] == "g:cyclic" for p in pins)


def test_parse_composer_pins_includes_dev_dependencies(tmp_path):
    from aletheore.vulnerabilities import _parse_composer_pins

    (tmp_path / "composer.lock").write_text(
        json.dumps(
            {
                "packages": [{"name": "a/prod", "version": "v1.0.0"}],
                "packages-dev": [{"name": "a/dev", "version": "2.0.0"}],
            }
        )
    )
    assert sorted(_parse_composer_pins(tmp_path)) == [
        ("a/dev", "2.0.0", "Packagist"),
        ("a/prod", "1.0.0", "Packagist"),
    ]


def test_parse_composer_pins_json_fallback_includes_require_dev(tmp_path):
    from aletheore.vulnerabilities import _parse_composer_pins

    (tmp_path / "composer.json").write_text(
        json.dumps({"require": {"php": "^8.1", "a/prod": "1.2.3"}, "require-dev": {"a/dev": "4.5.6"}})
    )
    names = {name for name, _, _ in _parse_composer_pins(tmp_path)}
    assert names == {"a/prod", "a/dev"}


def test_parse_mix_lock_pins_extracts_hex_and_skips_git_path_and_duplicates(tmp_path):
    from aletheore.vulnerabilities import collect_pins

    (tmp_path / "mix.lock").write_text(
        '%{\n'
        '  "jason": {:hex, :jason, "1.4.1", "af1504", [:mix], [], "hexpm", "fbb01e"},\n'
        '  "phoenix":\n'
        '    {:hex, :phoenix,\n'
        '     "1.7.14", "012345", [:mix], [], "hexpm", "6789ab"},\n'
        '  "plug_alias": {:hex, :plug, "1.15.3", "deadbeef", [:mix], [{:mime, "~> 2.0", [hex: :mime]}], "hexpm", "cafebabe"},\n'
        '  "dup_jason": {:hex, :jason, "1.4.1", "af1504", [:mix], [], "hexpm", "fbb01e"},\n'
        '  "git_dep": {:git, "https://github.com/org/repo.git", "abc123", [branch: "main"]},\n'
        '  "path_dep": {:path, "../local_dep", []},\n'
        '}\n'
    )

    pins, _, _ = collect_pins(tmp_path)
    assert pins == [
        ("jason", "1.4.1", "Hex"),
        ("phoenix", "1.7.14", "Hex"),
        ("plug", "1.15.3", "Hex"),
    ]


def test_parse_mix_lock_pins_malformed_returns_empty(tmp_path):
    from aletheore.vulnerabilities import _parse_mix_lock_pins

    (tmp_path / "mix.lock").write_text("not an elixir lockfile {{{ invalid")
    assert _parse_mix_lock_pins(tmp_path) == []


def test_parse_mix_lock_pins_skips_private_registry_packages(tmp_path):
    from aletheore.vulnerabilities import _parse_mix_lock_pins

    (tmp_path / "mix.lock").write_text(
        '%{\n'
        '  "jason": {:hex, :jason, "1.4.1", "af1504", [:mix], [], "hexpm", "fbb01e"},\n'
        '  "priv": {:hex, :priv_pkg, "0.0.1", "aa", [:mix], [], "hexpm:myorg", "bb"},\n'
        '  "other": {:hex, :plug, "0.1.0", "aa", [:mix], [{:mime, "~> 2.0", [hex: :mime, repo: "hexpm"]}], "myorg", "bb"},\n'
        '  "old": {:hex, :cowboy, "2.9.0", "aa", [:make], []},\n'
        '  "after": {:hex, :ecto, "3.11.0", "aa", [:mix], [], "hexpm", "bb"},\n'
        '}\n'
    )
    assert _parse_mix_lock_pins(tmp_path) == [
        ("jason", "1.4.1", "Hex"),
        ("cowboy", "2.9.0", "Hex"),
        ("ecto", "3.11.0", "Hex"),
    ]


def test_parse_julia_manifest_pins_reads_format_2_and_skips_stdlib_and_duplicates(tmp_path):
    from aletheore.vulnerabilities import collect_pins

    (tmp_path / "Project.toml").write_text('name = "Example"\nuuid = "7876af07-990d-54b4-ab0e-23690620f79a"\n')
    (tmp_path / "Manifest.toml").write_text(
        'julia_version = "1.10.4"\n'
        'manifest_format = "2.0"\n'
        'project_hash = "abc123"\n'
        "\n"
        "[[deps.Dates]]\n"
        'deps = ["Printf"]\n'
        'uuid = "ade2ca70-3891-5945-98fb-dc099432e06a"\n'
        "\n"
        "[[deps.Example]]\n"
        'git-tree-sha1 = "deadbeef"\n'
        'uuid = "7876af07-990d-54b4-ab0e-23690620f79a"\n'
        'version = "0.5.3"\n'
        "\n"
        "[[deps.HTTP]]\n"
        'git-tree-sha1 = "cafebabe"\n'
        'uuid = "cd3eb016-35fb-5094-929b-558a96fad6f3"\n'
        'version = "1.10.1"\n'
        "\n"
        "    [deps.HTTP.extensions]\n"
        '    HTTPTestExt = "Test"\n'
        "\n"
        "[[deps.LocalPath]]\n"
        'path = "../LocalPath"\n'
        'uuid = "9fa0e1a0-6b7e-4a8d-9d0d-cb6f1e2a3b4c"\n'
        "\n"
        "[[deps.Example]]\n"
        'git-tree-sha1 = "deadbeef"\n'
        'uuid = "7876af07-990d-54b4-ab0e-23690620f79a"\n'
        'version = "0.5.3"\n'
    )

    pins, manifests_by_pin, _ = collect_pins(tmp_path)
    assert pins == [("Example", "0.5.3", "Julia"), ("HTTP", "1.10.1", "Julia")]
    assert manifests_by_pin[("HTTP", "1.10.1", "Julia")] == ["."]


def test_parse_julia_manifest_pins_reads_a_future_2x_format(tmp_path):
    from aletheore.vulnerabilities import _parse_julia_manifest_pins

    (tmp_path / "Project.toml").write_text('name = "Example"\n')
    (tmp_path / "Manifest.toml").write_text(
        'manifest_format = "2.1"\n\n[[deps.Example]]\nversion = "0.5.3"\n'
    )
    assert _parse_julia_manifest_pins(tmp_path) == [("Example", "0.5.3", "Julia")]


def test_parse_julia_manifest_pins_reads_legacy_format(tmp_path):
    from aletheore.vulnerabilities import _parse_julia_manifest_pins

    (tmp_path / "Project.toml").write_text('name = "Example"\n')
    (tmp_path / "Manifest.toml").write_text(
        'julia_version = "1.6.7"\n'
        "\n"
        "[[Base64]]\n"
        'uuid = "2a0f44e3-6c83-55bd-87e4-b1978d98bd5f"\n'
        "\n"
        "[[Example]]\n"
        'git-tree-sha1 = "deadbeef"\n'
        'uuid = "7876af07-990d-54b4-ab0e-23690620f79a"\n'
        'version = "0.5.3"\n'
    )

    assert _parse_julia_manifest_pins(tmp_path) == [("Example", "0.5.3", "Julia")]


def test_parse_julia_manifest_pins_requires_a_sibling_project_toml(tmp_path):
    from aletheore.vulnerabilities import _parse_julia_manifest_pins

    (tmp_path / "Manifest.toml").write_text(
        'manifest_format = "2.0"\n\n[[deps.Example]]\nversion = "0.5.3"\n'
    )
    assert _parse_julia_manifest_pins(tmp_path) == []

    (tmp_path / "Project.toml").write_text('name = "Example"\n')
    assert _parse_julia_manifest_pins(tmp_path) == [("Example", "0.5.3", "Julia")]


def test_parse_julia_manifest_pins_malformed_returns_empty(tmp_path):
    from aletheore.vulnerabilities import _parse_julia_manifest_pins

    (tmp_path / "Project.toml").write_text('name = "Example"\n')
    (tmp_path / "Manifest.toml").write_text('manifest_format = "2.0"\n[[deps.Example]\nversion = ')
    assert _parse_julia_manifest_pins(tmp_path) == []


def test_parse_renv_lock_pins_reads_cran_and_skips_other_sources(tmp_path):
    from aletheore.vulnerabilities import collect_pins

    (tmp_path / "renv.lock").write_text(
        json.dumps(
            {
                "R": {
                    "Version": "4.4.1",
                    "Repositories": [{"Name": "CRAN", "URL": "https://cloud.r-project.org"}],
                },
                "Packages": {
                    "R6": {"Package": "R6", "Version": "2.5.1", "Source": "Repository", "Repository": "CRAN"},
                    "jsonlite": {
                        "Package": "jsonlite", "Version": "1.8.8", "Source": "Repository", "Repository": "CRAN",
                    },
                    "mypkg": {"Package": "mypkg", "Version": "0.1.0", "Source": "GitHub", "RemoteUsername": "me"},
                    "localpkg": {"Package": "localpkg", "Version": "0.0.1", "Source": "Local"},
                    "BiocGenerics": {"Package": "BiocGenerics", "Version": "0.50.0", "Source": "Bioconductor"},
                    "internal": {"Package": "internal", "Version": "1.0.0", "Source": "Repository", "Repository": "MyRepo"},
                },
            }
        )
    )

    pins, _, _ = collect_pins(tmp_path)
    assert pins == [("R6", "2.5.1", "CRAN"), ("jsonlite", "1.8.8", "CRAN")]


@pytest.mark.parametrize(
    "content", ["not json {", "[]", '{"Packages": []}', '{"Packages": {"R6": "2.5.1"}}']
)
def test_parse_renv_lock_pins_malformed_returns_empty(tmp_path, content):
    from aletheore.vulnerabilities import _parse_renv_lock_pins

    (tmp_path / "renv.lock").write_text(content)
    assert _parse_renv_lock_pins(tmp_path) == []


def test_parse_cabal_project_freeze_pins_extracts_hackage_and_skips_flags(tmp_path):
    from aletheore.vulnerabilities import collect_pins

    (tmp_path / "cabal.project.freeze").write_text(
        "active-repositories: hackage.haskell.org:merge\n"
        "constraints: any.Cabal ==3.10.3.0,\n"
        "             any.aeson ==2.2.3.0,\n"
        "             aeson -ordered-keymap,\n"
        "             any.base ==4.19.0.0,\n"
        "             any.text ==2.0.2,\n"
        "             any.text ==2.0.2,\n"
        "             any.zlib == >=0.7 && <0.8,\n"
    )

    pins, _, _ = collect_pins(tmp_path)
    assert pins == [
        ("Cabal", "3.10.3.0", "Hackage"),
        ("aeson", "2.2.3.0", "Hackage"),
        ("base", "4.19.0.0", "Hackage"),
        ("text", "2.0.2", "Hackage"),
    ]


def test_parse_cabal_project_freeze_pins_malformed_returns_empty(tmp_path):
    from aletheore.vulnerabilities import _parse_cabal_project_freeze_pins

    (tmp_path / "cabal.project.freeze").write_text("constraints: not a constraint\n")
    assert _parse_cabal_project_freeze_pins(tmp_path) == []


def test_parse_rebar_lock_pins_reads_versioned_layout_and_uses_pkg_name(tmp_path):
    from aletheore.vulnerabilities import collect_pins

    (tmp_path / "rebar.lock").write_text(
        '{"1.2.0",\n'
        '[{<<"cowboy">>,{pkg,<<"cowboy">>,<<"2.10.0">>},0},\n'
        ' {<<"uuid_app">>,\n'
        '  {pkg, <<"uuid_erl">>,\n'
        '   <<"2.0.5">>}, 1},\n'
        ' {<<"dup_cowboy">>,{pkg,<<"cowboy">>,<<"2.10.0">>},1},\n'
        ' {<<"jsx">>,{git,"https://github.com/talentdeficit/jsx.git",{ref,"deadbeef"}},0},\n'
        ' {<<"hg_dep">>,{hg,"https://example.com/repo",{ref,"1234"}},0}]}.\n'
        "[\n"
        '{pkg_hash,[{<<"cowboy">>, <<"abc123">>},{<<"uuid_app">>, <<"def456">>}]},\n'
        '{pkg_hash_ext,[{<<"cowboy">>, <<"789abc">>}]}\n'
        "].\n"
    )

    pins, manifests_by_pin, _ = collect_pins(tmp_path)
    assert pins == [
        ("cowboy", "2.10.0", "Hex"),
        ("uuid_erl", "2.0.5", "Hex"),
    ]
    assert manifests_by_pin[("cowboy", "2.10.0", "Hex")] == ["."]


def test_parse_rebar_lock_pins_reads_bare_list_layout_and_nested_dir(tmp_path):
    from aletheore.manifests import clear_manifest_cache
    from aletheore.vulnerabilities import collect_pins

    app_dir = tmp_path / "apps" / "worker"
    app_dir.mkdir(parents=True)
    (app_dir / "rebar.lock").write_text(
        '[{<<"ranch">>,{pkg,<<"ranch">>,<<"1.8.0">>},0},\n'
        ' {<<"cowlib_alias">>,{pkg,<<"cowlib">>,<<"2.12.1">>},1},\n'
        ' {<<"jsx">>,{git,"https://github.com/talentdeficit/jsx.git",{ref,"abc"}},0}].\n'
    )
    clear_manifest_cache()

    pins, manifests_by_pin, _ = collect_pins(tmp_path)
    assert pins == [
        ("ranch", "1.8.0", "Hex"),
        ("cowlib", "2.12.1", "Hex"),
    ]
    assert manifests_by_pin[("ranch", "1.8.0", "Hex")] == ["apps/worker"]


@pytest.mark.parametrize(
    "content",
    [
        "not a rebar lockfile {{{ invalid",
        '{"1.2.0", [{<<"broken">>, {pkg, <<"cowboy">>, <<"2.10.0"',
        '{"1.2.0", [{<<"empty">>, {pkg, <<"">>, <<"1.0.0">>}, 0}]}.',
    ],
)
def test_parse_rebar_lock_pins_malformed_returns_empty(tmp_path, content):
    from aletheore.vulnerabilities import _parse_rebar_lock_pins

    (tmp_path / "rebar.lock").write_text(content)
    assert _parse_rebar_lock_pins(tmp_path) == []


def test_parse_gleam_manifest_pins_reads_hex_and_skips_non_hex_and_duplicates(tmp_path):
    from aletheore.vulnerabilities import collect_pins

    (tmp_path / "gleam.toml").write_text('name = "my_app"\nversion = "1.0.0"\n')
    (tmp_path / "manifest.toml").write_text(
        "packages = [\n"
        '  { name = "gleam_stdlib", version = "0.34.0", build_tools = ["gleam"], '
        'requirements = [], otp_app = "gleam_stdlib", source = "hex", outer_checksum = "abc" },\n'
        '  { name = "gleam_http", version = "3.6.0", build_tools = ["gleam"], '
        'requirements = ["gleam_stdlib"], otp_app = "gleam_http", source = "hex", outer_checksum = "def" },\n'
        '  { name = "gleam_stdlib", version = "0.34.0", build_tools = ["gleam"], '
        'requirements = [], otp_app = "gleam_stdlib", source = "hex", outer_checksum = "abc" },\n'
        '  { name = "my_lib", version = "1.0.0", build_tools = ["gleam"], '
        'requirements = [], source = "local", path = "../my_lib" },\n'
        '  { name = "git_lib", version = "0.2.0", build_tools = ["gleam"], '
        'requirements = [], source = "git", repo = "https://github.com/example/git_lib", commit = "deadbeef" },\n'
        "]\n"
    )

    pins, manifests_by_pin, _ = collect_pins(tmp_path)
    assert pins == [
        ("gleam_stdlib", "0.34.0", "Hex"),
        ("gleam_http", "3.6.0", "Hex"),
    ]
    assert manifests_by_pin[("gleam_stdlib", "0.34.0", "Hex")] == ["."]


def test_parse_gleam_manifest_pins_requires_a_sibling_gleam_toml(tmp_path):
    from aletheore.vulnerabilities import _parse_gleam_manifest_pins

    (tmp_path / "manifest.toml").write_text(
        'packages = [{ name = "gleam_stdlib", version = "0.34.0", source = "hex" }]\n'
    )
    assert _parse_gleam_manifest_pins(tmp_path) == []

    (tmp_path / "gleam.toml").write_text('name = "my_app"\n')
    assert _parse_gleam_manifest_pins(tmp_path) == [("gleam_stdlib", "0.34.0", "Hex")]


def test_julia_and_gleam_manifests_do_not_cross_read(tmp_path):
    from aletheore.manifests import clear_manifest_cache
    from aletheore.vulnerabilities import (
        _parse_gleam_manifest_pins,
        _parse_julia_manifest_pins,
        collect_pins,
    )

    julia_dir = tmp_path / "julia_project"
    julia_dir.mkdir()
    (julia_dir / "Project.toml").write_text('name = "Example"\n')
    (julia_dir / "Manifest.toml").write_text(
        'manifest_format = "2.0"\n\n[[deps.Example]]\nversion = "0.5.3"\n'
    )

    gleam_dir = tmp_path / "gleam_project"
    gleam_dir.mkdir()
    (gleam_dir / "gleam.toml").write_text('name = "my_app"\n')
    (gleam_dir / "manifest.toml").write_text(
        'packages = [{ name = "gleam_stdlib", version = "0.34.0", source = "hex" }]\n'
    )

    # Also test the case-insensitive filesystem scenario explicitly on Linux:
    # a lowercase manifest.toml next to Project.toml must not be read as Gleam,
    # and an uppercase Manifest.toml next to gleam.toml must not be read as Julia.
    case_julia_dir = tmp_path / "case_julia"
    case_julia_dir.mkdir()
    (case_julia_dir / "Project.toml").write_text('name = "Example"\n')
    (case_julia_dir / "manifest.toml").write_text(
        'packages = [{ name = "gleam_stdlib", version = "0.34.0", source = "hex" }]\n'
    )

    case_gleam_dir = tmp_path / "case_gleam"
    case_gleam_dir.mkdir()
    (case_gleam_dir / "gleam.toml").write_text('name = "my_app"\n')
    (case_gleam_dir / "Manifest.toml").write_text(
        'manifest_format = "2.0"\n\n[[deps.Example]]\nversion = "0.5.3"\n'
    )

    assert _parse_julia_manifest_pins(julia_dir) == [("Example", "0.5.3", "Julia")]
    assert _parse_gleam_manifest_pins(julia_dir) == []
    assert _parse_gleam_manifest_pins(gleam_dir) == [("gleam_stdlib", "0.34.0", "Hex")]
    assert _parse_julia_manifest_pins(gleam_dir) == []
    assert _parse_gleam_manifest_pins(case_julia_dir) == []
    assert _parse_julia_manifest_pins(case_gleam_dir) == []

    clear_manifest_cache()
    assert collect_pins(julia_dir)[0] == [("Example", "0.5.3", "Julia")]
    clear_manifest_cache()
    assert collect_pins(gleam_dir)[0] == [("gleam_stdlib", "0.34.0", "Hex")]


@pytest.mark.parametrize(
    "content",
    [
        "packages = [not valid toml",
        'packages = "not-a-list"\n',
        'packages = ["not-a-table"]\n',
        'packages = [{ name = "gleam_stdlib", source = "hex" }]\n',
    ],
)
def test_parse_gleam_manifest_pins_malformed_returns_empty(tmp_path, content):
    from aletheore.vulnerabilities import _parse_gleam_manifest_pins

    (tmp_path / "gleam.toml").write_text('name = "my_app"\n')
    (tmp_path / "manifest.toml").write_text(content)
    assert _parse_gleam_manifest_pins(tmp_path) == []


def test_a_package_json_with_malformed_dependency_sections_does_not_abort(tmp_path):
    from aletheore.vulnerabilities import _parse_npm_direct_pins

    (tmp_path / "package.json").write_text('{"dependencies": "models", "devDependencies": {"left-pad": "1.3.0", "bad": 5, "ok": "^2.0.0"}}')
    assert sorted(name for name, _, _ in _parse_npm_direct_pins(tmp_path)) == ["left-pad", "ok"]
    (tmp_path / "package.json").write_text("[1, 2]")
    assert _parse_npm_direct_pins(tmp_path) == []


def test_parse_pip_pins_follows_requirements_includes(tmp_path):
    from aletheore.vulnerabilities import _parse_pip_pins

    req_dir = tmp_path / "requirements"
    req_dir.mkdir()
    (req_dir / "base.txt").write_text("requests==2.19.0\n")
    (req_dir / "extra.txt").write_text("urllib3==1.26.0\n")
    (req_dir / "more.txt").write_text("certifi==2024.1.1\n")
    (req_dir / "constraints.txt").write_text("ignored-pkg==1.0.0\n")
    (tmp_path / "requirements.txt").write_text(
        "-r requirements/base.txt\n"
        "--requirement requirements/extra.txt\n"
        "--requirement=requirements/more.txt\n"
        "-c requirements/constraints.txt\n"
        "--constraint requirements/constraints.txt\n"
        "flask==2.0.0\n"
    )

    pins = _parse_pip_pins(tmp_path)
    names = {p[0] for p in pins}
    assert {"flask", "requests", "urllib3", "certifi"} <= names
    assert "ignored-pkg" not in names


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "utf-32"])
def test_parse_pip_pins_reads_requirements_with_a_byte_order_mark(tmp_path, encoding):
    """PowerShell 5.1 writes `pip freeze > requirements.txt` as UTF-16, and pip reads that file."""
    from aletheore.vulnerabilities import _parse_pip_pins

    mark = "\ufeff" if encoding in ("utf-16-le", "utf-16-be") else ""
    text = f"{mark}flask==2.0.0\r\n-r base.txt\r\n"
    (tmp_path / "requirements.txt").write_bytes(text.encode(encoding))
    (tmp_path / "base.txt").write_bytes(f"{mark}requests==2.19.0\r\n".encode(encoding))

    assert _parse_pip_pins(tmp_path) == [("flask", "2.0.0", "PyPI"), ("requests", "2.19.0", "PyPI")]


def test_parse_pip_pins_skips_bare_urls_and_paths(tmp_path):
    from aletheore.vulnerabilities import _parse_pip_pins

    (tmp_path / "requirements.txt").write_text(
        "git+https://github.com/acme/tool.git@v1.0\n"
        "https://example.test/acme-1.0-py3-none-any.whl\n"
        ".\n"
        "./local\n"
        "vendor/pkg\n"
        "requests==2.31.0\n"
        "acme @ git+https://github.com/acme/acme.git\n"
    )

    assert _parse_pip_pins(tmp_path) == [("requests", "2.31.0", "PyPI"), ("acme", "*", "PyPI")]


def test_parse_pip_pins_handles_include_cycles_and_outside_repo(tmp_path):
    from aletheore.vulnerabilities import _parse_pip_pins

    outside = tmp_path / "outside.txt"
    outside.write_text("evil-pkg==1.0.0\n")

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.txt").write_text("-r b.txt\npkg-a==1.0.0\n")
    (repo / "b.txt").write_text("-r a.txt\npkg-b==2.0.0\n")
    (repo / "requirements.txt").write_text(
        "-r a.txt\n"
        "-r ../outside.txt\n"
        f"-r {outside}\n"
    )

    pins = _parse_pip_pins(repo)
    names = {p[0] for p in pins}
    assert names == {"pkg-a", "pkg-b"}


def test_parse_pip_pins_survives_a_file_rewritten_while_it_is_read(tmp_path, monkeypatch):
    """The byte order mark and the text must come from the same read."""
    import io

    from aletheore.vulnerabilities import _parse_pip_pins

    requirements = tmp_path / "requirements.txt"
    requirements.write_bytes("flask==2.0.0\r\n".encode("utf-16"))
    real_open = io.open

    def open_then_rewrite(file, mode="r", *args, **kwargs):
        handle = real_open(file, mode, *args, **kwargs)
        if str(file).endswith("requirements.txt") and "r" in mode:
            data = handle.read()
            handle.close()
            with real_open(file, "wb") as out:
                out.write(b"flask==2.0.0\n")
            return io.BytesIO(data) if "b" in mode else io.TextIOWrapper(
                io.BytesIO(data), encoding=kwargs.get("encoding") or args[1], errors="ignore")
        return handle

    monkeypatch.setattr(io, "open", open_then_rewrite)

    assert _parse_pip_pins(tmp_path) == [("flask", "2.0.0", "PyPI")]


_PYLOCK = (
    'lock-version = "1.0"\n'
    'created-by = "pip"\n'
    "\n"
    "[[packages]]\n"
    'name = "requests"\n'
    'version = "2.31.0"\n'
    "\n"
    "[[packages]]\n"
    'name = "Charset_Normalizer"\n'
    'version = "3.3.2"\n'
    'index = "https://pypi.org/simple/"\n'
    "\n"
    "[[packages]]\n"
    'name = "localpkg"\n'
    "[packages.directory]\n"
    'path = "."\n'
    "\n"
    "[[packages]]\n"
    'name = "vcspkg"\n'
    'version = "1.0.0"\n'
    "[packages.vcs]\n"
    'type = "git"\n'
    'url = "https://example.com/vcspkg.git"\n'
    "\n"
    "[[packages]]\n"
    'name = "internal"\n'
    'version = "9.9.9"\n'
    'index = "https://pypi.example.com/simple"\n'
    "\n"
    "[[packages]]\n"
    'name = "requests"\n'
    'version = "2.31.0"\n'
)


def test_parse_python_pins_reads_pylock_toml(tmp_path):
    from aletheore.vulnerabilities import _parse_python_pins

    (tmp_path / "pylock.toml").write_text(_PYLOCK)

    assert _parse_python_pins(tmp_path) == [
        ("requests", "2.31.0", "PyPI"),
        ("charset-normalizer", "3.3.2", "PyPI"),
    ]


def test_parse_python_pins_reads_a_named_pylock_file_and_merges_them(tmp_path):
    from aletheore.vulnerabilities import _parse_python_pins

    (tmp_path / "pylock.toml").write_text('[[packages]]\nname = "requests"\nversion = "2.31.0"\n')
    (tmp_path / "pylock.dev.toml").write_text(
        '[[packages]]\nname = "pytest"\nversion = "7.0.0"\n\n[[packages]]\nname = "requests"\nversion = "2.31.0"\n'
    )
    (tmp_path / "pylock.a.b.toml").write_text('[[packages]]\nname = "ignored"\nversion = "1.0.0"\n')

    assert _parse_python_pins(tmp_path) == [("requests", "2.31.0", "PyPI"), ("pytest", "7.0.0", "PyPI")]


def test_parse_python_pins_skips_a_pylock_it_cannot_parse(tmp_path):
    from aletheore.vulnerabilities import _parse_python_pins

    (tmp_path / "pylock.toml").write_text("this is [not toml")
    (tmp_path / "pylock.dev.toml").write_text('packages = "nope"\n')
    (tmp_path / "requirements.txt").write_text("flask==3.0.0\n")

    assert _parse_python_pins(tmp_path) == [("flask", "3.0.0", "PyPI")]


def test_a_native_lock_file_is_preferred_over_pylock_toml(tmp_path):
    from aletheore.vulnerabilities import _parse_python_pins

    (tmp_path / "uv.lock").write_text(
        '[[package]]\nname = "requests"\nversion = "2.32.3"\nsource = { registry = "https://pypi.org/simple" }\n'
    )
    (tmp_path / "pylock.toml").write_text('[[packages]]\nname = "flask"\nversion = "3.0.0"\n')

    assert _parse_python_pins(tmp_path) == [("requests", "2.32.3", "PyPI")]


@pytest.mark.parametrize("name", ["pylock.toml", "pylock.dev.toml"])
def test_a_folder_holding_only_a_pylock_file_is_a_manifest_folder(tmp_path, name):
    from aletheore.manifests import discover_manifests

    app = tmp_path / "app"
    app.mkdir()
    (app / name).write_text(_PYLOCK)
    (app / "pylock.a.b.toml").write_text(_PYLOCK)

    assert discover_manifests(tmp_path, [])["files"] == {"app": [name]}


def test_parse_python_pins_skips_a_pylock_archive_package(tmp_path):
    from aletheore.vulnerabilities import _parse_python_pins

    (tmp_path / "pylock.toml").write_text(
        "[[packages]]\n"
        'name = "forked"\n'
        'version = "1.0.0"\n'
        "[packages.archive]\n"
        'url = "https://example.com/forked-1.0.0.tar.gz"\n'
        "\n"
        "[[packages]]\n"
        'name = "requests"\n'
        'version = "2.31.0"\n'
        "[[packages.wheels]]\n"
        'url = "https://files.pythonhosted.org/requests-2.31.0-py3-none-any.whl"\n'
    )

    assert _parse_python_pins(tmp_path) == [("requests", "2.31.0", "PyPI")]


@pytest.mark.parametrize("ignored", ["pylock.dev.toml", "pylock.toml", "uv.lock"])
def test_an_ignored_lock_file_is_not_read_and_does_not_hide_requirements_txt(tmp_path, ignored):
    from aletheore.vulnerabilities import collect_pins

    (tmp_path / ".aletheore.json").write_text(json.dumps({"ignored_paths": [ignored]}))
    (tmp_path / "requirements.txt").write_text("requests==2.31.0\n")
    (tmp_path / ignored).write_text(
        '[[package]]\nname = "flask"\nversion = "3.0.0"\n' if ignored.endswith(".lock")
        else '[[packages]]\nname = "flask"\nversion = "3.0.0"\n'
    )

    assert collect_pins(tmp_path)[0] == [("requests", "2.31.0", "PyPI")]


def test_a_lock_file_that_is_not_ignored_is_still_read_by_collect_pins(tmp_path):
    from aletheore.vulnerabilities import collect_pins

    (tmp_path / ".aletheore.json").write_text(json.dumps({"ignored_paths": ["pylock.dev.toml"]}))
    (tmp_path / "requirements.txt").write_text("requests==2.31.0\n")
    (tmp_path / "pylock.toml").write_text('[[packages]]\nname = "flask"\nversion = "3.0.0"\n')
    (tmp_path / "pylock.dev.toml").write_text('[[packages]]\nname = "pytest"\nversion = "7.0.0"\n')

    assert collect_pins(tmp_path)[0] == [("flask", "3.0.0", "PyPI")]


def test_parse_pip_pins_reads_install_requires_and_extras_from_setup_cfg(tmp_path):
    from aletheore.vulnerabilities import _parse_pip_pins

    (tmp_path / "setup.cfg").write_text(
        "[metadata]\n"
        "name = demo\n"
        "\n"
        "[options]\n"
        "install_requires =\n"
        "    requests==2.31.0\n"
        "    # a comment\n"
        '    typing_extensions>=4.0; python_version < "3.10"\n'
        "\n"
        "[options.extras_require]\n"
        "test =\n"
        "    pytest==7.0.0\n"
        "docs = sphinx==7.2.0\n"
    )

    assert _parse_pip_pins(tmp_path) == [
        ("requests", "2.31.0", "PyPI"),
        ("typing-extensions", "4.0", "PyPI"),
        ("pytest", "7.0.0", "PyPI"),
        ("sphinx", "7.2.0", "PyPI"),
    ]


def test_parse_pip_pins_combines_setup_cfg_with_the_other_manifests(tmp_path):
    from aletheore.vulnerabilities import _parse_pip_pins

    (tmp_path / "requirements.txt").write_text("flask==3.0.0\n")
    (tmp_path / "setup.cfg").write_text("[options]\ninstall_requires = requests==2.31.0\n")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\ndependencies = ["click==8.1.7"]\n')

    assert _parse_pip_pins(tmp_path) == [
        ("flask", "3.0.0", "PyPI"),
        ("requests", "2.31.0", "PyPI"),
        ("click", "8.1.7", "PyPI"),
    ]


@pytest.mark.parametrize(
    "content",
    [
        "install_requires = requests==2.31.0\n",  # no section header
        "[options]\ninstall_requires = a==1\ninstall_requires = b==2\n",  # duplicate option
        "[options]\ninstall_requires = file: requirements.txt\n",
        "[options]\ninstall_requires = attr: demo.REQUIRES\n",
        "[metadata]\nname = demo\n",
    ],
)
def test_parse_pip_pins_skips_a_setup_cfg_without_a_readable_dependency_list(tmp_path, content):
    from aletheore.vulnerabilities import _parse_pip_pins

    (tmp_path / "setup.cfg").write_text(content)

    assert _parse_pip_pins(tmp_path) == []


def test_a_folder_holding_only_a_setup_cfg_is_a_manifest_folder(tmp_path):
    from aletheore.manifests import discover_manifests

    app = tmp_path / "app"
    app.mkdir()
    (app / "setup.cfg").write_text("[options]\ninstall_requires = requests==2.31.0\n")

    assert discover_manifests(tmp_path, [])["files"] == {"app": ["setup.cfg"]}


def test_an_unreadable_pylock_is_reported_not_swallowed(tmp_path, monkeypatch):
    from pathlib import Path

    from aletheore.vulnerabilities import _parse_python_pins

    (tmp_path / "pylock.toml").write_text("packages = []\n")
    real = Path.read_text

    def refuse(self, *args, **kwargs):
        if self.name == "pylock.toml":
            raise PermissionError("denied")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", refuse)
    with pytest.raises(PermissionError):
        _parse_python_pins(tmp_path, ["pylock.toml"])


def test_the_declared_pin_fallback_reads_only_discovered_files(tmp_path):
    from aletheore.vulnerabilities import _parse_python_pins

    (tmp_path / "requirements.txt").write_text("requests==2.19.0\n")
    (tmp_path / "setup.cfg").write_text("[options]\ninstall_requires = urllib3==1.24.1\n")
    (tmp_path / "pyproject.toml").write_text('[project]\ndependencies = ["jinja2==2.10"]\n')
    (tmp_path / "pylock.toml").write_text("packages = []\n")

    assert _parse_python_pins(tmp_path, ["pylock.toml"]) == []
    assert _parse_python_pins(tmp_path, ["pylock.toml", "setup.cfg"]) == [("urllib3", "1.24.1", "PyPI")]
    assert len(_parse_python_pins(tmp_path)) == 3
