from __future__ import annotations

import pytest
import yaml

from aletheore import safe_yaml


def test_bounded_loader_preserves_normal_aliases_and_documents():
    assert safe_yaml.safe_load("base: &base {enabled: true}\ncopy: *base\n") == {
        "base": {"enabled": True},
        "copy": {"enabled": True},
    }
    assert safe_yaml.safe_load_all("kind: Service\n---\nkind: Deployment\n") == [
        {"kind": "Service"},
        {"kind": "Deployment"},
    ]


def test_bounded_loader_rejects_excessive_depth():
    document = "key:\n" + "".join(
        "  " * level + "-\n"
        for level in range(1, safe_yaml.MAX_YAML_DEPTH + 1)
    ) + "  " * (safe_yaml.MAX_YAML_DEPTH + 1) + "value\n"

    with pytest.raises(safe_yaml.YamlBudgetError, match="nesting"):
        safe_yaml.safe_load(document)


def test_bounded_loader_rejects_recursive_aliases():
    with pytest.raises(safe_yaml.YamlBudgetError, match="recursive alias"):
        safe_yaml.safe_load("item: &item [*item]\n")


def test_bounded_loader_checks_expanded_alias_depth():
    lines = ["a0: &a0 [leaf]"]
    for index in range(1, safe_yaml.MAX_YAML_DEPTH + 2):
        lines.append(f"a{index}: &a{index} [*a{index - 1}]")

    with pytest.raises(safe_yaml.YamlBudgetError, match="nesting"):
        safe_yaml.safe_load("\n".join(lines))


def test_bounded_loader_rejects_alias_graphs_with_excessive_expansion():
    lines = ["a0: &a0 [leaf]"]
    for index in range(1, 24):
        lines.append(f"a{index}: &a{index} [*a{index - 1}, *a{index - 1}]")

    with pytest.raises(safe_yaml.YamlBudgetError, match="expanded YAML structure"):
        safe_yaml.safe_load("\n".join(lines))


def test_bounded_loader_rejects_oversized_documents():
    with pytest.raises(safe_yaml.YamlBudgetError, match="byte limit"):
        safe_yaml.safe_load(b" " * (safe_yaml.MAX_YAML_BYTES + 1))


def test_bounded_loader_rejects_too_many_parser_events():
    document = "items:\n" + "".join("  - value\n" for _ in range(safe_yaml.MAX_YAML_EVENTS))

    with pytest.raises(safe_yaml.YamlBudgetError, match="event limit"):
        safe_yaml.safe_load(document)


def test_yaml_budget_errors_remain_yaml_errors_for_existing_callers():
    with pytest.raises(yaml.YAMLError):
        safe_yaml.safe_load("item: &item [*item]\n")
