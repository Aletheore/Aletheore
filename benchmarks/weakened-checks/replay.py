"""Replay Shield's weakened-checks comparison over the past commits of local git repositories.

    python benchmarks/weakened-checks/replay.py --commits 400 --out out.jsonl REPO [REPO ...]

Each non-merge commit is compared with its parent. Prints how many commits got each kind of finding; --out keeps every
finding so a sample can be read by hand. Reads git only: no checkout, no network, no project code is run.
"""

import argparse
import collections
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from aletheore.shield import weakened  # noqa: E402
from aletheore.shield.gitutil import cat_file_batch  # noqa: E402
from aletheore.mocha_spec import _CONFIG_FILES, DEFAULT_SPEC_PATH  # noqa: E402
from aletheore.tests_for import collected_test_rule  # noqa: E402

os.environ["GIT_NO_LAZY_FETCH"] = "1"

LINK = "120000"  # git's mode of a symbolic link, whose content is only the path it points to


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True)
    return done.stdout.decode("utf-8", "surrogateescape")


def commits(repo: Path, count: int):
    """(sha, subject, [(status, path, whether it was a link, whether it is one)]). Two kinds of git call, each with nothing but NUL-separated fields, because a
    path or a subject may hold any other character."""
    fields = git(repo, "log", "--no-merges", "-z", f"-{count}", "--format=%H%x00%P%x00%s").split("\0")
    for sha, parent, subject in zip(fields[::3], fields[1::3], fields[2::3]):
        if parent:  # not the first commit
            changes = git(repo, "diff-tree", "-r", "-z", "--no-renames", parent, sha).split("\0")
            rows = []
            for info, path in zip(changes[::2], changes[1::2]):  # ":<old mode> <new mode> <old id> <new id> <status>"
                was, now, _, _, status = info.lstrip(":").split(" ")
                rows.append((status, path, was == LINK, now == LINK))
            yield sha, subject, rows


@contextlib.contextmanager
def test_rule(repo: Path, sha: str, paths: list[str]):
    """The guard's rule for what is a test, read from the commit's own configuration instead of the checkout's."""
    folders = {""}
    for path in paths:
        if match := DEFAULT_SPEC_PATH.match(path):
            parts = (match["package"] or "").split("/")
            folders.update("/".join(parts[:n]) + "/" for n in range(1, len(parts) + 1) if parts[0])
    names = [folder + name for folder in sorted(folders) for name in ("package.json", *_CONFIG_FILES)]
    found = cat_file_batch(repo, [f"{sha}:{n}" for n in names], timeout=60)
    links = found and any(
        row.startswith(LINK) for row in git(repo, "--literal-pathspecs", "ls-tree", "-z", sha, "--", *(n.split(":", 1)[1] for n in found)).split("\0")
    )
    if found is None or links:  # git did not answer, or the settings are behind a link: not the same as having none
        yield None
        return
    with tempfile.TemporaryDirectory() as folder:
        for name, content in found.items():
            target = Path(folder, name.split(":", 1)[1])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        yield collected_test_rule(Path(folder))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repos", nargs="+", type=Path)
    parser.add_argument("--commits", type=int, default=400)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    out = args.out.open("w") if args.out else None
    print(f"{'repo':22}{'commits':>8}{'checked':>8}{'flagged':>8}  kinds")
    for repo in args.repos:
        total = checked = flagged = unavailable = 0
        kinds: collections.Counter = collections.Counter()
        slowest = 0.0
        for sha, subject, changes in commits(repo, args.commits):
            total += 1
            paths = [row for row in changes if weakened.relevant(row[1])]
            if not paths or len(paths) > 200:
                continue
            want_old = [f"{sha}~1:{p}" for s, p, *_ in paths if s != "A"]
            want_new = [f"{sha}:{p}" for s, p, *_ in paths if s != "D"]
            old = cat_file_batch(repo, want_old, timeout=60)
            new = cat_file_batch(repo, want_new, timeout=60)
            if old is None or new is None or set(old) != set(want_old) or set(new) != set(want_new):
                unavailable += 1  # a missing object would read as a removed or added file
                continue
            for _, path, was_link, is_link in paths:  # not followed, as in the guard
                if was_link:
                    old[f"{sha}~1:{path}"] = b"\0"
                if is_link:
                    new[f"{sha}:{path}"] = b"\0"
            with test_rule(repo, sha, [row[1] for row in paths]) as is_test:
                if is_test is None:
                    unavailable += 1
                    continue
                checked += 1
                started = time.perf_counter()
                gaps: list[str] = []
                found, unread = weakened.compare(
                    {k.split(":", 1)[1]: v for k, v in old.items()}, {k.split(":", 1)[1]: v for k, v in new.items()}, is_test,
                    lambda names: weakened.find_names(repo, names, rev=sha), gaps=gaps,
                )  # fmt: skip
                slowest = max(slowest, time.perf_counter() - started)
            flagged += any(f.kind != "silenced" for f in found)
            kinds.update({f.kind for f in found})
            kinds.update(["(unreadable)"] if unread else [])
            kinds.update(["(incomplete)"] if gaps else [])  # removed tests may be missing from its findings
            if out:
                for f in found:
                    out.write(json.dumps({"repo": str(repo), "sha": sha, "subject": subject, "kind": f.kind, "message": f.message, "where": f.where}) + "\n")
        print(f"{repo.name:22}{total:8}{checked:8}{flagged:8}  {dict(kinds)} slowest {slowest:.2f}s" + (f", {unavailable} not readable" if unavailable else ""))


if __name__ == "__main__":
    main()
