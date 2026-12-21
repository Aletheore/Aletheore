import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from aletheore.dependency_inventory import check_dependency_inventory
from aletheore.licenses import _fetch_one_license
from aletheore.query import find_dependencies
from aletheore.vulnerabilities import _parse_npm_pins, _parse_python_pins, check_vulnerabilities


def _write(repo: Path, relative: str, text: str) -> None:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_inventory_maps_every_supported_language_to_its_package_ecosystem(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    # Python; JS and TS; Go; Rust; Java and Kotlin; Ruby; PHP; C and C++; C#; Swift.
    _write(repo, "python/uv.lock", '[[package]]\nname = "requests"\nversion = "2.32.3"\n')
    _write(repo, "javascript/package-lock.json", json.dumps({
        "lockfileVersion": 3,
        "packages": {"": {}, "node_modules/express": {"version": "4.21.2"}},
    }))
    _write(repo, "typescript/yarn.lock", '"lodash@^4.0.0":\n  version "4.17.21"\n')
    _write(repo, "go/go.mod", "module example.com/app\n\nrequire github.com/gin-gonic/gin v1.10.0\n")
    _write(repo, "rust/Cargo.lock", '[[package]]\nname = "serde"\nversion = "1.0.215"\n')
    _write(
        repo,
        "java/pom.xml",
        "<project><dependencies><dependency><groupId>org.example</groupId>"
        "<artifactId>lib</artifactId><version>1.2.3</version></dependency></dependencies></project>",
    )
    _write(repo, "kotlin/gradle.lockfile", "org.example:lib:1.2.3=compileClasspath\n")
    _write(repo, "ruby/Gemfile.lock", "GEM\n  specs:\n    rack (3.1.8)\n\nPLATFORMS\n  ruby\n")
    _write(repo, "php/composer.lock", json.dumps({
        "packages": [{"name": "vendor/package", "version": "1.2.3"}],
        "packages-dev": [],
    }))
    _write(repo, "c/vcpkg-lock.json", json.dumps({
        "version": 1,
        "dependencies": [{"name": "zlib", "version": "1.3.1", "port-version": 0}],
    }))
    _write(repo, "cpp/conan.lock", json.dumps({
        "version": "0.5", "requires": ["openssl/3.4.0#revision"], "build_requires": [],
    }))
    _write(repo, "csharp/packages.lock.json", json.dumps({
        "dependencies": {"net8.0": {"Newtonsoft.Json": {"resolved": "13.0.3"}}},
    }))
    _write(repo, "swift/Package.resolved", json.dumps({
        "version": 2,
        "pins": [{
            "identity": "swift-nio",
            "location": "https://github.com/apple/swift-nio.git",
            "state": {"version": "2.71.0"},
        }],
    }))
    _write(
        repo,
        "ios/Podfile.lock",
        "PODS:\n  - Alamofire (5.9.1)\nDEPENDENCIES:\n  - Alamofire\n",
    )

    result = check_dependency_inventory(repo)

    assert result["checked"] is True
    assert result["component_count"] == len(result["components"])
    assert {
        component["ecosystem"] for component in result["components"]
    } == {
        "PyPI", "npm", "Go", "crates.io", "Maven", "RubyGems", "Packagist",
        "vcpkg", "ConanCenter", "NuGet", "SwiftURL",
        "CocoaPods",
    }
    assert next(c for c in result["components"] if c["name"] == "requests")["manifests"] == ["python"]


def test_query_returns_dependency_inventory_and_handles_old_evidence():
    current = {"security": {"dependency_inventory": {"checked": True, "components": []}}}
    assert find_dependencies(current, None) == current["security"]["dependency_inventory"]

    old = {"security": {}}
    unavailable = find_dependencies(old, None)
    assert unavailable["checked"] is False
    assert unavailable["components"] == []


def test_python_lockfile_overrides_declared_ranges_and_includes_transitives(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\ndependencies = ["requests>=2.0"]\n', encoding="utf-8"
    )
    (tmp_path / "poetry.lock").write_text(
        '[[package]]\nname = "requests"\nversion = "2.32.3"\n'
        '[[package]]\nname = "urllib3"\nversion = "2.2.3"\n',
        encoding="utf-8",
    )

    assert set(_parse_python_pins(tmp_path)) == {
        ("requests", "2.32.3", "PyPI"),
        ("urllib3", "2.2.3", "PyPI"),
    }


def test_javascript_lockfile_adapters_cover_pnpm_bun_and_scoped_packages(tmp_path):
    pnpm_repo = tmp_path / "pnpm"
    pnpm_repo.mkdir()
    (pnpm_repo / "pnpm-lock.yaml").write_text(
        "lockfileVersion: '9.0'\n"
        "packages:\n"
        "  lodash@4.17.21:\n"
        "    resolution: {integrity: sha512-example}\n"
        "  '@scope/pkg@2.3.4':\n"
        "    resolution: {integrity: sha512-example}\n",
        encoding="utf-8",
    )
    assert set(_parse_npm_pins(pnpm_repo)) == {
        ("lodash", "4.17.21", "npm"),
        ("@scope/pkg", "2.3.4", "npm"),
    }

    bun_repo = tmp_path / "bun"
    bun_repo.mkdir()
    (bun_repo / "bun.lock").write_text(json.dumps({
        "lockfileVersion": 1,
        "packages": {"@scope/pkg": ["@scope/pkg@3.4.5", "", {}]},
    }), encoding="utf-8")
    assert _parse_npm_pins(bun_repo) == [("@scope/pkg", "3.4.5", "npm")]

    shrinkwrap_repo = tmp_path / "shrinkwrap"
    shrinkwrap_repo.mkdir()
    (shrinkwrap_repo / "npm-shrinkwrap.json").write_text(json.dumps({
        "lockfileVersion": 3,
        "packages": {"": {}, "node_modules/left-pad": {"version": "1.3.0"}},
    }), encoding="utf-8")
    assert _parse_npm_pins(shrinkwrap_repo) == [("left-pad", "1.3.0", "npm")]


def test_pdm_and_nuget_restore_formats_are_inventoried(tmp_path):
    pdm_repo = tmp_path / "pdm"
    pdm_repo.mkdir()
    _write(pdm_repo, "pdm.lock", '[[package]]\nname = "httpx"\nversion = "0.27.2"\n')
    assert ("httpx", "0.27.2", "PyPI") in _parse_python_pins(pdm_repo)

    nuget_repo = tmp_path / "nuget"
    nuget_repo.mkdir()
    _write(nuget_repo, "packages.config", '<packages><package id="Newtonsoft.Json" version="13.0.3" /></packages>')
    assert any(c["name"] == "Newtonsoft.Json" for c in check_dependency_inventory(nuget_repo)["components"])

    assets_repo = tmp_path / "assets"
    assets_repo.mkdir()
    _write(assets_repo, "project.assets.json", json.dumps({
        "libraries": {"Newtonsoft.Json/13.0.3": {"type": "package"}},
    }))
    assert any(c["version"] == "13.0.3" for c in check_dependency_inventory(assets_repo)["components"])


def test_cpp_osv_ecosystems_and_unknown_license_metadata_are_explicit(tmp_path):
    (tmp_path / "vcpkg-lock.json").write_text(json.dumps({
        "version": 1,
        "dependencies": [{"name": "zlib", "version": "1.3.1", "port-version": 0}],
    }), encoding="utf-8")
    (tmp_path / "conan.lock").write_text(json.dumps({
        "version": "0.5",
        "requires": ["openssl/3.4.0#revision"],
        "build_requires": [],
    }), encoding="utf-8")
    response = MagicMock()
    response.read.return_value = b'{"results": [{}, {}]}'
    response.__enter__.return_value = response
    response.__exit__.return_value = False

    with patch("aletheore.vulnerabilities.urllib.request.urlopen", return_value=response) as request:
        result = check_vulnerabilities(
            tmp_path,
            cache_path=tmp_path / "cache.json",
        )

    assert result["checked"] is True
    assert check_dependency_inventory(tmp_path)["component_count"] == 2
    queries = json.loads(request.call_args[0][0].data)["queries"]
    assert {"package": {"name": "zlib", "ecosystem": "vcpkg"}, "version": "1.3.1"} in queries
    assert {
        "package": {"name": "openssl", "ecosystem": "ConanCenter"},
        "version": "3.4.0",
    } in queries
    assert _fetch_one_license(("zlib", "1.3.1", "vcpkg"), timeout=1) is None
