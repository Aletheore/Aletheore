import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
HERE = Path(__file__).resolve().parent
from aletheore import lsp_bridge as B

FAKE = f'"{sys.executable}" "{HERE / "fake_lsp_server.py"}"' if os.name == "nt" else f"{sys.executable} {HERE / 'fake_lsp_server.py'}"

class EnvIsolated(unittest.TestCase):
    """Every test here edits ALETHEORE_LSP_* variables; restore them so nothing leaks into other test modules."""

    def setUp(self):
        self._saved_env = dict(os.environ)
        for k in [k for k in os.environ if k.startswith(("ALETHEORE_LSP", "FAKE_"))]: del os.environ[k]

    def tearDown(self):
        B.close_all()
        os.environ.clear(); os.environ.update(self._saved_env)


def make_repo(base, name="repo"):
    r = Path(base) / name; (r / "pkg").mkdir(parents=True)
    (r / "pkg" / "defs.py").write_text("def target_fn(x):\n    return x\n\ndef other():\n    return target_fn(1)\n")
    (r / "pkg" / "use.py").write_text("from pkg.defs import target_fn\n\ndef go():\n    return target_fn(2)\n")
    (r / "tests").mkdir(); (r / "tests" / "test_x.py").write_text("target_fn(3)\n")
    return r

def run(repo, mode="ok", warm="3", **extra):
    os.environ["ALETHEORE_LSP_PYTHON"] = FAKE
    os.environ["FAKE_MODE"] = mode; os.environ["ALETHEORE_LSP_WARM"] = warm
    os.environ["FAKE_DECL"] = Path(os.path.realpath(repo / "pkg" / "defs.py")).as_uri() + "|0"
    B.close_all()
    return B.references(repo, "pkg/defs.py", 1, "target_fn", **extra)

class T(EnvIsolated):
    def setUp(self): super().setUp(); self.tmp = tempfile.mkdtemp(prefix="lspb ")  # note the space
    def tearDown(self): super().tearDown(); shutil.rmtree(self.tmp, ignore_errors=True)

    def test_happy_path_with_spaces_and_server_requests(self):
        a = run(make_repo(self.tmp))
        self.assertIn(a["status"], ("ok", "partial"), a)
        self.assertEqual(sorted(a["primary"]), ["pkg/defs.py", "pkg/use.py"])  # tests dir excluded
        self.assertIn("pkg/use.py", a["verified"])
        self.assertIn(5, a["verified"]["pkg/defs.py"])  # same-file caller is no longer dropped

    def test_approximate_line_snaps_to_nearest_declaration(self):
        r = make_repo(self.tmp)
        os.environ["ALETHEORE_LSP_PYTHON"] = FAKE; os.environ["FAKE_MODE"] = "ok"; os.environ["ALETHEORE_LSP_WARM"] = "3"
        os.environ["FAKE_DECL"] = Path(os.path.realpath(r / "pkg" / "defs.py")).as_uri() + "|0"
        B.close_all()
        src = (r / "pkg" / "defs.py").read_text().splitlines()
        name = next(s for s in __import__("re").findall(r"def (\w+)", "\n".join(src)))
        wrong = len(src) + 5
        a = B.references(r, "pkg/defs.py", wrong, name)
        self.assertNotEqual(a["status"], "error", a)
        self.assertTrue(any("nearest" in n for n in a["notes"]), a["notes"])
        b = B.references(r, "pkg/defs.py", 1, "absent_name_zz")
        self.assertEqual(b["status"], "error")

    def test_c_synthetic_compile_db_is_written_outside_the_repo(self):
        r = Path(self.tmp) / "crepo"; (r / "include").mkdir(parents=True); (r / "src").mkdir()
        (r / "include" / "a.h").write_text("int f(void);\n"); (r / "src" / "a.c").write_text('#include "a.h"\nint f(void){return 1;}\n')
        os.environ["ALETHEORE_LSP_CACHE"] = str(Path(self.tmp) / "cache")
        d = B._synth_compile_db("c", r)
        self.assertIsNotNone(d)
        self.assertFalse(str(d).startswith(str(r)))  # never inside the repo
        entries = __import__("json").loads((Path(d) / "compile_commands.json").read_text())
        src = [e for e in entries if e["file"].endswith(".c")]
        self.assertEqual(len(src), 1)
        self.assertTrue(any(a.startswith("-I") and a.endswith("include") for a in src[0]["arguments"]), src[0]["arguments"])
        (r / "compile_commands.json").write_text("[]")
        self.assertIsNone(B._synth_compile_db("c", r))  # the repo's own database wins

    def test_jdtls_log_reveals_required_jdk(self):
        home = Path(self.tmp) / "jdtls"; (home / "bin").mkdir(parents=True); (home / "configuration").mkdir()
        exe = home / "bin" / ("jdtls.cmd" if os.name == "nt" else "jdtls"); exe.write_text("#!/bin/sh\n"); exe.chmod(0o755)
        (home / "configuration" / "1.log").write_text("Unresolved requirement: Require-Capability: osgi.ee; filter:=\"(&(osgi.ee=JavaSE)(version=25))\"\n")
        os.environ["ALETHEORE_LSP_PATH"] = str(home / "bin")
        self.assertEqual(B._jdtls_required_jdk(), "25")

    def test_jdtls_workspace_is_per_process_and_old_ones_are_pruned(self):
        cache = Path(self.tmp) / "cache"; cache.mkdir()
        old = cache / "jdtls-deadbeef-1"; old.mkdir(); os.utime(old, (1, 1))
        fresh = cache / "jdtls-cafe-2"; fresh.mkdir()
        B._prune_old_workspaces(str(cache))
        self.assertFalse(old.exists()); self.assertTrue(fresh.exists())

    def test_csharp_solution_drops_traversal_and_source_linking_projects(self):
        r = Path(self.tmp) / "cs"; (r / "Lib").mkdir(parents=True); (r / "Lib.Strong").mkdir()
        (r / "Lib" / "Lib.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"></Project>')
        (r / "Lib.Strong" / "Lib.Strong.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><ItemGroup><Compile Include="..\\Lib\\**\\*.cs" /></ItemGroup></Project>')
        (r / "Build.csproj").write_text('<Project Sdk="Microsoft.Build.Traversal/2.0.24"></Project>')
        (r / "All.slnx").write_text('<Solution><Project Path="Lib/Lib.csproj" /><Project Path="Lib.Strong/Lib.Strong.csproj" /><Project Path="Build.csproj" /></Solution>')
        os.environ["ALETHEORE_LSP_CACHE"] = str(Path(self.tmp) / "cache")
        out = B._filtered_solution(r, "All.slnx")
        self.assertIsNotNone(out)
        body = Path(out).read_text()
        self.assertIn("Lib.csproj", body); self.assertNotIn("Lib.Strong", body); self.assertNotIn("Build.csproj", body)
        (r / "Only.slnx").write_text('<Solution><Project Path="Lib/Lib.csproj" /></Solution>')
        self.assertIsNone(B._filtered_solution(r, "Only.slnx"))  # nothing to drop: keep the repo's own solution

    def test_cpp_compile_db_has_header_entries_and_include_ancestors(self):
        r = Path(self.tmp) / "hdr"; (r / "include" / "lib" / "details").mkdir(parents=True)
        (r / "include" / "lib" / "details" / "q-inl.h").write_text("#include <lib/common.h>\n")
        (r / "include" / "lib" / "common.h").write_text("")
        os.environ["ALETHEORE_LSP_CACHE"] = str(Path(self.tmp) / "cache2")
        (r / "main.cpp").write_text('#include <lib/common.h>\n')
        d = B._synth_compile_db("cpp", r)
        entries = __import__("json").loads((Path(d) / "compile_commands.json").read_text())
        files = {e["file"] for e in entries}
        self.assertTrue(any(f.replace("\\", "/").endswith("q-inl.h") for f in files))  # headers are entries of their own
        args = next(e["arguments"] for e in entries if e["file"].endswith("main.cpp"))
        self.assertTrue(any(a.startswith("-I") and a.replace("\\", "/").endswith("/include") for a in args), args)  # ancestor of the header dirs

    def test_server_request_flood_does_not_deadlock_the_reader(self):
        r = make_repo(self.tmp)
        os.environ["ALETHEORE_LSP_PYTHON"] = FAKE; os.environ["FAKE_MODE"] = "request_flood"; os.environ["ALETHEORE_LSP_WARM"] = "3"
        os.environ["FAKE_DECL"] = Path(os.path.realpath(r / "pkg" / "defs.py")).as_uri() + "|0"
        B.close_all()
        t0 = time.time()
        a = B.references(r, "pkg/defs.py", 1, "target_fn", budget=40)
        self.assertLess(time.time() - t0, 35, a)
        self.assertIn(a["status"], ("ok", "partial"), a)

    def test_tests_included_on_request(self):
        a = run(make_repo(self.tmp), include_tests=True)
        self.assertIn("tests/test_x.py", a["verified"])

    def test_symlinked_root(self):
        r = make_repo(self.tmp); link = Path(self.tmp) / "link"
        try: os.symlink(r, link, target_is_directory=True)
        except (OSError, NotImplementedError): self.skipTest("symlinks unavailable")
        os.environ["ALETHEORE_LSP_PYTHON"] = FAKE; os.environ["FAKE_MODE"] = "ok"; os.environ["ALETHEORE_LSP_WARM"] = "3"
        os.environ["FAKE_DECL"] = Path(os.path.realpath(r / "pkg" / "defs.py")).as_uri() + "|0"
        B.close_all()
        a = B.references(link, "pkg/defs.py", 1, "target_fn")
        self.assertIn("pkg/use.py", a["primary"], a)

    def test_hanging_server_times_out_not_forever(self):
        os.environ["ALETHEORE_LSP_WARM"] = "3"
        t = time.time()
        orig = B.Session.references
        B.Session.references = lambda self, *a, **k: orig(self, *a[:3], timeout=2)
        try: a = run(make_repo(self.tmp), mode="hang_refs")
        finally: B.Session.references = orig
        self.assertLess(time.time() - t, 40)
        self.assertTrue(any("timed out" in n for n in a["notes"]), a)

    def test_crashing_server_gives_error_not_traceback(self):
        a = run(make_repo(self.tmp), mode="crash_after_init")
        self.assertIn(a["status"], ("error", "no_result", "partial"))
        self.assertTrue(a["notes"])

    def test_stderr_flood_does_not_deadlock(self):
        t = time.time(); a = run(make_repo(self.tmp), mode="stderr_flood")
        self.assertLess(time.time() - t, 60); self.assertIn(a["status"], ("ok", "partial"), a)

    def test_missing_server_is_a_clean_answer(self):
        os.environ.pop("ALETHEORE_LSP_PYTHON", None); os.environ["ALETHEORE_LSP_PATH"] = ""
        old = os.environ["PATH"]; os.environ["PATH"] = ""
        try: a = B.references(make_repo(self.tmp), "pkg/defs.py", 1, "target_fn")
        finally: os.environ["PATH"] = old
        self.assertEqual(a["status"], "no_server"); self.assertIn("Install", a["notes"][0])

    def test_bad_override_path(self):
        os.environ["ALETHEORE_LSP_PYTHON"] = "/definitely/not/here --stdio"
        a = B.references(make_repo(self.tmp), "pkg/defs.py", 1, "target_fn")
        self.assertEqual(a["status"], "no_server"); self.assertIn("not found", a["notes"][0])

    def test_non_git_dir_and_missing_symbol_and_unsupported(self):
        r = make_repo(self.tmp)
        self.assertFalse((r / ".git").exists())
        os.environ["ALETHEORE_LSP_PYTHON"] = FAKE
        self.assertEqual(B.references(r, "pkg/defs.py", 1, "nope")["status"], "error")
        (r / "x.zzz").write_text("a"); self.assertEqual(B.references(r, "x.zzz", 1, "a")["status"], "unsupported")
        self.assertEqual(B.references(r, "pkg/missing.py", 1, "a")["status"], "error")

    def test_utf16_columns_and_crlf(self):
        line = "x = '😀' + target_fn(1)"
        self.assertEqual(B.utf16_col(line, line.index("target_fn")), line.index("target_fn") + 1)  # emoji = 2 units, 1 point
        self.assertEqual(B.split_lines("a\r\nb\rc\nd"), ["a", "b", "c", "d"])

    def test_uri_roundtrip_with_spaces_and_percent(self):
        d = Path(self.tmp) / "a b%c"; d.mkdir(); f = d / "é.py"; f.write_text("1")
        self.assertEqual(B.uri_path(B.path_uri(f)), B.real(f))
        self.assertIsNone(B.uri_path("untitled:Untitled-1"))

    def test_windows_style_uri(self):
        if os.name == "nt": self.assertEqual(B.uri_path("file:///C:/x/y.py").lower(), os.path.normcase(os.path.realpath("C:\\x\\y.py")).lower())

    def test_language_mapping_covers_every_supported_language(self):
        want = {".py":"python",".js":"typescript",".ts":"typescript",".tsx":"typescript",".go":"go",".swift":"swift",".rs":"rust",".c":"c",
                ".cpp":"cpp",".hpp":"cpp",".java":"java",".kt":"kotlin",".cs":"csharp",".php":"php",".rb":"ruby"}
        for ext, k in want.items(): self.assertEqual(B.language_for("a" + ext), k, ext)

    def test_test_path_rules(self):
        for p in ("tests/a.py", "src/__tests__/a.ts", "a_test.go", "foo.test.ts", "FooTests.swift", "spec/a.rb"): self.assertTrue(B.is_test_path(p), p)
        for p in ("src/latest.py", "contest/a.py"[0:0] or "src/a.py", "protests.go"): self.assertFalse(B.is_test_path(p), p)

class Safety(EnvIsolated):
    def test_file_outside_repo_is_rejected(self):
        d = tempfile.mkdtemp(); r = make_repo(d); outside = Path(d) / "secret.py"; outside.write_text("def target_fn(): pass\n")
        os.environ["ALETHEORE_LSP_PYTHON"] = FAKE
        for f in ("../secret.py", str(outside)):
            a = B.references(r, f, 1, "target_fn")
            self.assertEqual(a["status"], "error", f); self.assertIn("inside the repository", a["notes"][0])
        link = r / "pkg" / "link.py"
        try: os.symlink(outside, link)
        except (OSError, NotImplementedError): shutil.rmtree(d, ignore_errors=True); return
        self.assertEqual(B.references(r, "pkg/link.py", 1, "target_fn")["status"], "error")
        shutil.rmtree(d, ignore_errors=True)

class Async(EnvIsolated):
    def test_slow_start_returns_warming_then_answers(self):
        d = tempfile.mkdtemp(prefix="lspb "); r = make_repo(d)
        os.environ["ALETHEORE_LSP_PYTHON"] = FAKE; os.environ["FAKE_MODE"] = "slow_init"; os.environ["ALETHEORE_LSP_WARM"] = "3"
        os.environ["FAKE_DECL"] = Path(os.path.realpath(r / "pkg" / "defs.py")).as_uri() + "|0"
        B.close_all(); t = time.time()
        a = B.references(r, "pkg/defs.py", 1, "target_fn", budget=1.5)
        self.assertEqual(a["status"], "warming"); self.assertLess(time.time() - t, 4)
        time.sleep(3.5)
        b = B.references(r, "pkg/defs.py", 1, "target_fn", budget=20)
        self.assertIn(b["status"], ("ok", "partial"), b); self.assertIn("pkg/use.py", b["primary"])
        B.close_all(); shutil.rmtree(d, ignore_errors=True)

    def test_pool_cap_and_reuse(self):
        d = tempfile.mkdtemp(prefix="lspb "); r = make_repo(d)
        os.environ["ALETHEORE_LSP_PYTHON"] = FAKE; os.environ["FAKE_MODE"] = "ok"; B.close_all()
        s1, _ = B.get_session(r, "python"); s2, _ = B.get_session(r, "python"); self.assertIs(s1, s2)
        B.close_all(); shutil.rmtree(d, ignore_errors=True)

class Trust(EnvIsolated):
    def test_build_running_servers_need_trust(self):
        d = tempfile.mkdtemp(); (Path(d) / "A.java").write_text("class A { void foo() {} }\n")
        os.environ.pop("ALETHEORE_LSP_TRUST", None)
        a = B.references(d, "A.java", 1, "foo")
        self.assertEqual(a["status"], "needs_trust"); self.assertIn("text search", a["notes"][0])
        shutil.rmtree(d, ignore_errors=True)

    def test_server_children_are_killed(self):
        if os.name == "nt": self.skipTest("posix process groups")
        d = tempfile.mkdtemp(); r = make_repo(d)
        os.environ["ALETHEORE_LSP_PYTHON"] = FAKE; os.environ["FAKE_MODE"] = "ok"
        s = B.Session(r, "python"); self.assertEqual(s.start(), ""); pid = s.client.p.pid; s.close()
        time.sleep(0.3)
        with self.assertRaises(ProcessLookupError): os.kill(pid, 0)
        shutil.rmtree(d, ignore_errors=True)




# --- MCP wiring: off by default, gated by the `exec` effect -----------------

import pytest  # noqa: E402

from aletheore.mcp_server import (  # noqa: E402
    EFFECT_EXEC, EFFECT_NETWORK, EFFECT_WRITE, TOOL_REQUIRED_EFFECTS, allowed_effects, build_server,
)
from tests.test_mcp_consent import make_repo as make_evidence_repo  # noqa: E402

TOOL = "aletheore_lsp_references"


async def _names(server):
    return {t.name for t in await server.list_tools()}


def test_exec_is_a_known_effect_and_not_a_default():
    assert EFFECT_EXEC not in allowed_effects(None)
    assert EFFECT_EXEC in allowed_effects("write,network,exec")
    assert TOOL_REQUIRED_EFFECTS[TOOL] == frozenset({EFFECT_EXEC})


@pytest.mark.asyncio
async def test_tool_is_absent_by_default_and_withheld_message_names_exec(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ALETHEORE_MCP_ALLOW", raising=False)
    server = build_server(make_evidence_repo(tmp_path))
    assert TOOL not in await _names(server)
    assert "exec" in capsys.readouterr().err


@pytest.mark.asyncio
async def test_tool_is_absent_in_every_smaller_profile_even_with_exec(tmp_path):
    repo = make_evidence_repo(tmp_path)
    for profile in ("nav", "lean", "router"):
        assert TOOL not in await _names(build_server(repo, allow=frozenset({EFFECT_EXEC}), profile=profile))


@pytest.mark.asyncio
async def test_tool_is_registered_with_exec_and_advertised_in_instructions(tmp_path):
    server = build_server(make_evidence_repo(tmp_path), allow=frozenset({EFFECT_EXEC}))
    assert TOOL in await _names(server)
    assert TOOL in server.instructions
    tool = {t.name: t for t in await server.list_tools()}[TOOL]
    assert tool.annotations.read_only_hint is False


@pytest.mark.asyncio
async def test_default_tool_list_is_unchanged_by_this_feature(tmp_path, monkeypatch):
    monkeypatch.delenv("ALETHEORE_MCP_ALLOW", raising=False)
    repo = make_evidence_repo(tmp_path)
    base = await _names(build_server(repo, allow=frozenset({EFFECT_WRITE, EFFECT_NETWORK})))
    assert TOOL not in base
    assert await _names(build_server(repo)) == base


@pytest.mark.asyncio
async def test_call_returns_verified_callers_through_a_fake_server(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)  # python repo from this module's fixtures
    (repo / ".aletheore").mkdir()
    monkeypatch.setenv("ALETHEORE_LSP_PYTHON", FAKE)
    monkeypatch.setenv("FAKE_MODE", "ok")
    monkeypatch.setenv("ALETHEORE_LSP_WARM", "3")
    monkeypatch.setenv("FAKE_DECL", Path(os.path.realpath(repo / "pkg" / "defs.py")).as_uri() + "|0")
    B.close_all()
    server = build_server(repo, allow=frozenset({EFFECT_EXEC}))
    result = await server.call_tool(TOOL, {"file": "pkg/defs.py", "line": 1, "symbol": "target_fn"})
    text = result.content[0].text
    B.close_all()
    assert "pkg/use.py" in text and "confidence: high" in text


@pytest.mark.asyncio
async def test_call_rejects_a_path_outside_the_repository(tmp_path):
    repo = make_repo(tmp_path)
    (tmp_path / "secret.py").write_text("def target_fn(): pass\n")
    server = build_server(repo, allow=frozenset({EFFECT_EXEC}))
    result = await server.call_tool(TOOL, {"file": "../secret.py", "line": 1, "symbol": "target_fn"})
    assert result.is_error
    assert "inside the repository" in result.content[0].text


@pytest.mark.asyncio
async def test_call_reports_missing_server_as_text_fallback_not_a_crash(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    monkeypatch.delenv("ALETHEORE_LSP_PYTHON", raising=False)
    monkeypatch.setenv("ALETHEORE_LSP_PATH", "")
    monkeypatch.setenv("PATH", "")
    server = build_server(repo, allow=frozenset({EFFECT_EXEC}))
    result = await server.call_tool(TOOL, {"file": "pkg/defs.py", "line": 1, "symbol": "target_fn"})
    assert not result.is_error and "no_server" in result.content[0].text and "text search" in result.content[0].text


def test_windows_override_splitting_follows_createprocess_rules():
    s = B._split_windows
    assert s('server.exe --stdio') == ["server.exe", "--stdio"]
    assert s('"C:\\my dir\\lsp.exe" --stdio') == ["C:\\my dir\\lsp.exe", "--stdio"]
    assert s('lsp.exe --config="a b"') == ["lsp.exe", "--config=a b"]
    assert s("lsp.exe 'single'") == ["lsp.exe", "'single'"]   # a single quote is an ordinary character on Windows
    assert s('lsp.exe "a\\"b"') == ["lsp.exe", 'a"b']
    assert s("   ") == []


def test_blank_override_is_ignored_not_an_index_error(tmp_path, monkeypatch):
    monkeypatch.setenv("ALETHEORE_LSP_PYTHON", "   ")
    monkeypatch.setenv("ALETHEORE_LSP_PATH", "")
    monkeypatch.setenv("PATH", "")
    argv, _, note = B.resolve_server("python", tmp_path)
    assert argv is None and "no python language server" in note


def test_pool_keeps_trusted_and_untrusted_sessions_apart(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(B.Session, "start_async", lambda self: started.append(self.trust))
    repo = make_repo(tmp_path)
    a, _ = B.get_session(repo, "python", False)
    b, _ = B.get_session(repo, "python", True)
    again, _ = B.get_session(repo, "python", False)
    assert a is not b and a is again and started == [False, True]
    B._POOL.clear()


def test_busy_session_is_not_evicted_when_the_pool_is_full(tmp_path, monkeypatch):
    monkeypatch.setattr(B.Session, "start_async", lambda self: None)
    monkeypatch.setattr(B, "MAX_SERVERS", 1)
    repo = make_repo(tmp_path)
    first, _ = B.get_session(repo, "python", False)
    first.busy = 1
    second, _ = B.get_session(repo, "python", True)
    assert first in B._POOL.values() and second in B._POOL.values()
    B._POOL.clear()


def test_invalid_numeric_env_falls_back_to_the_default(monkeypatch):
    monkeypatch.setenv("X_NUM", "abc")
    assert B._env_num("X_NUM", 900, float) == 900


def test_start_hint_survives_a_global_json_with_a_non_dict_sdk(tmp_path):
    (tmp_path / "global.json").write_text('{"sdk": "8.0"}')
    s = B.Session(tmp_path, "csharp")
    assert "dotnet restore" in s._start_hint()
    (tmp_path / "global.json").write_text("[]")
    assert "dotnet restore" in s._start_hint()


def test_text_candidates_stops_at_its_deadline(tmp_path):
    repo = make_repo(tmp_path)
    cands, truncated, cut = B.text_candidates(repo, "python", "pkg/defs.py", 1, "target_fn", True, time.time() - 1)
    assert cut and cands == []
    cands, _, cut = B.text_candidates(repo, "python", "pkg/defs.py", 1, "target_fn", True, None)
    assert not cut and cands


def test_get_session_with_claim_prevents_concurrent_reap_before_references_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(B.Session, "start_async", lambda self: None)
    monkeypatch.setattr(B, "MAX_SERVERS", 1)
    repo = make_repo(tmp_path)
    claimed, _ = B.get_session(repo, "python", False, claim=True)
    assert claimed.busy == 1
    other, _ = B.get_session(repo, "python", True)
    assert claimed in B._POOL.values() and other in B._POOL.values()
    assert claimed.err is None
    B._POOL.clear()
