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
