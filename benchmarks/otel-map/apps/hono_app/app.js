import { serve } from "@hono/node-server";
import { httpInstrumentationMiddleware } from "@hono/otel";
import { NodeTracerProvider, BatchSpanProcessor } from "@opentelemetry/sdk-trace-node";
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-http";
import { resourceFromAttributes } from "@opentelemetry/resources";
import { Hono } from "hono";
import { matchedRoutes } from "hono/route";

const provider = new NodeTracerProvider({
  resource: resourceFromAttributes({ "service.name": "otel-map-hono" }),
  spanProcessors: [new BatchSpanProcessor(new OTLPTraceExporter({ url: process.env.OTEL_COLLECTOR + "/v1/traces" }))],
});
provider.register();

const app = new Hono();
app.use(httpInstrumentationMiddleware());

// Ground truth: the route Hono matched, taken from its own router after dispatch.
app.use(async (c, next) => {
  await next();
  const handlers = matchedRoutes(c).filter((r) => r.method !== "ALL");
  const route = handlers.length ? handlers[handlers.length - 1].path : null;
  if (route) {
    c.res.headers.set("X-Truth-Route", route);
    c.res.headers.set("X-Truth-Handler", c.get("handlerName") ?? "handler");
    c.res.headers.set("X-Truth-File", "app.js");
  }
});

const named = (name, fn) => async (c) => {
  c.set("handlerName", name);
  return fn(c);
};

app.get("/", named("index", (c) => c.json({ ok: true })));
app.get("/health", named("health", (c) => c.json({ ok: true })));
app.get("/users/me", named("me", (c) => c.json({ me: true })));
app.get("/users/:id{[0-9]+}", named("getUser", (c) => c.json({ id: c.req.param("id") })));
app.get("/users/:id/posts/:pid", named("userPost", (c) => c.json({ user: c.req.param("id"), post: c.req.param("pid") })));
app.delete("/users/:id/posts/:pid", named("userPostDelete", (c) => c.json({ user: c.req.param("id") })));
app.get("/files/*", named("getFile", (c) => c.json({ name: c.req.path })));
app.post("/orders", named("createOrder", (c) => c.json({ created: true }, 201)));
const v1 = new Hono();
v1.get("/items", named("listItems", (c) => c.json({ items: [] })));
v1.get("/items/:id{[0-9]+}", named("getItem", (c) => c.json({ id: c.req.param("id") })));
app.route("/api/v1", v1);

const server = serve({ fetch: app.fetch, port: Number(process.argv[2]), hostname: "127.0.0.1" });
for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => {
    server.close();
    provider.shutdown().finally(() => process.exit(0));
  });
}
