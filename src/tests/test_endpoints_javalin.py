from aletheore.endpoints import map_api_endpoints


def _routes(tmp_path, files):
    for name, code in files.items():
        (tmp_path / name).write_text(code, encoding="utf-8")
    return sorted(
        (e["method"], e["path"], e["handler"])
        for e in map_api_endpoints(tmp_path)["endpoints"]
        if e["framework"] == "javalin"
    )


def test_javalin_java_verbs_and_path_params(tmp_path):
    code = """import io.javalin.Javalin;
public class App {
  public static void main(String[] a) {
    Javalin app = Javalin.create().start(7070);
    app.get("/items", ctx -> ctx.result("x"));
    app.post("/items", ctx -> ctx.result("y"));
    app.put("/users/{id}", Handler::update);
    app.patch("/users/{id}", Handler::patch);
    app.delete("/users/{id}", Handler::remove);
  }
}
"""
    assert _routes(tmp_path, {"App.java": code}) == [
        ("DELETE", "/users/{id}", "Handler::remove"),
        ("GET", "/items", "<lambda>"),
        ("PATCH", "/users/{id}", "Handler::patch"),
        ("POST", "/items", "<lambda>"),
        ("PUT", "/users/{id}", "Handler::update"),
    ]


def test_javalin_kotlin_trailing_lambda_and_ref(tmp_path):
    code = """import io.javalin.Javalin
fun main() {
    val app = Javalin.create().start(7070)
    app.get("/items") { ctx -> ctx.result("x") }
    app.post("/users/{id}", ::createUser)
}
"""
    assert _routes(tmp_path, {"App.kt": code}) == [
        ("GET", "/items", "<lambda>"),
        ("POST", "/users/{id}", "::createUser"),
    ]


def test_non_javalin_and_non_route_calls_are_ignored(tmp_path):
    non_javalin = """public class Other {
  public void run() {
    app.get("/items", ctx -> {});
  }
}
"""
    javalin_with_map_get = """import io.javalin.Javalin;
import java.util.Map;
public class App {
  public void setup(Javalin app, Map<String, String> cfg) {
    String val = cfg.get("api.key");
    app.get("/health", ctx -> ctx.result(val));
  }
}
"""
    assert _routes(tmp_path, {"Other.java": non_javalin, "App.java": javalin_with_map_get}) == [
        ("GET", "/health", "<lambda>"),
    ]


def test_javalin_java_path_blocks_prefix_their_routes(tmp_path):
    code = """import io.javalin.Javalin;
import static io.javalin.apibuilder.ApiBuilder.*;
public class App {
  public static void main(String[] a) {
    Javalin.create(config -> config.router.apiBuilder(() -> {
      path("/api", () -> {
        get("/users", ctx -> ctx.result("x"));
        path("/v1", () -> {
          post("/items", ItemController::create);
        });
      });
    }));
  }
}
"""
    assert _routes(tmp_path, {"App.java": code}) == [
        ("GET", "/api/users", "<lambda>"),
        ("POST", "/api/v1/items", "ItemController::create"),
    ]


def test_javalin_map_get_with_a_literal_second_argument_is_not_a_route(tmp_path):
    java = """import io.javalin.Javalin;
public class App {
  void run() {
    Javalin app = Javalin.create();
    app.get("/real", ctx -> ctx.result("ok"));
    String d = cfg.get("/fake", "default");
    int n = cfg.get("/num", 5);
  }
}
"""
    kotlin = """import io.javalin.Javalin
fun main() {
    val app = Javalin.create()
    app.get("/real") { ctx -> ctx.result("ok") }
    val v = cfg.get("/fake", "default")
}
"""
    assert _routes(tmp_path, {"App.java": java, "App.kt": kotlin}) == [
        ("GET", "/real", "<lambda>"),
        ("GET", "/real", "<lambda>"),
    ]


def test_javalin_kotlin_path_blocks_prefix_receiverless_routes(tmp_path):
    code = """import io.javalin.Javalin
import io.javalin.apibuilder.ApiBuilder.*
fun main() {
    Javalin.create { config ->
        config.router.apiBuilder {
            path("/api") {
                get("/items") { ctx -> ctx.result("x") }
                post("/things", ThingController::create)
            }
        }
    }
}
"""
    assert _routes(tmp_path, {"App.kt": code}) == [
        ("GET", "/api/items", "<lambda>"),
        ("POST", "/api/things", "ThingController::create"),
    ]


def test_javalin_kotlin_receiver_qualified_blocks_and_templates(tmp_path):
    code = """import io.javalin.Javalin
import io.javalin.apibuilder.ApiBuilder
fun main() {
    Javalin.create { config ->
        config.router.apiBuilder {
            ApiBuilder.path("/api") {
                get("/users/${id}") { ctx -> ctx.result("x") }
                get("/teams/$teamId") { ctx -> ctx.result("x") }
            }
        }
    }
}
"""
    assert sorted(_routes(tmp_path, {"App.kt": code})) == [
        ("GET", "/api/teams/{teamId}", "<lambda>"),
        ("GET", "/api/users/{id}", "<lambda>"),
    ]


def test_javalin_path_prefixes_join_with_single_slashes(tmp_path):
    code = """import io.javalin.Javalin;
import static io.javalin.apibuilder.ApiBuilder.*;
class App {
    void run(Javalin app) {
        app.routes(() -> {
            path("/api/", () -> {
                get("/users", ctx -> ctx.result("x"));
                path("/", () -> {
                    get("items", ctx -> ctx.result("y"));
                });
            });
        });
    }
}
"""
    assert sorted((m, p) for m, p, _ in _routes(tmp_path, {"App.java": code})) == [
        ("GET", "/api/items"),
        ("GET", "/api/users"),
    ]
