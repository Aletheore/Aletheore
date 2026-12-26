import tomllib
from pathlib import Path

from packaging.requirements import Requirement


def test_the_tree_sitter_range_excludes_the_release_that_segfaults():
    data = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())
    spec = next(Requirement(d) for d in data["project"]["dependencies"] if Requirement(d).name == "tree-sitter")
    assert "0.26.0" not in spec.specifier
    for good in ("0.25.2", "0.26.1", "0.27.0"):
        assert good in spec.specifier
