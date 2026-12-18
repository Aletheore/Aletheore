import subprocess
from pathlib import Path

from aletheore.symbol_intent import _commit_refs, build_symbol_intent

ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def git(cwd, *args):
    import os
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env={**os.environ, **ENV})


def modules(path, name, start, end, kind="functions"):
    return [{"path": path, "symbols": {kind: [{"name": name, "start_line": start, "end_line": end}]}}]


def make_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "m.py").write_text("def older(x):\n    return x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "first")
    (repo / "n.py").write_text("def newer(x):\n    return x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "second")
    return repo


def test_a_class_is_reported_as_class():
    repo = Path(__file__).parent
    out = build_symbol_intent(repo, modules("test_symbol_intent_gaps.py", "X", 1, 2, "classes"), enabled=True, remote="")
    assert all(row["kind"] == "class" for row in out["symbols"])


def test_shallow_clone_does_not_credit_the_boundary_commit(tmp_path):
    repo = make_repo(tmp_path)
    clone = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{repo}", str(clone)], check=True, capture_output=True)
    out = build_symbol_intent(clone, modules("m.py", "older", 1, 2), enabled=True, remote="")
    assert out["coverage"]["shallow_history"] is True
    assert out["symbols"] == [] and out["coverage"]["boundary_lines_skipped"] == 2


def test_full_clone_still_credits_the_root_commit(tmp_path):
    repo = make_repo(tmp_path)
    out = build_symbol_intent(repo, modules("m.py", "older", 1, 2), enabled=True, remote="")
    assert out["coverage"]["shallow_history"] is False
    assert out["symbols"][0]["commits"][0]["summary"] == "first"


def test_adr_directories_from_common_tools_are_found(tmp_path):
    repo = make_repo(tmp_path)
    for directory in ("doc/adr", "docs/decisions", "docs/architecture-decisions"):
        (repo / directory).mkdir(parents=True)
        (repo / directory / "0001-x.md").write_text("# Decision\nuses `parse_thing` here\n")
    out = build_symbol_intent(repo, modules("m.py", "parse_thing", 1, 2), enabled=True, remote="")
    assert out["coverage"]["adr_files_checked"] == 3


def test_a_colour_is_not_an_issue_reference():
    refs = _commit_refs("Change the highlight colour to #000000, fixes #12", None)
    assert [r["number"] for r in refs] == [12]


def test_the_intent_command_says_when_coverage_is_partial():
    from aletheore.cli import _intent_coverage_note

    assert _intent_coverage_note({"files_blame_checked": 160, "time_limited": True, "symbols_truncated": True}) == (
        "Partial coverage: 160 file(s) checked; the history scan hit its time limit, the symbol cap was reached. "
        "Symbols outside that part show no history here; --json has the full coverage block.")
    assert _intent_coverage_note({"files_blame_checked": 9, "time_limited": False, "files_skipped": []}) is None
    assert "shallow clone" in _intent_coverage_note({"shallow_history": True})
