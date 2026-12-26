"""Routes the OpenTelemetry benchmark showed the scanner never listing: each is a construct real apps use."""
from aletheore.endpoints import map_api_endpoints


def _routes(tmp_path, files: dict[str, str]):
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    return sorted((e["method"] or "", e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])


def test_fastapi_api_route_reads_its_methods(tmp_path):
    code = """from fastapi import FastAPI
app = FastAPI()
@app.api_route("/users/{id}/posts/{pid}", methods=["GET", "DELETE"])
def post(id, pid): ...
@app.api_route("/ping")
def ping(): ...
"""
    assert _routes(tmp_path, {"app.py": code}) == [
        ("DELETE", "/users/{id}/posts/{pid}"), ("GET", "/ping"), ("GET", "/users/{id}/posts/{pid}"),
    ]


def test_django_include_of_a_list_in_the_same_file_is_followed(tmp_path):
    code = """from django.urls import include, path
from . import views
api_patterns = [
    path("items", views.list_items),
    path("items/<int:item_id>", views.get_item),
    path("deep/", include([path("x", views.x)])),
]
urlpatterns = [
    path("health", views.health),
    path("api/v1/", include(api_patterns)),
]
"""
    paths = [p for _, p in _routes(tmp_path, {"urls.py": code})]
    assert "api/v1/items" in paths and "api/v1/items/<int:item_id>" in paths and "api/v1/deep/x" in paths
    assert "health" in paths
    assert not any(p.rstrip("/") == "api/v1" for p in paths)  # the include itself is no longer a route of its own


def test_django_unresolvable_include_is_still_an_unresolved_include(tmp_path):
    code = """from django.urls import include, path
urlpatterns = [path("api/", include("somewhere.urls"))]
"""
    eps = map_api_endpoints(tmp_path)["endpoints"] if (tmp_path / "urls.py").write_text(code) else []
    assert [(e["path"], e["unresolved"]) for e in eps] == [("api/", True)]


def test_rails_match_with_via(tmp_path):
    (tmp_path / "config").mkdir()
    code = """Rails.application.routes.draw do
  match "/users/:uid/posts/:pid", to: "users#post", via: [:get, :delete]
  match "/one", to: "pages#one", via: :post
  match "/any", to: "pages#any", via: :all
  match "/bare", to: "pages#bare"
end
"""
    got = _routes(tmp_path, {"config/routes.rb": code})
    assert got == [
        ("ANY", "/any"), ("ANY", "/bare"), ("DELETE", "/users/:uid/posts/:pid"), ("GET", "/users/:uid/posts/:pid"), ("POST", "/one"),
    ]


def test_fastify_plugin_prefixes_compose(tmp_path):
    code = """const fastify = require("fastify")();
fastify.get("/health", health);
fastify.register(async (api) => {
  api.get("/items", listItems);
  api.register(async (admin) => {
    admin.get("/stats", stats);
  }, { prefix: "/admin" });
}, { prefix: "/api/v1" });
async function usersPlugin(app) { app.get("/me", me); }
fastify.register(usersPlugin, { prefix: "/users" });
fastify.register(async (open) => { open.get("/free", free); });
"""
    assert _routes(tmp_path, {"app.js": code}) == [
        ("GET", "/api/v1/admin/stats"), ("GET", "/api/v1/items"), ("GET", "/free"), ("GET", "/health"), ("GET", "/users/me"),
    ]


def test_a_fastify_plugin_prefix_does_not_leak_onto_other_receivers(tmp_path):
    code = """const fastify = require("fastify")();
const other = require("fastify")();
fastify.register(async (api) => {
  api.get("/inside", a);
  other.get("/elsewhere", b);
}, { prefix: "/api" });
"""
    assert _routes(tmp_path, {"app.js": code}) == [("GET", "/api/inside"), ("GET", "/elsewhere")]


def test_hapi_route_objects_in_a_returned_array_are_listed(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"hapi": "^17.0.0"}}')
    (tmp_path / "routes.js").write_text("""module.exports = (server) => [
  { method: 'GET', path: '/articles', handler: handlers.list },
  { method: ['POST', 'PUT'], path: '/articles/{slug}', config: { auth: 'jwt' }, handler: handlers.save },
  { method: '*', path: '/any', handler: handlers.any },
  { method: 'GET', path: '/no-handler' },
  { method: 'FETCH', path: '/not-a-verb', handler: h },
  { path: '/no-method', handler: h },
]
""")
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [
        ("ANY", "/any"), ("GET", "/articles"), ("POST", "/articles/{slug}"), ("PUT", "/articles/{slug}"),
    ]


def test_route_like_objects_are_not_routes_outside_a_hapi_repository(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"express": "^4.0.0"}}')
    (tmp_path / "cfg.js").write_text("module.exports = [{ method: 'GET', path: '/articles', handler: list }]\n")
    assert map_api_endpoints(tmp_path)["endpoints"] == []


def test_a_hapi_route_given_directly_to_server_route_is_listed_once(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"@hapi/hapi": "^21.0.0"}}')
    (tmp_path / "server.js").write_text("""const Hapi = require('@hapi/hapi');
server.route({ method: 'GET', path: '/once', handler: h });
server.route([{ method: 'POST', path: '/twice', handler: h }]);
""")
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [("GET", "/once"), ("POST", "/twice")]


def test_a_package_json_with_a_string_for_dependencies_does_not_abort_the_scan(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"hapi": "1.0.0"}}')
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "package.json").write_text('{"dependencies": "models"}')
    (tmp_path / "sub" / "r.js").write_text("module.exports = [{ method: 'GET', path: '/x', handler: h }]\n")
    assert [(e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]] == [("GET", "/x")]


def test_adonis_string_handlers_and_group_prefixes(tmp_path):
    (tmp_path / "routes.ts").write_text("""import Route from '@ioc:Adonis/Core/Route'
Route.get('/', 'ArticlesController.index')
Route.group(() => {
  Route.post('/articles', 'ArticlesController.create')
  Route.group(() => {
    Route.delete('/:id', 'CommentsController.destroy')
  }).prefix('/comments')
}).prefix('/api').middleware('auth')
""")
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [
        ("DELETE", "/api/comments/:id"), ("GET", "/"), ("POST", "/api/articles"),
    ]


def test_a_verb_call_with_a_string_handler_is_not_a_route_without_adonis(tmp_path):
    (tmp_path / "client.ts").write_text("import http from 'axios'\nhttp.get('/users', 'x')\nconst cache = new Map()\ncache.get('/a', 'b')\n")
    assert map_api_endpoints(tmp_path)["endpoints"] == []


def test_phoenix_router_scopes_verbs_and_resources(tmp_path):
    (tmp_path / "router.ex").write_text("""defmodule AppWeb.Router do
  use AppWeb, :router

  pipeline :api do
    plug(:accepts, ["json"])
  end

  scope "/api", AppWeb do
    pipe_through(:api)
    get("/tags", TagController, :index)
    post "/users/login", SessionController, :create
    # get "/commented", Nope, :out
    resources "/articles", ArticleController, except: [:new, :edit] do
      resources("/comments", CommentController, only: [:index, :create])
    end
    scope "/admin" do
      delete "/x/:id", AdminController, :remove
    end
  end
end
""")
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert ("GET", "/api/tags") in got and ("POST", "/api/users/login") in got
    assert ("GET", "/api/articles/:id") in got and ("DELETE", "/api/articles/:id") in got and ("GET", "/api/articles/new") not in got
    assert ("GET", "/api/articles/:article_id/comments") in got and ("POST", "/api/articles/:article_id/comments") in got
    assert ("DELETE", "/api/articles/:article_id/comments/:id") not in got  # `only:` restricts the nested resource
    assert ("DELETE", "/api/admin/x/:id") in got
    assert not any("commented" in p for _, p in got)


def test_a_non_router_elixir_file_is_not_read_as_routes(tmp_path):
    (tmp_path / "thing.ex").write_text('defmodule Thing do\n  def get("/x", a, :b), do: a\nend\n')
    assert map_api_endpoints(tmp_path)["endpoints"] == []


def test_symfony_docblock_annotations_and_invokable_controllers(tmp_path):
    (tmp_path / "composer.json").write_text('{"require": {"symfony/framework-bundle": "^5.0"}}')
    (tmp_path / "LoginController.php").write_text("""<?php
use Symfony\\Component\\Routing\\Annotation\\Route;
/**
 * @Route("/api/users/login", methods={"POST"}, name="login")
 */
final class LoginController { public function __invoke() {} }
""")
    (tmp_path / "TagsController.php").write_text("""<?php
use Symfony\\Component\\Routing\\Annotation\\Route;
/**
 * @Route("/api")
 */
class TagsController {
    /**
     * @Route("/tags", methods={"GET", "HEAD"}, name="tags")
     */
    public function tags() {}
    #[Route('/attr', methods: ['PUT'])]
    public function attr() {}
}
""")
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert got == [("GET", "/api/tags"), ("HEAD", "/api/tags"), ("POST", "/api/users/login"), ("PUT", "/api/attr")]


def test_koa_router_del_is_delete(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"koa-router": "^7"}}')
    (tmp_path / "routes.js").write_text("""const router = require('koa-router')();
router.del('/articles/:slug', auth, remove);
router.get('/articles', list);
knex('articles').del();
redis.del('key');
""")
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [("DELETE", "/articles/:slug"), ("GET", "/articles")]


def test_javalin_handler_only_verbs_inside_path_blocks(tmp_path):
    (tmp_path / "Router.kt").write_text("""import io.javalin.Javalin
import io.javalin.apibuilder.ApiBuilder.*
fun routes(app: Javalin) {
    app.routes {
        path("user") {
            get(userController::current, Roles.AUTH)
            put(userController::update, Roles.AUTH)
        }
        path("articles") {
            get(articleController::list)
            path("{slug}") {
                get(articleController::show, Roles.ANYONE)
                delete(articleController::remove, Roles.AUTH)
                get("comments", commentController::list)
            }
        }
    }
}
""")
    assert sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]) == [
        ("DELETE", "/articles/{slug}"), ("GET", "/articles"), ("GET", "/articles/{slug}"), ("GET", "/articles/{slug}/comments"),
        ("GET", "/user"), ("PUT", "/user"),
    ]


def test_kotlin_jaxrs_resolves_constants_and_templates_across_files(tmp_path):
    (tmp_path / "Routes.kt").write_text('object Routes {\n    const val ARTICLES_PATH = "/articles"\n    const val USERS_PATH = "/users"\n}\n')
    (tmp_path / "ArticleResource.kt").write_text("""import javax.ws.rs.GET
import javax.ws.rs.POST
import javax.ws.rs.Path
@Path(ARTICLES_PATH)
class ArticleResource {
    @GET
    @Path("/{slug}")
    fun show() = 1
    @POST
    @Path("$USERS_PATH/login")
    fun login() = 2
    @GET
    @Path("/$MISSING/x")
    fun unknown() = 3
}
""")
    eps = {(e["method"], e["path"]): e for e in map_api_endpoints(tmp_path)["endpoints"]}
    assert ("GET", "/articles/{slug}") in eps and not eps[("GET", "/articles/{slug}")]["unresolved"]
    assert ("POST", "/articles/users/login") in eps
    (path, entry), = [(k, v) for k, v in eps.items() if "MISSING" in k[1]]
    assert entry["unresolved"] is True and entry["note"]  # never presented as a real route


def test_java_jaxrs_path_constants_are_resolved(tmp_path):
    (tmp_path / "Paths.java").write_text('public final class Paths { public static final String TAGS = "/tags"; }\n')
    (tmp_path / "TagResource.java").write_text("""import javax.ws.rs.GET;
import javax.ws.rs.Path;
@Path(Paths.TAGS)
public class TagResource {
    @GET
    public String list() { return ""; }
}
""")
    assert [(e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]] == [("GET", "/tags")]


def test_fastify_route_with_a_runtime_prefix_is_listed_as_partly_unresolved(tmp_path):
    (tmp_path / "routes.js").write_text("""const fp = require('fastify-plugin')
async function articles (server, options) {
  server.route({ method: 'GET', path: options.prefix + 'articles', handler: list })
  server.route({ method: 'POST', url: '/fixed', handler: make })
}
""")
    eps = {(e["method"], e["path"]): e for e in map_api_endpoints(tmp_path)["endpoints"]}
    assert eps[("GET", "/articles")]["unresolved"] is True and eps[("GET", "/articles")]["note"]
    assert eps[("POST", "/fixed")]["unresolved"] is False


def test_a_symfony_class_route_is_an_endpoint_only_for_an_invokable_controller(tmp_path):
    (tmp_path / "A.php").write_text("<?php\n#[Route('/empty')]\nclass A {}\n#[Route('/other')]\nclass B { public function helper() {} }\n")
    (tmp_path / "C.php").write_text("<?php\nuse Symfony\\Component\\Routing\\Annotation\\Route;\n#[Route('/inv', methods: ['POST'])]\nclass C { public function __invoke() {} }\n")
    assert [(e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]] == [("POST", "/inv")]


def test_gorilla_methods_then_path_chain(tmp_path):
    (tmp_path / "go.mod").write_text("module x\nrequire github.com/gorilla/mux v1.8.0\n")
    (tmp_path / "r.go").write_text("""package rest
import "github.com/gorilla/mux"
func Init(router *mux.Router) {
	router.Methods("GET").Path("/tags").Handler(h)
	router.Methods("PUT", "PATCH").Path("/articles/{slug}").Handler(h)
	router.Path("/other").Methods("DELETE").Handler(h)
}
""")
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert got == [("DELETE", "/other"), ("GET", "/tags"), ("PATCH", "/articles/{slug}"), ("PUT", "/articles/{slug}")]


def test_lumen_router_variable_routes_compose_group_prefixes(tmp_path):
    (tmp_path / "routes").mkdir()
    (tmp_path / "routes" / "web.php").write_text("""<?php
$router->get('/', function () { return 'x'; });
$router->group(['prefix' => 'api'], function ($router) {
    $router->post('users/login', 'AuthController@login');
    $router->group(['prefix' => 'articles'], function ($router) {
        $router->delete('{slug}', 'ArticleController@destroy');
    });
});
$cache->get('not-a-route');
""")
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert got == [("DELETE", "/api/articles/{slug}"), ("GET", "/"), ("POST", "/api/users/login")]


def test_go_vendor_directory_is_not_scanned_for_routes(tmp_path):
    (tmp_path / "go.mod").write_text("module x\nrequire github.com/gin-gonic/gin v1\n")
    (tmp_path / "main.go").write_text('package main\nimport "github.com/gin-gonic/gin"\nfunc main() { r := gin.Default(); r.GET("/mine", h) }\n')
    vendored = tmp_path / "vendor" / "github.com" / "gin-gonic" / "gin"
    vendored.mkdir(parents=True)
    (vendored / "gin.go").write_text('package gin\nfunc example() { r := gin.Default(); r.GET("/vendored", h) }\n')
    assert [(e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]] == [("GET", "/mine")]


def test_play_conf_routes_file(tmp_path):
    (tmp_path / "conf").mkdir()
    (tmp_path / "conf" / "routes").write_text("""# Routes
GET     /                        controllers.Home.index
GET     /articles/:slug          controllers.Articles.show(slug: String)
POST    /articles                controllers.Articles.create   # trailing comment
DELETE  /files/*path             controllers.Files.remove(path)
GET     /items/$id<[0-9]+>       controllers.Items.show(id: Long)
->      /admin                   admin.Routes
# GET   /commented               controllers.Nope.out
""")
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert got == [("DELETE", "/files/{path}"), ("GET", "/"), ("GET", "/articles/{slug}"), ("GET", "/items/{id}"), ("POST", "/articles")]


def test_a_source_file_with_invalid_utf8_does_not_crash_the_scan(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"express": "^4"}}')
    (tmp_path / "app.js").write_bytes(b"const app = require('express')();\napp.get('/ok', h);\napp.get('/caf\xa0\xe9', h);\n")
    (tmp_path / "Main.java").write_bytes(b'import static spark.Spark.*;\nclass M { void f() { get("/j\xa0", (q, r) -> 1); get("/fine", (q, r) -> 2); } }\n')
    paths = {e["path"] for e in map_api_endpoints(tmp_path)["endpoints"]}
    assert "/ok" in paths and "/fine" in paths


def test_a_go_vendor_directory_is_skipped_only_when_it_is_a_go_vendor_tree(tmp_path):
    from aletheore.scanner.graph import _iter_source_files
    (tmp_path / "go.mod").write_text("module x\n")
    (tmp_path / "main.go").write_text("package main\n")
    (tmp_path / "vendor" / "github.com" / "a").mkdir(parents=True)
    (tmp_path / "vendor" / "modules.txt").write_text("# github.com/a v1\n")
    (tmp_path / "vendor" / "github.com" / "a" / "a.go").write_text("package a\n")
    assert [p.name for p in _iter_source_files(tmp_path)] == ["go.mod", "main.go"]
    # a vendor directory with no modules.txt (not `go mod vendor` output) is the project's own and is kept
    (tmp_path / "vendor" / "modules.txt").unlink()
    assert "a.go" in {p.name for p in _iter_source_files(tmp_path)}
