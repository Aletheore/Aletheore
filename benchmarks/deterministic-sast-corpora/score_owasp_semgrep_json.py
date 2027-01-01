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

import yaml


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


def load_supported_cwes(rules_dir: Path) -> set[int]:
    """Return canonical CWEs advertised by security rules in the catalog."""
    supported: set[int] = set()
    for path in sorted(rules_dir.glob("*.yaml")):
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for rule in payload.get("rules", []):
            metadata = rule.get("metadata", {})
            if metadata.get("category") != "security":
                continue
            match = re.fullmatch(r"CWE-(\d+)", str(metadata.get("cwe", "")))
            if match:
                supported.add(int(match.group(1)))
    return supported


def _classification_metrics(counts: collections.Counter[str]) -> dict[str, object]:
    tp, fp, fn, tn = (counts[name] for name in ("TP", "FP", "FN", "TN"))
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    specificity = tn / (tn + fp) if tn + fp else None
    f1 = (2 * precision * recall / (precision + recall)
          if precision is not None and recall is not None and precision + recall else None)
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": precision, "recall": recall,
        "specificity": specificity, "f1": f1,
    }


def score(results_path: Path, labels_path: Path, rules_dir: Path | None = None) -> dict[str, object]:
    payload = json.loads(results_path.read_text(encoding="utf-8"))
    labels = load_labels(labels_path)
    raw = collections.Counter()
    excluded = collections.Counter()
    pairs: dict[tuple[str, str], tuple[str, int]] = {}
    detected_cases: set[tuple[str, int]] = set()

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
        detected_cases.add((path.stem, label["cwe"]))
        raw[outcome] += 1

    unique = collections.Counter(outcome for outcome, _ in pairs.values())
    by_cwe: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    for outcome, cwe in pairs.values():
        by_cwe[str(cwe)][outcome] += 1

    case_metrics = None
    case_by_cwe: dict[str, dict[str, object]] = {}
    case_mismatches: list[dict[str, object]] = []
    supported_cwes: set[int] = set()
    if rules_dir is not None:
        supported_cwes = load_supported_cwes(rules_dir)
        eligible = {
            (test_id, int(label["cwe"])): bool(label["vulnerable"])
            for test_id, label in labels.items()
            if label["cwe"] in supported_cwes
        }
        case_counts: collections.Counter[str] = collections.Counter()
        counts_by_cwe: dict[int, collections.Counter[str]] = collections.defaultdict(collections.Counter)
        rule_ids_by_case: dict[tuple[str, int], set[str]] = collections.defaultdict(set)
        for rule_id, test_id in pairs:
            cwe = pairs[(rule_id, test_id)][1]
            rule_ids_by_case[(test_id, cwe)].add(rule_id)
        for case, vulnerable in eligible.items():
            detected = case in detected_cases
            outcome = (
                "TP" if vulnerable else "FP"
            ) if detected else (
                "FN" if vulnerable else "TN"
            )
            case_counts[outcome] += 1
            counts_by_cwe[case[1]][outcome] += 1
            if outcome in {"FP", "FN"}:
                case_mismatches.append({
                    "case": case[0],
                    "cwe": case[1],
                    "expected_vulnerable": vulnerable,
                    "detected": detected,
                    "outcome": outcome,
                    "matched_rule_ids": sorted(rule_ids_by_case.get(case, set())),
                })
        case_metrics = _classification_metrics(case_counts)
        case_metrics["eligible_cases"] = len(eligible)
        case_metrics["eligible_cwes"] = len({cwe for _test_id, cwe in eligible})
        case_metrics["unscorable_cases"] = len(labels) - len(eligible)
        case_by_cwe = {
            str(cwe): _classification_metrics(counts)
            for cwe, counts in sorted(counts_by_cwe.items())
        }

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
        "case_level": case_metrics,
        "case_level_by_cwe": case_by_cwe,
        "case_level_mismatches": sorted(case_mismatches, key=lambda item: (item["cwe"], item["case"])),
        "catalog_security_cwes": sorted(supported_cwes),
        "excluded_findings": dict(excluded),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("semgrep_json", type=Path)
    parser.add_argument("expectedresults_csv", type=Path)
    parser.add_argument(
        "--rules-dir", type=Path,
        help="rule catalog directory; enables case-level precision and recall for its security CWEs",
    )
    args = parser.parse_args()
    print(json.dumps(score(args.semgrep_json, args.expectedresults_csv, args.rules_dir), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
