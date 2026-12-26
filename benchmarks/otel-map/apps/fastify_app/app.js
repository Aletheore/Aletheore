require("./tracing");
const fastify = require("fastify")({ logger: false });

fastify.addHook("onSend", async (request, reply) => {
  const url = request.routeOptions && request.routeOptions.url;
  if (url && request.routeOptions.handler) {
    reply.header("X-Truth-Route", url);
    reply.header("X-Truth-Handler", request.routeOptions.handler.name);
    reply.header("X-Truth-File", "app.js");
  }
});

async function index() { return { ok: true }; }
async function health() { return { ok: true }; }
async function me() { return { me: true }; }
async function getUser(req) { return { id: req.params.id }; }
async function userPost(req) { return { user: req.params.uid, post: req.params.pid }; }
async function getFile(req) { return { name: req.params["*"] }; }
async function createOrder(req, reply) { reply.code(201); return { created: true }; }
async function listItems() { return { items: [] }; }
async function getItem(req) { return { id: req.params.id }; }

fastify.get("/", index);
fastify.get("/health", health);
fastify.get("/users/me", me);
fastify.get("/users/:id", getUser);
fastify.get("/users/:uid/posts/:pid", userPost);
fastify.delete("/users/:uid/posts/:pid", userPost);
fastify.get("/files/*", getFile);
fastify.post("/orders", createOrder);
fastify.register(async (api) => {
  api.get("/items", listItems);
  api.get("/items/:id", getItem);
}, { prefix: "/api/v1" });

fastify.listen({ port: Number(process.argv[2]), host: "127.0.0.1" });
for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => fastify.close().then(() => process.emit("otel-flush")));
