from aletheore.endpoints import map_api_endpoints


def _routes(tmp_path, files: dict[str, str]):
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    return sorted((e["method"], e["path"], e["handler"], e["unresolved"]) for e in map_api_endpoints(tmp_path)["endpoints"]
                  if e["framework"] == "servlet")


_HEAD = "import javax.servlet.annotation.WebServlet;\nimport javax.servlet.http.*;\n"


def _servlets(tmp_path, code):
    return _routes(tmp_path, {"Controller.java": code})


def test_web_servlet_annotation_routes_take_their_methods_from_the_do_handlers(tmp_path):
    src = _HEAD + ('@WebServlet("/hello")\npublic class A extends HttpServlet {\n'
                   "  protected void doGet(HttpServletRequest q, HttpServletResponse r) {}\n"
                   "  protected void doPost(HttpServletRequest q, HttpServletResponse r) {}\n}\n")
    assert _routes(tmp_path, {"A.java": src}) == [("GET", "/hello", "A.doGet", False), ("POST", "/hello", "A.doPost", False)]


def test_url_patterns_may_be_an_array_and_a_servlet_without_handlers_answers_any_method(tmp_path):
    src = _HEAD + '@WebServlet(name = "b", urlPatterns = {"/b", "/b/*"})\nclass B extends Base {}\n'
    assert _routes(tmp_path, {"B.java": src}) == [("ANY", "/b", "B", False), ("ANY", "/b/*", "B", False)]


def test_a_pattern_that_is_not_a_literal_is_not_guessed(tmp_path):
    src = _HEAD + "@WebServlet(Paths.HOME)\nclass C extends HttpServlet {}\n"
    assert _routes(tmp_path, {"C.java": src}) == [("ANY", "/", "C", True)]


def test_web_xml_mappings_use_the_mapped_class(tmp_path):
    java = "package x;\nimport jakarta.servlet.http.*;\npublic class C extends HttpServlet {\n  protected void doDelete(HttpServletRequest q, HttpServletResponse r) {}\n}\n"
    xml = ("<web-app>\n  <servlet><servlet-name>c</servlet-name><servlet-class>x.C</servlet-class></servlet>\n"
           "  <!-- <servlet-mapping><servlet-name>c</servlet-name><url-pattern>/old</url-pattern></servlet-mapping> -->\n"
           "  <servlet-mapping>\n    <servlet-name>c</servlet-name>\n    <url-pattern>/c</url-pattern>\n  </servlet-mapping>\n</web-app>\n")
    assert _routes(tmp_path, {"src/x/C.java": java, "WEB-INF/web.xml": xml}) == [("DELETE", "/c", "C.doDelete", False)]


def test_a_web_xml_servlet_from_a_library_answers_any_method(tmp_path):
    xml = ("<web-app><servlet><servlet-name>d</servlet-name><servlet-class>org.lib.Dispatcher</servlet-class></servlet>"
           "<servlet-mapping><servlet-name>d</servlet-name><url-pattern>/</url-pattern></servlet-mapping></web-app>")
    assert _routes(tmp_path, {"WEB-INF/web.xml": xml}) == [("ANY", "/", "org.lib.Dispatcher", False)]


def test_web_servlet_string_and_array_patterns_map_handlers(tmp_path):
    code = '''import jakarta.servlet.annotation.WebServlet;
@WebServlet(urlPatterns = {"/items", "/v1/items"})
public class Items extends HttpServlet {
    protected void doGet(HttpServletRequest req, HttpServletResponse res) {}
    protected void doPost(HttpServletRequest req, HttpServletResponse res) {}
}
'''
    assert _servlets(tmp_path, code) == [
        ("GET", "/items", "Items.doGet", False), ("GET", "/v1/items", "Items.doGet", False),
        ("POST", "/items", "Items.doPost", False), ("POST", "/v1/items", "Items.doPost", False),
    ]


def test_web_servlet_positional_pattern_and_non_http_methods(tmp_path):
    code = '''import javax.servlet.annotation.WebServlet;
@WebServlet("/health")
class Health extends HttpServlet {
    void doGet() {}
    void init() {}
}
'''
    assert _servlets(tmp_path, code) == [("GET", "/health", "Health.doGet", False)]


def test_dynamic_web_servlet_path_is_visible_as_unresolved(tmp_path):
    code = '''@WebServlet(urlPatterns = Paths.API)
class Dynamic extends HttpServlet { void doPost() {} }
'''
    assert _servlets(tmp_path, code) == [("POST", "/", "Dynamic.doPost", True)]


def test_empty_web_servlet_patterns_are_not_reported_as_a_resolved_root_route(tmp_path):
    code = '''@WebServlet(urlPatterns = {})
class Empty extends HttpServlet { void doGet() {} }
'''
    assert _servlets(tmp_path, code) == [("GET", "/", "Empty.doGet", True)]


def test_mixed_literal_and_dynamic_web_servlet_patterns_remain_unresolved(tmp_path):
    code = '''@WebServlet(urlPatterns = {"/literal", PATH})
class Mixed extends HttpServlet { void doGet() {} }
'''
    assert _servlets(tmp_path, code) == [("GET", "/", "Mixed.doGet", True)]
