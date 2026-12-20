from pathlib import Path

import pytest
import yaml

from aletheore.static_analysis.taint_models import materialize_semgrep_rules


def test_c_and_cpp_high_traffic_rules_use_shared_source_sanitizer_models():
    root = Path(__file__).resolve().parents[1] / "aletheore" / "static_analysis"
    expected = {
        "sql-injection-c-hint": ("c.command_line_environment", "c.web_request_fields", "c.numeric_scalar"),
        "sql-injection-cpp-hint": ("cpp.command_line_environment", "cpp.web_request_fields", "cpp.numeric_scalar"),
        "path-traversal-c-hint": ("c.command_line_environment",),
        "path-traversal-cpp-hint": ("cpp.command_line_environment",),
        "ssrf-c-hint": ("c.command_line_environment",),
        "ssrf-cpp-hint": ("cpp.command_line_environment",),
        "command-injection-c-hint": ("c.command_line_environment", "c.numeric_scalar"),
        "command-injection-cpp-hint": ("cpp.command_line_environment", "cpp.numeric_scalar"),
    }
    found = {}
    for path in (root / "semgrep_rules").glob("*.yaml"):
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for rule in document.get("rules", []):
            rule_id = rule.get("id")
            if rule_id not in expected:
                continue
            metadata = rule.get("metadata") or {}
            found[rule_id] = rule
            source_models = metadata.get("taint_source_models") or []
            sanitizer_models = metadata.get("taint_sanitizer_models") or []
            required = expected[rule_id]
            assert tuple(source_models) == tuple(item for item in required if ".numeric_scalar" not in item)
            assert tuple(sanitizer_models) == tuple(item for item in required if ".numeric_scalar" in item)
            assert "pattern-sources" not in rule
            assert "pattern-sanitizers" not in rule
    assert set(found) == set(expected)


def test_materializes_shared_sources_and_sanitizers_deterministically(tmp_path):
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    rules_file = rules_dir / "example.yaml"
    rules_file.write_text(
        "rules:\n"
        "  - id: example\n"
        "    languages: [python]\n"
        "    mode: taint\n"
        "    metadata:\n"
        "      taint_source_models: [python.request]\n"
        "      taint_sanitizer_models: [python.scalar]\n"
        "    pattern-sinks:\n"
        "      - pattern: sink($VALUE)\n",
        encoding="utf-8",
    )
    models_path = tmp_path / "models.yaml"
    models_path.write_text(
        yaml.safe_dump(
            {
                "models": {
                    "python.request": {"pattern-sources": [{"pattern": "request.args[...]"}]},
                    "python.scalar": {"pattern-sanitizers": [{"pattern": "int($VALUE)"}]},
                }
            }
        ),
        encoding="utf-8",
    )

    first = materialize_semgrep_rules(rules_dir, models_path, tmp_path / "out")
    second = materialize_semgrep_rules(rules_dir, models_path, tmp_path / "out")
    compiled = yaml.safe_load((first / "example.yaml").read_text(encoding="utf-8"))["rules"][0]

    assert first == second
    assert compiled["pattern-sources"] == [{"pattern": "request.args[...]"}]
    assert compiled["pattern-sanitizers"] == [{"pattern": "int($VALUE)"}]
    assert "taint_source_models" not in compiled["metadata"]


def test_unknown_taint_model_fails_compilation(tmp_path):
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    (rules_dir / "example.yaml").write_text(
        "rules:\n  - id: example\n    metadata:\n      taint_source_models: [python.missing]\n",
        encoding="utf-8",
    )
    models_path = tmp_path / "models.yaml"
    models_path.write_text("models: {}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="unknown taint model"):
        materialize_semgrep_rules(rules_dir, models_path, tmp_path / "out")
