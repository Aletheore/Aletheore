"""Check that every gold-fact pointer in a question file resolves to a real file and an in-range line.

usage: validate_questions.py QUESTIONS.json --root DIR

`--root` is the checkout the pointers are relative to. Prints each problem and exits 1 if there is any. A pointer is
`path:line`, `path:start-end` or `path:l1,l2-l3`; several pointers in one string are separated by `;`.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

KINDS = {"route", "behavior", "data", "impact", "navigation", "cross"}
REQUIRED = ("id", "kind", "difficulty", "question", "gold_facts", "files_needed", "repo", "verified")


def check_pointer(root: Path, pointer: str) -> str | None:
    for part in re.split(r"\s*;\s*|\s+\+\s+", pointer):
        m = re.match(r"^(?P<p>[^:]+?)(?::(?P<l>[\d,\- ]+))?$", part.strip())
        if not m:
            return f"cannot parse pointer {part!r}"
        path = root / m.group("p")
        if not path.is_file():
            return f"no such file {m.group('p')}"
        n = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
        for seg in (m.group("l") or "").replace(" ", "").split(","):
            if seg:
                a, sep, b = seg.partition("-")
                if not a.isdigit() or (sep and not b.isdigit()):
                    return f"cannot parse line range {seg!r} in {part.strip()!r}"
                start, end = int(a), int(b) if sep else int(a)
                if start < 1 or end > n or end < start:
                    return f"{m.group('p')}:{seg} is outside the file ({n} lines)"
    return None


def validate(questions: list[dict], root: Path) -> list[str]:
    problems: list[str] = []
    ids = set()
    for q in questions:
        qid = q.get("id", "?")
        if qid in ids:
            problems.append(f"{qid}: duplicate id")
        ids.add(qid)
        for key in REQUIRED:
            if key not in q:
                problems.append(f"{qid}: missing {key}")
        if q.get("kind") not in KINDS:
            problems.append(f"{qid}: kind {q.get('kind')!r} is not one of {sorted(KINDS)}")
        if not q.get("gold_facts"):
            problems.append(f"{qid}: no gold facts")
        for g in q.get("gold_facts", []):
            if not g.get("fact") or not g.get("evidence"):
                problems.append(f"{qid}: a gold fact needs `fact` and `evidence`")
                continue
            err = check_pointer(root, g["evidence"])
            if err:
                problems.append(f"{qid}: {err} (for: {g['fact'][:60]})")
        for f in q.get("files_needed", []):
            if not (root / f).is_file():
                problems.append(f"{qid}: files_needed {f} does not exist")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("questions", type=Path)
    ap.add_argument("--root", type=Path, required=True)
    args = ap.parse_args()
    with args.questions.open(encoding="utf-8") as fh:
        qs = json.load(fh)
    problems = validate(qs, args.root)
    kinds = sorted({q["kind"] for q in qs if "kind" in q})
    print(f"{len(qs)} questions, kinds {kinds}, {sum(len(q.get('gold_facts', [])) for q in qs)} gold facts, {len(problems)} problems")
    for p in problems:
        print("  ", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
