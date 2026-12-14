import subprocess
from pathlib import Path

import pytest

from aletheore.scip import provision
from aletheore.scip.provision import ProvisionError
from aletheore.scip.run import INDEXERS, run_indexers


def _repo(tmp_path, *files):
    for f in files:
        (tmp_path / f).write_text("{}")
    return tmp_path


def _have(name):
    return f"/usr/bin/{name}"


def _resolve(tool):
    return f"/cache/{tool}"


def _boom(*a, **k):
    raise AssertionError("must not run")


def _out_of(argv):
    for i, a in enumerate(argv):
        if a in ("--output", "--index-file"):
            return Path(argv[i + 1])
        if a.startswith("--index-output-path="):
            return Path(a.split("=", 1)[1])
    raise AssertionError(argv)


def _writes_output(argv, **kw):
    _out_of(argv).write_bytes(b"x")
    return subprocess.CompletedProcess(argv, 0, "", "")


def _run(repo, tmp_path, mode="all", **kw):
    kw.setdefault("runner", _writes_output)
    return run_indexers(repo, tmp_path / "out", mode, resolve=_resolve, which=_have, say=lambda *_: None, **kw)


def test_all_mode_runs_every_language_present(tmp_path):
    repo = _repo(tmp_path, "tsconfig.json", "go.mod", "pom.xml", "Cargo.toml", "pyproject.toml", "Gemfile",
                 "compile_commands.json", "App.csproj")
    paths, notes = _run(repo, tmp_path)
    assert {p.stem for p in paths} == {"typescript", "go", "java", "rust", "python", "ruby", "cpp", "csharp"} and notes == []


def test_safe_mode_skips_tools_that_run_the_project_build_and_says_so(tmp_path):
    repo = _repo(tmp_path, "go.mod", "pom.xml", "Cargo.toml", "App.csproj")
    paths, notes = _run(repo, tmp_path, "safe", )
    assert [p.stem for p in paths] == ["go"]
    assert sum("not run" in n and "build" in n for n in notes) == 3


def test_off_mode_runs_nothing(tmp_path):
    paths, notes = run_indexers(_repo(tmp_path, "go.mod"), tmp_path / "out", "off", resolve=_boom, which=_boom, runner=_boom)
    assert paths == [] and notes == []


def test_only_languages_with_a_marker_are_run(tmp_path):
    paths, _ = _run(_repo(tmp_path, "go.mod"), tmp_path)
    assert [p.stem for p in paths] == ["go"]


def test_a_missing_language_runtime_is_a_note_and_nothing_is_downloaded(tmp_path):
    repo = _repo(tmp_path, "go.mod")
    paths, notes = run_indexers(repo, tmp_path / "out", "all", resolve=_boom, which=lambda n: None, runner=_boom, say=lambda *_: None)
    assert paths == [] and any("go exact analysis skipped: go is not installed" in n for n in notes)


def test_a_tool_that_cannot_be_fetched_is_a_note_and_the_rest_still_run(tmp_path):
    def resolve(tool):
        if tool == "scip-go":
            raise ProvisionError("could not be fetched (URLError)")
        return f"/cache/{tool}"
    repo = _repo(tmp_path, "go.mod", "tsconfig.json")
    paths, notes = run_indexers(repo, tmp_path / "out", "all", resolve=resolve, which=_have, runner=_writes_output, say=lambda *_: None)
    assert [p.stem for p in paths] == ["typescript"] and any("go exact analysis unavailable (could not be fetched" in n for n in notes)


def test_notes_never_name_a_tool(tmp_path):
    def resolve(tool):
        raise ProvisionError("not downloaded yet")
    repo = _repo(tmp_path, "go.mod", "pom.xml", "tsconfig.json")
    _, notes = run_indexers(repo, tmp_path / "out", "all", resolve=resolve, which=lambda n: None, runner=_boom, say=lambda *_: None)
    _, notes2 = run_indexers(repo, tmp_path / "out", "all", resolve=resolve, which=_have, runner=_boom, say=lambda *_: None)
    for n in notes + notes2:
        assert not any(t in n.lower() for t in ("scip", "rust-analyzer", "clang", "dotnet-"))


def test_output_dir_is_outside_the_repo_and_runs_in_the_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _repo(repo, "go.mod")
    seen = []
    _run(repo, tmp_path, runner=lambda argv, **kw: seen.append((argv, kw)) or _writes_output(argv))
    argv, kw = seen[0]
    assert repo.resolve() not in _out_of(argv).resolve().parents and kw["cwd"] == repo


def test_announces_each_command_before_running_it(tmp_path):
    order = []
    run_indexers(_repo(tmp_path, "go.mod"), tmp_path / "out", "all", resolve=_resolve, which=_have,
                 runner=lambda argv, **kw: order.append("run") or _writes_output(argv), say=lambda *a: order.append("say"))
    assert order == ["say", "run"]


def test_nonzero_exit_is_a_note_and_other_languages_still_run(tmp_path):
    def runner(argv, **kw):
        if "scip-go" in argv[0]:
            return subprocess.CompletedProcess(argv, 1, "", "boom")
        return _writes_output(argv)
    paths, notes = _run(_repo(tmp_path, "go.mod", "tsconfig.json"), tmp_path, runner=runner)
    assert [p.stem for p in paths] == ["typescript"] and any("go exact analysis failed (exit 1)" in n for n in notes)


def test_ruby_exit_100_still_counts_when_an_index_was_written(tmp_path):
    runner = lambda argv, **kw: (_out_of(argv).write_bytes(b"x"), subprocess.CompletedProcess(argv, 100, "", ""))[1]  # noqa: E731
    paths, notes = _run(_repo(tmp_path, "Gemfile"), tmp_path, runner=runner)
    assert [p.stem for p in paths] == ["ruby"] and notes == []


def test_timeout_is_a_note(tmp_path):
    def runner(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])
    paths, notes = _run(_repo(tmp_path, "go.mod"), tmp_path, runner=runner, timeout=5)
    assert paths == [] and any("timed out" in n for n in notes)


def test_exit_zero_without_an_output_file_is_a_note(tmp_path):
    runner = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "", "")  # noqa: E731
    paths, notes = _run(_repo(tmp_path, "go.mod"), tmp_path, runner=runner)
    assert paths == [] and any("produced no index" in n for n in notes)


def test_typescript_without_a_tsconfig_infers_one(tmp_path):
    seen = []
    _run(_repo(tmp_path, "package.json"), tmp_path, runner=lambda argv, **kw: seen.append(argv) or _writes_output(argv))
    assert "--infer-tsconfig" in seen[0]


def test_python_index_is_named_after_the_repo_folder(tmp_path):
    seen = []
    repo = tmp_path / "myproj"
    repo.mkdir()
    _run(_repo(repo, "pyproject.toml"), tmp_path, runner=lambda argv, **kw: seen.append(argv) or _writes_output(argv))
    assert seen[0][seen[0].index("--project-name") + 1] == "myproj"


def test_every_indexer_has_a_pinned_tool():
    for spec in INDEXERS:
        assert spec.tool in provision.TOOLS


# --- provisioning -----------------------------------------------------------------------------------------------

@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("ALETHEORE_INDEXER_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("ALETHEORE_NO_INDEXER_DOWNLOAD", raising=False)
    monkeypatch.setattr(provision, "platform_key", lambda: "darwin-arm64")
    return tmp_path / "cache"


def _fake_tool(monkeypatch, data: bytes, sha: str | None = None, kind="raw"):
    import hashlib
    tool = provision.Tool("fake-tool", "1.0", kind, "go", {"darwin-arm64": provision.Asset(
        "https://example.invalid/fake", sha or hashlib.sha256(data).hexdigest())})
    monkeypatch.setitem(provision.TOOLS, "fake-tool", tool)
    return tool


def test_ensure_downloads_verifies_and_caches(cache, monkeypatch):
    _fake_tool(monkeypatch, b"binary")
    calls = []
    fetch = lambda url, dest: (calls.append(url), dest.write_bytes(b"binary"))  # noqa: E731
    path = provision.ensure("fake-tool", fetch=fetch)
    assert Path(path).read_bytes() == b"binary" and Path(path).stat().st_mode & 0o100
    assert provision.ensure("fake-tool", fetch=_boom) == path and len(calls) == 1


def test_ensure_rejects_a_file_that_does_not_match_its_pin_and_keeps_nothing(cache, monkeypatch):
    _fake_tool(monkeypatch, b"binary")
    with pytest.raises(ProvisionError, match="checksum"):
        provision.ensure("fake-tool", fetch=lambda url, dest: dest.write_bytes(b"tampered"))
    assert not list(cache.glob("fake-tool-*")) and not list(cache.glob(".fake-tool-*"))


def test_ensure_refuses_to_download_when_switched_off(cache, monkeypatch):
    _fake_tool(monkeypatch, b"binary")
    monkeypatch.setenv("ALETHEORE_NO_INDEXER_DOWNLOAD", "1")
    with pytest.raises(ProvisionError, match="switched off"):
        provision.ensure("fake-tool", fetch=_boom)


def test_ensure_reports_a_platform_with_no_pinned_build(cache, monkeypatch):
    _fake_tool(monkeypatch, b"x")
    monkeypatch.setattr(provision, "platform_key", lambda: "plan9-mips")
    with pytest.raises(ProvisionError, match="no pinned build"):
        provision.ensure("fake-tool", fetch=_boom)


def test_a_network_failure_is_a_provision_error_not_a_crash(cache, monkeypatch):
    _fake_tool(monkeypatch, b"x")
    def fetch(url, dest):
        raise OSError("offline")
    with pytest.raises(ProvisionError, match="could not be fetched"):
        provision.ensure("fake-tool", fetch=fetch)


def test_only_https_downloads_are_allowed(tmp_path):
    with pytest.raises(ProvisionError, match="https"):
        provision._fetch("http://example.invalid/x", tmp_path / "x")


def test_every_pinned_asset_is_https_with_a_64_hex_checksum():
    for tool in provision.TOOLS.values():
        for asset in tool.assets.values():
            assert asset.url.startswith("https://") and len(asset.sha256) == 64 and int(asset.sha256, 16) >= 0


def test_npm_tools_ship_a_lockfile_with_integrity_hashes():
    for name in ("typescript", "python"):
        text = (provision.LOCKS / name / "package-lock.json").read_text()
        assert text.count('"integrity"') >= 10
