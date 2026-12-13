import pytest

from aletheore.map_detail import subsystem_impact

# a imports b, b imports c, d stands alone.
MAP = {
    "nodes": [{"id": i} for i in ("a", "b", "c", "d")],
    "edges": [{"a": "a", "b": "b", "n": 3}, {"a": "b", "b": "c", "n": 1}],
}


def test_breaks_follows_importers_transitively_with_distances():
    result = subsystem_impact(MAP, "c", "breaks")
    assert result["nodes"] == ["b", "a"]
    assert result["distance"] == {"b": 1, "a": 2}
    assert result["exact"] is True


def test_depends_on_follows_imports_transitively():
    result = subsystem_impact(MAP, "a", "depends_on")
    assert result["nodes"] == ["b", "c"]
    assert result["distance"] == {"b": 1, "c": 2}


def test_edges_on_the_affected_paths_are_returned():
    result = subsystem_impact(MAP, "c", "breaks")
    assert {(e["a"], e["b"]) for e in result["edges"]} == {("a", "b"), ("b", "c")}


def test_nothing_affected_returns_empty_not_error():
    result = subsystem_impact(MAP, "a", "breaks")
    assert result["nodes"] == [] and result["edges"] == []
    assert subsystem_impact(MAP, "d", "depends_on")["nodes"] == []


def test_cycle_terminates_and_excludes_the_target():
    cyclic = {"nodes": [{"id": "x"}, {"id": "y"}], "edges": [{"a": "x", "b": "y", "n": 1}, {"a": "y", "b": "x", "n": 1}]}
    result = subsystem_impact(cyclic, "x", "breaks")
    assert result["nodes"] == ["y"]


def test_unknown_target_and_direction_are_clear_errors():
    with pytest.raises(ValueError, match="unknown subsystem"):
        subsystem_impact(MAP, "nope", "breaks")
    with pytest.raises(ValueError, match="direction"):
        subsystem_impact(MAP, "a", "sideways")
