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
