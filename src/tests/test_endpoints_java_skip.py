"""A Java file that cannot hold a route is not parsed (24,500 of them cost Apache Camel 40 s on every rebuild)."""
from unittest.mock import patch

from aletheore import endpoints
from aletheore.endpoints import map_api_endpoints

PLAIN = "package demo;\n\npublic class Plain {\n    public int add(int a, int b) { return a + b; }\n}\n"
SPRING = """package demo;
import org.springframework.web.bind.annotation.*;
@RestController
@RequestMapping("/users")
public class UserController {
    @GetMapping("/{id}")
    public String get(String id) { return ""; }
}
"""
JAXRS = "import javax.ws.rs.*;\n@Path(\"/a\")\npublic class A {\n    @GET @Path(\"/b\")\n    public String b() { return \"\"; }\n}\n"
MICRONAUT = "import io.micronaut.http.annotation.*;\n@Controller(\"/m\")\npublic class M {\n    @Get(\"/x\")\n    public String x() { return \"\"; }\n}\n"
JAVALIN = "import io.javalin.Javalin;\npublic class J {\n    void run(Javalin app) { app.get(\"/j\", ctx -> ctx.result(\"hi\")); }\n}\n"
COMMENT_ONLY = "package demo;\n// see @GetMapping in the docs\npublic class Doc {}\n"


def _write(tmp_path, files):
    for name, text in files.items():
        (tmp_path / name).write_text(text)


def _routes(tmp_path):
    return sorted((e["framework"], e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"])


def test_java_routes_are_found_exactly_as_before_among_plain_files(tmp_path):
    _write(tmp_path, {"Plain.java": PLAIN, "UserController.java": SPRING, "A.java": JAXRS, "M.java": MICRONAUT, "J.java": JAVALIN, "Doc.java": COMMENT_ONLY})
    routes = _routes(tmp_path)
    assert ("spring_boot", "GET", "/users/{id}") in routes
    assert any(framework == "jaxrs" for framework, _m, _p in routes)
    assert ("micronaut", "GET", "/m/x") in routes
    assert any(framework == "javalin" for framework, _m, _p in routes)
    assert not any(path == "/" and framework == "spring_boot" for framework, _m, path in routes)


def test_a_java_file_with_no_route_marker_is_never_parsed_for_routes(tmp_path):
    _write(tmp_path, {"Plain.java": PLAIN, "Doc.java": "package demo;\npublic class Doc {}\n", "UserController.java": SPRING})
    seen = []
    real = endpoints._extract_spring_boot_routes
    with patch.object(endpoints, "_extract_spring_boot_routes", lambda root, source, rel: (seen.append(rel), real(root, source, rel))[1]):
        map_api_endpoints(tmp_path)
    assert seen == ["UserController.java"]


def test_a_java_file_that_only_mentions_a_mapping_in_a_comment_is_still_checked(tmp_path):
    # The check is on text, so a comment keeps the file in; the extractor then finds nothing, as before.
    _write(tmp_path, {"Doc.java": COMMENT_ONLY})
    seen = []
    real = endpoints._extract_spring_boot_routes
    with patch.object(endpoints, "_extract_spring_boot_routes", lambda root, source, rel: (seen.append(rel), real(root, source, rel))[1]):
        assert map_api_endpoints(tmp_path)["endpoints"] == []
    assert seen == ["Doc.java"]
