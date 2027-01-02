# Deterministic scanner coverage audit — 2026-12-19

<!-- markdownlint-disable MD024 MD034 -- a dated working log: headings repeat and links are bare -->

This records the additional coverage concerns raised while extending PR #1942.
The counts below describe this branch's catalog, not measured production hit
rates. A rule firing on a fixture proves only that specific pattern matched.

## Current catalog snapshot

Measured from `src/aletheore/static_analysis/semgrep_rules/*.yaml`:

| Measure | Current count |
| --- | ---: |
| Rules | 507 |
| Security category | 301 |
| Canonical CWE metadata | 448 |
| Security rules with canonical CWE metadata | 300 of 301 (one documented broad-hint exception) |
| Taint-mode rules | 165 |
| Generic-language rules | 106 |
| Confidence: HIGH / MEDIUM / LOW | 51 / 214 / 242 |
| Severity: ERROR / WARNING / INFO | 16 / 230 / 261 |

The earlier PR counts (369 rules, 12 CWE-tagged, 84 taint rules) are stale for
this branch. Most syntax-only rules remain hints; the scanner must not present
their matches as confirmed taint flows. A high LOW-confidence share remains an
explicit calibration concern.

The Java Zip4j archive-extraction check added below remains LOW-confidence
INFO because it models a specific extraction handoff rather than proving
general archive-entry taint flow.

### C/C++ unbounded scanf conversions and input flow

Added a dedicated C/C++ rule for unbounded `%s` and scanset conversions in
`scanf`, `fscanf`, and `sscanf` (including `std::`-qualified calls). Width-
bounded conversions, assignment-suppressed conversions, and escaped `%%s`
formats have quiet controls. The shared C/C++ external-input model also treats
these APIs as buffer-writing sources, with fixture-verified flows into the
existing unbounded append sinks. This closes a concrete miss found while
replaying the pinned CASTLE C250 corpus; it does not establish broad memory-
safety recall, and the CASTLE corpus is development evidence rather than a
held-out precision set. The static rule flags unbounded format shapes without
proving the destination's actual capacity, so it remains a WARNING/MEDIUM
candidate that needs repository precision review.

Kubernetes service-account token automounting is covered as an INFO hint only
when a manifest explicitly sets `automountServiceAccountToken: true`; the
paired `false` fixture is a safe control. Whether the workload needs API
credentials is deployment-specific, so the rule does not claim a confirmed
vulnerability. See the [Kubernetes service-account guidance](https://kubernetes.io/docs/concepts/security/service-accounts/).

Python mutable-default and swallowed-exception patterns were downgraded from
HIGH to MEDIUM after public-source review. The JavaScript XSS taint rule now
recognizes `marked(..., {sanitize: true})` as a sanitizer, with a matching
safe-control fixture.

The scanner forces custom findings without recorded validation on at least 50
public-repository hits and at least 80% precision into the detailed-view hint
path. No rule in the current development sample is promoted using these
observations.

## Findings and follow-up

### Python YAML alias-bomb signal quality

The Python alias-bomb rule no longer matches every `yaml.load` or
`yaml.safe_load` call. It now requires modeled CLI or web-request data to reach
a YAML loader, covering Flask, Django, and FastAPI request bodies alongside
query/form values. A trusted static configuration loaded with `safe_load` is an
explicit quiet control. The rule remains a LOW-confidence INFO hint because
source-to-loader flow alone does not prove that the document contains aliases
or that a later traversal expands the resulting shared/recursive structure.
PyYAML documents that `safe_load` restricts object construction, while YAML
anchors and aliases remain part of the format. See the
[PyYAML documentation](https://pyyaml.org/wiki/PyYAMLDocumentation).

### Q8: Python implicit text encoding

The portability hint now covers no-argument `Path.open()`, built-in
`open()`/`builtins.open()`, and `io.open()` in addition to `Path.read_text()`
and `write_text()`. It also recognizes the common explicit text modes `r`,
`w`, `a`, and `x`, plus the `newline=` form when no encoding is supplied.
Controls keep explicit UTF-8 (including alongside `newline=`) and binary `rb`
calls quiet. The complete deterministic fixture/catalog suite passed
(**13 tests**).

### ReDoS quantified-alternation precision

The generic ReDoS hint previously treated every quantified alternation as
overlapping, so simple disjoint choices such as `(cat|dog)+` could be reported.
The alternation branch now requires one literal branch to prefix the other;
nested quantifier detection remains unchanged. Added disjoint-alternation safe
controls for Python, JavaScript, TypeScript, and Java. Go remains excluded from
the rule because its standard regexp engine uses RE2 semantics. This is still
a LOW-confidence syntax hint, not proof that external input reaches the regex
or that the chosen expression causes catastrophic runtime. The full
deterministic fixture/catalog suite passed (**13 tests**).

### JavaScript regex construction inside loops

The JavaScript/TypeScript performance hint now flags literal as well as dynamic
`new RegExp(...)` expressions inside `for` loops. A literal constructor still
creates a new RegExp object on each iteration. Added positive literals beside
the existing dynamic-pattern cases; the precompiled object controls outside
the loops remain quiet. The Python rule retains its dynamic-pattern guard.

### Q3: Bound every syntax-tree ancestor walk

The HTTP client mapper had several uncapped parent climbs in framework and
scope discovery. They now share a 400-ancestor bound, matching the mapper's
existing bound for nearby ancestry lookups; a scope beyond the bound is treated
as unresolved. A regression test verifies both that a nearby scope is found
and that an enclosing scope beyond the cap is not traversed.

### Framework source models added in the latest iteration

The high-traffic taint rules already model Flask/Django request accessors,
Express request objects, Rails `params`, and Spring MVC bound parameters for
their covered languages. Python high-traffic rules now also model Django REST
Framework's parsed `request.data` body for SQL/NoSQL injection, command
injection, SSRF, path traversal, XSS and header/log injection. This iteration
extends the Go models to Gin's
`DefaultQuery`, `PostForm`, and `GetPostForm` APIs across SQL injection,
command injection, SSRF, and path traversal. Spring MVC `@RequestParam` and
`@PathVariable` parameters are now explicit SSRF sources as well as existing
SQL/command/path sources; SSRF also models Spring MVC `@RequestBody` values
flowing into WebClient URLs. Positive and safe parameter-binding controls were
added to the Go fixtures. A bounded AST pass now follows unique local and
direct-import calls from mapped route handlers to finding lines, and records
route context when a path is resolved. This path evidence does not prove that
the branch executes or that tainted data follows the path; dead-module
reachability remains a separate demotion signal.

Aletheore's native Python graph-taint pass now also follows request-derived
values across resolved calls into recognized Python logger methods. It accepts
only logging method names, treats a complete chained `replace` removing both
CR and LF as a sanitizer, and keeps `logger.render` and the sanitized control
quiet. Route-reachable findings receive the existing MEDIUM-confidence
quiet. For `logger.log`, the level argument is excluded from sink values while
positional and named message forms are covered. Route-reachable findings receive the existing MEDIUM-confidence
promotion and are mapped to the CLI's
`request-input-to-header-log-injection` dataflow category. This now also follows request-derived values across resolved calls into
recognized `response.headers.set`, `.add`, and `.append` methods, plus
`response`/`resp` `set_header` and `add_header` methods and mapping
assignments to `response.headers["X"]` or `response["X"]`. It checks the
header value, requires a recognized response receiver, and treats a complete
literal replacement chain removing both CR and LF as safe. Header findings use
CWE-113; logger findings remain CWE-117. Positive, sanitizer, non-logger,
route-promotion, and CLI-path tests are part of `test_graph_taint.py`.

The native JavaScript/TypeScript pass also follows request input across
resolved calls into recognized logger methods and response-header APIs,
including Node response headers and Fetch `Headers` methods. A complete
`replaceAll` chain that removes both CR and LF stays quiet; ordinary methods
such as `logger.render` do not match. The category is exposed through the
CLI's `request-input-to-header-log-injection` dataflow output. Positive,
non-logger, sanitizer, and CLI-path controls exercise the cross-file flow.
The native Go graph-taint pass follows mapped request input across resolved calls into standard and named logger methods and `http.ResponseWriter` header writes. It proves a complete chained `strings.ReplaceAll` that removes both CR and LF, excludes the request context and level fields from `slog.Log` content, and emits route-reachable paths under the same CLI header/log category. Positive, sanitizer, and context-as-metadata controls cover the behavior; this remains low-confidence until held-out precision review.

The native C# graph-taint pass now follows mapped ASP.NET request parameters across resolved calls into common `ILogger` methods and `HttpResponse.Headers` writes. It ignores the level argument to `logger.Log`, proves complete literal `Replace` chains remove both CR and LF, and has positive plus safe controls for level-only and sanitized values. Route-reachable findings use the existing CLI header/log category; confidence remains LOW pending held-out precision review.

The taint rules remain hints until sanitization and precision are validated
per framework. Parameterized SQL APIs are modeled as safe sinks/controls,
while arbitrary user-defined validators are intentionally not trusted as
sanitizers. Findings whose sink line is inside a uniquely resolved mapped
handler now carry route context metadata. This does not prove branch-level
execution or dataflow through helpers; explicit framework sanitizer models
and held-out precision measurement also remain follow-up work.

SQL injection and command injection rules now explicitly treat numeric parsing
as a sanitizer where the language returns a numeric expression, with safe-flow
fixtures in the applicable languages. Go's SQL and shell-command rules model
`strconv.Atoi`/`ParseInt` numeric results and `strconv.Itoa` output. Gin
`Context` sources are scoped to functions with a typed `*gin.Context`
parameter, avoiding the collision between Gin's `Query` and net/http's
`URL.Query`; safe numeric flows and unsafe Gin request-to-SQL flows have valid
function fixtures. A new catalog regression test checks that SQL,
command-injection, SSRF and path-traversal taint rules retain the expected
Flask/Django, Express, Spring MVC, Rails and Gin request sources.

| Finding | Branch evidence | Remaining work |
| --- | --- | --- |
| CWE/reporting gaps | Added canonical CWE metadata for hidden agent-instruction content; reclassified the security-adjacent TODO detector as correctness. A catalog test now requires canonical CWE IDs for all concrete security rules. `python-global-home-write` is the only documented exception because it flags a broad review condition without establishing a specific CWE. | Keep tags evidence-based; add a taxonomy mapping only when a rule proves the mapped weakness. |
| Non-security rules dilute the security count | The current custom catalog has 484 rules: 278 security, 76 correctness, 79 performance, 22 supply-chain, 16 portability, and 13 reliability. Of the security rules, 277 carry CWE metadata. Normalized Semgrep findings retain their rule category, AIR 0.16.0 emits per-category finding counts, and GitHub PR scan comments show category counts separately from confidence tiers. Findings from tools without category metadata are counted as `other`, not guessed as security. The evidence-diff PR comment includes static-analysis findings, counts new HIGH/MEDIUM/INFO tiers, folds INFO hints by default, and surfaces unexpected scanner skips/timeouts. A shared tier mapper drives evidence counts and PR-comment labels, including the severity fallback when confidence metadata is absent; regression coverage verifies critical severity is counted and labeled HIGH consistently. | Keep rule-catalog and observed-finding counts distinct in future release reporting; don't market the full catalog as security rules. |
| Uneven language depth / cloned hints | The fixture matrix is checked against the live parser-supported languages: C, C++, C#, Go, Java, JavaScript, Kotlin, PHP, Python, Ruby, Rust, Swift and TypeScript. A new catalog guard requires taint-mode rules plus positive fixtures for SQL injection, NoSQL injection, command injection, SSRF, and path traversal in all 13 supported languages; existing controls require safe fixtures for every audited security-rule language. XSS taint now has explicit positive/safe flows for Java servlet responses with OWASP/Spring/Apache encoders, ASP.NET raw HTML with framework HTML encoders, PHP echo/print with `htmlspecialchars`/`htmlentities`, Ktor `ContentType.Text.Html` responses, Actix `text/html` responses with ammonia cleaning, and Vapor `text/html` responses with SwiftSoup, in addition to Go, Ruby, Python, JavaScript, TypeScript, browser, and React cases. C and C++ use a narrow CGI model that requires the same `printf` call to declare `Content-Type: text/html` and write tainted query data; libxml2 entity encoding is modeled as the sanitizer. Ordinary stdout and stream writes are not treated as HTML output. JavaScript/TypeScript command injection models `process.argv` and `process.env`; Python models `os.environ[...]` and `os.getenv(...)`; Java models `System.getenv` and `System.getProperty`; C# models `Environment.GetEnvironmentVariable`; PHP includes `$_ENV`. Go command-injection fixtures cover `os.Getenv` and `exec.CommandContext`. Their positive shell and safe fixed-executable controls pass. A pinned Vue scan returned no findings for the updated Node rule and one unrelated partial-parse warning. Go SSRF fixtures cover `http.NewRequestWithContext` and `http.Client.Get`; the pinned Gin SSRF profile returned zero findings or errors. Python SSRF covers context-scoped `httpx.AsyncClient` and `aiohttp.ClientSession` calls plus `aiohttp.request`; the unsafe flows fire and fixed-URL controls stay quiet, while pinned Django produced no findings/errors/timeouts. | Keep positive and safe fixtures per applicable language; expand language-specific sources, sinks, sanitizers and framework idioms before promoting hint confidence. |
| Safe behavior and false positives are under-tested | The current fixture matrix has 1,477 positive rule/fixture pairs across 484 rule IDs. The catalog declares 1,355 effective safe-control sites across 326 rule IDs after resolving each `ok:` marker to the line checked by the Semgrep gate. A catalog-level test requires a safe control for every language with a positive case for each security rule. The unbounded-pagination hint has an explicit bounded-loop `ok` control in all 13 supported languages; the real-Semgrep gate verifies those caps stay quiet. Conventional test-source detection has positive directory/filename forms and `contest` false controls across all 13 supported languages; scanner findings in test paths remain visible but are marked as collapsed hints. Three context-only hints are documented exceptions: Terraform state/tfvars by file type, image decoding, and writes to global agent homes. All three are explicitly marked `hint: true`. All rule matches remain hints unless separately validated. | Continue expanding semantic and framework controls, and complete the held-out, manually reviewed real-repository sample. Fixture success is not a precision score. |
| Missing vulnerability names | Current fixtures and rules include NoSQL, LDAP, XPath, JNDI, browser XSS sinks, Thymeleaf unescaped template output, XML external-entity settings for Python, Java, Kotlin, C#, PHP and Ruby, explicit `libxmljs` `noent: true` detection, and libxml2 parser flags/context APIs for C and C++ (`xmlReadDoc`, parser-context read/options APIs, and global entity/DTD defaults) with JavaScript and TypeScript safe controls; C buffer/format-string/unsafe-copy/use-after-free cases, ReDoS, TOCTOU, CSP/session/clickjacking and SAML checks. Python's `python3-saml` has an INFO hint when an explicit `strict=False` settings dictionary reaches `OneLogin_Saml2_Settings`, including through a variable; strict-true and unrelated-dictionary controls are included. This does not infer production context or cover other Python SAML toolkits. Rust has a narrow Axum/Actix NoSQL flow for request-extracted `bson::Document` filters and pipelines into MongoDB `find`, `find_one`, `update_one`, `delete_one`, `find_one_and_update`, `find_one_and_delete`, and `aggregate`. Added C/libmongoc `MHD_lookup_connection_value`/`mg_get_http_var` to `bson_new_from_json` and `mongoc_collection_find_with_opts`; C++ Crow request bodies through `bsoncxx::from_json` into MongoDB `find`/`find_one`; and Swift Vapor `BSONDocument` body decoding into MongoSwift `find`/`findOne`. Their static/fixed-key controls remain quiet. Semgrep 1.177.0 reported one unsafe call and no safe-control calls in each language; the full fixture/catalog suite passed (13 tests). | Audit source/sink semantics and framework coverage; names in a catalog do not establish comprehensive detection. |
| Shared mutable state / races | Python now also flags module-global list `append`/`extend`; JavaScript and TypeScript cover module objects written after an `await`; Go's generic file-wide check is replaced with a bounded name-linked package-map/goroutine match and mutex exclusion. Added safe controls for local state, a protected Go map, and an unrelated goroutine beside an ordinary map write. | These remain low-confidence hints. Expand framework/thread ownership models and review false positives before changing confidence. |
| Upload storage validation | The mapped-handler upload review has unsafe and safe handler fixtures for all 13 supported languages. It recognizes Go `filepath.Base`, Java `Path.getFileName`, Kotlin `fileName`, and Swift `lastPathComponent`; a regression verifies comments alone cannot stand in for validation. | The scanner checks for lexical validation cues only. It cannot prove MIME verification, size enforcement, filename containment, or storage outside the web root; keep findings as hints and add framework-specific semantic checks before promotion. |
| Lockfile formats | `dependency_lockfile_scanner.py` now checks both presence and exact-version consistency for Pipenv, Dart, Elixir and CocoaPods manifest/lockfile pairs. Positive/mismatch controls cover exact pins and matching resolved versions; range constraints are only checked for presence because their resolution semantics are ecosystem-specific. The advisory scanner queries released versions of public GitHub-sourced CocoaPods through the SwiftURL source-URL ecosystem; Specs-repository packages are surfaced as partial coverage because no safe package-to-source mapping is present in the lockfile. Maven `pom.xml` is handled as a dependency manifest by the advisory scanner, not a lockfile. | Retain format-specific regression tests and state this distinction in SCA coverage summaries. |
| Lock-order aliases | The current scanner resolves local variable aliases, direct helper-parameter mappings, and bounded same-file helper-summary chains up to four levels, including a wrapper summary used from another file. Tests cover reversed identities and safe identical orders across all 13 supported languages. Any reassignment that cannot be proven to retain a lock identity invalidates the prior alias; conditional and short-circuit writes are handled conservatively before later lock events or helper-call instantiation. | Dynamic dispatch, ambiguous same-name overloads, and call chains deeper than four remain unresolved; keep those limits explicit. |
| SQL index dialects | Existing positive fixtures cover PostgreSQL, SQL Server, SQLite, and MySQL inline indexes. Added a parametrized negative-index case for PostgreSQL `USING btree`, SQL Server `NONCLUSTERED`/bracketed identifiers, SQLite, and MariaDB's MySQL-compatible inline `KEY` syntax. Follow-up coverage models PostgreSQL/SQLite partial and SQL Server filtered index predicates: a query receives index credit only when its same-table predicate visibly includes the filter, not when it appears only on one side of `OR` or on the other alias of a self-join. Complex predicate implication is not guessed. Predicate parsing also recognizes PostgreSQL `ILIKE` plus standard `BETWEEN` and `SIMILAR TO` filters, with existing indexed controls remaining quiet. Simple one-argument function indexes such as `lower(email)` are matched only against the same query expression; plain-column or different-function predicates do not inherit that index credit. Simple `GROUP BY` columns are checked against matching index prefixes and equality-constrained leading keys; an equality under a filter containing `OR` no longer counts as a guaranteed prefix for every row. Grouping expressions remain unmodeled. Complex expression indexes remain unmodeled. The scanner is a bounded SQL-pattern hint, not a database planner. | Run `test_schema_index_scanner.py`; retain explicit supported syntax and add other dialect-specific index forms only with fixtures. |
| Path traversal source coverage | Java now models servlet `getHeader`/`getHeaders`, imported and fully qualified cookie loops, along with the existing parameter maps/arrays, query strings, Spring route arguments and filesystem sinks. Fixtures include unsafe direct/enumerated headers and imported cookies plus an unrelated-header/fixed-file negative control. The focused pinned OWASP Java profile reports 49 TP, 44 FP, 84 FN and 91 TN across 268 CWE-22 cases (52.7% precision, 36.8% recall). Constant-branch flows account for some safe-labeled alerts; no benchmark-specific suppression was added, and the rule remains an INFO hint. | Add branch-aware proof and more independently reviewed repository cases before changing confidence. |
| SQL injection parameter binding | All 13 supported source languages have unsafe-flow and safe parameter-binding fixtures. Java now covers servlet header, cookie-loop, and parameter map/array sources; JDBC `prepareCall`/`prepareStatement`, typed `Statement.execute`/`executeUpdate` overloads, and `addBatch(String)`; Spring `JdbcTemplate` query/batch/update/execute APIs including `queryForRowSet`/`queryForLong`/`queryForInt`; and typed JPA/Hibernate native SQL and HQL sinks. C now models libmicrohttpd query parameters and C++ models Crow URL parameters as sources, with concatenated SQL positives and bound SQLite controls. Literal SQL templates with separately bound values remain safe controls; untyped `MessageDigest.update` is explicitly tested as a non-sink. Explicit primitive-number sanitizer models and paired safe-flow controls are present for all 13 languages. Python `decimal.Decimal`, JavaScript `BigInt`, and fully qualified Java `BigInteger`/`BigDecimal` constructors are also modeled with safe-flow controls. A custom Python `Decimal` class and Java `BigInteger` class with the same short names remain findings, so user-defined types are not trusted as numeric sanitizers. For Go, `strconv.Atoi`/`ParseInt` tuple handling and `strconv.Itoa` are fixture-verified against net/http and typed Gin `Context` sources; Gin sources are constrained to typed handlers to avoid the `Query()` collision with net/http `URL.Query()`. The initial focused pinned OWASP Java profile found 227 TP, 137 FP, 45 FN and 95 TN across 504 CWE-89 cases. That result is superseded by the later Java constant-branch and helper-return proofs: on the same pinned OWASP benchmark, the filtered single-rule replay reported 227 TP, 0 FP, 45 FN and 232 TN (100% precision, 83.5% recall), as detailed below. This remains same-corpus development evidence, not held-out precision; the rule remains an INFO hint. No global SQL escaping sanitizer is modeled because safety depends on driver, dialect, encoding, and value context. | Continue source/sink coverage and branch-sensitive precision in all supported languages; do not promote from this development corpus. |
| Java servlet XSS sinks | Servlet taint sources include `getParameter`, `getHeader`, and the measured `getQueryString` accessor. The rule covers `println`, overloaded `write`, `append`, `printf` and `format` sinks, and treats ESAPI `encodeForHTML` as a sanitizer. Positive and safe fixtures validate those APIs. On the pinned OWASP Java corpus, the focused profile improved from 17 TP / 6 FP / 229 FN / 203 TN to 102 / 40 / 144 / 169 (precision 71.8%, recall 41.5%). Broader enumeration, map/name, and cookie source variants produced more safe-case alerts; they were not kept. The four-worker focused and full catalog scans reported zero timeouts. The rule stays an INFO hint. | Add more framework-specific HTML context and encoder models only with safe controls and measured public-repository precision; retain timeout-free semantics. |
| Hosted GitHub App integration | Current `master` removed the in-repository `github-app/` tree in commit #1192 (“Move hosted application maintenance out of public tree”). The prior PR branch had passed 488 tests and the isolated PostgreSQL/Redis/live-loopback end-to-end job test before that removal. | Those implementation and integration tests now live outside this public repository; this PR follows the current repository boundary and does not restore the deleted app. Revalidate in the hosted-app repository. |

## External evaluation limits

### Native graph flows in the CLI

`aletheore query-dataflow` now combines cross-file flows persisted in validated
AIR by Aletheore's graph scanners with optional imported SARIF paths. Both JSON
and text output identify the product as Aletheore rather than exposing engine
names; each path retains an origin (`scan_graph` or `sarif_import`) and can be
filtered by file or exact line (so `file.py:7` does not match line 70). Native
cross-file taint paths also carry the graph's sanitizer guard proof when
available, and text output shows its `proven`, `unguarded`, or `unknown`
status. The normal scan CLI also prints HIGH/MEDIUM/INFO totals and surfaces
the first three concrete scanner skip reasons, with larger skip lists linked
to the full AIR report. The focused data-flow, graph mapping, and scan-summary
tests passed, and Ruff passed for the changed Python files.

### Go SSRF and header/log precision on a pinned public project

Replayed the Semgrep catalog on `projectdiscovery/nuclei` at
`a8c88feb4a1c8e961b7902534ce3af97e9d524a4` with Semgrep 1.177.0. The initial
full scanner run took 293.86 seconds and emitted 1,385 findings across scanner
stages. The local Semgrep catalog produced 20 `ssrf-go-hint` findings and 28
`header-log-injection-go-hint` findings; the latter mostly came from ordinary
formatting and non-logging methods. The logger rule now limits method-shaped
matches to common logging methods. A conservative Go AST post-filter removes
only SSRF-hint matches whose `Get` calls are resolved to request query or
response header accessors; ambiguous clients, direct HTTP calls, parse
uncertainty, and shadowed aliases remain findings. The replay after these
changes produced 954 local Semgrep findings, 3 SSRF hints after Aletheore's Go
AST post-filter, and 0 header/log hints. The isolated archive rule completed
on a previously implicated large Go file in 10.8 seconds with no Semgrep
errors. A later one-pass local-catalog replay recorded one grouped fixpoint
timeout on `pkg/templates/templates_doc.go` (six taint rules, first reported as
archive traversal). Retrying the full local catalog on that file alone
completed in a total of 177.59 seconds, replaced the file's partial local
results, and cleared all retryable timeout errors; the result had 956 raw local
Semgrep findings. Its Go target counts before the AST post-filter were 20 SSRF
hints, 0 header/log hints, 0 archive traversal hints, and 1 open-redirect hint.
A previous broad replay without targeted recovery also reported archive and
open-redirect timeouts; the recovery pass cleared both affected-file omissions.
Registry rules were unavailable in this environment and are excluded from
these numbers. Nuclei was supplied as a candidate corpus and its findings were
inspected during development; this is not held-out precision evidence and the
count reduction does not establish true/false positive rates. Regression
fixtures cover HTTP clients, query and header getters, aliases and shadowing,
plus ordinary format calls. Timeout recovery tests, the Semgrep scanner,
deterministic-rule and taint-model regression suites (79 tests), Ruff, and
`git diff --check` passed.

`benchmarks/deterministic-sast-corpora/` records pinned OWASP Java Benchmark
runs and one CWE-Bench Java vulnerable/fixed path-traversal pair. The historical
409-rule snapshot reports 59.7% unique-pair agreement on 211 CWE-comparable
findings. The 418-rule scan at `01335a6f` reports 61.7% case-level precision
and 21.2% recall over 2,614 eligible cases. The 419-rule scan at `7901095f`,
before the latest Java SQL source/sink expansions, reports 60.2% precision and
24.8% recall (331 TP, 219 FP, 1,001 FN, 1,063 TN). The prior full scan at
`ba810cfe` reports 60.6% precision and 30.8% recall (410 TP, 267 FP, 922 FN,
1,015 TN). The prior 419-rule scan at `03e90034` reports 62.2% precision and
37.2% recall (495 TP, 301 FP, 837 FN, 981 TN), with zero scan errors or
timeouts. Focused profiles report 83.5% SQL recall (62.4% precision) at
`ba810cfe`, 36.8% path-traversal recall (52.7% precision) at `14e721d4`, and
41.5% Java servlet XSS recall (71.8% precision) at `03e90034`. These scans use a planted corpus
already inspected during development and do not satisfy the backlog's
requirement for held-out/manual public-repository precision. A
targeted Python scan produced zero findings and therefore cannot estimate
precision. `PUBLIC_REPOSITORY_REVIEW_2026-12-19.md` now records a deterministic
manual triage of 50 observed public-repository hits: 14 confirmed dependency
policy findings, one potential portability issue, four contextual/benign
matches, and 31 unconfirmed hints. Its conservative confirmed lower bound is
28%, below the target; the snapshots were used during development and the
sample is not held out. No rule is promoted from this evidence.

The 464-rule catalog at PR #1942 head `0071a832e8e7dd8d2e081428260fabd452268e24`
was subsequently rescored on the same OWASP snapshot. It produced 495 TP,
301 FP, 837 FN, and 981 TN across 2,614 eligible cases (62.2% precision,
37.2% recall, 76.5% specificity, 46.5% F1); 126 cases were unscorable. The
scan had 2,287 findings, 79 applicable rules, and zero Semgrep errors or
timeouts. SQL injection accounts for 137 safe-case alerts, while command
injection has 49 and path traversal 44. Exact catalog and scan hashes,
per-CWE counts, and reproduction details are in
`benchmarks/deterministic-sast-corpora/OWASP_BENCHMARK_JAVA_2026-12-19.md`.
The case-level aggregate is unchanged from the earlier 419-rule run on this
corpus. This is a historical full-catalog replay before the later single-rule
Java SQL branch/helper proofs; its 137 SQL safe-case hits are not the current
focused SQL result. The later pinned single-rule replay reports 0 safe-case
alerts for CWE-89, while retaining 45 false negatives. All results remain
development evidence on the inspected planted corpus, not held-out precision
or grounds for promoting any rule.

The C SQL rule was also replayed against the ten CWE-89 cases in the pinned
CASTLE C250 v1.3 small benchmark set. Semgrep reported 5 TP, 2 FP, 1 FN, and 2 TN;
the native C call-graph adapter added the helper-mediated sixth TP and no
additional safe-case alerts (combined: 6 TP, 2 FP, 0 FN, 2 TN). The two clean
alerts involved a custom digit-validation helper and MySQL-escaped input. The
shared runtime model now treats `mysql_real_escape_string` as an output-buffer
sanitizer for the native C/C++ graph path, with paired C and C++ safe-flow
fixtures. A post-change static replay confirms the graph remains quiet on the
MySQL-escaped case; Semgrep still reports it. The native graph initially
detected all six vulnerable cases and also alerted on the custom digit-
validation case. A later narrow proof now recognizes an ASCII digit-check loop
only when its negated validator call is guarded by an early return. Replaying
the same ten cases gives the native graph 6 TP, 1 FP, 0 FN, 3 TN; an incomplete
validator remains an alert. The combined result remains 6 TP, 2 FP, 0 FN, 2 TN
because Semgrep still reports both safe cases. This is development benchmark
evidence, not held-out
repository precision; provenance and
reproduction details are in
`benchmarks/deterministic-sast-corpora/CASTLE_CWE89_2026-12-21.md`.

Do not download or execute third-party benchmark applications in normal test
runs. Keep corpus acquisition and scoring opt-in, pin revisions and licenses,
and score fixed/vulnerable pairs against held-out labels.

## Public-project precision work in progress

A fixed public Spark Java snapshot (`perwendel/spark` at
`030e9d00125cbd1ad759668f85488aba1019c668`) was scanned with the full catalog.
Review and rule refinements reduced its observed findings from 71 to 28, 22,
15, 11 and finally 6. Changes removed numeric-counter string-growth matches,
typed-overload recursion wrappers, UTF-8 decoding catches, documentation-only
bind addresses, and local map updates. Positive and safe-control fixtures cover
these shapes. This is one fixed project snapshot and the remaining findings
still need individual manual review; it is not a precision estimate. A
deterministic public-repository audit is being assembled separately; the
held-out 50-hit target is not yet complete.

### Additional pinned cohort (2026-12-19)

Ran the frozen 410-rule catalog (Semgrep 1.177.0, catalog SHA-256
`9d0399bf83ea2aef77e8440d00e5179658a277debd2bf3dd9a519870db1d2988`) against
three new source snapshots not used during rule refinement: Django
`75c356457b9c742933124e6dc2eb7422135c5c30`, Gin
`c46982bef4e631cd6e8af239a581325625c73dcc`, and Vue
`c4718f17f1b168317f326c916419ca26696ffced`. The scans produced 1,332 findings
and 28 Semgrep errors (23 rule timeouts and 5 partial-parse errors). These
counts describe scan output only; they are not true-positive, recall, or
precision measurements. No third-party project was built or executed.

A SHA-256-selected 50-finding sample was inspected at source context. It
surfaced a definite rule-quality defect: `npm-url-git-dependency` matched
package `repository`/`homepage` metadata as though it were a dependency. The
rule now scopes matches to npm dependency sections, with a safe metadata
fixture alongside the existing positive Git dependency fixture. Other sampled
findings remain hints unless their data flow and impact are established; the
sample is not sufficient to promote any rule. The run also reinforces the
need to improve timeout and parser coverage, especially on large JavaScript
and Python projects. Raw JSON scan outputs were kept outside the repository in
`/private/tmp/aletheore-full-catalog-{django,gin,vue}.json`.

The same sample showed test-code pollution in browser HTML rules: 158 of the
162 Vue `raw-html-output` matches were in tests, and all 11 JavaScript XSS
taint matches were in tests. Those rules now exclude conventional test paths
and test/spec filenames. Re-running just these rules on the pinned Vue tree
reduced raw HTML matches from 162 to 4 and XSS-taint matches from 11 to 0;
the XSS scan still reported one unrelated TypeScript partial-parse error.
The deterministic fixture suite passed (8 tests) with its dedicated positive
and safe fixtures still included. This reduces test-only noise; it does not
establish precision for the remaining production-source hints.

The sample also exposed `sql-select-without-limit` matching Python's
`self.select` attribute as SQL. Its original generic pattern was narrowed to
SQL-shaped line starts or quoted strings, and a safe fixture covers the
attribute collision. The focused rule scan on the same Django snapshot
dropped from 101 findings to 85, and the erroneous match in
`django/db/models/sql/compiler.py` disappeared. A later full-catalog replay
found a second false positive in the `AutocompleteMixin` docstring, which the
latest refinement below addresses.

The additional gap list from the user is tracked against current code in the
preceding audit rows: language-specific injection and XSS rules, C/C++ memory
safety, ReDoS/TOCTOU/session/CSP/SAML coverage, added lockfile formats, SQL
dialect fixtures, and GitHub App DB/Redis integration. Keep the lock-order
alias-resolution limitation explicit. Do not describe missing language
support (Dart/Scala) as a supported-language gap.

Hardening follow-up from the user's security-repository list added a
Kubernetes `allowPrivilegeEscalation: true` configuration hint, with an
explicit `false` safe control. A second hint now flags explicit `runAsUser: 0`,
with a non-root UID and `runAsNonRoot: true` safe control. Both are low-confidence
configuration hints; they do not resolve inherited or overriding pod/container
security contexts. Six Kubernetes hints (host access, privilege
escalation, root UID, Unconfined seccomp, missing limits/probes) cover direct and nested `k8s`,
`kubernetes`, and `manifests` directories plus Helm chart template paths;
fixtures exercise a nested overlay and a chart template. The existing opt-in
infrastructure check now
also runs Prowler's local IaC provider when installed, parses bounded SARIF,
contains report paths to the repository, and accepts Prowler's documented
findings exit code. This adapter does not invoke cloud providers or read their
credential chains. Prowler account posture checks remain incomplete and must
be a separately selected, explicit opt-in that reports provider coverage,
permissions, and skipped checks.

### Additional repositories supplied for scanner coverage

These source repositories are retained here as part of the ongoing coverage
plan:

| Repository | Intended use in Aletheore | Scope and status |
| --- | --- | --- |
| [Nuclei](https://github.com/projectdiscovery/nuclei) | Reuse the upstream HTTP template engine for an explicitly selected, authorized target; keep findings in the existing DAST report. | Implemented as `aletheore dast --extended-http-checks` when the local executable and templates are installed. The adapter uses HTTP-only templates, a two-request-per-second rate, four workers, one host, a caller-set wall-time cap, no redirects, no OAST, no raw response storage, and excludes common intrusive/fuzzing tags. It does not perform target discovery or forward credentials. Findings pass through the bounded same-origin importer and remain hints. Report-only ingestion is available as `--template-report`. |
| [PayloadsAllTheThings](https://github.com/swisskyrepo/PayloadsAllTheThings) | Mine attack and sanitizer edge cases for deterministic positive/negative fixtures and payload-aware rule tests. | Research/test source only; do not ship a raw payload corpus as active probes. Preserve attribution and license review for copied material. |
| [HackTricks](https://github.com/HackTricks-wiki/hacktricks) | Security-review reference for additional vulnerability classes and defensive checks. | Research source only; convert validated defensive ideas into repository-local rules and fixtures. |
| [`reconftw`](https://github.com/six2dez/reconftw) | Identify recon coverage ideas that can be expressed as safe local inventory or explicitly authorized checks. | No direct integration planned for broad active-recon orchestration; it exceeds the bounded code-analysis and web/API scanner scope. |
| [awesome-security-hardening](https://github.com/decalage2/awesome-security-hardening) | Find platform hardening baselines that can become local configuration checks and safe controls. | Research source; prioritize checks with deterministic local file evidence. |
| [prowler](https://github.com/prowler-cloud/prowler) | Local infrastructure-as-code policy analysis and cloud posture results. | Existing optional IaC SARIF check remains. Added `--prowler-report FILE` to `aletheore scan` and `aletheore audit`, attaching Prowler JSON-OCSF from an operator-run AWS/Azure/GCP/Kubernetes assessment to `security.cloud_posture`; `aletheore cloud-report FILE --output REPORT.json` also writes a standalone normalized report. The importer keeps failed checks as hints, counts PASS/FAIL/MANUAL/MUTED by provider, and omits resource/account identifiers and provider-controlled messages. It never reads cloud credentials or calls provider APIs; Prowler execution and scope selection remain operator-controlled. |
| [Infisical](https://github.com/Infisical/infisical) | Detect documented credential patterns and test secret redaction. | Implemented for the service-token form; no authentication or secret retrieval. |

The report importer merges bounded, same-origin matches into JSON or SARIF
DAST output; those findings remain hints. Report-only mode makes no network
requests. Optional direct template execution is a separate explicit action and
uses strict rate, concurrency, protocol, redirect, OAST, output, and wall-time
limits. The upstream tool and templates are neither vendored nor named in
product-facing finding text; their provenance remains documented here. This
path has mock-based tests locally because the executable is not installed, so
real template behavior and per-template HTTP methods are not verified by those
tests.

The research list does not itself imply product integration. Each candidate
must map to a supported scanner surface and deterministic validation. The
existing bounded DAST engine remains the execution boundary for web/API
checks; Nuclei must honor that boundary rather than introducing unrestricted
target discovery.

Prowler JSON-OCSF report import is available as `aletheore scan . --prowler-report prowler-output.ocsf.json`; failed checks attach to `security.cloud_posture` in AIR. For a standalone normalized artifact, use `aletheore cloud-report prowler-output.ocsf.json --output cloud-posture.json`. The importer accepts the Prowler OCSF array format, enforces 64 MiB and 50,000-record limits, fails closed on malformed or excessively nested JSON, and emits only normalized failed-check metadata. It drops account IDs, resource names/UIDs, regions, messages, descriptions, and remediation text; unknown providers remain labeled `unknown`. Focused importer tests cover status handling, redaction, malformed reports, nesting and size limits, source-preserving output, AIR attachment, and rejection before scanning. No cloud-account scan was run. This import complements rather than replaces the existing opt-in local Prowler IaC SARIF integration. See Prowler’s [JSON-OCSF report import guide](https://github.com/prowler-cloud/prowler/blob/master/docs/user-guide/tutorials/prowler-import-findings.mdx) and [CLI compliance/output guide](https://docs.prowler.com/user-guide/compliance/tutorials/compliance).

XXE coverage includes explicitly dangerous libxml2 entity/DTD flags in C and
C++, Foundation XMLParser external-entity resolution in Swift, and Go Helium
and legacy libxml2 parser configuration. Go's standard `encoding/xml` decoder
does not retrieve external entities, so it is not treated as an XXE sink. The
native Go XML scanner follows local aliases of legacy parser flags, clears a
known unsafe alias after a straight-line safe overwrite, and conservatively
keeps unsafe state when a branch may assign a dangerous flag. An unsafe flag
combined with an unmodeled option is also reported rather than being hidden by
a recognized safe flag. The focused XML scanner suite passed (6 tests) and the
complete deterministic fixture/catalog suite passed (14 tests). This covers
known risky parser configurations; it does not claim that every XML library
or every parser-option flow in every language is modeled.

Injection coverage now also models OpenLDAP search-filter parameters in C and
C++, Python XPath expressions, and browser XPath expressions built from
URL data in JavaScript/TypeScript. Each new rule has positive and safe-control
fixtures. These additions target the corresponding library APIs; they do not
claim LDAP or XPath applicability in languages whose common supported APIs do
not expose these same sinks.

The ReDoS hint now checks selected backtracking-regex constructors in C,
C++, C#, Kotlin, PHP, Ruby, and Swift in addition to Python, JavaScript,
TypeScript, and Java. Fixtures pair nested-quantifier or overlapping-pattern
examples with safe simple expressions. Go's regexp and Rust's standard regex
crate are excluded because those engines provide linear-time matching; this
does not cover third-party backtracking regex engines in those languages.

### Additional scanner-quality goals

The user's follow-up asks for taint upgrades on SQL/command injection, path
traversal, SSRF and XSS; framework-aware source/sink models and code-graph
reachability to down-rank test-only or unreachable code; confidence-based
severity tiers and tier counts in reports; collapsed hint output; per-rule
timeouts with explicit skipped-rule reporting; and per-file-hash result-cache
integration. The branch now has high-traffic taint rules across the 13
supported languages, framework source/sink models, bounded route-to-sink
call-path context, confidence tiers, collapsed hint details, per-rule timeout
reporting, and content-hash cache integration. These are implemented
capabilities with documented limits, not proof of production precision.
Continue strengthening sanitizer models, route relevance, and held-out
validation; preserve useful syntax hints and promote findings only when
source-to-sink behavior and severity are supported by evidence.

Semgrep findings now retain normalized HIGH/MEDIUM/LOW confidence and rule
category in AIR 0.16.0; LOW-confidence findings stay non-blocking hints. Scanner output and
the GitHub scan check show HIGH/MEDIUM/INFO tier counts, and the check wraps
hint details in a collapsed section. Semgrep's per-rule/file time limit is
explicitly set to 20 seconds on the current branch; its JSON timeout and
partial-parse errors flow into `tools_skipped` with the affected rule and path,
so downstream checks can report incomplete scans.

Semgrep now uses the shared `file_cache.py` content-hash cache for local custom
rules. The cache key covers the Semgrep version, scanner/cache dependencies,
local rule YAML, repository ignore/config files, and each file's content hash.
Unchanged custom-rule findings are reused while registry rules still scan the
whole repository; changed files run only the local rules. Files with parse or
rule errors are not cached, files that change during a scan are not stored,
and a large cold cache miss falls back to a full scan. Hosted scans of
untrusted checkouts remain cache-disabled. Focused cache tests cover cold
seeding, unchanged reuse, changed-file invalidation, mid-scan mutation, and
hosted bypass. The installed Semgrep 1.177.0 binary initially aborted because
its OCaml TLS trust anchors were unavailable; setting `SSL_CERT_FILE` to the
system bundle and redirecting its log/settings/cache paths to `/tmp` allowed
the real deterministic rules suite to pass. The import/module graph still
cannot filter arbitrary findings by route reachability. The separate bounded
AST resolver follows unique local and direct-import calls from mapped handlers,
but does not model dynamic dispatch, arbitrary receivers, aliases, or full taint
flow; its result is context metadata, not proof or automatic severity
promotion.

The route-source model now has Gin-style `c.Query`/`c.Param` coverage for Go
SQL injection, SSRF, and path traversal. Direct database/sql query patterns
with literal SQL templates and separate bind arguments are explicit
sanitizers: a tainted Gin query parameter passed as a bound argument must stay
quiet, while concatenation into the SQL string must still match. The supported
Go fixture matrix verifies both cases.

Django `request.GET`/`request.POST` sources are now covered for Python SSRF
and path traversal alongside the existing Flask request sources. Regression
fixtures verify both source forms. Express-style `req.query`/`req.params`,
Spring `getParameter`, and Rails `params` are already represented in the
corresponding high-traffic source rules; continue adding safe wrapper and
sanitizer fixtures before treating those as framework-complete.

FastAPI `request.query_params` and `request.path_params` accessors are now
modeled as taint sources for Python SQL injection, command injection, path
traversal, and SSRF. The deterministic fixtures cover both accessor forms;
the SQL control binds the value as a separate query parameter and stays quiet,
and SSRF/path controls use constant destinations and paths. This improves
source coverage but does not establish full framework route reachability or
turn these findings into confirmed production flows.

Python command injection now also models Flask `request.values`/JSON and
Django `request.GET`/`request.POST` request sources. New fixtures exercise both
Django access forms while the existing `shlex.quote` control verifies that
quoted input remains quiet. The complete deterministic fixture suite passed
again (9 tests; two warnings are from the optional pytest timeout plugin being
absent).

JavaScript and TypeScript SQL injection, command injection, path traversal,
SSRF, and browser-XSS taint rules now recognize Koa's `ctx.query`/`ctx.params`
and `ctx.request.query`/`ctx.request.params` source forms. Paired Koa fixtures
verify tainted flows reach their corresponding sinks while fixed SQL values,
constant file paths/URLs, safe process APIs, and text-node output stay quiet.
The complete deterministic Semgrep fixture suite passed (9 tests).

Python path traversal now treats the framework containment helpers
`werkzeug.utils.safe_join` and `django.utils._os.safe_join` as sanitizers.
Fixtures verify request-derived paths passed through either helper stay quiet
at file-open sinks. No generic `resolve`, URL parser, or user-named validator
is trusted as a sanitizer: correct containment and SSRF allowlisting depend on
the actual base, network policy, redirect handling, and call context.

The Vue development cohort was profiled with Semgrep 1.177.0 and the custom
catalog at 10 seconds per rule/file. Baseline emitted 29 taint fixpoint
timeouts and four partial-parse errors. Excluding conventional test paths from
JavaScript/TypeScript SQLi, command, traversal, NoSQL, mass-assignment, and
prototype-pollution rules reduced timeouts to 16; all remaining 16 are in
production source paths. The deterministic fixture suite stayed green (9
tests), with no expected fixture under the excluded test-path patterns. Four
partial parses remain unchanged. This is still a development cohort and does
not establish held-out precision; further work should narrow the remaining
production-source fixpoints or report them as incomplete coverage.

### Follow-up timeout evidence

Later four-worker full-catalog runs recorded no taint fixpoint timeouts in the
available pinned snapshots: Django (4,397 scanned files; one partial-parse
error), Gin (90 files; no errors), and Vue (703 files; four partial-parse
errors). The preserved Semgrep JSON hashes are `0987287351aa0bdf605dfcd6f6e9f37b8f85a3a849d8c93720b44d2ad0476460`,
`09a3b2fc9cebbf4715fa48a68383f1c0a36400b9ff6b256cf95edb914ae0778c`, and
`134abc575ae02010252ff442735caa741ca563e463d9f1d278f5b6259d6addbc`,
respectively. These are follow-up artifacts from separate revisions/config
states, so they show that the later bounded-worker runs avoided the previously
observed fixpoint timeouts, not that the present head has been replayed
end-to-end. The partial parses remain visible coverage gaps, and full-catalog
runs should be repeated after changes to rule contents or Semgrep execution
settings.

Replayed the rule catalog from code head `a232443a` (unchanged on the
docs-only PR head `3777f88d7`; 423 rules in 245 YAML files) against the same
three pinned snapshots using Semgrep 1.177.0, `--jobs 4`, and an
explicit 10-second per-rule timeout. The SHA-256 over sorted YAML filenames
and file bytes is
`a78d967f686d39fc0139ab9d357c3524df8ebe8ab1bc359be9951c630e73f1b0`.
The local catalog scan reported 685 findings on Django (4,397 files; 263.2s),
96 on Gin (90 files; 25.6s), and 308 on Vue (703 files; 231.2s). All three
reported zero rule timeouts and zero skipped rules. Django had one partial
parse in `django/views/templates/i18n_catalog.js`; Vue had four partial parses
in TypeScript/JavaScript files; Gin had no errors. The raw output hashes
(Django/Gin/Vue) are
`2c7708cc14985496541ae5057e76f7020ff5ec7f4a7af04257888d93231f7ea4`,
`4ee5fdc3440a8f1039240c2109b3f57b4d12096f1475943c6414ec4739aa0752`, and
`64d8fca09127e23b87345a74b118bbce2480cadfaf9047885d827e2b09aad075`.
This closes the timeout replay gap for these exact snapshots and settings,
but not parser coverage, other repository shapes, or precision. The full
scanner still reports every timeout and partial parse as an
incomplete-coverage diagnostic.

### Current-head Vue timeout replay (2026-12-20)

Replayed the local custom-rule catalog from code head `41747551f` against the
pinned Vue snapshot `c4718f17f1b168317f326c916419ca26696ffced` with Semgrep
1.190.0, four workers, a 10-second rule/file timeout, a three-timeout failure
threshold, and `--max-target-bytes 0`. The versioned Semgrep environment was
put first on `PATH`, so its own core was used rather than the older global
binary. The local catalog contains 466 rules. Semgrep scanned 703 files and
emitted 303 findings, zero rule timeouts, zero skipped rules, and four visible
partial-parse errors. The parse errors are in
`packages/compiler-sfc/src/parse.ts`,
`packages/runtime-core/__tests__/helpers/useId.spec.ts`,
`packages/runtime-dom/src/jsx.ts`, and
`packages/server-renderer/src/helpers/ssrRenderSlot.ts`. The JSON output is
outside the repository at `/private/tmp/aletheore-current-head-vue-semgrep190.json`,
SHA-256 `40a1b98c489f592d5a7a50b256e186bb93249ba773fa138708964e657325e3ff`.
This replay used the local catalog only, not Semgrep's registry rules, and
the Vue snapshot has already informed development. It confirms timeout
behavior for this catalog/snapshot pair; it does not establish precision or
registry coverage. The four parser omissions remain explicit coverage gaps.
The scanner, shared taint-model, and complete deterministic-rule fixture
modules were also rerun with the same 1.190.0 environment on `PATH`: **63
passed in 94.28 seconds**, including all supported-language marked-line cases.

The current PR head's deterministic Semgrep fixture matrix passed all 13
tests, including the supported-language coverage and safe-control guards
(28.8s, Semgrep 1.177.0). Pytest emitted two warnings because the optional
`pytest-timeout` plugin is not installed in this environment.

The public development cohort pinned FastAPI, Koa, Echo, Apache Commons Text,
and Grape at exact revisions (3,155 tracked files total). The full catalog
scan at the then-current head emitted 1,188 findings with three partial-parse
errors; this is a development sample, not a held-out precision estimate. A
focused rescan of `request-size-limit-not-obvious` dropped its count from 377
to 16 after requiring body/upload handling, Python route context, a Go entry
point, case-sensitive API names, and recognizing FastAPI `max_body_size`.
The 16 remaining hits were all in FastAPI upload/body examples without a
visible limit. The deterministic rule suite passed (9 tests); the pinned
cohort scan had no Semgrep errors. No project source was built or executed.

### Current-head Vue timeout replay and fix (2026-12-20)

Replayed the 450-rule catalog at PR head `213b738584841d9d83d28a116b6b5770ad3cfc03`
against the pinned Vue snapshot `c4718f17f1b168317f326c916419ca26696ffced`
with Semgrep 1.177.0, four workers, and a 10-second per-rule timeout. The scan
reported 308 findings from 22 rules, four TypeScript partial-parse errors, and
two taint fixpoint timeouts. Both timeouts were from
`js-eval-express-request` in Vue `__tests__` files; its path exclusions covered
`test/` and `tests/` but omitted the common `__tests__/` convention.

Added `**/__tests__/**` to that rule's exclusions and a deliberately unsafe
test-only fixture with an `ok` marker. The focused rule replay then scanned 319
eligible files with zero findings, errors, or timeouts. The deterministic
fixture/catalog gate passed (**13 tests**). A full replay on the updated
catalog scanned 703 files with 110 applicable rules and 308 findings from 22
rules; it had zero fixpoint timeout warnings. Four partial
parses remain in `compiler-sfc/src/parse.ts`,
`runtime-core/__tests__/helpers/useId.spec.ts`, `runtime-dom/src/jsx.ts`, and
`server-renderer/src/helpers/ssrRenderSlot.ts`; overall parsing was reported as
~99.9%. The full replay took 168.8 seconds. Its output SHA-256 is
`dee996606e84d374a0d779c8b787f6799e4bddb86ed3a033951031b1ca7ee124`, and the
updated sorted-filename/NUL/content/NUL catalog SHA-256 is
`6bf31057acd57cbc0445dae0652c95704fcf25adb93baf114754d0ab32c5744e`.

The Vue snapshot is part of the development/refinement cohort, so these results
measure scan reliability and test the timeout fix; they are not held-out
precision evidence. The four TypeScript parse gaps remain visible and the
scanner records them as incomplete coverage.

### Semgrep lock/version alignment and parser replay

The requirements file declared Semgrep `>=1.189.0,<2.0`, while its hashed
lockfile installed 1.188.0 and the local real-Semgrep run used 1.177.0. The
lock was regenerated from the declared range at 1.190.0, and the requirement
minimum was raised to match. A focused replay of the four recorded Vue
TypeScript partial-parse files with 1.190.0 still reported the same four
partial parses and zero fixpoint timeouts. The newer CLI therefore does not
close those syntax gaps; they remain visible coverage omissions. Full
deterministic fixture validation against the exact lock passed (**13 tests**)
after fixing the scoped C# BinaryFormatter parameter gap exposed by 1.190.0.
The first 1.190.0 fixture run also exposed a C# rule gap: the typed parameter
matcher did not accept the `scoped` modifier. Its type filter now handles
`scoped`, `scoped ref`, `scoped in`, and `scoped out`; the existing
`ConstructorScopedParameter` fixture remains a positive regression case.

### Current PR-head Vue timeout replay (2026-12-20)

Repeated the full-catalog replay against the same pinned Vue snapshot at PR
head `529005daa` using Semgrep 1.177.0, four workers, and a 10-second
per-rule timeout. The report contains 308 findings; Semgrep reports no skipped
rules and no taint fixpoint timeouts. Four partial-parse errors remain in
`compiler-sfc/src/parse.ts`,
`runtime-core/__tests__/helpers/useId.spec.ts`,
`runtime-dom/src/jsx.ts`, and `server-renderer/src/helpers/ssrRenderSlot.ts`.
The JSON report SHA-256 is
`085057aae14ec18ef9e79459c41807558ced418c772809a79880fb4207bc191d`.
This replay confirms timeout behavior on the pinned development cohort only;
it does not measure precision on unseen repositories, and the parser gaps still
limit coverage in those files.

### Current-catalog source review and refinements

On branch head `c4c36cf8`, Semgrep 1.177.0 ran the then-current 410-rule
catalog against the same pinned Django, Gin, and Vue snapshots. It scanned
5,190 tracked files and reported 1,117 findings. Five partial-parse warnings
remained, and the profiler recorded four taint fixpoint timeouts in two large
Vue test files. These repositories had already informed development, so this
is a refinement sample, not held-out evaluation. The catalog emitted seven
`jwt-token-in-url` findings in Vue test files. `oauth-state-not-random` emitted
21 Django migration-state findings because it matched the generic variable
name `state` without requiring OAuth use.

The OAuth rule now requires same-function use of the assigned value as an
outbound state parameter. It covers returned mappings, OAuth-client keyword
arguments, and a state-keyed query mapping returned in a URL. Positive
fixtures cover all three shapes; a `ProjectState` migration object is an
explicit safe control. A rule-only rescan of the pinned Django snapshot
reported zero OAuth-state findings while the deterministic fixture suite kept
all three unsafe positive cases. `jwt-token-in-url` now excludes conventional
test paths; its Vue rule scan reported zero findings. JavaScript/TypeScript
SSRF and header/log taint rules now exclude those test paths as well, with
paired test-like safe controls. A targeted rescan of the affected rule files
on Vue reported zero findings and no fixpoint timeout. These exclusions
reduce test-code pollution; they do not establish production-source precision
or measure security recall.

Five existing security/config fixture files were present only as ignored local
files (`.claude/settings.json`, `.vscode/tasks.json`, and `.mcp.json`). They
are now force-added to the branch so clean CI checkouts exercise the same MCP,
agent configuration, and editor-task cases as the local run.

Current development snapshots contain 52 unique findings across three
repositories and four scan cohorts (Spark Java: 6; Django REST Framework
Python: 27; its maintained docs API JavaScript: 3; React/Redux RealWorld: 16).
These are scanner observations, not
true-positive labels. The three JavaScript findings were manually inspected:
the missing-radix rule reports an integer-form field, and two empty catches
intentionally ignore malformed JSON. The catch rule's confidence was lowered
from HIGH to MEDIUM; all three remain review hints. These projects informed
rule refinements, so they are not a held-out precision estimate.

### Hostile-repository corpus run (2026-12-19)

Ran `ALETHEORE_RUN_HOSTILE_REPOSITORY_CORPUS=1 pytest -q
src/tests/test_hostile_repository_corpus.py` at branch head `90f68b4c` on macOS.
It passed in 51.15 seconds. The single generated repository includes a deeply
nested lockfile and TOML, a YAML alias bomb, a million-key JSON object, large
and malformed source files, 100,000 tiny files, a 500-level directory tree,
symlink loops/out-of-root targets, repeated imports, 100,000 call sites, a
10,000-function cycle, changing and unreadable files, and malformed OpenAPI,
GraphQL, protobuf, and Terraform documents. The child scan exited normally and
asserted that oversized inputs were explicitly skipped while ordinary and
hostile source paths remained represented in evidence.

The local macOS run enforces wall-clock and CPU limits; the POSIX address-space
limit in this test is applied only on Linux. `.github/workflows/tests.yml`
calls `.github/workflows/hostile-repository-corpus.yml` on Ubuntu, where the
test applies a 2 GiB address-space limit and 240-second CPU limit. The local
pass proves bounded behavior for this generated corpus on macOS, not the Linux
memory cap; the workflow remains the authoritative check for that bound.

After the fix, the opt-in hostile corpus passed on macOS in 58.05 seconds. Its
child invokes the OpenAPI contract scanner directly; this exposed an uncaught
`ENAMETOOLONG` from `Path.is_symlink()` while the inventory walked the
500-level directory tree. `_inventory` now prunes directories and skips
candidate files when symlink/stat inspection raises `OSError`, recording a
bounded skip reason. A focused 500-level regression test, seeded malformed-
input mutations, deep JSON rejection, and YAML depth-budget rejection pass
(20 OpenAPI tests total). The local pass does not establish parser behavior
for GraphQL, protobuf, or Terraform: their files are present in the corpus,
but the child disables static analysis and does not call document-specific
parsers for those formats. Those formats need explicit parser/skip-path
coverage before the hostile-input matrix is complete.

### Semgrep timeout follow-up

Semgrep 1.177.0 can report taint fixpoint timeouts only in
`time.fixpoint_timeouts`, without adding them to its normal `errors` array.
The scanner now promotes those events into timeout omissions so they appear in
`tools_skipped` and affected files are excluded from the per-file result cache.
Semgrep runs with at most four workers to limit parallel fixpoint contention;
the cap is reduced on hosts with fewer available CPUs.

On the pinned 7,109-file Django checkout, the full 410-rule profile with
Semgrep's default job count took 247 seconds, returned 682 findings, and
reported two ordinary timeout errors plus eight fixpoint-timeout events (two
were duplicates). Repeating with four workers took 239 seconds, returned the
same 682 findings, and had no fixpoint timeouts; one partial-parse warning in
a generated JavaScript template remained. On the pinned Vue checkout (703
tracked files), the full catalog took 149 seconds, returned 308 findings, and
had zero fixpoint timeouts; four partial-parse warnings remained. These are
bounded performance observations, not precision measurements. Django and Gin
high-traffic taint subsets completed without timeouts. The full Gin catalog
produced 96 findings and one hidden fixpoint timeout in the Go header/log hint
on its first four-worker run. The isolated rule/file run completed without a
timeout; two-worker and repeated four-worker full scans both returned the same
96 findings with no fixpoint timeout. This event did not reproduce, so the
four-worker cap is retained for throughput and the newly visible omission
reporting remains the safety net when an individual event occurs.

To avoid duplicate taint fixpoint work on TypeScript sources, the JavaScript
variants of SQL injection, SSRF, path traversal, and header/log injection now
exclude `.ts`, `.tsx`, `.mts`, and `.cts`; their TypeScript counterparts own
those extensions. On the pinned 703-file Vue snapshot, the four rule families
ran as an isolated profile across 319 JavaScript/TypeScript files: 0 findings,
0 fixpoint timeouts, and one pre-existing partial-parse warning in
`runtime-dom/src/jsx.ts`. The full deterministic Semgrep fixture/catalog suite
passed (10 tests), including TypeScript positives and safe controls. This
only establishes the observed outcome for this cohort/profile; it does not
resolve every timeout in the full 413-rule catalog.

The complete 419-rule catalog at PR head `7901095f` was then scanned on this
same pinned Vue revision. It took 224 seconds, returned 308 findings, and
reported zero fixpoint timeouts. Four partial-parse errors remained in
`compiler-sfc/src/parse.ts`, `runtime-core/__tests__/helpers/useId.spec.ts`,
`runtime-dom/src/jsx.ts`, and `server-renderer/src/helpers/ssrRenderSlot.ts`.
The full Semgrep JSON has SHA-256
`ba20921aefaeb224be1d67cc9edb3ecc2dbf546c242f43b35e286c46d3072cf5`. This is
evidence for this fixed snapshot and Semgrep version; it does not imply that
all repositories or rules are timeout-free.

After that scope change, a full Semgrep 1.177.0 run of the 413-rule catalog
against the same pinned Vue revision (`c4718f17f1b168317f326c916419ca26696ffced`)
scanned all 703 tracked files. Semgrep selected 106 applicable rules, returned
308 findings, four partial-parse warnings, and zero ordinary or taint fixpoint
timeouts. The parser warnings are confined to `compiler-sfc/src/parse.ts`,
`runtime-core/__tests__/helpers/useId.spec.ts`, `runtime-dom/src/jsx.ts`, and
`server-renderer/src/helpers/ssrRenderSlot.ts`. This is a bounded result on
one pinned JavaScript-heavy repository, not a guarantee for other repositories
or a precision measurement.

### Swift SSRF sink precision

The Swift SSRF rule no longer treats `URL(string: untrusted)` by itself as a
network sink. It now follows tainted URLs into `URLSession` data-task and
download operations, including values stored in local variables, and async
`data(for:)` calls. Fixtures cover URL construction without a request, direct
and stored tainted URLs reaching a request, and fixed URL controls. The full
deterministic Semgrep fixture/catalog suite passed (10 tests). This verifies
the modeled call shapes; it does not claim broad framework or URLRequest
property-flow coverage.

### Spring MVC SQL source and binding coverage

The Java SQL taint rule now models values bound by Spring MVC
`@RequestParam` and `@PathVariable` handler parameters. The fixture confirms
both sources flow into dynamically assembled SQL, while a literal query with
the input passed as a bind argument stays quiet. This exposed an overbroad
`JdbcTemplate.query` sink, which now excludes literal SQL arguments. The full
deterministic fixture/catalog suite passed (10 tests).

Spring MVC annotated handler inputs are also modeled in Java command-injection,
SSRF, and path-traversal rules. Fixtures verify `@RequestParam` values reaching
shell execution and outbound URL streaming, and `@PathVariable` values reaching
file access; existing positive controls for fixed executables and URLs remain quiet.
The full deterministic Semgrep fixture/catalog suite passed (10 tests).

### SSRF network-operation sink precision

Java and Kotlin SSRF checks now require URL stream/connection operations or
the existing HTTP client send APIs; constructing `URL` alone is a safe control.
Go no longer treats `http.NewRequest` or `http.NewRequestWithContext` as a
request sink: tainted request values must reach `Client.Do`. C# `new Uri(...)`
is likewise no longer a sink; actual `HttpClient` calls remain covered. The
fixtures exercise each distinction, including request values stored in a Go
request variable. Full deterministic Semgrep fixture/catalog suite: 10 passed.

libcurl configuration is now distinguished from executed requests as well.
PHP `curl_init(url)` and `curl_setopt` count only when their matching handle is
passed to `curl_exec`; C and C++ `curl_easy_setopt` count only when the same
handle reaches `curl_easy_perform`. Fixtures cover configured-but-unexecuted
handles and executed unsafe/fixed destinations. The focused full-catalog
fixture assertion passed after these changes.

### Test-code hint down-ranking

Semgrep findings in conventional `test`, `tests`, `__tests__`, `spec`, or
`specs` directories, and filenames using delimited or CamelCase `test`/`spec`
markers, are retained with `test_code: true` and `hint: true`; report surfaces
therefore keep them visible in the collapsed hint section. A negative naming
control prevents `contest_routes.py` from being classified as a test. Focused
Semgrep scanner tests: 27 passed; AIR schema tests: 14 passed; Ruff clean.
This is a conservative test-context signal, not proof that a production route
can or cannot reach a finding. A bounded AST pass now annotates findings reached
through unique local/direct-import call paths from mapped handlers. It is not a
complete call graph and does not prove execution or taint propagation.

Static-analysis findings are now also compared with the completed dead-code
result, after endpoint mapping has informed that analysis. Findings in modules
classified as unreachable are retained with `unreachable_module: true`, a
reachability basis, and `hint: true`; tier counts are recalculated. A
repository-level test verifies that an orphan module is down-ranked while the
main entry-point module remains unchanged. This reuses the repository's
import-graph and recognized-entry-point evidence; the separate bounded AST
resolver adds unique function call paths from mapped handlers but does not prove
branch execution or function-level taint propagation. The integration test also validates
the complete resulting AIR document against the deep schema.

### Mapped route handler context

Static findings whose line falls inside a uniquely resolved named endpoint
handler now carry route context, including handlers imported through the
module graph. A bounded, lazy AST pass follows unique bare/local and direct
import calls from those handlers across the supported parser languages; it
also constrains `self`/`this` calls to their enclosing class where the language
uses implicit member calls. Ambiguous targets and arbitrary object receivers
are left unannotated. Both function traversal and total AST-node traversal
have shared budgets; exhaustion is reported as a scanner skip, and a partial
AST is never used to claim reachability. This is triage evidence only: it does
not prove branch execution, dynamic dispatch, alias/wrapper resolution, or
general interprocedural data flow, and it does not promote finding severity.
Function ownership uses indexed line ranges and call targets use per-module
name indexes, avoiding a full symbol-table scan for each call site.
Validation covers an actual Express route → imported handler → imported SQL
helper path, an unrelated helper that stays unannotated, and Java class-scope
disambiguation. Static-analysis orchestrator and AIR schema tests: 42 passed;
Ruff and `git diff --check` clean.

### Explicit shell argument sanitizers

Ruby command-injection taint now recognizes `Shellwords.escape`; PHP recognizes
`escapeshellarg`. These APIs quote one shell argument, so their sanitized value
can be embedded in a command string. `escapeshellcmd` is deliberately excluded
because it does not provide the same single-argument guarantee. New fixture
controls confirm the quoted flows stay quiet while the existing unquoted
request-to-shell flows still fire. The high-traffic language-coverage,
safe-control, and full marked-line Semgrep fixture tests passed (3 tests).

### OpenAPI traversal error reporting

The shared repository walker now stays iterative outside cached scan scopes, so
direct scanner calls also handle trees deeper than Python's recursion limit.
The OpenAPI inventory supplies an `os.walk` error callback for inaccessible
directories and reports `RecursionError` from Python 3.11's recursive walk
instead of crashing. These protections complement the `ENAMETOOLONG` handling
for path-based symlink checks. Regression coverage verifies all three OpenAPI
failure paths while preserving discovery of a valid root-level spec. The
OpenAPI suite passes **22 tests**; the shared walker suite passes **11 tests on
Python 3.11 and 3.12**; the full hostile
repository corpus passes **1 test in 70.30 seconds on macOS** after these
changes. The local run is bounded by wall-clock and CPU limits; Linux memory
limits remain a CI-only check.

### Malformed structured-format corpus checks

The hostile child now runs the pinned local Semgrep rules directly against
OpenAPI, GraphQL, protobuf, and Terraform samples, and requires each target to
appear in Semgrep's scanned paths or in its explicit error/timeout paths. It
uses isolated Semgrep logs, settings, and cache paths plus a 60-second process
bound. When `protoc` is installed, the child also verifies that the malformed
protobuf is rejected with a syntax diagnostic (rather than treating an
unsupported parser as a pass). The corpus passed in **70.92 seconds** on
macOS. Semgrep rule scanning does not prove that GraphQL or Terraform receives
dedicated syntax validation; no such parser is wired into the source-language
graph yet. When Semgrep or `protoc` is unavailable, the child now prints an
explicit `VALIDATION SKIPPED` diagnostic captured by pytest, rather than
asserting against a hardcoded message and silently passing. `compileall`, Ruff,
and `git diff --check` pass. The parent converts those diagnostics into pytest
warnings because captured stdout from a passing test is hidden by default. The
full hostile corpus passed in **62.74 seconds** on macOS; no optional-validation
skip was emitted, so both Semgrep and `protoc` checks ran. The Linux 2 GiB
memory cap remains CI-only. A focused regression injects a missing-Semgrep
marker and verifies it emits one visible pytest warning; it passed (**1 passed**).

### Dedicated GraphQL and Terraform syntax validation

Static analysis now parses `.graphql`, `.graphqls`, and `.gql` files with
`graphql-core`, enforcing a 50,000-token ceiling, and `.tf`, `.tfvars`, and
`.hcl` files with Tree-sitter HCL. Terraform `.tf.json`/`.tfvars.json` files
are checked with Python's JSON parser. Per-file (1 MiB), total (16 MiB), and
file-count (2,000) limits are reported through `tools_skipped`; Terraform is
never evaluated, and parse failures are coverage skips rather than vulnerability
findings. The scanner is part of the default static-analysis stage. It scans
eight HCL/Terraform files in this repository with no parser skips. Focused
syntax and orchestrator tests pass (**35 tests**), including exact file-count
and total-byte budget boundaries. The hostile corpus passed in **68.80 seconds**
on macOS with both GraphQL and HCL parse failures reported. GraphQL validation uses
the pure-Python `graphql-core` parser, constrained to the 3.2 patch line so it
remains compatible with Graphene/graphql-relay stacks that require `<3.3`; the
scanner API was additionally smoke-tested against GraphQL Core 3.3.2 in a
temporary package target. HCL uses the maintained Tree-sitter HCL grammar
package. This validates syntax only, not Terraform provider semantics, GraphQL
schema correctness, or vulnerability presence.
An isolated `pip install --dry-run --no-deps .` also resolved the build backend
and prepared package metadata successfully; runtime dependency resolution is
not included in that dry run.

### Go SQL source/sanitizer composition follow-up

- Scoped Gin `Context` query/path/form sources to typed Gin handler parameters, including named handlers, methods, and inline route handlers. This prevents Gin's generic `Query()` pattern from also matching the nested net/http `URL.Query()` accessor.
- Added valid Go fixtures for all five Gin request accessors. Unsafe request-to-SQL flows still fire; `Atoi`/`ParseInt` tuple results and `Itoa` values stay quiet; separately bound SQL parameters remain safe.
- Focused Semgrep 1.177.0 scan of the Go SQL fixtures returned the expected 12 positive findings with zero errors. Full deterministic Semgrep fixture/catalog suite: **13 passed**; optional pytest-timeout configuration warnings remain.

### Current-head scan and XML hardening follow-up

Branch head `a797e8c9` was scanned against the pinned Vue revision
with Semgrep 1.177.0, four workers, a 10-second per-rule/file timeout, and local
rules only. All 703 tracked files were scanned; the run returned 308 findings,
zero timeout errors, and four partial-parse errors in
`compiler-sfc/src/parse.ts`, `runtime-core/__tests__/helpers/useId.spec.ts`,
`runtime-dom/src/jsx.ts`, and `server-renderer/src/helpers/ssrRenderSlot.ts`.
The raw JSON is `/private/tmp/aletheore-vue-full-a797e8c9.json` with SHA-256
`134abc575ae02010252ff442735caa741ca563e463d9f1d278f5b6259d6addbc`. This
confirms the no-timeout result only for this Semgrep version, catalog, and
snapshot; the parser warnings remain visible omissions.

Repository and registry XML readers for Maven, NuGet, and Android manifests now
share `safe_xml`, which rejects DTDs and entity declarations and caps both
file-backed and in-memory XML documents (including fetched Maven POMs) at 8 MiB.
Regression cases cover ordinary namespaced Maven XML, internal and external
entities, oversized local and fetched documents, and all affected readers.
The focused XML, vulnerability, dependency lockfile, Android dead-code, and
license suites passed together (**317 tests**). This closes those entity and
oversized-file paths; it does not prove every XML consumer elsewhere in the
product uses the bounded parser.

### Bounded YAML parsing follow-up

Added `safe_yaml` for repository-controlled YAML. It enforces a 2 MiB input
limit, 100,000 parser-event limit, 256-level structural and alias-expanded
depth, a 10,000-alias limit, and a 100,000-node expanded-structure budget; it
rejects recursive aliases while retaining ordinary anchors and multi-document
manifests. The shared loader now covers Kubernetes and Compose detection,
dependency manifests/lockfiles, OpenAPI loading and contract checks, feature
flag and translation catalogs, and bundled/submitted skill frontmatter. These limits
bound parsing and alias graph expansion, not all later domain-specific work.

Tests verify normal aliases/documents, byte/event/depth limits, recursive and
exponentially expanding aliases, and integration behavior for hostile
Kubernetes YAML. The bounded YAML parser plus related scanner suites passed
(269 tests), and the DAST module passed with loopback access (84 tests), in a
combined run of **353 passed**. After applying the helper to bundled skill
metadata, `test_skill_hub.py` and the YAML unit tests passed (**130 tests**).
The opt-in hostile-repository corpus passed on macOS (**2 tests in 70.40
seconds**). Ruff passed on all changed production and test files.

### Decompression-bomb rule expansion

`unbounded-archive-extraction` now includes Python `gzip`/`zlib`/`bz2`
decompression calls, Node `gunzipSync`/`inflateSync`/`unzipSync`, Go `io.Copy`
from gzip readers, and Java gzip/inflater streams passed to `transferTo`.
Bounded controls cover Python `decompressobj(..., max_length=...)`, Node's
`maxOutputLength`, and Go `io.CopyN`/`io.LimitReader`; existing
archive total/per-entry size controls remain quiet. The complete deterministic
Semgrep fixture/catalog suite passed (**13 tests**).

R1 also checks direct Ruby `Zlib::Inflate.inflate` and PHP
`gzdecode`/`gzinflate`/`gzuncompress` calls without an output-length argument,
Kotlin `transferTo`, C# `ZipFile`/`ZipArchiveEntry` extraction, Rust archive
`extract`, Swift archive `extract`, and C/C++ libarchive `archive_read_extract`
calls. Same-language quiet controls use PHP's `max_length`, Ruby streaming
reads with a strict output cap and one-byte overflow probe, Kotlin/C# capped
copy loops, Rust `Read::take`, Swift's bounded chunk reads, and C/C++ bounded
`archive_read_data` calls. The complete rule-catalog suite passed after these
additions (**13 passed in 38.87s**), including marked positives and safe
controls for all 13 supported languages. This is broad syntax coverage of
common APIs; it does not prove arbitrary application-level checks or cover
every archive/decompression library, and remains a LOW-confidence INFO hint.

A fixture review found that the generic rule missed Go's modern `io.ReadAll`
API even when it read from a zip entry. Added an `io.ReadAll(zipReader)` positive
case and an `io.ReadAll(io.LimitReader(zipReader, maxEntryBytes))` safe control;
the bounded form stays quiet. The rule remains a LOW-confidence INFO hint and
only matches same-line archive context, not arbitrary unbounded reads.

A Semgrep 1.177.0 scan of this single rule over the pinned Django, Gin and Vue
snapshots scanned 1,542 files and returned three findings, zero errors and zero
timeouts. All three are Django `zlib.decompress` calls: two read compressed
cache files and one decompresses a signed payload after signature verification.
These are contextual review hints, not confirmed vulnerabilities. Gin and Vue
had no matches. Raw JSON is `/private/tmp/aletheore-archive-rule-cohort-4c98c8ac.json`,
SHA-256 `c777253c80f23dd4ae5fefcb9da59f6cce5012538203bb40538ed2f69334c67d`.
This already-used development cohort is not a held-out precision estimate.

### Archive member-name sanitizer models

The archive path-traversal taint rules now treat host-native basename
operations as sanitizers: Python `os.path.basename` and `Path.name`, Node's
host-native `path.basename`, Go `filepath.Base`, and Java `getFileName()` or
`File.getName()`. Safe controls verify these single-component paths stay quiet.
`path.posix.basename` and `PurePosixPath.name` are deliberately not sanitizers
because backslashes can remain in the result and become separators when a later
Windows path join runs. Paired regression cases require those cross-platform
flows to remain findings. The full marked-line Semgrep fixture scan passed with
both unsafe positives and safe controls across Python, JavaScript, TypeScript,
Go, and Java (**1 test**). This models single-component name reduction; it does
not infer arbitrary containment checks or validate all language/path APIs.

### SQL row-limit hint: Python prose false positive

Source review of the fresh 4,397-file Django replay found the row-limit hint
matching “Select widget mixin … from AutocompleteJsonView” in a Python
docstring as SQL. The rules are now split: source-code matches must start at a
quoted query or a nested/UNION SELECT within one, while standalone SQL files
have their own line-anchored rule. An exact docstring fixture and raw SQL
positive/control fixtures cover both paths. The focused Django scan now
reports 29 executable database-query statements, zero docstring examples, and
zero errors (down from 85 findings before the SQL-shape refinement). The 29
remaining hits are still only reviewed on this development snapshot, so this
is not a precision estimate; both checks remain INFO performance hints. The
full deterministic Semgrep fixture/catalog suite passed **13 tests** after the
split. The catalog now contains 425 rules, including 369 with CWE metadata,
98 generic-language rules, 118 taint rules, and confidence counts
42/174/209 (HIGH/MEDIUM/LOW); severity counts are 1/190/234
(ERROR/WARNING/INFO). Across the catalog, 1,288 rule/fixture pairs and 684
explicit `ok` marker lines across 261 rules were counted. Rule-catalog hash:
`0242623d3d5b6d98567dbe85ebd0352e6d11209b0f90b614c2180d2428ec6693`; focused
scan JSON hash:
`2814f0dd3fe43d28d4c8ecb2fd09ead5882815764f9262feff417ac272e097f3`.

### HTTP request deadlines in JavaScript and TypeScript

The R11 audit found that `javascript-http-no-timeout` matched `fetch(url)` but
not `fetch(url, options)` calls. The rule now covers fetch options, excludes a
direct `AbortSignal.timeout(...)` signal, and keeps arbitrary caller-provided
signals as findings because their deadline is not established at the call
site. Positive cases cover unbounded fetch with and without headers and a
caller signal; a safe case covers a finite AbortSignal timeout. The complete
deterministic Semgrep fixture/catalog suite, including all supported-language
and safe-control checks, passed **13 tests** with Semgrep 1.177.0. This closes
that fetch-options gap but does not model timeouts configured in shared
clients or timers that abort a controller elsewhere.

### Subprocess timeout semantics

The R12 review found three gaps in the timeout hints. Python's broad
`pattern-not` treated `timeout=None` as bounded; the rule now reports explicit
`None` for both `subprocess.run` and `check_output`, while retaining finite
timeout controls. The Go rule now reports `exec.CommandContext` with
`context.Background()` or `context.TODO()`; the safe fixture uses
`context.WithTimeout`, because a cancellable context alone does not establish
a deadline. Node's `exec`/`execSync` rule now inspects options objects, keeps
no-timeout options as findings, and treats an explicit `timeout` as the safe
control. The complete deterministic Semgrep fixture/catalog suite passed
**13 tests** on Semgrep 1.177.0. These checks remain LOW-confidence INFO hints:
they do not prove arguments are externally controlled, and they do not infer
deadlines from arbitrary context variables or process-wide client setup.

### Bounded request and stream reads (R13)

The R13 rule previously treated any zero-argument `.readLine()` and JavaScript
`req.body.read()` as unbounded body reads. Those are not reliable signals:
Node readable streams return the next chunk from `read()` without an argument,
and ordinary buffered readers may not be connected to an HTTP request. The
generic rule now limits those patterns to request-owned stream accessors and
servlet request readers. A Python-specific rule preserves the explicit
`request.body.read()` / `req.body.read()` case while excluding calls with a
finite limit. Positive and safe controls now cover Python request streams and
`get_data`, Go `io.ReadAll` with `LimitReader` and `http.MaxBytesReader`, Java
servlet readers versus unrelated `BufferedReader`, and Node/TypeScript chunk
reads versus full-body convenience methods. The focused deterministic fixture
suite passes (13 tests); it emits two existing warnings because this Python
environment does not have the pytest-timeout plugin. Fixture coverage is still
pattern-level evidence, not proof that middleware limits or framework settings
are effective at runtime.

### Extend request-stream candidates across supported server languages (2026-12-22)

- Added low-confidence whole-body candidates for Ruby Rack-style
  `request.body.read`, PHP request content streams, ASP.NET
  `StreamReader.ReadToEnd[Async]`, Ktor `call.receiveText`, Actix `to_bytes`,
  and Vapor `request.body.collect()`. Ruby and C# use
  language-specific rule IDs; PHP and Kotlin extend the shared generic rule.
  The generic rule excludes Python after its existing Python-specific rule was
  expanded to cover request-owned stream and body APIs, avoiding duplicate
  findings for the same Python sink. Ruby, PHP, C#, and Kotlin fixtures include
  bounded chunk or structured-body controls. The initial full gate exposed a
  Node chunk-read false positive and two unmatched fixtures; these were fixed
  by scoping the Ruby and C# models to their own languages and expressing the
  C# reader flow with AST patterns. Real Semgrep on the twelve stream fixtures
  now returns exactly the 19 marked unbounded reads, with all bounded controls
  quiet. The full deterministic fixture gate passes (**13 passed**).

### Spring MVC SSRF source refinement

Review of the Spring MVC SSRF source list found duplicated `@RequestParam` and
`@PathVariable` source patterns where header and cookie input patterns were
missing. Replaced the duplicates with `@RequestHeader` and `@CookieValue`, and
added paired positive flows into outbound URL opens. The framework guard now
requires query/path parameters on all four Java high-traffic rules and checks
header/cookie sources specifically for SSRF. The new marked-line cases and
narrowed catalog guard passed in the complete deterministic fixture/catalog
suite (13 tests). Two pytest configuration
warnings note that the optional pytest-timeout plugin is absent.

### Flask request source coverage across high-traffic taint rules

A source-model review found that SSRF and path-traversal taint rules accepted
Flask `request.args.get`, `request.form.get`, and Django `request.GET`/`POST`,
but missed common Flask `request.args[...]`, `request.form[...]`,
`request.values`, and `request.get_json()` values. Added those sources to both
rules, with request-to-network and request-to-file positives. Extended the
Python command and SQL rules to cover indexed `request.values` and removed
duplicate command-source entries. The framework guard now requires Flask
`args`, `form`, and `values` sources across SQL, command, SSRF, and path rules,
and JSON sources for SSRF/path. The full marked-line fixture/catalog suite
passed (13 tests); two warnings note the absent optional pytest-timeout plugin.
These fixtures verify taint propagation patterns, not deployment-level request
validation.

### Current 425-rule timeout replay and TypeScript source narrowing

A full Semgrep 1.177.0 replay of the 425-rule catalog on the pinned Django,
Gin, and Vue snapshots produced 629, 96, and 308 findings, respectively.
Django (4,397 tracked files) and Gin (90) had no taint fixpoint timeouts or
skipped rules; Django had one partial-parse error and Gin had none. Vue (703
files) had four partial-parse errors and one fixpoint timeout in
`mass-assignment-javascript-hint` on `compiler-sfc/src/compileScript.ts`.
Semgrep's console summary omitted the timeout, but the JSON
`time.fixpoint_timeouts` field exposed it.

The mass-assignment source `$REQ.body` was matching every property named
`body`, including compiler AST nodes, and caused the timeout. It now treats
`req.body`, `request.body`, and `ctx.request.body` as explicit sources and
recognizes arbitrary callback parameter names only inside registered HTTP
route callbacks. A safe AST `body` property control remains quiet. The same
Vue replay exposed two further taint fixpoints caused by unrestricted
TypeScript `$REQ.query`/`params`/`body` sources in SQL injection and
header/log injection. Those rules now use named request/context sources or
route-scoped callback parameters; fixtures cover arrow/function callbacks
with arbitrary names and ordinary AST properties as safe controls.

After these changes, the complete deterministic fixture/catalog suite passed
**13 tests** in 54.5 seconds using four Semgrep workers and the scanner's
10-second per-rule timeout and three-timeout threshold. Ruff and
`git diff --check` passed. A fresh full-catalog Vue replay scanned 703 files
with 425 rules, returned 308 findings, zero fixpoint timeouts and zero skipped
rules, and retained the same four TypeScript/JavaScript partial parses. The
run took 199.0 seconds. JSON SHA-256:
`4045ea17adc7efe693cdc86f24a22e58ff1046e3c353c10ce3461c76f34aa7d7`. Catalog
SHA-256 (sorted YAML basename, NUL, file bytes, NUL):
`84806355bb51a4be4f6689ab0d61deafb6b53e84afad88d7904afa045f1392e9`.
This demonstrates zero taint fixpoints on this pinned Vue snapshot at this
catalog revision; it does not establish timeout-free behavior on other repos.

### Current 427-rule Vue timeout replay

Replayed the full current custom catalog at `49f15fbab5dd85d070ff6d8a56df4662bfb329f2`
against the same pinned 703-file Vue snapshot with Semgrep 1.177.0, four
workers, a 10-second per-rule/file timeout, and a three-timeout threshold. The
run completed with 308 findings across 107 applicable rules, zero taint
fixpoint timeouts, and four partial-parse errors. Those parser errors are in
`compiler-sfc/src/parse.ts`, `runtime-core/__tests__/helpers/useId.spec.ts`,
`runtime-dom/src/jsx.ts`, and `server-renderer/src/helpers/ssrRenderSlot.ts`;
they remain explicit scan errors rather than silent omissions. The JSON output
SHA-256 is `91fda5ac766a8af1c1384a06f6023d93d4f31ee1f37b5a7c9777eb8190244d55`,
and the sorted-filename/NUL/content/NUL custom catalog SHA-256 is
`414f2dd93cd461a14f357d815fac04506afeb24b832a7d0faaa615fb02a4c0ff`.
This refresh confirms the earlier TypeScript taint-timeout narrowing still
holds at the current catalog revision on Vue; it does not establish that all
rules are timeout-free on other repositories or architectures.

### Synchronized 427-rule timeout replay across three repositories

The same Semgrep 1.177.0 command and custom-rule catalog was replayed against
the pinned Django, Gin, and Vue snapshots at code head
`49f15fbab5dd85d070ff6d8a56df4662bfb329f2` (PR head `c8de7b11` contains only
this audit update). Each run used four workers, a 10-second per-rule/file
timeout, and a three-timeout threshold. Results were:

| Snapshot | Files | Findings | Fixpoint timeouts | Parse errors | JSON SHA-256 |
| --- | ---: | ---: | ---: | ---: | --- |
| Django | 4,397 | 629 | 0 | 1 | `e316c44fba24326d335ae7a9faa84b81de469d597e057e578cda98bd9309cc2d` |
| Gin | 90 | 96 | 0 | 0 | `70c22d403f4f041638bc31faf4a522836c32c9d091c8a67a3912a7592d42bee5` |
| Vue | 703 | 308 | 0 | 4 | `91fda5ac766a8af1c1384a06f6023d93d4f31ee1f37b5a7c9777eb8190244d55` |

All reported omissions are explicit: Django's single partial parse is the
template `django/views/templates/i18n_catalog.js`; Vue's four partial parses
are listed in the preceding replay entry. The custom catalog hash for all
three runs is `414f2dd93cd461a14f357d815fac04506afeb24b832a7d0faaa615fb02a4c0ff`.
This synchronized replay confirms zero taint fixpoint timeouts for these
three pinned snapshots and this tool configuration. It does not establish
timeout-free operation on other repositories, platforms, or Semgrep versions,
and it is not held-out precision evidence.

### CWE-Bench-Java Zip4j archive-path sample

Used CWE-Bench-Java metadata revision
`afe0ebd0adc237abb46255f9cd479b1d71819136` for CVE-2018-1002202 (CWE-22),
with vulnerable source commit
`d87ffa2d64ffb3a0a1cf0c7a69c7b19d7015bfde` and dataset-labeled fixed source
commit `59aeea594ff885e06c25751dc6334dfea1bed8c6`. The existing Java archive
and path-traversal rules reported zero findings on both 55-file snapshots.
Added `java-zip4j-extraction-path-not-contained`, a Java-specific LOW/INFO hint
that models Zip4j's `initExtractFile` handoff to `UnzipEngine`, which crosses a
helper boundary the OSS taint engine does not follow. Semgrep 1.177.0 reports
the handoff once in each snapshot with zero scan errors. The rule remains a
hint; it does not claim general Java archive taint analysis.

Source review found that the dataset-labeled 1.3.3 fix checks
`candidate.startsWith(root)` without a path-segment boundary. After
canonicalization, a sibling such as `/extract-root2/payload` still shares the
`/extract-root` string prefix. The rule therefore continues to report that
snapshot rather than treating the label as a safe control. Its committed safe
fixture requires a separator-bounded canonical prefix; a sibling-prefix
calculation confirms the plain string check passes while the bounded check
rejects it. This is one paired development case, not a precision measurement
or a general verdict on all Zip4j releases. No third-party source was copied
into the project.

References: [CWE-Bench-Java metadata and labels](https://github.com/iris-sast/cwe-bench-java/tree/afe0ebd0adc237abb46255f9cd479b1d71819136),
[vulnerable Zip4j snapshot](https://github.com/iris-sast/zip4j/commit/d87ffa2d64ffb3a0a1cf0c7a69c7b19d7015bfde),
[dataset-labeled fixed snapshot](https://github.com/iris-sast/zip4j/commit/59aeea594ff885e06c25751dc6334dfea1bed8c6),
[GitHub advisory](https://github.com/advisories/GHSA-2rpm-4x8c-pvqg),
[Zip Slip path-boundary guidance](https://github.com/snyk/zip-slip-vulnerability).

### Parsed URL alias sinks in Java and Kotlin SSRF rules

The SSRF fixtures now pass request-derived URLs through URL parsers and
constructors before reaching network operations. This exposed a Java/Kotlin
gap: taint propagated into a URL object held in a variable, but the rules only
recognized inline `URL(...).openStream()` sinks. Added variable `.openStream()`
sinks and fixtures for Java/Kotlin, alongside parser-to-request cases for
Python, JavaScript, TypeScript, Go, Ruby, Rust, C#, and Swift.

URL parsing or syntax validation is intentionally not modeled as an SSRF
sanitizer: neither proves an allowed destination, safe redirects, nor safe DNS
resolution. A sanitizer must match the same value and a reviewed destination
policy; treating parsing alone as safety would create false negatives. The
expanded full marked-line Semgrep fixture replay and catalog guard suite passed
**13 tests** with no unexpected or missing findings.

### C/C++ formatted path flows from direct and aliased argv input

The CASTLE C micro-benchmark review exposed path construction missed by the
direct `fopen(argv[...])` taint rule: input formatted into a local path buffer
with `snprintf` before the file open. Semgrep's OSS engine in this environment
did not honor the proposed generic `pattern-propagators` model, including a
minimal `strcpy` propagation probe, so that draft was removed. Added bounded
same-function sequence hints for direct `argv` formatting and a local `char *`
alias assigned from `argv` before `snprintf`; C covers `fopen`, while C++ also
covers `ifstream`/`ofstream`. Fixed literal formatted paths are explicit safe
controls in both languages. These rules are syntax sequence hints and do not
claim arbitrary variable, helper, or cross-file dataflow.

The complete deterministic Semgrep fixture/catalog suite passed **13 tests**
on Semgrep 1.177.0, including expected finding-line checks and safe controls.
The work was pushed in commits `fc12ab52` and `450371f0`. The 250-case CASTLE
scan that surfaced the gap had already informed development and is not held-out
precision evidence; one C input also produced a partial-parse warning.

### CASTLE C path-profile follow-up

A focused Semgrep 1.177.0 scan of the 250-file CASTLE C set initially produced
five formatted-path hints. Three matched vulnerable-labeled cases
(`CASTLE-22-1`, `-2`, and `-3`); the other two were `CASTLE-22-7` and `-10`.
Case `-10` clears `argv[1][0]` before formatting it, so the new C/C++ rules
now exclude that exact same-function zeroing flow. A positive/safe fixture
checks that this cleared input stays quiet; the full deterministic fixture
suite passed **13 tests**.

Manual source review of the remaining safe-labeled `CASTLE-22-7` case found
that its `realpath` validation compares only the canonical path prefix against
`/var/www/html`, without requiring a path-separator boundary. An input such as
`../html2/file` canonicalizes to `/var/www/html2/file` and passes that prefix
comparison, so the finding remains. This is a disagreement with the dataset
label, not evidence for suppressing the hint. The focused profile now scans
250 files with four findings, zero Semgrep errors, and approximately 100%
parsed lines. Data SHA-256 is
`e58027908c8441f83fb752eb2c2bead02ecca31accacd192eb2e2576061d7a58`; rule
SHA-256 is `cb031d4aa97ca7d60891661138d8f6cf89d200e23f4266ed1fc1fcb057c2d802`;
scan JSON SHA-256 is
`3835940a2d5e6d3d79a1bfc3c3f98d62624a45d80336a6111d334977f719899c`.
This development corpus has informed rule changes and is not held-out precision
evidence.

### C/C++ unbounded scanf string writes (2026-12-24)

The graph scanner now parses literal `scanf`, `fscanf`, and `sscanf` formats
for unbounded `%s` and scanset conversions into fixed character arrays. It
also checks explicit string/scanset widths plus the terminating NUL against
the known array capacity, and accounts for suppressed conversions so
variadic arguments remain aligned. Bounded numeric reads and string widths
that leave room for NUL stay quiet. CASTLE-C250 CWE-787 cases 1, 4, and 5 are
now detected; cases 8 and 9 with bounded numeric reads remain quiet. The full
250-case replay produced **30 true positives, 3 false positives, 120 false
negatives, 97 true negatives, and 0 skipped cases**. Most remaining misses
are outside this scanner's implemented CWE set; these same-corpus results
are not held-out precision evidence. The graph suite passes **765 tests**;
Ruff and `git diff --check` pass.

### C/C++ constant and loop-bounded array reads (2026-12-24)

The native graph pass now checks fixed-array reads against literal and macro
capacities, constant indices, inclusive/exclusive ascending loop bounds,
descending negative bounds, and `sizeof(array) / sizeof(type)` length
calculations. It excludes plain assignment writes from CWE-125 read findings
and keeps in-bounds controls quiet. CASTLE-C250 CWE-125 cases 1 through 5
are detected; safe cases 7 through 10 remain quiet. Case 6, which allocates a
heap array in one function and returns an incorrect element count through a
separate helper, remains a cross-function heap-size gap.

The full 250-case replay produced **35 true positives, 3 false positives,
115 false negatives, 97 true negatives, and 0 skipped cases**. On CWE-125
specifically it produced **5 TP, 0 FP, 1 FN, and 4 TN**. CWE-787 produced
**4 TP, 0 FP, 2 FN, and 4 TN**. The CWE-787 misses include unsafe copies
already reported under CWE-120. These are same-corpus development results,
not held-out precision evidence. The graph suite passes **771 tests**; Ruff
and `git diff --check` pass.

### Native Python cross-file ReDoS flow (2026-12-24)

Added a native graph-taint candidate for request input reaching Python regex
matching across a resolved route-to-helper call edge. It recognizes literal
nested quantifiers and overlapping alternatives, including patterns compiled
into a local regex variable before use. Linear literal patterns remain quiet.
The finding is categorized in CLI dataflow as `request-input-to-redos`; it
remains a LOW-confidence INFO hint because this static shape check does not
prove exploitable runtime behavior. Regressions cover direct and compiled
patterns, a safe linear control, and CLI flow mapping. The full graph suite
passes **817 tests**, and Ruff plus `git diff --check` pass.

### C/C++ double-free flow tracking (2026-12-24)

The existing C/C++ pointer lifetime pass now emits CWE-415 when a second
release reaches the same allocation identity. It composes local free-helper
summaries, tracks validated pointer swaps, and resolves simple one-argument
free macros. It keeps findings quiet when a swap moves a freed pointer away
and the later free targets a distinct live allocation. CASTLE-C250's CWE-415
slice scores **6 TP, 0 FP, 0 FN, and 4 TN** across direct, helper, macro, and
swap cases. The full corpus replay is now **42 TP, 3 FP, 108 FN, 97 TN, and 0
skipped**. Conditional path feasibility and aliasing beyond recognized
swaps remain open. The C/C++ graph suite passes **777 tests**; Ruff and
`git diff --check` pass.

### C/C++ same-file heap capacity and count summaries (2026-12-24)

The prior CWE-125 heap-size gap is now covered for same-file helper flows.
The graph pass infers element capacity from returned `malloc`/`calloc`
allocations and the maximum constant integer returned by a local count
helper, then compares that count with the caller's loop range. CASTLE-125-6
is now detected because the allocation holds 9 elements while the helper
returns 99; CASTLE-125-10 remains quiet because its helper returns 9. Across
CASTLE's CWE-125 slice, results are now **6 TP, 0 FP, 0 FN, 4 TN**. The full
250-case replay is **36 TP, 3 FP, 114 FN, 97 TN, 0 skipped**. This summary is
same-file and relies on constant return/allocation expressions; cross-file
heap ownership, aliases, and path-sensitive allocation/count relations still
need coverage. The graph suite passes **773 tests**; Ruff and
`git diff --check` pass.

### C/C++ cross-function rejecting path guard and shell reachability (2026-12-24)

The graph pass now follows a narrow same-file case where a path string is
built from a fixed slash-leading root, passed to a validator whose
alpha/digit/dot-only loop returns false on `/`, and guarded by an exiting
`if (!validator(path))` before shell execution. It suppresses only the later
shell finding. In CASTLE-22-8, `access(path)` runs before this guard and its
path finding remains because that operation can still probe outside the
intended root. A regression control where the helper does not return keeps
the shell finding. The 250-case label-based score remains **27 true positives,
3 false positives, 123 false negatives, 97 true negatives, and 0 skipped
cases**; total findings fell to 61. The C/C++ graph suite passes **758 tests**,
and Ruff and `git diff --check` pass. These are same-corpus development
results, not held-out precision evidence.

### Class-style test filename coverage

The H6 network/clock test hint recognizes the common `*Test` and `*Tests`
filename conventions used by Java, Kotlin, C#, PHP, and Swift projects. The
scanner also stages source links (falling back to copies when the filesystem
does not allow hard links) for files under conventional `test/`,
`tests/`, `__tests__/`, `spec/`, and `specs/` directories under neutral test
filenames, runs only this hint, then maps findings back to their original
repository paths. It respects repository ignore settings and skips symlinks.
The scanner unit suite passed (42 tests), the full deterministic Semgrep
catalog gate passed (13 tests), and a real Semgrep run verified a finding in
`tests/Clock.py` is returned with its original path and test-hint status.

### Bounded chained lock-order helper summaries

The lock-order scanner already instantiated direct local and unambiguous
cross-file helper summaries, but discarded the parameter-based edge when a
wrapper helper called a lower-level lock helper. It now composes same-file
summaries for up to four call levels, with a cap of 32 summaries per helper
name, then permits the resulting wrapper summary to be used at an unambiguous
cross-file call site. Positive reversed-order and same-order controls cover
all 13 supported parser languages; additional Python controls cover a
cross-file wrapper that calls a local helper and its safe same-order case.
Dynamic dispatch, ambiguous same-name overloads, control-flow-sensitive alias
resolution, and chains beyond four levels remain unmodeled.

The full lock-order scanner suite passed **90 tests**; Ruff and
`git diff --check` passed. Pytest emitted the existing two configuration
warnings because the optional pytest-timeout plugin is not installed.


### Current master integration review (2026-12-19)

- Merging current `master` into the isolated PR worktree brought in 20 current security rules that were not indexed by the existing deterministic fixture gate. Their existing positive and safe-control fixture files are now listed in `CASES`; the security CWE tags were normalized to canonical `CWE-N` values. The catalog regression was updated to 448 rules at that integration point, including the added `php-sql-user-input` rule from master. Afterward, the Kubernetes hardening hint and latest master's high-confidence Ruby request-to-constantize taint rule raised the catalog to 450; Ruby's allow-list controls are included in the shared safe-fixture matrix. The integrated deterministic fixture and focused Ruby rule suites pass (17 tests).
- The numeric-sanitizer guard explicitly exempts `csharp-process-start-command-injection`: numeric parsing cannot sanitize the executable-name sink because a numeric string can still choose an executable. Existing safe controls cover unrelated `ProcessStartInfo` fields and fixed executable/argument values.
- Current snapshot after integration: 450 rules, 248 security, 394 with CWE metadata, 134 taint, 99 generic, 50/183/217 HIGH/MEDIUM/LOW, 16/198/236 ERROR/WARNING/INFO; 1,319 fixture entries and 1,084 explicit safe markers across 292 rules. The merged deterministic fixture/catalog gate passes, as do the scanner/orchestrator/reporting/schema integration tests. DAST CLI wiring was restored after the master merge; all 96 DAST tests pass, including its local HTTP integration test.
- Added local detection for Infisical service tokens in the documented `st.<id>.<secret>` form, verified against Infisical's token creation implementation. Synthetic tests cover complete tokens in assignments and URLs, truncated/malformed IDs, partial secrets, suffix boundaries, and preview redaction; 15 provider-token tests pass. The scanner never authenticates to Infisical or retrieves secret values.
- Fixed manifest discovery to include the Swift `Package.swift`, Pipenv `Pipfile`, Dart `pubspec.yaml`, Elixir `mix.exs`, and CocoaPods `Podfile` project files. Their existing missing-lockfile checks are now reachable; the complete dependency-lockfile suite and explicit manifest-discovery regressions pass (46 tests).
- The first merged validation exposed import/signature regressions caused by overlapping edits in `detect.py` and `static_analysis/__init__.py`; these are restored. The 20-rule fixture-index gap and older verbose CWE metadata were also corrected and validated before the integrated merge was pushed to the PR branch.

### CI and security follow-up (2026-12-20)

The continued PR validation uncovered several regressions that are now fixed:
`query` imports its bounded source reader and defines its 2 MiB read cap;
evidence owner resolution imports its bounded text reader and applies a 512 KiB
CODEOWNERS cap; the CLI doctor lists Prowler; and the network-plan helper safely
extracts only the hostname from a configured SonarQube URL. Focused coverage for
query, CLI doctor/docs, HTTP client-call analysis, schema indexes, and network
planning passes (**423 tests** across the first two runs). A third focused run
covering vulnerability parsing, dependency scanners, language tools, Prowler,
and Semgrep passes **230 tests**. Ruff passes on the new schema/network changes;
the additional scanner changes pass Ruff with the repository's pre-existing
`F841` in `language_tools.py` ignored. The local pytest install lacks the
optional timeout plugin and emits two existing unknown-config warnings.

CodeQL's regex warning on Django filter fields is addressed with a lookup-part
expression that disallows ambiguous underscore runs; a 20,000-underscore
regression input and nested lookup positive control exercise it. The network
disclosure assertion now compares the exact API hostname rather than a
substring. `graphql-core`'s allowed range now starts at 3.2.12, which contains
the fix for GHSA-vj8h-fx38-h3vc. At the time of this update, the PR matrix was
still running. CodeQL reported a neutral status because five configurations
present on master were not found for this PR, and Vercel reported a deployment
rate limit.

The next deterministic-scan report also prompted replacing the remaining
standard-library XML manifest parser with the repository's DTD/entity-rejecting
`safe_xml` wrapper. Lifecycle and lockfile registry requests now reject any
non-HTTPS URL, unexpected hostname, credentials, or explicit port before
opening a connection. Bandit completes with no findings on the reviewed files
after documenting the shell-free, fixed-argv scanner invocations. Python
lockfile parsing now covers PDM and `requirements.lock` in the resolved
vulnerability scan while the direct-dependency parser remains manifest-only;
positive, malformed/private-source, and safe fallback cases are covered by
the passing dependency tests. A clean gosec run with `-quiet` exits zero with
empty stdout and stderr, which the hosted deterministic check reported as an
incomplete scan. The adapter now omits `-quiet` so clean runs produce the JSON
report the consumer expects; its regression test asserts JSON mode and rejects
the quiet flag (9 focused gosec tests pass). The bounded DAST subprocess call
has an exact B603 suppression with a preceding rationale; Bandit passes on the
file with no warnings. The external check still reported Semgrep disabled by
its environment, so its security-rule result was incomplete independently of
these repository fixes.

The optional local infrastructure and language-tool checks are now exposed
through the MCP scan tool as explicit opt-ins, with schema descriptions that
make clear Prowler does not scan cloud accounts and language checks do not run
project build scripts. The MCP path passes both toggles through to the shared
scanner. All in-repository `scan_repository()` call sites now state their
language-tools choice explicitly; benchmark and Shield call sites also pin
infrastructure checks off to preserve their existing bounded behavior.
Focused MCP schema/dispatch and CLI language-tool tests pass.

### Thymeleaf unescaped template output

Added `thymeleaf-unescaped-output`, a low-confidence CWE-79 INFO hint scoped to
standard HTML templates under `templates/`. It reports variable expressions
rendered through `th:utext` or the unescaped `[(...)]` syntax, and stays quiet
for escaped `th:text` and `[[...]]` controls. The positive and negative
patterns were verified with Semgrep 1.177.0. Thymeleaf documents that these
unescaped forms bypass HTML escaping; the hint does not claim the value is
attacker-controlled or unsanitized.

The dedicated hostile-repository CI job initially hit pytest's global
120-second per-test timeout while scanning its 100,000-file fixture. The test
already gives its child scan a 300-second wall limit, so it now has a specific
360-second pytest allowance; the workflow's 15-minute job limit still bounds
the complete job. The opt-in corpus test passed locally in 220.89 seconds.
This local environment does not have the optional `pytest-timeout` plugin, so
it reports the repository's existing timeout-config warnings; CI installs the
development dependencies, including that plugin. The correction was pushed to
PR #1942 as `5f3f9a24`.

### Django REST Framework request body sources

Added DRF `request.data` accessors to the Python SQL injection, NoSQL
injection, command injection, SSRF, path traversal, XSS, and header/log
injection source models. The regression fixtures exercise request-body values
at each relevant sink and keep parameter-bound SQL, fixed executables, fixed
URLs/paths, escaped HTML, and fixed headers quiet. DRF documents `request.data`
as parsed request-body content available across JSON and other parsers; see
its [Request API guide](https://www.django-rest-framework.org/api-guide/requests/).

### Spring WebClient SSRF flow

Extended the Java SSRF taint sinks to cover Spring `WebClient` GET and POST
chains ending in `retrieve().bodyToMono(...)` or `retrieve().bodyToEntity(...)`.
A request-parameter URL is marked positive and a fixed endpoint in the same
handler is a quiet control. It also models Spring MVC `@RequestBody` values as
untrusted sources. Semgrep 1.177.0's focused Java fixture scan found the
expected seven flows (five prior URL/RestTemplate cases and two WebClient
cases), with no findings on either fixed-URL control and no scan errors. The
full deterministic fixture/catalog gate passed (13 tests).

### Kotlin request-body native deserialization

Integrated the new Kotlin `ObjectInputStream` rule from current `master` into
the deterministic catalog gate and normalized its metadata to canonical CWE-502
with explicit low-confidence hint and remediation fields. The real-Semgrep
fixture covers Ktor receive APIs, Spring servlet/upload/request-body sources,
streams retained in `val`/`use` blocks, unsafe or removed filters, and quiet
controls for active filters and local-file deserialization. The dedicated CI
workflow job runs its independent real-engine regression script.

### Python pathlib traversal sinks

The Python path-traversal rule now recognizes `Path(...).open()` and the
`Path` alias forms of `read_text`, `write_text`, `read_bytes`, and
`write_bytes`, alongside existing built-in `open` and fully qualified
`pathlib.Path` sinks. A request-derived DRF path through `Path(...).open()` is
positive; a fixed path using the fully qualified constructor is a quiet
control. These syntactic sink models do not claim that all dynamically stored
Path objects are resolved.

### Fixed-count retry loops

The unbounded-retry hint recognizes common finite attempt bounds in loop
headers, including numeric comparisons, Python `range`, Kotlin `until`, Ruby
exclusive ranges, and Swift half-open ranges. The paired
`retry-loop-missing-backoff` INFO hint now flags bounded retry loops without a
nearby recognized delay call. All 13 supported source languages have
positive cases for both missing attempt caps and missing backoff, plus bounded
loops with common delay APIs as quiet controls. This remains lexical: custom
backoff helpers, branch-sensitive waits, and delays beyond the bounded source
window are not resolved, and a fixed attempt cap alone does not establish a
safe retry policy.


### CocoaPods advisory coverage and generic scanner presentation

The vulnerability scanner maps released versions of public GitHub-hosted
source-control pods in `Podfile.lock` to source-URL advisory coordinates. It
does not guess a repository from a pod name. CocoaPods packages resolved from
Specs repositories remain an explicit partial-coverage note because the lock
file contains no package source URL for them; no clean result is presented as
full coverage. The scanner's CLI, MCP schema, progress messages, and network
ledger use generic product wording while technical audit documentation keeps
source provenance.

The main `scan_repository()` entry point now wraps its full scan in the bounded
network-audit capture. Regression tests verify the advisory service label is
generic, network events remain redacted, and the attached evidence validates.


### Cache-growth hints across supported languages

Added `cache-like-container-may-grow-unbounded`, a LOW-confidence INFO hint
for cache- or memo-named maps, dictionaries, and equivalent storage in all 13
supported source languages. Each language has a positive example plus a
bounded-cache control. The complete deterministic catalog suite passed (13
tests). This stays a review hint: lexical initialization checks cannot prove
that keys are unbounded, the object is long-lived, or later code lacks
eviction.


### libxml2 entity and DTD options

Extended the C and C++ XML external-entity hints beyond `xmlReadMemory` and
`xmlReadFile` to cover document parsers, parser-context read APIs, context
option setters, and legacy process/thread-wide entity or external-DTD
defaults. Unsafe API forms have positive markers, ordinary parses stay quiet, and
`XML_PARSE_NO_XXE` prevents a finding when combined with `NOENT`, `DTDLOAD`,
`DTDATTR`, or `DTDVALID` options. A real Semgrep 1.190.0 replay returned all
21 marked unsafe findings and none of the nine safe controls, without parse or
scan errors. The rule remains an
API-configuration hint: it does not establish that the parsed bytes are
attacker-controlled.

### Rust SQL injection request extractors

The Rust SQL taint rule now treats typed Axum and Actix Web `Query`, `Path`,
`Json`, and `Form` handler arguments as request sources. Unsafe SQL assembled
from those values and sent to SQLx is covered, while the same values passed
through SQLx bind parameters remain quiet. The source patterns are scoped to
async handler arguments with the framework's typed extractor, reducing matches
on unrelated structs with similar names. Fully qualified forms and common
Axum `Query`/`Json` and Actix Web `web::Query`/`web::Json` imports are covered.
The real-engine fixtures verify positive flows and bound-query controls for
each modeled extractor. This remains a taint hint and does not model arbitrary
wrapper types or establish route reachability.

### Kotlin command injection request bodies

The Kotlin command-injection taint rule now models Ktor `receiveText`, form
parameter lookup, and typed string-body receive calls, plus Spring MVC string
parameters annotated with `RequestBody` or `RequestParam`. Regression fixtures
cover data reaching `Runtime.exec` and `ProcessBuilder`, fixed-command controls,
and a numeric conversion control. These sources are verified with the real
Semgrep engine. Arbitrary request-body object fields and custom framework
wrappers are not modeled.

The same Ktor and Spring MVC string-body sources now feed the Kotlin SQL
injection, SSRF, path-traversal, and header/log-injection taint rules. A shared
fixture checks unsafe sinks for each rule and safe literal/bound controls; the
four-rule real-engine checks are enforced by the full marked-line catalog gate.
The Kotlin header/log rule also restricts logger sinks to recognized logging
method names, preventing request taint from turning unrelated calls such as
SQL execution into logging findings.

The Kotlin XSS rule now also tracks Ktor text-body and form-parameter values
into `respondText(..., ContentType.Text.Html, ...)`. A targeted real-engine scan
reported the three marked unsafe flows and no finding in the sanitizer-control
file, with zero scan errors. This retains the HTML response content-type guard.

### Swift Vapor request-body sources

The Swift SQL injection, SSRF, path-traversal, and XSS rules now model strings
decoded from Vapor request content. Positive and safe controls cover bound SQL,
fixed destinations and paths, and HTML-cleaned responses. Vapor documents
`req.content.decode(MyPayload.self)` as its synchronous request-body decoding
API ([upgrade guide](https://docs.vapor.codes/upgrading/)). This models string
bodies; it does not claim to track fields of arbitrary decoded structs.

### Go SQL driver sinks

The Go SQL rule now recognizes SQLx `Queryx`, `QueryRowx`, `NamedQuery`, and
`NamedExec`, PostgreSQL context-first `Query`/`QueryRow`/`Exec`/`Prepare`, and
GORM `Raw`. The expanded patterns keep the SQL argument distinct from bound
values. Driver fixtures cover unsafe request-derived query strings and quiet
placeholder-bound controls. These APIs are documented by [pgxpool](https://pkg.go.dev/github.com/jackc/pgx/v5/pgxpool),
[SQLX](https://jmoiron.github.io/sqlx/), and [GORM](https://gorm.io/docs/sql_builder.html).
The Go request-source model also covers `Request.PathValue`, indexed URL query
values, and `Form`/`PostForm` maps in addition to the existing value getters.

Go SQL request sources now include fields read from JSON bodies decoded with
`encoding/json`'s `json.NewDecoder(request.Body).Decode(&value)` and Gin's
`ShouldBindJSON`/`BindJSON`. The fixture exercises unsafe concatenation from
both standard-library and Gin decoded fields, plus parameter-bound controls
for both. Semgrep 1.177.0 passed the focused fixture and complete deterministic
catalog (13 tests); no generic rule was added for arbitrary custom decoders.

Kotlin SQL taint also tracks fields of Spring MVC parameters annotated with
`@RequestBody`, including fully qualified annotation syntax. A typed DTO field
flow into `Connection.prepareStatement(dynamicSql)` is positive; preparing a
literal placeholder query and passing the DTO field through `setString` remains
quiet. The focused fixture and full deterministic catalog passed (13 tests).

Java SQL taint now applies the same typed Spring MVC `@RequestBody` field model,
including its fully qualified annotation. A request DTO field concatenated
into SQL reaches JDBC `prepareStatement` as an unsafe finding; a literal
placeholder query with `setString` remains quiet. The focused fixture and full
deterministic catalog passed (13 tests).

The Python Flask SQL fixture now checks JSON returned by `request.get_json()`
through a decoded object field into dynamic SQL and a bound-query control. The
real Semgrep JSON scan reported the unsafe path and no bound-query finding; the
full deterministic catalog passed (13 tests). This closes a regression-fixture
gap around reassigned JSON request data; it does not add a new source pattern.

PHP SQL taint now models object and associative-array fields read from a value
assigned by `json_decode(file_get_contents("php://input"), ...)`. Both decoded
forms reaching dynamic `query` calls are positive; a literal prepared query is
quiet. The focused real-engine scan reported exactly the two unsafe flows with
no errors, and the full deterministic catalog passed (13 tests).

Swift Vapor rules for SQL injection, SSRF, path traversal, and XSS now track a
property read from a typed request value decoded with `req.content.decode(Type.self)`.
Fixtures pair each unsafe use with a bound SQL query, fixed URL/path, or cleaned
HTML response. The complete catalog passed (13 tests). The deterministic test
no longer has an outer process timeout; Semgrep still applies its 10-second
per-rule timeout and three-timeout failure threshold.

C# SQL taint now models fields on typed ASP.NET MVC `[FromBody]` parameters.
Dynamic SQL reaching `FromSqlRaw` is positive, while the same field passed as
an interpolated-query argument remains quiet. The full deterministic catalog
passed (13 tests).

### Large-file scan coverage

Semgrep's default 1 MB target-file filter is disabled with
`--max-target-bytes 0`, so readable source files above that size are not
silently omitted. Per-rule timeouts, the three-timeout threshold, and the
scanner's scaled process timeout remain in place. The deterministic fixture
gate no longer imposes its own outer subprocess timeout. Scanner command tests
assert the zero target limit. A direct real-engine test now scans a 1.1 MB
Python source file and confirms its marker finding is returned with the zero
byte limit (103.06 seconds); the full scanner module is rerun with this live
coverage regression included. The module passed 48 tests in 185.71 seconds.

### Pinned public-repository noise check

A static-only comparison was run against a pinned public cloud-security
repository snapshot at `ca143bbf3a6f01f0298d15d56c83663df9fee176` (4,755 Python
files; Semgrep 1.177.0; 280 rule YAML files hashed before inspection). The
baseline catalog scan reported 1,336 findings across 10,014 scanned targets;
14 tracked files over 1 MB were omitted by Semgrep's default target filter.
The same scan with `--max-target-bytes 0` scanned 10,019 targets and again
reported 1,336 findings. Both runs had 18 parse/timeout errors. These counts
describe this repository and configuration only; they are not precision or
recall estimates.

Reviewing rule locations exposed two repeatable noise patterns: the
language-agnostic wildcard-bind rule treated CIDR policy checks, descriptions,
and host-display helpers as live listeners, while the Python header/log rule
treated arbitrary `.get()` calls as logging sinks and request data mappings as
sources. The bind rule now requires a same-line bind/listen/serve/run operation
or a language-specific listener construction/assignment. The Python rule now
limits log sinks to actual logging method names and drops the implausible
`request.data.get()` source. Positive listener fixtures (including Go's
capitalized `Listen` and framework `run`) and safe CIDR/mapping controls pass.
Rerunning those two rule files against the pinned repository produced zero
findings, down from 117 wildcard-bind and 31 Python header/log findings in the
baseline. This is a rule-specific noise reduction on one repository, not a
claim that the scanner's complete result set has known precision; the full
catalog still needs independent multi-repository held-out evaluation.

The hostile-repository corpus gate was rerun on PR commit `ca071d6d` with
`ALETHEORE_RUN_HOSTILE_REPOSITORY_CORPUS=1`: **2 tests passed in 221.98 seconds**.
This macOS run verifies the generated 100,000-file corpus and bounded child
process behavior, but not the Linux-only 2 GB address-space limit; the
dedicated CI run is still needed for that platform-specific bound.

### Hostile-corpus preflight and current release-gate rerun (2026-12-20)

The current corpus initially failed before the main scan because its direct
Semgrep document-validation subprocess passed raw rules containing shared
taint-model placeholders. It now calls the same `materialize_semgrep_rules`
step as the production scanner before validating malformed OpenAPI, GraphQL,
protobuf, and Terraform documents. The complete opt-in hostile corpus then
passed on macOS in **256.35 seconds**, including its 100,000-file repository,
resource-bounded child scan, and explicit path/skip assertions. This run does
not prove the Linux-only address-space cap; CI remains authoritative for that
limit.

A third review found 11 weak-PRNG hits: synthetic finding-data generation and
decorative UI shuffle randomness. That rule now requires a same-line
security-sensitive name, and a focused rerun produced zero findings. This
intentionally trades recall for precision on a lexical hint; it misses values
assigned to generic names or linked across lines. This is another
rule-specific noise reduction on the same repository, not a precision estimate.

### Flask public-source review and Python URL dependency correction (2026-12-20)

A shallow checkout of `pallets/flask` at
`49943b5a94413a530761350f04e896f76e8d620e` was scanned statically with Semgrep
OSS 1.177.0 and the 464-rule catalog (final catalog SHA-256
`0191a256c263a17e7f1f9ad7938d6bf2371bbbe0b0bddbfe8fbe60c37c718cf5`). The
initial scan covered 162 Git-tracked files, ran 141 applicable rules,
produced 39 findings, parsed approximately 100% of lines, and had zero
errors. Reviewing the source contexts found two Python URL/Git dependency
false positives: ordinary PEP 621 license metadata (`license = {file =
"LICENSE.txt"}`) in tutorial project metadata. The regex treated any TOML
`file =` field as dependency provenance.

The Python dependency rule now limits TOML Git/URL references to Poetry
dependency and uv source tables while retaining PEP 508 direct references and
requirements-file URL forms. Safe license metadata and positive Poetry and uv
Git source fixtures were added. The deterministic catalog gate passed (**13
tests**); the focused URL/Git rule scan of the Flask snapshot now returns zero
findings. A full replay after this correction produced 37 findings across 162
files, with zero Semgrep errors; the two metadata false positives disappeared.
The same review found that the unbounded-cache hint emitted duplicate results
for a bare `@cache` decorator because both decorator and ordinary-call
patterns matched. Ordinary `cache(...)` and `functools.cache(...)` call
patterns were removed, and the fixture gate now checks that the two distinct
unbounded decorators produce exactly two findings total. A final full replay
produced 36 findings across 162 files, with zero Semgrep errors, timeouts, or
partial parses. The same run found two `sql-select-without-limit` hits on
queries immediately followed by `.fetchone()`. The generic hint now suppresses
queries followed by `.fetchone()` or `.first()`, and a safe Python fixture
guards the behavior. A further source review found Flask's `_split_blueprint_path`
recursively removes one dotted-name segment per call. A bounded safe-control
pattern for this strictly shrinking string walk keeps it quiet while retaining
the unbounded recursion positives. The full catalog gate passed (**13 tests**),
and the current full scan has 33 findings, zero errors, and zero such first-row
query alerts. The safe recursion example is quiet; the unrelated
`stream_with_context` recursion hint remains visible. Python path traversal
also models Flask/FastAPI route parameters and Django view arguments as
request sources, with a quiet ordinary-helper control. C/C++ buffer overflow
taint now includes side-effect sources from `recv`, `read`, `fgets`, and
`fread`, with four unsafe flows and a capacity-aware `snprintf` safe control.
The deterministic catalog gate passes (**13 tests**). The new route-parameter
models do not add a Flask hit in this fixed snapshot. Current full-scan JSON
SHA-256: `d1ab4b30f20053f9fc0e37d9e348447bf2ef836b95a7bfe0ba89e4b4a6493117`.
The initial JSON SHA-256 was
`1ba6890fd32f58ec225174bdfbd749d452d061ac156154d0f1229caeef5743de`.

The Flask snapshot now informed a rule change and is development evidence,
not held-out precision evidence. Other findings remain hints; their presence
does not prove exploitability or establish overall precision. The full
deterministic catalog gate passed (**13 tests**) after both fixes; Ruff and
`git diff --check` passed.

### Python mapping and set removal during iteration

Added low-confidence correctness hints for `del mapping[key]` and
`mapping.pop(key)` inside a loop over the same dictionary, and for set
`remove`, `discard`, and `pop` calls while iterating over that set. Positive
fixtures cover each operation; controls cover replacing a value at an
existing dictionary key, deferred additions, and set removals while iterating
over a snapshot. The first dictionary draft also matched value-only
assignments, which Python permits without invalidating iteration; that broader
pattern was removed after the fixture gate exposed the false positive. These
rules cover dictionary `del`/`pop`/`popitem`/`clear` while iterating directly,
through `keys()`, `items()`, and `values()` views, or through a simple local
alias of the collection or one of those views. Set `remove`/`discard`/`pop`/
`clear` forms are covered directly and through a simple local alias. These
rules do not claim to detect every mutation method or alias flow.

The deterministic rule fixture replay passed (**1 passed**) after narrowing.
The full catalog test module passed (**13 tests**) after adding the set rule
and updating the catalog count assertion from 465 to 466. Ruff and
`git diff --check` passed. A second full-catalog fixture replay passed after
adding `popitem()` and `clear()` cases and direct dictionary view loops.
Simple local collection and view aliases also pass positive fixtures, while
mutating a distinct output mapping remains quiet. A set alias fixture also
passes the same full-catalog fixture replay.

### Python parser recursion handling (Q2)

Expanded the missing-`RecursionError` rule to cover `json.load`, common YAML
load variants, and `toml`/`tomli`/`tomllib` load and loads APIs, alongside
existing JSON/YAML/TOML string parsing. Added positive fixtures for JSON file
loading, TOML file loading, and YAML `full_load`; the existing caught-
`RecursionError` function remains a safe control. This remains a syntax-level
hint and does not prove that the parsed value is deeply nested or untrusted.

The full Semgrep fixture replay passed (**1 passed**) with all marked lines
matching. The full 13-test deterministic catalog module is being rerun.

### Shared Python source and sanitizer models

Added a declarative per-framework Python taint model registry and a compiler
that expands model references before Semgrep runs. Python path traversal, SQL
injection, command injection, SSRF, header/log injection, XSS, XPath injection,
LDAP injection, template injection, and open redirect now use shared Flask,
Django/DRF, or FastAPI request sources. NoSQL injection uses the narrower
structured JSON body model; broadening it to ordinary query/form sources
created a safe scalar-query alert in the fixture corpus, so that model was
removed from the rule. SQL and command injection share the explicit
integer/float scalar sanitizer. Command injection retains its rule-specific
`shlex.quote` sanitizer. The deterministic fixture runner uses the same
compiled catalog as the scanner, and the local cache fingerprint includes
both the model registry and compiler. The model registry is included in wheel
package data.

The model compiler has deterministic output and rejects unknown model names.
Targeted scanner/model and package-data tests passed (**49 tests**). The full
deterministic Semgrep catalog passed (**13 tests**) after the initial migration;
the focused complete fixture scan passed after migrating more Python rule
families. Model references now also cover Python mass assignment, assert-based
input validation, and YAML alias-bomb sources, with a specific JSON/body model
and stdin model. Fourteen of the 15 Python taint rules now use the registry;
the remaining archive-path rule models archive entry names, not request data.
JavaScript and TypeScript SQL injection, SSRF, path traversal, header/log
injection, open redirect, template injection, and JavaScript command injection
now share declarative request and process-environment models. Generic Express
request parameters are scoped to route callbacks to avoid treating ordinary
objects with `query` or `body` properties as untrusted. Framework-source and
sanitizer assertions inspect compiled rules. The SQL and command-injection
rules now also share the `javascript.numeric_scalar` sanitizer model, with
safe `Number(...)` fixtures in both languages. C buffer-overflow taint now uses
a shared `c.external_input` model for argv, environment, socket, descriptor,
line, and file input; its existing positive controls cover `recv`, `read`,
`fgets`, and `fread`. Go SQL injection, command injection, SSRF, and path
traversal now share `go.net_http_request_fields` for standard-library request
query, form, and path values. Gin query/form/path calls are scoped to handlers
with a typed `*gin.Context`; decoded JSON body fields and CLI/environment input
also have named Go models. SQL and command injection share `go.numeric_scalar`,
including side-effect `Atoi`/`ParseInt` assignments. Positive Go Gin, JSON-body,
process-input and numeric controls pass the full catalog fixture replay. Other languages
still have independent models. Java SQL injection, command injection, SSRF,
and path traversal now share `java.servlet_request_fields` for servlet
parameters, headers, request paths, query strings, and cookies; Spring handler
arguments for `@RequestParam`, `@PathVariable`, `@RequestBody`, and
`@CookieValue` plus `@RequestHeader` now share
`java.spring_handler_parameters`; `Integer.parseInt` and `Long.parseLong` are
shared as `java.numeric_scalar` between SQL and command-injection rules.
Cookie-loop extraction remains rule-local because it requires loop context.
The Java SQL, command-injection, SSRF, and
path-traversal fixture families pass against the compiled models, including
no-argument and fully qualified request-body annotation forms. Numeric safe
controls cover both Java conversion methods in SQL and command injection.
C# ASP.NET request collections, typed `HttpRequest` parameters, and
`[FromQuery]`, `[FromRoute]`, `[FromHeader]`, `[FromForm]`, and `[FromBody]`
handler bindings now use `csharp.aspnet_request` across SQL injection, command
injection, SSRF, path traversal, and XSS. Numeric parsing and HTML encoding
sanitizers are shared as `csharp.numeric_scalar` and `csharp.html_encode`.
Positive and unbound-helper controls for all five rules pass in the full
deterministic fixture replay.
Ruby SQL injection, command injection, SSRF, and
path traversal now share `ruby.rails_request_params` for `params[...]` and
`request.params[...]`; Ruby command injection also shares the process
environment model, and SQL plus command injection share `ruby.numeric_scalar`
for integer/float parsing. `Shellwords.escape` remains a command-specific
sanitizer. The existing positive, bound-query, fixed-argument, and numeric safe
fixtures pass in the full catalog replay.
Eight PHP taint rules now share `php.web_request_fields` for indexed `$_GET`,
`$_POST`, `$_REQUEST`, cookies, filtered inputs, and decoded JSON body fields;
command injection also shares `php.process_environment`. SQL and command
injection use shared numeric cast/conversion sanitizers, while shell escaping
remains command-specific. Cookie, filter-input, JSON-body, and numeric safe
controls passed the complete fixture replay. A framework guard checks that
each PHP rule retains its shared request model. Four Swift SQL injection,
command injection, SSRF, and path traversal rules share `swift.external_input`
for command-line, process environment, Vapor query, route, header, raw body,
and decoded body fields. SQL and command injection share `swift.numeric_scalar`
for signed/unsigned integer and floating point conversions. New Vapor query,
header, route-parameter, and `UInt32` safe-flow fixtures exercise these models.
Rust SQL injection, SSRF, and path traversal now share `rust.cli_and_query_input`
for `std::env::args()` and HTTP URI query values; Axum typed extractors remain
rule-local where source matching needs handler type context. Kotlin SQL
injection, SSRF, path traversal, and command injection share
`kotlin.web_request_fields`, including Ktor query/header/path/decoded body data
and Spring request-bound parameters and DTO fields. Command injection also
uses shared process-environment and numeric-scalar models; SQL and shell safe
controls cover `toInt()`/`toLong()`. The all-catalog fixture replay checks the
compiled models across these Kotlin rules.
Flask route callback parameters now join `python.flask_request` as shared
taint sources for path traversal and other rules using that model. The source
is scoped to synchronous and asynchronous route-decorated handlers. The
all-catalog real-Semgrep fixture replay passed with a positive async Flask path
parameter case and the existing quiet helper-parameter control.

### Cross-file taint and rule maturity status

The shipped Semgrep OSS engine performs taint analysis within a single file
and function; it does not provide cross-file interprocedural taint ([engine
scope](https://docs.semgrep.dev/semgrep-code/semgrep-pro-engine-intro)). Aletheore's
code graph is used for bounded route reachability annotations and for marking
findings in graph-unreachable modules as hints. Those features provide context
for findings; the opt-in Joern adapters now add a separate bounded cross-file
candidate-flow layer.

Joern script execution fails before query code runs in this environment, so
the scanner uses Joern's parse/export commands and reads the CSV CPG directly.
Go retains its HTTP-to-command query. C, C++, C#, Java, JavaScript/TypeScript,
Kotlin, PHP, Python, Ruby, Rust, and Swift now have request-to-SQL candidate
adapters with real cross-file fixtures. These adapters require uniquely
resolved local helper calls, exclude test paths, keep findings LOW-confidence,
and report unsupported or failed language frontends as skipped. The current
suite verifies framework-specific positive paths and selected parameterized
SQL controls; it does not establish broad precision on held-out repositories.

Rule maturity remains a separate requirement. LOW-confidence INFO hints stay
non-blocking; neither planted vulnerability corpora nor development snapshots
are held-out precision evidence. Promotion requires pinned repositories that
were not used while tuning, deterministic sampling, and manual review of both
alerts and safe code. No confidence promotion is justified by the current
evidence.

### Java SQL findings in provably dead branches (2026-12-20)

The OWASP Java SQL audit identified safe cases where a constant condition
selects a literal assignment while request-derived data is confined to an
unreachable branch. A conservative Java post-filter now removes a local
`sql-injection-java-hint` result only when tree-sitter can prove that branch
dead, the selected assignment is constant, the assigned value reaches the SQL
sink, and the value is not reassigned before that sink. Unknown conditions,
parse errors, unsupported syntax, and ambiguous assignments keep the finding.
This complements sanitizer models; it does not claim general path-sensitive or
cross-file taint.

On a fresh single-rule scan of the pinned OWASP Benchmark Java checkout, the
rule produced 40 findings (26 vulnerable-labeled and 14 safe-labeled cases).
The post-filter removed three safe-labeled findings (BenchmarkTest00104,
BenchmarkTest00105, and BenchmarkTest00114), removed no vulnerable-labeled
findings, and left 37 findings (26 vulnerable, 11 safe). This is same-corpus
development evidence, not held-out precision. It does not replace a full
catalog rerun or establish production-repository precision. Six focused
synthetic branch tests and the scanner regression suite passed (50 tests total).

### Shared Rust framework taint models (2026-12-20)

Rust request sources and scalar numeric sanitizers are now defined in the
shared taint-model library. The model covers CLI arguments, environment values,
URI query data, and typed Axum/Actix query, path, JSON, and form extractors.
SQL injection, command injection, SSRF, and path traversal use the shared
request source model; SQL and command injection also use the shared numeric
sanitizer model. SQL retains explicit extractor sources for its additional
import-alias cases, so this is a consolidation plus shared coverage rather
than a claim that every local pattern has been eliminated. The full
deterministic-rule marked-line fixture replay and taint-model tests passed
(3 tests, 74.10 seconds); local pytest warns that its configured timeout
options are unknown because the pytest-timeout plugin is absent.

### Python path containment precision (2026-12-20)

The Python path-traversal hint previously recognized Werkzeug and Django
`safe_join` results but not common resolved-path checks. A conservative
post-filter now suppresses the Python finding only when the sink is inside a
positive `os.path.commonpath(...) == resolved_root` or
`candidate.is_relative_to(root.resolve())` guard, or follows a successful
`candidate.relative_to(root.resolve())` call in the same `try` body. It
requires both the candidate and a locally established trusted root to be
resolved before the check; function parameters and request-derived roots do
not qualify. It keeps the finding if either path has a conditional or later
reassignment. A bare `.resolve()` does not count as containment. Alias-heavy,
cross-function, branch-conditional, and otherwise ambiguous cases remain
hints. Twelve helper tests and the scanner integration regression passed;
scanner tests still emit the local warning about absent pytest timeout-plugin
options. The all-rule marked-line replay now applies the same Java SQL and
Python path-containment post-filters as the production scanner, and a resolved
`commonpath` positive control remains quiet while the unresolved lexical check
stays marked as a finding. The full marked-line replay passed (1 test, 115.65
seconds), with Ruff and `git diff --check` clean.

### Route-reachable request taint promotion (2026-12-20)

Framework request-source models now declare `source_context: request_input`.
The Semgrep adapter marks a finding as request-input flow only when the rule is
in taint mode, uses one or more shared request-only source models, and has no
extra inline sources. Mixed command-line/environment models and source rules
with unclassified inline patterns cannot qualify. At route annotation time,
only a LOW or MEDIUM security `confirmed_flow` with a CWE, that request-input
marker, and a unique handler or bounded route-call path is promoted to HIGH
and removed from the hint tier. Test-code findings are excluded;
module-unreachable findings are still demoted afterwards. Tier counts are
refreshed at each stage. A
catalog audit found 38 rules eligible for this evidence-based path, pending a
finding actually matching a mapped route. Route annotations still do not
propagate taint between files. Scanner provenance tests and route annotation
tests passed as part of an 80-test run.

### Java SQL constant-return helper flows (2026-12-20)

The same local proof now follows a unique same-file helper call when the
helper's tainted parameter is confined to a constant-dead branch and its one
returned local is not reassigned. Resolution requires a unique method name and
arity, a receiver matching the declaring class, a tainted call argument, and a
single returned identifier. Ambiguous overloads, external calls, multiple
returns, unsupported syntax, and reassignment remain findings. On the pinned
Java SQL result snapshot, this removed two additional safe-labeled cases and
zero vulnerable-labeled cases: 26 vulnerable matches and 9 safe alerts remain
(74.3% precision on this inspected corpus). This is development evidence, not
held-out precision. Ten focused tests passed; broader scanner fixtures remain
pending at the initial implementation check. A subsequent shared run of the
helper tests, orchestrator, Semgrep scanner, taint-model tests, and the full
marked-line deterministic-rule fixture completed with 90 passing tests.

### Uncapped Semgrep repository deadline (2026-12-20)

Semgrep's default 1 MB file target limit remains disabled (`--max-target-bytes
0`). The repo-level subprocess deadline is removed; per-rule deadlines and
explicit timeout omissions remain active. Pytest's configured per-test
deadline is disabled (`timeout = 0`). The real-engine 1.1 MB source regression
also redirects Semgrep's log, settings, and version cache into pytest's
temporary directory. With the system CA bundle provided, that test passed in
105.04 seconds on this macOS environment.

### Large-repository Semgrep completion (2026-12-24)

The local 511-rule catalog was run directly against the 1,596-file Nuclei
checkout. Semgrep 1.177.0 returned exit 0 after 584.9 seconds. Aletheore's
former 60-second plus 0.1-seconds-per-file deadline was about 220 seconds on
this repository and reported Semgrep as skipped, so the default outer process
timeout is now removed. Per-rule timeout and visible omission reporting remain
in force. This is runtime evidence only; finding precision still requires
reviewing the returned JSON and a held-out cohort.

The integrated local-catalog result contained 80 security-category findings:
79 Semgrep and one Aletheore graph finding, with 51 LOW, 14 MEDIUM, and 15
HIGH confidence. No two security findings shared a path and line in this
sample. Manual source inspection found four weak-crypto matches on comments
and two sensitive-log matches where the sensitive word appeared in a static
message or in a Go DSN builder, not a log value. Those false-positive patterns
now have negative controls and rule refinements in the working tree. The full
marked-line Semgrep fixture test passed after those changes, including the
placeholder-token control (**1 passed**, 47.46 seconds). The combined scanner
and deterministic-rule suite then passed (**91 passed**, 520.17 seconds). An
earlier combined run exposed an ineffective comment exclusion; the corrected
rule structure passed both the focused and combined reruns. This is a
development inspection of one repository, not a held-out precision estimate.

### OWASP Java SQL graph replay (2026-12-24)

A saved OWASP Benchmark v1.2 CWE-89 replay combines Semgrep with Aletheore's
native Java route/call graph. On 504 labeled cases (272 vulnerable, 232 safe),
the combined result recorded 272 true positives, 232 true negatives, zero
false positives, and zero false negatives. The graph supplied findings for 45
cases Semgrep did not detect; it reported zero graph skips across 1,893 call
edges and 1,011 route endpoints. The Java graph fixtures in the repository
cover parameter maps, arrays, cookies, lists, and map aliases. This is a
stored, targeted Java benchmark result, not a fresh run in this turn or a
precision claim for other languages and datasets.

A follow-up on the current PR branch replayed the three Java CWE-89 cases that
the native graph previously missed. All three now produce graph findings after
adding Spring `JdbcTemplate.queryForRowSet` to the native SQL sink model. The
same sink inventory now includes the legacy `queryForLong` and `queryForInt`
methods already covered by the Semgrep rule. The focused replay selected six
`doGet`/`doPost` servlet routes and reported zero skips. This verifies those
three regressions; it is not a fresh full 504-case score. A graph fixture also
checks that concatenated SQL reaches all three methods and that parameterized
calls stay quiet.

The current native Java graph implementation was then replayed over every
OWASP Benchmark v1.2 Java route whose path contains `/sqli-`. It analyzed
1,512 routes across 7,837 call edges and scored against all 504 labeled CWE-89
cases (272 vulnerable, 232 safe): 272 TP, 232 TN, 0 FP, 0 FN, and zero skips.
This is a fresh graph-only result for the full labeled CWE-89 cohort; it does
not measure Semgrep or precision across other CWE classes or repositories.

The native PHP graph pass also had an argument-position gap: `mysqli_query`
places SQL in argument 2, while the adapter checked argument 1, and
`mysqli_multi_query` was absent from its sink list despite being present in
Semgrep. The adapter now checks the SQL argument for these MySQLi calls,
including `mysqli_real_query`, and handles `pg_query` with either one or two
arguments. The Semgrep rule now includes `mysqli_real_query` as well. A
cross-file route fixture proves five dynamic calls are found and a static query
stays quiet; the graph-taint module passed 740 tests and the marked-line
Semgrep fixture passed after the changes.

The current integrated `check_semgrep` wrapper was then run against that
checkout with the pinned Semgrep environment. It returned `checked=True` with
1,201 findings and one reported skip; the earlier full AIR for the same
checkout records that registry `auto` rules were unavailable while the local
catalog completed. The weak-crypto hint produced 15 call-site matches, while
the sensitive-log and JWT-token-in-URL rules produced none. Context review of
the weak-crypto sites included content checksums, deduplication/fingerprinting,
stable identifiers, and legacy HMAC compatibility. That supports keeping this
rule LOW/INFO and phrasing it as a review prompt; it does not establish that
all 15 uses are exploitable security weaknesses.

### SCA and graph regression pass (2026-12-24)

The dependency-lockfile, SCA reachability, and SQL schema/index test modules
passed together (**225 passed**, 4.67 seconds). The named Pipfile, configured
Maven lock plugin, pubspec, Mix, and CocoaPods lock formats already have
declaration, parsing, and consistency coverage in this checkout. The graph
taint, shared-model, return-flow, dataflow-edge, and path-guard suites also
passed (**1,311 passed**, 26.00 seconds). This verifies existing regressions;
it is not a held-out reachability or SQL-injection precision measurement.

### Shared native C/C++ high-traffic taint models (2026-12-20)

The C and C++ SQL injection, command injection, path traversal, and SSRF rules
now reference shared command-line/environment source models. C additionally
shares the libmicrohttpd request-value source; C++ shares Crow URL parameters.
SQL and command rules use shared numeric-conversion sanitizer models. These
eight rules no longer declare source or sanitizer patterns inline. The exact
marked-line fixture replay passed for the positive flows and safe controls
after model expansion (the broader run had 60 passing tests; its only failure
was a rule-ID typo in a new structural assertion, fixed and rerun separately).

### Shared Java, Rust and shell sanitizer/source models (2026-12-20)

Java servlet cookie-loop values are now part of the shared servlet request
model, used by SQL injection and path traversal; Spring request-header values
are shared across the existing models, and command injection reuses one shared
Java environment source. Rust SQL uses its existing shared Axum/Actix extractor
and numeric models, including imported Actix `web::Json` forms. C# command
injection now shares its environment model. Python path containment and shell
quoting, Ruby shell argument escaping, and PHP shell argument escaping are
named shared sanitizer models rather than rule-local patterns. The marked-line
replay and scanner tests passed (60 tests); the separate model-catalog guard
then passed all three tests.

### Shared XSS taint sources and encoders across supported languages (2026-12-20)

All 13 supported-language XSS taint rules now reference shared source and
sanitizer models, including browser URL/document inputs, framework route
parameters, request wrappers, CGI query values, and the languages' existing
HTML encoder/sanitizer patterns. The rule-local source and sanitizer blocks
were removed while retaining their modeled patterns. A structural test covers
all 13 rules. The all-language marked-line replay passed, together with the
model catalog, scanner, and Java branch tests (61 passed).

### Shared archive-member path models (2026-12-20)

Python, JavaScript, Go, and Java archive-slip rules now reference shared
archive-member source and basename-sanitizer models. This preserves the prior
member-name APIs and basename controls while removing duplicated rule-local
definitions. The model catalog guard and marked-line fixtures are pending for
this follow-up. They passed together (four tests total).

### Python Joern cross-file request-to-SQL flows (2026-12-20)

The opt-in Joern scanner's CSV CPG export path now joins reaching-definition
edges across uniquely resolved Python call arguments and models Flask/FastAPI
route parameters plus Django view parameters and `**kwargs`. When multiple
request sources reach the same helper sink, it retains distinct source
locations. Live Joern fixtures cover each framework, an aliased two-file SQL
sink, a bound-parameter control, a reassigned-view-parameter control, and
multiple flows converging on one sink. Cross-file findings remain LOW
confidence hints; this is not held-out precision evidence. Focused Joern and
scanner tests passed (22 tests) at this stage.

### Java Joern cross-file request-to-SQL flows (2026-12-20)

The same bounded CSV CPG path now supports Java servlet request values passed
across files into JDBC, Spring JDBC, JPA, and Hibernate SQL sinks. Java and
Python findings are combined when both languages occur in a repository. Live
Joern fixtures cover an unsafe two-file servlet flow, a bound-parameter
control, mixed Java/Python flows, and explicit CPG node-limit handling.
Cross-file findings remain LOW-confidence hints. The focused Joern/scanner
suite passed 25 tests. The broader deterministic, taint, Java precision,
path-containment and dependency regression suite is being rerun with this
addition.

### JavaScript and TypeScript Joern cross-file request-to-SQL flows (2026-12-20)

The Joern CSV CPG path now models request-property values shaped like Express,
Fastify, and Koa input, follows arguments into a uniquely resolved local
helper, and reports paths reaching SQL-like query text in common database
calls. A method name is used to resolve an imported JavaScript helper only
when the project has one local definition; ambiguous names and external stubs
remain unresolved. The SQL text requirement keeps ordinary placeholder-bound
query calls quiet in the live JavaScript and TypeScript fixtures. A dispatcher
change also ensures Go, Python, Java, JavaScript, and TypeScript adapters can
run together when their languages coexist in a repository. These candidates
remain LOW-confidence hints, not held-out precision evidence. The combined
live Joern/scanner suite passed 29 tests in 57.81 seconds, including the Koa
`ctx.params` route-property case and the Go/JavaScript mixed-dispatch case.

### Ruby Joern cross-file Rails/Sinatra request-to-SQL flows (2026-12-20)

The shared bounded CPG extractor now also models Ruby `params[...]`,
`params.fetch`/`params.permit`, and `request.params[...]` shapes. It follows
values into a uniquely resolved local method and checks Rails-style
`find_by_sql`, `exec_query`, and related SQL sinks. A real Joern fixture
detects interpolated `find_by_sql` text and keeps a placeholder/bind-array
case quiet. Local method-name collisions remain unresolved; this is still
LOW-confidence hint evidence, not held-out precision. The live Joern/scanner
suite passed 30 tests in 89.20 seconds.

Rails request values now also follow unique helper calls into qualified
`Kernel.system`, `Kernel.exec`, `Kernel.spawn`, and `IO.popen` command-string
arguments as CWE-78 candidates. A synthetic CPG control verifies that tainted
data passed as a separate `Kernel.system` argument is not treated as shell
interpolation. The synthetic extraction module passes nine tests; live Ruby
Joern integration remains unverified without the optional toolchain.

### Kotlin Joern cross-file Ktor request-to-SQL flows (2026-12-20)

The shared bounded CPG extractor now models Ktor `call.request.queryParameters`,
request headers, cookies, and `call.parameters` shapes. It follows request
values through a uniquely resolved local helper into common JDBC/Spring-style
SQL text calls. A live two-file fixture detects concatenated query text and
keeps a placeholder-based `queryForObject` call quiet. Multiple nested CPG
source nodes for one line and sink are collapsed to one candidate, preserving
the most specific source expression. These remain LOW-confidence hints; no
held-out precision claim is made. The focused live Kotlin test passed.
The complete Joern/scanner suite passed 31 tests in 166.24 seconds after the
deduplication change.

Ktor request values now also reach a resolved JVM `Runtime.exec` or
`ProcessBuilder` constructor argument through a unique cross-file helper. A
synthetic exported-CPG regression classifies both as CWE-78 and keeps an
unrelated method named `exec` quiet.
The CPG extraction module passes six tests; live Kotlin Joern integration is
not verified here because the optional Joern tools are unavailable.

### PHP Joern cross-file request-to-SQL flows (2026-12-20)

The shared extractor models PHP `$_GET`, `$_POST`, `$_REQUEST`, and
`$_COOKIE` sources plus common request-object accessors. It follows values
through a uniquely resolved local method into PDO/query and common SQL
function sinks. SQL function arguments can occur at either argument index 1
or 2, covering both object methods and procedural query APIs. The live fixture
detects a superglobal value concatenated into a PDO query and keeps a prepared
statement plus bind-array control quiet. The rule remains a LOW-confidence
candidate pending held-out evaluation. The complete focused Joern/scanner
suite passed 32 tests in 152.58 seconds. The broader deterministic, taint,
path-containment, Java precision, Joern, and dependency regression set passed
183 tests in 312.84 seconds.

The PHP adapter now follows request data through local helpers into the
qualified global `system`, `exec`, `shell_exec`, pass-through shell, `popen`, and
`proc_open` functions as CWE-78 candidates. It keeps an unrelated object method
named `system` quiet. The synthetic exported-CPG module passed seven tests;
live PHP Joern integration remains unverified without the optional toolchain.

### C and C++ Joern cross-file request-to-SQL flows (2026-12-20)

Joern's `newc` frontend handles the C and C++ files together. The extractor
models selected libmicrohttpd/Mongoose request lookups and Crow request
properties, then follows values through uniquely resolved local helpers into
raw SQLite, MySQL, PostgreSQL, or generic query/execute call arguments. The
SQL-text keyword check is not required for these raw APIs because their query
argument is itself the sink. A live mixed C/C++ fixture finds both vulnerable
flows and keeps a C prepared-statement plus bind control quiet. These remain
LOW-confidence candidates pending held-out review.

The same bounded extractor also follows C/C++ request data through unique
helpers into qualified global `system` and `popen` sinks as CWE-78 candidates.
A synthetic CPG test excludes an unrelated `system` method and verifies that
request data passed only as `popen`'s mode argument is not treated as the shell
command. The module's complete synthetic extraction suite passes eight tests.
Live C/C++ Joern integration remains unverified here because the optional
toolchain is absent.
The complete focused Joern/scanner suite passed 33 tests in 217.61 seconds.

### C# Joern cross-file ASP.NET request-to-SQL flows (2026-12-20)

The C# frontend now models `Request.Query`, `Request.Form`, headers, and
cookies as request input, follows values through unique local method calls,
and checks common EF/ADO SQL methods including `ExecuteSqlRaw` and
`FromSqlRaw`. A real two-file fixture detects concatenated dynamic SQL and
keeps a format-parameter query quiet. Findings remain LOW-confidence hints
pending held-out evaluation.

The adapter also follows ASP.NET request values through a unique helper into
the second argument of the resolved `System.Diagnostics.Process.Start` API,
classifying that flow as CWE-78. A synthetic exported-CPG regression confirms
the cross-file path and keeps an unrelated method named `Start` quiet. The
focused CPG extraction module passed four tests; live Joern C# integration
remains dependent on the optional Joern toolchain.

### Rust and Swift Joern cross-file request-to-SQL flows (2026-12-20)

The Rust adapter uses Joern's Rust frontend and models Axum/Actix typed
`Query`, `Path`, `Json`, and `Form` handler parameters, following values through
local functions into SQLx/Diesel-style calls. The Swift adapter uses Joern's
Swift frontend and models Vapor request query, parameter, and content access
into Fluent/raw SQL calls. Live two-file fixtures passed for both languages.
Each fixture also sends request data to a bound-parameter query; only the
concatenated/interpolated SQL flow is reported. These flows remain
LOW-confidence candidates; framework coverage and precision need held-out
measurement. Rust fixtures must use a Cargo project layout for Joern to
include module files in the CPG. The complete Joern scanner suite passed 36
tests in 191.06 seconds. The broader deterministic, taint, Java precision,
path-containment, Joern, and dependency regression selection passed 187 tests
in 344.59 seconds. The added Rust/Swift bound-query controls passed separately.

Rust request values now also follow unique helper calls into the first
argument of the resolved `std::process::Command::new` constructor, identifying
request-controlled executable selection as a CWE-78 candidate. An exported-
CPG test distinguishes that standard API from an unrelated custom `new`
method. The synthetic CPG extraction module passed five tests. Live Rust Joern
integration is not verified in this environment because the optional Joern
tools are unavailable.

Vapor request values now also reach qualified `Darwin.system`,
`Darwin.popen`, `Glibc.system`, or `Glibc.popen` command strings through a
unique helper as CWE-78 candidates. A synthetic exported-CPG control keeps an
unrelated `system` method quiet. The synthetic extraction suite passes ten
tests; live Swift Joern integration remains unverified without the optional
toolchain.

### OWASP Java SQL precision after proof-based filtering (2026-12-20)

A fresh Semgrep 1.190.0 single-rule replay on OWASP Benchmark commit
`86d670ff5ef683a73ba81926c7ba69412e77d364` found 227 vulnerable-labeled and
137 safe-labeled CWE-89 cases. The Java constant-branch and helper-return
proofs removed all 137 safe-labeled cases and no vulnerable-labeled cases.
Final case-level counts were 227 TP, 0 FP, 45 FN and 232 TN (100% precision,
83.5% recall) on this same-corpus development replay. Helper-return proofs
keep findings when tainted arguments mutate state used by the returned value,
or when the return depends on unresolved list/map/builder state. The SQL rule
remains a hint; these numbers do not establish held-out repository precision.

### C# ADO.NET SQL command property sink (2026-12-20)

The C# SQL taint rule now treats assignments to `SqlCommand.CommandText` as
sinks, covering commands created first and populated later. A live Semgrep
fixture finds request-derived SQL assigned through a local variable and keeps
request data passed only to `Parameters.AddWithValue` quiet. The complete
deterministic marked-line replay passed (1 test, 73.57 seconds).

### C# Dapper SQL sinks and bound-value precision (2026-12-20)

The C# SQL rule now models Dapper's `Query`, `QueryAsync`, `Execute`,
`ExecuteAsync`, and scalar-query connection methods. A concatenated request
value reaching the first SQL-text argument is detected; a request value passed
as a separate parameter to a literal SQL string stays quiet. Literal-query
exclusions are necessary because Semgrep otherwise treats taint in Dapper's
parameter argument as taint on the whole call expression. The complete
deterministic fixture/catalog module passed (**13 tests**, 40.61 seconds),
including marked-line and safe-control checks.

### Joern subprocess findings in the repository self-scan (2026-12-20)

The current PR-head self-scan reported six Bandit B603 candidates on Joern
parser/export invocations. Each command uses an absolute executable path,
fixed argument-vector construction without a shell, and the bounded scan
timeout. Added narrow Bandit suppressions at those calls and at the subprocess
module import; no dynamic shell execution was introduced. Bandit now reports
no findings in `joern_scanner.py`, and the Joern scanner unit module passed
(19 tests). The self-scan had also reported Semgrep disabled by its CI
environment and a gosec no-output diagnostic; those are separate scan-coverage
limitations and remain visible for follow-up.

### JavaScript/TypeScript cross-file request-to-shell and SSRF flows (2026-12-20)

The bounded Joern JavaScript/TypeScript CPG adapter now follows request query,
parameter, body, header, and cookie values through a uniquely resolved local
helper into Node's `child_process.exec`/`execSync` shell argument, and into
recognized Axios, Fetch, and Node HTTP URL arguments. It reports shell and SSRF
flows as separate LOW-confidence CWE-78 and CWE-918 candidates while retaining
SQL query handling and refusing to label unrelated methods named `exec` or
`get` as sinks. The exported-CPG fixture pairs request-to-shell and
request-to-Axios flows with bound SQL and unrelated method controls. Joern
extraction and scanner tests passed (**31 tests**); Ruff and `git diff --check`
passed. Live Joern integration remains unverified locally because the Joern
executables are not installed.

### Standalone Semgrep tests with shared taint models (2026-12-20)

Two dedicated real-engine checks failed because they passed model references
directly to Semgrep, which only accepts the expanded `pattern-sources` and
`pattern-sanitizers`. Added a small test helper that invokes the production
taint-model compiler for one rule while loading it outside Aletheore's full
package environment. Updated the Go reflected-XSS and C# process-start
command-injection runners to scan the materialized rule. Both jobs' complete
positive, safe-control, and parser-shape tests now pass locally (**7 tests**
total, 4.80 seconds). The helper supports the isolated Semgrep environment's
`ruamel.yaml` package as well as the application's PyYAML dependency.

### Route-aware confidence for Joern cross-file candidates (2026-12-20)

Joern findings now retain their modeled request-source and intermediate CPG
locations and explicitly identify the request-to-sink flow. When the sink is
inside a uniquely mapped route handler or bounded call path from one, its
confidence advances from LOW to MEDIUM and remains an INFO hint. Syntax-only
hits, test-code hits, findings from graph-unreachable modules, and flows
without CWE metadata do not receive this route-aware confidence adjustment.
The focused route/orchestrator and Joern scanner tests passed (**51 tests**);
Ruff and `git diff --check` passed. Live Joern integration remains unavailable
locally because Joern is not installed.

### Python Joern cross-file request-to-command and SSRF flows (2026-12-20)

The Python Joern CPG adapter now reports request-derived values that cross a
uniquely resolved helper into `os.system` or `os.popen` as CWE-78 candidates,
and into recognized `requests`, `httpx`, `aiohttp`, or `urllib` URL arguments
as CWE-918 candidates. It requires a resolved HTTP-client method name, so an
unrelated object method named `get` remains quiet; SQL findings retain CWE-89.
A synthetic exported-CPG regression verifies all three sink classes through a
cross-file helper, along with a bound-SQL control and unrelated `system` and
`get` methods without requiring Joern binaries. The focused extraction and
scanner suites passed (**31 tests**); Ruff and `git diff --check` passed. Live
Joern integration remains unverified locally because Joern is not installed.

### Java Joern cross-file request-to-process execution (2026-12-20)

The Java CSV CPG adapter now distinguishes request-derived values reaching
`java.lang.Runtime.exec`, `java.lang.ProcessBuilder` construction, or its
`command` method from existing SQL sinks and unrelated methods with the same
short name. Findings carry CWE-78 and retain request-source and intermediate
locations in the scanner result. A synthetic CPG fixture verifies a servlet
request value crossing a uniquely resolved helper into `Runtime.exec` while
excluding an unrelated `exec` method. The focused Joern extraction/scanner
suite passed (**23 passed, 17 skipped**); Ruff and `git diff --check` passed.
The live Java Joern integration remains unverified locally because Joern is
not installed.

### Java Joern cross-file request-to-HTTP URL flows (2026-12-20)

The Java CPG adapter now also identifies servlet request values that cross a
uniquely resolved helper and reach `java.net.URL` construction or Spring
`RestTemplate` URL-taking methods. Findings carry CWE-918. The existing Java
synthetic CPG regression now checks both this URL flow and Runtime execution,
while keeping unrelated same-named `exec` and `getForObject` methods quiet.
The local integration uses exported CPG fixtures because Joern binaries are
not installed; this does not establish live Joern behavior or held-out
precision.

### Ruby Joern cross-file request-to-HTTP URL flows (2026-12-20)

The Ruby CPG adapter now checks request-derived values passed to recognized
`Net::HTTP.get`, `Net::HTTP.get_response`, and `URI.open` URL arguments and
reports candidate CWE-918 flows across uniquely resolved helper calls. Full
method names constrain these sinks so unrelated `get` methods remain quiet.
A synthetic CPG regression covers a `params` source through a helper into
`Net::HTTP.get` and an unrelated `get` control. Live Joern behavior and
held-out precision still require validation with Joern and repository runs.

### C# Joern cross-file request-to-HttpClient URL flows (2026-12-20)

The C# CPG adapter now recognizes ASP.NET request values reaching URL-taking
`HttpClient.GetAsync`, `GetStringAsync`, `GetByteArrayAsync`, and
`GetStreamAsync` calls across uniquely resolved helpers. Full method names
limit matches to the framework client APIs, and the synthetic CPG regression
keeps a custom `GetAsync` method quiet. Findings are candidate CWE-918 paths;
live Joern and held-out precision remain to be measured.

### C/C++ socket and stream buffer input to cross-file command sinks (2026-12-20)

The bounded C/C++ CPG model now treats `recv`, `read`, `fgets`, and `fread`
destination buffers as external input alongside the existing HTTP request
APIs. The model taints each API's buffer argument (rather than its byte-count
return value) and a synthetic exported-CPG regression verifies all four source
signatures reaching `system` through a uniquely resolved helper in another
file, while a separate fixed-command sink stays quiet. The focused Joern CPG
extraction suite passed (**11 tests**); Ruff and `git diff --check` passed.
Live Joern integration remains unverified locally because Joern is not
installed.

### DAST CWE metadata for confirmed web/API outcomes (2026-12-20)

The DAST engine now carries CWE metadata for three outcomes with direct
evidence: a disallowed role receiving a successful response (CWE-862), an
arbitrary origin reflected with credentialed browser reads (CWE-942), and a
query probe causing an external redirect (CWE-601). The mappings follow
MITRE's [missing authorization](https://cwe.mitre.org/data/definitions/862.html),
[permissive cross-domain policy](https://cwe.mitre.org/data/definitions/942.html),
and [untrusted URL redirection](https://cwe.mitre.org/data/definitions/601.html)
descriptions. Informational reflection and missing-header observations remain
unclassified because they do not establish those weaknesses. DAST SARIF now
preserves the CWE on both rule metadata and results. All DAST tests passed
(**96 tests**, including local HTTP integration); Ruff and `git diff --check`
passed.

### Kotlin Joern cross-file request-to-Ktor HTTP URL flows (2026-12-20)

The Kotlin CPG adapter now traces Ktor request values reaching recognized
`HttpClient` URL methods (`get`, `post`, `put`, `delete`, and `request`)
through uniquely resolved helpers. The synthetic CPG fixture verifies a
request parameter flowing to `io.ktor.client.request.get`, while ignoring an
unrelated `get` method. These remain candidate CWE-918 findings; live Joern
behavior and held-out precision need separate validation.

### PHP Joern cross-file request-to-cURL/Guzzle URL flows (2026-12-20)

The PHP CPG adapter now traces request values to `curl_init` URL arguments and
Guzzle client URL methods across uniquely resolved helpers. The fixture
verifies a `curl_init` flow and excludes a custom method with the same short
name; Guzzle method and argument positions are explicitly constrained. These
are candidate CWE-918 findings pending validation with live Joern exports and
held-out repositories.

### Rust Joern cross-file request-to-reqwest URL flows (2026-12-20)

The Rust CPG adapter now recognizes request values reaching URL arguments in
`reqwest::get`, blocking client `get`, and the corresponding `post`, `put`,
`delete`, and `request` APIs across uniquely resolved helpers. The synthetic
fixture checks a `reqwest::get` flow and excludes an unrelated same-named
method. Findings carry candidate CWE-918; validation with live Joern and
held-out repositories is still required.

### Swift Joern cross-file request-to-URLSession URL flows (2026-12-20)

The Swift CPG adapter now traces Vapor request values passed to the URL
argument of `URLSession.data(from:)` across a uniquely resolved helper. The
synthetic fixture verifies the framework sink and excludes a custom `data`
method. Findings are candidate CWE-918 paths, pending live Joern and
held-out-repository validation.

### Go Joern cross-function request-to-net/http URLs (2026-12-20)

The Go Joern data-flow query now checks first URL arguments to resolved
`net/http` `Get`, `Head`, `Post`, and `PostForm` calls in addition to its
existing command sinks. The scanner maps these paths to CWE-918, and a mocked
Joern integration test verifies that category and CWE metadata survive
normalization. The local test does not compile or execute the Joern Scala
query; live Joern validation remains necessary.

### C/C++ Joern cross-file request-to-libcurl URL option (2026-12-20)

The C/C++ CPG adapter now recognizes tainted third arguments to
`curl_easy_setopt` only when the call also specifies the URL option. This
avoids treating tainted timeout, TLS, or other option values as SSRF. A
synthetic C++ CPG test follows an HTTP request value through a uniquely
resolved helper into the URL option and confirms that a same-value
timeout-option control stays quiet. Findings carry candidate CWE-918;
live Joern validation remains necessary.

### Python Joern cross-file request-to-file paths (2026-12-20)

The Python CPG adapter now reports request-derived values reaching the path
argument of the built-in `open`, `io.open`, or `os.open` across a uniquely
resolved helper, as candidate CWE-22 findings. A CPG fixture verifies the
cross-file built-in `open` flow and keeps a custom method also named `open`
quiet. This CPG candidate does not prove path normalization or containment;
route reachability can raise it to a medium-confidence hint, and live Joern
validation remains necessary. The combined Joern extraction/scanner, query
shape, shared-model, and Semgrep scanner suite passed (**87 tests**, 311.60
seconds), including the uncapped 1.1 MB source regression.

### Cross-file JavaScript and Java request-to-file paths (2026-12-20)

The JavaScript/TypeScript CPG adapter now recognizes Node `fs` read/write,
stream, and open path arguments only when their resolved full names identify
the standard filesystem API. The Java adapter recognizes NIO file-read APIs,
`Paths.get`/`Path.of`, and file-reader constructors. Synthetic cross-file
fixtures pair each language's framework sink with a same-named custom-method
control. These are candidate CWE-22 flows; they do not prove path containment
and remain subject to route and sanitizer evidence.

### Internal call-graph route reachability (2026-12-20)

Route-to-finding annotation now also consumes Aletheore's own resolved
cross-file call graph, in addition to the bounded AST/import resolver. This
lets resolved edges extend route context to functions that the local
name-based resolver cannot connect. The evidence is explicitly reachability
only: a call edge does not establish that request data is passed to the sink,
so it cannot alone promote a finding to a confirmed flow. The full-repo CLI
scan path supplies the uncapped graph to this annotation step; results remain
available through ordinary scan output and AIR. Focused static-analysis,
Joern-adapter, and CLI tests passed (**81 tests**, 6.57 seconds). The broader
call-edge and graph suites across the supported language extractors also
passed (**727 tests**, 98.79 seconds).
An additional synthetic route fixture verifies the internal graph connects a
typed-receiver call that the local AST resolver leaves unknown, while keeping
the result at reachability context rather than confirmed taint.

### Python path-containment sanitizer model (2026-12-20)

The shared Python path sanitizer now recognizes `os.path.commonpath` checks
over real paths and `Path.resolve().is_relative_to` containment checks, in
addition to the existing framework `safe_join` and `relative_to` forms. This
reduces repeated safe-case alerts without treating normalization alone as
containment. The model compilation and targeted containment tests passed
(**5 tests**, 5.20 seconds). A live Semgrep check could not finish in this
environment: the full wrapper hit its 60-second limit and a scan restricted
to the path rule timed out at 90 seconds, so engine-level precision for these
new patterns remains unverified here.

### SQL schema-index dialect regression check (2026-12-20)

The current index/query correlation fixtures cover the supported MySQL,
MariaDB, PostgreSQL, SQLite, and SQL Server syntax cases, including partial
and filtered indexes, expression indexes, and safe negative controls. The
schema-index and SQL-focused test set passed (**59 tests**, 1.05 seconds).

### Go SCA vulnerable-symbol reachability (2026-12-21)

When a Go advisory includes the Go database's affected import paths and
symbols, SCA now carries those symbols into AIR. Aletheore resolves direct
imported calls in bounded Go source and uses its internal call graph, Go
`main` functions, and mapped HTTP handlers to classify each affected package
as reachable, referenced with unresolved entry-point reachability, or without
a static reference.
Advisory findings are retained in every case. Missing symbol metadata,
partial source coverage, missing graph roots, and platform-specific symbols
remain explicitly unknown or conditional; dynamic reflection, dot imports,
and inter-module call paths beyond Aletheore's resolved graph are not proven.
The regular `scan` CLI reports the Go reachability counts, while per-finding
evidence is stored in AIR. Non-Go ecosystems remain `unknown` pending their
own vulnerable-symbol data and graph adapters. The [Go vulnerability
database schema](https://go.dev/doc/security/vuln/database) documents the
`affected[].ecosystem_specific.imports` path/symbol fields that support this
first adapter. SCA extraction, graph reachability, evidence integration and
CLI tests passed (**144 tests**, 2.64 seconds).

### Conservative Go imported-symbol name handling (2026-12-21)

Go SCA symbol reachability now treats absent calls as `unknown` when an
advisory-affected package was imported without an explicit alias. Go's package
clause name can differ from the final import-path component, and dot imports
also omit the qualifier, so a guessed alias cannot support a reliable absence
claim. Qualified calls that do match still use Aletheore's call graph to
establish reachable or referenced-unresolved status. This changes only the
reachability annotation; package advisories remain visible. The focused SCA
and evidence regression selection passed (11 tests), with Ruff and
`git diff --check` clean. Reflection and function-value dispatch remain outside
the direct-call model.

### npm package-call route reachability (2026-12-21)

For npm SCA findings, the scanner now recognizes direct calls through
JavaScript/TypeScript `import` and literal `require` bindings, including
scoped package names and named-import aliases. Aletheore's call graph then
checks whether those calls are reachable from a uniquely mapped API route
over resolved internal call edges, including across files. Findings use package-call-specific states so this
evidence is not confused with an advisory-listed vulnerable-symbol match;
all package advisories remain in the result. Parse/size skips, missing route
roots, or failed graph extraction leave reachability unknown. Dynamic imports,
computed property dispatch, side-effect-only imports, and indirect uses now
remain `unknown` rather than being counted as no package call. Shadowed
bindings are also kept unknown, and npm aliases remain outside this adapter.
The regular CLI
shows npm package-call counts alongside Go vulnerable-symbol counts.
Focused SCA, CLI, and evidence tests passed (**57 tests**); the broader SCA,
dependency, Go/TypeScript call-edge, route-orchestrator, CLI, and evidence
selection passed (**293 tests**). Ruff and `git diff --check` passed. This
does not establish that a reachable package call invokes the vulnerable
functionality or that package usage analysis is complete.

### Cargo package-call route reachability (2026-12-21)

Cargo findings now also receive package-call reachability from Rust source.
The adapter maps package names to normalized crate identifiers, reads aliases
from the root manifest and literal/glob workspace-member manifests, recognizes
Rust `use` aliases and direct crate-qualified calls, and follows only resolved
Aletheore call edges from uniquely mapped route handlers. It has explicit
source/manifest bounds and records skips; manifest symlinks are not followed,
and workspace paths cannot escape the repository. Indirect crate values and function pointers remain unknown, while
macro calls without a resolved direct call are not treated as proof. Calls
without a unique route mapping stay unknown or unresolved. As with npm, package-call reachability
does not prove that the advisory-vulnerable symbol was called. The normal CLI
reports Cargo counts. Focused SCA, CLI, and evidence tests passed (**63
tests**); the broader SCA, Go/Rust/TypeScript graph, dependency,
route-orchestrator, CLI, and evidence selection passed (**306 tests**).

### PyPI package-call route reachability (2026-12-21)

PyPI advisories now receive package-call reachability when an installed
distribution name and imported module root normalize exactly (hyphens,
underscores, and periods). Direct calls through imported names are associated
with their Python function and checked against Aletheore's resolved route call
graph, including cross-file edges. These annotations are evidence only: they
do not identify an advisory-vulnerable symbol and never suppress an advisory.

Dynamic imports, indirect imported values, local modules that shadow the
matching import root, files skipped by the bounded parser pass, failed graph
extraction, and distributions with differently named import modules remain
`unknown`. A matched import with no direct calls is only reported as
`no_static_package_call` when the route graph is available. The CLI summary
includes PyPI counts. Focused tests cover normalized module roots, named import
aliases across a resolved edge, dynamic imports, local shadowing, and an
unmatched distribution/module name.

### Aletheore-native Python cross-file SQL candidates (2026-12-21)

The internal resolved call graph now also carries a narrow Python
request-to-SQL analysis. It starts from a uniquely mapped Python route handler,
tracks request fields through simple ordered assignments and positional or
keyword arguments on resolved local calls, and checks SQL text arguments in
the reached callee. The reported flow includes the source, call hops, and sink
in `dataflow_paths`. It is an INFO/LOW candidate only; findings are retained
alongside Semgrep/Joern evidence and exact same-location/CWE overlaps are
merged with the dataflow evidence preserved.

The initial model covers request/req args, form, values, JSON/data, Django
GET/POST, and common query/params/body access; SQL sinks are common
`execute`/`query`/`raw` variants with visible SQL keywords. It deliberately
does not claim framework-independent sanitizer or control-flow proof. Numeric
conversions and separately bound query values are quiet controls. Unsupported
language, indirect-call, reassignment, and non-simple alias flows remain
outside this first internal-graph model. Existing Joern and Semgrep passes
remain available for broader patterns; other supported-language adapters are
still outstanding. Ten focused graph-taint tests pass, including nested-scope,
assignment-order, parameter-binding, sanitizer, multi-hop, and AST-size controls.
The combined graph, orchestrator, and evidence selection passed (**143 tests**)
after integration; the focused suite has since added the AST-cap control.

### Cross-engine duplicate sink handling (2026-12-21)

Semgrep already combined overlapping findings from its own rule set, but a
graph-derived Joern candidate could still repeat the same security sink as a
finding from another scanner. The orchestrator now merges only when both
findings name the exact same file and positive line, share a CWE, and exactly
one is a Joern or Aletheore-native cross-file candidate. The other scanner's
row stays primary; the candidate rule ID and its source/hops are retained as
corroborating evidence.
Different lines, CWEs, same-engine hits, and non-security findings remain
separate. Unit and orchestrator tests cover merge behavior, preserved flow
evidence, the distinct-location/CWE boundaries, and retained CLI dataflow
paths.
Ruff and `git diff --check` passed. This does not establish that reachable
package calls invoke vulnerable functionality or that package-use mapping is
complete.

### Aletheore-native JavaScript/TypeScript cross-file SQL candidates (2026-12-21)

- Added a second native graph-taint adapter for JavaScript and TypeScript, integrated into the route-reachability annotation pipeline alongside Python. It uses Aletheore's resolved call edges and emits low-confidence, hint-only candidates with source and call-hop evidence.
- Added route-template parameter seeding in the shared graph-taint layer. Python and JavaScript handlers whose arguments match Flask/FastAPI/Django-style `<name>` or Express-style `:name` route parameters can now carry that input across resolved calls.
- The focused checks cover CommonJS JavaScript and TypeScript, parameterized SQL controls, orchestrator/dataflow integration, and route-parameter flows in Python and JavaScript. The focused graph-taint test module passes 15 tests.
- This is an additional Aletheore-owned analysis signal; Semgrep remains in the pipeline and can corroborate the same sink. It is not a claim of general JavaScript/TypeScript taint coverage: framework-specific sources, sanitizer semantics, callback/async propagation, and broader SQL sink APIs still need held-out validation. Other supported languages still need native adapters.

### Aletheore-native Java cross-file SQL candidates (2026-12-21)

- Added a Java adapter using resolved Aletheore call edges. It seeds Spring/JAX-RS-style request parameters and route-template handler arguments, transfers explicit values through resolved local calls, and recognizes dynamic SQL at common JDBC/JPA sink methods.
- Added positive, parameterized-query control, and route-annotation/dataflow integration tests. The focused graph-taint module passes 18 tests across Python, JavaScript, TypeScript, and Java.
- Java coverage remains bounded to explicit argument transfer and simple local assignments. Field/alias mutation, framework-specific sanitizer models, async/callback paths, and broader SQL API validation remain open. The remaining supported languages also need native adapters.

### Aletheore-native C# cross-file SQL candidates (2026-12-21)

- Added a C# adapter over resolved Aletheore call edges. It seeds route-template and ASP.NET binding-attribute parameters, transfers explicit values through local calls, and checks dynamic raw SQL API arguments.
- Positive flow, raw SQL parameter control, and orchestrator/dataflow integration tests cover the adapter. Graph-taint tests pass for Python, JavaScript, TypeScript, Java, and C#.
- C# handling remains limited to explicit parameters and simple local assignments. `SqlCommand` property/constructor-based execution, alias/field mutation, broad framework source/sanitizer semantics, and held-out validation remain open. Other supported languages still need native adapters.

### Aletheore-native Go cross-file SQL candidates (2026-12-21)

- Added a Go adapter using Aletheore's resolved package and method call edges, complementing the existing Go deep-analysis path. It seeds route-template parameters and common net/http/Gin/Echo/Fiber request-value patterns, then follows explicit argument transfers into SQL calls.
- Supports `database/sql` query/exec/prepare forms including context variants, and GORM-style `Raw`. Tests cover cross-file route input, context-query argument position, a bound-parameter control, and CLI dataflow integration. The combined graph-taint and orchestrator selection passes 60 tests.
- Go coverage remains bounded to direct argument and simple assignment flow; receiver/field aliases, broader framework sources/sanitizers, and held-out precision are open. Native adapters for the remaining supported languages are still required.

### Aletheore-native PHP cross-file SQL candidates (2026-12-21)

- Added PHP graph taint over resolved function and method edges. It recognizes request superglobals and request-object input patterns, seeds route-template handler arguments, and follows explicit PHP variable arguments into SQL query APIs.
- Positive route-to-query, prepared-query control, and CLI dataflow integration tests were added. The PHP target lookup accounts for the extractor's unqualified method callee names while requiring a unique same-file definition.
- This adapter does not yet model framework-specific request wrappers, query builders, aliases, prepared-statement execution sequences, or broad sanitizer behavior. The remaining supported languages and held-out validation remain outstanding.

### Aletheore-native Ruby cross-file SQL candidates (2026-12-21)

- Added Ruby graph taint over resolved method/function edges. It seeds route-template handler arguments, recognizes common Rails request parameter access, and follows explicit arguments into common dynamic SQL APIs.
- Tests cover a route-to-query flow, a bound-query control, and CLI dataflow integration. The graph-taint, orchestrator, and Ruby call-edge selection passes 77 tests.
- Ruby source and SQL API models remain incomplete for custom request wrappers, ActiveRecord query-builder chains, aliases, and sanitizer semantics. Remaining supported languages and held-out precision validation are still outstanding.

### Aletheore-native Rust cross-file SQL candidates (2026-12-21)

- Added a Rust adapter over resolved module/impl call edges. It seeds route-template handler arguments and tracks explicit values into SQL query calls, including formatted SQL string arguments.
- Tests cover cross-module flow, an impl method used as a route handler, a bound-query control, and orchestrator dataflow. The graph-taint, orchestrator, and Rust call-edge selection passes 76 tests.
- Rust macro-driven SQL APIs, trait-object dispatch, aliases/field flow, framework-specific request extractors, and sanitizer semantics remain incomplete. C/C++, Kotlin, and Swift native adapters and held-out precision validation are outstanding.

### Aletheore-native Kotlin cross-file SQL candidates (2026-12-21)

- Added Kotlin graph taint over resolved class/object method edges. It seeds route-template arguments and common Ktor/Spring/Android request sources, then transfers explicit arguments into common database SQL calls.
- Tests cover a cross-file dynamic SQL flow, Android raw-query parameter control, and orchestrator dataflow. The graph-taint, orchestrator, and Kotlin call-edge selection passes 93 tests.
- Kotlin custom framework wrappers, alias/field flow, database-specific parameterization semantics, and held-out precision remain open. C/C++, Swift, and the remaining backlog items still need work.

### Aletheore-native Swift cross-file SQL candidates (2026-12-21)

- Added Swift graph taint using resolved labeled-call edges. It seeds route-template and annotated handler arguments, tracks direct argument flow across files, and recognizes common SQL execution/query methods.
- Tests cover route-to-query flow, a bound-argument control, and CLI dataflow integration. The graph-taint, orchestrator, and Swift call-edge selection passes 93 tests.
- Swift source/sink models remain incomplete for framework wrappers, closure/async propagation, SQL builder APIs, aliases, and sanitizers. C/C++ and held-out precision validation remain open.

### Aletheore-native C/C++ graph-backed buffer candidates (2026-12-21)

- Added a C/C++ adapter for the explicitly identified memory-safety gap. It seeds argv and common environment, file, and socket input APIs, including APIs that fill caller-provided buffers, then follows Aletheore's resolved named-function edges into unbounded copy and formatting sinks.
- Covers unbounded string copying, concatenation, and formatting, plus direct memory copying and input APIs. `snprintf` is a quiet bounded control. The analysis runs in CLI scans without requiring web routes and emits source/hops/sink dataflow evidence.
- C/C++ graph-memory, graph-taint, orchestrator, and resolver tests pass 92 cases. This is a conservative candidate check, not a proof of buffer size or memory safety; pointer aliasing, C++ object/string semantics, bounded-size errors, and held-out precision remain open.

### Aletheore-native C/C++ cross-file SQL candidates (2026-12-21)

- Extended the native C/C++ graph pass to follow external input over resolved calls into SQL-text arguments for SQLite, MySQL, PostgreSQL, and ODBC APIs. Shared source models include external reads plus libmicrohttpd/Mongoose request accessors and Crow URL parameters/body/headers. The pass tracks tainted writes through `sprintf`/`snprintf` and related format/string builders, while respecting a later formatted overwrite of the query buffer. Findings carry CWE-89 and source/call-hop/sink evidence into CLI `dataflow_paths`.
- The matcher checks the query-text argument only; a fixed prepared statement with tainted values passed separately to a bind API remains quiet. C and C++ request-to-SQL positives, built-query positives, prepared-value and overwrite negatives, and CLI mapping tests pass. The graph-taint, orchestrator, and shared-model selection passed **227 tests**, and Ruff plus `git diff --check` passed.
- This is a bounded direct-argument candidate model. Native graph taint now follows a direct function-local field assignment and read in the same function (for example, `state.query = value` followed by `sqlite3_exec(..., state.query, ...)`) across C and C++ as well as the other supported language adapters. Cross-function object state, query-builder semantics, general pointer/object aliases, and broad parameterization flows remain unmodeled; held-out precision validation is also still outstanding.

### Shared source and sanitizer models (2026-12-21)

- Added a `runtime_models` section to the existing `taint_models.yaml`; the Semgrep rule materializer and native graph propagation now read source/sanitizer definitions from the same registry file. `graph_taint_models.py` is the runtime accessor, preserving the existing `taint_models.py` materializer and its tests.
- The shared registry has common and framework-specific entries for Python (Flask, Django, FastAPI, Starlette), JavaScript/TypeScript (Express, Koa, Fastify, Next.js, Hono, Lambda), Java (Spring, Servlet, JAX-RS), C# (ASP.NET), Go (net/http, Gin, Echo, Fiber), PHP (Laravel), Ruby (Rails, Sinatra), Rust (Axum, Actix), Kotlin (Ktor, Spring, Android), Swift (Vapor, Kitura), and C/C++ input APIs. Numeric sanitizer recognition is centralized for Python, JavaScript/TypeScript, Java, C#, and Go with receiver checks where needed.
- Existing Semgrep model tests plus graph registry, graph-taint, and orchestrator coverage pass **110 tests**. This centralization makes model updates consistent but does not prove framework completeness or held-out precision; additional source/sanitizer models and flow semantics remain open.

### FastAPI handler parameter sources in native graph taint (2026-12-21)

- The Aletheore-native Python graph pass now seeds handler arguments explicitly declared with FastAPI `Query`, `Path`, `Header`, `Cookie`, `Body`, `Form`, or `File` models. It propagates those names over resolved call edges into cross-file SQL sinks and retains source and hop evidence.
- A paired positive and negative integration test verifies a `Query(...)` parameter is followed to a cross-file SQL sink while an ordinary unmarked handler parameter stays quiet. The graph-taint, shared-model, Semgrep materializer, and orchestrator tests passed **112 tests**; Ruff and `git diff --check` passed.
- This is explicit FastAPI declaration coverage. Plain typed parameters and inferred request-derived values are intentionally not treated as sources without framework metadata or a recognized declaration.

### Deterministic scan comparison isolates live registry lookups (2026-12-21)

The broad static-analysis/Joern/SCA/graph-taint/evidence selection completed with
279 passed, 17 skipped, and one failure in the overlapped-versus-sequential
evidence test. The differing field was the expected network audit: one run
performed a live PyPI lifecycle lookup while the other did not. The test helper
now stubs lifecycle registry status, keeping this orchestration comparison
offline and deterministic without changing production scanner behavior. The
reproduced determinism test, hosted opt-out test, and dependency lifecycle suite
pass together (**8 passed**), as do Ruff and `git diff --check`. The full broad
static-analysis, graph-taint, Joern, SCA-reachability, and evidence selection
was rerun after the change and passed (**280 passed, 17 skipped in 201.29
seconds**).

### Node-SAML response correlation setting (2026-12-21)

Added a JavaScript/TypeScript SAML configuration hint for an explicit
`validateInResponseTo: "never"`. Node-SAML documents that this skips matching
responses to generated requests, allowing unsolicited or replayed responses
until other validation or expiry rejects them. The rule deliberately ignores
`"ifPresent"`, `"always"`, and boolean lookalikes; IdP-initiated flows can
require different policy, so the finding stays LOW-confidence and hint-only.
Positive and safe-control fixtures cover JavaScript and TypeScript. The full
marked-line Semgrep catalog, shared Semgrep model tests, and graph-model tests
pass (**43 passed**); Ruff and `git diff --check` pass. The catalog is now 467
rules. This adds one Node-SAML configuration pattern, not comprehensive SAML
coverage across protocols, libraries, or supported languages.

### Spring Security lambda clickjacking control (2026-12-21)

The clickjacking rule now catches Spring Security's lambda API form
`frameOptions(frameOptions -> frameOptions.disable())` in addition to the
older no-argument form and explicit weak header values. A safe `mode(SAMEORIGIN)`
control was added alongside the disabled lambda fixture. Spring documents that
frame options are enabled by default and that the lambda `disable()` method
removes this response header ([Spring Security headers reference](https://docs.spring.io/spring-security/reference/servlet/exploits/headers.html)).
The full marked-line catalog, model materializer, and graph-model suite passed
**43 tests**; Ruff and `git diff --check` passed. This is a targeted Spring
configuration pattern, not an audit of final response headers or all proxy and
framework defaults.

### TOCTOU path check hints for JavaScript/TypeScript and Java (2026-12-21)

Added native Semgrep rules for `fs.existsSync(path)` followed by a same-path
read/open and `Files.exists(path)` followed by selected same-path Java NIO
reads/opens. Each rule has a positive fixture and controls for a different
path and direct reads; JavaScript and TypeScript controls cover both accepted
and rejected paths. This extends the existing Python, Go, C, and C++ checks;
TOCTOU coverage remains partial across supported languages and does not prove
that a race is exploitable. The full marked-line catalog, shared-model tests,
and graph-model tests passed **43 tests**. Ruff and `git diff --check` passed;
the catalog now contains 469 rules.

### TOCTOU path check hints across six more languages (2026-12-21)

Added paired positive and safe-control fixtures for PHP, Ruby, C#, Rust,
Kotlin, and Swift. These checks look for a same-path file existence test
followed by selected read/open APIs in the guarded block. They remain
LOW-confidence INFO hints: syntax matching cannot establish attacker control,
the exact race window, filesystem semantics, or exploitability, and framework
or API variants outside these patterns remain uncovered. The catalog now has
475 rules. The complete marked-line Semgrep catalog plus shared taint and graph
model tests passed (**43 passed**); Ruff and `git diff --check` passed.

### Aletheore-native cross-file Python SSRF candidates (2026-12-21)

The Python route graph now follows request-derived URL values over resolved
cross-file calls into common `requests`, `httpx`, `aiohttp`, and `urllib`
outbound HTTP APIs. Findings retain source, resolved call-hop, sink and CWE-918
evidence and appear in the static-analysis dataflow paths as
`request-input-to-ssrf`. Positive, fixed-destination negative, and integration
tests pass as part of the graph-taint, model, and orchestrator selection
(**111 passed**); Ruff and `git diff --check` pass. This remains a LOW-confidence
candidate: the pass does not model destination allowlists, redirects, DNS/IP
resolution, aliases, or every HTTP client, so it cannot establish exploitability.

### Aletheore-native cross-file JavaScript and TypeScript SSRF candidates (2026-12-21)

Extended the same route and resolved-call analysis to JavaScript and TypeScript
outbound `fetch`, Axios, and Node HTTP(S) method calls. Tainted request URLs
produce CWE-918 candidates with the call path and `request-input-to-ssrf`
dataflow category; fixed URL values stay quiet. The positive JavaScript and
negative TypeScript cases, integration coverage, Python graph tests, model
tests, and orchestrator tests pass (**114 passed**). Ruff and `git diff
--check` pass. Framework aliases, redirects, DNS/IP resolution, URL objects,
and other clients remain outside this bounded analysis.

### Aletheore-native cross-file Java SSRF candidates (2026-12-21)

Extended the Java route graph to follow route-parameter values over resolved
calls into Spring `RestTemplate` URL methods and common `.uri(...)` builders.
Candidate findings include CWE-918 and preserve the source, call hops and sink;
fixed destinations stay quiet. Java positive and safe-control cases pass with
the graph-taint, shared-model, and orchestrator selection (**116 passed**).
Ruff and `git diff --check` pass. This bounded hint does not model redirects,
DNS/IP resolution, destination allowlists, or all Java HTTP clients.

### Aletheore-native cross-file Go SSRF candidates (2026-12-21)

Go route-parameter values now flow across resolved calls into `net/http`
`Get`, `Post`, `PostForm`, `NewRequest`, and `NewRequestWithContext` URL
arguments. Findings carry CWE-918 and are exported as
`request-input-to-ssrf` dataflow paths. Positive and fixed-URL Go cases pass
with the Python, JavaScript/TypeScript, Java, graph-model, and orchestrator
selection (**118 passed**); Ruff and `git diff --check` pass. This does not
follow `http.Client.Do` request objects or validate redirect, DNS, IP, or
allowlist behavior.

### Aletheore-native cross-file SSRF candidates in C#, PHP, Ruby, Rust, Kotlin, and Swift (2026-12-21)

Extended the bounded route graph for C# `HttpClient` URL methods, PHP URL-capable
file APIs and cURL initialization, Ruby `URI.open` and `Net::HTTP` calls, Rust
reqwest/client URL methods, Kotlin client GET/POST/PUT/PATCH/DELETE calls, and
Swift `URLSession` data/download/upload/bytes calls. Each language has a
route-parameter-to-helper positive case and a fixed-destination safe control.
These findings remain LOW-confidence CWE-918 candidates and retain resolved
source/call/sink evidence in the shared `request-input-to-ssrf` CLI dataflow
category. The expanded graph, model, and orchestrator selection passed **130
tests**; Ruff and `git diff --check` passed. These patterns do not establish
that destinations resolve to external or sensitive networks, and do not model
redirects, DNS rebinding, allowlists, or every client API.

### Aletheore-native cross-file C and C++ SSRF URL candidates (2026-12-21)

The C/C++ graph pass now follows external values through resolved calls into
libcurl `curl_easy_setopt` URL settings and supported CPR HTTP URL
methods. C and C++ positives use environment input and cross-file helpers; a
fixed libcurl URL remains quiet. Findings carry CWE-918 and the scanner exports
their source, call hops, and sink under `request-input-to-ssrf`. The complete
native graph-taint, model, and orchestrator selection passed **133 tests**;
Ruff and `git diff --check` passed. This detects configured URL candidates,
not whether the handle is eventually performed or the destination is
reachable, so results remain LOW-confidence hints.

### Route-reachable native taint confidence promotion (2026-12-21)

When a native Aletheore graph candidate has request-input-to-sink evidence and
its sink is on a uniquely resolved route or route call path, it now promotes
from LOW/INFO hint to MEDIUM and appears in the existing tier counts. Same-sink
Semgrep findings retain the native graph source/hops in corroborating evidence,
so that combined result can receive the same promotion. HIGH remains reserved
for confirmed flows; route reachability does not remove the bounded-alias and
sanitizer limitations. Unit, Python graph integration, and dataflow integration
tests pass (**3 passed**).

### Aletheore-native cross-file command injection candidates in Python and JavaScript/TypeScript (2026-12-21)

The route graph now follows request-derived handler values across resolved calls
into Python `os.system`/`os.popen` and `subprocess` APIs with `shell=True`, and
Node `child_process.exec`/`execSync` and shell-enabled `spawn` calls. Findings
include CWE-78, source-to-sink hops, and the `request-input-to-command-injection`
CLI dataflow category. Safe controls cover Python argument-array subprocess,
Python `shlex.quote`, and Node `execFile` usage. These remain bounded LOW/INFO
graph candidates unless route evidence promotes them; aliases and framework
specific command wrappers are not fully modeled. The focused positive,
safe-control, and CLI dataflow tests passed (**6 passed**); Ruff and
`git diff --check` passed.

### Aletheore-native Rust shell-command flow (2026-12-21)

The Rust route graph now follows a route parameter across a resolved module
call into tainted arguments on `std::process::Command` only when the same
statement explicitly launches a recognized shell and supplies `-c`, `/c`, or
`-Command`. Direct execution with an argument vector stays quiet. Findings
carry CWE-78 and export source, call hops, sink, and the same
`request-input-to-command-injection` CLI category used by Python and
JavaScript/TypeScript. Positive, safe-control, and CLI-path tests passed
(**3 passed**); Ruff and `git diff --check` passed. Shell aliases, builder
chains split across statements, and nonstandard process wrappers are not
modeled.

### Aletheore-native Go shell-command flow (2026-12-21)

The Go route graph now follows handler parameters across resolved package
calls into `os/exec.Command` and `CommandContext` when the executable and shell
mode are explicit (`sh`/`bash`/`zsh`/`cmd`/`powershell` with `-c`, `/c`, or
`-Command`). Direct execution of a fixed program with a tainted argument
remains quiet. Findings carry CWE-78 and export under
`request-input-to-command-injection`. Positive, direct-argument safe-control,
and CLI integration tests passed (**3 passed**); Ruff and `git diff --check`
passed. Aliased exec packages and nonstandard shell wrappers are not modeled.

### Aletheore-native Ruby shell-command flow (2026-12-21)

The Ruby route graph now follows handler parameters through resolved calls
into bare Kernel `system`/`exec` and `IO.popen` command strings. It reads the
first command argument only, so `system("tool", value)` stays quiet; direct
`Shellwords.escape` and `Shellwords.shellescape` wrappers suppress modeled
taint. Findings carry CWE-78 and map to
`request-input-to-command-injection`. Positive, safe argument, escaped value,
and CLI integration tests passed (**4 passed**); Ruff and
`git diff --check` passed. Backtick commands, wrapper aliases, and complex
shellword construction remain outside this pass.

### Aletheore-native Java shell-command flow (2026-12-21)

The Java route graph now follows request values through resolved calls into
`ProcessBuilder("sh", "-c", value).start()` and
`Runtime.getRuntime().exec("sh -c " + value)`. It requires an explicit shell
and shell execution flag in the invocation, so direct `ProcessBuilder`
argument execution stays quiet. Findings carry CWE-78 and use the shared
`request-input-to-command-injection` CLI path category. The two positive cases,
safe process-argument control, and CLI integration passed (**4 passed**);
Ruff and `git diff --check` passed. Builder objects assigned in an earlier
statement and nonstandard shell wrappers remain outside this bounded pass.

### Aletheore-native C# shell-command flow (2026-12-21)

The C# route graph now follows request parameters through resolved calls into
`Process.Start("cmd.exe", "/c " + value)` and the equivalent PowerShell
`-Command` form. It requires a literal shell executable and shell-mode flag;
direct `Process.Start("tool.exe", value)` stays quiet. Findings carry CWE-78
and export under `request-input-to-command-injection`. Positive, safe-control,
and CLI integration tests passed (**3 passed**); Ruff and `git diff --check`
passed. `ProcessStartInfo` objects assembled or configured separately are not
yet linked to their eventual `Process.Start` call.

### Aletheore-native PHP shell-command flow (2026-12-21)

The PHP route graph now follows request parameters into `system`, `exec`,
`shell_exec`, pass-through shell, `popen`, and `proc_open` command strings. It checks
the command argument rather than separate program arguments and suppresses
modeled `escapeshellarg`/`escapeshellcmd` wrappers. Findings carry CWE-78 and
export under `request-input-to-command-injection`. Positive, separate-argument
and escaped controls, plus CLI integration passed (**4 passed**); Ruff and
`git diff --check` passed. Backticks and custom command wrappers remain
outside the graph pass.

### Aletheore-native Kotlin shell-command flow (2026-12-21)

The Kotlin route graph follows request parameters through resolved calls into
`ProcessBuilder("sh", "-c", value).start()` and matching explicit
`Runtime.exec` shell forms. Direct `ProcessBuilder("tool", value)` execution
stays quiet. Findings carry CWE-78 and map to
`request-input-to-command-injection`. Positive, safe-control, and CLI
integration tests passed (**3 passed**); Ruff and `git diff --check` passed.
Builders stored for later use and shell aliases remain unmodeled.

### Aletheore-native Swift shell-command flow (2026-12-21)

The Swift route graph follows request parameters through resolved calls into
the shell-invoking `system` and `popen` APIs. A fixed command remains quiet.
Findings carry CWE-78 and map to `request-input-to-command-injection`.
Positive, fixed-command safe-control, and CLI integration tests passed
(**3 passed**); Ruff and `git diff --check` passed. Swift `Process` objects
configured through separate property assignments and wrappers are not linked
to their eventual `run()` call by this pass.

### Aletheore-native C and C++ shell-command flow (2026-12-21)

The C/C++ graph pass follows external values through resolved calls into
`system` and `popen`. It exports CWE-78 with source and call-hop evidence under
`external-input-to-command-injection`; fixed shell commands stay quiet. C and
C++ positives, a safe control, and CLI dataflow mapping passed (**4 passed**);
Ruff and `git diff --check` passed. The source is external process input such
as environment values, not a mapped HTTP route, and this does not follow
custom shell wrappers or prove every input is attacker-controlled.

### Aletheore-native Python cross-file path traversal candidate (2026-12-21)

The native Python route graph now follows request-derived values across a
resolved file boundary into built-in `open` and common `pathlib` file
operations. Findings carry CWE-22 plus source and call-hop evidence and map to
the CLI `request-input-to-path-traversal` dataflow category. Cross-file
`safe_join` and `secure_filename` assignments suppress the modeled flow. The
sanitizer names come from the shared runtime taint registry, which is also
used alongside the Semgrep model materializer. Positive, safe-control, and
CLI integration tests and shared models passed with the graph-taint suite
(**201 passed** after the later language expansions); Ruff and
`git diff --check` passed. The shared runtime registry now models Python's
branch-sensitive `is_relative_to` and `commonpath` guard primitives. A
`relative_to` guard must check a resolved candidate and the sink must use that
same resolved path. A `commonpath` guard must use canonicalized paths and the
sink must use the checked canonical candidate; raw or unresolved checks and
checking one path before opening another remain findings. General aliases,
custom wrappers, complex normalization, and complete TOCTOU proofs remain
outside the model, so findings stay low-confidence hints.

### Aletheore-native JavaScript and TypeScript cross-file path candidates (2026-12-21)

The native JavaScript/TypeScript route graph now follows request-derived
values over resolved call edges into common Node filesystem read, write,
metadata, and directory APIs. Findings carry CWE-22 and map to the CLI
`request-input-to-path-traversal` dataflow category. Assignments through
`path.basename` use the shared sanitizer registry; `path.join` and
`path.resolve` alone do not suppress taint because neither proves containment.
JavaScript and TypeScript positives, the basename safe control, CLI dataflow,
shared taint models, and the existing graph suite passed (**146 passed**);
Ruff, YAML parsing, and `git diff --check` passed. The model does not yet
resolve filesystem aliases or prove containment through custom helpers, and
the path analysis remains a low-confidence candidate.

### Aletheore-native Java cross-file path candidate (2026-12-21)

The native Java route graph now follows route parameters through resolved
cross-file calls into `java.nio.file.Files` read, write, metadata, and delete
operations. It emits CWE-22 and maps the source and sink to CLI
`request-input-to-path-traversal` dataflow. A value assigned from
`Path.getFileName()` is removed from path taint using the shared sanitizer
registry. Cross-file positive, safe-control, and CLI integration tests passed
with the graph and shared-model suites (**149 passed**); Ruff, YAML parsing,
and `git diff --check` passed. This pass does not prove containment through
custom path helpers or link constructor-based `File`/stream sinks; it remains
a low-confidence candidate.

### Aletheore-native Ruby cross-file path candidate (2026-12-21)

The native Ruby route graph now follows route parameters through resolved
cross-file calls into common `File` and `Pathname` read, write, and metadata
operations. Findings carry CWE-22 and map to CLI
`request-input-to-path-traversal`. Assignments through `File.basename` use the
shared sanitizer registry. Positive, safe-control, and CLI integration cases
passed with the graph and shared-model suites (**155 passed**); Ruff, YAML
parsing, and `git diff --check` passed. This pass does not track path aliases
or custom containment wrappers and remains a low-confidence candidate.

### Aletheore-native Go cross-file path candidate (2026-12-21)

The native Go route graph now follows route parameters through resolved calls
into common `os` and `io/ioutil` path-taking APIs, including reads, writes,
metadata, and deletion. Findings carry CWE-22 and map to CLI
`request-input-to-path-traversal`. Assignments through `filepath.Base` use the
shared sanitizer registry. Go positive, safe-control, and CLI integration
cases passed with the graph and shared-model suites (**152 passed**); Ruff,
YAML parsing, and `git diff --check` passed. Path aliases and custom
containment helpers remain unmodeled, so the result remains a candidate.

### Aletheore-native PHP cross-file path candidate (2026-12-21)

The native PHP route graph follows route parameters through resolved calls
into local path-taking operations such as `unlink`, `mkdir`, `rename`,
`copy`, `chmod`, and filesystem metadata checks. URL-aware functions such as
`file_get_contents` remain handled by the existing URL candidate pass to
avoid conflating local paths and remote destinations. Findings carry CWE-22
and map to CLI `request-input-to-path-traversal`. `basename` assignments use
the shared sanitizer registry. Positive, safe-control, and CLI integration
tests passed with the graph and shared-model suites (**158 passed**); Ruff,
YAML parsing, and `git diff --check` passed. Alias and custom containment
tracking remain incomplete, so findings stay low-confidence candidates.

### Aletheore-native Rust cross-file path candidate (2026-12-21)

The native Rust route graph follows route parameters through resolved calls
into common `std::fs` and `File` path-taking APIs for reads, writes, metadata,
and deletion. Findings carry CWE-22 and map to CLI
`request-input-to-path-traversal`. Assignments through `Path::file_name` use
the shared sanitizer registry. Positive, safe-control, and CLI integration
tests passed with the graph and shared-model suites (**161 passed**); Ruff,
YAML parsing, and `git diff --check` passed. Complex `PathBuf` transformations,
aliases, and custom containment wrappers remain outside this pass; findings
stay low-confidence candidates.

### Aletheore-native Kotlin cross-file path candidate (2026-12-21)

The native Kotlin route graph follows request-derived values through resolved
cross-file calls into Java NIO `Files` and Kotlin `File` read, write, delete,
and metadata methods. Findings carry CWE-22 and map to CLI
`request-input-to-path-traversal`. Values assigned from `File.name` use the
shared sanitizer registry. Positive, safe-control, and CLI integration tests
passed with the graph and shared-model suites (**164 passed**); Ruff, YAML
parsing, and `git diff --check` passed. Aliases, custom path wrappers, and
more complex NIO containment checks remain unmodeled, so findings stay
low-confidence candidates.

### Aletheore-native C and C++ external-input path candidates (2026-12-21)

The bounded C/C++ graph pass now follows process and buffer input through
resolved calls into common local file APIs (`fopen`, `open`, `unlink`,
`rename`, `stat`, and related calls). Findings carry CWE-22 and export to CLI
`external-input-to-path-traversal`, reflecting the modeled external input
source rather than an HTTP route. C and C++ positives plus C CLI dataflow
integration passed with the graph and shared-model suites (**172 passed**);
Ruff, YAML parsing, and `git diff --check` passed. This pass does not model
`std::filesystem` object construction, stream constructors, aliases, or path
containment checks; findings remain candidates.

### Aletheore-native Swift cross-file path candidate (2026-12-21)

The native Swift route graph follows request-derived values through resolved
cross-file calls into `FileManager` read, write, delete, and metadata APIs.
Findings carry CWE-22 and map to CLI
`request-input-to-path-traversal`. Values assigned from
`URL.lastPathComponent` use the shared sanitizer registry. Positive,
safe-control, and CLI integration tests passed with the graph and shared-model
suites (**167 passed**); Ruff, YAML parsing, and `git diff --check` passed.
Foundation wrappers and aliases remain unmodeled; findings stay
low-confidence candidates.

### Aletheore-native C# cross-file path candidate (2026-12-21)

The native C# route graph follows route parameters through resolved calls into
`File` and `Directory` read, write, delete, and metadata APIs. Findings carry
CWE-22 and map to CLI `request-input-to-path-traversal`. Assignments through
`Path.GetFileName` use the shared sanitizer registry. Positive, safe-control,
and CLI integration tests passed with the graph and shared-model suites
(**170 passed**); Ruff, YAML parsing, and `git diff --check` passed. This
does not yet link `FileStream`/`FileInfo` constructors or custom containment
wrappers, so findings remain low-confidence candidates.

### C++ SQL external-input model expansion (2026-12-21)

The shared C++ source registry now models command-line and environment input,
socket and descriptor reads, C stdio buffer reads, and `std::getline` / stream
line input. The SQL taint rule consumes this shared model, so input read into a
buffer can be followed into SQL text sinks. Aletheore's C/C++ graph-memory pass
also follows both `std::getline` and `std::cin.getline` input across a resolved
call edge to a SQL text sink, contributing native CLI dataflow evidence
alongside Semgrep. Added Semgrep fixtures for both input styles and graph tests
for both cross-file flows. Also corrected a C SQL fixture marker that pointed
at the preceding comment instead of the `snprintf` finding. The full
deterministic Semgrep fixture matcher, shared model checks, and graph-taint
suite passed (**164 passed**). Held-out precision has not been established by
this development-corpus change. The shared runtime registry was then aligned
with all three line-input forms and direct registry plus graph regressions
passed (**24 passed**); Ruff passed.

### Aletheore-native JavaScript/TypeScript cross-file reflected and DOM XSS (2026-12-21)

The native JS/TS graph follows request-derived values across resolved helper
calls into Express `res.send`, and browser URL input into `innerHTML`,
`outerHTML`, `dangerouslySetInnerHTML` property assignments, `document.write`,
and `insertAdjacentHTML`. It emits CWE-79 and the CLI `request-input-to-xss`
flow category, including browser flows in client-only projects without server
routes. HTML taint has its own sanitizer state: `DOMPurify.sanitize`
suppresses an HTML candidate without erasing taint for another sink class such
as SQL; `res.json` stays quiet. Positive, sanitizer, JSON-response,
cross-class sanitizer, and CLI dataflow tests passed with the complete
graph-taint and graph-model suites (**207 passed**); Ruff and
`git diff --check` passed. Framework-specific source/sink models beyond these
Express and browser DOM patterns remain to be added and validated.

### Aletheore-native Go cross-file raw HTML flow (2026-12-21)

The Go route graph now follows request-derived values across resolved package
calls into `template.HTML`, where the standard `html/template` autoescaping is
explicitly bypassed. It emits CWE-79 and maps to CLI `request-input-to-xss`.
`template.HTMLEscapeString` and `html.EscapeString` are modeled as HTML-only
sanitizers, so they suppress the raw-HTML candidate without clearing taint for
SQL or other sinks. Positive, escaped controls, cross-class taint, and CLI
dataflow checks passed with the complete deterministic Semgrep fixture,
shared-model, and graph suites (**218 passed**). Ruff and `git diff --check`
passed. Import aliases and other Go HTML output APIs remain outside this
model.

### Aletheore-native Java cross-file servlet XSS (2026-12-21)

The Java route graph now follows request-derived values across resolved helper
calls into raw servlet `PrintWriter` sinks (`write`, `print`, `append`,
`printf`, and `format` where an HTML format literal is present). It emits
CWE-79 and maps to CLI `request-input-to-xss`. The shared Java HTML encoder
registry recognizes OWASP Encoder, Spring `HtmlUtils`, Apache Commons Text,
and ESAPI encoders. Sanitizer state is HTML-specific, so encoded output does
not erase SQL taint. Positive writer and format cases, encoder controls,
cross-class taint, CLI mapping, and the complete deterministic Semgrep,
shared-model, and graph suites passed (**224 passed**). Ruff and
`git diff --check` passed. This models servlet response writers; template
engines and frameworks with implicit response encoding need separate models.

### Aletheore-native C# cross-file raw HTML flow (2026-12-21)

The C# route graph now follows request-derived values across resolved calls
into Razor `Html.Raw`, `HtmlString` construction, and ASP.NET
`HttpResponse.Write`, producing CWE-79 and
CLI `request-input-to-xss`. The shared C# HTML sanitizer registry recognizes
`WebUtility.HtmlEncode`, `HttpUtility.HtmlEncode`, and the default
`HtmlEncoder.Encode`. HTML encoding suppresses the XSS candidate without
clearing SQL taint. Positive sinks, encoded control, cross-class SQL flow,
CLI mapping, and the complete deterministic Semgrep, shared-model, and graph
suites passed (**231 passed**). Ruff and `git diff --check` passed. Razor
specific implicit output behavior still needs additional parser support and
tests.

### Aletheore-native cross-file XSS expansion (2026-12-21)

The native graph now also follows Python request input into Django `mark_safe`
and MarkupSafe `Markup`, PHP route arguments into raw `echo`/`print`, Ruby
route arguments into Rails `html_safe`/`raw`, Rust route arguments into `Html`
and `RawHtml` response wrappers, Kotlin route arguments into Android WebView
HTML loading methods, and Swift route arguments into `WKWebView.loadHTMLString`.
Shared HTML sanitizer models cover the corresponding explicit escape/clean
helpers. Each language has unsafe and safe controls plus CLI dataflow mapping
to `request-input-to-xss`. Python, PHP, Ruby, Rust, Kotlin, and Swift additions
passed the combined deterministic Semgrep, shared-model, and graph suite
(**249 passed**). Findings remain LOW-confidence candidates; import aliases,
framework wrappers, and complete context-sensitive HTML safety are open.

### C/C++ format strings and use-after-free candidates (2026-12-21)

The C/C++ graph pass now treats tainted arguments to `printf`, `fprintf`,
`sprintf`, and `snprintf` families as CWE-134 sinks, including input values
written through `sscanf` output pointers. Same-function sources are scanned
alongside cross-function flows. A pinned CASTLE-C250 development slice covering
10 CWE-134 cases produced 6 true positives, 1 false positive, 0 false
negatives, and 3 true negatives when each micro-benchmark was scanned in
isolation. The false positive is the alphabetic-input validator case; the
dynamic-format case built from `sscanf` output is now detected. This corpus has
informed rule changes and is not held-out precision evidence.

The graph pass also emits LOW-confidence CWE-416 candidates for a direct
`free`/`delete` followed by a recognized read or dereference before visible
pointer reassignment. C `puts` and C++ member-access positives, reassignment
controls, and CLI dataflow mapping are covered. Alias ownership, branch
conditions, smart pointers, and benchmark-wide use-after-free precision remain
open. The combined deterministic Semgrep, shared-model, and graph suite passes
**255 tests**; Ruff and `git diff --check` pass.

The UAF state now also follows a locally defined helper when its body proves a
straight-line temporary-based swap of two pointer-to-pointer parameters. Address
passing (`&pointer`) is not counted as a dereference, and the freed-pointer state
moves with the swapped value. Cleanup frees in a conditional block that ends in
an unconditional return are scoped to that branch, so they do not contaminate
the state of code that can only run when the branch was not taken. C and C++
fixtures verify safe and unsafe post-swap dereferences. On the complete pinned
CASTLE C250 CWE-416 slice, native graph analysis reports **2 TP / 0 FP / 4 FN /
4 TN** with no skipped files. This is development-corpus evidence with low
recall, not held-out precision. The focused C/C++ graph selection passes **45
tests**; arbitrary helpers, general branch joins, aliases, and ownership remain
outside this narrow model.

### Uncapped source-file size for native graph taint (2026-12-21)

All native graph-taint language passes now read analyzable source files without
a per-file byte cap, including C/C++. A Python regression fixture larger than
the former 2 MiB limit still produces its cross-file SQL candidate. File-count,
AST-node, call-edge, and flow-state budgets remain explicit and report skips.
The complete graph-taint suite passes (**217 passed**); Ruff and
`git diff --check` pass.

The C graph suite also has positive cross-file source cases for `read`,
`recv`, `fgets`, and `fread` flowing into `strcpy`, plus a no-external-input
control.

### Uncapped structured document size (2026-12-21)

GraphQL and Terraform syntax validation no longer skips individual documents
because they exceed 1 MiB, and it no longer stops after a fixed aggregate byte
budget. A valid Terraform JSON document above the previous 16 MiB aggregate
budget is parsed and counted in the scan summary. The document-count and
GraphQL token budgets remain in force. The focused structured-syntax suite
passes (**7 passed**).

### Maven package-call route reachability (2026-12-21)

Java Maven findings now receive Aletheore graph-backed package-call
reachability when a unique Maven group ID matches the Java import prefix.
Java and Kotlin direct static/imported calls, locally typed Java objects, and
imported Java field types can be followed through resolved Aletheore call
edges from a uniquely mapped route handler. Shared or ambiguous groups,
wildcard imports, shadowed Kotlin bindings, skipped source, and missing route
roots remain `unknown`; all advisory findings stay in the result. The regular scan
CLI now includes Maven counts. Group mapping considers the complete pinned
Maven inventory, including nonvulnerable siblings, to avoid falsely crediting
one artifact for calls through another. Java SCA and CLI reachability tests
pass (**75 passed**). This evidence does not identify the advisory-vulnerable
symbol or prove that a reachable package call triggers it.

### NuGet package-call route reachability (2026-12-21)

- Added an Aletheore-native C# source pass for fully qualified calls whose CLR
  namespace prefix exactly matches a NuGet package ID, including explicit
  namespace aliases. Calls are attached to resolved C# method nodes and
  checked against mapped route roots using Aletheore's call graph.
- NuGet package IDs do not generally map to CLR namespaces. Similar names,
  overlapping package prefixes, unqualified namespace/static imports,
  top-level statements, lambdas, and package uses outside the exact model
  stay `unknown`; package advisories
  remain present regardless of reachability.
  The normal scan CLI now reports NuGet graph reachability counts.
- Regression coverage includes direct and aliased exact namespace calls,
  competing package-prefix ambiguity, route-reachable C# package calls, and
  CLI summary/help output. The SCA reachability and CLI selection passed
  (**81 passed**); Ruff and `git diff --check` passed.

### Packagist package-call route reachability (2026-12-21)

- Added an Aletheore-native PHP pass that reads dependency namespace prefixes
  from Composer lockfile `autoload.psr-4` and `autoload.psr-0` metadata, follows
  explicit `use` aliases and fully qualified class construction/static calls,
  and attaches those calls to PHP function or method nodes in the route graph.
- Composer package IDs without autoload metadata, overlapping prefixes,
  top-level/lambda uses, and calls outside the supported direct class model
  remain `unknown`. Package advisory findings are retained. CLI summaries and
  both scan/audit help expose Packagist reachability.
- Regression coverage includes PSR-4 aliases, fully qualified names, PSR-0
  prefixes, overlapping namespace ownership, route reachability, advisory
  retention, and CLI output. The combined SCA/CLI test selection passed
  (**87 passed**); Ruff and `git diff --check` passed.

### Uncapped source reads in native SCA reachability (2026-12-21)

- Removed the 2 MiB per-file read ceiling from native package reachability for
  JavaScript/TypeScript, Rust, Python, Java, Kotlin, and Go, including Cargo
  manifests. The source-file count and call-graph node budgets remain visible
  safeguards; files are no longer silently skipped solely for size.
- Replaced the old Go oversized-file skip test with a 2 MiB+ source fixture
  that contains a real imported package call after the large region, checking
  that native parsing still extracts the function and call evidence.
- This keeps Aletheore's graph pass useful as an additive SCA signal alongside
  Semgrep and other scanner evidence. The size regression plus the SCA and CLI
  integration selection passed (**75 passed**).

### Uncapped per-file cache hashing (2026-12-21)

- The shared per-file cache now hashes incrementally in 1 MiB chunks until EOF,
  without the former 2 MiB per-file hashing ceiling. Large files remain in
  Semgrep's target set and their results can now be reused by content hash.
- Added a 3 MiB+ cache regression that runs the same file twice and confirms
  the second result is reused without recomputation. This cache is used by
  local file-scoped stages and Semgrep custom-rule findings; cross-file native
  graph-taint analysis still recomputes its flow pass.
- The cache and Semgrep scanner selection passed (**65 passed**), including
  the real Semgrep large-target integration with `SSL_CERT_FILE` pointed at
  the system CA bundle. Ruff and `git diff --check` passed.

### Branch-guarded C/C++ numeric validator proof (2026-12-21)

- The native graph now suppresses a C/C++ SQL candidate only when every
  indexed definition with that validator name has a narrow ASCII
  digit-rejection loop, the value is guarded by
  `if (!validator(value)) return;`, and the original source is known to be
  NUL-terminated (`getenv`, `fgets`, `gets`, `getline`, `argv`, or `envp`).
  Socket and raw buffer reads do not inherit this sanitizer proof. Unknown or
  incomplete validator shapes remain findings.
- The pinned ten-case CASTLE SQL replay moved the native graph from 6 TP / 2 FP
  / 0 FN / 2 TN to 6 TP / 1 FP / 0 FN / 3 TN. The remaining graph false
  positive is the custom validator outside the proved digit-check shape. The
  combined Semgrep-plus-graph result remains 6 TP / 2 FP / 0 FN / 2 TN because
  Semgrep continues to report the safe validator and MySQL-escaped cases.
- C and C++ safe controls, an incomplete-validator positive control, and a
  non-NUL-terminated socket-input positive control pass; the graph-taint and
  model suite passed (**262 passed**). Ruff and
  `git diff --check` pass. CASTLE remains development evidence, not held-out
  repository precision.

### CLI reporting for unsupported SCA reachability (2026-12-21)

- The regular scan summary now includes `unknown (no reachability adapter)`
  counts for ecosystems whose dependency advisories are retained but lack a
  static call-reachability model. The scan and audit option help states this
  limit, so an absent summary is no longer confused with no vulnerable package.
- The CLI summary regression includes Hex alongside supported ecosystems and
  verifies its finding appears in the unknown count.

### RubyGems package-call route reachability (2026-12-21)

- Added a Ruby adapter that maps an exact `require` of a pinned gem to its
  canonical top-level constant, then follows direct calls through Aletheore's
  Ruby route graph. Aliases, metaprogramming, and noncanonical gem-to-constant
  mappings remain `unknown`; package advisories stay visible.
- RubyGems route-reachability counts now appear in the regular scan CLI and
  scan/audit help. Fixtures cover a Rack call reached through a helper and an
  AWS SDK naming pattern that must remain unknown. SCA reachability and CLI
  tests passed (**89 passed**); Ruff and `git diff --check` passed.

### Swift and GitHub CocoaPods package-call route reachability (2026-12-21)

- SwiftURL advisories from `Package.resolved` now map a SwiftPM package
  identity through `Package.swift` product names to exact Swift imports, then
  match direct module-qualified calls against Aletheore's route call graph.
  Public GitHub CocoaPods with an exact resolved tag map through the canonical
  alphanumeric pod name to a Swift import. Registry Specs pods, mismatched tags,
  indirect imports, and packages without a SwiftPM product mapping stay
  unknown; advisory findings remain present.
- SwiftPM reachability appears in scan/audit help and the normal scan summary.
  Fixtures cover a helper-mediated `SwiftSoup` call, a missing product mapping
  control, a route-reachable GitHub CocoaPod call, and a mismatched pod tag
  that must remain unknown. The SCA reachability, vulnerability parser, and
  CLI suites passed (**227 passed**); Ruff and
  `git diff --check` passed.

### Aletheore-native Python cross-file XPath injection (2026-12-21)

- The Python graph-taint pass now follows request-derived handler values over
  resolved cross-file calls into lxml `xpath(...)` and `etree.XPath(...)`
  expression arguments. Findings carry CWE-643, source and call-hop evidence,
  and the CLI `request-input-to-xpath-injection` category. The existing Semgrep
  XPath rule remains active for syntax variants outside this bounded graph
  model.
- Paired integration fixtures verify unsafe `document.xpath(...)` and
  `etree.XPath(...)` expression flows are reported, while a fixed expression
  using XPath variable binding stays quiet. The complete graph-taint module
  passed (**227 passed**); Ruff and `git diff --check`
  passed. This is development fixture evidence, not held-out precision; custom
  XPath wrappers and expression-construction aliases remain outside the model.

### Aletheore-native Python cross-file open redirect (2026-12-21)

- The Python graph-taint pass now follows request-derived route input across
  resolved helper calls into `redirect`, `HttpResponseRedirect`, and
  `RedirectResponse` destinations. Findings carry CWE-601 and the CLI
  `request-input-to-open-redirect` flow category. Semgrep's existing rules
  remain active for single-file syntax forms and additional framework idioms.
- Fixtures cover all three sink shapes, a fixed local destination control, and
  CLI dataflow export. The complete graph-taint module passed (**232 passed**);
  Ruff and `git diff --check` passed. This is fixture evidence, not held-out
  precision; custom redirect wrappers, aliases, and explicit origin-allowlist
  proofs remain outside this candidate model.

### Aletheore-native JavaScript and TypeScript cross-file open redirect (2026-12-21)

- The JavaScript/TypeScript graph-taint pass now follows request-derived route
  input through resolved helpers into `res.redirect(...)` and browser
  `location` assignments. Findings carry CWE-601 and map to the CLI
  `request-input-to-open-redirect` category. Semgrep still covers direct
  single-file patterns and additional syntax forms.
- Positive tests cover Express-style response redirects and browser location
  writes; a fixed local redirect is a safe control. The complete graph-taint
  module passed (**235 passed**); Ruff and `git diff --check` passed. This is
  fixture evidence, not held-out precision; custom wrappers, aliases, and
  origin-allowlist proofs remain outside the model.

### Aletheore-native Go cross-file open redirect (2026-12-21)

- The Go graph-taint pass follows request query input through a resolved helper
  into the URL argument of `http.Redirect`. Findings carry CWE-601 and the CLI
  `request-input-to-open-redirect` category.
- A route-to-redirect integration case and a fixed local destination control
  pass. The complete graph-taint module passed (**237 passed**); Ruff and
  `git diff --check` passed. Aliased `net/http` imports and custom redirect
  wrappers remain outside this bounded model; this is not held-out precision.

### Aletheore-native PHP cross-file open redirect (2026-12-21)

- The PHP graph-taint pass follows route input through resolved helpers into
  `header("Location: ...")` when the location text contains tainted data.
  Findings carry CWE-601 and map to the shared CLI open-redirect flow category.
- Tests cover a tainted header destination and a fixed local location. The
  complete graph-taint suite passed (**243 passed**); Ruff and
  `git diff --check` passed. This remains bounded to the common `header` form;
  custom wrappers and origin-allowlist proofs are not modeled.

### Aletheore-native Ruby cross-file open redirect (2026-12-21)

- The Ruby graph-taint pass follows route parameters through resolved helpers
  into `redirect_to(...)`. Findings carry CWE-601 and the shared CLI
  `request-input-to-open-redirect` category.
- Positive flow and fixed local destination controls pass with the complete
  graph-taint suite (**243 passed**); Ruff and `git diff --check` passed.
  Framework wrappers and same-origin / allowlist proofs remain outside this
  LOW-confidence candidate model.

### Aletheore-native Java cross-file open redirect (2026-12-21)

- The Java graph-taint pass follows a route parameter through a resolved helper
  into servlet `sendRedirect(...)`, emits CWE-601, and exports the shared CLI
  open-redirect dataflow category.
- A cross-file servlet redirect and fixed local destination control pass with
  the complete graph-taint suite (**243 passed**); Ruff and `git diff --check`
  passed. Other redirect APIs and origin-allowlist proofs remain unmodeled.

### Dev Container automatic lifecycle command hint (2026-12-21)

- Added `devcontainer-lifecycle-command` for the Dev Container JSON lifecycle
  keys `initializeCommand`, `onCreateCommand`, `updateContentCommand`,
  `postCreateCommand`, `postStartCommand`, and `postAttachCommand`. It is an
  INFO/LOW hint because lifecycle commands are common and require trust/context
  review; the rule points to the external-code execution boundary rather than
  claiming each command is malicious.
- The fixture corpus includes a repository bootstrap command and a safe
  Dev Container with no lifecycle command. The full Semgrep fixture replay,
  CWE metadata check, and audited safe-control check passed (**3 passed**).
  Catalog positive-language and safe-control invariants passed (**2 passed**);
  Ruff and `git diff --check` passed.

### `.envrc` remote code sourcing hint (2026-12-21)

- Added `envrc-remote-code-execution` for `source_url` and download-to-shell
  pipelines in `.envrc`, which can run when a developer trusts the directory.
  It is an INFO/LOW hint; it does not flag ordinary local environment setup.
- Fixtures cover a remote bootstrap with checksum syntax and a local `PATH_add`
  setup control. The full Semgrep fixture replay, security metadata and audited
  safe-control checks validate the new rule and its marked lines; five catalog
  tests passed (**5 passed in 33.77 seconds**), with Ruff and
  `git diff --check` clean.

### Aletheore-native Python cross-file template injection (2026-12-21)

- The Python graph-taint pass follows route-derived values through resolved
  helper calls into `jinja2.Template`, `Environment.from_string`, and
  `render_template_string` source arguments. Findings carry CWE-1336 and map
  into the CLI `request-input-to-template-injection` dataflow category.
- A request-to-helper-to-template-source flow is detected, while ordinary
  untrusted template context data remains quiet. The full graph-taint suite
  passed (**245 passed**); Ruff and `git diff --check` passed. The model is
  intentionally limited to common Python template-source APIs and resolved
  local call edges.

### Aletheore-native template injection across backlog languages (2026-12-21)

- Extended graph-backed source-to-sink candidates to JavaScript/TypeScript
  (`Handlebars.compile`, `ejs.render`, `pug.compile`), Ruby (`ERB.new`,
  `Haml::Engine.new`), and Java FreeMarker `Template` constructors that read
  source through `StringReader`. Python continues to cover Jinja `Template`,
  `Environment.from_string`, and `render_template_string`.
- All four languages export CWE-1336 with the CLI
  `request-input-to-template-injection` category. Cross-file positive tests
  validate each language; static template source with untrusted context data
  is quiet for all four. The full graph-taint suite passed (**253 passed**),
  Ruff passed, and `git diff --check` passed. Framework aliases, other Java
  template engines, and dynamic render APIs remain outside this bounded model.

### Aletheore-native Java JNDI lookup flow (2026-12-21)

- The Java graph-taint pass now follows route parameters through resolved
  cross-file calls into `Context.lookup(...)` and `InitialContext.lookup(...)`
  style receivers, emitting CWE-90 and CLI
  `request-input-to-jndi-injection` dataflow paths. The model only covers
  common context receiver names and direct lookup arguments.
- A route-to-helper lookup is detected, while a fixed server-owned JNDI name
  stays quiet. The full graph-taint suite passed (**255 passed**), Ruff passed,
  and `git diff --check` passed. This is candidate evidence, not proof of
  complete JNDI alias, wrapper, or sanitizer coverage.

### Shared Python LDAP source, sanitizer, and native graph flow (2026-12-21)

- The Python LDAP Semgrep rule now consumes the shared Flask, Django, and
  FastAPI request source models plus a named `ldap.filter.escape_filter_chars`
  sanitizer model. The native Python graph also follows a request value across
  a resolved helper into an LDAP `search`/`search_s` filter and uses the same
  runtime sanitizer registry for local assignments.
- The graph reports CWE-90 and the CLI `request-input-to-ldap-injection`
  path. Cross-file positive and escaped-value controls pass. Shared graph/model
  tests passed (**302 passed**); the full deterministic Semgrep catalog passed
  (**13 passed in 42.87 seconds**).

### Aletheore-native Python and JavaScript NoSQL structure flows (2026-12-21)

- Added a shared runtime source model for structured request JSON and keep it
  separate from scalar query/form sources for Python and JavaScript. The
  native graphs carry that structured-data label through resolved helpers into
  common document database query methods (`find`, `find_one`, update/delete
  variants, and `aggregate` for Python; `find`, `findOne`, `updateOne`,
  `deleteOne`, and `aggregate` for JavaScript).
- Structured JSON reaching a query is reported as CWE-943 and maps into CLI
  `request-input-to-nosql-injection`; a scalar request value used as an
  ordinary query field stays quiet. Cross-file positives and safe scalar
  controls are covered in both languages. The combined graph/model suite
  passed (**313 passed**); Ruff and `git diff --check` passed.

### Native graph and Semgrep same-sink corroboration (2026-12-21)

- Confirmed the orchestrator merges a native Aletheore graph candidate with a
  Semgrep finding only when path, line, security category, and CWE agree. The
  Semgrep row stays primary and retains the graph source and call hops as
  corroborating evidence.
- Added regression coverage for both result orderings using the cross-file
  NoSQL flow shape. This extends the existing Joern-specific merge test and
  guards against duplicate author-facing findings when the engines corroborate
  one sink. The regression exposed and fixed an order-dependent case where a
  native graph finding arrived before its Semgrep counterpart; the old
  classifier recognized only Joern in the existing-row path.
- Both ordering cases passed, along with Ruff and `git diff --check`.

### Current custom-catalog benchmark replay (2026-12-21)

- Replayed the current 477-rule custom catalog on the pinned OWASP Java
  Benchmark 1.2 checkout. Semgrep 1.177.0 ran 80 applicable custom rules on
  2,740 Java files with four workers, a 10-second rule timeout, a three-timeout
  threshold, and uncapped target size; it reported 2,813 findings, zero errors,
  and zero skipped rules. The benchmark was scanned statically and not built or
  executed.
- Raw case-level score across ten catalog-supported CWEs: 630 TP, 407 FP, 702
  FN, and 875 TN (60.8% precision, 47.3% recall). The production Java constant
  branch filter removed 137 SQL safe-case hits, keeping all 227 SQL vulnerable
  cases; filtered total was 630 TP, 270 FP, 702 FN, and 1,012 TN (70.0%
  precision, 47.3% recall). CWE-89 was 100% precision and 83.5% recall on this
  same inspected planted benchmark. This does not qualify rules for promotion.
- The reproduction now runs Aletheore's shared taint-model materializer before
  Semgrep. Directly scanning the source rule directory fails because the shared
  taint-model references are not Semgrep's native rule schema.
- Java constant-branch, Semgrep scanner, and shared taint-model tests passed
  (**74 passed**) with the local system CA bundle set; Ruff and `git diff
  --check` passed. The full deterministic fixture/catalog suite passed earlier
  on this head (**13 passed**).

### Java legacy HTML sanitizer and benchmark follow-up (2026-12-21)

- Added the exact Apache Commons Lang `StringEscapeUtils.escapeHtml` call to
  the shared Java sanitizer registry used by Semgrep materialization and the
  native runtime model. The Java safe fixture exercises it, and the runtime
  sanitizer regression confirms its language-scoped lookup.
- On the same pinned OWASP development benchmark, the updated catalog kept all
  207 vulnerable CWE-79 cases while safe-case alerts fell from 119 to 115.
  Raw CWE-79 precision rose from 63.5% to 64.3%, with 84.1% recall unchanged.
  Rules remain hints; this corpus has already informed rule development.
- The deterministic catalog, graph taint-model, and shared Semgrep taint-model
  suites passed (**65 passed**); Ruff and `git diff --check` passed.
- Interprocedural sanitizer verification remains open: the remaining benchmark
  XSS alerts include sanitization performed inside a separate helper method.

### Java and JavaScript graph sanitizer-return summaries (2026-12-21)

- The native cross-file graph now recognizes a uniquely resolved Java or
  JavaScript/TypeScript helper as an HTML sanitizer only when every explicit
  return directly applies a shared, language-specific sanitizer to the same
  declared parameter. The caller's taint transfer then marks the helper call
  safe, including when the request expression is passed directly.
- Raw-return and mixed sanitized/raw-return helpers remain tainted. Ambiguous
  helpers, aliases, non-direct sanitizer expressions, and unresolved calls do
  not receive a safe summary. This improves graph-backed XSS precision; it does
  not suppress separate Semgrep findings or establish held-out precision.
- Cross-file positive/safe and raw/mixed-return controls pass. The full native
  graph-taint suite passed (**267 passed**); Ruff and `git diff --check` passed.
- Equivalent return-value summaries remain to be added to the other native
  language passes, and return/alias propagation beyond direct HTML sanitizer
  wrappers is still incomplete.

### Python and Go graph sanitizer-return summaries (2026-12-21)

- Extended the strict direct-return proof to Python helpers using the shared
  HTML sanitizer registry and Go helpers using `html.EscapeString` or
  `template.HTMLEscapeString`. Resolved calls that return an encoded parameter
  no longer carry XSS taint into a later helper; mixed encoded/raw returns
  remain tainted.
- Cross-file positive and mixed-return regressions pass for both languages.
  The full graph-taint suite passed (**271 passed**); Ruff and `git diff
  --check` passed.
- Native HTML sanitizer-return summaries now cover Python, JavaScript/
  TypeScript, Go, and Java. Equivalent proofs remain for C#, PHP, Ruby, Rust,
  Kotlin, and Swift; generic return-value and alias propagation are still
  incomplete.

### Rust graph sanitizer-return summary (2026-12-21)

- The Rust graph now proves a return value safe when every explicit return and
  the function's tail expression directly applies a shared HTML sanitizer to
  the same parameter. It handles borrowed parameter expressions used by
  `html_escape::encode_text`; conditional mixed raw/encoded returns stay
  tainted.
- Positive wrapper and mixed-return controls pass. The full graph-taint suite
  passed (**273 passed**); Ruff and `git diff --check` passed. Native
  sanitizer-return summaries now cover five of the 13 supported languages.

### C# and Kotlin graph sanitizer-return summaries (2026-12-21)

- Extended the same conservative proof to C# methods returning framework HTML
  encoders and Kotlin helpers returning Jsoup-cleaned values. Kotlin argument
  wrapper nodes are unwrapped before both direct sanitizer checks and resolved
  helper-call checks.
- Paired positive and mixed raw/encoded-return controls pass for both
  languages. The full graph-taint suite passed (**277 passed**); Ruff and
  `git diff --check` passed. Native HTML sanitizer-return summaries now cover
  seven of 13 supported languages; PHP, Ruby, and Swift remain for this
  sanitizer-specific improvement.

### PHP, Ruby, and Swift graph sanitizer-return summaries (2026-12-21)

- Added strict return summaries for PHP functions, Ruby methods, and Swift
  functions. A helper is treated as an encoder only when all recognized
  returns directly apply a shared sanitizer to the same declared parameter;
  mixed encoded/raw paths keep their taint.
- Cross-file positive and mixed-return controls pass in all three languages.
  The full graph-taint suite passed (**283 passed**); Ruff and `git diff
  --check` passed. Sanitizer-return summaries now cover the 11 web-oriented
  parser languages (including JavaScript and TypeScript); C and C++ focus on
  other native security flows. Generic return-value and alias propagation
  remain incomplete.


### Native graph taint consumes exact SCIP edges (2026-12-21)

- Native cross-file taint now traverses both statically resolved call edges and
  compiler-grade exact edges merged from SCIP, across all 13 supported language
  families. Inferred edges remain excluded from taint paths to preserve the
  conservative behavior.
- Added a regression proving an exact cross-file edge carries request input to
  a SQL sink; the existing inferred-edge negative control remains in place.
  The full graph-taint suite passed (**284 passed**). Ruff passed on the graph
  taint modules and test, and `git diff --check` passed.
- This makes SCIP integration useful to the native taint engine, but does not
  resolve the broader graph-coverage gaps: ambiguous/dynamic calls, alias
  propagation, and missing compiler indexes still limit paths in real repos.

### Native SCA reachability consumes exact SCIP edges (2026-12-21)

- The native SCA reachability layer now follows both resolved call-graph edges
  and compiler-grade exact SCIP edges for package-call and Go vulnerable-symbol
  reachability. Inferred edges remain excluded, preserving the existing
  unresolved result for uncertain calls.
- Added exact-edge regressions for Go symbol reachability and npm package-call
  reachability, while retaining inferred-edge negative coverage. The full SCA
  reachability suite passed (**58 passed**); Ruff and `git diff --check` passed.

### SCIP merge to native taint integration (2026-12-21)

- Added an end-to-end graph regression that builds a synthetic SCIP index,
  merges its compiler-grade handler-to-helper edge into Aletheore's call graph,
  then confirms the native Python taint pass follows that exact edge from a
  request source to a cross-file SQL sink. Existing resolved and inferred-edge
  controls remain covered.

### Rust Axum and Actix extractor parameter sources (2026-12-21)

- Native Rust graph taint now seeds request data from modeled `Query`, `Path`,
  and `Form` handler parameters, including destructured bindings such as
  `Query(query): Query<Input>`. Parameter binding extraction skips extractor
  type names so they are not mistaken for request values, while preserving
  formal argument positions for interprocedural call transfer.
- Added an Axum handler-to-helper-to-SQL regression with no route-template
  parameter and no in-body request accessor; the source exists only in the
  handler's extractor argument. The focused regression and full graph-taint suite passed (**286 passed**);
  Ruff and `git diff --check` passed.

### Native TypeScript NestJS parameter sources (2026-12-21)

- The native TypeScript graph now seeds request values from NestJS `@Query`,
  `@Param`, `@Body`, and `@Headers` method parameters when the route graph marks
  the handler as NestJS. Added cross-file SQL coverage for a decorated handler,
  plus a safe literal-argument route control.
- The graph and shared runtime-model tests pass as part of the **340-test**
  graph/model suite. The full real-Semgrep marked-fixture replay also passes
  (**1 passed**, 12 deselected) after removing invalid decorator patterns.
- Semgrep's current JS/TS parser rejects parameter-decorator patterns in the
  shared taint registry, so this NestJS parameter flow is currently supplied by
  Aletheore's native graph engine; direct Semgrep-only scans do not gain this
  source model yet.

### CodeQL regex hardening for SQL identifiers (2026-12-21)

- Made quoted, bracketed, and bare SQL identifier components possessive in
  `_IDENT`, preventing backtracking inside the identifier portions used by
  qualified-name regexes. This preserves complete token consumption while
  bounding the hostile repeated-identifier suffix called out by CodeQL.
- Added a 10,000-component adversarial qualified-identifier control. The full
  schema-index scanner suite passed (**51 passed**); Ruff and `git diff
  --check` passed.
- The separate URL finding from the PR thread is already addressed in current
  code: configured SonarQube URLs are reduced with `urlsplit(...).hostname`,
  and the network-plan test compares the expected GitHub API domain by exact
  equality.

### Native graph object-field taint forwarding across supported languages (2026-12-21)

- Native graph taint now follows explicit function-local field writes such as
  `state.query = value` across all 13 supported language IDs: Python,
  JavaScript, TypeScript, Java, C#, Go, Rust, Kotlin, Ruby, PHP, Swift, C, and
  C++. Indexed containers and general heap aliasing remain out of scope. Swift
  assignment nodes now expose their assignable expression and right-hand side
  to the taint pass.
- Added cross-file SQL positive cases across the language adapters, numeric
  sanitizer quiet controls for Python and JavaScript/TypeScript, and a Swift
  fixed-literal quiet control. Added a Python integration case confirming the
  native field flow is emitted through CLI `dataflow_paths`. The focused
  field-flow set passed (**11 passed**); the full graph-taint suite passed
  (**303 passed**), along with Ruff and `git diff --check`.

### Scope C/C++ numeric validator proofs to caller-resolved definitions (2026-12-21)

- The graph-memory pass no longer groups numeric validators by simple name
  across the entire repository. A caller can use a proven validator only when
  a unique same-file definition exists or a trusted graph edge resolves to a
  unique proven definition. This prevents an unrelated same-named helper from
  blocking a valid proof or lending a proof to an unsafe helper.
- Added a duplicate-name regression. Replaying the local CASTLE CWE-89 C250
  subset now gives native graph SQL candidates on cases 89-1 through 89-6 and
  none on safe case 89-8. Semgrep 1.177.0 reports cases 89-1 through 89-5,
  89-8, and 89-9 with no scan errors. The combined case-level result remains
  six true positives, two false positives, zero false negatives, and two true
  negatives; the two combined false positives are Semgrep's safe-case alerts.
  The full graph-taint suite passes (**304 passed**); Ruff and
  `git diff --check` pass. This small development corpus is not held-out
  precision evidence.

### Track C++ standard input extraction in native graph taint (2026-12-21)

- C++ `std::cin >> value` and chained extraction previously did not seed the
  native graph flow, even though `std::getline` and `std::cin.getline` did.
  The pass now follows extraction from the standard input stream into the
  extracted variable, including chained `>>` operations.
- Added cross-file SQL positive cases for single and chained extraction, plus
  quiet controls for `std::cout` and integer right shift. The focused cases
  pass; the full graph-taint suite passes (**307 passed**) and Ruff passes.

### Exercise Python framework route-parameter graph sources (2026-12-21)

- Added cross-file SQL graph fixtures for Flask `<path:item>`, FastAPI
  `Path(...)`, and Django `kwargs` route inputs. Added a quiet control proving
  a Flask handler parameter absent from the route is not treated as
  request-derived.
- All four cases pass. The full graph-taint suite passes (**311 passed**),
  and Ruff passes. These fixtures exercise existing route-source behavior;
  broader held-out framework precision is still outstanding.

### Follow Python function-local imports in package reachability (2026-12-21)

- PyPI reachability previously recognized imports only at module scope. A
  route handler importing a vulnerable package inside its function was left
  `unknown` even when the package call was direct and the handler was known.
  The SCA pass now maps unconditional function-body imports and named imports
  to the function's package calls. Reassigned local import names remain
  unknown rather than being promoted.
- Added route-reachable and reassigned-name controls. The full SCA reachability
  suite passes (**60 passed**), and Ruff passes. Conditional imports, indirect
  dispatch, and advisory-vulnerable-symbol proof remain outside this direct
  package-call model.

### Add Java graph LDAP filter flows and sanitizer semantics (2026-12-21)

- Java native graph taint now follows request-derived filter text across a
  resolved call into `DirContext.search`. It keeps the common parameterized
  `search(base, "(uid={0})", values, controls)` overload quiet and recognizes
  Spring LDAP `LdapEncoder.filterEncode` for local sanitizer assignments.
- The same sanitizer is registered in the shared Semgrep taint model and used
  by the JVM LDAP rule. A Semgrep fixture covers both a tainted filter and an
  encoded assertion value. The Java graph-taint suite passes (**314 passed**);
  shared graph/Semgrep taint-model tests pass (**53 passed**); and the live
  deterministic fixture test passes (**1 passed**). Broader held-out LDAP
  precision remains unmeasured.

### Detect explicit C# XML resolver enablement (2026-12-21)

- The C# XML entity rule now also detects assigning an `XmlUrlResolver` to
  parser settings, in addition to enabling DTD parsing. A null resolver and
  prohibited DTD controls remain quiet in the fixture.
- The live Semgrep deterministic fixture run passes (**1 passed**). This is
  configuration-pattern coverage; XML parser wrappers and held-out XXE
  precision remain open.

### Cover Java StAX external-entity properties (2026-12-21)

- The Java XML rule now detects StAX `XMLInputFactory` settings that enable
  external entities or DTD support, both by constants and by their property
  strings. The fixture includes enabled and disabled forms alongside the
  existing SAX feature controls.
- The full live deterministic Semgrep fixture test passes (**1 passed**).
  This remains configuration-pattern coverage, not a general proof that all
  XML parsing paths are safe.

### Expand Python XXE parser configuration coverage (2026-12-21)

- The Python XXE rule now flags lxml `load_dtd=True` and Python SAX settings
  that explicitly enable external general or parameter entities, by constants
  or standard feature URIs. Disabled parser settings remain quiet.
- The full live deterministic Semgrep fixture test passes (**1 passed**).
  Dynamic feature-name construction and custom parser wrappers remain outside
  the rule's static configuration model.

### Model browser message data as a client-side XSS source (2026-12-21)

- The shared JavaScript/TypeScript browser source model now treats `event.data`
  as attacker-controlled only inside a `message` listener. Added a DOM sink
  positive, a DOMPurify-sanitized negative, and a non-message `.data` negative.
- The full live deterministic Semgrep fixture test passes (**1 passed**),
  shared taint-model tests pass (**4 passed**), and Ruff passes. Origin-check
  control-flow is not modeled, so a validated message source can still remain
  a candidate.

### Flag broad HTTPS framing in CSP policies (2026-12-21)

- The CSP hint now flags `frame-ancestors https:` and `frame-ancestors http:`
  because each permits framing by every origin using that scheme. A
  `frame-ancestors 'self'` control remains quiet.
- The full live deterministic Semgrep fixture test passes (**1 passed**).
  This remains a syntax-level CSP hint; policy composition across multiple
  headers and meta tags is not evaluated.

### Shared cross-file return and alias summaries (2026-12-21)

- Integrated the shared graph-return-flow engine from PR #1960 into the latest
  #1942 graph code. It summarizes returned request sources and parameters,
  sanitizer returns, caller-visible parameter/field/container writes, and
  receiver field reads/clears across Python, JavaScript/TypeScript, Java,
  Kotlin, C#, Go, PHP, Ruby, Rust, Swift, C, and C++.
- Kept the later framework and security models active, including NestJS
  decorated parameters, Java LDAP filter flow, and C/C++ call-site-scoped
  numeric validator proofs. A regression uncovered that writes through an
  object parameter were being treated as local rebinding; summaries now
  preserve the caller-side access path and keep simple parameter rebinding
  local.
- The return/alias and graph-model batch passed (**582 passed, 17 skipped**).
  The scanner/CLI/Semgrep batch passed (**495 passed**); its uncapped-file
  integration test also passes when given the system certificate bundle.
  Ruff and `git diff --check` pass. These are fixture and integration results,
  not held-out precision evidence.
- Remaining graph precision work includes path-sensitive proof that a check
  dominates the sink, more framework source/sanitizer validation on held-out
  repositories, and real-repository false-positive measurement. The
  repository-wide local pytest run remains in progress and has no final result
  yet.

### Native language-checker inventory visibility (2026-12-21)

- Removed the per-source 512 KB cutoff from the opt-in native language checker
  inventory, so larger supported-language files are passed through to the
  checker. Source paths are now ordered deterministically, and symlinked source
  files are explicitly reported as skipped instead of being followed.
- The existing 500-file and 8 MiB aggregate inventory budgets remain, but every
  source omitted by either budget is now reported through `tools_skipped`;
  repositories where all candidates are omitted return an unchecked result.
  The orchestrator preserves those details even when no language checker ran,
  avoiding a truncated inventory being presented as a complete clean run.
- Added integration coverage for a 2 MiB+ source file, both inventory budgets,
  and symlink skips. `src/tests/test_language_tools.py` passes (**17 passed**),
  Ruff passes for the changed implementation and tests, and `git diff --check`
  passes. The repository-wide test session started at the earlier graph head is
  still live and does not cover this change.
- Orchestrator coverage verifies the inventory skip survives when all checkers
  are skipped. The full static-analysis orchestrator suite passes (**38
  passed**).

### C and C++ dependency lockfile coverage (2026-12-21)

- Added vcpkg manifest and lockfile discovery, plus Conan text/Python manifest
  and lockfile-presence checks. Conan Python coverage recognizes package
  declarations in `requirements()` and top-level `requires` assignments, while
  ignoring `self.requires` calls in unrelated methods. Empty manifests and
  Conan generator-only files do not require a lockfile; dependency declarations
  do. This complements the existing C/C++ floating-version and Git/URL rules.
- These checks establish lockfile presence only. They do not claim vulnerability
  advisory coverage or package-call reachability for vcpkg or Conan; SCA output
  keeps those ecosystems outside supported advisory adapters.
- Regression cases cover missing/present lockfiles for vcpkg, Conan text, and
  both Conan Python forms, plus empty-manifest controls. The dependency
  lockfile suite, including the controls, passes (**52 passed**); the combined
  dependency lockfile and vulnerability suites pass (**186 passed**). Ruff and
  `git diff --check` pass.

### Keep DAST MCP coverage explicit (2026-12-21)

- Added the bounded DAST tool to the MCP evidence-coverage map as an
  evidence-backed operation: it reads mapped endpoints, sends authorized live
  HTTP requests, and saves a report. It is listed as a network operation in
  the tool inventory instead of the offline unknown-target lookup sweep.
- The MCP definition budget now includes the permission-gated DAST tool and
  its request bounds. MCP coverage, inventory, profile budget, and DAST
  authorization/report tests pass (**8 passed**).

### Run deterministic safe controls against the combined rule catalog (2026-12-21)

- The full real-Semgrep fixture replay now loads the single combined config
  used by repository scans and asserts that every explicit `ok:` control in
  the catalog's declared fixture cases stays quiet after the same Java and
  Python post-filters used in production. This complements the existing
  positive-line checks, which previously could pass while an `ok:` line also
  matched.
- The first run surfaced an ambiguous PHP fixture marker placed between an
  unused cURL handle and a separate positive case. Moving the safe marker onto
  the actual unused-handle line fixed the fixture annotation. Added the
  remaining safe-only ASP.NET, Go template, and Python performance fixture
  cases; a catalog-ID inventory confirms all **1,310** rule-tagged `ok:`
  controls are represented. The combined 477-rule replay, positive markers,
  and safe controls pass (**1 passed in 65.99 seconds**); Ruff and
  `git diff --check` pass. These fixture controls improve regression coverage
  but do not measure real-repository precision.

### C/C++ scanf memory input follow-up (2026-12-21)

- Added C and C++ coverage for unbounded `scanf` string/scanset conversions,
  with bounded widths, assignment suppression, and escaped percent controls.
  C and C++ external-input models now carry `scanf`, `fscanf`, and `sscanf`
  buffer writes into existing unbounded append and string-copy rules; both
  rules link the language-specific input models, and the copy rule recognizes
  `std::strcpy` as well. Regression fixtures cover `read`, `recv`, `fgets`,
  `fread`, `getenv`, `scanf`, and quiet trusted literals.
- The full combined-catalog gate exposed both a missing C++ model link and the
  qualified `std::strcpy` sink form. After correcting both, the complete
  positive/safe-control gate passed (**1 passed in 69.05 seconds**); Ruff and
  `git diff --check` passed.
- The current catalog contains 479 rules. CASTLE observations prompted this
  targeted gap closure. Aletheore's C/C++ graph now proves direct ASCII string
  literal copies that exceed an unambiguous local `char` array capacity. It
  skips escaped/non-ASCII literals, unknown capacities, and ambiguous local
  declarations; an exact-fit copy remains quiet. Exact same-sink/CWE Semgrep
  overlaps retain the primary rule row and carry the graph capacity proof as
  corroborating evidence, promoting that row to HIGH confidence. On the
  pinned ten-case CWE-787 slice, the Semgrep input/copy rules plus this graph
  proof reports 5 TP, 0 FP, 1 FN, and 4 TN (100% precision, 83.3% recall). The
  graph adds the statically provable oversized-literal case; the one remaining
  miss is an array-length calculation bug. This corpus was inspected during
  development and is not held-out; this narrow score is not broad C/C++ memory-safety
  recall. Checksums and reproduction details are in
  `benchmarks/deterministic-sast-corpora/CASTLE_CWE787_2026-12-21.md`.

### Exact path-containment evidence in graph guard facts (2026-12-21)

- A bare `Path.is_relative_to(base)` call is not enough to prove safety: the
  candidate may be unresolved and the base may be attacker controlled. Graph
  guard facts now keep that shape weak and only promote a path sink when the
  exact sink value is canonicalized, the root is trusted and resolved, and the
  containment check dominates the sink. The proof reuses the native Python
  path-containment logic and covers `is_relative_to`, `commonpath`, and early
  rejection. Untrusted roots, candidate overwrites, and checks of another path
  remain unproven.
- Opaque-call uncertainty recognizes PHP `$this` when the current class
  defines the method and Go receivers when the receiver's declared or literal
  type has the matching repository method. External same-named methods remain
  unclassified as repository calls.
- Added positive proof cases for both APIs and negative cases for unresolved
  candidates and caller-controlled roots, plus unresolved PHP/Go receiver
  cases and a Go same-name non-method control. The affected guard, helper,
  graph-taint, and Python containment suites passed (**675 tests**); Ruff and
  `git diff --check` passed. These tests establish the modeled proof cases, not
  held-out path-traversal precision.
- Follow-up review hardening keeps one shared proof result for validation and
  reported evidence, so a weaker earlier check cannot be reported when a later
  guard is the one that actually proves the sink safe. Post-check early-exit
  validation must be a direct statement in the containing function/module;
  conditional and nested guards no longer promote sinks after a bypass path.
  Regression tests cover nested early exits, a nested-function guard, and a
  reassignment followed by a valid later guard. The four affected suites now
  pass (**678 tests**); Ruff
  and `git diff --check` pass.

### C/C++ credentialed CORS Origin flow and guard proof (2026-12-26)

The native C/C++ graph now follows an HTTP `Origin` value returned through
local helpers into `Access-Control-Allow-Origin` when the same response also
enables credentials. Query-parameter lookalikes remain quiet. C `strcmp`
allowlist guards are accepted only when the standard string header is present
and no earlier local declaration or macro shadows `strcmp`; missing-header,
function-shadow, and macro-shadow controls remain unproven. This includes
line-spliced macro directives; a macro declared after the comparison does not
invalidate that earlier guard. C++ direct string comparisons are covered
separately. The proof still models only same-file guard dominance and the
graph's bounded helper summaries; it is not a complete C/C++ interprocedural
taint analysis.

Focused returned-Origin, dominance, overwrite, bounded-comparison,
missing-header, function-shadow, prior macro, later macro, line-spliced macro,
and comment-spaced macro controls passed (**17 tests**). The combined exact-PR
graph-taint and guard-facts suite passed (**1,636 tests in 39.89 seconds**).


### C/C++ in-place shell allowlist proof (2026-12-24)

The C/C++ graph pass now recognizes a narrow in-place cleanup helper that
copies only alphanumeric, slash, underscore, and dot characters into a fresh
buffer and overwrites the original argument. It clears a shell finding only
when the call cleans the exact untrusted suffix after a fixed literal command
prefix, the full buffer reaches `system` afterward, and there are no
intervening writes, aliases, or calls that receive the command buffer.
Regression controls keep findings when cleanup starts one byte too late or
when tainted data is appended again after cleanup.

CASTLE-C250's label-based replay moved to **27 true positives, 5 false
positives, 123 false negatives, 95 true negatives, and 0 skipped cases** over
250 cases, 25 CWEs, and 94 graph edges. The remaining misses mostly come from
CWE classes outside this scanner's current implementation. This is
same-corpus development evidence, not held-out precision evidence. The full
C/C++ graph suite passes **752 tests**; Ruff and `git diff --check` pass.

### C/C++ unreachable fixed-prefix command guard (2026-12-24)

The C/C++ graph pass now proves a shell sink unreachable when a same-function
loop scans a command string from index zero, rejects a character that is
fixed by a preceding literal prefix, returns on that rejection, and the
command buffer is unchanged before the later shell call. The proof checks
the same branch reaches both guard and sink and rejects `goto` paths. A
control where the guard logs but does not return retains the finding.

CASTLE-C250 now scores **27 true positives, 4 false positives, 123 false
negatives, 96 true negatives, and 0 skipped cases** across all 250 cases.
This suppresses the safe-labeled CASTLE-78-8 shell alert while preserving its
separate buffer-overflow finding. The remaining misses mostly come from CWE
families outside this graph pass's current coverage; these are same-corpus
development results, not held-out precision evidence. The complete C/C++
graph suite, Ruff, and `git diff --check` pass.

### C/C++ proof for cleared path input (2026-12-24)

The graph pass now suppresses a path-traversal candidate when `main` clears
`argv[1][0]` to NUL before a fixed-root `snprintf` uses `argv[1]`, and the
resulting destination is passed to the filesystem sink without intervening
input or destination writes. The proof is exact to that argument, builder,
root literal, and sink path. A control without the clearing assignment keeps
the finding. The CASTLE-C250 replay now produces **27 true positives, 3 false
positives, 123 false negatives, 97 true negatives, and 0 skipped cases**.
CASTLE-22-7 remains flagged because its prefix-only canonical path check
accepts sibling paths; other remaining misses still reflect unsupported CWE
families. These are same-corpus development results, not held-out precision
evidence.

### Native C/C++ cross-file CGI XSS candidates (2026-12-21)

- The native C/C++ graph pass now follows modeled CGI input to the same narrow
  `printf`/`std::printf` text/html response shape as the Semgrep rules. It
  emits low-confidence CWE-79 candidates with source and resolved call-hop
  evidence and maps them into CLI `dataflow_paths`.
- The shared C/C++ sanitizer model recognizes `xmlEncodeSpecialChars`.
  Controls cover encoding inside the response helper and before a cross-file
  call. Source roots include CGI environment values and modeled HTTP accessors
  such as libmicrohttpd and Crow URL parameters; a raw cross-file response is
  reported for both C and C++.
- The focused C/C++ XSS, shared sanitizer-model, return-export, and CLI mapping
  checks pass. This is intentionally limited to the existing CGI response
  contract; it does not claim general C/C++ HTML sink coverage or held-out
  precision.

### Guard control-flow and C/C++ helper-mediated use-after-free (2026-12-21)

- JavaScript `res.sendStatus()`, `next()`, and arbitrary `.next()` calls no
  longer count as function exits: statements after those calls remain on the
  analyzed path. An explicit `return next()` still exits through the ordinary
  return-statement handling. Regression cases keep an invalid-value path
  unguarded after response/middleware calls and prove the return case.
- JavaScript regex literal flags are preserved by the guard parser. Multiline
  (`m`) anchors and stateful global/sticky (`g`/`y`) `.test()` calls cannot
  establish a strong check; ordinary anchored numeric regexes remain covered
  by the existing positive fixtures. Slash delimiters inside escaped patterns
  and character classes are parsed without dropping the trailing flags; `[` is
  treated as class content until its closing `]`. The `v` flag stays
  conservative because it changes character-class syntax.
- The C/C++ graph memory pass now summarizes direct unconditional frees of
  pointer parameters across resolved call edges and tracks simple pointer
  copies and reassignments. This finds helper-mediated use-after-free in both
  C and C++ while preserving reassignment and pointer-swap controls. On the
  development CASTLE CWE-416 slice, it reports cases 1 through 6, including
  the previously missed helper-mediated cases; all four labeled safe cases
  remain quiet. A summary is discarded if a formal pointer is reassigned
  before the free, including `++`/`--` update expressions, avoiding a false
  report when a helper frees a replacement allocation or shifted pointer.
  Summary composition follows wrappers into uniquely resolved helper chains.
  Helper summaries now include a free only when the helper call is a direct
  top-level statement reachable before a terminal statement. Calls nested in
  `if` branches or short-circuit expressions, and calls after `return`, do not
  make the wrapper appear to free its parameter on every returning path.
  A conditional early `return` or `goto` also stops later free-summary
  collection, because some normal-return path can bypass that free.
  The complete ten-case slice scores **6 TP / 0 FP / 0 FN / 4 TN** with no
  skipped files. This small, inspected slice is development evidence, not
  held-out recall or precision evidence; reproduction details are in
  `benchmarks/deterministic-sast-corpora/CASTLE_CWE416_2026-12-21.md`. Summary
  composition's two-hop cross-file regression covers the wrapper path.
- The graph guard, helper, path-containment, return-flow, and graph-taint suites
  pass (**893 tests** after adding C/C++ conditional-helper and JavaScript
  regex-constructor regressions). Ruff F checks and `git diff --check` pass. The PR's
  hosted matrix was queued at this revision, so hosted cross-platform results
  were not yet available when this entry was written.

### Python CLI entry points in native PyPI reachability (2026-12-21)

- Native PyPI package-call reachability now recognizes functions invoked under
  an exact module `__main__` guard as CLI roots, including direct `main()`,
  `SystemExit(main())`, and `asyncio.run(main())`. Root detection reuses the
  existing Python source parse pass. Calls to an ordinary `main` function with
  no guarded entrypoint stay unknown when there are no route roots.
- The SCA advisory remains present in every status; this only adds
  route-or-CLI call-path evidence and does not prove the advisory-listed
  vulnerable symbol was called. The SCA reachability and CLI summary suites
  pass (**102 passed**), with Ruff F checks and `git diff --check` clean.

### npm executable bins in native SCA reachability (2026-12-21)

- Native npm reachability now recognizes a direct top-level dependency call in
  a file named by the package manifest's `bin` field as a CLI root. Ordinary
  module-level calls remain unpromoted when the file is not a declared binary;
  absolute and parent-traversing bin paths are rejected, and a symlinked or
  malformed root manifest is reported as a skip.
- Positive CLI-bin and non-bin controls pass with the complete SCA reachability
  suite (**70 passed**), Ruff F checks, and `git diff --check`. This evidence
  identifies a reachable package call, not use of an advisory-vulnerable
  function, and never suppresses the advisory.

Rust SCA now also roots package calls in Cargo binary `main` functions. It
recognizes conventional `src/main.rs` and `src/bin` targets plus explicit
`[[bin]]` paths, including workspace members; a function named `main` inside
`src/lib.rs` remains unrooted. Binary paths that escape their package are
rejected. Default/custom binary positives and the library negative control
pass with the full SCA reachability suite (**73 passed**), Ruff F checks, and
`git diff --check`. The annotation still describes package-call reachability,
not use of the advisory-vulnerable symbol.

Java Maven reachability now recognizes only a `public static void main` with
the supported `String[]`/`String...` command-line parameter shapes as a CLI
root. Calls in ordinary helpers, instance methods, wrong return types, and
invalid `main` signatures stay unresolved without route evidence. Positive and
negative cases pass with the full SCA reachability suite (**78 passed**), Ruff
F checks, and `git diff --check`; package-call reachability still does not
establish vulnerable-symbol use.

Kotlin Maven reachability now recognizes top-level `main()` and
`main(args: Array<String>)` (including the fully qualified Kotlin array/string
types) as CLI roots. Ordinary helpers and functions named `main` with an
unsupported parameter signature remain unresolved without route evidence.
Positive and negative cases pass with the full SCA reachability suite
(**81 passed**); this annotation identifies package-call reachability, not
vulnerable-symbol use.

C# NuGet reachability now recognizes a unique valid static `Main` in an
unambiguously scoped project whose unconditional `OutputType` is `Exe` or
`WinExe`. It accepts the C# entrypoint's supported return and parameter forms;
library projects, invalid signatures, and projects with multiple valid
entrypoints remain unresolved. The NuGet advisory remains present, and the
reachability annotation does not prove that the advisory-vulnerable symbol was
called. The SCA reachability suite passes (**98 passed**), along with Ruff F
checks and `git diff --check`.

RubyGems reachability now recognizes direct dependency calls under the positive
body of Ruby's `if __FILE__ == $PROGRAM_NAME` guard, including the reversed
comparison and `$0` aliases. Calls outside that guard, in its negative or else
branch, or in helper methods without a resolved call path remain unresolved.
The advisory remains present; this is package-call reachability evidence, not
proof that the advisory-vulnerable symbol executed.

SwiftPM reachability now recognizes Swift files under manifest-declared
`.executableTarget` roots and targets selected by `.executable` products. It
roots top-level calls in `main.swift` and a valid static, parameterless `main`
on an `@main` type. Ordinary `.target` libraries and targets with manifest
`exclude`/`sources` lists stay unresolved because their compiled source set
needs more manifest evaluation. Positive and safe-control cases pass with the
SCA reachability suite (**104 passed**), Ruff F checks, and `git diff --check`.

Composer/PHP reachability now roots module calls in files declared by the root
`composer.json` `bin` field, including extensionless PHP scripts. The PHP graph
now resolves statically named module-level calls to repository functions, so a
declared bin can reach a dependency call through a local helper. Ordinary PHP
files are not roots; absolute, parent-traversing, and symlinked bin paths are
rejected. The advisory remains present. SCA reachability and PHP call-edge
suites pass (**109 and 8 tests**, respectively), with Ruff F checks and
`git diff --check` clean.

### XPath injection source and sink coverage in Ruby, PHP, and C# (2026-12-21)

- Added taint rules for Rails request parameters reaching Nokogiri `xpath` or
  `at_xpath`, PHP request fields reaching `DOMXPath::query` or `evaluate`, and
  ASP.NET request values reaching `XPathNavigator.Select`/`Evaluate` or
  `XPathExpression.Compile`. Each rule uses the shared per-language request
  source model and carries CWE-643 metadata.
- Added marked unsafe fixtures and fixed-query controls. The full deterministic
  Semgrep gate and taint-model registry checks pass (**18 passed**), including
  the real marked-line replay; Ruff and `git diff --check` pass. This expands
  explicit framework/API coverage and does not claim complete XPath API or
  held-out repository coverage.

### SCA reachability and Prisma SQL review corrections (2026-12-21)

- Tightened NuGet CLI roots so a conditional parent `PropertyGroup`, a generic
  containing type, or an interface cannot make calls package-reachable. Ruby
  CLI detection now excludes deferred lambda/block bodies while following
  immediate class-body calls under the positive `__FILE__` guard. SwiftPM
  manifest label extraction safely handles calls without value arguments.
- Constrained Prisma raw SQL taint sinks to the exact `$queryRawUnsafe` and
  `$executeRawUnsafe` method names; added safe controls for unrelated methods.
  The SCA reachability, taint-model, and complete deterministic Semgrep suites
  pass (**133 passed**), Ruff F checks and `git diff --check` pass. These fixes
  keep package reachability as evidence only and do not suppress advisories.

### Java and Kotlin XML external-resource settings (2026-12-21)

- Extended the Java and Kotlin XML entity rules to flag explicit external DTD
  loading and XInclude enablement, in addition to external entity features and
  StAX DTD/entity settings. Both fixtures include unsafe and explicitly
  disabled controls for the new settings.
- The combined-catalog positive and safe-control replay passed (**1 passed,
  12 deselected**, 27.73 seconds). The rule remains a configuration signal; it
  does not prove that a particular parser receives attacker-controlled XML.

### Ruby Nokogiri external DTD loading (2026-12-21)

- Extended the Ruby XML rule to report Nokogiri `DTDATTR` and `DTDVALID` parse
  options alongside `NOENT` and `DTDLOAD`, which enable external DTD loading or
  entity substitution. Added marked positive cases for all four settings and a
  quiet `STRICT` control. This is a parse-option configuration signal, not proof
  that the parsed XML is attacker controlled.

### Prisma unsafe raw SQL APIs in JavaScript and TypeScript (2026-12-21)

- Added Prisma `$queryRawUnsafe` and `$executeRawUnsafe` as explicit sinks in
  the JavaScript and TypeScript Semgrep rules and native graph taint adapter.
  Interpolated request input is covered; values supplied separately to a
  placeholder query stay quiet, as do Prisma's tagged `$queryRaw`/
  `$executeRaw` parameterized forms.
- The cross-file native graph regression passed (**1 passed, 359 deselected**).
  The combined marked-line positive/safe-control replay also passed (**1
  passed, 12 deselected**). Afterward, the full graph-taint module passed
  (**360 passed**) and the full deterministic-rule module passed (**13 passed**).
  Ruff and `git diff --check` passed. These fixture results do not measure
  precision on repositories outside the development corpus.

### Hono request sources in native JavaScript/TypeScript SQL flow (2026-12-21)

- The native JS/TS graph now seeds Hono `c.req.query()`, `param()`, `json()`,
  and `header()` expressions from the shared framework registry. Cross-file
  tests show request data reaching dynamic SQL while separately bound query
  values stay quiet.
- A trial Semgrep source-pattern expansion caused its fixture gate to report
  separately bound Hono values. That expansion was removed; Semgrep Hono
  coverage remains open until the rule can distinguish SQL text from bind
  arguments. Native graph/model tests pass (**410 passed**) and the complete
  deterministic rule suite passes (**13 passed**).

### C/C++ helper counts divided by a mismatched element type (2026-12-21)

- The native graph now reports a LOW-confidence INFO hint when a resolved helper
  starts a loop index at zero, increments it by one, and writes
  `pointer[index]` while it is bounded by its count parameter. The caller must
  pass `sizeof(array) / sizeof(lower-ranked-floating-type)` for an array that
  matches the helper's pointer element type. This catches the remaining CASTLE
  CWE-787 length-calculation shape without promoting it to a proven overflow:
  C implementations may give the two floating types equal sizes.
- Cross-file C and C++ regressions cover the mismatched divisor, an exact
  matching-type control, and a wider divisor that under-counts rather than
  over-counts. The detector retains the source file and line and marks the
  finding as a hint with `portable_size_order_proven: false`. This
  surfaces in CLI findings without inventing a request-to-sink dataflow path.
  This closes one narrowly modeled development-corpus gap; it is not broad
  array-bounds or held-out memory-safety coverage.
- Replaying all ten labeled CASTLE-C250 CWE-787 programs through the current
  native graph pass now yields six candidate cases and four quiet safe cases.
  Four candidates are HIGH confidence; the case 787-3 unsafe-copy signal and
  case 787-6 element-count mismatch remain LOW/INFO hints. This is development
  coverage, not a six-of-six confirmed-finding claim. The reproducible replay
  and source/dataset hashes are recorded in
  `benchmarks/deterministic-sast-corpora/CASTLE_CWE787_2026-12-21.md`.

### C# SqlCommand property and constructor SQL sinks (2026-12-21)

- The native C# graph now recognizes request-derived SQL in a `SqlCommand`
  `CommandText` assignment followed by `ExecuteReader`, `ExecuteScalar`,
  `ExecuteNonQuery`, or `ExecuteXmlReader`. It also recognizes SQL text supplied
  to a `SqlCommand` constructor and later executed through the same local
  command object or an inline `new SqlCommand(...).ExecuteReader()` call.
  Receiver types must resolve to `SqlCommand`, including a bounded local
  variable alias or a declared class field/property of that type.
- Cross-file route-handler coverage includes unsafe property and constructor
  forms, direct constructor execution, an aliased receiver, a separately bound
  parameter control, a command reassigned to a fixed query before execution,
  a typed class field, and a custom class with the same method/property names.
  The adapter keeps those distinctions in its LOW-confidence candidate model;
  custom wrappers, non-local aliases, and held-out precision remain open. The
  complete native graph-taint suite passes (**364 tests**), along with Ruff and
  `git diff --check`.

### JavaScript Unicode case-folding in regex guard proofs (2026-12-21)

- A targeted guard harness exposed an unsafe proof: `/^[a-z]+$/iu` can admit
  non-ASCII code points such as U+212A KELVIN SIGN through Unicode-aware case
  folding. JavaScript checks carrying both `i` and `u` now remain weak for
  regex literals and `RegExp` constructors. Multiline, global, sticky, and
  Unicode-set flags remain rejected by the existing guard model.
- Node runtime checks confirm the Kelvin-sign case and confirm that `$` without
  `m` is an end-of-input assertion, so ordinary `/^[0-9]+$/` proofs remain
  eligible. A safe `i`-flagged digit control also remains proven. The graph
  guard suite passes (**201 passed**); Ruff and `git diff --check` pass.

### C++ unique_ptr reset use-after-free candidates (2026-12-21)

- The native C/C++ memory pass now treats zero-argument `reset()` on an
  explicitly declared `std::unique_ptr` as releasing its owned object. It
  tracks direct dereferences after reset and raw aliases captured by `.get()`
  before reset. A unique_ptr assigned a fresh allocation before use stays
  quiet.
- Resolved unconditional helper calls now carry the reset summary through a
  reference parameter, including one wrapper layer. Tests cover direct reset
  dereference, stale `.get()` aliases, local and parameter declarations,
  helper/wrapper null and fresh-allocation resets, and reassignment to a fresh
  allocation. A reset with a new allocation retires the caller's old raw
  aliases and keeps the owner live. Shared-pointer ownership, moved unique_ptr
  values, and dynamic aliases remain unresolved.
  The complete graph-taint suite passes (**367 passed**); Ruff and
  `git diff --check` pass.

### C/C++ constant memcpy and memmove bounds (2026-12-21)

- The fixed-array proof now also checks `memcpy` and `memmove` when the
  destination is a uniquely sized local `char` array, the source is a simple
  ASCII literal, and the copy count is an integer literal larger than the
  destination but no larger than the literal storage. It handles C and
  namespace-qualified C++ calls.
- Safe controls cover a larger destination, a smaller or exactly bounded copy,
  `sizeof(destination)`, and a nonconstant count. These checks prove only this
  literal-and-constant shape; they do not establish general dynamic copy
  safety. The full graph-taint suite passes (**369 passed**); Ruff and
  `git diff --check` pass.

### C# asynchronous SqlCommand flows and C++ reset(nullptr) (2026-12-21)

- C# SQL command sink recognition includes the four asynchronous execution
  methods. Constructor-taint alias resolution now evaluates an alias at its
  assignment point, so later reassignment of the original command cannot
  erase an earlier tainted value or taint an alias that already captured a
  safe command. Local and parameter shadowing stops class-field fallback.
- C# taint paths normalize explicit `this.` access with implicit field access;
  tests cover tainted `this.shared.CommandText`, a safe overwrite through
  `this.shared`, and a shadowing local. C++ `unique_ptr::reset(nullptr)` now
  creates a release event for `nullptr`, `NULL`, and `0`, detecting later uses
  through stale `.get()` raw pointers. For `reset(new T(...))`, it retires the
  old pointee identity and assigns a fresh live owner identity, so stale raw
  aliases are flagged while dereferencing the reset owner stays quiet.
- The full graph-taint suite passes (**371 passed**); Ruff and
  `git diff --check` pass. These remain bounded graph models, not general
  alias analysis or held-out precision measurements.

### JavaScript guard proofs with a shadowed process binding (2026-12-21)

- The path-sensitive guard engine no longer treats `process.exit()` as a
  terminating call when `process` is shadowed by a parameter, local binding,
  or other file-level declaration. The global Node `process.exit()` case still
  terminates the path. Regressions cover both the true global and shadowed
  parameter/object-method forms, alongside the existing `sendStatus`, `.next()`
  and JavaScript regex-flag guard cases. The guard-fact suite passes
  (**204 passed**); Ruff and `git diff --check` pass.

### Go guard proofs with a shadowed panic binding (2026-12-21)

- Go's built-in `panic` still ends a path, but a parameter, local function
  value, package declaration, or import binding named `panic` is treated as an
  ordinary call. The package scope includes declarations from sibling Go
  files. Unresolved third-party package names and any skipped Go file disable
  the builtin proof conservatively. Positive and negative cases cover the
  builtin, same-file bindings, a package function in another file, and an
  uncertain imported package. The guard, graph-taint, and helper suites pass
  (**750 passed**), including an unparseable sibling-file control; Ruff and
  `git diff --check` pass.

### Java and C# qualified exit calls with shadowed bindings (2026-12-22)

- `System.exit()` and `Environment.Exit()` count as non-returning only when
  their root names are not shadowed by a type, parameter, local binding, or
  import/using alias in the analyzed file. Positive tests retain the genuine
  platform exit behavior; shadowed classes, parameters, and aliases continue
  to the guarded sink and therefore cannot prove a guard. Combined guard,
  graph-taint, and helper suites pass (**758 passed**); Ruff and
  `git diff --check` pass.

### Python process-exit guard calls with shadowed names (2026-12-22)

- Python's `sys.exit()`, `os._exit()`, `os.abort()`, and interactive `exit()`/
  `quit()` models now check for parameters, assignments, imports, and other
  declarations that shadow their names. The unqualified `abort()` call is no
  longer treated as a Python process exit. True system calls stay recognized;
  tests cover shadowed modules, imported names, and builtin names. The
  combined guard, graph-taint, and helper suites pass (**769 passed**) with
  `PYTHONPATH=src` so the test process imports this worktree; Ruff and
  `git diff --check` pass.

### Ruby Kernel exit methods with overrides and class reopening (2026-12-22)

- Bare `exit`, `abort`, `raise`, and `fail` no longer terminate guard paths
  when a same-file method, `define_method`, or `alias_method` overrides the
  Kernel method. Ruby graph loading carries method, dynamic-definition, alias,
  and included-module overrides across reopened classes in sibling files. An
  unresolved included module or any skipped Ruby source disables the proof;
  explicit Kernel and unshadowed builtin behavior remain proven. The combined
  guard, graph-taint, and helper suites pass (**781 passed**) with
  `PYTHONPATH=src`; Ruff and `git diff --check` pass.

### Rust exit-macro imports with `#[macro_use]` (2026-12-22)

- Rust guard proofs now refuse to assume `panic!` and `unreachable!` are the
  standard terminating macros when `#[macro_use]` can import a replacement
  from another module. Rust function metadata now carries uncertainty across
  files in the nearest Cargo package; unreadable, malformed, or over-budget
  sibling files also disable the proof because they could define a macro.
  Regressions cover local and sibling-module macro definitions, custom
  qualified macros, `macro_use`, grouped imports, package isolation, skipped
  siblings, and the unshadowed builtin. The combined guard, graph-taint, and
  helper suites pass (**790 passed**); Ruff and `git diff --check` pass.

### Follow-up review: shadowed exit bindings across Go, Python, and Ruby (2026-12-22)

- Go guard analysis now collects every name in grouped parameter, variable,
  constant, and type declarations, including `type_identifier` names and
  sibling-file package declarations. Regressions cover a multi-name function
  parameter, package type conversion named `panic`, and grouped package vars.
- Python exit checks now distinguish qualified `sys.exit`/`os.abort` calls
  from unrelated local names, recognize direct and aliased `from os import
  abort`, and collect parameter/assignment bindings without mistaking
  attribute names or parameter default expressions for bindings. Tests keep
  fake imports and actual shadows non-terminating; relative `from` imports
  also remain parse-safe.
- Ruby guard facts now honor explicit `self.exit` overrides, every module in a
  multi-module `include`/`prepend`, fully qualified nested class owners, and
  locally resolved superclass exit overrides across files. A locally resolved
  superclass with no override retains the builtin exit proof; unknown external
  superclasses remain conservative. The combined guard, graph-taint, and
  helper suites pass (**806 passed**); Ruff and `git diff --check` pass.

### Follow-up review: JavaScript response and middleware calls (2026-12-22)

- Guard control-flow handling now treats `next` as a loop-control keyword only
  for Ruby. JavaScript `next()`, `res.next()`, and other `.next()` calls remain
  ordinary calls, just like `res.sendStatus(400)`, so statements after them
  remain reachable in the function-level proof.
- Added combined regressions where a multiline `/^[0-9]+$/m` check is followed
  on the rejection path by `sendStatus` or `next` calls. Since multiline `$`
  can accept a digit prefix followed by a newline, none of these response or
  middleware calls can establish containment. The combined guard, graph-taint,
  and helper suites pass (**810 passed**) with `PYTHONPATH=src`; `git diff
  --check` passes. Ruff is not installed in this worktree.

### C/C++ constant-cap buffer writes (2026-12-22)

- The native C/C++ graph-memory pass now compares literal byte limits on
  `read`, `pread`, `recv`, `recvfrom`, `fgets`, `fread`, `memcpy`, `memmove`,
  `memset`, `strncpy`, `snprintf`, `vsnprintf`, `bzero`, and `bcopy` with a
  uniquely sized local `char` array. It reports a CWE-787 candidate only when
  the maximum write count exceeds the array capacity. Literal `memcpy` and
  `memmove` cases already proven by the stronger string-copy analysis stay
  single findings. Direct `gets(buffer)` also has an explicit graph regression.
- Cases where the API's limit exceeds capacity remain MEDIUM hints because
  actual overflow depends on how many bytes the input supplies. Positive and
  within-capacity controls cover C and C++; dynamic counts and `sizeof`-based
  expressions stay unresolved rather than guessed. Same-file user-defined
  functions and uniquely resolved cross-file callees shadow unqualified
  standard API names, avoiding false proofs for project helpers such as a
  custom `read`. The combined guard, graph-taint, and helper suites pass
  (**854 passed**) with `PYTHONPATH=src`;
  `git diff --check` passes. Ruff is not installed in this worktree.

### Follow-up review: scoped native buffers and exit bindings (2026-12-22)

- C/C++ fixed-buffer proofs now resolve the nearest visible lexical binding at
  each call site. A nested array can no longer lend its capacity or element
  type to an outer pointer with the same name, and constant string-copy,
  constant write, and helper-count checks share that lookup. Explicitly
  qualified C++ calls are not suppressed by an unrelated unqualified local
  function with the same short name; resolved project callees remain excluded
  from standard-library API proofs.
- Ruby superclass exit modeling now requires exact resolved owner matches.
  A nested local `A::B` no longer masks an unresolved external superclass `B`;
  unresolved superclass behavior stays conservative.
- Python exit-alias discovery now excludes package-relative `from` imports and
  imports scoped to unrelated functions or classes. Those imports cannot be
  mistaken for standard-library `os`/`sys` exits in another function.
- Guard facts, native graph taint, and helper regressions pass together
  (**862 passed** with `PYTHONPATH=src`). `git diff --check` passes. Ruff is
  unavailable in this worktree. These are targeted correctness regressions,
  not held-out precision evidence.

### Release validation on PR #1962 head (2026-12-22)

- `PYTHONPATH=src pytest -q src/tests/semgrep_rules/test_deterministic_rules.py`
  passes (**13 passed in 38.91s**), exercising the complete deterministic-rule
  catalog fixture gate, including positive and safe-control markers across
  supported languages.
- `ALETHEORE_RUN_HOSTILE_REPOSITORY_CORPUS=1 PYTHONPATH=src pytest -q
  src/tests/test_hostile_repository_corpus.py` passes (**2 passed in
  219.45s**). This executes the generated 100,000-file repository and validates
  deep structured inputs, malformed documents, large files, pathological call
  graphs, symlink loops, changing files, and visible skip evidence within the
  test's child-process resource bounds.
- These are release-regression results on the current development branch; they
  do not replace the missing held-out public-repository precision evaluation.

### Unbounded concurrent fan-out API coverage (2026-12-22)

- The bounded-concurrency hint now recognizes JavaScript and TypeScript
  `Promise.all`, `allSettled`, `any`, and `race` when used with `.map(...)`, plus
  Python `asyncio.gather`, `as_completed`, `create_task` loops, and TaskGroup
  task-creation loops. `asyncio.wait` is kept out because it only waits on
  already-created Tasks/Futures. Go loop fan-out includes both `go` statements
  and `errgroup.Group.Go`. Fixtures exercise each API and retain quiet controls
  for a concurrency-limited mapper, semaphore, plain `asyncio.wait`, and
  sequential Go worker loop.
- The real Semgrep deterministic-catalog fixture gate passes (**13 passed**).
  This remains a LOW-confidence hint: it does not prove that the input
  collection is attacker-controlled or large, does not resolve aliases of the
  scheduling APIs, and requires review when `errgroup.SetLimit` or another
  concurrency bound may already apply.

### Cookie header documentation false positive (2026-12-22)

- The public Flask sample exposed a cookie hint on `Set-Cookie` text in a
  method docstring. The generic rule now requires raw `Set-Cookie:` header
  syntax or a recognized header-writing call, including `setHeader`; the
  Python documentation control and positive/safe JS `setHeader` cases cover
  both behaviors. The sampled cohort informed this change and is no longer
  held out for subsequent precision claims.

### Route path equality versus filesystem path equality (2026-12-22)

- The public Nest sample matched a route-object `.path` comparison as a
  filesystem portability hint. Python and JavaScript/TypeScript checks now
  require direct identifier operands with path-like names, so route properties
  stay quiet while `left_path == right_path` and `leftPath === rightPath`
  remain covered. This improves precision for the reviewed case but leaves
  filesystem aliases and computed expressions outside the syntax rule.

### Node filesystem access checks before use (2026-12-22)

- The JavaScript/TypeScript TOCTOU hint now covers `fs.accessSync(path)` before
  a later synchronous open/read/write and awaited `fs.promises.access(path)`
  before a later promise-based open/read/write. Callback-style `fs.access`
  with both an error-return guard and a success-only branch is also covered.
  Positive fixtures exercise the three APIs in JavaScript and TypeScript. Safe
  controls check a different marker path before using the target path, and
  remain quiet.
- Semgrep 1.177.0 reported all eight unsafe markers across the four JS and TS
  fixtures, with no safe-control findings or rule errors. The full
  deterministic catalog fixture gate passes (**13 passed**). This remains a
  syntax-level hint and does not resolve path aliases that obscure identity.

### Whole-file read candidate deduplication (2026-12-22)

- An uncapped custom-rule dogfood scan of this checkout completed across 9,880
  targets with 3,420 candidate findings, nine partial-parse errors, and no
  skipped rules. The largest categories were Python reads without visible
  size checks (**464**) and generic whole-file reads (**336**). This is an
  internal development snapshot, not held-out precision evidence.
- The two whole-file rules emitted 30 exact duplicate path-and-line sinks.
  Python `Path.read_text`, `read_bytes`, zero-argument `read`, CSV loading,
  and zero-length `mmap` coverage now lives in the Python-specific rule; the
  generic rule remains for JavaScript and TypeScript. Explicitly sized
  `read(4096)` calls are not treated as whole-file reads. Direct Semgrep
  verification reports each Python fixture sink once, keeps positive CSV and
  whole-file mmap cases, and has zero rule errors. The deterministic catalog
  fixture gate passes (**13 passed**).

### Preserve partial Semgrep payloads and retry parser-hostile JavaScript (2026-12-22)

- Semgrep can exit with status 2 while still emitting valid JSON containing
  partial-parse diagnostics and useful findings. The scanner now retains that
  payload when structured errors explain the status; an exit 2 without such
  errors remains a failed scan. This lets the existing visible-skip and
  normalized-retry paths run instead of losing the entire payload.
- Added a byte-length-preserving JavaScript normalization for the common
  `/<!--[\\s\\S]*?-->/g` regex, using an equivalent literal that avoids the
  parser's HTML-comment token confusion. The real combined custom-rule config
  was replayed on the eight files from the uncapped dogfood parse-error list:
  partial errors fell from **8 to 2** with all **73 findings** retained. The
  two remaining errors are a raw-ampersand JSX URL and the shorter `/<!--/`
  pattern; both continue to be reported as coverage gaps. Real Semgrep retry,
  same-line finding mapping, source-preservation and exit-code regressions are
  covered in `test_semgrep_scanner.py`.

### Deduplicate Python default-encoding read findings (2026-12-22)

- The uncapped dogfood output contained **61 exact path-and-line overlaps**
  between `python-implicit-text-encoding` and
  `python-text-read-no-encoding`. The read-specific rule now covers variable
  receiver `path.read_text()` calls only; the broader rule retains `open()`
  and literal `Path(...).read_text()` coverage. The read fixture confirms an
  unconfigured variable receiver is reported while explicit UTF-8, literal
  `Path(...)` receivers, and binary reads stay quiet. A metavariable regex
  enforces that the specific rule's receiver is a bare identifier. The
  deterministic catalog fixture gate passes (**13 passed**).

### Integrate bounded DAST MCP safety fixes into PR #1962 (2026-12-22)

- Carried the latest DAST MCP registration and target-safety fixes into the
  graph-guard PR while retaining the existing DAST engine. The MCP tool accepts
  loopback targets by default; an operator can allow additional exact hostnames
  through `ALETHEORE_DAST_ALLOWED_HOSTS` set in the MCP server environment.
  The CLI remains operator-directed. The operator allow-list is not read from
  scanned repository content.
- Restored the DAST CLI documentation in the current branch, updated MCP
  argument descriptions, and retained the stronger existing crawl-query
  redaction fixture while adding host allow/deny cases.
- Focused DAST, MCP DAST tool, and dashboard coverage passed (**146 passed,
  1 deselected**); the loopback HTTP end-to-end DAST test passed separately
  (**1 passed**). The unfiltered combined command hit a sandbox loopback bind
  denial and later a native watchdog teardown segfault in an unrelated MCP
  watcher test, so it is not counted as a clean combined-suite pass.
- Merged the three newer base-branch commits into #1962, including the SCA
  privacy change that makes public npm/PyPI dependency-confusion lookups opt-in
  and reports them as skipped by default. The post-merge affected-subsystem
  run had **607 passed** and one deliberately deselected loopback test; the
  three dashboard tests that initially failed under sandbox socket limits
  passed on rerun with local-network permission, and the DAST loopback
  end-to-end test passed separately. The merge now includes the current base
  head and GitHub reports #1962 as mergeable.

### Retain compound Python text-read receivers without duplicate findings (2026-12-22)

- The Python read-specific encoding hint no longer limits its receiver to a
  bare identifier. It excludes direct `Path(...).read_text()` and
  `pathlib.Path(...).read_text()` expressions already covered by the broader
  encoding rule, while keeping attribute, subscript, and call receivers.
- The shared real-Semgrep fixture now runs both rules against the same file:
  direct `Path(...)` is reported only by the broader rule; `self.path`,
  `config.file`, `paths[0]`, and `get_path()` are reported by the read-specific
  rule; an explicit UTF-8 attribute read stays quiet for both.
- The complete deterministic Semgrep fixture/catalog gate passes (**13
  passed**). The corresponding #1962 review thread is resolved. This remains a
  portability hint and does not prove the runtime encoding requirement of a
  particular file format.

### Revalidate remaining guard and native graph review fixes (2026-12-22)

- Rechecked the C# SQL graph's asynchronous `SqlCommand` execution sinks,
  alias assignment-position handling, and local/parameter shadowing controls;
  the current regression fixture covers all three findings and their quiet
  controls. Rechecked global-qualified C++ `::memcpy` handling alongside a
  same-named project helper, plus Python `from os import abort` import and
  shadowing behavior.
- The focused review regressions passed (**9 passed**), followed by the full
  cross-language guard-facts and graph-taint suites (**698 passed**). All five
  corresponding review threads were resolved after verification; all 60 PR
  review threads are currently resolved.

### Helper-returned request values reaching route-local sinks (2026-12-22)

- Native graph taint now inspects sinks in a route handler when its request
  value arrives through a resolved helper return, even if the source and sink
  are in different files while the sink stays in the handler file. The shared
  call-path evidence follows direct and wrapped source-returning helpers.
- Python, JavaScript/TypeScript, Go, C#, Java, Kotlin, PHP, Ruby, Rust, and
  Swift route analyzers use the shared behavior. Positive local-sink regressions
  cover Python, JavaScript, and Java, including a wrapped Java helper; a bound
  SQL parameter control stays quiet. Existing cross-language graph-taint tests
  remain in the verification set. This is graph-based candidate coverage, not
  held-out precision evidence.

### Java route-local SQL and collection lookup precision (2026-12-22)

- Java's native route graph now checks route-local sinks alongside cross-file
  sinks. It follows servlet parameter-map/array values and constant-key or
  constant-index lookups in locally constructed maps and lists. List updates
  (`add`, indexed `add`/`set`, and `remove`) are processed once in source order;
  unknown keys, indexes, and escapes do not receive a safety proof.
- Constant-branch SQL flows proven unreachable by the existing Java control
  proof are removed from these native candidates. A local request parameter
  concatenated into SQL is detected; prepared SQL remains quiet. Mismatched map
  keys and list indexes after removal stay quiet, including when the same
  collection mutators also appear as graph call-effect events. Matching tainted
  map keys and list indexes are also confirmed to reach the SQL sink. Composite
  lookups retain taint from other request-derived operands, replacing a map
  resets its old keys, `clear()` empties tracked state, and unknown bulk list
  updates such as `addAll()` invalidate the precise index model. Known
  read-only calls such as `toString()` and `stream()` retain the tracked
  collection contents. Callback or method-reference use invalidates precise
  contents when the callback can mutate the collection, while a print-only
  callback retains safe contents; a lambda that only reads values preserves
  tracked indexes and keys. Taint is attributed to the collection when it
  comes from the callback's collection-mutator arguments, with unresolved
  callback aliases and nested state changes handled conservatively.
- Focused collection and parameter-map regressions cover the three review
  findings plus positive and safe flows. The complete native graph-taint,
  returned-source, and dataflow-edge suites passed (**688 passed**); Ruff and
  `git diff --check` passed. This is fixture
  evidence for the native graph candidate layer, not held-out precision data.

### Scope CSP warnings to relevant directives (2026-12-22)

- The CSP hint now inspects `script-src` and `default-src` for wildcard or
  unsafe script sources and `frame-ancestors` for wildcard or web-scheme
  sources. A wildcard in an unrelated `img-src` directive no longer warns
  when `script-src` stays restricted. Scheme-only `script-src https:` remains
  a warning, while a host-pinned HTTPS script origin is a safe control.
- The real Semgrep deterministic-catalog marked-line test passed with both
  positive and safe CSP cases (**1 passed**); Ruff and `git diff --check`
  passed. This remains a LOW-confidence policy hint, not proof of exploitability
  or held-out precision.

### Restrict Java collection proofs to standard implementations (2026-12-22)

- The Java route-local SQL lookup model now tracks collection contents only
  when the constructed type is a recognized `java.util` implementation, proven
  by its qualified name or import. Custom implementations can override lookup
  and mutation semantics, so they no longer receive constant-key/index safety
  proofs. Reassignment applies the same restriction.
- Regression coverage verifies qualified names, explicit and wildcard imports,
  custom implementations, and explicit imports that shadow a wildcard import.
  The complete Java graph-taint file passed (**470 passed**); Ruff and
  `git diff --check` passed. This is fixture evidence, not held-out precision
  data.

### Keep Python path containment proofs tied to a trusted root (2026-12-22)

- A cross-file regression exposed a false negative: the graph path guard
  accepted a `commonpath` comparison against a request-controlled root. It
  now tracks whether the canonical root was derived from untrusted parameters
  or request sources, and invalidates canonical-root facts after direct or
  conditional overwrites.
  A containment check suppresses a path candidate only for a direct positive
  equality/identity or `is_relative_to` condition whose root is trusted.
  Inverted, negated, and `or`-combined branches stay findings.
- The shared Python source registry also no longer treats generic FastAPI
  parameter factories such as `Path(...)` as request data in arbitrary code.
  These factories are modeled separately and only included when the caller
  supplies FastAPI framework context. This prevented `pathlib.Path(...)` from
  contaminating path-sanitizer analysis.
- Graph-taint, shared-model, Python path-containment, and Semgrep taint-model
  suites passed together (**545 passed**). The high-traffic Semgrep
  framework-source check also passed (**1 passed**); Ruff and `git diff
  --check` passed. These are targeted fixture results, not held-out precision
  measurements.

### Scope Rust extractor types to framework parameter contexts (2026-12-22)

- Axum and Actix `Query`, `Path`, and `Form` extractor patterns now live in
  framework parameter models. Generic Rust source matching excludes those
  type names, avoiding false request-source seeds for user-defined types such
  as `Path<T>`. The Rust graph pass enables extractor models only when the
  handler's file imports or fully qualifies a matching framework extractor;
  importing an unrelated type from that framework is insufficient.
- Positive cross-file SQL flows pass for Axum and Actix path/query extractors;
  a custom generic `Path<T>` parameter stays quiet. The complete graph-taint,
  shared-model, path-containment, and Semgrep taint-model suites pass (**548
  passed**); Ruff and `git diff --check` pass. These are fixture results, not
  held-out precision measurements.

### Scope Swift route property wrappers to Vapor files (2026-12-22)

- Swift's generic runtime source model no longer treats `@Query`, `@Path`,
  `@Body`, or `@Header` as HTTP input in every Swift file. Such annotations
  are considered only for route parameters in files importing Vapor; generic
  request accessors remain available across frameworks. This avoids
  conflating app-level query property wrappers with client-controlled HTTP
  values.
- Shared-model coverage verifies the wrappers are sources with Vapor context
  and quiet without it. The Swift graph-taint cases passed (**15 passed**),
  and the full shared taint-model suite passed (**52 passed**); Ruff and
  `git diff --check` passed. This is model/fixture evidence, not held-out
  precision data.

### Preserve Rust extractor aliases and import scope (2026-12-22)

- Rust extractor imports retain aliases instead of treating an aliased import
  as if its canonical name were in scope. Explicit extractor imports now
  activate only their imported type; glob imports remain framework-wide, and
  module-qualified or fully qualified types are checked in the parameter
  where they occur. This prevents a framework import from turning a local
  same-named type such as `Path<T>` into an HTTP source.
- Regression fixtures cover aliased positive extractors, alias/local-type
  collisions, unrelated explicit imports, grouped/glob imports, and Actix and
  Axum cases. The complete graph-taint and shared-model suites passed
  (**541 passed**); Ruff and `git diff --check` passed. These are fixture
  results, not held-out precision measurements.

### Align C and C++ Semgrep input sources with graph taint (2026-12-22)

- The shared C/C++ taint models now treat `pread`, `recvfrom`, and `gets` as
  external input sources, matching the native graph taint source inventory.
  These output-buffer APIs previously could feed an unsafe append without
  seeding the Semgrep buffer-overflow rule.
- Added marked C and C++ fixtures for all three APIs. The complete deterministic
  Semgrep marked-line gate passed (**1 passed**), proving the positives and
  existing safe controls across the catalog. This remains fixture evidence,
  not held-out precision data.

### Model C++ standard input stream reads (2026-12-22)

- C++ `std::cin.read` and `std::wcin.read` now seed the destination buffer in
  both the shared Semgrep model and native graph taint. The graph binder keeps
  these methods distinct from POSIX `read(fd, buffer, size)` and ignores
  project-defined `reader.read` methods instead of tainting their size argument
  as input. The shared classifier also retains C++ `std::scanf`, `std::fscanf`,
  and `std::sscanf` buffer positions.
- Cross-file SQL regressions confirm standard-stream and namespaced scanf input
  reaches the sink; a same-named project-method control stays quiet. The
  graph-taint and shared-model suites passed (**545 passed**), as did the
  complete deterministic Semgrep marked-line gate (**1 passed**), Ruff, and
  `git diff --check`. These are fixture results, not held-out precision
  measurements.

### C/C++ format-string taint sources and qualified sinks (2026-12-22)

- The deterministic format-string rule now reuses the shared C and C++ external-input models, including stream and buffer reads, instead of recognizing only direct `argv` expressions.
- C++ `std::printf`, `std::fprintf`, `std::sprintf`, and `std::snprintf` sinks are modeled alongside their C spellings. C `fgets` and C++ `std::cin.read` positives have constant-format controls.
- The variadic `vprintf`, `vfprintf`, `vsprintf`, and `vsnprintf` families are covered in both namespace spellings; new `vprintf` and `std::vprintf` fixtures keep tainted and literal format cases separate.
- The full deterministic Semgrep marked-line gate passed (**1 passed**), including all positive and safe-control fixtures. The new tests check that the rule stays quiet on `printf("%s", input)`.

### JavaScript and TypeScript LDAP filter injection (2026-12-22)

- Added a shared taint rule for request input reaching the `filter` option of
  LDAP `search` calls. The model recognizes the documented `escapeFilterValue`
  helper and ldapts `Filter.escape()` as filter-value sanitizers. Search
  structure remains server-controlled in the fix guidance.
- JavaScript and TypeScript fixtures cover interpolated request data and the
  escaped control. The complete deterministic Semgrep marked-line gate passed
  (**1 passed**), and the shared taint-model consistency suite passed (**5
  passed**). This is fixture evidence, not held-out precision data.

### Python request-to-regex ReDoS candidate (2026-12-22)

- Added an Aletheore taint hint for Flask, Django, and FastAPI input reaching Python regex calls whose literal pattern has a nested quantified group (for example, `(a+)+`). Ordinary repeated character classes stay quiet in the paired control.
- This is a focused candidate rule: it does not attempt to infer catastrophic behavior from arbitrary regex syntax, compiled pattern aliases, or dynamic patterns. The full deterministic Semgrep marked-line gate passed (**1 passed**).
- JavaScript/TypeScript and Java now have matching taint hints for direct regex execution (`RegExp.test`/`exec`, string match/search, and `Pattern` matcher APIs). Request sources use the existing framework models; nested-quantifier positives and ordinary-regex safe controls pass the same full catalog gate.
- C, C++, C#, Kotlin, PHP, Ruby, Rust, and Swift now have matching taint hints using POSIX `regcomp`/`regexec`, `std::regex`, .NET `Regex`, Kotlin `Regex`, PCRE functions, Ruby `Regexp`, Rust's `fancy_regex` crate, and `NSRegularExpression`. Each has a nested-quantifier positive and ordinary-pattern control. The Rust rule is crate-specific, so the standard linear-time `regex` crate stays quiet; Go's standard regexp engine is also linear-time.
- Nested regex groups such as `((a|b)+)+` are covered in positive fixtures across the backtracking-engine rules. Constructor forms with options are covered for C++, C#, Kotlin, Ruby, and Swift, including case-insensitive flags.
- The C/C++ graph input model now normalizes leading global qualification and accepts standard-library C input functions in `std::`, including `scanf`/`fscanf`/`sscanf`, `fgets`/`fread`/`gets`, plus `::std::getline` and `::std::cin.read`. Cross-file SQL flow fixtures cover these spellings.
- The existing language-agnostic regex-shape hint can overlap these flow findings at the same sink. A scanner regression confirms overlapping same-CWE spans collapse to one result while retaining both rule IDs.
- C and C++ CGI XSS checks also recognize a prior literal `Content-Type: text/html` output via `printf`, `puts`, or `fputs(..., stdout)`, followed by a separate tainted `printf("%s", value)` body write in the same function. The graph pass tracks the latest explicit content type; text/plain, headerless, reverse-order, and `fputs(..., stderr)` controls stay quiet. This remains a same-function, lexical-order hint and does not prove branch dominance or headers emitted by a different function.
- Verification: the full deterministic Semgrep marked-line gate passed (**1 passed**); the targeted C++ stream/input cross-file graph test passed (**12 passed**); Ruff and `git diff --check` passed.

### XPath injection coverage across remaining supported languages (2026-12-22)

- Added taint rules for Go `htmlquery`/`xmlquery`, Rust `sxd_xpath`, C/C++ libxml2 XPath evaluation and compilation, and Swift `XMLDocument.nodes(forXPath:)`. Each uses the existing shared source model for its language and carries CWE-643 metadata.
- Added positive and safe-control fixtures for all five additions, and registered their source models in the consistency test. This fills the explicit XPath rule inventory across all 13 supported languages (Java and Kotlin share their JVM rule).
- Verification: the complete deterministic Semgrep marked-line gate and shared taint-model checks passed (**6 passed**); Ruff and `git diff --check` passed. These fixture results do not establish held-out precision or exhaustive library/API coverage.

### Rust and Swift LDAP filter injection (2026-12-22)

- Added taint rules for Rust `ldap3` search filters and Swift `PerfectLDAP` search filters, using the existing shared Rust and Swift external-input models. The Swift rule matches its labeled `filter:` argument; the Rust rule follows an environment-provided filter into `LdapConn::search`.
- Added tainted-filter positives and server-controlled literal controls for both libraries. Verification: the complete deterministic Semgrep marked-line gate and shared taint-model checks passed (**6 passed**). This is fixture evidence for these APIs, not held-out precision data or coverage of every LDAP client library.

### Caught exception details in HTTP responses (2026-12-22)

- Added shared caught-exception source models for Python, JavaScript/TypeScript, and Java, plus taint sinks for common Flask/Django/FastAPI JSON responses, Express/Web response writers, and Java servlet writers. Detailed exception values reaching those response sinks are reported as LOW-confidence INFO hints under CWE-209.
- Each language has a response leak positive and a fixed generic-message safe control; JavaScript/TypeScript both have controls. The complete deterministic Semgrep marked-line gate and shared taint-model checks passed (**6 passed**). This does not establish that exception text is confidential or cover every framework response API; findings remain hints pending held-out review.

### Environment-variable reads through exact helper bindings (2026-12-22)

- Environment-variable checks now recognize identifier-based reads in all 13 supported graph languages. For these indirect reads, Aletheore's graph data-flow export follows only exact argument-to-parameter bindings; static environment names can pass through bounded helper chains across files. Ambiguous dispatch, dynamic expressions, spreads, and other inexact bindings do not create guessed reads.
- Added cross-file exact-binding regressions for environment-key helpers in all 13 supported languages, plus a two-hop Python chain and an unresolved Rust module control. Unknown calls do not create guessed reads and are surfaced as skipped indirect checks. The full environment scanner suite passed (**48 passed**); scanner and orchestrator suites passed together (**88 passed**), and those suites plus the graph data-flow edge suite passed (**148 passed**). Ruff and `git diff --check` passed. The checks remain advisory and do not infer runtime-only deployment configuration or assignments whose values are not explicit helper arguments.

### C++ namespace-qualified standard input sources (2026-12-22)

- Added `std::fgets` and `std::fread` as by-side-effect sources in the shared C++ model, matching the native graph taint API inventory. Both now have tainted-input-to-unbounded-append positives and bounded `snprintf` controls in the C/C++ memory fixtures.
- The complete marked-line gate and model consistency suite passed (**18 passed**) after updating the exact rule catalog count to **506**. Native graph-taint positives and bounded-output controls passed (**4 passed**); Ruff and `git diff --check` passed. These fixtures prove the covered standard-library spellings and controls, not every C/C++ input API or buffer-capacity condition.

### Bound parser reads while retaining large-source coverage (2026-12-22)

- Source files are now read through one shared bounded reader with a 64 MiB
  per-file budget. It requests at most `limit + 1` bytes, so a file that grows
  after discovery is rejected without loading the full contents. This keeps
  multi-megabyte files above the former 1 MiB limit analyzable while preventing
  unbounded parser reads from hostile repositories.
- The graph builder records oversized source files as unparseable. AST pattern
  search keeps matches from other files and returns each skipped path with its
  reason. Swift/Kotlin signature scans and Rust/Kotlin/PHP helper reads use the
  same budget. Repository configuration parsing, including `package.json`, now
  uses the same 64 MiB cap instead of its previous 2 MiB config-specific cap.
- Regression tests cover exact-limit reads, a simulated file growing during
  read, graph reporting, and AST search continuing past an oversized source.
  Targeted source I/O, AST-pattern, and module-graph suites passed (**116
  passed**); the combined source, AST, graph, native graph-taint, exact-edge,
  and environment-scanner batch passed (**744 passed**). Ruff and
  `git diff --check` passed. This supersedes the uncapped-source behavior recorded
  earlier in this audit.

### Inline test code is explicitly collapsed as a hint (2026-12-22)

- Semgrep finding normalization now uses the existing Tree-sitter test-node
  classifier to mark findings inside inline test functions and Rust
  `#[cfg(test)]` modules as `test_code` and `hint`. Detection is cached per
  finding file and uses the shared 64 MiB bounded source reader. Added coverage
  for inline test constructs in all 13 supported languages and a Rust module
  regression.
- The complete Semgrep scanner unit module passed (**76 passed**), including
  its real-target scan case; the deterministic rule marked-line gate and taint
  model consistency suite passed (**18 passed**). Ruff and `git diff --check`
  passed.
- A deterministic 50-finding sample from previously scanned Flask, Axum, and
  NestJS public snapshots was reclassified with the new inline-span logic. It
  marks 20/50 findings as test code, compared with 7/50 from path naming alone.
  All 50 sampled findings are still hints, and the snapshots have prior
  development/review exposure. This is a noise-classification check, not
  held-out precision evidence.
- Preliminary local-catalog scan output on the same pinned public snapshots
  contained 31 Flask, 786 Axum, and 429 NestJS findings. Registry rules were
  unavailable in this environment; the local catalog completed and the skip
  was reported in each result. These raw counts are not precision or recall
  measurements, and the replay cohort is not held out.

### Revalidate path-sensitive guard and cross-file graph taint (2026-12-22)

- The integrated path-sensitive guard engine tracks checked value identity,
  branch dominance, reassignment, helper summaries, and sink-specific
  containment. Its regression suite includes JavaScript `res.sendStatus(400)`
  and `.next()` calls as non-exits, plus multiline regex flags as weak checks.
- On the current PR #2041 head, `tests/test_graph_guard_facts.py` passed (**274
  passed**) and the native graph taint, model, and return-flow suites passed
  (**731 passed**). These results verify the graph behavior and its explicit
  controls; they do not establish held-out precision across real repositories.

### SAML signature-failure handling hint (2026-12-22)

- Added a Ruby-specific LOW-confidence INFO hint for ruby-saml's explicit
  `security[:soft] = true` setting, which suppresses exceptions from failed
  signature or certificate validation. The rule does not infer authentication
  reachability or whether the caller separately rejects invalid responses.
- Positive `true` forms and safe `false`/signed-assertion controls are included.
  The complete deterministic catalog fixture and taint-model suites passed
  (**18 passed**), including the marked-line and safe-control gate. This is a
  library-specific candidate, not broad SAML coverage or held-out precision.

### Align config parsing with large-source and hostile-corpus bounds (2026-12-22)

- The opt-in 100,000-file hostile corpus exposed a stale 2 MiB config cap on
  repository manifests: its 5 MiB valid `package.json` was skipped even though
  source and AST scans now accept files up to 64 MiB. Config readers now use the
  shared 64 MiB limit, retaining a bounded `limit + 1` read and explicit skip
  evidence above that threshold. The corpus assertion now requires the 5 MiB
  manifest to be readable under the shared cap.
- The first stress run therefore failed on an assertion that encoded the old
  config cap. After sharing the 64 MiB bounded reader, the large-manifest unit
  regression passed (**1 passed**) and the full opt-in hostile-repository
  corpus passed (**2 passed in 242.43s**). The result covers the generated
  100,000-file repository and its malformed, oversized, mutating, symlink,
  deep-tree, large-line, and call-graph inputs within the child limits; it is
  still one generated corpus, not a universal resource guarantee.

### Current DAST and SCA integration verification (2026-12-22)

- `tests/test_dast.py`, `tests/test_dependency_lockfile_scanner.py`, and
  `tests/test_sca_reachability.py` passed together (**275 passed**), including
  a loopback HTTP application exercising the bounded DAST engine. The run
  required local-network permission for its test server to bind `127.0.0.1`.
- DAST report import, CLI, MCP target guard, and dashboard integration checks
  passed (**28 passed**, 206 unrelated tests deselected). These checks validate
  this focused surface; they do not represent the full test suite or prove
  external CI success.
- Native graph flow CLI, AIR persistence/output hardening, and exact-edge
  integration suites passed (**76 passed** across `test_code_graph_cli.py`,
  `test_dataflow_hardening.py`, and `test_graph_dataflow_edges.py`). These
  checks exercise the graph data-flow feature through the user-facing CLI as
  well as its edge representation.
- The static-analysis orchestration and scanner-exclusion suites passed
  (**47 passed**), checking that combined findings and scanner skip behavior
  remain intact when the graph-backed, Semgrep, dependency, and other static
  checks are selected together.

### Repair Go graph-taint return and field propagation (2026-12-23)

- The cross-language return-flow gate exposed three Go regressions. The Go
  grammar's named return list uses a `parameters` node, direct assignments use
  `assignment` nodes, and composite literals expose keyed values under a
  `value` field. Missing these shapes dropped a bare-return flow, dropped a
  slice append flow, and widened a tainted constructor field to a constant
  sibling field.
- Go graph taint now models those grammar shapes while retaining field-level
  constructor precision. The full return-flow suite passed (**159 passed**);
  the combined SCA reachability, shared taint-model, and return-flow gate passed
  (**326 passed**). Ruff and `git diff --check` passed. This validates the
  covered Go shapes and existing safe controls, not every Go alias or struct
  mutation pattern.

### Close Go path-guard and malformed-sibling proof gaps (2026-12-23)

- Go `if_statement` nodes label the alternate body `else`; the shared guard
  interpreter now reads that field alongside grammars' `alternative` field, so
  a validation that fails into a terminating branch protects the sink in the
  surviving else branch.
- Go files with unrecoverable syntax and no function node are now reported as
  skipped. Their unknown package declarations conservatively disable builtin
  `panic` proofs. Recoverable file errors continue to report the specific
  malformed function while retaining clean sibling functions.
- The full graph-taint, path-sensitive guard, and return-flow suites passed
  (**963 passed**). Ruff and `git diff --check` passed. This checks explicit
  branch and parse-error cases; it does not prove every Go parser recovery or
  package-shadowing shape.

### Remove the default source-file scan size cap (2026-12-23)

- This supersedes the earlier 64 MiB source-reader cap recorded above.
- The shared source reader now reads the complete file by default; callers that
  need a format-specific bound can still pass an explicit byte limit. Core
  source parsing, AST pattern search, Semgrep finding-source reads, and
  repository config parsing no longer inherit a 64 MiB default cap. JavaScript
  directory resolution also reads `package.json` manifests above its former
  1 MB limit.
- Pytest's global timeout remains disabled (`timeout = 0`); no new outer test
  timeout was added. A unit test verifies the default reader performs an
  unbounded read, and a package-resolution regression uses a manifest larger
  than 1 MB. The source I/O, graph, AST-pattern, JavaScript resolution, and
  config-detection suites passed (**219 passed**). The Semgrep scanner module
  passed 77 cases, including its greater-than-1 MB
  target test; two real parser-recovery cases initially hit environment
  settings-path errors and then passed on a targeted rerun (**2 passed**,
  296.05 seconds) with the CA bundle and temporary Semgrep paths configured.
  Ruff and `git diff --check` passed. The whole parser/graph suite was not run.

### Remove the language-checker aggregate source-byte cap (2026-12-23)

- The native language-checker inventory retained an 8 MiB aggregate source
  budget after the shared source reader's per-file cap was removed. That meant
  large files could be omitted from L1-L3 checks even though the scanner's
  ordinary source path accepted them. Removed the byte budget; the separate
  500-file inventory limit remains explicit and reported.
- Added an inventory regression with a Python source larger than 8 MiB and a
  later small file; both are included and no byte-budget skip is emitted.
  The language-checker module passed (**17 passed**). This is coverage
  evidence for inventory behavior, not a run of language checkers on the large
  source.

### Recognize bounded retry counters by name (2026-12-23)

- The generic retry rules recognized `attempts < N` and `maxRetries`, but
  missed common counters such as `retry_count < 3`. This could classify a
  finite retry loop as unbounded. Both the unbounded-retry and missing-backoff
  rules now recognize retry-named counters compared with integer limits in
  either direction.
- Added Python fixtures for capped retry counters with and without backoff.
  Semgrep 1.177.0 ran both rules on the fixture: the two capped no-backoff
  loops matched only the missing-backoff rule, the sleep-protected loop stayed
  quiet, and the existing unbounded loop still matched the unbounded rule.
  This verifies the covered counter forms, not arbitrary retry-state logic.

### Remove IDOR hint source and handler size caps (2026-12-23)

- The route-parameter object-lookup hint still skipped handler files above
  512,000 bytes and truncated extracted bodies at 128,000 bytes. It now reads
  the complete source and asks the shared handler extractor for the complete
  body. Other callers retain the extractor's existing default bound.
- Added a regression with a Python handler larger than both previous limits
  and an object lookup after the old body boundary. The webhook/route security
  scanner, OpenAPI contract, and upload scanner suites passed together
  (**35 passed**); Ruff and `git diff --check` passed.
  This verifies the large Python handler case and supported-language route
  lookup fixtures, not arbitrary handler syntax at every source size.

### Remove route webhook, authorization, and upload source caps (2026-12-23)

- Mapped webhook-signature, route-sibling authorization, and upload checks also
  stopped after 512,000 source bytes and inherited the 128,000-byte handler
  extraction limit. They now read complete source files and request complete
  handler bodies; route-count limits remain unchanged.
- Added large-source/late-handler controls for webhook signature validation,
  auth sibling comparison, and upload type/size/filename validation. The
  webhook, OpenAPI, and upload scanner suites passed together (**37 passed**).
  Ruff and `git diff --check` passed. These cases validate the supported Python
  paths and existing cross-language fixtures, not every framework's large
  handler syntax.

### Remove lock-order source-byte budgets (2026-12-23)

- The native lock-order graph pass previously skipped any source over 2 MiB or
  after 32 MiB of cumulative input. Removed both byte budgets and retained the
  visible 5,000-file inventory cap. The scanner still reports `bytes_scanned`
  as the actual number of bytes read.
- Added a Python lock-order inversion fixture with a source larger than 2 MiB.
  Lock-order, webhook, OpenAPI, and upload scanner suites passed together
  (**132 passed**); Ruff and `git diff --check` passed. This validates the
  previous byte-limit case and existing language fixtures, not arbitrary huge
  repository resource behavior.

### Remove feature-flag source byte budgets (2026-12-23)

- Feature-flag drift scanning previously excluded each source/config file over
  256,000 bytes and stopped after 32 MiB total input. Removed both byte
  budgets; the 5,000-file and 20,000-directory inventory caps remain explicit.
- Added a source fixture larger than the old per-file limit with its undefined
  flag use at the end. The feature-flag, lock-order, webhook, OpenAPI, and
  upload scanner suites passed together (**138 passed**); Ruff and
  `git diff --check` passed. This covers the former source-file-size boundary,
  not all large configuration formats.

### Remove migration and model source byte budgets (2026-12-23)

- Migration safety analysis still dropped files above 1 MB and stopped at
  32 MiB cumulative input. Its migration inventory and Django model inventory
  now read source without byte caps; their file and directory count limits
  remain.
- Added a SQL migration larger than 1 MB with a destructive operation. The
  suite also includes a Django model source larger than 1 MB with a field
  after the old read boundary. The migration scanner suite passed (**12
  passed**); these regressions cover the former SQL and Django source limits.

### Remove SQL and ORM index source byte budgets (2026-12-23)

- SQL schema/index checks retained a 2 MiB per-file limit and a 32 MiB total
  limit for ORM model parsing. Removed both byte limits while retaining the
  20,000 candidate SQL/source-file cap and the 2,000 ORM-file cap.
- Added SQL and SQLAlchemy model fixtures larger than 2 MiB with the missing
  index evidence at the end. The schema index scanner suite passed (**53
  passed**); Ruff and `git diff --check` passed. These cases target the former
  SQL/ORM source boundaries, not all database dialect semantics.

### Remove parser-cap hint source byte budgets (2026-12-23)

- The sibling parser-cap hint scanner stopped after 2 MiB per file and 32 MiB
  total. Removed those byte budgets while keeping the visible 5,000-file cap.
- Added a >2 MiB Python source with the uncapped sibling parser after the old
  boundary. The parser-cap scanner suite passed (**16 passed**); the new
  large-source regression passed separately as well. Schema-index and
  migration-safety suites passed (**53** and **12 passed**, respectively) in
  their focused runs. Ruff and `git diff --check` passed. The initial combined
  run used an earlier 100,000-line fixture and has not returned yet; no result
  from that run is counted as passing evidence. The smaller one-line padding
  fixture avoids that excessive parser workload.

### Remove environment-variable source byte budgets (2026-12-23)

- Environment-variable analysis skipped source/config files above 256,000 bytes
  and stopped after 16 MiB total. Removed both byte budgets while retaining the
  2,000-file inventory cap.
- Added a >256,000-byte Python source with an environment read at the end, and
  updated the skip-control test to exercise the file-count cap. The
  environment-variable scanner suite passed (**49 passed**); Ruff and
  `git diff --check` passed. This covers the former source-file boundary and
  supported-language fixtures.

### Remove event-contract source byte budgets (2026-12-23)

- Event producer/consumer comparison skipped files over 256,000 bytes and
  stopped at 32 MiB aggregate input. Removed both byte budgets; the 5,000-file
  and 20,000-directory traversal caps remain explicit.
- Added a >256,000-byte source with an unmatched event producer at the end.
  The event-contract scanner suite passed (**5 passed**); Ruff and
  `git diff --check` passed. This tests the former source boundary and
  supported-language event fixtures.

### Remove duplicate-code source byte budgets (2026-12-23)

- Duplicate-code analysis skipped files over 2 MiB and stopped after 64 MiB
  total. Removed both byte budgets while retaining the 10,000-file and
  250,000-candidate block caps.
- Added two identical Python blocks in source files larger than 2 MiB. The
  duplicate-code suite passed (**17 passed**); this covers the old per-file
  source limit and existing supported-language fixtures.

### Remove internationalization source byte budgets (2026-12-23)

- Translation-key analysis skipped source/catalog files above 256,000 bytes
  and stopped after 16 MiB total. Removed both byte budgets while retaining the
  2,000-file and 20,000-directory inventory caps plus YAML structure limits.
- Added a >256,000-byte source with a missing-locale key at the end.
  The internationalization scanner suite passed (**10 passed**); Ruff and
  `git diff --check` passed. This targets the old source-file limit and keeps
  the YAML alias/depth safety controls.

### Remove error-handling source byte budget (2026-12-23)

- Error and exception inventory skipped any source file above 2 MiB. Removed
  this per-file byte budget; the existing output caps still bound emitted
  types, raise sites, and handlers.
- Added a Python source file larger than 2 MiB whose exception class appears at
  the end, so the regression proves scanning continues through the full file.
  The error-handling suite passed (**40 passed**); Ruff and
  `git diff --check` passed.

### Remove endpoint-client source byte budget (2026-12-23)

- Cross-service route impact mapping skipped source files above 512,000 bytes.
  Removed the per-file byte cap while retaining the 4,000-file, 500-route, and
  1,000-impact limits.
- Added a >600,000-byte Python client with the literal route call at the end;
  the endpoint-client suite passed (**20 passed**); Ruff and `git diff --check`
  passed.

### Remove CLI documentation byte budgets (2026-12-23)

- CLI documentation analysis skipped Markdown files above 512,000 bytes and
  stopped after 8 MiB aggregate. Removed both byte budgets while retaining the
  1,000-document inventory cap.
- Updated the large-document regression to place a stale command after the old
  512,000-byte boundary. The CLI documentation suite passed (**6 passed**);
  Ruff and `git diff --check` passed.

### Remove dead-code source byte budget (2026-12-23)

- Dead-code analysis used a shared 2 MiB text reader for repository sources and
  root project metadata. Removed the byte budget so full source files reach
  language-specific analyzers.
- Added a direct reader regression above 2 MiB with a sentinel at end of file.
  The dead-code suite passed (**113 passed**); Ruff and `git diff --check`
  passed.

### Remove schema migration byte budgets (2026-12-23)

- Schema dialect config and migration replay used 2 MiB read limits. Removed
  those source-document limits while keeping per-statement output summaries
  bounded.
- Added a >2 MiB SQL migration with a table declaration after the old cutoff.
  The schema-map suite passed (**63 passed**); Ruff and `git diff --check`
  passed.

### Remove code-locator source byte budgets (2026-12-23)

- Repository code lookup skipped files above 1,000,000 bytes in both fallback
  matching and snippet rendering. Removed those limits; rendered snippets stay
  bounded by existing output line and character caps.
- Added a >1,000,000-byte source with searched identifiers at the end and
  verifies both ranking and snippet output. The code-locator suite passed
  (**12 passed**); Ruff and `git diff --check` passed.

### Remove manifest and YAML byte budgets (2026-12-23)

- Dependency manifest reads and the shared safe YAML loader rejected documents
  above 2 MiB. Removed byte-only limits while keeping YAML event, alias,
  expanded-node, and nesting budgets.
- Added a large JSON manifest with its dependency after the old boundary and a
  large YAML document with a value at the end. The safe-YAML and dependency
  lockfile suites passed (**62 passed**); Ruff and `git diff --check` passed.

### Remove search-index source byte budget (2026-12-23)

- Search-index chunk construction skipped source above 2 MiB. Removed the
  per-file source cap; chunk line and character budgets still bound index
  entries.
- Added a >2 MiB Python file whose indexed function appears at the end.
  The targeted search-index regression pair passed (**2 passed**); Ruff and
  `git diff --check` passed.

### Remove Bandit source byte budget (2026-12-23)

- Bandit's B608 precision filter read at most 2 MiB of source, which could
  turn a suppressible HTML/JavaScript false positive into a reported SQLi
  candidate when the relevant code was later in a large file. Removed the
  source-byte cap.
- Added a >2 MiB HTML/JavaScript-shaped source with the B608 candidate at its
  end and verifies the precision filter still suppresses it. Focused test
  suite passed (**17 passed**); Ruff and `git diff --check` passed.

### Remove usages fallback source byte budget (2026-12-23)

- The non-Git usage graph fallback skipped source files above 1,000,000 bytes.
  Removed the cap so it can find calls at the end of large files.
- Added a >1,000,000-byte source with the requested symbol occurrence at the
  end. The usages suite passed (**14 passed**); Ruff and `git diff --check`
  passed.

### Remove Terraform source byte budget (2026-12-23)

- Terraform resource reference analysis skipped `.tf` files above 2 MiB.
  Removed the per-file source cap while retaining the resource-site and edge
  output limits.
- Added a >2 MiB Terraform file whose resource declarations and reference are
  after the old cutoff. The Terraform reference suite passed (**3 passed**);
  Ruff and `git diff --check` passed.

### Remove API protocol client source byte budgets (2026-12-23)

- gRPC and GraphQL client mapping skipped source files above 2 MiB across
  contract calls, client documents, and fragment discovery. Removed those
  byte checks while retaining file, call, link, and import-count limits.
- Added a >2 MiB standalone GraphQL client document with its operation after
  the old cutoff. The API protocol client suite passed (**44 passed**); Ruff
  and `git diff --check` passed.

### Remove cross-file HTTP client source byte budgets (2026-12-23)

- HTTP client route mapping, URL constants, and imported wrapper analysis used
  2 MiB limits across supported languages. Removed those byte checks while
  retaining endpoint, call, path traversal, and graph-depth/output limits.
- Added large Python and Ruby source regressions with client calls and module
  declarations after the old cutoff. The complete HTTP client test module
  passed (**271 passed**). Ruff reports 23 pre-existing F841/E701/F601 issues
  in this large module; comparing the untouched branch version produces the
  same findings. Ruff with those baseline categories excluded and
  `git diff --check` passed.

### Remove service catalog byte budgets (2026-12-23)

- Backstage catalog scanning used 1 MB per-file and 10 MB aggregate budgets.
  Removed both while retaining the 2,000-file and 10,000-entity limits; YAML
  parsing still uses the shared event, depth, alias, and node budgets.
- Added a >1 MB catalog file with its service entity after the old cutoff.
  The contract-discovery suite passed (**4 passed**); Ruff and
  `git diff --check` passed.

### Remove environment graph source byte budget (2026-12-23)

- Environment declaration and source-read discovery skipped files above 2 MiB.
  Removed the byte limit while keeping regular-file and symlink checks.
- Updated the former oversized-file skip control to prove a use after the old
  limit is found while a symlink remains excluded. The focused tests passed
  (**4 passed**); Ruff and `git diff --check` passed.

### Remove symbol-source and caller-search byte budgets (2026-12-23)

- CLI/MCP symbol-source extraction and blast-radius caller confirmation stopped
  reading source after 2 MiB. Removed those caps so a symbol or call at the
  end of a large file remains available.
- Added a >2 MiB symbol-source regression with the complete function after the
  old cutoff. The query suite passed (**74 passed**); Ruff and
  `git diff --check` passed.

### Remove OpenAPI source byte budgets (2026-12-23)

- OpenAPI specs, client/response shape sources, and route handler extraction
  used 1 MB, 512 KB, and 128 KB byte caps. Removed those caps while keeping
  spec/client file counts and YAML structure budgets.
- Added regressions for a >1 MB OpenAPI spec and a handler after the former
  handler limit. The OpenAPI contract suite passed (**24 passed**); cross-
  scanner integration exposed three callers of the shared handler extractor
  still passing the removed byte-budget argument. Updated IDOR, upload, and
  webhook callers to use complete bodies. The OpenAPI, upload, and webhook
  suites passed (**39 passed**), along with the two evidence route regressions.

### Remove test-assertion source byte budgets (2026-12-23)

- Test assertion review skipped test files above 2 MiB and stopped at 32 MiB
  aggregate. Removed both byte budgets while keeping the 5,000-file cap.
- Added 17 >2 MiB test files totaling over the previous aggregate limit, with
  assertion-free test functions at the end. The test-assertion suite passed
  (**32 passed**); Ruff and `git diff --check` passed.

### Remove finding-fingerprint source byte budget (2026-12-23)

- Static finding deduplication fingerprints stopped reading source after 2 MiB,
  leaving findings later in a large file without a stable content identity.
  Removed the byte limit; the fingerprint still hashes only the finding line
  and its immediate context.
- Added a large-file regression with the finding line after the old cutoff.
  The focused fingerprint tests passed (**2 passed**); Ruff and
  `git diff --check` passed.

### Remove Rails model source byte budgets (2026-12-23)

- Rails association graph extraction skipped model files above 1 MB and
  stopped after 50 MB aggregate. Removed both budgets.
- Added a 51-file regression totaling over 50 MB, including one file over
  1 MB, and verifies every source reaches the association extractor. The
  regression and both previously failing route integration cases passed
  (**3 passed**); Ruff and `git diff --check` passed.

### Remove CODEOWNERS attribution byte budget (2026-12-23)

- Owner resolution previously truncated `.github/CODEOWNERS` at 512 KB, which
  could hide later matching ownership rules. Removed the cap and added a
  regression with the matching rule after 512 KB of comments. The evidence
  resolution suite passed (**34 passed**); Ruff and `git diff --check` passed.

### Remove changed-manifest SCA byte budget (2026-12-23)

- Shield dependency-diff analysis returned no content for working-tree
  manifests above 2 MB, preventing dependency additions late in large
  manifests from being compared. Removed the read cap and added a regression
  for a manifest over 2 MB. The Shield dependency suite passed (**142
  passed**); Ruff and `git diff --check` passed.

### Remove endpoint and TypeScript config source budgets (2026-12-23)

- API route extraction skipped source files above 2 MB across 13 extraction
  paths. Removed the shared source cap and added a late-route regression.
- JS/TS graph resolution ignored tsconfig files above 2 MB, losing `paths`
  aliases. Removed the config cap and added a >2 MB alias regression. The
  endpoint suite passed (**159 passed**) and JS graph suites passed (**34
  passed**). Ruff passed with the two pre-existing E731 findings excluded;
  `git diff --check` passed.

### Remove environment and Rust resolver source budgets (2026-12-23)

- Environment read analysis skipped source files above 2 MB. Removed that
  limit and added a late-read regression.
- Rust workspace, module, and macro resolution truncated source and manifest
  reads at 2 MB. Removed these limits and added a late `pub use` regression.
  Environment and Rust resolver suites passed (**57 passed**); Ruff and
  `git diff --check` passed.

### Remove ORM migration source budget (2026-12-23)

- Django, Alembic, and Rails migration extraction read only the first 2 MB of
  each source. Removed that cutoff and added a Django migration regression
  with the operation after 2 MB. The migration safety suite passed (**13
  passed**); Ruff and `git diff --check` passed.

### Remove C# project and OpenAPI route document budgets (2026-12-23)

- C# project graph extraction refused project files above 2 MB. Removed the
  byte ceiling while retaining DOCTYPE/entity rejection; a >2 MB project
  reference regression passes.
- OpenAPI route extraction ignored documents above 4 MB. Removed the parser
  byte ceiling and added a late route regression. The C# project, endpoint,
  and OpenAPI suites passed (**190 passed**); Ruff and `git diff --check`
  passed.

### Remove AsyncAPI document byte budgets (2026-12-23)

- AsyncAPI documents and local references were individually capped at 4 MB,
  with a 32 MB aggregate budget. Removed those byte limits and added a
  regression resolving an operation through two >4 MB documents. AsyncAPI
  and event contract suites passed (**10 passed**); Ruff and `git diff
  --check` passed.

### Remove secret scan file-size ceiling (2026-12-23)

- Secret scanning and Shield changed-file selection omitted regular text
  files above 10 MB. Removed the per-file ceiling, updated the walker
  equivalence fixture, and added a >10 MB file with a credential after the
  former limit. Secret, walker, and Shield guard suites passed (**246
  passed**); Ruff and `git diff --check` passed.

### Remove dependency manifest SCA byte ceilings (2026-12-23)

- Vulnerability pin extraction read at most 2 MB from dependency manifests
  and 64 MB from npm package JSON. Removed both ceilings and added a Python
  manifest regression with a pin after 2 MB. The vulnerability suite passed
  (**135 passed**); Ruff and `git diff --check` passed.

### Collapse duplicate Semgrep findings at one sink (2026-12-23)

- Exact path, line, and CWE matches from two Semgrep rules previously remained
  separate findings even when both referred to one sink. Same-engine Semgrep
  duplicates now retain the first row, list the second rule in
  `also_matched_by`, and preserve its evidence. Distinct CWEs, locations,
  tools, and graph candidates remain independent. The orchestrator suite
  passed (**42 passed**); Ruff and `git diff --check` passed.

### Apply path-sensitive safe-flow proofs in SAST output (2026-12-23)

- Native graph-taint findings carried `guard.status: proven`, but orchestration
  did not consume the proof, leaving validated flows in actionable findings.
  Proven flows now move to `guarded_flows` for retained evidence, while
  unguarded and unknown findings stay actionable. Route-added graph candidates
  use the same partition.
- Added an orchestration regression that checks actionable tier counts and
  retained guard evidence. The graph-taint and orchestrator suites passed
  (**573 passed**); the guard-facts and orchestrator suites passed (**317
  passed**). Ruff and `git diff --check` passed. These checks cover plumbing
  and explicit guard cases, not held-out precision.
- The integration is now versioned in AIR as optional
  `security.static_analysis.guarded_flows`, and the CLI summary includes its
  count. A regression covers the route-annotation pass as well as initial
  scanner output. AIR, CLI, orchestrator, and evidence suites passed (**202
  passed**). The local environment needed its declared `tree-sitter-golang`
  dependency installed before end-to-end scans could run.

### Correct Go helper guard proofs (2026-12-23)

- Guard revalidation exposed a lost Go `if` initializer: `if err := validate(x);
  err != nil { return }` did not carry the helper's success-only validation
  summary into the success branch. The Go tree-sitter field is
  `init_statement`, so the structured interpreter now evaluates it alongside
  other languages' `initializer` fields.
- The same run showed unresolved method calls on `&pkg.Type{}` and
  `new(pkg.Type)` receivers were reported unguarded even when that type's
  method exists in the repository. Qualified Go type expressions are now
  resolved to their declared type name for uncertainty tracking, keeping these
  cases `unknown` when the method call graph edge is missing.
- The targeted regressions passed (**3 passed**); the full graph guard facts,
  helper, and static-analysis orchestrator suites passed (**486 passed**).
  Ruff and `git diff --check` passed.

### Close PHP XML entity-expansion gaps (2026-12-23)

- The PHP XML rule only caught `libxml_disable_entity_loader(false)`. It now
  also catches `LIBXML_NOENT` and `LIBXML_DTDLOAD` supplied to SimpleXML and
  `DOMDocument::load`/`loadXML`, including flag combinations. Fixtures cover
  each parser API and retain quiet controls for disabled entity loading and
  default parser options.
- The uncapped deterministic catalog fixture run passed (**1 passed**),
  confirming every marked rule hit and no unmarked hit after materializing the
  shared taint models.

### Recognize PHP retry backoff calls (2026-12-23)

- The retry-loop hint treated a capped PHP loop with `usleep()` as missing
  backoff because its delay matcher only recognized `sleep()`. Added
  `usleep()` and `time_nanosleep()` to delay recognition; the existing PHP
  fixture verifies the delayed loop stays quiet while no-delay loops still
  alert. The full deterministic catalog fixture run passed (**1 passed**).

### Ignore comments and strings in route-auth hints (2026-12-23)

- The route authorization sibling heuristic searched raw handler text. A
  comment or string containing `authenticate`/`require_auth` could therefore
  hide an unprotected route. It now masks comments and quoted literals while
  preserving line boundaries before evaluating auth signals.
- Added a route regression with a genuinely protected sibling and an open
  handler whose only auth-like text is in a comment and string. The full
  webhook/signature/route-auth/IDOR suite passed (**10 passed**); Ruff and
  `git diff --check` passed.
- A language matrix now verifies comment/string masking for every supported
  language, including Rust raw strings and C# verbatim strings. The expanded
  suite passed (**11 passed**).
- FastAPI dependency recognition now masks the handler declaration too, so a
  string default such as `label="Depends(get_current_user)"` cannot stand in
  for a real dependency. That regression brings the route-auth scanner suite
  to **12 passed**.

### Suppress explicitly owner-scoped IDOR lookup hints (2026-12-23)

- IDOR route lookup hints now stay quiet when the same lookup binds an owner,
  user, tenant, account, or organization field to a recognized current-principal
  expression. The check is intentionally narrow: both the ownership binding and
  principal expression must occur inside the lookup arguments.
- A regression keeps hints for unscoped lookups even when comments or unrelated
  string values mention owner and requester expressions. The webhook/signature,
  route-auth, and IDOR scanner suite passed (**13 passed**); Ruff and
  `git diff --check` passed. This check recognizes explicit same-query filters;
  it does not prove authorization implemented in separate statements or helpers.

### Require code evidence for IDOR owner-scoped lookup hints (2026-12-23)

- Tightened owner-scoped lookup recognition to blank quoted literals and
  comments before looking for an owner/tenant binding and current principal in
  the same call. This prevents text such as `label="owner=request.user"` from
  suppressing a hint when no ownership predicate is present.
- The route lookup regression now includes that deceptive string alongside an
  unscoped lookup and a genuine owner filter. The scanner suite passed (**13
  passed**); Ruff and `git diff --check` passed. Quoted field-name query keys
  are conservatively not used as proof of ownership.

### Detect common Python archive extraction aliases (2026-12-23)

- The decompression-bomb review hint recognized archive extraction only when
  the receiver had an archive-like name, and missed the standard library's
  `shutil.unpack_archive` API. It now recognizes `unpack_archive()` and
  generic receiver names on Python's `extractall()`/`extract_all()` methods.
- Added a fixture for an imported `unpack_archive` alias and a `ZipFile` held
  in the common `zf` variable. Semgrep 1.177.0 reported both marked cases with
  no rule errors; the full deterministic catalog fixture gate passed (**1
  passed**). These remain LOW-confidence review hints because generic method
  names do not establish archive type or attacker control.

### Recognize Java archive streams copied with Files.copy (2026-12-23)

- Java archive entries are often expanded through `Files.copy(zipInputStream,
  destination)` instead of `transferTo`. The decompression-bomb hint now
  recognizes `Files.copy` when its source uses a conventional archive-stream
  identifier (`zipInputStream`, `zis`, `gzipInputStream`, and related forms).
- Added a positive fixture for `zipInputStream` and a quiet control for an
  ordinary `InputStream`; Semgrep 1.177.0 reports only the archive-stream case.
  Full catalog verification follows before this change is pushed. The rule
  remains a LOW-confidence naming-based review hint.

### Cover Python framework response constructors for exception leaks (2026-12-23)

- The CWE-209 Python taint rule now treats FastAPI/Starlette
  `PlainTextResponse` and `JSONResponse`, Flask `make_response`, and generic
  `Response` calls as HTTP sinks alongside existing Flask and Django forms.
- Added exception-derived positive fixtures for each response family and a
  fixed-message `PlainTextResponse` control. Full deterministic catalog
  verification is running; the rule remains a LOW-confidence hint because
  framework and response-wrapper coverage is not exhaustive.

### Cover Spring ResponseEntity exception leak chains (2026-12-23)

- The Java CWE-209 sink model now recognizes Spring's
  `ResponseEntity.status(...).body(...)` pattern, plus status/body and
  status/entity response builder chains. This covers common framework response
  paths that did not use `HttpServletResponse.getWriter()` or the constructor
  form.
- Added a Spring-style leaked `getMessage()` case and a fixed public-message
  control. Full deterministic catalog verification follows; confidence remains
  LOW because this is syntax-level sink coverage.

### Add Go request header and route parameter sources to header/log injection

- The Go header/log injection taint rule now models standard-library
  `Request.Header.Get`, `Request.Header.Values`, and `Request.PathValue` in
  addition to query and form inputs.
- Added positive response-header and structured-log cases for header and route
  values, plus a fixed-value control after reading a request header. The
  deterministic catalog gate is running to verify marked hits and safe
  controls across the shared catalog.

### Include asynchronous Node whole-file reads in R23 hints

- The JavaScript/TypeScript whole-file read hint recognized `fs.readFile` and
  `fs.readFileSync`, but missed the common `fs.promises.readFile` form. The
  generic rule now recognizes both promise and synchronous namespaces.
- Added JavaScript and TypeScript positives for `fs.promises.readFile` and
  streaming `createReadStream` controls that remain quiet. Full deterministic
  catalog verification follows.

### Detect weak script directives in DAST Content-Security-Policy headers

- The bounded DAST scanner previously treated any `Content-Security-Policy`
  header as present protection. It now emits a low-impact `weak-script-csp`
  observation for an effective script policy that permits `unsafe-eval`,
  unrestricted inline scripts without a nonce/hash, wildcard script sources,
  or has no effective `script-src`/`default-src` directive.
- Directive evaluation distinguishes `script-src-elem` from `script-src`:
  inline and loaded script sources use the former when present, while
  `unsafe-eval` is checked against `script-src` or its `default-src` fallback.
  Tests cover weak policy, a nonce-protected inline policy, split directives,
  and a policy with no script directive. The complete DAST module passed (**125
  passed**) with loopback access; Ruff and `git diff --check` passed. This is a
  response-header observation and does not establish exploitability.

### Respect CSP directive fallback and multiple enforcing headers in DAST

- Refined weak-CSP evaluation for `script-src-attr`, distinct `unsafe-eval`
  fallback rules, and multiple enforcing CSP headers. A risky script capability
  is reported only when every enforcing policy permits it, so a strict policy
  cannot be mistaken as weakened by a separate permissive header.
- Added controls for inline event-handler policy, `script-src-elem` alongside
  `script-src 'unsafe-eval'`, and strict-plus-weak duplicate policies. The
  focused regression and full DAST module passed (**125 passed**) with loopback
  access; Ruff and `git diff --check` passed.

### Stream secret scanning without a file-size ceiling (2026-12-23)

- The full-tree secret scanner now matches its line-oriented credential
  patterns against read-only memory-mapped files. It no longer creates a
  Python string copy of every complete source file or line. Very large matched
  values are hashed in 1 MiB chunks and remain visible as findings; they are
  not downgraded based on placeholder heuristics that require materializing or
  compressing the full value. Private-key body context is checked through the
  mapped input with a three-nonblank-line lookahead.
- Existing secret-format, redaction, placeholder, newline, and baseline cases
  remain covered. Added regressions for a 1.2 MB credential value on one line
  and mixed CR/CRLF line endings. The secret scanner suite passed (**88
  passed**); Ruff and
  `git diff --check` passed. This bounds Python-side copies for the secret
  scanner while preserving scans of files larger than the former 1 MB limit.

### Stream YAML inputs in dependency lock scanning (2026-12-23)

- Added `safe_load_file` to pass seekable UTF-8 file streams through the
  existing event, depth, alias, and expanded-node validation. PyYAML reads the
  stream incrementally, avoiding a separate full-file string allocation.
- Pubspec manifests, YAML lockfiles, and Backstage catalog files now use
  stream-backed YAML APIs. Added tests for incremental reads, file-backed
  multi-document loading, and existing YAML budgets. The YAML, catalog, and
  dependency-lock scanner suites passed (**69 passed**); Ruff and
  `git diff --check` passed. A single oversized YAML scalar is still
  materialized by PyYAML during parsing, so this change does not claim a hard
  memory bound for adversarial scalar sizes.

### Detect Java recursion through braceless branches and early returns (2026-12-23)

- The Java unbounded-recursion rule now recognizes braceless `if`, `while`,
  and `for` bodies, recursion in an `else` branch, and non-void early-return
  base cases. Its overload-dispatch exclusion now applies to the casted
  dispatch call itself, so it no longer hides other recursive calls in the
  same method.
- Added fixture coverage for each missed shape and a safe overloaded-dispatch
  control. The full deterministic Semgrep fixture scan passed (**1 passed,
  28.22s**), with no unexpected findings; `ruff check` and
  `git diff --check` passed.

### Cover `toml.load` parse errors in recursion handling rule (2026-12-23)

- Added the `toml.load` / `toml.TomlDecodeError` case to the missing
  `RecursionError` rule, matching its existing `toml.loads` coverage. Added a
  regression fixture where deeply nested decoded data is walked after parsing.
- The full deterministic Semgrep fixture scan passed (**1 passed, 29.97s**),
  including the safe controls. Ruff and `git diff --check` passed.

### Cover Ruby file reads across common loop forms (2026-12-23)

- The Ruby file-read-in-loop hint now recognizes brace-form `each`, `while`,
  `for`, `times`, `map`, and `loop` blocks, as well as `File.open(...).read`
  without parentheses. Added fixture cases for each form and a loop with no
  file read as a safe control.
- The full deterministic Semgrep fixture scan passed (**1 passed, 29.58s**),
  with all expected findings and no safe-control hits. Ruff and
  `git diff --check` passed.

### Preserve IDOR owner checks through language-specific syntax (2026-12-23)

- IDOR lookup filtering now masks comments and literals according to the
  handler language. Python floor division and triple-quoted strings no longer
  hide owner checks; JavaScript private fields and regex literals no longer
  start phantom comments or quotes. Call-boundary matching uses the same
  masker and stays within the existing 2 KiB argument window.
- Added regressions for all four review cases. The complete route-auth,
  webhook, and IDOR scanner module passed (**17 passed**); Ruff and
  `git diff --check` passed.

### Stream Terraform source into the HCL parser (2026-12-23)

- Terraform reference scanning now memory-maps each `.tf` file and passes
  64 KiB slices to tree-sitter's read callback. It no longer creates and
  retains a complete Python `bytes` copy for every Terraform source file; the
  second pass also reopens the mapping instead of retaining raw inputs.
- The >2 MiB reference regression now fails if `Path.read_bytes` is used. The
  Terraform reference suite passed (**3 passed**); Ruff and `git diff
  --check` passed. Tree-sitter still constructs a full syntax tree, so this
  bounds raw-input copies but does not establish a hard AST memory ceiling for
  adversarial high-node-count files.

### Seed framework request objects in native graph taint (2026-12-23)

- Python route handlers now seed implicit FastAPI scalar/body parameters and
  Django request parameters before cross-file helper calls. FastAPI dependency
  and security injections and response/background-task objects remain
  untainted.
- JavaScript and TypeScript route handlers now seed request objects passed to
  cross-file helpers for Express, Fastify, Koa, and Hono. Response and
  continuation parameters are not used as request sources. Positive tests
  cover all four framework models and a typed TypeScript Fastify handler; safe
  controls cover dependency injection and an Express response parameter.
- Go route handlers now seed typed Gin, Echo, and Fiber contexts and standard
  `go_net_http` request objects passed to cross-file helpers; a `net/http`
  response-writer safe control remains quiet. The standard-library test obtains
  its `go_net_http` endpoint from the real route mapper before checking taint.
- Java route handlers now seed `HttpServletRequest` parameters for Spring,
  Servlet, and JAX-RS metadata before cross-file helper calls; a
  `HttpServletResponse` safe control remains quiet.
- Kotlin Spring handlers now seed typed `HttpServletRequest` objects before
  cross-file calls. The Kotlin request model also recognizes servlet parameter
  and header reads while keeping response-object reads out of source patterns.
- C# ASP.NET route handlers now seed typed `HttpRequest` objects before
  cross-file calls; `HttpResponse` remains a safe control.
- PHP route handlers now seed typed Laravel and Symfony `Request` objects
  before cross-file calls; a Laravel `Response` remains untainted.
- Rust Actix handlers now seed `HttpRequest` objects before cross-file helper
  calls; an `HttpResponse` control remains quiet.
- Swift Vapor handlers now seed typed `Request` objects before cross-file
  helper calls, and the positive regression obtains its endpoint from the
  actual Vapor route mapper. A `Response` safe control stays quiet.
- Swift Kitura handlers now seed typed `RouterRequest` objects before
  cross-file helper calls; a `RouterResponse` safe control stays quiet.
- The graph-taint, return-flow, and shared-model suites passed (**787 passed**);
  the taint-model materializer suite also passed (**5 passed**). Ruff and
  `git diff --check` passed. This closes implicit handler-parameter sources for
  these frameworks only; aliases, framework wrappers, custom sanitizers, and
  held-out precision measurement remain open.

### Preserve path sanitizer facts across graph calls (2026-12-24)

- Native graph-taint walkers now carry path-specific taint independently from
  general, HTML, and structured taint. Resolved helper calls transfer the path
  state through each language's shared path model, so helper return summaries
  retain sanitizer evidence without erasing unsafe mixed-return paths.
- Added cross-file safe and unsafe helper-return regressions for Python,
  JavaScript, Go, Java, Kotlin, C#, PHP, Ruby, Rust, and Swift. The safe
  `safe_join`, `basename`, and `lastPathComponent` helper cases stay quiet;
  mixed safe/unsafe returns continue to produce findings.
- The graph-taint, return-flow, shared-model, and materializer suites passed
  (**804 passed**). Ruff and `git diff --check` passed.

### Add path-specific helper summaries to C/C++ graph taint (2026-12-24)

- C/C++ path sinks now use the shared path return model separately from general
  taint. `filename` and `basename` sanitizer calls retain their evidence across
  resolved helper returns; an unsafe branch in a mixed return stays tainted.
- Added C++ helper-return controls for `std::filesystem::path(...).filename()`
  and a mixed safe/unsafe return. The graph-taint, return-flow, shared-model,
  and materializer suites passed (**806 passed**); Ruff and
  `git diff --check` passed.

### Keep native security candidates in test paths as hints (2026-12-24)

- Native request-to-sink findings in test, fixture, and spec paths now receive
  `test_code` metadata and stay hints. This also blocks route-reachability
  promotion for test-only code while preserving the evidence in detailed output.
- Added an annotation regression for a C/C++ path-traversal candidate under
  `tests/`. The static-analysis orchestrator and graph-taint suites passed
  (**852 passed**); Ruff and `git diff --check` passed.
- The held-out C/C++ graph pass on cJSON and fmt completed without skips and
  found one path candidate in each. cJSON's candidate is its command-line
  fuzzing entry point; fmt's is in `test/gtest/` and now receives test-code
  hint treatment. This is a spot check, not a precision estimate.

### Apply Java dead-input proofs across security sinks (2026-12-24)

- The Java graph pass now uses the existing value-and-branch proof for every
  security sink. Previously, only SQL candidates used the proof; response
  writer candidates could survive even when the request-derived value only
  reached an impossible branch or a proven-safe collection read.
- Added paired graph regressions for constant-dead and live Java XSS flows.
  The dead flow is dropped, while the live request-to-writer flow remains.
- Re-scored the cached materialized Semgrep plus native-graph OWASP replay
  after applying the same production proof to graph candidates. The all-CWE
  case-level false positives fell from 174 to 151; true positives remained
  660. For CWE-89, native graph coverage remained at 242 TP, 0 FP, and 30 FN
  (1.0 precision, 0.890 recall). For CWE-79, the replay returned to the
  Semgrep-only 220 TP, 9 FP, and 26 FN after safe graph duplicates were
  removed. This is a planted benchmark signal, not a held-out repository
  precision claim.

### Tighten route-source and React sink matching (2026-12-24)

- Framework handler parameters with absent metadata now stay unclassified;
  FastAPI method receivers, response types, and background-task helpers are
  not treated as request input. Ordinary route fields remain sources.
- React `dangerouslySetInnerHTML` follows only the top-level `__html` key.
  Missing keys and nested lookalikes no longer create an XSS sink.
- ASP.NET attribute routes now carry a qualified controller and handler name.
  Native graph roots use that identity when present, avoiding collisions with
  same-named methods in another class in the same file.
- Added focused positive and negative regressions. C# graph taint passed
  (**25 tests**), JavaScript/TypeScript graph taint passed (**52 tests**),
  framework model tests passed (**73 tests**), and endpoint suites passed
  (**163 tests**). Ruff and `git diff --check` passed.
- YAML stream event budgets now validate from byte zero before the parser
  rewinds and loads. A stream already positioned at EOF can no longer bypass
  the alias-count check. The safe-YAML suite passed (**13 tests**).
- Empty and partially dynamic `@WebServlet` pattern lists now remain
  unresolved instead of claiming a resolved `/` route. Servlet endpoints also
  retain class-qualified handler identity for graph entry-point matching.
- Internationalization lookup results now commit per file only after the
  complete streamed source decodes. A late UTF-8 error discards earlier lookup
  matches from that file and reports the file as skipped; regression and
  focused endpoint/internationalization suites pass (**30 tests**).
- Duplicate-code and error-handling AST scans now check the opened descriptor
  for empty files and report mapping races (`ValueError` after concurrent
  truncation) as skipped paths instead of failing the scan silently. Focused
  scanner tests pass (**59 tests**); Ruff and whitespace checks are clean.
- Java native graph taint now tracks request-derived text across a resolved
  helper call into `Document.parse(...)` at MongoDB query methods (CWE-943).
  A paired scalar `Filters.eq` control remains quiet, and CLI dataflow uses the
  existing NoSQL category. The complete graph-taint and return-flow suites
  passed (**742 tests**); the added CLI integration and negative controls pass.
- The Java graph NoSQL sink model now includes MongoDB replacement and
  find-and-update/delete operations in addition to query methods. It follows
  parsed documents supplied in both filter and update/replacement positions
  for the APIs that accept those arguments, including Spring Data
  `updateFirst`/`updateMulti` and MongoDB `findOneAndReplace`. Parameterized
  cross-file positives cover these paths, and scalar filter controls ensure
  ordinary `Filters.eq` values stay quiet.

### Demote graph flows that originate in fuzz/test code

- The held-out C/C++ scan had 19 `c-cpp-graph-untrusted-buffer-operation`
  findings in cJSON: 18 reached production sinks from `fuzzing/afl.c` or
  `fuzzing/fuzz_main.c`, and one was in a fuzzer source file. The finding path
  alone missed the test context because the sink was often in `cJSON.c`.
- `fuzz/`, `fuzzing/`, and `fuzzers/` are now recognized test directories.
  Native graph findings become test-code hints when the sink, source, or any
  recorded call hop is in a test, fixture, spec, or fuzzing path. Findings are
  retained; the annotation downranks their PR presentation without claiming
  the flow is absent.
- A live graph replay on the held-out cJSON checkout reproduced all 19
  findings and marked all 19 as test code, including the 18 whose sinks are in
  `cJSON.c`. The annotation also runs when the module graph is empty; that case
  had previously returned before test-context marking.
- Revalidated on the current integration tree against cJSON commit
  `6d9f2443ab071f86e5d9b43025a40929ec41c46c`: the direct C/C++ graph helper
  returned 25 candidates with zero graph-pass skips; same-sink deduplication
  reduced these to 16. Three are separate out-of-bounds reads on the same
  source line; they now carry graph-tool/evidence metadata and exact columns so
  deduplication preserves the distinct array accesses. The full static-analysis,
  module-graph, and route annotation pipeline emitted 16 C/C++ graph findings,
  all marked `test_code=true` (three out-of-bounds reads, 10 buffer-operation,
  one path-traversal, one log-injection, and one format-string candidate). It
  reported 188 skips across the other full-scan checks, so only the C/C++ graph
  pass was skip-free. This is a
  current-tree test-origin replay, not held-out production precision evidence;
  marking a test-origin path does not prove the corresponding production sink
  safe for other callers.
- Added a regression proving that same-line C/C++ out-of-bounds reads retain
  distinct columns, graph provenance, bounds evidence, and test-code hint
  treatment. The graph-taint and static-analysis orchestrator suites pass
  (**1,199 tests**).
- This specifically addresses test-origin flow noise. It does not prove that
  the production sink is safe for production callers.

### Narrow Ruby header and log sinks while retaining event streams

- A live run of the previous Ruby rule on the saved Sinatra cohort reproduced 16 findings. The rule treated every `$LOGGER.$METHOD(...)` call as a logger sink, so it matched unrelated request-driven rendering, route helpers, and stream writes.
- Logger sinks are now limited to `error`, `warn`, `info`, `debug`, `trace`, `fatal`, and `log`. Ruby event-stream writes remain candidates when they occur in a `stream :keep_open` block or a `connections.each` fan-out. Fixture controls cover ordinary `render` methods, while logger and event-stream positives remain expected.
- A live run of the updated rule on the same Sinatra cohort returned one candidate: `examples/chat.rb:31`, where request data is interpolated into an SSE `data:` line. The 15 other previous matches were removed. This is a retained candidate, not a confirmed vulnerability; no runtime exploit or sanitization proof was performed.
- `tests/semgrep_rules/test_deterministic_rules.py` passes (**13 tests**).
- The native Ruby graph follows route request input through resolved cross-file calls to response-header assignments and recognized logger methods, as well as `<<` writes inside `stream :keep_open` and `connections.each`. Positive/control tests verify `logger.render` and ordinary collection appends stay quiet. Whole-value `delete`, `gsub`, and `tr` CR/LF removal is recognized; a mixed expression with an additional unsanitized request value remains a candidate. The orchestrator integration test confirms a route-reachable candidate receives the existing MEDIUM-confidence promotion. **29 Ruby graph-taint tests pass.** These are still candidates, not proven exploits, and branch-sensitive sanitizer proof remains open. Rust native graph taint models logging sinks; its Semgrep rule no longer treats `HeaderValue::from_str` or `from_bytes` construction as a header-injection sink, because the standard `http::HeaderValue` conversion rejects invalid header bytes. Custom raw-header APIs remain unmodeled. C/C++ native response-header candidates are limited to literal CGI header blocks before the header/body delimiter.

### Extend native cross-file header and log analysis to Java, PHP, Kotlin, Swift, and Rust

- Java now follows route input through resolved helper calls to recognized logger methods and response-header writes. A chained literal `replace`/`replaceAll` sanitizer is accepted only when it removes both CR and LF. Positive and safe-control tests cover logging, headers, and CLI dataflow mapping.
- PHP now follows route input through resolved helper calls into `error_log`, named logger methods, and non-redirect `header` values. A literal `str_replace` pattern array is accepted only when it removes both CR and LF; unrelated methods, fixed redirects, and sanitized values remain quiet.
- Kotlin now follows route input across resolved calls into recognized logger methods and response-header builders. Chained literal `replace` calls must remove both CR and LF; unrelated logger-like methods and sanitized values stay quiet.
- Swift now follows route input across resolved calls into named logger methods and response-header builders. Chained literal `replacingOccurrences` calls are accepted only when they remove both CR and LF.
- Rust now indexes `log` and `tracing` macros as native sinks across resolved calls, accepts literal chained `replace` calls only when both CR and LF are removed, and leaves unrelated macro namespaces quiet.
- These integrations emit low-confidence Aletheore graph candidates with CWE-117 or CWE-113 and map into `request-input-to-header-log-injection`. Cross-file positives, safe controls, and route-to-CLI cases are covered. They do not yet prove exploitability or replace the held-out precision target in the backlog.

### Add native C/C++ graph log sinks

- The C/C++ graph pass now follows external input through resolved cross-file
  calls to `syslog`, `fprintf(stderr, ...)`, and `fputs(..., stderr)`. It checks
  message arguments rather than treating arbitrary output as logging; ordinary
  `printf` output remains quiet. Findings carry CWE-117 and map to the CLI
  category `external-input-to-log-injection`.
- C and C++ positives, a non-log output control, and CLI dataflow mapping are
  covered by graph-taint tests. The matching graph-taint and orchestrator suites
  passed (**811 tests**, including sanitizer-model, modeled logger sinks, and native C/C++ XML entity-flow positives with safe controls).
- C `strcspn(value, "\\r\\n")` truncation is accepted only when the resulting
  indexed write stores NUL unconditionally and remains the latest write to
  that value before the sink. Conditional-only truncation and later raw writes
  restore the candidate.
- A direct C++ `std::regex_replace` is accepted only when a literal pattern
  removes both CR and LF, the replacement contains neither control, and every
  tainted occurrence in the sink expression is inside the sanitized input.
  Partial removal, newline reintroduction, and mixed raw/sanitized values stay
  candidates.
- A resolved one-argument helper is accepted only when its sole return
  expression independently proves one of those sanitizers. Conditional-only
  C truncation, unproven wrappers, later writes, and multi-level wrapper chains
  remain candidates or unresolved.
- Response headers are limited to `%s` substitutions in literal `printf` CGI
  header blocks before the header/body delimiter; other writers and dynamic
  templates remain outside this model. These are still candidates, not proven
  exploits or held-out precision results.


Native C/C++ graph taint also follows external XML input through resolved
helper calls into libxml2's in-memory `xmlReadMemory`, `xmlCtxtReadMemory`,
`xmlReadDoc`, and `xmlCtxtReadDoc` APIs when entity or DTD processing flags
are present. `XML_PARSE_NO_XXE` suppresses the candidate; `XML_PARSE_NONET`
alone does not, because it does not disable local external entities. Findings
carry CWE-611 and map to `external-input-to-xxe`. This flow is separately
implemented in Aletheore's graph scanner; the Semgrep rules remain additional
syntax-level coverage. C/C++ XML file-reading APIs and dynamic option values
are not inferred by this graph check.

### Add native CSP policy parsing and broaden HTTP timeout coverage (2026-12-24)

- Aletheore now parses Content-Security-Policy values from HTML meta elements,
  literal response-header calls and assignments, and static deployment config.
  It checks script directive fallback, `frame-ancestors`, broad scheme and
  wildcard sources, unsafe evaluation, and unsafe-inline. A hard-coded nonce
  does not suppress the unsafe-inline candidate; hashes and recognizable
  runtime nonce placeholders do. Test-path findings carry `test_code` and
  corroborate matching Semgrep findings rather than duplicating them.
- The CSP self-scan found five candidate policies, all in fixtures or tests,
  and reported two oversized files as skipped at the former 1 MB parsing cap.
  That cap has since been removed; a >1 MB regression confirms weak policies
  later in large HTML files are still analyzed. Positive and safe-policy fixtures, source-header cases in Python and Java, YAML
  configuration, nonce/hash controls, and Semgrep corroboration are tested.
- The native HTTP timeout check now recognizes aliased `requests.Session`
  constructors and session methods, while discarding session aliases rebound
  elsewhere. Axios `get`/`delete`, `post`/`put`/`patch`, and `request` config
  argument positions are handled separately. Java `HttpClient.send` and
  `sendAsync` are checked when both the client and request builder are
  statically recognizable; visible request-builder timeouts are respected and
  unrelated client methods stay quiet.
- The timeout, CSP, and static-analysis orchestrator suites passed (**80
  passed**); Ruff and `git diff --check` passed. These checks are still bounded
  to statically visible configuration and builder flows; unknown clients,
  runtime policy assembly, and dynamic timeout aliases are not inferred.

### Native SQL guard filtering of exact-site Semgrep hints (2026-12-24)

Aletheore's graph-taint candidates now include the native sink column across
the supported graph languages. When the native path-sensitive guard engine
proves that the exact SQL value reaching a sink is numeric on every path, the
scanner removes a Semgrep SQL hint only when its canonical file path, line,
and column match that native sink. A missing location, another sink on the same
line, an unknown proof, or an unguarded flow keeps the Semgrep alert
actionable. The native proof remains in `guarded_flows` with its check and
cross-file binding evidence. This is a precise duplicate-finding reduction;
it does not claim that all SQL hints are semantically proven or that the
catalog has held-out precision.

The guard suite passed **277 tests** and the complete graph-taint suite passed
**704 tests**. Ruff passed for the changed analysis and test files. An
integration fixture exercises a request value checked in a route handler,
passed through the graph to a dynamic SQL sink, and matched to a same-site
Semgrep result; the paired unchecked flow remains actionable.

### Native per-file result cache (2026-12-24)

The Aletheore-owned file scanners now use the shared SQLite cache by
repository-relative path and source content hash. Scanner implementation,
shared file-reading and enumeration code, and installed tree-sitter grammar
versions contribute to each cache version. Unchanged files reuse findings and
parse-skip reasons; changed bytes trigger fresh analysis. Results are stored
only when the file hash is unchanged across analysis, so concurrent edits are
not cached under stale content. The cache stays disabled in hosted scans unless
the trusted caller supplies its own cache path.

This wiring covers archive bombs and slips, CSP, CRLF regexes, reads in loops,
linear membership, mutable defaults, network timeouts, parse-recursion
handlers, regex compilation in loops, relative paths, subprocess encoding,
swallowed exceptions, unbounded caches and reads, and XML entity settings.
The Semgrep rule cache remains separate and unchanged. Cache tests cover reuse,
content-change invalidation, and persistence of parse-skip reporting; the
combined graph, orchestration, and native scanner suites passed **939 tests**.

### Java standard HttpClient SSRF flow (2026-12-24)

The Java graph now recognizes request-tainted `HttpRequest` values passed to
`HttpClient.send` and `sendAsync` when the receiver is declared as a JDK
`HttpClient` local or enclosing-class field. Local `var` receivers are also
recognized when initialized by `HttpClient.newHttpClient()` or
`HttpClient.newBuilder().build()`. Typed Apache `HttpClient` and
`CloseableHttpClient.execute` receivers are recognized for tainted request
objects such as `HttpGet`. `URL.openConnection` and `URL.openStream` are also
recognized when the receiver is a typed or directly constructed `URL`; the
`URI.create(...).toURL()` conversion is covered with exact receiver checks.
OkHttp `newCall(request).execute()` and `enqueue(...)` are recognized when
`newCall` is invoked on a declared `OkHttpClient` and the request argument is
tainted.
This extends route-to-sink SSRF analysis beyond the existing Spring
`RestTemplate` calls while keeping unrelated methods named `send` or `execute`
outside the sink model. Regression fixtures cover route parameters wrapped
through JDK and Apache request builders, URL open calls, literal safe URLs,
unrelated fake client methods, and same-named local shadowing, including a
local whose lexical block ends before a later field call. The Java-focused
graph suite passed **221 tests**. Ambiguous cross-file inherited client
fields and dynamic request-builder flows remain unresolved; this is additional
native coverage, not a claim of complete Java SSRF coverage.

The Java receiver-type check now follows a bounded superclass chain for
inherited HTTP client fields and for repository-defined subclasses of known
HTTP client types. It resolves classes in the same source file and unique
repository-local superclass declarations across files; private inherited
fields and ambiguous superclass names do not establish a client receiver.
Route fixtures confirm that inherited JDK `HttpClient` fields and a local
subclass retain their SSRF findings, while the existing fake-client shadowing
cases stay quiet. The Java graph subset passed **225 tests**, and the full
cross-language graph-taint test file passed **852 tests** with Ruff clean.
Superclasses outside the scanned repository and the other listed gaps remain
unresolved.

Apache `var` receiver inference now recognizes `HttpClients.createDefault()`,
`createSystem()`, and `createMinimal()` for the supported Apache 4 and 5
factory namespaces. Simple-name calls require the matching import; a fake
`FakeHttpClients` factory remains quiet.

Java interface dispatch now follows a call to an abstract interface method
only when the receiver has a `final` local or field initialized directly with
one repository implementation whose method matches the interface parameter
shape. Unbound receivers and same-named local shadows stay quiet. A three-file
route-to-wrapper-to-HTTP-client regression confirms the finding maps to CLI
dataflow category `request-input-to-ssrf`; ambiguous implementation controls
stay quiet. The cross-language graph-taint file passed **852 tests**, including
these interface controls and Ruff.

The Java graph also tracks a staged JDK `HttpRequest.Builder` when it is
initialized with the recognized `HttpRequest.newBuilder()` factory, carries a
request-derived value through `builder.uri(...)`, and is later passed to
`HttpClient.send`. Both staged `var` and explicit builder declarations and
single-expression fluent builder chains are covered.
The builder's `.uri(...)` setter is not reported as the network sink; the
finding is attached to the later `send`. Literal fixed URLs, resetting the
builder to a fresh factory, and replacing a tainted URI with a fixed URI stay
quiet. The model clears stale taint when a staged builder's URI is overwritten.
The full graph-taint suite passed **859 tests**; the staged and fluent builder
cases passed **7 tests**, and Ruff plus `git diff --check` passed. This models
local staged and direct fluent JDK builders; other builder APIs and complex
aliasing remain open.

### Browser `window.name` as a client-side XSS source (2026-12-24)

The shared JavaScript/TypeScript taint registry now treats `window.name` as
browser-controlled input for both Semgrep materialization and Aletheore's
native graph pass. Cross-file regressions confirm that it reaches `innerHTML`,
`outerHTML`, `document.write`, `dangerouslySetInnerHTML`, and
`insertAdjacentHTML` sinks through resolved calls. Both raw `window.name` and
`DOMPurify.sanitize(window.name)` are tested, and the sanitized control stays
quiet. The graph-taint and taint-model suites passed **870 tests**; Ruff and
`git diff --check` passed. This remains
a browser-input hint and does not claim that every browser state source or DOM
sink is modeled.

### Java graph path traversal and File API sinks (2026-12-24)

The Java graph scanner now treats path arguments to `FileInputStream`,
`FileOutputStream`, `FileReader`, `FileWriter`, `RandomAccessFile`, `ZipFile`,
and `JarFile` as filesystem sinks. It also follows tainted `File` receivers
through metadata and mutation methods such as `exists`, `isDirectory`,
`canRead`, `delete`, and `listFiles`. Path-specific taint propagation keeps
constant-dead assignments and proven safe collection reads quiet while
preserving taint across null-fallback branches.

The local OWASP Benchmark Java CWE-22 replay covered all 268 expected cases
(133 vulnerable and 135 safe), using 804 path-traversal routes and 7,837 call
graph edges. It produced **133 true positives, 0 false positives, 0 false
negatives, 135 true negatives, and 0 skipped cases**. The focused Java
constant-branch and graph-taint test files passed **790 tests**. This is
benchmark-specific evidence for the mapped Java path-traversal cases; it does
not establish precision on arbitrary repositories or cover every Java
filesystem API and dynamic path transformation.

### Keep TypeScript and TSX scanner grammars separate (2026-12-24)

The duplicate-code, lock-order, and parser-cap scanners cached parsers by the
shared language label `typescript`. Once a `.ts` file selected the TypeScript
grammar, later `.tsx` files reused it instead of the TSX grammar. The cache is
now keyed by source extension in all three scanners. A regression puts `.ts`
before `.tsx` and verifies each scanner parses the TSX file without a grammar
skip. Their combined regression suites passed **130 tests**; Ruff and
`git diff --check` passed.

A full self-scan of this worktree with static analysis then reduced reported
scanner skips from **399 to 112**. Duplicate-code, lock-order, and parser-cap
parsing now each report only four parse-error skips; duplicate-code also
reports its independent result cap. Remaining parse skips include deliberately
invalid fixture files and `site/src/components/site/footer.tsx`, where the
current TSX grammar reports a raw ampersand in a quoted URL attribute. The
self-scan completed with **206 HIGH, 138 MEDIUM, and 4,899 INFO** findings.
These are repository-wide scanner counts, not precision measurements; one
Semgrep process exit and 32 bounded IDOR skips remain visible in the report.

### Same-line cross-engine finding identity (2026-12-24)

Semgrep findings now preserve their start column in normalized output, and the
cross-engine merger uses that column when both findings provide one. Findings
with the same path, line, and CWE but different known sink columns stay
separate; matching columns still merge and retain corroborating evidence.
Findings without a column keep the prior line-level fallback for compatibility
with scanners that do not expose a sink column. The static-analysis
orchestrator suite passed **67 tests**, including regressions for both distinct
same-line sinks and matching sink locations. The Semgrep scanner suite passed
**78 tests** with the system certificate bundle and temporary Semgrep log,
settings, and version-cache paths set for the sandbox.

### C/C++ graph proof hardening against CASTLE-C250 (2026-12-24)

The C/C++ graph scanner now recognizes a bounded digit validator that loops
with `i < strlen(value)` and rejects non-digits with `isdigit`, allowing the
validated value to stop propagating into an integer-only command format. The
path-validator proof was tightened during benchmark replay: `realpath` strips
trailing slashes, so a `strncmp(real_path, base_path, strlen(base_path))`
check alone does not prove containment. The scanner only clears path taint
when the rejection condition also checks that the character after the prefix
is `/` or NUL. Regression controls cover prefix-only rejection and the
separator-or-exact-match check.

The local CASTLE-C250 replay covered 250 cases, 94 call-graph edges, and 25
CWEs. Against the corpus labels it produced **27 true positives, 7 false
positives, 123 false negatives, 93 true negatives, and 0 skipped cases**. This
is not a benchmark-wide success claim: most misses are CWEs not implemented by
this scanner. One safe-labeled case, CASTLE-22-7, is counted as a false
positive above, but its validator checks only the string prefix. A path such
as `/var/www/html-evil/file` passes the shown comparison against
`/var/www/html`; the finding is retained as an actual path-boundary weakness.
The new digit proof removes the safe-labeled CASTLE-78-7 alert. The graph test
file passes **746 tests**; Ruff and `git diff --check` pass. CASTLE is a
development corpus and these same-corpus results are not held-out precision
evidence.

### C/C++ format-validator precision follow-up (2026-12-24)

The graph scanner now recognizes a narrow whole-string alphabetic validator
and suppresses a CWE-134 candidate only when `main` checks the exact same
`argv[index]`, returns on validation failure, and later passes that unchanged
expression as the format argument. The proof is scoped to format-string
findings and does not clear taint for SQL, shell, or other sinks. Tests cover
the matching guard, a guard on a different argument, and a non-negated guard.

On the same 250-case CASTLE-C250 replay, label-based results moved to **27
true positives, 6 false positives, 123 false negatives, 94 true negatives,
and 0 skipped cases**. The remaining false negatives mostly reflect CWE
families not implemented by this C/C++ graph pass; the result is not
held-out precision evidence. The 746-test C/C++ graph suite, Ruff, and
`git diff --check` pass.

### C/C++ signed integer overflow proof (2026-12-24)

The native C/C++ graph memory pass now reports constant signed `int`, `short`,
and `long long` addition, subtraction, or multiplication when locally known
operands provably exceed the type's signed range, including chained
initializers whose earlier values can be evaluated exactly. It also reports a literal
out-of-range decimal passed to `atoi`. The finding includes the evaluated
operands, result, and assumed type width. This is deliberately limited to
constant proofs; it does not claim general detection of input-dependent
overflow, loop-carried overflow, implementation-defined integer widths, or
floating-point underflow. A regression confirms `INT_MAX + 1` is reported,
an in-range neighboring expression stays quiet, chained multiplication is
evaluated, and an out-of-range `atoi` literal is reported. The graph suite passes **778 tests**; Ruff and
`git diff --check` pass. No CASTLE replay was run for this change, so there is
no benchmark metric claim.

The same pass also adds a distinct medium-confidence hint when external input
reaches a multiplied `malloc` or `realloc` size in the same function. A tainted
count in `malloc(count * sizeof(int))` and `realloc(items, count * sizeof(int))`
is reported, while a constant allocation stays quiet. This is a review
candidate rather than an overflow proof: no range or guard-dominance claim is
made. The rule currently covers local flows to these two allocators, not
interprocedural allocation sizes or other allocation APIs.

### C/C++ SQL sink coverage additions (2026-12-24)

Expanded the native SQL-text sink map for SQLite's UTF-16 prepare APIs,
MySQL's `mysql_stmt_prepare`, PostgreSQL's `PQprepare`, and ODBC's wide and
explicitly encoded `SQLExecDirect` / `SQLPrepare` variants. Query-string
arguments are tracked at their API-specific positions so tainted SQL reaches a
CWE-89 finding. Six cross-file taint regressions cover these APIs. Existing
tests still verify that a fixed SQLite prepared query with an untrusted bound
value remains quiet. The full graph suite passes **785 tests**, and Ruff plus
`git diff --check` pass. No held-out SQL precision number is claimed.

### JavaScript NoSQL method coverage (2026-12-24)

The native JavaScript graph NoSQL sink model now includes MongoDB update,
replace, delete, find-and-modify, count, distinct, and bulk-write methods.
`distinct` checks its second positional argument as the filter; the other
listed methods check their filter or operation argument. Eight route-to-helper
regressions verify structured request data reaches these sinks while existing
tests continue to keep scalar request values out of structure-taint findings.
The full graph suite passes **794 tests**, and Ruff plus `git diff --check`
pass. Nine same-repository method cases are covered; this is not held-out
NoSQL precision evidence.

### Go standard HTTP request body source coverage (2026-12-24)

Added `http.Request.Body` to the shared Go request-source model, including the
`net_http` framework model. A regression follows `io.ReadAll(r.Body)` through
`string(body)` and a cross-file query builder to a dynamic SQL sink; a
parameterized query using that same body remains quiet. The full graph suite
passes **797 tests**, and Ruff plus `git diff --check` pass. The flow model also
propagates body taint through standard `json.Decoder.Decode(&target)` and
`json.Unmarshal(body, &target)` calls. Regressions confirm both decoded values
reach cross-file dynamic SQL and remain quiet when the SQL uses a bound value.

The same structured decoder output now reaches MongoDB Go-driver operations
when the value is passed as a typed document variable (`bson.M`, `bson.D`,
`bson.A`, `bson.Raw`, or supported map/slice forms). A route-to-helper test
reports a decoded request map at `collection.Find`, while a scalar request
value placed into a server-built `bson.M` stays quiet. Mongo method candidates
are gated on the MongoDB Go-driver import and require the query argument to be
typed document variable; server-built BSON filters with a fixed key and only
an untrusted scalar value remain quiet, including filters stored in a local
variable. Cross-file regressions cover Find/FindOne, count, delete, update,
replace, find-and-modify, distinct, and aggregate operations. The full graph
suite passes **810 tests**, and Ruff plus `git diff --check` pass.

### Native Python XXE flow to configured lxml parsers (2026-12-24)

Added a native cross-file CWE-611 flow for request-controlled XML passed to
`lxml.etree.fromstring`, `fromstringlist`, or `XML` with a local parser that
explicitly enables `resolve_entities=True` or `load_dtd=True`. Both options
are checked independently. A parser with `resolve_entities=False`,
`load_dtd=False`, and `no_network=True` remains quiet. The finding maps into
CLI dataflow as `external-input-to-xxe`. This does not claim coverage for every
XML library or XML configuration. The full graph suite passes **813 tests**,
and Ruff plus `git diff --check` pass.

### Native JavaScript cross-file ReDoS flow (2026-12-24)

The native ReDoS check also follows JavaScript/TypeScript request input across
resolved route-to-helper calls into `RegExp.prototype.test`/`exec` and string
regex methods when the pattern is a literal or a local `RegExp` constructed
from a literal. Direct regex literals and `new RegExp` variables are covered;
a linear literal stays quiet. The finding maps to `request-input-to-redos` and
remains a LOW-confidence INFO hint. This does not claim general regex
complexity analysis or prove worst-case runtime behavior.
Direct and constructed regex positives, a safe linear control, and CLI flow
mapping pass in the graph suite: **820 tests**. Ruff and `git diff --check`
pass.

### Native Java cross-file ReDoS flow (2026-12-24)

The native Java graph pass follows route parameters through resolved helper
calls into `Pattern.matches` and `Pattern.compile(...).matcher(...).matches()`
when the regex is a literal or a locally precompiled literal. Nested
quantifiers and overlapping alternatives are reported as LOW-confidence INFO
hints; a linear pattern stays quiet. CLI dataflow uses
`request-input-to-redos`. Regressions cover a direct positive, a precompiled
pattern, a safe linear control, and CLI mapping. The full graph suite passes
**838 tests**; Ruff and `git diff --check` pass.

The shared regex shape classifier now treats only unbounded `{n,}` quantifiers
as nested repetition. Bounded `{n}` and `{n,m}` groups do not trigger the
ReDoS hint by themselves. Regression cases cover bounded, unbounded, nested,
and overlapping patterns, plus an end-to-end safe bounded Python flow.
Python's third-party `regex` module is also modeled when a call supplies a
literal positive timeout of at most one second. That bounded call remains
quiet; a longer timeout still produces the LOW-confidence shape hint. Direct
and precompiled calls are covered. The classifier ignores regex operators and
alternation characters inside character classes and respects escaped tokens;
`([+])+` and `([a|aa])+` remain safe controls. It also requires the repeated
group's outer quantifier to be unbounded, keeping `(a+){1,5}` and
`(a|aa){1,5}` quiet while `(a+){1,}` remains a candidate.

### Python pathlib TOCTOU checks (2026-12-24)

Extended the CWE-367 hint beyond `os.path.exists(path)` plus `open(path)` to
same-expression `Path.exists()`/`Path.is_file()` checks followed by
`Path.open()`, `read_text()`, `read_bytes()`, or built-in `open(path)`. Added
three positive pathlib fixtures and a direct `Path.read_text()` with exception
handling as a safe control. The `os.path` branch now covers `exists`, `isfile`,
and `isdir` before same-path `open()`, with positive fixtures for the latter
two checks. It also covers `os.path.lexists()` and `os.access()` before a
same-path built-in `open()`. The shared deterministic-rule fixture gate passed
with all eight Python positives matched and the Python safe controls quiet.
This remains a syntax hint and does not prove attacker control or an
exploitable race window.

The C/C++ TOCTOU rule also detects `stat()` and `lstat()` followed by
`fopen()` on the same pathname, in addition to `access()`. The shared
deterministic-rule fixture gate passed with the new C positives while the
existing C and C++ direct-open controls stayed quiet. This is still a same-path
syntax check; it does not establish attacker control or prove an exploitable
race window.

The Go TOCTOU rule now also detects `os.Lstat()` followed by `os.Open()` on
the same path. The shared deterministic-rule fixture gate passed with the new
positive case and the direct-open safe control quiet. This remains a syntactic
same-path candidate.

### Semgrep startup and large-file regression runtime (2026-12-24)

- Local Semgrep startup was spending about 98 seconds in its unrelated
  version/banner request on this host. The scanner now passes
  `--disable-version-check` for both normal runs and the cache-version probe;
  `--config=auto` registry resolution remains enabled. A direct version check
  returned in 1.7 seconds with the flag.
- The real >1 MB target fixture keeps the uncapped-file assertion while using
  one large comment line instead of 1.1 million empty lines. Its focused test
  fell from 99.64 seconds to 3.45 seconds with the version check disabled.
- With the same CA/settings environment, the complete Semgrep scanner module
  passed **79 tests in 72.51 seconds**, compared with **78 tests in 476.39
  seconds** before the startup change. Ruff and `git diff --check` passed.

### JavaScript SSRF scope and per-rule timeout recovery (2026-12-24)

- The JavaScript SSRF rule repeatedly hit Semgrep's taint fixpoint timeout on
  `src/aletheore/static/map.js`, a browser-side asset that has no server request
  input sources. Running the rule alone and increasing the subprocess budget
  to 300 seconds still produced the fixpoint timeout.
- The JavaScript SSRF rule now excludes `**/static/**` assets. A direct
  Semgrep run on the affected file completed with no findings or errors after
  the exclusion. This keeps the server-side SSRF rule focused on executable
  server code; it does not claim coverage for client-side request risks.
- The scanner also retries remaining rule/file timeout pairs with the
  individual compiled rule. Its regression test verifies successful recovery
  replaces only that pair's findings and clears the corresponding timeout;
  unresolved isolated timeouts remain reportable. The real isolated check
  confirmed that Semgrep's fixpoint error must stay visible when the rule
  itself still cannot complete.
- After these changes, `src/tests/test_semgrep_scanner.py` passed all **80
  tests in 45.18 seconds**; Ruff and `git diff --check` passed.

### JavaScript request-object source scoping (2026-12-24)

The prototype-pollution Semgrep rule used unscoped `$REQ.body` and
`$REQ.query` patterns. Those patterns can treat unrelated values such as
`document.body` as request input. The shared JavaScript taint library now has
framework-scoped whole-request-object sources alongside its existing
field-level sources. The prototype-pollution rule uses both models, and its
fixtures now put positive request-object flows inside Express route handlers;
`document.body` is a safe control. The marked-line deterministic rule gate
passed (**1 passed, 12 deselected**).

A security-only JavaScript/TypeScript Semgrep scan over **189** source files
and **27** applicable rules initially reported three taint fixpoint timeouts
and eight partial-parse errors. The timeout retry recovered the SQL-injection
timeout on `static/map.js` after static browser assets were excluded from the
server-side JavaScript SQL rule, and recovered two SSRF timeouts on bundled
browser libraries when each rule/file pair was isolated. The prototype rule's
`_.set` sink was subsequently moved to the native JS/TS graph pass; an isolated
replay of the remaining Semgrep rule against `static/map.js` then completed
with **zero fixpoint timeouts**. This verifies that specific rule/file pair,
not that the full JavaScript/TypeScript catalog is timeout-free.

### Native JavaScript dynamic path setter flow (2026-12-24)

The Semgrep prototype-pollution rule's `_.set` sink caused a fixpoint timeout
on a large browser file even when that file had no request source or lodash
setter call. The sink now runs through Aletheore's native JS/TS flow graph,
which follows request or browser input to lodash `_.set` and `_.setWith` calls
within a handler and across resolved call edges. Tests cover unsafe paths,
literal safe paths, and unrelated `store.set` calls. Semgrep continues to
handle recursive merge sinks. The exact `static/map.js` replay completed with
**zero** fixpoint timeouts, and the related graph, rule fixture, taint-model,
and scanner suites passed (**1,125 tests**). Ruff and `git diff --check`
passed.

### C external-input buffer source regressions (2026-12-24)

The shared C taint model already recognizes buffers filled by `recv`, `read`,
`fgets`, and `fread`, but the unsafe-copy rule fixtures did not exercise those
input APIs. Added marked positive cases for each API flowing into `strcpy`.
The complete deterministic marked-line fixture gate passed (**1 passed, 12
deselected**), confirming the four input sources reach the existing CWE-120
sink rule. This adds regression evidence for the model's existing coverage; it
does not claim interprocedural C flow or prove general buffer-overflow
precision.

### Ruby header and event-stream flow review (2026-12-24)

Reviewed all **16** legacy `header-log-injection-ruby-hint` finding rows from
the pinned Sinatra cohort, including the repeated `content_for_spec.rb:221`
row. A fresh Semgrep 1.177.0 run of the current Ruby rule on commit
`2e3f79139154b8bfdaad7ad516f35dcb0e70446a` returned one finding at
`examples/chat.rb:31`. The request message is interpolated into an SSE `data:`
field without CR/LF encoding, then the browser app appends event data as HTML;
this source-to-sink path is confirmed statically, but no exploit was run.
Four other legacy rows did not reproduce and refer to route input or local
configuration values rather than header/log sinks; ten are test-context rows;
one is a duplicate finding at the same source line. Per-row evidence is in
[`ruby-header-log-injection-2026-12-24.csv`](../benchmarks/deterministic-sast-corpora/reviews/ruby-header-log-injection-2026-12-24.csv).
This reused, previously scanned cohort is a post-change review, not a blind
held-out precision estimate. The Ruby rule's finding text and remediation now
explicitly cover SSE field encoding as well as header/log CRLF handling; the
complete deterministic marked-line gate still passes.

### Skip server-side mass-assignment analysis for static browser assets (2026-12-24)

A full scan of this checkout with the branch-required Semgrep 1.190.0 local
catalog reported a fixpoint timeout for `mass-assignment-javascript-hint` on
`src/aletheore/static/map.js`. That rule models server-side request-to-model
binding; browser assets do not execute a server model-binding sink. The rule
now excludes `**/static/**`, with an `ok` fixture containing the same apparent
`User.create(req.body)` shape under a static path. A full single-rule replay
then exposed the same timeout on the bundled `modern-screenshot.umd.js` asset
in a skill. The rule now also excludes `**/*.umd.js`, with a matching bundled
asset safe-control fixture. The deterministic marked-line suite passed again
(**1 test**). A direct Semgrep 1.190.0 replay of all 511 local rules on
`src/aletheore/static/map.js` completed with **0 errors**, no fixpoint timeout,
and **0 mass-assignment findings** (23 other findings from the full local
catalog). A post-change full-repository replay of the mass-assignment rule
scanned **312 targets**, produced **0 findings**, and reported **0 fixpoint
timeouts**. A direct single-rule replay also surfaced eight raw
JavaScript/TypeScript partial-parse diagnostics; the production wrapper retries
these through its source normalizer. A later full-catalog production replay
returned **1,909 findings** and four visible skips: unavailable remote registry
configuration, partial parsing in `site/src/components/site/footer.tsx` and
`site/src/lib/companion/service.ts`, and a timeout from
`js-open-redirect-express` on `src/aletheore/static/map.js`. The timeout is
resolved in the following entry; the two parser skips remain visible.

### Skip Express open-redirect taint analysis for static browser assets (2026-12-24)

A full-catalog production replay reported a fixpoint timeout for
`js-open-redirect-express` on `src/aletheore/static/map.js`. This rule models
Express server redirects, so the browser asset is outside its execution scope.
The rule now excludes `**/static/**`; its real-engine regression suite adds a
static asset control and still checks the unsafe/safe redirect cases and
parsing. All **5 tests** pass. A direct Semgrep 1.190.0 replay of the rule over
the full checkout scanned **351 targets**, produced **0 findings**, and
reported **no fixpoint timeout**. It retained two parser errors in unrelated
JavaScript files (`site/src/lib/companion/service.ts` and
`src/aletheore/skills/video-media/pr-to-video/scripts/ingest.mjs`), which are
separately visible coverage gaps.

### Model Express header getters as request sources (2026-12-24)

Express documents `req.get(field)` as returning the corresponding incoming
request header and `req.header(field)` as its alias. The Express open-redirect
and dynamic-evaluation rules previously omitted both methods. Their request
sources now use the shared `javascript.express_request` Semgrep model, which
also contains the existing query, path, body, and header-property sources. The
native JS/TS graph source model recognizes the same getter calls in Express
flows. Marked fixtures cover both getters reaching redirect and code-evaluation
sinks; cross-file graph tests cover both getter forms and both common request
parameter names reaching redirect sinks. The deterministic marked-line gate
passed (**1 test**), the full native graph-taint and shared-model suites passed
(**955 tests**), the real-engine open-redirect suite passed (**5 tests**), and
Ruff passed. These are regression results, not held-out precision measurements.
See the [Express request API](https://expressjs.com/en/api/request/) for the
documented getter behavior.

### Scope caught-exception response taint away from browser bundles (2026-12-24)

The full-catalog replay after the shared Express source change returned the
same **1,909 findings** and no findings from either Express rule in this
checkout; its remaining timeout was `javascript-exception-text-in-http-response`
on `src/aletheore/static/map.js`. This rule targets server error details
returned over HTTP, so static browser assets and bundled UMD libraries are now
excluded. The marked-rule gate includes quiet controls under both paths. A
direct Semgrep 1.190.0 replay of the materialized rule across the checkout at
the scanner's **20-second per-rule budget** scanned **350 targets**, returned
**0 findings**, and had **0 timeouts**. It retained eight unrelated raw
partial-parse diagnostics; the normal production retry still reports parse
gaps rather than treating these files as clean.

### Keep browser assets out of server open-redirect and NoSQL analysis (2026-12-24)

The next full-catalog replay exposed an open-redirect timeout in a bundled UMD
browser library and a NoSQL timeout in `src/aletheore/static/map.js`. The
server-side open-redirect rule now excludes UMD bundles as well as static
assets; the JavaScript NoSQL rule excludes both classes too. Reviewing the
NoSQL timeout also found a source/sink precision defect: `$REQ.body` treated
values such as `document.body` and `pr.body` as HTTP input, while an unfocused
`.find(...)` sink treated ordinary array searches as database queries. The
shared request model now names framework request shapes and route-bound request
parameters, and NoSQL sinks focus on their query or aggregation argument.
Fixtures keep document bodies, pull-request payloads, and `Array.find` on
request-derived text quiet while retaining request-to-database positives. The
deterministic marked-line gate passed (**1 test**), the open-redirect
real-engine suite passed (**5 tests**), Ruff passed, and a compiled full-
checkout replay of both rules at the **20-second per-rule budget** scanned
**350 targets** with **0 findings** and **0 timeouts**. Remaining parser errors
are five `PartialParsing` diagnostics in TypeScript/JavaScript files and are
separate from the fixed rule/file timeouts.

### Recover valid HTML-comment regexes and JSX URL attributes (2026-12-24)

The remaining TypeScript/JavaScript parser skips included valid HTML-comment
regex literals (`/<!--/`) and query separators in quoted JSX URLs. The
normalization retry now encodes those forms equivalently for the temporary
Semgrep input, leaves source files untouched, and maps finding byte offsets and
columns back through each transformation. Tests cover ordinary comments,
quoted strings, existing HTML entities, both regex forms, and real-engine
finding positions after the normalized text. The complete Semgrep scanner test
module passed (**81 tests**), Ruff passed, and a focused replay of the three
previously skipped files reduced visible partial-parse errors from **3 to 0**
while retaining **8 findings**. This closes only those reproduced parser gaps;
it does not establish complete parser coverage for all supported syntax.

### Raise exact fixed-buffer taint candidates to the MEDIUM tier (2026-12-25)

The native C/C++ graph previously left every tainted unsafe-copy path as a LOW
hint, even when it resolved the write into a fixed-size local `char` array.
Those findings now receive MEDIUM confidence when the exact destination
capacity and an unbounded write API (`strcpy`, `strcat`, `sprintf`, or the
corresponding supported operations) are known. The tier states the observed
dangerous API plus variable input; it does not claim that the particular input
exceeds the capacity. Resolved project-defined lookalikes and fixed-size
`memcpy`/`memmove`/`bcopy` writes stay out of this promotion. The regression
suite passed (**166 C/C++ graph cases**), and the CASTLE CWE-787 development
slice still had **6/6 vulnerable cases detected and 0/4 safe cases alerted**:
four HIGH findings, one MEDIUM finding, and one LOW ABI-dependent hint. The
replay details and hashes are in the [CASTLE CWE-787 report](../benchmarks/deterministic-sast-corpora/CASTLE_CWE787_2026-12-21.md).
This same-corpus result is not a held-out precision measurement.

### Same-line cross-engine finding identity (2026-12-24)

Semgrep findings now preserve their start column in normalized output, and the
cross-engine merger uses that column when both findings provide one. Findings
with the same path, line, and CWE but different known sink columns stay
separate; matching columns still merge and retain corroborating evidence.
Findings without a column keep the prior line-level fallback for compatibility
with scanners that do not expose a sink column. The static-analysis
orchestrator suite passed **67 tests**, including regressions for both distinct
same-line sinks and matching sink locations. The Semgrep scanner suite passed
**78 tests** with the system certificate bundle and temporary Semgrep log,
settings, and version-cache paths set for the sandbox.

### C/C++ graph proof hardening against CASTLE-C250 (2026-12-24)

The C/C++ graph scanner now recognizes a bounded digit validator that loops
with `i < strlen(value)` and rejects non-digits with `isdigit`, allowing the
validated value to stop propagating into an integer-only command format. The
path-validator proof was tightened during benchmark replay: `realpath` strips
trailing slashes, so a `strncmp(real_path, base_path, strlen(base_path))`
check alone does not prove containment. The scanner only clears path taint
when the rejection condition also checks that the character after the prefix
is `/` or NUL. Regression controls cover prefix-only rejection and the
separator-or-exact-match check.

The local CASTLE-C250 replay covered 250 cases, 94 call-graph edges, and 25
CWEs. Against the corpus labels it produced **27 true positives, 7 false
positives, 123 false negatives, 93 true negatives, and 0 skipped cases**. This
is not a benchmark-wide success claim: most misses are CWEs not implemented by
this scanner. One safe-labeled case, CASTLE-22-7, is counted as a false
positive above, but its validator checks only the string prefix. A path such
as `/var/www/html-evil/file` passes the shown comparison against
`/var/www/html`; the finding is retained as an actual path-boundary weakness.
The new digit proof removes the safe-labeled CASTLE-78-7 alert. The graph test
file passes **746 tests**; Ruff and `git diff --check` pass. CASTLE is a
development corpus and these same-corpus results are not held-out precision
evidence.

### C/C++ format-validator precision follow-up (2026-12-24)

The graph scanner now recognizes a narrow whole-string alphabetic validator
and suppresses a CWE-134 candidate only when `main` checks the exact same
`argv[index]`, returns on validation failure, and later passes that unchanged
expression as the format argument. The proof is scoped to format-string
findings and does not clear taint for SQL, shell, or other sinks. Tests cover
the matching guard, a guard on a different argument, and a non-negated guard.

On the same 250-case CASTLE-C250 replay, label-based results moved to **27
true positives, 6 false positives, 123 false negatives, 94 true negatives,
and 0 skipped cases**. The remaining false negatives mostly reflect CWE
families not implemented by this C/C++ graph pass; the result is not
held-out precision evidence. The 746-test C/C++ graph suite, Ruff, and
`git diff --check` pass.

### C/C++ signed integer overflow proof (2026-12-24)

The native C/C++ graph memory pass now reports constant signed `int`, `short`,
and `long long` addition, subtraction, or multiplication when locally known
operands provably exceed the type's signed range, including chained
initializers whose earlier values can be evaluated exactly. It also reports a literal
out-of-range decimal passed to `atoi`. The finding includes the evaluated
operands, result, and assumed type width. This is deliberately limited to
constant proofs; it does not claim general detection of input-dependent
overflow, loop-carried overflow, implementation-defined integer widths, or
floating-point underflow. A regression confirms `INT_MAX + 1` is reported,
an in-range neighboring expression stays quiet, chained multiplication is
evaluated, and an out-of-range `atoi` literal is reported. The graph suite passes **778 tests**; Ruff and
`git diff --check` pass. No CASTLE replay was run for this change, so there is
no benchmark metric claim.

The same pass also adds a distinct medium-confidence hint when external input
reaches a multiplied `malloc` or `realloc` size in the same function. A tainted
count in `malloc(count * sizeof(int))` and `realloc(items, count * sizeof(int))`
is reported, while a constant allocation stays quiet. This is a review
candidate rather than an overflow proof: no range or guard-dominance claim is
made. The rule currently covers local flows to these two allocators, not
interprocedural allocation sizes or other allocation APIs.

### C/C++ SQL sink coverage additions (2026-12-24)

Expanded the native SQL-text sink map for SQLite's UTF-16 prepare APIs,
MySQL's `mysql_stmt_prepare`, PostgreSQL's `PQprepare`, and ODBC's wide and
explicitly encoded `SQLExecDirect` / `SQLPrepare` variants. Query-string
arguments are tracked at their API-specific positions so tainted SQL reaches a
CWE-89 finding. Six cross-file taint regressions cover these APIs. Existing
tests still verify that a fixed SQLite prepared query with an untrusted bound
value remains quiet. The full graph suite passes **785 tests**, and Ruff plus
`git diff --check` pass. No held-out SQL precision number is claimed.

### JavaScript NoSQL method coverage (2026-12-24)

The native JavaScript graph NoSQL sink model now includes MongoDB update,
replace, delete, find-and-modify, count, distinct, and bulk-write methods.
`distinct` checks its second positional argument as the filter; the other
listed methods check their filter or operation argument. Eight route-to-helper
regressions verify structured request data reaches these sinks while existing
tests continue to keep scalar request values out of structure-taint findings.
The full graph suite passes **794 tests**, and Ruff plus `git diff --check`
pass. Nine same-repository method cases are covered; this is not held-out
NoSQL precision evidence.

### Go standard HTTP request body source coverage (2026-12-24)

Added `http.Request.Body` to the shared Go request-source model, including the
`net_http` framework model. A regression follows `io.ReadAll(r.Body)` through
`string(body)` and a cross-file query builder to a dynamic SQL sink; a
parameterized query using that same body remains quiet. The full graph suite
passes **797 tests**, and Ruff plus `git diff --check` pass. The flow model also
propagates body taint through standard `json.Decoder.Decode(&target)` and
`json.Unmarshal(body, &target)` calls. Regressions confirm both decoded values
reach cross-file dynamic SQL and remain quiet when the SQL uses a bound value.

The same structured decoder output now reaches MongoDB Go-driver operations
when the value is passed as a typed document variable (`bson.M`, `bson.D`,
`bson.A`, `bson.Raw`, or supported map/slice forms). A route-to-helper test
reports a decoded request map at `collection.Find`, while a scalar request
value placed into a server-built `bson.M` stays quiet. Mongo method candidates
are gated on the MongoDB Go-driver import and require the query argument to be
typed document variable; server-built BSON filters with a fixed key and only
an untrusted scalar value remain quiet, including filters stored in a local
variable. Cross-file regressions cover Find/FindOne, count, delete, update,
replace, find-and-modify, distinct, and aggregate operations. The full graph
suite passes **810 tests**, and Ruff plus `git diff --check` pass.

### Native Python XXE flow to configured lxml parsers (2026-12-24)

Added a native cross-file CWE-611 flow for request-controlled XML passed to
`lxml.etree.fromstring`, `fromstringlist`, or `XML` with a local parser that
explicitly enables `resolve_entities=True` or `load_dtd=True`. Both options
are checked independently. A parser with `resolve_entities=False`,
`load_dtd=False`, and `no_network=True` remains quiet. The finding maps into
CLI dataflow as `external-input-to-xxe`. This does not claim coverage for every
XML library or XML configuration. The full graph suite passes **813 tests**,
and Ruff plus `git diff --check` pass.

### Native JavaScript cross-file ReDoS flow (2026-12-24)

The native ReDoS check also follows JavaScript/TypeScript request input across
resolved route-to-helper calls into `RegExp.prototype.test`/`exec` and string
regex methods when the pattern is a literal or a local `RegExp` constructed
from a literal. Direct regex literals and `new RegExp` variables are covered;
a linear literal stays quiet. The finding maps to `request-input-to-redos` and
remains a LOW-confidence INFO hint. This does not claim general regex
complexity analysis or prove worst-case runtime behavior.
Direct and constructed regex positives, a safe linear control, and CLI flow
mapping pass in the graph suite: **820 tests**. Ruff and `git diff --check`
pass.

### Native Java cross-file ReDoS flow (2026-12-24)

The native Java graph pass follows route parameters through resolved helper
calls into `Pattern.matches` and `Pattern.compile(...).matcher(...).matches()`
when the regex is a literal or a locally precompiled literal. Nested
quantifiers and overlapping alternatives are reported as LOW-confidence INFO
hints; a linear pattern stays quiet. CLI dataflow uses
`request-input-to-redos`. Regressions cover a direct positive, a precompiled
pattern, a safe linear control, and CLI mapping. The full graph suite passes
**838 tests**; Ruff and `git diff --check` pass.

The shared regex shape classifier now treats only unbounded `{n,}` quantifiers
as nested repetition. Bounded `{n}` and `{n,m}` groups do not trigger the
ReDoS hint by themselves. Regression cases cover bounded, unbounded, nested,
and overlapping patterns, plus an end-to-end safe bounded Python flow.
Python's third-party `regex` module is also modeled when a call supplies a
literal positive timeout of at most one second. That bounded call remains
quiet; a longer timeout still produces the LOW-confidence shape hint. Direct
and precompiled calls are covered. The classifier ignores regex operators and
alternation characters inside character classes and respects escaped tokens;
`([+])+` and `([a|aa])+` remain safe controls. It also requires the repeated
group's outer quantifier to be unbounded, keeping `(a+){1,5}` and
`(a|aa){1,5}` quiet while `(a+){1,}` remains a candidate.

### Python pathlib TOCTOU checks (2026-12-24)

Extended the CWE-367 hint beyond `os.path.exists(path)` plus `open(path)` to
same-expression `Path.exists()`/`Path.is_file()` checks followed by
`Path.open()`, `read_text()`, `read_bytes()`, or built-in `open(path)`. Added
three positive pathlib fixtures and a direct `Path.read_text()` with exception
handling as a safe control. The `os.path` branch now covers `exists`, `isfile`,
and `isdir` before same-path `open()`, with positive fixtures for the latter
two checks. It also covers `os.path.lexists()` and `os.access()` before a
same-path built-in `open()`. The shared deterministic-rule fixture gate passed
with all eight Python positives matched and the Python safe controls quiet.
This remains a syntax hint and does not prove attacker control or an
exploitable race window.

The C/C++ TOCTOU rule also detects `stat()` and `lstat()` followed by
`fopen()` on the same pathname, in addition to `access()`. The shared
deterministic-rule fixture gate passed with the new C positives while the
existing C and C++ direct-open controls stayed quiet. This is still a same-path
syntax check; it does not establish attacker control or prove an exploitable
race window.

The Go TOCTOU rule now also detects `os.Lstat()` followed by `os.Open()` on
the same path. The shared deterministic-rule fixture gate passed with the new
positive case and the direct-open safe control quiet. This remains a syntactic
same-path candidate.

### Semgrep startup and large-file regression runtime (2026-12-24)

- Local Semgrep startup was spending about 98 seconds in its unrelated
  version/banner request on this host. The scanner now passes
  `--disable-version-check` for both normal runs and the cache-version probe;
  `--config=auto` registry resolution remains enabled. A direct version check
  returned in 1.7 seconds with the flag.
- The real >1 MB target fixture keeps the uncapped-file assertion while using
  one large comment line instead of 1.1 million empty lines. Its focused test
  fell from 99.64 seconds to 3.45 seconds with the version check disabled.
- With the same CA/settings environment, the complete Semgrep scanner module
  passed **79 tests in 72.51 seconds**, compared with **78 tests in 476.39
  seconds** before the startup change. Ruff and `git diff --check` passed.

### JavaScript SSRF scope and per-rule timeout recovery (2026-12-24)

- The JavaScript SSRF rule repeatedly hit Semgrep's taint fixpoint timeout on
  `src/aletheore/static/map.js`, a browser-side asset that has no server request
  input sources. Running the rule alone and increasing the subprocess budget
  to 300 seconds still produced the fixpoint timeout.
- The JavaScript SSRF rule now excludes `**/static/**` assets. A direct
  Semgrep run on the affected file completed with no findings or errors after
  the exclusion. This keeps the server-side SSRF rule focused on executable
  server code; it does not claim coverage for client-side request risks.
- The scanner also retries remaining rule/file timeout pairs with the
  individual compiled rule. Its regression test verifies successful recovery
  replaces only that pair's findings and clears the corresponding timeout;
  unresolved isolated timeouts remain reportable. The real isolated check
  confirmed that Semgrep's fixpoint error must stay visible when the rule
  itself still cannot complete.
- After these changes, `src/tests/test_semgrep_scanner.py` passed all **80
  tests in 45.18 seconds**; Ruff and `git diff --check` passed.

### Recheck previously missed OWASP Java SQL cases on the current graph (2026-12-25)

A targeted native-graph replay used the 30 vulnerable CWE-89 case IDs listed as
false negatives in the saved pre-fix score. The temporary cohort contained
those 30 servlet classes plus the benchmark's 21 helper classes, including
`SeparateClassRequest`, which returns values read from the servlet request.
With each `doPost` mapped as a route handler, Aletheore's current Java graph
found SQL flows in **30/30** cases across **295 call edges**, with **0 graph
skips**. Findings split between route-local and cross-file SQL flows. This
rechecks those previously missed cases; it is not a new score for all 504
cases, nor a held-out precision estimate. The benchmark snapshot is
`86d670ff5ef683a73ba81926c7ba69412e77d364`; the tested
`graph_taint_java.py` SHA-256 is
`4a42c612c297b3d5b1d1cbcf0617b27065f3e5c714bd25ca9f92f4173fbf226d`.

### Cover CSP inline-event and fallback directives (2026-12-25)

The native CSP parser now checks `script-src-attr` for `unsafe-inline` and
retains `default-src` as a script fallback when `script-src-elem` is present.
`script-src-elem` only replaces the policy for script elements; it does not
remove the fallback governing inline event handlers or eval. Effective
`script-src` and `script-src-elem` lists also flag `data:` as a weak source;
an overridden `script-src` list does not. `data:` in `img-src` and
`frame-ancestors` remains quiet. A
`script-src-attr` finding does not become quiet merely because an unrelated
nonce is present. Positive and safe controls include header extraction across
Python, Java, TypeScript, and YAML. The CSP scanner suite passed (**6 tests**),
Ruff passed, and `git diff --check` passed.

### Avoid treating ignored meta CSP framing directives as active (2026-12-25)

HTML meta-delivered CSP and response-header CSP now use the appropriate
directive support set. `frame-ancestors` in a meta policy is ignored, so it no
longer creates a weak-framing finding; a weak script source in the same meta
policy still reports, and a response-header `frame-ancestors` finding remains
active. The CSP scanner suite passed (**7 tests**), Ruff passed, and
`git diff --check` passed.

### Add Deno dependency lock coverage (2026-12-25)

Manifest discovery now includes `deno.json`, `deno.jsonc`, and `deno.lock`.
The dependency lock scanner recognizes external `npm:`, `jsr:`, and HTTP(S)
aliases in Deno `imports` and `scopes`, supports JSONC comments and trailing
commas, honors a safe relative custom lock path, and ignores local aliases.
Explicit `lock: false` no longer appears as an unexplained missing lock; it
gets a separate `dependency-lockfile-disabled` finding when external
dependencies are declared. The focused dependency lock and manifest discovery
suites passed (**120 tests**), Ruff passed, and `git diff --check` passed.
This adds lock-integrity coverage. Deno lock parsing now feeds pinned npm
packages into the existing OSV query pipeline. JSR and direct HTTP(S)
dependencies are explicitly labeled partial because they do not map to a
supported OSV package ecosystem; they are not silently counted as scanned.
Transitive call-site reachability remains
separate SCA work.

### Query Deno npm lock pins for advisories (2026-12-25)

The vulnerability collector now reads npm package identities and resolved
versions from Deno's default or configured lockfile and sends those pins
through the existing npm OSV query path. JSONC Deno configs are supported, and
JSR or direct HTTP(S) imports in config aliases or resolved lock entries set
`partial_advisory_coverage` with an explicit note because they do not map to a
supported OSV package ecosystem. The full vulnerability suite passed (**138
tests**), Ruff passed, and `git diff --check` passed.

### Keep unverified shell-keyword warnings as hints (2026-12-25)

Bandit `B604` flags calls to arbitrary non-subprocess functions when a
keyword argument is named `shell`. That syntax alone does not prove that the
callee starts a process or that command data is untrusted. The scanner now
retains these records as LOW-confidence security hints. A live replay against
the pinned Typer revision produced 10 B604 findings, all at calls to its
`get_completion_script` helper, which selects a completion template and does
not launch a process. All 10 were reviewed as contextual; the per-hit
revisions, locations, dispositions, and notes are recorded in
[`bandit-b604-2026-12-22.csv`](../benchmarks/deterministic-sast-corpora/reviews/bandit-b604-2026-12-22.csv).
This small population does not meet the 50-hit promotion review gate. The
Bandit scanner suite passed (**19 tests**), Ruff passed, and
`git diff --check` passed.

### Tier Bandit subprocess warnings by command evidence (2026-12-25)

Bandit `B603` marks subprocess calls without proving that command arguments
come from an external source. These findings now remain visible as LOW-
confidence security hints; a native request-to-sink flow can supply stronger
evidence independently. For `B602` (`shell=True`), a matched call with a
nonliteral command argument is MEDIUM confidence with
`dangerous_api_variable_input` evidence, while a literal command remains a
hint. If the call site cannot be matched to source confidently, its original
Bandit result is preserved. On pinned Typer revision
`6d6383fca42f7f451cc04c49b7bf828e18245a53`, a live replay returned 321 B603
findings, all LOW-confidence hints, plus 10 B604 hints. The existing
deterministic review of 50 B603 hits found only contextual subprocess uses.
The Bandit suite passed (**23 tests**), Ruff passed, and `git diff --check`
passed.

### Merge duplicate same-engine graph findings at one sink (2026-12-25)

The cross-engine deduplicator merged corroborating Semgrep and graph results,
but intentionally left two native graph findings separate when they had the
same path, line, and CWE. They now become one actionable row with the second
rule ID and source/flow evidence retained under `also_matched_by` and
`corroborating_evidence`. Distinct same-line sink columns remain separate. The
full orchestrator suite passed (**69 tests**), Ruff passed, and
`git diff --check` passed.

### Resolve Deno npm imports in SCA reachability (2026-12-25)

A reproduced Deno `npm:` advisory previously became `no_static_package_call`
when its source imported `npm:package@version`, because the reachability pass
treated the runtime scheme and version as part of the npm package name. It now
maps unscoped and scoped Deno npm specifiers to their npm identity. Per-file
nearest `deno.json`/`deno.jsonc` `imports` aliases are also resolved, so an
import such as `parser` can match the locked/advisory package it names. Direct,
scoped subpath, and alias imports now become route-reachable; the full SCA
reachability suite passed (**118 tests**), Ruff passed, and `git diff --check`
passed.

### Recognize framework route authorization guards (2026-12-25)

Mapped route sibling analysis now recognizes NestJS-style `JwtAuthGuard` and
`AuthGuard(...)` plus Spring-style `@Secured` annotations in the handler
declaration. Declaration-level checks are evaluated alongside body checks, so
framework decorators are not missed. A `ThrottlerGuard` control remains
unprotected and is still reported when an authenticated sibling exists. The
focused route/webhook suite passed (**19 tests**), Ruff passed, and
`git diff --check` passed.

### Follow class-level authorization on mapped routes (2026-12-25)

Route-auth review now follows a mapped handler to its enclosing TypeScript,
Java, Kotlin, or C# class and recognizes controller-level `UseGuards`,
`@Secured`, `@PreAuthorize`, and `[Authorize]` protection. The route handler
declaration extractor also recognizes TypeScript class methods with decorators,
which it previously could not isolate. Regression cases cover guarded and
unguarded sibling controllers in each language. The route/webhook and OpenAPI
contract suites passed (**47 tests**), Ruff passed, and `git diff --check`
passed.

### Extract expression-bodied Kotlin route handlers (2026-12-25)

The shared handler extractor now uses Kotlin syntax-tree body spans for
expression-bodied functions, including their implicit return value. This lets
route authorization and contract-shape checks inspect valid handlers such as
`fun route() = ...` instead of silently treating them as unisolatable. The
route/webhook and OpenAPI contract suites passed (**47 tests**), Ruff passed,
and `git diff --check` passed.

### Account for route-attached authorization middleware (2026-12-25)

Route-auth sibling analysis now inspects the mapped route registration as well
as the handler, so Express-style callback middleware and FastAPI `Depends`
authorization dependencies count when attached to that specific route. FastAPI
`APIRouter(dependencies=[Depends(...)])` is also matched by the router instance
used in each decorator. A middleware callback named exactly `auth` is recognized
in route-registration context without broadening handler-body or class-level
matches. A rate-limit-only callback remains unprotected, while
public siblings are still reported. Prior Express `router.use(authMiddleware)`
calls are followed by receiver identity, so middleware on one router does not
bless another router's routes in the same file. Path-prefixed
`router.use('/admin', authMiddleware)` only protects matching route paths; an
unscoped sibling stays visible. The route/webhook and OpenAPI contract suites
passed (**52 tests**), Ruff passed, and `git diff --check` passed.

### Add native Swift XML external-entity settings coverage (2026-12-25)

The native XML settings scanner now parses Swift assignments and reports
`XMLParser.shouldResolveExternalEntities = true` as CWE-611 while leaving an
explicit `false` control quiet. Its metadata matches the existing high-
confidence Swift rule, allowing native evidence to be primary and Semgrep to
corroborate it through the existing deduplicator. The XML scanner and
orchestrator suites passed (**71 tests**), Ruff passed, and `git diff --check`
passed.

### Remove meta-inert framing matches from the generic CSP rule (2026-12-25)

The full deterministic rule fixture run exposed `csp-weak-policy` matching
`frame-ancestors https:` inside an HTML meta policy. Browsers ignore
`frame-ancestors` in meta-delivered CSP, so the generic rule now checks script
and default directives only; the native CSP parser remains responsible for
effective framing directives in response headers. The full deterministic
Semgrep fixture/catalog suite passed (**13 tests**), the native CSP scanner
suite passed (**7 tests**), Ruff passed, and `git diff --check` passed.

### Intersect comma-separated CSP policies (2026-12-25)

The native CSP scanner now treats comma-separated policies as separately
enforced policies and checks their effective source intersection. A broad
`https:` or `unsafe-inline` allowance is quiet when another enforced policy
restricts the same script directive; repeated broad policies still report.
Script fallback directives are included in the intersection. The CSP scanner
suite passed (**9 tests**), the full deterministic Semgrep fixture/catalog
suite passed (**13 tests**), Ruff passed, and `git diff --check` passed.

### Follow vectored and message-buffer input in C/C++ (2026-12-25)

The native C/C++ graph now treats POSIX `readv` and `recvmsg` as external
buffer-writing sources. It follows `iovec` and `msghdr` values into unsafe
string copies, including when the copy happens in a called helper. Paired
`snprintf` controls stay quiet. Semgrep's current taint engine did not follow
these struct-field flows in the fixture replay, so the coverage is provided by
the native graph instead of claiming an ineffective Semgrep model. The focused
native C/C++ graph cases passed (**248 tests**), the deterministic Semgrep
fixture/catalog suite passed (**13 tests**), Ruff passed, and the diff check
passed.

### Validate DAST clickjacking response controls (2026-12-25)

The bounded DAST response check now counts only effective restrictive
`frame-ancestors` policies or valid `X-Frame-Options: DENY` / `SAMEORIGIN`
values. Wildcard and scheme-wide framing sources and invalid XFO values no
longer suppress the missing-frame-protection hint. It reads all CSP header
values and comma-separated policies, so a restrictive policy in the enforced
intersection is recognized. The full DAST module passed (**133 tests**), Ruff
passed, and the diff check passed.

### Require upload checks before storage (2026-12-25)

Upload review now considers type and size validation only before the first
storage operation. Filename checks may also appear in that operation's
arguments, so inline sanitizers such as `secure_filename(...)` remain valid
controls; validation that runs after storage no longer suppresses the review
hint. The storage-call boundary handles nested arguments and quoted text.
Filename properties by themselves no longer count as sanitization, while
path-basename operations remain recognized. The upload scanner suite passed
(**8 tests**), including positive and safe controls for all 13 supported
languages. The evidence integration test passed (**1 test**); Ruff and the
diff check passed.

### Balance nested IDOR lookup arguments (2026-12-25)

The route-parameter lookup matcher previously stopped at the first closing
parenthesis, so a route value in a later argument could be missed when an
earlier argument contained a nested call. It now uses language-aware masking
to find the balanced lookup boundary while retaining literal route keys such
as `params["user_id"]` for source matching. Regression coverage exercises
nested arguments across all 13 supported languages and an end-to-end mapped
Python route. The webhook/route-auth suite passed (**30 tests**), the evidence
integration test passed (**1 test**), Ruff passed, and `git diff --check`
passed.

### Validate cookie prefix and SameSite attributes in DAST (2026-12-25)

The dynamic response check now validates `__Host-` cookie requirements
(`Secure`, `Path=/`, and no `Domain`), the `__Secure-` secure requirement,
and accepted `SameSite` values. Existing missing-flag findings carry CWE tags
only for attributes the response actually violates. Regression controls cover
valid prefixed cookies, missing `Secure`, invalid `SameSite`, and invalid
`__Host-` path/domain combinations. The full DAST module passed (**134
tests**), Ruff passed, and `git diff --check` passed.

### Keep all test-path scanner findings as collapsed hints (2026-12-25)

An orchestrator replay exposed that test-path downgrading only ran for native
request-flow findings. Static warnings from other tools, including Bandit's
`B603`, stayed at their ordinary report tier. Findings in conventional test,
fixture, spec, and fuzz paths now remain visible but are marked as test code
and hints, whether or not the scanner emitted taint-flow evidence. Findings in
production paths keep their existing tier. The focused orchestrator tests
passed (**3 tests**) and the full orchestrator suite passed (**70 tests**);
Ruff and `git diff --check` passed.

The pinned cohort's `B603` population had 332 findings. A deterministic
SHA-256 sample of 50 was reviewed across the pinned Typer and fmt revisions;
all 50 were contextual, with no confirmed command-injection cases. Forty-six
were test-harness invocations using argument arrays and repository-controlled
modules or fixed inputs. The remaining four were intentional fixed-argument
tool invocations: URL opening restricted to HTTP(S), completion installation,
a fixed UnicodeData download, and a Git `-C` directory argument. These hits
show that the generic B603 message does not establish untrusted command data.
Per-hit revisions, locations, dispositions, and notes are recorded in
[`bandit-b603-2026-12-22.csv`](../benchmarks/deterministic-sast-corpora/reviews/bandit-b603-2026-12-22.csv).
This sample does not promote or suppress Bandit B603; it supplies context for
its existing review-level warning.

### Keep Bandit subprocess-import warnings as hints (2026-12-25)

Bandit `B404` reports an import of `subprocess` without identifying a
dangerous call or proving untrusted input reaches one. The scanner now keeps
these findings in the security category at LOW confidence and marks them as
hints; call-site findings such as `B603` and `B602` remain independently
visible. A deterministic 50-hit review of the 196-hit pinned population found
47 test imports and three production/support imports; all were contextual and
none established a command-injection flow. Per-hit revisions, locations,
dispositions, and notes are in
[`bandit-b404-2026-12-22.csv`](../benchmarks/deterministic-sast-corpora/reviews/bandit-b404-2026-12-22.csv).
The current Bandit scanner replay on the pinned Typer revision returned 192
B404 findings and 321 B603 call-site findings; all B404 records were
LOW-confidence security hints. The Bandit scanner suite passed (**18
tests**), Ruff passed, and `git diff --check` passed.

### Prove Python `relative_to` path checks before file sinks (2026-12-25)

The native Python graph now recognizes a resolved path checked with
`candidate.relative_to(root)` inside a `try` block when a `ValueError`
handler directly returns or raises before execution can reach the later file
sink. The candidate and trusted root must already be canonicalized, and the
check must precede the sink. Inline `relative_to` expressions receive the
same context-sensitive proof; a broad prior shortcut that treated any nested
`resolve()` as sufficient was removed. An ignored `ValueError`, an
untrusted root, a stale root overwritten after canonicalization, or a path
overwritten or augmented after checking keeps the finding visible. Regression
controls cover fixed and request-controlled roots, ignored exceptions, and
post-check writes. The full graph taint suite passed (**889 tests**), the
orchestrator suite passed (**70 tests**), Ruff passed, and `git diff --check`
passed.

### Trust Python path helpers by API provenance (2026-12-25)

The native graph previously treated any function named `safe_join` or
`secure_filename` as a sanitizer. It now recognizes the documented Werkzeug
and Django APIs, including direct imports and aliases, and accounts for a
module-level redefinition that shadows the trusted import. A local unsafe
`safe_join` and an imported name replaced by a local function both retain the
path-traversal finding. Positive controls cover Werkzeug and aliased Django
helpers. The full graph-taint suite passed (**892 tests**), the orchestrator
suite passed (**70 tests**), Ruff passed, and `git diff --check` passed.

### Trust JavaScript path basename by module provenance (2026-12-25)

The JavaScript graph previously cleared path taint for any call whose final
method name was `basename`. It now clears taint only for `basename` on a
namespace imported from Node's `path` or `node:path` module, and stops trusting
that binding after reassignment. A project-local module exporting an identity
`basename` retains the path-traversal finding. Existing controls for the
platform helper and cross-file platform-helper return remain quiet. The full
graph-taint and orchestrator suites passed (**963 tests**), Ruff passed, and
`git diff --check` passed.

### Trust Java `getFileName` by receiver type (2026-12-25)

The Java graph previously cleared path taint for any `getFileName()` call.
It now requires receiver evidence for `java.nio.file.Path`, including a
qualified `Path.of(...)` expression or a typed `Path` binding. A custom
`FakePath.getFileName()` identity method retains the path-traversal finding;
controls using the JDK `Path` API remain quiet. The full graph-taint and
orchestrator suites passed (**964 tests**), Ruff passed, and `git diff
--check` passed.

### Trust C# `GetFileName` by API provenance (2026-12-25)

The C# graph previously cleared path taint for any `GetFileName()` call. It
now trusts only `System.IO.Path.GetFileName`, either fully qualified or via a
`using System.IO` binding without a local `Path` type. A custom
`FakePath.GetFileName()` identity method retains the path-traversal finding;
controls using the .NET API remain quiet. The full graph-taint and
orchestrator suites passed (**965 tests**), Ruff passed, and
`git diff --check` passed.

### Trust Go `Base` by import provenance (2026-12-25)

The Go graph previously cleared path taint for any method named `Base`. It
now requires the receiver to be imported from the standard `path` or
`path/filepath` package, including explicit import aliases and grouped import
declarations. A `filepath.Base` call without the standard package import
retains the path-traversal finding. Controls using the standard library stay
quiet. The full graph-taint and orchestrator suites passed (**966 tests**),
Ruff passed, and `git diff --check` passed.

### Trust Rust `file_name` by receiver provenance (2026-12-25)

The Rust graph previously cleared path taint for any method named
`file_name`. It now accepts the standard `std::path::Path::new(...)
.file_name()` chain and an imported `Path::new(...)` chain, while a custom
`FakePath::file_name()` identity method retains the path-traversal finding.
The full graph-taint and orchestrator suites passed (**967 tests**), Ruff
passed, and `git diff --check` passed.

### Trust Ruby `basename` by receiver (2026-12-25)

The Ruby graph previously cleared path taint for any method named `basename`.
It now trusts only `File.basename` and `::File.basename`. A custom
`CustomPath.basename` identity helper retains the path-traversal finding;
controls using Ruby's `File.basename` remain quiet. The full graph-taint and
orchestrator suites passed (**968 tests**), Ruff passed, and
`git diff --check` passed.

### Trust Kotlin `File.name` by receiver provenance (2026-12-25)

The Kotlin graph previously cleared path taint for any expression ending in
`.name`. It now requires an expression constructed by `java.io.File` or a
binding declared from the imported `java.io.File` type. A custom
`FakePath.name` property retains the path-traversal finding; real File name
controls remain quiet. The full graph-taint and orchestrator suites passed
(**969 tests**), Ruff passed, and `git diff --check` passed.

### Trust Swift `lastPathComponent` by expression provenance (2026-12-25)

The Swift graph previously cleared path taint for any expression ending in
`.lastPathComponent`. It now requires a `URL(fileURLWithPath:)` expression
and either an explicit `Foundation.URL` reference or a `Foundation` import
for unqualified `URL`. A custom `FakePath.lastPathComponent` property retains
the path-traversal finding; Foundation URL controls, including a cross-file
sanitizer return, remain quiet. The full graph-taint and orchestrator suites
passed (**970 tests**), Ruff passed, and `git diff --check` passed.

### Trust PHP `basename` by namespace resolution (2026-12-25)

The PHP graph previously trusted every call named `basename`. It now accepts
the explicit global `\basename` builtin or an unqualified call only when the
source has no namespace declaration; an unqualified namespaced call may
resolve to a project function and remains tainted. Parsed-call regression
coverage checks that namespaced case, while global built-in end-to-end
controls remain quiet. The full graph-taint and orchestrator suites passed
(**971 tests**), Ruff passed, and `git diff --check` passed.

### Trust C and C++ `filename` by standard-library expression (2026-12-25)

The C/C++ graph previously trusted a call solely because its final name was
`filename` or `basename`. It now clears path taint only for a
`std::filesystem::path(...).filename()` or `filesystem::path(...).filename()`
expression. A custom `FakePath::filename()` identity method retains the
path-traversal finding, while the standard filesystem control remains quiet.
The full graph-taint and orchestrator suites passed (**972 tests**), Ruff
passed, and `git diff --check` passed.

### Recognize JavaScript path sanitizer import forms (2026-12-25)

The JavaScript path provenance check now recognizes CommonJS namespace
imports, ES-module namespace and default imports, and named `basename`
imports with aliases from `path` or `node:path`. Reassigned bindings are not
trusted. Positive controls cover the supported forms, and the project-local
identity helper remains a path-traversal finding. The full graph-taint and
orchestrator suites passed (**975 tests**), Ruff passed, and
`git diff --check` passed.

### Cache test-assertion findings per file hash (2026-12-25)

The native test-assertion scanner now uses the shared per-file result cache.
It reuses unchanged file findings and parse errors, reanalyzes changed content,
and stops test-file enumeration at the existing 5,000-file cap. Cache tests
prove unchanged reuse and invalidation after a content edit. The test-assertion
and static-analysis orchestrator suites passed (**103 tests**), Ruff passed,
and `git diff --check` passed.

### Cache parser-cap hint facts per file hash (2026-12-25)

The parser-cap hint scanner now caches each file's parser-function facts and
aggregates sibling comparisons after loading cached or freshly parsed facts.
File byte counts, checked languages, parse skips, the 5,000-file cap, and the
200-finding cap remain represented in the result. Cache tests prove unchanged
reuse and content-change invalidation. The parser-cap, test-assertion, and
static-analysis orchestrator suites passed (**121 tests**), Ruff passed, and
`git diff --check` passed.

### Add native Kotlin XML entity configuration coverage (2026-12-25)

The native XML settings scanner now parses Kotlin and detects explicitly
enabled SAX external entities, StAX external entities/DTD support, and
`setXIncludeAware(true)`. The Kotlin fixture includes false-valued safe
controls, and the native scanner is registered in the default static-analysis
orchestration. The XML scanner and orchestrator suites passed (**72 tests**);
the follow-up XInclude fixture passed the focused scanner test, Ruff, and
`git diff --check`. This verifies direct parser-setting shapes only; it does
not establish general XXE coverage or held-out precision.

### Run SAML configuration checks through native parsers (2026-12-25)

Added native checks for the existing SAML hints across Python, PHP, Ruby,
Java/Kotlin, and JavaScript/TypeScript. The scanner keeps the Semgrep rule IDs
for deduplication and is part of the default CLI static-analysis scanner list.
Positive and safe-control fixtures cover each language group. Python and PHP
configuration aliases are invalidated after reassignment so a later safe value
does not inherit a stale unsafe state. The SAML scanner and static-analysis
orchestrator suites passed (**74 tests**), Ruff passed, and `git diff --check`
passed. These remain configuration hints; the fixture suite is not held-out
precision evidence and the alias analysis does not prove branch-sensitive
configuration state.

### Recheck high-traffic language and SCA reachability coverage (2026-12-25)

The supported-language test confirms SQL injection, command injection, SSRF,
path traversal, NoSQL injection, and XSS fixtures across all currently
supported source languages. The SCA reachability suite also passed (**119
tests**) for the current ecosystem adapters. These results validate existing
coverage and regressions; they do not establish vulnerable-symbol reachability
for ecosystems whose advisory data has no affected-symbol model, nor held-out
precision.

### Keep Python SAML settings aliases within their lexical scope (2026-12-25)

The native Python SAML check now tracks direct settings dictionaries and
aliases within the same lexical function/class scope, invalidating state on a
later overwrite. A regression proves a helper-local unsafe dictionary does not
taint a same-named module lookup, while an unsafe constructor in the owning
function still reports. The SAML scanner and static-analysis orchestrator
suites passed (**75 tests**), Ruff passed, and `git diff --check` passed. This
remains a bounded syntax-level configuration hint rather than control-flow
proof.

### Track local Boolean SAML signature settings in Java and Kotlin (2026-12-26)

The native JVM SAML check now follows same-block variables initialized from a
literal `false` into `setSignatureRequired` and
`setWantAssertionsSigned`. Safe `true` aliases remain quiet, and a direct
unconditional overwrite to `true` invalidates the earlier unsafe value. The
scanner does not infer conditional assignments or cross-file aliases. Java,
Kotlin, Python, PHP, Ruby, and JavaScript/TypeScript SAML scanner tests passed
(**5 passed**); Ruff and `git diff --check` passed.

### Detect direct credentialed CORS Origin reflection in JavaScript and TypeScript (2026-12-25)

The Aletheore graph pass now emits a LOW/INFO candidate when a route handler
reflects a direct request Origin expression into `Access-Control-Allow-Origin`
and enables `Access-Control-Allow-Credentials` on the same response object.
Fixed origins, unrelated request fields, false credentials, absent credentials,
and credentials set on a different response object are controls. The candidate
is included in CLI dataflow output under
`request-input-to-cors-origin-reflection`. The graph-taint suite passed
(**913 tests**), Ruff passed, and `git diff --check` passed. This is a narrow
JavaScript/TypeScript handler check: it does not yet follow Origin aliases or
cross-file helper calls, prove branch dominance, model framework CORS APIs, or
cover other supported languages. DAST remains the runtime check for reflected
origins and browser-visible behavior.

### Add Python route-local credentialed CORS Origin reflection (2026-12-25)

The Python graph pass now covers direct `request.headers.get("Origin")`,
`request.headers["origin"]`, and Django-style `request.META.get("HTTP_ORIGIN")`
values assigned to `Access-Control-Allow-Origin`, when the same response
object also enables credentials. Static origins, query parameters, false or
missing credentials, and credentials assigned to another response object are
safe controls. The candidate maps to CLI dataflow as
`request-input-to-cors-origin-reflection`. The graph-taint suite passed
(**921 tests**), Ruff passed, and `git diff --check` passed. This remains a
LOW/INFO direct-assignment hint: it does not follow aliases or helpers, prove
branch dominance, establish that a generic `response` binding is returned to a
client, model framework CORS middleware, or cover the other supported
languages. DAST remains the runtime check for reflected origins and
browser-visible behavior.

### Add Go route-local credentialed CORS Origin reflection (2026-12-25)

The Go graph pass now detects `http.ResponseWriter` calls that copy a direct
`r.Header.Get("Origin")` or `r.Header["Origin"]` value into
`Access-Control-Allow-Origin` and enable credentials on the same writer.
Static origins, URL query values, false or missing credentials, and another
writer are safe controls. The result is mapped to CLI dataflow under
`request-input-to-cors-origin-reflection`. The graph-taint suite passed
(**929 tests**), Ruff passed, and `git diff --check` passed. This remains a
LOW/INFO direct-call hint: helper returns, aliases, branch dominance,
framework middleware, and the other supported languages still need coverage.

### Add Java route-local credentialed CORS Origin reflection (2026-12-25)

The Java graph pass now detects direct `request.getHeader("Origin")` values
written to `Access-Control-Allow-Origin` when the same response object enables
credentials. Fixed origins, request parameters, false or absent credentials,
and another response object are safe controls. The candidate maps to CLI
dataflow as `request-input-to-cors-origin-reflection`. The graph-taint suite
passed (**937 tests**), Ruff passed, and `git diff --check` passed. This is a
LOW/INFO direct-call hint; it does not follow aliases/helpers, prove branch
dominance, or model framework CORS middleware.

### Add Kotlin route-local credentialed CORS Origin reflection (2026-12-25)

The Kotlin graph pass now recognizes direct Ktor request-header Origin values
written through the response header API, paired with credential enablement on
that same response. Fixed origins, query parameters, false or absent
credentials, and another response object are safe controls. The candidate
maps to CLI dataflow as `request-input-to-cors-origin-reflection`. The full
graph-taint suite passed (**945 tests**), Ruff passed, and `git diff --check`
passed. This is a LOW/INFO direct-call hint and does not follow aliases or
helpers, prove branch dominance, or model middleware configuration.

### Add C# route-local credentialed CORS Origin reflection (2026-12-25)

The C# graph pass now detects direct ASP.NET request-header Origin values
written through `Response.Headers` when credentials are enabled on that same
response. Fixed origins, query values, false or absent credentials, and a
second response object are safe controls. The candidate is mapped to CLI
dataflow as `request-input-to-cors-origin-reflection`. The graph-taint suite
passed (**953 tests**), Ruff passed, and `git diff --check` passed. This is a
LOW/INFO direct-call hint; it does not follow aliases/helpers, prove branch
dominance, or model CORS middleware.

### Add PHP route-local credentialed CORS Origin reflection (2026-12-25)

The PHP graph pass now recognizes a direct `$_SERVER['HTTP_ORIGIN']` value
concatenated into `Access-Control-Allow-Origin` when the same handler emits a
literal `Access-Control-Allow-Credentials: true` header. `HTTP_ORIGIN` is now
also a shared PHP taint source. Static origins, query inputs, false or missing
credentials are safe controls. The candidate maps to CLI dataflow under
`request-input-to-cors-origin-reflection`. The graph-taint, shared model, and
Semgrep taint-model suites passed (**1,054 tests**), Ruff passed, and
`git diff --check` passed. This remains a LOW/INFO direct `header()` hint; it
does not follow aliases/helpers or prove branch dominance.

### Add Ruby route-local credentialed CORS Origin reflection (2026-12-25)

The Ruby graph pass now recognizes direct `request.headers["Origin"]` values
written into an `Access-Control-Allow-Origin` entry when the same header map
also enables credentials. Static origins, `params` values, false or missing
credentials, and a different header map are safe controls. Ruby request
headers are now included in the shared source model. The candidate maps to
CLI dataflow as `request-input-to-cors-origin-reflection`. The graph-taint,
shared model, and Semgrep taint-model suites passed (**1,063 tests**), Ruff
passed, and `git diff --check` passed. This remains a LOW/INFO direct
assignment hint; it does not prove the map is returned as a response or follow
aliases/helpers and branches.

### Add Swift/Vapor route-local credentialed CORS Origin reflection (2026-12-25)

The Swift graph pass now detects direct `req.headers.first(name: "Origin")`
values written through `response.headers` when the same response enables
credentials. Fixed origins, query values, false or absent credentials are
safe controls. The candidate maps to CLI dataflow as
`request-input-to-cors-origin-reflection`. The graph-taint suite passed
(**960 tests**), Ruff passed, and `git diff --check` passed. This is a
LOW/INFO direct-call hint and does not follow aliases/helpers, prove branch
dominance, or model CORS middleware.

### Add Rust/Axum route-local credentialed CORS Origin reflection (2026-12-25)

The Rust graph pass now detects direct request `Origin` values written with
`headers_mut().insert` when the same response header map enables credentials.
Request headers are now included in the shared Rust source model. Fixed
origins, another header name, false or absent credentials are safe controls.
The candidate maps to CLI dataflow as
`request-input-to-cors-origin-reflection`. The graph-taint and shared model
suites passed (**1,065 tests**), Ruff passed, and `git diff --check` passed.
This remains a LOW/INFO direct-call hint; it does not follow aliases/helpers,
prove branch dominance, or model middleware configuration.

### Add Ruby route-to-Mongo structured-query flow (2026-12-25)

The Ruby native graph pass now tracks structured Rails request parameters into
Mongo collection query methods, including across resolved project calls. The
shared Ruby source model recognizes whole `params` and
`request.request_parameters` documents, plus explicitly query-shaped nested
keys such as `params[:filter]` and `params["query"]`. Scalar keys such as
`params[:id]` remain unmodeled as document sources. Collection receiver checks
keep scalar ActiveRecord lookups such as `User.find(params[:id])` quiet. The
candidate maps to CLI dataflow as `request-input-to-nosql-injection` and is
still LOW/INFO; this is deterministic graph-flow coverage, not held-out
precision evidence or proof that every Mongo API and wrapper is modeled. The
graph-taint, return-flow, and shared-model suites passed (**1,234 tests**),
Ruff passed, and `git diff --check` passed.

### Detect raw BSON query injection in C# route handlers

The C# graph pass now reports request-derived text parsed with
`BsonDocument.Parse` when that raw document reaches `Find` or `FindAsync` on an
explicitly typed MongoDB collection. The finding carries CWE-943 and maps to
CLI dataflow as `request-input-to-nosql-injection`. A direct helper return of
`BsonDocument.Parse` is followed when the tainted parameter feeds the parsed
document and that return supplies the collection filter. Typed filter-builder
input, a helper returning a fixed-key BSON document, stale parses overwritten
by a typed filter, and a project-defined `Find` receiver are safe controls.
This remains a narrow route-handler candidate; it does not model every
MongoDB operation, multi-stage document mutation, or held-out precision. The
focused C# regressions are part of the full graph-taint suite.

### Add Ruby route-local dynamic SQL flow (2026-12-25)

The Ruby native graph pass now checks SQL sinks in the route handler itself,
not only sinks reached through a helper call or returned source. A handler that
concatenates `params[:id]` into an SQL string produces a CWE-89 candidate;
passing the value as a separate bound parameter remains quiet. The new
route-local candidate maps to CLI dataflow as `request-input-to-sql`. It remains
LOW/INFO and does not claim query-builder or sanitizer coverage beyond the
existing sink model. The graph-taint, return-flow, and shared-model suites
passed (**1,237 tests**), Ruff passed, and `git diff --check` passed.

### Add Ruby route-local command injection flow (2026-12-25)

The Ruby native graph pass now checks route-handler calls to `system`, `exec`,
and `IO.popen` alongside its existing cross-file command analysis. Shell
escaping is verified from the syntax tree, so a direct expression such as
`Shellwords.escape(params[:command])` is treated as sanitized, while separate
command arguments remain quiet. The route-local candidate maps to CLI dataflow
as `request-input-to-command-injection`. Positive, separate-argument, and
escaped-input controls pass. The graph-taint, return-flow, and shared-model
suites passed (**1,241 tests**), Ruff passed, and `git diff --check` passed.
The findings remain LOW/INFO candidates; this does not establish held-out
precision or model every Ruby process API.

### Add Ruby route-local SSRF flow (2026-12-25)

The Ruby native graph pass now checks direct route-handler calls to its
modeled outbound URL sinks. `URI.open(params[:url])` yields a CWE-918 candidate,
while a fixed URL stays quiet. The route-local finding maps to CLI dataflow as
`request-input-to-ssrf`. Positive and fixed-URL controls pass alongside the
existing cross-file SSRF tests. The graph-taint, return-flow, and shared-model
suites passed (**1,244 tests**), Ruff passed, and `git diff --check` passed.
This remains LOW/INFO candidate coverage; redirect behavior, DNS resolution,
and every Ruby HTTP client API are not modeled here.

### Add Ruby route-local open-redirect flow (2026-12-25)

The Ruby native graph pass now checks direct Rails `redirect_to` calls in route
handlers. A request-derived target yields a CWE-601 candidate; a fixed local
path stays quiet. The route-local finding maps to CLI dataflow as
`request-input-to-open-redirect`, and positive and safe-control tests pass.
The graph-taint, return-flow, and shared-model suites passed (**1,247 tests**),
Ruff passed, and `git diff --check` passed. This remains LOW/INFO candidate
coverage and does not model every redirect helper or prove runtime destination
validation.

### Add Ruby route-local reflected-XSS flow (2026-12-25)

The Ruby native graph pass now checks direct route-handler calls to `raw` and
`html_safe`. Request-derived HTML passed to `raw` produces a CWE-79 candidate;
an `html_safe` call whose receiver is wrapped in the recognized
`CGI.escapeHTML` sanitizer stays quiet. The route-local candidate maps to CLI
dataflow as `request-input-to-xss`. The graph-taint, return-flow, and
shared-model suites passed (**1,250 tests**), Ruff passed, and
`git diff --check` passed. This remains LOW/INFO candidate coverage and does
not model every Rails rendering helper or HTML sanitizer.

### Add Ruby route-local path-traversal flow (2026-12-25)

The Ruby native graph pass now checks direct route-handler file operations.
`File.read(params[:path])` produces a CWE-22 candidate, while a recognized
`File.basename` control stays quiet. The candidate maps to CLI dataflow as
`request-input-to-path-traversal`. The graph-taint, return-flow, and
shared-model suites passed (**1,253 tests**), Ruff passed, and
`git diff --check` passed. This remains LOW/INFO candidate coverage; basename
is the only direct sanitizer modeled here, and broader resolved-path
containment checks remain unmodeled.

### Add Ruby route-local template-injection flow (2026-12-25)

The Ruby native graph pass now checks direct route-handler calls that compile
request-derived input with ERB or Haml. `ERB.new(params[:template])` produces
a CWE-1336 candidate, while a static ERB template remains quiet. The candidate
maps to CLI dataflow as `request-input-to-template-injection`. The graph-taint,
return-flow, and shared-model suites passed (**1,256 tests**), Ruff passed, and
`git diff --check` passed. This remains LOW/INFO candidate coverage and does
not model all template engines or sanitization and context semantics.

### Add Ruby route-local XXE flow (2026-12-25)

The Ruby native graph pass now checks request-derived XML passed to Nokogiri
when the call explicitly enables `ParseOptions::NOENT`. This produces a
CWE-611 candidate; default Nokogiri parsing and `NONET` alone stay quiet. The
candidate maps to CLI dataflow as `external-input-to-xxe`. The graph-taint,
return-flow, and shared-model suites passed (**1,260 tests**), Ruff passed,
and `git diff --check` passed. This remains LOW/INFO candidate coverage and
models only this explicit Nokogiri entity-substitution option, not every XML
parser or option combination.

### Add Ruby route and cross-file LDAP-filter injection flow (2026-12-25)

The Ruby native graph pass now checks request-derived filter strings passed to
`Net::LDAP::Filter.construct`. It recognizes the library's documented
`Net::LDAP::Filter.escape` method as an assertion-value sanitizer; an
unrecognized helper such as `escape_filter` does not remove taint. The sink
produces a CWE-90 candidate and maps to CLI dataflow as
`request-input-to-ldap-injection`. Route-local and resolved cross-file flows
are covered. Unsafe, library-escaped, and unknown-helper controls pass, and
cross-file findings retain their call hops. The graph-taint, return-flow, and
shared-model suites passed (**1,268 tests**), Ruff passed, and
`git diff --check` passed. This is LOW/INFO candidate coverage for the
`Filter.construct` API; the graph does not claim all LDAP builders or bind
APIs are modeled. The sanitizer name was checked against the
[net-ldap method documentation](https://www.rubydoc.info/gems/net-ldap/Net/LDAP/Filter#escape-class_method).

### Add Ruby route and cross-file XPath-injection flow (2026-12-25)

The Ruby native graph pass now checks request-derived expressions passed to
receiver calls named `xpath` or `at_xpath`, both in route handlers and across
resolved project calls. A tainted first argument produces a CWE-643 candidate;
a fixed XPath expression with the request value passed through Nokogiri's
variable-binding arguments stays quiet. Findings map to CLI dataflow as
`request-input-to-xpath-injection`. Route-local, cross-file, and safe-binding
tests pass. The graph-taint, return-flow, and shared-model suites passed
(**1,272 tests**), Ruff passed, and `git diff --check` passed. This remains
LOW/INFO candidate coverage: the model is method-name based and does not
understand every XPath library or binding convention.

### Add Ruby cross-file XXE flow coverage (2026-12-25)

The Ruby native graph now follows route-derived XML through resolved helper
calls into Nokogiri when the sink explicitly enables `ParseOptions::NOENT`.
Default parsing and `NONET` alone stay quiet. The cross-file candidate carries
CWE-611, its call hops, and CLI `external-input-to-xxe` dataflow mapping. The
graph-taint, return-flow, and shared-model suites passed (**1,276 tests**),
Ruff passed, and `git diff --check` passed. This is LOW/INFO candidate coverage
for the modeled Nokogiri APIs; it does not establish coverage for every Ruby
XML parser or all parser option combinations.

### Detect Java and Kotlin external XML protocol allowlists (2026-12-25)

The native JVM XML settings scanner now reports non-empty string values assigned
through `setAttribute` or `setProperty` to JAXP `ACCESS_EXTERNAL_DTD` and
`ACCESS_EXTERNAL_SCHEMA` settings. Empty strings remain safe controls. Direct
same-block string aliases and the literal JAXP property URI are resolved, and
an overwrite to an empty value clears the unsafe setting; unresolved values
remain unknown. Java and Kotlin positive/safe tests pass alongside all
existing XML fixture checks (**4 tests**); Ruff and `git diff --check` pass.
This covers explicit JAXP property values and local aliases only; it does not
prove the runtime parser uses the configured factory.

### Probe request-body open redirects (2026-12-25)

Opt-in DAST body probes now send a synthetic external destination for primitive
fields named as redirect parameters (`next`, `return_url`, and the existing
redirect-name set). A CWE-601 finding requires a 3xx response whose `Location`
resolves to that exact synthetic origin. A fixed external OAuth destination
does not match and stays quiet. The check uses the existing maximum of three
body fields and adds at most one bounded redirect request per matching field;
the response is not followed and the probe value is not included in results.
JSON positive and fixed-destination negative tests cover the behavior.
Within the existing three-field body budget, redirect-named fields are selected
before ordinary primitive fields so a late `next` field is not crowded out by
earlier unrelated values. Results include redirect-probe status, truncation,
latency, and a redacted transport error or static skip reason for each probe.

### Restore Kotlin StAX Semgrep XXE coverage (2026-12-25)

The all-rule Semgrep fixture matrix exposed that the Kotlin XML rule recognized
DOM parser entity settings but omitted StAX `IS_SUPPORTING_EXTERNAL_ENTITIES`
and `SUPPORT_DTD` properties already covered by the native XML settings
scanner. The rule now includes the JAXP constants and their literal property
URIs. The matrix's positive StAX calls at fixture lines 12 and 13 are restored;
the paired false controls remain in the same Kotlin fixture. The complete
Semgrep fixture matrix passed (**13 tests**), the native XML scanner suite
passed (**4 tests**), Ruff passed, and `git diff --check` passed.

### Flag route-scoped sensitive state check then update (2025-12-25)

Added a native tree-sitter review hint for mapped HTTP handlers that check a
sensitive state field and then mutate the same field inside that branch. For
permission-like checks, it also flags selected state-changing action calls in
the checked branch. The scanner covers the 13 supported code languages and is
merged into CLI static analysis evidence as `security_race_hints`. It reports
LOW confidence, INFO, CWE-362 candidates because static syntax alone cannot prove concurrent access,
transaction isolation, or cross-process lock behavior. Visible Python `with`
and Java `synchronized` scopes are honored, as are synchronized and common
transaction annotations on method declarations. Explicit lock/unlock pairs,
locks hidden in helper calls, and database isolation semantics remain outside
this hint's model. Positive candidates across all 13 languages, visible lock
controls, no-check controls across all 13 languages, authorization-check/action
cases, and evidence integration are covered by focused tests (**33 tests**).

### Follow local Origin aliases in native CORS graph checks (2025-12-25)

Python and JavaScript/TypeScript native route graph checks now preserve
request-Origin identity through simple local assignments before a credentialed
`Access-Control-Allow-Origin` write. A later assignment to a fixed origin
invalidates the alias; request query values remain a quiet control. The
selected CORS regression tests passed (**72 tests**), Ruff passed, and
`git diff --check` passed. This extends local alias coverage in these two
language families only; it does not yet prove cross-file helper returns or
branch-sensitive alias state.

### Preserve Origin provenance across resolved helper arguments (2025-12-25)

Python and JavaScript/TypeScript native graph passes now carry a distinct
request-Origin taint class through resolved calls. A route handler can read
`Origin`, assign it locally, and pass it to a helper that writes the
credentialed CORS headers; a query parameter passed through the same helper
stays quiet. The selected CORS regression suite passed (**76 tests**), Ruff
passed, and `git diff --check` passed. The new flow tracks helper arguments,
not Origin returned from helper functions, and it does not add branch-sensitive
alias semantics.

### Preserve Origin provenance through helper returns (2025-12-25)

The native Python and JavaScript/TypeScript graph passes now register a
separate request-Origin taint model with the shared return-flow engine. A route
handler that receives an Origin value from a resolved helper return and writes
it to a credentialed CORS response is reported; helper returns of query input
remain quiet. The full graph-taint, shared-model, and return-flow suites passed
(**1,290 tests**), Ruff passed, and `git diff --check` passed. This still does
not prove branch-sensitive Origin alias state or add helper-return models to
the other supported language scanners.

### Preserve Origin provenance through Go helper returns (2025-12-25)

The Go native graph pass now uses a dedicated Origin taint model in the
existing return-flow engine. A route handler can receive an Origin value from
a resolved helper return and write it to a credentialed CORS response; a
helper returning a query parameter remains quiet. The full graph-taint,
shared-model, and return-flow suites passed (**1,292 tests**), Ruff passed,
and `git diff --check` passed. Equivalent helper-return coverage is still
needed for the other native web-language graph passes.

### Preserve Origin provenance through Java helper returns (2025-12-25)

The Java native graph pass now carries a dedicated Origin taint class through
resolved calls and return summaries. A handler that writes a helper-returned
request Origin to a response with credentials enabled produces a CWE-942 hint;
a helper returning a query parameter stays quiet. The full graph-taint,
shared-model, and return-flow suites passed (**1,294 tests**), Ruff passed,
and `git diff --check` passed. Kotlin, C#, PHP, Ruby, Rust, and Swift still
need equivalent helper-return coverage.

### Preserve Origin provenance through Kotlin and C# helper returns (2025-12-25)

Kotlin and C# native graph passes now carry a dedicated Origin taint class
through the existing resolved call and return summaries. A handler that writes
a helper-returned request Origin to a credentialed CORS response produces a
CWE-942 hint; helper returns of query parameters remain quiet. The full
graph-taint, shared-model, and return-flow suites passed (**1,298 tests**),
Ruff passed, and `git diff --check` passed. PHP, Ruby, Rust, and Swift still
need equivalent helper-return coverage.

### Preserve Origin provenance through PHP, Ruby, Rust, and Swift helper returns (2025-12-25)

PHP, Ruby, Rust, and Swift native graph passes now carry a separate
request-Origin taint class through resolved calls and return summaries. A
helper returning the request's `Origin` header into a credentialed CORS
response produces a CWE-942 hint; helper returns of query input or fixed
origins remain quiet. The first Swift regression exposed a mismatch between
Swift's `simple_identifier` tree nodes and the generic `identifier` matcher;
the sink now uses Swift's native identifier matcher. The full graph-taint,
shared-model, and return-flow suites passed (**1,306 tests**), Ruff passed,
and `git diff --check` passed. Helper-return coverage now exists across all
supported native web-language graph passes. Branch-sensitive Origin alias
state and path-sensitive sanitizer protection remain separate follow-up work.

### Prove CORS Origin allowlists with path-sensitive guard facts (2025-12-25)

The shared guard engine now classifies native CORS reflection as a dedicated
`cors_origin` sink. Its existing exact-value allowlist proof can therefore
recognize when the same Origin value is checked against a literal set and the
check dominates the credentialed response header write. A branch-only check
stays `unguarded`. The end-to-end positive and bypass-branch tests passed, as
did the complete graph-taint, shared-model, return-flow, and guard-facts suites
(**1,585 tests**); Ruff and `git diff --check` passed.

### Require Ruby XXE options to reach a Nokogiri parser (2025-12-25)

The Ruby XML-entity scanner previously flagged `Nokogiri::XML::ParseOptions`
constants even when code only assigned the option or never passed it to a
parser. It now checks supported Nokogiri XML, document, fragment, and reader
calls; simple same-scope aliases are tracked in source order, and a later safe
overwrite clears the unsafe alias. The Semgrep rule now also requires a
recognized parser call, keeping direct unsafe calls covered while unused
constants and safe parser options stay quiet. Native XML scanner tests passed
(**5 tests**), the all-rule marked-line Semgrep replay passed (**1 test**),
Ruff passed, and `git diff --check` passed. Alias tracking is intentionally
local and conservative; conditional assignments and cross-function aliases
are not proven.

### Report bounded JSON body-probe coverage in DAST results (2025-12-25)

Opt-in JSON body probes prioritize redirect-like fields and test at most three
primitive fields per write route. Results now state how many fields remained
untested and whether the per-route probe limit was reached; the aggregate JSON
result and CLI summary also report the total untested count. Regression tests
cover limit reached, all fields tested, and CLI reporting. The full DAST test
file passed (**138 tests**), Ruff passed, and `git diff --check` passed.

### Enforce form encoding for lowercase POST route methods (2025-12-25)

The DAST request-body checker already normalized the HTTP method for dispatch,
but its crawled-form content-type guard compared the raw endpoint method to
`POST`. A lowercase `post` could therefore send JSON to a discovered HTML form
instead of being skipped or using form encoding. The guard now uses the
normalized method. A regression test confirms no request is sent for a
lowercase POST form with a JSON body; the existing form-encoded positive and
missing-body controls remain in the focused test set. The complete DAST test
file passed (**139 tests**), Ruff passed, and `git diff --check` passed.

### Resolve typed Java Runtime aliases in native command taint (2025-12-25)

The native Java command sink now resolves a local or parameter receiver's
declared type, so request-tainted shell strings passed to
`Runtime r = Runtime.getRuntime(); r.exec(...)` are followed. A project-defined
class named `Runtime` is excluded from that JDK sink model. Positive alias and
shadowing controls pass, along with existing direct-shell and fixed-executable
controls. The complete native graph-taint file passed (**1,061 tests**), Ruff
passed, and `git diff --check` passed. This improves Aletheore-native Java
coverage; it does not claim a change to the Semgrep benchmark score or broad
command-array/ProcessBuilder alias coverage.

### Track stable Java ProcessBuilder shell aliases (2025-12-25)

The Java native graph now follows a locally initialized, explicitly typed
`ProcessBuilder` alias to `.start()` when its constructor or a later
`command(String...)`, `command(List.of(...))`, or
`command(Arrays.asList(...))` call uses a recognized shell and
`-c`/`/c`/`-command`, and a tainted value reaches an argument after that shell
prefix. Later assignments and command-setter calls replace the prior summary;
branch-dependent updates, unresolved helper mutation, and project-defined
`ProcessBuilder` types are excluded. Positive, ordinary-executable,
overwritten-command, branch-update, unresolved-helper-mutation, and
project-defined-type controls pass. The complete native graph-taint test file
passed (**1,069 tests**), Ruff passed, the complete graph return-flow suite
passed (**160 tests**), and `git diff --check` passed. Stored field builders
and arbitrary local list aliases remain outside this model.

### Require guarded upload type and size checks before storage (2025-12-25)

The mapped-upload review no longer treats reading `content_type` or `file_size`
as validation. Type evidence must occur in a guarded allowlist or explicit
type comparison; size evidence must occur in a guarded size/length comparison
before the first storage call. The Rust safe fixture now includes an actual
guard instead of merely reading metadata. Unsafe and safe controls still span
all 13 supported languages. The upload scanner suite passed (**10 tests**),
the mapped-evidence integration test passed (**1 test**), Ruff passed, and
`git diff --check` passed. The checks remain lexical hints and do not prove
that an allowlist or bound is appropriate.

### Preserve request-Origin aliases across conditional writes (2026-12-25)

The native Python, JavaScript/TypeScript, Go, Java, PHP, Ruby, C#, Kotlin,
Rust, and Swift CORS graph passes now retain request-Origin provenance when a
local alias is reassigned inside conditional control flow. A conditional
fixed-origin overwrite no longer hides the request value on paths where that
branch does not run; a conditional request-Origin assignment is likewise
treated as a possible source. Unconditional fixed overwrites and query
parameter controls remain quiet. The Go regressions passed (**6 tests**), the
C#/Kotlin regressions passed (**4 tests**), the Rust/Swift regressions passed
(**4 tests**), Java passed (**2 tests**), PHP/Ruby passed (**4 tests**), and
the full native CORS test selection passed (**129 tests**). Ruff and
`git diff --check` passed. PHP now admits bracketed `HTTP_ORIGIN` nodes into
route source discovery, and Ruby lets its dedicated CORS provenance proof
stand without a second, generic header/log taint proof. Java's existing
branch-sensitive alias helper passed the end-to-end cases. These are
conservative may-flows. This entry covers adapters with native web/API graph
passes; it does not imply web CORS analysis for C/C++.

### Detect route-local C# path traversal flows (2026-12-25)

The C# native graph now checks filesystem sinks in the mapped route handler,
in addition to sinks reached through cross-file calls. A `[FromRoute]` value
passed directly to `File.ReadAllText` produces a route-local CWE-22 candidate;
`Path.GetFileName` remains a quiet control. Findings map into the existing
CLI `request-input-to-path-traversal` dataflow category. The full C# graph
selection passed (**50 tests**), Ruff passed, and `git diff --check` passed.
This closes route-local sink coverage only; it does not prove general path
containment or symlink safety, and the candidate remains a hint.

### Detect route-local path traversal in remaining native adapters (2026-12-25)

The JavaScript/TypeScript, PHP, Rust, Kotlin, and Swift graph passes now
evaluate filesystem sinks in the mapped handler itself, alongside their
existing cross-file paths. Direct request-derived path values produce CWE-22
candidates; platform basename or filename controls remain quiet. Findings
map to CLI `request-input-to-path-traversal` paths with route-local source and
sink locations. The complete graph-taint module passed (**1,101 tests**),
including the route-local positives, safe controls, and CLI mapping checks;
Ruff's `E4`, `E7`, `E9`, and `F` checks passed, as did `py_compile` and
`git diff --check`. These route-local findings remain LOW-confidence hints;
the checks do not prove general containment, symlink safety, or path-sensitive
guard dominance. The complete strict Ruff configuration still reports
pre-existing findings in these large modules and was not represented as
passing here.

### Detect explicitly broad CSP base-uri sources (2026-12-25)

The static native CSP parser, generic Semgrep rule, and bounded DAST response
checks now report explicit `base-uri *`, `base-uri http:`, and
`base-uri https:` policies. The DAST check accounts for multiple enforced
policies and stays quiet when any explicit `base-uri` policy restricts the
effective base to `'self'`. Static CSP parsing gets the same policy
intersection behavior. Positive, safe, and intersecting-policy controls pass
with the CSP and DAST suites (**155 passed**); the Semgrep fixture replay
passed in the same focused selection (**18 passed**). This only detects
explicitly broad base-uri sources; it does not claim that a missing
`base-uri` directive is exploitable or that an application is free of
base-tag injection.

### Follow Java request-to-XXE flows through Aletheore's call graph (2026-12-25)

The Java native graph now traces request-derived XML into `DocumentBuilder`
parsing when the same factory or parser instance has an earlier explicit
external-entity, external-DTD, or XInclude enablement. It follows the local
factory-to-builder assignment, respects later disabling writes, emits CWE-611,
and maps route and cross-file findings into CLI `external-input-to-xxe`
dataflow. A cross-file route positive, disabled-entity overwrite control, and
project-defined parser facade control passed; the Java graph regression
selection passed (**155 tests**). This remains a bounded
candidate model: it does not model all SAX/JAXP provider defaults, reflection,
or parser configuration stored and returned across unrelated methods.

### Trace C# route XML into explicitly unsafe XmlReader settings (2026-12-25)

The C# native graph now follows route-derived XML through resolved calls into
`XmlReader.Create` when a typed `XmlReaderSettings` instance has both
`DtdProcessing.Parse` and a non-null `XmlUrlResolver`. It handles object
initializers and later settings writes, so a null resolver or prohibited DTD
mode stays quiet. Findings carry CWE-611 and CLI `external-input-to-xxe`
dataflow. The cross-file positive, safe-control, facade-exclusion, and C#
graph regression selection passed (**37 tests**). This bounded check does not
model settings passed from an unrelated configuration method or all XML parser
APIs.

### Trace PHP route XML into entity-enabled parsers (2026-12-25)

The PHP native graph now follows request-derived XML across resolved calls into
`simplexml_load_string` and `DOMDocument::loadXML` when `LIBXML_NOENT` or
`LIBXML_DTDLOAD` is explicitly present. DOMDocument receivers require built-in
type provenance; `LIBXML_NONET`, no entity flags, and a namespaced project
facade stay quiet. Findings carry CWE-611 and CLI `external-input-to-xxe`
dataflow. PHP graph regression selection passed (**43 tests**). This bounded
check does not resolve flag aliases, global libxml loader state, XMLReader, or
every DOM/SimpleXML API.

### Trace JavaScript and TypeScript route XML into libxmljs (2026-12-25)

The shared JavaScript/TypeScript native graph follows request-derived XML
through resolved calls into `libxmljs.parseXml` and `parseXmlString` when the
receiver is imported from the `libxmljs` package and the options object sets
`noent: true`. Default, `noent: false`, and a locally shadowed receiver stay
quiet. Findings carry CWE-611 and CLI `external-input-to-xxe` dataflow.
JavaScript/TypeScript XML flow cases passed across both parser adapters. This
bounded check requires a direct options object and does not model aliases or
other XML libraries.

### Trace Kotlin route XML into explicitly entity-enabled StAX readers (2026-12-25)

The Kotlin native graph follows route-derived XML through resolved calls into
StAX reader creation when a typed `XMLInputFactory` has both external entity
support and DTD support explicitly enabled. Explicitly disabling either
property stays quiet. Findings carry CWE-611 and CLI `external-input-to-xxe`
dataflow. Positive and both safe-property controls pass. This bounded check
requires local factory construction and direct property values; aliases,
provider defaults, SAX factories, and parser setup returned from helper methods
are not modeled.

### Trace Swift route XML into Foundation XMLParser (2026-12-25)

The Swift native graph follows request-derived XML through resolved calls into
a Foundation `XMLParser` only when the same parser has
`shouldResolveExternalEntities = true` before its `parse()` call. An explicit
false setting, a missing setting, or reassignment of the parser before parsing
stays quiet. Findings carry CWE-611 and CLI `external-input-to-xxe` dataflow.
The Swift positive and safe-control cases pass. This bounded check does not
model parser wrappers, `FoundationXML` configuration returned across helpers,
or other Swift XML libraries.

### Add native C and C++ XML entity setting checks (2026-12-25)

The native XML entity settings scanner now parses C and C++ source for direct
libxml2 parser flags that enable entity substitution or DTD loading, including
context-based parser configuration calls and global entity defaults. It
respects the explicit `XML_PARSE_NO_XXE` mitigation and reports malformed
source as a scanner skip. The scanner's fixture replay now includes the
existing positive and safe C/C++ libxml2 cases (**5 XML scanner tests passed**).
This is syntax-level parser-configuration coverage: it does not resolve
arbitrary option aliases or prove that parsed data is attacker-controlled.

### Detect route-local open redirects in all modeled web languages (2026-12-25)

The native route graph now reports request-derived destinations passed to
redirect sinks in Python, JavaScript, Go, PHP, and Java handlers, including
flows through same-file helpers. These flows previously required a file
boundary in four adapters; Java already emitted route-local candidates but its
CLI dataflow mapping omitted that rule ID. Ruby route-local redirect coverage
was already present. Findings use the existing
`request-input-to-open-redirect` CLI category. Fixed destinations in the new
language controls stay quiet. This closes route and same-file-helper flow
coverage for S4's six modeled languages; allow-list proof, framework-specific
redirect wrappers, and held-out precision remain separate work. The integration
regressions also assert that unique route-reachable flows are promoted to
MEDIUM and removed from the hint tier; they are not promoted to HIGH without
confirmed-flow evidence.

### Report Python route-local path traversal in CLI dataflow (2026-12-25)

The Python graph no longer drops a request-to-file flow solely because the
source and sink are in the route handler or in a same-file helper. Direct
request-controlled file opens now produce the route-path finding and the existing
`request-input-to-path-traversal` CLI category. A route-local canonical
`realpath` plus `commonpath` containment guard remains quiet. Existing
cross-file sanitizer controls for `safe_join`, `relative_to`, and `commonpath`
remain in the graph suite. An unconditional `candidate.relative_to(root)` now
also proves containment because an escaping path raises before the sink; a
conditional check or later overwrite keeps the finding. Complex aliasing and
symlink races still require additional modeling.

### Expand Python graph path sinks to common filesystem APIs (2026-12-25)

The native Python route graph now treats `Path.open()` and the direct `os`
filesystem operations `open`, `remove`, `unlink`, `mkdir`, `makedirs`,
`rmdir`, `stat`, `lstat`, `chmod`, `chown`, and `truncate` as path sinks.
Request-derived paths reach the existing CWE-22 CLI dataflow category, while
the existing canonical containment proof keeps guarded `os.remove()` and
`Path.open()` controls quiet. The complete graph-taint and static-analysis
orchestrator selection passed (**1,228 tests**); focused sink and containment
regressions passed (**11 tests**). This does not model every filesystem API,
multiple path arguments such as rename destinations, symlink races, or
cross-function exception semantics.

### Expand JavaScript graph path sinks to removal and rename APIs (2026-12-25)

The native JavaScript/TypeScript route graph now recognizes `fs.rm`,
`fs.mkdir`, `fs.rmdir`, and `fs.rename` variants as path sinks. Rename checks
both source and destination arguments, so request-controlled destinations are
not missed when the source is fixed. Route-local request paths produce CWE-22
CLI dataflow findings; a `path.basename` rename destination remains quiet.
The dedicated route tests passed (**5 tests**); graph and orchestrator suites
passed (**1,232 tests**). Other filesystem libraries and cross-function path
sanitizers remain outside this sink model.

### Check both paths in Go rename and link operations (2026-12-25)

The Go native route graph now checks both arguments to `os.Rename` and
`os.Link`. This catches request-controlled destinations when the source path
is fixed, while a `filepath.Base` destination remains quiet. The focused
regressions passed (**3 tests**); graph and orchestrator suites passed
(**1,235 tests**). Other multi-path APIs and symlink race behavior remain
outside this static path model.

### Check both Java `Files.move` paths (2026-12-25)

The Java native route graph now checks both source and destination arguments
to `java.nio.file.Files.move`. A request-controlled destination produces a
CWE-22 CLI path finding; a destination constrained by the typed JDK
`Path.getFileName()` model stays quiet. The focused cases passed (**2 tests**)
and the graph and orchestrator suites passed (**1,237 tests**). Other
multi-path `Files` overloads and wrapper-based sanitizer proofs remain open.

### Check Java `Files.copy` path overloads (2026-12-25)

The Java graph now checks the destination of `Files.copy` and also checks its
source when the argument is visibly a `Path` or `File`. It leaves the
`InputStream` overload out of path-source classification, reports request
paths on either path argument, and keeps a `Path.getFileName()` destination
quiet. Focused cases passed (**4 tests**); graph and orchestrator suites
passed (**1,241 tests**).

### Check both C# copy and move paths (2026-12-25)

The C# native route graph now inspects both path arguments to `File.Copy`,
`File.Move`, and `Directory.Move`. Request-controlled source or destination
paths map to CWE-22 CLI findings; a destination constrained by
`System.IO.Path.GetFileName` stays quiet. Focused cases passed (**5 tests**),
and graph plus orchestrator suites passed (**1,246 tests**). Other overloads
and wrapper-based sanitizer proofs remain open.

### Check both Rust copy, rename, and hard-link paths (2026-12-25)

The Rust native route graph now checks both arguments to `std::fs::copy`,
`rename`, and `hard_link`. Request-controlled source or destination paths
produce CWE-22 CLI findings; a `Path::file_name()` destination remains quiet.
Focused regressions passed (**4 tests**); graph and orchestrator suites
passed (**1,250 tests**).

### Check Kotlin Java NIO copy and move paths (2026-12-25)

The Kotlin native route graph now checks both arguments to `Files.move`, the
destination to `Files.copy`, and the source to `Files.copy` when it is visibly
a `Path`. It does not treat the `InputStream` overload as a filesystem path.
Request-derived paths produce CWE-22 CLI findings; `java.io.File(...).name`
used as the copy destination remains quiet. Focused regressions passed
(**5 tests**); graph and orchestrator suites passed (**1,255 tests**).

### Check Ruby File and FileUtils multi-path operations (2026-12-25)

The Ruby native route graph now checks both arguments to `File.rename`,
`File.link`, `File.symlink`, and `FileUtils.cp`, `cp_r`, and `mv`; `FileUtils.mkdir_p`
checks its destination. Request-controlled source or destination paths
produce CWE-22 findings, while `File.basename` on a move destination stays
quiet. Focused regressions passed (**8 tests**); full graph and orchestrator
validation passed (**1,263 tests**).

### Check C++ filesystem copy paths (2026-12-25)

The native C/C++ graph now recognizes `std::filesystem::copy` and
`copy_file`, checking both source and destination paths, plus
`remove_all`, `create_directory`, and `create_directories` destinations. A
request-controlled source or destination produces a CWE-22 candidate; a
`std::filesystem::path(...).filename()` destination stays quiet. Focused
regressions passed (**6 tests**); graph and orchestrator suites passed
(**1,269 tests**).

### Resolve imported Python security sink aliases (2026-12-25)

Python route path-taint now resolves module-level standard-library import
aliases before classifying filesystem sinks. This covers direct imports such
as `from os import remove as delete_path`, module aliases such as
`import os as filesystem`, and aliased built-in `open`. The same mapping now
covers imported `requests`/`httpx` clients and `os.system`/`subprocess.run`
command sinks. Existing path containment, fixed URL, and no-shell controls
stay quiet. Local parameter and assignment shadowing blocks alias rewriting
to avoid treating a same-named project callable as a security sink. Positive
and safe alias cases are covered. The full graph-taint suite passed
(**1,208 tests**); Ruff, `py_compile`, and `git diff --check` passed.

### Follow chained ORM filters in IDOR route hints (2026-12-25)

The native IDOR hint now follows bounded ORM-style `.filter(...).get(...)`
chains when a mapped route parameter reaches the lookup. An unscoped chained
fetch remains a review hint, while a filter binding `owner` to the current
request principal suppresses it. Comments and string literals cannot supply
the ORM receiver evidence. The full IDOR/webhook scanner suite passed
(**32 tests**), as did the evidence integration check (**1 test**). Ruff,
`py_compile`, and `git diff --check` passed.

### Add Paket lockfile coverage to NuGet SCA (2026-12-25)

The SCA collector now discovers `paket.lock` and extracts resolved packages
from Paket `NUGET` sections across dependency groups. It ignores Git-backed
source entries and more-indented dependency constraints, deduplicates the
same package/version across groups, preserves distinct resolved versions, and
reports the bounded package cap as partial advisory coverage. Direct parser,
repository-discovery, and truncation regressions passed (**3 tests**). The
full vulnerability suite passed (**144 tests**) and the SCA reachability
suite passed (**118 tests**); Ruff, `py_compile`, and `git diff --check`
passed.

### Add legacy NuGet packages.config coverage (2026-12-25)

NuGet SCA now reads exact package versions from legacy `packages.config`
files, including namespaced XML and nested project directories. It deduplicates
repeated entries case-insensitively using NuGet package ID semantics, reads
only package elements directly under the root, keeps `packages.config` pins
alongside `packages.lock.json` pins in mixed directories, ignores incomplete
XML entries, and reports the package cap as partial advisory coverage. Parser,
nested-discovery, mixed-manifest, false-positive-control, and truncation
regressions were added.

### Add npm shrinkwrap advisory coverage (2026-12-25)

SCA now discovers and parses `npm-shrinkwrap.json` as a resolved npm tree,
including nested non-hoisted packages. Where both npm lockfiles exist, the
shrinkwrap tree takes precedence for older npm versions; an explicit
`packageManager: npm@12...` selects `package-lock.json` because npm 12 no
longer reads shrinkwrap. Tests cover nested repository discovery, lockfile
precedence, and the declared npm 12 behavior.


### Resolve Python sink aliases against compiler scope (2026-12-25)

Python graph-taint sink alias resolution now uses Python's symbol table to
recognize function-local names declared by assignments, loop targets,
context-manager aliases, and local imports throughout the function. This
prevents an imported HTTP or command sink alias from being treated as active
when Python binds the same name locally, while attribute and subscript writes
do not falsely shadow that imported callable. If Python's compiler rejects
source accepted by tree-sitter, the existing bounded assignment fallback is
retained. The graph-taint suite passed (1,214 tests); Ruff, py_compile, and
git diff --check passed.


### Trace both Node copy paths for traversal (2026-12-25)

The JavaScript/TypeScript native route graph now checks both source and
destination arguments for Node filesystem copy operations: copyFile,
copyFileSync, cp, and cpSync, including fs.promises forms. Request-controlled
source and destination cases produce CWE-22 CLI dataflow candidates; a
path.basename-constrained destination remains quiet. The full graph-taint
suite passed (1,221 tests), as did Ruff, py_compile, and git diff --check.


### Move PHP SQL and Ruby shell taint rules onto shared models (2026-12-25)

The PHP SQL-injection and Ruby shell-command taint rules now reference the
shared per-language source/sanitizer registry instead of embedding those
lists in each rule. PHP SQL inherits the existing web-request source model,
including request JSON and filter-input forms, with its numeric, SQL-escape,
and quoted-value sanitizers in a dedicated shared model. Ruby shell input and
Shellwords/string escaping use named shared models. The model-consistency and
complete deterministic marked-line rule suites passed (18 tests total);
Ruff, py_compile, and git diff --check passed.


### Calibrate PHP deserialization syntax matches (2026-12-26)

The broad `php-unsafe-deserialization` rule matches every `unserialize()` call
without proving the input is attacker-controlled. It is now LOW-confidence,
INFO severity, and explicitly marked as a review hint. The separate
`php-unserialize-user-input` taint rule remains the high-signal request-flow
check. Added metadata regressions to prevent the syntax hint from being
reported as a confirmed vulnerability.


### Handle npm package-manager manifest read races (2026-12-26)

The SCA parser now treats an `OSError` while reading `package.json` as
unknown npm-version metadata and continues with its conservative legacy
lockfile precedence. A regression simulates the file becoming unreadable after
discovery while confirming an available shrinkwrap remains usable. The
npm-lock focused suite passed (**6 tests**), Ruff passed, and `git diff --check`
passed.


### Resolve aliased JavaScript filesystem sinks in graph taint (2026-12-26)

The native JavaScript/TypeScript route graph now recognizes named imports and
renamed filesystem namespaces through ESM and CommonJS forms, including
Node's `fs` and `fs/promises` module names. Request-controlled paths passed
to renamed read and write operations produce CWE-22 route findings; local
declarations or assignments shadowing the imported name and same-named imports
from project modules stay quiet. Graph and orchestrator suites passed (**1,298
tests**); Ruff, `py_compile`, and `git diff --check` passed.


### Resolve aliased Go filesystem sinks in graph taint (2026-12-26)

The native Go route graph now resolves filesystem sinks through imported
standard-library package aliases, including `os` and `io/ioutil`, instead
of trusting a receiver's spelling. It covers `WriteFile`, `ReadDir`, temp
file/directory creation, metadata changes, symlink creation, and both paths
to rename/link calls. A project package imported under the name `os` and a
local variable shadowing an imported alias stay quiet. Graph and orchestrator
suites passed (**1,307 tests**); Ruff, `py_compile`, and `git diff --check`
passed.


### Make regex guard proofs engine-specific (2026-12-26)

Guard-proof regex parsing now accepts only end-anchor spellings supported by the source language and treats final-newline semantics per engine. C#, Java, Kotlin, PHP, Python, Ruby, and Swift `$` anchors are not promoted as strict whole-input checks; Python's strict `\Z` and engines with strict `\z` retain their supported proofs. JavaScript identity escapes `\z` and `\Z` no longer get mistaken for end anchors. C# and Swift safe controls now use their absolute end anchor, while regressions retain unsafe C# `$`/`\Z` and JavaScript identity-escape cases. The graph-guard, graph-taint, and static-analysis orchestrator suites passed (**1,614 tests**); Ruff, `py_compile`, and `git diff --check` passed.


### Detect partially configured session cookie flags (2026-12-26)

The cross-language cookie review hint no longer goes quiet when only one recognizable attribute is present. Server cookie writers are flagged when any of Secure, HttpOnly, or SameSite is missing; browser `document.cookie` checks only Secure and SameSite, which JavaScript can set. Added partial-setting positives in Python and JavaScript while retaining fully configured safe controls across the existing supported-language fixtures. The full deterministic marked-line Semgrep replay passed (**1 test**, all catalog fixtures checked); the regex remains a LOW-confidence review hint because framework defaults and cookie purpose are context dependent.


### Obsolete cipher coverage (2026-12-26)

- Added a LOW-confidence INFO CWE-327 hint for DES, 3DES/DESede, and RC4 API use, with two positive API examples (DES-family and RC4) plus a modern AEAD safe control in all 13 supported languages. The complete local deterministic marked-line catalog test passed.
- Pinned OWASP Benchmark Java 1.2 rule-only replay (Semgrep 1.177.0): new rule **130 TP / 0 FP / 0 FN / 116 TN** on 246 scorable CWE-327 cases. Existing AES/ECB hint alone: **0 / 27 / 130 / 89**. Combined: **130 / 27 / 0 / 89** (82.8% precision, 100% recall); all 27 remaining false positives come from the older ECB hint.
- Scan/label hashes, reproduction command, and scope limitations are recorded in `benchmarks/deterministic-sast-corpora/OWASP_BENCHMARK_JAVA_2026-12-19.md`. This is planted-benchmark rule evidence, not held-out full-catalog precision evidence.


### Full-catalog OWASP replay and Java CWE-330 flow (2026-12-26)

- Added two low-confidence INFO CWE-330 checks for weak Java PRNG output reaching sensitive cookies/session attributes, including the Random.nextBytes to Base64 security-value case. Safe SecureRandom and nonsensitive uses remain quiet. The full deterministic marked-line catalog gate passed after both additions.
- Full live 514-rule Semgrep catalog replay: 2,766 Java files, 86 applicable rules, 3,785 findings, zero scan errors/skips/timeouts. Raw results: **999 TP / 423 FP / 333 FN / 859 TN** (70.3% precision, 75.0% recall). After the production Java dead-branch filter: **999 / 55 / 333 / 1,227** (94.8% precision, 75.0% recall).
- CWE-330 now scores **218 TP / 0 FP / 0 FN / 275 TN**. CWE-327 remains **130 / 27 / 0 / 89**, with the safe-case alerts from the older ECB hint. Full per-CWE results and checksums are recorded in the benchmark report. This is planted-benchmark development evidence, not held-out promotion evidence.


### Java SHA-1 provider spelling gap (2026-12-26)

The pinned OWASP Benchmark replay exposed a concrete CWE-328 gap: Java permits
`SHA1` as an algorithm name, while the existing hash hint only matched
`SHA-1`. Added the alias to the existing weak-hash rule, covering provider
arguments as well. On the same pinned 1.2 corpus, CWE-328 improved from 28 TP /
0 FP / 101 FN / 107 TN to 89 TP / 0 FP / 40 FN / 107 TN. The full 514-rule
catalog replay completed with zero scan errors, skipped rules, or taint
fixpoint timeouts. This is a planted-corpus development result; the rule stays
LOW/INFO pending held-out precision evidence.


### Resolve bundled Java weak-hash configuration (2026-12-26)

The remaining 40 CWE-328 misses were not unknowable runtime values: the
pinned repository includes a classpath `benchmark.properties` file with
`hashAlg1=MD5`, while the 33 safe cases load `hashAlg2=SHA-256`. Added a
native scanner that resolves a unique classpath resource, reads Java
properties, and follows the resolved key through a local `Properties.getProperty`
assignment into `MessageDigest.getInstance`. The scanner abstains on ambiguous
resources and unknown mutation paths, and its finding carries both the config
source and digest sink locations.

The custom scan found 40 vulnerable cases and no safe-case hits. Combined with
the filtered 514-rule Semgrep replay, CWE-328 scored **129 TP / 0 FP / 0 FN /
107 TN**. Overall across the ten scored CWEs, the combined result is **1,100
TP / 55 FP / 232 FN / 1,227 TN**. Seven focused scanner tests and 93 combined
scanner/orchestrator/cache/deterministic-rule tests passed. This is planted
benchmark development evidence, not held-out precision evidence.


### Java XPath flow precision and native graph coverage (2026-12-26)

The Java constant-dead-branch proof now applies to `java-xpath-injection`
findings and only reads arguments at XPath `evaluate`/`compile` sites. It
removes a Semgrep result only when the request-derived assignment is proven
unreachable and the sink value is fully determined by live constant writes.
Unknown conditions, parse errors, and live tainted branches keep the finding.

Aletheore's native Java graph pass recognizes request-tainted expressions at
declared `XPath` receivers and follows resolved route-to-call edges, including
request values returned from a cross-file wrapper. Graph candidates carry
CWE-643 and the existing request-flow evidence shape. Unit and benchmark
controls cover cross-file flow, wrapper sources, non-XPath receivers, live
branches, dead branches, and fixed XPath expressions.

On the pinned OWASP Benchmark Java 1.2 corpus, 35 CWE-643 servlet handlers
were mapped. The native graph found all 15 vulnerable cases and none of the 20
safe cases; after proof-based Semgrep suppression, CWE-643 case metrics are
15 TP / 0 FP / 0 FN / 20 TN. Across the full 10-CWE supported slice, combined
metrics are 1,061 TP / 42 FP / 271 FN / 1,240 TN. This is planted-benchmark
evidence, not held-out public-repository precision or rule-promotion evidence.

Validation: Java constant-branch, XPath graph, and deterministic Semgrep
fixture/catalog tests passed (**70 tests**); the focused Java graph suite
passed (**161 tests**); the final dedicated XPath graph/CLI suite passed
(**5 tests**). Ruff, `py_compile`, and `git diff --check` passed.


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


### Java command collection and array flow evidence

The native Java graph traces request-derived values through local command lists and string arrays into shell-backed `ProcessBuilder` and `Runtime.exec` calls. For tainted process environments, it requires a uniquely resolved local classpath script whose source directly evaluates or executes an environment variable. Unresolved helpers, ambiguous script paths, noninterpreting scripts, and unsupported mutations remain quiet. Across all 251 labeled servlet handlers and 7,837 call edges, the graph emitted 80 candidates with zero skips. The pinned OWASP CWE-78 slice scored **126 TP / 3 FP / 0 FN / 122 TN**; the ten-CWE cohort scored **1,262 TP / 39 FP / 70 FN / 1,243 TN**. The three CWE-78 false positives were present in the Semgrep baseline; the graph added no safe-case alerts. A small local Temurin JDK 25 reproduction showed a valid `FOO=...` environment entry reaches an evaluated script variable, while a malformed raw entry does not. This is local runtime evidence, not a built benchmark application or held-out precision result. The remaining Java benchmark misses belong to other CWEs; the native graph/test reproduction and checksums are in the OWASP report. Java graph-taint tests: **174 passed**; Ruff and `git diff --check` passed.


### Native vcpkg package-call reachability for C and C++ (2026-12-25)

The SCA reachability annotator now uses Aletheore's C/C++ parser and call graph for vcpkg advisories. It recognizes direct API calls only for explicit header/API pairs for `fmt`, `zlib`, `libcurl`, `openssl`, `libxml2`, `sqlite3`, `c-ares`, `libssh2`, `libpng`, and `libarchive`; it follows route and CLI roots across resolved C/C++ call edges. Positive fixtures exercise all ten mappings. Unknown port mappings and indirect API references stay unknown, and direct calls outside known roots stay unresolved. Reachability annotation never removes the advisory finding. Additional controls cover function-pointer references, unrelated symbol-prefix lookalikes, and unknown ports. SCA reachability plus advisory tests passed (**292 tests**); Ruff and `git diff --check` passed. This is a conservative adapter for these explicit mappings, not complete vcpkg package API coverage.


### Preserve distinct same-line security sinks during finding deduplication (2026-12-25)

Same-path, same-line, same-CWE findings now merge across native graph and Semgrep only when both findings have matching sink columns, or when neither producer supplies a column. If only one side has a column, the reports stay separate because the available evidence does not prove that they identify the same call. Same-rule native and Semgrep deduplication also includes column in its identity, preserving multiple findings from one line. The unknown-column fallback remains line-based and can still be ambiguous when both producers omit columns. The orchestrator and real-Semgrep scanner suites passed (**154 tests**) with the local CA trust-anchor environment configured; Ruff and `git diff --check` passed.


### MD5/SHA-1 documentation comment precision (2026-12-26)

Inspection of the held-out Zod cohort found that the weak-crypto generic rule
flagged documentation such as `// MD5 (16 bytes)` and `// SHA1 (20 bytes)` as
hash calls. Its bare-call branch now requires a plausible code argument start
and retains one bounded nested call, while qualified API branches are
unchanged. Added negative controls for the exact TypeScript documentation
forms and a positive PHP nested-call fixture. This is a targeted regression
fix, not a precision estimate; its marked-line fixtures are verified by the
deterministic Semgrep suite.


### Archive traversal rejecting-guard proof correction (2026-12-26)

- An adversarial Python case showed the native archive-slip scanner could
  suppress a finding when an unsafe-path guard contained only a nested,
  conditional `raise`. Escaping paths where that nested condition was false
  still reached the file write.
- The proof now accepts a rejecting containment guard only when its body has a
  top-level `raise`, `return`, or `continue`; nested conditional exits no
  longer count as unconditional path termination. The regression first failed
  against the old code because it produced no finding, then passed after the
  correction.
- Archive-slip scanner suite: **19 passed**. Ruff and `git diff --check`
  passed. This tightens the existing Python proof; it does not establish
  complete control-flow or symlink-race analysis across languages.


### Security race lock-context precision (2026-12-26)

- A route-level race-hint test showed a comment containing “lock” or
  “transaction” inside an ordinary Python `with` block suppressed a
  check-then-update candidate even though the context manager provided no
  synchronization.
- The scanner now recognizes Python guards from the parsed context-manager
  expression itself, ignoring comments and lock-like names passed only as
  arguments to unrelated managers. Language constructs with explicit
  `synchronized`, `lock`, or `critical_section` semantics retain their direct
  suppression behavior. Both regressions failed before the fixes and pass
  after them.
- Security-race scanner suite: **35 passed**. Ruff and `git diff --check`
  passed. This remains a LOW-confidence race hint; a context manager named
  like a lock is not proof of runtime atomicity.


### Conditional IDOR owner fallback precision (2026-12-26)

- Python and JavaScript regressions showed the IDOR hint suppressed a lookup
  when an owner expression mentioned the current principal but could fall
  back to a request-controlled owner (`if/else` or `||`).
- Owner-scoped suppression now rejects conditional and logical-fallback
  expressions, keeping the route lookup as a review hint. Plain principal
  bindings and the existing nested helper binding remain quiet controls.
- The new regression failed before the change and passes afterward. IDOR,
  static-analysis orchestrator, and evidence suites: **206 passed**. Ruff and
  `git diff --check` passed. This remains a heuristic hint, not a proof of
  object-level authorization.


### JWT inline-claims expiry hint (2026-12-26)

- Added a LOW-confidence INFO hint for common inline JWT signing calls in
  Python, JavaScript/TypeScript, Go, Rust, Ruby, PHP, Java/Kotlin JJWT builder
  chains, and the .NET `JwtSecurityToken` named-argument constructor. The rule
  checks for a visible `exp` claim in inline payloads, a visible `expiresIn`
  option in Node signing calls, expiration calls or `exp` claims in JJWT builder
  chains, and `expires:` in .NET constructors with named claims and credentials.
- Positive fixtures cover all ten source-language syntax forms; safe
  controls cover explicit expiry claims and signing options. The rule remains
  advisory because expiry requirements are policy-specific and variable
  claim objects or library wrappers cannot be resolved by this syntax match.
  Swift and C/C++ JWT libraries have no single API shape this rule can safely
  assume.
- Comment-only positive examples, including inline block comments, remain
  quiet through a paired comment exclusion; a real-Semgrep regression exposed
  and fixed this generic-regex false positive.
- Applied the same comment exclusion to `jwt-algorithm-none`; line and block
  comment examples of an unsigned JWT header now have a dedicated quiet
  regression fixture. This prevents documentation from becoming a security
  finding while preserving detection of code strings and object literals.
- The full real-Semgrep deterministic fixture/catalog suite passed (**14
  tests**); Ruff and `git diff --check` passed. Catalog count: **515 rules**.


### JWT expiry proof across embedded comments

- Adversarial fixtures exposed two missed JWT expiry hints: an `exp` field
  mentioned only in a TypeScript block comment and a `.expiration(...)` call
  mentioned only in a Java block comment both suppressed the generic regex.
- Added a Tree-sitter supplement to the Semgrep result pipeline for all ten
  language syntax forms covered by the JWT expiry rule: Python `jwt.encode`,
  JavaScript/TypeScript `jwt.sign`, Go `jwt.NewWithClaims`, Rust
  `jsonwebtoken::encode`, Ruby `JWT.encode`, PHP `JWT::encode`, Java/Kotlin
  JJWT `compact()` chains, and .NET `JwtSecurityToken` constructors. It checks
  parsed claim keys, builder calls, struct fields, or named arguments so
  comment text cannot count as an expiry.
- Added adversarial fixtures for inline comments in each of those signing
  shapes, plus safe controls with real expiry. Comment-only examples stay
  quiet. Swift and C/C++ remain outside this rule because it has no assumed JWT
  API shape for those languages.
- Verification: the real-Semgrep deterministic fixture/catalog suite passed
  (**14 tests**) and `test_semgrep_scanner.py` passed (**83 tests**). Ruff and
  `git diff --check` passed with this worktree's `src` first on `PYTHONPATH`.


### Fresh Java CWE-89 replay: Semgrep proof plus native route graph (2026-12-26)

- Replayed the pinned OWASP Benchmark Java 1.2 checkout at
  `86d670ff5ef683a73ba81926c7ba69412e77d364` against all 504 labeled CWE-89
  cases (272 vulnerable, 232 safe). The expected-results SHA-256 is
  `1809f6a690c6cf7dd6685df6ebe2eef8fe3ca93d19a7ca0ce45987ca4f5d78e1`.
- Semgrep OSS 1.177.0 ran the current materialized `sql-injection.yaml` with
  no errors or skipped rules. Before Aletheore's Java constant-dead-branch
  proof, case-level scoring was **227 TP / 137 FP / 45 FN / 95 TN**. Applying
  the same proof used by the scanner removed all 137 safe-case alerts and no
  vulnerable cases: **227 TP / 0 FP / 45 FN / 232 TN**. The captured Semgrep
  JSON stream SHA-256 was
  `2b8ae5cdc14a80fb71057e9d424fd8ab10b46417969b958ebcc87baee7156bb7`.
- A fresh native Java graph pass mapped 1,512 SQL routes over 7,837 call
  edges, reported zero skips, and produced 272 CWE-89 candidates. It scored
  **272 TP / 0 FP / 0 FN / 232 TN**. The Semgrep-plus-graph union had the same
  case-level score. Rule and shared taint-model SHA-256 values were
  `04e0768424a310194d8d28594940573efd836adf215a6d8b65d712c329288e93` and
  `e78a843422eaad32696d9f3ab1b0b087d27f7e54b17e2c8cca0f24ca50b6aa40`.
- This is a fresh replay of an inspected planted benchmark, not held-out
  repository evidence. It verifies the current Java CWE-89 behavior only; it
  does not justify promoting SQL hints or generalizing the score to other
  languages and frameworks.


### Route-local command flow mapping across web languages (2026-12-26)

- Native request-to-shell flows now cover direct route handlers in Python,
  JavaScript/TypeScript, Java, Go, PHP, C#, Swift, Kotlin, and Rust; Ruby
  already had route-local command analysis. Route-local findings use distinct
  rule IDs where the adapter separates route and cross-file paths, and all
  map to CLI `request-input-to-command-injection` dataflow. Java's existing
  route-local ID is included in that mapping.
- Existing per-language shell requirements remain in force. Paired fixed
  command controls stay quiet, and user-facing descriptions now describe the
  route-reachable graph rather than claiming every flow is cross-file. C/C++
  retain their separate external-input graph model without web-route labels.
- Graph taint and return-flow suites passed (**1,447 tests**). SCA
  reachability, evidence, and CLI summary suites passed (**278 tests**),
  confirming the graph-based SCA annotation still retains findings when
  reachability is unknown and does not use package reachability as proof of a
  vulnerable symbol outside the ecosystems that provide affected-function
  metadata. Ruff and `git diff --check` passed.


### Native route-local command injection across web graph adapters (2026-12-26)

- Expanded native request-to-shell analysis from cross-file-only checks to
  direct handler sinks for Python, JavaScript/TypeScript, Go, PHP, C#, and
  Swift. Java already selected route-local versus cross-file rule IDs, and
  Ruby, Kotlin, and Rust already had route-local command checks.
- Kept each language's existing sink restrictions: Python requires an enabled
  shell API, Node requires a shell-backed child-process API, Go requires a
  recognized shell and control flag, PHP recognizes shell execution APIs, C#
  recognizes shell-backed `Process.Start`, and Swift recognizes `system` or
  `popen`. Fixed command strings remain quiet in paired controls.
- Route and cross-file findings map to CLI
  `request-input-to-command-injection`; Java's existing route-local rule ID
  now maps there too. `test_graph_taint.py` and
  `test_graph_taint_return_flow.py` passed (**1,447 tests**); Ruff and
  `git diff --check` passed. C and C++ keep their separate native external
  input and command models rather than being assigned web route semantics.


### Native Kotlin and Rust route-local command injection (2026-12-26)

- Kotlin and Rust graph-taint analysis now checks shell-backed command sinks
  in the route handler itself as well as in resolved helper paths. Findings
  use separate route-local and cross-file rule IDs and both map to CLI
  `request-input-to-command-injection` dataflow.
- Kotlin still requires a shell executable and shell mode in `ProcessBuilder`
  or `Runtime.exec`. Rust still requires a tainted `.arg`/`.args` within a
  statement that launches a recognized shell with `-c`, `/c`, or `-command`.
  Fixed shell text and direct non-shell process arguments stay quiet.
- Added route-local positive and fixed-command controls for both languages.
  `test_graph_taint.py` and `test_graph_taint_return_flow.py` passed (**1,440
  tests**); Ruff and `git diff --check` passed. These rules detect visible
  graph flows, not every shell wrapper or runtime construction pattern.


### Native Swift Vapor open-redirect flow (2026-12-26)

- Added route-local and cross-file request-to-redirect candidates for Vapor's
  `Request.redirect(to:)`. The sink requires an imported Vapor module and a
  receiver parameter typed as `Request` or `Vapor.Request`, which avoids
  treating unrelated custom `redirect` methods as Vapor sinks.
- Fixed literal destinations stay quiet. Both route-local and helper-mediated
  flows map to CLI `request-input-to-open-redirect` dataflow with CWE-601.
- Added positive, fixed-destination, and non-Vapor receiver controls.
  `test_graph_taint.py` and `test_graph_taint_return_flow.py` passed (**1,438
  tests**); Ruff and `git diff --check` passed. This remains a graph taint
  candidate and does not prove that every Swift server framework is modeled.


### C/C++ SQL escaped-value context proof (2026-12-26)

- `mysql_real_escape_string` now preserves taint on the escaped output until a
  `sprintf`/`snprintf` format proves the value occupies a single-quoted SQL
  literal. An escaped buffer passed as the complete query remains a finding.
  The proof resolves direct format literals and local string-literal variables
  with no reassignment; unrecognized or mutable format expressions stay tainted.
- The pinned CASTLE C250 v1.3 CWE-89 slice was freshly replayed at upstream
  commit `0f1105172d7b7d1daec336f1803f3a2aec7bac5b`. Native graph results were
  **6 TP, 0 FP, 0 FN, 4 TN**. Semgrep 1.177.0 alone returned **5 TP, 2 FP,
  1 FN, 2 TN**; applying the production sink-proof filter returned **5 TP,
  0 FP, 1 FN, 4 TN**. Their union returned **6 TP, 0 FP, 0 FN, 4 TN**. No
  Semgrep errors or graph skips occurred. The safe controls are the custom
  digit validator (`89-8`) and the MySQL escaped value inserted as a quoted
  literal (`89-9`). The escaped value used as an unquoted `%s` remains unsafe.
- Full `test_graph_taint.py` and `test_graph_taint_return_flow.py` passed
  (**1,451 tests**); Ruff and `git diff --check` passed. Reproduction details
  and input/rule/output hashes are in
  `benchmarks/deterministic-sast-corpora/CASTLE_CWE89_2026-12-21.md`.
- This is development evidence on the inspected microbenchmark. It does not
  establish held-out or broad C/C++ repository precision and does not justify
  confidence promotion.


### Native C/C++ credentialed CORS Origin reflection (2026-12-26)

- Aletheore's native C/C++ graph now detects a libmicrohttpd request `Origin`
  flowing into `Access-Control-Allow-Origin` when the same response also sets
  `Access-Control-Allow-Credentials: true`. It also recognizes Crow's C++
  `request.get_header_value("Origin")` source and `response.add_header(...)`
  sink. The shared C/C++ request-source model includes `get_header_value` so
  other native taint checks can consume that request input. Findings are
  CWE-942 LOW/INFO candidates mapped into CLI
  `request-input-to-cors-origin-reflection` dataflow.
- Positive and quiet controls cover C and C++ syntax, static origins, query
  parameters, fixed overwrites, two-step local Origin aliases, and credentials
  enabled on a different response object. The native graph follows exact
  request-Origin arguments into helper parameters; query and form values passed
  through the same helpers stay quiet. Cross-file CLI paths assert complete
  argument bindings. The C/C++ CORS and CLI mapping selection passed (**81
  tests**); the full graph-taint suite passed (**1,312 tests**); graph and
  Semgrep taint-model suites passed (**110 tests**). Python compilation and
  `git diff --check` passed.
- This does not prove response emission, follow helper returns, model other
  C/C++ web frameworks, or prove branch-sensitive allowlist dominance.
  Findings remain review candidates, not confirmed vulnerabilities or
  held-out precision results.


### C/C++ credentialed CORS Origin helper-return flow (2026-12-26)

- The native C/C++ graph now also follows a request `Origin` returned from a
  resolved helper into a later helper that writes
  `Access-Control-Allow-Origin`, when the same response enables credentials.
  A dedicated source model distinguishes the actual header from query/form
  values, even when both are returned through the same call graph.
- Positive and quiet controls cover libmicrohttpd C and Crow C++ APIs. The
  CLI dataflow checks require resolved helper hops with complete argument
  bindings. Findings remain LOW/INFO candidates; this does not prove response
  emission or branch-sensitive allowlist dominance.
- Validation: all C/C++ returned-Origin cases passed (**4 passed**); the full
  graph-taint suite passed (**1,316 passed**). Ruff, Python compilation, and
  `git diff --check` passed.


### Prove native C/C++ CORS Origin allowlists (2026-12-26)

- Shared guard facts recognize exact C/C++ `strcmp(value, literal) == 0` and
  `!= 0` checks as allowlist facts. A rejecting guard can prove the same
  request-Origin value is restricted before credentialed CORS output.
  Conditional-only checks and checks followed by an Origin overwrite remain
  unguarded; bounded `strncmp` comparisons do not prove whole-value equality.
- Eight positive and negative guard cases cover libmicrohttpd C and Crow C++.
  The full graph-taint and guard-facts suites passed (**1,631 tests**); Ruff,
  Python compilation, and `git diff --check` passed.


### Verify Python framework parameter sources at high-risk sinks (2026-12-26)

The native Python graph now has regression coverage for framework-bound
parameters across more than SQL sinks. Flask `<path:name>` and FastAPI
`Path(...)` route values reach a cross-file file read and produce a CWE-22
candidate. An implicit FastAPI scalar parameter reaches an outbound HTTP URL
and produces an SSRF candidate; a `Depends(...)` parameter remains quiet.
These cases exercise Aletheore's route graph and call graph with positive and
safe controls. The complete Python graph-taint suite passed (**1,132 tests**). They verify the
existing shared framework source model; they do not measure held-out
precision or establish that every framework parameter is modeled.

The PyPI SCA path also consumes OSV/PyPA affected import attributes, resolves
Python import aliases, and asks Aletheore's route and verified CLI call graph
whether the affected symbol is called. The complete focused SCA reachability
and vulnerability test files passed (**123** and **139 tests**,
respectively), including a cross-file affected-symbol flow and advisory-detail
ingestion case. Package-level reachability remains the fallback when advisory
symbol metadata is absent.


### Recognize camel-case IDOR owner bindings (2026-12-26)

The native route-lookup IDOR hint now recognizes camel-case ownership fields
such as `ownerId`, `userId`, `tenantId`, and `createdBy`, alongside their
snake-case forms. It still suppresses a lookup only when the ownership field
itself is bound to a current-principal expression; unrelated principal
mentions do not count. JavaScript and C# safe controls pass, and the complete
IDOR/webhook scanner test file passed (**31 tests**). This remains a review
hint: it does not prove that all authorization paths or indirect ownership
filters are modeled.


### Close CodeQL scanner findings with source-level regression evidence (2026-12-26)

- The schema-index scanner's shared SQL identifier fragments use possessive quantifiers, preventing repeated ambiguous backtracking on malformed qualified identifiers. A regression exercises a 10,000-segment near-match ending in an invalid character.
- Network-plan hostname disclosure parses configured URLs with `urlsplit` and reports only the parsed hostname; registry-domain coverage uses exact equality rather than substring matching. Credential-bearing URLs and malformed values have explicit controls.
- The relevant schema-index and network-plan source/test blobs match the current PR head. The two associated CodeQL review threads are resolved. Focused suites passed (**73 tests**): `test_schema_index_scanner.py` and `test_onboarding_network.py`.


### Read RustSec's documented flat affected-function metadata (2026-12-26)

- The Cargo SCA extractor now accepts the OSV Rust advisory form `affected[].ecosystem_specific.functions`, as well as RustSec's nested `affects.functions` and `affected_functions` variants. Entries remain scoped to the exact affected crate and are deduplicated before symbol reachability checks.
- Added a regression for flat metadata, duplicate symbols, malformed entries, and another crate's function. The source and test files are based on the current PR head. The full SCA reachability test file passed (**145 tests**) in an isolated overlay using current PR-head versions of the changed source and test files. This improves advisory-driven precision when RustSec publishes its documented flat function list.


### Deserialization confidence tiers (2026-12-26)

- Pattern-only Python, Java, C#, Ruby, and Swift deserialization checks are now MEDIUM/WARNING candidates. They identify dangerous deserialization APIs without proving that attacker-controlled data reaches them, so they no longer claim HIGH confidence. PHP's standalone syntax rule remains a LOW/INFO hint; its separate request-input taint rule remains intact.
- Added a catalog regression that checks all five syntax-only rules retain the MEDIUM tier. The existing positive and safe-control fixture gate remains the behavior check. Semgrep 1.177.0 scanned six fixture files with the five rules: it found all eight unsafe call sites, no safe-control findings, no errors or skipped rules, and no taint fixpoint timeouts. The catalog metadata regression module compiled and its five-rule tier assertions passed.


### Detect Java trust-all X509 callbacks (2026-12-26)

- Added a CWE-295 security rule for an empty `checkServerTrusted` method inside an anonymous `X509TrustManager`, including fully qualified type names. A callback that delegates validation or fails closed is a quiet control; a same-named method outside a trust manager is also quiet.
- Semgrep 1.177.0 found both unsafe callback forms and no controls in the fixture (**2 findings, 1 file, no scan errors, skipped rules, or fixpoint timeouts**). The rule remains limited to explicit empty callbacks; inherited, aliased, or helper-based trust implementations require further model coverage.


### Java extended trust-manager overloads (2026-12-26)

- Extended the CWE-295 empty-callback rule to anonymous `X509ExtendedTrustManager` implementations, including the socket and engine `checkServerTrusted` overloads and the two-argument overload inherited from the base API.
- The fixture contains three unsafe empty overloads and three fail-closed `CertificateException` controls. Semgrep 1.177.0 found all three unsafe sites and no fail-closed controls, with one rule and one Java file scanned and no scan errors.
- This remains a narrow structural check; it does not infer custom validation delegated through helpers or non-empty callbacks.


### Python urllib3 and ssl verification bypasses (2026-12-26)

- Extended the existing CWE-295 Python TLS rule to cover urllib3 `PoolManager` and `HTTPSConnectionPool` configured with `ssl.CERT_NONE`, including direct and explicit imported names, plus `ssl._create_unverified_context()`.
- Added positive fixtures for each bypass and safe controls for `ssl.CERT_REQUIRED` and `ssl.create_default_context()`. A focused Semgrep 1.177.0 replay found all five unsafe forms and no safe controls, with no errors or skipped rules.
- This remains explicit API-shape coverage; dynamically assembled SSL contexts and helper-return aliases need graph-backed flow modeling.


### Python urllib3 string and numeric verification values (2026-12-26)

- urllib3 also accepts `cert_reqs="CERT_NONE"` and numeric `0` as disabled verification values. The Python TLS rule now recognizes those forms on `PoolManager` and `HTTPSConnectionPool`, including directly imported class names, alongside `ssl.CERT_NONE`.
- Added eight unsafe string/numeric positive cases and two `CERT_REQUIRED` controls. A focused Semgrep 1.177.0 replay matched the unsafe constants and kept the required-verification controls quiet.


### Apache Java TLS bypass APIs (2026-12-26)

- Expanded the CWE-295 Java TLS rule beyond custom `HostnameVerifier.verify() == true` callbacks to Apache `NoopHostnameVerifier`, legacy `AllowAllHostnameVerifier`, `TrustAllStrategy`, and custom always-true `TrustStrategy` callbacks. The check remains MEDIUM-confidence INFO because these APIs are dangerous configurations whose runtime wiring is not proven.
- Added unsafe fixtures for singleton, constructor, qualified class, and custom strategy forms, plus default/strict verifier and selective trust-strategy controls. Focused Semgrep 1.177.0 replay found every marked unsafe use and kept the safe controls quiet.
- Apache documentation confirms `NoopHostnameVerifier` turns hostname checks off and `TrustAllStrategy` accepts all certificates: https://hc.apache.org/httpcomponents-client-5.6.x/current/httpclient5/apidocs/org/apache/hc/client5/http/ssl/TrustAllStrategy.html


### Apache Java TLS trust-strategy lambdas (2026-12-26)

- The Java CWE-295 rule now also detects an always-true lambda nested in an Apache `loadTrustMaterial` call. The call-site context keeps unrelated boolean lambdas out of this pattern.
- Added Apache 4 and 5 unsafe lambda fixtures and a selective-chain safe control. Semgrep 1.177.0 found both unsafe lambdas and kept the safe strategy quiet; the full Java TLS fixture replay remains part of the check.


### Java NIO link and rename destinations (2026-12-26)

- The native Java path graph now checks both path arguments to `Files.createLink` and `Files.createSymbolicLink`, and checks the destination passed to `File.renameTo`. It also recognizes `java.io.File.getName()` as a basename sanitizer only when the receiver is a JDK `File`.
- Added five unsafe route-flow regressions for both arguments to the NIO link APIs and the rename destination, plus a safe basename control. The six focused tests passed (**6 passed**) using the current PR-head Java graph implementation and current model/branch helper files.
- Other Java filesystem overloads and symlink race behavior remain outside this static path model.


### Java Files metadata, comparison, and directory sinks (2026-12-26)

- Extended the native Java path graph to cover common one-path metadata/read operations (`readAttributes`, `getAttribute`, size, owner, readability, directory streams, walks, and related methods) and both arguments to `Files.isSameFile` and `Files.mismatch`.
- Added six route-taint cases for both sides of the comparison APIs and representative metadata/directory operations. Together with the link and rename cases, the dedicated Java path suite passed (**12 passed**) using current PR-head graph code plus current model and branch helper files.
- This remains static path access analysis; wrapper-based containment proofs and symlink race behavior are not fully modeled.

### Java path containment proof (2026-12-26)

- Native Java path taint suppresses a candidate only when a typed `Path` is built by normalizing `root.resolve(input)`, and a fail-closed `startsWith(root)` check dominates the sink. Both supported forms are covered: reject non-contained paths before the sink, or put the sink inside the checked branch and exit the alternative.
- The root must be untainted, and neither root nor candidate may be reassigned between construction and sink. Missing normalization, non-dominating checks, and overwrites remain findings.
- Java graph/path regressions: **46 passed**; Ruff and Python compilation passed. This bounded proof does not model symlink races, filesystem mount changes, or checks hidden in helper methods.

### Kotlin path containment proof (2026-12-26)

- Native Kotlin path taint now suppresses a candidate only when a typed `Path` is built by normalizing `root.resolve(input)`, and a fail-closed `startsWith(root)` check dominates the sink. It supports both a rejecting guard before the sink and a sink inside the checked branch with a terminal alternative.
- Root taint and candidate/root reassignment prevent suppression. Missing normalization and non-dominating checks remain findings.
- Five new Kotlin graph regressions passed, covering both safe branch forms and unsafe normalization, dominance, and overwrite controls. Ruff and Python compilation passed. Symlink races, filesystem changes, helper-hidden checks, and untyped/custom path abstractions remain outside this bounded proof.

### Shared Java and Kotlin path guard model (2026-12-26)

- Added Java and Kotlin `startsWith` containment checks to the shared per-language taint model and routed both native graph proofs through that registry. Python's existing `is_relative_to` and `commonpath` entries remain in the same model.
- Shared model, Java path graph, and Kotlin containment suites: **115 passed**. Ruff and Python compilation passed.

### Rust path containment proof (2026-12-26)

- Native Rust path taint now suppresses a candidate only when `root.join(input)` is canonicalized and a fail-closed `starts_with(&root)` check dominates the sink. It supports rejection before the sink and a sink inside the checked branch with a terminal alternative.
- Root taint and candidate/root reassignment prevent suppression. Missing candidate canonicalization and non-dominating checks remain findings.
- Shared-model, Rust path, and existing filesystem-path regressions: **104 passed**; Ruff and Python compilation passed. The proof does not model filesystem changes between canonicalization and use or path checks hidden in helper methods.



### Go lexical path guard proof (2026-12-26)

- The native Go graph now traces a filesystem sink through one local standard-library `filepath.Join` assignment to the untrusted path component.
- A CWE-22 candidate is suppressed only when standard-library `filepath.IsLocal` checks that exact component and either the rejection branch returns before a later sink in the same block or the sink is inside the successful branch. The checked input/candidate cannot be overwritten between check and use. Import aliases are resolved; non-terminating or later checks, different values, shadowed packages, and reassignment remain findings.
- `filepath.IsLocal` is lexical and does not account for symlinks. This proof covers lexical traversal through absolute or parent-relative input; it does not establish symlink confinement or filesystem race safety.
- Full Go graph-taint suite: **107 passed**. Ruff and Python compilation passed.

### JavaScript and TypeScript Node path containment proof (2026-12-26)

- The native JavaScript/TypeScript graph now suppresses a path candidate only when the sink uses a value produced by the imported Node `path.resolve(root, request_value)`, and a `path.relative(root, candidate)` check rejects both parent-relative and absolute results before a later filesystem sink. The proof requires the same root and candidate values, a terminating guard, and no candidate/root/relative overwrite that invalidates the proof.
- Added direct and cross-file route regressions for safe `path.relative` guards and unsafe candidate/root/relative overwrites, incomplete checks, mismatched values, and non-terminating response calls. CLI integration tests confirm that a proven safe flow is omitted and an overwritten candidate remains a CWE-22 dataflow.
- The complete graph-taint suite passed (**1,458 passed**); Ruff and `git diff --check` passed. This is lexical containment only: symlink traversal, filesystem races, and checks hidden in helper methods are not proven safe.

### PHP realpath containment proof (2026-12-26)

- The PHP graph now suppresses a route path candidate only when the exact sink variable comes from global `\realpath` under a realpathed absolute literal root, and a terminating guard rejects failed resolution and rejects any candidate that does not start with the same root plus `DIRECTORY_SEPARATOR` using global `\str_starts_with`.
- Tests retain candidates for prefix-only checks, missing root failure checks, non-terminating guards, root/candidate overwrites, and a weaker `&&` guard. Cross-file CLI integration confirms the safe flow is omitted. The complete graph-taint suite passed (**1,466 passed**); Ruff, Python compilation, and `git diff --check` passed.
- This proof depends on the canonical path remaining stable between check and use; concurrent filesystem changes and checks hidden in helper methods are not proven safe.

### C# full-path containment proof (2026-12-26)

- The native C# route graph now suppresses a path candidate only when the exact sink variable comes from fully-qualified `System.IO.Path.GetFullPath(System.IO.Path.Combine(root, request_value))`, the root comes from a normalized absolute literal, and a terminating rejection checks the same candidate against `root + System.IO.Path.DirectorySeparatorChar` using `System.StringComparison.Ordinal`.
- CLI regressions keep path flows for candidate/root overwrites, a prefix-only guard, case-insensitive comparison, and non-terminating rejection. The full graph-taint suite passed (**1,472 passed**); Ruff, Python compilation, and `git diff --check` passed. The proof is lexical and does not establish symlink confinement or race-free check/use behavior.

### Swift resolved URL path containment proof (2026-12-26)

- The Swift native graph now suppresses a file path candidate only when both the candidate and fixed absolute root are built as `Foundation.URL` paths, resolve symlinks, and standardize before comparison. The exact candidate must reach the file operation inside a `hasPrefix(root + "/")` branch.
- Route and cross-file CLI regressions cover the safe flow, prefix-only comparison, and root/candidate overwrites. The full graph-taint suite passed (**1,477 passed**); Ruff, Python compilation, and `git diff --check` passed. Unlike the lexical `GetFullPath` and `path.resolve` proofs, this supported form resolves symlinks before comparison; concurrent filesystem changes between the guard and use remain outside the proof.

### Prove bounded C/C++ copies into local arrays (2026-12-26)

The native C/C++ graph no longer treats a tainted memcpy, memmove, or bcopy as
a destination overflow when the destination is a visible local character
array and a constant byte count plus constant destination offset is within the
array's known capacity. This includes `strncpy`, where the count is an upper
bound on bytes written. An untrusted count is also a sink even when the source
buffer is fixed. `strncat` is tracked as a candidate when either the source or
append count is untrusted; a fixed literal append remains quiet. Tainted size
arguments to `snprintf`, `vsnprintf`, `read`, `recv`, `fgets`, `fread`,
`memset`, and `bzero` are tracked as out-of-bounds write candidates. An exact
`sizeof(destination)` bound is recognized only for the same visible local
character array, keeping those controls quiet. New CWE-787 size-flow findings
retain the `request-input-to-buffer` CLI dataflow mapping in both C and C++.
Unknown counts, pointer
destinations, and copies that exceed the destination extent remain candidates.
The first follow-up fixture
exposed that `bcopy(source, destination, count)` had the source and destination
positions reversed in taint detection; this is fixed so the source argument is
checked and only the destination argument is used for the bounds proof. C and
C++ fixtures cover `memcpy`, `memmove`, `strncpy`, and `bcopy`, including offset
copies that fit and exceed capacity.

The focused regression matrix passed (**58 tests**); the full native graph
taint test file passed (**1,399 tests**). Ruff and git diff --check passed.
This proof addresses destination extent only; it does not establish that the
source contains the requested number of readable bytes and does not promote
general buffer candidates.

### JavaScript YAML alias-limit aliases (2026-12-26)

The JavaScript/TypeScript YAML alias-limit rule now accepts any receiver name
for `load`, `loadAll`, and `parse` when the call explicitly disables its alias
limit (`maxAliases: -1` or `maxAliasCount: -1`). Fixtures keep both unbounded
and finite alias-count cases for JavaScript and TypeScript. The complete
deterministic rule catalog and marked-line replay passed (**15 tests**).

### Track C/C++ scanf outputs and stream-read bounds (2026-12-26)

The native C/C++ source model follows every unsuppressed variadic output
conversion for `scanf`, `fscanf`, and `sscanf`, rather than seeding only the
first output argument. Literal formats account for suppressed conversions,
scanset syntax, and POSIX positional arguments; an unresolved format
conservatively treats each variadic argument as a possible output. Positional
field widths are checked against destination capacity. The C++ stream
`std::cin.read` and `std::wcin.read` forms use their actual buffer/count
argument positions. Regression cases cover `scanf`, `fscanf`, and `sscanf` outputs reaching a
command sink, suppressed and positional conversions, over-wide/contained
positional strings, untrusted stream counts, and an exact `sizeof(output)`
control. The local graph-taint suite passes (**1,413 tests**).

### Keep Ruby File.basename values tainted (2026-12-26)

The Ruby graph no longer treats `File.basename` as a path-traversal sanitizer.
`File.basename("..")` remains `".."`, so removing directory separators does
not prove that a path is confined beneath an allowed root. Direct route-local,
cross-file, and FileUtils destination flows remain CWE-22 candidates. A custom
method with the same name remains untrusted too. The full graph-taint suite
passed (**1,413 tests**); Ruff and `git diff --check` passed.


### Keep basename extraction tainted across native and archive rules (2026-12-26)

Native graph taint no longer treats platform basename APIs as proof of path
containment in JavaScript/TypeScript, Java, C#, Go, PHP, Rust, Kotlin, Swift,
or C/C++. The shared path model no longer lists those extractors as
sanitizers. A basename can still be `..`; findings remain candidates until
the final resolved path is proven to stay inside the permitted root.

The archive traversal Semgrep rules also no longer clear taint for
`basename`, `filepath.Base`, or `getFileName`. Fixtures now expect findings
for extracted archive member names in Python, JavaScript/TypeScript, Go, and
Java, while generated fixed names remain quiet. The full native graph-taint
suite passed (**1,416 tests**); deterministic rule fixtures passed (**15
tests**); shared taint model and native archive scanner tests passed (**143
tests**). Ruff and `git diff --check` passed.


### Surface PyPI vulnerable-import reachability in the CLI (2026-12-26)

The dependency scanner already matches PyPI advisories that include OSV
`ecosystem_specific.imports` against direct imported calls and the route/CLI
reachability graph. The CLI summary omitted those three result states, so a
vulnerable import could be analyzed but absent from the reachability totals.
The summary now reports reachable vulnerable APIs, unresolved affected API
calls, and absence of a listed affected API call separately from ordinary
package-call reachability. Scan and audit help text now describes PyPI
affected-import analysis accurately. The SCA reachability and CLI gap suites
passed (**184 tests**); Ruff and `git diff --check` passed.


### C++ stream input to cross-file unsafe buffer operations (2026-12-26)

The native C/C++ graph already modeled POSIX `read`/`recv`, namespaced C++
`fgets`/`fread`, and `std::cin.read` as input sources. Added C++ regressions
that follow each form through a resolved helper call into an undersized
`strcpy` destination. The tests invoke the route-reachability annotator and
verify the CWE-120 finding plus its CLI `request-input-to-buffer` source and
sink evidence. The five focused cases passed; Ruff and `git diff --check`
passed. This confirms these input forms and this helper shape, not general
C++ buffer-safety recall.


### Kotlin route-to-JNDI and LDAP flows (2026-12-26)

The native Kotlin route graph now traces request-derived names to JNDI
`lookup`, `lookupLink`, and `InitialContext.doLookup` calls across resolved
files. It also traces request-derived LDAP filters into typed JNDI
`DirContext`/`LdapContext` searches and modeled LDAP template receivers.
Kotlin string interpolation is included in filter taint, while the shared
per-language sanitizer registry recognizes `LdapEncoder.filterEncode` and
keeps sanitized aliases quiet. Generic non-directory `search`/`lookup` calls
and constant JNDI names remain controls.

The six focused Kotlin JNDI/LDAP graph tests passed, including route-to-CLI
category mapping and safe controls. The full native graph and shared taint
model suites passed (**1,622 tests**); Ruff, Python compilation, and manual
positive/negative graph scenarios passed. These remain LOW-confidence native
flow candidates; the tests confirm the covered entry points and modeled
sanitizer, not all JNDI or LDAP APIs.


### C# native LDAP and XPath route flows (2026-12-26)

The native C# route graph now follows request values into `DirectorySearcher`
and `SearchRequest` LDAP filters, including `DirectorySearcher.Filter` and
`SearchRequest.Filter` property assignments. It also recognizes tainted
expressions passed to typed `XPathNavigator`, `XmlNode`, and `XmlDocument`
selection/evaluation methods and `XPathExpression.Compile`. Findings map to
the CLI's `request-input-to-ldap-injection` and
`request-input-to-xpath-injection` categories. Generic `Select` methods on
unrelated receiver types remain quiet.

Six focused C# cases passed for constructor, property, XPath, static compile,
typed member receiver, and unrelated-method controls. The full native graph
and shared taint-model suites passed (**1,632 tests**); Ruff and Python
compilation passed. The
findings remain LOW-confidence hints. Custom LDAP escaping helpers are not
modeled, and indirect XPath evaluation APIs remain outside this bounded sink
set. API references: [DirectorySearcher.Filter](https://learn.microsoft.com/en-us/dotnet/api/system.directoryservices.directorysearcher.filter),
[SearchRequest.Filter](https://learn.microsoft.com/en-us/dotnet/api/system.directoryservices.protocols.searchrequest.filter),
and [CA3005 LDAP injection guidance](https://learn.microsoft.com/en-us/dotnet/fundamentals/code-analysis/quality-rules/ca3005).


### Expand C# MongoDB query-filter graph sinks (2026-12-26)

The C# native route graph now checks raw request-derived `BsonDocument.Parse`
filters passed to typed MongoDB collection `Find`, `CountDocuments`, `Distinct`,
`UpdateOne`/`UpdateMany`, `ReplaceOne`, `DeleteOne`/`DeleteMany`, and
`FindOneAnd*` methods, including session overloads. It also follows raw BSON
pipeline documents passed to `Aggregate` and typed fluent `Match` or
`AppendStage` calls, including a locally stored `Aggregate()` result. It checks
the method's query position specifically: raw request-derived replacement or
update documents do not become CWE-943 findings by themselves, and typed
filter builder values remain quiet. The flow continues to map to the CLI's
`request-input-to-nosql-injection` category.

Twenty focused C# graph cases passed across direct and helper-return flows,
typed-builder controls, safe overwrite behavior, MongoDB operation variants,
session overloads, fluent and stored aggregation pipelines, and a raw
replacement-document control. This remains a bounded raw-BSON query model;
custom wrappers and other MongoDB APIs are not covered by this change. MongoDB documents that
builder values are not themselves a sanitization layer: [C# driver update
guide](https://www.mongodb.com/docs/drivers/csharp/current/crud/update-one/).


### Kotlin structured-body NoSQL graph flows (2026-12-26)

The native Kotlin graph now distinguishes structured Ktor `receive<Map<...>>()`
and Spring `@RequestBody` map/document parameters from scalar request values.
It follows these structures through resolved local call edges to typed
MongoDB `MongoCollection` filter, update, replacement, aggregation, and
distinct APIs. Route-local and cross-file findings map to the CLI's
`request-input-to-nosql-injection` category. A scalar route parameter used to
build a server-owned `Filters.eq` query stays quiet.

Four focused Kotlin NoSQL tests passed, covering Ktor and Spring sources,
cross-file and route-local flows, update-document positions, and a scalar safe
control. The full native graph and shared taint-model suites passed (**1,626
tests**); Ruff and Python compilation passed. This checks the modeled typed
Mongo collection methods and source forms; other Mongo APIs and custom query
wrappers remain outside this native model.


### Spring request-bound Java and Kotlin taint sources (2026-12-26)

The shared runtime models now treat Spring `@CookieValue`, `@MatrixVariable`,
`@RequestPart`, and `@ModelAttribute` handler parameters as request sources in
Java and Kotlin. The Semgrep models include the supported Java annotation forms
and Kotlin parameter patterns. Native graph tests prove Java request-part and
Kotlin model-attribute input reaching dynamic SQL; safe parameterized SQL
controls remain covered by the existing graph fixtures.

The focused shared-model selection passed (**38 cases**), the two new native
graph flow tests passed, and the deterministic rule marked-line replay passed
(**1 test**). Ruff and `git diff --check` passed. This adds the named Spring
parameter annotations; it does not claim complete Spring binder or custom
argument-resolver coverage.

### Keep browser XSS flows in the native graph pass (2026-12-26)

The JavaScript XSS Semgrep rule hit a taint fixpoint timeout on the 957-line
`src/aletheore/static/map.js` asset, even when isolated and given a 60-second
rule budget. The rule is now scoped to server request sources and skips
`static/` assets. Browser URL and message-event flows remain covered by the
native JavaScript/TypeScript graph pass, which already reports unsafe
cross-file browser flows without server routes. A new regression analyzes the
real dashboard map asset and requires no parse warnings, graph skips, findings,
or dataflow paths.

The native graph checks passed (**2 tests**), and the full marked-line
deterministic Semgrep fixture gate plus the 13-language high-traffic taint
catalog check passed (**2 tests**). A direct isolated replay of the updated
Semgrep rule on the dashboard asset skipped it by the documented path scope and
reported **0 findings, 0 errors, and 0 fixpoint timeouts**. This split preserves
browser XSS coverage in Aletheore's graph engine while keeping the Semgrep rule
focused on server request-to-HTML flows.

### PostgreSQL concurrent and partitioned-table index DDL (2026-12-26)

The SQL schema/index scanner now recognizes PostgreSQL `CREATE INDEX
CONCURRENTLY`, `IF NOT EXISTS`, and `ON ONLY` forms, including concurrent
unique and unnamed indexes. A regression checks that filters on columns
covered by these indexes stay quiet instead of being reported as missing
indexes. The full schema-index scanner suite passed (**54 tests**). This
extends DDL parsing; it does not make an index recommendation equivalent to a
database planner or execution-plan analysis.

### Kotlin Spring JDBC SQL flows (2026-12-26)

Kotlin SQL analysis now covers typed Spring `JdbcTemplate`,
`JdbcOperations`, and `NamedParameterJdbcTemplate` receivers for
`queryForObject`, `queryForList`, `queryForMap`, `queryForRowSet`,
`queryForLong`, `queryForInt`, `update`, and `batchUpdate`. The native graph
follows request-derived SQL built in a route handler into a cross-file helper
that executes it. The Kotlin graph also follows SQL text assigned to a local
variable into `execSQL`, while a bound value in the separate argument remains
quiet. It keeps parameterized Spring calls and unrelated custom
`update`/`queryForObject` methods quiet. The Semgrep rule focuses each new sink
on its SQL argument, so tainted bound-value arguments do not become SQLi
findings.

The Kotlin graph selection passed (**46 tests**) and the full marked-line
Semgrep fixture replay passed (**1 test**). This adds typed Spring JDBC sink
coverage; it does not cover every Spring wrapper or custom query abstraction.

### Semgrep startup trust and log paths (2026-12-26)

On this macOS runner Semgrep's OCaml TLS stack exited before scanning with
`ca-certs: empty trust anchors` when no trust-store environment was set. Its
default `~/.semgrep/semgrep.log` also failed under the sandbox because that
location was not writable. The scanner subprocess now supplies Python's
certifi bundle when neither `SSL_CERT_FILE` nor `SSL_CERT_DIR` is configured,
uses `/dev/null` for Semgrep's otherwise-unwritable default log path, and
preserves explicit caller values for both. The full Semgrep scanner suite
passed (**85 tests**), and the full marked-line deterministic-rule replay
passed (**1 test**).

The cached XWiki rendering repository then completed the normal CLI scan in
**129.6 seconds** over **94.8 KLOC**. Semgrep's local catalog ran after its
registry config failed; the run reported partial Java parsing for archetype
template files. The benchmark's single recorded CWE-95 location was not
matched, and **10 security-type findings** were unmatched against the one
recorded issue. These unmatched hits are not verified false positives, and
this one-repository result is not a precision estimate. The miss was then
addressed by the native Java AST candidate documented below.

### Java raw HTML printer forwarding candidate (2026-12-26)

The native Java AST pass now reports a public HTML-class `printRaw(String)`
override when it forwards the same unmodified parameter to `super.printRaw`.
The candidate stays quiet for a non-HTML printer and when the parameter is
reassigned to an escaped value before the superclass call. It reports through
`aletheore_graph` as a MEDIUM `dangerous_api_variable_input` candidate with
CWE-95; it does not claim a route-to-sink proof or cover other raw-rendering
APIs. The shape comes from the XWiki fix, which escapes the `{{/html}}`
terminator and dangerous trailing prefixes before forwarding raw output
([upstream fix](https://github.com/xwiki/xwiki-rendering/commit/92bc8095ed3acce15ab200c8525e1623b4898be5),
[advisory](https://github.com/xwiki/xwiki-rendering/security/advisories/GHSA-26vp-8gxg-v4pg)).

The complete Semgrep scanner and Java graph suites passed (**120 tests**),
and the full marked-line rule replay passed (**1 test**). A second full scan
of the cached XWiki repository matched its recorded CWE-95 location at line
221 (**1/1 recall** for that repository's single recorded issue). Ten other
security-type findings remained unmatched; the benchmark does not prove they
are false positives, and this single tuning repository is not precision
evidence.


### Express route-level webhook signature middleware (2026-12-28)

The native webhook check now records an explicitly named signature
verification callback attached to the mapped Express route, such as
`verifyStripeSignature`, as unverified evidence. It excludes the mapped
handler itself and does not treat generic webhook callbacks as signature
verification. The finding remains visible because the callback name does not
prove its implementation. Shared/global middleware is not modeled. The
webhook/route-auth/IDOR scanner suite passed (**35 tests**).


### npm constructor calls in native SCA reachability (2026-12-28)

Aletheore's native npm reachability pass now includes imported package
constructors such as `new vuln.Parser()` and aliased named imports. These are
recorded as package-call reachability candidates only; the result does not
claim the constructor is the advisory-vulnerable symbol. A shadowing handler
parameter remains unresolved. SCA reachability and advisory suites passed
(**376 tests**); Ruff and `git diff --check` passed.


### Literal dynamic npm imports in native SCA reachability (2026-12-28)

The native JavaScript/TypeScript SCA pass now resolves `await import("package")`
bindings, including destructured named exports, when a direct imported-package
call or constructor follows in the same function. It also maps top-level
dynamic imports used by manifest-declared CLI binaries. Computed dispatch and
reassigned bindings remain unknown. The result is package-call reachability
evidence and does not identify an advisory-vulnerable symbol. SCA reachability
and advisory suites passed (**383 tests**); Ruff and `git diff --check` passed.

### PyZMQ object receive in Python unsafe-deserialization rule (2026-12-28)

The Python unsafe-deserialization rule now recognizes `recv_pyobj()`, which
uses pickle to reconstruct the received object, including awaited calls and
indexed receiver expressions. `recv_json()` and raw `recv()` remain quiet
controls. On the cached affected LMDeploy snapshot for GHSA-2vh9-42vm-xmv2,
the whole-repository replay changed from five to six findings: the advisory's
`engine_conn.py:79` `recv_pyobj()` sink is the only added candidate; five
pre-existing `pickle.loads()` candidates remain unconfirmed in this replay.
Semgrep scanned 743 targets, with no errors or skipped rules. This remains a
MEDIUM-confidence dangerous-API finding; the scan alone does not prove that a
matching socket is reachable from an attacker. The replay and limitations are
recorded in
`benchmarks/deterministic-sast-corpora/SEC_BENCH_LMDEPLOY_GHSA_2026-12-28.md`.

### Cached Gradle Shadow ZIP entry path replay (2026-12-28)

Aletheore's native Kotlin archive-path scanner found the vulnerable entry
writer at `ShadowCopyAction.kt:211` in the cached Gradle Shadow snapshot
(`9.5.2-SNAPSHOT`, below the advisory's fixed 9.6.0). It reported one
candidate and zero skipped files. The path comes from `FileCopyDetails.path`
and reaches `putNextEntry` through the local `writeToZip` helper. The
archive-slip scanner suite passed (**22 tests**). This static finding does
not prove that a downstream consumer extracts the resulting archive
unsafely. Full scope and limitations:
`benchmarks/deterministic-sast-corpora/SEC_BENCH_GRADLE_SHADOW_GHSA_2026-12-28.md`.


## Native Go TLS client-certificate verification

A native tree-sitter Go check now reports a same-function TLS config when it installs a client CA pool, selects `RequestClientCert` or `RequireAnyClientCert`, and sets `VerifyConnection` to a callback that returns `nil`. It resolves import aliases for `crypto/tls` and runs through the per-file native cache. The candidate remains LOW/INFO because the scanner does not establish route reachability or authentication impact.

Replayed the cached Miren Runtime GHSA-8fh7-7q4q-cq52 snapshot (`a5f06de1c623adb1a13a49640e3c4f7c425e82dc`): one candidate at `pkg/rpc/state.go:401`, where `LocalOnlyAuthenticator` accepts the first peer certificate as an identity; zero skipped files. Four focused tests passed, including verified, selective, missing-CA, incomplete, and config-replacement controls. The cached replay still found exactly the expected candidate after receiver reset tracking. Evidence and bounded limitations: `benchmarks/deterministic-sast-corpora/SEC_BENCH_MIREN_GHSA_8FH7_7Q4Q_CQ52_2026-12-28.md`.


### AnyIO DNS and TLS IDNA mismatch

- Added a native Python AST check that links a project-local `idna.encode(..., uts46=True)` resolver call to the same hostname reaching a TLS wrapper's raw `server_hostname` argument. A TLS wrapper that normalizes through `idna2008_resolve` before `wrap_bio` stays quiet.
- Replayed the cached affected AnyIO snapshot for GHSA-82r6-8w77-94w6: one LOW/INFO CWE-297 candidate at `src/anyio/_core/_sockets.py:262`, linked to the UTS46 resolver at line 653; zero skipped files. The complete scanner took 0.85 seconds on Aletheore's full checkout and returned zero findings and zero skips.
- The focused native TLS, Go TLS/XML, and orchestrator suites passed **87 tests**; Ruff, Python compilation, and `git diff --check` passed. This candidate does not prove a non-ASCII input, attacker control, or DNS redirection. Full boundaries: `benchmarks/deterministic-sast-corpora/SEC_BENCH_ANYIO_GHSA_82R6_8W77_94W6_2026-12-28.md`.


### Tinypool worker-option prototype-pollution gadget

- Added a native JavaScript/TypeScript check for spread-built option objects that retain `Object.prototype` and forward `execArgv` or `env` through worker initialization into a Node `Worker` wrapper. A `Object.create(null)` options bag and unrelated `workerData` stay quiet.
- Cached Tinypool GHSA-5gmw-xhrv-c9v3 replay found one LOW/INFO CWE-1321 candidate at `src/index.ts:658`, with `execArgv` and `env` as evidence and no skipped files. The existing Semgrep prototype-pollution rule returned zero findings, errors, or skips on the vulnerable source files.
- The native TLS, Go TLS/XML, worker-option, and orchestrator suites passed **90 tests**. Ruff, Python compilation, and `git diff --check` passed. A full Aletheore scan took about 0.94 seconds with zero findings and zero skips. This candidate does not prove an `Object.prototype` polluter or attacker influence. Evidence: `benchmarks/deterministic-sast-corpora/SEC_BENCH_TINYPOOL_GHSA_5GMW_XHRV_C9V3_2026-12-28.md`.


### Cached vm2 advisory and npm route reachability (2026-12-28)

- The sec-bench cache contains `vm2` 3.11.7 at commit `c8c232530b860cfecf6f94bc8d0d0890aa381460`, within the advisory's affected range. Semgrep's prototype-pollution rule returned zero results, errors, or skips on the two cached sandbox setup files; this advisory is a dependency-version issue, not an application-level merge pattern.
- A deterministic consumer harness using the documented `VM` constructor from a mapped Express route produced `package_call_reachable` for the npm advisory, while retaining the advisory record. Because no structured affected-export metadata is provided, the scanner does not claim `VM.run` is a verified vulnerable symbol.
- The harness integration test passed. This is package-reachability regression evidence, not exploit reproduction or held-out precision evidence. Details: `benchmarks/deterministic-sast-corpora/SEC_BENCH_VM2_GHSA_3VGF_8M4Q_Q4QR_2026-12-28.md`.


### Go filepath.Rel parent-prefix proof (2026-12-28)

- The native Go graph now proves a lexical containment guard that checks the exact filepath.Rel result for both `..` and a parent-relative prefix formed with the imported standard-library strings and os.PathSeparator APIs. The proof is accepted only after EvalSymlinks on the trusted root and candidate, successful error checks, a terminating rejection branch, and no invalidating overwrite before the sink. The existing filepath.IsLocal proof remains supported.
- Go path-flow regressions cover both Boolean operand orders, standard-library aliases, a shadowed strings name, equality-only rejection, a Unix-only separator literal, missing symlink resolution, and prior overwrite/error controls. The focused Go path test selection passed 31 tests; Ruff and git diff --check passed.
- The proof remains lexical and bounded. It does not establish filesystem immutability between the check and sink or recognize arbitrary custom containment helpers.


### Remove the remaining 1 MB native source-facts cutoff (2026-12-28)

The native function-facts index no longer drops ordinary source files above
1,000,000 bytes. This closes a gap left after the shared source reader and
Semgrep target-size limit were made uncapped: large source files now contribute
their functions and calls to Aletheore's route and call graph. The existing
minified-file classifier and parser work budgets still apply, and notebooks
retain their separate structured-document limit.

A regression indexes a source file larger than 1 MB and finds a function and
call placed after the former cutoff. A second regression exercises a PHP source
file larger than 1 MB through the embedded-script discovery path. Both focused
regressions passed. The repository's pytest outer timeout remains disabled in
`src/pyproject.toml`; test-specific workload checks remain in place.
