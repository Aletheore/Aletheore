import importlib.util
import json
from pathlib import Path

import yaml


SCRIPT = Path(__file__).resolve().parents[2] / "benchmarks" / "deterministic-sast-corpora" / "score_owasp_semgrep_json.py"
SPEC = importlib.util.spec_from_file_location("score_owasp_semgrep_json", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
SCORER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SCORER)


def test_case_level_score_counts_misses_and_limits_cwes_to_security_catalog(tmp_path):
    labels = tmp_path / "expectedresults.csv"
    labels.write_text(
        "BenchmarkTest1,SQL Injection,true,89\n"
        "BenchmarkTest2,SQL Injection,true,89\n"
        "BenchmarkTest3,SQL Injection,false,89\n"
        "BenchmarkTest4,SQL Injection,false,89\n"
        "BenchmarkTest5,Cross Site Scripting,true,79\n",
        encoding="utf-8",
    )
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    (rules_dir / "rules.yaml").write_text(
        yaml.safe_dump({"rules": [
            {"id": "sql-rule", "metadata": {"category": "security", "cwe": "CWE-89"}},
            {"id": "style-rule", "metadata": {"category": "correctness", "cwe": "CWE-79"}},
        ]}),
        encoding="utf-8",
    )
    results = tmp_path / "semgrep.json"
    results.write_text(json.dumps({"results": [
        {"check_id": "local.sql-rule", "path": "BenchmarkTest1.java", "extra": {"metadata": {"category": "security", "cwe": "CWE-89"}}},
        {"check_id": "local.sql-rule", "path": "BenchmarkTest3.java", "extra": {"metadata": {"category": "security", "cwe": "CWE-89"}}},
        {"check_id": "local.xss-rule", "path": "BenchmarkTest5.java", "extra": {"metadata": {"category": "security", "cwe": "CWE-79"}}},
    ]}), encoding="utf-8")

    report = SCORER.score(results, labels, rules_dir)

    assert report["catalog_security_cwes"] == [89]
    assert report["case_level"] == {
        "tp": 1, "fp": 1, "fn": 1, "tn": 1,
        "precision": 0.5, "recall": 0.5, "specificity": 0.5, "f1": 0.5,
        "eligible_cases": 4, "eligible_cwes": 1, "unscorable_cases": 1,
    }
    assert report["case_level_by_cwe"]["89"]["fn"] == 1
    assert report["finding_tp"] == 2
    assert report["finding_fp"] == 1
    assert report["case_level_mismatches"] == [
        {
            "case": "BenchmarkTest2",
            "cwe": 89,
            "expected_vulnerable": True,
            "detected": False,
            "outcome": "FN",
            "matched_rule_ids": [],
        },
        {
            "case": "BenchmarkTest3",
            "cwe": 89,
            "expected_vulnerable": False,
            "detected": True,
            "outcome": "FP",
            "matched_rule_ids": ["sql-rule"],
        },
    ]
