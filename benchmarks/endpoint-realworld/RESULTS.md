# Results: scanner endpoint recall on RealWorld implementations

44 implementations scored (46 in the corpus; 2 are web UIs, left out of the mean). Loose recall is
the share of the spec's 19 routes found with the `/api` base dropped.

| | first runs (pre-fix) | now |
|---|---|---|
| mean loose recall | 0.41 on the added 23; first 27 in `first-run.txt` | **0.928** |
| implementations at 19/19 loose | 8 of 22 (added set) | **36 of 44** |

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

## Rules for the frameworks the scanner missed
26 more frameworks were tried by writing a quickstart-style snippet from each one's documentation and running the existing scanner on it.
Ten were already found by the scanner's own extractors (Polka, h3, hyper-express, Elysia, fasthttp, Hanami, Hummingbird, Kitura, Robyn, Hug,
Bottle) and are pinned by tests so they cannot be lost; Revel's routes file was read but labelled `play` (now `revel`). Sixteen found nothing, and
each now has a rule in `route_rules.py`: Sails, Iris, Spark, Vert.x (Java, Kotlin), Jooby (Java, Kotlin), Ratpack, Helidon, Nancy, Tide, Salvo, Poem,
Flight, Fat-Free, Phalcon (direct routes and collections). New engine pieces for them: chained receivers, `chain` and `pathverb` kinds, `VERB /path`
strings, Go variable-bound groups, receiver prefixes, assignment containers, and an `unresolved_if` flag.

The snippets prove a rule reads the *documented* shape, so each rule was then run on a real open-source project
(`rules_evidence.py`, pins in `rules-evidence-pins.txt`). Routes the rule found, against a naive grep of the declarations in the same code
(the grep over-counts doc comments and container lookups and under-counts chained calls, so read each row):

| Framework | Real project | Rule found | grep | Notes |
|---|---|---|---|---|
| Tide | http-rs/tide | 75 | 105 | the grep counts 39 doc-comment lines; 66 real declarations, some chain several verbs |
| Salvo | salvo-rs/salvo examples | 95 | 88 | 81 flagged unresolved (nested routers via `push`) |
| Poem | poem-web/poem examples | 50 | 45 | |
| Iris | kataras/iris `_examples` | 284 | 284 | |
| Vert.x | vertx-examples | 75 | 71 | |
| Helidon | helidon webserver | 344 | 197 | 67 flagged (`register`); extra are chained and lambda-parameter forms |
| Nancy | NancyFx/Nancy samples | 111 | 109 | 16 flagged (module base path) |
| Flight | flightphp/core | 83 | 83 | |
| Fat-Free | bcosca/fatfree | 2 | 2 | its `app/routes.ini` route file is not read |
| Phalcon | davellanedam skeleton / hartjo | 17 / 1 | 18 / 5 | the grep counts `$di->get('env')` lookups |
| Spark | perwendel/spark | 96 | 97 | |
| Jooby | jooby-project/jooby | 330 | 300 | |
| Sails | cgmartin example / Wizzercn NodeWk | 7 / 6 | 13 / 6 | the 6 missing are example routes inside a block comment |
| Ratpack | ratpack/ratpack (Java) | 12 | 15 | |

Real code found two things the snippets could not: Sails apps write verbs in lowercase and use bare paths (`'get /login'`, `'/todos'`), and
Phalcon apps mostly register routes on `Collection` objects with `setPrefix`, not `$app->get`. Both were fixed and tested. Not verified on a real
project: Vert.x and Jooby in Kotlin, and Revel (snippet only). Not covered: Fat-Free's `routes.ini`, Ratpack's Groovy DSL (no Groovy grammar),
Salvo, Tide and Poem routers composed through `nest` and `push` (flagged unresolved, not followed). After the rules were added the 43-repository
benchmark was rerun: every listed count and score is identical, so none of the new rules reports a route the existing extractors already did.

### Second batch
Thirteen more frameworks, same protocol. Only Restify was already found. Twelve found nothing and now have rules, with three new rule kinds:
http4k (`infix`: `"/p" bind Method.GET to h` nested in `routes(...)`), Loopback, routing-controllers and tsoa (`decorators`), Astro and Remix
(`filesystem`: the file path is the route), plus call-shape rules for Spring functional routes (builder and predicate forms), FastEndpoints, Gotham,
Iron, Leaf, Masonite (2/3 and 4 styles), Beego, and a line-based Plug.Router reader.

On the benchmark corpus: **http4k 0 to 19/19** and **Masonite 0 to 19/19** (precision 1.0); nothing else moved.

Real-project check (`rules_evidence.py`), rule against a grep of the declarations in the same project:

| Framework | Real project | Rule found | grep | Notes |
|---|---|---|---|---|
| FastEndpoints | FastEndpoints test harness | 162 | 158 | first run found 99: files use global usings and never name the namespace, so the gate was widened |
| Gotham | gotham-rs/gotham | 80 | 86 | |
| Iron | iron/router | 16 | 17 | |
| Beego | beego/beego-example | 42 | 42 | listed as ANY with a note: the controller decides the verb |
| Loopback | loopback-next | 585 | 578 | first run 398: the decorators were also imported from `@loopback/openapi-v3` |
| tsoa | lukeautry/tsoa | 460 | 449 | |
| routing-controllers | typestack/routing-controllers | 54 | 250 | its own tests import relatively, not by package name; the NestJS reader still fires on those |
| Plug | elixir-plug/plug | 56 | 51 | |
| Spring functional | spring-framework webflux | 55 | 51 | the first run missed the predicate form; 10 flagged (`nest`) |
| Astro | astro test fixtures | 74 | 75 | |
| Remix | remix-run/indie-stack | 6 | n/a | loader and action only; a Remix action is listed as the four non-GET verbs, with a note |

Real code found: routing-controllers and NestJS both match `@Controller`, so routes were listed twice (the NestJS reader now skips a file that imports
`routing-controllers`); chained routes all reported the line where the chain begins (each now reports its own path's line); Flight, Fat-Free and
Masonite write parameters as `@id`, which the trace route parser does not read (those rules now list `{id}`).
Not checked on a real project: Leaf (its repository could not be found), Vert.x and Jooby in Kotlin, Revel.

### Scala, and what is not covered
Scala has no grammar in the scanner, so its two router styles are read from source text: http4s `case GET -> Root / "articles" / slug =>` and Play's
sird `case GET(p"/articles/$slug")`. Scala Play went 0 to 19/19; http4s 0 to 5, which is every route that app implements. Where a Scala router is
mounted is not followed, and each endpoint says so.

### Convention readers, text readers, and the last three at 0
Vapor, Yii2 and CakePHP were first judged "not a rule". That was too strong: each generates its routes from a documented convention or table, which a
reader can derive. They are now read by `convention_routes.py`: Yii2 `yii\rest\UrlRule` (default patterns merged with `extraPatterns`, filtered by
`only`/`except`, controller names pluralised as Yii does), CakePHP (`resources()` with `only` and nesting, `connect()` with `_method`, scope/prefix,
and CakeDC Api's `mapAction`), and Vapor route tables (in a package that depends on Vapor). Results: **Yii2 0 to 19/19, Vapor 0 to 19/19, CakePHP 0 to
15/19**. The four CakePHP misses (`/tags`, `/users`, `/user`) are generated by the CakeDC library's base class in `vendor/`, so they are not in the
repository's source. Yii2's precision is 0.68 because its default patterns generate rules for actions the controller may not implement; they are the
rules Yii registers. A module-id prefix (`$this->id`) and a resource name taken from `getName()` are not literals, so those routes are marked unresolved.

More readers, from source text where the scanner has no grammar: Fat-Free `routes.ini` (`[routes]`, `[maps]`), Ratpack's Groovy DSL, Dart `shelf_router`,
C++ (cpp-httplib server routes, Crow, oat++, Drogon, Pistache), Scalatra and Akka HTTP. Rust routers composed inline (Salvo `.push`, Poem `.nest`, Tide
`.nest`) now compose their prefixes and cross `.hoop(...)`; only a router held in a variable is still flagged. Real-project checks of these:

| Reader | Real project | Found | grep | Notes |
|---|---|---|---|---|
| Fat-Free ini | fatfree-devtools / fatfree-dev / boilerplate | 23 / 5 / 1 | 23 / 5 / 1 | |
| Ratpack Groovy | ratpack/ratpack | 842 | 876 | verb blocks in a handler class have no path of their own and are not listed |
| Dart shelf_router | dart-lang/shelf | 40 | 34 | 27 flagged: the file mounts another router |
| cpp-httplib | yhirose/cpp-httplib | 465 | n/a | first run 1200: client calls (`cli.Get`) were read as routes; now servers only |
| Crow | CrowCpp/Crow | 161 | 167 | |
| oat++ | oatpp/example-crud | 6 | 6 | |
| Drogon | drogonframework/drogon | 79 | 82 | |
| Pistache | pistacheio/pistache | 7 | 7 | |
| Scalatra | scalatra/scalatra | 557 | 557 | |
| Akka HTTP | apache/pekko-http | 49 | 128 | only a verb written inside a `path` block is read; one that wraps the path (`get { path(..) }`) is not |
| Salvo / Tide / Poem | salvo, tide, poem | 184 / 84 / 50 | | flagged unresolved fell from 81 to 19 on Salvo |

All four rules that were snippet-only are now checked on real projects: Revel 62 of 62, Leaf 33 of 34 and 2 of 2, Kotlin Vert.x 3 of 3 (the official examples),
and Kotlin Jooby (its older `org.jooby` package needed adding to the gate). The run that exercised Revel also found a crash: a source file with a
non-UTF-8 byte stopped the whole endpoint scan; every extractor now decodes tolerantly, with a regression test that fails on the old code.

### More languages, and the stall
Perl (Mojolicious, Dancer2), Crystal (Kemal, Lucky, Amber), Nim (Jester, Prologue), Julia (Oxygen, Genie), R (plumber), Haskell (Scotty, Yesod's
routes file), OCaml (Dream), Erlang (Cowboy), Clojure (Compojure, reitit), Lua (Lapis), Zig (httpz) and C (mongoose) are read from source text
(`more_text_routes.py`). Each was run on a real project: Jester 52 of 52, plumber 178 of 178, Scotty 131 of 131, Compojure 59 of 59, Cowboy 279 of 280,
Dream 181 of 186, Oxygen 191 of 193, httpz 112 of 115, Kemal 367 of 388, Dancer2 446 of 459, Lapis 20 of 21, Prologue 79 of 77 (grep over-counts, so
read the pairs, not the totals). reitit (391 routes) and Mongoose were only spot-checked against their source lines, not counted. The first runs found
real faults: Mojolicious `$ua->get('/x')` HTTP-client calls were read as routes (router receivers only now), Perl POD examples were read as routes,
Dancer2 routes in `.t` test files were missed, and Genie's `ROUTER`/`WS` pseudo-methods were listed as HTTP methods.

Akka HTTP now reads a verb that wraps the path (`get { path("x") { .. } }`) as well as one inside it: 70 routes in pekko-http, up from 49. Salvo,
Tide and Poem routers held in a variable or function are followed when nested in exactly one place in the same file (Salvo flagged routes 19 to 0,
Poem 1 to 0, Tide 20 to 7), and flagged when nested in several. That fix also corrected a prefix that was counted twice on chained `.push(a).push(b)`.

`gonethttp`'s full scan used to run past 25 minutes; the shared file walker now skips a Go `vendor/` directory that holds `modules.txt` (the marker
`go mod vendor` writes) and the scan takes 34 seconds. `gonethttp` is in the benchmark and scores 19/19.

### Closing the items named as "not read"
- **CakePHP 15 to 19/19.** The library's inherited routes are now derived: I read `Service::loadRoutes()` in `cakedc/cakephp-api`, which registers
  `resources($this->getName(), ...)` for services that define no `loadRoutes` of their own, and a service with `FallbackService` and no `loadRoutes`
  gets those five resource routes (marked unresolved, with a note naming the source). One more real bug: `mapAction(.., ['path' => ''])` means the
  resource root, and an empty path was being replaced by the action name. Precision is 0.37 because the default lists all five actions whether or not
  the service maps them.
- **Haskell Servant** (type-level routes): `:>` paths, `:<|>` alternatives, parenthesised prefixes, same-file type aliases and `NamedRoutes` record
  fields. Checked on servant's own examples (greet.hs: its 3 routes plus the `bye` field; Todo.hs: all 5); 292 routes across the repository.
- **Perl Catalyst** (`:Path`, `:Local`, `:Global`, verb attributes; `:Chained` actions are listed unresolved): 555 actions found in catalyst-runtime
  against 631 attribute lines (the rest are controllers whose package is not named `...::Controller::...`).
- **Ratpack handler classes mounted elsewhere:** a repository-wide pass links `prefix("api/book") { all chain(registry.get(BookRestEndpoint)) }` to
  the class, so its `byMethod` routes get `/api/book`; the example app went from 10 to 15 routes (grep: 15). A handler class no chain in the repository
  mounts is listed unresolved.
- **Scala routers mounted in another file (http4s):** a file with exactly one `Router("api" -> ...)` mount gives every `XRoutes` object it combines
  that prefix; the corpus app's strict recall went from 0 to 5 of 5.
- **Mongoose:** counting it found the reader was written for an old API. Current Mongoose uses `mg_match(hm->uri, mg_str("/x"), NULL)`; the reader found
  0 routes in the Mongoose repository and now finds 212 (234 `mg_match` calls, the rest not literals). reitit was checked independently: 391 routes
  against 309 vectors with a verb key directly after the path (the reader also follows nested vectors, which the count does not).

### Prolog, Pascal, Ada and Visual Basic
SWI-Prolog `http_handler/3` (`root(a/b)`, `'/x'`, `methods([..])`, `prefix`): 9 of 9 on swipl-devel. Pascal/Delphi Horse (`THorse.Get`, `Group.Prefix`,
`Route(..).Get(..)`): 198 against 210 in HashLoad/horse (the count also includes prefix lines). Ada Web Server `URI.Register`: 20 of 20 in AdaCore/aws, the
regexp ones listed unresolved. VB.NET Web API attribute routes (`<RoutePrefix>`, `<Route>`, `<HttpGet>`): the one controller in a real VB project found
(`/api/test`); a VB project that uses conventional routing by method name needs `WebApiConfig` and is not read.

### A ranked sweep (so "what is left" is a list, not a feeling)
For each of 34 languages I queried GitHub for the most-starred web frameworks (`gh search repos "web framework" --language L --sort stars`),
and ran the snippet protocol on the real frameworks among them. Already read: Polka, h3, tinyhttp, lambda-api, Bao.js, Vibora, BlackSheep (and
those listed above). Twenty were gaps and are now built, each run on a real project where one exists: Martini (in-package tests only), Macaron
107 against 105, Goji (examples in doc comments), Pippo 4 against 3, Rapidoid 36 against 40 (annotation routes), Ninja 100 against 121, Nutz 101
against 129, webman (its repository is the framework core, with no route file; checked on six apps since, below), Nova 24 against 20, Pedestal 254 against 260, Lor 77
against 58, Fullmoon 83 against 110, Opium 17 against 17, HappyX 122 against 126, Ambiorix 101 against 132, GCDWebServer 15 against 17, web.py 8
against 3, wfrest 104 against 103, cinatra 142 against 218, Alchemy 3 against 3 (the grep over- and under-counts both ways: read the pairs).
Real code corrected two readers (Rapidoid and Alchemy declare routes with annotations, not the call form I had first written).

**webman on real apps.** Three apps were read while working on it: Tinywan/webman-admin 16 (grep 18), krissss/webman-basic 25 (grep 26),
wolf-leo/webman-blog 13 of 13. Three more were scored once, before any miss was read: kingwrcy/m-moments 19 of 19, putyy/blog 0 of 0 (its
route file only imports `Route`), meystack/swiftadmin 3 (grep 4). Reproduce with `python rules_evidence.py webman`. Read the differences rather
than the totals. The grep counts three runtime paths the rule rightly does not report (`Route::post(config(..))` twice in Tinywan's push plugin,
`Route::any($route, ..)` in a loop in swiftadmin; the call rules skip a non-literal path instead of listing it unresolved). It also counts a
route inside a `/* */` comment in krissss. Real code showed one thing the snippet could not. krissss keeps its admin and user routes in
`app/admin/route.php` and `app/user/route.php`, loaded by `Route::group('/admin', function () { require __DIR__ . '/../app/admin/route.php'; })`
in `config/route.php`. Those 23 routes were reported without their prefix (`/login` for `/admin/login`). A group whose body is only
`require`/`include` of `__DIR__ . '<path>'` now gives its literal prefix to the routes of the required file, and both files are read afresh each
scan. Not read: `Route::resource(..)` (krissss uses a package facade with its own options) and groups nested around such a require.

### The named list, built
Every framework that list named and that declares routes in source is now read, each run on a real project: Spock 122 (grep 184), Zotonic dispatch
files 137 against 140, Jetzig file-based views 32 against 42, Tokamak 15 against 17, Kara 24 of 24, Xitrum 24 of 24, ZKWeb 16 against 27, Grapevine
(attribute routes, README example only), Simplify.Web (snippet only), Cutelyst 322 against 377, Frappe 836 `@frappe.whitelist` routes (each marked
inferred: the module path is taken from the file location), Marten 19 against 22, Spider-Gazelle 5 against 11, Coast 18 of 18, Kelp 194 against 240,
Volt 84 against 58, Alpas 32 against 54, kweb 7 against 10, Pakyow 64 against 187, Sihl 8 of 8, and IHP's AutoRoute (101 routes from naming, all
marked unresolved: the path is the constructor name, not a literal). Rage needed nothing: the Rails reader already reads `Rage.routes.draw`.
Checked again, because a claim that nothing is there deserves a second look. Two of the frameworks I had listed as having no route declarations
did: **Blink** (`$router->get('/foo', handler)` and `$router->group('/rethink', function (Group $group) ..)`; 7 routes in its tests against 5 plain
call lines) and **Tapak** (typed combinators, `get (s "users" / int)`; 429 routes against 461 in its own repository), and **Luya** shares Yii's
`'urlManager' => ['rules' => ['GET users/<id>' => 'user/view']]` string pairs, now read. Luya's own repository ships no application
rules, but its modules do, in `public $urlRules = [..]` as string pairs or as `['pattern' => .., 'route' => ..]` arrays (the array
form is read for Yii's `urlManager` too, with its `verb`; a REST `UrlRule` still is not). Before, the scanner found 0 routes in all eight
modules below. Read while writing the reader: news 2 of 2, payment 5 of 5, crawler 1 of 1, gallery 2 of 2, account 4 of 4. Scored once
before reading them: cms 3 of 3 (one is a test module; the `$urlRules` example in a doc comment is not counted), errorapi 2 of 2,
denyadzi/luya-module-posts 2 of 2. The grep (`python rules_evidence.py yii_url_rules`) over-counts any string pair whose value holds a
`/`: `dataApiUrl` settings, fixtures, translations (cms 47, errorapi 5, crawler 4). Not read: a rule's `composition`, the per-language
pattern Luya also serves (`'de' => 'account/passwort-vergessen'`). Simplify.Web now has a real check too: 29 of 29 in SimplifyNet/Simplify.Web. Still not read, with the reason found in source: **Yancy**
builds its routes from variables (`$app->routes->get($route)`), **Nitrogen** and **Grapevine** ship only convention or a README example
(Grapevine: its repository has only a README example, but the older Grapevine 4 spelling, named arguments such as `[RestRoute(HttpMethod = HttpMethod.GET, PathInfo = "/stuff")]`, is read and checked on grapevine-legacy: 18 of 20, with the 6 regular-expression `PathInfo` values listed as written and unresolved. The first version of that reader cut the attribute at a `]` inside a regex string and added a `/` to patterns; both fixed).

**OpenAPI/Swagger contracts** (`contract_routes.py`, which also covers Connexion's spec-first apps) are read as endpoints labelled `openapi`, with a
note that they come from the contract. They are excluded from this benchmark on purpose: several corpus repositories ship the RealWorld spec, so
counting the contract credited routes the code never implemented (`gominchao` showed 17 of 19 instead of its real 6). The benchmark's numbers are
unchanged by it.

A check that did not hold up: normalising Rails paths to start with `/` (the Rage test showed `api/items`) broke fourteen existing tests, because that
reader deliberately emits relative paths and its consumers normalise. I reverted it and left the convention alone.

### ThinkPHP
ThinkPHP was not read at all. Its route files call a `Route` facade as Laravel's do, but they sit in `route/` (not `routes/`) and write a
variable as `:name`, `<name>` or `[:name]`. A snippet of the documented shapes (the verbs, `Route::rule(.., 'GET|POST')`, `Route::resource`, a
group) gave 0 routes and now gives 16. The reader (`convention_routes.extract_thinkphp_routes`) takes its tables from the framework's source:
the seven resource routes are the `$rest` table of `think\Route`, the variable forms are those of `RuleItem::setRule`, a nested resource
(`blog.comment`) is built as `Resource::parseGroupRule` builds it, and `view()` / `redirect()` are the GET rule and the any-method rule
`think\Route` registers for them. A group name, a method or an `only` / `except` list that is not a string literal leaves the route unresolved.

Ten real projects, none of which had a single route listed before (`python rules_evidence.py thinkphp`). Read while writing the reader:
surest-sky/think-vue-admin-api 29 (11 declaration lines, three of them resources), Zhao-github/ApiAdmin 6 (grep 10), Leslin/thinkphp5-restfulapi
10 (grep 7). Scored once, before any miss was read: tigshop/Tigshop 821 (grep 831), jshensh/Shanghai_2022_LOCKDOWN_Community_Delivery_System 54
(18 lines, six resources), guaosi/tp5-newsapp 24 (grep 18), bbgithub/ledger 16 (grep 19), liushoukun/dawn-api-demo 10 (4 lines, one resource),
yupoxiong/BearAdmin 0 of 0 (its route file only imports `Route`), zhongshaofa/easyadmin 0 of 0. Compared line by line, every declaration whose
rule is a literal is listed in all ten. What the grep counts and the reader does not: commented-out lines (ten in Tigshop), the framework's own
`Route::rule($rule, ..)` helper where a project commits `thinkphp/`, and strings that write a route file (ApiAdmin). What the reader lists and
the grep does not: the captcha route that `vendor/topthink/think-captcha` registers in tp5-newsapp (the grep skips `vendor`).

Real code showed three things the snippet could not.

- ThinkPHP 5.1 aliases `Route`, so the route file of its skeleton imports nothing (think-vue-admin-api, read while writing; the Shanghai app is
  the same and was read on its first score). A file that imports no `Route` class is read when it sits in the `route` folder beside the `think`
  console; the same call in a controller, or in a `route` folder of some other project, is not.
- Tigshop keeps its routes in `app/adminapi/route/` and `app/api/route/`, and its first score listed all 821 without the application's name.
  `topthink/think-multi-app` serves each application under its name, and the repository holds evidence that shares nothing with the reader:
  its admin client sends every request to `VITE_REQUEST_URL_PREFIX` (`/adminapi`) plus a `url`. `python thinkphp_client_calls.py`: of the 605
  distinct calls in the client, a listed route answered none on the first score and answers 397 now. Of the rest, 118 are URLs the client
  builds at run time, 2 are listed under another method (the route file says GET, the client posts) and 88 have no route: 37 of those are in
  `lang` and `merchant`, groups the PHP route files do not declare, and the others name an action its group does not declare (no declaration
  line is skipped, see above). The name is composed only for `app/<name>/route/` in a project whose `composer.json` requires the extension,
  and each such route carries a note that the default is assumed: an entry file, `domain_bind` or `app_map` can bind an application elsewhere
  (Tigshop's `app_map` also serves `api` as `/pc`, `/h5`, `/mobile` and `/app`; those are not listed).
- easyadmin's one route is `Route::view('/', 'welcome', ..)`, which neither the first version of the reader nor the grep counted. `view` and
  `redirect` are read now (easyadmin 1 of 1).

Not read: ThinkPHP 5.0's array configuration (`return ['hello/:name' => 'index/hello', '[blog]' => [..]]`), rules passed as an array or held in
a variable, `->vars()` renaming a resource's variable, a `Route::rest()` that changes the resource table, annotation routes
(`think-annotation`), routes a package registers from code the repository does not hold (`DawnRoute::wiki()` in dawn-api-demo), and a URL
ThinkPHP resolves to `controller/action` with no route declared (BearAdmin declares none).

### go-zero
go-zero was not read at all. A service is described in a `.api` file, and `goctl` writes its routes to `routes.go` as struct literals, not as
verb calls: `server.AddRoutes([]rest.Route{{Method: http.MethodGet, Path: "/from/:name", Handler: GreetHandler(serverCtx)}}, rest.WithPrefix("/v1"))`.
A `routes.go` in the shape goctl generates for a two-route service gave 0 routes and now gives 2. The reader (`endpoints._extract_go_zero_routes`) lists a
`rest.Route` literal that is passed to `AddRoute` or `AddRoutes`, directly or through `rest.WithMiddlewares(ms, routes...)`, under the
`rest.WithPrefix` of that call. Its rules come from the framework's source: the fields are those of `rest.Route` (`rest/types.go`), and
`WithPrefix` joins prefix and path with Go's `path.Join` (`rest/server.go`), so `/api/` and `/raw/` give `/api/raw`. The package is found
by its import path: a renamed import and the older `tal-tech/go-zero` path are read, and a `rest.Route` of another package is not. A prefix
or a method that is not a literal leaves the route unresolved. So does a literal that reaches `AddRoutes` through a variable, because the
prefix of that call is then not read. A route whose path is not a string literal is not listed, as in the Gin reader.

The ground truth is the `.api` file, which shares nothing with the reader. `python go_zero_api_spec.py` parses it on its own (the route lines
of each `service` block, under the `prefix` of its `@server` block, which goctl writes as `path.Join("/", prefix)`) and compares method and
path with what the scanner lists. `python rules_evidence.py go_zero` gives the grep column: every line that starts a `Path:` field with a
string literal, in any Go file.

| Project | Listed before | Listed now | In `.api` | Matched | Grep |
| --- | ---: | ---: | ---: | ---: | ---: |
| zeromicro/zero-examples | 2 | 38 | 16 | 16 | 39 |
| nivin-studio/go-zero-mall | 0 | 15 | 15 | 15 | 15 |
| Mikaelemmmm/go-zero-looklook | 0 | 17 | 17 | 17 | 17 |
| suyuan32/simple-admin-core | 0 | 119 | 119 | 119 | 119 |
| feihua/zero-admin | 0 | 363 | 363 | 363 | 363 |
| jackluo2012/datacenter | 0 | 200 | 200 | 200 | 201 |
| zhoushuguang/lebron | 0 | 24 | 24 | 24 | 24 |
| zhoushuguang/beyond | 0 | 8 | 4 | 4 | 8 |
| unitedrhino/things | 180 | 179 | 179 | 179 | 179 |
| cherish-chat/xxim-server | 1 | 0 | 0 | 0 | 2 |

"Listed before" counts every route the scanner found in the project, whatever the framework; "listed now" counts the go-zero routes only,
and what was listed before is still listed. The first two projects were read while writing the reader. The other eight were scored once
before any of their code was read, and that first score is the row above: nothing was changed after it. No route of any `.api` file is
missing in any of the ten, and no listed route is unresolved.

- **Listed, and in no `.api` file.** zero-examples has 22 hand-written routes in examples that have no `.api` file (`http/`, `chat/`), each
  a `rest.Route` literal. beyond commits the `routes.go` of its article service (4 routes) without the `.api` file.
- **Counted by the grep only.** A `Path:` field of some other struct: a log configuration (zero-examples), a test fixture (datacenter),
  two empty paths (xxim-server).
- **things, checked a second way.** Its 180 routes before were not from code: 178 come from the `swagger.json` it commits (read as
  `openapi`, with the note that a contract is not code) and 2 are gorilla/mux routes. All 178 contract routes are among the 179 now read
  from code. The one more is in the `.api` file: the contract is one route behind.
- **xxim-server** uses go-zero for RPC only. Its HTTP side is Gin (1 route, before and now), so the reader rightly lists nothing.

A string is read as Go reads it where every escape is one Go and JSON read alike (`\"`, `\\`, `\n`, `\u00e9`). With any other
escape the value is not read rather than read wrongly: Go's own (`\x41`, `\101`, `\a`), and JSON's that Go rejects (`\/`, half of a
surrogate pair). No route string of the ten projects has an escape.

Not read: a route whose `Path` is built at run time (datacenter registers `/:1`, `/:1/:2` and so on for its static files in a loop), the
prefix of routes that reach `AddRoutes` through a variable (none of the ten does this), a `.api` file whose `routes.go` is not committed,
the directory a `rest.WithFileServer` serves, and the upstream mappings of a go-zero `gateway` (they are configuration, not code).

### Loco
Loco (`loco-rs`, a Rust framework on axum) was not read: a controller returns `Routes::new().prefix("/api/posts").add("/", get(list).post(add))`, and
the scanner had no rule for that shape. A controller in the shape `loco new` generates gave 0 routes and now gives 4. The rule (`route_rules.py`,
`loco`, a `pathverb` rule like Poem's) lists each verb of an `.add(path, verb(h).verb(h2))` call on a `Routes` chain, under the `.prefix(..)` or
`Routes::at(..)` of that chain, wherever the prefix sits in it. Its rules come from the framework's source (`src/controller/app_routes.rs`): the prefix and
the path are joined with `/`, each run of slashes becomes one and a trailing slash goes, so `.prefix("/n").add("//a///b//", ..)` is `/n/a/b`; `trace` is
a verb. A prefix that is not a string literal leaves the routes unresolved, and so does a file that mounts routes under a prefix of its own
(`nest_prefix`, `nest_route`). An `AppRoutes` prefix (`AppRoutes::with_default_routes().add_route(..).prefix("/api")`, in `src/app.rs`) applies to
controllers in other files: any file of the crate (the nearest `Cargo.toml`) that has one makes every Loco route of that crate unresolved, so the
path is listed without the prefix and marked as incomplete, not guessed. The prefix is not applied, and a project that builds its `AppRoutes` in a
helper function or macro the rule cannot see is not flagged. A path that is not a literal (`&format!(..)`) is not
listed. The file is read only if it names `loco_rs`.

The ground truth is the framework itself: Loco builds its router at run time and `cargo run -- routes` prints every route it serves, in a tree whose last
column is the full path. `python loco_routes_listing.py` parses that listing (a parser of its own; the three routes Loco registers by itself, `/_health`,
`/_ping` and `/_readiness`, are in no source file and are counted apart) and compares method and path with what the scanner lists.
`python rules_evidence.py loco` gives the grep column: every `.add("path", verb(` call, whatever prefix it sits under. To reproduce, clone the pinned projects
and build a listing: `cd <project> && cargo run -q -- routes -e development > ~/dev/rules-evidence/loco-listings/<name>.txt`.

| Project | Listed before | Loco listed now | Grep | `cargo loco routes` | Matched |
| --- | ---: | ---: | ---: | ---: | ---: |
| loco-rs/loco | 39 | 98 | 123 | | |
| Zesuperaker/muy-loco-admin | 27 | 10 | 10 | | |
| dsegovia90/loco_nuxt_template | 0 | 9 | 9 | | |
| gilcierweb/app-loco-nuxt | 0 | 16 | 16 | | |
| sZeta99/GitCrab | 0 | 26 | 26 | | |
| decryphe/minventar | 0 | 23 | 23 | 13 | 13 |
| henno/palgagraafik-loco | 0 | 9 | 9 | 9 | 9 |
| Fomiller/loco-guide | 0 | 21 | 21 | | |
| Rudo2204/northwind-loco-svelte | 0 | 20 | 20 | | |
| mateusfg7/blog.rs | 0 | 11 | 11 | | |
| MonkeyDLabs/insane | 0 | 0 | 10 | | |
| newmizanur/braindrop | 4 | 20 | 16 | 20 | 20 |
| enieber/encurta-ai | 0 | 11 | 11 | 11 | 11 |
| hansalves/loco-poc-2fa | 0 | 13 | 13 | 13 | 13 |
| Ellops/telemetry-gateway | 0 | 21 | 21 | 21 | 21 |
| jhayonline/Founder-Scroll-Backend | 0 | 12 | 12 | | |

"Listed before" counts every route the scanner found in the project, whatever the framework (the axum routes of loco's own tests, Zesuperaker's
other-framework ones); the rest of that column was already listed and still is. loco-rs/loco was read while writing the rule. The other fifteen were scored
once before any of their code was read, and that first score is the row above, apart from the slash and `trace` handling below, which a second look at
the framework's own tests added after reading loco-rs/loco's `app_routes.rs` snapshots. The cargo listing needs a built application and a database
that answers, so it was run on six projects whose development config needs no server (dsegovia90's gave a database timeout; the PostgreSQL
ones were not tried). In all six, every route of the listing is listed by the scanner with the same method and path. Where the scanner lists more, the extra
routes are declared and never mounted:

- **minventar** declares 10 routes the listing does not have: `controllers/auth.rs` (9, left from the `loco new` template) and `controllers/configuration.rs`
  (1) are in `controllers/mod.rs` but no `add_route(..)` in `app.rs` mounts them. They are routes in the source and not in the running application.
- **Counted by the grep only.** loco-rs/loco: 24 lines that are doc comments or a string inside a test assertion; and the grep counts a route
  `get(a).post(b)` once where the rule lists two (braindrop 16 against 20, whose `get(show).patch(update).delete(remove)` is 3 routes).
  MonkeyDLabs/insane is a fork that renamed the crate to `insane_http`, so a file never names `loco_rs` and the 10 greps are 7 doc or comment
  lines and 3 calls: not read, by the gate.
- **Unresolved.** Four of the sixteen projects have an `AppRoutes` `.prefix("/api")` in `app.rs`: gilcierweb/app-loco-nuxt (16 routes), Fomiller/loco-guide (21),
  mateusfg7/blog.rs (11) and loco-rs/loco itself (64 of its 98, the whole root crate, whose `app_routes.rs` tests use `.prefix("api")`). Their routes are
  listed unresolved, without the prefix, which a first version of the rule did not do: it flagged only the file that holds the `AppRoutes` chain and
  only when `.prefix(` followed the constructor directly, so the three application projects were listed as `/articles/:id` and `/auth/login`
  with no flag, for routes that are served under `/api`. None of the three is among the six with a `cargo loco routes` listing, so the listing
  did not show it; the six all mount without an `AppRoutes` prefix.

Not read: the verb methods newer Loco versions add to `Routes` (`.get("/x", handler)`), a `routing::get(h)` written with its path, a route added in a loop, the
prefix of `AppRoutes` (not applied: the routes of the crate are flagged unresolved), the `Routes` of a fork that renames the crate, and a route a controller declares that no `add_route` mounts (listed, as above).

### Hyperf
Hyperf (PHP, on Swoole) was not read at all. It registers routes two ways, and the scanner listed nothing for either: calls in
`config/routes.php` (`Router::addRoute(['GET', 'POST'], '/', ..)`, `Router::get(..)`, `Router::addGroup('/user/', fn)`), and annotations on
controller classes, as PHP 8 attributes (`#[Controller(prefix: "/user")]`, `#[GetMapping(path: "info")]`) or, in Hyperf 2, in docblocks
(`@Controller(prefix="user")`, `@RequestMapping(path="list", methods="get,post")`). A documentation-style route file and controller gave
0 routes and now give 15 (6 and 9). `convention_routes.extract_hyperf_routes` reads both, and its rules come from the framework's source, not from the projects:

- a group prefix and a route are joined by plain concatenation (`RouteCollector::addGroup`), so `addGroup('/user/', ..)` and `get('index', ..)`
  give `/user/index`; FastRoute's optional tails register one route each (`/get[/{tag}]` is `/get` and `/get/{tag}`), and `{id:\d+}` is `{id}`;
- `DispatcherFactory::handleController`: a mapping path without a slash is relative to the controller prefix, one with a slash is absolute, an empty
  one is the prefix, and a mapping without a path is the method name in snake case; `RequestMapping` defaults to GET and POST;
- a controller with no prefix is served under one derived from its class name (`getPrefix`: `App\Controller\Admin\UserAuthController` is
  `/admin/user_auth`); the cases of `DispatcherFactoryTest` in hyperf/http-server are the unit tests;
- `handleAutoController`: every public method of an `AutoController` class but the magic ones, at `/prefix/method`, for GET, POST and HEAD unless
  `defaultMethods` says otherwise, and `index` at the prefix as well. A mapping annotation on such a method is ignored, as Hyperf ignores it.

A routes file is read when it names `Hyperf\HttpServer\`, a controller when it imports from `Hyperf\HttpServer\Annotation`. A group prefix, a
controller prefix or a method list that is not a literal leaves the route unresolved (a controller's routes are then listed without any prefix,
not under the one its class name would give), and a route whose own path is not a literal is not listed. Routes of a server other than `http`
(`Router::addServer('ws', ..)`, `server: 'ws'`) carry a note saying so.

There is no route listing to score against without PHP and Swoole, which this machine does not have, so the check is line by line:
`python hyperf_declarations.py` finds the declaration lines with a regex of its own (a `Router::` route call, or a `..Mapping` attribute or
docblock annotation) and reports which of them the scanner lists a route on. `python rules_evidence.py hyperf` gives the route and grep counts.
Both read the checkouts pinned in `rules-evidence-pins.txt` under `~/dev/rules-evidence/`.

| Project | Listed before | Hyperf routes now | Unresolved | Grep (declaration lines) | Declarations listed |
| --- | ---: | ---: | ---: | ---: | ---: |
| AuroraYolo/hyperf-chat | 0 | 58 | 0 | 56 | 56 |
| jxy918/hyperf-ddz | 0 | 7 | 0 | 3 | 3 |
| hyperf-cms/hyperf-api | 0 | 141 | 0 | 129 | 129 |
| **held out:** mochat-cloud/mochat | 0 | 224 | 0 | 214 | 214 |
| **held out:** bufanyun/hyperf-iot | 0 | 217 | 0 | 118 | 77 |
| **held out:** penghcheng/hyperf-admin | 0 | 36 | 0 | 34 | 34 |
| **held out:** Double-Jin/jin-microservices | 0 | 31 | 0 | 25 | 25 |
| **held out:** kvnZero/hyperf-APIJSON | 0 | 16 | 0 | 7 | 7 |
| **held out:** zhlhuang/hcms | 0 | 100 | 0 | 92 | 92 |
| **held out:** AdmUU/Admin.IM | 0 | 335 | 0 | 336 | 332 |
| **held out:** hyperf-admin/hyperf-admin | 0 | 51 | 17 | 51 | 51 |
| **held out:** mineadmin/MineAdmin | 0 | 15 | 0 | 15 | 15 |

The first three were read while writing the reader. The other nine were scored once, with both commands, before any of their code was read, and
the rows above are that first score; reading them afterwards changed nothing in the reader. The scanner listed no route of any kind in any of the
twelve before. Routes outnumber declaration lines because one declaration can register several methods (`addRoute(['GET', 'POST', 'HEAD'], ..)`
is three routes, `/get[/{tag}]` two). What the differences are:

- **bufanyun/hyperf-iot, 41 declarations not listed on their line.** 36 are `@RequestMapping` annotations on methods of `AutoController`
  classes. Hyperf ignores those for an `AutoController` and routes the method by its name, which the scanner lists on the method's own line (the 37
  lines the regex does not find). The other 5 are in a trait, `Expert`, see below.
- **AdmUU/Admin.IM, 4 not listed:** `Router::get` calls in a commented-out block of `config/routes.php`. The grep counts them.
- **hyperf-admin/hyperf-admin, 17 unresolved:** a helper, `register_route($prefix, $controller)`, declares 17 routes inside `Router::addGroup($prefix, ..)`.
  They are listed without the prefix and marked unresolved.
- **hyperf-cms/hyperf-api, kvnZero, jxy918:** the extra routes are methods of one declaration, or an `AutoController`'s methods.

Not read, and real routes on these projects:

- **Public methods an `AutoController` inherits.** Hyperf routes every public method of the class, its traits and its parents included. In
  bufanyun/hyperf-iot, 13 `AutoController` classes use the trait `Expert` (another file), whose 9 public methods give 104 paths the classes do
  not override, each for GET, POST and HEAD; its `BaseController` also has public methods (`success`, `error`, `getRepositoriesInstance`), which Hyperf serves the same way.
  None of these is listed.
- **hyperf/swagger route annotations.** MineAdmin declares its admin API with `Hyperf\Swagger\Annotation\Get` / `Post` .. under
  `#[HyperfServer(name: 'http')]` (44 such attributes in `app/`), which register routes too. Only its 15 `Router::` and `..Mapping` routes are listed.
- A route file other than `config/routes.php` that a project loads itself, which is read only if it names `Hyperf\HttpServer\`; routes registered
  by a component in `vendor/`; and a controller prefix or path held in a constant.

### What is still not read
- Every framework below the top of those rankings or not on GitHub, and the ones above that declare nothing in source.
- Servant `NamedRoutes` records and Catalyst `:Chained` chains that live in other files; Scala (Play sird, Scalatra, Akka) mounts beyond the one-mount
  http4s case; Ratpack mounts written other than `prefix(..) { chain(registry.get(X)) }` / `new X()`.
- Languages with no web-framework reader: COBOL, Fortran, shell, assembly.
- Routes only a running service knows: those need traces (`aletheore ingest-traces`) or a route dump.

## Go paths that are not a plain string
This is not a new framework. The Go readers that were already there (net/http, gorilla/mux, Gin, Echo, Fiber, chi, httprouter) read a
path only when it was an interpreted string literal with no escape in it:

- A path written as a raw string (in backticks) was not listed at all: ``r.HandleFunc(`/redirect/{n:[\d]+}`, h)``. Go code uses a raw
  string exactly where a path holds a regular expression.
- A path with an escape was listed cut at the escape: `r.Get("/api/ratings/{id:\\d+}", h)` gave `/api/ratings/{id:`.

`endpoints._go_string_literal_text` now gives the value Go gives: a raw string as written, an interpreted string with its escapes
decoded (`\\`, `\"`, `\n`, `\x2f`, `\101`, `\u00e9`, `\U0001F600`). An escape Go would reject is kept as written.

`python go_string_literals.py` greps each project for route calls of the two shapes, without the scanner, and looks each call up in the
scanner's output by file and line. "Before" is the scanner of `master`, run through `--src`. A path counts as cut when it ends where the
first escape of the literal starts.

| Project | Routes listed, before → now | Raw-string calls | Listed, before → now | Calls with an escape | Whole, before → now |
| --- | ---: | ---: | ---: | ---: | ---: |
| ahmetb/go-httpbin | 0 → 1 | 31 | 0 → 1 | 0 | |
| grafana/quickpizza | 76 → 76 | 0 | | 8 | 0 → 8 |
| open-horizon/anax | 171 → 196 | 5 | 0 → 5 | 0 | |
| CMSgov/bcda-app | 111 → 112 | 1 | 0 → 1 | 0 | |
| wavesplatform/gowaves | 139 → 139 | 0 | | 7 | 0 → 7 |
| movsb/taoblog | 4 → 60 | 98 | 0 → 56 | 0 | |
| jmoiron/monet | 177 → 177 | 0 | | 12 | 0 → 12 |
| arvados/arvados | 384 → 403 | 18 | 0 → 17 | 0 | |
| istio/istio | 70 → 72 | 2 | 0 → 2 | 0 | |

go-httpbin and quickpizza were read while writing the fix. The other seven were scored once before any of their code was read, and that
first score is the row above: nothing was changed after it. No route that was listed before is missing now. In the six projects with raw
strings every earlier entry is still there. In the three with escapes the same entries are listed with their paths whole, and nothing
else differs: gowaves' `/blocks/headers/seq/{from:` is now `/blocks/headers/seq/{from:\d+}/{to:\d+}`.

- **go-httpbin: 30 of 31 still not listed.** They are `.Methods(http.MethodGet, http.MethodHead)`: the gorilla/mux reader reads a method
  only from a string literal, so a route with a `net/http` constant is dropped. That is a second gap and not part of this change.
- **taoblog: 42 calls not listed.** None is a route. The grep counts every `.Get(` with a raw string, and these are header and query
  lookups (`` r.Header.Get(`User-Agent`) ``, `` q.Get(`sort`) ``); none of the 42 strings starts with `/`.
- **arvados: 1 call not listed.** `` put.HandleFunc(`/untrash`+locatorPath, ..) `` joins a string and a variable. A path that is not one
  literal is not read, raw string or not.
- **anax, 5 calls and 25 routes more.** Four of the five declare six methods each:
  `.Methods("GET", "LIST", "PUT", "POST", "DELETE", "OPTIONS")`.

Not read: a path joined from parts (`"/"+locatorPath`), and a raw string as the *method* argument (``.Methods(`GET`)``), which none of
the nine projects writes.

## Go methods given as net/http constants
This is not a new framework. Where a Go router takes the method as an argument, the readers took it only from a string literal, and most
Go code writes it as a net/http constant:

- gorilla/mux `r.HandleFunc("/get", h).Methods(http.MethodGet, http.MethodHead)` and `r.Path("/p").Methods(http.MethodPut)`: the route was
  dropped.
- chi `r.Method(http.MethodPut, "/thing", h)`: dropped. chi `MethodFunc` was not read at all, even as `r.MethodFunc("GET", "/health", h)`.
- httprouter `r.Handle(http.MethodPut, ..)`, `Handler(..)` and `HandlerFunc(..)`: dropped.

`endpoints._go_http_method` reads the method from a string literal or from one of net/http's `Method*` constants (`http.MethodGet`). Any
other argument (a variable, another package's constant, `http.StatusOK`) still gives no method, and a call whose methods are all of that
kind still lists nothing.

`python go_method_arguments.py` greps each project for calls that give a method as a net/http constant, without the scanner, and looks
each call up in the scanner's output by file and line. "Before" is the scanner of `master`, run through `--src`.

| Project | Routes listed, before → now | Calls with a constant | Listed, before → now |
| --- | ---: | ---: | ---: |
| ahmetb/go-httpbin | 0 → 0 | 30 | 0 → 0 |
| cloudlena/s3manager | 3 → 43 | 41 | 0 → 40 |
| qri-io/qri | 17 → 17 | 4 | 0 → 0 |
| CrunchyData/pg_tileserv | 7 → 7 | 1 | 0 → 0 |
| periskop-dev/periskop | 6 → 15 | 8 | 0 → 8 |
| smallstep/certificates | 18 → 51 | 4 | 0 → 4 |
| beeper/babbleserv | 77 → 228 | 151 | 0 → 151 |
| vouch/vouch-proxy | 1 → 2 | 10 | 0 → 1 |
| RealImage/QLedger | 0 → 0 | 9 | 0 → 0 |
| alibaba/open-local | 0 → 0 | 1 | 0 → 0 |

go-httpbin and s3manager were read while writing the fix. The other eight were scored once before any of their code was read, and that
first score is the row above: nothing was changed after it. In every project the route list now holds every route it held before.

- **Not listed: the path is not one string literal.** All 24 calls not listed in the eight: `AEToken.String()` and a `httpVerb`
  variable (qri), `viper.GetString(..)` (pg_tileserv), `cfg.Cfg.DocumentRoot+"/validate"` (vouch), `hostPrefix+"/ping"` (QLedger),
  `metricsPath` (open-local). The method is read; the path is not, as before.
- **go-httpbin: 30 not listed.** Their paths are raw strings (`` `/ip` ``), which the readers do not read yet; see "Go paths that are
  not a plain string".
- **s3manager: 1 not listed.** `r.PathPrefix("/static/").Handler(..).Methods(http.MethodGet)` is listed, as before, as an unresolved prefix
  with no method. 26 of its 40 new routes are registered by its tests.
- **certificates: 33 routes more from 4 calls.** The 4 are `MethodFunc(http.MethodGet, ..)`; the other 29 are `MethodFunc("GET", ..)`.

Not read: a method held in a variable, and the routes of a file that registers on its own router interface rather than on a chi, mux or
httprouter value (certificates' `authority/admin/api/handler.go` calls `MethodFunc` 33 times on an `api.Router` and imports no router
package, so no reader runs on it).

## Gin routes beyond the five verb methods

This is not a new framework. The Gin reader read `GET`, `POST`, `PUT`, `DELETE`, `PATCH` and `Any`, and Gin's router has three more ways to
register a route:

- `r.HEAD("/metrics", h)` and `r.OPTIONS("/*any", h)`: dropped.
- `r.Handle("PROPFIND", "/dav/*path", h)`, the method first: dropped by the Gin reader, and read by the net/http matcher (which also runs on
  Gin files) as a route whose path is the method, `ANY PROPFIND`.

The Gin reader now reads `HEAD`, `OPTIONS` and `Handle` with the method as a string literal. The net/http matcher skips a `Handle` call
whose second argument is a string: net/http and gorilla/mux take `Handle(pattern, handler)`, and a handler is never a string.

`python gin_route_methods.py` greps the files that import Gin for those calls, without the scanner and outside comments, and looks each
call up in the scanner's output by file, line and method. `as method` counts the routes whose path is only an upper-case word. "Before" is
the scanner of `master`, run through `--src`.

| Project | Routes listed, before → now | Calls | Listed, before → now | Path is a method, before → now |
| --- | ---: | ---: | ---: | ---: |
| gotify/server | 52 → 53 | 1 | 0 → 1 | 0 → 0 |
| aptly-dev/aptly | 88 → 89 | 1 | 0 → 1 | 0 → 0 |
| cloudreve/cloudreve | 202 → 208 | 13 | 0 → 13 | 8 → 0 |
| OpenListTeam/OpenList | 482 → 491 | 17 | 0 → 17 | 8 → 0 |
| komari-monitor/komari | 198 → 200 | 2 | 0 → 2 | 0 → 0 |
| nxtrace/NTrace-core | 21 → 23 | 2 | 0 → 2 | 0 → 0 |
| juggleim/im-server | 92 → 94 | 2 | 0 → 2 | 0 → 0 |
| lejianwen/rustdesk-api | 157 → 157 | 0 | 0 → 0 | 0 → 0 |
| fruitbars/simple-one-api | 66 → 68 | 2 | 0 → 2 | 0 → 0 |
| bakito/adguardhome-sync | 29 → 37 | 8 | 0 → 8 | 0 → 0 |

gotify and aptly were read while writing the fix. The other eight were scored once with the finished reader before any of their code was
read, and the reader was not changed after that. The script was: its first run counted two `OPTIONS` calls in rustdesk-api that sit in a
`/* */` block comment (the scanner rightly lists neither), and it had no `as method` column, which I added after reading cloudreve's
misses. Every number above is from the script as committed.

- **Only the misread routes are gone.** Comparing every listed route (method, path, file, line) before and after, the only routes no
  longer listed are the 16 `ANY COPY`, `ANY PROPFIND` and so on of cloudreve's and OpenList's WebDAV groups; each now has its method and
  its `/dav/*path`-style path.
- **cloudreve: 14 routes for 13 calls.** One `HEAD` is in a function registered under two prefixes, so it is listed twice, as its `GET`
  twin already was. One `OPTIONS` is registered by a test (`middleware/auth_test.go`).

Not read: `Handle` with the method as a net/http constant (`r.Handle(http.MethodGet, ..)`) or a variable, and Gin's `Match([]string{..},
path, h)`.

## Echo and Fiber routes given a method argumentThis is not a new framework. Echo and Fiber can take the method as an argument, and the reader read only their verb calls (`e.GET`,
`app.Get`), so these routes were dropped:- Echo `e.Add(http.MethodPost, "/p", h)` and `g.Match([]string{http.MethodGet, http.MethodPut}, "/p", h)`.
- Fiber v2 `app.Add("GET", "/p", h)` or `app.Add(fiber.MethodGet, ..)`, and Fiber v3 `app.Add([]string{fiber.MethodGet}, "/p", h)`.`endpoints._go_http_methods` reads one method or each element of a `[]string{..}` list, through `_go_http_method` (a string, or a
`http.Method*` or `fiber.Method*` constant). A string counts only when it is written in capitals, as both frameworks need, so a
`cache.Add("key", "value", ttl)` in the same file is not a route. A method held in a variable still gives nothing.`python go_add_match.py` greps the files that import Echo or Fiber for those calls with a string path, without the scanner and outside
comments, reads from each call's text the methods it should give, and looks each (call, method) up in the scanner's output by file, line
and method. "Before" is the scanner of `master`, run through `--src`; the scanner of #1618, which this builds on, gives the same numbers as
`master` on these ten projects.| Project | Routes listed, before → now | Calls | Methods | Listed, before → now |
| --- | ---: | ---: | ---: | ---: |
| damongolding/immich-kiosk | 56 → 58 | 1 | 2 | 0 → 2 |
| versity/versitygw | 414 → 425 | 5 | 11 | 0 → 11 |
| NdoleStudio/httpsms | 128 → 128 | 0 | 0 | 0 → 0 |
| GMWalletApp/epusdt | 272 → 276 | 2 | 4 | 0 → 4 |
| studygolang/studygolang | 172 → 248 | 38 | 76 | 0 → 76 |
| mr-karan/logchef | 307 → 307 | 3 | 0 | 0 → 0 |
| mynaparrot/plugNmeet-server | 151 → 163 | 6 | 12 | 0 → 12 |
| open-uem/openuem-console | 545 → 547 | 2 | 2 | 0 → 2 |
| containerish/OpenRegistry | 8 → 33 | 25 | 25 | 0 → 25 |
| ovumcy/ovumcy-web | 678 → 678 | 0 | 0 | 0 → 0 |immich-kiosk and versitygw were read while writing the fix. The other eight were scored once with the finished reader before any of
their code was read, and that first score is the row above. The grep did change before that score: its first run, on the two projects
read while writing, took `q.Add("person", ..)` in a test of immich-kiosk for a route, so it now counts a method only in capitals, and the
reader got the same rule.- **Only routes were added.** Comparing every listed route (method, path, file, line) before and after, none is missing in any of the
  ten, and the routes added are exactly the 132 methods above.
- **Not read: a method in a variable.** logchef's 3 calls, and the calls in httpsms and ovumcy-web, are wrappers that pass
  `[]string{method}` with the method and often the path as variables; the grep gives them no method, and neither does the scanner.Not read: Gin's `Match([]string{..}, path, h)`, which goes through the Gin reader, and Echo's own `echo.GET` constant.

### Huma (Go)
`danielgtaylor/huma` (`github.com/danielgtaylor/huma/v2`; v1's resource API is not read) returned 0 routes before. `_extract_huma_routes` in
`src/aletheore/endpoints.py` reads shorthand calls (`huma.Get`, `Post`, `Put`, `Delete`, `Patch`, `Head`, `Options`),
`huma.Register(api, huma.Operation{Method: ..., Path: ...}, handler)` (including wrapped calls such as
`mcp.WithTool(huma.Operation{...})`), renamed imports, and `huma.NewGroup` prefix bindings (marking non-literal group
prefixes or non-literal `Method` values as `unresolved`). Adapter-only imports (e.g. `adapters/humachi`) are ignored.

`danielgtaylor/huma` (`examples/`) was read while writing the reader; `codetheuri/Tusk`, `karbowiak/notdawa`, and
`jellydn/huma-demo` were scored once before any of their code was read:

| Project | Role | Before | After | Unresolved | Naive grep | Notes |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| danielgtaylor/huma (`examples/`) | dev | 0 | 14 | 0 | 14 | includes 2 `mcp.WithTool(huma.Operation{...})` calls |
| codetheuri/Tusk | unseen | 0 | 18 | 0 | 18 | exact match |
| jellydn/huma-demo | unseen | 0 | 4 | 0 | 4 | exact match |
| karbowiak/notdawa | unseen | 0 | 24 | 0 | 29 | the 5 extra grep hits pass a variable `Path: path` (3 are local helper closures `list`, `auto`, `rev`), correctly not guessed |

Reproduce:

```sh
python benchmarks/endpoint-realworld/rules_evidence.py huma
```

## Caveats
The corpus pins one commit per repository and the spec is one API, so this measures routes of a typical REST backend, not every framework
feature. Scores came from a frozen copy of the scanner taken after the last fix, not the live tree.
