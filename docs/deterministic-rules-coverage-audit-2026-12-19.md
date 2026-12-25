Warning: truncated output (original token count: 138560)
Total output lines: 8566

# Deterministic scanner coverage audit — 2026-12-19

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
reduced raw HTML matches from 162 …120560 tokens truncated…plicit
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
- Added a Tree-sitter supplement to the Semgrep result pipeline. For actual
  JavaScript/TypeScript `jwt.sign` calls, Java and Kotlin JJWT `compact()`
  chains, and .NET `JwtSecurityToken` constructors that contain comments, it
  checks parsed object keys, builder calls, or named constructor arguments so
  comment text cannot count as an expiry. Comment-only examples stay quiet,
  while real expiry plus an unrelated comment is a safe control in each
  covered syntax.
- Added adversarial Kotlin and C# fixtures where comments contain fake
  `.expiration(...)` and `expires:` syntax inside real signing calls, plus safe
  controls with real expiry. The deterministic fixture suite now exercises
  these alongside JavaScript/TypeScript and Java.
- Verification: the real-Semgrep deterministic fixture/catalog suite passed
  (**14 tests**) and `test_semgrep_scanner.py` passed (**83 tests**). Ruff and
  `git diff --check` passed with this worktree's `src` first on `PYTHONPATH`.

### Track local Boolean SAML signature settings in Java and Kotlin (2026-12-26)

The native JVM SAML check now follows same-block variables initialized from a
literal `false` into `setSignatureRequired` and
`setWantAssertionsSigned`. Safe `true` aliases remain quiet, and a direct
unconditional overwrite to `true` invalidates the earlier unsafe value. The
scanner does not infer conditional assignments or cross-file aliases. Java,
Kotlin, Python, PHP, Ruby, and JavaScript/TypeScript SAML scanner tests passed
(**5 passed**); Ruff and `git diff --check` passed.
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
