"""Framework coverage from quickstart-style snippets.

`COVERED` frameworks were found by the scanner's own extractors before the rule engine had any rule for them: they are pinned here so a
change cannot lose them. `RULED` frameworks found nothing before; each now has a rule in `route_rules.RULES`. The snippets follow each
framework's documentation and were written by us, not taken from a real repository, so this proves the rule reads the documented shape,
not that real applications are covered.
"""
import json

import pytest

from aletheore.endpoints import map_api_endpoints

SNIPPETS = {
    'polka': ('app.js', "const polka = require('polka');\nconst app = polka();\napp.get('/users/:id', (req, res) => res.end('x'));\napp.post('/users', (req, res) => res.end('y'));\n", [('GET', '/users/:id'), ('POST', '/users')]),
    'h3': ('server.ts', "import { createApp, createRouter, defineEventHandler } from 'h3';\nconst router = createRouter();\nrouter.get('/hello', defineEventHandler(() => 'hi'));\nrouter.post('/items', defineEventHandler(() => 'p'));\n", [('GET', '/hello'), ('POST', '/items')]),
    'hyperexpress': ('s.js', "const HyperExpress = require('hyper-express');\nconst server = new HyperExpress.Server();\nserver.get('/x', (req, res) => res.send('a'));\nserver.post('/y', (req, res) => res.send('b'));\n", [('GET', '/x'), ('POST', '/y')]),
    'sails': ('config/routes.js', "module.exports.routes = {\n  'GET /users': 'UserController.find',\n  'POST /users/login': { action: 'user/login' },\n  '/': { view: 'pages/home' },\n};\n", [('GET', '/users'), ('POST', '/users/login')]),
    'elysia': ('index.ts', "import { Elysia } from 'elysia';\nnew Elysia().get('/', () => 'hi').post('/items', () => 'p').listen(3000);\n", [('GET', '/'), ('POST', '/items')]),
    'fasthttp': ('main.go', 'package main\nimport ("github.com/fasthttp/router"; "github.com/valyala/fasthttp")\nfunc main() {\n\tr := router.New()\n\tr.GET("/", index)\n\tr.POST("/items/{id}", item)\n}\n', [('GET', '/'), ('POST', '/items/{id}')]),
    'iris': ('main.go', 'package main\nimport "github.com/kataras/iris/v12"\nfunc main() {\n\tapp := iris.New()\n\tapp.Get("/ping", ping)\n\tapi := app.Party("/api")\n\tapi.Post("/items", create)\n}\n', [('GET', '/ping'), ('POST', '/api/items')]),
    'spark': ('Main.java', 'import static spark.Spark.*;\npublic class Main { public static void main(String[] a) {\n  get("/hello", (req, res) -> "x");\n  post("/items", (req, res) -> "y");\n  path("/api", () -> { get("/v", (req, res) -> "v"); });\n} }\n', [('GET', '/hello'), ('POST', '/items'), ('GET', '/api/v')]),
    'vertx': ('Verticle.java', 'import io.vertx.ext.web.Router;\npublic class V { void start(io.vertx.core.Vertx vertx) {\n  Router router = Router.router(vertx);\n  router.get("/products/:id").handler(ctx -> ctx.end("x"));\n  router.post("/products").handler(ctx -> ctx.end("y"));\n} }\n', [('GET', '/products/:id'), ('POST', '/products')]),
    'jooby': ('App.java', 'import io.jooby.Jooby;\npublic class App extends Jooby { {\n  get("/", ctx -> "hi");\n  post("/items", ctx -> "p");\n} }\n', [('GET', '/'), ('POST', '/items')]),
    'ratpack': ('R.java', 'import ratpack.server.RatpackServer;\npublic class R { public static void main(String[] a) throws Exception {\n  RatpackServer.start(s -> s.handlers(chain -> chain.get("hello", ctx -> ctx.render("x")).post("items", ctx -> ctx.render("y"))));\n} }\n', [('GET', '/hello'), ('POST', '/items')]),
    'helidon': ('S.java', 'import io.helidon.webserver.http.HttpRouting;\npublic class S { void routing(HttpRouting.Builder rules) {\n  rules.get("/greet", (req, res) -> res.send("x"));\n  rules.post("/greet/{name}", (req, res) -> res.send("y"));\n} }\n', [('GET', '/greet'), ('POST', '/greet/{name}')]),
    'nancy': ('M.cs', 'using Nancy;\npublic class M : NancyModule { public M() {\n  Get("/hello", args => "x");\n  Post("/items/{id}", args => "y");\n} }\n', [('GET', '/hello'), ('POST', '/items/{id}')]),
    'hanami': ('config/routes.rb', 'module Bookshelf\n  class Routes < Hanami::Routes\n    root to: "home.index"\n    get "/books", to: "books.index"\n    post "/books", to: "books.create"\n  end\nend\n', [('GET', '/books'), ('POST', '/books')]),
    'tide': ('main.rs', 'use tide::Request;\n#[async_std::main]\nasync fn main() {\n    let mut app = tide::new();\n    app.at("/orders/shoes").post(order_shoes);\n    app.at("/items/:id").get(item).delete(remove);\n}\n', [('POST', '/orders/shoes'), ('GET', '/items/:id'), ('DELETE', '/items/:id')]),
    'salvo': ('main.rs', 'use salvo::prelude::*;\n#[tokio::main]\nasync fn main() {\n    let router = Router::with_path("hello").get(hello);\n    let router2 = Router::with_path("users/<id>").post(create);\n}\n', [('GET', '/hello'), ('POST', '/users/<id>')]),
    'poem': ('main.rs', 'use poem::{get, post, Route};\nfn app() { let app = Route::new().at("/hello/:name", get(hello)).at("/items", post(create).get(list)); }\n', [('GET', '/hello/:name'), ('POST', '/items'), ('GET', '/items')]),
    'flight': ('index.php', "<?php\nrequire 'flight/Flight.php';\nFlight::route('/', function(){ echo 'hi'; });\nFlight::route('GET /users/@id', function($id){});\nFlight::route('POST /users', function(){});\n", [('GET', '/users/{id}'), ('POST', '/users')]),
    'fatfree': ('index.php', "<?php\n$f3 = Base::instance();\n$f3->route('GET /brew', 'Brew->get');\n$f3->route('POST /brew/@count', function($f3){});\n", [('GET', '/brew'), ('POST', '/brew/{count}')]),
    'phalcon': ('index.php', "<?php\nuse Phalcon\\Mvc\\Micro;\n$app = new Micro();\n$app->get('/api/robots', function () {});\n$app->post('/api/robots', function () {});\n", [('GET', '/api/robots'), ('POST', '/api/robots')]),
    'hummingbird': ('App.swift', 'import Hummingbird\nfunc build() {\n    let router = Router()\n    router.get("hello") { _, _ in "Hello" }\n    router.post("items") { request, _ in "x" }\n}\n', [('GET', '/hello'), ('POST', '/items')]),
    'kitura': ('main.swift', 'import Kitura\nlet router = Router()\nrouter.get("/hello") { request, response, next in response.send("x"); next() }\nrouter.post("/items") { request, response, next in next() }\n', [('GET', '/hello'), ('POST', '/items')]),
    'vertx_kotlin': ('V.kt', 'import io.vertx.ext.web.Router\nfun f(vertx: io.vertx.core.Vertx) {\n  val router = Router.router(vertx)\n  router.get("/products/:id").handler { ctx -> ctx.end("x") }\n}\n', [('GET', '/products/:id')]),
    'robyn': ('app.py', 'from robyn import Robyn\napp = Robyn(__file__)\n@app.get("/")\nasync def index(request):\n    return "x"\n@app.post("/items")\nasync def create(request):\n    return "y"\n', [('GET', '/'), ('POST', '/items')]),
    'hug': ('api.py', 'import hug\n@hug.get("/happy_birthday")\ndef happy(name):\n    return name\n@hug.post("/items")\ndef make():\n    return 1\n', [('GET', '/happy_birthday'), ('POST', '/items')]),
    'bottle': ('app.py', 'from bottle import route, run, post\n@route("/hello/<name>")\ndef hello(name):\n    return name\n@post("/items")\ndef items():\n    return 1\n', [('GET', '/hello/<name>'), ('POST', '/items')]),
    'loco': ('src/controllers/posts.rs', 'use loco_rs::prelude::*;\npub fn routes() -> Routes {\n    Routes::new()\n        .prefix("api/posts")\n        .add("/", get(list).post(add))\n        .add("/{id}", get(get_one).delete(remove))\n}\n', [('GET', '/api/posts'), ('POST', '/api/posts'), ('GET', '/api/posts/{id}'), ('DELETE', '/api/posts/{id}')]),
    'revel': ('conf/routes', '# Routes\nGET     /                     App.Index\nGET     /hotels/:id           Hotels.Show\nPOST    /hotels               Hotels.Save\n*       /:controller/:action  :controller.:action\n', [('GET', '/'), ('GET', '/hotels/:id'), ('POST', '/hotels')]),
}
RULED = ['fatfree', 'flight', 'helidon', 'iris', 'jooby', 'loco', 'nancy', 'phalcon', 'poem', 'ratpack', 'revel', 'sails', 'salvo', 'spark', 'tide', 'vertx', 'vertx_kotlin']
COVERED = sorted(set(SNIPPETS) - set(RULED))


def _scan(tmp_path, name):
    rel, content, _ = SNIPPETS[name]
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return map_api_endpoints(tmp_path)["endpoints"]


@pytest.mark.parametrize("name", sorted(SNIPPETS))
def test_every_documented_route_is_found(tmp_path, name):
    got = {(e["method"], e["path"]) for e in _scan(tmp_path, name)}
    want = {(m, p) for m, p in SNIPPETS[name][2]}
    if name == "revel":  # the shared routes-file reader writes parameters as {id}
        want = {(m, p.replace(":id", "{id}")) for m, p in want}
    assert want <= got, (name, sorted(want - got))


def test_revel_routes_are_labelled_revel_not_play(tmp_path):
    (tmp_path / "conf").mkdir()
    (tmp_path / "conf" / "app.conf").write_text("app.name = x\n")
    (tmp_path / "conf" / "routes").write_text("GET /hotels Hotels.Index\n")
    assert {e["framework"] for e in map_api_endpoints(tmp_path)["endpoints"]} == {"revel"}


def test_a_nancy_module_with_a_base_path_is_flagged_not_trusted(tmp_path):
    (tmp_path / "M.cs").write_text('using Nancy;\npublic class M : NancyModule { public M() : base("/api") { Get("/x", a => 1); } }\n')
    (entry,) = map_api_endpoints(tmp_path)["endpoints"]
    assert entry["unresolved"] is True and entry["note"]


def test_salvo_inline_nested_routers_compose_and_are_not_flagged(tmp_path):
    (tmp_path / "main.rs").write_text('use salvo::prelude::*;\nfn r() { Router::with_path("api").push(Router::with_path("x").get(h)); }\n')
    eps = map_api_endpoints(tmp_path)["endpoints"]
    assert [(e["path"], e["unresolved"]) for e in eps] == [("/api/x", False)]


def test_iris_party_variables_compose_and_nest(tmp_path):
    (tmp_path / "main.go").write_text(
        'package main\nimport "github.com/kataras/iris/v12"\nfunc main() {\n\tapp := iris.New()\n\tapi := app.Party("/api")\n'
        '\tv1 := api.Party("/v1")\n\tv1.Get("/users", h)\n\tapp.Get("/health", h)\n}\n')
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [("GET", "/api/v1/users"), ("GET", "/health")]


def test_a_flight_route_with_several_verbs_lists_each(tmp_path):
    (tmp_path / "i.php").write_text("<?php\nFlight::route('GET|POST /form', function(){});\n")
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [("GET", "/form"), ("POST", "/form")]


def test_other_receivers_are_not_read_as_routes(tmp_path):
    (tmp_path / "S.java").write_text('import static spark.Spark.*;\nclass S { void f() { cache.get("/k", d); get("/real", (q, r) -> 1); } }\n')
    assert [(e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]] == [("GET", "/real")]


def test_ratpack_pathless_get_is_a_route_at_the_current_prefix(tmp_path):
    (tmp_path / "R.java").write_text(
        'import ratpack.server.RatpackServer;\nclass R { void f() throws Exception {\n'
        '  RatpackServer.start(s -> s.handlers(chain -> chain.prefix("api", c -> c.get(ctx -> ctx.render("x"))).get(PATH, h).get("a", h)));\n} }\n')
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [("GET", "/a"), ("GET", "/api")]


def test_sails_keys_in_any_case_and_bare_paths(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "routes.js").write_text(
        "module.exports.routes = {\n  'get /login': 'Auth.login',\n  'POST /users': 'User.create',\n  '/todos': 'Main.todos',\n  'r|^/x(\\\\d+)|': 'X.y',\n};\n")
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "sails") == [
        ("ANY", "/todos"), ("GET", "/login"), ("POST", "/users")]


def test_phalcon_collection_prefixes_apply_to_their_own_variable_only(tmp_path):
    (tmp_path / "i.php").write_text(
        "<?php\nuse Phalcon\\Mvc\\Micro\\Collection;\n$users = new Collection();\n$users->setHandler('U', true);\n$users->setPrefix('/users');\n"
        "$users->get('/{id}', 'show');\n$users->post('/', 'make');\n$other = new Collection();\n$other->get('/health', 'h');\n")
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [("GET", "/health"), ("GET", "/users/{id}"), ("POST", "/users")]


# ---- second batch (same protocol) ----
SNIPPETS2 = {
    'plug': ('router.ex', 'defmodule MyRouter do\n  use Plug.Router\n  plug :match\n  plug :dispatch\n  get "/hello" do\n    send_resp(conn, 200, "world")\n  end\n  post "/items/:id" do\n    send_resp(conn, 201, "ok")\n  end\n  match _ do\n    send_resp(conn, 404, "oops")\n  end\nend\n', [('GET', '/hello'), ('POST', '/items/:id')]),
    'spring_functional': ('Routes.java', 'import org.springframework.web.servlet.function.RouterFunctions;\nclass Routes { Object r() { return RouterFunctions.route().GET("/person/{id}", h::get).POST("/person", h::create).build(); } }\n', [('GET', '/person/{id}'), ('POST', '/person')]),
    'fastendpoints': ('E.cs', 'using FastEndpoints;\npublic class MyEndpoint : EndpointWithoutRequest {\n  public override void Configure() {\n    Get("/hello/world");\n    AllowAnonymous();\n  }\n}\npublic class P : Endpoint<R> { public override void Configure() { Post("/items"); } }\n', [('GET', '/hello/world'), ('POST', '/items')]),
    'gotham': ('main.rs', 'use gotham::router::builder::*;\nfn router() -> Router {\n    build_simple_router(|route| {\n        route.get("/products").to(index);\n        route.post("/products/:id").to(create);\n    })\n}\n', [('GET', '/products'), ('POST', '/products/:id')]),
    'iron': ('main.rs', 'extern crate router;\nuse router::Router;\nfn main() {\n    let mut router = Router::new();\n    router.get("/", handler, "index");\n    router.post("/set", set_handler, "set");\n}\n', [('GET', '/'), ('POST', '/set')]),
    'leaf': ('index.php', "<?php\nrequire __DIR__ . '/vendor/autoload.php';\napp()->get('/', function () { echo 'x'; });\napp()->post('/users', function () {});\n", [('GET', '/'), ('POST', '/users')]),
    'masonite': ('routes/web.py', 'from masonite.routes import Route\nROUTES = [\n    Route.get("/", "WelcomeController@show"),\n    Route.post("/login", "AuthController@store"),\n]\n', [('GET', '/'), ('POST', '/login')]),
    'beego': ('main.go', 'package main\nimport beego "github.com/beego/beego/v2/server/web"\nfunc main() {\n\tbeego.Get("/", func(ctx *context.Context) {})\n\tbeego.Post("/items", create)\n}\n', [('GET', '/'), ('POST', '/items')]),
    'astro': ('src/pages/api/items.ts', 'import type { APIRoute } from "astro";\nexport const GET: APIRoute = async () => new Response("x");\nexport const POST: APIRoute = async () => new Response("y");\n', [('GET', '/api/items'), ('POST', '/api/items')]),
    'remix': ('app/routes/api.users.$id.tsx', 'import { json } from "@remix-run/node";\nexport async function loader() { return json({}); }\nexport async function action() { return json({}); }\n', [('GET', '/api/users/:id'), ('POST', '/api/users/:id')]),
    'loopback': ('src/controllers/p.controller.ts', 'import {get, post} from "@loopback/rest";\nexport class PingController {\n  @get("/ping")\n  ping() { return 1; }\n  @post("/items")\n  make() { return 2; }\n}\n', [('GET', '/ping'), ('POST', '/items')]),
    'routing_controllers': ('src/UserController.ts', 'import {JsonController, Get, Post} from "routing-controllers";\n@JsonController("/users")\nexport class UserController {\n  @Get("/:id")\n  one() { return 1; }\n  @Post("/")\n  make() { return 2; }\n}\n', [('GET', '/users/:id'), ('POST', '/users/')]),
    'tsoa': ('src/c.ts', 'import { Controller, Get, Post, Route } from "tsoa";\n@Route("users")\nexport class UsersController extends Controller {\n  @Get("{userId}")\n  public async get() { return 1; }\n  @Post()\n  public async create() { return 2; }\n}\n', [('GET', '/users/{userId}'), ('POST', '/users')]),
}
COVERED2 = {"restify"}


@pytest.mark.parametrize("name", sorted(SNIPPETS2))
def test_second_batch_every_documented_route_is_found(tmp_path, name):
    rel, content, expected = SNIPPETS2[name]
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    got = {(e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]}
    want = {(m, p) for m, p in expected}
    if name == "routing_controllers":
        want = {("GET", "/users/:id"), ("POST", "/users")}  # the trailing slash of `@Post("/")` is not part of the path
    if name == "tsoa":
        want = {("GET", "/users/{userId}"), ("POST", "/users")}
    if name == "remix":
        want = {(m, "/api/users/{id}") for m in ("GET", "POST", "PUT", "PATCH", "DELETE")}
    assert want <= got, (name, sorted(want - got))


def test_remix_pages_with_a_default_export_are_not_api_routes(tmp_path):
    (tmp_path / "app" / "routes").mkdir(parents=True)
    (tmp_path / "app" / "routes" / "dashboard.tsx").write_text(
        'import { json } from "@remix-run/node";\nexport async function loader() { return json({}); }\nexport default function Page() { return null; }\n')
    assert map_api_endpoints(tmp_path)["endpoints"] == []


def test_astro_files_outside_src_pages_are_not_endpoints(tmp_path):
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "util.ts").write_text('export const GET = 1;\n')
    assert map_api_endpoints(tmp_path)["endpoints"] == []


def test_http4k_nested_binds_compose_prefixes(tmp_path):
    (tmp_path / "R.kt").write_text("""import org.http4k.routing.bind
import org.http4k.routing.routes
import org.http4k.core.Method
val app = routes(
    "/healthcheck" bind Method.GET to { 1 },
    "/api/users" bind routes(
        "/login" bind Method.POST to login(),
        "/" bind routes(Method.POST to register(), Method.PUT to update())
    )
)
""")
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert got == [("GET", "/healthcheck"), ("POST", "/api/users"), ("POST", "/api/users/login"), ("PUT", "/api/users")]


def test_masonite_older_route_groups_and_at_parameters(tmp_path):
    (tmp_path / "web.py").write_text("""from masonite.routes import RouteGroup, Get, Post
ROUTES = [
    RouteGroup([
        Get('/articles/@slug', 'A@show'),
        RouteGroup([Post('', 'C@make'), Get('follow', 'C@f')], prefix='/comments'),
    ], prefix='/api'),
]
""")
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [
        ("GET", "/api/articles/{slug}"), ("GET", "/api/comments/follow"), ("POST", "/api/comments")]


def test_plug_router_verbs_and_match_via(tmp_path):
    (tmp_path / "r.ex").write_text('defmodule R do\n  use Plug.Router\n  get "/a" do\n    1\n  end\n  # post "/no" do\n  match "/m", via: [:get, :put] do\n    2\n  end\n  match _ do\n    3\n  end\nend\n')
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [("GET", "/a"), ("GET", "/m"), ("PUT", "/m")]


def test_routing_controllers_routes_are_listed_once_under_their_own_label(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"routing-controllers": "^0.10"}}')
    (tmp_path / "C.ts").write_text(
        'import {Controller, Get} from "routing-controllers";\n@Controller("/users")\nexport class C {\n  @Get("/:id")\n  one() { return 1; }\n}\n')
    eps = map_api_endpoints(tmp_path)["endpoints"]
    assert [(e["framework"], e["method"], e["path"]) for e in eps] == [("routing-controllers", "GET", "/users/:id")]


def test_spring_predicate_routes_and_fastendpoints_without_the_namespace_text(tmp_path):
    (tmp_path / "S.java").write_text(
        'import static org.springframework.web.reactive.function.server.RequestPredicates.*;\nclass S { Object r() { return route(GET("/string"), h::s); } }\n')
    (tmp_path / "E.cs").write_text('public class E : Endpoint<Req, Res> { public override void Configure() { Get("/x/{id}"); } }\n')
    assert sorted((e["framework"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [("fastendpoints", "/x/{id}"), ("spring_functional", "/string")]


def test_a_chained_route_reports_its_own_line_not_the_start_of_the_chain(tmp_path):
    (tmp_path / "R.java").write_text(
        'import org.springframework.web.servlet.function.RouterFunctions;\nclass R { Object r() { return RouterFunctions.route()\n'
        '    .GET("/a", h::a)\n    .POST("/b", h::b)\n    .build(); } }\n')
    assert sorted((e["path"], e["line"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [("/a", 3), ("/b", 4)]


def test_http4s_dsl_routes_with_variables_and_extractors(tmp_path):
    (tmp_path / "Routes.scala").write_text('''import org.http4s.dsl.io._
object R {
  val routes = HttpRoutes.of[IO] {
    case GET -> Root / "tags" => Ok()
    case req @ POST -> Root / "users" / "login" => Ok()
    case GET -> Root / "profiles" / username => Ok()
    case DELETE -> Root / "articles" / LongVar(id) / "comments" => Ok()
    case GET -> Root => Ok()
  }
}
''')
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert got == [("DELETE", "/articles/{id}/comments"), ("GET", "/"), ("GET", "/profiles/{username}"), ("GET", "/tags"), ("POST", "/users/login")]
    assert all(e["framework"] == "http4s" and e["note"] for e in map_api_endpoints(tmp_path)["endpoints"])


def test_play_sird_routes_with_path_variables_and_queries(tmp_path):
    (tmp_path / "Router.scala").write_text('''import play.api.routing.sird._
class R { val r = Router.from {
  case GET(p"/articles" ? q_o"limit=${long(l)}") => a
  case GET(p"/articles/$slug") => b
  case POST(p"/articles/$slug/comments") => c
  case DELETE(p"/articles/$slug/comments/${long(id)}") => d
} }
''')
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert got == [("DELETE", "/articles/{slug}/comments/{}"), ("GET", "/articles"), ("GET", "/articles/{slug}"), ("POST", "/articles/{slug}/comments")]


def test_a_scala_file_without_either_router_is_ignored(tmp_path):
    (tmp_path / "X.scala").write_text('object X { def f(x: Any) = x match { case GET -> Root / "a" => 1 } }\n')
    assert map_api_endpoints(tmp_path)["endpoints"] == []


def test_fatfree_ini_routes_and_maps(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "routes.ini").write_text("""[globals]
DEBUG=3
[routes]
GET /=Home->index
GET|POST /users/@id=Users->show, 3600
GET @blog: /blog/@slug:[a-z]+=Blog->read ; comment
; GET /commented=No->no
[maps]
/api/items/@id=ItemsRest
""")
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert got == [("ANY", "/api/items/{id}"), ("GET", "/"), ("GET", "/blog/{slug}"), ("GET", "/users/{id}"), ("POST", "/users/{id}")]


def test_an_ini_file_without_route_sections_is_ignored(tmp_path):
    (tmp_path / "config.ini").write_text("[database]\nGET /x=y\n")
    assert map_api_endpoints(tmp_path)["endpoints"] == []


def test_salvo_inline_push_nesting_composes_and_hoop_is_crossed(tmp_path):
    (tmp_path / "main.rs").write_text('''use salvo::prelude::*;
fn router() -> Router {
    Router::new()
        .push(Router::with_path("api").hoop(auth).push(Router::with_path("users/<id>").hoop(log).get(show).delete(remove)))
        .push(Router::new().get(home))
}
''')
    eps = map_api_endpoints(tmp_path)["endpoints"]
    assert sorted((e["method"], e["path"]) for e in eps) == [("DELETE", "/api/users/<id>"), ("GET", "/"), ("GET", "/api/users/<id>")]
    assert not any(e["unresolved"] for e in eps)


def test_salvo_a_router_held_in_a_variable_or_function_is_followed_when_nested_once(tmp_path):
    (tmp_path / "main.rs").write_text('''use salvo::prelude::*;
fn users() -> Router { Router::with_path("users").get(list) }
fn r() -> Router {
    let items = Router::with_path("items").post(make);
    Router::with_path("api").push(items).push(users())
}
''')
    eps = map_api_endpoints(tmp_path)["endpoints"]
    assert sorted((e["method"], e["path"]) for e in eps) == [("GET", "/api/users"), ("POST", "/api/items")]
    assert not any(e["unresolved"] for e in eps)


def test_salvo_a_router_nested_in_two_places_is_flagged(tmp_path):
    (tmp_path / "main.rs").write_text('''use salvo::prelude::*;
fn r() -> Router {
    let shared = Router::with_path("shared").get(h);
    Router::new().push(Router::with_path("a").push(shared)).push(Router::with_path("b").push(shared))
}
''')
    assert all(e["unresolved"] for e in map_api_endpoints(tmp_path)["endpoints"])


def test_poem_a_route_held_in_a_variable_is_followed_when_nested_once(tmp_path):
    (tmp_path / "main.rs").write_text('''use poem::{get, Route};
fn app() -> Route {
    let users = Route::new().at("/list", get(list));
    Route::new().nest("/users", users)
}
''')
    eps = map_api_endpoints(tmp_path)["endpoints"]
    assert [(e["method"], e["path"], e["unresolved"]) for e in eps] == [("GET", "/users/list", False)]


def _loco_routes(tmp_path, body):
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "c.rs").write_text("use loco_rs::prelude::*;\n" + body)
    endpoints = map_api_endpoints(tmp_path)["endpoints"]
    assert {e["framework"] for e in endpoints} <= {"loco"}
    return sorted(((e["method"], e["path"], e["unresolved"]) for e in endpoints), key=str)


def test_loco_prefix_comes_from_prefix_or_at_wherever_it_sits_in_the_chain(tmp_path):
    routes = _loco_routes(tmp_path, """
pub fn a() -> Routes { Routes::at("status").add("/_ping", get(ping)) }
pub fn b() -> Routes { Routes::new().add("/x", get(x).put(y)).prefix("/late/") }
pub fn c() -> Routes { Routes::new().add("/bare", post(z)) }
""")
    assert routes == [("GET", "/late/x", False), ("GET", "/status/_ping", False), ("POST", "/bare", False), ("PUT", "/late/x", False)]


def test_loco_joins_the_pieces_of_a_path_the_way_the_framework_does(tmp_path):
    # app_routes.rs: prefix and path are joined with "/", each run of slashes becomes one, and a trailing slash goes; `trace` is a verb
    routes = _loco_routes(tmp_path, """
pub fn a() -> Routes {
    Routes::new()
        .prefix("/normalizer")
        .add("no-slash", get(x))
        .add("//loco///rs//", delete(x))
        .add("multiple-end/////", trace(x))
}
""")
    assert routes == [("DELETE", "/normalizer/loco/rs", False), ("GET", "/normalizer/no-slash", False), ("TRACE", "/normalizer/multiple-end", False)]


def test_loco_prefix_that_is_not_a_literal_leaves_the_routes_unresolved(tmp_path):
    routes = _loco_routes(tmp_path, """
pub fn a(p: &str) -> Routes { Routes::new().prefix(p).add("/y", get(y)) }
pub fn b() -> Routes { Routes::new().prefix(PREFIX).add(&format!("/{}", 1), get(y)).add("/z", get(z)) }
""")
    assert routes == [("GET", "/y", True), ("GET", "/z", True)]  # the `format!` path is not a string literal: not listed


def test_loco_routes_mounted_with_a_prefix_of_their_own_are_flagged(tmp_path):
    routes = _loco_routes(tmp_path, """
fn routes(_ctx: &AppContext) -> AppRoutes {
    AppRoutes::with_default_routes().prefix("v1").add_route(Routes::new().add("/x", get(x)))
}
""")
    assert routes == [("GET", "/x", True)]


def test_loco_prefix_is_applied_to_every_route_of_a_long_chain(tmp_path):
    adds = "".join(f'        .add("/r{i}", get(h{i}))\n' for i in range(40))
    routes = _loco_routes(tmp_path, 'pub fn a() -> Routes {\n    Routes::new()\n        .prefix("/api")\n' + adds + "}\n")
    assert routes == sorted((("GET", f"/api/r{i}", False) for i in range(40)), key=str)


def test_loco_app_prefix_after_add_route_flags_the_routes_of_the_same_file(tmp_path):
    routes = _loco_routes(tmp_path, """
fn routes() -> AppRoutes {
    AppRoutes::with_default_routes().add_route(Routes::new().add("/x", get(x))).prefix("/api")
}
""")
    assert routes == [("GET", "/x", True)]


def test_loco_app_prefix_in_another_file_flags_the_controllers_of_the_crate(tmp_path):
    (tmp_path / "Cargo.toml").write_text("[package]\nname = 'app'\n")
    (tmp_path / "src" / "controllers").mkdir(parents=True)
    (tmp_path / "src" / "app.rs").write_text("use loco_rs::prelude::*;\nfn routes() -> AppRoutes {\n    AppRoutes::with_default_routes()\n        .add_route(c::routes())\n        .prefix(\"/api\")\n}\n")
    (tmp_path / "src" / "controllers" / "c.rs").write_text('use loco_rs::prelude::*;\npub fn routes() -> Routes { Routes::new().prefix("c").add("/", get(l)) }\n')
    other = tmp_path / "other"
    (other / "src").mkdir(parents=True)
    (other / "Cargo.toml").write_text("[package]\nname = 'o'\n")
    (other / "src" / "d.rs").write_text('use loco_rs::prelude::*;\npub fn routes() -> Routes { Routes::new().add("/y", get(l)) }\n')
    eps = map_api_endpoints(tmp_path)["endpoints"]
    assert sorted((e["path"], e["unresolved"]) for e in eps) == [("/c", True), ("/y", False)]


def test_routes_named_routes_without_loco_are_not_read(tmp_path):
    (tmp_path / "r.rs").write_text('fn f() { Routes::new().add("/x", get(x)); }\n')
    assert map_api_endpoints(tmp_path)["endpoints"] == []


def test_poem_inline_nest_composes_the_prefix(tmp_path):
    (tmp_path / "main.rs").write_text('use poem::{get, post, Route};\nfn app() { Route::new().nest("/api", Route::new().nest("/v1", Route::new().at("/items", get(list).post(make)))).at("/health", get(h)); }\n')
    eps = map_api_endpoints(tmp_path)["endpoints"]
    assert sorted((e["method"], e["path"]) for e in eps) == [("GET", "/api/v1/items"), ("GET", "/health"), ("POST", "/api/v1/items")]
    assert not any(e["unresolved"] for e in eps)


def test_ratpack_groovy_handlers_prefix_path_and_bymethod(tmp_path):
    (tmp_path / "ratpack.groovy").write_text('''import static ratpack.groovy.Groovy.ratpack
ratpack {
  handlers {
    get { render "home" }
    get("books/:isbn") { render "b" }
    // post("nope") { }
    prefix("api") {
      get(":id") { render "a" }
      post { render "make" }
      prefix("v2") { delete("x") { } }
    }
    path("multi") {
      byMethod {
        get { render "g" }
        put { render "p" }
      }
    }
    all { render "fallback" }
  }
}
''')
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert got == [("DELETE", "/api/v2/x"), ("GET", "/"), ("GET", "/api/{id}".replace("{id}", ":id")), ("GET", "/books/:isbn"),
                   ("GET", "/multi"), ("POST", "/api"), ("PUT", "/multi")]


def test_a_groovy_file_without_handlers_is_ignored(tmp_path):
    (tmp_path / "x.groovy").write_text('def m = [:]\nm.get("k") { it }\nget("x") { 1 }\n')
    assert map_api_endpoints(tmp_path)["endpoints"] == []


def test_dart_shelf_router_calls_annotations_and_mounts(tmp_path):
    (tmp_path / "server.dart").write_text('''import 'package:shelf_router/shelf_router.dart';
final router = Router();
void main() {
  router.get('/users/<id>', getUser);
  router.post("/users", make);
  // router.delete('/nope', x);
  router.all('/any', h);
  router.get('/user/<userId|[0-9]+>', u);
}
class Service {
  @Route.get('/hello')
  Response hello(Request r) => Response.ok('x');
}
''')
    eps = map_api_endpoints(tmp_path)["endpoints"]
    assert sorted((e["method"], e["path"]) for e in eps) == [("ANY", "/any"), ("GET", "/hello"), ("GET", "/user/{userId}"), ("GET", "/users/{id}"), ("POST", "/users")]
    assert not any(e["unresolved"] for e in eps)


def test_dart_files_that_mount_another_router_say_so(tmp_path):
    (tmp_path / "s.dart").write_text("import 'package:shelf_router/shelf_router.dart';\nvoid f() { router.mount('/api/', api.router); router.get('/x', h); }\n")
    (entry,) = map_api_endpoints(tmp_path)["endpoints"]
    assert entry["unresolved"] and entry["note"]


def test_yii2_rest_url_rules_defaults_only_except_and_extra_patterns(tmp_path):
    (tmp_path / "Module.php").write_text("""<?php
use yii\\rest\\UrlRule;
class Module {
  function rules($app) { $app->getUrlManager()->addRules([
    ['class' => UrlRule::class, 'prefix' => $this->id, 'controller' => ['users' => 'auth'],
     'extraPatterns' => ['POST login' => 'login', 'OPTIONS login' => 'options'], 'only' => ['login', 'options']],
    ['class' => UrlRule::class, 'controller' => 'article', 'except' => ['delete', 'options'],
     'extraPatterns' => ['POST {id}/favorite' => 'favorite']],
    ['class' => UrlRule::class, 'controller' => ['tags' => 'tag'], 'only' => ['index']],
  ]); }
}
""")
    eps = map_api_endpoints(tmp_path)["endpoints"]
    got = sorted((e["method"], e["path"]) for e in eps)
    assert ("POST", "/users/login") in got and ("OPTIONS", "/users/login") in got
    assert ("GET", "/articles") in got and ("HEAD", "/articles/{id}") in got and ("POST", "/articles") in got
    assert ("POST", "/articles/{id}/favorite") in got and ("PUT", "/articles/{id}") in got and ("PATCH", "/articles/{id}") in got
    assert ("DELETE", "/articles/{id}") not in got  # `except`
    assert [p for m, p in got if p.startswith("/tags")] == ["/tags", "/tags"]  # `only` => index (GET, HEAD)
    assert all(e["unresolved"] for e in eps if e["path"].startswith("/users"))  # prefix is $this->id
    assert not any(e["unresolved"] for e in eps if not e["path"].startswith("/users"))


def test_a_yii_array_without_a_url_rule_class_is_ignored(tmp_path):
    (tmp_path / "c.php").write_text("<?php\n$x = ['controller' => 'user', 'only' => ['index']]; // yii config\n")
    assert map_api_endpoints(tmp_path)["endpoints"] == []


def test_cakephp_resources_only_nesting_scopes_and_connect(tmp_path):
    (tmp_path / "routes.php").write_text("""<?php
use Cake\\Routing\\RouteBuilder;
$routes->scope('/api', function (RouteBuilder $routes) {
    $routes->resources('Articles', function ($routes) {
        $routes->resources('Comments', ['only' => ['index', 'create']]);
    });
    $routes->resources('BlogPosts', ['only' => ['view']]);
});
$routes->connect('/pages/{slug}', ['controller' => 'Pages', 'action' => 'show', '_method' => 'GET']);
$routes->connect('/health', ['controller' => 'Health']);
""")
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert ("GET", "/api/articles") in got and ("PATCH", "/api/articles/{id}") in got and ("DELETE", "/api/articles/{id}") in got
    assert ("GET", "/api/articles/{article_id}/comments") in got and ("POST", "/api/articles/{article_id}/comments") in got
    assert ("DELETE", "/api/articles/{article_id}/comments/{id}") not in got  # `only`
    assert got.count(("GET", "/api/blog-posts/{id}")) == 1 and ("GET", "/api/blog-posts") not in got
    assert ("GET", "/pages/{slug}") in got and ("ANY", "/health") in got


def test_cakedc_service_names_come_from_the_class_file_and_are_marked(tmp_path):
    (tmp_path / "ArticlesService.php").write_text("""<?php
class ArticlesService {
    public function initialize() { $this->mapAction('favorite', FavAction::class, ['method' => ['POST'], 'path' => ':id/favorite']); }
    public function loadRoutes() { ApiRouter::scope('/', [], function ($routes) { $routes->resources($this->getName(), [], null); }); }
}
""")
    eps = map_api_endpoints(tmp_path)["endpoints"]
    got = {(e["method"], e["path"]) for e in eps}
    assert ("POST", "/articles/{id}/favorite") in got and ("GET", "/articles/{id}") in got
    assert all(e["unresolved"] and e["note"] for e in eps)


def test_vapor_route_tables_in_a_vapor_package(tmp_path):
    (tmp_path / "Package.swift").write_text('// swift-tools-version:5.5\nimport PackageDescription\nlet package = Package(dependencies: [.package(url: "https://github.com/vapor/vapor.git", from: "4.0.0")])\n')
    (tmp_path / "Main.swift").write_text("""routing(collections: [
    .init(method: .post, paths: ["users", "login"], closure: users.login),
    .init(method: .get, paths: ["profiles", ":username"], closure: profiles.get, middlewares: [auth]),
    .init(method: .get, paths: ["articles", slugVar], closure: a.get),
    .init(method: .get, paths: [], closure: root),
])
""")
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "vapor")
    assert got == [("GET", "/"), ("GET", "/profiles/{username}"), ("POST", "/users/login")]


def test_a_route_table_outside_a_vapor_package_is_ignored(tmp_path):
    (tmp_path / "Main.swift").write_text('let x = [.init(method: .get, paths: ["a"], closure: f)]\n')
    assert map_api_endpoints(tmp_path)["endpoints"] == []


def test_cpp_httplib_crow_oatpp_pistache_and_drogon(tmp_path):
    (tmp_path / "httplib_server.cc").write_text('#include "httplib.h"\nvoid f(httplib::Server& svr) {\n  svr.Get("/hi", h);\n  svr.Post("/items/:id", h);\n  // svr.Get("/no", h);\n}\n')
    (tmp_path / "crow_app.cpp").write_text('#include "crow.h"\nint main() { crow::SimpleApp app;\n  CROW_ROUTE(app, "/")([]{ return "x"; });\n  CROW_ROUTE(app, "/users/<int>").methods("POST"_method, "PUT"_method)([](int i){ return "y"; });\n}\n')
    (tmp_path / "oat.hpp").write_text('class C : public oatpp::web::server::api::ApiController {\n  ENDPOINT("GET", "/users/{userId}", getUser, PATH(Int32, userId)) { return 1; }\n  ENDPOINT_ASYNC("POST", "/users", Create) {}\n};\n')
    (tmp_path / "pist.cc").write_text('#include <pistache/router.h>\nvoid s(Rest::Router& router) { Routes::Get(router, "/ready", Routes::bind(&S::ready, this)); Routes::Put(router, "/val/:name", h); }\n')
    (tmp_path / "ctl.h").write_text('#include <drogon/HttpController.h>\nclass U : public drogon::HttpController<U> { public:\n METHOD_LIST_BEGIN\n  PATH_ADD("/users");\n  METHOD_ADD(U::list, "/", Get);\n  METHOD_ADD(U::make, "/new", Post, Put);\n  ADD_METHOD_TO(U::health, "/health", Get);\n METHOD_LIST_END\n};\n')
    got = sorted((e["framework"], e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert got == [
        ("cpp_httplib", "GET", "/hi"), ("cpp_httplib", "POST", "/items/:id"),
        ("crow", "GET", "/"), ("crow", "POST", "/users/{int}"), ("crow", "PUT", "/users/{int}"),
        ("drogon", "GET", "/health"), ("drogon", "GET", "/users"), ("drogon", "POST", "/users/new"), ("drogon", "PUT", "/users/new"),
        ("oatpp", "GET", "/users/{userId}"), ("oatpp", "POST", "/users"),
        ("pistache", "GET", "/ready"), ("pistache", "PUT", "/val/:name"),
    ]


def test_scalatra_and_akka_http_routes(tmp_path):
    (tmp_path / "S.scala").write_text('import org.scalatra._\nclass S extends ScalatraServlet {\n  get("/hello/:name") { "x" }\n  post("/items") { "y" }\n  // get("/no") { }\n}\n')
    (tmp_path / "A.scala").write_text('''import akka.http.scaladsl.server.Directives._
object A {
  val route = pathPrefix("api") {
    path("users" / LongNumber) { id =>
      get { complete("u") } ~ delete { complete("d") }
    } ~
    path("items") {
      get { complete("l") }
      post { entity(as[Item]) { i => complete("c") } }
    } ~
    pathEnd { get { complete("root") } }
  } ~ get { path("wrapped") { complete("w") } } ~ post { pathPrefix("outer") { path("inner") { complete("o") } } }
}
''')
    got = sorted((e["framework"], e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert got == [("akka_http", "DELETE", "/api/users/{param}"), ("akka_http", "GET", "/api"), ("akka_http", "GET", "/api/items"),
                   ("akka_http", "GET", "/api/users/{param}"), ("akka_http", "GET", "/wrapped"), ("akka_http", "POST", "/api/items"), ("akka_http", "POST", "/outer/inner"),
                   ("scalatra", "GET", "/hello/:name"), ("scalatra", "POST", "/items")]


def test_httplib_client_calls_are_not_routes(tmp_path):
    (tmp_path / "t.cc").write_text('''#include "httplib.h"
void t() {
  httplib::Server svr;
  httplib::Client cli("localhost", 8080);
  svr.Get("/hi", [](const httplib::Request &, httplib::Response &) {});
  auto res = cli.Get("/hi");
  auto r2 = client.Post("/items", "x", "text/plain");
  Server &srv2 = svr; srv2.Put("/x", h);
}
''')
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [("GET", "/hi"), ("PUT", "/x")]


# ---- readers for languages without a grammar (more_text_routes) ----
def _scan_files(tmp_path, files):
    for name, content in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    return sorted((e["framework"], e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])


def test_perl_mojolicious_lite_and_dancer2(tmp_path):
    got = _scan_files(tmp_path, {
        "app.pl": "use Mojolicious::Lite;\nget '/' => sub { shift->render(text => 'x') };\npost '/items' => sub {};\nany ['GET', 'POST'] => '/form' => sub {};\n# get '/no' => sub {};\napp->start;\n",
        "d.pl": "use Dancer2;\nget '/hello' => sub { 'x' };\nprefix '/api';\npost '/items' => sub {};\ndel '/items/:id' => sub {};\n",
    })
    assert ("mojolicious", "GET", "/") in got and ("mojolicious", "POST", "/items") in got and ("mojolicious", "ANY", "/form") in got
    assert ("dancer", "GET", "/hello") in got and ("dancer", "POST", "/api/items") in got and ("dancer", "DELETE", "/api/items/:id") in got
    assert not any(p == "/no" for _f, _m, p in got)


def test_crystal_kemal_and_amber(tmp_path):
    got = _scan_files(tmp_path, {
        "src/app.cr": 'require "kemal"\nget "/" do |env|\n  "x"\nend\npost "/items/:id" do |env|\nend\n# get "/no" do\nKemal.run\n',
        "src/routes.cr": 'Amber::Server.configure do\n  routes :web, "/web" do\n    get "/about", PagesController, :about\n    resources "/posts", PostController, only: [:index, :show]\n  end\nend\n',
    })
    assert ("kemal", "GET", "/") in got and ("kemal", "POST", "/items/:id") in got
    assert ("amber", "GET", "/web/about") in got and ("amber", "GET", "/web/posts") in got and ("amber", "GET", "/web/posts/{id}") in got
    assert ("amber", "DELETE", "/web/posts/{id}") not in got


def test_nim_jester_prologue_julia_oxygen_genie(tmp_path):
    got = _scan_files(tmp_path, {
        "j.nim": 'import jester\nroutes:\n  get "/hello":\n    resp "x"\n  post "/items/@id":\n    resp "y"\n',
        "p.nim": 'import prologue\nvar app = newApp()\napp.addRoute("/users", users, HttpGet)\napp.get("/ping", ping)\n',
        "o.jl": 'using Oxygen\n@get "/greet" function(req) "x" end\n@post "/items" function(req) "y" end\n@route ["GET", "POST"] "/both" function(req) 1 end\n',
        "g.jl": 'using Genie\nroute("/hi") do "x" end\nroute("/items/:id", method = POST) do "y" end\n',
    })
    assert ("jester", "GET", "/hello") in got and ("jester", "POST", "/items/{id}") in got
    assert ("prologue", "GET", "/users") in got and ("prologue", "GET", "/ping") in got
    assert ("oxygen", "GET", "/greet") in got and ("oxygen", "POST", "/both") in got and ("oxygen", "GET", "/both") in got
    assert ("genie", "GET", "/hi") in got and ("genie", "POST", "/items/{id}") in got


def test_r_plumber_annotations_and_haskell_scotty_yesod(tmp_path):
    got = _scan_files(tmp_path, {
        "plumber.R": "#* @get /echo\nfunction(msg) { msg }\n#* @post /items/<id:int>\nfunction(id) { id }\n#' @put /thing\nfunction() 1\n",
        "S.hs": 'import Web.Scotty\nmain = scotty 3000 $ do\n  get "/hello/:name" $ do\n    text "x"\n  -- post "/no" $ text "n"\n  post "/items" $ text "y"\n',
        "config/routes": "/ HomeR GET\n/users/#UserId UserR GET POST DELETE\n/files/*Texts FilesR\n",
    })
    assert ("plumber", "GET", "/echo") in got and ("plumber", "POST", "/items/{id}") in got and ("plumber", "PUT", "/thing") in got
    assert ("scotty", "GET", "/hello/{name}") in got and ("scotty", "POST", "/items") in got
    assert not any(p == "/no" for _f, _m, p in got)
    assert ("yesod", "GET", "/") in got and ("yesod", "DELETE", "/users/{UserId}") in got and ("yesod", "ANY", "/files/{Texts}") in got


def test_ocaml_dream_scopes_erlang_cowboy_clojure_lua_zig_c(tmp_path):
    got = _scan_files(tmp_path, {
        "d.ml": 'let () = Dream.run @@ Dream.router [\n  Dream.get "/" hello;\n  Dream.scope "/api" [ auth ] [\n    Dream.get "/users" list;\n    Dream.post "/users" make;\n  ];\n]\n',
        "c.erl": '-module(app).\nstart() -> D = cowboy_router:compile([{\'_\', [{"/", hello_h, []}, {"/users/:id", user_h, []}]}]).\n',
        "r.clj": '(ns r (:require [compojure.core :refer :all]))\n(defroutes app\n  (GET "/" [] "x")\n  (context "/api" []\n    (GET "/users/:id" [id] id)\n    (POST "/users" [] "p")))\n',
        "w.clj": '(ns w (:require [reitit.ring :as ring]))\n(def routes ["/api" ["/users" {:get list :post make}] ["/users/:id" {:delete rm}]])\n',
        "a.lua": 'local lapis = require("lapis")\nlocal app = lapis.Application()\napp:get("/", function() return "x" end)\napp:post("create", "/items/:id", function() end)\n',
        "s.zig": 'const httpz = @import("httpz");\nfn run(server: *Server) !void {\n  var router = try server.router(.{});\n  router.get("/hello", hello, .{});\n  var api = router.group("/api", .{});\n  api.post("/users/:id", make, .{});\n}\n',
        "m.c": '#include "mongoose.h"\nstatic void fn(struct mg_connection *c, struct mg_http_message *hm) {\n  if (mg_http_match_uri(hm, "/api/hello")) {}\n  if (mg_match(hm->uri, mg_str("/api/hi"), NULL)) {} else if (mg_match(hm->uri, mg_str("/api/#"), NULL)) {} else if (mg_match(hm->uri, mg_str("/u/*/x"), NULL)) {}\n  // if (mg_http_match_uri(hm, "/no")) {}\n}\n',
    })
    assert ("dream", "GET", "/") in got and ("dream", "GET", "/api/users") in got and ("dream", "POST", "/api/users") in got
    assert ("cowboy", "ANY", "/") in got and ("cowboy", "ANY", "/users/{id}") in got
    assert ("compojure", "GET", "/") in got and ("compojure", "GET", "/api/users/{id}") in got and ("compojure", "POST", "/api/users") in got
    assert ("reitit", "GET", "/api/users") in got and ("reitit", "POST", "/api/users") in got and ("reitit", "DELETE", "/api/users/{id}") in got
    assert ("lapis", "GET", "/") in got and ("lapis", "POST", "/items/{id}") in got
    assert ("httpz", "GET", "/hello") in got and ("httpz", "POST", "/api/users/{id}") in got
    assert ("mongoose", "ANY", "/api/hello") in got and ("mongoose", "ANY", "/api/hi") in got
    assert ("mongoose", "ANY", "/api/{path}") in got and ("mongoose", "ANY", "/u/{segment}/x") in got
    assert not any(p == "/no" for _f, _m, p in got)


def test_perl_router_receivers_only_pod_is_not_code_and_genie_pseudo_methods(tmp_path):
    got = _scan_files(tmp_path, {
        "app.pl": "use Mojolicious::Lite;\nmy $r = app->routes;\nmy $api = $r->any('/api');\n$api->get('/users');\n$r->post('/login');\nmy $ua = Mojo::UserAgent->new;\n$ua->get('/remote');\n",
        "lib/D.pm": "package D;\nuse Dancer2;\n=head1 SYNOPSIS\n\n    get '/' => sub { 'doc' };\n\n=cut\nget '/real' => sub { 'x' };\n",
        "g.jl": 'using Genie\nroute("/ok") do 1 end\nroute("/$(channel)/x", method = ROUTER) do 2 end\nroute("/ws", method = WS) do 3 end\n',
    })
    paths = {(f, m, p) for f, m, p in got}
    assert ("mojolicious", "GET", "/users") in paths and ("mojolicious", "POST", "/login") in paths
    assert not any(p == "/remote" for _f, _m, p in got)
    assert ("dancer", "GET", "/real") in paths and ("dancer", "GET", "/") not in paths
    assert [p for f, m, p in got if f == "genie"] == ["/ok"]


def test_chained_pushes_do_not_repeat_the_prefix(tmp_path):
    (tmp_path / "main.rs").write_text('use salvo::prelude::*;\nfn r() -> Router { Router::with_path("api").push(Router::with_path("a").get(ha)).push(Router::with_path("b").get(hb)) }\n')
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [("GET", "/api/a"), ("GET", "/api/b")]


def test_haskell_servant_alternatives_captures_nesting_aliases_and_records(tmp_path):
    (tmp_path / "Api.hs").write_text('''{-# LANGUAGE DataKinds #-}
module Api where
import Servant

type UserAPI =
       "users" :> Get '[JSON] [User]
  :<|> "users" :> Capture "id" Int :> Get '[JSON] User
  :<|> "users" :> ReqBody '[JSON] User :> Post '[JSON] User

type ItemAPI = "items" :> QueryParam "q" Text :> Get '[JSON] [Item]  -- the comment :> Get is ignored

type API = "api" :> "v1" :> (UserAPI :<|> ItemAPI :<|> "health" :> Get '[PlainText] Text)
      :<|> "legacy" :> Capture "name" Text :> Delete '[JSON] NoContent

data Routes mode = Routes
  { version :: mode :- Get '[JSON] Int
  , bye :: mode :- "bye" :> Capture "name" Text :> Get '[JSON] Text
  , sub :: mode :- NamedRoutes Other
  }
''')
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "servant")
    assert ("GET", "/users") in got and ("GET", "/users/{id}") in got and ("POST", "/users") in got        # UserAPI itself
    assert ("GET", "/api/v1/users") in got and ("GET", "/api/v1/users/{id}") in got and ("POST", "/api/v1/users") in got
    assert ("GET", "/api/v1/items") in got and ("GET", "/api/v1/health") in got and ("DELETE", "/legacy/{name}") in got
    assert ("GET", "/bye/{name}") in got and ("GET", "/") in got  # a record field that is just a verb is a root route


def test_perl_catalyst_path_local_global_methods_and_chained(tmp_path):
    (tmp_path / "lib" / "MyApp" / "Controller").mkdir(parents=True)
    (tmp_path / "lib" / "MyApp" / "Controller" / "Users.pm").write_text("""package MyApp::Controller::Users;
use Moose;
BEGIN { extends 'Catalyst::Controller' }
sub index :Path :Args(0) { }
sub list :Path('/people') :GET { }
sub view :Local :POST { }
sub item :Path('item') { }
sub chain_start :Chained('/') :PathPart('c') :CaptureArgs(1) { }
sub helper { 1 }
1;
""")
    (tmp_path / "lib" / "MyApp" / "Controller" / "Root.pm").write_text("package MyApp::Controller::Root;\nsub ping :Global { }\nsub home :Path('/') :Args(0) { }\n")
    eps = map_api_endpoints(tmp_path)["endpoints"]
    got = sorted((e["method"], e["path"], e["unresolved"]) for e in eps if e["framework"] == "catalyst")
    assert ("ANY", "/users", False) in got and ("GET", "/people", False) in got and ("POST", "/users/view", False) in got
    assert ("ANY", "/users/item", False) in got and ("ANY", "/ping", False) in got and ("ANY", "/", False) in got
    assert ("ANY", "/users/c", True) in got
    assert not any(p.endswith("helper") for _m, p, _u in got)


def test_cakedc_service_without_loadroutes_gets_the_library_default_resources(tmp_path):
    (tmp_path / "TagsService.php").write_text("<?php\nnamespace App\\Service;\nuse CakeDC\\Api\\Service\\FallbackService;\nclass TagsService extends FallbackService {\n    protected $_actionsClassMap = ['index' => TagIndexAction::class];\n}\n")
    (tmp_path / "OwnService.php").write_text("<?php\nuse CakeDC\\Api\\Service\\FallbackService;\nclass OwnService extends FallbackService {\n    public function loadRoutes() { }\n}\n")
    eps = map_api_endpoints(tmp_path)["endpoints"]
    tags = {(e["method"], e["path"]) for e in eps if e["file"] == "TagsService.php"}
    assert ("GET", "/tags") in tags and ("GET", "/tags/{id}") in tags and ("POST", "/tags") in tags
    assert all(e["unresolved"] and e["note"] for e in eps if e["file"] == "TagsService.php")
    assert not [e for e in eps if e["file"] == "OwnService.php"]  # it defines its own loadRoutes: nothing is inherited


def test_cakedc_mapaction_with_an_empty_path_is_the_resource_root(tmp_path):
    (tmp_path / "UserService.php").write_text("<?php\nclass UserService {\n  public function initialize() { $this->mapAction('update', EditAction::class, ['method' => ['PUT', 'PATCH'], 'path' => '']); }\n}\n")
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [("PATCH", "/user"), ("PUT", "/user")]


def test_ratpack_handler_class_gets_the_prefix_of_the_chain_that_mounts_it(tmp_path):
    (tmp_path / "ratpack.groovy").write_text('''import static ratpack.groovy.Groovy.ratpack
ratpack {
  handlers {
    prefix("api/book") {
      all chain(registry.get(BookRestEndpoint))
    }
    get("health") { render "ok" }
  }
}
''')
    (tmp_path / "BookRestEndpoint.groovy").write_text('''class BookRestEndpoint extends GroovyChainAction {
  void execute() {
    path(":isbn") {
      byMethod {
        get { render "g" }
        delete { render "d" }
      }
    }
    path("") {
      byMethod { post { render "p" } }
    }
  }
}
''')
    (tmp_path / "Orphan.groovy").write_text('class Orphan extends GroovyChainAction { void execute() { get("x") { render "x" } } }\n')
    eps = map_api_endpoints(tmp_path)["endpoints"]
    got = sorted((e["method"], e["path"], e["unresolved"]) for e in eps if e["framework"] == "ratpack")
    assert ("GET", "/api/book/:isbn", False) in got and ("DELETE", "/api/book/:isbn", False) in got and ("POST", "/api/book", False) in got
    assert ("GET", "/health", False) in got
    assert ("GET", "/x", True) in got  # no chain in the repository mounts Orphan: its prefix is unknown, and it says so


def _write_webman_app(root, prefix):
    (root / "config").mkdir(exist_ok=True)
    (root / "app" / "admin").mkdir(parents=True, exist_ok=True)
    (root / "config" / "route.php").write_text(f"""<?php
use Webman\\Route;
Route::any('/', fn() => 'hi');
Route::group('{prefix}', function () {{
    require __DIR__ . '/../app/admin/route.php';
}})->middleware([app\\middleware\\Auth::class]);
""")
    (root / "app" / "admin" / "route.php").write_text("""<?php
use support\\facade\\Route;
use WebmanTech\\AmisAdmin\\Controller\\RenderController;
Route::get('/login', [RenderController::class, 'login']);
Route::get('', [RenderController::class, 'app']);
""")


def test_webman_route_file_required_inside_a_group_gets_the_group_prefix(tmp_path):
    _write_webman_app(tmp_path, "/admin")
    (tmp_path / "app" / "user").mkdir()
    # Not required by any group: its routes keep the paths they declare.
    (tmp_path / "app" / "user" / "route.php").write_text("<?php\nuse Webman\\Route;\nRoute::get('/login', fn() => 'x');\n")
    eps = map_api_endpoints(tmp_path)["endpoints"]
    got = sorted((e["method"], e["path"], e["file"]) for e in eps if e["framework"] == "webman")
    assert got == [
        ("ANY", "/", "config/route.php"),
        ("GET", "/admin", "app/admin/route.php"),
        ("GET", "/admin/login", "app/admin/route.php"),
        ("GET", "/login", "app/user/route.php"),
    ]


def test_webman_required_route_file_is_not_reused_from_the_cache(tmp_path):
    _write_webman_app(tmp_path, "/admin")
    first = map_api_endpoints(tmp_path)["endpoints"]
    cached = {}
    for e in first:
        cached.setdefault(e["file"], []).append(e)
    _write_webman_app(tmp_path, "/backend")  # only the including file changed
    again = map_api_endpoints(tmp_path, unchanged_endpoints={"app/admin/route.php": cached["app/admin/route.php"]})["endpoints"]
    assert sorted(e["path"] for e in again if e["file"] == "app/admin/route.php") == ["/backend", "/backend/login"]



def _webman_paths(root):
    eps = map_api_endpoints(root)["endpoints"]
    return sorted((e["method"], e["path"]) for e in eps if e["framework"] == "webman" and e["file"] == "app/admin/route.php")


def test_webman_route_file_required_by_two_groups_gets_both_prefixes(tmp_path):
    _write_webman_app(tmp_path, "/admin")
    (tmp_path / "config" / "route.php").write_text("""<?php
use Webman\\Route;
Route::group('/admin', function () { require __DIR__ . '/../app/admin/route.php'; });
Route::group('/api', function () { require __DIR__ . '/../app/admin/route.php'; });
""")
    assert _webman_paths(tmp_path) == [("GET", "/admin"), ("GET", "/admin/login"), ("GET", "/api"), ("GET", "/api/login")]


@pytest.mark.parametrize("closure", [
    "function () use ($app) { require __DIR__ . '/../app/admin/route.php'; }",
    "static function (): void { require_once __DIR__ . '/../app/admin/route.php'; }",
    "fn() => require __DIR__ . '/../app/admin/route.php'",
    "fn() => require(__DIR__ . '/../app/admin/route.php')",
    "function (): void|false { require __DIR__ . '/../app/admin/route.php'; }",
    "function (): \\Closure&\\Countable { include_once(__DIR__ . '/../app/admin/route.php'); }",
    "fn(): int|false => require(__DIR__ . '/../app/admin/route.php')",
    # #1621: a nested call in the arrow operand, and paths that are not `__DIR__ . '<literal>'`
    "fn() => require(dirname(__DIR__) . '/app/admin/route.php')",
    "fn() => require(base_path('app/admin/route.php'))",
    "function () { require dirname(__DIR__) . '/app/admin/route.php'; }",
    "function () { require_once base_path('/app/admin/route.php'); }",
])
def test_webman_group_closure_forms_mount_the_required_file(tmp_path, closure):
    _write_webman_app(tmp_path, "/admin")
    (tmp_path / "config" / "route.php").write_text(f"<?php\nuse Webman\\Route;\nRoute::group('/admin', {closure});\n")
    assert _webman_paths(tmp_path) == [("GET", "/admin"), ("GET", "/admin/login")]


def test_webman_base_path_in_a_plugin_route_file_is_not_resolved(tmp_path):
    """A plugin's base_path() is the main project's root, which the plugin's route file does not show."""
    _write_webman_app(tmp_path, "/admin")
    (tmp_path / "config" / "route.php").write_text("<?php\nuse Webman\\Route;\n")
    (tmp_path / "plugin" / "shop" / "config").mkdir(parents=True)
    (tmp_path / "plugin" / "shop" / "config" / "route.php").write_text(
        "<?php\nuse Webman\\Route;\nRoute::group('/shop', fn() => require(base_path('app/admin/route.php')));\n")
    assert _webman_paths(tmp_path) == [("GET", "/"), ("GET", "/login")]


def test_webman_route_file_whose_mount_was_removed_is_not_reused_from_the_cache(tmp_path):
    _write_webman_app(tmp_path, "/admin")
    cached = [e for e in map_api_endpoints(tmp_path)["endpoints"] if e["file"] == "app/admin/route.php"]
    assert sorted(e["path"] for e in cached) == ["/admin", "/admin/login"]
    (tmp_path / "config" / "route.php").write_text("<?php\nuse Webman\\Route;\nRoute::any('/', fn() => 'hi');\n")
    again = map_api_endpoints(tmp_path, unchanged_endpoints={"app/admin/route.php": cached})["endpoints"]
    assert sorted(e["path"] for e in again if e["file"] == "app/admin/route.php") == ["/", "/login"]

def test_http4s_routes_get_the_prefix_of_the_router_that_mounts_them(tmp_path):
    (tmp_path / "Server.scala").write_text('''import org.http4s.server.Router
object Server {
  val routes = ArticleRoutes[IO](a) <+> TagRoutes[IO](t)
  val rts = Router("api" -> logged(routes))
}
''')
    (tmp_path / "TagRoutes.scala").write_text('import org.http4s.dsl.io._\nobject TagRoutes { def apply[F[_]]() = HttpRoutes.of[F] { case GET -> Root / "tags" => Ok() } }\n')
    (tmp_path / "Other.scala").write_text('import org.http4s.dsl.io._\nobject OtherRoutes { val r = HttpRoutes.of[IO] { case GET -> Root / "other" => Ok() } }\n')
    eps = map_api_endpoints(tmp_path)["endpoints"]
    got = {(e["path"], bool(e["note"] and "mounted under /api" in e["note"])) for e in eps if e["framework"] == "http4s"}
    assert ("/api/tags", True) in got and ("/other", False) in got


def _go_zero_routes(tmp_path, body, imports='"net/http"\n\t"github.com/zeromicro/go-zero/rest"', name="internal/handler/routes.go"):
    target = tmp_path / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("package handler\n\nimport (\n\t" + imports + "\n)\n\nfunc RegisterHandlers(server *rest.Server, serverCtx *svc.ServiceContext) {\n" + body + "}\n")
    endpoints = map_api_endpoints(tmp_path)["endpoints"]
    assert {e["framework"] for e in endpoints} <= {"go_zero"}
    return sorted(((e["method"], e["path"], e["unresolved"]) for e in endpoints), key=str)


def test_go_zero_routes_goctl_writes_get_the_prefix_of_their_addroutes_call(tmp_path):
    routes = _go_zero_routes(tmp_path, """
	server.AddRoutes(
		[]rest.Route{
			{
				Method:  http.MethodGet,
				Path:    "/from/:name",
				Handler: GreetHandler(serverCtx),
			},
		},
	)

	server.AddRoutes(
		rest.WithMiddlewares(
			[]rest.Middleware{serverCtx.Auth},
			[]rest.Route{
				{
					Method:  http.MethodPost,
					Path:    "/user/login",
					Handler: user.LoginHandler(serverCtx),
				},
				{
					Method:  http.MethodDelete,
					Path:    "/user/:id",
					Handler: user.DeleteHandler(serverCtx),
				},
			}...,
		),
		rest.WithJwt(serverCtx.Config.Auth.AccessSecret),
		rest.WithPrefix("/usercenter/v1"),
	)
""")
    assert routes == [("DELETE", "/usercenter/v1/user/:id", False), ("GET", "/from/:name", False), ("POST", "/usercenter/v1/user/login", False)]
    handlers = {e["path"]: (e["handler"], e["line"]) for e in map_api_endpoints(tmp_path)["endpoints"]}
    assert handlers["/usercenter/v1/user/login"] == ("user.LoginHandler", 24) and handlers["/from/:name"] == ("GreetHandler", 12)


def test_go_zero_single_routes_a_renamed_import_and_the_path_join_of_withprefix(tmp_path):
    # go-zero joins the prefix with Go's path.Join: one slash between the two, none at the end
    routes = _go_zero_routes(tmp_path, """
	server.AddRoute(zrest.Route{Method: http.MethodGet, Path: "/hello", Handler: hello})
	server.AddRoute(zrest.Route{Method: "post", Path: `/raw/`, Handler: raw}, zrest.WithTimeout(time.Second), zrest.WithPrefix("/api/"))
	server.AddRoutes([]zrest.Route{zrest.Route{Method: http.MethodPut, Path: "/", Handler: root}}, zrest.WithPrefix("/v2"))
""", imports='"net/http"\n\tzrest "github.com/tal-tech/go-zero/rest"')
    assert routes == [("GET", "/hello", False), ("POST", "/api/raw", False), ("PUT", "/v2", False)]


def test_go_zero_values_that_are_not_string_literals_are_not_guessed(tmp_path):
    _go_zero_routes(tmp_path, """
	server.AddRoutes([]rest.Route{{Method: http.MethodGet, Path: "/a", Handler: a}}, rest.WithPrefix(c.Prefix))
	server.AddRoute(rest.Route{Method: method, Path: "/b", Handler: b})
	server.AddRoute(rest.Route{Method: http.MethodGet, Path: base + "/c", Handler: c})
	routes := []rest.Route{{Method: http.MethodGet, Path: "/d", Handler: d}}
	server.AddRoutes(routes, rest.WithPrefix("/v1"))
""")
    notes = {e["path"]: (e["method"], e["unresolved"], e["note"]) for e in map_api_endpoints(tmp_path)["endpoints"]}
    assert notes == {
        "/a": ("GET", True, "the rest.WithPrefix argument is not a string literal"),
        "/b": (None, True, "the Method is not a net/http constant or a string literal"),
        "/d": ("GET", True, "not passed to AddRoute / AddRoutes where it is written: a rest.WithPrefix of that call is not read"),
    }  # `/c` is not listed: its path is built at run time


def test_go_zero_escapes_in_a_string_are_decoded_or_the_value_is_not_read(tmp_path):
    routes = _go_zero_routes(tmp_path, r"""
	server.AddRoute(rest.Route{Method: http.MethodGet, Path: "/caf\u00e9/\"new\"", Handler: a}, rest.WithPrefix("/v\u0031"))
	server.AddRoute(rest.Route{Method: http.MethodGet, Path: "/hex\x41", Handler: b})
	server.AddRoute(rest.Route{Method: http.MethodGet, Path: "/json\/only", Handler: b})
	server.AddRoute(rest.Route{Method: http.MethodGet, Path: "/half\ud83d\ude00", Handler: b})
	server.AddRoute(rest.Route{Method: http.MethodGet, Path: "/low\udc00", Handler: b})
	server.AddRoute(rest.Route{Method: http.MethodGet, Path: "/kept\\/slash", Handler: d})
	server.AddRoute(rest.Route{Method: http.MethodGet, Path: "/c", Handler: c}, rest.WithPrefix("/oct\101"))
""")
    # `/hex\x41`, `/json\/only`, and a pair or a lone half of a surrogate are not listed
    assert routes == [("GET", '/c', True), ("GET", '/kept\\/slash', False), ("GET", '/v1/caf\u00e9/"new"', False)]


@pytest.mark.parametrize("imports,body", [
    # a `rest` package that is not go-zero's, in a file that only names go-zero's in a comment
    ('"net/http"\n\t"example.com/app/rest" // not github.com/zeromicro/go-zero/rest',
     '\tserver.AddRoute(rest.Route{Method: http.MethodGet, Path: "/x", Handler: x})\n'),
    # go-zero is imported, but the literal is another package's Route
    ('"net/http"\n\t"example.com/app/other"\n\t"github.com/zeromicro/go-zero/rest"',
     '\tserver.AddRoute(other.Route{Method: http.MethodGet, Path: "/x", Handler: x})\n\tvar _ rest.Server\n'),
])
def test_a_route_literal_that_is_not_go_zeros_is_not_read_as_one(tmp_path, imports, body):
    assert _go_zero_routes(tmp_path, body, imports=imports) == []


def test_prolog_pascal_ada_and_vb_readers(tmp_path):
    got = _scan_files(tmp_path, {
        "server.pl": ":- use_module(library(http/http_dispatch)).\n:- http_handler(root(.), home, []).\n:- http_handler(root(users/list), list, [method(get)]).\n"
                     ":- http_handler('/items', items, [methods([get, post])]).\n:- http_handler(root(files), files, [prefix]).\n% :- http_handler(root(no), n, []).\n",
        "App.dpr": "uses Horse;\nbegin\n  THorse.Get('/ping', Ping);\n  THorse.Post('/users/:id', Make);\n  THorse.Group.Prefix('/v1').Get('/items', Items);\n  THorse.Route('/orders').Get(List).Post(Create);\n  // THorse.Get('/no', N);\nend.\n",
        "disp.adb": 'with AWS.Services.Dispatchers.URI;\nbegin\n   Services.Dispatchers.URI.Register\n     (H, "/disp1", CB1\'Access);\n   Services.Dispatchers.URI.Register_Default_Callback (H, CB2\'Access);\nend;\n',
        "Controllers/UsersController.vb": 'Imports System.Web.Http\nNamespace Controllers\n    <RoutePrefix("api/users")>\n    Public Class UsersController\n        Inherits ApiController\n'
                     '        <HttpGet>\n        <Route("")>\n        Public Function List() As IHttpActionResult\n        End Function\n'
                     '        <HttpGet("{id}")>\n        Public Function One(id As Integer) As IHttpActionResult\n        End Function\n'
                     '        <HttpPost>\n        <Route("make")>\n        Public Function Make() As IHttpActionResult\n        End Function\n'
                     '        Public Function Helper() As Integer\n        End Function\n    End Class\nEnd Namespace\n',
    })
    assert ("swi_prolog", "ANY", "/") in got and ("swi_prolog", "GET", "/users/list") in got
    assert ("swi_prolog", "GET", "/items") in got and ("swi_prolog", "POST", "/items") in got and ("swi_prolog", "ANY", "/files/{path}") in got
    assert not any(p == "/no" for _f, _m, p in got)
    assert ("horse", "GET", "/ping") in got and ("horse", "POST", "/users/{id}") in got and ("horse", "GET", "/v1/items") in got
    assert ("horse", "GET", "/orders") in got and ("horse", "POST", "/orders") in got
    assert ("ada_aws", "ANY", "/disp1") in got and len([x for x in got if x[0] == "ada_aws"]) == 1
    assert ("aspnet_vb", "GET", "/api/users") in got and ("aspnet_vb", "GET", "/api/users/{id}") in got and ("aspnet_vb", "POST", "/api/users/make") in got
    assert not any(p.endswith("helper") for _f, _m, p in got)


# ---- third batch: frameworks ranked by GitHub stars per language ----
SNIPPETS3 = {
    'martini': ('main.go', 'package main\nimport "github.com/go-martini/martini"\nfunc main() {\n\tm := martini.Classic()\n\tm.Get("/", func() string { return "x" })\n\tm.Post("/items/:id", create)\n}\n', [('GET', '/'), ('POST', '/items/:id')]),
    'macaron': ('main.go', 'package main\nimport "gopkg.in/macaron.v1"\nfunc main() {\n\tm := macaron.Classic()\n\tm.Get("/", home)\n\tm.Post("/users/:id", make)\n}\n', [('GET', '/'), ('POST', '/users/:id')]),
    'goji': ('main.go', 'package main\nimport ("goji.io"; "goji.io/pat")\nfunc main() {\n\tmux := goji.NewMux()\n\tmux.HandleFunc(pat.Get("/hello/:name"), hello)\n\tmux.HandleFunc(pat.Post("/items"), make)\n}\n', [('GET', '/hello/:name'), ('POST', '/items')]),
    'pippo': ('App.java', 'import ro.pippo.core.Application;\npublic class App extends Application {\n  @Override protected void onInit() {\n    GET("/", routeContext -> routeContext.send("x"));\n    POST("/items", routeContext -> routeContext.send("y"));\n  }\n}\n', [('GET', '/'), ('POST', '/items')]),
    'rapidoid': ('Main.java', 'import org.rapidoid.setup.On;\npublic class Main { public static void main(String[] a) {\n  On.get("/hello").json(() -> "x");\n  On.post("/items").json(r -> 1);\n} }\n', [('GET', '/hello'), ('POST', '/items')]),
    'ninja': ('Routes.java', 'import ninja.Router;\npublic class Routes implements ApplicationRoutes {\n  public void init(Router router) {\n    router.GET().route("/hello").with(ApplicationController::index);\n    router.POST().route("/items/{id}").with(ApplicationController::make);\n  }\n}\n', [('GET', '/hello'), ('POST', '/items/{id}')]),
    'nutz': ('Mod.java', 'import org.nutz.mvc.annotation.*;\n@At("/user")\npublic class UserModule {\n  @At("/list") @GET public Object list() { return 1; }\n  @At @POST public Object add() { return 2; }\n}\n', [('GET', '/user/list'), ('POST', '/user/add')]),
    'webman': ('config/route.php', "<?php\nuse Webman\\Route;\nRoute::get('/hello', function ($request) { return response('x'); });\nRoute::post('/items', [app\\controller\\Item::class, 'make']);\nRoute::group('/api', function () {\n    Route::get('/users', [app\\controller\\User::class, 'list']);\n});\n", [('GET', '/hello'), ('POST', '/items'), ('GET', '/api/users')]),
    'nova': ('src/my_router.erl', '-module(my_router).\n-export([routes/1]).\nroutes(_Env) ->\n  [#{prefix => "", security => false, routes => [\n      {"/hello", fun my_controller:hello/1, #{methods => [get]}},\n      {"/items/:id", fun my_controller:item/1, #{methods => [get, delete]}}\n  ]}].\n', [('GET', '/hello'), ('GET', '/items/{id}'), ('DELETE', '/items/{id}')]),
    'pedestal': ('src/service.clj', '(ns service (:require [io.pedestal.http.route :as route]))\n(def routes\n  #{["/todo" :post [db-interceptor create] :route-name :create]\n    ["/todo/:id" :get [db-interceptor view] :route-name :view]})\n', [('POST', '/todo'), ('GET', '/todo/{id}')]),
    'lor': ('app.lua', 'local lor = require("lor.index")\nlocal app = lor()\napp:get("/", function(req, res, next) res:send("x") end)\napp:post("/items", function(req, res, next) end)\n', [('GET', '/'), ('POST', '/items')]),
    'fullmoon': ('app.lua', 'local fm = require "fullmoon"\nfm.setRoute("/hello/:name", function(r) return "x" end)\nfm.setRoute({"/items", method = "POST"}, function(r) return "y" end)\n', [('ANY', '/hello/{name}'), ('POST', '/items')]),
    'opium': ('main.ml', 'open Opium\nlet () =\n  App.empty\n  |> App.get "/hello/:name" hello\n  |> App.post "/items" make\n  |> App.run_command\n', [('GET', '/hello/:name'), ('POST', '/items')]),
    'happyx': ('app.nim', 'import happyx\nserve "127.0.0.1", 5000:\n  get "/":\n    "x"\n  post "/items/{id}":\n    "y"\n', [('GET', '/'), ('POST', '/items/{id}')]),
    'ambiorix': ('app.R', 'library(ambiorix)\napp <- Ambiorix$new()\napp$get("/", function(req, res) { res$send("x") })\napp$post("/items", function(req, res) { res$send("y") })\n', [('GET', '/'), ('POST', '/items')]),
    'gcdwebserver': ('main.m', '#import <GCDWebServer/GCDWebServer.h>\nGCDWebServer* s = [[GCDWebServer alloc] init];\n[s addHandlerForMethod:@"GET" path:@"/hello" requestClass:[GCDWebServerRequest class] processBlock:^(id r) { return nil; }];\n[s addHandlerForMethod:@"POST" path:@"/items" requestClass:[GCDWebServerRequest class] processBlock:^(id r) { return nil; }];\n', [('GET', '/hello'), ('POST', '/items')]),
    'alchemy': ('App.swift', 'import Alchemy\n@main struct App: Application {\n  func boot() {\n    get("/hello") { req in "x" }\n    post("/items") { req in "y" }\n  }\n}\n', [('GET', '/hello'), ('POST', '/items')]),
    'webpy': ('app.py', 'import web\nurls = (\n    "/", "index",\n    "/users/(\\\\d+)", "user",\n)\nclass index:\n    def GET(self):\n        return "x"\nclass user:\n    def GET(self, id):\n        return id\n    def POST(self, id):\n        return id\n', [('GET', '/'), ('GET', '/users/{}'), ('POST', '/users/{}')]),
    'wfrest': ('main.cc', '#include "wfrest/HttpServer.h"\nint main() {\n  wfrest::HttpServer svr;\n  svr.GET("/hello", [](const wfrest::HttpReq *req, wfrest::HttpResp *resp) {});\n  svr.POST("/items", [](const wfrest::HttpReq *req, wfrest::HttpResp *resp) {});\n}\n', [('GET', '/hello'), ('POST', '/items')]),
    'cinatra': ('main.cpp', '#include "cinatra.hpp"\nint main() {\n  cinatra::http_server server(1);\n  server.set_http_handler<GET>("/", [](request& req, response& res) {});\n  server.set_http_handler<GET, POST>("/items", [](request& req, response& res) {});\n}\n', [('GET', '/'), ('GET', '/items'), ('POST', '/items')]),
}


@pytest.mark.parametrize("name", sorted(SNIPPETS3))
def test_third_batch_every_documented_route_is_found(tmp_path, name):
    rel, content, expected = SNIPPETS3[name]
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    got = {(e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]}
    want = {(m, p) for m, p in expected}
    if name in ("martini", "macaron", "lambda_api", "webpy"):
        want = {(m, p) for m, p in expected}
    assert want <= got, (name, sorted(want - got))


def test_rapidoid_controller_annotations_and_alchemy_attribute_routes(tmp_path):
    (tmp_path / "Books.java").write_text("""import org.rapidoid.annotation.*;
@Controller("/books")
public class Books {
    @GET public Object list() { return 1; }
    @GET("/{id}") public Object one(String id) { return 2; }
    @POST public Object add() { return 3; }
}
""")
    (tmp_path / "App.swift").write_text('import Alchemy\n@main struct App: Application {\n    @POST("/hello")\n    func hi(email: String) -> String { "x" }\n    @GET("/todos/:id")\n    func todos() -> Int { 1 }\n}\n')
    got = sorted((e["framework"], e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert ("rapidoid", "GET", "/books/list") in got and ("rapidoid", "GET", "/books/{id}") in got and ("rapidoid", "POST", "/books/add") in got
    assert ("alchemy", "POST", "/hello") in got and ("alchemy", "GET", "/todos/{id}") in got


# ---- fourth batch: the frameworks the ranked sweep surfaced ----
SNIPPETS4 = {
    'spock': ('Main.hs', 'import Web.Spock\nmain = runSpock 8080 $ spock cfg $ do\n  get root $ text "hi"\n  get "hello" $ text "x"\n  get ("users" <//> var) $ \\id -> text id\n  post ("users" <//> var <//> "items") $ \\id -> text id\n', [('GET', '/'), ('GET', '/hello'), ('GET', '/users/{param}'), ('POST', '/users/{param}/items')]),
    'ihp': ('Web/Types.hs', 'module Web.Types where\ndata PostsController\n    = PostsAction\n    | NewPostAction\n    | ShowPostAction { postId :: !(Id Post) }\n    | CreatePostAction\n    | UpdatePostAction { postId :: !(Id Post) }\n    | DeletePostAction { postId :: !(Id Post) }\n    deriving (Eq, Show)\ninstance AutoRoute PostsController\n', [('GET', '/Posts'), ('GET', '/NewPost'), ('GET', '/ShowPost'), ('POST', '/CreatePost'), ('POST', '/UpdatePost'), ('DELETE', '/DeletePost')]),
    'zotonic': ('priv/dispatch/dispatch', '[\n  {home, [], controller_template, [{template, "home.tpl"}]},\n  {article, ["article", id], controller_page, []},\n  {item, ["items", id, "edit"], controller_item, []}\n].\n', [('ANY', '/'), ('ANY', '/article/{id}'), ('ANY', '/items/{id}/edit')]),
    'jetzig': ('src/app/views/users.zig', 'const jetzig = @import("jetzig");\npub fn index(request: *jetzig.Request) !jetzig.View { return request.render(.ok); }\npub fn get(id: []const u8, request: *jetzig.Request) !jetzig.View { return request.render(.ok); }\npub fn post(request: *jetzig.Request) !jetzig.View { return request.render(.created); }\n', [('GET', '/users'), ('GET', '/users/{id}'), ('POST', '/users')]),
    'tokamak': ('main.zig', 'const tk = @import("tokamak");\nconst routes: []const tk.Route = &.{\n    .get("/", hello),\n    .post("/items/:id", make),\n};\n', [('GET', '/'), ('POST', '/items/{id}')]),
    'kara': ('Home.kt', 'package kara.demo\nimport kotlin.web.*\nobject Home {\n  @Get("/")\n  class Index : Request({ })\n  @Post("/items/:id")\n  class Make : Request({ })\n}\n', [('GET', '/'), ('POST', '/items/{id}')]),
    'xitrum': ('A.scala', 'import xitrum.Action\n@GET("articles/:id")\nclass ArticleShow extends Action { def execute() {} }\n@POST("articles")\nclass ArticleCreate extends Action { def execute() {} }\n', [('GET', '/articles/{id}'), ('POST', '/articles')]),
    'zkweb': ('HelloController.cs', 'using ZKWeb.Web;\npublic class HelloController : IController {\n  [Action("/")] public IActionResult Index() { return null; }\n  [Action("/hello", Method = "POST")] public IActionResult Hello() { return null; }\n}\n', [('ANY', '/'), ('POST', '/hello')]),
    'grapevine': ('Api.cs', 'using Grapevine;\n[RestResource(BasePath = "/api")]\npublic class Api {\n  [RestRoute("Get", "/test")] public void T() {}\n  [RestRoute("Post", "/items")] public void I() {}\n}\n', [('GET', '/api/test'), ('POST', '/api/items')]),
    'simplify': ('U.cs', 'using Simplify.Web;\n[Get("/users/{id}")]\npublic class UserController : Controller { }\n[Post("/users")]\npublic class MakeController : Controller { }\n', [('GET', '/users/{id}'), ('POST', '/users')]),
    'cutelyst': ('users.h', '#include <Cutelyst/Controller>\nclass Users : public Controller {\n  C_NAMESPACE("users")\n  C_ATTR(list, :Path :AutoArgs)\n  C_ATTR(show, :Path(\'/u\') :GET)\n  C_ATTR(make, :Local :POST)\n};\n', [('ANY', '/users'), ('GET', '/u'), ('POST', '/users/make')]),
    'frappe': ('apps/myapp/myapp/api.py', 'import frappe\n@frappe.whitelist()\ndef get_data():\n    return 1\n@frappe.whitelist(methods=["POST"])\ndef make(x):\n    return x\n', [('ANY', '/api/method/myapp.api.get_data'), ('POST', '/api/method/myapp.api.make')]),
    'marten': ('src/routes.cr', 'Marten.routes.draw do\n  path "/", HomeHandler, name: "home"\n  path "/articles/<id:int>", Articles::ShowHandler, name: "show"\n  path "/nested", NESTED, name: "n"\nend\n', [('ANY', '/'), ('ANY', '/articles/{id}')]),
    'spidergazelle': ('src/controllers/w.cr', 'class Welcome < Application\n  base "/api"\n  @[AC::Route::GET("/")]\n  def index\n  end\n  @[AC::Route::POST("/items/:id")]\n  def make\n  end\nend\n', [('GET', '/api'), ('POST', '/api/items/{id}')]),
    'coast': ('src/server.clj', '(ns server (:require [coast]))\n(def routes (coast/routes [:get "/" ::index]\n  [:post "/items/:id" ::make]))\n', [('GET', '/'), ('POST', '/items/{id}')]),
    'kelp': ('lib/MyApp.pm', "package MyApp;\nuse Kelp::Base;\nsub build {\n  my $self = shift;\n  my $r = $self->routes;\n  $r->add('/hello', 'hello');\n  $r->add([POST => '/items/:id'], 'make');\n}\n", [('ANY', '/hello'), ('POST', '/items/{id}')]),
    'volt': ('app/main/config/routes.rb', 'client "/about", action: "about"\nclient "/blog/{{ id }}", view: "blog/show"\nget "/api/x", controller: "x"\n', [('GET', '/about'), ('GET', '/blog/{id}'), ('GET', '/api/x')]),
    'alpas': ('routes.kt', 'import dev.alpas.routing.*\nfun Router.addRoutes() {\n  get("/") { "x" }\n  group("/api") {\n    post("/items") { "y" }\n  }\n}\n', [('GET', '/'), ('POST', '/api/items')]),
    'kweb': ('App.kt', 'import kweb.*\nfun main() { Kweb(port = 8080) { doc ->\n  doc.body { route {\n    path("/users/{id}") { params -> }\n    path("/") { }\n  } }\n} }\n', [('GET', '/users/{id}'), ('GET', '/')]),
    'pakyow': ('app.rb', 'Pakyow.app :x do\n  controller "/comments" do\n    get "/recent" do\n      send "x"\n    end\n    post "/" do\n      send "y"\n    end\n  end\nend\n', [('GET', '/comments/recent'), ('POST', '/comments')]),
    'openapi': ('openapi.yaml', 'openapi: 3.0.0\ninfo: {title: t, version: "1"}\nservers:\n  - url: https://api.example.com/v1\npaths:\n  /users:\n    get: {operationId: listUsers}\n    post: {operationId: makeUser}\n  /users/{id}:\n    delete: {operationId: rm}\n', [('GET', '/v1/users'), ('POST', '/v1/users'), ('DELETE', '/v1/users/{id}')]),
}


@pytest.mark.parametrize("name", sorted(SNIPPETS4))
def test_fourth_batch_every_documented_route_is_found(tmp_path, name):
    rel, content, expected = SNIPPETS4[name]
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    got = {(e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]}
    assert {(m, p) for m, p in expected} <= got, (name, sorted({(m, p) for m, p in expected} - got))


def test_ihp_autoroute_routes_say_they_come_from_the_naming_convention(tmp_path):
    rel, content, _ = SNIPPETS4["ihp"]
    (tmp_path / "Web").mkdir()
    (tmp_path / rel).write_text(content)
    eps = [e for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "ihp"]
    assert eps and all(e["unresolved"] and "convention" in e["note"] for e in eps)


def test_openapi_contract_base_path_swagger2_and_unparseable_files(tmp_path):
    (tmp_path / "swagger.json").write_text('{"swagger": "2.0", "basePath": "/api/v2", "paths": {"/pets": {"get": {}, "post": {}}, "/pets/{id}": {"delete": {}}}}')
    (tmp_path / "openapi.yaml").write_text("this: is: not: [valid")
    (tmp_path / "openapi-other.json").write_text('{"info": {}}')
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "openapi")
    assert got == [("DELETE", "/api/v2/pets/{id}"), ("GET", "/api/v2/pets"), ("POST", "/api/v2/pets")]


def test_rage_routes_are_read_by_the_rails_reader(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "routes.rb").write_text('Rage.routes.draw do\n  get "/users", to: "users#index"\n  namespace :api do\n    post "/items", to: "items#create"\n  end\nend\n')
    got = {(e["method"], e["path"].lstrip("/")) for e in map_api_endpoints(tmp_path)["endpoints"]}  # the Rails reader's paths may be relative
    assert got == {("GET", "users"), ("POST", "api/items")}


def test_sihl_named_routes_take_the_scope_of_the_choose_that_lists_them(tmp_path):
    (tmp_path / "routes.ml").write_text('''module Site = struct
  let hello = Sihl.Web.get "" Handler.Page.hello
end
module Api = struct
  let hello = Sihl.Web.get "" Handler.Api.hello
  let make = Sihl.Web.post "/items" Handler.Api.make
end
let router =
  Sihl.Web.(
    choose
      [ choose ~middlewares:[] [ Site.hello ]
      ; choose ~scope:"/api" ~middlewares:[] [ Api.hello; Api.make ]
      ; Sihl.Web.get "/health" Handler.health
      ])
''')
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert got == [("GET", "/"), ("GET", "/api"), ("GET", "/health"), ("POST", "/api/items")]


def test_blink_routes_and_groups(tmp_path):
    (tmp_path / "R.php").write_text("""<?php
use blink\\routing\\Router;
$router->get('/foo', 'foo_handler');
$router->post('/foo/{arg}', 'h');
$router->group('/rethink', function (Group $group) {
    $group->get('/php', 'php_handler');
});
$container->get('/not-a-route');
""")
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "blink")
    assert got == [("GET", "/foo"), ("GET", "/rethink/php"), ("POST", "/foo/{arg}")]


def test_yii_url_rules_read_string_pairs_only_and_not_rest_arrays(tmp_path):
    (tmp_path / "web.php").write_text("""<?php
return ['components' => ['urlManager' => ['rules' => [
    'about' => 'site/about',
    'GET users/<id:\\d+>' => 'user/view',
    '<controller:\\w+>/<action:\\w+>' => '<controller>/<action>',
    ['class' => 'yii\\rest\\UrlRule', 'controller' => 'user'],
]]]];
""")
    got = sorted((e["framework"], e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "yii_url_rules")
    assert got == [("yii_url_rules", "ANY", "/about"), ("yii_url_rules", "ANY", "/{controller}/{action}"), ("yii_url_rules", "GET", "/users/{id}")]


def test_yii_url_rules_read_pattern_arrays_and_luya_module_url_rules(tmp_path):
    (tmp_path / "web.php").write_text("""<?php
return ['components' => ['urlManager' => ['rules' => [
    ['pattern' => 'posts/<id:\\d+>', 'route' => 'post/view', 'verb' => 'GET'],
    ['pattern' => 'posts', 'route' => 'post/create', 'verb' => ['POST', 'PUT']],
    ['class' => 'yii\\rest\\UrlRule', 'controller' => 'user'],
]]]];
""")
    (tmp_path / "Module.php").write_text("""<?php
namespace app\\modules\\news\\frontend;
class Module extends \\luya\\base\\Module
{
    public $urlRules = [
        'news/<id:\\d+>/<title:[a-z\\-]+>' => 'news/default/detail',
        ['pattern' => 'news/archive', 'route' => 'news/default/archive', 'composition' => ['de' => 'news/archiv']],
    ];
    public $tags = ['news' => 'module/news'];
}
""")
    got = sorted((e["method"], e["path"], e["file"]) for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "yii_url_rules")
    assert got == [
        ("ANY", "/news/archive", "Module.php"),
        ("ANY", "/news/{id}/{title}", "Module.php"),
        ("GET", "/posts/{id}", "web.php"),
        ("POST", "/posts", "web.php"),
        ("PUT", "/posts", "web.php"),
    ]


def test_tapak_typed_routes(tmp_path):
    (tmp_path / "routes.ml").write_text('''open Tapak
let routes =
  [ get (s "baseline" / str) >> pure (fun r -> ok r)
  ; post (s "users" / int / s "items") >> pure (fun i -> ok i)
  ; get nil >> pure (ok "root")
  ; (* get (s "no") >> x *)
  ]
''')
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "tapak")
    assert got == [("GET", "/baseline/{param}"), ("POST", "/users/{param}/items")]


def test_grapevine_four_named_argument_routes(tmp_path):
    (tmp_path / "R.cs").write_text('''using Grapevine;
public class R {
    [RestRoute(HttpMethod = HttpMethod.GET, PathInfo = "/stuff")] public void A() {}
    [RestRoute(HttpMethod = HttpMethod.POST, PathInfo = "/stuff/[0-9]+")] public void B() {}
    [RestRoute(HttpMethod = HttpMethod.ALL, PathInfo = "^.*$")] public void C() {}
}
''')
    got = sorted((e["method"], e["path"], e["unresolved"]) for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "grapevine")
    assert got == [("ANY", "^.*$", True), ("GET", "/stuff", False), ("POST", "/stuff/[0-9]+", True)]


def _thinkphp_routes(root, body=None, header="use think\\facade\\Route;\n", rel="route/app.php"):
    if body is not None:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("<?php\n" + header + body)
    eps = map_api_endpoints(root)["endpoints"]
    assert {e["framework"] for e in eps} <= {"thinkphp"}  # no other reader lists the same calls
    return sorted(((e["method"], e["path"], e["unresolved"]) for e in eps), key=lambda route: (route[1], route[0] or ""))


def test_thinkphp_verbs_rule_methods_groups_and_variables(tmp_path):
    got = _thinkphp_routes(tmp_path, """
Route::get('think', function () { return 'hello'; });
Route::get('hello/:name$', 'index/hello');
Route::rule('new/<id>', 'News/read', 'GET|post');
Route::rule('about/[:lang]', 'index/about');
Route::rule('all', 'index/all', '*');
Route::group('admin', function () {
    Route::group(function () {
        Route::delete('/user/<id?>', 'User/delete');
    });
    Route::any('ping', 'index/ping')->middleware('auth');
})->prefix('admin.')->middleware('admin');
Route::group(['name' => 'blog', 'prefix' => 'index/blog/', 'ext' => 'html'], function () {
    Route::post('', 'save');
});
Route::group(['prefix' => 'index/feed/'], fn() => Route::put('feed', 'update'));
Route::view('welcome', 'index/welcome');
Route::redirect('old/:id', '/new/:id', 302);
Route::miss('index/miss');
""")
    assert got == [
        ("ANY", "/about/{lang?}", False),
        ("ANY", "/admin/ping", False),
        ("DELETE", "/admin/user/{id?}", False),
        ("ANY", "/all", False),
        ("POST", "/blog", False),
        ("PUT", "/feed", False),
        ("GET", "/hello/{name}", False),
        ("GET", "/new/{id}", False),
        ("POST", "/new/{id}", False),
        ("ANY", "/old/{id}", False),
        ("GET", "/think", False),
        ("GET", "/welcome", False),
    ]  # a group's `prefix` is put before the route address (`index/blog/save`): it is no part of the path


def test_thinkphp_resource_routes_follow_the_framework_table(tmp_path):
    got = _thinkphp_routes(tmp_path, """
Route::resource('blog', 'Blog');
Route::resource('blog.comment', 'Comment')->only(['index', "read"])->middleware('auth');
Route::resource('tag', 'Tag')->except(['create', 'edit', 'delete']);
Route::resource('user', 'User', ['only' => ['save']]);
Route::resource('photo', 'Photo', function () {
    Route::get('likes', 'Photo/likes');
})->only(['index']);
""")
    assert got == [
        ("GET", "/blog", False), ("POST", "/blog", False),
        ("GET", "/blog/create", False),
        ("GET", "/blog/{blog_id}/comment", False),
        ("GET", "/blog/{blog_id}/comment/{id}", False),
        ("DELETE", "/blog/{id}", False), ("GET", "/blog/{id}", False), ("PUT", "/blog/{id}", False),
        ("GET", "/blog/{id}/edit", False),
        ("GET", "/photo", False),
        ("GET", "/photo/{id}/likes", False),
        ("GET", "/tag", False), ("POST", "/tag", False),
        ("GET", "/tag/{id}", False), ("PUT", "/tag/{id}", False),
        ("POST", "/user", False),
    ]


def test_thinkphp_values_that_are_not_string_literals_are_not_guessed(tmp_path):
    got = _thinkphp_routes(tmp_path, """
Route::group($name, function () {
    Route::get('list', 'Item/index');
});
Route::rule('pay', 'Pay/index', $methods);
Route::resource('blog', 'Blog')->only($actions);
Route::get($path, 'Page/read');
Route::get("api/$version/users", 'User/index');
""")
    # A rule that is not a literal is not listed at all; the others keep what the file does say.
    assert got == [(None, "/blog", True), ("GET", "/list", True), (None, "/pay", True)]


def test_thinkphp_5_1_route_file_that_imports_nothing_is_read_beside_the_think_console(tmp_path):
    (tmp_path / "think").write_text("#!/usr/bin/env php\n<?php\n")
    body = "Route::get('hello/:name', 'index/hello');\nreturn [];\n"
    assert _thinkphp_routes(tmp_path, body, header="", rel="route/route.php") == [("GET", "/hello/{name}", False)]


@pytest.mark.parametrize("console, header, rel", [
    (False, "", "route/route.php"),  # a `route` directory of some other project
    (True, "", "application/index/controller/Index.php"),  # the alias is used outside the route files, where nothing is registered
    (True, "use Illuminate\\Support\\Facades\\Route;\n", "route/route.php"),  # another framework's Route
])
def test_a_route_call_that_is_not_known_to_be_thinkphp_is_not_read_as_one(tmp_path, console, header, rel):
    if console:
        (tmp_path / "think").write_text("#!/usr/bin/env php\n<?php\n")
    assert _thinkphp_routes(tmp_path, "Route::get('hello/:name', 'index/hello');\n", header=header, rel=rel) == []


def _write_thinkphp_multi_app(root, multi_app=True):
    require = {"topthink/framework": "^8.0", **({"topthink/think-multi-app": "^1.0"} if multi_app else {})}
    (root / "composer.json").write_text(json.dumps({"require": require}))
    (root / "app" / "admin" / "route").mkdir(parents=True, exist_ok=True)
    (root / "app" / "admin" / "route" / "app.php").write_text("""<?php
use think\\facade\\Route;
use app\\admin\\controller\\ArticleController;
Route::group('cms', function () {
    Route::resource('article', ArticleController::class)->only(['index']);
    Route::put('article/relation/:id', [ArticleController::class, 'relation']);
});
""")
    (root / "route").mkdir(exist_ok=True)
    (root / "route" / "app.php").write_text("<?php\nuse think\\facade\\Route;\nRoute::get('hello/:name', 'index/hello');\n")


def test_thinkphp_multi_app_route_files_answer_under_the_name_of_their_application(tmp_path):
    _write_thinkphp_multi_app(tmp_path)
    # Only `app/<name>/route` is an application's: the extension does not load a route folder anywhere else under a name.
    (tmp_path / "addons" / "shop" / "route").mkdir(parents=True)
    (tmp_path / "addons" / "shop" / "route" / "app.php").write_text("<?php\nuse think\\facade\\Route;\nRoute::get('cart', 'Cart/index');\n")
    eps = [e for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "thinkphp"]
    assert sorted((e["method"], e["path"], e["handler"], e["file"]) for e in eps) == [
        ("GET", "/admin/cms/article", "ArticleController::class/index", "app/admin/route/app.php"),
        ("GET", "/cart", "Cart/index", "addons/shop/route/app.php"),
        ("GET", "/hello/{name}", "index/hello", "route/app.php"),
        ("PUT", "/admin/cms/article/relation/{id}", "unknown", "app/admin/route/app.php"),
    ]
    notes = {e["file"]: e["note"] for e in eps}
    assert notes == {"app/admin/route/app.php": "app/admin/route: assumes think-multi-app's default /admin prefix", "route/app.php": None,
                     "addons/shop/route/app.php": None}
    assert not any(e["unresolved"] for e in eps)


def test_thinkphp_route_file_under_app_is_not_prefixed_without_the_multi_app_extension(tmp_path):
    _write_thinkphp_multi_app(tmp_path, multi_app=False)
    assert _thinkphp_routes(tmp_path) == [("GET", "/cms/article", False), ("PUT", "/cms/article/relation/{id}", False), ("GET", "/hello/{name}", False)]


def test_thinkphp_route_file_is_not_reused_from_the_cache_when_composer_json_changed(tmp_path):
    _write_thinkphp_multi_app(tmp_path)
    cached = [e for e in map_api_endpoints(tmp_path)["endpoints"] if e["file"] == "app/admin/route/app.php"]
    assert sorted(e["path"] for e in cached) == ["/admin/cms/article", "/admin/cms/article/relation/{id}"]
    _write_thinkphp_multi_app(tmp_path, multi_app=False)  # the route file itself is unchanged
    again = map_api_endpoints(tmp_path, unchanged_endpoints={"app/admin/route/app.php": cached})["endpoints"]
    assert sorted(e["path"] for e in again if e["file"] == "app/admin/route/app.php") == ["/cms/article", "/cms/article/relation/{id}"]



def _hyperf_routes(tmp_path, files):
    for rel, content in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(content)
    eps = map_api_endpoints(tmp_path)["endpoints"]
    assert {e["framework"] for e in eps} <= {"hyperf"}  # no other reader lists the same routes
    return sorted(((e["method"], e["path"], e["unresolved"]) for e in eps), key=lambda route: (route[1], route[0] or ""))


def test_hyperf_route_file_verbs_add_route_groups_and_servers(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "routes.php").write_text(r"""<?php
use Hyperf\HttpServer\Router\Router;

Router::addRoute(['GET', 'POST', 'HEAD'], '/', 'App\Controller\IndexController@index');
Router::addRoute('patch', '/settings', [\App\Controller\SettingController::class, 'update']);
Router::get('/favicon.ico', function () { return ''; });
Router::addGroup('/user/', function () {
    Router::get('index', 'App\Controller\UserController@index');
    Router::addGroup('{id:\d+}', function () {
        Router::delete('', 'App\Controller\UserController@delete');
        Router::put('/name[/{name:[a-z]+}]', 'App\Controller\UserController@rename');
    });
}, ['middleware' => [AuthMiddleware::class]]);
Router::addServer('ws', function () {
    Router::get('/chat', 'App\Controller\WebSocketController');
});
""")
    eps = map_api_endpoints(tmp_path)["endpoints"]
    assert {e["framework"] for e in eps} == {"hyperf"}
    assert sorted(((e["method"], e["path"], e["unresolved"]) for e in eps), key=lambda r: (r[1], r[0])) == [
        ("GET", "/", False), ("HEAD", "/", False), ("POST", "/", False),
        ("GET", "/chat", False),
        ("GET", "/favicon.ico", False),
        ("PATCH", "/settings", False),
        ("GET", "/user/index", False),
        ("DELETE", "/user/{id}", False),
        ("PUT", "/user/{id}/name", False),  # FastRoute registers the route with and without its optional tail
        ("PUT", "/user/{id}/name/{name}", False),
    ]
    notes = {e["path"]: e["note"] for e in eps}
    assert notes["/chat"] == "registered on the Hyperf server 'ws', not the http one" and notes["/user/index"] is None
    assert {e["path"]: e["handler"] for e in eps}["/settings"] == r"App\Controller\SettingController@update"


def test_hyperf_controller_mappings_follow_the_dispatcher_factory(tmp_path):
    # the cases of hyperf/http-server's own DispatcherFactoryTest, written as annotations
    got = _hyperf_routes(tmp_path, {"app/Controller/Admin/UserAuthController.php": r"""<?php
namespace App\Controller\Admin;

use Hyperf\HttpServer\Annotation\Controller;
use Hyperf\HttpServer\Annotation\GetMapping;
use Hyperf\HttpServer\Annotation\PostMapping;
use Hyperf\HttpServer\Annotation\PutMapping;
use Hyperf\HttpServer\Annotation\RequestMapping;

#[Controller]
class UserAuthController
{
    #[GetMapping(path: "list")]
    public function list() {}

    #[RequestMapping(path: "save", methods: "post, put")]
    public function save() {}

    #[RequestMapping("any")]
    public function any() {}

    #[RequestMapping(path: "find", methods: [RequestMapping::GET, "delete"])]
    public function find() {}

    public function helper() {}
}

#[Controller('/')]
class SlashController
{
    #[GetMapping('')]
    #[PostMapping('demo2')]
    #[PutMapping('/demo')]
    public function demo() {}
}

#[Controller(prefix: 'test', server: 'admin')]
class TestController
{
    #[GetMapping]
    public function userInfo() {}

    #[GetMapping()]
    public function BookInfo() {}
}
"""})
    assert got == [
        ("GET", "/", False),
        ("GET", "/admin/user_auth/any", False), ("POST", "/admin/user_auth/any", False),  # a controller without a prefix: its class name
        ("DELETE", "/admin/user_auth/find", False), ("GET", "/admin/user_auth/find", False),
        ("GET", "/admin/user_auth/list", False),
        ("POST", "/admin/user_auth/save", False), ("PUT", "/admin/user_auth/save", False),
        ("PUT", "/demo", False), ("POST", "/demo2", False),
        ("GET", "/test/book_info", False), ("GET", "/test/user_info", False),
    ]
    notes = {e["path"]: e["note"] for e in map_api_endpoints(tmp_path)["endpoints"]}
    assert notes["/test/user_info"] == "registered on the Hyperf server 'admin', not the http one" and notes["/demo"] is None


def test_hyperf_docblock_annotations_and_auto_controllers(tmp_path):
    got = _hyperf_routes(tmp_path, {
        "app/Controller/Auth/UserController.php": r"""<?php
namespace App\Controller\Auth;

use Hyperf\HttpServer\Annotation\Controller;
use Hyperf\HttpServer\Annotation\Middleware;
use Hyperf\HttpServer\Annotation\Middlewares;
use Hyperf\HttpServer\Annotation\RequestMapping;
use Hyperf\HttpServer\Annotation\GetMapping;

/**
 * Class UserController
 * @Controller(prefix="setting/user")
 */
class UserController
{
    /**
     * @RequestMapping(path="list", methods="get")
     * @Middlewares({
     *     @Middleware(RequestMiddleware::class),
     *     @Middleware(PermissionMiddleware::class)
     * })
     */
    public function index() {}

    /**
     * @RequestMapping(path="update/{id}", methods={"PUT", "PATCH"})
     */
    public function update(int $id) {}

    /**
     * @GetMapping(path="/home")
     */
    public function home() {}
}
""",
        "app/Controller/IndexController.php": r"""<?php
namespace App\Controller;

use Hyperf\HttpServer\Annotation\AutoController;

/**
 * @AutoController(prefix="game")
 */
class IndexController
{
    public function __construct() {}

    public function index() {}

    public static function rank() {}

    protected function helper() {}

    private function secret() {}
}

#[AutoController(defaultMethods: ['GET'])]
class PingController
{
    function ping() {}
}
""",
    })
    assert got == [
        ("GET", "/game", False), ("HEAD", "/game", False), ("POST", "/game", False),  # `index` answers at the prefix too
        ("GET", "/game/index", False), ("HEAD", "/game/index", False), ("POST", "/game/index", False),
        ("GET", "/game/rank", False), ("HEAD", "/game/rank", False), ("POST", "/game/rank", False),
        ("GET", "/home", False),
        ("GET", "/ping/ping", False),
        ("GET", "/setting/user/list", False),
        ("PATCH", "/setting/user/update/{id}", False), ("PUT", "/setting/user/update/{id}", False),
    ]


def test_hyperf_values_that_are_not_string_literals_are_not_guessed(tmp_path):
    got = _hyperf_routes(tmp_path, {
        "config/routes.php": r"""<?php
use Hyperf\HttpServer\Router\Router;

Router::addGroup($prefix, function () {
    Router::get('/users', 'App\Controller\UserController@index');
});
Router::addRoute($methods, '/any', 'App\Controller\IndexController@any');
Router::addRoute([], '/none', 'App\Controller\IndexController@none');
Router::get("/hello/{$name}", 'App\Controller\IndexController@hello');
Router::get($path, 'App\Controller\IndexController@path');
""",
        "app/Controller/ApiController.php": r"""<?php
namespace App\Controller;

use Hyperf\HttpServer\Annotation\AutoController;
use Hyperf\HttpServer\Annotation\Controller;
use Hyperf\HttpServer\Annotation\GetMapping;
use Hyperf\HttpServer\Annotation\RequestMapping;

#[Controller(prefix: self::PREFIX)]
class ApiController
{
    #[GetMapping(path: "items")]
    public function items() {}

    #[GetMapping(path: "/health")]
    public function health() {}

    #[GetMapping(path: self::DETAIL)]
    public function detail() {}

    #[RequestMapping(path: "save", methods: self::METHODS)]
    public function save() {}

    #[RequestMapping(path: "empty", methods: "")]
    public function empty() {}
}

#[AutoController(defaultMethods: [])]
class NoneController
{
    public function index() {}
}
""",
    })
    assert got == [
        (None, "/any", True),
        ("GET", "/health", False),  # an absolute mapping path does not use the prefix
        ("GET", "/items", True),
        (None, "/save", True),
        ("GET", "/users", True),
    ]  # an empty method list registers nothing (`addRoute([], ..)`; Hyperf refuses an empty RequestMapping at boot)


@pytest.mark.parametrize("rel, content", [
    ("config/routes.php", "<?php\nuse Some\\Other\\Router;\nRouter::get('/x', 'h');\n"),
    ("app/Controller/A.php", ("<?php\nnamespace App\\Controller;\nuse Other\\Annotation\\Controller;\nuse Other\\Annotation\\GetMapping;\n"
                              "#[Controller(prefix: '/a')]\nclass A { #[GetMapping(path: 'b')] public function b() {} }\n")),
])
def test_a_router_call_or_mapping_that_is_not_hyperfs_is_not_read_as_one(tmp_path, rel, content):
    assert _hyperf_routes(tmp_path, {rel: content}) == []


def test_hyperf_array_callable_handlers_match_annotation_handlers_and_inheriting_auto_controllers_say_so(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "routes.php").write_text(r"""<?php
use Hyperf\HttpServer\Router\Router;

Router::get('/b', [App\Controller\B::class, 'c']);
Router::get('/odd', [$controller, 'c']);
""")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "UserController.php").write_text(r"""<?php
namespace App;
use Hyperf\HttpServer\Annotation\AutoController;

#[AutoController(prefix: 'user')]
class UserController extends BaseController
{
    public function list() {}
}

#[AutoController(prefix: 'plain')]
class PlainController implements \Countable
{
    public function show() {}
}
""")
    eps = {e["path"]: e for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "hyperf"}
    assert "parent" not in (eps["/plain/show"]["note"] or "")  # `implements` is not a parent class
    assert eps["/b"]["handler"] == "App\\Controller\\B@c"
    assert eps["/odd"]["handler"] == "[$controller,'c']"
    assert "parent" in eps["/user/list"]["note"]


def test_reitit_nested_routes_after_siblings_or_middleware_do_not_emit_unprefixed_duplicates():
    from aletheore.more_text_routes import _reitit

    routes = '["/api" {:middleware [[wrap-auth]]} ["/users" {:get list}] ["/users/:id" {:delete rm}]]'
    got = [(e["method"], e["path"]) for e in _reitit(routes, "w.clj")]
    assert got == [("GET", "/api/users"), ("DELETE", "/api/users/{id}")]


def _huma_routes(tmp_path, code: str, filename: str = "main.go"):
    (tmp_path / filename).write_text(code)
    return [
        (e["method"], e["path"], e["handler"], e["unresolved"], e["note"])
        for e in map_api_endpoints(tmp_path)["endpoints"]
        if e["framework"] == "huma"
    ]


def test_huma_shorthand_and_register_and_groups(tmp_path):
    got = _huma_routes(tmp_path, """package main
import (
    "context"
    "net/http"
    "github.com/danielgtaylor/huma/v2"
    "github.com/danielgtaylor/huma/v2/mcp"
)
func setup(api huma.API) {
    huma.Get(api, "/health", health)
    huma.Post(api, "/items", func(ctx context.Context, in *struct{}) (*struct{}, error) {
        return nil, nil
    })
    v1 := huma.NewGroup(api, "/v1")
    users := huma.NewGroup(v1, "/users", "/v2")
    huma.Delete(v1, "/items/{id}", deleteItem)
    huma.Register(users, huma.Operation{
        OperationID: "get-user",
        Method:      http.MethodGet,
        Path:        "/{id}",
    }, getUser)
    huma.Register(api, mcp.WithTool(huma.Operation{
        OperationID: "reset",
        Method:      "post",
        Path:        "/admin/reset",
    }, mcp.WithName("admin_reset")), reset)
}
""")
    assert got == [
        ("GET", "/health", "health", False, None),
        ("POST", "/items", "<inline handler>", False, None),
        ("DELETE", "/v1/items/{id}", "deleteItem", False, None),
        ("GET", "/v1/users/{id}", "getUser", False, None),
        ("GET", "/v1/v2/{id}", "getUser", False, None),
        ("POST", "/admin/reset", "reset", False, None),
    ]


def test_huma_alias_and_unresolved_group_and_method(tmp_path):
    got = _huma_routes(tmp_path, """package main
import (
    h "github.com/danielgtaylor/huma/v2"
)
func setup(api h.API, prefix string, method string) {
    dyn := h.NewGroup(api, prefix)
    h.Get(dyn, "/things", listThings)
    h.Register(api, h.Operation{
        Method: method,
        Path:   "/dynamic-method",
    }, dynHandler)
}
""")
    assert got == [
        ("GET", "/things", "listThings", True, "group prefix is not a string literal"),
        (None, "/dynamic-method", "dynHandler", True, "the Method is not a net/http constant or a string literal"),
    ]


def test_huma_adapter_only_import_is_ignored(tmp_path):
    got = _huma_routes(tmp_path, """package main
import (
    "github.com/danielgtaylor/huma/v2/adapters/humachi"
)
func setup(api interface{}) {
    _ = humachi.New
    huma.Get(api, "/not-huma", handler)
}
""")
    assert got == []



_HUMA_HEAD = 'package main\nimport "github.com/danielgtaylor/huma/v2"\n'


def _huma_paths(tmp_path, body: str):
    return [(p, u) for _, p, _, u, _ in _huma_routes(tmp_path, _HUMA_HEAD + body)]


def test_huma_skips_comments_between_arguments(tmp_path):
    assert _huma_paths(tmp_path, """func setup(api huma.API) {
    huma.Get(api, /* route */ "/x", h)
    g := huma.NewGroup(api, /* prefix */ "/v1")
    huma.Register(g, /* op */ huma.Operation{Method: "GET", Path: /* p */ "/y"}, h)
}
""") == [("/x", False), ("/v1/y", False)]


def test_huma_group_keeps_trailing_slashes(tmp_path):
    assert _huma_paths(tmp_path, """func setup(api huma.API) {
    g := huma.NewGroup(api, "/v1")
    huma.Get(g, "/", h)
    huma.Get(g, "/items/", h)
}
""") == [("/v1/", False), ("/v1/items/", False)]


def test_huma_unknown_wrapper_is_unresolved(tmp_path):
    assert _huma_paths(tmp_path, """func setup(api huma.API) {
    huma.Register(api, wrap(huma.Operation{Method: "GET", Path: "/a"}), h)
}
""") == [("/a", True)]


def test_huma_var_assignment_and_inline_groups(tmp_path):
    assert _huma_paths(tmp_path, """func setup(api huma.API) {
    var g = huma.NewGroup(api, "/v1")
    huma.Get(g, "/x", h)
    g = huma.NewGroup(api, "/v2")
    huma.Get(g, "/y", h)
    huma.Get(huma.NewGroup(api, "/in"), "/z", h)
    huma.Get(huma.NewGroup(huma.NewGroup(api, "/a"), "/b"), "/c", h)
}
""") == [("/v1/x", False), ("/v2/y", False), ("/in/z", False), ("/a/b/c", False)]


def test_huma_group_bindings_follow_block_scope(tmp_path):
    assert _huma_paths(tmp_path, """func setup(api huma.API, on bool) {
    g := huma.NewGroup(api, "/v1")
    huma.Get(g, "/before", h)
    {
        g := huma.NewGroup(api, "/admin")
        huma.Get(g, "/inside", h)
    }
    huma.Get(g, "/after", h)
    if on {
        g = huma.NewGroup(api, "/maybe")
    }
    huma.Get(g, "/later", h)
}
""") == [("/v1/before", False), ("/admin/inside", False), ("/v1/after", False), ("/maybe/later", True)]


def test_huma_v1_import_is_not_claimed(tmp_path):
    assert _huma_routes(tmp_path, """package main
import "github.com/danielgtaylor/huma"
func setup() { huma.Get(api, "/x", h) }
""") == []
