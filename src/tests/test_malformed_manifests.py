"""A manifest that parses but does not hold the expected shape declares nothing. It must not stop the scan."""

import json

import pytest

from aletheore.dead_code import _python_console_script_entry_points
from aletheore.licenses import detect_repo_license
from aletheore.scanner.detect import detect_ai_usage, detect_frameworks, detect_infrastructure, detect_monorepo
from aletheore.vulnerabilities import collect_pins

_JSON_SECTIONS = {
    "package.json": ("dependencies", "devDependencies", "workspaces", "license"),
    "package-lock.json": ("packages", "dependencies"),
    "composer.json": ("require", "require-dev", "license"),
    "composer.lock": ("packages", "packages-dev"),
    "Package.resolved": ("pins", "object"),
    "packages.lock.json": ("dependencies",),
}
_WRONG_VALUES = (
    None, 3, "models", [1], [None], ["x"], [{"name": 3, "version": 3}], [{"location": 3, "state": 3}],
    [{"location": "https://github.com/a/b", "state": {"version": 3}}],
    {"a": None}, {"a": 3}, {"a": [1]}, {"a": {"b": 3}}, {"a": {"b": {"resolved": 3}}}, {"pins": 3},
    {"node_modules/a": 3}, {"node_modules/a": {"name": 3, "version": 3}},
)
_JSON_CASES = [
    (name, json.dumps(document))
    for name, sections in _JSON_SECTIONS.items()
    for document in ([], "x", 3, None, *({section: value} for section in sections for value in _WRONG_VALUES))
]
_TOML_CASES = [
    ("pyproject.toml", body)
    for body in (
        'project = "x"', 'tool = "x"', "dependency-groups = 3",
        "[project]\ndependencies = [1]", "[project]\ndependencies = 3", '[project]\ndependencies = "abc"',
        '[tool]\npoetry = "x"', '[tool]\nuv = "x"',
        '[tool.poetry]\ndependencies = "x"', '[tool.poetry]\ndependencies = ["x"]',
        '[tool.poetry]\ndev-dependencies = "x"', '[tool.poetry]\ngroup = "x"',
    )
] + [
    ("Cargo.toml", body)
    for body in ('package = "x"', 'dependencies = "x"', 'dependencies = ["x"]', 'dev-dependencies = "x"', "[dependencies]\na = 1")
] + [("Cargo.lock", body) for body in ('package = "x"', 'package = ["x"]', "package = 3", "[[package]]\nname = 1\nversion = 1",
    '[[package]]\nname = "a"\nversion = "1.0.0"\nsource = ["x"]', '[[package]]\nname = "a"\nversion = "1.0.0"\nsource = {x = 1}',
)]


@pytest.mark.parametrize(("name", "body"), _JSON_CASES + _TOML_CASES)
def test_a_manifest_with_an_unexpected_shape_declares_nothing(tmp_path, name, body):
    (tmp_path / name).write_text(body, encoding="utf-8")

    pins, _, _ = collect_pins(tmp_path)
    detect_repo_license(tmp_path)
    detect_frameworks(tmp_path)
    detect_ai_usage(tmp_path)
    detect_monorepo(tmp_path)
    _python_console_script_entry_points(tmp_path)

    assert pins == []


@pytest.mark.parametrize(
    ("name", "document", "expected"),
    [
        ("package-lock.json", {"packages": {"node_modules/a": 3, "node_modules/b": {"version": "1.0.0"}}}, ("b", "1.0.0", "npm")),
        ("composer.json", {"require": "x", "require-dev": {"a/b": 3, "c/d": "^2.0"}}, ("c/d", "2.0", "Packagist")),
        ("composer.lock", {"packages": [3, {"name": "a/b", "version": "v1.0.0"}]}, ("a/b", "1.0.0", "Packagist")),
        ("packages.lock.json", {"dependencies": {"net8.0": {"A": 3, "B": {"resolved": "1.0.0"}}, "x": 3}}, ("B", "1.0.0", "NuGet")),
        (
            "Package.resolved",
            {"pins": [3, {"location": "https://github.com/a/b.git", "state": {"version": "1.0.0"}}]},
            ("github.com/a/b", "1.0.0", "SwiftURL"),
        ),
    ],
)
def test_a_malformed_entry_does_not_hide_the_valid_ones_beside_it(tmp_path, name, document, expected):
    (tmp_path / name).write_text(json.dumps(document), encoding="utf-8")

    assert collect_pins(tmp_path)[0] == [expected]


def test_a_malformed_dependencies_section_does_not_hide_the_other_one(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": "models", "devDependencies": {"react": "^18.0.0"}}))

    assert [f["name"] for f in detect_frameworks(tmp_path)] == ["react"]


@pytest.mark.parametrize("body", ["services:\n", "services: web\n", "services: 3\n", "services: [web]\n"])
def test_a_compose_file_without_a_services_mapping_lists_none(tmp_path, body):
    (tmp_path / "docker-compose.yml").write_text(body)

    assert detect_infrastructure(tmp_path)["docker_compose_services"] == []


def test_cargo_toml_is_read_when_no_lockfile_entry_is_usable(tmp_path):
    (tmp_path / "Cargo.lock").write_text("[[package]]\nname = 1\nversion = 1\n", encoding="utf-8")
    (tmp_path / "Cargo.toml").write_text('[dependencies]\nserde = "1.0.0"\n', encoding="utf-8")

    assert collect_pins(tmp_path)[0] == [("serde", "1.0.0", "crates.io")]
