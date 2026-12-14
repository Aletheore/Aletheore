import os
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


def _resolve(tool, runtime=None):
    return f"/cache/{tool}"


def _runtime(name):
    return {"PATH": f"/cache/{name}/bin"}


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
    return run_indexers(repo, tmp_path / "out", mode, resolve=_resolve, runtime=_runtime, say=lambda *_: None, **kw)


def test_all_mode_runs_every_language_present(tmp_path, monkeypatch):
    repo = _repo(tmp_path, "tsconfig.json", "go.mod", "pom.xml", "Cargo.toml", "pyproject.toml", "Gemfile",
                 "compile_commands.json", "App.csproj")
    (tmp_path / "A.java").write_text("class A {}")

    def runner(argv, **kw):
        plugin = [a for a in argv if a.startswith("-Xplugin:scip")]
        if plugin:
            Path(plugin[0].split("-targetroot:")[1], "s.semanticdb").write_bytes(b"s")
            return subprocess.CompletedProcess(argv, 1, "", "")
        if "aggregate" in argv:
            Path(argv[argv.index("--output") + 1]).write_bytes(b"x")
            return subprocess.CompletedProcess(argv, 0, "", "")
        return _writes_output(argv)
    paths, notes = _run(repo, tmp_path, runner=runner)
    assert {p.stem for p in paths} == {"typescript", "go", "java", "rust", "python", "ruby", "cpp", "csharp"} and notes == []


def test_safe_mode_skips_tools_that_run_the_project_build_and_says_so(tmp_path):
    repo = _repo(tmp_path, "go.mod", "Cargo.toml", "App.csproj")
    paths, notes = _run(repo, tmp_path, "safe", )
    assert [p.stem for p in paths] == ["go"]
    assert sum("not run" in n and "build" in n for n in notes) == 2


def test_off_mode_runs_nothing(tmp_path):
    paths, notes = run_indexers(_repo(tmp_path, "go.mod"), tmp_path / "out", "off", resolve=_boom, runtime=_boom, runner=_boom)
    assert paths == [] and notes == []


def test_only_languages_with_a_marker_are_run(tmp_path):
    paths, _ = _run(_repo(tmp_path, "go.mod"), tmp_path)
    assert [p.stem for p in paths] == ["go"]


def test_a_runtime_that_cannot_be_fetched_is_a_note_and_the_tool_is_not_fetched(tmp_path):
    def runtime(name):
        raise ProvisionError("go runtime could not be fetched (URLError)")
    paths, notes = run_indexers(_repo(tmp_path, "go.mod"), tmp_path / "out", "all", resolve=_boom, runtime=runtime, runner=_boom, say=lambda *_: None)
    assert paths == [] and any("go exact analysis unavailable (go runtime could not be fetched" in n for n in notes)


def test_ruby_and_cpp_need_no_runtime(tmp_path):
    needed = []
    run_indexers(_repo(tmp_path, "Gemfile", "compile_commands.json"), tmp_path / "out", "all", resolve=_resolve,
                 runtime=lambda n: needed.append(n) or {}, runner=_writes_output, say=lambda *_: None)
    assert needed == []


def test_a_tool_that_cannot_be_fetched_is_a_note_and_the_rest_still_run(tmp_path):
    def resolve(tool, runtime=None):
        if tool == "scip-go":
            raise ProvisionError("could not be fetched (URLError)")
        return f"/cache/{tool}"
    repo = _repo(tmp_path, "go.mod", "tsconfig.json")
    paths, notes = run_indexers(repo, tmp_path / "out", "all", resolve=resolve, runtime=_runtime, runner=_writes_output, say=lambda *_: None)
    assert [p.stem for p in paths] == ["typescript"] and any("go exact analysis unavailable (could not be fetched" in n for n in notes)


def test_notes_never_name_a_tool(tmp_path):
    def resolve(tool, runtime=None):
        raise ProvisionError("not downloaded yet")
    repo = _repo(tmp_path, "go.mod", "pom.xml", "tsconfig.json")
    _, notes = run_indexers(repo, tmp_path / "out", "all", resolve=resolve, runtime=_runtime, runner=_boom, say=lambda *_: None)
    for n in notes:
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
    run_indexers(_repo(tmp_path, "go.mod"), tmp_path / "out", "all", resolve=_resolve, runtime=_runtime,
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
    assert Path(path).read_bytes() == b"binary"
    if os.name != "nt":
        assert Path(path).stat().st_mode & 0o100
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


# --- runtimes ---------------------------------------------------------------------------------------------------

def test_every_runtime_is_pinned_for_every_supported_platform():
    pins = provision._runtime_pins()
    assert set(pins) == {"node", "go", "jdk", "dotnet", "rust"}
    for name, pin in pins.items():
        wanted = {"darwin-arm64", "darwin-x86_64", "linux-x86_64", "linux-arm64"} | ({"windows-x86_64"} if name != "rust" else set())
        assert wanted <= set(pin["assets"]), name
        for asset in pin["assets"].values():
            digest = asset.get("sha256") or asset["sha512"]
            assert asset["url"].startswith("https://") and len(digest) in (64, 128)


def test_every_tool_names_a_pinned_runtime_or_none():
    for tool in provision.TOOLS.values():
        assert all(r in provision._runtime_pins() for r in provision.runtimes_for(tool.runtime))


def test_runtime_download_is_verified_extracted_and_cached(cache, monkeypatch):
    import hashlib, io, tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        data = b"#!/bin/sh\n"
        info = tarfile.TarInfo("go/bin/go")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    blob = buf.getvalue()
    monkeypatch.setattr(provision, "_runtime_pins", lambda: {"go": {"version": "9.9", "assets": {
        "darwin-arm64": {"url": "https://example.invalid/go.tar.gz", "sha256": hashlib.sha256(blob).hexdigest()}}}})
    env = provision.ensure_runtime("go", fetch=lambda url, dest: dest.write_bytes(blob))
    assert Path(env["GOROOT"]).name == "go" and (Path(env["GOROOT"]) / "bin" / "go").is_file()
    assert provision.ensure_runtime("go", fetch=_boom) == env


def test_runtime_with_a_bad_checksum_is_discarded(cache, monkeypatch):
    monkeypatch.setattr(provision, "_runtime_pins", lambda: {"go": {"version": "9.9", "assets": {
        "darwin-arm64": {"url": "https://example.invalid/go.tar.gz", "sha512": "0" * 128}}}})
    with pytest.raises(ProvisionError, match="checksum"):
        provision.ensure_runtime("go", fetch=lambda url, dest: dest.write_bytes(b"nope"))
    assert not list(cache.glob("*runtime*")) and not list(cache.glob(".runtime*"))


def test_runtime_archive_with_an_escaping_path_is_refused(cache, monkeypatch):
    import hashlib, io, zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../escape.txt", "x")
    blob = buf.getvalue()
    monkeypatch.setattr(provision, "_runtime_pins", lambda: {"go": {"version": "9.9", "assets": {
        "darwin-arm64": {"url": "https://example.invalid/go.zip", "sha256": hashlib.sha256(blob).hexdigest()}}}})
    with pytest.raises(ProvisionError, match="unsafe"):
        provision.ensure_runtime("go", fetch=lambda url, dest: dest.write_bytes(blob))
    assert not (cache.parent / "escape.txt").exists()


def test_merged_env_puts_managed_runtimes_first():
    env = provision.merged_env({"PATH": "/a", "JAVA_HOME": "/j"}, {"PATH": "/b"}, None)
    assert env["PATH"].startswith("/a" + __import__("os").pathsep + "/b") and env["JAVA_HOME"] == "/j"


def test_the_dotnet_tool_is_found_under_its_install_folder(cache):
    assert provision._entry(provision.TOOLS["scip-dotnet"]).parent.name == "bin"




def _java_repo(tmp_path):
    for rel in ("a/src/main/java/p/A.java", "a/src/test/java/p/ATest.java", "b/src/main/java/q/B.java",
                "a/target/gen/Gen.java", "a/src/main/java/module-info.java"):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("class X {}")
    (tmp_path / "pom.xml").write_text("<project/>")
    return tmp_path


def test_java_sources_are_each_modules_main_sources_without_tests_build_output_or_module_info(tmp_path):
    from aletheore.scip.run import java_sources
    names = [p.name for p in java_sources(_java_repo(tmp_path))]
    assert names == ["A.java", "B.java"]


def test_java_without_a_main_source_folder_compiles_every_java_file(tmp_path):
    from aletheore.scip.run import java_sources
    (tmp_path / "Loose.java").write_text("class L {}")
    assert [p.name for p in java_sources(tmp_path)] == ["Loose.java"]


def test_java_compiles_with_the_plugin_then_combines_the_shards_and_never_runs_a_build(tmp_path):
    repo = _java_repo(tmp_path / "repo")
    seen = []

    def runner(argv, **kw):
        seen.append(argv)
        if "aggregate" in argv:
            Path(argv[argv.index("--output") + 1]).write_bytes(b"x")
        else:
            shards = Path([a for a in argv if a.startswith("-Xplugin:scip")][0].split("-targetroot:")[1])
            (shards / "shard.semanticdb").write_bytes(b"s")
        return subprocess.CompletedProcess(argv, 1 if "aggregate" not in argv else 0, "", "")  # javac exits 1 on missing deps
    paths, notes = run_indexers(repo, tmp_path / "out", "safe", resolve=_resolve, runtime=_runtime, runner=runner, say=lambda *_: None)
    assert [p.stem for p in paths] == ["java"] and notes == []
    javac, agg = seen
    assert Path(javac[0]).stem == "javac" and "-proc:none" in javac and any(a.startswith("@") for a in javac)
    assert agg[1] == "aggregate" and not any("mvn" in a or "gradle" in a for a in javac + agg)


def test_java_with_no_compiler_output_is_a_note(tmp_path):
    repo = _java_repo(tmp_path / "repo")
    runner = lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "")  # noqa: E731
    paths, notes = run_indexers(repo, tmp_path / "out", "safe", resolve=_resolve, runtime=_runtime, runner=runner, say=lambda *_: None)
    assert paths == [] and any("java exact analysis produced no index" in n for n in notes)


def test_python_does_not_depend_on_git_for_a_project_version(tmp_path):
    seen = []
    _run(_repo(tmp_path, "pyproject.toml"), tmp_path, runner=lambda argv, **kw: seen.append(argv) or _writes_output(argv))
    assert seen[0][seen[0].index("--project-version") + 1] == "0"


def test_a_java_dependency_that_cannot_be_fetched_is_a_note_not_a_crash(tmp_path):
    def resolve(tool, runtime=None):
        if tool == "protobuf-java":
            raise ProvisionError("could not be fetched (URLError)")
        return f"/cache/{tool}"
    (tmp_path / "pom.xml").write_text("<project/>")
    (tmp_path / "A.java").write_text("class A {}")
    paths, notes = run_indexers(tmp_path, tmp_path / "out", "all", resolve=resolve, runtime=_runtime, runner=_boom, say=lambda *_: None)
    assert paths == [] and any("java exact analysis unavailable" in n for n in notes)


def test_a_runtime_without_a_bin_folder_puts_its_own_folder_on_path(tmp_path):
    """The Windows Node archive keeps node.exe and npm.cmd at its top level, with no bin folder."""
    (tmp_path / "node.exe").write_text("")
    assert provision._runtime_env("node", tmp_path)["PATH"] == str(tmp_path)
    (tmp_path / "bin").mkdir()
    assert provision._runtime_env("node", tmp_path)["PATH"] == str(tmp_path / "bin")


def test_a_tar_archive_with_an_escaping_path_is_refused(cache, monkeypatch):
    import hashlib, io, tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("../escape.txt")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    blob = buf.getvalue()
    monkeypatch.setattr(provision, "_runtime_pins", lambda: {"go": {"version": "9.9", "assets": {
        "darwin-arm64": {"url": "https://example.invalid/go.tar.gz", "sha256": hashlib.sha256(blob).hexdigest()}}}})
    with pytest.raises(ProvisionError, match="unsafe"):
        provision.ensure_runtime("go", fetch=lambda url, dest: dest.write_bytes(blob))
    assert not (cache.parent / "escape.txt").exists()


def test_the_shipped_npm_lockfiles_carry_no_known_vulnerable_glob():
    import json
    lock = json.loads((provision.LOCKS / "python" / "package-lock.json").read_text())
    version = tuple(int(x) for x in lock["packages"]["node_modules/glob"]["version"].split("."))
    assert version >= (14, 0, 6)  # GHSA-c6wh-w8c3-cv3g is fixed there; 7.x has no fix
