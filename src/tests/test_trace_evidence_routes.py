import pytest

from aletheore.trace_evidence.routes import matches, parse_template, path_segments, specificity


def _m(template: str, path: str) -> bool:
    return matches(parse_template(template), path_segments(path))


@pytest.mark.parametrize(
    "template, path",
    [
        ("/users/<int:user_id>", "/users/7"),  # Flask
        ("/users/:id", "/users/7"),  # Express, Gin, Rails, Echo
        ("/users/{id}", "/users/7"),  # Spring, FastAPI, OpenAPI
        ("users/{id:int}", "/users/7"),  # ASP.NET (no leading slash)
        ("users/<int:user_id>", "/users/7"),  # Django
        ("/users/[id]", "/users/7"),  # Next.js
        ("/files/<path:name>", "/files/a/b/c.txt"),  # Flask/Django catch-all
        ("/files/*", "/files/a/b/c.txt"),  # Express
        ("/files/*name", "/files/a/b"),  # Gin, Rails
        ("/files/{*name}", "/files/a/b"),  # Spring
        ("/files/{**name}", "/files/a/b"),  # ASP.NET
        ("/files/{name:path}", "/files/a/b"),  # FastAPI
        ("/files/:name(.*)", "/files/a/b"),  # koa-router, path-to-regexp
        ("/files/[...slug]", "/files/a/b"),  # Next.js
        ("/files/*", "/files"),  # a catch-all matches nothing too
        ("/api/v1/items/", "/api/v1/items"),  # trailing slash is not significant
        ("/Users/{id}", "/users/7"),  # case-insensitive (ASP.NET)
        ("/reports/(?P<year>[0-9]{4})/", "/reports/2024/"),  # Django re_path
        ("^reports/(?P<year>[0-9]{4})/$", "/reports/2024"),
        ("/items/file-{id}.txt", "/items/file-9.txt"),  # parameter inside a segment
        ("/", "/"),
        ("", "/"),
    ],
)
def test_template_matches_concrete_path(template, path):
    assert _m(template, path)


@pytest.mark.parametrize(
    "template, path",
    [
        ("/users/{id}", "/users"),
        ("/users/{id}", "/users/7/posts"),
        ("/users/{id}", "/accounts/7"),
        ("/users/<int:id>", "/users/abc"),
        ("users/{id:int}", "/users/abc"),
        ("/users/:id(\\d+)", "/users/abc"),
        ("/items/file-{id}.txt", "/items/other-9.txt"),
        ("/", "/orders"),
        ("/files/*/meta", "/files"),
    ],
)
def test_template_rejects_other_paths(template, path):
    assert not _m(template, path)


def test_catch_all_only_counts_at_the_end():
    # `*` in the middle is an ordinary single-segment wildcard, not a rest-of-path.
    assert _m("/a/*/c", "/a/b/c")
    assert not _m("/a/*/c", "/a/b/x/c")


@pytest.mark.parametrize(
    "a, b",
    [
        ("/users/<int:user_id>", "/users/{id}"),
        ("/users/:id", "users/{id:int}"),
        ("/files/<path:name>", "/files/*"),
        ("/files/{*name}", "/files/{**rest}"),
    ],
)
def test_equivalent_templates_share_a_key(a, b):
    assert parse_template(a).key == parse_template(b).key


def test_different_shapes_do_not_share_a_key():
    assert parse_template("/users/{id}").key != parse_template("/users/me").key
    assert parse_template("/users/{id}").key != parse_template("/users/{id}/posts").key
    assert parse_template("/files/*").key != parse_template("/files/{id}").key


def test_literal_beats_parameter_beats_catch_all():
    assert specificity(parse_template("/users/me")) > specificity(parse_template("/users/{id}"))
    assert specificity(parse_template("/users/{id}")) > specificity(parse_template("/users/*"))


def test_query_string_is_dropped_from_concrete_paths():
    assert path_segments("/users/7?verbose=1") == ("users", "7")


def test_optional_parameter_marker_does_not_truncate_the_template():
    assert _m("/users/:id?/posts", "/users/7/posts")


def test_non_string_template_is_none():
    assert parse_template(None) is None


def test_strict_rest_requires_something_for_the_catch_all_to_catch():
    shape = parse_template("/files/*name")
    assert matches(shape, path_segments("/files"))  # Gin, Spring and Express 4 serve this
    assert not matches(shape, path_segments("/files/"), strict_rest=True)  # Express 5 and Koa 3 do not
    assert matches(shape, path_segments("/files/a"), strict_rest=True)


def test_named_regex_parameters_are_parameters_not_literal_patterns():
    # aiohttp / Echo style `{name:regex}`
    assert parse_template(r"/users/{user_id:\d+}").segments == (("lit", "users"), ("param", "int"))
    assert parse_template("/files/{name:.*}").segments == (("lit", "files"), ("rest",))
    assert parse_template(r"/v/{ver:[0-9]+}/x").segments[1] == ("param", "int")
    assert parse_template(r"/a/{k:[a-z]+}").segments[1] == ("param", "")
    assert parse_template("/users/{id:int}").segments[1] == ("param", "int")  # typed form is unchanged


def test_next_style_catch_alls_from_the_scanner_are_catch_alls():
    assert parse_template("/files/{...name}").segments == (("lit", "files"), ("rest",))
    assert parse_template("/files/{...name?}").segments == (("lit", "files"), ("rest",))
    assert parse_template("/files/[...name]").key == parse_template("/files/{...name}").key  # the span's spelling and the scanner's


def test_strict_int_accepts_digits_only_because_frameworks_disagree_about_a_minus_sign():
    shape = parse_template("/users/{id:int}")
    assert matches(shape, path_segments("/users/-4"))  # ASP.NET serves it, so a framework-reported route is believed
    assert not matches(shape, path_segments("/users/-4"), strict_int=True)  # Flask, Tornado `(\\d+)` and the rest do not
    assert matches(shape, path_segments("/users/4"), strict_int=True)


def test_hono_regex_parameters_keep_their_constraint():
    digits = parse_template("/users/:id{[0-9]+}")
    assert digits.segments == (("lit", "users"), ("param", "int"))
    assert matches(digits, path_segments("/users/12")) and not matches(digits, path_segments("/users/abc"))
    assert parse_template("/files/:path{.+}").segments == (("lit", "files"), ("rest",))
    assert parse_template("/api/:id{\\d+}/x").segments[1] == ("param", "int")


def test_many_adjacent_parameters_do_not_backtrack():
    import time
    from aletheore.trace_evidence import routes

    start = time.monotonic()
    shape = routes.parse_shape("/x/" + "{a}" * 40 + "z") if hasattr(routes, "parse_shape") else None
    assert time.monotonic() - start < 2
    assert routes._segment("{a}" * 40 + "z") == ("param", "")
    assert routes._segment("x" * 500) == ("param", "")


def test_regex_character_classes_with_slash_stay_one_segment():
    assert _m(r"^users/[^/]+/posts$", "/users/42/posts")
    assert _m(r"/users/{id:[^/]+}/posts", "/users/42/posts")
    assert _m(r"/users/:id([^/]*)/posts", "/users/42/posts")
    assert parse_template(r"^users/[^/]+/posts$").segments == (("lit", "users"), ("param", ""), ("lit", "posts"))
