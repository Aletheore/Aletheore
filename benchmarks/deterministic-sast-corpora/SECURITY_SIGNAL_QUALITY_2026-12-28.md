# Security signal quality follow-up (2026-12-28)

## Server rules and browser assets

The server-side JavaScript rules now exclude `assets/` paths in addition to
their existing generated, test, and static-path filters. A pinned local
Semgrep run exercises 15 request-to-sink and dangerous-API rules against
positive server fixtures and the same unsafe snippets under `web/assets/js`.
All 15 server findings remain, no asset finding is emitted, and the scan has
zero errors. Aletheore's native JavaScript graph pass still analyzes browser
assets: route-free browser URL-to-`innerHTML` and browser input-to-unsafe-regex
cross-file fixtures both produce their expected candidates.

## Visible timeout retry budget

When an individual rule times out after the combined Semgrep pass, its isolated
retry now receives a 60-second minimum rule budget (or three times the normal
budget, whichever is larger). The existing retry result and timeout reporting
remain in place. Unit tests check the command override and verify that the
isolated retry uses the expanded budget. This validates the retry wiring; it
does not claim that a timed-out production rule completes within that budget.

## Webhook middleware evidence

The low-confidence webhook hint records clearly named route-level signature
callbacks as unverified evidence. The route scan handles multiline Express
registrations and masks strings before extracting callback names, so a string
containing `verifyStripeSignature` is not treated as middleware. The finding
remains visible because a name does not prove verifier behavior. The complete
webhook and route-auth scanner suite passed (**36 tests**).

## Validation

- `test_javascript_server_asset_exclusions.py`: **1 passed** with local
  Semgrep 1.177.0.
- `test_javascript_asset_graph_taint.py`: **2 passed**.
- Focused timeout retry tests: **5 passed**.
- Full webhook signature scanner suite: **36 passed**.
- Ruff and `git diff --check` passed for the changed implementation and tests.
