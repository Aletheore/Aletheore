"""Blind the answers for judging: for each question, shuffle the systems' answers under anonymous labels S1, S2, ...

usage: make_judging.py --out DIR --system NAME=ANSWERS_DIR [--system ...] [--seed N]

Each ANSWERS_DIR holds `<question-id>.json` files from run_arm.py. Writes `<set>_input.json` (what the judge sees: the
question, the gold facts with their evidence pointers, the labelled answers) and `_mapping_PRIVATE.json` (label to system,
for score.py). Give the judge only the input files.
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

import build_packs as bp


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--system", action="append", required=True, metavar="NAME=DIR")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()
    systems = {}
    for spec in args.system:
        name, _, path = spec.partition("=")
        systems[name] = Path(path)
    rng = random.Random(args.seed)  # nosec B311 - seeded shuffle for blind judging, not security
    args.out.mkdir(parents=True, exist_ok=True)
    inputs: dict[str, list] = {}
    mapping: dict[str, dict] = {}
    for q in bp.load_questions(verified_only=not args.all):
        answers = {}
        for name, d in systems.items():
            p = d / f"{q['id']}.json"
            if p.exists():
                answers[name] = json.load(open(p)).get("answer") or ""
        if len(answers) < len(systems) or not all(answers.values()):
            continue          # compare systems only on questions every one of them answered
        order = sorted(answers)
        rng.shuffle(order)
        labelled = {f"S{i + 1}": answers[name] for i, name in enumerate(order)}
        st = q["id"].split("-")[0]
        inputs.setdefault(st, []).append({"id": q["id"], "question": q["question"], "gold_facts": q["gold_facts"], "answers": labelled})
        mapping.setdefault(st, {}).update({f"{q['id']}|S{i + 1}": name for i, name in enumerate(order)})
    for st, items in inputs.items():
        (args.out / f"{st}_input.json").write_text(json.dumps(items, indent=1, ensure_ascii=False))
    (args.out / "_mapping_PRIVATE.json").write_text(json.dumps(mapping, indent=1))
    print("wrote", ", ".join(f"{st}: {len(v)} questions" for st, v in inputs.items()))


if __name__ == "__main__":
    main()
