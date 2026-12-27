import json
import subprocess
import sys
from pathlib import Path

BENCH = Path(__file__).resolve().parents[2] / "benchmarks" / "decisions"
sys.path.insert(0, str(BENCH))

import sample  # noqa: E402
import score  # noqa: E402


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
    extracted = {i["text"] for i in items if i["pool"] == "extracted"}
    everything = {i["text"]: i for i in items if i["pool"] == "all"}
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
    return {"id": i, "pool": pool, "extracted": extracted, "predicted_files": files}


def test_metrics_and_disagreement():
    key = [_key("1", "extracted", True, ["a", "b"]), _key("2", "extracted", True, ["c"]),
           _key("3", "all", True, ["b", "a"]), _key("4", "all", False, []), _key("5", "all", False, [])]
    first = [{"id": "1", "decision": True, "files": ["b"]}, {"id": "2", "decision": False, "files": []},
             {"id": "3", "decision": True, "files": ["a"]}, {"id": "4", "decision": True, "files": []},
             {"id": "5", "decision": True, "files": []}]
    second = [dict(row) for row in first]
    second[4]["decision"] = False
    result = score.score(key, [first, second])
    assert result["precision"] == (1, 2)
    assert result["recall"] == (1, 2)  # items 3 and 4; the labellers disagree on 5, so it is left out
    assert result["link_at_1"] == (0, 2)
    assert result["link_at_3"] == (2, 2)
    assert result["disagreement"] == (1, 5)


def test_unlabelled_rows_are_not_counted():
    key = [_key("1", "extracted", True, [])]
    result = score.score(key, [[{"id": "1", "decision": None, "files": []}]])
    assert result["precision"] == (0, 0) and result["disagreement"] is None
