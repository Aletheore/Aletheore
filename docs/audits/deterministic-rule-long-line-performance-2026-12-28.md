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
