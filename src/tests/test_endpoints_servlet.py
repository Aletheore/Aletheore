from aletheore.endpoints import map_api_endpoints


def _servlets(tmp_path, code):
    (tmp_path / "Controller.java").write_text(code)
    return sorted(
        (e["method"], e["path"], e["handler"], e["unresolved"])
        for e in map_api_endpoints(tmp_path)["endpoints"]
        if e["framework"] == "servlet"
    )


def test_web_servlet_string_and_array_patterns_map_handlers(tmp_path):
    code = '''import jakarta.servlet.annotation.WebServlet;
@WebServlet(urlPatterns = {"/items", "/v1/items"})
public class Items extends HttpServlet {
    protected void doGet(HttpServletRequest req, HttpServletResponse res) {}
    protected void doPost(HttpServletRequest req, HttpServletResponse res) {}
}
'''
    assert _servlets(tmp_path, code) == [
        ("GET", "/items", "doGet", False), ("GET", "/v1/items", "doGet", False),
        ("POST", "/items", "doPost", False), ("POST", "/v1/items", "doPost", False),
    ]


def test_web_servlet_positional_pattern_and_non_http_methods(tmp_path):
    code = '''import javax.servlet.annotation.WebServlet;
@WebServlet("/health")
class Health extends HttpServlet {
    void doGet() {}
    void init() {}
}
'''
    assert _servlets(tmp_path, code) == [("GET", "/health", "doGet", False)]


def test_dynamic_web_servlet_path_is_visible_as_unresolved(tmp_path):
    code = '''@WebServlet(urlPatterns = Paths.API)
class Dynamic extends HttpServlet { void doPost() {} }
'''
    assert _servlets(tmp_path, code) == [("POST", "/", "doPost", True)]


def test_empty_web_servlet_patterns_are_not_reported_as_a_resolved_root_route(tmp_path):
    code = '''@WebServlet(urlPatterns = {})
class Empty extends HttpServlet { void doGet() {} }
'''
    assert _servlets(tmp_path, code) == [("GET", "/", "doGet", True)]


def test_mixed_literal_and_dynamic_web_servlet_patterns_remain_unresolved(tmp_path):
    code = '''@WebServlet(urlPatterns = {"/literal", PATH})
class Mixed extends HttpServlet { void doGet() {} }
'''
    assert _servlets(tmp_path, code) == [("GET", "/", "doGet", True)]
