"""A model-free proxy for how much of the gold answer a pack contains: the share of each gold fact's distinctive
tokens (identifiers, status codes, quoted strings) that appear in the pack text. It says what a model *could* use, not
what it will answer, so it is a cheap screen between arms and never a substitute for judged answers.

usage: pack_recall.py --work DIR [--arm A ...] [--questions DIR] [--min-share 0.6] [--all]
"""
from __future__ import annotations

import argparse
import re
from collections import defaultdict
from pathlib import Path

import build_packs as bp

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
_NUM = re.compile(r"(?<![\w.])([1-5]\d\d)(?![\w.])")
_QUOTED = re.compile(r"[\"'`]([^\"'`]{4,60})[\"'`]")
_COMMON = set("""this that with from into then than when what which have has been will would should could does done also only each
both other such same more most some their there they them those these where while about after before under over using used
uses return returns returned call calls called function method class file files route routes handler handles handle status
error errors request response data value values name names list lists true false none null raises raise raised""".split())


def fact_tokens(fact: str) -> set[str]:
    out = {m.lower() for m in _IDENT.findall(fact)} - _COMMON
    out |= set(_NUM.findall(fact))
    out |= {q.lower() for q in _QUOTED.findall(fact)}
    return out


def recall(pack: str, fact: str, min_share: float) -> float:
    toks = fact_tokens(fact)
    if not toks:
        return 0.0
    low = pack.lower()
    share = sum(1 for t in toks if t in low) / len(toks)
    return 1.0 if share >= min_share else (0.5 if share >= min_share / 2 else 0.0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--arm", action="append", choices=bp.ARMS)
    ap.add_argument("--questions", type=Path, default=bp.HERE / "questions")
    ap.add_argument("--min-share", type=float, default=0.6)
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()
    arms = args.arm or ["floor", "evidence", "digest", "facts"]
    qs = bp.load_questions(args.questions, verified_only=not args.all)
    table: dict[str, dict[str, list[float]]] = {a: defaultdict(list) for a in arms}
    by_set: dict[str, dict[str, list[float]]] = {a: defaultdict(list) for a in arms}
    chars: dict[str, list[int]] = {a: [] for a in arms}
    for q in qs:
        for a in arms:
            try:
                pack = bp.build(q, a, args.work)
            except Exception as e:  # noqa: BLE001 - report an arm that cannot build instead of hiding it
                raise SystemExit(f"arm {a} failed on {q['id']}: {e!r}")
            chars[a].append(len(pack))
            s = sum(recall(pack, g["fact"], args.min_share) for g in q["gold_facts"]) / len(q["gold_facts"])
            table[a][q["kind"]].append(s)
            table[a]["ALL"].append(s)
            by_set[a][q["id"].split("-")[0]].append(s)
    kinds = sorted({k for a in arms for k in table[a] if k != "ALL"}) + ["ALL"]
    print(f"pack recall (share of gold facts whose tokens the pack holds; {len(qs)} questions, min share {args.min_share})")
    print(f"{'arm':10}" + "".join(f"{k:>12}" for k in kinds) + f"{'avg chars':>12}")
    for a in arms:
        print(f"{a:10}" + "".join(f"{sum(table[a][k]) / len(table[a][k]):12.2f}" if table[a][k] else f"{'-':>12}" for k in kinds)
              + f"{sum(chars[a]) // len(chars[a]):12,}")
    sets = sorted({k for a in arms for k in by_set[a]})
    print(f"\nby question set (id prefix)\n{'arm':10}" + "".join(f"{k:>9}" for k in sets))
    for a in arms:
        print(f"{a:10}" + "".join(f"{sum(by_set[a][k]) / len(by_set[a][k]):9.2f}" if by_set[a][k] else f"{'-':>9}" for k in sets))


if __name__ == "__main__":
    main()
