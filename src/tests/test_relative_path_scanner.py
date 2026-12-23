from pathlib import Path

from aletheore.static_analysis.relative_path_scanner import check_relative_path_normalization


def test_native_relative_path_scanner_matches_existing_unsafe_fixture_sites(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "semgrep" / "python-relative-path-not-normalized.py"
    (tmp_path / "paths.py").write_bytes(fixture.read_bytes())

    result = check_relative_path_normalization(tmp_path)

    assert result["checked"] is True
    assert result["tools_skipped"] == []
    assert [(item["path"], item["line"]) for item in result["findings"]] == [
        ("paths.py", 7),
        ("paths.py", 17),
    ]
    assert all(item["rule_id"] == "python-relative-path-not-normalized" for item in result["findings"])


def test_native_relative_path_scanner_resolves_module_and_function_aliases(tmp_path):
    (tmp_path / "aliases.py").write_text(
        """import pathlib as pl
from pathlib import Path as FsPath
import posixpath as pp
from posixpath import normpath as normalize

unsafe = (pl.Path(base).parent / ref).as_posix()
safe_module = pp.normpath((FsPath(base).parent / ref).as_posix())
safe_function = normalize((FsPath(base).parent / ref).as_posix())
""",
        encoding="utf-8",
    )

    result = check_relative_path_normalization(tmp_path)

    assert [(item["path"], item["line"]) for item in result["findings"]] == [("aliases.py", 6)]


def test_native_relative_path_scanner_does_not_flag_unrelated_as_posix_calls(tmp_path):
    (tmp_path / "safe.py").write_text(
        """from pathlib import Path
from posixpath import normpath

Path(base).as_posix()
normpath((Path(rel).parent / reference).as_posix())
""",
        encoding="utf-8",
    )

    result = check_relative_path_normalization(tmp_path)

    assert result["findings"] == []
