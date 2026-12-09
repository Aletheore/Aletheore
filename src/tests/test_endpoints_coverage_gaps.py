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
