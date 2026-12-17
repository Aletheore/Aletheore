import pytest
import json
import warnings

from typer.testing import CliRunner

from aletheore.call_edges.store import map_call_graph, stored_edges
from aletheore.cli import app
from aletheore.evidence import scan_repository
from aletheore.repo_config import load_repo_config
from aletheore.scip.reader import ROLE_DEFINITION
from tests.scip_fixture import doc, encode_index, occ, sym

PKG = "scip-typescript npm pkg 1.0 "
FOO = PKG + "src/`a.ts`/foo()."
BAR = PKG + "src/`b.ts`/bar()."
F = 17
NO_CHECKS = ["--no-check-vulnerabilities", "--no-scan-git-history", "--no-check-licenses", "--no-map-schema", "--no-map-endpoints", "--no-check-static-analysis"]


def _repo(tmp_path):
    (tmp_path / "a.ts").write_text("export function foo() {\n  bar();\n}\n")
    (tmp_path / "b.ts").write_text("export function bar() {}\n")
    return tmp_path


def _index(tmp_path, name="index.scip"):
    a = doc("a.ts", [occ(0, 16, 19, FOO, ROLE_DEFINITION, enclosing=(0, 0, 2, 1)), occ(1, 2, 5, BAR)], [sym(FOO, F)])
    b = doc("b.ts", [occ(0, 16, 19, BAR, ROLE_DEFINITION, enclosing=(0, 0, 0, 24))], [sym(BAR, F)])
    p = tmp_path / name
    p.write_bytes(encode_index(tool="scip-typescript", version="0.4", documents=[a, b]))
    return p


def test_map_call_graph_without_scip_has_no_scip_key_and_same_edges(tmp_path):
    repo = _repo(tmp_path)
    plain = map_call_graph(repo)
    assert "exact_edges" not in plain
    assert map_call_graph(repo, scip_paths=[]) == plain


def test_map_call_graph_with_scip_marks_exact_edges(tmp_path):
    repo = _repo(tmp_path)
    section = map_call_graph(repo, scip_paths=[_index(tmp_path)])
    assert {(e["caller"], e["callee"], e["confidence"]) for e in stored_edges(section)} == {("foo", "bar", "exact")}
    assert section["exact_edges"]["files_covered"] == 2 and section["exact_edges"]["indexes"][0]["tool"] == "scip-typescript"


def test_corrupt_index_scan_still_succeeds(tmp_path):
    repo = _repo(tmp_path)
    bad = tmp_path / "bad.scip"
    bad.write_bytes(bytes(range(200, 256)) * 3)
    section = map_call_graph(repo, scip_paths=[bad])
    assert section["edges"] == map_call_graph(repo)["edges"]
    assert section["exact_edges"]["indexes"][0]["error"]


def test_oversized_index_is_reported_not_read(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    monkeypatch.setattr("aletheore.scip.merge.MAX_INDEX_BYTES", 10)
    section = map_call_graph(repo, scip_paths=[_index(tmp_path)])
    assert "too large" in section["exact_edges"]["indexes"][0]["error"]


def test_cli_scip_flag_prints_coverage_line(tmp_path):
    repo = _repo(tmp_path)
    idx = _index(tmp_path)
    result = CliRunner().invoke(app, ["scan", str(repo), "--yes", *NO_CHECKS, "--exact-index", str(idx)])
    assert result.exit_code == 0, result.output
    assert "Exact edges" in result.output and "2 files" in result.output and "SCIP" not in result.output and "scip-" not in result.output
    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    assert evidence["repository"]["call_graph"]["exact_edges"]["edges_by_source"]["exact"] == 1


def test_cli_scip_flag_with_missing_file_fails_before_scanning(tmp_path):
    repo = _repo(tmp_path)
    result = CliRunner().invoke(app, ["scan", str(repo), "--yes", *NO_CHECKS, "--exact-index", str(tmp_path / "nope.scip")])
    assert result.exit_code != 0 and "nope.scip" in result.output
    assert not (repo / ".aletheore" / "air.json").exists()


def test_config_scip_index_used_when_flag_absent(tmp_path):
    repo = _repo(tmp_path)
    _index(repo, "idx.scip")
    (repo / ".aletheore.json").write_text(json.dumps({"exact_edges": {"index": ["idx.scip", "missing.scip"]}}))
    section = map_call_graph(repo)  # config is read by scan_repository, not map_call_graph
    assert "exact_edges" not in section
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        evidence = scan_repository(repo, check_vulnerabilities=False, scan_git_history=False, check_licenses=False, map_endpoints=False, map_schema=False, check_static_analysis=False, trust_repo_indexes=True)
    scip = evidence["repository"]["call_graph"]["exact_edges"]
    assert scip["files_covered"] == 2
    assert scip["indexes"][1]["error"]  # the missing one is a note, not a failure


def test_config_scip_index_is_ignored_unless_the_user_trusts_the_repository(tmp_path):
    repo = _repo(tmp_path)
    _index(repo, "idx.scip")
    (repo / ".aletheore.json").write_text(json.dumps({"exact_edges": {"index": ["idx.scip"]}}))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        evidence = scan_repository(repo, check_vulnerabilities=False, scan_git_history=False, check_licenses=False, map_endpoints=False, map_schema=False, check_static_analysis=False)
    assert "exact_edges" not in evidence["repository"]["call_graph"]


def test_config_with_wrong_type_falls_back_to_default(tmp_path):
    (tmp_path / ".aletheore.json").write_text(json.dumps({"exact_edges": ["x"]}))
    assert load_repo_config(tmp_path)["exact_edges"] == {"index": [], "mode": "all"}
    (tmp_path / ".aletheore.json").write_text(json.dumps({"exact_edges": {"index": "a.scip", "mode": "sometimes"}}))
    assert load_repo_config(tmp_path)["exact_edges"] == {"index": [], "mode": "all"}


def test_watch_rebuild_unaffected(tmp_path):
    repo = _repo(tmp_path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        evidence = scan_repository(repo, check_vulnerabilities=False, scan_git_history=False, check_licenses=False, map_endpoints=False, map_schema=False,
                                   check_static_analysis=False, map_call_edges=False, scip_paths=[_index(tmp_path)])
    assert evidence["repository"]["call_graph"] == {"checked": False, "reason": "skipped"}


def test_config_scip_path_outside_the_repository_is_ignored_with_a_warning(tmp_path):
    repo = _repo(tmp_path / "repo") if (tmp_path / "repo").mkdir() is None else None
    outside = _index(tmp_path)  # tmp_path/index.scip, next to the repo, not inside it
    (repo / ".aletheore.json").write_text(json.dumps({"exact_edges": {"index": ["../index.scip", str(outside)]}}))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        evidence = scan_repository(repo, check_vulnerabilities=False, scan_git_history=False, check_licenses=False, map_endpoints=False, map_schema=False, check_static_analysis=False, trust_repo_indexes=True)
    assert "exact_edges" not in evidence["repository"]["call_graph"]
    assert sum("outside the repository" in w for w in evidence["config_warnings"]) == 2


# ---- running installed indexers as part of the scan ----

@pytest.fixture(autouse=True)
def _exact_edges_on(monkeypatch):
    monkeypatch.delenv("ALETHEORE_NO_EXACT_EDGES", raising=False)


def _spy(monkeypatch, tmp_path, produce=True, notes=()):
    calls = []

    def fake(repo, out_dir, mode="safe", **kw):
        calls.append(mode)
        return ([_index(tmp_path, "from-indexer.scip")] if produce else []), list(notes)

    monkeypatch.setattr("aletheore.scip.run.run_indexers", fake)
    return calls


def _scan_cli(repo, *extra):
    return CliRunner().invoke(app, ["scan", str(repo), "--yes", *NO_CHECKS, *extra])


def test_scan_runs_installed_indexers_by_default(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    calls = _spy(monkeypatch, tmp_path)
    result = _scan_cli(repo)
    assert result.exit_code == 0, result.output
    assert calls == ["all"]
    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    assert evidence["repository"]["call_graph"]["exact_edges"]["edges_by_source"]["exact"] == 1


def test_no_exact_edges_runs_nothing(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    calls = _spy(monkeypatch, tmp_path)
    assert _scan_cli(repo, "--no-exact-edges").exit_code == 0
    assert calls == ["off"]


def test_exact_edges_flag_runs_everything_including_analysis_that_runs_project_code(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    calls = _spy(monkeypatch, tmp_path)
    assert _scan_cli(repo, "--exact-edges").exit_code == 0
    assert calls == ["all"]


def test_config_mode_off_is_respected_and_a_flag_beats_it(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    (repo / ".aletheore.json").write_text(json.dumps({"exact_edges": {"mode": "off"}}))
    calls = _spy(monkeypatch, tmp_path)
    _scan_cli(repo)
    _scan_cli(repo, "--exact-edges")
    assert calls == ["off", "all"]


def test_env_kill_switch_beats_everything(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    calls = _spy(monkeypatch, tmp_path)
    monkeypatch.setenv("ALETHEORE_NO_EXACT_EDGES", "1")
    _scan_cli(repo, "--exact-edges")
    assert calls == ["off"]


def test_indexer_notes_are_shown_to_the_user(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    _spy(monkeypatch, tmp_path, produce=False, notes=["Java exact analysis not run: it runs your project's own build"])
    result = _scan_cli(repo)
    assert "Java exact analysis not run" in result.output


def test_scan_repository_never_runs_indexers(tmp_path, monkeypatch):
    # the library entry point (used by watch and by hosted scans) must not start processes
    repo = _repo(tmp_path)
    calls = _spy(monkeypatch, tmp_path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        scan_repository(repo, check_vulnerabilities=False, scan_git_history=False, check_licenses=False, map_endpoints=False, map_schema=False, check_static_analysis=False)
    assert calls == []


def test_explicit_index_and_auto_run_index_both_merge(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    _spy(monkeypatch, tmp_path)
    result = _scan_cli(repo, "--exact-index", str(_index(tmp_path, "explicit.scip")))
    assert result.exit_code == 0
    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    assert [i["path"] for i in evidence["repository"]["call_graph"]["exact_edges"]["indexes"]] == ["explicit.scip", "from-indexer.scip"]
