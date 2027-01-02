# CWE-Bench Java Spark path traversal patch pair — 2026-12-19

## Provenance and method

- Dataset: [iris-sast/cwe-bench-java](https://github.com/iris-sast/cwe-bench-java), checkout `afe0ebd0adc237abb46255f9cd479b1d71819136`.
- Case: `perwendel__spark_CVE-2018-9159_2.7.1`, CVE-2018-9159, CWE-22.
- Project: [perwendel/spark](https://github.com/perwendel/spark).
- Vulnerable snapshot: `5316c0d0f057daaf556c3907c20df975f7bf8a8a`.
- Fixed snapshot: `030e9d00125cbd1ad759668f85488aba1019c668`.
- Intermediate patch snapshot: `a221a864db28eb736d36041df2fa6eb8839fc5cd` (also listed by the dataset as a fix commit).
- Target: `src/main/java/spark/resource/ClassPathResource.java` only.
- Scanner: Semgrep OSS 1.177.0, using `path-traversal.yaml`; no build or source execution.

The benchmark's project metadata labels the case CWE-22 and identifies the vulnerable and fix commits. The path traversal rule reported the constructor that cleans and stores the supplied path in the vulnerable snapshot (line 77), and reported no findings in either the intermediate patch snapshot or the fixed snapshot. Both patch snapshots reject invalid paths before storing the cleaned path. The dataset also lists `ce9e11517eca69e58ed4378d1e47a02bd06863cc`; its target file blob was not available in the local partial clone, and network access was unavailable, so it was not scored.

## Result and limits

| Snapshot | Findings from `java-classpath-resource-path-unvalidated-hint` |
| --- | ---: |
| Vulnerable `5316c0d0` | 1 |
| Intermediate patch `a221a864` | 0 |
| Fixed `030e9d00` | 0 |

This is one real vulnerable/fixed source pair, one intermediate patch snapshot, and one target file. It is a useful regression and patch-pair check, not a hit-rate or precision estimate. The CWE-Bench case lists related changed files and functions; this scan did not establish that the rule detects the full end-to-end exploit or cover other Spark CVEs.
