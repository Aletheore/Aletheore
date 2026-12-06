from aletheore.endpoints import map_api_endpoints


def _routes(tmp_path, code, rel="app/Config/Routes.php"):
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(code, encoding="utf-8")
    return sorted(
        (e["method"], e["path"], e["handler"])
        for e in map_api_endpoints(tmp_path)["endpoints"]
        if e["framework"] == "codeigniter"
    )


def test_codeigniter_verbs_placeholders_and_leading_slash(tmp_path):
    code = """<?php
$routes->get("items", "Items::index");
$routes->post("items", "Items::create");
$routes->put("items/(:num)", "Items::update/$1");
$routes->patch("items/(:num)", "Items::patch/$1");
$routes->delete("items/(:num)", "Items::delete/$1");
$routes->get("/", "Home::index");
"""
    assert _routes(tmp_path, code) == [
        ("DELETE", "/items/(:num)", "Items::delete/$1"),
        ("GET", "/", "Home::index"),
        ("GET", "/items", "Items::index"),
        ("PATCH", "/items/(:num)", "Items::patch/$1"),
        ("POST", "/items", "Items::create"),
        ("PUT", "/items/(:num)", "Items::update/$1"),
    ]


def test_codeigniter_add_match_and_group(tmp_path):
    code = """<?php
$routes->add("legacy", "Legacy::run");
$routes->match(["get", "post"], "contact", "Contact::form");
$routes->group("api", function ($routes) {
    $routes->get("users/(:segment)", "Api\\Users::show/$1");
});
"""
    assert _routes(tmp_path, code) == [
        ("ANY", "/legacy", "Legacy::run"),
        ("GET", "/api/users/(:segment)", "Api\\Users::show/$1"),
        ("GET", "/contact", "Contact::form"),
        ("POST", "/contact", "Contact::form"),
    ]


def test_non_codeigniter_php_file_is_ignored(tmp_path):
    code = """<?php
$routes->get("items", "Items::index");
"""
    assert _routes(tmp_path, code, rel="other.php") == []


def test_commented_out_routes_and_options_are_handled(tmp_path):
    code = """<?php
// $routes->get("old", "Old::index");
# $routes->delete("hash_old", "Old::delete");
/* $routes->post("disabled", "Disabled::create"); */
$routes->get("items", "Items::index", ["as" => "items_list", "origin" => "https://example.com"]);
"""
    assert _routes(tmp_path, code) == [("GET", "/items", "Items::index")]


def test_route_shaped_text_inside_strings_is_not_a_route(tmp_path):
    code = """<?php
$doc = "example: $routes->get('fake', 'Fake::index')";
$other = '$routes->post("also-fake", "Fake::two")';
$routes->get('real', 'Home::index');
"""
    assert _routes(tmp_path, code) == [("GET", "/real", "Home::index")]


def test_group_with_nested_options_array_keeps_its_prefix(tmp_path):
    code = """<?php
$routes->group('api', ['filter' => ['auth', 'admin']], function ($routes) {
    $routes->get('users', 'Users::index', ['as' => 'users']);
});
$routes->get('after', 'After::index');
"""
    assert _routes(tmp_path, code) == [
        ("GET", "/after", "After::index"),
        ("GET", "/api/users", "Users::index"),
    ]


def test_braces_inside_strings_do_not_change_a_groups_extent(tmp_path):
    code = """<?php
$routes->group('api', function ($routes) {
    $msg = "a } brace and a { brace";
    $routes->get('users', 'Users::index');
});
$routes->get('after', 'After::index');
"""
    assert _routes(tmp_path, code) == [
        ("GET", "/after", "After::index"),
        ("GET", "/api/users", "Users::index"),
    ]


def test_group_options_of_any_shape_keep_the_prefix(tmp_path):
    code = """<?php
$opts = ['filter' => 'auth'];
$routes->group('a', $opts, function ($routes) {
    $routes->get('one', 'C::one');
});
$routes->group('b', ['filter' => ['x' => ['y']]], function ($routes) {
    $routes->get('two', 'C::two');
});
$routes->group('c', ['filter' => 'a]b'], function ($routes) {
    $routes->get('three', 'C::three');
});
"""
    assert _routes(tmp_path, code) == [
        ("GET", "/a/one", "C::one"),
        ("GET", "/b/two", "C::two"),
        ("GET", "/c/three", "C::three"),
    ]


def test_route_options_as_a_variable_do_not_change_the_handler(tmp_path):
    code = """<?php
$opts = ['as' => 'four'];
$routes->get('four', 'C::four', $opts);
$routes->match(['get', 'post'], 'five', 'C::five', ['filter' => ['a', 'b']]);
"""
    assert _routes(tmp_path, code) == [
        ("GET", "/five", "C::five"),
        ("GET", "/four", "C::four"),
        ("POST", "/five", "C::five"),
    ]


def test_static_function_and_arrow_function_groups_keep_the_prefix(tmp_path):
    code = """<?php
$routes->group('a', static function ($routes) {
    $routes->get('one', 'C::one');
});
$routes->group('b', ['filter' => 'x'], static function ($routes) {
    $routes->get('two', 'C::two');
});
$routes->group('c', fn ($routes) => $routes->get('three', 'C::three'));
$routes->get('after', 'C::after');
"""
    assert _routes(tmp_path, code) == [
        ("GET", "/a/one", "C::one"),
        ("GET", "/after", "C::after"),
        ("GET", "/b/two", "C::two"),
        ("GET", "/c/three", "C::three"),
    ]
