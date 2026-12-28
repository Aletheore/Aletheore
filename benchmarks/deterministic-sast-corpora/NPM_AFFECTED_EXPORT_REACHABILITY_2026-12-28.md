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
