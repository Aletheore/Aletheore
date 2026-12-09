"""Framework coverage from quickstart-style snippets.

`COVERED` frameworks were found by the scanner's own extractors before the rule engine had any rule for them: they are pinned here so a
change cannot lose them. `RULED` frameworks found nothing before; each now has a rule in `route_rules.RULES`. The snippets follow each
framework's documentation and were written by us, not taken from a real repository, so this proves the rule reads the documented shape,
not that real applications are covered.
"""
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
    'flight': ('index.php', "<?php\nrequire 'flight/Flight.php';\nFlight::route('/', function(){ echo 'hi'; });\nFlight::route('GET /users/@id', function($id){});\nFlight::route('POST /users', function(){});\n", [('GET', '/users/@id'), ('POST', '/users')]),
    'fatfree': ('index.php', "<?php\n$f3 = Base::instance();\n$f3->route('GET /brew', 'Brew->get');\n$f3->route('POST /brew/@count', function($f3){});\n", [('GET', '/brew'), ('POST', '/brew/@count')]),
    'phalcon': ('index.php', "<?php\nuse Phalcon\\Mvc\\Micro;\n$app = new Micro();\n$app->get('/api/robots', function () {});\n$app->post('/api/robots', function () {});\n", [('GET', '/api/robots'), ('POST', '/api/robots')]),
    'hummingbird': ('App.swift', 'import Hummingbird\nfunc build() {\n    let router = Router()\n    router.get("hello") { _, _ in "Hello" }\n    router.post("items") { request, _ in "x" }\n}\n', [('GET', '/hello'), ('POST', '/items')]),
    'kitura': ('main.swift', 'import Kitura\nlet router = Router()\nrouter.get("/hello") { request, response, next in response.send("x"); next() }\nrouter.post("/items") { request, response, next in next() }\n', [('GET', '/hello'), ('POST', '/items')]),
    'vertx_kotlin': ('V.kt', 'import io.vertx.ext.web.Router\nfun f(vertx: io.vertx.core.Vertx) {\n  val router = Router.router(vertx)\n  router.get("/products/:id").handler { ctx -> ctx.end("x") }\n}\n', [('GET', '/products/:id')]),
    'robyn': ('app.py', 'from robyn import Robyn\napp = Robyn(__file__)\n@app.get("/")\nasync def index(request):\n    return "x"\n@app.post("/items")\nasync def create(request):\n    return "y"\n', [('GET', '/'), ('POST', '/items')]),
    'hug': ('api.py', 'import hug\n@hug.get("/happy_birthday")\ndef happy(name):\n    return name\n@hug.post("/items")\ndef make():\n    return 1\n', [('GET', '/happy_birthday'), ('POST', '/items')]),
    'bottle': ('app.py', 'from bottle import route, run, post\n@route("/hello/<name>")\ndef hello(name):\n    return name\n@post("/items")\ndef items():\n    return 1\n', [('GET', '/hello/<name>'), ('POST', '/items')]),
    'revel': ('conf/routes', '# Routes\nGET     /                     App.Index\nGET     /hotels/:id           Hotels.Show\nPOST    /hotels               Hotels.Save\n*       /:controller/:action  :controller.:action\n', [('GET', '/'), ('GET', '/hotels/:id'), ('POST', '/hotels')]),
}
RULED = ['fatfree', 'flight', 'helidon', 'iris', 'jooby', 'nancy', 'phalcon', 'poem', 'ratpack', 'revel', 'sails', 'salvo', 'spark', 'tide', 'vertx', 'vertx_kotlin']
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


def test_salvo_nested_routers_are_flagged_not_trusted(tmp_path):
    (tmp_path / "main.rs").write_text('use salvo::prelude::*;\nfn r() { Router::with_path("api").push(Router::with_path("x").get(h)); }\n')
    assert all(e["unresolved"] for e in map_api_endpoints(tmp_path)["endpoints"])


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
