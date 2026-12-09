# Results: scanner endpoint recall on RealWorld implementations

43 implementations scored (45 in the corpus: 2 are web UIs, left out of the mean, and `gonethttp` is excluded, see below). Loose recall is
the share of the spec's 19 routes found with the `/api` base dropped.

| | first runs (pre-fix) | now |
|---|---|---|
| mean loose recall | 0.41 on the added 23; first 27 in `first-run.txt` | **0.781** |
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

## Declarative rules and model-drafted rules
`src/aletheore/route_rules.py` describes route-registering frameworks as data (a "call" kind: `receiver.verb('/x', h)` with groups; a
"keypair" kind: `"POST /x": handler` map keys). `check_rules.py` verifies a drafted rule against a real repository: it must find routes, every
path must appear on its cited line, and the routes the drafter expected must be found.

A Haiku sub-agent drafted rules for the four unsupported PHP/JS/TS repositories. First pass (call kind only): it answered "does not fit" for all
four and forced nothing, and its descriptions of how each declares routes were accurate. After the keypair kind was added, a second pass drafted
a Moleculer rule that passed the checker unchanged (14 routes, 13 of the spec's 19; the 6 missing are `REST /users` shortcuts that expand to
several routes the file does not spell out) and judged Yii2 "does not fit" again (keys are relative to a controller in a sibling map, prefix
is `$this->id`). Moleculer went 0/19 to 13/19. One framework out of four, so the loop is a filter for shapes the engine already has, not a way
to cover any framework unaided.

A third kind, "classpaths" (a class lists its paths in a field and handles verbs with same-named methods), covers Drash: 0/19 to 13/19,
precision 0.46 because the class model pairs every verb with every listed path. The 6 misses are the app's own deviation from the spec
(`user_resource.ts` only defines `POST`; comments are deleted at `/articles/comment/:id`). The rule was written by hand first. A Haiku draft
then matched it field for field and passed the checker, but that draft is **not independent**: the agent saw my entry while reading the
file, so it shows the checker accepts the rule, not that Haiku could have written it unaided. Moleculer's draft (above) is the clean case.

Adapters now exist for every language the scanner parses except Scala (no grammar): PHP, JS/TS, Python, Go, Rust, Java, C#, Ruby, Kotlin
and Swift. Each is tested for a plain route, a refused interpolated path, and (Kotlin) trailing lambdas and nested groups. No rule ships for
most of them yet: the adapters are what lets a rule be written. Checked against the two Kotlin/Swift repos that score 0, neither fits the call
shape: Vapor (`swift-vapor-layered`) registers a table of `.init(method: .post, paths: ["users", "login"], closure: ...)` entries in a loop,
the app's own abstraction, and http4k nests infix `"/api/users" bind routes("/login" bind Method.POST to login())`. Both are still 0/19 and
need new kinds (an app-specific table; infix `bind`), not a rule.

## Open: `gonethttp`
A full `aletheore scan` of `raeperd/realworld.go` does not finish in 25 minutes. Its `vendor/` directory has 1651 Go files and the module-graph
stage (`go_resolve._package_files`) parses all of them. Endpoint mapping alone is fixed (over 200 s to 0.2 s); the graph stage is a separate gap.

## Caveats
The corpus pins one commit per repository and the spec is one API, so this measures routes of a typical REST backend, not every framework
feature. Scores came from a frozen copy of the scanner taken after the last fix, not the live tree.
