#!/usr/bin/env python3
"""Score Semgrep JSON against OWASP Benchmark's expectedresults CSV.

This script does not fetch or execute the benchmark. It only compares finding
metadata with the benchmark's per-test CWE and vulnerable/safe labels.
"""

from __future__ import annotations

import argparse
import collections
import csv
import json
import re
from pathlib import Path


def load_labels(path: Path) -> dict[str, dict[str, object]]:
    labels: dict[str, dict[str, object]] = {}
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.reader(stream):
            if not row or row[0].startswith("#"):
                continue
            if len(row) < 4:
                raise ValueError(f"malformed expected-results row: {row!r}")
            labels[row[0]] = {
                "category": row[1],
                "vulnerable": row[2].strip().lower() == "true",
                "cwe": int(row[3]) if row[3].isdigit() else None,
            }
    return labels


def score(results_path: Path, labels_path: Path) -> dict[str, object]:
    payload = json.loads(results_path.read_text(encoding="utf-8"))
    labels = load_labels(labels_path)
    raw = collections.Counter()
    excluded = collections.Counter()
    pairs: dict[tuple[str, str], tuple[str, int]] = {}

    for result in payload.get("results", []):
        raw["all_findings"] += 1
        metadata = result.get("extra", {}).get("metadata", {})
        if metadata.get("category") != "security":
            excluded["non_security_rule"] += 1
            continue
        path = Path(result.get("path", ""))
        match = re.fullmatch(r"BenchmarkTest\d+", path.stem)
        if match is None or path.stem not in labels:
            excluded["not_a_labeled_benchmark_test"] += 1
            continue
        label = labels[path.stem]
        rule_cwe = re.fullmatch(r"CWE-(\d+)", str(metadata.get("cwe", "")))
        if label["cwe"] is None or rule_cwe is None:
            excluded["missing_comparable_cwe"] += 1
            continue
        if int(rule_cwe.group(1)) != label["cwe"]:
            excluded["different_cwe"] += 1
            continue

        outcome = "TP" if label["vulnerable"] else "FP"
        rule_id = result.get("check_id", "").rsplit(".", 1)[-1]
        key = (rule_id, path.stem)
        pairs[key] = (outcome, label["cwe"])
        raw[outcome] += 1

    unique = collections.Counter(outcome for outcome, _ in pairs.values())
    by_cwe: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    for outcome, cwe in pairs.values():
        by_cwe[str(cwe)][outcome] += 1

    raw_hits = raw["TP"] + raw["FP"]
    unique_hits = unique["TP"] + unique["FP"]
    return {
        "dataset_cases": len(labels),
        "positive_cases": sum(bool(item["vulnerable"]) for item in labels.values()),
        "negative_cases": sum(not bool(item["vulnerable"]) for item in labels.values()),
        "scanner_findings": raw["all_findings"],
        "comparable_findings": raw_hits,
        "finding_tp": raw["TP"],
        "finding_fp": raw["FP"],
        "finding_precision": raw["TP"] / raw_hits if raw_hits else None,
        "unique_rule_test_pairs": unique_hits,
        "unique_tp": unique["TP"],
        "unique_fp": unique["FP"],
        "unique_precision": unique["TP"] / unique_hits if unique_hits else None,
        "unique_by_cwe": {cwe: dict(counts) for cwe, counts in sorted(by_cwe.items())},
        "excluded_findings": dict(excluded),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("semgrep_json", type=Path)
    parser.add_argument("expectedresults_csv", type=Path)
    args = parser.parse_args()
    print(json.dumps(score(args.semgrep_json, args.expectedresults_csv), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
