from __future__ import annotations

import io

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


def test_bounded_loader_scans_documents_past_two_megabytes():
    document = "#" + ("x" * (2 * 1024 * 1024)) + "\nkey: value\n"
    assert safe_yaml.safe_load(document) == {"key": "value"}


def test_bounded_loader_reads_seekable_stream_incrementally():
    class TrackedStream(io.StringIO):
        max_read = 0

        def read(self, size=-1):
            self.max_read = max(self.max_read, size)
            return super().read(size)

    stream = TrackedStream("items:\n" + "".join(f"  - value-{i}\n" for i in range(1000)))
    result = safe_yaml.safe_load(stream)
    assert len(result["items"]) == 1000
    assert 0 < stream.max_read <= 4096


@pytest.mark.parametrize("loader", [safe_yaml.safe_load, safe_yaml.safe_load_all])
def test_bounded_loader_validates_the_full_stream_even_when_cursor_is_at_end(monkeypatch, loader):
    monkeypatch.setattr(safe_yaml, "MAX_YAML_ALIASES", 2)
    stream = io.StringIO("base: &base [value]\nitems: [*base, *base, *base]\n")
    stream.seek(0, io.SEEK_END)

    with pytest.raises(safe_yaml.YamlBudgetError, match="alias limit"):
        loader(stream)


def test_bounded_loader_supports_files_without_reading_them_whole(tmp_path):
    path = tmp_path / "manifest.yaml"
    path.write_text("items:\n" + "".join(f"  - value-{i}\n" for i in range(1000)))

    result = safe_yaml.safe_load_file(path)

    assert len(result["items"]) == 1000


def test_bounded_loader_supports_multiple_documents_from_file(tmp_path):
    path = tmp_path / "catalog.yaml"
    path.write_text("kind: Service\n---\nkind: Deployment\n")

    assert safe_yaml.safe_load_all_file(path) == [
        {"kind": "Service"}, {"kind": "Deployment"}
    ]


def test_bounded_loader_rejects_too_many_parser_events():
    document = "items:\n" + "".join("  - value\n" for _ in range(safe_yaml.MAX_YAML_EVENTS))

    with pytest.raises(safe_yaml.YamlBudgetError, match="event limit"):
        safe_yaml.safe_load(document)


def test_yaml_budget_errors_remain_yaml_errors_for_existing_callers():
    with pytest.raises(yaml.YAMLError):
        safe_yaml.safe_load("item: &item [*item]\n")
