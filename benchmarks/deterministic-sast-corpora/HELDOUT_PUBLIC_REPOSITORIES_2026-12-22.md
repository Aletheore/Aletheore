# Held-out public repository cohort — 2026-12-22

This cohort was pinned before running the current rule catalog. Its purpose is
to measure what the deterministic SAST scanner reports in real projects across
all 13 supported source languages. It supplements labeled benchmark data; a
finding is not automatically a true positive, and the repository list alone
does not provide ground truth.

The exact projects and revisions are in
[`heldout-public-repositories-2026-12-22.lock`](heldout-public-repositories-2026-12-22.lock).
Fetch them outside the repository with:

```sh
benchmarks/deterministic-sast-corpora/fetch-heldout-cohort.sh /path/outside/the/repository
```

The projects were previously used as language and graph-resolution examples,
but the prior SAST corpus report lists OWASP Benchmark, CASTLE, and three
different public snapshots as the rule-development/evaluation data. This
cohort is held out from those SAST tuning runs. Any project-specific SAST
inspection or rule change after examining these results invalidates its
held-out status; record such reuse rather than silently retaining the label.

The evaluation report must record the scanner and Semgrep versions, rule
catalog digest, each exact commit, scan errors/timeouts/skips, the complete
finding population, deterministic sample method, and per-finding manual
disposition. Report aggregate precision only with a clear denominator and
separate confirmed, contextual, and unconfirmed outcomes. Do not promote any
rule based on an aggregate sample: the product gate requires at least 50
reviewed hits for that individual rule and at least 80% confirmed precision.

## Initial scan — 2026-12-22

This is a coverage run, not a precision estimate. No hits have manual
dispositions yet, so the 8,407 static findings below must not be presented as
confirmed vulnerabilities. The projects were pinned before this catalog scan;
the C++ crash fix was made only after the `fmt` full scan exposed it. That fix
does not change the SAST rules, but `fmt` is now consumed for scanner/parser
reliability evaluation and should not be reused as a blind precision cohort.

Environment and scanner:

- Aletheore `0.25.0`, CLI `0.18.1`, Semgrep `1.177.0`.
- YAML catalog digest (sorted repository-relative paths, NUL-separated with a
  trailing NUL):
  `33bce33ab87e89848e70c22a8e556b61e3939f8e2f71ca2686cfb7ed3fdabac1`.
- Semgrep registry auto-config was unavailable in this environment because
  metrics were disabled and no explicit registry configuration was supplied.
  The reported Semgrep population is local-catalog-only.
- All 13 full scanner runs completed after adding a guard for C++ function
  declarations without bodies. There were no timeouts. Full scan runs included
  route and call-edge mapping; optional Joern, Bearer, infrastructure, compiler
  front ends, and registry rules were skipped or unavailable and are not
  counted as coverage.

| Language | Project | Local catalog hits | Semgrep partial parse skips | Full static findings | Native graph parse skips |
| --- | --- | ---: | ---: | ---: | ---: |
| Python | typer | 153 | 0 | 933 | 0 |
| JavaScript | axios | 588 | 0 | 1,009 | 0 |
| TypeScript | zod | 289 | 5 | 693 | 4 |
| Go | cli | 42 | 8 | 390 | 1 |
| Java | commons-io | 120 | 0 | 1,996 | 0 |
| Ruby | sinatra | 115 | 0 | 2,062 | 0 |
| PHP | symfony-http-foundation | 82 | 1 | 147 | 1 |
| C# | AutoMapper | 441 | 67 | 584 | 2 |
| Rust | anyhow | 30 | 2 | 58 | 2 |
| C | cJSON | 16 | 4 | 77 | 0 |
| C++ | fmt | 103 | 16 | 142 | 0 |
| Kotlin | kotlinpoet | 45 | 2 | 86 | 0 |
| Swift | Alamofire | 124 | 12 | 230 | 5 |
| **Total** | **13 repositories** | **2,148** | **117** | **8,407** | **15** |

The full static finding count combines rule families and confidence levels; it
is not the Semgrep hit count and is not deduplicated into a precision
denominator. The 117 Semgrep partial parses show substantial remaining parser
coverage gaps, especially in C# (67 files), C++ (16), Swift (12), and Go (8).
The native graph pass skipped 15 files across TypeScript, Go, PHP, C#, Rust,
and Swift. Fix and remeasure these before claiming complete parsing coverage.

The complete JSON output for each run is retained outside the repository under
`/private/tmp/aletheore-sast-heldout-2026-12-22/results/`; these large generated
files are intentionally not committed. The exact cohort revisions and fetch
script are committed so the scan can be reproduced. Next evaluation work is a
deterministic review of a 50-hit sample per highest-volume rule, with
confirmed, contextual, and unconfirmed outcomes recorded individually.
