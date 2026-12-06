from aletheore.endpoints import map_api_endpoints


def _routes(tmp_path, files):
    for name, code in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(code)
    return sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])


def test_koa_router_prefix_option_and_prefix_call(tmp_path):
    code = """const Router = require('@koa/router')
const users = new Router({ prefix: '/api/users' })
users.get('/', list)
users.get('/:id', one)
const items = new Router()
items.prefix('/items')
items.post('/', add)
const plain = new Router()
plain.get('/health', h)
"""
    assert _routes(tmp_path, {"app.js": code}) == [
        ("GET", "/api/users"), ("GET", "/api/users/:id"), ("GET", "/health"), ("POST", "/items"),
    ]


def test_hono_base_path_and_same_file_route_mounts(tmp_path):
    code = """import { Hono } from 'hono'
const app = new Hono()
const api = new Hono().basePath('/v1')
api.get('/ping', (c) => c.text('pong'))
const admin = new Hono()
admin.post('/ban', (c) => c.text('x'))
app.route('/api', api)
app.route('/admin', admin)
app.get('/health', (c) => c.text('ok'))
"""
    assert _routes(tmp_path, {"index.ts": code}) == [("GET", "/api/v1/ping"), ("GET", "/health"), ("POST", "/admin/ban")]


def test_hono_sub_app_imported_from_another_file(tmp_path):
    files = {
        "src/index.ts": "import { Hono } from 'hono'\nimport users from './users'\nimport { posts } from './posts'\nconst app = new Hono()\napp.route('/users', users)\napp.route('/posts', posts)\nexport default app\n",
        "src/users.ts": "import { Hono } from 'hono'\nconst users = new Hono()\nusers.get('/:id', (c) => c.text('u'))\nexport default users\n",
        "src/posts.ts": "import { Hono } from 'hono'\nexport const posts = new Hono()\nposts.delete('/:id', (c) => c.text('p'))\n",
    }
    assert _routes(tmp_path, files) == [("DELETE", "/posts/:id"), ("GET", "/users/:id")]


def test_hono_sub_app_mounted_twice_is_listed_at_both(tmp_path):
    code = "import { Hono } from 'hono'\nconst app = new Hono()\nconst v = new Hono()\nv.get('/x', h)\napp.route('/a', v)\napp.route('/b', v)\n"
    assert _routes(tmp_path, {"i.ts": code}) == [("GET", "/a/x"), ("GET", "/b/x")]


def test_plain_express_files_are_unchanged(tmp_path):
    code = "const router = require('express').Router()\nrouter.get('/x', h)\n"
    assert _routes(tmp_path, {"r.js": code}) == [("GET", "/x")]


def test_koa_root_prefix_does_not_double_the_slash(tmp_path):
    code = "const Router = require('@koa/router')\nconst r = new Router({ prefix: '/' })\nr.get('/api', h)\n"
    assert _routes(tmp_path, {"a.js": code}) == [("GET", "/api")]


def test_prefix_call_on_a_non_router_in_a_file_without_koa_is_ignored(tmp_path):
    code = "const router = require('express').Router()\nconst thing = makeThing()\nthing.prefix('/x')\nrouter.get('/a', h)\n"
    assert _routes(tmp_path, {"a.js": code}) == [("GET", "/a")]


def test_two_routes_on_one_line_each_get_their_own_receiver(tmp_path):
    code = "import { Hono } from 'hono'\nconst app = new Hono()\nconst api = new Hono().basePath('/v1')\napp.get('/a', h); api.get('/b', h)\napp.route('/api', api)\n"
    assert _routes(tmp_path, {"i.ts": code}) == [("GET", "/a"), ("GET", "/api/v1/b")]


def test_constructor_calls_that_are_not_routers_are_not_routes(tmp_path):
    code = """const m = new Map().get("/key")
const v = new URLSearchParams(location.search).get("/name")
const h = new Headers({ a: "b" }).get("/content-type")
const p = (new Map()).get("/paren")
"""
    assert _routes(tmp_path, {"fp.ts": code}) == []


def test_hono_and_elysia_new_expressions_still_yield_routes(tmp_path):
    code = """import { Hono } from 'hono'
new Hono().get("/a", (c) => c.text('a'))
new Elysia().get("/b", () => 'b')
"""
    assert _routes(tmp_path, {"app.ts": code}) == [("GET", "/a"), ("GET", "/b")]


def test_hono_routes_chained_off_the_constructor_are_all_reported(tmp_path):
    # https://github.com/Aletheore/Aletheore/issues/1355 — only the first call was kept
    code = """import { Hono } from "hono"
const app = new Hono()
  .get("/a", (c) => c.text("a"))
  .post("/b", (c) => c.text("b"))
  .put("/c", (c) => c.text("c"))
export default app
"""
    assert _routes(tmp_path, {"index.ts": code}) == [("GET", "/a"), ("POST", "/b"), ("PUT", "/c")]


def test_elysia_routes_chained_off_the_constructor_are_all_reported(tmp_path):
    code = 'import { Elysia } from "elysia"\nconst app = new Elysia().get("/items", () => "list").post("/items", () => "create")\n'
    assert _routes(tmp_path, {"index.ts": code}) == [("GET", "/items"), ("POST", "/items")]


def test_hono_variable_assigned_from_a_constructor_chain_is_not_double_counted(tmp_path):
    code = 'import { Hono } from "hono"\nconst app = new Hono().get("/a", (c) => c.text("a")).post("/b", (c) => c.text("b"))\napp.put("/c", (c) => c.text("c"))\n'
    assert _routes(tmp_path, {"index.ts": code}) == [("GET", "/a"), ("POST", "/b"), ("PUT", "/c")]


def test_hono_constructor_chain_keeps_base_path_and_a_later_mount(tmp_path):
    # basePath and app.route still apply when the routes are chained off `new Hono()`, and a later call on the
    # variable is the same instance — none of the chained routes is listed twice
    code = """import { Hono } from 'hono'
const app = new Hono()
const api = new Hono().basePath('/v1').get('/a', h).post('/b', h)
api.delete('/c', h)
app.route('/api', api)
"""
    assert _routes(tmp_path, {"index.ts": code}) == [
        ("DELETE", "/api/v1/c"), ("GET", "/api/v1/a"), ("POST", "/api/v1/b"),
    ]


def test_openapi_hono_constructor_chain_keeps_its_base_path(tmp_path):
    code = "import { OpenAPIHono } from '@hono/zod-openapi'\nconst app = new OpenAPIHono().basePath('/v1').get('/a', h).post('/b', h)\n"
    assert _routes(tmp_path, {"index.ts": code}) == [("GET", "/v1/a"), ("POST", "/v1/b")]


def test_a_call_rooted_chain_is_not_treated_as_a_constructor_chain(tmp_path):
    # a chain rooted at a call, not at `new`, stays ignored — same as before this fix
    code = 'helper.lookup().get("/a", h).post("/b", h)\n'
    assert _routes(tmp_path, {"index.ts": code}) == []


def test_hono_constructor_chain_allows_parens_non_null_and_a_cast(tmp_path):
    # the base path has to survive the parentheses, the `!` and the `as` cast, on every call in the chain
    code = 'import { Hono } from "hono"\nconst app = (new Hono()!).basePath("/v1").get("/a", h).post("/b", h) as Hono\n'
    assert _routes(tmp_path, {"index.ts": code}) == [("GET", "/v1/a"), ("POST", "/v1/b")]


def test_hono_base_path_on_an_assignment_constructor_chain(tmp_path):
    # not a const/let declarator — previously kept the routes but dropped basePath
    code = 'import { Hono } from "hono"\nlet api\napi = new Hono().basePath("/v1").get("/a", h).post("/b", h)\n'
    assert _routes(tmp_path, {"index.ts": code}) == [("GET", "/v1/a"), ("POST", "/v1/b")]


def test_hono_base_path_on_export_default_return_and_argument_constructor_chains(tmp_path):
    files = {
        "a.ts": 'import { Hono } from "hono"\nexport default new Hono().basePath("/v1").get("/a", h)\n',
        "b.ts": 'import { Hono } from "hono"\nfunction make() { return new Hono().basePath("/v2").post("/b", h) }\n',
        "c.ts": 'import { Hono } from "hono"\nserve(new Hono().basePath("/v3").put("/c", h))\n',
    }
    assert _routes(tmp_path, files) == [("GET", "/v1/a"), ("POST", "/v2/b"), ("PUT", "/v3/c")]
