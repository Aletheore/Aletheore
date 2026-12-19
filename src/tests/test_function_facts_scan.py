from pathlib import Path

from aletheore.call_edges import build_call_graph
from aletheore.function_facts import engine, scan, store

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
    monkeypatch.setattr(scan, "extract_file", lambda path, src, spec: parsed.append(path) or real(path, src, spec))
    (repo / "svc" / "a.py").write_text(FILES["svc/a.py"] + "\ndef extra():\n    return 1\n")
    stats = scan.refresh(repo, build_call_graph(repo))
    assert parsed == ["svc/a.py"] and (stats.parsed, stats.reused) == (1, 4)
    assert any(fn.qualified_name == "extra" for f in store.load(repo, "svc/a.py") for fn in f.functions)


def test_one_language_failure_does_not_block_others(tmp_path: Path, monkeypatch):
    repo = _repo(tmp_path)
    real = engine.extract_file

    def flaky(path, src, spec):
        if path.endswith(".go"):
            raise RuntimeError("grammar blew up")
        return real(path, src, spec)

    monkeypatch.setattr(scan, "extract_file", flaky)
    stats = scan.refresh(repo, build_call_graph(repo))
    assert stats.failed == 1 and stats.failed_languages == ("go",)
    assert {f.file for f in store.load(repo)} == set(FILES) - {"go/m.go"}


def test_disabled_by_environment(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ALETHEORE_NO_FUNCTION_FACTS", "1")
    repo = _repo(tmp_path)
    assert scan.refresh(repo, build_call_graph(repo)) is None and store.load(repo) == []
