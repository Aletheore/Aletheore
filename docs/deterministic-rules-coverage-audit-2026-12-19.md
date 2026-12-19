# Deterministic scanner coverage audit — 2026-12-19

This records the additional coverage concerns raised while extending PR #1942.
The counts below describe this branch's catalog, not measured production hit
rates. A rule firing on a fixture proves only that specific pattern matched.

## Current catalog snapshot

Measured from `src/aletheore/static_analysis/semgrep_rules/*.yaml`:

| Measure | Current count |
| --- | ---: |
| Rules | 409 |
| Security category | 209 |
| Canonical CWE metadata | 353 |
| Security rules with CWE metadata | 208 of 209 (one documented broad-hint exception) |
| Taint-mode rules | 106 |
| Generic-language rules | 97 |
| Confidence: HIGH / MEDIUM / LOW | 44 / 160 / 205 |
| Severity: ERROR / WARNING / INFO | 1 / 177 / 231 |

The earlier PR counts (369 rules, 12 CWE-tagged, 84 taint rules) are stale for
this branch. Most syntax-only rules remain hints; the scanner must not present
their matches as confirmed taint flows. A high LOW-confidence share remains an
explicit calibration concern.

## Findings and follow-up

| Finding | Branch evidence | Remaining work |
| --- | --- | --- |
| CWE/reporting gaps | Added canonical CWE metadata for hidden agent-instruction content; reclassified the security-adjacent TODO detector as correctness. A catalog test now requires canonical CWE IDs for all concrete security rules. `python-global-home-write` is the only documented exception because it flags a broad review condition without establishing a specific CWE. | Keep tags evidence-based; add a taxonomy mapping only when a rule proves the mapped weakness. |
| Non-security rules dilute the security count | 209 of 409 rules are security; the rest are useful correctness, performance, supply-chain, portability and reliability checks. | Report category counts separately in scanner output and release notes; don't market the full catalog as security rules. |
| Uneven language depth / cloned hints | The fixture matrix is checked against the live parser-supported languages: C, C++, C#, Go, Java, JavaScript, Kotlin, PHP, Python, Ruby, Rust, Swift and TypeScript. Several sink classes now have explicit safe controls, including JavaScript/TypeScript XSS, XML parser settings, and C/C++ unsafe-memory patterns. | Keep positive and safe fixtures per applicable language; expand language-specific sources, sinks, sanitizers and framework idioms before promoting hint confidence. |
| Safe behavior and false positives are under-tested | The fixture list currently has 1,194 rule/fixture rows; 364 rows explicitly mark safe controls across 192 rules. The audited-class test requires controls by fixture language for selected injection, memory-safety, request, header, session, token and weak-crypto families. | Add explicit safe controls for the remaining security rules and build a held-out, manually reviewed real-repository sample. Fixture success is not a precision score. |
| Missing vulnerability names | Current fixtures and rules include NoSQL, LDAP, XPath, JNDI, browser XSS sinks, XML external-entity settings, C buffer/format-string/unsafe-copy/use-after-free cases, ReDoS, TOCTOU, CSP/session/clickjacking and SAML checks. | Audit source/sink semantics and framework coverage; names in a catalog do not establish comprehensive detection. |
| Lockfile formats | `dependency_lockfile_scanner.py` handles `Pipfile.lock`, `pubspec.lock`, `mix.lock` and `Podfile.lock`. Maven `pom.xml` is handled as a dependency manifest by the advisory scanner, not a lockfile. | Retain format-specific regression tests and state this distinction in SCA coverage summaries. |
| Lock-order aliases | The current scanner resolves local variable aliases and direct helper-parameter mappings, including unambiguous cross-file helpers. Tests cover reversed identities and safe identical orders. | Chained helper summaries and alias resolution across control-flow branches are intentionally not inferred; keep those limits explicit and add cases before extending the analysis. |
| SQL index dialects | Schema parsing uses sqlglot, but dialect-specific index behavior still needs a tested matrix. | Add positive and negative D3 cases for PostgreSQL, SQLite, SQL Server, MySQL and MariaDB; document unsupported DDL explicitly. |
| GitHub App integration | Unit coverage without the backing database and Redis does not verify those integration paths. | Add service-backed integration coverage for `semantic_checks.py` and `jobs.py`, or clearly separate unverified deployment paths from unit-tested behavior. |

## External evaluation limits

`benchmarks/deterministic-sast-corpora/` records a pinned OWASP Java Benchmark
run and one CWE-Bench Java vulnerable/fixed path-traversal pair. The OWASP
snapshot reports 59.7% unique-pair agreement on 211 CWE-comparable findings;
it is a planted corpus, was used during development, and does not meet the
backlog's requirement for a manually reviewed public-repository sample. A
targeted Python scan produced zero findings and therefore cannot estimate
precision. No hit-rate claim is made here.

Do not download or execute third-party benchmark applications in normal test
runs. Keep corpus acquisition and scoring opt-in, pin revisions and licenses,
and score fixed/vulnerable pairs against held-out labels.

## Public-project precision work in progress

A fixed public Spark Java snapshot (`perwendel/spark` at
`030e9d00125cbd1ad759668f85488aba1019c668`) was scanned with the full 409-rule
catalog. Review and rule refinements reduced its observed findings from 71 to
28, then to 22. The latest change requires the Java quadratic-string-building
hint to apply to a declared `String` accumulator in a method containing a loop;
this removed six numeric-counter false positives while preserving the positive
string fixture. The full deterministic Semgrep fixture test passes (8 tests).
This is one fixed project snapshot and the remaining findings still need
individual manual review; it is not a precision estimate. The larger
held-out, manually reviewed sample remains incomplete.
