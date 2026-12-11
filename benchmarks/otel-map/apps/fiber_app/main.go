package main

import (
	"context"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"github.com/gofiber/contrib/otelfiber/v2"
	"github.com/gofiber/fiber/v2"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/sdk/resource"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	semconv "go.opentelemetry.io/otel/semconv/v1.26.0"
)

func index(c *fiber.Ctx) error  { return c.JSON(fiber.Map{"ok": true}) }
func health(c *fiber.Ctx) error { return c.JSON(fiber.Map{"ok": true}) }
func me(c *fiber.Ctx) error     { return c.JSON(fiber.Map{"me": true}) }
func getUser(c *fiber.Ctx) error {
	return c.JSON(fiber.Map{"id": c.Params("id")})
}
func userPost(c *fiber.Ctx) error {
	return c.JSON(fiber.Map{"user": c.Params("id"), "post": c.Params("pid")})
}
func getFile(c *fiber.Ctx) error { return c.JSON(fiber.Map{"name": c.Params("*")}) }
func createOrder(c *fiber.Ctx) error {
	return c.Status(201).JSON(fiber.Map{"created": true})
}
func listItems(c *fiber.Ctx) error { return c.JSON(fiber.Map{"items": []string{}}) }
func getItem(c *fiber.Ctx) error   { return c.JSON(fiber.Map{"id": c.Params("id")}) }

// stamp records the framework's own dispatch as the ground truth: Fiber's matched route path and handler name.
func stamp(c *fiber.Ctx) error {
	err := c.Next()
	if r := c.Route(); r != nil && r.Path != "" && r.Path != "/" || r != nil && r.Path == "/" && c.Path() == "/" {
		if r.Method == c.Method() && len(r.Handlers) > 0 {
			name := r.Name
			if name == "" {
				name = "handler"
			}
			c.Set("X-Truth-Route", r.Path)
			c.Set("X-Truth-Handler", strings.ToLower(name))
			c.Set("X-Truth-File", "main.go")
		}
	}
	return err
}

func main() {
	ctx := context.Background()
	exp, err := otlptracehttp.New(ctx, otlptracehttp.WithEndpointURL(os.Getenv("OTEL_COLLECTOR")+"/v1/traces"))
	if err != nil {
		panic(err)
	}
	tp := sdktrace.NewTracerProvider(sdktrace.WithBatcher(exp),
		sdktrace.WithResource(resource.NewSchemaless(semconv.ServiceName("otel-map-fiber"))))
	otel.SetTracerProvider(tp)
	otel.SetTextMapPropagator(propagation.TraceContext{})

	app := fiber.New(fiber.Config{DisableStartupMessage: true})
	app.Use(otelfiber.Middleware(), stamp)
	app.Get("/", index).Name("index")
	app.Get("/health", health).Name("health")
	app.Get("/users/me", me).Name("me")
	app.Get("/users/:id", getUser).Name("getUser")
	app.Get("/users/:id/posts/:pid", userPost).Name("userPost")
	app.Delete("/users/:id/posts/:pid", userPost).Name("userPostDelete")
	app.Get("/files/*", getFile).Name("getFile")
	app.Post("/orders", createOrder).Name("createOrder")
	v1 := app.Group("/api/v1")
	v1.Get("/items", listItems).Name("listItems")
	v1.Get("/items/:id", getItem).Name("getItem")

	done := make(chan struct{})
	go func() {
		sig := make(chan os.Signal, 1)
		signal.Notify(sig, syscall.SIGINT, syscall.SIGTERM)
		<-sig
		_ = app.ShutdownWithTimeout(5 * time.Second)
		downTrace, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		_ = tp.Shutdown(downTrace)
		cancel()
		close(done)
	}()
	_ = app.Listen("127.0.0.1:" + os.Args[1])
	<-done
}
