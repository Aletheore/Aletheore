# Deterministic security follow-up — 2026-12-26

## Native sensitive-data-to-log graph flow

Aletheore's native Python and JavaScript/TypeScript graphs track visibly sensitive request values (authorization headers, password/token/secret/API-key fields, and full request bodies) through resolved local calls into logger arguments. Ordinary search parameters and request IDs are safe controls. Reassigning a value to a redacted constant clears the flow. Findings carry CWE-532 and map to `request-input-to-sensitive-data-in-logs`; route-reachable findings keep the existing hint promotion behavior. Same-sink findings merge by CWE with the Semgrep rule when location evidence agrees.

Validation: Python coverage was previously verified with 7 focused tests plus 1,530 graph-taint, return-flow, and orchestrator tests. JavaScript/TypeScript coverage adds 8 focused cases for both extensions, cross-file CLI paths, sensitive fields and bodies, safe request values, and redacted overwrite. The combined graph-taint and return-flow suites passed 1,459 tests; the orchestrator selection passed 81 tests. Ruff and `git diff --check` passed. These are low-confidence internal graph candidates until the existing route evidence promotes them; no held-out precision promotion is claimed. Matching native source and redaction models for other supported languages remain open.
