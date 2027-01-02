import pytest

from aletheore.endpoints import map_api_endpoints


def _routes(tmp_path, code):
    (tmp_path / "main.go").write_text(code)
    return sorted((e["framework"], e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])


def test_chi_verbs_and_nested_route_closures_compose_prefixes(tmp_path):
    code = """package main
import "github.com/go-chi/chi/v5"
func main() {
	r := chi.NewRouter()
	r.Get("/users", list)
	r.Route("/api", func(r chi.Router) {
		r.Post("/items", add)
		r.Route("/v2", func(r chi.Router) { r.Delete("/items/{id}", del) })
	})
	r.Method("PUT", "/thing", put)
	r.HandleFunc("/any", anyh)
}
"""
    assert _routes(tmp_path, code) == [
        ("chi", "ANY", "/any"),
        ("chi", "DELETE", "/api/v2/items/{id}"),
        ("chi", "GET", "/users"),
        ("chi", "POST", "/api/items"),
        ("chi", "PUT", "/thing"),
    ]


def test_chi_group_closure_without_a_path_adds_no_prefix(tmp_path):
    code = """package main
import "github.com/go-chi/chi/v5"
func main() {
	r := chi.NewRouter()
	r.Group(func(r chi.Router) { r.Get("/private", p) })
}
"""
    assert _routes(tmp_path, code) == [("chi", "GET", "/private")]


def test_echo_routes_are_labelled_echo_and_follow_groups(tmp_path):
    code = """package main
import "github.com/labstack/echo/v4"
func main() {
	e := echo.New()
	e.GET("/users", list)
	e.HEAD("/ping", ping)
	g := e.Group("/api")
	g.POST("/items", add)
	e.Any("/any", anyh)
}
"""
    assert _routes(tmp_path, code) == [
        ("echo", "ANY", "/any"),
        ("echo", "GET", "/users"),
        ("echo", "HEAD", "/ping"),
        ("echo", "POST", "/api/items"),
    ]


def test_fiber_routes_follow_groups(tmp_path):
    code = """package main
import "github.com/gofiber/fiber/v2"
func main() {
	app := fiber.New()
	app.Get("/users", list)
	api := app.Group("/api")
	api.Post("/items", add)
	app.All("/any", anyh)
}
"""
    assert _routes(tmp_path, code) == [
        ("fiber", "ANY", "/any"),
        ("fiber", "GET", "/users"),
        ("fiber", "POST", "/api/items"),
    ]


def test_fiber_route_unwraps_handler_and_ignores_header_get(tmp_path):
    (tmp_path / "main.go").write_text('''package main
import "github.com/gofiber/fiber/v2"
func Verify(ctx fiber.Ctx) error {
	authorization := ctx.Get("Authorization")
	_ = authorization
	return nil
}
func main() {
	app := fiber.New()
	app.Get("/users/:id", controllers.ProcessHandlers(controller.GetUser, auth))
}
''')
    endpoints = map_api_endpoints(tmp_path)["endpoints"]

    assert len(endpoints) == 1
    assert endpoints[0]["path"] == "/users/:id"
    assert endpoints[0]["handler"] == "controller.GetUser"


def test_gin_file_is_unchanged_by_the_framework_split(tmp_path):
    code = 'package main\nimport "github.com/gin-gonic/gin"\nfunc main() {\n\tr := gin.Default()\n\tr.GET("/x", h)\n}\n'
    assert _routes(tmp_path, code) == [("gin", "GET", "/x")]


def test_httprouter_verbs_and_handle_are_labelled_httprouter(tmp_path):
    code = """package main
import "github.com/julienschmidt/httprouter"
func main() {
	r := httprouter.New()
	r.GET("/users/:id", get)
	r.POST("/items", add)
	r.Handle("PUT", "/thing", put)
}
"""
    assert _routes(tmp_path, code) == [
        ("httprouter", "GET", "/users/:id"), ("httprouter", "POST", "/items"), ("httprouter", "PUT", "/thing"),
    ]


def test_gorilla_methods_given_as_net_http_constants_are_read(tmp_path):
    code = """package main
import (
	"net/http"
	"github.com/gorilla/mux"
)
func main() {
	r := mux.NewRouter()
	r.HandleFunc("/get", h).Methods(http.MethodGet, http.MethodHead)
	r.HandleFunc("/mixed", h).Methods("PUT", http.MethodPost)
	r.Handle("/handle", hh).Methods(http.MethodDelete)
	r.Path("/path").Methods(http.MethodPatch).HandlerFunc(h)
	r.Methods(http.MethodOptions).Path("/first").HandlerFunc(h)
}
"""
    assert _routes(tmp_path, code) == [
        ("gorilla_mux", "DELETE", "/handle"),
        ("gorilla_mux", "GET", "/get"),
        ("gorilla_mux", "HEAD", "/get"),
        ("gorilla_mux", "OPTIONS", "/first"),
        ("gorilla_mux", "PATCH", "/path"),
        ("gorilla_mux", "POST", "/mixed"),
        ("gorilla_mux", "PUT", "/mixed"),
    ]


def test_a_method_argument_that_is_not_a_net_http_method_constant_is_not_read_as_one(tmp_path):
    code = """package main
import (
	"net/http"
	"github.com/gorilla/mux"
)
func main() {
	r := mux.NewRouter()
	r.HandleFunc("/other-package", h).Methods(verbs.MethodGet)
	r.HandleFunc("/not-a-method", h).Methods(http.StatusOK)
	r.HandleFunc("/one-of-two", h).Methods(http.MethodGet, custom)
}
"""
    assert _routes(tmp_path, code) == [("gorilla_mux", "GET", "/one-of-two")]


def test_chi_method_and_methodfunc_take_a_literal_or_a_net_http_constant(tmp_path):
    code = """package main
import (
	"net/http"
	"github.com/go-chi/chi/v5"
)
func main() {
	r := chi.NewRouter()
	r.Method(http.MethodPut, "/method-const", h)
	r.MethodFunc("GET", "/func-literal", h)
	r.Route("/api", func(r chi.Router) { r.MethodFunc(http.MethodDelete, "/func-const", h) })
	r.MethodFunc(verb, "/variable", h)
}
"""
    assert _routes(tmp_path, code) == [
        ("chi", "DELETE", "/api/func-const"), ("chi", "GET", "/func-literal"), ("chi", "PUT", "/method-const"),
    ]


def test_httprouter_handle_handler_and_handlerfunc_take_a_net_http_constant(tmp_path):
    code = """package main
import (
	"net/http"
	"github.com/julienschmidt/httprouter"
)
func main() {
	r := httprouter.New()
	r.Handle(http.MethodPut, "/handle", h)
	r.Handler(http.MethodGet, "/handler", hh)
	r.HandlerFunc(http.MethodPost, "/handler-func", h)
	r.HandlerFunc(verb, "/variable", h)
}
"""
    assert _routes(tmp_path, code) == [
        ("httprouter", "GET", "/handler"), ("httprouter", "POST", "/handler-func"), ("httprouter", "PUT", "/handle"),
    ]


def test_file_importing_two_frameworks_keeps_both_sets_of_routes(tmp_path):
    code = """package main
import (
	"github.com/go-chi/chi/v5"
	"github.com/labstack/echo/v4"
)
func main() {
	r := chi.NewRouter()
	r.Get("/a", a)
	e := echo.New()
	e.GET("/b", b)
}
"""
    assert _routes(tmp_path, code) == [("chi", "GET", "/a"), ("echo", "GET", "/b")]


def test_chi_file_that_also_registers_plain_net_http_handlers_keeps_them(tmp_path):
    code = """package main
import (
	"net/http"
	"github.com/go-chi/chi/v5"
)
func main() {
	r := chi.NewRouter()
	r.Get("/a", a)
	http.HandleFunc("/health", h)
}
"""
    assert _routes(tmp_path, code) == [("chi", "GET", "/a"), ("go_net_http", "ANY", "/health")]


def test_gin_head_options_and_handle_with_a_method_are_listed(tmp_path):
    # `Handle("GET", "/lit", h)` was read by the net/http matcher as a route whose path is `GET`
    code = """package main
import (
	"net/http"
	"github.com/gin-gonic/gin"
)
func main() {
	http.HandleFunc("/health", health)
	r := gin.Default()
	api := r.Group("/api")
	api.HEAD("/metrics", metrics)
	api.OPTIONS("/*any", cors)
	r.Handle("GET", "/lit", h)
	r.Handle("PROPFIND", "/dav/*path", dav)
}
"""
    assert _routes(tmp_path, code) == [
        ("gin", "GET", "/lit"),
        ("gin", "HEAD", "/api/metrics"),
        ("gin", "OPTIONS", "/api/*any"),
        ("gin", "PROPFIND", "/dav/*path"),
        ("go_net_http", "ANY", "/health"),
    ]


@pytest.mark.parametrize("imported,body,expected", [
    ("net/http", "http.HandleFunc(`/std/{id}`, h)\n\thttp.Handle(`GET /std`, hh)",
     [("go_net_http", "ANY", "/std/{id}"), ("go_net_http", "GET", "/std")]),
    ("github.com/gorilla/mux", "r := mux.NewRouter()\n\tr.HandleFunc(`/mux/{n:[\\d]+}`, h).Methods(\"GET\")\n\tr.Path(`/mux/p`).Methods(\"PUT\")",
     [("gorilla_mux", "GET", r"/mux/{n:[\d]+}"), ("gorilla_mux", "PUT", "/mux/p")]),
    ("github.com/gin-gonic/gin", "r := gin.Default()\n\tr.GET(`/gin/:id`, h)\n\tv1 := r.Group(`/v1`)\n\tv1.POST(`/items`, h)",
     [("gin", "GET", "/gin/:id"), ("gin", "POST", "/v1/items")]),
    ("github.com/labstack/echo/v4", "e := echo.New()\n\te.GET(`/echo/:id`, h)\n\tg := e.Group(`/api`)\n\tg.POST(`/items`, h)",
     [("echo", "GET", "/echo/:id"), ("echo", "POST", "/api/items")]),
    ("github.com/gofiber/fiber/v2", "app := fiber.New()\n\tapp.Get(`/fiber/:id`, h)", [("fiber", "GET", "/fiber/:id")]),
    ("github.com/go-chi/chi/v5", "r := chi.NewRouter()\n\tr.Route(`/chi`, func(r chi.Router) { r.Get(`/{id:\\d+}`, h) })\n\tr.Method(\"PUT\", `/thing`, h)",
     [("chi", "GET", r"/chi/{id:\d+}"), ("chi", "PUT", "/thing")]),
    ("github.com/julienschmidt/httprouter", "r := httprouter.New()\n\tr.GET(`/hr/:id`, h)\n\tr.Handle(\"PUT\", `/thing`, h)",
     [("httprouter", "GET", "/hr/:id"), ("httprouter", "PUT", "/thing")]),
], ids=["net_http", "gorilla_mux", "gin", "echo", "fiber", "chi", "httprouter"])
def test_a_path_written_as_a_raw_string_is_read(tmp_path, imported, body, expected):
    code = f'package main\nimport "{imported}"\nfunc main() {{\n\t{body}\n}}\n'
    assert _routes(tmp_path, code) == sorted(expected)


def test_a_gorilla_path_prefix_written_as_a_raw_string_is_listed(tmp_path):
    code = 'package main\nimport "github.com/gorilla/mux"\nfunc main() {\n\tapi := r.PathPrefix(`/api`).Subrouter()\n}\n'
    assert _routes(tmp_path, code) == [("gorilla_mux", None, "/api")]


def test_an_escape_in_a_path_is_decoded_and_a_raw_string_is_taken_as_written(tmp_path):
    code = r"""package main
import "github.com/go-chi/chi/v5"
func main() {
	r := chi.NewRouter()
	r.Get("/ratings/{id:\\d+}/votes", h)
	r.Post("/caf\u00e9/\"new\"", h)
	r.Patch(`/raw\x2f\tkept/{id:\d+}`, h)
	r.Put("/hex\x2fpath\101\tend\xc3\xa9", h)
	r.Delete("/wide\U0001F600", h)
}
"""
    assert _routes(tmp_path, code) == [
        ("chi", "DELETE", "/wide\U0001F600"),
        ("chi", "GET", r"/ratings/{id:\d+}/votes"),
        ("chi", "PATCH", r"/raw\x2f\tkept/{id:\d+}"),
        ("chi", "POST", '/caf\u00e9/"new"'),
        ("chi", "PUT", "/hex/pathA\tend\u00e9"),  # `\xc3\xa9` is two bytes of one UTF-8 character
    ]


def test_an_escape_go_would_reject_is_kept_as_written_and_a_non_utf8_byte_is_percent_encoded(tmp_path):
    code = r"""package main
import "github.com/go-chi/chi/v5"
func main() {
	r := chi.NewRouter()
	r.Get("/big\UFFFFFFFF/x", h)
	r.Post("/oct\777/x", h)
	r.Put("/half\ud800/x", h)
	r.Patch("/byte\xff/x", h)
	r.Options("/mixed\xff\x2fend", h)
	r.Head("/lit\\xff/x", h)
}
"""
    assert _routes(tmp_path, code) == [
        ("chi", "GET", r"/big\UFFFFFFFF/x"),
        ("chi", "HEAD", r"/lit\xff/x"),  # a backslash, then `xff`: not the byte below
        ("chi", "OPTIONS", "/mixed%FF/end"),  # the byte is percent-encoded, the `\x2f` next to it is decoded
        ("chi", "PATCH", "/byte%FF/x"), ("chi", "POST", r"/oct\777/x"),
        ("chi", "PUT", r"/half\ud800/x"),
    ]


def test_a_non_utf8_byte_in_a_raw_string_is_percent_encoded_as_in_an_interpreted_one(tmp_path):
    (tmp_path / "main.go").write_bytes(
        b'package main\nimport "github.com/go-chi/chi/v5"\nfunc main() {\n\tr := chi.NewRouter()\n'
        b"\tr.Get(`/raw\xff/x`, h)\n\tr.Post(\"/esc\\xff/x\", h)\n}\n"
    )
    found = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert found == [("GET", "/raw%FF/x"), ("POST", "/esc%FF/x")]


def test_echo_add_and_match_take_the_method_as_an_argument(tmp_path):
    code = """package main
import (
	"net/http"
	"github.com/labstack/echo/v4"
)
func main() {
	e := echo.New()
	g := e.Group("/api")
	e.Add("GET", "/lit", h)
	e.Add(http.MethodPost, "/const", h)
	g.Match([]string{http.MethodGet, "PUT"}, "/both", h)
	e.Add(method, "/variable", h)
	cache.Add("key", "value", ttl)
}
"""
    assert _routes(tmp_path, code) == [
        ("echo", "GET", "/api/both"),
        ("echo", "GET", "/lit"),
        ("echo", "POST", "/const"),
        ("echo", "PUT", "/api/both"),
    ]


def test_fiber_add_takes_one_method_or_a_list(tmp_path):
    code = """package main
import "github.com/gofiber/fiber/v3"
func main() {
	app := fiber.New()
	api := app.Group("/api")
	app.Add("GET", "/v2", h)
	api.Add(fiber.MethodDelete, "/const", h)
	app.Add([]string{fiber.MethodGet, "POST"}, "/many", h)
	app.Add([]string{method}, "/variable", h)
}
"""
    assert _routes(tmp_path, code) == [
        ("fiber", "DELETE", "/api/const"),
        ("fiber", "GET", "/many"),
        ("fiber", "GET", "/v2"),
        ("fiber", "POST", "/many"),
    ]


def test_an_add_call_whose_second_argument_is_not_a_path_is_not_a_route(tmp_path):
    # `Add(method, path, h)` is the shape of any three-argument `Add`: a route path starts with a slash
    code = """package main
import "github.com/labstack/echo/v4"
func main() {
	e := echo.New()
	e.Add("GET", "/real", h)
	cache.Add("KEY", "VALUE", ttl)
	set.Add("GET", "not-a-path", x)
}
"""
    assert _routes(tmp_path, code) == [("echo", "GET", "/real")]


def test_echo_handler_is_the_second_argument_and_gin_handler_is_the_last(tmp_path):
    (tmp_path / "echo.go").write_text(
        'package main\nimport "github.com/labstack/echo/v4"\n'
        'func main() {\n\te := echo.New()\n\te.GET("/users", listUsers, authMiddleware)\n}\n'
    )
    (tmp_path / "gin.go").write_text(
        'package main\nimport "github.com/gin-gonic/gin"\n'
        'func main() {\n\tr := gin.Default()\n\tr.GET("/items", authMiddleware, listItems)\n}\n'
    )
    handlers = {e["path"]: e["handler"] for e in map_api_endpoints(tmp_path)["endpoints"]}
    assert handlers == {"/users": "listUsers", "/items": "listItems"}
