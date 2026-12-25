Warning: truncated output (original token count: 128919)
Total output lines: 7963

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

XXE coverage now includes explicitly dangerous libxml2 entity/DTD flags in C
and C++, and Foundation XMLParser external-entity resolution in Swift. Their
positive cases check enabled parser options and their same-language controls
check disabled/no-external-entity configurations. Go is not assigned an XXE
rule for `encoding/xml`, whose decoder does not retrieve external entities.
This extension covers known risky parser configurations; it does not claim
that all XML libraries in every language are modeled.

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
The work was pushed in commits `f…78919 tokens truncated…de deliberately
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
