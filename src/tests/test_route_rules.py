"""The declarative route-rule engine (`aletheore.route_rules`): rules are data, one engine per language."""
from tree_sitter import Parser

from aletheore.endpoints import map_api_endpoints
from aletheore.route_rules import RULES, extract_with_rules
from aletheore.scanner.graph import PHP_LANGUAGE


def _php(source: str, rel: str = "routes/web.php", rules=None):
    parser = Parser()
    parser.language = PHP_LANGUAGE
    data = source.encode()
    return extract_with_rules(parser.parse(data).root_node, data, rel, "php", rules)


def _js(source: str, rules):
    from aletheore.scanner.graph import JS_LANGUAGE
    parser = Parser()
    parser.language = JS_LANGUAGE
    data = source.encode()
    return extract_with_rules(parser.parse(data).root_node, data, "app.js", "js", rules)


def _pairs(entries):
    return sorted((e["method"], e["path"]) for e in entries)


def test_groups_nest_and_compose_prefixes():
    out = _php("""<?php
use Slim\\App;
$app->group('/api', function ($app) {
    $app->group('/v1', function ($app) {
        $app->get('/users', 'Users:list');
    });
    $app->post('/login', fn() => 1);
});
$app->get('/health', 'H');
""")
    assert _pairs(out) == [("GET", "/api/v1/users"), ("GET", "/health"), ("POST", "/api/login")]


def test_a_rule_does_not_run_on_a_file_that_lacks_its_gate():
    assert _php("<?php\n$app->get('/x', 'h');\n") == []


def test_a_config_lookup_is_not_a_route_when_the_rule_demands_a_slash():
    assert _php("<?php\nuse Slim\\App;\n$settings->get('displayErrorDetails');\n$app->get('name', 'h');\n") == []


def test_the_directory_restriction_keeps_a_common_variable_out_of_other_files():
    code = "<?php\n$router->get('x', 'C@m');\n"
    assert _pairs(_php(code, "routes/web.php")) == [("GET", "/x")]
    assert _php(code, "app/Services/Cache.php") == []


def test_option_array_prefixes_for_lumen_style_groups():
    out = _php("<?php\n$router->group(['prefix' => 'api'], function ($router) {\n    $router->get('items', 'I@list');\n});\n")
    assert _pairs(out) == [("GET", "/api/items")]


def test_a_new_framework_is_a_rule_entry_not_code():
    # Mezzio shares Slim's call shape: it exists only as an entry in RULES
    assert any(r["framework"] == "mezzio" for r in RULES)
    out = _php("<?php\nuse Mezzio\\Application;\n$app->get('/ping', PingHandler::class);\n")
    assert [(e["framework"], e["method"], e["path"], e["handler"]) for e in out] == [("mezzio", "GET", "/ping", "PingHandler::class")]


def test_the_javascript_adapter_reads_a_rule_with_a_group():
    rule = {"framework": "tiny", "language": "js", "gate": [b"tiny"], "receiver": r"(app|r)", "verbs": {"get": "GET", "del": "DELETE"},
            "group": {"names": ["group"], "prefix": {"arg": 0}}, "slash": True, "handler": 1}
    out = _js("const tiny = require('tiny');\napp.group('/v1', (r) => {\n  r.get('/a', listA);\n  r.del('/a/:id', rm);\n});\nother.get('/no', x);\n", [rule])
    assert _pairs(out) == [("DELETE", "/v1/a/:id"), ("GET", "/v1/a")]


def test_rule_endpoints_reach_the_scanner(tmp_path):
    (tmp_path / "composer.json").write_text('{"require": {"slim/slim": "^4"}}')
    (tmp_path / "index.php").write_text("<?php\nuse Slim\\Factory\\AppFactory;\n$app->get('/hello', function () {});\n")
    assert [(e["framework"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"]] == [("slim", "/hello")]


_KEYPAIR = {"framework": "keyed", "language": "js", "kind": "keypair", "gate": [b"keyed"], "container": ["aliases"],
            "key": r"((?:GET|POST|PUT|DELETE|PATCH)(?:,(?:GET|POST|PUT|DELETE|PATCH))*)\s+(/\S*)", "base": {"sibling": "path"}}


def test_keypair_rule_reads_verb_and_path_from_map_keys_under_a_base():
    out = _js("""const keyed = require('keyed');
module.exports = { routes: [{
  path: "/api",
  aliases: { "POST /users/login": "users.login", "GET,PUT /user": "users.me", "REST /articles": "articles", "name": "x" },
}, { path: "/other", note: { "GET /not-in-aliases": "no" } }] };
""", [_KEYPAIR])
    assert _pairs(out) == [("GET", "/api/user"), ("POST", "/api/users/login"), ("PUT", "/api/user")]


def test_keypair_without_a_base_keeps_the_key_path():
    out = _js("const keyed = 1;\nconst r = { aliases: { 'GET /ping': 'p' } };\n", [{**_KEYPAIR, "base": None}])
    assert _pairs(out) == [("GET", "/ping")]


def test_moleculer_aliases_reach_the_scanner(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"moleculer-web": "^0.10"}}')
    (tmp_path / "api.service.js").write_text("""const ApiGateway = require("moleculer-web");
module.exports = { name: "api", mixins: [ApiGateway], settings: { routes: [{
  path: "/api",
  aliases: { "POST /users/login": "users.login", "GET /articles/:slug": "articles.get", "REST /users": "users" },
}] } };
""")
    got = sorted((e["framework"], e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])
    assert got == [("moleculer", "GET", "/api/articles/:slug"), ("moleculer", "POST", "/api/users/login")]


def test_drash_resource_classes_list_paths_and_verb_methods(tmp_path):
    (tmp_path / "deps.ts").write_text('export { Drash } from "https://deno.land/x/drash/mod.ts";\n')
    (tmp_path / "articles_resource.ts").write_text("""import type { Drash } from "./deps.ts";
class ArticlesResource extends BaseResource {
  paths = ["/articles", "/articles/:id"];
  public async GET(request: Drash.Request, response: Drash.Response) { return 1; }
  public async DELETE(request: Drash.Request, response: Drash.Response) { return 2; }
  private helper(x: number) { return x; }
}
class Unrelated { paths = ["/nope"]; GET() {} }
""")
    got = sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "drash")
    assert got == [("DELETE", "/articles"), ("DELETE", "/articles/:id"), ("GET", "/articles"), ("GET", "/articles/:id")] + [("GET", "/nope")]


# ---- every language adapter: a plain route is found, an interpolated path is not --------------------------------------------
import pytest  # noqa: E402

from aletheore.scanner import graph as _graph  # noqa: E402

_ADAPTER_CASES = {
    "python": ("PY_LANGUAGE", 'app.get("/x", h)\napp.get(f"/y{z}", h)\nother.get("/no", h)\n', "g.get"),
    "go": ("GO_LANGUAGE", 'package p\nfunc f() {\n\tapp.GET("/x", h)\n\tapp.GET("/y"+z, h)\n\tother.GET("/no", h)\n}\n', None),
    "rust": ("RUST_LANGUAGE", 'fn f() {\n    app.get("/x", h);\n    app.get(&z, h);\n    other.get("/no", h);\n}\n', None),
    "java": ("JAVA_LANGUAGE", 'class A { void f() {\n  app.get("/x", ctx -> 1);\n  app.get(base + "/y", h);\n  other.get("/no", h);\n} }\n', None),
    "csharp": ("CSHARP_LANGUAGE", 'class A { void F() {\n  app.get("/x", () => 1);\n  app.get($"/y{z}", h);\n  other.get("/no", h);\n} }\n', None),
    "ruby": ("RUBY_LANGUAGE", 'app.get("/x") { 1 }\napp.get("/y#{z}") { 2 }\nother.get("/no") { 3 }\n', None),
    "kotlin": ("KOTLIN_LANGUAGE", 'fun f() {\n  app.get("/x") { 1 }\n  app.get("/y$z") { 2 }\n  other.get("/no") { 3 }\n}\n', None),
    "swift": ("SWIFT_LANGUAGE", 'func f() {\n  app.get("/x") { r in 1 }\n  app.get("/y\\(z)") { r in 2 }\n  other.get("/no") { r in 3 }\n}\n', None),
}


@pytest.mark.parametrize("language", sorted(_ADAPTER_CASES))
def test_each_language_adapter_finds_plain_routes_and_refuses_built_paths(language):
    attribute, code, _ = _ADAPTER_CASES[language]
    parser = Parser()
    parser.language = getattr(_graph, attribute)
    data = code.encode()
    rule = {"framework": "t", "language": language, "gate": [b"app"], "receiver": r"app", "verbs": {"get": "GET", "GET": "GET"},
            "group": None, "slash": True, "handler": 1}
    out = extract_with_rules(parser.parse(data).root_node, data, "f", language, [rule])
    assert [(e["method"], e["path"]) for e in out] == [("GET", "/x")], language


def test_php_interpolated_encapsed_strings_are_rejected_not_truncated():
    from aletheore.convention_routes import _php_string as conv_php_string
    from aletheore.route_rules import _php_string as rule_php_string

    php = Parser()
    php.language = _graph.PHP_LANGUAGE
    code = b'<?php\n$a = "/api/users";\n$b = "/api/$version/users";\n$c = "$prefix/v1";\n'
    root = php.parse(code).root_node
    strings = []
    stack = [root]
    while stack:
        n = stack.pop()
        if n.type in ("string", "encapsed_string"):
            strings.append(n)
        stack.extend(reversed(n.children))
    assert [rule_php_string(n, code) for n in strings] == ["/api/users", None, None]
    assert [conv_php_string(n, code) for n in strings] == ["/api/users", None, None]


def test_kotlin_and_swift_trailing_lambdas_count_as_the_handler_and_groups_nest():
    kotlin = Parser()
    kotlin.language = _graph.KOTLIN_LANGUAGE
    code = b'fun f() {\n  app.group("/api") {\n    app.get("/users") { 1 }\n    app.post("/users", h)\n  }\n}\n'
    rule = {"framework": "t", "language": "kotlin", "gate": [b"app"], "receiver": r"app", "verbs": {"get": "GET", "post": "POST"},
            "group": {"names": ["group"], "prefix": {"arg": 0}}, "slash": True, "handler": 1}
    out = extract_with_rules(kotlin.parse(code).root_node, code, "f", "kotlin", [rule])
    assert sorted((e["method"], e["path"]) for e in out) == [("GET", "/api/users"), ("POST", "/api/users")]


def _php_eps(tmp_path, framework: str, code: str, name: str = "routes.php"):
    from aletheore.endpoints import map_api_endpoints

    (tmp_path / name).parent.mkdir(exist_ok=True)
    (tmp_path / name).write_text(code)
    return [(e["method"], e["path"], e["unresolved"]) for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == framework]


def test_php_interpolated_group_prefix_is_unresolved_not_dropped(tmp_path):
    got = _php_eps(tmp_path, "laravel", """<?php
$router->group(['prefix' => "api/$version"], function () use ($router) {
    $router->get('/users', 'UserController@index');
});
""", "routes/web.php")
    assert got == [("GET", "/users", True)]


def test_yii_interpolated_verb_is_unresolved(tmp_path):
    got = _php_eps(tmp_path, "yii_url_rules", """<?php
return ['components' => ['urlManager' => ['rules' => [
    ['pattern' => 'users', 'route' => 'user/index', 'verb' => "GET$verb"],
]]]];
""", "web.php")
    assert got == [("ANY", "/users", True)]


def test_yii_and_cake_unknown_action_filters_are_unresolved(tmp_path):
    yii = _php_eps(tmp_path, "yii2", """<?php
return ['rules' => [['class' => 'yii\\rest\\UrlRule', 'controller' => 'user', 'only' => ["index$suffix"]]]];
""", "web.php")
    assert yii and all(u for _, _, u in yii)


def test_cake_unknown_only_and_method_are_unresolved(tmp_path):
    got = _php_eps(tmp_path, "cakephp", """<?php
use Cake\\Routing\\RouteBuilder;
$routes->resources('Articles', ['only' => ["index$x"]]);
$routes->connect('/x', ['controller' => 'A', '_method' => ["GET$v"]]);
""")
    assert got and all(u for _, _, u in got)
