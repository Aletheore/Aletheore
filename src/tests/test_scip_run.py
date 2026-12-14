import subprocess
from pathlib import Path

from aletheore.scip.run import INDEXERS, plan_runs, run_indexers


def _repo(tmp_path, *files):
    for f in files:
        (tmp_path / f).write_text("{}")
    return tmp_path


def _everything(name):
    return f"/usr/bin/{name}"


def test_default_mode_plans_only_indexers_that_do_not_run_project_code(tmp_path):
    repo = _repo(tmp_path, "tsconfig.json", "go.mod", "pom.xml", "Cargo.toml")
    assert {s.language for s, _ in plan_runs(repo, "safe", which=_everything)} == {"typescript", "go"}


def test_all_mode_plans_every_matching_indexer(tmp_path):
    repo = _repo(tmp_path, "tsconfig.json", "go.mod", "pom.xml", "Cargo.toml")
    assert {s.language for s, _ in plan_runs(repo, "all", which=_everything)} == {"typescript", "go", "java", "rust"}


def test_off_mode_plans_nothing(tmp_path):
    assert plan_runs(_repo(tmp_path, "go.mod"), "off", which=_everything) == []


def test_only_languages_with_a_marker_file_are_planned(tmp_path):
    assert {s.language for s, _ in plan_runs(_repo(tmp_path, "go.mod"), "all", which=_everything)} == {"go"}


def test_missing_binary_is_silent_in_default_mode_and_a_note_in_all_mode(tmp_path):
    repo = _repo(tmp_path, "go.mod")
    _, quiet = run_indexers(repo, tmp_path / "out", "safe", which=lambda n: None, runner=_boom, say=lambda *_: None)
    _, loud = run_indexers(repo, tmp_path / "out", "all", which=lambda n: None, runner=_boom, say=lambda *_: None)
    assert quiet == [] and any("go exact analysis unavailable" in n for n in loud)


def test_project_code_indexer_that_is_installed_is_reported_not_run_in_default_mode(tmp_path):
    repo = _repo(tmp_path, "pom.xml")
    paths, notes = run_indexers(repo, tmp_path / "out", "safe", which=_everything, runner=_boom, say=lambda *_: None)
    assert paths == [] and any("java exact analysis not run" in n for n in notes)


def _boom(*a, **k):
    raise AssertionError("must not run")


def _writes_output(argv, **kw):
    out = Path(argv[argv.index("--output") + 1])
    out.write_bytes(b"x")
    return subprocess.CompletedProcess(argv, 0, "", "")


def test_runs_each_planned_indexer_and_returns_the_files_it_wrote(tmp_path):
    repo = _repo(tmp_path, "go.mod", "tsconfig.json")
    out = tmp_path / "out"
    paths, notes = run_indexers(repo, out, "safe", which=_everything, runner=_writes_output, say=lambda *_: None)
    assert sorted(p.name for p in paths) == ["go.scip", "typescript.scip"] and notes == []


def test_output_dir_is_outside_the_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _repo(repo, "go.mod")
    seen = []
    run_indexers(repo, tmp_path / "out", "safe", which=_everything, runner=lambda argv, **kw: seen.append((argv, kw)) or _writes_output(argv), say=lambda *_: None)
    argv, kw = seen[0]
    out = Path(argv[argv.index("--output") + 1]).resolve()
    assert repo.resolve() not in out.parents and kw["cwd"] == repo


def test_announces_each_command_before_running_it(tmp_path):
    order = []
    run_indexers(_repo(tmp_path, "go.mod"), tmp_path / "out", "safe", which=_everything,
                 runner=lambda argv, **kw: order.append("run") or _writes_output(argv), say=lambda *a: order.append("say"))
    assert order == ["say", "run"]


def test_nonzero_exit_is_a_note_and_other_indexers_still_run(tmp_path):
    def runner(argv, **kw):
        if "scip-go" in argv[0]:
            return subprocess.CompletedProcess(argv, 1, "", "boom: bad module")
        return _writes_output(argv)
    paths, notes = run_indexers(_repo(tmp_path, "go.mod", "tsconfig.json"), tmp_path / "out", "safe", which=_everything, runner=runner, say=lambda *_: None)
    assert [p.name for p in paths] == ["typescript.scip"] and any("go exact analysis failed (exit 1)" in n for n in notes)


def test_timeout_is_a_note(tmp_path):
    def runner(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])
    paths, notes = run_indexers(_repo(tmp_path, "go.mod"), tmp_path / "out", "safe", which=_everything, runner=runner, say=lambda *_: None, timeout=5)
    assert paths == [] and any("timed out" in n for n in notes)


def test_exit_zero_without_an_output_file_is_a_note(tmp_path):
    runner = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "", "")  # noqa: E731
    paths, notes = run_indexers(_repo(tmp_path, "go.mod"), tmp_path / "out", "safe", which=_everything, runner=runner, say=lambda *_: None)
    assert paths == [] and any("produced no index" in n for n in notes)


def test_typescript_without_a_tsconfig_infers_one(tmp_path):
    seen = []
    run_indexers(_repo(tmp_path, "package.json"), tmp_path / "out", "safe", which=_everything, runner=lambda argv, **kw: seen.append(argv) or _writes_output(argv), say=lambda *_: None)
    assert "--infer-tsconfig" in seen[0]
    seen.clear()
    run_indexers(_repo(tmp_path, "tsconfig.json"), tmp_path / "out2", "safe", which=_everything, runner=lambda argv, **kw: seen.append(argv) or _writes_output(argv), say=lambda *_: None)
    assert "--infer-tsconfig" not in seen[0]


def test_only_project_code_free_indexers_are_in_the_safe_set():
    assert {s.language for s in INDEXERS if not s.runs_project_code} == {"typescript", "go"}
