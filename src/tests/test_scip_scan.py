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
    assert "scip" not in plain
    assert map_call_graph(repo, scip_paths=[]) == plain


def test_map_call_graph_with_scip_marks_exact_edges(tmp_path):
    repo = _repo(tmp_path)
    section = map_call_graph(repo, scip_paths=[_index(tmp_path)])
    assert {(e["caller"], e["callee"], e["confidence"]) for e in stored_edges(section)} == {("foo", "bar", "exact")}
    assert section["scip"]["files_covered"] == 2 and section["scip"]["indexes"][0]["tool"] == "scip-typescript"


def test_corrupt_index_scan_still_succeeds(tmp_path):
    repo = _repo(tmp_path)
    bad = tmp_path / "bad.scip"
    bad.write_bytes(bytes(range(200, 256)) * 3)
    section = map_call_graph(repo, scip_paths=[bad])
    assert section["edges"] == map_call_graph(repo)["edges"]
    assert section["scip"]["indexes"][0]["error"]


def test_oversized_index_is_reported_not_read(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    monkeypatch.setattr("aletheore.scip.merge.MAX_INDEX_BYTES", 10)
    section = map_call_graph(repo, scip_paths=[_index(tmp_path)])
    assert "too large" in section["scip"]["indexes"][0]["error"]


def test_cli_scip_flag_prints_coverage_line(tmp_path):
    repo = _repo(tmp_path)
    idx = _index(tmp_path)
    result = CliRunner().invoke(app, ["scan", str(repo), "--yes", *NO_CHECKS, "--scip", str(idx)])
    assert result.exit_code == 0, result.output
    assert "SCIP" in result.output and "2 files" in result.output
    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    assert evidence["repository"]["call_graph"]["scip"]["edges_by_source"]["scip"] == 1


def test_cli_scip_flag_with_missing_file_fails_before_scanning(tmp_path):
    repo = _repo(tmp_path)
    result = CliRunner().invoke(app, ["scan", str(repo), "--yes", *NO_CHECKS, "--scip", str(tmp_path / "nope.scip")])
    assert result.exit_code != 0 and "nope.scip" in result.output
    assert not (repo / ".aletheore" / "air.json").exists()


def test_config_scip_index_used_when_flag_absent(tmp_path):
    repo = _repo(tmp_path)
    _index(repo, "idx.scip")
    (repo / ".aletheore.json").write_text(json.dumps({"scip": {"index": ["idx.scip", "missing.scip"]}}))
    section = map_call_graph(repo)  # config is read by scan_repository, not map_call_graph
    assert "scip" not in section
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        evidence = scan_repository(repo, check_vulnerabilities=False, scan_git_history=False, check_licenses=False, map_endpoints=False, map_schema=False, check_static_analysis=False)
    scip = evidence["repository"]["call_graph"]["scip"]
    assert scip["files_covered"] == 2
    assert scip["indexes"][1]["error"]  # the missing one is a note, not a failure


def test_config_with_wrong_type_falls_back_to_default(tmp_path):
    (tmp_path / ".aletheore.json").write_text(json.dumps({"scip": ["x"]}))
    assert load_repo_config(tmp_path)["scip"] == {"index": []}
    (tmp_path / ".aletheore.json").write_text(json.dumps({"scip": {"index": "a.scip"}}))
    assert load_repo_config(tmp_path)["scip"] == {"index": []}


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
    (repo / ".aletheore.json").write_text(json.dumps({"scip": {"index": ["../index.scip", str(outside)]}}))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        evidence = scan_repository(repo, check_vulnerabilities=False, scan_git_history=False, check_licenses=False, map_endpoints=False, map_schema=False, check_static_analysis=False)
    assert "scip" not in evidence["repository"]["call_graph"]
    assert sum("outside the repository" in w for w in evidence["config_warnings"]) == 2
