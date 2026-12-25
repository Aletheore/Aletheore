# Deterministic security follow-up — 2026-12-26

## Native sensitive-data-to-log graph flow

Aletheore's Python graph tracks visibly sensitive request values (authorization headers, password/token/secret fields, and full request bodies) through resolved local calls into logger arguments. Ordinary search parameters and request IDs are safe controls. Reassigning a value to a redacted constant clears the flow. Findings carry CWE-532 and map to `request-input-to-sensitive-data-in-logs`; route-reachable findings keep the existing hint promotion behavior. Same-sink findings merge by CWE with the Semgrep rule when location evidence agrees.

Validation: 7 focused graph tests passed; the full graph-taint, return-flow, and static-analysis orchestrator selection passed 1,530 tests. Ruff and `git diff --check` passed. This is Python graph coverage; matching source and redaction models for the other supported languages remain open. No precision promotion is claimed.
