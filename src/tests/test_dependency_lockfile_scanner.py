import json

import pytest

from aletheore.static_analysis.dependency_lockfile_scanner import check_dependency_lockfiles


@pytest.mark.parametrize(
    ("manifest", "contents", "expected_lock", "lock_contents"),
    [
        ("package.json", '{"dependencies":{"left-pad":"^1.0"}}', "package-lock.json", "{}"),
        ("Cargo.toml", '[dependencies]\nserde = "1.0"\n', "Cargo.lock", "version = 3\n"),
        ("go.mod", "module example\nrequire example.com/lib v1.2.3\n", "go.sum", "example.com/lib v1.2.3 h1:x\n"),
        ("Gemfile", "gem 'rails'\n", "Gemfile.lock", "GEM\n"),
        ("composer.json", '{"require":{"vendor/lib":"^1.0"}}', "composer.lock", "{}"),
        ("Package.swift", 'let package = Package(dependencies: [.package(url: "x", from: "1.0.0")])', "Package.resolved", "{}"),
        ("App.csproj", '<Project><ItemGroup><PackageReference Include="Example" Version="1.0" /></ItemGroup></Project>', "packages.lock.json", "{}"),
        ("pyproject.toml", '[tool.poetry.dependencies]\nrequests = "^2.0"\n', "poetry.lock", ""),
        ("Pipfile", '[packages]\nrequests = "*"\n', "Pipfile.lock", '{"default":{}}'),
        ("pubspec.yaml", 'name: sample\ndependencies:\n  http: ^1.0.0\n', "pubspec.lock", "packages: {}\n"),
        ("mix.exs", 'defp deps do\n  [{:phoenix, "~> 1.7"}]\nend\n', "mix.lock", "%{}\n"),
        ("Podfile", "target 'App' do\n  pod 'Alamofire', '~> 5.0'\nend\n", "Podfile.lock", "PODS: []\n"),
        ("vcpkg.json", '{"name":"sample","version-string":"1","dependencies":["fmt"]}', "vcpkg-lock.json", '{"version":1,"dependencies":[{"name":"fmt","version":"10.1.1"}]}'),
        ("conanfile.txt", "[requires]\nfmt/10.1.1\n", "conan.lock", '{"version":"0.5","requires":[]}'),
        ("conanfile.py", 'requires = ["fmt/10.1.1"]\n', "conan.lock", '{"version":"0.5","requires":[]}'),
        ("deno.jsonc", '{\n  // registry dependencies are locked by Deno\n  "imports": {"@std/assert": "jsr:@std/assert@^1"},\n}\n', "deno.lock", '{"version":"5","specifiers":{},"jsr":{},"npm":{}}'),
        (
            "conanfile.py",
            'from conan import ConanFile\nclass Sample(ConanFile):\n'
            '    def requirements(self):\n        self.requires("fmt/10.1.1")\n',
            "conan.lock", '{"version":"0.5","requires":[]}',
        ),
    ],
)
def test_reports_declared_dependencies_without_lockfile_and_accepts_lockfile(
    tmp_path, manifest, contents, expected_lock, lock_contents
):
    (tmp_path / manifest).write_text(contents)
    result = check_dependency_lockfiles(tmp_path)

    assert result["checked"] is True
    assert len(result["findings"]) == 1
    finding = result["findings"][0]
    assert finding["rule_id"] == "missing-dependency-lockfile"
    assert finding["path"] == manifest
    assert expected_lock in finding["message"]

    (tmp_path / expected_lock).write_text(lock_contents)
    assert not any(
        item["rule_id"] == "missing-dependency-lockfile"
        for item in check_dependency_lockfiles(tmp_path)["findings"]
    )


def test_workspace_lockfile_covers_nested_npm_package(tmp_path):
    app = tmp_path / "apps" / "web"
    app.mkdir(parents=True)
    (tmp_path / "package-lock.json").write_text("{}")
    (app / "package.json").write_text(json.dumps({"dependencies": {"react": "^18.0"}}))

    assert check_dependency_lockfiles(tmp_path)["findings"] == []


def test_checks_every_manifest_in_a_mixed_language_directory(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies":{"react":"^18"}}')
    (tmp_path / "Cargo.toml").write_text('[dependencies]\nserde = "^1"\n')

    findings = check_dependency_lockfiles(tmp_path)["findings"]
    assert {finding["path"] for finding in findings} == {"package.json", "Cargo.toml"}


def test_cargo_workspace_dependencies_require_workspace_lockfile(tmp_path):
    (tmp_path / "Cargo.toml").write_text('[workspace.dependencies]\nserde = "1.0"\n')

    finding, = check_dependency_lockfiles(tmp_path)["findings"]
    assert finding["path"] == "Cargo.toml"
    assert "Cargo.lock" in finding["message"]


def test_empty_manifest_does_not_require_a_lockfile(tmp_path):
    (tmp_path / "package.json").write_text('{"name":"empty-project"}')
    (tmp_path / "Cargo.toml").write_text('[package]\nname="empty"\nversion="0.1.0"\n')
    (tmp_path / "vcpkg.json").write_text('{"name":"sample","version-string":"1","dependencies":[]}')
    (tmp_path / "conanfile.txt").write_text("[generators]\nCMakeDeps\n")
    (tmp_path / "conanfile.py").write_text(
        'name = "sample"\nclass Sample:\n    def unrelated(self):\n        self.requires("fmt/10.1.1")\n'
    )
    (tmp_path / "pom.xml").write_text(
        '<project><dependencies><dependency><groupId>org.example</groupId>'
        '<artifactId>lib</artifactId><version>1.0.0</version></dependency></dependencies></project>'
    )

    assert check_dependency_lockfiles(tmp_path)["findings"] == []


@pytest.mark.parametrize(
    "manifest_contents",
    [
        '{"imports":{"local":"./src/local.ts"}}',
        '{"imports":{"local":"../shared/mod.ts"}}',
        '{"imports":{"pkg":"npm:pkg@1"},"lock":false}',
    ],
)
def test_deno_local_or_explicitly_unlocked_imports_do_not_require_deno_lock(tmp_path, manifest_contents):
    (tmp_path / "deno.json").write_text(manifest_contents)

    findings = check_dependency_lockfiles(tmp_path)["findings"]
    assert not any(item["rule_id"] == "missing-dependency-lockfile" for item in findings)
    if '"lock":false' in manifest_contents:
        assert [item["rule_id"] for item in findings] == ["dependency-lockfile-disabled"]
    else:
        assert findings == []


def test_deno_custom_lock_path_is_respected_and_unsafe_path_is_not_followed(tmp_path):
    (tmp_path / "deno.json").write_text(
        '{"imports":{"pkg":"npm:pkg@1"},"lock":{"path":"config/deno.lock"}}'
    )
    finding, = check_dependency_lockfiles(tmp_path)["findings"]
    assert finding["rule_id"] == "missing-dependency-lockfile"
    assert "config/deno.lock" in finding["message"]

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "deno.lock").write_text('{"version":"5"}')
    assert not any(
        item["rule_id"] == "missing-dependency-lockfile"
        for item in check_dependency_lockfiles(tmp_path)["findings"]
    )

    (tmp_path / "deno.json").write_text(
        '{"imports":{"pkg":"npm:pkg@1"},"lock":{"path":"../outside/deno.lock"}}'
    )
    finding, = check_dependency_lockfiles(tmp_path)["findings"]
    assert "deno.lock" in finding["message"]


def test_maven_lockfile_is_required_only_when_the_lock_plugin_is_configured(tmp_path):
    pom = '<project><dependencies><dependency><groupId>org.example</groupId><artifactId>lib</artifactId><version>1.0</version></dependency></dependencies></project>'
    (tmp_path / "pom.xml").write_text(pom)
    assert check_dependency_lockfiles(tmp_path)["findings"] == []

    (tmp_path / "pom.xml").write_text(
        '<project><build><plugins><plugin><groupId>io.github.chains-project</groupId>'
        '<artifactId>maven-lockfile</artifactId></plugin></plugins></build>' + pom[len("<project>"):]
    )
    finding, = check_dependency_lockfiles(tmp_path)["findings"]
    assert finding["rule_id"] == "missing-dependency-lockfile"
    assert finding["path"] == "pom.xml"
    assert "lockfile.json" in finding["message"]

    (tmp_path / "lockfile.json").write_text(json.dumps({
        "lockFileVersion": 2,
        "dependencies": [{
            "artifact": "pkg:maven/org.example/lib@1.0",
            "selectedVersion": "1.0",
            "included": True,
            "children": [],
        }],
        "artifacts": {
            "pkg:maven/org.example/lib@1.0": {
                "groupId": "org.example", "artifactId": "lib", "version": "1.0",
            },
        },
    }))
    assert not any(
        item["rule_id"] == "missing-dependency-lockfile"
        for item in check_dependency_lockfiles(tmp_path)["findings"]
    )


def test_maven_lockfile_supports_custom_names_and_only_counts_included_resolutions(tmp_path):
    (tmp_path / "pom.xml").write_text(
        '<project><build><plugins><plugin><groupId>io.github.chains-project</groupId>'
        '<artifactId>maven-lockfile</artifactId><configuration>'
        '<lockfileName>maven-deps.json</lockfileName></configuration>'
        '</plugin></plugins></build></project>'
    )
    lock = {
        "lockFileVersion": 2,
        "dependencies": [{
            "artifact": "pkg:maven/org.example/lib@1.0",
            "selectedVersion": "1.0",
            "included": True,
            "children": [{
                "artifact": "pkg:maven/org.example/lib@2.0",
                "selectedVersion": "2.0",
                "included": False,
                "children": [],
            }],
        }],
        "artifacts": {
            "pkg:maven/org.example/lib@1.0": {
                "groupId": "org.example", "artifactId": "lib", "version": "1.0",
            },
            "pkg:maven/org.example/lib@2.0": {
                "groupId": "org.example", "artifactId": "lib", "version": "2.0",
            },
        },
    }
    (tmp_path / "maven-deps.json").write_text(json.dumps(lock))

    from aletheore.static_analysis.dependency_lockfile_scanner import _lockfile_versions

    versions, = _lockfile_versions(tmp_path, ["pom.xml", "maven-deps.json"])
    assert versions[1] == {"org.example:lib": {"1.0"}}
    assert not any(
        item["rule_id"] == "duplicate-dependency-major-versions"
        for item in check_dependency_lockfiles(tmp_path)["findings"]
    )

    lock["dependencies"][0]["children"][0]["included"] = True
    (tmp_path / "maven-deps.json").write_text(json.dumps(lock))
    versions, = _lockfile_versions(tmp_path, ["pom.xml", "maven-deps.json"])
    assert versions[1] == {"org.example:lib": {"1.0", "2.0"}}


def test_maven_lockfile_is_required_per_module(tmp_path):
    pom = (
        '<project><build><plugins><plugin><groupId>io.github.chains-project</groupId>'
        '<artifactId>maven-lockfile</artifactId></plugin></plugins></build></project>'
    )
    (tmp_path / "pom.xml").write_text(pom)
    (tmp_path / "lockfile.json").write_text('{"lockFileVersion":2,"dependencies":[],"artifacts":{}}')
    child = tmp_path / "module"
    child.mkdir()
    (child / "pom.xml").write_text(pom)

    finding, = [
        item for item in check_dependency_lockfiles(tmp_path)["findings"]
        if item["rule_id"] == "missing-dependency-lockfile"
    ]
    assert finding["path"] == "module/pom.xml"

    (child / "lockfile.json").write_text('{"lockFileVersion":2,"dependencies":[],"artifacts":{}}')
    assert not any(
        item["rule_id"] == "missing-dependency-lockfile"
        for item in check_dependency_lockfiles(tmp_path)["findings"]
    )


def test_large_json_manifest_is_scanned_past_two_megabytes(tmp_path):
    (tmp_path / "package.json").write_text(
        '{"name":"sample","padding":"' + ("x" * (2 * 1024 * 1024)) + '","dependencies":{"late-package":"1.0"}}',
        encoding="utf-8",
    )
    findings = check_dependency_lockfiles(tmp_path)["findings"]
    assert any(
        item["rule_id"] == "missing-dependency-lockfile" and item["path"] == "package.json"
        for item in findings
    )


def test_gradle_requires_lockfile_only_when_dependency_locking_is_enabled(tmp_path):
    (tmp_path / "build.gradle").write_text(
        'dependencies { implementation "org.example:lib:1.0" }\n'
        "dependencyLocking { lockAllConfigurations() }\n"
    )

    finding, = check_dependency_lockfiles(tmp_path)["findings"]
    assert finding["path"] == "build.gradle"
    assert "gradle.lockfile" in finding["message"]


@pytest.mark.parametrize(
    ("manifest", "manifest_contents", "lockfile", "lock_contents", "expected_name"),
    [
        (
            "package.json",
            '{"dependencies":{"left-pad":"^1.3.0"}}',
            "package-lock.json",
            '{"lockfileVersion":3,"packages":{"":{"dependencies":{"left-pad":"~1.3.0"}},"node_modules/left-pad":{"version":"1.3.0"}}}',
            "left-pad",
        ),
        (
            "requirements.txt",
            "requests==2.31.0\n",
            "requirements.lock",
            "requests==2.32.0\n",
            "requests",
        ),
        (
            "Cargo.toml",
            '[dependencies]\nserde = { version = "=1.2.3" }\n',
            "Cargo.lock",
            '[[package]]\nname = "serde"\nversion = "1.2.4"\n',
            "serde",
        ),
        (
            "go.mod",
            "module example\nrequire example.com/lib v1.2.3\n",
            "go.sum",
            "example.com/lib v1.2.4 h1:bad\n",
            "example.com/lib@v1.2.3",
        ),
    ],
)
def test_reports_manifest_lockfile_disagreements(tmp_path, manifest, manifest_contents, lockfile, lock_contents, expected_name):
    (tmp_path / manifest).write_text(manifest_contents)
    (tmp_path / lockfile).write_text(lock_contents)

    findings = check_dependency_lockfiles(tmp_path)["findings"]
    out_of_sync, = [finding for finding in findings if finding["rule_id"] == "dependency-lockfile-out-of-sync"]
    assert expected_name in out_of_sync["message"]
    assert out_of_sync["path"] == manifest


def test_matching_exact_dependencies_have_no_consistency_finding(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies":{"left-pad":"1.3.0"}}')
    (tmp_path / "package-lock.json").write_text(
        '{"lockfileVersion":3,"packages":{"":{"dependencies":{"left-pad":"1.3.0"}},"node_modules/left-pad":{"version":"1.3.0"}}}'
    )
    (tmp_path / "requirements.txt").write_text("requests==2.31.0\n")
    (tmp_path / "requirements.lock").write_text("requests==2.31.0\n")
    (tmp_path / "Cargo.toml").write_text('[dependencies]\nserde = { version = "=1.2.3" }\n')
    (tmp_path / "Cargo.lock").write_text('[[package]]\nname = "serde"\nversion = "1.2.3"\n')
    (tmp_path / "go.mod").write_text("module example\nrequire example.com/lib v1.2.3\nrequire github.com/Azure/sdk v1.2.3\n")
    (tmp_path / "go.sum").write_text(
        "example.com/lib v1.2.3 h1:good\ngithub.com/!azure/sdk v1.2.3 h1:escaped\n"
    )

    assert not any(
        finding["rule_id"] == "dependency-lockfile-out-of-sync"
        for finding in check_dependency_lockfiles(tmp_path)["findings"]
    )


def test_oversized_manifest_is_scanned_without_byte_budget(tmp_path):
    (tmp_path / "package.json").write_text(
        '{"dependencies":{"x":"1"},"padding":"' + ("x" * (2 * 1024 * 1024)) + '"}'
    )

    assert any(
        finding["rule_id"] == "missing-dependency-lockfile"
        for finding in check_dependency_lockfiles(tmp_path)["findings"]
    )


@pytest.mark.parametrize(
    ("lockfile", "contents"),
    [
        (
            "package-lock.json",
            '{"lockfileVersion":3,"packages":{"node_modules/example":{"version":"1.2.0"},"node_modules/parent/node_modules/example":{"version":"2.0.0"}}}',
        ),
        (
            "Cargo.lock",
            '[[package]]\nname="example"\nversion="1.2.0"\n\n[[package]]\nname="example"\nversion="2.0.0"\n',
        ),
        (
            "poetry.lock",
            '[[package]]\nname="example"\nversion="1.2.0"\n\n[[package]]\nname="example"\nversion="2.0.0"\n',
        ),
        (
            "composer.lock",
            '{"packages":[{"name":"vendor/example","version":"1.2.0"},{"name":"vendor/example","version":"2.0.0"}]}',
        ),
        (
            "Package.resolved",
            '{"pins":[{"identity":"example","state":{"version":"1.2.0"}},{"identity":"example","state":{"version":"2.0.0"}}]}',
        ),
        (
            "packages.lock.json",
            '{"dependencies":{"net8.0":{"Example":{"resolved":"1.2.0"}},"net9.0":{"Example":{"resolved":"2.0.0"}}}}',
        ),
        ("gradle.lockfile", "org.example:example:1.2.0=compileClasspath\norg.other:example:2.0.0=runtimeClasspath\n"),
        ("Gemfile.lock", "GEM\n  specs:\n    example (1.2.0)\n    example (2.0.0)\n\nPLATFORMS\n  ruby\n"),
        ("Pipfile.lock", '{"default":{"example":{"version":"==1.2.0"},"example2":{"version":"==1.2.0"}},"develop":{"example":{"version":"==2.0.0"}}}'),
    ],
)
def test_reports_multiple_major_versions_in_lockfiles(tmp_path, lockfile, contents):
    (tmp_path / lockfile).write_text(contents)

    findings = check_dependency_lockfiles(tmp_path)["findings"]
    finding, = [item for item in findings if item["rule_id"] == "duplicate-dependency-major-versions"]
    assert finding["path"] == lockfile
    assert "example" in finding["message"]
    assert "multiple major versions" in finding["message"]


def test_same_major_versions_in_lockfile_are_not_flagged(tmp_path):
    (tmp_path / "Cargo.lock").write_text(
        '[[package]]\nname="example"\nversion="1.2.0"\n\n[[package]]\nname="example"\nversion="1.9.0"\n'
    )

    assert not any(
        item["rule_id"] == "duplicate-dependency-major-versions"
        for item in check_dependency_lockfiles(tmp_path)["findings"]
    )


@pytest.mark.parametrize(
    ("lockfile", "contents"),
    [
        ("Pipfile.lock", '{"default":{"example":{"version":"==1.2.0"}},"develop":{"example":{"version":"==2.0.0"}}}'),
    ],
)
def test_pipfile_lock_reports_duplicate_major_versions(tmp_path, lockfile, contents):
    (tmp_path / lockfile).write_text(contents)

    findings = check_dependency_lockfiles(tmp_path)["findings"]
    finding, = [item for item in findings if item["rule_id"] == "duplicate-dependency-major-versions"]
    assert finding["path"] == lockfile
    assert "multiple major versions" in finding["message"]


@pytest.mark.parametrize(
    ("lockfile", "contents", "expected"),
    [
        ("pubspec.lock", 'packages:\n  http:\n    version: "1.2.0"\n', ("http", "1.2.0")),
        ("mix.lock", '"phoenix": {:hex, :phoenix, "1.7.10", [], [], "hexpm", "sha256-x", [:mix]}\n', ("phoenix", "1.7.10")),
        ("Podfile.lock", 'PODS:\n  - Alamofire (5.9.0)\n', ("alamofire", "5.9.0")),
    ],
)
def test_new_ecosystem_lockfiles_extract_resolved_package_versions(tmp_path, lockfile, contents, expected):
    from aletheore.static_analysis.dependency_lockfile_scanner import _lockfile_versions

    path = tmp_path / lockfile
    path.write_text(contents)
    versions, = _lockfile_versions(tmp_path, [lockfile])
    assert versions[1].get(expected[0]) == {expected[1]}


@pytest.mark.parametrize(
    ("manifest", "manifest_contents", "lockfile", "out_of_sync", "missing_package", "in_sync", "range_manifest"),
    [
        (
            "Pipfile", '[packages]\nrequests = "==2.31.0"\n', "Pipfile.lock",
            '{"default":{"requests":{"version":"==2.32.0"}},"develop":{}}',
            '{"default":{},"develop":{}}',
            '{"default":{"requests":{"version":"==2.31.0"}},"develop":{}}',
            '[packages]\nrequests = ">=2.0"\n',
        ),
        (
            "pubspec.yaml", 'name: demo\ndependencies:\n  http: 1.2.3\n', "pubspec.lock",
            'packages:\n  http:\n    version: "1.2.4"\n',
            'packages: {}\n',
            'packages:\n  http:\n    version: "1.2.3"\n',
            'name: demo\ndependencies:\n  http: ^1.2.3\n',
        ),
        (
            "Podfile", "target 'App' do\n  pod 'Alamofire', '5.9.0'\nend\n", "Podfile.lock",
            'PODS:\n  - Alamofire (5.8.0)\n',
            'PODS: []\n',
            'PODS:\n  - Alamofire (5.9.0)\n',
            "target 'App' do\n  pod 'Alamofire', '~> 5.9'\nend\n",
        ),
        (
            "mix.exs", 'defp deps do\n  [{:phoenix, "1.7.10"}]\nend\n', "mix.lock",
            '"phoenix": {:hex, :phoenix, "1.7.9", [], [], "hexpm", "sha256-x", [:mix]}\n',
            '%{}\n',
            '"phoenix": {:hex, :phoenix, "1.7.10", [], [], "hexpm", "sha256-x", [:mix]}\n',
            'defp deps do\n  [{:phoenix, "~> 1.7"}]\nend\n',
        ),
    ],
)
def test_new_ecosystem_manifests_compare_exact_versions_to_lockfiles(
    tmp_path, manifest, manifest_contents, lockfile, out_of_sync, missing_package, in_sync, range_manifest
):
    (tmp_path / manifest).write_text(manifest_contents)
    (tmp_path / lockfile).write_text(out_of_sync)

    findings = check_dependency_lockfiles(tmp_path)["findings"]
    mismatch, = [item for item in findings if item["rule_id"] == "dependency-lockfile-out-of-sync"]
    assert mismatch["path"] == manifest
    assert "disagree" in mismatch["message"]

    (tmp_path / lockfile).write_text(missing_package)
    missing, = [
        item for item in check_dependency_lockfiles(tmp_path)["findings"]
        if item["rule_id"] == "dependency-lockfile-out-of-sync"
    ]
    assert missing["path"] == manifest

    (tmp_path / lockfile).write_text(in_sync)
    assert not any(
        item["rule_id"] == "dependency-lockfile-out-of-sync"
        for item in check_dependency_lockfiles(tmp_path)["findings"]
    )

    (tmp_path / manifest).write_text(range_manifest)
    (tmp_path / lockfile).write_text(in_sync)
    assert not any(
        item["rule_id"] == "dependency-lockfile-out-of-sync"
        for item in check_dependency_lockfiles(tmp_path)["findings"]
    )


def test_reports_npm_name_typo_as_review_hint_and_keeps_exact_and_scoped_names(tmp_path):
    (tmp_path / "package.json").write_text(
        json.dumps({"dependencies": {"lodahs": "^4.0.0", "lodash": "^4.0.0", "@types/node": "^22.0.0"}})
    )

    findings = [
        item for item in check_dependency_lockfiles(tmp_path)["findings"]
        if item["rule_id"] == "dependency-name-near-popular-package"
    ]

    assert len(findings) == 1
    finding = findings[0]
    assert finding["path"] == "package.json"
    assert finding["line"] == 1
    assert finding["hint"] is True
    assert "lodahs" in finding["message"] and "lodash" in finding["message"]


def test_reports_python_name_typos_from_requirements_and_pyproject_but_not_exact_names(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        "requsets==2.31.0\nrequests==2.31.0\nrequest==2.0.0\n"
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\ndependencies = ["djangoo>=4", "django>=4"]\n'
    )

    findings = [
        item for item in check_dependency_lockfiles(tmp_path)["findings"]
        if item["rule_id"] == "dependency-name-near-popular-package"
    ]

    assert {(item["path"], item["message"].split(" is one edit", 1)[0]) for item in findings} == {
        ("requirements.txt", "Dependency 'requsets'"),
        ("pyproject.toml", "Dependency 'djangoo'"),
    }
    assert all(item["hint"] is True for item in findings)


def test_one_edit_match_recognizes_transposition_but_not_two_edits():
    from aletheore.static_analysis.dependency_lockfile_scanner import _one_edit_apart

    assert _one_edit_apart("requests", "requsets")
    assert _one_edit_apart("lodash", "lodahs")
    assert not _one_edit_apart("requests", "reqxxsts")


def test_reports_public_npm_collision_only_for_private_scope(monkeypatch, tmp_path):
    import io

    from aletheore.static_analysis import dependency_lockfile_scanner as scanner

    scanner._public_registry_exists.cache_clear()
    monkeypatch.setenv(scanner.DEPENDENCY_CONFUSION_ENV, "1")
    (tmp_path / ".npmrc").write_text("@acme:registry=https://npm.acme.example/\n")
    (tmp_path / "package.json").write_text(json.dumps({
        "dependencies": {"@acme/auth": "^1.0", "@elsewhere/auth": "^1.0"},
    }))

    def public_package(request, **_kwargs):
        assert request.full_url == "https://registry.npmjs.org/@acme%2Fauth"
        return io.BytesIO(b'{"name":"@acme/auth"}')

    monkeypatch.setattr(scanner.urllib.request, "urlopen", public_package)
    findings = [
        item for item in check_dependency_lockfiles(tmp_path)["findings"]
        if item["rule_id"] == "dependency-confusion-public-name-collision"
    ]

    assert len(findings) == 1
    assert "@acme/auth" in findings[0]["message"]
    assert findings[0]["hint"] is True


def test_reports_public_pypi_collision_for_project_prefixed_private_dependency(monkeypatch, tmp_path):
    import io

    from aletheore.static_analysis import dependency_lockfile_scanner as scanner

    scanner._public_registry_exists.cache_clear()
    monkeypatch.setenv(scanner.DEPENDENCY_CONFUSION_ENV, "1")
    (tmp_path / "pip.conf").write_text("[global]\nindex-url = https://packages.acme.example/simple\n")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "acme-service"\ndependencies = ["acme-auth>=1", "requests>=2"]\n'
    )

    def public_package(request, **_kwargs):
        assert request.full_url == "https://pypi.org/pypi/acme-auth/json"
        return io.BytesIO(b'{"info":{"name":"acme-auth"}}')

    monkeypatch.setattr(scanner.urllib.request, "urlopen", public_package)
    findings = [
        item for item in check_dependency_lockfiles(tmp_path)["findings"]
        if item["rule_id"] == "dependency-confusion-public-name-collision"
    ]

    assert len(findings) == 1
    assert "acme-auth" in findings[0]["message"]


def test_public_registry_failure_is_reported_as_incomplete_coverage(monkeypatch, tmp_path):
    from aletheore.static_analysis import dependency_lockfile_scanner as scanner

    scanner._public_registry_exists.cache_clear()
    monkeypatch.setenv(scanner.DEPENDENCY_CONFUSION_ENV, "1")
    (tmp_path / ".npmrc").write_text("@acme:registry=https://npm.acme.example/\n")
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"@acme/auth": "1.0"}}))
    monkeypatch.setattr(scanner.urllib.request, "urlopen", lambda *_args, **_kwargs: (_ for _ in ()).throw(TimeoutError()))

    result = check_dependency_lockfiles(tmp_path)

    assert not any(item["rule_id"] == "dependency-confusion-public-name-collision" for item in result["findings"])
    assert "could not verify 1 candidate" in result["note"]


def test_public_registry_lookups_have_a_repo_wide_candidate_cap(monkeypatch, tmp_path):
    import io

    from aletheore.static_analysis import dependency_lockfile_scanner as scanner

    scanner._public_registry_exists.cache_clear()
    monkeypatch.setenv(scanner.DEPENDENCY_CONFUSION_ENV, "1")
    monkeypatch.setattr(scanner, "_PUBLIC_REGISTRY_MAX_NAMES", 1)
    (tmp_path / "pip.conf").write_text("[global]\nindex-url = https://packages.acme.example/simple\n")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "acme-service"\ndependencies = ["acme-auth>=1", "acme-data>=1"]\n'
    )
    requests = []

    def public_package(request, **_kwargs):
        requests.append(request.full_url)
        return io.BytesIO(b'{"info":{}}')

    monkeypatch.setattr(scanner.urllib.request, "urlopen", public_package)
    result = check_dependency_lockfiles(tmp_path)

    assert len(requests) == 1
    assert "capped at 1 names" in result["note"]


def test_dependency_confusion_lookups_are_off_unless_opted_in(monkeypatch, tmp_path):
    from aletheore.static_analysis import dependency_lockfile_scanner as scanner

    scanner._public_registry_exists.cache_clear()
    monkeypatch.delenv(scanner.DEPENDENCY_CONFUSION_ENV, raising=False)
    (tmp_path / ".npmrc").write_text("@acme:registry=https://npm.acme.example/\n")
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"@acme/auth": "^1.0"}}))

    def no_network(*_args, **_kwargs):
        raise AssertionError("a private package name was sent to a public registry without opt-in")

    monkeypatch.setattr(scanner.urllib.request, "urlopen", no_network)
    result = check_dependency_lockfiles(tmp_path)

    assert not any(item["rule_id"] == "dependency-confusion-public-name-collision" for item in result["findings"])
    assert any(scanner.DEPENDENCY_CONFUSION_ENV in reason for reason in result["tools_skipped"])
