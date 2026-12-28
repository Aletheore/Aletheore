# Deterministic rule long-line performance

The unanchored CORS wildcard/credentials and weak-PRNG generic regexes each
exceeded a 20-second outer probe on real minified JavaScript assets. Both
conditions were already same-line checks, so anchoring the expression at the
start of each line preserves the rule's matching scope while preventing the
regex engine from retrying the same lookaheads at every character. The
zero-width match also preserves the original finding span.

With Semgrep 1.177.0 and the full file-size limit disabled, the anchored CORS
rule scanned a 407,279-byte bundle (104,315-byte longest line) in 1.39 seconds
with zero findings and zero errors. The anchored weak-PRNG rule scanned a
60,819-byte minified file in 0.965 seconds, reported its one matching line,
and had zero errors. The 105 KB regression fixture checks both positive rules
and a safe CORS allowlist. The full deterministic catalog gate passed (**16
tests**), the Semgrep scanner suite passed (**86 tests**), Ruff passed, and
`git diff --check` passed. These targeted measurements establish the fix for
the two observed rule/file pairs; they are not a whole-catalog throughput or
held-out precision claim.

The current full generic catalog (109 rules) completed against the cached
Versity repository in 39.26 seconds with 53 findings and zero Semgrep errors
across 264 selected files. An explicit scan of the two large JavaScript assets
with all 109 generic rules completed in 5.67 seconds, reported 18 findings,
and had zero errors. Explicit asset targets ensure this replay includes the
minified files even if repository ignore rules would otherwise omit them.

The combined Go and generic catalog (149 rules) completed against the same
repository in 83.67 seconds with 128 findings. The broad pass initially
reported three taint fixpoint timeouts (`go-archive-path-traversal`,
`path-traversal-go-hint`, and `ssrf-go-hint`); the scanner's production
file-level and isolated rule/file retries recovered all three, leaving zero
timeout or other error records. The same rules finish quickly on their exact
target files when run alone, which confirms that the visible errors are
catalog-contention cases and that the existing retry path resolves them.
