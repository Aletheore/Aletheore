"""Score reported effects against the hand-made labels: `python -m tests.behavior.score --facts reported.json --labels labelled`.

Both sides are rows of `repo`, `language`, `file`, `line`, `kind`, `operation`, `target`. A reported row is right when a label in the
same repository and file has the same kind and operation within two lines, and the same target when the label names one."""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

LINE_SLACK = 2


def _same(reported: dict, label: dict) -> bool:
    return (
        all(reported[k] == label[k] for k in ("repo", "file", "kind", "operation"))
        and abs(reported["line"] - label["line"]) <= LINE_SLACK
        and label.get("target", "") in ("", reported.get("target", ""))
    )


def score(reported: list[dict], labels: list[dict]) -> dict[str, dict[str, int]]:
    """Per language: how many effects were reported, how many of them are right, and how many labels there are and were found.
    Each label can be matched once, so reporting one effect twice counts the second as wrong."""
    out: dict[str, dict[str, int]] = defaultdict(lambda: {"reported": 0, "right": 0, "labelled": 0, "found": 0})
    left = list(labels)
    for label in labels:
        out[label["language"]]["labelled"] += 1
    for row in reported:
        counts = out[row["language"]]
        counts["reported"] += 1
        match = min((x for x in left if _same(row, x)), key=lambda x: abs(x["line"] - row["line"]), default=None)
        if match is not None:
            left.remove(match)
            counts["right"] += 1
            counts["found"] += 1
    return dict(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--facts", type=Path, required=True)
    parser.add_argument("--labels", type=Path, required=True)
    args = parser.parse_args()
    labels = [row for path in sorted(args.labels.glob("*.json")) if path.name != "repos.json" for row in json.loads(path.read_text(encoding="utf-8"))["effects"]]
    for language, c in sorted(score(json.loads(args.facts.read_text(encoding="utf-8")), labels).items()):
        print(f"{language:<12} right {c['right']} of {c['reported']} reported, found {c['found']} of {c['labelled']} labelled")


if __name__ == "__main__":
    main()
