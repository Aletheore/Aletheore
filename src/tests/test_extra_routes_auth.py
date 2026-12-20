"""Auth read for the frameworks listed by `extra_routes`: a route is `True` when the framework's own construct requires a signed-in
caller, `False` when it is explicitly open, and absent (None) when the source does not say. Snippets follow each framework's
documentation; the same readers were also run on real repositories (see the CHANGELOG)."""
import pytest

from aletheore.endpoints import map_api_endpoints

CASES = {
    "totaljs": ({"controllers/a.js": "exports.install = function() {\n  ROUTE('+GET /me/', me);\n  ROUTE('-POST /login/', login);\n  ROUTE('GET /open/', open);\n};\n"},
                [("GET", "/me", True), ("POST", "/login", False), ("GET", "/open", None)]),
    "cherrypy": ({"app.py": "import cherrypy\nclass Root:\n    @cherrypy.expose\n    @cherrypy.tools.auth_basic(realm='x')\n    def secret(self): return 'x'\n    @cherrypy.expose\n    def public(self): return 'y'\ncherrypy.quickstart(Root())\n"},
                 [("ANY", "/secret", True), ("ANY", "/public", None)]),
    "web2py": ({"applications/app/controllers/default.py": "@auth.requires_login()\ndef secret():\n    return dict()\ndef public():\n    return dict()\n"},
               [("ANY", "/app/default/secret", True), ("ANY", "/app/default/public", None)]),
    "encore": ({"svc/svc.ts": "import { api } from 'encore.dev/api';\nexport const a = api({ method: 'GET', path: '/a', expose: true, auth: true }, async () => ({}));\nexport const b = api({ method: 'GET', path: '/b', expose: true }, async () => ({}));\n"},
               [("GET", "/a", True), ("GET", "/b", False)]),
    "vaadin": ({"A.java": "import com.vaadin.flow.router.Route;\n@Route(\"admin\")\n@RolesAllowed(\"ADMIN\")\npublic class A extends Div {}\n", "B.java": "import com.vaadin.flow.router.Route;\n@Route(\"home\")\n@AnonymousAllowed\npublic class B extends Div {}\n"},
                [("GET", "/admin", True), ("GET", "/home", False)]),
    "servicestack": ({"S.cs": "using ServiceStack;\n[Authenticate]\n[Route(\"/secret\", \"GET\")]\npublic class Secret {}\n[Route(\"/open\", \"GET\")]\npublic class Open {}\n"},
                     [("GET", "/secret", True), ("GET", "/open", None)]),
    "grails": ({"grails-app/controllers/BookController.groovy": "class BookController {\n  static allowedMethods = [save: 'POST']\n  @Secured('ROLE_USER')\n  def save() { }\n  @Secured('permitAll')\n  def show() { }\n  def index() { }\n}\n"},
               [("POST", "/book/save", True), ("ANY", "/book/show", False), ("ANY", "/book", None)]),
    "wicket": ({"A.java": "import org.apache.wicket.authroles.authorization.strategies.role.annotations.AuthorizeInstantiation;\n@MountPath(\"/admin\")\n@AuthorizeInstantiation(\"ADMIN\")\npublic class A extends WebPage {}\n"},
               [("GET", "/admin", True)]),
    "tapir": ({"E.scala": "import sttp.tapir._\nval secured = endpoint.securityIn(auth.bearer[String]())\nval me = secured.get.in(\"me\")\nval open = endpoint.get.in(\"open\")\n"},
              [("GET", "/me", True), ("GET", "/open", None)]),
    "zio": ({"A.scala": "import zio.http._\nval app = Routes(\n  Method.GET / \"me\" -> handler(Response.text(\"x\"))\n) @@ HandlerAspect.bearerAuth(check)\nval open = Routes(\n  Method.GET / \"open\" -> handler(Response.text(\"y\"))\n)\n"},
            [("GET", "/me", True), ("GET", "/open", None)]),
    "giraffe": ({"P.fs": "open Giraffe\nlet webApp =\n    choose [\n        GET >=> choose [\n            route \"/open\" >=> text \"x\"\n            requiresAuthentication (challenge \"x\") >=> choose [\n                route \"/me\" >=> text \"y\"\n            ]\n        ]\n    ]\n"},
                [("GET", "/open", None), ("GET", "/me", True)]),
    "goa": ({"design/d.go": "package design\nimport . \"goa.design/goa/v3/dsl\"\nvar _ = Service(\"s\", func() {\n\tMethod(\"a\", func() {\n\t\tSecurity(JWTAuth)\n\t\tHTTP(func() {\n\t\t\tGET(\"/a\")\n\t\t})\n\t})\n\tMethod(\"b\", func() {\n\t\tNoSecurity()\n\t\tHTTP(func() {\n\t\t\tGET(\"/b\")\n\t\t})\n\t})\n})\n"},
            [("GET", "/a", True), ("GET", "/b", False)]),
    "huma": ({"main.go": "package main\nimport \"github.com/danielgtaylor/huma/v2\"\nfunc f(api huma.API) {\n\thuma.Register(api, huma.Operation{Method: http.MethodGet, Path: \"/a\", Security: []map[string][]string{{\"bearer\": {}}}}, h)\n\thuma.Register(api, huma.Operation{Method: http.MethodGet, Path: \"/b\"}, h)\n}\n"},
             [("GET", "/a", True), ("GET", "/b", None)]),
    "roda": ({"app.rb": "class App < Roda\n  route do |r|\n    r.on 'open' do\n      r.get do\n        'x'\n      end\n    end\n    rodauth.require_authentication\n    r.on 'me' do\n      r.get do\n        'y'\n      end\n    end\n  end\nend\n"},
             [("GET", "/open", None), ("GET", "/me", True)]),
    "padrino": ({"app/controllers/posts.rb": "Blog::App.controllers :posts do\n  before :except => [:index] do\n    halt 401 unless current_user\n  end\n  get :index do\n    'x'\n  end\n  post :create do\n    'y'\n  end\nend\n"},
                [("GET", "/posts", None), ("POST", "/posts/create", True)]),
    "spiral": ({"C.php": "<?php\nuse Spiral\\Router\\Annotation\\Route;\nclass C {\n  #[Route(route: '/a', methods: 'GET')]\n  #[Guarded]\n  public function a() {}\n  #[Route(route: '/b', methods: 'GET')]\n  public function b() {}\n}\n"},
               [("GET", "/a", True), ("GET", "/b", None)]),
    "apiplatform": ({"src/Book.php": "<?php\nuse ApiPlatform\\Metadata\\ApiResource;\nuse ApiPlatform\\Metadata\\Get;\nuse ApiPlatform\\Metadata\\Post;\n#[ApiResource(operations: [new Get(uriTemplate: '/books/{id}', security: \"is_granted('ROLE_USER')\"), new Post(uriTemplate: '/books', security: \"is_granted('PUBLIC_ACCESS')\")])]\nclass Book {}\n"},
                    [("GET", "/books/{id}", True), ("POST", "/books", False)]),
    "serverpod": ({"lib/src/endpoints/e.dart": "import 'package:serverpod/serverpod.dart';\nclass ExampleEndpoint extends Endpoint {\n  @override\n  bool get requireLogin => true;\n  Future<String> hello(Session session, String name) async { return name; }\n}\n"},
                  [("RPC", "/example/hello", True)]),
    "fuelphp": ({"fuel/app/classes/controller/secure.php": "<?php\nclass Controller_Secure extends Controller {\n  public function before() {\n    if (!Auth::check()) { Response::redirect('login'); }\n  }\n  public function action_index() { }\n}\n"},
                [("ANY", "/secure", True)]),
    "yii": ({"controllers/SiteController.php": "<?php\nuse yii\\web\\Controller;\nclass SiteController extends Controller {\n  public function behaviors() {\n    return ['access' => ['class' => AccessControl::class, 'rules' => [['allow' => true, 'actions' => ['secret'], 'roles' => ['@']]]]];\n  }\n  public function actionSecret() {}\n  public function actionAbout() {}\n}\n"},
            [("ANY", "/site/secret", True), ("ANY", "/site/about", None)]),
    "trpc": ({"trpc.ts": "import { initTRPC, TRPCError } from '@trpc/server';\nconst t = initTRPC.create();\nconst isAuthed = t.middleware(({ ctx, next }) => {\n  if (!ctx.user) {\n    throw new TRPCError({ code: 'UNAUTHORIZED' });\n  }\n  return next();\n});\nexport const publicProcedure = t.procedure;\nexport const protectedProcedure = t.procedure.use(isAuthed);\n",
              "router.ts": "import { publicProcedure, protectedProcedure, t } from './trpc';\nexport const appRouter = t.router({\n  open: publicProcedure.query(() => []),\n  secret: protectedProcedure.mutation(() => 1),\n});\n"},
             [("GET", "/open", None), ("POST", "/secret", True)]),
    "silex": ({"index.php": "<?php\n$app = new Silex\\Application();\n$app['security.access_rules'] = [['^/admin', 'ROLE_ADMIN']];\n$app->get('/admin/x', function () { return 'x'; });\n$app->get('/open', function () { return 'y'; });\n"},
              [("GET", "/admin/x", True), ("GET", "/open", None)]),
    "armeria": ({"S.java": "import com.linecorp.armeria.server.annotation.*;\npublic class S {\n  @Get(\"/me\")\n  @Decorator(AuthDecorator.class)\n  public String me() { return \"x\"; }\n  @Get(\"/open\")\n  public String open() { return \"y\"; }\n}\n",
                 "AuthDecorator.java": "public class AuthDecorator implements DecoratingHttpServiceFunction {\n  public HttpResponse serve(HttpService delegate, ServiceRequestContext ctx, HttpRequest req) {\n    String token = req.headers().get(\"Authorization\");\n    if (token == null) { return HttpResponse.of(HttpStatus.UNAUTHORIZED); }\n    return delegate.serve(ctx, req);\n  }\n}\n"},
                [("GET", "/me", True), ("GET", "/open", None)]),
    "finatra": ({"C.scala": "import com.twitter.finatra.http.Controller\nclass C extends Controller {\n  filter[AuthFilter].get(\"/me\") { request: Request => \"x\" }\n  get(\"/open\") { request: Request => \"y\" }\n}\n",
                 "AuthFilter.scala": "class AuthFilter extends SimpleFilter[Request, Response] {\n  def apply(request: Request, service: Service[Request, Response]) = {\n    if (request.authorization.isEmpty) Future.value(Response(Status.Unauthorized)) else service(request)\n  }\n}\n"},
                [("GET", "/me", True), ("GET", "/open", None)]),
    "cask": ({"A.scala": "object A extends cask.MainRoutes {\n  @cask.get(\"/me\")\n  @loggedIn\n  def me() = \"x\"\n  @cask.get(\"/open\")\n  def open() = \"y\"\n}\nclass loggedIn extends cask.RawDecorator {\n  def wrapFunction(ctx: Request, delegate: Delegate) = {\n    if (ctx.exchange.getRequestHeaders.get(\"Authorization\") == null) Response(\"no\", statusCode = 401) else delegate(Map())\n  }\n}\n"},
             [("GET", "/me", True), ("GET", "/open", None)]),
    "thruster": ({"m.rs": "use thruster::{App, async_middleware, middleware_fn};\nfn main() {\n    let mut app = App::<Request, Ctx, ()>::create(generate_context, ());\n    app.get(\"/me\", async_middleware!(Ctx, [authenticate, me]));\n    app.get(\"/open\", async_middleware!(Ctx, [open]));\n}\n#[middleware_fn]\nasync fn authenticate(mut context: Ctx, next: MiddlewareNext<Ctx>) -> MiddlewareResult<Ctx> {\n    let token = context.headers().get(\"Authorization\");\n    if token.is_none() { context.status(401); return Ok(context); }\n    next(context).await\n}\n"},
                [("GET", "/me", True), ("GET", "/open", None)]),
    "rouille": ({"m.rs": "use rouille::Response;\nfn main() {\n    rouille::start_server(\"0.0.0.0:80\", move |request| {\n        router!(request,\n            (GET) (/me) => {\n                match rouille::input::basic_http_auth(request) { Some(_) => Response::text(\"x\"), None => Response::basic_http_auth_login_required(\"realm\") }\n            },\n            (GET) (/open) => { Response::text(\"y\") },\n            _ => Response::empty_404()\n        )\n    });\n}\n"},
                [("GET", "/me", True), ("GET", "/open", None)]),
    "restlet": ({"A.java": "import org.restlet.routing.Router;\nimport org.restlet.security.ChallengeAuthenticator;\npublic class A { void f(Router router) {\n  router.attach(\"/items\", ItemResource.class);\n  ChallengeAuthenticator guard = new ChallengeAuthenticator(ctx, ChallengeScheme.HTTP_BASIC, \"r\");\n  guard.setNext(router);\n} }\n"},
                [("ANY", "/items", True)]),
    "struts": ({"struts.xml": "<struts>\n <package name=\"p\" namespace=\"/\" extends=\"struts-default\">\n  <interceptors><interceptor name=\"auth\" class=\"app.AuthInterceptor\"/></interceptors>\n  <action name=\"me\" class=\"app.Me\"><interceptor-ref name=\"auth\"/><result>ok.jsp</result></action>\n  <action name=\"open\" class=\"app.Open\"/>\n </package>\n</struts>\n",
               "AuthInterceptor.java": "public class AuthInterceptor extends AbstractInterceptor {\n  public String intercept(ActionInvocation invocation) throws Exception {\n    Object user = invocation.getInvocationContext().getSession().get(\"user\");\n    if (user == null) { return Action.LOGIN; }\n    return invocation.invoke();\n  }\n}\n"},
              [("ANY", "/me", True), ("ANY", "/open", None)]),
    "sapper": ({"src/routes/me.json.js": "export function get(req, res) {\n  if (!req.session.user) {\n    res.writeHead(401);\n    return res.end('no');\n  }\n  res.end('x');\n}\n"},
               [("GET", "/me.json", True)]),
    "qwik": ({"src/routes/api/me/index.ts": "import type { RequestHandler } from '@builder.io/qwik-city';\nexport const onGet: RequestHandler = async ({ cookie, json }) => {\n  if (!cookie.get('session')) {\n    json(401, { error: 'unauthorized' });\n    return;\n  }\n  json(200, {});\n};\n"},
             [("GET", "/api/me", True)]),
    "nitro": ({"nitro.config.ts": "export default defineNitroConfig({})\n", "server/api/me.get.ts": "export default defineEventHandler(async (event) => {\n  await requireUserSession(event);\n  return 'x';\n});\n", "server/api/open.get.ts": "export default defineEventHandler(() => 'y');\n"},
              [("GET", "/api/me", True), ("GET", "/api/open", None)]),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_framework_auth(tmp_path, name):
    files, expected = CASES[name]
    for rel, content in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    found = {}
    for e in map_api_endpoints(tmp_path)["endpoints"]:
        found[(e["method"], e["path"].rstrip("/") or "/")] = (e.get("auth") or {}).get("required")
    for method, route, want in expected:
        assert (method, route) in found, (name, sorted(found))
        assert found[(method, route)] is want, (name, method, route, found[(method, route)])


def test_restlet_verbs_come_from_the_resource_class(tmp_path):
    (tmp_path / "A.java").write_text('import org.restlet.routing.Router;\npublic class A { void f(Router router) { router.attach("/items", ItemResource.class); } }\n')
    (tmp_path / "ItemResource.java").write_text("public class ItemResource extends ServerResource {\n  @Get public String one() { return \"\"; }\n  @Put public void save() { }\n}\n")
    found = {(e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "restlet"}
    assert found == {("GET", "/items"), ("PUT", "/items")}


def test_hertz_routes_are_labelled_hertz(tmp_path):
    (tmp_path / "main.go").write_text('package main\nimport "github.com/cloudwego/hertz/pkg/app/server"\nfunc main() {\n\th := server.Default()\n\th.GET("/ping", ping)\n}\n')
    assert {e["framework"] for e in map_api_endpoints(tmp_path)["endpoints"]} == {"hertz"}


def test_grails_convention_routes_are_unresolved_without_the_default_mapping(tmp_path):
    (tmp_path / "grails-app" / "controllers").mkdir(parents=True)
    (tmp_path / "grails-app" / "controllers" / "BookController.groovy").write_text("class BookController {\n  def show() { }\n}\n")
    (tmp_path / "grails-app" / "controllers" / "UrlMappings.groovy").write_text('class UrlMappings {\n  static mappings = {\n    "/api/books"(controller: "book", action: "show")\n  }\n}\n')
    convention = [e for e in map_api_endpoints(tmp_path)["endpoints"] if e["path"] == "/book/show"]
    assert convention and convention[0]["unresolved"]


def test_vaadin_bare_route_uses_the_class_name(tmp_path):
    (tmp_path / "MainView.java").write_text("import com.vaadin.flow.router.Route;\n@Route\npublic class MainView extends Div {}\n")
    (tmp_path / "UserListView.java").write_text("import com.vaadin.flow.router.Route;\n@Route\n@PermitAll\npublic class UserListView extends Div {}\n")
    found = {e["path"]: (e.get("auth") or {}).get("required") for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "vaadin"}
    assert found == {"/": None, "/user-list": True}


def test_nickel_utilize_guards_the_routes_after_it(tmp_path):
    (tmp_path / "main.rs").write_text("""#[macro_use] extern crate nickel;
use nickel::{Nickel, HttpRouter, StatusCode};
fn authorize<'mw>(req: &mut Request, res: Response<'mw>) -> MiddlewareResult<'mw> {
    if req.origin.headers.get::<Authorization<String>>().is_none() { return res.error(StatusCode::Unauthorized, "no"); }
    res.next_middleware()
}
fn main() {
    let mut server = Nickel::new();
    server.get("/open", middleware!("x"));
    server.utilize(authorize);
    server.get("/me", middleware!("y"));
}
""")
    found = {e["path"]: (e.get("auth") or {}).get("required") for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "nickel"}
    assert found == {"/open": None, "/me": True}


def test_laminas_guards_by_route_name_and_full_child_paths(tmp_path):
    (tmp_path / "module.config.php").write_text("""<?php
use Laminas\Router\Http\Segment;
use Laminas\Router\Http\Literal;
return [
  'router' => ['routes' => [
    'album' => ['type' => Literal::class, 'options' => ['route' => '/album', 'defaults' => []],
      'may_terminate' => true,
      'child_routes' => [
        'edit' => ['type' => Segment::class, 'options' => ['route' => '/edit[/:id]', 'defaults' => []]],
      ]],
    'home' => ['type' => Literal::class, 'options' => ['route' => '/', 'defaults' => []]],
  ]],
  'bjyauthorize' => ['guards' => ['BjyAuthorize\\Guard\\Route' => [
    ['route' => 'album/edit', 'roles' => ['user']],
    ['route' => 'home', 'roles' => ['guest']],
  ]]],
];
""")
    found = {e["path"]: (e.get("auth") or {}).get("required") for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "laminas"}
    assert found == {"/album": None, "/album/edit/{id}": True, "/": False}


def test_laminas_old_array_syntax(tmp_path):
    (tmp_path / "module.config.php").write_text("""<?php
return array(
  'router' => array('routes' => array(
    'zfcuser' => array('type' => 'Literal', 'options' => array('route' => '/user', 'defaults' => array()),
      'may_terminate' => true,
      'child_routes' => array(
        'login' => array('type' => 'Literal', 'options' => array('route' => '/login', 'defaults' => array())),
        'profile' => array('type' => 'Literal', 'options' => array('route' => '/profile', 'defaults' => array())),
      )),
  )),
  'bjyauthorize' => array('guards' => array('BjyAuthorize\\\\Guard\\\\Route' => array(
    array('route' => 'zfcuser/login', 'roles' => array('guest')),
    array('route' => 'zfcuser/profile', 'roles' => array('user')),
  ))),
);
""")
    found = {e["path"]: (e.get("auth") or {}).get("required") for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "laminas"}
    assert found == {"/user": None, "/user/login": False, "/user/profile": True}


def test_qwik_layout_on_request_guards_routes_beneath_it(tmp_path):
    (tmp_path / "src/routes/app/me").mkdir(parents=True)
    (tmp_path / "src/routes/open").mkdir(parents=True)
    (tmp_path / "src/routes/app/layout.tsx").write_text("import { type RequestHandler } from '@builder.io/qwik-city';\nexport const onRequest: RequestHandler = async ({ sharedMap, redirect }) => {\n  const email = sharedMap.get('session')?.user?.email || null;\n  if (!email) {\n    throw redirect(307, '/');\n  }\n};\n")
    (tmp_path / "src/routes/app/me/index.tsx").write_text("import { component$ } from '@builder.io/qwik';\nexport const onGet = ({ json }) => json(200, {});\nexport default component$(() => <p>me</p>);\n")
    (tmp_path / "src/routes/open/index.tsx").write_text("import { component$ } from '@builder.io/qwik';\nexport const onGet = ({ json }) => json(200, {});\nexport default component$(() => <p>x</p>);\n")
    (tmp_path / "package.json").write_text('{"dependencies": {"@builder.io/qwik-city": "1"}}')
    found = {e["path"]: (e.get("auth") or {}).get("required") for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "qwik"}
    assert found.get("/app/me") is True and found.get("/open") is None, found


def test_tapir_security_input_must_be_a_credential_and_paths_are_joined(tmp_path):
    (tmp_path / "A.scala").write_text('import sttp.tapir._\nval body = endpoint.post.in("a").securityIn(stringBody).in(stringBody)\nval me = endpoint.get\n  .in("api" / "users" / path[Int]("id"))\n  .securityIn(auth.bearer[String]())\n')
    found = {(e["method"], e["path"]): (e.get("auth") or {}).get("required") for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "tapir"}
    assert found == {("POST", "/a"): None, ("GET", "/api/users/{id}"): True}


def test_qwik_handler_that_sends_signed_in_users_away_is_not_a_guard(tmp_path):
    d = tmp_path / "src/routes/sign-in"
    d.mkdir(parents=True)
    (d / "index.tsx").write_text("import type { RequestHandler } from '@builder.io/qwik-city';\nexport const onGet: RequestHandler = async ({ redirect, cookie }) => {\n  if (await isUserAuthenticated(cookie)) {\n    throw redirect(302, '/dashboard/');\n  }\n};\n")
    found = [(e.get("auth") or {}).get("required") for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "qwik"]
    assert found == [None]


def test_padrino_filter_in_one_block_does_not_guard_routes_in_another(tmp_path):
    (tmp_path / "t.rb").write_text("""describe 'x' do
  it 'a' do
    mock_app do
      before { halt 401, 'go' }
      get :other do
        'x'
      end
    end
  end
  it 'b' do
    mock_app do
      controllers :posts do
        get :index do
          'y'
        end
      end
    end
  end
end
""")
    found = {e["path"]: (e.get("auth") or {}).get("required") for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "padrino"}
    assert found.get("/posts") is None, found


def test_laminas_optional_segment_syntax(tmp_path):
    (tmp_path / "module.config.php").write_text("""<?php
return array('router' => array('routes' => array(
  'application' => array('type' => 'Literal', 'options' => array('route' => '/application'),
    'may_terminate' => true,
    'child_routes' => array(
      'default' => array('type' => 'Segment', 'options' => array('route' => '/[:controller[/:action]]')),
    )),
)));
""")
    paths = {e["path"] for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "laminas"}
    assert paths == {"/application", "/application/{controller}/{action}"}, paths


def test_nickel_guard_before_a_mounted_router(tmp_path):
    (tmp_path / "main.rs").write_text("""use nickel::{Nickel, HttpRouter};
fn auth_fn<'mw>(req: &mut Request, res: Response<'mw>) -> MiddlewareResult<'mw> {
    if let Some(session) = get_session(req) { return res.next_middleware(); }
    res.redirect("/login")
}
fn main() {
    let mut server = Nickel::new();
    let mut unauthenticated = Nickel::router();
    let mut authenticated = Nickel::router();
    unauthenticated.get("/login", middleware!("form"));
    authenticated.get(
        "/",
        middleware!("home"),
    );
    server.utilize(unauthenticated);
    server.utilize(auth_fn);
    server.utilize(authenticated);
}
""")
    found = {e["path"]: (e.get("auth") or {}).get("required") for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "nickel"}
    assert found == {"/login": None, "/": True}


def test_struts_interceptor_stack_resolves_to_the_exact_class(tmp_path):
    (tmp_path / "src/main/resources").mkdir(parents=True)
    (tmp_path / "src/main/java/app/interceptor").mkdir(parents=True)
    (tmp_path / "src/main/java/app/action").mkdir(parents=True)
    (tmp_path / "src/main/resources/struts.xml").write_text("""<struts>
 <package name="default" extends="struts-default">
  <interceptors>
   <interceptor name="auth" class="app.interceptor.Auth"/>
   <interceptor-stack name="authStack"><interceptor-ref name="defaultStack"/><interceptor-ref name="auth"/></interceptor-stack>
  </interceptors>
  <action name="" class="app.action.Todos"><interceptor-ref name="authStack"/></action>
  <action name="login" class="app.action.Auth"/>
 </package>
</struts>
""")
    (tmp_path / "src/main/java/app/interceptor/Auth.java").write_text("package app.interceptor;\npublic class Auth extends AbstractInterceptor {\n  public String intercept(ActionInvocation invocation) throws Exception {\n    if (request.getSession().getAttribute(\"user\") != null) { return invocation.invoke(); }\n    return Action.LOGIN;\n  }\n}\n")
    (tmp_path / "src/main/java/app/action/Auth.java").write_text("package app.action;\npublic class Auth extends ActionSupport {\n  public String execute() { return SUCCESS; }\n}\n")
    found = {e["path"]: (e.get("auth") or {}).get("required") for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "struts"}
    assert found == {"/": True, "/login": None}, found


def test_roda_guard_survives_assignment_ifs_and_heredocs(tmp_path):
    (tmp_path / "app.rb").write_text("""class App < Roda
  route do |r|
    rodauth.require_authentication
    note = <<~TXT
      if you see this
      end
    TXT
    mode = if r.params["m"]
      "a"
    else
      "b"
    end
    r.on "model" do
      r.get true do
        "x"
      end
    end
    r.get "later" do
      "y"
    end
  end
end
""")
    found = {e["path"]: (e.get("auth") or {}).get("required") for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "roda"}
    assert found.get("/model") is True and found.get("/later") is True, found


def test_wicket_mounted_pages_and_home_page_resolve_the_class_annotation(tmp_path):
    (tmp_path / "App.java").write_text('import org.apache.wicket.protocol.http.WebApplication;\npublic class App extends WebApplication {\n  public Class<? extends Page> getHomePage() { return MainPage.class; }\n  void init() { mountPage("install", InstallPage.class); }\n}\n')
    (tmp_path / "MainPage.java").write_text('import org.apache.wicket.authroles.authorization.strategies.role.annotations.AuthorizeInstantiation;\n@AuthorizeInstantiation({"ADMIN", "ROOM"})\npublic class MainPage extends WebPage {}\n')
    (tmp_path / "InstallPage.java").write_text("public class InstallPage extends WebPage {}\n")
    found = {e["path"]: (e.get("auth") or {}).get("required") for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "wicket"}
    assert found == {"/": True, "/install": None}, found
