import json
from pathlib import Path

import pytest

from aletheore.repo_config import (
    DEFAULT_CONFIG,
    DISABLEABLE_CHECKS,
    SEVERITY_LEVELS,
    config_scip_paths,
    is_ignored,
    load_repo_config,
    parse_repo_config,
    validate_repo_config_text,
)


def test_load_repo_config_returns_defaults_when_no_file(tmp_path: Path):
    assert load_repo_config(tmp_path) == DEFAULT_CONFIG


def test_parse_repo_config_returns_defaults_for_none():
    # None is parse_repo_config's "no .aletheore.json at this ref" case -
    # a caller with no local checkout to read a Path from (see
    # scan_worker.jobs._run_flash_review) fetches the file via GitHub's
    # Contents API instead, which reports a missing file as a 404 rather
    # than an OSError load_repo_config's Path-based check catches.
    assert parse_repo_config(None) == DEFAULT_CONFIG


def test_parse_repo_config_matches_load_repo_config_for_the_same_content(tmp_path: Path):
    raw_text = json.dumps({"ignored_paths": ["vendor/**"], "severity_threshold": "high"})
    (tmp_path / ".aletheore.json").write_text(raw_text)

    assert parse_repo_config(raw_text) == load_repo_config(tmp_path)


def test_load_repo_config_returns_defaults_on_malformed_json(tmp_path: Path):
    (tmp_path / ".aletheore.json").write_text("{not valid json")
    assert load_repo_config(tmp_path) == DEFAULT_CONFIG


def test_load_repo_config_returns_defaults_when_not_a_json_object(tmp_path: Path):
    (tmp_path / ".aletheore.json").write_text("[1, 2, 3]")
    assert load_repo_config(tmp_path) == DEFAULT_CONFIG


def test_load_repo_config_reads_ignored_paths(tmp_path: Path):
    (tmp_path / ".aletheore.json").write_text(json.dumps({"ignored_paths": ["vendor/**", "*.gen.go"]}))
    config = load_repo_config(tmp_path)
    assert config["ignored_paths"] == ["vendor/**", "*.gen.go"]


def test_load_repo_config_ignores_non_string_entries_in_ignored_paths(tmp_path: Path):
    (tmp_path / ".aletheore.json").write_text(json.dumps({"ignored_paths": ["vendor/**", 123, None]}))
    config = load_repo_config(tmp_path)
    assert config["ignored_paths"] == ["vendor/**"]


def test_load_repo_config_drops_unknown_disabled_checks(tmp_path: Path):
    (tmp_path / ".aletheore.json").write_text(
        json.dumps({"disabled_checks": ["licenses", "not_a_real_check"]})
    )
    config = load_repo_config(tmp_path)
    assert config["disabled_checks"] == ["licenses"]


def test_load_repo_config_reads_all_four_disableable_checks(tmp_path: Path):
    (tmp_path / ".aletheore.json").write_text(
        json.dumps(
            {"disabled_checks": ["vulnerabilities", "licenses", "endpoints", "secrets_history"]}
        )
    )
    config = load_repo_config(tmp_path)
    assert set(config["disabled_checks"]) == {
        "vulnerabilities",
        "licenses",
        "endpoints",
        "secrets_history",
    }


def test_load_repo_config_reads_valid_severity_threshold(tmp_path: Path):
    (tmp_path / ".aletheore.json").write_text(json.dumps({"severity_threshold": "high"}))
    config = load_repo_config(tmp_path)
    assert config["severity_threshold"] == "high"


def test_load_repo_config_rejects_invalid_severity_threshold(tmp_path: Path):
    (tmp_path / ".aletheore.json").write_text(json.dumps({"severity_threshold": "extremely-bad"}))
    config = load_repo_config(tmp_path)
    assert config["severity_threshold"] is None


def test_load_repo_config_still_reads_existing_keys(tmp_path: Path):
    (tmp_path / ".aletheore.json").write_text(
        json.dumps(
            {
                "layer_markers": {"domain": 0},
                "cluster_resolution": 1.5,
                "dead_code_entry_points": ["scripts/entry.py"],
                "accepted_secrets": [{"path": "a.py", "pattern": "x", "match_preview": "y"}],
            }
        )
    )
    config = load_repo_config(tmp_path)
    assert config["layer_markers"] == {"domain": 0}
    assert config["cluster_resolution"] == 1.5
    assert config["dead_code_entry_points"] == ["scripts/entry.py"]
    assert config["accepted_secrets"] == [{"path": "a.py", "pattern": "x", "match_preview": "y"}]


def test_load_repo_config_drops_a_non_int_layer_marker_rank(tmp_path: Path):
    # Real bug found via audit: an unvalidated string rank flowed straight
    # into architecture.detect_layer_violations's `from_rank < to_rank`
    # comparison. "2" < "10" is False under lexicographic string
    # comparison, so a real inner-to-outer violation went unreported with
    # no error - and mixing a string-ranked custom marker with any
    # built-in int-ranked marker raised a TypeError that crashed the
    # whole scan. cluster_resolution is already type-checked for exactly
    # this reason; layer_markers must be too.
    (tmp_path / ".aletheore.json").write_text(
        json.dumps({"layer_markers": {"domain": "2", "web": 10}})
    )
    config = load_repo_config(tmp_path)
    assert config["layer_markers"] == {"web": 10}


def test_load_repo_config_drops_a_bool_layer_marker_rank(tmp_path: Path):
    # bool is a subclass of int in Python - True/False must not slip
    # through as a rank of 1/0.
    (tmp_path / ".aletheore.json").write_text(
        json.dumps({"layer_markers": {"domain": True, "web": 10}})
    )
    config = load_repo_config(tmp_path)
    assert config["layer_markers"] == {"web": 10}


def test_is_ignored_no_patterns_matches_nothing():
    assert is_ignored("vendor/lib.js", []) is False


def test_is_ignored_exact_file_match():
    assert is_ignored("generated/schema.py", ["generated/schema.py"]) is True


def test_is_ignored_glob_match():
    # "*.gen.go" has no "/", so it's an unanchored (gitignore-style) bare
    # pattern - tried against every starting depth, so a suffix pattern
    # like this matches at any depth, not just at the repo root - the more
    # useful default for "ignore every generated file named like this."
    assert is_ignored("src/foo.gen.go", ["*.gen.go"]) is True
    assert is_ignored("foo.gen.go", ["*.gen.go"]) is True


def test_is_ignored_directory_prefix_excludes_everything_under_it():
    assert is_ignored("vendor/pkg/lib.go", ["vendor"]) is True
    assert is_ignored("vendor/pkg/deep/nested/file.go", ["vendor"]) is True


def test_is_ignored_directory_glob_pattern():
    assert is_ignored("vendor/pkg/lib.go", ["vendor/**"]) is True
    assert is_ignored("other/pkg/lib.go", ["vendor/**"]) is False


def test_is_ignored_no_match_returns_false():
    assert is_ignored("src/main.py", ["vendor/**", "*.gen.go"]) is False


def test_is_ignored_unanchored_bare_name_matches_a_nested_directory():
    # Real bug found via audit: this module's own design spec calls these
    # "gitignore-style glob patterns," and this function's own docstring
    # gives "vendor" (no slash) as an example of something that excludes
    # "everything under vendor/" - but a bare, unanchored pattern like
    # "vendor" was previously always anchored to the repo root regardless,
    # so a nested vendor/ directory (a real, common repo shape - a
    # monorepo package vendoring its own dependencies) was never excluded
    # at all, contrary to both the docstring and real gitignore semantics.
    assert is_ignored("packages/some-lib/vendor/pkg/lib.go", ["vendor"]) is True


def test_is_ignored_anchored_pattern_still_only_matches_at_repo_root():
    # The counterpart to the unanchored case above: a pattern with a
    # leading slash IS anchored under gitignore rules and must not start
    # matching at every depth just because the unanchored case now does.
    assert is_ignored("packages/some-lib/vendor/pkg/lib.go", ["/vendor"]) is False
    assert is_ignored("vendor/pkg/lib.go", ["/vendor"]) is True


def test_is_ignored_directory_glob_still_excludes_everything_beneath_a_wildcard_match():
    # is_ignored's own documented contract is broader than raw gitignore
    # matching: ANY matched prefix (wildcard-matched segments included)
    # excludes the whole subtree beneath it, not just that one segment -
    # "if it matches any parent-directory prefix of the path" per this
    # function's own docstring. Confirmed this was already the pre-fix
    # behavior too (a plain fnmatch.fnmatch("docs/sub/x.md", "docs/*") is
    # True, since fnmatch's own "*" already crosses "/"), so this is
    # preserved intentionally, not a new regression from the segment-based
    # rewrite above.
    assert is_ignored("docs/x.md", ["docs/*"]) is True
    assert is_ignored("docs/sub/x.md", ["docs/*"]) is True


def test_is_ignored_multiple_wildcard_segments_does_not_blow_up():
    # Real bug found via Flash Review on this same PR: the naive recursive
    # "**" branch in _segments_match forks into
    # len(candidate_segments)+1 calls with no memoization, and a pattern
    # with several "**" segments multiplies that branching at every level -
    # exponential in the number of "**" segments. ignored_paths comes from
    # the scanned repo's own .aletheore.json, untrusted input by design (
    # that's the entire threat model this module exists under), so a
    # crafted config is a real denial-of-service vector, not a theoretical
    # one - confirmed directly: this exact shape took ~60s pre-fix.
    # Bounded here to well under a second as the regression guard.
    import time

    pattern = "/".join(["**"] * 10) + "/nomatch"
    path = "/".join(f"seg{i}" for i in range(25))

    start = time.monotonic()
    result = is_ignored(path, [pattern])
    elapsed = time.monotonic() - start

    assert result is False
    assert elapsed < 1.0


def test_is_ignored_deep_wildcard_pattern_matches_a_directory_prefix():
    assert is_ignored("src/generated/app.py", ["**/" * 600 + "generated"])


def _schema_path() -> Path:
    return Path(__file__).resolve().parents[2] / "schemas" / "aletheore-config.schema.json"


def _matches_type(value: object, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    raise AssertionError(f"Unsupported schema type {expected!r}")


def _validate_against_schema(instance: object, schema: dict, path: str = "$") -> list[str]:
    errors: list[str] = []
    expected_types = schema.get("type")
    if isinstance(expected_types, str):
        expected_types = [expected_types]
    if expected_types is not None and not any(_matches_type(instance, t) for t in expected_types):
        errors.append(f"{path}: expected type {expected_types}, got {type(instance).__name__}")
        return errors

    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: {instance!r} not in {schema['enum']!r}")

    if "exclusiveMinimum" in schema and isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if not (instance > schema["exclusiveMinimum"]):
            errors.append(f"{path}: {instance!r} must be > {schema['exclusiveMinimum']!r}")

    if isinstance(instance, dict):
        props = schema.get("properties", {})
        for req in schema.get("required", []):
            if req not in instance:
                errors.append(f"{path}.{req}: missing required key")
        additional = schema.get("additionalProperties", True)
        for key, val in instance.items():
            if key in props:
                errors.extend(_validate_against_schema(val, props[key], f"{path}.{key}"))
            elif additional is False:
                errors.append(f"{path}.{key}: unknown key not allowed")
            elif isinstance(additional, dict):
                errors.extend(_validate_against_schema(val, additional, f"{path}.{key}"))

    if isinstance(instance, list):
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, entry in enumerate(instance):
                errors.extend(_validate_against_schema(entry, item_schema, f"{path}[{idx}]"))
        if schema.get("uniqueItems") and len(instance) != len({json.dumps(x, sort_keys=True) for x in instance}):
            errors.append(f"{path}: duplicate items not allowed")

    return errors


def test_config_schema_is_draft_2020_12_and_serializable():
    schema_file = _schema_path()
    assert schema_file.exists()
    schema = json.loads(schema_file.read_text(encoding="utf-8"))
    assert json.loads(json.dumps(schema)) == schema
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == "https://raw.githubusercontent.com/Aletheore/Aletheore/master/schemas/aletheore-config.schema.json"
    assert schema["additionalProperties"] is False


def test_config_schema_matches_repo_config_keys_and_enums():
    schema = json.loads(_schema_path().read_text(encoding="utf-8"))
    props = schema["properties"]
    assert set(props) - {"$schema"} == set(DEFAULT_CONFIG)
    assert set(props["disabled_checks"]["items"]["enum"]) == DISABLEABLE_CHECKS
    assert set(props["severity_threshold"]["enum"]) - {None} == set(SEVERITY_LEVELS)
    assert set(props["exact_edges"]["properties"]["mode"]["enum"]) == {"safe", "all", "off"}


def test_repo_aletheore_json_and_init_output_validate_against_schema(tmp_path: Path):
    from typer.testing import CliRunner
    from aletheore.cli import app

    schema = json.loads(_schema_path().read_text(encoding="utf-8"))
    repo_config_file = Path(__file__).resolve().parents[2] / ".aletheore.json"
    repo_data = json.loads(repo_config_file.read_text(encoding="utf-8"))
    assert _validate_against_schema(repo_data, schema) == []

    res = CliRunner().invoke(app, ["init", str(tmp_path), "--yes"])
    assert res.exit_code == 0, res.output
    init_data = json.loads((tmp_path / ".aletheore.json").read_text(encoding="utf-8"))
    assert _validate_against_schema(init_data, schema) == []


def test_config_schema_rejects_typos_and_allows_schema_key():
    schema = json.loads(_schema_path().read_text(encoding="utf-8"))
    assert _validate_against_schema({"ignore_paths": ["vendor/**"]}, schema)
    assert _validate_against_schema({"cluster_resolution": 0}, schema)
    assert _validate_against_schema({"disabled_checks": ["bogus"]}, schema)
    assert _validate_against_schema({"severity_threshold": "extreme"}, schema)
    assert _validate_against_schema({"exact_edges": {"mode": "unsafe"}}, schema)
    assert _validate_against_schema({"layer_markers": {"domain": True}}, schema)

    with_schema = json.dumps({"$schema": "https://aletheore.com/schemas/aletheore-config.schema.json"})
    assert _validate_against_schema(json.loads(with_schema), schema) == []
    assert validate_repo_config_text(with_schema) == []


def test_returned_configs_do_not_share_mutable_defaults(tmp_path: Path):
    parsed = parse_repo_config(None)
    parsed["ignored_paths"].append("mutated/**")
    parsed["layer_markers"]["custom"] = 9
    parsed["exact_edges"]["index"].append("bad.scip")

    loaded = load_repo_config(tmp_path)
    assert loaded["ignored_paths"] == []
    assert loaded["layer_markers"] == {}
    assert loaded["exact_edges"]["index"] == []


def test_parse_and_validate_reject_non_positive_and_non_finite_cluster_resolution():
    for bad in ("0", "-1.5", "NaN", "Infinity", "-Infinity", "1" + "0" * 309, "-1" + "0" * 309):
        raw = f'{{"cluster_resolution": {bad}}}'
        assert parse_repo_config(raw)["cluster_resolution"] == 1.0
        problems = validate_repo_config_text(raw)
        assert problems and any("cluster_resolution" in p for p in problems)


def test_config_scip_paths_rejects_repo_root_and_outside_paths(tmp_path: Path, monkeypatch):
    (tmp_path / ".aletheore.json").write_text(
        json.dumps({"exact_edges": {"index": ["", ".", "sub/index.scip", "../escape.scip", "bad\x00entry.scip"]}}),
        encoding="utf-8",
    )
    inside, problems = config_scip_paths(tmp_path)
    assert inside == [(tmp_path / "sub" / "index.scip").resolve()]
    assert len(problems) == 4

    real_resolve = Path.resolve

    def flaky_resolve(self, *args, **kwargs):
        if self.name == "broken.scip":
            raise OSError("symlink loop")
        return real_resolve(self, *args, **kwargs)

    (tmp_path / ".aletheore.json").write_text(
        json.dumps({"exact_edges": {"index": ["broken.scip"]}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(Path, "resolve", flaky_resolve)
    inside2, problems2 = config_scip_paths(tmp_path)
    assert inside2 == []
    assert len(problems2) == 1


GLOB_FILES = ["root.py", "src/a.py", "src/x/b.py", "src/x/y/c.py", "src/x/n.txt", "web/src/d.py", "app/[id]/page.py"]


@pytest.mark.parametrize(("glob", "expected"), [
    ("*.py", {"root.py", "src/a.py", "src/x/b.py", "src/x/y/c.py", "web/src/d.py", "app/[id]/page.py"}),
    ("**/*.py", {"root.py", "src/a.py", "src/x/b.py", "src/x/y/c.py", "web/src/d.py", "app/[id]/page.py"}),
    ("src/**/*.py", {"src/a.py", "src/x/b.py", "src/x/y/c.py"}),
    ("./src/**/*.py", {"src/a.py", "src/x/b.py", "src/x/y/c.py"}),
    ("/src/a.py", {"src/a.py"}),
    ("src/x/**", {"src/x/b.py", "src/x/y/c.py", "src/x/n.txt"}),
    ("src/x/", {"src/x/b.py", "src/x/y/c.py", "src/x/n.txt"}),
    ("src/x/*.{py,txt}", {"src/x/b.py", "src/x/n.txt"}),
    ("app/[id]/*.py", {"app/[id]/page.py"}),
    ("[rs]*.py", {"root.py"}),
])
def test_path_glob_matches_at_every_depth(glob, expected):
    from aletheore.repo_config import path_glob_matcher

    matches = path_glob_matcher(glob)
    assert {path for path in GLOB_FILES if matches(path)} == expected


def test_a_path_glob_with_many_brace_groups_stays_bounded():
    import re

    import pytest

    from aletheore.repo_config import path_glob_matcher

    with pytest.raises(re.error):  # bounded, and not silently half expanded
        path_glob_matcher("{a,b}" * 40)


def test_path_glob_keeps_a_literal_brace_name_and_expands_past_the_old_limit():
    from aletheore.repo_config import path_glob_matcher

    assert path_glob_matcher("src/{a,b}.py")("src/{a,b}.py")
    assert path_glob_matcher("{a,b}" * 7 + ".py")("aaaaaaa.py")


def test_validate_repo_config_warns_on_non_string_exact_edges_index():
    problems = validate_repo_config_text('{"exact_edges": {"index": ["a.scip", 123]}}')
    assert any("exact_edges.index" in p and "not a string" in p for p in problems)
