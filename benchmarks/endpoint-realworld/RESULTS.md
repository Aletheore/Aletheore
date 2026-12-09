# Results: scanner endpoint recall on RealWorld implementations

43 implementations scored (45 in the corpus: 2 are web UIs, left out of the mean, and `gonethttp` is excluded, see below). Loose recall is
the share of the spec's 19 routes found with the `/api` base dropped.

| | first runs (pre-fix) | now |
|---|---|---|
| mean loose recall | 0.41 on the added 23; first 27 in `first-run.txt` | **0.749** |
| implementations at 19/19 loose | 8 of 22 (added set) | **29 of 43** |

Fixed from what the real repositories showed (each has a regression test in `src/tests/test_endpoints_coverage_gaps.py`):
Hapi (route objects; the scan also crashed on a non-object `dependencies` in `package.json`), Phoenix, Symfony (docblock `@Route`,
invokable controllers), Fastify (plugin prefixes; `options.prefix + 'x'` listed as unresolved), Javalin (handler-only verbs in nested
`path()`), Kotlin JAX-RS with cross-file `@Path` constants, Lumen (`$router->`), gorilla/mux `Methods().Path()`, Play `conf/routes`,
koa-router `del`, Django `include()`, Rails `match`, and Go `vendor/` (no longer read for routes).

## What the low scores are

- **Not our miss, the app does not implement the spec:** `quarkus` (17/19, no favorite routes), `micronaut` (2/19), `gominchao` (6/19, all 6 it
  implements found, precision 1.0), `django` (18/19, its viewset has no destroy mixin for articles), `goluxingwen` (18/19).
- **Web UIs, not the API:** `adonis`, `buffalo` (listed, excluded from the mean).
- **Frameworks the scanner does not read yet (0 found):** http4k, http4s, Scala Play's sird router (classic `conf/routes` is now read), CakePHP,
  Yii2, Masonite, Vapor, Moleculer, Drash. These are open gaps.
- **Strict 0 with loose 19/19** (fastapi, fastify, koa, ktor, axum, spring...): the app mounts under `/api` through configuration or a proxy the
  scanner cannot see. Not a route miss.
- **Precision under 1.0** is mostly extra routes the app really serves (health, `/`, docs), not wrong paths; not audited per repository.

## Open: `gonethttp`
A full `aletheore scan` of `raeperd/realworld.go` does not finish in 25 minutes. Its `vendor/` directory has 1651 Go files and the module-graph
stage (`go_resolve._package_files`) parses all of them. Endpoint mapping alone is fixed (over 200 s to 0.2 s); the graph stage is a separate gap.

## Caveats
The corpus pins one commit per repository and the spec is one API, so this measures routes of a typical REST backend, not every framework
feature. Scores came from a frozen copy of the scanner taken after the last fix, not the live tree.
