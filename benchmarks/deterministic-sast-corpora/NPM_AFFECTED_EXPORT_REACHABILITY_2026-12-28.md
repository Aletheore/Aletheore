# npm affected-export reachability (2026-12-28)

The native SCA pass can now consume structured npm advisory export metadata
when it is present in the exact npm package's OSV `ecosystem_specific` data;
same-name entries from other ecosystems are ignored.
It records direct imported calls and compares the imported export with that
metadata, then uses Aletheore's route and verified CLI call graph to tell
reachable calls from calls whose path could not be established. Named imports,
aliases, namespace members, CommonJS destructuring, and literal dynamic-import
bindings are covered.

This is additive evidence. The package advisory stays in the result in every
reachability state. If advisory metadata does not name affected exports, the
scanner retains package-level reachability and does not infer a vulnerable
function from advisory prose. If the source scan is partial, a package use is
indirect, a call is computed, or the route root cannot be mapped, absence or
reachability remains unknown. A direct nonmatching export can be reported as
having no statically observed affected-export call only when the bounded scan
and graph mapping provide enough evidence.

Regression coverage includes positive and negative symbol matches, aliases,
namespace calls, CommonJS and dynamic imports, a route-reachable cross-file
call, and an unmapped route control. The evidence pipeline retains the
affected-export result, and the scan CLI help and summary expose the new
statuses. Focused validation passed: SCA reachability (162 tests), vulnerability
parsing (229 tests), CLI gap coverage (39 tests), the affected-export evidence
integration (1 test), Ruff, Python compilation, and `git diff --check`.

## Cached shell-quote advisory replay

The sec-bench cache contains `ljharb/shell-quote` at commit
`36f23944db50dd3f0df4da9c7cba0bb63df05f64`; its `package.json` pins version
`1.10.0`, which is inside the affected range for
[GHSA-pqg4-j6r4-53mv](https://github.com/advisories/GHSA-pqg4-j6r4-53mv).
The advisory's structured npm metadata names the `quote` export.

Added an integration regression that feeds this exact package/version and
advisory ID through Aletheore's vulnerability metadata attachment, maps an
Express route, and resolves the imported export with the native JavaScript
call graph. A route calling `quote` is reported as
`vulnerable_symbol_reachable`; a route calling only `parse` remains
`no_static_vulnerable_symbol_call`. Both cases passed. This verifies advisory
to route/export evidence, not exploitability or the vulnerable token
conditions described by the advisory.
