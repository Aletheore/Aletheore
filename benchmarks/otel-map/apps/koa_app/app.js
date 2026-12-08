require("./tracing");
const Koa = require("koa");
const Router = require("@koa/router");

const app = new Koa();
const router = new Router();

// Ground truth from koa-router's own match: the route layer that served this method.
app.use(async (ctx, next) => {
  await next();
  const layer = (ctx.matched || []).filter((l) => l.methods.length && l.methods.includes(ctx.method === "HEAD" ? "GET" : ctx.method)).pop();
  if (layer && ctx._matchedRoute) {
    ctx.set("X-Truth-Route", ctx._matchedRoute);
    ctx.set("X-Truth-Handler", layer.stack[layer.stack.length - 1].name);
    ctx.set("X-Truth-File", "app.js");
  }
});

function index(ctx) { ctx.body = { ok: true }; }
function health(ctx) { ctx.body = { ok: true }; }
function me(ctx) { ctx.body = { me: true }; }
function getUser(ctx) { ctx.body = { id: ctx.params.id }; }
function userPost(ctx) { ctx.body = { user: ctx.params.uid, post: ctx.params.pid }; }
function getFile(ctx) { ctx.body = { name: ctx.params.name }; }
function createOrder(ctx) { ctx.status = 201; ctx.body = { created: true }; }
function listItems(ctx) { ctx.body = { items: [] }; }
function getItem(ctx) { ctx.body = { id: ctx.params.id }; }

router.get("/", index);
router.get("/health", health);
router.get("/users/me", me);
router.get("/users/:id", getUser);
router.get("/users/:uid/posts/:pid", userPost);
router.delete("/users/:uid/posts/:pid", userPost);
router.get("/files/:name(.*)", getFile);
router.post("/orders", createOrder);
const api = new Router({ prefix: "/api/v1" });
api.get("/items", listItems);
api.get("/items/:id", getItem);

app.use(router.routes()).use(router.allowedMethods());
app.use(api.routes()).use(api.allowedMethods());
const server = app.listen(Number(process.argv[2]), "127.0.0.1");
for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => server.close(() => process.emit("otel-flush")));
