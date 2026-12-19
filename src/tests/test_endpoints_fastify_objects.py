from aletheore.endpoints import map_api_endpoints


def _routes(tmp_path, code, name="app.js"):
    (tmp_path / name).write_text(code)
    return sorted((e["framework"], e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])


def test_route_object_with_a_method_and_url(tmp_path):
    code = "const fastify = require('fastify')()\nfastify.route({ method: 'POST', url: '/items', handler: create })\n"
    assert _routes(tmp_path, code) == [("fastify", "POST", "/items")]


def test_method_array_and_path_key(tmp_path):
    code = "const app = require('fastify')()\napp.route({\n  method: ['GET', 'HEAD'],\n  path: '/status',\n  handler: async () => 'ok',\n})\n"
    assert _routes(tmp_path, code) == [("fastify", "GET", "/status"), ("fastify", "HEAD", "/status")]


def test_fastify_route_object_records_inline_handler_metadata(tmp_path):
    code = "const fastify = require('fastify')()\nfastify.route({ method: 'POST', url: '/items', handler: async (request, reply) => { reply.code(201).send(request.body); } })\n"
    (tmp_path / "app.js").write_text(code)
    endpoint = next(e for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "fastify")
    assert endpoint["status_codes"] == [201]
    assert endpoint["field_provenance"]["status_codes"]["confidence"] == "declared"


def test_fastify_route_object_records_auth_prehandler(tmp_path):
    (tmp_path / "app.js").write_text(
        "const fastify = require('fastify')()\n"
        "fastify.route({ method: 'GET', url: '/private', preHandler: requireLogin, handler: async (req, reply) => reply.code(200).send({}) })\n"
    )
    endpoint = next(e for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "fastify")
    assert endpoint["middleware"] == ["requireLogin"]
    assert endpoint["auth"]["evidence"] == ["requireLogin"]
    assert endpoint["field_provenance"]["auth"]["confidence"] == "inferred"


def test_fastify_optional_auth_is_not_reported_as_required(tmp_path):
    (tmp_path / "app.js").write_text(
        "const fastify = require('fastify')()\n"
        "fastify.route({ method: 'GET', url: '/public', preHandler: server.authenticate_optional, handler: h })\n"
    )
    endpoint = next(e for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "fastify")
    assert endpoint["auth"]["required"] is None
    assert endpoint["field_provenance"]["auth"]["confidence"] == "inferred"


def test_typescript_file_and_shorthand_verbs_are_not_doubled(tmp_path):
    code = "fastify.get('/a', h)\nfastify.route({ method: 'DELETE', url: '/a/:id', handler: remove })\n"
    assert _routes(tmp_path, code, "app.ts") == [("express", "GET", "/a"), ("fastify", "DELETE", "/a/:id")]


def test_route_object_without_a_literal_url_is_ignored(tmp_path):
    code = "fastify.route({ method: 'GET', url: PATH, handler: h })\nrouter.route('/x').get(h)\n"
    assert all(framework != "fastify" for framework, _m, _p in _routes(tmp_path, code))


def test_hapi_route_objects_and_arrays_are_labelled_hapi(tmp_path):
    code = """const Hapi = require('@hapi/hapi')
server.route({ method: 'GET', path: '/users', handler: list })
server.route([
  { method: 'POST', path: '/items', handler: add },
  { method: ['PUT', 'PATCH'], path: '/items/{id}', handler: update },
])
"""
    assert _routes(tmp_path, code) == [
        ("hapi", "GET", "/users"), ("hapi", "PATCH", "/items/{id}"), ("hapi", "POST", "/items"), ("hapi", "PUT", "/items/{id}"),
    ]


def test_hapi_route_config_auth_is_recorded_as_declared(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"@hapi/hapi": "^21.0.0"}}')
    (tmp_path / "app.js").write_text("const Hapi = require('@hapi/hapi');\nserver.route({ method: 'GET', path: '/private', config: { auth: 'jwt' }, handler: h });\n")
    endpoint = next(e for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "hapi")
    assert endpoint["auth"]["evidence"] == ["'jwt'"]
    assert endpoint["field_provenance"]["auth"]["confidence"] == "declared"


def test_hapi_optional_auth_config_is_not_reported_as_required(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"@hapi/hapi": "^21.0.0"}}')
    (tmp_path / "app.js").write_text(
        "const Hapi = require('@hapi/hapi');\n"
        "server.route({ method: 'GET', path: '/public', config: { auth: { mode: 'try', strategy: 'jwt' } }, handler: h });\n"
    )
    endpoint = next(e for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "hapi")
    assert endpoint["auth"]["required"] is False


def test_fastify_file_that_mentions_hapi_in_a_comment_stays_fastify(tmp_path):
    code = "// migrated from hapi\nconst fastify = require('fastify')()\nfastify.route({ method: 'GET', url: '/x', handler: h })\n"
    assert _routes(tmp_path, code) == [("fastify", "GET", "/x")]


def test_object_route_in_a_file_with_neither_framework_is_ignored(tmp_path):
    code = "somelib.route({ method: 'GET', url: '/x', handler: h })\n"
    assert _routes(tmp_path, code) == []


def test_array_of_route_objects_is_only_read_for_hapi(tmp_path):
    code = "const fastify = require('fastify')()\nfastify.route([{ method: 'GET', url: '/x', handler: h }])\n"
    assert _routes(tmp_path, code) == []
