import importlib.util
import json
import subprocess
from pathlib import Path

BENCH = Path(__file__).resolve().parents[2] / "benchmarks" / "decisions"


def _load(name):
    """Load by path under a unique name: other benchmarks have a module called ``score`` too."""
    spec = importlib.util.spec_from_file_location(f"decisions_{name}", BENCH / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sample = _load("sample")
score = _load("score")

from tests.symlinks import symlink_or_skip  # noqa: E402


def _repo(tmp_path):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=tmp_path, check=True,
                       capture_output=True)

    git("init", "-q")
    (tmp_path / "a.py").write_text("# NOTE: retries are capped\nx = 1\n# plain remark\n")
    git("add", "-A")
    git("commit", "-qm", "Use a queue instead of threads")
    return tmp_path


def test_pools_hold_extracted_and_every_candidate(tmp_path):
    items = sample.collect(_repo(tmp_path), per_pool=10, max_files=10, seed=1)
    extracted = {i["text"] for i in items if "extracted" in i["pools"]}
    everything = {i["text"]: i for i in items if "all" in i["pools"]}
    # one row per item: a repeated row would tell the labeller the feature returned it
    assert len(items) == len({i["id"] for i in items}) == len({i["evidence"] for i in items})
    assert extracted == {"NOTE: retries are capped", "Use a queue instead of threads"}
    assert set(everything) == extracted | {"plain remark"}
    assert everything["plain remark"]["extracted"] is False
    assert everything["NOTE: retries are capped"]["predicted_files"] == ["a.py"]


def test_what_labellers_see_does_not_give_the_answer_away(tmp_path):
    items = sample.collect(_repo(tmp_path), per_pool=10, max_files=10, seed=1)
    sample.write(items, tmp_path / "out")
    shown = [json.loads(line) for line in (tmp_path / "out" / "to_label.jsonl").read_text().splitlines()]
    assert shown and all(set(row) == {"id", "repo", "source", "evidence", "text", "decision", "files"} for row in shown)


def _key(i, pool, extracted, files):
    return {"id": i, "pools": pool.split("+"), "extracted": extracted, "predicted_files": files}


def test_metrics_and_disagreement():
    key = [_key("1", "extracted+all", True, ["a", "b"]), _key("2", "extracted", True, ["c"]),
           _key("3", "all", True, ["b", "a"]), _key("4", "all", False, []), _key("5", "all", False, [])]
    first = [{"id": "1", "decision": True, "files": ["b"]}, {"id": "2", "decision": False, "files": []},
             {"id": "3", "decision": True, "files": ["a"]}, {"id": "4", "decision": True, "files": []},
             {"id": "5", "decision": True, "files": []}]
    second = [dict(row) for row in first]
    second[4]["decision"] = False
    result = score.score(key, [first, second])
    assert result["precision"] == (1, 2)
    assert result["recall"] == (2, 3)  # items 1, 3 and 4; the labellers disagree on 5, so it is left out
    assert result["link_at_1"] == (0, 2)
    assert result["link_at_3"] == (2, 2)
    assert result["disagreement"] == (1, 5)


def test_unlabelled_rows_are_not_counted():
    key = [_key("1", "extracted", True, [])]
    result = score.score(key, [[{"id": "1", "decision": None, "files": []}]])
    assert result["precision"] == (0, 0) and result["disagreement"] is None


def test_a_file_the_commit_only_mentions_counts_as_extracted(tmp_path):
    repo = _repo(tmp_path)

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo, check=True,
                       capture_output=True)

    (repo / "b.py").write_text("y = 1\n")
    git("add", "-A")
    git("commit", "-qm", "add b")
    git("rm", "-q", "b.py")
    git("commit", "-qm", "Use a.py instead of b.py")
    items = sample.collect(repo, per_pool=10, max_files=10, seed=1)
    found = next(i for i in items if i["text"] == "Use a.py instead of b.py")
    assert found["extracted"] and found["predicted_files"] == ["a.py"]


def test_a_link_pointing_outside_the_repository_is_skipped(tmp_path):
    (tmp_path / "external.py").write_text("# NOTE: not ours\n")
    (tmp_path / "repo").mkdir()
    repo = _repo(tmp_path / "repo")
    symlink_or_skip(repo / "outside.py", "../external.py")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    items = sample.collect(repo, per_pool=10, max_files=10, seed=1)
    assert "NOTE: not ours" not in {i["text"] for i in items}


def test_every_comment_marker_the_feature_reads_is_a_recall_candidate(tmp_path):
    repo = _repo(tmp_path)
    (repo / "q.sql").write_text("--WHY: avoid locking\n;WHY: keep it short\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    everything = {i["text"] for i in sample.collect(repo, per_pool=20, max_files=10, seed=1) if "all" in i["pools"]}
    assert {"WHY: avoid locking", "WHY: keep it short"} <= everything


def test_a_link_alias_does_not_become_a_second_predicted_file(tmp_path):
    repo = _repo(tmp_path)
    symlink_or_skip(repo / "0alias.py", "a.py")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    items = sample.collect(repo, per_pool=20, max_files=10, seed=1)
    notes = [i for i in items if i["text"] == "NOTE: retries are capped"]
    assert [(i["evidence"], i["predicted_files"]) for i in notes] == [("a.py:1", ["a.py"])]
