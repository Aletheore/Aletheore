"""Regressions for review findings on the extra route readers: each case failed before its fix."""
from aletheore.extra_routes import _ruby_blocks, extract_extra_routes


def routes(text: str, rel: str, suffix: str) -> list[tuple]:
    return [(e["method"], e["path"], bool((e.get("auth") or {}).get("required"))) for e in extract_extra_routes(text, rel, suffix)]


def test_armeria_prefix_belongs_to_the_class_holding_the_route():
    text = (
        "import com.linecorp.armeria.server.annotation.*;\n"
        '@PathPrefix("/a")\nclass A { @Get("/x") public String x() { return ""; } }\n'
        '@PathPrefix("/b")\nclass B { @Get("/y") public String y() { return ""; } }\n'
        'class C { @Get("/z") public String z() { return ""; } }\n'
    )
    assert routes(text, "S.java", ".java") == [("GET", "/a/x", False), ("GET", "/b/y", False), ("GET", "/z", False)]


def test_servicestack_bare_route_keeps_its_verbs_narrowing():
    text = 'using ServiceStack;\npublic class S : Service {\n  [Route("/x", Verbs="GET")]\n  public object Get(Hello r) => r;\n}\n'
    assert routes(text, "S.cs", ".cs") == [("GET", "/x", False)]


def test_saturn_only_the_router_that_pipes_through_a_protected_pipeline_is_guarded():
    text = (
        'open Saturn\nlet secured = pipeline { requires_authentication (Giraffe.Auth.challenge "x") }\n'
        'let guarded = router {\n  pipe_through secured\n  get "/a" h\n}\nlet open_ = router {\n  get "/b" h\n}\n'
    )
    assert routes(text, "App.fs", ".fs") == [("GET", "/a", True), ("GET", "/b", False)]


def test_goa_each_service_has_its_own_path_prefix_and_security():
    text = (
        'import . "goa.design/goa/v3/dsl"\n'
        'var _ = Service("a", func() {\n  HTTP(func() { Path("/a") })\n  Method("m1", func() { HTTP(func() { GET("/items") }) })\n})\n'
        'var _ = Service("b", func() {\n  Security(JWTAuth)\n  HTTP(func() { Path("/b") })\n  Method("m2", func() { HTTP(func() { GET("/items") }) })\n})\n'
    )
    assert routes(text, "design/d.go", ".go") == [("GET", "/a/items", False), ("GET", "/b/items", True)]


def test_a_nickel_redirect_to_a_path_that_only_starts_like_auth_is_not_a_login_guard():
    text = (
        "#[macro_use] extern crate nickel;\nuse nickel::Nickel;\n"
        'fn guard<\'a>(req: &mut Request, res: Response<\'a>) -> MiddlewareResult<\'a> { res.redirect("/author/profile") }\n'
        'fn main() {\n  let mut server = Nickel::new();\n  server.utilize(guard);\n  server.get("/a", middleware!("x"));\n}\n'
    )
    assert routes(text, "src/main.rs", ".rs") == [("GET", "/a", False)]


def test_roda_brace_block_keeps_its_prefix_for_nested_routes():
    text = (
        "require 'roda'\nclass App < Roda\n  route do |r|\n    r.on \"admin\" {\n      r.get \"x\" do\n        \"y\"\n      end\n    }\n  end\nend\n"
    )
    assert routes(text, "app.rb", ".rb") == [("GET", "/admin/x", False)]


def test_a_quoted_heredoc_tag_hides_its_body_from_the_block_counter():
    body = "      do\n      end\n      end\n"
    plain = f"def a\n  x = <<~EOS\n{body}  EOS\nend\n"
    quoted = f"def a\n  x = <<~'EOS'\n{body}  EOS\nend\n"
    assert _ruby_blocks(quoted) == _ruby_blocks(plain) == [(0, 6, 0)]


def test_laminas_optional_segment_without_a_slash_keeps_balanced_braces():
    text = "<?php\nreturn ['router' => ['routes' => [\n  'app' => ['type' => 'Segment', 'options' => ['route' => '/app[:controller]']],\n]]];\n"
    assert routes(text, "module.config.php", ".php") == [("ANY", "/app{controller}", False)]


def test_laminas_method_child_route_limits_the_parent_verb():
    text = (
        "<?php\nreturn ['router' => ['routes' => [\n  'home' => ['type' => 'Literal', 'options' => ['route' => '/home'],\n"
        "    'child_routes' => ['get' => ['type' => Method::class, 'options' => ['verb' => 'get']]]],\n]]];\n"
    )
    assert routes(text, "module.config.php", ".php") == [("GET", "/home", False)]


def test_a_source_file_with_windows_line_endings_reads_like_a_unix_one():
    text = "import cherrypy\nclass Root:\n    @cherrypy.expose\n    def index(self):\n        return 'x'\n    @cherrypy.expose\n    def items(self, id=None):\n        return 'y'\ncherrypy.quickstart(Root())\n"
    unix = extract_extra_routes(text, "app.py", ".py")
    windows = extract_extra_routes(text.replace("\n", "\r\n"), "app.py", ".py")
    assert unix and [(e["method"], e["path"], e["line"]) for e in windows] == [(e["method"], e["path"], e["line"]) for e in unix]
