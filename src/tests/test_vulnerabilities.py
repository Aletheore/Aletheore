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

    with patch.object(Path, "open", flaky_open):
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


def test_parse_gemfile_lock_pins_empty_when_no_gemfile_lock(tmp_path):
    from aletheore.vulnerabilities import _parse_gemfile_lock_pins

    repo = tmp_path / "repo"
    repo.mkdir()

    assert _parse_gemfile_lock_pins(repo) == []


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
        '<?xml version="1.0" encoding="utf-8"?>\\n'
        '<packages xmlns="urn:nuget:packages">\\n'
        '  <package id="Newtonsoft.Json" version="13.0.3" targetFramework="net472" />\\n'
        '  <package id="Serilog" version="4.0.1" />\\n'
        '  <package id="No.Version" targetFramework="net472" />\\n'
        '  <package version="1.2.3" />\\n'
        '  <package id="Serilog" version="4.0.1" />\\n'
        '</packages>\\n',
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
        '<packages><package id="Legacy.Package" version="1.0.0" /></packages>',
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


