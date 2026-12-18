# OWASP Benchmark Java scanner snapshot — 2026-12-19

## Provenance and handling

- Upstream: [OWASP-Benchmark/BenchmarkJava](https://github.com/OWASP-Benchmark/BenchmarkJava)
- Benchmark checkout: `86d670ff5ef683a73ba81926c7ba69412e77d364`
- Dataset labels: Benchmark 1.2 `expectedresults-1.2.csv`
- SHA-256 of the labels file: `1809f6a690c6cf7dd6685df6ebe2eef8fe3ca93d19a7ca0ce45987ca4f5d78e1`
- Scanner rules: Aletheore commit `b23bdf2ae04152d32e98e9b47befc0d576789f0b` (403 rules)
- License: the upstream checkout contains GPL version 2 terms. No benchmark source or labels are copied into this repository.
- The scan read the Java test source files only. It did not build, start, or execute the benchmark application.

## Results

Semgrep scanned 2,740 Java files and parsed approximately 100% of their lines. It produced 3,760 findings from 73 applicable rules.

The benchmark has 2,740 labeled cases: 1,415 vulnerable and 1,325 safe. For an alert to be scored, the result had to target a named benchmark case, be categorized as security, and carry a CWE that exactly matched that case's expected CWE. Findings that failed any of those checks were left unscored. This yielded:

| Metric | Count |
| --- | ---: |
| Comparable findings | 173 |
| Vulnerable-case matches | 94 |
| Safe-case matches | 79 |
| Finding-level label agreement | 54.3% |
| Unique rule/test-case pairs | 92 |
| Unique pairs on vulnerable cases | 52 |
| Unique pairs on safe cases | 40 |
| Unique-pair label agreement | 56.5% |

Unique-pair results by CWE:

| CWE | Vulnerable cases flagged | Safe cases flagged | Unique-pair agreement |
| --- | ---: | ---: | ---: |
| CWE-89 SQL injection | 9 | 5 | 64.3% |
| CWE-90 LDAP injection | 4 | 4 | 50.0% |
| CWE-614 cookie flags | 36 | 31 | 53.7% |
| CWE-643 XPath injection | 3 | 0 | 100.0% |

Only four rule IDs had directly comparable CWE-labeled findings. The cookie-flags hint caused most of the safe-case matches: the current generic rule flags Java `addCookie(...)` calls on the call line and cannot see the cookie object's flags set on earlier lines. This is measurable evidence that the rule must remain a hint and should not be promoted to a hard finding without better object-level analysis.

## Limits

This is a controlled, planted benchmark, not a representative production-repository precision score. Its labels are per test case and CWE; a case-level label cannot establish that every individual alert on a vulnerable file is exploitable. Results for other CWEs, rules without CWE metadata, and non-security checks were excluded rather than guessed. The precision target in the backlog still requires manually reviewed hits from public repositories; this score does not meet or claim that target. No rule was tuned against this benchmark during this measurement.

## Reproduction

Fetch the pinned upstream checkout outside the repository, then run Semgrep statically over its Java test source directory. For this environment, use its configured CA bundle if the default trust store is empty:

```sh
SSL_CERT_FILE=/path/to/ca-bundle.pem \
SEMGREP_ENABLE_VERSION_CHECK=0 \
semgrep scan \
  --config src/aletheore/static_analysis/semgrep_rules \
  --metrics=off --disable-version-check --timeout 10 --json \
  /path/to/BenchmarkJava/src/main/java/org/owasp/benchmark/testcode \
  > /tmp/aletheore-owasp-semgrep.json

python benchmarks/deterministic-sast-corpora/score_owasp_semgrep_json.py \
  /tmp/aletheore-owasp-semgrep.json \
  /path/to/BenchmarkJava/expectedresults-1.2.csv
```
