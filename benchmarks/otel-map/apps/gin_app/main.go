package main

import (
	"context"
	"net/http"
	"os"
	"os/signal"
	"runtime"
	"strings"
	"syscall"
	"time"

	"github.com/gin-gonic/gin"
	"go.opentelemetry.io/contrib/instrumentation/github.com/gin-gonic/gin/otelgin"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/sdk/resource"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	semconv "go.opentelemetry.io/otel/semconv/v1.26.0"
)

func index(c *gin.Context)       { c.JSON(200, gin.H{"ok": true}) }
func health(c *gin.Context)      { c.JSON(200, gin.H{"ok": true}) }
func me(c *gin.Context)          { c.JSON(200, gin.H{"me": true}) }
func getUser(c *gin.Context)     { c.JSON(200, gin.H{"id": c.Param("id")}) }
func userPost(c *gin.Context)    { c.JSON(200, gin.H{"user": c.Param("id"), "post": c.Param("pid")}) }
func getFile(c *gin.Context)     { c.JSON(200, gin.H{"name": c.Param("name")}) }
func createOrder(c *gin.Context) { c.JSON(201, gin.H{"created": true}) }
func listItems(c *gin.Context)   { c.JSON(200, gin.H{"items": []string{}}) }
func getItem(c *gin.Context)     { c.JSON(200, gin.H{"id": c.Param("id")}) }

// stamp records the framework's own dispatch as the ground truth.
func stamp(c *gin.Context) {
	if route := c.FullPath(); route != "" {
		name := c.HandlerName()
		name = name[strings.LastIndex(name, ".")+1:]
		c.Header("X-Truth-Route", route)
		c.Header("X-Truth-Handler", name)
		c.Header("X-Truth-File", "main.go")
	}
	c.Next()
}

func main() {
	_ = runtime.GOOS
	ctx := context.Background()
	exp, err := otlptracehttp.New(ctx, otlptracehttp.WithEndpointURL(os.Getenv("OTEL_COLLECTOR")+"/v1/traces"))
	if err != nil {
		panic(err)
	}
	tp := sdktrace.NewTracerProvider(sdktrace.WithBatcher(exp),
		sdktrace.WithResource(resource.NewSchemaless(semconv.ServiceName("otel-map-gin"))))
	otel.SetTracerProvider(tp)
	otel.SetTextMapPropagator(propagation.TraceContext{})

	r := gin.New()
	r.Use(otelgin.Middleware("otel-map-gin"), stamp)
	r.GET("/", index)
	r.GET("/health", health)
	r.GET("/users/me", me)
	r.GET("/users/:id", getUser)
	r.GET("/users/:id/posts/:pid", userPost)
	r.DELETE("/users/:id/posts/:pid", userPost)
	r.GET("/files/*name", getFile)
	r.POST("/orders", createOrder)
	v1 := r.Group("/api/v1")
	v1.GET("/items", listItems)
	v1.GET("/items/:id", getItem)

	srv := &http.Server{Addr: "127.0.0.1:" + os.Args[1], Handler: r}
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
}
