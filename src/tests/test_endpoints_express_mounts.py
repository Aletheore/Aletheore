"""Express router mounts across files, route() chains, factories and ES/CommonJS exports (end to end, tmp repos)."""

from pathlib import Path

from aletheore.endpoints import map_api_endpoints


def _entries(tmp_path: Path, files: dict[str, str]) -> list[dict]:
    repo = tmp_path / "r"
    for rel, body in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    return map_api_endpoints(repo)["endpoints"]


def _routes(tmp_path, files):
    return {(e["method"], e["path"]) for e in _entries(tmp_path, files) if e["method"]}


def test_router_mounted_with_a_prefix_across_files_commonjs(tmp_path):
    got = _routes(tmp_path, {
        "app.js": "const express = require('express');\nconst users = require('./routes/users');\nconst app = express();\napp.use('/users', users);\n",
        "routes/users.js": "const express = require('express');\nconst router = express.Router();\nrouter.get('/:id', h);\nrouter.post('/', h);\nmodule.exports = router;\n",
    })
    assert {("GET", "/users/:id"), ("POST", "/users/")} <= got or {("GET", "/users/:id"), ("POST", "/users")} <= got
    assert ("GET", "/:id") not in got


def test_app_use_mount_middleware_is_inherited_by_router_routes(tmp_path):
    routes = _entries(tmp_path, {
        "app.js": "const express = require('express');\nconst users = require('./routes/users');\n"
                  "const app = express();\napp.use('/api', requireLogin, users);\n",
        "routes/users.js": "const express = require('express');\nconst router = express.Router();\n"
                          "router.get('/me', (req, res) => { res.status(200).json({}); });\nmodule.exports = router;\n",
    })
    endpoint = next(e for e in routes if e.get("path") == "/api/me")
    assert "requireLogin" in endpoint["middleware"]
    assert endpoint["auth"]["evidence"] == ["requireLogin"]
    assert endpoint["status_codes"] == [200]


def test_router_use_middleware_is_inherited_by_its_routes(tmp_path):
    routes = _entries(tmp_path, {
        "app.js": "const express = require('express');\nconst users = require('./routes/users');\n"
                  "const app = express();\napp.use('/api', users);\n",
        "routes/users.js": "const express = require('express');\nconst router = express.Router();\n"
                          "router.use(requireLogin);\nrouter.get('/me', (req, res) => res.send('ok'));\nmodule.exports = router;\n",
    })
    endpoint = next(e for e in routes if e.get("path") == "/api/me")
    assert endpoint["middleware"] == ["requireLogin"]
    assert endpoint["auth"]["evidence"] == ["requireLogin"]


def test_global_app_use_middleware_applies_to_direct_and_mounted_routes(tmp_path):
    routes = _entries(tmp_path, {
        "app.js": "const express = require('express');\nconst users = require('./routes/users');\n"
                  "const app = express();\napp.use(express.json());\napp.use('/api', users);\n"
                  "app.get('/health', (req, res) => res.send('ok'));\n",
        "routes/users.js": "const express = require('express');\nconst router = express.Router();\n"
                          "router.get('/me', (req, res) => res.send('ok'));\nmodule.exports = router;\n",
    })
    by_path = {e["path"]: e for e in routes if e.get("method")}
    assert "express.json()" in by_path["/health"]["middleware"]
    assert "express.json()" in by_path["/api/me"]["middleware"]


def test_router_mounted_with_es_modules(tmp_path):
    got = _routes(tmp_path, {
        "app.js": "import express from 'express';\nimport users from './routes/users.js';\nconst app = express();\napp.use('/users', users);\n",
        "routes/users.js": "import { Router } from 'express';\nconst router = Router();\nrouter.get('/me', h);\nexport default router;\n",
    })
    assert ("GET", "/users/me") in got


def test_named_export_and_destructured_require(tmp_path):
    got = _routes(tmp_path, {
        "app.js": "const { adminRouter } = require('./admin');\nconst app = require('express')();\napp.use('/admin', adminRouter);\n",
        "admin.js": "const express = require('express');\nconst adminRouter = express.Router();\nadminRouter.get('/stats', h);\nmodule.exports = { adminRouter };\n",
    })
    assert ("GET", "/admin/stats") in got


def test_aliased_named_import(tmp_path):
    got = _routes(tmp_path, {
        "app.ts": "import express from 'express';\nimport { router as api } from './api';\nconst app = express();\napp.use('/api', api);\n",
        "api.ts": "import { Router } from 'express';\nexport const router = Router();\nrouter.get('/ping', h);\n",
    })
    assert ("GET", "/api/ping") in got


def test_nested_routers_compose_prefixes(tmp_path):
    got = _routes(tmp_path, {
        "app.js": "const express = require('express');\nconst { admin } = require('./admin');\nconst app = express();\napp.use('/admin', admin);\n",
        "admin.js": "const express = require('express');\nconst admin = express.Router();\nconst reports = express.Router();\nreports.get('/daily', h);\nadmin.use('/reports', reports);\nmodule.exports = { admin };\n",
    })
    assert ("GET", "/admin/reports/daily") in got


def test_router_built_by_a_factory_function(tmp_path):
    got = _routes(tmp_path, {
        "app.js": "const express = require('express');\nconst makeShop = require('./shop');\nconst app = express();\napp.use('/shop', makeShop());\n",
        "shop.js": "const express = require('express');\nmodule.exports = function makeShop() {\n  const router = express.Router();\n  router.get('/products', h);\n  return router;\n};\n",
    })
    assert ("GET", "/shop/products") in got


def test_router_in_the_same_file(tmp_path):
    got = _routes(tmp_path, {"app.js": "const express = require('express');\nconst app = express();\nconst v1 = express.Router();\nv1.get('/status', h);\napp.use('/api/v1', v1);\n"})
    assert ("GET", "/api/v1/status") in got


def test_router_mounted_at_two_prefixes_is_listed_at_both(tmp_path):
    got = _routes(tmp_path, {"app.js": "const express = require('express');\nconst app = express();\nconst r = express.Router();\nr.get('/x', h);\napp.use('/a', r);\napp.use('/b', r);\n"})
    assert {("GET", "/a/x"), ("GET", "/b/x")} <= got


def test_mount_without_a_prefix_adds_nothing(tmp_path):
    got = _routes(tmp_path, {"app.js": "const express = require('express');\nconst app = express();\nconst r = express.Router();\nr.get('/x', h);\napp.use(r);\n"})
    assert ("GET", "/x") in got


def test_route_chain_on_app_and_router(tmp_path):
    got = _routes(tmp_path, {"app.js": (
        "const express = require('express');\nconst app = express();\nconst r = express.Router();\n"
        "app.route('/book').get(h).post(h);\nr.route('/:id/posts').get(h).put(h).delete(h);\napp.use('/u', r);\n"
    )})
    assert {("GET", "/book"), ("POST", "/book"), ("GET", "/u/:id/posts"), ("PUT", "/u/:id/posts"), ("DELETE", "/u/:id/posts")} <= got


def test_a_resolved_mount_is_not_reported_as_an_endpoint(tmp_path):
    entries = _entries(tmp_path, {"app.js": "const express = require('express');\nconst app = express();\nconst r = express.Router();\nr.get('/x', h);\napp.use('/a', r);\n"})
    assert not [e for e in entries if e["method"] is None]


def test_a_mount_that_cannot_be_resolved_stays_reported_as_unresolved(tmp_path):
    entries = _entries(tmp_path, {"app.js": "const express = require('express');\nconst app = express();\nconst ext = require('some-package');\napp.use('/ext', ext);\n"})
    assert [e for e in entries if e["method"] is None and e["path"] == "/ext" and e["unresolved"]]


def test_a_non_literal_mount_prefix_is_flagged_unresolved(tmp_path):
    entries = _entries(tmp_path, {
        "app.js": "const express = require('express');\nconst r = require('./r');\nconst app = express();\napp.use(process.env.BASE, r);\n",
        "r.js": "const express = require('express');\nconst r = express.Router();\nr.get('/x', h);\nmodule.exports = r;\n",
    })
    found = [e for e in entries if e["path"].endswith("/x")]
    assert found and all(e["unresolved"] for e in found)


def test_all_stays_any(tmp_path):
    got = _routes(tmp_path, {"app.js": "const express = require('express');\nconst app = express();\napp.all('/any', h);\n"})
    assert ("ANY", "/any") in got


def test_index_file_and_directory_require(tmp_path):
    got = _routes(tmp_path, {
        "app.js": "const express = require('express');\nconst app = express();\napp.use('/v', require('./v'));\n",
        "v/index.js": "const express = require('express');\nconst r = express.Router();\nr.get('/a', h);\nmodule.exports = r;\n",
    })
    assert ("GET", "/v/a") in got


def test_fluent_router_chain_and_anonymous_default_export(tmp_path):
    # the RealWorld example layout: routers built by chaining .use(...) and an unnamed default export
    got = _routes(tmp_path, {
        "src/main.ts": "import express from 'express';\nimport routes from './routes';\nconst app = express();\napp.use(routes);\n",
        "src/routes.ts": (
            "import { Router } from 'express';\nimport tags from './tag.controller';\nimport articles from './article.controller';\n"
            "const api = Router()\n  .use(tags)\n  .use(articles);\n\nexport default Router().use('/api', api);\n"
        ),
        "src/tag.controller.ts": "import { Router } from 'express';\nconst router = Router();\nrouter.get('/tags', h);\nexport default router;\n",
        "src/article.controller.ts": "import { Router } from 'express';\nconst router = Router();\nrouter.get('/articles', h);\nrouter.post('/articles', h);\nexport default router;\n",
    })
    assert {("GET", "/api/tags"), ("GET", "/api/articles"), ("POST", "/api/articles")} <= got
    assert ("GET", "/tags") not in got


def test_router_variable_initialised_with_a_chain(tmp_path):
    got = _routes(tmp_path, {"app.js": "const express = require('express');\nconst app = express();\nconst a = express.Router();\na.get('/x', h);\nconst b = express.Router().use('/in', a);\napp.use('/out', b);\n"})
    assert ("GET", "/out/in/x") in got


def test_module_exports_of_a_chained_router(tmp_path):
    got = _routes(tmp_path, {
        "app.js": "const express = require('express');\nconst app = express();\napp.use('/p', require('./r'));\n",
        "r.js": "const express = require('express');\nconst leaf = express.Router();\nleaf.get('/z', h);\nmodule.exports = express.Router().use('/leaf', leaf);\n",
    })
    assert ("GET", "/p/leaf/z") in got


def test_a_route_in_a_file_with_no_express_markers_does_not_crash_the_scan(tmp_path):
    # `r` comes from another module, and the file mentions none of express / .use( / Router, so no facts exist for it
    got = _routes(tmp_path, {
        "src/app.ts": "import express from 'express';\nconst app = express();\napp.get('/ok', h);\n",
        "src/plain.js": "const r = require('./routes');\nr.get('/x', h);\n",
    })
    assert ("GET", "/ok") in got


def test_mount_cycles_give_the_same_prefixes_whatever_order_they_are_visited_in(tmp_path):
    files = {
        "src/a.js": "const express = require('express');\nconst b = require('./b');\nconst a = express.Router();\na.use('/b', b);\na.get('/x', h);\nmodule.exports = a;\n",
        "src/b.js": "const express = require('express');\nconst a = require('./a');\nconst b = express.Router();\nb.use('/a', a);\nmodule.exports = b;\n",
        "src/app.js": "const express = require('express');\nconst a = require('./a');\nconst app = express();\napp.use('/api', a);\n",
    }
    assert _routes(tmp_path / "one", files) == _routes(tmp_path / "two", dict(reversed(list(files.items()))))


def test_a_chain_of_verb_calls_on_a_router_emits_every_route(tmp_path):
    got = _routes(tmp_path, {
        "src/app.js": "const express = require('express');\nconst r = express.Router();\nr.get('/a', hA).post('/b', hB).delete('/c', hC);\nmodule.exports = r;\n",
        "src/main.js": "const express = require('express');\nconst app = express();\napp.use('/api', require('./app'));\n",
    })
    assert {("GET", "/api/a"), ("POST", "/api/b"), ("DELETE", "/api/c")} <= got


def test_router_re_exported_through_a_barrel_file_keeps_its_mount_prefix(tmp_path):
    got = _routes(tmp_path, {
        "app.js": "import express from 'express';\nimport { users } from './routes/index.js';\nconst app = express();\napp.use('/users', users);\n",
        "routes/index.js": "export { default as users } from './users.js';\n",
        "routes/users.js": "import { Router } from 'express';\nconst router = Router();\nrouter.get('/me', h);\nexport default router;\n",
    })
    assert ("GET", "/users/me") in got
    assert ("GET", "/me") not in got


def test_router_re_exported_with_export_star_keeps_its_mount_prefix(tmp_path):
    got = _routes(tmp_path, {
        "app.js": "import express from 'express';\nimport { adminRouter } from './routes';\nconst app = express();\napp.use('/admin', adminRouter);\n",
        "routes/index.js": "export * from './admin.js';\n",
        "routes/admin.js": "import { Router } from 'express';\nexport const adminRouter = Router();\nadminRouter.get('/stats', h);\n",
    })
    assert ("GET", "/admin/stats") in got


def test_router_variable_built_by_a_local_factory_keeps_its_mount_prefix(tmp_path):
    got = _routes(tmp_path, {
        "app.js": "import express from 'express';\nimport { users } from './users.js';\nconst app = express();\napp.use('/users', users);\n",
        "users.js": "import { Router } from 'express';\nfunction makeRouter() { const r = Router(); return r; }\nexport const users = makeRouter();\nusers.get('/me', h);\n",
    })
    assert ("GET", "/users/me") in got


def test_export_star_as_a_namespace_is_not_followed_as_a_star_reexport(tmp_path):
    got = _routes(tmp_path, {
        "app.js": "import express from 'express';\nimport { admin } from './routes/index.js';\nconst app = express();\napp.use('/admin', admin);\n",
        "routes/index.js": "export * as ns from './other.js';\n",
        "routes/other.js": "import { Router } from 'express';\nexport const admin = Router();\nadmin.get('/stats', h);\n",
    })
    assert ("GET", "/admin/stats") not in got  # `admin` is not exported by the barrel: only `ns` is


def test_module_that_only_mentions_export_and_from_is_not_collected(tmp_path):
    from aletheore.endpoints import _JS_REEXPORT

    assert not _JS_REEXPORT.search(b"module.exports = helper; const x = require('y'); // export and from")
    assert _JS_REEXPORT.search(b"export { a as b } from './x'") and _JS_REEXPORT.search(b"export * from './x'")


def test_client_calls_and_maps_are_not_reported_as_routes(tmp_path):
    got = _routes(tmp_path, {
        "a.js": (
            'import axios from "axios";\n'
            'async function load() { return axios.get("/api/users"); }\n'
            'const cache = new Map();\n'
            'cache.get("/key");\n'
            'const params = new URLSearchParams(location.search);\n'
            'params.get("/name");\n'
            'axios.get("/api/q", { params: {} });\n'
        ),
        "b.js": 'const express = require("express");\nconst app = express();\napp.get("/real", (req, res) => res.send("ok"));\n',
    })
    assert got == {("GET", "/real")}


def test_route_with_handler_on_unknown_receiver_is_still_found(tmp_path):
    got = _routes(tmp_path, {
        "c.js": "const server = makeServer();\nserver.get('/ping', handler);\nserver.post('/x', async (req, res) => {});\n",
    })
    assert {("GET", "/ping"), ("POST", "/x")} <= got


def test_http_client_calls_with_identifier_second_argument_are_not_reported_as_routes(tmp_path):
    got = _routes(tmp_path, {
        "client.js": (
            'import axios from "axios";\n'
            'axios.post("/api/items", data);\n'
            'axios.get("/api/items", config);\n'
            'got.post("/hooks/a", payload);\n'
            'ky.put("/hooks/b", opts);\n'
            'superagent.patch("/hooks/c", body);\n'
            'request.delete("/hooks/d", opts);\n'
            '$http.get("/hooks/e", config);\n'
            'this.$http.post("/hooks/f", data);\n'
        ),
        "aliased.ts": (
            'import type { AxiosInstance } from "axios";\n'
            'import httpClient from "axios";\n'
            'import * as gotNs from "got";\n'
            'import { default as kyClient, ky as k } from "ky";\n'
            'import sa = require("superagent");\n'
            'const reqClient = require("request");\n'
            'const defaultClient = require("axios").default;\n'
            'const { got } = require("got");\n'
            'const { ky: kyAlias } = require("ky");\n'
            'const api: AxiosInstance = httpClient.create({ baseURL: "/v1" });\n'
            'const api2 = api.extend({ timeout: 1000 });\n'
            'httpClient.post("/aliased/a", data);\n'
            'gotNs.get("/aliased/b", config);\n'
            'kyClient.post("/aliased/c", body);\n'
            'k.patch("/aliased/d", opts);\n'
            'sa.put("/aliased/e", payload);\n'
            'reqClient.delete("/aliased/f", opts);\n'
            'defaultClient.post("/aliased/default", data);\n'
            'got.get("/aliased/got", opts);\n'
            'kyAlias.get("/aliased/ky", opts);\n'
            'api.post("/aliased/h", data);\n'
            'api2.get("/aliased/i", config);\n'
            'httpClient.get("/aliased/chain", cfg).catch(logErr);\n'
        ),
        "local/axios.js": 'export default { get: () => {} };\n',
        "routes.js": (
            'import { Router } from "express";\n'
            'import localHelper from "./local/axios";\n'
            'const router = Router();\n'
            'router.get("/items", listItems);\n'
            'const request = Router();\n'
            'request.post("/real-router-named-request", createItem);\n'
            'localHelper.get("/local-import", handleLocal);\n'
        ),
        "unbound.js": 'appRouter.get("/unbound-items", listItems);\n',
        "factories_and_members.ts": (
            'import { create, create as makeKy } from "axios";\n'
            'const createReq = require("axios").create;\n'
            'const { create: createGot } = require("got");\n'
            'const { extend } = require("ky");\n'
            'const directApi = require("axios").create({ baseURL: "/v2" });\n'
            'const a1 = create();\n'
            'const a2 = makeKy();\n'
            'const a3 = createReq();\n'
            'const a4 = createGot();\n'
            'const a5 = extend({});\n'
            'let reassignedApi;\n'
            'reassignedApi = axios.create({ baseURL: "/v3" });\n'
            'let reassignedDirect;\n'
            'reassignedDirect = require("axios").create();\n'
            'a1.get("/f/a1", handler);\n'
            'a2.post("/f/a2", data);\n'
            'a3.put("/f/a3", payload);\n'
            'a4.patch("/f/a4", body);\n'
            'a5.delete("/f/a5", opts);\n'
            'directApi.get("/f/direct", cfg);\n'
            'reassignedApi.post("/f/reassigned", data);\n'
            'reassignedDirect.get("/f/reassigned-direct", cfg);\n'
            'axios.instance.get("/member/axios-instance", cfg);\n'
            'const delayedDerived = lateClient.something.create();\n'
            'const lateClient = axios.create();\n'
            'const standbyHttp = this.$http.something.create();\n'
            'delayedDerived.get("/f/delayed-derived", cfg);\n'
            'standbyHttp.post("/f/standby-http", data);\n'
            'const makeFromAxios = axios.create;\n'
            'const makeAlias = makeFromAxios;\n'
            'const viaAlias1 = makeFromAxios();\n'
            'const viaAlias2 = makeAlias();\n'
            'viaAlias1.get("/f/alias1", handler);\n'
            'viaAlias2.post("/f/alias2", data);\n'
            'const chainedClient = axios.create().extend({ timeout: 500 });\n'
            'const requireCalled = require("axios")();\n'
            'const requireDefaultCreate = require("axios").default.create();\n'
            'const makeFromDefault = require("axios").default.create;\n'
            'const fromDefaultFactory = makeFromDefault();\n'
            'const dataFromCall = axios.get("/f/fetch-data");\n'
            'dataFromCall.get("/real-route-after-fetch", handler);\n'
            'chainedClient.get("/f/chained", cfg);\n'
            'requireCalled.post("/f/req-called", data);\n'
            'requireDefaultCreate.put("/f/req-default-create", payload);\n'
            'fromDefaultFactory.delete("/f/from-default-factory", opts);\n'
            'class ApiService {\n'
            '  constructor() {\n'
            '    this.api = axios.create();\n'
            '    this.$http = require("axios");\n'
            '  }\n'
            '  call() {\n'
            '    this.api.get("/f/this-api", data);\n'
            '    this.$http.delete("/f/this-http-assigned", opts);\n'
            '  }\n'
            '}\n'
            'exports.api = axios.create();\n'
            'exports.api.post("/f/exports-api", payload);\n'
        ),
        "member_routes.ts": (
            'import axios from "./local/axios";\n'
            'class Handler {\n'
            '  handle(ctx, obj, router) {\n'
            '    this.request.get("/real-this-request", handler);\n'
            '    ctx.axios.post("/real-ctx-axios", data);\n'
            '    router.$http.get("/real-router-dollar-http", handler);\n'
            '    axios.get("/real-shadowed-local-axios", handler);\n'
            '    const req = obj.request.create();\n'
            '    req.get("/real-obj-request-create", handler);\n'
            '  }\n'
            '}\n'
        ),
    })
    assert got == {
        ("GET", "/items"),
        ("POST", "/real-router-named-request"),
        ("GET", "/local-import"),
        ("GET", "/unbound-items"),
        ("GET", "/real-this-request"),
        ("POST", "/real-ctx-axios"),
        ("GET", "/real-router-dollar-http"),
        ("GET", "/real-shadowed-local-axios"),
        ("GET", "/real-route-after-fetch"),
        ("GET", "/real-obj-request-create"),
    }


def test_dollar_http_member_chains_are_clients_not_routes(tmp_path):
    """Issue #1472: `.$http` chains rooted at a component alias are HTTP
    clients, so calls on them are not routes. `this.$http` (the old rule),
    bare aliases (`vm.$http`, `self.$http`), longer chains
    (`this.foo.$http`) and `context.$http` all stay quiet; a chain rooted at
    a router-named receiver still reports, as does a real `router.get`."""
    quiet = _routes(tmp_path, {
        "vm-calls.js": (
            "function handler(req, res) {}\n"
            "vm.$http.get('/api/vm', handler);\n"
            "self.$http.get('/api/self', handler);\n"
            "this.foo.$http.get('/api/nested', handler);\n"
            "context.$http.post('/api/context', data);\n"
        ),
    })
    for path in ("/api/vm", "/api/self", "/api/nested", "/api/context"):
        assert path not in quiet, f"{path} leaked as a route"

    reported = _routes(tmp_path, {
        "router-calls.js": (
            "function handler(req, res) {}\n"
            "router.$http.get('/api/router-named', handler);\n"
        ),
    })
    assert ("ANY", "/api/router-named") in reported or ("GET", "/api/router-named") in reported


def test_fastify_plugin_with_a_computed_prefix_is_unresolved_not_unprefixed(tmp_path):
    entries = _entries(tmp_path, {"app.js": (
        "const fastify = require('fastify')();\nconst PREFIX = process.env.P;\n"
        "fastify.register(async (app) => { app.get('/a', h); }, { prefix: PREFIX });\n"
        "fastify.register(async (app) => { app.get('/b', h); }, opts);\n"
        "fastify.register(async (app) => { app.get('/c', h); });\n"
        "fastify.register(async (app) => { app.get('/d', h); }, { prefix: '/v1' });\n"
    )})
    by_path = {e["path"]: e for e in entries if e["method"]}
    assert by_path["/a"]["unresolved"] and by_path["/b"]["unresolved"]
    assert not by_path["/c"]["unresolved"]
    assert "/v1/d" in by_path and not by_path["/v1/d"]["unresolved"]


def test_router_use_in_another_file_is_not_ordered_by_byte_offset(tmp_path):
    # `use` sits far into base.js; the route is near the top of users.js. Byte offsets from two files are not
    # comparable, so the middleware must still reach the route.
    routes = _entries(tmp_path, {
        "base.js": "const express = require('express');\nconst router = express.Router();\n" + "// padding\n" * 80
                   + "router.use(requireLogin);\nmodule.exports = { router };\n",
        "users.js": "const express = require('express');\nconst { router } = require('./base');\n"
                    "router.get('/me', (req, res) => res.send('ok'));\n",
    })
    endpoint = next(e for e in routes if e.get("path") == "/me")
    assert endpoint["middleware"] == ["requireLogin"]


def test_app_use_with_multiple_routers_applies_prefix_to_every_router(tmp_path):
    got = _routes(tmp_path, {
        "app.js": (
            "const express = require('express');\n"
            "const app = express();\n"
            "const users = express.Router();\n"
            "const posts = express.Router();\n"
            "users.get('/users', h1);\n"
            "posts.get('/posts', h2);\n"
            "app.use('/api', users, posts);\n"
        ),
    })
    assert ("GET", "/api/users") in got
    assert ("GET", "/api/posts") in got
    assert ("GET", "/posts") not in got


_TWO = ("const express = require('express');\nconst app = express();\nconst users = express.Router();\n"
        "const posts = express.Router();\nusers.get('/users', h1);\nposts.get('/posts', h2);\n")


def test_app_use_middleware_before_routers_without_a_prefix_stays_resolved(tmp_path):
    (tmp_path / "app.js").write_text(_TWO + "app.use((req, res, next) => next(), users, posts);\n")
    got = {e["path"]: e["unresolved"] for e in map_api_endpoints(tmp_path)["endpoints"]}
    assert got == {"/users": False, "/posts": False}


def test_app_use_keeps_the_unresolved_marker_when_one_target_cannot_be_followed(tmp_path):
    (tmp_path / "helpers.js").write_text("module.exports = 1;\n")
    (tmp_path / "app.js").write_text(_TWO + "const opaque = require('./helpers');\napp.use('/api', opaque, users);\n")
    got = {(e["path"], e["unresolved"]) for e in map_api_endpoints(tmp_path)["endpoints"]}
    assert ("/api/users", False) in got and ("/api", True) in got
