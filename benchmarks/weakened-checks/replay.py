"""Replay Shield's weakened-checks comparison over the past commits of local git repositories.

    python benchmarks/weakened-checks/replay.py --commits 400 --out out.jsonl REPO [REPO ...]

Each non-merge commit is compared with its parent. Prints how many commits got each kind of finding; --out keeps every
finding so a sample can be read by hand. Reads git only: no checkout, no network, no project code is run.
"""

import argparse
import collections
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from aletheore.shield import weakened  # noqa: E402
from aletheore.shield.gitutil import cat_file_batch  # noqa: E402
from aletheore.tests_for import _is_test_path  # noqa: E402

os.environ["GIT_NO_LAZY_FETCH"] = "1"


def commits(repo: Path, count: int):
    log = subprocess.run(
        ["git", "-C", str(repo), "log", "--no-merges", "--no-renames", "--name-status", "-z", f"-{count}", "--format=%x01%H%x02%s%x02"],
        capture_output=True, check=True,
    ).stdout.decode("utf-8", "replace")  # fmt: skip
    for chunk in log.split("\x01")[1:]:
        sha, subject, rest = chunk.split("\x02", 2)
        fields = [f.strip("\n") for f in rest.split("\0") if f.strip("\n")]
        yield sha, subject, list(zip(fields[::2], fields[1::2]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repos", nargs="+", type=Path)
    parser.add_argument("--commits", type=int, default=400)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    out = args.out.open("w") if args.out else None
    print(f"{'repo':22}{'commits':>8}{'checked':>8}{'flagged':>8}  kinds")
    for repo in args.repos:
        total = checked = flagged = 0
        kinds: collections.Counter = collections.Counter()
        slowest = 0.0
        for sha, subject, changes in commits(repo, args.commits):
            total += 1
            paths = [(s, p) for s, p in changes if weakened.relevant(p)]
            if not paths or len(paths) > 200:
                continue
            old = cat_file_batch(repo, [f"{sha}~1:{p}" for s, p in paths if s != "A"], timeout=60)
            new = cat_file_batch(repo, [f"{sha}:{p}" for s, p in paths if s != "D"], timeout=60)
            if old is None or new is None:
                continue
            checked += 1
            started = time.perf_counter()
            found, unread = weakened.compare(
                {k.split(":", 1)[1]: v for k, v in old.items()}, {k.split(":", 1)[1]: v for k, v in new.items()}, _is_test_path,
                lambda names: weakened.find_names(repo, names, rev=sha),
            )
            slowest = max(slowest, time.perf_counter() - started)
            flagged += any(f.kind != "silenced" for f in found)
            kinds.update({f.kind for f in found})
            kinds.update(["(unreadable)"] if unread else [])
            if out:
                for f in found:
                    out.write(json.dumps({"repo": str(repo), "sha": sha, "subject": subject, "kind": f.kind, "message": f.message, "where": f.where}) + "\n")
        print(f"{repo.name:22}{total:8}{checked:8}{flagged:8}  {dict(kinds)} slowest {slowest:.2f}s")


if __name__ == "__main__":
    main()
