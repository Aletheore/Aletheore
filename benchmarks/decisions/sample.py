"""Draw items to label from a repository.

Two pools: `extracted` (what the feature returns, for precision) and `all` (every commit message and comment line,
listed here without the feature's code, for recall). Labellers get to_label.jsonl; key.jsonl holds what the feature
said and is read only by score.py.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import subprocess
from pathlib import Path

from aletheore.decisions import find_decisions

_COMMENT = re.compile(r"^\s*(?:#(?!!)|//|--|;|/\*+|\*\s)\s*(.*?)\s*(?:\*/)?\s*$")
_CODE = {".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java", ".kt", ".rb", ".php", ".c", ".h", ".cpp",
         ".cs", ".swift", ".scala", ".sh", ".sql"}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=repo, check=True, capture_output=True,
                          text=True, encoding="utf-8", errors="replace").stdout


def _inside(repo: Path, name: str) -> bool:
    """A file of this repository: a tracked link can point anywhere."""
    path = repo / name
    return path.is_file() and path.resolve().is_relative_to(repo)


def _files(repo: Path) -> list[str]:
    names = (f for f in _git(repo, "ls-files").splitlines() if Path(f).suffix in _CODE and _inside(repo, f))
    # a link is listed under its target, once, as the feature names it
    return list(dict.fromkeys((repo / f).resolve().relative_to(repo).as_posix() for f in names))


def _candidates(repo: Path) -> list[dict]:
    """Every commit message and comment line, with the files each one sits in."""
    found = []
    parts = _git(repo, "log", "--no-merges", "--name-only", "--pretty=format:%x00%x00%H%x00%B%x00").split("\x00")
    for i in range(2, len(parts) - 2, 4):
        message = parts[i + 1].strip()
        if message:
            found.append({"source": "commit", "evidence": parts[i], "text": message,
                          "in_files": [f for f in parts[i + 2].splitlines() if f]})
    for name in _files(repo):
        lines = (repo / name).read_text(encoding="utf-8", errors="replace").split("\n")
        for number, line in enumerate(lines, 1):
            match = _COMMENT.match(line)
            if match and match.group(1):
                found.append({"source": "comment", "evidence": f"{name}:{number}", "text": match.group(1),
                              "in_files": [name]})
    return found


def collect(repo: Path, per_pool: int, max_files: int, seed: int) -> list[dict]:
    repo = Path(repo).resolve()
    rng = random.Random(seed)
    cache: dict[str, list[dict]] = {}

    def decisions(name: str) -> list[dict]:
        if name not in cache:
            cache[name] = find_decisions(repo, name)["decisions"] if _inside(repo, name) else []
        return cache[name]

    tracked = _files(repo)

    def predicted(row: dict, seen: list[str]) -> list[str]:
        """Files the feature ties the item to, strongest link first."""
        rank = {"mentioned": 0, "in_file": 0, "same_commit": 1, "co_change": 2}
        # the feature also returns a commit for a file its message names but it never changed
        mentioned = [f for f in tracked if f in row["text"]]
        # a link and its target are one file to the feature, so count it once
        names = dict.fromkeys((repo / f).resolve().relative_to(repo).as_posix()
                              for f in [*seen, *mentioned, *row["in_files"][:max_files]] if _inside(repo, f))
        hits = [(rank[d["link"]], name) for name in names for d in decisions(name)
                if d["evidence"] == row["evidence"]]
        return [name for _, name in sorted(hits)]

    candidates = _candidates(repo)
    by_evidence = {c["evidence"]: c for c in candidates}

    extracted: dict[str, dict] = {}
    for name in rng.sample(tracked, min(max_files, len(tracked))):
        for found in decisions(name):
            evidence = found["evidence"]
            known = by_evidence.get(evidence, {"text": found["title"], "in_files": [name]})
            row = extracted.setdefault(evidence, {"source": found["source"], "evidence": evidence,
                                                  "text": known["text"], "in_files": known["in_files"], "seen": []})
            row["seen"].append(name)

    items: dict[str, dict] = {}
    for pool, rows in (("extracted", list(extracted.values())), ("all", candidates)):
        for row in rng.sample(rows, min(per_pool, len(rows))):
            evidence = row["evidence"]
            if evidence not in items:
                links = predicted(row, extracted.get(evidence, {}).get("seen", []))
                digest = hashlib.sha256(f"{repo.name}:{evidence}".encode()).hexdigest()[:12]
                items[evidence] = {"id": digest, "pools": [], "repo": repo.name, "source": row["source"],
                                   "evidence": evidence, "text": row["text"], "extracted": bool(links),
                                   "predicted_files": links}
            items[evidence]["pools"].append(pool)
    return list(items.values())


def write(items: list[dict], out: Path) -> None:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    shown = sorted(items, key=lambda i: i["id"])  # sorted by hash, so the two pools are mixed
    with open(out / "to_label.jsonl", "w", encoding="utf-8") as handle:
        for i in shown:
            row = {k: i[k] for k in ("id", "repo", "source", "evidence", "text")}
            handle.write(json.dumps({**row, "decision": None, "files": []}) + "\n")
    with open(out / "key.jsonl", "w", encoding="utf-8") as handle:
        for i in shown:
            handle.write(json.dumps({k: i[k] for k in ("id", "pools", "extracted", "predicted_files")}) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--per-pool", type=int, default=40)
    parser.add_argument("--max-files", type=int, default=150)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    write(collect(args.repo, args.per_pool, args.max_files, args.seed), args.out)
