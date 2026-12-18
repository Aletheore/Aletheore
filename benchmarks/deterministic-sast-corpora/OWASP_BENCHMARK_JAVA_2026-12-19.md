# OWASP Benchmark Java scanner snapshot — 2026-12-19

## Provenance and handling

- Upstream: [OWASP-Benchmark/BenchmarkJava](https://github.com/OWASP-Benchmark/BenchmarkJava)
- Benchmark checkout: `86d670ff5ef683a73ba81926c7ba69412e77d364`
- Dataset labels: Benchmark 1.2 `expectedresults-1.2.csv`
- SHA-256 of the labels file: `1809f6a690c6cf7dd6685df6ebe2eef8fe3ca93d19a7ca0ce45987ca4f5d78e1`
- Baseline scanner rules: Aletheore commit `b23bdf2ae04152d32e98e9b47befc0d576789f0b` (403 rules)
- Revised scanner rules: Aletheore commit `4a2b4238b5c4d5ac1aa23a91e9fd212ab7f76741` (404 rules)
- Scanner: Semgrep OSS 1.177.0, metrics and version checks disabled
- Baseline scan JSON SHA-256: `0b94f1574781fb3a97b8b4687cf708400325a24314a2f9ed3db173d4ed145b60`
- Revised scan JSON SHA-256: `5bc4a0eb6308c687cdb598042f25cc4ae5ff8302ec57dd5a24ffe9aca908d658`
- License: the upstream checkout contains GPL version 2 terms. No benchmark source or labels are copied into this repository.
- The scan read the Java test source files only. It did not build, start, or execute the benchmark application.

## Results

Both runs scanned 2,740 Java files and parsed approximately 100% of their lines. The baseline produced 3,760 findings from 73 applicable rules; after narrowing Java cookie checks, the revised scan produced 2,251 findings from 73 applicable rules.

The benchmark has 2,740 labeled cases: 1,415 vulnerable and 1,325 safe. For an alert to be scored, the result had to target a named benchmark case, be categorized as security, and carry a CWE that exactly matched that case's expected CWE. Findings that failed any of those checks were left unscored. The baseline and revised results were:

| Metric | Count |
| --- | ---: |
| Measurement | Baseline | Revised |
| --- | ---: | ---: |
| Comparable findings | 173 | 61 |
| Vulnerable-case matches | 94 | 52 |
| Safe-case alerts | 79 | 9 |
| Finding-level label agreement | 54.3% | 85.2% |
| Unique rule/test-case pairs | 92 | 61 |
| Unique pairs on vulnerable cases | 52 | 52 |
| Unique pairs on safe cases | 40 | 9 |
| Unique-pair label agreement | 56.5% | 85.2% |

Revised unique-pair results by CWE:

| CWE | Vulnerable cases flagged | Safe cases flagged | Unique-pair agreement |
| --- | ---: | ---: | ---: |
| CWE-89 SQL injection | 9 | 5 | 64.3% |
| CWE-90 LDAP injection | 4 | 4 | 50.0% |
| CWE-614 cookie flags | 36 | 0 | 100.0% |
| CWE-643 XPath injection | 3 | 0 | 100.0% |

Only four rule IDs had directly comparable CWE-labeled findings. The baseline cookie-flags hint caused most of the safe-case matches because its generic expression looked for flags on the same line as Java `addCookie(...)` and missed setters on the cookie object. The revised scan excludes Java from that line-based heuristic and adds a Java rule that checks for both Secure and HttpOnly setters on the same object within the containing method. Its safe-case alerts dropped from 31 unique cases to zero in this benchmark. The revised rule is still marked as a hint pending independent review.

## Current catalog snapshot — PR head `dd0320ad` (2026-12-19)

This follow-up rescanned the same pinned benchmark with the 409-rule catalog
after adding canonical CWE identifiers to command-injection metadata and
calibrating the structural Java command and ECB checks as low-confidence
hints. The scorer now recognizes CWE-78 findings that the earlier exact-CWE
scorer excluded because their tags contained prose.

| Metric | Current catalog |
| --- | ---: |
| Rules / Java files scanned | 409 / 2,766 |
| Total scanner findings | 2,266 |
| Comparable CWE-matched findings | 211 |
| Vulnerable-case matches | 126 |
| Safe-case alerts | 85 |
| Unique-pair label agreement | 59.7% |

| CWE | Vulnerable cases flagged | Safe cases flagged | Unique-pair agreement |
| --- | ---: | ---: | ---: |
| CWE-78 command injection | 46 | 49 | 48.4% |
| CWE-89 SQL injection | 9 | 5 | 64.3% |
| CWE-90 LDAP injection | 4 | 4 | 50.0% |
| CWE-327 ECB crypto | 0 | 27 | 0.0% |
| CWE-328 weak hash | 28 | 0 | 100.0% |
| CWE-614 cookie flags | 36 | 0 | 100.0% |
| CWE-643 XPath injection | 3 | 0 | 100.0% |

The command-injection and ECB checks remain low-confidence hints; the ECB
pattern is explicitly labeled as such. This score shows where to direct manual
review and tuning. It is a planted benchmark, not a representative customer
repository or the backlog's required manually reviewed public-repository
sample, so it does not qualify any rule for promotion out of hint status.

The exact Semgrep JSON used for this snapshot has SHA-256
`d46f3cfabe72f3fbe15e0dd5b4348edb24aa3dc3277f2748402ab8b35857c5b2`.
The benchmark revision, expected-results checksum, Semgrep version, and
reproduction procedure above remain unchanged.

## Limits

This is a controlled, planted benchmark, not a representative production-repository precision score. Its labels are per test case and CWE; a case-level label cannot establish that every individual alert on a vulnerable file is exploitable. Results for other CWEs, rules without CWE metadata, and non-security checks were excluded rather than guessed. The revised cookie rule was changed after inspecting this benchmark's safe cases, so the revised score is development evidence, not a held-out result. The precision target in the backlog still requires manually reviewed hits from public repositories; this score does not meet or claim that target.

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
