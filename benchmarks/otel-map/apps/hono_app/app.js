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

// Plain named handlers, so the scanner can resolve each route to a symbol; each records its own name as the handler truth.
const index = (c) => (c.set("handlerName", "index"), c.json({ ok: true }));
const health = (c) => (c.set("handlerName", "health"), c.json({ ok: true }));
const me = (c) => (c.set("handlerName", "me"), c.json({ me: true }));
const getUser = (c) => (c.set("handlerName", "getUser"), c.json({ id: c.req.param("id") }));
const userPost = (c) => (c.set("handlerName", "userPost"), c.json({ user: c.req.param("id"), post: c.req.param("pid") }));
const getFile = (c) => (c.set("handlerName", "getFile"), c.json({ name: c.req.path }));
const createOrder = (c) => (c.set("handlerName", "createOrder"), c.json({ created: true }, 201));
const listItems = (c) => (c.set("handlerName", "listItems"), c.json({ items: [] }));
const getItem = (c) => (c.set("handlerName", "getItem"), c.json({ id: c.req.param("id") }));

app.get("/", index);
app.get("/health", health);
app.get("/users/me", me);
app.get("/users/:id{[0-9]+}", getUser);
app.get("/users/:id/posts/:pid", userPost);
app.delete("/users/:id/posts/:pid", userPost);
app.get("/files/*", getFile);
app.post("/orders", createOrder);
const v1 = new Hono();
v1.get("/items", listItems);
v1.get("/items/:id{[0-9]+}", getItem);
app.route("/api/v1", v1);

const server = serve({ fetch: app.fetch, port: Number(process.argv[2]), hostname: "127.0.0.1" });
for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => {
    server.close();
    provider.shutdown().finally(() => process.exit(0));
  });
}
