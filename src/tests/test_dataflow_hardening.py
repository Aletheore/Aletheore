import json
import os

import pytest

from aletheore.dataflow_evidence import DataflowError, import_sarif


def _log(tmp_path, body):
    path = tmp_path / "x.sarif"
    path.write_text(json.dumps(body))
    return path


@pytest.mark.parametrize("runs", [
    [{"tool": "not-a-dict", "results": []}],
    [{"tool": {"driver": {"rules": "nope"}}, "results": "nope"}],
    [{"tool": {"driver": {"name": "t"}}, "results": [{"codeFlows": "nope"}]}],
    [{"tool": {"driver": {"name": "t"}}, "results": [{"codeFlows": [{"threadFlows": [{"locations": [5, None]}]}]}]}],
])
def test_odd_shapes_are_skipped_or_reported_never_a_crash(tmp_path, runs):
    repo = tmp_path / "repo"
    repo.mkdir()
    try:
        import_sarif(_log(tmp_path, {"version": "2.1.0", "runs": runs}), repo)
    except DataflowError:
        pass


def test_deeply_nested_json_is_a_clean_error(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "deep.sarif"
    path.write_text("[" * 100_000 + "]" * 100_000)
    with pytest.raises(DataflowError):
        import_sarif(path, repo)


@pytest.mark.skipif(os.name == "nt", reason="symlinks")
def test_a_symlinked_aletheore_folder_is_not_written_through(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (repo / ".aletheore").symlink_to(elsewhere)
    with pytest.raises(DataflowError, match="link"):
        import_sarif(_log(tmp_path, {"version": "2.1.0", "runs": []}), repo)
    assert list(elsewhere.iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="symlinks")
def test_a_symlinked_output_file_is_not_replaced(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".aletheore").mkdir(parents=True)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    (repo / ".aletheore" / "dataflow.json").symlink_to(victim)
    with pytest.raises(DataflowError):
        import_sarif(_log(tmp_path, {"version": "2.1.0", "runs": []}), repo)
    assert victim.read_text() == "keep"
