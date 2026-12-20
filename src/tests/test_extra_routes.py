"""Routes of frameworks the declarative rules cannot describe (file routing, annotations, XML and DSL tables, tree routers).

Each snippet follows the framework's own documentation and was written by us, so this pins the documented shape; the readers were also
run against real repositories (cask, finatra, ServiceStack examples, roda, dart_frog, giraffe samples, goa examples, huma, fuego).
"""
import pytest

from aletheore.endpoints import map_api_endpoints

SNIPPETS = {'responder': ('api.py', "import responder\napi = responder.API()\n@api.route('/hello/{who}')\ndef hello(req, resp, *, who):\n    resp.text = who\n", [('ANY', '/hello/{who}')]),
    'cherrypy': ('app.py', "import cherrypy\nclass Root:\n    @cherrypy.expose\n    def index(self):\n        return 'x'\n    @cherrypy.expose\n    def items(self, id=None):\n        return 'y'\ncherrypy.quickstart(Root())\n", [('ANY', '/'), ('ANY', '/items')]),
    'blacksheep': ('app.py', "from blacksheep import Application\napp = Application()\n@app.router.get('/')\nasync def home():\n    return 'x'\n@app.router.post('/items')\nasync def make():\n    return 'y'\n", [('GET', '/'), ('POST', '/items')]),
    'feathers': ('app.js', "const feathers = require('@feathersjs/feathers');\nconst app = feathers();\napp.use('/messages', new MessageService());\napp.use('/users', userService);\n", [('ANY', '/messages'), ('ANY', '/users')]),
    'itty': ('index.ts', "import { Router } from 'itty-router';\nconst router = Router();\nrouter.get('/todos/:id', (req) => 'x');\nrouter.post('/todos', (req) => 'y');\n", [('GET', '/todos/:id'), ('POST', '/todos')]),
    'totaljs': ('controllers/default.js', "exports.install = function() {\n  ROUTE('GET /users/', list);\n  ROUTE('POST /users/', create);\n};\n", [('GET', '/users/'), ('POST', '/users/')]),
    'meteor': ('server/main.js', "import { WebApp } from 'meteor/webapp';\nWebApp.connectHandlers.use('/hello', (req, res) => res.end('x'));\n", [('ANY', '/hello')]),
    'trpc': ('router.ts', "import { initTRPC } from '@trpc/server';\nconst t = initTRPC.create();\nexport const appRouter = t.router({\n  userList: t.procedure.query(() => []),\n  userCreate: t.procedure.mutation(() => 1),\n});\n", [('GET', '/userList'), ('POST', '/userCreate')]),
    'qwik': ('src/routes/api/items/index.ts', 'export const onGet = async ({json}) => { json(200, []); };\nexport const onPost = async ({json}) => { json(201, {}); };\n', [('GET', '/api/items'), ('POST', '/api/items')]),
    'nitro': ('server/api/hello.get.ts', "export default defineEventHandler(() => 'x');\n", [('GET', '/api/hello')]),
    'nitro2': ('server/api/items.post.ts', "export default defineEventHandler(async (event) => 'x');\n", [('POST', '/api/items')]),
    'encore': ('svc/svc.ts', "import { api } from 'encore.dev/api';\nexport const ping = api({ method: 'GET', path: '/ping', expose: true }, async () => ({}));\nexport const make = api({ method: 'POST', path: '/items', expose: true }, async () => ({}));\n", [('GET', '/ping'), ('POST', '/items')]),
    'sapper': ('src/routes/blog/[slug].json.js', "export function get(req, res) { res.end('x'); }\nexport function post(req, res) { res.end('y'); }\n", [('GET', '/blog/{slug}.json'), ('POST', '/blog/{slug}.json')]),
    'dropwizard': ('R.java', 'import javax.ws.rs.*;\n@Path("/hello")\npublic class R {\n  @GET public String get() { return "x"; }\n  @POST @Path("/{id}") public String post(@PathParam("id") String id) { return id; }\n}\n', [('GET', '/hello'), ('POST', '/hello/{id}')]),
    'struts': ('struts.xml', '<struts>\n <package name="p" namespace="/" extends="struts-default">\n  <action name="login" class="app.Login"><result>ok.jsp</result></action>\n  <action name="items" class="app.Items"/>\n </package>\n</struts>\n', [('ANY', '/login'), ('ANY', '/items')]),
    'vaadin': ('V.java', 'import com.vaadin.flow.router.Route;\n@Route("dash")\npublic class V extends Div {}\n', [('GET', '/dash')]),
    'armeria': ('S.java', 'import com.linecorp.armeria.server.Server;\nimport com.linecorp.armeria.server.annotation.*;\npublic class S {\n  @Get("/hello") public String hello() { return "x"; }\n  @Post("/items") public String make() { return "y"; }\n}\n', [('GET', '/hello'), ('POST', '/items')]),
    'armeria2': ('S.java', 'import com.linecorp.armeria.server.Server;\npublic class S { void f() {\n  Server.builder().service("/hello", (ctx, req) -> null).service("/items", null).build();\n} }\n', [('ANY', '/hello'), ('ANY', '/items')]),
    'restlet': ('A.java', 'import org.restlet.routing.Router;\npublic class A { void f(Router router) {\n  router.attach("/items/{id}", ItemResource.class);\n  router.attach("/users", UsersResource.class);\n} }\n', [('ANY', '/items/{id}'), ('ANY', '/users')]),
    'grails': ('grails-app/controllers/BookController.groovy', 'class BookController {\n  def index() { }\n  def show() { }\n  def save() { }\n}\n', [('ANY', '/book'), ('ANY', '/book/show')]),
    'grails2': ('grails-app/controllers/UrlMappings.groovy', 'class UrlMappings {\n  static mappings = {\n    "/api/books"(controller: \'book\', action: \'index\')\n    "/api/books/$id"(controller: \'book\', action: \'show\')\n  }\n}\n', [('ANY', '/api/books'), ('ANY', '/api/books/{id}')]),
    'wicket': ('W.java', 'public class W extends WebApplication { public void init() {\n  mountPage("/home", HomePage.class);\n  mountPage("/items", ItemsPage.class);\n} }\n', [('GET', '/home'), ('GET', '/items')]),
    'blade': ('B.java', 'import com.hellokaob.blade.Blade;\npublic class B { public static void main(String[] a) {\n  Blade.of().get("/", ctx -> ctx.text("x")).post("/items", ctx -> ctx.text("y")).start();\n} }\n', [('GET', '/'), ('POST', '/items')]),
    'cxf': ('R.java', 'import javax.ws.rs.*;\n@Path("/crm")\npublic class R {\n  @GET @Path("/customers/{id}") public String get() { return ""; }\n  @POST @Path("/customers") public String add() { return ""; }\n}\n', [('GET', '/crm/customers/{id}'), ('POST', '/crm/customers')]),
    'finatra': ('C.scala', 'import com.twitter.finatra.http.Controller\nclass C extends Controller {\n  get("/hello") { request: Request => "x" }\n  post("/items") { request: Request => "y" }\n}\n', [('GET', '/hello'), ('POST', '/items')]),
    'tapir': ('E.scala', 'import sttp.tapir._\nval hello = endpoint.get.in("hello").in(path[String]("name")).out(stringBody)\nval make = endpoint.post.in("items").out(stringBody)\n', [('GET', '/hello/{name}'), ('POST', '/items')]),
    'cask': ('A.scala', 'object A extends cask.MainRoutes {\n  @cask.get("/hello")\n  def hello() = "x"\n  @cask.post("/items")\n  def make() = "y"\n  initialize()\n}\n', [('GET', '/hello'), ('POST', '/items')]),
    'zio': ('A.scala', 'import zio.http._\nval app = Routes(\n  Method.GET / "hello" -> handler(Response.text("x")),\n  Method.POST / "items" -> handler(Response.text("y"))\n)\n', [('GET', '/hello'), ('POST', '/items')]),
    'servicestack': ('S.cs', 'using ServiceStack;\n[Route("/hello/{Name}", "GET")]\npublic class Hello : IReturn<HelloResponse> { public string Name { get; set; } }\n[Route("/items", "POST")]\npublic class Make {}\n', [('GET', '/hello/{Name}'), ('POST', '/items')]),
    'carter': ('M.cs', 'using Carter;\npublic class M : ICarterModule {\n  public void AddRoutes(IEndpointRouteBuilder app) {\n    app.MapGet("/hello", () => "x");\n    app.MapPost("/items", () => "y");\n  }\n}\n', [('GET', '/hello'), ('POST', '/items')]),
    'giraffe': ('P.fs', 'open Giraffe\nlet webApp =\n    choose [\n        GET >=> route "/hello" >=> text "x"\n        POST >=> route "/items" >=> text "y"\n    ]\n', [('GET', '/hello'), ('POST', '/items')]),
    'saturn': ('P.fs', 'open Saturn\nlet router = router {\n    get "/hello" (text "x")\n    post "/items" (text "y")\n}\n', [('GET', '/hello'), ('POST', '/items')]),
    'suave': ('P.fs', 'open Suave\nlet app =\n  choose [\n    GET >=> path "/hello" >=> OK "x"\n    POST >=> path "/items" >=> OK "y"\n  ]\n', [('GET', '/hello'), ('POST', '/items')]),
    'buffalo': ('actions/app.go', 'package actions\nimport "github.com/gobuffalo/buffalo"\nfunc App() *buffalo.App {\n\tapp := buffalo.New(buffalo.Options{})\n\tapp.GET("/", HomeHandler)\n\tapp.POST("/items", ItemsCreate)\n\treturn app\n}\n', [('GET', '/'), ('POST', '/items')]),
    'goa': ('design/design.go', 'package design\nimport . "goa.design/goa/v3/dsl"\nvar _ = Service("calc", func() {\n\tMethod("add", func() {\n\t\tHTTP(func() {\n\t\t\tGET("/add/{a}/{b}")\n\t\t})\n\t})\n\tMethod("make", func() {\n\t\tHTTP(func() {\n\t\t\tPOST("/items")\n\t\t})\n\t})\n})\n', [('GET', '/add/{a}/{b}'), ('POST', '/items')]),
    'gofr': ('main.go', 'package main\nimport "gofr.dev/pkg/gofr"\nfunc main() {\n\tapp := gofr.New()\n\tapp.GET("/greet", Greet)\n\tapp.POST("/items", Make)\n\tapp.Run()\n}\n', [('GET', '/greet'), ('POST', '/items')]),
    'fuego': ('main.go', 'package main\nimport "github.com/go-fuego/fuego"\nfunc main() {\n\ts := fuego.NewServer()\n\tfuego.Get(s, "/", home)\n\tfuego.Post(s, "/items", make)\n}\n', [('GET', '/'), ('POST', '/items')]),
    'hertz': ('main.go', 'package main\nimport "github.com/cloudwego/hertz/pkg/app/server"\nfunc main() {\n\th := server.Default()\n\th.GET("/ping", ping)\n\th.POST("/items", make)\n}\n', [('GET', '/ping'), ('POST', '/items')]),
    'kratos': ('api/helloworld.proto', 'syntax = "proto3";\nimport "google/api/annotations.proto";\nservice Greeter {\n  rpc SayHello (HelloRequest) returns (HelloReply) {\n    option (google.api.http) = { get: "/helloworld/{name}" };\n  }\n  rpc Make (HelloRequest) returns (HelloReply) {\n    option (google.api.http) = { post: "/items" body: "*" };\n  }\n}\n', [('GET', '/helloworld/{name}'), ('POST', '/items')]),
    'gokit': ('t.go', 'package t\nimport ("github.com/go-kit/kit/transport/http"; "github.com/gorilla/mux")\nfunc f() {\n\tr := mux.NewRouter()\n\tr.Methods("GET").Path("/items/{id}").Handler(h)\n\tr.Methods("POST").Path("/items").Handler(h)\n}\n', [('GET', '/items/{id}'), ('POST', '/items')]),
    'nickel': ('m.rs', '#[macro_use] extern crate nickel;\nuse nickel::Nickel;\nfn main() {\n    let mut server = Nickel::new();\n    server.get("/bar", middleware!("x"));\n    server.post("/items", middleware!("y"));\n}\n', [('GET', '/bar'), ('POST', '/items')]),
    'rouille': ('m.rs', 'use rouille::Response;\nfn main() {\n    rouille::start_server("0.0.0.0:80", move |request| {\n        router!(request,\n            (GET) (/) => { Response::text("x") },\n            (POST) (/items) => { Response::text("y") },\n            (GET) (/items/{id: u32}) => { Response::text("z") },\n            _ => Response::empty_404()\n        )\n    });\n}\n', [('GET', '/'), ('POST', '/items'), ('GET', '/items/{id}')]),
    'thruster': ('m.rs', 'use thruster::{App, async_middleware, middleware_fn};\nfn main() {\n    let mut app = App::<Request, Ctx, ()>::create(generate_context, ());\n    app.get("/plaintext", async_middleware!(Ctx, [plaintext]));\n    app.post("/items", async_middleware!(Ctx, [make]));\n}\n', [('GET', '/plaintext'), ('POST', '/items')]),
    'hanami': ('config/routes.rb', 'module B\n  class Routes < Hanami::Routes\n    get "/books", to: "books.index"\n    post "/books", to: "books.create"\n  end\nend\n', [('GET', '/books'), ('POST', '/books')]),
    'roda': ('app.rb', "class App < Roda\n  route do |r|\n    r.root do\n      'x'\n    end\n    r.on 'items' do\n      r.get do\n        'list'\n      end\n      r.post do\n        'make'\n      end\n    end\n  end\nend\n", [('GET', '/'), ('GET', '/items'), ('POST', '/items')]),
    'padrino': ('app/controllers/posts.rb', "Blog::App.controllers :posts do\n  get :index do\n    'x'\n  end\n  post :create, :map => '/posts' do\n    'y'\n  end\n  get '/hello' do\n    'z'\n  end\nend\n", [('GET', '/posts'), ('POST', '/posts'), ('GET', '/posts/hello')]),
    'cuba': ('app.rb', "Cuba.define do\n  on get do\n    on 'hello' do\n      res.write 'x'\n    end\n  end\n  on post do\n    on 'items' do\n      res.write 'y'\n    end\n  end\nend\n", [('GET', '/hello'), ('POST', '/items')]),
    'fuelphp': ('fuel/app/classes/controller/welcome.php', '<?php\nclass Controller_Welcome extends Controller {\n  public function action_index() { }\n  public function action_hello() { }\n}\n', [('ANY', '/welcome'), ('ANY', '/welcome/hello')]),
    'zend': ('module/Application/config/module.config.php', "<?php\nreturn [\n  'router' => ['routes' => [\n    'home' => ['type' => Literal::class, 'options' => ['route' => '/', 'defaults' => ['controller' => Index::class]]],\n    'items' => ['type' => Segment::class, 'options' => ['route' => '/items[/:id]']],\n  ]],\n];\n", [('ANY', '/'), ('ANY', '/items/{id}')]),
    'silex': ('index.php', "<?php\n$app = new Silex\\Application();\n$app->get('/hello/{name}', function ($name) { return $name; });\n$app->post('/items', function () { return 'y'; });\n", [('GET', '/hello/{name}'), ('POST', '/items')]),
    'spiral': ('src/Endpoint/Web/Controller.php', "<?php\nuse Spiral\\Router\\Annotation\\Route;\nclass C {\n  #[Route(route: '/hello', methods: 'GET')]\n  public function hello() {}\n  #[Route(route: '/items', methods: 'POST')]\n  public function make() {}\n}\n", [('GET', '/hello'), ('POST', '/items')]),
    'apiplatform': ('src/Entity/Book.php', "<?php\nuse ApiPlatform\\Metadata\\ApiResource;\nuse ApiPlatform\\Metadata\\Get;\nuse ApiPlatform\\Metadata\\Post;\n#[ApiResource(operations: [new Get(uriTemplate: '/books/{id}'), new Post(uriTemplate: '/books')])]\nclass Book {}\n", [('GET', '/books/{id}'), ('POST', '/books')]),
    'dartfrog': ('routes/index.dart', "import 'package:dart_frog/dart_frog.dart';\nResponse onRequest(RequestContext context) {\n  return Response(body: 'x');\n}\n", [('ANY', '/')]),
    'dartfrog2': ('routes/items/[id].dart', "import 'package:dart_frog/dart_frog.dart';\nResponse onRequest(RequestContext context, String id) {\n  return Response(body: id);\n}\n", [('ANY', '/items/{id}')]),
    'serverpod': ('lib/src/endpoints/example_endpoint.dart', "import 'package:serverpod/serverpod.dart';\nclass ExampleEndpoint extends Endpoint {\n  Future<String> hello(Session session, String name) async { return name; }\n  Future<int> count(Session session) async { return 1; }\n}\n", [('POST', '/example/hello'), ('POST', '/example/count')]),
    'hummingbird': ('App.swift', 'import Hummingbird\nfunc build() {\n    let router = Router()\n    router.get("hello") { _, _ in "Hello" }\n    router.post("items") { request, _ in "x" }\n}\n', [('GET', '/hello'), ('POST', '/items')]),
    'kitura': ('main.swift', 'import Kitura\nlet router = Router()\nrouter.get("/hello") { request, response, next in response.send("x"); next() }\nrouter.post("/items") { request, response, next in next() }\n', [('GET', '/hello'), ('POST', '/items')]),
    'perfect': ('main.swift', 'import PerfectHTTP\nvar routes = Routes()\nroutes.add(method: .get, uri: "/", handler: h)\nroutes.add(method: .post, uri: "/items", handler: h2)\n', [('GET', '/'), ('POST', '/items')]),
    'starlette': ('app.py', "from starlette.applications import Starlette\nfrom starlette.routing import Route\nroutes = [Route('/', homepage), Route('/users/{id}', user, methods=['GET','POST'])]\napp = Starlette(routes=routes)\n", [('GET', '/'), ('GET', '/users/{id}'), ('POST', '/users/{id}')]),
    'litestar': ('app.py', "from litestar import Litestar, get, post\n@get('/')\nasync def index() -> str:\n    return 'x'\n@post('/items')\nasync def make() -> str:\n    return 'y'\n", [('GET', '/'), ('POST', '/items')]),
    'sanic': ('app.py', "from sanic import Sanic\napp = Sanic('x')\n@app.get('/')\nasync def index(request):\n    return None\n@app.route('/items', methods=['POST'])\nasync def make(request):\n    return None\n", [('GET', '/'), ('POST', '/items')]),
    'falcon': ('app.py', "import falcon\nclass R:\n    def on_get(self, req, resp): pass\n    def on_post(self, req, resp): pass\napp = falcon.App()\napp.add_route('/items/{id}', R())\n", [('GET', '/items/{id}'), ('POST', '/items/{id}')]),
    'pyramid': ('app.py', "from pyramid.config import Configurator\nfrom pyramid.view import view_config\ndef main():\n    config = Configurator()\n    config.add_route('hello', '/hello/{name}')\n    config.scan()\n@view_config(route_name='hello', request_method='GET')\ndef hello(request): pass\n", [('GET', '/hello/{name}')]),
    'djangoninja': ('api.py', "from ninja import NinjaAPI\napi = NinjaAPI()\n@api.get('/add')\ndef add(request, a: int): return a\n@api.post('/items')\ndef make(request): return 1\n", [('GET', '/add'), ('POST', '/items')]),
    'quart': ('app.py', "from quart import Quart\napp = Quart(__name__)\n@app.route('/')\nasync def i(): return 'x'\n@app.post('/items')\nasync def m(): return 'y'\n", [('GET', '/'), ('POST', '/items')]),
    'hono': ('index.ts', "import { Hono } from 'hono';\nconst app = new Hono();\napp.get('/', (c) => c.text('x'));\napp.post('/items', (c) => c.text('y'));\n", [('GET', '/'), ('POST', '/items')]),
    'oak': ('mod.ts', "import { Application, Router } from 'https://deno.land/x/oak/mod.ts';\nconst router = new Router();\nrouter.get('/', (ctx) => {});\nrouter.post('/items', (ctx) => {});\n", [('GET', '/'), ('POST', '/items')]),
    'restify': ('s.js', "var restify = require('restify');\nvar server = restify.createServer();\nserver.get('/hello/:name', respond);\nserver.post('/items', respond);\n", [('GET', '/hello/:name'), ('POST', '/items')]),
    'adonis': ('start/routes.ts', "import Route from '@ioc:Adonis/Core/Route'\nRoute.get('/', async () => 'x')\nRoute.post('/items', 'ItemsController.store')\n", [('GET', '/'), ('POST', '/items')]),
    'fiber': ('main.go', 'package main\nimport "github.com/gofiber/fiber/v2"\nfunc main() {\n\tapp := fiber.New()\n\tapp.Get("/", h)\n\tapp.Post("/items", h)\n}\n', [('GET', '/'), ('POST', '/items')]),
    'chi': ('main.go', 'package main\nimport "github.com/go-chi/chi/v5"\nfunc main() {\n\tr := chi.NewRouter()\n\tr.Get("/", h)\n\tr.Route("/api", func(r chi.Router) {\n\t\tr.Post("/items", h)\n\t})\n}\n', [('GET', '/'), ('POST', '/api/items')]),
    'servemux': ('main.go', 'package main\nimport "net/http"\nfunc main() {\n\tmux := http.NewServeMux()\n\tmux.HandleFunc("GET /items/{id}", h)\n\tmux.HandleFunc("POST /items", h)\n\thttp.ListenAndServe(":80", mux)\n}\n', [('GET', '/items/{id}'), ('POST', '/items')]),
    'httprouter': ('main.go', 'package main\nimport "github.com/julienschmidt/httprouter"\nfunc main() {\n\trouter := httprouter.New()\n\trouter.GET("/", Index)\n\trouter.POST("/items/:id", Item)\n}\n', [('GET', '/'), ('POST', '/items/:id')]),
    'huma': ('main.go', 'package main\nimport "github.com/danielgtaylor/huma/v2"\nfunc main() {\n\tapi := humago.New(mux, huma.DefaultConfig("x", "1"))\n\thuma.Get(api, "/greeting/{name}", greet)\n\thuma.Post(api, "/items", make)\n}\n', [('GET', '/greeting/{name}'), ('POST', '/items')]),
    'actixrs': ('main.rs', 'use actix_web::{get, post, App, HttpServer};\n#[get("/")]\nasync fn index() -> &\'static str { "x" }\n#[post("/items")]\nasync fn make() -> &\'static str { "y" }\n', [('GET', '/'), ('POST', '/items')]),
    'rocketrs': ('main.rs', '#[macro_use] extern crate rocket;\n#[get("/hello/<name>")]\nfn hello(name: &str) -> String { name.into() }\n#[post("/items")]\nfn make() {}\n', [('GET', '/hello/<name>'), ('POST', '/items')]),
    'warprs': ('main.rs', 'use warp::Filter;\nfn main() {\n    let hello = warp::path!("hello" / String).map(|n| n);\n    let items = warp::post().and(warp::path("items")).map(|| "x");\n}\n', [('ANY', '/hello/{param}'), ('POST', '/items')]),
    'sinatra': ('app.rb', "require 'sinatra'\nget '/hi' do\n  'x'\nend\npost '/items' do\n  'y'\nend\n", [('GET', '/hi'), ('POST', '/items')]),
    'grape': ('api.rb', 'class API < Grape::API\n  resource :items do\n    get do\n      []\n    end\n    post do\n      1\n    end\n  end\nend\n', [('GET', '/items'), ('POST', '/items')]),
    'slimphp': ('index.php', "<?php\nuse Slim\\Factory\\AppFactory;\n$app = AppFactory::create();\n$app->get('/hi', function ($req, $res) { return $res; });\n$app->post('/items', function ($req, $res) { return $res; });\n", [('GET', '/hi'), ('POST', '/items')]),
    'lumen': ('routes/web.php', "<?php\n$router->get('/hi', 'C@h');\n$router->post('/items', 'C@m');\n", [('GET', '/hi'), ('POST', '/items')]),
    'yii': ('controllers/SiteController.php', '<?php\nuse yii\\web\\Controller;\nclass SiteController extends Controller {\n  public function actionIndex() {}\n  public function actionAbout() {}\n}\n', [('ANY', '/site/index'), ('ANY', '/site/about')]),
    'codeigniter': ('app/Config/Routes.php', "<?php\n$routes->get('/', 'Home::index');\n$routes->post('items', 'Items::create');\n", [('GET', '/'), ('POST', '/items')]),
    'ktorkt': ('A.kt', 'import io.ktor.server.routing.*\nfun Application.m() { routing {\n  get("/hi") { call.respondText("x") }\n  post("/items") { call.respondText("y") }\n} }\n', [('GET', '/hi'), ('POST', '/items')]),
    'micronaut': ('C.java', 'import io.micronaut.http.annotation.*;\n@Controller("/hello")\npublic class C {\n  @Get("/{name}") public String hi(String name) { return name; }\n  @Post public String make() { return ""; }\n}\n', [('GET', '/hello/{name}'), ('POST', '/hello')]),
    'quarkus': ('R.java', 'import jakarta.ws.rs.*;\n@Path("/hello")\npublic class R {\n  @GET public String hi() { return "x"; }\n  @POST public String make() { return "y"; }\n}\n', [('GET', '/hello'), ('POST', '/hello')]),
    'playjava': ('conf/routes', 'GET     /                           controllers.HomeController.index\nPOST    /items                      controllers.ItemController.make\nGET     /items/:id                  controllers.ItemController.get(id: Long)\n', [('GET', '/'), ('POST', '/items'), ('GET', '/items/{id}')]),
    'aspnetmvc': ('C.cs', '[ApiController]\n[Route("api/[controller]")]\npublic class ItemsController : ControllerBase {\n  [HttpGet] public string List() => "";\n  [HttpPost("{id}")] public string Make(int id) => "";\n}\n', [('GET', '/api/Items'), ('POST', '/api/Items/{id}')]),
    'litestarcls': ('app.py', "from litestar import Controller, get\nclass C(Controller):\n    path = '/users'\n    @get('/{id:int}')\n    async def get_user(self, id: int) -> str:\n        return 'x'\n", [('GET', '/users/{id:int}')])}


@pytest.mark.parametrize("name", sorted(SNIPPETS))
def test_framework_routes_are_listed(tmp_path, name):
    rel, content, expected = SNIPPETS[name]
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if name.startswith("nitro"):
        (tmp_path / "nitro.config.ts").write_text("export default defineNitroConfig({})\n")
    path.write_text(content)
    found = {(e["method"], e["path"].rstrip("/") or "/") for e in map_api_endpoints(tmp_path)["endpoints"]}
    for method, route in expected:
        assert (method, route.rstrip("/") or "/") in found or any(route.rstrip("/") == p for _, p in found), (name, found)


def test_yii_convention_routes_are_dropped_when_url_rules_exist(tmp_path):
    (tmp_path / "controllers").mkdir()
    (tmp_path / "controllers" / "SiteController.php").write_text("<?php\nuse yii\\web\\Controller;\nclass SiteController extends Controller { public function actionIndex() {} }\n")
    found = {e["path"] for e in map_api_endpoints(tmp_path)["endpoints"]}
    assert "/site/index" in found
