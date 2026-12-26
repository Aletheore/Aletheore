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
held-out status for the affected rule; record such reuse rather than silently
retaining the label.

The evaluation report must record the scanner and Semgrep versions, rule
catalog digest, each exact commit, scan errors/timeouts/skips, the complete
finding population, deterministic sample method, and per-finding manual
disposition. Report aggregate precision only with a clear denominator and
separate confirmed, contextual, and unconfirmed outcomes. Do not promote any
rule based on an aggregate sample: the product gate requires at least 50
reviewed hits for that individual rule and at least 80% confirmed precision.

## Scan and review — 2026-12-22

This is a coverage run, not an overall precision estimate. The 400
Trojan-source hits discussed below were individually explained by their BOM or
ZWNJ characters; the remaining findings do not have manual dispositions yet.
The 8,004 static findings must not be presented as confirmed vulnerabilities.
The projects were pinned before this catalog scan.
The C++ crash fix was made after `fmt` exposed it; it did not change SAST
rules. The catalog was then reviewed against the findings, which exposed two
locale-related false-positive classes in the Trojan-source rule. AutoMapper
and Zod are consumed tuning projects for that rule. The cookie-rule review
also consumed axios, Sinatra, Symfony HttpFoundation, and Alamofire for that
rule. A follow-up raw-HTML hint review consumed Typer, Zod, and Sinatra for
that rule. Only six projects remain unused for any rule tuning; rule-specific
review history is listed above so those projects can still be used carefully
for unrelated rules.

Environment and scanner:

- Aletheore `0.25.0`, CLI `0.18.1`, Semgrep `1.177.0`.
- Native C# graph parsing uses `tree-sitter-c-sharp 0.25.0` (the project
  dependency now requires `>=0.25,<0.26`).
- Native Go graph-taint parsing uses `tree-sitter-golang 1.27.0`, which accepts
  Go 1.26's `new(expr)` syntax. Other Go graph consumers retain the existing
  grammar pending a separate compatibility migration.
- Final YAML catalog digest (SHA-256 over sorted repo-relative YAML paths,
  each followed by NUL, then that file's bytes and NUL):
  `64e348d824a8b2b49ca14c30d59eaa307bde3d52401616325b17e11c51eb2178`.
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
| TypeScript | zod | 276 | 1 | 680 | 0 |
| Go | cli | 42 | 8 | 390 | 0 |
| Java | commons-io | 120 | 0 | 1,996 | 0 |
| Ruby | sinatra | 115 | 0 | 2,062 | 0 |
| PHP | symfony-http-foundation | 82 | 1 | 144 | 1 |
| C# | AutoMapper | 54 | 67 | 197 | 0 |
| Rust | anyhow | 30 | 2 | 58 | 2 |
| C | cJSON | 16 | 4 | 77 | 0 |
| C++ | fmt | 103 | 16 | 142 | 0 |
| Kotlin | kotlinpoet | 45 | 2 | 86 | 0 |
| Swift | Alamofire | 124 | 12 | 230 | 0 |
| **Total** | **13 repositories** | **1,745** | **113** | **8,004** | **3** |

The final table uses post-fix scans for AutoMapper and Zod. Their initial local
catalog counts were 441 and 289, with 584 and 693 full static findings. A
manual sample found 387 AutoMapper hits on an ordinary UTF-8 BOM at byte zero,
and 13 Zod hits on U+200C ZERO WIDTH NON-JOINER in Persian/Kannada locale
strings. Both are valid text. The rule now excludes file BOMs and linguistically
meaningful ZWNJ/ZWJ; safe fixtures cover both. The local catalog reruns now
report 54 and 276 findings, with zero Trojan-source hits in either repository.
The character rule also retains U+200E/U+200F bidi marks as findings while
continuing to allow U+200C/U+200D, verified with real Semgrep against positive
and safe-control fixtures.

The `cookie-flags-missing-hint` rule had 56 hits in the initial cohort scan. A
deterministic 50-hit sample was selected by sorting SHA-256 keys built from
`rule_id`, repository, path, and line (each NUL-separated). Dispositions were
42 contextual test/spec/example hits, 5 unconfirmed production call sites,
and 3 confirmed pattern false positives (a header read, a documentation
comment, and a test assertion). Per-hit notes are in
[`reviews/cookie-flags-missing-2026-12-22.csv`](reviews/cookie-flags-missing-2026-12-22.csv).
The rule now restricts raw `Set-Cookie:` matches to header-writing calls and
requires arguments for cookie setter calls; C and C++ `printf` positives
remain covered. Four affected projects were rescanned, and Symfony's local
catalog count fell from 30 to 27 cookie hints. This sample has no confirmed
vulnerabilities, so the rule does not meet the 80% promotion gate.

### Follow-up — 2026-12-23 raw HTML hint review

The `raw-html-output` hint was then reviewed on the pinned Typer, Zod, and
Sinatra snapshots. Semgrep 1.177.0 reported 12 findings in the saved cohort
results: five in Typer, five in Zod, and two in Sinatra. Manual inspection
found four Typer assignments and both Sinatra assignments set constant button
or toggle text; the five Zod hits were calls to an ordinary data factory named
`raw`, not HTML output. The remaining Typer hit builds HTML from a template
string containing `line.value`, so it remains an unconfirmed hint rather than
a proven vulnerability. The generic rule now ignores constant `innerHTML`
assignments and no longer treats arbitrary `raw(...)` calls or `.html_safe`
text as HTML sinks; Ruby request-to-HTML flows remain covered by the dedicated
taint rule. A focused replay of the three snapshots returned one finding and
no Semgrep errors. The deterministic fixture suite passed 13/13, including
static-string safe controls, a dynamic template-string positive, and an
ordinary TypeScript `raw()` safe control. This targeted reuse disqualifies
Typer, Zod, and Sinatra from future blind precision claims for this rule; it
does not provide a general precision estimate.

The full static finding count combines rule families and confidence levels; it
is not the Semgrep hit count and is not deduplicated into a precision
denominator. The 113 Semgrep partial parses show substantial remaining parser
coverage gaps, especially in C# (67 files), C++ (16), Swift (12), and Go (8).
The updated native C# grammar parses all 67 of those C# files and reduced C#
graph skips from 2 to 0. A valid Swift `#error` directive was masked without
shifting byte offsets, reducing Swift graph skips from 5 to 4. TypeScript
variance annotations are also masked without shifting offsets; this cleared
all four native graph skips in Zod and reduced its Semgrep partial parses from
5 to 1. The masking is restricted to generic type-parameter declarations,
including inline and namespace declarations, so runtime expressions using the
identifier `out` remain unchanged. The Go graph-taint parser now uses the Go
1.27 grammar: it indexes all
three functions in the held-out CLI test file that the older grammar rejected
and reports no native graph skip there. A full deterministic rescan retained
390 static findings. Swift graph taint now also masks the exact empty tuple
spans where the grammar inserts a missing `!`, preserving byte offsets; this
cleared all four native Swift skips, and a full rescan retained 230 static
findings. Native graph parsing now records three partial exclusions: the PHP
method containing literal NUL bytes and two Rust macro definitions whose token
syntax the parser cannot model. Clean functions in those files are still
indexed, while the Rust crate scope remains marked uncertain for macro-based
exit behavior. A follow-up parser diagnostic now also reports top-level syntax
errors when they occur in the same file as a macro parse error, rather than
silently hiding one behind the other. These specific constructs need follow-up
parser support before claiming complete parsing coverage.

The complete JSON output for each run is retained outside the repository under
`/private/tmp/aletheore-sast-heldout-2026-12-22/results/`; these large generated
files are intentionally not committed. The exact cohort revisions and fetch
script are committed so the scan can be reproduced. Next evaluation work is a
deterministic review of a 50-hit sample for each highest-volume unconsumed
security rule, with confirmed, contextual, and unconfirmed outcomes recorded
individually.

### Follow-up — Java recursion graph filter replay (2026-12-24)

Replayed only `java-unbounded-recursion` on the pinned Commons IO revision
`5fd146fdf094321a3fd6f420eb5663a6b9ec900a` with Semgrep 1.177.0, the current
local rule catalog, `--max-target-bytes 0`, and Aletheore's
`filter_proven_java_overload_recursion` post-filter. Semgrep returned 25
candidates with zero reported parse or scan errors. The native Java call graph
removed seven candidates: six resolved to a different overload or method, and
one pair was a reflection walk protected by a visited-class set. The removed
sites were `CloseShieldChannel.java:73`, `BoundedReader.java:112`,
`CharSequenceReader.java:243`, `QueueInputStream.java:256`,
`ReadAheadInputStream.java:345`, and `ValidatingObjectInputStream.java:741`
and `:744`. Eighteen candidates remained.

This is a targeted post-filter replay, not a manually reviewed 50-hit sample.
The 18 remaining candidates are not confirmed vulnerabilities, and this result
does not establish a precision estimate or satisfy the 80% promotion gate.
Commons IO is now consumed for `java-unbounded-recursion`; use another pinned
project for a blind rule-specific evaluation. Earlier saved full-scan output
predates this replay and must not be used as the current rule's hit population.

### Follow-up — Swift recursion overload filter replay (2026-12-24)

Applied `filter_proven_swift_overload_recursion` to the saved 86-hit
`swift-unbounded-recursion` population from the pinned Alamofire revision
`d0c82bba2866cf4e62da6e7f49c2b7f0f050c9ca`. The native Swift call graph
proved 34 call sites target a different declaration and removed those
candidates. Fifty-two candidates remain because they are actual self-calls,
the graph did not resolve the call to one exact declaration, or the Swift file
did not parse cleanly for the filter. The filter fails open in all of those
cases.

This is a targeted replay of saved findings, not a fresh Semgrep scan or a
manual precision review. The 52 retained candidates are not confirmed
vulnerabilities. Alamofire is now consumed for this rule and must not be used
as blind held-out precision evidence for it. The replay does not satisfy the
50-hit manual-review or 80% promotion gate.

### Follow-up — Java command-injection dead-input filter replay (2026-12-24)

Extended the existing conservative Java dead-input proof to the Java command
execution hint. It now inspects the inputs to `Runtime.exec`,
`ProcessBuilder`, and `ProcessBuilder.command` and suppresses a finding only
when the command value is proven to depend solely on a constant-dead input or
a locally proven-safe collection value. Parse failures and unproven or live
input keep the finding.

Replayed the updated filter against the saved OWASP Benchmark JSON at
`/private/tmp/aletheore-pr2041-current-owasp-plus-native.json`. The first pass
suppressed 37 of 49 labeled safe CWE-78 cases while retaining all 46 labeled
vulnerable cases. A follow-up extended the proof across a unique same-file
helper: unknown call arguments are conservatively treated as tainted, and the
helper must prove the input is excluded from its returned value. The replay
now suppresses 42 of 49 labeled safe cases and still retains all 46 vulnerable
cases. Across the full saved scan, the scored CWE-78 outcome changed from TP
46 / FP 49 / FN 80 / TN 76 to TP 46 / FP 7 / FN 80 / TN 118. The saved
case-level cohort now has 86.8% precision and 36.5% recall for CWE-78. This is
a targeted replay against previously saved results and benchmark labels, not
a fresh scan or an independent precision estimate. The 2026-12-25
wrapper-source follow-up below reduces the remaining safe command hits to
three.

### Follow-up — Java request-wrapper source tracking (2026-12-25)

The Java constant-branch post-filter now recognizes local objects constructed
from an `HttpServletRequest` (or a request-like parameter) and treats calls on
those wrappers as request-derived sources. This is deliberately conservative:
it only strengthens taint provenance for the proof that decides whether a
candidate may be dropped. It does not change Semgrep's candidate generation.

Replayed the filter against the saved Semgrep JSON
`/private/tmp/aletheore-pr2041-current-owasp-plus-native.json` (SHA-256
`365bcdf96798f8a843fa191b01e33f77dd3c56c91f745759c0d119d4aaeeebb5`). The
Java command-injection slice moved from 46 TP / 7 FP / 80 FN / 118 TN to 46
TP / 3 FP / 80 FN / 122 TN. Precision is 93.9%, recall 36.5%, specificity
97.6%, and F1 52.6%. All 46 vulnerable labeled cases remained detected while
four additional safe cases were removed. The three remaining safe alerts are
not proven safe by the local analysis and remain candidates.

The filtered output and score are saved outside the repository under
`/private/tmp/aletheore-java-command-wrapper-followup-2026-12-25/`:

- Filtered JSON SHA-256:
  `77aca356ff433dcf92312b1c3b51cfa8c4338fb156317838ca05b13cc4da61b1`.
- Score JSON SHA-256:
  `2149c74bd1e43d04e978064386cffd630f7095be61b1ad047347e2892d13862f`.

The focused Java branch and Semgrep scanner suites passed **130 tests** with
the local CA bundle and writable Semgrep settings paths. This is a replay on
the same planted OWASP corpus, not a fresh scan, independent repository
sample, or promotion result; the command rule remains a LOW/INFO hint.

### Follow-up — GitHub Actions immutable-reference sample (2026-12-24)

Reviewed a deterministic 50-hit sample of the held-out cohort's
`github-actions-unpinned` population. The sample key is SHA-256 over the rule
ID, repository, path, and line, each NUL-separated; sorting the keys and
taking the first 50 selects the records. All 50 are GitHub workflow `uses:`
references without a 40-character commit SHA, across nine repositories and
26 distinct refs. All 50 therefore match the rule's exact immutable-reference
policy. These are confirmed policy violations, not evidence that an action
was compromised or that a workflow was exploited. Per-hit revisions, paths,
lines, refs, dispositions, and notes are recorded in
[`reviews/github-actions-unpinned-2026-12-22.csv`](reviews/github-actions-unpinned-2026-12-22.csv).
An automated shape check of all 173 cohort hits found only named refs; it
found no local `./` action paths, Docker references, expressions, or full-SHA
references. Only the 50 sampled hits have manual dispositions.
This cohort is now consumed for this rule's future blind evaluation. The rule
already has HIGH confidence; the sample validates its match semantics and
does not justify a severity change. The marked-line deterministic rule fixture
gate passed against the existing unpinned-reference and full-SHA controls
(`1 passed, 12 deselected`). The rule message and fix text now say "GitHub
Action" because the same policy also covers first-party `actions/*` refs.

### Follow-up — Kotlin recursion overload proof replay (2026-12-25)

Ran the local recursion catalog with Semgrep 1.177.0 on the pinned KotlinPoet
revision `181ca64ce263098505d2014d6cd6967e74231082`. The rule returned 29
candidates and two partial-parse warnings, with no timeout. Aletheore's Kotlin
call graph now removes a candidate only when every same-name call in the
flagged function resolves exactly to another declaration. The replay removed
seven overload-only candidates and retained 22. Missing, inferred, ambiguous,
and parse-error evidence stays visible. KotlinPoet is now consumed for this
rule; the 22 remaining candidates have no manual dispositions, so this is not
a precision estimate or a promotion result. The focused Kotlin recursion and
call-edge tests plus the Semgrep scanner suite passed (105 tests) with the
local CA bundle and writable Semgrep settings paths; Ruff, compilation, and
whitespace checks passed.

### Follow-up — Case-sensitive test paths for request-stream reads (2026-12-26)

Replayed the current `unbounded-request-stream-read` rule with Semgrep 1.177.0
on the pinned Symfony HttpFoundation revision
`80e67440881b53f628a6cb2146af6f3caaacaecd`. Before the path fix, the saved
population contained five hits: four in `Tests/RequestTest.php` and one in
production `RequestMatcher/IsJsonRequestMatcher.php`. The deterministic review
found that all four test hits exercise locally constructed request content;
the production matcher passes the entire request body to `json_validate`,
while any server or proxy size cap is external to this source snapshot. Its
finding remains an unconfirmed LOW/INFO hint.

The generic rule excluded lowercase `tests/` but not conventional capitalized
`Tests/` (or `Test/`, `Spec/`, and `Specs/`) directories. Those variants are
now excluded, and the fixture catalog contains an unsafe-looking body read in
an uppercase `Tests/` directory as a quiet control. A fresh real-Semgrep 1.177.0
replay across all 13 pinned public repositories returns one result, at the
production Symfony matcher; the other 12 repositories return no hits, and the
run has zero scan errors. The five-row review ledger is
[`reviews/unbounded-request-stream-read-symfony-2026-12-26.csv`](reviews/unbounded-request-stream-read-symfony-2026-12-26.csv).
The complete deterministic fixture/catalog suite passed (14 tests), Ruff and
`git diff --check` passed. Five hits do not meet the 50-hit review gate and do
not justify promoting the rule.
