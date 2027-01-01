from pathlib import Path

from aletheore.call_edges import build_call_graph
from aletheore.function_facts import build, engine, scan, store

FILES = {
    "svc/a.py": "def handler(x):\n    if not x:\n        raise ValueError('no')\n    return helper(x)\n\ndef helper(x):\n    return x\n",
    "web/r.ts": "export function r(req, res) { res.status(404).json({}); }\n",
    "j/Api.java": "class Api { int f() { return g(); } int g() { return 1; } }\n",
    "go/m.go": "package m\nfunc F() int { return G() }\nfunc G() int { return 1 }\n",
    "rs/lib.rs": "pub fn f() -> i32 { g() }\npub fn g() -> i32 { 1 }\n",
}


def _repo(tmp_path: Path) -> Path:
    for rel, body in FILES.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    return tmp_path


def test_scan_populates_function_facts_for_every_language_fixture(tmp_path: Path):
    repo = _repo(tmp_path)
    stats = scan.refresh(repo, build_call_graph(repo))
    assert stats is not None and stats.parsed == 5 and stats.failed == 0
    got = {f.file: f for f in store.load(repo)}
    assert set(got) == set(FILES)
    handler = [fn for fn in got["svc/a.py"].functions if fn.qualified_name == "handler"][0]
    assert handler.calls[-1].resolved_name == "helper" and handler.raises[0].exc_type == "ValueError"
    assert got["web/r.ts"].functions[0].returns[0].status == "404"


def test_second_scan_reuses_unchanged_file_facts(tmp_path: Path, monkeypatch):
    repo = _repo(tmp_path)
    scan.refresh(repo, build_call_graph(repo))
    parsed: list[str] = []
    real = engine.extract_file
    monkeypatch.setattr(build, "extract_file", lambda path, src, spec, root=None: parsed.append(path) or real(path, src, spec, root))
    (repo / "svc" / "a.py").write_text(FILES["svc/a.py"] + "\ndef extra():\n    return 1\n")
    stats = scan.refresh(repo, build_call_graph(repo))
    assert parsed == ["svc/a.py"] and (stats.parsed, stats.reused) == (1, 4)
    assert any(fn.qualified_name == "extra" for f in store.load(repo, "svc/a.py") for fn in f.functions)


def test_a_new_extractor_version_reparses_files_that_did_not_change(tmp_path: Path, monkeypatch):
    repo = _repo(tmp_path)
    scan.refresh(repo, build_call_graph(repo))
    assert scan.refresh(repo, build_call_graph(repo)).reused == 5
    monkeypatch.setattr(scan, "EXTRACTOR_VERSION", "next")
    stats = scan.refresh(repo, build_call_graph(repo))
    assert (stats.parsed, stats.reused) == (5, 0)


def test_one_language_failure_does_not_block_others(tmp_path: Path, monkeypatch):
    repo = _repo(tmp_path)
    real = engine.extract_file

    def flaky(path, src, spec, root=None):
        if path.endswith(".go"):
            raise RuntimeError("grammar blew up")
        return real(path, src, spec, root)

    monkeypatch.setattr(build, "extract_file", flaky)
    stats = scan.refresh(repo, build_call_graph(repo))
    assert stats.failed == 1 and stats.failed_languages == ("go",)
    assert {f.file: f.skipped for f in store.load(repo)} == {**dict.fromkeys(FILES, ""), "go/m.go": "failed"}


def test_disabled_by_environment(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ALETHEORE_NO_FUNCTION_FACTS", "1")
    repo = _repo(tmp_path)
    assert scan.refresh(repo, build_call_graph(repo)) is None and store.load(repo) == []


def test_a_real_scan_writes_facts_and_the_surfaces_read_them(tmp_path: Path):
    from aletheore.code_graph.store import SQLiteCodeGraphStore, default_code_graph_path
    from aletheore.mcp_server import _function_card
    from aletheore.tool_router import _facts_pack
    from tests.test_code_graph_scan import make, scan

    repo = make(tmp_path)
    scan(repo)
    names = {fn.qualified_name for f in store.load(repo) for fn in f.functions}
    assert {"f", "g", "h"} <= names

    s = SQLiteCodeGraphStore(default_code_graph_path(repo), read_only=True)
    try:
        sym = s.symbols_named("g")[0]
    finally:
        s.close()
    card = _function_card(repo, sym)
    assert card is not None and "g  (a.py:5-6)" in card and "f()" in card

    pack = _facts_pack("What does g do when it runs and what does it call?", repo)
    assert pack is not None and "g  (a.py" in pack
    assert _facts_pack("anything", tmp_path / "nowhere") is None


def test_router_is_unchanged_when_the_index_has_no_facts(tmp_path: Path):
    from aletheore.tool_router import _facts_pack

    (tmp_path / "x.py").write_text("def f():\n    return 1\n")
    assert _facts_pack("how does f work in this project", tmp_path) is None


def test_worker_setting_is_opt_in(monkeypatch):
    monkeypatch.delenv("ALETHEORE_FACTS_WORKERS", raising=False)
    assert scan._workers() == 1
    monkeypatch.setenv("ALETHEORE_FACTS_WORKERS", "3")
    assert scan._workers() == 3
    monkeypatch.setenv("ALETHEORE_FACTS_WORKERS", "auto")
    assert 1 <= scan._workers() <= scan.MAX_WORKERS
    monkeypatch.setenv("ALETHEORE_FACTS_WORKERS", "junk")
    assert scan._workers() == 1


def test_pool_and_serial_paths_give_the_same_facts(tmp_path: Path, monkeypatch):
    # 45 files is past PARALLEL_MIN_FILES; pytest's own main guard makes the spawn re-import safe
    for i in range(45):
        (tmp_path / f"m{i}.py").write_text(f"def f{i}(x):\n    if not x:\n        raise ValueError('no')\n    return g{i}(x)\n\ndef g{i}(x):\n    return x\n")
    monkeypatch.setenv("ALETHEORE_FACTS_WORKERS", "1")
    scan.refresh(tmp_path, build_call_graph(tmp_path))
    serial = store.load(tmp_path)
    (tmp_path / ".aletheore").rename(tmp_path / "old")
    monkeypatch.setenv("ALETHEORE_FACTS_WORKERS", "3")
    scan.refresh(tmp_path, build_call_graph(tmp_path))
    assert store.load(tmp_path) == serial and len(serial) == 45


def test_the_facts_pack_is_built_only_by_the_branches_that_use_it(tmp_path: Path, monkeypatch):
    from aletheore import tool_router
    from aletheore.tool_router import Route

    calls = []
    monkeypatch.setattr(tool_router, "_facts_pack", lambda question, repo: calls.append(question) or "PACK")
    # An open-ended question with no file to anchor it, asked without semantic search, ends in the low-confidence reply: no pack.
    monkeypatch.setattr(
        tool_router, "route",
        lambda question, target, paths: Route("low", reason="needs a file path", tool="aletheore_imports"),
    )
    evidence = {"repository": {"modules": []}}
    question = "explain how every part of the whole application hangs together at a high level today"
    result = tool_router.answer(question, None, evidence, tmp_path)
    assert result["confidence"] == "low" and calls == []

    # With nothing else to answer from, the pack is the answer, and it is built once.
    monkeypatch.setattr(
        tool_router, "route",
        lambda question, target, paths: Route("none", reason=tool_router._NO_INTENT_REASON),
    )
    result = tool_router.answer("how does the user update flow work in this project", None, evidence, tmp_path)
    assert result["answer"] == "PACK" and len(calls) == 1


def test_a_failed_rebuild_drops_the_previous_facts_instead_of_serving_them(tmp_path: Path, monkeypatch):
    repo = _repo(tmp_path)
    scan.refresh(repo, build_call_graph(repo))
    assert store.load(repo)
    (repo / "svc" / "a.py").write_text("def renamed():\n    return 2\n", encoding="utf-8")

    def broken(*_args, **_kwargs):
        raise RuntimeError("constant table failed")

    monkeypatch.setattr(scan.constants, "build_constant_table", broken)
    assert scan.refresh(repo, build_call_graph(repo)) is None
    assert store.load(repo) == []


def test_turning_the_pass_off_drops_facts_from_an_earlier_scan(tmp_path: Path, monkeypatch):
    repo = _repo(tmp_path)
    scan.refresh(repo, build_call_graph(repo))
    assert store.load(repo)
    monkeypatch.setenv("ALETHEORE_NO_FUNCTION_FACTS", "1")
    assert scan.refresh(repo, build_call_graph(repo)) is None
    assert store.load(repo) == []
