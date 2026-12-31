"""Score labelled items: python score.py key.jsonl labels_a.jsonl [labels_b.jsonl]

With two label files, the disagreement rate is reported and only items both agree on are scored.
"""

from __future__ import annotations

import json
import sys


def score(key: list[dict], labellers: list[list[dict]]) -> dict:
    labels = [{row["id"]: row for row in rows if row["decision"] is not None} for rows in labellers]
    shared = set.intersection(*(set(one) for one in labels))
    agreed = {i for i in shared if len({one[i]["decision"] for one in labels}) == 1}
    disagreement = (len(shared) - len(agreed), len(shared)) if len(labels) > 1 else None

    def is_decision(row):
        return row["id"] in agreed and labels[0][row["id"]]["decision"]

    precision = [is_decision(row) for row in key if "extracted" in row["pools"] and row["id"] in agreed]
    recall = [row["extracted"] for row in key if "all" in row["pools"] and is_decision(row)]
    linked = []
    for row in key:
        gold = {f for one in labels for f in one[row["id"]]["files"]} if is_decision(row) else set()
        if gold and row["extracted"]:
            linked.append((gold, row["predicted_files"]))

    def link_at(k):
        return sum(bool(gold & set(files[:k])) for gold, files in linked), len(linked)

    return {"precision": (sum(precision), len(precision)), "recall": (sum(recall), len(recall)),
            "link_at_1": link_at(1), "link_at_3": link_at(3), "disagreement": disagreement}


def _read(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


if __name__ == "__main__":
    result = score(_read(sys.argv[1]), [_read(path) for path in sys.argv[2:]])
    for name, value in result.items():
        if value is None:
            print(f"{name}: needs a second labeller")
        else:
            hit, total = value
            print(f"{name}: {hit}/{total}" + (f" = {hit / total:.2f}" if total else ""))
