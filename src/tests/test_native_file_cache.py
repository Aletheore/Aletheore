from pathlib import Path

from aletheore.static_analysis.native_file_cache import cached_findings


def test_native_file_cache_reuses_unchanged_files_and_recomputes_changed_content(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    source = repo / "app.py"
    source.write_text("first", encoding="utf-8")
    monkeypatch.setenv("ALETHEORE_FILE_CACHE_PATH", str(tmp_path / "cache.db"))
    calls = []

    def analyze(path: Path, relative: str):
        calls.append(relative)
        return [{"path": relative, "line": len(path.read_text(encoding="utf-8"))}], None

    jobs = [(source, "app.py")]
    first = cached_findings(
        repo, kind="test_native_cache", module_file=__file__, jobs=jobs,
        analyze=analyze, failure_label="test",
    )
    unchanged = cached_findings(
        repo, kind="test_native_cache", module_file=__file__, jobs=jobs,
        analyze=analyze, failure_label="test",
    )

    assert first["findings"] == [{"path": "app.py", "line": 5}]
    assert unchanged == first
    assert calls == ["app.py"]

    source.write_text("changed content", encoding="utf-8")
    changed = cached_findings(
        repo, kind="test_native_cache", module_file=__file__, jobs=jobs,
        analyze=analyze, failure_label="test",
    )

    assert changed["findings"] == [{"path": "app.py", "line": 15}]
    assert calls == ["app.py", "app.py"]


def test_native_file_cache_keeps_parse_skip_reason_with_the_cached_file(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    source = repo / "broken.py"
    source.write_text("broken", encoding="utf-8")
    monkeypatch.setenv("ALETHEORE_FILE_CACHE_PATH", str(tmp_path / "cache.db"))
    calls = []

    def analyze(_path: Path, _relative: str):
        calls.append(None)
        return [], "source did not parse cleanly"

    expected = {
        "checked": True, "reason": None, "findings": [],
        "tools_skipped": ["broken.py: source did not parse cleanly"],
    }
    for _ in range(2):
        result = cached_findings(
            repo, kind="test_native_skip", module_file=__file__,
            jobs=[(source, "broken.py")], analyze=analyze, failure_label="test",
        )
        assert result == expected
    assert len(calls) == 1
