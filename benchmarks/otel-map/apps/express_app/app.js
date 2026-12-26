require("./tracing");
const express = require("express");
const app = express();

function stamp(route, handler) {
  return (req, res, next) => {
    res.set("X-Truth-Route", route);
    res.set("X-Truth-Handler", handler);
    res.set("X-Truth-File", "app.js");
    next();
  };
}

function index(req, res) { res.json({ ok: true }); }
function health(req, res) { res.json({ ok: true }); }
function me(req, res) { res.json({ me: true }); }
function getUser(req, res) { res.json({ id: req.params.id }); }
function userPost(req, res) { res.json({ user: req.params.uid, post: req.params.pid }); }
function createOrder(req, res) { res.status(201).json({ created: true }); }
function listItems(req, res) { res.json({ items: [] }); }
function getItem(req, res) { res.json({ id: req.params.id }); }
function getFile(req, res) { res.json({ name: req.params.name }); }

app.get("/", stamp("/", "index"), index);
app.get("/health", stamp("/health", "health"), health);
app.get("/users/me", stamp("/users/me", "me"), me);
app.get("/users/:id", stamp("/users/:id", "getUser"), getUser);
app.get("/users/:uid/posts/:pid", stamp("/users/:uid/posts/:pid", "userPost"), userPost);
app.delete("/users/:uid/posts/:pid", stamp("/users/:uid/posts/:pid", "userPost"), userPost);
app.get("/files/*name", stamp("/files/*name", "getFile"), getFile);
app.post("/orders", stamp("/orders", "createOrder"), createOrder);

const router = express.Router();
router.get("/items", stamp("/api/v1/items", "listItems"), listItems);
router.get("/items/:id", stamp("/api/v1/items/:id", "getItem"), getItem);
app.use("/api/v1", router);

app.listen(Number(process.argv[2]), "127.0.0.1");
