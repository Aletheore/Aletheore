from pathlib import Path

from aletheore.static_analysis.mutable_default_scanner import check_mutable_defaults


def test_native_mutable_default_scanner_matches_existing_fixture_and_quiet_controls(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "semgrep" / "python-mutable-default.py"
    (tmp_path / "defaults.py").write_bytes(fixture.read_bytes())

    result = check_mutable_defaults(tmp_path)

    assert result["checked"] is True
    assert result["tools_skipped"] == []
    assert [(item["path"], item["line"]) for item in result["findings"]] == [
        ("defaults.py", 1),
        ("defaults.py", 13),
        ("defaults.py", 17),
        ("defaults.py", 21),
    ]


def test_native_mutable_default_scanner_finds_nested_and_imported_mutable_factories(tmp_path):
    (tmp_path / "aliases.py").write_text(
        """from builtins import list as make_list
from collections import defaultdict as make_map
import collections as coll

def nested(value=([],)):
    return value

def aliased(values=make_list()):
    return values

async def mapped(values=make_map()):
    return values

def module_factory(values=coll.deque()):
    return values
""",
        encoding="utf-8",
    )

    result = check_mutable_defaults(tmp_path)

    assert [(item["path"], item["line"]) for item in result["findings"]] == [
        ("aliases.py", 5),
        ("aliases.py", 8),
        ("aliases.py", 11),
        ("aliases.py", 14),
    ]


def test_native_mutable_default_scanner_leaves_immutable_defaults_quiet(tmp_path):
    (tmp_path / "immutable.py").write_text(
        """def f(enabled=False, values=None, fixed=(1, 2, "x")):
    return enabled, values, fixed
""",
        encoding="utf-8",
    )

    result = check_mutable_defaults(tmp_path)

    assert result["findings"] == []
