"""Declarative route rules: a framework that registers routes by calling a verb on a receiver is described as data, not code.

A rule says which receivers carry routes (`$app`, `router`), which method names are HTTP verbs, how route groups nest, and which
argument holds the path and the handler. One engine per language family reads the syntax tree and applies every rule whose gate
text appears in the file. Adding a framework of this shape is an entry in `RULES`, with a test, and no new extractor function.

Rule fields
    framework  label put on every endpoint
    language   "php" or "js" (which syntax-tree adapter reads the file)
    gate       any of these byte strings must appear in the file (cheap pre-check; a rule never runs on files it does not name)
    receiver   regex; the object the verb is called on must match it entirely (`\\$app`, `(router|app)`)
    verbs      method name -> HTTP method (`"any": "ANY"`)
    group      None, or {"names": [...], "prefix": {"arg": 0} | {"option": "prefix"}}: calls that wrap routes under a path prefix,
               the prefix being the first argument, or the `prefix` key of an options array in the first argument
    kind       "call" (default) or "keypair". A keypair rule reads map entries whose KEY holds the verb and path together
               (`"POST /users/login": "users.login"` inside an `aliases` object); its fields are
               container (names of the keys whose map holds the routes), key (regex with group 1 = verb(s) separated by commas
               or empty, group 2 = path, matched against the whole key), base (optional {"sibling": "path"}: a string value
               stored beside the container under that key is the path prefix).
    kind       ... "classpaths": a class that lists its URL paths in a field and handles a verb with a method of that name
               (Drash: `paths = ["/a", "/a/:id"]` and `GET() {}`); fields are paths_prop (the field name) and methods (the verb
               method names). The class serves each of its verbs on every path it lists, which can name a route the app does not
               really answer, so each endpoint carries a note saying so.
    chained    True: the receiver may be a chain of calls hanging from a matching root (`chain.get(..).post(..)`)
    verb_in_path / bare_any
               the verb sits in the path string (`route('GET /users')`); bare_any lists `route('/x')` as ANY
    value_string (keypair)
               only pairs whose value is a string literal (`'pattern' => 'route'`) count; `params: "angle"` reads `<id:\\d+>` as `{id}`
    pattern_array (keypair)
               {"path": key, "verb": key, "handler": key}: an unkeyed array in the container is a route too, its path and verb(s) under those keys
               (`['pattern' => 'posts', 'route' => 'post/create', 'verb' => 'POST']`); one without the path key is skipped
    params     "at": the framework writes route parameters as `@id`; they are listed as `{id}`
    note       text put on every endpoint the rule lists (what the listing does not say)
    pathless   a verb call whose only argument is the handler is a route at the current prefix (Ratpack `chain.get(ctx -> ..)`)
    group.bind Go only: `api := app.Party("/api")` binds the variable `api` to the prefix
    unresolved_if
               regex (bytes) over the file: when it matches (a base path, nesting the rule does not follow) every endpoint from
               the rule is marked unresolved with a note, never listed as certain
    nest       {"calls": [...], "style": "receiver_path" | "arg_path"} for chain / pathverb rules: inline nested routers compose their
               prefixes (Salvo `.push(Router::with_path("v1")..)`: the receiver chain's path; Poem `.nest("/api", route)`: the first argument)
    root_calls constructor names that stand for "no path" (`Router::new()`) in a chain rule
    kind       ... "verbpath": the verb call comes first and the path call on its result (Ninja `router.GET().route("/x")`);
               "infix": Kotlin `"/path" bind Method.GET to handler` (path_op, handler_op, group_call, verb_owner, verbs);
               "decorators": TypeScript classes whose methods carry verb decorators (class = class decorators that give a prefix, empty
               when the framework has none; verbs = decorator name -> HTTP method); "filesystem": the file's path is the route
               (root, suffixes, dots_as_slashes, index_names, methods = exported name -> verbs, no_default_export);
               "chain": a path call then verb calls on its result, path_calls = the path call names (`app.at("/x").get(h)`);
               "pathverb": a path call whose second argument is a chain of verb functions (Rust: `.at("/x", get(h).post(h2))`)
    collapse_slashes
               pathverb rules: the framework joins the pieces of a path and folds each run of slashes into one (Loco `app_routes.rs`)
    prefix_calls
               pathverb rules: calls anywhere on the same chain that give every route of it a prefix (Loco `Routes::new().prefix("api")`,
               `Routes::at("api")`); one whose argument is not a string literal leaves the routes unresolved
    ignore_case / bare_any (keypair)
               match the key's verbs in any case (`'get /x'`); a key with no verb (`'/x'`) is listed as ANY
    receiver_prefix
               {"set_by": "setPrefix"}: `$users->setPrefix('/users')` gives the receiver `$users` a path prefix (Phalcon collections)
    dirs       optional: the file must sit under a directory of one of these names (`routes`), for receivers that are common
               variable names outside route files
    slash      True when a route path must start with "/" (so `$config->get('name')` is not read as a route)
    handler    index of the handler argument
"""

from __future__ import annotations

import re
from typing import Any, Callable

from tree_sitter import Node

Rule = dict[str, Any]

_PHP_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "delete": "DELETE", "patch": "PATCH", "options": "OPTIONS", "any": "ANY"}
_JS_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "delete": "DELETE", "patch": "PATCH", "options": "OPTIONS", "head": "HEAD", "all": "ANY"}

RULES: list[Rule] = [
    {   # Slim: $app->get('/x', handler); $app->group('/api', function () { ... })
        "framework": "slim", "language": "php", "gate": [b"Slim\\", b"Slim/"], "receiver": r"\$\w+",
        "verbs": _PHP_VERBS, "group": {"names": ["group"], "prefix": {"arg": 0}}, "slash": True, "handler": 1,
    },
    {   # Mezzio (Laminas): the same call shape as Slim, added as data only: $app->get('/x', Handler::class)
        "framework": "mezzio", "language": "php", "gate": [b"Mezzio\\"], "receiver": r"\$\w+",
        "verbs": _PHP_VERBS, "group": {"names": ["group"], "prefix": {"arg": 0}}, "slash": True, "handler": 1,
    },
    {   # Moleculer (moleculer-web): `aliases: { "POST /users/login": "users.login" }` under a route object with `path: "/api"`.
        # Drafted by a model, then accepted by benchmarks/endpoint-realworld/check_rules.py (14 routes, every path on its line).
        # `REST /users` shortcuts expand to several routes the file does not spell out, so they are not listed.
        "framework": "moleculer", "language": "js", "kind": "keypair", "gate": [b"moleculer-web"], "container": ["aliases"],
        "key": r"((?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)(?:,(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS))*)\s+(/.*)",
        "base": {"sibling": "path"},
    },
    {   # Drash (Deno): `class ArticlesResource extends Drash.Resource { paths = ["/articles", "/articles/:id"]; GET() {} }`
        "framework": "drash", "language": "js", "kind": "classpaths", "gate": [b"Drash"], "paths_prop": "paths",
        "methods": ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
    },
    {   # Lumen / Laravel written on a router variable: $router->get('x', 'C@m'); $router->group(['prefix' => 'api'], fn)
        "framework": "laravel", "language": "php", "gate": [b"$router->"], "dirs": ["routes"], "receiver": r"\$(router|app)",
        "verbs": {**_PHP_VERBS, "head": "HEAD"}, "group": {"names": ["group"], "prefix": {"option": "prefix"}}, "slash": False, "handler": 1,
    },
]


_LOWER_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "delete": "DELETE", "patch": "PATCH", "head": "HEAD", "options": "OPTIONS"}
_TITLE_VERBS = {"Get": "GET", "Post": "POST", "Put": "PUT", "Delete": "DELETE", "Patch": "PATCH", "Head": "HEAD", "Options": "OPTIONS"}
_UPPER_VERBS = {"GET": "GET", "POST": "POST", "PUT": "PUT", "DELETE": "DELETE", "PATCH": "PATCH", "HEAD": "HEAD", "OPTIONS": "OPTIONS"}
# Frameworks whose routes the scanner's own extractors did not find at all on a quickstart-style snippet (see
# benchmarks/endpoint-realworld/RESULTS.md). Each has a regression test built from that snippet; none was checked on a real
# repository unless RESULTS.md says so.
RULES += [
    {   # Sails: config/routes.js `module.exports.routes = { 'GET /users': 'UserController.find' }`
        "framework": "sails", "language": "js", "kind": "keypair", "gate": [b"routes"], "dirs": ["config"], "container": ["routes"],
        "key": r"(?:((?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)(?:,(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS))*)\s+)?(/\S*)",
        "ignore_case": True, "bare_any": True, "base": None,
    },
    {   # Silex (PHP): $app->get('/x/{id}', fn); $app->match('/x', fn)->method('GET|POST')
        "framework": "silex", "language": "php", "gate": [b"Silex\\"], "receiver": r"\$\w+",
        "verbs": {**_LOWER_VERBS, "match": "ANY"}, "group": None, "slash": True, "handler": 1,
    },
    {   # Silex skeleton controllers (PHP): `$app->get('/x', function () use ($app) {..})` in a file that does not import Silex
        "framework": "silex", "language": "php", "gate": [b"use ($app)"], "receiver": r"\$app",
        "verbs": {**_LOWER_VERBS, "match": "ANY"}, "group": None, "slash": True, "handler": 1,
    },
    {   # Iris (Go): app.Get("/x", h); api := app.Party("/api"); api.Post(...)
        "framework": "iris", "language": "go", "gate": [b"kataras/iris"], "receiver": r"\w+",
        "verbs": {**_TITLE_VERBS, "Any": "ANY"}, "group": {"names": ["Party", "PartyFunc"], "prefix": {"arg": 0}, "bind": True},
        "slash": True, "handler": 1,
    },
    {   # Spark (Java): static-imported get("/x", (req, res) -> ..), inside path("/api", () -> { .. })
        "framework": "spark", "language": "java", "gate": [b"spark.Spark"], "receiver": r"(Spark)?", "verbs": _LOWER_VERBS,
        "group": {"names": ["path"], "prefix": {"arg": 0}}, "slash": True, "handler": 1,
    },
    {   # Vert.x Web: router.get("/x").handler(..); router.route("/x") serves every verb
        "framework": "vertx", "language": "java", "gate": [b"io.vertx"], "receiver": r"\w*[rR]outer\w*",
        "verbs": {**_LOWER_VERBS, "route": "ANY"}, "group": None, "slash": True, "handler": 9,
    },
    {   "framework": "vertx", "language": "kotlin", "gate": [b"io.vertx"], "receiver": r"\w*[rR]outer\w*",
        "verbs": {**_LOWER_VERBS, "route": "ANY"}, "group": None, "slash": True, "handler": 9,
    },
    {   # Jooby: get("/x", ctx -> ..) in the application's initializer or constructor
        "framework": "jooby", "language": "java", "gate": [b"io.jooby", b"org.jooby"], "receiver": r"", "verbs": _LOWER_VERBS,
        "group": {"names": ["path"], "prefix": {"arg": 0}}, "slash": True, "handler": 1,
    },
    {   "framework": "jooby", "language": "kotlin", "gate": [b"io.jooby", b"org.jooby"], "receiver": r"", "verbs": _LOWER_VERBS,
        "group": {"names": ["path"], "prefix": {"arg": 0}}, "slash": True, "handler": 1,
    },
    {   # Ratpack: chain.get("x", ctx -> ..).post("y", ..); chain.prefix("api", chain -> { .. })
        "framework": "ratpack", "language": "java", "gate": [b"ratpack."], "receiver": r"(\w*[cC]hain\w*|c|ch)", "chained": True, "pathless": True,
        "verbs": {k: v for k, v in _LOWER_VERBS.items() if k != "head"}, "group": {"names": ["prefix"], "prefix": {"arg": 0}},
        "slash": False, "handler": 1,
    },
    {   # Helidon SE: rules.get("/greet", (req, res) -> ..)
        "framework": "helidon", "language": "java", "gate": [b"io.helidon"], "receiver": r"\w*([rR]ules|[rR]outing|[rR]outer|[bB]uilder)\w*",
        "chained": True, "verbs": _LOWER_VERBS, "group": None, "slash": True, "handler": 1,
        "unresolved_if": rb"\.register\(",
    },
    {   # Nancy: Get("/x", args => ..) in a NancyModule constructor; a module base path is flagged, not followed
        "framework": "nancy", "language": "csharp", "gate": [b"NancyModule"], "receiver": r"", "verbs": _TITLE_VERBS,
        "group": None, "slash": True, "handler": 1, "unresolved_if": rb"NancyModule\s*\(\s*\"|:\s*base\s*\(\s*\"",
    },
    {   # Tide: app.at("/x").get(h).delete(h2)
        "framework": "tide", "language": "rust", "kind": "chain", "gate": [b"tide"], "receiver": r"\w+", "path_calls": ["at"],
        "verbs": {**_LOWER_VERBS, "all": "ANY"}, "nest": {"calls": ["nest"], "style": "receiver_path"},
        "unresolved_if": rb"=\s*\w+\.at\(",
    },
    {   # Salvo: Router::with_path("x").get(h)
        "framework": "salvo", "language": "rust", "kind": "chain", "gate": [b"salvo"], "receiver": r"Router", "path_calls": ["with_path"],
        "verbs": _LOWER_VERBS, "root_calls": ["new"], "nest": {"calls": ["push"], "style": "receiver_path"},

    },
    {   # Poem: Route::new().at("/x", get(h).post(h2))
        "framework": "poem", "language": "rust", "kind": "pathverb", "gate": [b"poem"], "receiver": r"Route(::new\(\))?", "path_calls": ["at"],
        "verbs": _LOWER_VERBS, "nest": {"calls": ["nest"], "style": "arg_path"},
    },
    {   # Loco: Routes::new().prefix("/api/posts").add("/", get(list).post(create)); Routes::at("posts") gives the same prefix
        "framework": "loco", "language": "rust", "kind": "pathverb", "gate": [b"loco_rs"], "receiver": r"Routes(::new\(\))?",
        "path_calls": ["add"], "prefix_calls": ["prefix", "at"], "verbs": {**_LOWER_VERBS, "trace": "TRACE"}, "collapse_slashes": True,
        "unresolved_if": rb"\.(?:nest_prefix|nest_route|nest_routes)\(|AppRoutes\s*::[^;]*\.prefix\(",
    },
    {   # Flight: Flight::route('GET /users/@id', h); a bare path serves every verb
        "framework": "flight", "language": "php", "params": "at", "gate": [b"Flight"], "receiver": r"Flight", "verbs": {"route": None},
        "verb_in_path": True, "bare_any": True, "group": None, "slash": False, "handler": 1,
    },
    {   # Fat-Free: $f3->route('GET /brew', 'Brew->get')
        "framework": "fatfree", "language": "php", "params": "at", "gate": [b"$f3"], "receiver": r"\$f3", "verbs": {"route": None},
        "verb_in_path": True, "group": None, "slash": False, "handler": 1,
    },
    {   # Phalcon Micro: $app->get('/api/robots', fn); collections mounted with a prefix are flagged
        "framework": "phalcon", "language": "php", "gate": [b"Phalcon"], "receiver": r"\$app", "verbs": _LOWER_VERBS,
        "group": None, "slash": True, "handler": 1, "unresolved_if": rb"setPrefix|->mount\(",
    },
    {   # Phalcon Micro collections: $users = new Collection(); $users->setPrefix('/users'); $users->get('/{id}', 'show')
        "framework": "phalcon", "language": "php", "gate": [b"Phalcon\\Mvc\\Micro\\Collection"], "receiver": r"\$\w+",
        "verbs": _LOWER_VERBS, "group": None, "receiver_prefix": {"set_by": "setPrefix"}, "slash": True, "handler": 1,
    },
]


# Second batch, same protocol (a snippet the scanner found nothing in).
RULES += [
    {   # Spring WebFlux/MVC functional routes: RouterFunctions.route().GET("/p/{id}", h::get).POST("/p", h::make)
        "framework": "spring_functional", "language": "java", "gate": [b"RouterFunction"], "receiver": r"(RouterFunctions\.)?route\(\)|\w*[bB]uilder\w*",
        "chained": True, "verbs": _UPPER_VERBS, "group": None, "slash": True, "handler": 1, "unresolved_if": rb"\.nest\(|\.path\(",
    },
    {   # Spring functional predicates: route(GET("/string"), handler::m) with RequestPredicates statically imported
        "framework": "spring_functional", "language": "java", "gate": [b"RequestPredicates"], "receiver": r"(RequestPredicates)?",
        "verbs": _UPPER_VERBS, "group": None, "slash": True, "handler": 9,
    },
    {   # FastEndpoints: Get("/hello/world") inside Configure()
        "framework": "fastendpoints", "language": "csharp", "gate": [b"FastEndpoints", b"Endpoint<", b"EndpointWithoutRequest", b"EndpointWithoutResponse"], "receiver": r"", "verbs": _TITLE_VERBS,
        "group": None, "slash": True, "handler": 9, "unresolved_if": rb"\.Group<|Group<",
    },
    {   # Gotham: route.get("/products").to(index); route.scope("/api", |route| { .. })
        "framework": "gotham", "language": "rust", "gate": [b"gotham"], "receiver": r"route", "verbs": _LOWER_VERBS,
        "group": {"names": ["scope"], "prefix": {"arg": 0}}, "slash": True, "handler": 9,
    },
    {   # Iron router: router.get("/", handler, "name")
        "framework": "iron", "language": "rust", "gate": [b"iron", b"router::Router"], "receiver": r"\w*router\w*", "verbs": {**_LOWER_VERBS, "any": "ANY"},
        "group": None, "slash": True, "handler": 1,
    },
    {   # Leaf PHP: app()->get('/', fn); app()->group('/api', fn)
        "framework": "leaf", "language": "php", "gate": [b"app()->"], "receiver": r"app\(\)", "verbs": _LOWER_VERBS,
        "group": {"names": ["group"], "prefix": {"arg": 0}}, "slash": True, "handler": 1,
    },
    {   # Masonite: Route.get("/x", "Ctl@m"); Route.group([...], prefix="/api")
        "framework": "masonite", "language": "python", "params": "at", "gate": [b"masonite"], "receiver": r"Route", "verbs": _LOWER_VERBS,
        "group": {"names": ["group"], "prefix": {"keyword": "prefix"}}, "slash": True, "handler": 1,
    },
    {   # Masonite 2/3: Get("/x", "Ctl@m") inside RouteGroup([...], prefix="/api"); relative paths ("follow", "") are allowed
        "framework": "masonite", "language": "python", "params": "at", "gate": [b"masonite"], "receiver": r"", "verbs": _TITLE_VERBS,
        "group": {"names": ["RouteGroup"], "prefix": {"keyword": "prefix"}}, "slash": False, "handler": 1,
    },
    {   # Beego direct handlers: beego.Get("/x", fn)
        "framework": "beego", "language": "go", "gate": [b"beego"], "receiver": r"(beego|web)", "verbs": {**_TITLE_VERBS, "Any": "ANY"},
        "group": None, "slash": True, "handler": 1,
    },
    {   # Beego controllers: beego.Router("/x", &Ctl{}); the controller's methods decide which verbs answer
        "framework": "beego", "language": "go", "gate": [b"beego"], "receiver": r"(beego|web)", "verbs": {"Router": "ANY"},
        "group": None, "slash": True, "handler": 1, "note": "the controller's methods decide which verbs answer; listed as ANY",
    },
]


RULES += [
    {   # http4k: "/users" bind routes("/login" bind Method.POST to login(), Method.GET to list())
        "framework": "http4k", "language": "kotlin", "kind": "infix", "gate": [b"org.http4k"], "path_op": "bind", "handler_op": "to",
        "group_call": "routes", "verb_owner": "Method", "verbs": ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
    },
    {   # Loopback 4: @get("/ping") on controller methods
        "framework": "loopback", "language": "js", "kind": "decorators", "gate": [b"@loopback/rest", b"@loopback/openapi-v3"], "class": [],
        "verbs": {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "del": "DELETE", "head": "HEAD", "options": "OPTIONS"},
    },
    {   # routing-controllers: @JsonController("/users") class with @Get("/:id")
        "framework": "routing-controllers", "language": "js", "kind": "decorators", "gate": [b"routing-controllers"],
        "class": ["Controller", "JsonController"],
        "verbs": {"Get": "GET", "Post": "POST", "Put": "PUT", "Patch": "PATCH", "Delete": "DELETE", "Head": "HEAD", "Options": "OPTIONS"},
    },
    {   # tsoa: @Route("users") class with @Get("{userId}")
        "framework": "tsoa", "language": "js", "kind": "decorators", "gate": [b"tsoa"], "class": ["Route"],
        "verbs": {"Get": "GET", "Post": "POST", "Put": "PUT", "Patch": "PATCH", "Delete": "DELETE", "Head": "HEAD", "Options": "OPTIONS"},
    },
    {   # Astro endpoints: src/pages/api/items.ts exports GET / POST ...
        "framework": "astro", "language": "js", "kind": "filesystem", "gate": [b"export"], "root": "src/pages/", "suffixes": [".ts", ".js", ".mjs"],
        "methods": {"GET": ["GET"], "POST": ["POST"], "PUT": ["PUT"], "PATCH": ["PATCH"], "DELETE": ["DELETE"], "ALL": ["ANY"]},
        "dirs": ["pages"],
    },
    {   # Remix resource routes (no default export): app/routes/api.users.$id.tsx, loader = GET, action = every other verb
        "framework": "remix", "language": "js", "kind": "filesystem", "gate": [b"@remix-run", b"react-router"], "root": "app/routes/",
        "suffixes": [".ts", ".tsx", ".js", ".jsx"], "dots_as_slashes": True, "index_names": ["index", "route"], "no_default_export": True,
        "methods": {"loader": ["GET"], "action": ["POST", "PUT", "PATCH", "DELETE"]}, "dirs": ["routes"],
        "note": "a Remix action answers every non-GET verb; the four are listed",
    },
]


# Third batch: frameworks ranked by GitHub stars per language, found by the same snippet protocol.
RULES += [
    {"framework": "martini", "language": "go", "gate": [b"go-martini/martini"], "receiver": r"\w+", "verbs": {**_TITLE_VERBS, "Any": "ANY"},
     "group": None, "slash": True, "handler": 1},
    {"framework": "macaron", "language": "go", "gate": [b"macaron"], "receiver": r"\w+", "verbs": {**_TITLE_VERBS, "Any": "ANY"},
     "group": None, "slash": True, "handler": 1},
    {   # Goji: mux.HandleFunc(pat.Get("/hello/:name"), h): the route is the pat.Verb(path) call itself
        "framework": "goji", "language": "go", "gate": [b"goji.io"], "receiver": r"pat", "verbs": _TITLE_VERBS, "group": None, "slash": True, "handler": 9,
    },
    {   # Pippo: GET("/", ctx -> ..) in onInit()
        "framework": "pippo", "language": "java", "gate": [b"ro.pippo"], "receiver": r"", "verbs": _UPPER_VERBS, "group": None, "slash": True, "handler": 1,
    },
    {   # Rapidoid: On.get("/hello").json(..)
        "framework": "rapidoid", "language": "java", "gate": [b"org.rapidoid"], "receiver": r"On", "verbs": _LOWER_VERBS, "group": None, "slash": True, "handler": 9,
    },
    {   # Ninja: router.GET().route("/hello").with(..): the verb call comes first, the path call second
        "framework": "ninja", "language": "java", "kind": "verbpath", "gate": [b"ninja.Router", b"ninja.Results"], "receiver": r"\w*[rR]outer\w*",
        "path_calls": ["route"], "verbs": _UPPER_VERBS,
    },
    {   # webman: Route::get('/x', ..); Route::group('/api', function () { .. }), in config/route.php
        "framework": "webman", "language": "php", "gate": [b"Webman", b"support\\Route"], "receiver": r"Route", "verbs": {**_LOWER_VERBS, "any": "ANY"},
        "group": {"names": ["group"], "prefix": {"arg": 0}}, "slash": False, "handler": 1,
    },
    {   # Alchemy (Swift): get("/hello") { req in .. } inside an Application or Controller
        "framework": "alchemy", "language": "swift", "gate": [b"import Alchemy"], "receiver": r"", "verbs": _LOWER_VERBS, "group": None, "slash": True, "handler": 1,
    },
]


# Fourth batch: the frameworks the ranked sweep surfaced.
RULES += [
    {"framework": "alpas", "language": "kotlin", "gate": [b"dev.alpas"], "receiver": r"", "verbs": _LOWER_VERBS,
     "group": {"names": ["group"], "prefix": {"arg": 0}}, "slash": True, "handler": 1},
    {   # kweb: route { path("/users/{id}") { .. } } serves GET pages
        "framework": "kweb", "language": "kotlin", "gate": [b"kweb"], "receiver": r"", "verbs": {"path": "GET"},
        "group": None, "slash": True, "handler": 1},
    {   # Pakyow: controller "/comments" do get "/x" do .. end end (a route given by symbol name first is not read)
        "framework": "pakyow", "language": "ruby", "gate": [b"Pakyow"], "receiver": r"", "verbs": _LOWER_VERBS,
        "group": {"names": ["controller", "namespace"], "prefix": {"arg": 0}}, "slash": True, "handler": 9},
]


RULES += [
    {   # Blink (PHP): $router->get('/foo', handler); $router->group('/rethink', function (Group $group) { $group->get('/php', ..); })
        "framework": "blink", "language": "php", "gate": [b"blink\\"], "receiver": r"\$(router|group|\w*[rR]outer\w*)",
        "verbs": {**_LOWER_VERBS, "any": "ANY"}, "group": {"names": ["group"], "prefix": {"arg": 0}}, "slash": True, "handler": 1,
    },
    {   # Yii-style URL rules (Yii2, Luya): 'urlManager' => ['rules' => ['GET users/<id:\d+>' => 'user/view']], or a Luya module's
        # `public $urlRules = [..]`; a rule written as ['pattern' => .., 'route' => .., 'verb' => ..] is read too, a REST UrlRule is not
        "framework": "yii_url_rules", "language": "php", "kind": "keypair", "gate": [b"urlManager", b"$urlRules"],
        "container": ["rules", "urlRules"],
        "key": r"(?:((?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)(?:,(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS))*)\s+)?(\S+)",
        "bare_any": True, "value_string": True, "params": "angle", "base": None, "pattern_array": {"path": "pattern", "verb": "verb", "handler": "route"},
    },
]


def _text(node: Node, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode(errors="replace")


# ---- language adapters: each turns a syntax node into (receiver text, method name, argument nodes) or None -------------------

def _php_call(node: Node, source: bytes) -> tuple[str, str, list[Node]] | None:
    if node.type not in ("member_call_expression", "scoped_call_expression"):
        return None
    receiver = node.child_by_field_name("object") if node.type == "member_call_expression" else node.child_by_field_name("scope")
    name, args = node.child_by_field_name("name"), node.child_by_field_name("arguments")
    if receiver is None or name is None or args is None:
        return None
    values = [a.children[0] for a in args.named_children if a.type == "argument" and a.children]
    return _text(receiver, source), _text(name, source), values


def _js_call(node: Node, source: bytes) -> tuple[str, str, list[Node]] | None:
    if node.type != "call_expression":
        return None
    func, args = node.child_by_field_name("function"), node.child_by_field_name("arguments")
    if func is None or func.type != "member_expression" or args is None:
        return None
    receiver, prop = func.child_by_field_name("object"), func.child_by_field_name("property")
    if receiver is None or prop is None:
        return None
    return _text(receiver, source), _text(prop, source), list(args.named_children)


def _php_string(node: Node | None, source: bytes) -> str | None:
    if node is None or node.type not in ("string", "encapsed_string"):
        return None
    if any(c.type != "string_content" for c in node.named_children):
        return None
    return "".join(_text(c, source) for c in node.named_children)


def _js_string(node: Node | None, source: bytes) -> str | None:
    if node is None or node.type != "string":
        return None
    return _text(node, source)[1:-1]


def _php_option(node: Node | None, key: str, source: bytes) -> str | None:
    """`['prefix' => 'api']`: the string value stored under `key`."""
    if node is None or node.type != "array_creation_expression":
        return None
    for element in node.named_children:
        if element.type == "array_element_initializer" and len(element.children) >= 3 and _php_string(element.children[0], source) == key:
            return _php_string(element.children[-1], source)
    return None


def _php_built_string(node: Node | None, source: bytes, option: str | None = None) -> bool:
    """Whether a prefix argument (or the `option` entry of an options array) is a string built at run time."""
    if node is not None and option is not None and node.type == "array_creation_expression":
        node = next((e.children[-1] for e in node.named_children if e.type == "array_element_initializer"
                     and len(e.children) >= 3 and _php_string(e.children[0], source) == option), None)
    return node is not None and node.type in ("encapsed_string", "variable_name", "binary_expression") \
        and _php_string(node, source) is None


def _php_handler(node: Node | None, source: bytes) -> str:
    if node is None:
        return "unknown"
    if node.type in ("anonymous_function", "arrow_function", "anonymous_function_creation_expression"):
        return "closure"
    text = _text(node, source).strip("'\"")
    return text if len(text) < 80 else "unknown"


def _js_handler(node: Node | None, source: bytes) -> str:
    if node is None:
        return "unknown"
    if node.type in ("arrow_function", "function_expression", "function"):
        return "<anonymous>"
    text = _text(node, source)
    return text if len(text) < 80 else "unknown"


_ADAPTERS: dict[str, tuple[Callable, Callable, Callable, Callable]] = {
    "php": (_php_call, _php_string, _php_handler, _php_option),
    "js": (_js_call, _js_string, _js_handler, lambda *_: None),
}


def _pair_parts(node: Node) -> tuple[Node, Node] | None:
    """(key node, value node) of an object property (JS) or an array element with a key (PHP), else None."""
    if node.type == "pair":
        key, value = node.child_by_field_name("key"), node.child_by_field_name("value")
        return (key, value) if key is not None and value is not None else None
    if node.type == "array_element_initializer" and len(node.children) >= 3:
        return node.children[0], node.children[-1]
    if node.type == "assignment_expression":  # `module.exports.routes = { ... }`
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        return (left, right) if left is not None and right is not None else None
    if node.type == "property_element" and len(node.children) >= 3:  # PHP `public $urlRules = [ ... ];`
        return node.children[0], node.children[-1]
    return None


def _key_text(node: Node, source: bytes) -> str | None:
    if node.type == "encapsed_string":
        if any(c.type != "string_content" for c in node.named_children):
            return None
        return "".join(_text(c, source) for c in node.named_children)
    if node.type == "string":
        content = next((c for c in node.children if c.type == "string_content"), None)
        if content is not None:
            return _text(content, source)
        raw = _text(node, source)
        return raw[1:-1] if len(raw) >= 2 else ""
    if node.type in ("property_identifier", "identifier"):
        return _text(node, source)
    if node.type == "variable_name":
        return _text(node, source).lstrip("$")
    if node.type == "member_expression":
        prop = node.child_by_field_name("property")
        return _text(prop, source) if prop is not None else None
    return None


def _pattern_array(entry: Node, source: bytes, keys: dict[str, str]) -> tuple[str | None, str, bool]:
    """(`VERB,VERB path` key, handler, whether a verb could not be read) of an unkeyed `['pattern' => .., 'route' => .., 'verb' => ..]` element; (None, "") without a path."""
    from aletheore.endpoints import _walk_tree

    array = entry.named_children[0] if len(entry.named_children) == 1 else None
    if array is None or array.type != "array_creation_expression":
        return None, "", False
    fields = {}
    for option in array.named_children:
        pair = _pair_parts(option)
        if pair is not None:
            fields[_key_text(pair[0], source)] = pair[1]
    path = fields.get(keys["path"])
    if path is None or path.type not in ("string", "encapsed_string"):
        return None, "", False
    verb = fields.get(keys["verb"])
    verbs = [] if verb is None else [v for n in _walk_tree(verb) if n.type in ("string", "encapsed_string") and (v := _key_text(n, source))]
    unknown = verb is not None and any(
        n.type == "variable_name" or (n.type == "encapsed_string" and _key_text(n, source) is None) for n in _walk_tree(verb))
    handler = fields.get(keys["handler"])
    key = _key_text(path, source) or ""
    return (",".join(v.upper() for v in verbs) + " " + key if verbs else key), (_text(handler, source) if handler is not None else ""), unknown


def _extract_keypairs(root: Node, source: bytes, rel_path: str, language: str, rules: list[Rule]) -> list[dict]:
    from aletheore.endpoints import _walk_tree

    entries: list[dict] = []
    for rule in rules:
        pattern = re.compile(rule["key"], re.IGNORECASE if rule.get("ignore_case") else 0)
        for node in _walk_tree(root):
            parts = _pair_parts(node)
            if parts is None or _key_text(parts[0], source) not in rule["container"]:
                continue
            base = ""
            sibling = (rule.get("base") or {}).get("sibling")
            if sibling and node.parent is not None:
                for other in node.parent.named_children:
                    other_parts = _pair_parts(other)
                    if other_parts is not None and _key_text(other_parts[0], source) == sibling:
                        value = _key_text(other_parts[1], source) if other_parts[1].type in ("string", "encapsed_string") else None
                        base = value or ""
            for entry in _walk_tree(parts[1]):
                inner = _pair_parts(entry)
                direct = entry.parent is not None and entry.parent.id == parts[1].id
                unknown_verb = False
                if inner is not None:
                    if rule.get("value_string") and (inner[1].type not in ("string", "encapsed_string") or not direct):
                        continue  # only direct `'pattern' => 'route'` pairs: a nested array's own keys are some other configuration
                    key, handler = _key_text(inner[0], source), _text(inner[1], source)
                elif rule.get("pattern_array") and direct:
                    key, handler, unknown_verb = _pattern_array(entry, source, rule["pattern_array"])
                else:
                    continue
                match = pattern.fullmatch(key) if key is not None else None
                if match is None:
                    continue
                verbs, path = match.group(1) or "", match.group(2)
                if rule.get("params") == "angle":
                    path = re.sub(r"<(\w+)(?::[^>]*)?>", r"{\1}", path)
                if not verbs and rule.get("bare_any"):
                    verbs = "ANY"
                full = "/" + "/".join(p.strip("/") for p in (base, path) if p and p.strip("/"))
                for verb in (v.strip().upper() for v in verbs.split(",") if v.strip()):
                    entries.append({
                        "method": verb, "path": full, "framework": rule["framework"], "file": rel_path,
                        "line": entry.start_point[0] + 1, "handler": handler[:60].strip("'\""),
                        "unresolved": unknown_verb, "note": "the verb is built at run time" if unknown_verb else None,
                    })
    return entries


def _extract_classpaths(root: Node, source: bytes, rel_path: str, rules: list[Rule]) -> list[dict]:
    from aletheore.endpoints import _walk_tree

    entries: list[dict] = []
    for rule in rules:
        verbs = set(rule["methods"])
        for cls in _walk_tree(root):
            if cls.type not in ("class_declaration", "class"):
                continue
            body = next((c for c in cls.children if c.type == "class_body"), None)
            if body is None:
                continue
            paths: list[str] = []
            handled: list[tuple[str, Node]] = []
            for member in body.named_children:
                name_node = member.child_by_field_name("name") or member.child_by_field_name("property")
                name = _text(name_node, source) if name_node is not None else ""
                if member.type in ("public_field_definition", "field_definition") and name == rule["paths_prop"]:
                    value = member.child_by_field_name("value")
                    if value is not None and value.type == "array":
                        paths += [t for t in (_js_string(c, source) for c in value.named_children) if t]
                elif member.type == "method_definition" and name in verbs:
                    handled.append((name, member))
            for verb, member in handled:
                for path in paths:
                    entries.append({
                        "method": verb, "path": path, "framework": rule["framework"], "file": rel_path,
                        "line": member.start_point[0] + 1, "handler": f"{verb}()", "unresolved": False,
                        "note": "the resource class handles this verb for every path it lists",
                    })
    return entries

# ---- more languages ---------------------------------------------------------------------------------------------------------
# A string literal's text, or None when it is not one plain literal (interpolation, concatenation): a path built at run time is
# not a route the rule may list.
_QUOTES = ('"""', "'''", '"', "'", "`")
_NO_INTERPOLATION = {
    "kotlin": re.compile(r"\$"), "swift": re.compile(r"\\\("), "ruby": re.compile(r"#\{"), "python": re.compile(r"^[a-zA-Z]*[fF]"),
    "csharp": re.compile(r"^[@$]*\$"), "go": re.compile(r"$^"), "java": re.compile(r"$^"), "rust": re.compile(r"$^"),
}


def _quoted(language: str) -> Callable:
    def read(node: Node | None, source: bytes) -> str | None:
        if node is None or "string" not in node.type and "literal" not in node.type:
            return None
        raw = _text(node, source)
        if _NO_INTERPOLATION[language].search(raw):
            return None
        raw = raw.lstrip("rRbBuU@") if language in ("python", "csharp") else raw
        for quote in _QUOTES:
            if raw.startswith(quote) and raw.endswith(quote) and len(raw) >= 2 * len(quote):
                return raw[len(quote) : len(raw) - len(quote)]
        return None
    return read


def _plain(node: Node | None, source: bytes) -> str:
    if node is None:
        return "unknown"
    text = _text(node, source)
    return "<lambda>" if "->" in text[:40] or "=>" in text[:40] or text.startswith(("{", "lambda", "func", "fn", "|")) else (
        text if len(text) < 80 else "unknown")


def _named(node: Node, *fields: str) -> Node | None:
    for field in fields:
        found = node.child_by_field_name(field)
        if found is not None:
            return found
    return None


def _py_call(node: Node, source: bytes):
    if node.type != "call":
        return None
    func, args = node.child_by_field_name("function"), node.child_by_field_name("arguments")
    if func is None or args is None:
        return None
    values = [a for a in args.named_children if a.type != "comment" and a.type != "keyword_argument"]
    if func.type == "identifier":  # `Get("/x", "Ctl@m")` constructors
        return "", _text(func, source), values
    if func.type != "attribute":
        return None
    obj, attr = func.child_by_field_name("object"), func.child_by_field_name("attribute")
    return (_text(obj, source), _text(attr, source), values) if obj is not None and attr is not None else None


def _go_call(node: Node, source: bytes):
    if node.type != "call_expression":
        return None
    func, args = node.child_by_field_name("function"), node.child_by_field_name("arguments")
    if func is None or func.type != "selector_expression" or args is None:
        return None
    obj, field = func.child_by_field_name("operand"), func.child_by_field_name("field")
    return (_text(obj, source), _text(field, source), [a for a in args.named_children if a.type != "comment"]) if obj is not None and field is not None else None


def _rust_call(node: Node, source: bytes):
    if node.type != "call_expression":
        return None
    func, args = node.child_by_field_name("function"), node.child_by_field_name("arguments")
    if func is None or args is None:
        return None
    if func.type == "scoped_identifier":  # `Router::with_path("x")`
        path, name = func.child_by_field_name("path"), func.child_by_field_name("name")
        return (_text(path, source), _text(name, source), list(args.named_children)) if path is not None and name is not None else None
    if func.type != "field_expression":
        return None
    obj, field = func.child_by_field_name("value"), func.child_by_field_name("field")
    return (_text(obj, source), _text(field, source), list(args.named_children)) if obj is not None and field is not None else None


def _java_call(node: Node, source: bytes):
    if node.type != "method_invocation":
        return None
    obj, name, args = node.child_by_field_name("object"), node.child_by_field_name("name"), node.child_by_field_name("arguments")
    if name is None or args is None:
        return None
    return (_text(obj, source) if obj is not None else "", _text(name, source), list(args.named_children))


def _cs_call(node: Node, source: bytes):
    if node.type != "invocation_expression":
        return None
    func, args = node.child_by_field_name("function"), node.child_by_field_name("arguments")
    if func is None or args is None:
        return None
    values = [a.named_children[-1] for a in args.named_children if a.type == "argument" and a.named_children]
    if func.type == "identifier":  # `Get("/x", args => ...)` inside a module constructor
        return "", _text(func, source), values
    if func.type != "member_access_expression":
        return None
    obj, name = func.child_by_field_name("expression"), func.child_by_field_name("name")
    return (_text(obj, source), _text(name, source), values) if obj is not None and name is not None else None


def _rb_call(node: Node, source: bytes):
    if node.type != "call":
        return None
    method, receiver, args = node.child_by_field_name("method"), node.child_by_field_name("receiver"), node.child_by_field_name("arguments")
    if method is None or args is None:
        return None
    return (_text(receiver, source) if receiver is not None else "", _text(method, source),
            [a for a in args.named_children if a.type != "pair"])


def _kt_call(node: Node, source: bytes):
    """Kotlin: `app.get("/x") { ... }` is a call_expression wrapping the call (callee + arguments) and the trailing lambda."""
    if node.type != "call_expression":
        return None
    parent = node.parent
    if parent is not None and parent.type == "call_expression" and parent.children and parent.children[0].id == node.id \
            and any(c.type == "annotated_lambda" for c in parent.children):
        return None  # the wrapping call (with the trailing lambda) reports this one
    first = node.children[0] if node.children else None
    lambda_node = next((c for c in node.children if c.type == "annotated_lambda"), None)
    inner = node if first is None or first.type != "call_expression" else first
    callee = inner.children[0] if inner.children else None
    args = next((c for c in inner.children if c.type == "value_arguments"), None)
    if callee is None or args is None:
        return None
    if callee.type == "navigation_expression":
        parts = [c for c in callee.children if c.type == "identifier" or c.type == "navigation_expression"]
        names = [c for c in callee.children if c.type == "identifier"]
        if len(callee.children) < 3 or not names:
            return None
        receiver = _text(callee.children[0], source)
        name = _text(callee.children[-1], source)
    elif callee.type == "identifier":
        receiver, name = "", _text(callee, source)
    else:
        return None
    values = [v.children[-1] for v in args.named_children if v.type == "value_argument" and v.children]
    if lambda_node is not None:
        values.append(lambda_node)
    return receiver, name, values


def _swift_call(node: Node, source: bytes):
    if node.type != "call_expression":
        return None
    callee = node.children[0] if node.children else None
    suffix = next((c for c in node.children if c.type == "call_suffix"), None)
    if callee is None or suffix is None:
        return None
    args = next((c for c in suffix.children if c.type == "value_arguments"), None)
    if callee.type == "navigation_expression":
        nav = next((c for c in callee.children if c.type == "navigation_suffix"), None)
        if nav is None or not callee.children:
            return None
        receiver, name = _text(callee.children[0], source), _text(nav, source).lstrip(".")
    elif callee.type == "simple_identifier":
        receiver, name = "", _text(callee, source)
    else:
        return None
    values = [v.children[-1] for v in (args.named_children if args is not None else []) if v.type == "value_argument" and v.children]
    trailing = next((c for c in suffix.children if c.type == "lambda_literal"), None)
    if trailing is not None:
        values.append(trailing)
    return receiver, name, values


_ADAPTERS.update({
    "python": (_py_call, _quoted("python"), _plain, lambda *_: None),
    "go": (_go_call, _quoted("go"), _plain, lambda *_: None),
    "rust": (_rust_call, _quoted("rust"), _plain, lambda *_: None),
    "java": (_java_call, _quoted("java"), _plain, lambda *_: None),
    "csharp": (_cs_call, _quoted("csharp"), _plain, lambda *_: None),
    "ruby": (_rb_call, _quoted("ruby"), _plain, lambda *_: None),
    "kotlin": (_kt_call, _quoted("kotlin"), _plain, lambda *_: None),
    "swift": (_swift_call, _quoted("swift"), _plain, lambda *_: None),
})


def _receiver_node(node: Node) -> Node | None:
    """The syntax node a call is made on (`a.b(...)` -> `a`), for walking a chain of calls down to its root."""
    for field in ("object", "receiver", "scope"):
        found = node.child_by_field_name(field)
        if found is not None:
            return found
    callee = node.child_by_field_name("function")
    if callee is None and node.children:
        callee = node.children[0]
        if callee.type == "call_expression" and callee.children:  # Kotlin: the wrapper holds the call and its trailing lambda
            callee = callee.children[0]
    if callee is None:
        return None
    for field in ("object", "value", "operand", "expression", "path"):
        found = callee.child_by_field_name(field)
        if found is not None:
            return found
    if callee.type == "navigation_expression" and callee.children:
        return callee.children[0]
    return None


def _chain_root(node: Node, call_of: Callable, source: bytes, link_names: set[str]) -> str | None:
    """Text of the root a chain of calls (`chain.get(..).post(..)`) hangs from, walking down through calls named in
    `link_names`; None when the chain passes through any other call."""
    current = _receiver_node(node)
    while current is not None:
        call = call_of(current, source)
        if call is None:
            return _text(current, source)
        if call[1] not in link_names:
            return _text(current, source)  # a constructor-like root, e.g. `Route::new()`; the rule's receiver regex decides
        current = _receiver_node(current)
    return None


_VERB_IN_PATH = re.compile(r"^([A-Za-z]+(?:[|,][A-Za-z]+)*)\s+(/\S*)")


def _go_group_bindings(root: Node, source: bytes, call_of: Callable, string_of: Callable, rule: Rule, pattern: re.Pattern) -> dict[str, str]:
    """Go: `api := app.Party("/api")` binds the variable `api` to a prefix (composed through earlier bindings)."""
    from aletheore.endpoints import _walk_tree

    bound: dict[str, str] = {}
    names = set(rule["group"]["names"])
    for node in _walk_tree(root):
        if node.type != "short_var_declaration":
            continue
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        if left is None or right is None or not left.named_children or not right.named_children:
            continue
        call = call_of(right.named_children[0], source)
        if call is None or call[1] not in names or not call[2]:
            continue
        if not (pattern.fullmatch(call[0]) or call[0] in bound):
            continue
        prefix = string_of(call[2][0], source)
        if prefix is None:
            continue
        base = bound.get(call[0], "")
        bound[_text(left.named_children[0], source)] = "/".join(p for p in (base.strip("/"), prefix.strip("/")) if p)
    return bound


def _decorator_name_and_path(node: Node, source: bytes) -> tuple[str, str | None]:
    """(name, first string argument or None) of a TypeScript `decorator` node: `@Get("/x")` -> ("Get", "/x"); `@Post()` -> ("Post", None)."""
    inner = next((c for c in node.children if c.type in ("call_expression", "identifier")), None)
    if inner is None:
        return "", None
    if inner.type == "identifier":
        return _text(inner, source), None
    func, args = inner.child_by_field_name("function"), inner.child_by_field_name("arguments")
    name = _text(func, source).split(".")[-1] if func is not None else ""
    first = args.named_children[0] if args is not None and args.named_children else None
    return name, _js_string(first, source) if first is not None else None


def _extract_decorators(root: Node, source: bytes, rel_path: str, rules: list[Rule]) -> list[dict]:
    """`decorators` rules (TypeScript): class decorators in `class` give a path prefix, method decorators named in `verbs` give the
    verb and the rest of the path (`@Controller("/users") class C { @Get("/:id") one() {} }`)."""
    from aletheore.endpoints import _walk_tree

    entries: list[dict] = []
    for rule in rules:
        for cls in _walk_tree(root):
            if cls.type not in ("class_declaration", "abstract_class_declaration"):
                continue
            decorators = [c for c in cls.children if c.type == "decorator"]
            if cls.parent is not None and cls.parent.type == "export_statement":
                decorators += [c for c in cls.parent.children if c.type == "decorator"]
            prefix, found_class = "", False
            for deco in decorators:
                name, path = _decorator_name_and_path(deco, source)
                if name in rule["class"]:
                    prefix, found_class = path or "", True
            if rule["class"] and not found_class:
                continue
            body = next((c for c in cls.children if c.type == "class_body"), None)
            pending: list[Node] = []
            for member in (body.children if body is not None else []):
                if member.type == "decorator":
                    pending.append(member)
                    continue
                if member.type == "method_definition":
                    name_node = member.child_by_field_name("name")
                    handler = _text(name_node, source) if name_node is not None else "unknown"
                    for deco in pending:
                        verb, path = _decorator_name_and_path(deco, source)
                        if verb in rule["verbs"]:
                            parts = [p.strip("/") for p in (prefix, path or "") if p and p.strip("/")]
                            entries.append(_entry(rule, rule["verbs"][verb], "/" + "/".join(parts), rel_path, member, handler, source))
                if member.type not in ("{", "}", "comment"):
                    pending = []
    return entries


def _extract_infix(root: Node, source: bytes, rel_path: str, rules: list[Rule]) -> list[dict]:
    """`infix` rules (Kotlin, http4k): `"/path" bind Method.GET to handler` is a route, `Method.GET to handler` a route at the
    enclosing prefix, and `"/prefix" bind routes(...)` a group whose prefix composes with the routes inside it."""
    from aletheore.endpoints import _walk_tree

    def parts(node: Node) -> tuple[Node, str, Node] | None:
        if node.type != "infix_expression" or len(node.children) != 3 or node.children[1].type != "identifier":
            return None
        return node.children[0], _text(node.children[1], source), node.children[2]

    def verb_of(node: Node, rule: Rule) -> str | None:
        if node.type != "navigation_expression" or not node.children:
            return None
        head, name = _text(node.children[0], source), _text(node.children[-1], source)
        return name.upper() if head == rule["verb_owner"] and name.upper() in rule["verbs"] else None

    entries: list[dict] = []
    for rule in rules:
        for node in _walk_tree(root):
            split = parts(node)
            if split is None or split[1] != rule["handler_op"]:
                continue
            left, _op, handler = split
            path, verb = "", verb_of(left, rule)
            inner = parts(left)
            if verb is None and inner is not None and inner[1] == rule["path_op"] and inner[0].type == "string_literal":
                text = _js_string(inner[0], source) if inner[0].type == "string" else _quoted("kotlin")(inner[0], source)
                verb = verb_of(inner[2], rule)
                path = text or ""
            if verb is None:
                continue
            prefixes: list[str] = []
            ancestor = node.parent
            while ancestor is not None:
                group = parts(ancestor)
                if group is not None and group[1] == rule["path_op"] and group[0].type == "string_literal" and group[2].type == "call_expression":
                    callee = group[2].children[0] if group[2].children else None
                    if callee is not None and _text(callee, source) == rule["group_call"]:
                        prefixes.append(_quoted("kotlin")(group[0], source) or "")
                ancestor = ancestor.parent
            segments = [p.strip("/") for p in (*reversed(prefixes), path) if p and p.strip("/")]
            label = _text(handler, source)
            entries.append(_entry(rule, verb, "/" + "/".join(segments), rel_path, node, label[:60] if len(label) < 80 else "unknown", source))
    return entries


def _extract_filesystem(source: bytes, rel_path: str, rules: list[Rule]) -> list[dict]:
    """`filesystem` rules: the file's own path is the route (Astro `src/pages/api/items.ts`, Remix `app/routes/api.users.$id.tsx`);
    the verbs come from what the file exports."""
    text = source.decode(errors="replace")
    posix = rel_path.replace("\\", "/")
    entries: list[dict] = []
    for rule in rules:
        root = rule["root"]
        at = posix.find(root)
        if at < 0 or (at > 0 and posix[at - 1] != "/"):
            continue
        inside = posix[at + len(root):]
        stem = inside
        for suffix in sorted(rule["suffixes"], key=len, reverse=True):
            if stem.endswith(suffix):
                stem = stem[: -len(suffix)]
                break
        else:
            continue
        if rule.get("no_default_export") and re.search(r"^export\s+default\b", text, re.M):
            continue
        segments = [seg for part in stem.split("/") for seg in (part.split(".") if rule.get("dots_as_slashes") else [part])]
        if segments and segments[-1] in rule.get("index_names", ["index"]):
            segments = segments[:-1]
        converted: list[str] = []
        for seg in segments:
            if rule.get("dots_as_slashes") and seg.startswith("_"):
                continue  # Remix pathless layout segment
            seg = re.sub(r"\[\.\.\.(\w+)\]", r"{\1}", seg)
            seg = re.sub(r"\[(\w+)\]", r"{\1}", seg)
            seg = "{splat}" if seg == "$" else re.sub(r"^\$(\w+)$", r"{\1}", seg)
            converted.append(seg)
        path = "/" + "/".join(converted)
        exported = set(re.findall(r"^export\s+(?:async\s+)?(?:const|let|var|function)\s+(\w+)", text, re.M))
        for name, methods in rule["methods"].items():
            if name not in exported:
                continue
            line = next((i for i, ln in enumerate(text.splitlines(), 1) if re.match(rf"export\s+(?:async\s+)?(?:const|let|var|function)\s+{name}\b", ln)), 1)
            for method in methods:
                entries.append({"method": method, "path": path, "framework": rule["framework"], "file": rel_path, "line": line,
                                "handler": name, "unresolved": False, "note": rule.get("note")})
    return entries


def _keyword_string(call_node: Node, name: str, string_of: Callable, source: bytes) -> str | None:
    """The string literal given to the keyword argument `name` of a Python call, or None."""
    args = call_node.child_by_field_name("arguments")
    for arg in (args.named_children if args is not None else []):
        if arg.type == "keyword_argument":
            key, value = arg.child_by_field_name("name"), arg.child_by_field_name("value")
            if key is not None and value is not None and _text(key, source) == name:
                return string_of(value, source)
    return None


def _flag(entry: dict, rule: Rule, source: bytes) -> dict:
    """Mark an endpoint unresolved when the file shows something that changes its real path (a base path, nesting) that the
    rule cannot follow."""
    if rule.get("note"):
        entry["note"] = rule["note"]
    hint = rule.get("unresolved_if")
    if hint is not None and re.search(hint, source):
        entry["unresolved"] = True
        entry["note"] = "this file also declares a base path or nesting the rule does not follow; the path may be incomplete"
    return entry


def _entry(rule: Rule, method: str, path: str, rel_path: str, node: Node, handler: str, source: bytes) -> dict:
    if rule.get("params") == "at":  # `@id` / `@id:[0-9]+` -> `{id}`, the form the trace mapper and the scanner use elsewhere
        path = re.sub(r"@(\w+)(?::[^/]*)?", r"{\1}", path)
    return _flag({
        "method": method, "path": path if path.startswith("/") else "/" + path, "framework": rule["framework"], "file": rel_path,
        "line": node.start_point[0] + 1, "handler": handler, "unresolved": False, "note": None,
    }, rule, source)


def _find_path_call(node: Node | None, call_of: Callable, string_of: Callable, source: bytes, path_calls: set[str]) -> str | None:
    """The path string of the first path call found walking down a receiver chain from `node` (through any calls in between)."""
    depth = 0
    while node is not None and depth < 16:
        call = call_of(node, source)
        if call is None:
            return None
        if call[1] in path_calls and call[2]:
            return string_of(call[2][0], source)
        node, depth = _receiver_node(node), depth + 1
    return None


def _nest_uses(root: Node, call_of: Callable, source: bytes, rule: Rule) -> dict[str, list[Node]]:
    """name -> nest calls that take that name as an argument (`.push(users)`, `.nest("/api", users)`, `.push(users())`)."""
    from aletheore.endpoints import _walk_tree

    spec = rule.get("nest")
    uses: dict[str, list[Node]] = {}
    if not spec:
        return uses
    for node in _walk_tree(root):
        call = call_of(node, source)
        if call is None or call[1] not in spec["calls"]:
            continue
        for arg in call[2]:
            if arg.type == "identifier":
                uses.setdefault(_text(arg, source), []).append(node)
            elif arg.type == "call_expression":
                func = arg.child_by_field_name("function")
                if func is not None and func.type == "identifier":
                    uses.setdefault(_text(func, source), []).append(node)
    return uses


def _nest_prefixes(node: Node, call_of: Callable, string_of: Callable, source: bytes, rule: Rule, path_calls: set[str],
                   uses: dict[str, list[Node]] | None = None) -> tuple[list[str], bool]:
    """(prefixes outermost first, resolved). Prefixes come from enclosing nest calls written inline (`.push(Router::with_path("v1")
    .get(h))`, `.nest("/api", Route::new()..)`) and, when the route's router is held in a `let` variable or a function that is
    nested exactly once in the same file, from that one nest call. resolved is False when a router is nested in more than one
    place or the nesting cannot be traced. `receiver_path` style: the nest call's receiver chain holds the path; `arg_path`: its
    first argument."""
    spec = rule.get("nest")
    if not spec:
        return [], True
    found: list[str] = []
    resolved = True

    def prefix_of(nest_call: Node, call: tuple, came_from: Node) -> str | None:
        if spec["style"] == "arg_path":
            return string_of(call[2][0], source) if call[2] else None
        return _find_path_call(_receiver_node(nest_call), call_of, string_of, source, path_calls)

    child, parent = node, node.parent
    while parent is not None:
        call = call_of(parent, source)
        if call is not None and call[1] in spec["calls"]:
            arguments = parent.child_by_field_name("arguments")
            if arguments is not None and arguments.start_byte <= child.start_byte and child.end_byte <= arguments.end_byte:
                # we came up through an argument of the nest call (not along its receiver chain)
                value = prefix_of(parent, call, child)
                if value and value.strip("/"):
                    found.append(value.strip("/"))
        binding = None
        if parent.type == "let_declaration":
            pattern = parent.child_by_field_name("pattern")
            binding = _text(pattern, source) if pattern is not None and pattern.type == "identifier" else None
        elif parent.type == "function_item":
            name = parent.child_by_field_name("name")
            binding = _text(name, source) if name is not None else None
        if binding is not None and uses is not None:
            sites = uses.get(binding, [])
            if len(sites) == 1:  # nested in exactly one place: continue from there
                outer_call = call_of(sites[0], source)
                value = prefix_of(sites[0], outer_call, parent) if outer_call is not None else None
                if value and value.strip("/"):
                    found.append(value.strip("/"))
                more, more_resolved = _nest_prefixes(sites[0], call_of, string_of, source, rule, path_calls, uses)
                found.extend(reversed(more))
                resolved = resolved and more_resolved
            elif len(sites) > 1:
                resolved = False
            break
        child, parent = parent, parent.parent
    return list(reversed(found)), resolved


def _chain_prefix(node: Node, call_of: Callable, string_of: Callable, source: bytes, prefix_calls: set[str]) -> tuple[str, bool]:
    """The prefix a whole call chain carries, wherever it sits in the chain, and whether it was a string literal."""
    top = node
    while top.parent is not None and top.parent.type == "field_expression" and top.parent.parent is not None \
            and top.parent.parent.type == "call_expression" and top.parent.parent.child_by_field_name("function") == top.parent:
        top = top.parent.parent
    current = top
    while current is not None:  # bounded by the chain itself: a long `.add(..)` run must not hide its `.prefix(..)`
        call = call_of(current, source)
        if call is None:
            break
        if call[1] in prefix_calls:
            value = string_of(call[2][0], source) if call[2] else None
            return (value, True) if value is not None else ("", False)
        current = _receiver_node(current)
    return "", True


def _extract_chains(root: Node, source: bytes, rel_path: str, language: str, rules: list[Rule], kind: str) -> list[dict]:
    """`chain` rules: a path call followed by verb calls on its result (`app.at("/x").get(h).post(h2)`); `pathverb` rules: a path
    call whose second argument is a chain of verb functions (`.at("/x", get(h).post(h2))`)."""
    from aletheore.endpoints import _walk_tree

    call_of, string_of, handler_of, _option_of = _ADAPTERS[language]
    entries: list[dict] = []
    for rule in rules:
        pattern = re.compile(rule["receiver"])
        verbs = rule["verbs"]
        path_calls = set(rule["path_calls"])
        uses = _nest_uses(root, call_of, source, rule)
        for node in _walk_tree(root):
            call = call_of(node, source)
            if call is None:
                continue
            receiver, name, args = call
            if kind == "chain" and name in verbs:
                current, found, depth, bare = _receiver_node(node), None, 0, False
                while current is not None and depth < 16:
                    inner = call_of(current, source)
                    if inner is None:
                        break
                    if inner[1] in path_calls and inner[2] and string_of(inner[2][0], source) is not None:
                        found = inner
                        break
                    if inner[1] in rule.get("root_calls", []) and pattern.fullmatch(inner[0]):  # `Router::new().get(h)`: no path of its own
                        found, bare = inner, True
                        break
                    current, depth = _receiver_node(current), depth + 1  # `.hoop(auth)`, other verbs: keep walking down
                if found is None or not pattern.fullmatch(found[0]):
                    continue
                handler = handler_of(args[0], source) if args else "unknown"
                own = "" if bare else (string_of(found[2][0], source) or "")
                prefixes, resolved = _nest_prefixes(node, call_of, string_of, source, rule, path_calls, uses)
                segments = [p for p in (*prefixes, own.strip("/")) if p and p.strip("/")]
                entry = _entry(rule, verbs[name], "/" + "/".join(p.strip("/") for p in segments), rel_path, node, handler, source)
                if not resolved:
                    entry["unresolved"], entry["note"] = True, "this router is nested in more than one place; its prefix cannot be told"
                entries.append(entry)
            elif kind == "verbpath" and name in path_calls and args:
                path = string_of(args[0], source)
                current, verb, depth = _receiver_node(node), None, 0
                while current is not None and depth < 8:
                    inner = call_of(current, source)
                    if inner is None:
                        break
                    if inner[1] in verbs and not inner[2] and pattern.fullmatch(inner[0]):
                        verb = inner[1]
                        break
                    current, depth = _receiver_node(current), depth + 1
                if path is not None and verb is not None:
                    entries.append(_entry(rule, verbs[verb], path, rel_path, node, "unknown", source))
            elif kind == "pathverb" and name in path_calls and len(args) >= 2:
                path = string_of(args[0], source)
                prefix_calls = set(rule.get("prefix_calls", []))
                root_text = _chain_root(node, call_of, source, path_calls | prefix_calls | set((rule.get("nest") or {}).get("calls", [])))
                if path is None or root_text is None or not pattern.fullmatch(root_text):
                    continue
                spine = args[1]
                while spine is not None and spine.type == "call_expression":  # `post(create).get(list)`
                    func = spine.child_by_field_name("function")
                    if func is None:
                        break
                    if func.type == "identifier":
                        verb, spine_next = _text(func, source), None
                    elif func.type == "field_expression":
                        field = func.child_by_field_name("field")
                        verb, spine_next = (_text(field, source) if field is not None else ""), func.child_by_field_name("value")
                    else:
                        break
                    if verb in verbs:
                        inner_args = spine.child_by_field_name("arguments")
                        handler = handler_of(inner_args.named_children[0], source) if inner_args is not None and inner_args.named_children else "unknown"
                        prefixes, resolved = _nest_prefixes(node, call_of, string_of, source, rule, path_calls, uses)
                        chain_prefix, literal = _chain_prefix(node, call_of, string_of, source, prefix_calls) if prefix_calls else ("", True)
                        full = "/" + "/".join(p.strip("/") for p in (*prefixes, chain_prefix, path) if p and p.strip("/"))
                        if rule.get("collapse_slashes"):
                            full = re.sub(r"/{2,}", "/", full)
                        entry = _entry(rule, verbs[verb], full, rel_path, node, handler, source)
                        if not resolved:
                            entry["unresolved"], entry["note"] = True, "this router is nested in more than one place; its prefix cannot be told"
                        elif not literal:
                            entry["unresolved"], entry["note"] = True, "the prefix of this route is not a string literal"
                        entries.append(entry)
                    spine = spine_next
    return entries


def applicable_rules(source: bytes, rel_path: str, language: str, rules: list[Rule] | None = None) -> list[Rule]:
    """The rules whose text gate and directory restriction this file satisfies. Empty means extract_with_rules finds
    nothing, so a caller may skip parsing the file (see endpoints.map_api_endpoints)."""
    parts = set(rel_path.replace("\\", "/").split("/")[:-1])
    return [
        r for r in (RULES if rules is None else rules)
        if r["language"] == language and any(g in source for g in r["gate"]) and (not r.get("dirs") or parts & set(r["dirs"]))
    ]


def extract_with_rules(root: Node, source: bytes, rel_path: str, language: str, rules: list[Rule] | None = None) -> list[dict]:
    """Endpoints every applicable rule finds in one parsed file."""
    from aletheore.endpoints import _walk_tree  # imported here: endpoints imports this module

    call_of, string_of, handler_of, option_of = _ADAPTERS[language]
    active = applicable_rules(source, rel_path, language, rules)
    keypair_rules = [r for r in active if r.get("kind") == "keypair"]
    classpath_rules = [r for r in active if r.get("kind") == "classpaths"]
    infix_rules = [r for r in active if r.get("kind") == "infix"]
    decorator_rules = [r for r in active if r.get("kind") == "decorators"]
    filesystem_rules = [r for r in active if r.get("kind") == "filesystem"]
    chain_rules = [r for r in active if r.get("kind") == "chain"]
    pathverb_rules = [r for r in active if r.get("kind") == "pathverb"]
    verbpath_rules = [r for r in active if r.get("kind") == "verbpath"]
    active = [r for r in active if r.get("kind", "call") == "call"]
    pre: list[dict] = _extract_keypairs(root, source, rel_path, language, keypair_rules) if keypair_rules else []
    if classpath_rules:
        pre += _extract_classpaths(root, source, rel_path, classpath_rules)
    if infix_rules:
        pre += _extract_infix(root, source, rel_path, infix_rules)
    if decorator_rules:
        pre += _extract_decorators(root, source, rel_path, decorator_rules)
    if filesystem_rules:
        pre += _extract_filesystem(source, rel_path, filesystem_rules)
    if chain_rules:
        pre += _extract_chains(root, source, rel_path, language, chain_rules, "chain")
    if pathverb_rules:
        pre += _extract_chains(root, source, rel_path, language, pathverb_rules, "pathverb")
    if verbpath_rules:
        pre += _extract_chains(root, source, rel_path, language, verbpath_rules, "verbpath")
    if not active:
        return pre
    compiled = [(r, re.compile(r["receiver"])) for r in active]
    bindings = {
        id(r): _go_group_bindings(root, source, call_of, string_of, r, p)
        for r, p in compiled if language == "go" and r.get("group") and r["group"].get("bind")
    }
    receiver_prefixes: dict[int, dict[str, str]] = {}
    for rule, pattern in compiled:
        spec = rule.get("receiver_prefix")
        if not spec:
            continue
        found: dict[str, str] = {}
        for node in _walk_tree(root):
            call = call_of(node, source)
            if call is not None and call[1] == spec["set_by"] and call[2] and pattern.fullmatch(call[0]):
                value = string_of(call[2][0], source)
                if value is not None:
                    found[call[0]] = value
        receiver_prefixes[id(rule)] = found
    entries: list[dict] = list(pre)
    for node in _walk_tree(root):
        call = call_of(node, source)
        if call is None:
            continue
        receiver, name, args = call
        for rule, pattern in compiled:
            if name not in rule["verbs"] or not args:
                continue
            bound = bindings.get(id(rule), {})
            root_text = receiver
            if rule.get("chained") and not pattern.fullmatch(receiver):
                links = set(rule["verbs"]) | set((rule.get("group") or {}).get("names", []))
                root_text = _chain_root(node, call_of, source, links) or receiver
            if not (pattern.fullmatch(root_text) or receiver in bound):
                continue
            path = string_of(args[0], source)
            if path is None:
                if rule.get("pathless") and len(args) == 1:  # `chain.get(ctx -> ..)`: the route answers at the current prefix
                    path = ""
                else:
                    continue
            methods: list[str] = []
            if rule.get("verb_in_path"):
                match = _VERB_IN_PATH.match(path)
                if match:
                    methods, path = [v.upper() for v in re.split(r"[|,]", match.group(1))], match.group(2)
                elif rule.get("bare_any") and path.startswith("/"):
                    methods = ["ANY"]
            else:
                methods = [rule["verbs"][name]]
            if not methods or (rule.get("slash") and path and not path.startswith("/")):
                continue
            prefixes: list[str] = []
            unknown_prefix = False
            if receiver in bound and bound[receiver]:
                prefixes.append(bound[receiver])
            own_prefix = receiver_prefixes.get(id(rule), {}).get(receiver)
            if own_prefix and own_prefix.strip("/"):
                prefixes.append(own_prefix.strip("/"))
            parent = node.parent
            while parent is not None:
                outer = call_of(parent, source)
                group = rule.get("group")
                if outer is not None and group and pattern.fullmatch(outer[0]) and outer[1] in group["names"] and outer[2]:
                    spec = group["prefix"]
                    if "keyword" in spec:  # Python: `Route.group([...], prefix="/api")`
                        prefix = _keyword_string(parent, spec["keyword"], string_of, source)
                    elif "arg" in spec:
                        prefix = string_of(outer[2][0], source)
                    else:
                        prefix = option_of(outer[2][0], spec["option"], source)
                    if language == "php" and prefix is None and "keyword" not in spec:
                        unknown_prefix = unknown_prefix or _php_built_string(outer[2][0], source, spec.get("option"))
                    if prefix and prefix.strip("/"):
                        prefixes.append(prefix.strip("/"))
                parent = parent.parent
            segments = [*reversed(prefixes), path.strip("/")]
            full = "/" + "/".join(p.strip("/") for p in segments if p and p.strip("/"))
            handler = handler_of(args[rule["handler"]], source) if len(args) > rule["handler"] else "unknown"
            for method in methods:  # the line is the path argument's own, not where a chained expression begins
                entry = _entry(rule, method, full, rel_path, args[0], handler, source)
                if unknown_prefix:
                    entry["unresolved"], entry["note"] = True, "a group prefix is built at run time; the path is incomplete"
                entries.append(entry)
    return entries
