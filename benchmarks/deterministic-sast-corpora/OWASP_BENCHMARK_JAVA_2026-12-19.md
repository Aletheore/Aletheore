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

| Metric | Baseline | Revised |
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
reproduction procedure above remain unchanged. The original recorded figures
are finding/unique-pair agreement and do not include case-level recall. The
scorer now also computes case-level TP/FP/FN/TN, precision, recall, specificity,
and F1 for the CWEs declared by security rules in a supplied catalog. It also
emits sorted `case_level_mismatches` with case IDs, expected labels, detection
state, and matching rule IDs so aggregate false positives and false negatives
can be reviewed directly. Rerun the historical JSON with the current catalog
to produce those additional metrics; they are not inferred retroactively here.

## Historical full catalog scan — rule catalog at `01335a6f`

The catalog at commit `01335a6f` was scanned against the same pinned benchmark.
It contained 418 rules (catalog SHA-256
`9f3fcd048a0f36a618d3214863ce57e47bc5d4417bb0ab8532b9fae450ae3085`); Semgrep
was 1.177.0. The scan covered 2,740 tracked Java files, ran 75 applicable
rules (39 Java-specific and 36 multi-language), produced 2,086 findings, and
parsed approximately 100% of lines. Semgrep reported zero errors, ordinary
rule timeouts, and taint fixpoint timeouts. Scan JSON SHA-256:
`755c770480db525655301e3e86fe4fbb5bc91267a2075cb7e719fd0d9d5ed48b`.

Case-level scoring treats a benchmark case as detected when at least one
security finding has the exact expected CWE. It evaluates 2,614 cases across
the 10 CWEs that intersect both the benchmark labels and the security catalog;
126 cases with other CWEs are reported as unscorable.

| Case-level outcome | Count |
| --- | ---: |
| True positives | 282 |
| False positives | 175 |
| False negatives | 1,050 |
| True negatives | 1,107 |
| Precision | 61.7% |
| Recall | 21.2% |
| Specificity | 86.3% |
| F1 | 31.5% |

| CWE family | TP | FP | FN | TN |
| --- | ---: | ---: | ---: | ---: |
| CWE-22 path traversal | 0 | 0 | 133 | 135 |
| CWE-78 command injection | 46 | 49 | 80 | 76 |
| CWE-79 XSS | 17 | 6 | 229 | 203 |
| CWE-89 SQL injection | 148 | 89 | 124 | 143 |
| CWE-90 LDAP injection | 4 | 4 | 23 | 28 |
| CWE-327 weak crypto | 0 | 27 | 130 | 89 |
| CWE-328 weak hash | 28 | 0 | 101 | 107 |
| CWE-330 randomness | 0 | 0 | 218 | 275 |
| CWE-614 cookie flags | 36 | 0 | 0 | 31 |
| CWE-643 XPath injection | 3 | 0 | 12 | 20 |

The low recall is material: these taint rules are a bounded set of source/sink
models, not broad detection of every planted flow. The result is development
evidence from a corpus already inspected during rule work. It must not be used
as held-out precision or to promote a rule; it identifies path traversal, XSS, and command injection as immediate
coverage and model-quality follow-ups. The full-catalog run predates the Java
servlet path-traversal additions below; compare its CWE-22 row with the focused
profile rather than treating it as current coverage.

## Previous full catalog scan — PR #1942 head `7901095f`

The 419-rule catalog at commit `7901095f` (before the subsequent Java SQL source and sink expansions) scanned the same 2,740 Java files
with Semgrep 1.177.0. Semgrep selected 75 applicable rules (39 Java-specific,
36 multi-language), produced 2,179 findings, parsed approximately 100% of
lines, and reported zero scan errors, ordinary rule timeouts, or taint fixpoint
timeouts. Scan JSON SHA-256:
`d51a5f17858c8803795335325023cd8fb6b24934f6a0449574490076234586df`.

Case-level scoring covered 2,614 cases across the 10 catalog-supported CWEs;
126 other cases are unscorable.

| Case-level outcome | Count |
| --- | ---: |
| True positives | 331 |
| False positives | 219 |
| False negatives | 1,001 |
| True negatives | 1,063 |
| Precision | 60.2% |
| Recall | 24.8% |
| Specificity | 82.9% |
| F1 | 35.2% |

| CWE family | TP | FP | FN | TN |
| --- | ---: | ---: | ---: | ---: |
| CWE-22 path traversal | 49 | 44 | 84 | 91 |
| CWE-78 command injection | 46 | 49 | 80 | 76 |
| CWE-79 XSS | 17 | 6 | 229 | 203 |
| CWE-89 SQL injection | 148 | 89 | 124 | 143 |
| CWE-90 LDAP injection | 4 | 4 | 23 | 28 |
| CWE-327 weak crypto | 0 | 27 | 130 | 89 |
| CWE-328 weak hash | 28 | 0 | 101 | 107 |
| CWE-330 randomness | 0 | 0 | 218 | 275 |
| CWE-614 cookie flags | 36 | 0 | 0 | 31 |
| CWE-643 XPath injection | 3 | 0 | 12 | 20 |

Compared with the earlier 418-rule full scan, the Java servlet source additions
flagged 49 more vulnerable cases and 44 more safe cases. Overall recall rose
from 21.2% to 24.8%, while precision fell from 61.7% to 60.2%. The path rule
remains a review hint; the focused profile describes its remaining constant-
branch and context limitations. These are development results on the same
inspected planted corpus, not held-out precision evidence or promotion proof.

## Current full catalog scan — PR #1942 head `ba810cfe`

After the Java SQL source and sink expansion, the 419-rule catalog scanned the
same 2,740 Java files with Semgrep 1.177.0. Semgrep selected 75 applicable
rules (39 Java-specific and 36 multi-language), produced 2,306 findings,
parsed approximately 100% of lines, and reported zero scan errors, ordinary
rule timeouts, and taint fixpoint timeouts. Scan JSON SHA-256:
`e732cb5559fac3bf1cb35b70b105d0df1b7b9d75c7bb1b6720f455954fd1ac85`.

Case-level scoring covered 2,614 cases across the 10 catalog-supported CWEs;
126 other cases are unscorable.

| Case-level outcome | Count |
| --- | ---: |
| True positives | 410 |
| False positives | 267 |
| False negatives | 922 |
| True negatives | 1,015 |
| Precision | 60.6% |
| Recall | 30.8% |
| Specificity | 79.2% |
| F1 | 40.8% |

| CWE family | TP | FP | FN | TN |
| --- | ---: | ---: | ---: | ---: |
| CWE-22 path traversal | 49 | 44 | 84 | 91 |
| CWE-78 command injection | 46 | 49 | 80 | 76 |
| CWE-79 XSS | 17 | 6 | 229 | 203 |
| CWE-89 SQL injection | 227 | 137 | 45 | 95 |
| CWE-90 LDAP injection | 4 | 4 | 23 | 28 |
| CWE-327 weak crypto | 0 | 27 | 130 | 89 |
| CWE-328 weak hash | 28 | 0 | 101 | 107 |
| CWE-330 randomness | 0 | 0 | 218 | 275 |
| CWE-614 cookie flags | 36 | 0 | 0 | 31 |
| CWE-643 XPath injection | 3 | 0 | 12 | 20 |

Compared with the previous 419-rule full scan, Java SQL source/sink additions
identified 79 more vulnerable cases and 48 more safe cases. Overall recall rose
from 24.8% to 30.8%, and precision moved from 60.2% to 60.6%. The SQL rule
remains a hint; these are development results from the same inspected planted
corpus, not held-out precision evidence or promotion proof.

## Current full catalog scan — PR #1942 head `03e90034`

The next 419-rule scan includes expanded Java servlet writer sinks for
`println`, overloaded `write`, `append`, `printf`, and `format`, plus an ESAPI
HTML-encoding sanitizer. It adds `getQueryString` alongside the existing
`getParameter` and `getHeader` sources. Broader enumeration, map/name and cookie
source experiments produced more safe-case alerts; high-complexity variants
also timed out in exploratory runs. Semgrep 1.177.0 scanned the same 2,740
files with four workers, parsed approximately 100% of lines, and reported zero
errors or timeouts. The run produced 2,559 findings. Scan JSON SHA-256:
`587f3b75c70611c806ea4ae800dfddf41ead8e38d3c427d96c7995604d607bcc`.

Case-level scoring covers the same 2,614 cases over 10 supported CWEs; 126
cases remain unscorable.

| Case-level outcome | Count |
| --- | ---: |
| True positives | 495 |
| False positives | 301 |
| False negatives | 837 |
| True negatives | 981 |
| Precision | 62.2% |
| Recall | 37.2% |
| Specificity | 76.5% |
| F1 | 46.5% |

| CWE family | TP | FP | FN | TN |
| --- | ---: | ---: | ---: | ---: |
| CWE-22 path traversal | 49 | 44 | 84 | 91 |
| CWE-78 command injection | 46 | 49 | 80 | 76 |
| CWE-79 XSS | 102 | 40 | 144 | 169 |
| CWE-89 SQL injection | 227 | 137 | 45 | 95 |
| CWE-90 LDAP injection | 4 | 4 | 23 | 28 |
| CWE-327 weak crypto | 0 | 27 | 130 | 89 |
| CWE-328 weak hash | 28 | 0 | 101 | 107 |
| CWE-330 randomness | 0 | 0 | 218 | 275 |
| CWE-614 cookie flags | 36 | 0 | 0 | 31 |
| CWE-643 XPath injection | 3 | 0 | 12 | 20 |

Relative to `ba810cfe`, this iteration found 85 additional vulnerable CWE-79
cases and 34 additional safe CWE-79 cases. Java XSS case-level recall increased
from 6.9% to 41.5%, with 71.8% precision; the rule remains an INFO hint because
this corpus does not establish production precision. Overall recall improved
to 37.2% with 62.2% precision. These are
development measurements on the inspected planted corpus, not held-out
promotion evidence.

## Focused Java taint profiles

Fixture-backed Java source/sink profiles cover servlet and JDBC APIs. The SQL
profile reflects rule revision `ba810cfe`; the path profile reflects
`14e721d4`; the servlet XSS profile reflects `03e90034`. Semgrep 1.177.0
scanned the same 2,740 Java files with four workers and a 10-second per-rule
limit; each focused profile parsed approximately 100% of lines and reported
zero scan errors and zero taint fixpoint timeouts.

| Focused rule | Findings | Eligible labeled cases | TP | FP | FN | TN | Precision | Recall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| SQL injection (CWE-89) | 364 | 504 | 227 | 137 | 45 | 95 | 62.4% | 83.5% |
| Path traversal (CWE-22) | 93 | 268 | 49 | 44 | 84 | 91 | 52.7% | 36.8% |
| Java servlet XSS (CWE-79) | 313 | 455 | 102 | 40 | 144 | 169 | 71.8% | 41.5% |

The focused SQL profile tests the cookie-source change made after the full
catalog scan above. The SQL rule covers `getHeaders`, servlet cookie values read
inside typed cookie loops, parameter maps/arrays, overloaded JDBC
`prepareStatement`/`prepareCall`,
and typed Spring `JdbcTemplate` query,
batch, update, and execute sinks. Safe bound-value controls stay quiet; a
regression control keeps untyped `MessageDigest.update` out of the SQL sink.
The rule deliberately avoids a global SQL escaping sanitizer because safety
depends on driver, dialect, encoding, and SQL value context; it models dynamic
SQL text at sinks and excludes literal templates with separately bound values.
The current case-level mismatch report identifies 137 SQL false-positive cases
and 45 false-negative cases, all attributed to `sql-injection-java-hint` in this
focused profile. Source review of safe cases `BenchmarkTest00104`,
`BenchmarkTest00105`, `BenchmarkTest00114`, and `BenchmarkTest00191` confirms
compile-time-constant branch conditions: the tainted assignment is present in
an unreachable branch. The rule remains a non-blocking hint; no benchmark-ID
or source-shape suppression was added because Semgrep does not prove general
constant-expression branch reachability here.

The path rule adds servlet header values (`getHeader`/`getHeaders`), imported
and fully qualified cookie loop sources, parameter map/array and query-string
sources; fully qualified and overloaded `FileInputStream`, `FileOutputStream`,
`FileReader`, `FileWriter`, and `RandomAccessFile` sinks; and safe fixed-path
controls. It does not treat `normalize()` or `canonicalize()` alone as a
sanitizer because the path still needs a root-containment check. Some safe-labeled
benchmark cases use a request value behind a compile-time constant branch; the
bounded flow analysis does not prove that branch, contributing false positives.
The precision remains hint-level and should not be generalized beyond this corpus.

Rule-file SHA-256 values: SQL `8f906a440184f80467e4016b7a3a7140d4fe73cf9842c155d7de5c53b2d67afa`,
path `d99161f771b3f07916506a81094f7649e440d9c38617d25671a6ac0a91f2c52d`,
Java servlet XSS `40ec555b9f56c089ed1ecf50486779bbd690da4173d897a5ddfed2c9cf0a3940`.
Scan JSON SHA-256 values: SQL `cb1196c3f3be0ddb32b3e2eeee386bbbe676211b0482c1c404ca1fb96b10659a`,
path `31fea5ccf2ef5c43240699edbbb43c68958a1c6469554d723c230204de2f9e18`,
Java servlet XSS filtered result `05fc7ce52aa1e9ecc4ad8bc5ff7e12bf468d0d8d8209f0f6593512c8c5b7083b`.
These focused runs are development evidence on the already inspected planted
corpus, are not held out, and do not promote the rules out of INFO hint status.

## Full catalog evaluation — PR #1942 head `0071a832` (2026-12-20)

The then-current 464-rule catalog (`0071a832e8e7dd8d2e081428260fabd452268e24`;
catalog SHA-256 `17467ebc26324f87301a1fede0fd7b32cc71e9f5c42657e61c3b40ada7302786`)
was run with Semgrep OSS 1.177.0 against the same pinned 2,740-file Java
benchmark. The scan used four jobs, a 10-second per-rule timeout,
`--timeout-threshold 3`, and `--max-target-bytes 0` (no file-size cap). It
completed in approximately 132 seconds with 79 applicable rules, 2,287
findings, no scan errors or taint fixpoint timeouts, and all source files
parsed. Scan JSON SHA-256:
`f6483bbfd6eebba0032b730d902523c7bf35d4cb13c1668f8596d723725c6223`.

The scorer considered 2,614 cases across 10 CWEs represented in both the
benchmark labels and security rules; 126 cases were unscorable. A case is a
true positive only when a security finding carries the case's expected CWE.

| Case-level outcome | Count |
| --- | ---: |
| True positives | 495 |
| False positives | 301 |
| False negatives | 837 |
| True negatives | 981 |
| Precision | 62.2% |
| Recall | 37.2% |
| Specificity | 76.5% |
| F1 | 46.5% |

| CWE family | TP | FP | FN | TN | Precision | Recall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| CWE-22 path traversal | 49 | 44 | 84 | 91 | 52.7% | 36.8% |
| CWE-78 command injection | 46 | 49 | 80 | 76 | 48.4% | 36.5% |
| CWE-79 XSS | 102 | 40 | 144 | 169 | 71.8% | 41.5% |
| CWE-89 SQL injection | 227 | 137 | 45 | 95 | 62.4% | 83.5% |
| CWE-90 LDAP injection | 4 | 4 | 23 | 28 | 50.0% | 14.8% |
| CWE-327 weak crypto | 0 | 27 | 130 | 89 | 0.0% | 0.0% |
| CWE-328 weak hash | 28 | 0 | 101 | 107 | 100.0% | 21.7% |
| CWE-330 randomness | 0 | 0 | 218 | 275 | n/a | 0.0% |
| CWE-614 cookie flags | 36 | 0 | 0 | 31 | 100.0% | 100.0% |
| CWE-643 XPath injection | 3 | 0 | 12 | 20 | 100.0% | 20.0% |

There were 801 comparable findings: 500 matched vulnerable cases and 301
matched safe cases (finding-level precision 62.4%). The 796 unique
rule/test-case pairs contained 495 vulnerable matches and 301 safe-case
alerts. SQL injection is still a major noise source (137 safe cases), as are
the structural command-injection hint (49) and path-traversal hint (44).
Because this is the same inspected planted corpus, these counts are a
development baseline only. They do not establish held-out or public-repository
precision and do not justify promoting hints. Rule-level flow refinement and
independent review remain necessary.

## Java SQL constant switch follow-up — 2026-12-20

The constant-branch proof also handles ordinary Java `switch` statements. This
closes a distinct gap exposed by `BenchmarkTest00191`, where a constant
`charAt` selector chooses a literal SQL component while request-derived
assignments occur only in other switch cases. A fresh Semgrep 1.177.0 run of
the focused Java SQL rule covered 2,740 files, ran one applicable rule, parsed
approximately 100% of lines, and reported no errors or timeouts. The raw rule
produced 364 findings. The structural post-filter removed 21 cases, all
safe-labeled and none vulnerable-labeled. The filtered result is 227 TP, 116
FP, 45 FN and 116 TN across 504 CWE-89 cases (66.2% precision, 83.5% recall),
compared with 227 TP, 137 FP, 45 FN and 95 TN before filtering. Removed
safe-labeled cases: BenchmarkTest00104, BenchmarkTest00105, BenchmarkTest00114,
BenchmarkTest00191, BenchmarkTest00329, BenchmarkTest00333,
BenchmarkTest00340, BenchmarkTest00343, BenchmarkTest00344,
BenchmarkTest00430, BenchmarkTest00436, BenchmarkTest00437,
BenchmarkTest00514, BenchmarkTest00517, BenchmarkTest00601,
BenchmarkTest00605, BenchmarkTest00763, BenchmarkTest00772,
BenchmarkTest00774, BenchmarkTest00838 and BenchmarkTest00851. This is still
development evidence from the inspected corpus, not held-out precision. The
raw and filtered Semgrep JSON SHA-256 values are respectively
`d2ee90ab9d144521f255b493106c51ed56c3fe137d63272ba9b7b4ed2e17729e` and
`80924b99b35eea16b1c7f0cbbc2888573c4c88ace0bec99f9dda7916d41d6e0c`;
the structural filter SHA-256 is
`4c869bab79b6266ba8487a67649b72b119cfac9a7a9c58f2345e1b87600f7f42`. The
Java branch tests and Semgrep scanner regression tests passed (52 tests).

## Spring JDBC constant-branch filter coverage — 2026-12-20

The structural Java SQL filter now extracts SQL arguments from Spring
`JdbcTemplate` sinks (`query`, `queryForObject`, `queryForList`, `queryForMap`,
`queryForRowSet`, `queryForLong`, `queryForInt`, and `update`) and native JPA
query sinks, in addition to JDBC `Statement` methods. This lets the existing
constant-branch proof apply to Spring SQL calls rather than leaving their
tainted local assignments outside the dependency walk.

A focused Semgrep 1.177.0 scan ran the custom SQL rule on all 2,740 Java test
files with four jobs, a 10-second rule timeout, and no scan errors. It returned
364 findings. Adding the Spring/JPA sink names to the dependency walk reduced
safe-case alerts from 97 to 90 without removing a vulnerable-labeled case.
The filter now also recognizes straight-line local `HashMap` lookups in a
unique same-file helper: it proves an input-free literal-key lookup safe, while
keeping a lookup of an input-tainted value. The resulting SQL-CWE score is 227
vulnerable matches, 84 safe-case alerts, 45 false negatives, and 148 true
negatives (73.0% precision, 83.5% recall). Raw and final filtered JSON SHA-256
values:
`152bce8f9fb3a74ba9ef9fa881df3fa346da8d569a95e2ee82812e4e7a825a84` and
`bee5f1fa5b9f6c61f419c740b10947e644545e7f4f92b988f9797f5a38f29a0a`.
Java constant-branch and Semgrep scanner regression tests passed (61 tests).

This remains development evidence from the inspected planted corpus, not a
held-out precision result. Most remaining safe SQL alerts involve conditional
list operations, helper returns, and other collection patterns; those remain
unproven by the structural filter and should stay visible as hints.

### Local list helper refinement — 2026-12-20

The filter now proves one additional narrow case: a unique same-file helper
that starts with a safe return value, performs straight-line operations on a
local `ArrayList` or `LinkedList` inside a single no-`else` guard, and returns
an element proven to be a safe literal after a constant-index removal. Loops,
aliases, multiple guards, unknown indexes, and tainted final values remain
findings. Positive and negative regression tests cover removal of the tainted
element and a lookup that still selects it.

Applying this filter to the exact SQL scan JSON above removed 12 additional
safe-case alerts (84 to 72) while preserving all 227 vulnerable-case matches.
That is 75.9% precision and 83.5% recall on the same development corpus. The
filtered JSON SHA-256 is
`18784bf371cb8082de5a8de05dbbd52d1f75e3280bfa342571ed271d4c0efd0f`. This is
still development evidence from an inspected planted corpus, not held-out
precision evidence. The static-helper refinement below supersedes this score.

### Unique static-helper refinement — 2026-12-20

The same-file helper proof also accepts a receiverless call only when it
resolves to one same-class static method with matching arity. This covers
Java's constant-`switch` helper shape while rejecting inherited,
instance-dispatch, and overloaded ambiguity. A paired fixture proves that a
constant-selected safe switch arm is filtered and that selecting the tainted
arm remains a finding.

On the unchanged raw SQL scan, the broader Java proof yields 227 true-positive
cases, 17 safe-case alerts, 45 false negatives, and 215 true negatives for
CWE-89: 93.0% precision, 83.5% recall, 92.7% specificity, and 87.98% F1. All
227 vulnerable cases remain flagged. The filtered JSON SHA-256 is
`f1737395fc628e8d4dbe2b3f9ef612ffd2d3f0813d09226aabeeb5563f84bacb`. The
result comes from the same pinned, inspected development corpus; it is not
held-out precision and does not qualify the rule for promotion.

## Current 477-rule custom-catalog replay — PR head `d671a1d8d` (2026-12-21)

The pinned benchmark checkout remained at `86d670ff5ef683a73ba81926c7ba69412e77d364` with the unchanged Benchmark 1.2 labels (SHA-256 `1809f6a690c6cf7dd6685df6ebe2eef8fe3ca93d19a7ca0ce45987ca4f5d78e1`). The current catalog contains 477 rules. It was compiled through Aletheore's shared taint-model materializer (compiled configuration digest `b5c63520baaa528ba43b41272fbeabaf04de34c5a1867d3d6756434a3b0466f6`) and scanned with Semgrep OSS 1.177.0, four jobs, a 10-second rule timeout, a three-timeout threshold, and uncapped target size. The scan covered 2,740 Java files, ran 80 applicable custom rules (42 Java-specific and 38 multi-language), and produced 2,813 findings with zero scan errors and zero skipped rules. The benchmark application was not built or executed.

Raw scan JSON SHA-256: `f245a81cd2d93dc6a59f66eb67f223d10c1b7284179afdc16563e4ecf4e238ff`.

| Case-level outcome | Raw custom rules | After production Java constant-branch filter |
| --- | ---: | ---: |
| True positives | 630 | 630 |
| False positives | 407 | 270 |
| False negatives | 702 | 702 |
| True negatives | 875 | 1,012 |
| Precision | 60.8% | 70.0% |
| Recall | 47.3% | 47.3% |
| Specificity | 68.3% | 78.9% |
| F1 | 53.2% | 56.5% |

The production filter removed 137 `sql-injection-java-hint` findings whose only local input was proven to come from a constant-dead Java branch. It preserved all 227 SQL vulnerable-case matches and removed all 137 SQL safe-case alerts:

| CWE-89 result | Raw custom rules | After production filter |
| --- | ---: | ---: |
| True positives | 227 | 227 |
| False positives | 137 | 0 |
| False negatives | 45 | 45 |
| True negatives | 95 | 232 |
| Precision | 62.4% | 100.0% |
| Recall | 83.5% | 83.5% |

The filtered scan JSON SHA-256 is `3b4c3f02daafa01cb0fccd735c57483eb131f00b5de9e3fc28d59656f11c6636`; filtered score JSON SHA-256 is `1f6d429bb250c8bcf69abedf4559e55774fd6b72762baf753e7a64a8ddf7726b`. The other currently comparable classes still have substantial planted safe-case alerts, notably CWE-79 (119), CWE-78 (49), CWE-22 (44), and CWE-90 (18). These are concrete rule-quality follow-ups, not promotion evidence.

This scan uses the same planted benchmark that informed previous rule work, so it is development evidence only. Its overall score aggregates ten catalog-supported CWEs and cannot establish customer-repository precision. All rules remain hints unless independently reviewed on held-out repositories.

### Shared Java HTML-sanitizer model follow-up — PR head `9da034319` (2026-12-21)

Added the exact fully qualified `org.apache.commons.lang.StringEscapeUtils.escapeHtml(...)` form to the shared Java HTML-encoder model consumed by Semgrep rule materialization and Aletheore's native runtime sanitizer lookup. The safe Java fixture now covers this legacy API alongside `Encode.forHtml`. The model/materializer fixture suites passed 65 tests.

The same pinned benchmark replay kept Semgrep 1.177.0, 477 custom rules, 80 applicable rules, four jobs, a 10-second per-rule timeout, a three-timeout threshold, and uncapped target size. It scanned 2,740 Java files, emitted 2,803 findings, and reported zero errors and zero skipped rules. The updated compiled configuration digest is `ba17ad20026c769fb8cb9d2be4b35496ff590fa4e1ed4e39affb9ef063870b6b`.

| Case-level outcome | Raw custom rules | After production Java constant-branch filter |
| --- | ---: | ---: |
| True positives | 630 | 630 |
| False positives | 403 | 266 |
| False negatives | 702 | 702 |
| True negatives | 879 | 1,016 |
| Precision | 61.0% | 70.3% |
| Recall | 47.3% | 47.3% |
| Specificity | 68.6% | 79.3% |

The CWE-79 slice improved from 207 TP / 119 FP / 39 FN / 90 TN to 207 / 115 / 39 / 94: precision rose from 63.5% to 64.3%, with 84.1% recall unchanged. Four safe-case labels no longer alert after adding the direct sanitizer model. The CWE-89 result is unchanged by this sanitizer addition; the production constant-branch filter still changes it from 227 TP / 137 FP / 45 FN / 95 TN to 227 / 0 / 45 / 232.

Updated raw scan JSON SHA-256: `7b6f19487c299325b9073b7dfb3c42fa983f9bba9712492389f33843f8259898`. Filtered scan JSON SHA-256: `2f6686b18c6c79e03639202d2bcc8f20b68cf83b68ff4b67cf0abbf29b9e3e9f`. Raw and filtered score JSON SHA-256 values: `76f98a69675c89ae215958e080ab4e57e026a4c1586f1936f22aa82855d3f3a3` and `2c9a4dcdd06eb52b956bfb83b831432c1d86f0183a54f4e3889fab4b08219b3f`.

Other Java XSS safe cases remain because their sanitizer executes in a separate helper method. This single-function model does not claim interprocedural sanitizer verification. The replay is development evidence on the same inspected planted benchmark, not held-out precision evidence.

## Limits

This is a controlled, planted benchmark, not a representative production-repository precision score. Its labels are per test case and CWE; a case-level label cannot establish that every individual alert on a vulnerable file is exploitable. Results for other CWEs, rules without CWE metadata, and non-security checks were excluded rather than guessed. The revised cookie rule was changed after inspecting this benchmark's safe cases, so the revised score is development evidence, not a held-out result. The precision target in the backlog still requires manually reviewed hits from public repositories; this score does not meet or claim that target.

## Reproduction

Fetch the pinned upstream checkout outside the repository, then materialize the current rules before running Semgrep statically over its Java test source directory. Directly passing `semgrep_rules/` is invalid because the shared taint references are not Semgrep's native rule schema. For this environment, use an available CA bundle and a writable Semgrep log path:

```sh
PYTHONPATH=src python -c 'from pathlib import Path; from aletheore.static_analysis.taint_models import materialize_semgrep_rules; print(materialize_semgrep_rules(Path("src/aletheore/static_analysis/semgrep_rules"), Path("src/aletheore/static_analysis/taint_models.yaml")))' \
  > /tmp/aletheore-materialized-rules-path
RULES_DIR="$(cat /tmp/aletheore-materialized-rules-path)"
SEMGREP_LOG_FILE=/tmp/aletheore-semgrep.log \
SSL_CERT_FILE=/path/to/ca-bundle.pem \
SEMGREP_ENABLE_VERSION_CHECK=0 \
semgrep scan \
  --config "$RULES_DIR" \
  --metrics=off --disable-version-check --timeout 10 --timeout-threshold 3 \
  --jobs 4 --max-target-bytes 0 --json \
  /path/to/BenchmarkJava/src/main/java/org/owasp/benchmark/testcode \
  > /tmp/aletheore-owasp-semgrep.json

PYTHONPATH=src python - <<'PY'
import json
from pathlib import Path
from aletheore.static_analysis.semgrep_scanner import _filter_proven_dead_java_sql_findings

scan_path = Path("/tmp/aletheore-owasp-semgrep.json")
repo_path = Path("/path/to/BenchmarkJava")
payload = json.loads(scan_path.read_text(encoding="utf-8"))
payload["results"] = _filter_proven_dead_java_sql_findings(payload.get("results") or [], repo_path)
Path("/tmp/aletheore-owasp-semgrep-filtered.json").write_text(json.dumps(payload), encoding="utf-8")
PY

python benchmarks/deterministic-sast-corpora/score_owasp_semgrep_json.py \
  /tmp/aletheore-owasp-semgrep.json \
  /path/to/BenchmarkJava/expectedresults-1.2.csv \
  --rules-dir src/aletheore/static_analysis/semgrep_rules

python benchmarks/deterministic-sast-corpora/score_owasp_semgrep_json.py \
  /tmp/aletheore-owasp-semgrep-filtered.json \
  /path/to/BenchmarkJava/expectedresults-1.2.csv \
  --rules-dir src/aletheore/static_analysis/semgrep_rules
```

With `--rules-dir`, labeled cases whose CWE is present in at least one
security rule are eligible for case-level classification. Cases for CWEs
outside that catalog are reported as unscorable and do not inflate false
negatives. Without `--rules-dir`, the scorer retains the historical
finding-level and unique-pair metrics and sets `case_level` to `null`.

## Current 478-rule custom-catalog replay — PR head `fd6b4e6ef` (2026-12-21)

The pinned BenchmarkJava checkout remains at `86d670ff5ef683a73ba81926c7ba69412e77d364`, with 2,740 labeled cases and the unchanged Benchmark 1.2 label file (SHA-256 `1809f6a690c6cf7dd6685df6ebe2eef8fe3ca93d19a7ca0ce45987ca4f5d78e1`). The scanner catalog at PR head `fd6b4e6ef` has 478 rule objects in 294 YAML files. The shared taint models materialized to configuration digest `84819efa28684e38c6546ba15fdb0f1bb3e98210ab4c6f6409f5980989ff29ed`. Semgrep OSS was 1.177.0, with four jobs, a 10-second per-rule timeout, a three-timeout threshold, and uncapped target size. The command targeted the full pinned repository tree; Semgrep scanned 5,689 targets and returned 2,825 findings, zero errors, zero fixpoint timeouts, and zero skipped rules. The benchmark application was not built or executed.

Raw scan JSON SHA-256: `71cd1660341edfd09c62e2e8df2f477c25ac608a5d783610c56c2ca6f157531b`.

| Case-level outcome | Raw custom rules | After production Java constant-branch filter |
| --- | ---: | ---: |
| True positives | 630 | 630 |
| False positives | 403 | 266 |
| False negatives | 702 | 702 |
| True negatives | 879 | 1,016 |
| Precision | 61.0% | 70.3% |
| Recall | 47.3% | 47.3% |
| Specificity | 68.6% | 79.3% |
| F1 | 53.3% | 56.6% |

The existing production filter removed the 137 same-file Java SQL findings whose tainted inputs are proven to originate only in a constant-dead branch. It preserved all 227 vulnerable CWE-89 cases and removed all 137 safe-case alerts:

| CWE-89 result | Raw custom rules | After production filter |
| --- | ---: | ---: |
| True positives | 227 | 227 |
| False positives | 137 | 0 |
| False negatives | 45 | 45 |
| True negatives | 95 | 232 |
| Precision | 62.4% | 100.0% |
| Recall | 83.5% | 83.5% |
| Specificity | 40.9% | 100.0% |

Filtered scan JSON SHA-256: `95f4ad6149e5dc12036cb06ed19d0ce3e4962b8d2d29c7067e4e94a0b7f35805`. Raw and filtered score JSON SHA-256 values: `0529183e0c56186a3be1d629945c17a530c23eabf6cb6172c62bce867492ba67` and `6d220a673bb4c77c8605efa3f3621fe12f58c23c114ad58f386b0394fc432795`.

The score is exact-CWE, case-level coverage for the ten catalog-supported CWEs; 126 labeled cases with other CWEs are unscorable. The production filter changes only the SQL slice. This is a repeat on the same inspected, planted corpus, so it is current catalog-wide development evidence, not held-out precision evidence or promotion proof. It does not satisfy the backlog's manually reviewed sample of 50 real findings from public repositories.

## Java LDAP constant-branch filter follow-up — 2026-12-21

The existing conservative Java constant-branch proof now also recognizes
`DirContext.search` / `InitialDirContext.search` filter arguments. The
production post-filter applies it to `jvm-ldap-injection` results in Java;
Kotlin findings and any parse failure or uncertain dataflow remain untouched.
Regression coverage includes constant-dead input, live input, and the scanner
filter's rule-ID selection.

Reapplying the production filter to the unchanged 2,825-result raw catalog
scan removed 155 findings: the existing 137 proven-dead Java SQL cases plus
18 proven-dead Java LDAP cases. All 23 vulnerable CWE-90 cases stayed detected;
the 18 safe-case alerts fell to zero. The CWE-90 slice moved from 23 TP / 18
FP / 4 FN / 14 TN (56.1% precision, 85.2% recall) to 23 / 0 / 4 / 32 (100%
precision, 85.2% recall).

| Case-level outcome | SQL-only production filter | SQL + LDAP production filter |
| --- | ---: | ---: |
| True positives | 630 | 630 |
| False positives | 266 | 248 |
| False negatives | 702 | 702 |
| True negatives | 1,016 | 1,034 |
| Precision | 70.3% | 71.8% |
| Recall | 47.3% | 47.3% |
| Specificity | 79.3% | 80.7% |
| F1 | 56.6% | 57.0% |

The filtered JSON SHA-256 is
`739adb4c3d2e7838caea021646567c70d823096e13a1ae55a89138ec67466a4d`; its
case-level score JSON SHA-256 is
`e618782963d0f964007a9f478d328548ff75a712182893715961bfe81fc2283e`. This is
still a retuning of the same inspected planted corpus, not held-out precision
evidence or rule-promotion proof.

## Java XSS graph and collection-model replay — PR head `4b0815509` (2026-12-23)

The replay uses the same pinned BenchmarkJava checkout
`86d670ff5ef683a73ba81926c7ba69412e77d364` and Benchmark 1.2 labels
(SHA-256 `1809f6a690c6cf7dd6685df6ebe2eef8fe3ca93d19a7ca0ce45987ca4f5d78e1`).
The Semgrep XSS payload contains 844 results with zero scan errors. Aletheore's
Java call-graph pass produced 31 sink-deduplicated candidates before removing
hits already present in Semgrep. The production Java constant-branch filter
then applied the proven map/list and local-alias proofs. No BenchmarkJava code
was built or executed.

| CWE-79 case-level outcome | Combined Semgrep and graph |
| --- | ---: |
| True positives | 246 |
| False positives | 9 |
| False negatives | 0 |
| True negatives | 200 |
| Precision | 96.47% |
| Recall | 100.0% |
| Specificity | 95.69% |
| F1 | 98.20% |

The input Semgrep JSON SHA-256 is
`d2ae262c16038b14f73a9db7debed1d3e069db011d08e775344b55330ca1ed52`; the
combined and filtered JSON SHA-256 is
`e0f01dce00219cea3ac3891ba1268fb1d9290926ee1b5f8b1f821640b54f0fe7`. The
result is case-level development evidence from this planted corpus. It is not
held-out repository precision evidence or a rule-promotion result.

## Java path-traversal constant-branch proof — PR head `da22e236b` (2026-12-24)

The Java constant-branch proof now also checks the arguments of filesystem
constructors and APIs (`File`, `FileInputStream`, `FileOutputStream`,
`FileReader`, `FileWriter`, `RandomAccessFile`, and the relevant `Files`
methods). The Semgrep and native graph path-traversal candidates are removed
only when their local request-derived value is proven to come exclusively from
a statically dead branch. Unknown conditions, parse errors, later writes, and
live request input keep the candidate.

Reapplying this filter to the saved combined Semgrep and native graph scan
removed 51 safe-case findings: 44 `path-traversal-java-hint` results and 7
`java-graph-route-path-traversal` results. All 51 vulnerable cases remained
detected. The CWE-22 case-level result changed as follows:

| Case-level outcome | Before path proof | After path proof |
| --- | ---: | ---: |
| True positives | 51 | 51 |
| False positives | 53 | 2 |
| False negatives | 82 | 82 |
| True negatives | 82 | 133 |
| Precision | 49.0% | 96.2% |
| Recall | 38.3% | 38.3% |
| Specificity | 60.7% | 98.5% |

This is a deterministic filter replay on the same planted OWASP corpus, not a
fresh full-catalog scan or held-out repository measurement. The remaining two
safe-case alerts and 82 misses show that Java path-traversal source, sink, and
containment coverage still needs work. The replay does not satisfy the
public-repository 50-hit precision gate and is not promotion evidence.

Input scan JSON SHA-256:
`6bde0b60c1d8e814facd0c9804dbb4e6fbcc721f20b52fa01c8a4a97373af597`.
Filtered JSON SHA-256:
`8b5f71d448a7474b9340de7fe855f60dc9184cfb48e8680147c9a14c3a736e12`.
Score JSON SHA-256:
`4266c35ea45808e7ebeaf973bb710e46a67f0db7d3ae1d764e4056fe48746987`.

## CWE-89 Java rule and native graph replay — PR head `042b6582d` (2026-12-24)

This replay targets only the 504 labeled CWE-89 Java cases from the pinned
BenchmarkJava checkout `86d670ff5ef683a73ba81926c7ba69412e77d364`. The label
file is Benchmark 1.2 with SHA-256
`1809f6a690c6cf7dd6685df6ebe2eef8fe3ca93d19a7ca0ce45987ca4f5d78e1`. The
selected Java test files and the benchmark helper package were copied while
preserving their original package paths; other benchmark test classes were
excluded. The application was not built or executed.

Semgrep OSS 1.177.0 scanned the materialized `sql-injection.yaml` rule file
with the current shared taint models, four jobs, a 20-second per-rule timeout,
a three-timeout threshold, and uncapped target size. The production Java
constant-branch post-filter was applied. Semgrep reported 364 raw Java SQL
rule hits before that filter and detected 227 labeled SQL cases after it. The
native Java graph pass extracted 1,011 API endpoints and 1,931 call edges,
produced 135 CWE-89 case candidates, and reported no graph skips. The union
added 19 cases that Semgrep did not report.

| CWE-89 case-level outcome | Semgrep after production filter + native Java graph |
| --- | ---: |
| True positives | 246 |
| False positives | 0 |
| False negatives | 26 |
| True negatives | 232 |
| Precision | 100.0% |
| Recall | 90.4% |
| Specificity | 100.0% |
| F1 | 95.0% |

Semgrep reported zero errors and timeouts; the graph pass reported zero skips.
The 26 missed cases are `BenchmarkTest00043`, `BenchmarkTest00196`,
`BenchmarkTest00428`, `BenchmarkTest00435`, `BenchmarkTest00673`,
`BenchmarkTest00677`, `BenchmarkTest00678`, `BenchmarkTest00679`,
`BenchmarkTest00681`, `BenchmarkTest00760`, `BenchmarkTest00769`,
`BenchmarkTest00770`, `BenchmarkTest00771`, `BenchmarkTest01552`,
`BenchmarkTest01554`, `BenchmarkTest01557`, `BenchmarkTest01558`,
`BenchmarkTest01559`, `BenchmarkTest01560`, `BenchmarkTest02090`,
`BenchmarkTest02356`, `BenchmarkTest02449`, `BenchmarkTest02451`,
`BenchmarkTest02453`, `BenchmarkTest02454`, and `BenchmarkTest02455`.

The replay artifacts are saved outside the repository under
`/private/tmp/aletheore-owasp-cwe89-pr2041-2026-12-24/`:

- Post-filter Semgrep JSON: SHA-256
  `2edf56f124c0c7cfec8573e198cd0503b05a87d01af2a693a02d48b5779de87e`.
- Native graph findings and skips JSON: SHA-256
  `1522e7ea418574cfb294297c9426081cbee26247f1bf3f43f662671f42365454`.
- Combined score JSON: SHA-256
  `67f07e7c9a1c0a575de424d136427c1249baafc27d6f6a01b680ee1e3a161ba8`.

This is case-level development evidence from a planted benchmark, not a
manually reviewed sample of real repository findings. It does not satisfy the
backlog's 50-hit public-repository precision gate or justify promoting the
rule beyond its current hint tier.

### Follow-up: conditional and collection dataflow

After this replay, a focused graph reproduction of `BenchmarkTest00043`
identified a Java dataflow gap: the route reads request input through
`SeparateClassRequest.getTheParameter`, then assigns an empty string only when
the value is null. The graph treated that conditional fallback as a strong
overwrite and dropped taint on the path where the original request value
remained. The graph now keeps the taint when the opposite `if` branch may skip
the assignment. It also skips assignments in branches proven unreachable by
constant conditions, merges taint from unknown `if` branches, and gives a
graph-proven tainted value priority over a conservative local collection
filter. Replaying this one labeled case produces a
`java-graph-cross-file-sql-injection` candidate at the SQL sink, with a hop to
`SeparateClassRequest.getTheParameter` and no graph skips.

The same 504-case SQL slice was replayed with Aletheore's endpoint extractor
and the saved post-filter Semgrep result. The latest native graph pass found
277 SQL candidates across 261 cases, used 1,011 route endpoints, built 1,893
call edges, and reported no skips. The combined results are:

| CWE-89 case-level outcome | Before graph follow-ups | Conditional-flow follow-up | Latest graph follow-up |
| --- | ---: | ---: | ---: |
| True positives | 246 | 259 | 272 |
| False positives | 0 | 0 | 0 |
| False negatives | 26 | 13 | 0 |
| True negatives | 232 | 232 | 232 |
| Precision | 100.0% | 100.0% | 100.0% |
| Recall | 90.4% | 95.2% | 100.0% |
| Specificity | 100.0% | 100.0% | 100.0% |
| F1 | 95.0% | 97.6% | 100.0% |

The graph follow-ups added 26 vulnerable cases that the earlier combined run
missed, including `BenchmarkTest00043`; the latest combined run has no missed
or safe-case alerts in this SQL slice. The graph pass detected 261 cases and
Semgrep supplied the remaining 11.

The latest graph and score artifacts are saved outside the repository under
`/private/tmp/aletheore-owasp-cwe89-pr2041-map-followup/`. The graph findings
JSON SHA-256 is
`b137ff52e09060a11f12bb03d69a4ac3f6e19f8701d2850e8fd835ff60fbfeb3`; the
score JSON SHA-256 is
`78a8499598d4be147ef3aaa654c36efe854ff83f5ae4c2efc13501e6f1ba444d`.

This remains development evidence from the planted OWASP corpus, not held-out
real-repository precision evidence or promotion evidence. The null-fallback,
constant-dead-branch, unknown-branch merge, and tainted-collection behavior
also have focused positive and safe-control fixtures.


## Obsolete cipher rule replay (2026-12-26)

The added `weak-crypto-obsolete-algorithms` review hint was replayed separately against the pinned OWASP Benchmark Java 1.2 source tree (commit `86d670ff5ef683a73ba81926c7ba69412e77d364`) with Semgrep 1.177.0, `--max-target-bytes 0`, a 10-second per-rule timeout, and a three-timeout failure threshold. The expected-results file SHA-256 is `1809f6a690c6cf7dd6685df6ebe2eef8fe3ca93d19a7ca0ce45987ca4f5d78e1`.

On the 246 scorable CWE-327 cases, the new rule alone scored **130 TP / 0 FP / 0 FN / 116 TN** (100.0% precision, 100.0% recall, 100.0% specificity). It emitted 227 findings across the full scanned Java tree; the other findings fall outside the CWE-327 scoring slice or its scorable cases and are not counted as CWE-327 false positives. The existing `weak-crypto-ecb` rule alone scored **0 TP / 27 FP / 130 FN / 89 TN** on the same slice. Running both rules yielded **130 TP / 27 FP / 0 FN / 89 TN** (82.8% precision, 100.0% recall, 76.7% specificity); all 27 false positives came from the existing ECB hint. This isolates the DES/3DES coverage gain while keeping the remaining ECB noise visible.

Two positive API examples (DES-family and RC4) plus one modern AEAD safe control are included in each of the 13 supported languages. The full local deterministic marked-line Semgrep catalog gate passed (one test; all fixture markers checked). The OWASP outputs are rule-focused replays, not a new full-catalog score, and remain planted-benchmark development evidence rather than held-out promotion evidence. The rule remains LOW confidence / INFO.

Reproduction uses the pinned checkout and label file above:

```sh
semgrep scan --config src/aletheore/static_analysis/semgrep_rules/weak-crypto-obsolete-algorithms.yaml \\
  --metrics=off --disable-version-check --max-target-bytes 0 --jobs 4 \\
  --timeout 10 --timeout-threshold 3 --json --output weak-crypto.json \\
  /path/to/BenchmarkJava/src/main/java
python benchmarks/deterministic-sast-corpora/score_owasp_semgrep_json.py \\
  weak-crypto.json /path/to/BenchmarkJava/expectedresults-1.2.csv \\
  --rules-dir src/aletheore/static_analysis/semgrep_rules
```

Scan JSON SHA-256: `da71706dc7c987b71986007cf5a98e105c5f51856d66a344c53aa1c43698cb56`. Score JSON SHA-256: `d66b2a0b9f44b20d8998efc0e181402414aae0c9748950b903d003d6e6e6e483`. Combined old/new scan SHA-256: `c0bb490889d457782b3027dfdcea261945288fdd07fb9050f58c3a14af3779eb`; combined score SHA-256: `c172898e0ea4759e85e8675d4ea93fa7010457deea2017b39e65da17fbd0cd03`. All three Semgrep runs completed with zero errors, skipped rules, or fixpoint timeouts.


## Full-catalog replay after CWE-330 coverage (2026-12-26)

The live 514-rule catalog was materialized with shared taint models and replayed against the pinned OWASP Benchmark Java 1.2 checkout (commit 86d670ff5ef683a73ba81926c7ba69412e77d364) using Semgrep 1.177.0. The scan covered 2,766 Java files; 86 rules were applicable. It produced 3,785 findings with **zero scan errors, skipped rules, or fixpoint timeouts**. The 2,614 scorable cases cover ten CWEs; 126 cases in the corpus are outside the scorer's supported/eligible labels.

Raw case-level totals: **999 TP / 423 FP / 333 FN / 859 TN** (70.3% precision, 75.0% recall, 67.0% specificity, 72.5% F1). Applying the production Java dead-branch proof filter: **999 / 55 / 333 / 1,227** (94.8% precision, 75.0% recall, 95.7% specificity, 83.7% F1).

| CWE | TP | FP | FN | TN | Precision | Recall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| CWE-22 | 57 | 3 | 76 | 132 | 95.0% | 42.9% |
| CWE-78 | 46 | 3 | 80 | 122 | 93.9% | 36.5% |
| CWE-79 | 220 | 9 | 26 | 200 | 96.1% | 89.4% |
| CWE-89 | 227 | 0 | 45 | 232 | 100.0% | 83.5% |
| CWE-90 | 23 | 0 | 4 | 32 | 100.0% | 85.2% |
| CWE-327 | 130 | 27 | 0 | 89 | 82.8% | 100.0% |
| CWE-328 | 28 | 0 | 101 | 107 | 100.0% | 21.7% |
| CWE-330 | 218 | 0 | 0 | 275 | 100.0% | 100.0% |
| CWE-614 | 36 | 0 | 0 | 31 | 100.0% | 100.0% |
| CWE-643 | 14 | 13 | 1 | 7 | 51.9% | 93.3% |

The Java CWE-330 source-to-sensitive-cookie/session flow rule and bounded weak-random byte encoding companion now cover all 218 vulnerable cases with no safe-case alerts. The 27 CWE-327 safe-case alerts remain attributable to the older AES/ECB hint. Results are development evidence on the planted benchmark, not held-out repository precision or promotion evidence.

Full scan JSON SHA-256: 4de94ca82feed76e3b6d4e51d7bcd7ee07461aa294ce9c9b1a9e78d5b5822ea6. Raw score SHA-256: 56abd7588d63558d0be7b09e3faaab2f0cb44ea9306765ca91ff05c566584116. Production-filtered JSON SHA-256: 87edc45de6ec3494c2237223fa38f65bca891d9ff449e978534ec41ffdfb940e. Filtered score SHA-256: 0bf5aa1305a809b341b53652dc668988936b519fd86745325aac2647d4738c0a.


### CWE-328 SHA-1 spelling coverage follow-up (2026-12-26)

The weak-hash rule now recognizes Java's `SHA1` provider spelling alongside
`SHA-1`, including the `MessageDigest.getInstance(algorithm, provider)` form.
The change remains a LOW-confidence INFO review hint; it does not treat a
runtime-configured digest name as proven weak.

The pinned OWASP Benchmark Java 1.2 snapshot at
`86d670ff5ef683a73ba81926c7ba69412e77d364` was replayed with Semgrep 1.177.0
and the 514-rule catalog. Semgrep scanned 2,740 Java files with 86 applicable
rules, produced 3,863 findings, and reported zero errors, skipped rules, or
taint fixpoint timeouts. The full-catalog post-filter case-level result is
**1,060 TP / 55 FP / 272 FN / 1,227 TN** (95.1% precision, 79.6% recall,
95.7% specificity, 86.6% F1). CWE-328 is **89 TP / 0 FP / 40 FN / 107 TN**
(100% precision, 69.0% recall). The prior CWE-328 result was 28 TP / 0 FP /
101 FN / 107 TN; the spelling fix adds 61 vulnerable cases without alerting
on any of the 107 safe cases.

Scan JSON SHA-256: `c7868fdcfd81fcb38f0d63bc027ce3c7fb94043c6f22a04ef6a2724c9f672509`.
Filtered JSON SHA-256: `863edb847595128218c7e21bfd21b1070d43cd3b79ac69fc3d2afed2caa5aa51`.
Raw score SHA-256: `0005ceb0f26e6fa631b9b0cdcc8a7a98d1a9899eb5f59297d47df3c42039f2d4`.
Filtered score SHA-256: `b8c3c108bb7b3a4ee4f50101550aac2c506eed64298226d66e49a5a732597106`.
This is development evidence from the planted benchmark, not held-out
real-repository precision or rule-promotion evidence.


### Native Java configured weak-hash resolution (2026-12-26)

The planted corpus contains `src/main/resources/benchmark.properties` with
`hashAlg1=MD5` and `hashAlg2=SHA-256`. Forty vulnerable Java cases read the
first property and pass it through a local variable to
`MessageDigest.getInstance`; 33 safe cases use the second property. The
literal-only Semgrep rule could not distinguish those calls.

Added an Aletheore-owned native Java scanner to the default static-analysis
orchestrator. It parses Java with tree-sitter, resolves a unique literal
classpath resource to a repository `.properties` file, parses Java property
syntax, and follows the configured key to a `MessageDigest.getInstance` sink
within the same method and block. It abstains on ambiguous resource names,
unknown helper mutation, conditional resource loading, unresolved properties,
and parse or size failures. A direct same-block safe override stays quiet;
a conditional safe override cannot erase a possible weak path. Findings retain
the config-file source path/key/line and digest sink path/line. This is a
MEDIUM-confidence, WARNING-tier candidate and does not increase the 514-rule
Semgrep catalog count.

The native scan produced exactly 40 candidates, all for MD5 and all on
vulnerable cases; it produced no finding on the 33 safe dynamic-property
cases. Combining those candidates with the production-filtered full-catalog
Semgrep replay yields CWE-328 **129 TP / 0 FP / 0 FN / 107 TN** (100% precision
and recall). Across all ten scored CWEs the combined result is **1,100 TP / 55
FP / 232 FN / 1,227 TN** (95.2% precision, 82.6% recall, 95.7% specificity,
88.5% F1). This remains development evidence from the pinned planted corpus,
not held-out precision or rule-promotion evidence.

The focused configured-hash suite passed **7 tests**. Together with the
orchestrator, file-cache, and deterministic-rule suites, **93 tests passed**.
Ruff, Python compilation, and `git diff --check` passed.

Combined normalized JSON SHA-256:
`6dc7eec38a0cc88cce0f079c4e86117b8e0a6a35339df2c9a7e30115241ab0ee`.
Combined score SHA-256:
`d0dd1a5f3276904e303f10888e14670f93567e33f0dea7eea6703259bf226fcb`.


### CWE-643 Java XPath precision and graph coverage (2026-12-26)

The full 514-rule Semgrep replay was post-filtered with Aletheore's Java
constant-branch proof. It removed 13 `java-xpath-injection` hits where the
request value was assigned only on a branch proven unreachable. The proof
keeps findings when the request value is selected by the constant condition,
and is scoped to the XPath `evaluate`/`compile` sinks.

Aletheore's native Java graph pass then analyzed the 35 mapped servlet
`doPost` handlers labeled CWE-643. It followed request-derived expressions
through cross-file calls and request-wrapper return values to typed
`javax.xml.xpath.XPath` sinks. It produced 15 candidates for the 15 vulnerable
cases and none for the 20 safe cases, with 7,837 call edges and zero skips.
The combined CWE-643 case-level result is **15 TP / 0 FP / 0 FN / 20 TN**
(100% precision, recall, and specificity). Across all 10 supported benchmark
CWEs, the combined result is **1,061 TP / 42 FP / 271 FN / 1,240 TN** (96.2%
precision, 79.7% recall, 96.7% specificity, and 87.1% F1).

The combined score normalizes the separate native graph candidates into the
benchmark scorer's result schema; the native graph output is also saved
separately. These remain planted-benchmark development results and do not
establish held-out precision on real repositories.

Artifacts are saved outside the repository under `/private/tmp`:

- Native CWE-643 graph output: SHA-256
  `19a0280d1bbd266e97aa1fbed3cf9aa26b34b0ada4c1a36d0151cadd819369c6`.
- Combined filtered findings: SHA-256
  `9ea4ed058afe5f5f06c5db8732eb715a88a19dae10d4bbe03b336589b3ce28a9`.
- Combined score: SHA-256
  `5716066e75f012a2e42530d8f1cb98f4846afeb6954fa50d14af6e1b8a57ea03`.


### Java SQL, path-traversal, and XPath graph replay (2026-12-26)

The native Java graph replay mapped 807 servlet `doPost` handlers for OWASP
Benchmark CWE-89, CWE-22, and CWE-643 and followed their resolved route/call
flows over 7,837 call edges. It produced 420 native candidates and reported
zero skips. Results by class were:

| CWE | TP | FP | FN | TN |
| --- | ---: | ---: | ---: | ---: |
| SQL injection (89) | 272 | 0 | 0 | 232 |
| Path traversal (22) | 133 | 0 | 0 | 135 |
| XPath injection (643) | 15 | 0 | 0 | 20 |

The Java safe-flow proof now recognizes request header-name enumeration and
propagates taint into enhanced-for bindings. It also proves a unique same-file
helper safe when its returned value is independent of the request argument.
These checks removed three remaining path-traversal hint alerts while live
header-name and enhanced-for inputs remain findings. Across the full 10-CWE
slice, the 514-rule Semgrep replay plus native Java candidates for these three
classes scored **1,182 TP / 39 FP / 150 FN / 1,243 TN** (96.8% precision,
88.7% recall, 97.0% specificity, 92.6% F1). The proof filter removed 29
proven-dead Java Semgrep results from this replay.

This result covers the specified Java benchmark classes; it is not a claim
about other languages or a held-out real-repository precision gate. Artifacts
are saved outside the repository under `/private/tmp`:

- Native graph JSON SHA-256:
  `74f862f5bcbccc14d25b5b70caab6bd18312855cfeb218c971b17044ac8b9845`.
- Combined findings JSON SHA-256:
  `9a8a8ac44d7e89f4813b060c882cf87ed7fa2f0cc84ba6e6c4a542bd3ee2acae`.
- Score JSON SHA-256:
  `e63ec5961ddf713f0cda1e489db3fc3ec4b1f8296e1b407bcf060c70d71ad31f`.

Validation: Java branch/constant-flow, XPath graph/CLI, and deterministic
Semgrep tests passed (**75 tests**); the focused Java graph suite passed
(**161 tests**). Ruff, `py_compile`, and `git diff --check` passed.


### CWE-78 Java command collection and array flow follow-up

### CWE-78 Java command vector and script environment flow (2026-12-26)

Aletheore's native Java graph follows request-derived values through local command lists and string arrays into shell-backed `ProcessBuilder` and `Runtime.exec` calls. It resolves explicit command-string aliases only across compatible branches and applies the Java constant-branch proof at the actual command or builder input. It also models a tainted `Runtime.exec` environment array only when the command array resolves through a unique local helper to a local classpath script and the script contains a direct shell `eval` or batch environment expansion used as a command. Script files are read with a 128 KiB bound from standard resource locations. Ambiguous helper resolution, script paths, mutations, or noninterpreting scripts stay quiet.

On the pinned OWASP Benchmark Java 1.2 snapshot, all 251 labeled CWE-78 servlet `doPost` endpoints were mapped. Aletheore's graph analyzed 7,837 call edges, emitted 80 candidates, and reported zero skips. The combined CWE-78 score is **126 TP / 3 FP / 0 FN / 122 TN** (97.7% precision, 100% recall, 97.6% specificity). The ten-CWE cohort is **1,262 TP / 39 FP / 70 FN / 1,243 TN** (97.0% precision, 94.7% recall, 97.0% specificity, 95.9% F1). The three CWE-78 false positives are existing Semgrep findings; the native graph adds no safe-case alerts in this replay.

A local Temurin JDK 25 check confirmed that a raw environment entry such as `hello` does not set `FOO`, while `FOO=printf safe-eval-proof` reaches a script's `eval "$FOO"` and prints the harmless marker. This validates the assignment mechanism on the local runtime; the benchmark application itself was not built or executed. The graph's static source-to-script proof is separately covered by positive and safe-control tests for shell and batch resources. These are planted-benchmark results, not held-out precision or promotion evidence.

Artifacts are outside the repository under `/private/tmp`:

- Native graph: `aletheore-owasp-cwe78-native-graph-list-followup.json`, SHA-256 `10c53edcb31fe93394cead04384e94b3357b48c9bccebf336300d0fcefc88c85`.
- Combined findings: `aletheore-owasp-514-java-command-sql-path-xpath-list-followup.json`, SHA-256 `65eeed20b67b069db50d066fdc21d3769524a5e908503ffb740d3899fa20a62a`.
- Combined score: `aletheore-owasp-514-java-command-sql-path-xpath-list-followup-score.json`, SHA-256 `2485aa93e77c535de5d242b88e5dcd55c3535de7cf9abf89e2eb294c824bfedf`.

Validation: Java graph-taint tests **174 passed**; Ruff and `git diff --check` passed.


### Java XSS safe-output proof follow-up (2026-12-25)

- Java XSS findings can be anchored at the source line rather than the writer sink. The local proof now checks every modeled writer sink in that handler, limits `write`/print inputs to their content argument, handles formatted writer overloads, and follows unconditional safe overwrites only when their dependency chain does not cross an unproven tainted collection read. Exact local map/list lookup proofs still apply. Tainted values, mixed safe/tainted sinks, and conditional overwrites remain findings.
- Re-applied the updated post-filter to the saved 514-rule full-catalog OWASP scan JSON (the Semgrep scan itself was not rerun). It removed 31 finding rows and all nine previously measured CWE-79 false-positive cases without reducing true-positive case coverage. Ten-CWE case-level score changed from **1,262 TP / 39 FP / 70 FN / 1,243 TN** to **1,262 TP / 30 FP / 70 FN / 1,252 TN** (97.7% precision, 94.7% recall, 97.7% specificity, 96.2% F1). CWE-79 changed from **220 / 9 / 26 / 200** to **220 / 0 / 26 / 209**.
- This is post-filter development evidence on the same inspected planted benchmark, not held-out precision or rule-promotion evidence. The filtered result and scorer output are saved under `/private/tmp/aletheore-owasp-514-java-xss-filter-replay.json` and `/private/tmp/aletheore-owasp-514-java-xss-filter-replay-score.json`.
- Validation: Java constant-branch and Semgrep scanner suites passed (**146 tests**) with the system CA bundle configured; Ruff and Python compilation passed.
