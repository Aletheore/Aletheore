package main

import (
	"context"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"github.com/labstack/echo/v4"
	"go.opentelemetry.io/contrib/instrumentation/github.com/labstack/echo/otelecho"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/sdk/resource"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	semconv "go.opentelemetry.io/otel/semconv/v1.26.0"
)

func index(c echo.Context) error   { return c.JSON(200, map[string]any{"ok": true}) }
func health(c echo.Context) error  { return c.JSON(200, map[string]any{"ok": true}) }
func me(c echo.Context) error      { return c.JSON(200, map[string]any{"me": true}) }
func getUser(c echo.Context) error { return c.JSON(200, map[string]any{"id": c.Param("id")}) }
func userPost(c echo.Context) error {
	return c.JSON(200, map[string]any{"user": c.Param("uid"), "post": c.Param("pid")})
}
func getFile(c echo.Context) error { return c.JSON(200, map[string]any{"name": c.Param("*")}) }
func createOrder(c echo.Context) error {
	return c.JSON(201, map[string]any{"created": true})
}
func listItems(c echo.Context) error { return c.JSON(200, map[string]any{"items": []string{}}) }
func getItem(c echo.Context) error   { return c.JSON(200, map[string]any{"id": c.Param("id")}) }

func main() {
	ctx := context.Background()
	exp, err := otlptracehttp.New(ctx, otlptracehttp.WithEndpointURL(os.Getenv("OTEL_COLLECTOR")+"/v1/traces"))
	if err != nil {
		panic(err)
	}
	tp := sdktrace.NewTracerProvider(sdktrace.WithBatcher(exp),
		sdktrace.WithResource(resource.NewSchemaless(semconv.ServiceName("otel-map-echo"))))
	otel.SetTracerProvider(tp)
	otel.SetTextMapPropagator(propagation.TraceContext{})

	e := echo.New()
	e.HideBanner = true
	e.Use(otelecho.Middleware("otel-map-echo"))

	handlers := map[string]string{}
	register := func(method, path string, h echo.HandlerFunc, name string) {
		e.Add(method, path, h)
		handlers[method+" "+path] = name
	}
	// Ground truth from Echo's own router: the path pattern it matched and the handler registered for it.
	e.Use(func(next echo.HandlerFunc) echo.HandlerFunc {
		return func(c echo.Context) error {
			key := c.Request().Method + " " + c.Path()
			if name, ok := handlers[key]; ok {
				c.Response().Header().Set("X-Truth-Route", c.Path())
				c.Response().Header().Set("X-Truth-Handler", name)
				c.Response().Header().Set("X-Truth-File", "main.go")
			}
			return next(c)
		}
	})
	register("GET", "/", index, "index")
	register("GET", "/health", health, "health")
	register("GET", "/users/me", me, "me")
	register("GET", "/users/:id", getUser, "getUser")
	register("GET", "/users/:uid/posts/:pid", userPost, "userPost")
	register("DELETE", "/users/:uid/posts/:pid", userPost, "userPost")
	register("GET", "/files/*", getFile, "getFile")
	register("POST", "/orders", createOrder, "createOrder")
	g := e.Group("/api/v1")
	g.GET("/items", listItems)
	handlers["GET /api/v1/items"] = "listItems"
	g.GET("/items/:id", getItem)
	handlers["GET /api/v1/items/:id"] = "getItem"

	srv := &http.Server{Addr: "127.0.0.1:" + os.Args[1], Handler: e}
	done := make(chan struct{})
	go func() {
		sig := make(chan os.Signal, 1)
		signal.Notify(sig, syscall.SIGINT, syscall.SIGTERM)
		<-sig
		// Separate budgets: a slow server shutdown must not leave the tracer flush with an expired context.
		downSrv, cancelSrv := context.WithTimeout(context.Background(), 5*time.Second)
		_ = srv.Shutdown(downSrv)
		cancelSrv()
		downTrace, cancelTrace := context.WithTimeout(context.Background(), 5*time.Second)
		_ = tp.Shutdown(downTrace)
		cancelTrace()
		close(done)
	}()
	_ = srv.ListenAndServe()
	<-done
	_ = strings.ToLower
}
