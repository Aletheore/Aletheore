from pathlib import Path

from aletheore.function_facts.constants import apply_to_facts, build_constant_table, fold
from aletheore.function_facts.model import FileFacts, FunctionFacts, Raise, Ret


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, body in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    return tmp_path


def test_fold_named_http_status(tmp_path: Path):
    t = build_constant_table(_repo(tmp_path, {"a.py": "x = 1\n"}), [])
    assert fold("HttpStatus.CREATED", "a.java", t) == "201"
    assert fold("status.HTTP_404_NOT_FOUND", "a.py", t) == "404"
    assert fold("http.StatusNotFound", "a.go", t) == "404"
    assert fold("StatusCodes.Status409Conflict", "a.cs", t) == "409"
    assert fold("HttpStatusCode.NotFound", "a.kt", t) == "404"
    assert fold("StatusCode::NOT_FOUND", "a.rs", t) == "404"
    assert fold("HttpStatus.NO_SUCH_THING", "a.java", t) is None
    assert fold("HTTP_400_BAD_REQUEST", "a.py", t) == "400"


def test_fold_settings_default_prefix(tmp_path: Path):
    repo = _repo(tmp_path, {"cfg.py": "class Settings(BaseSettings):\n    api_prefix: str = \"/api\"\n    debug: bool = False\n"})
    t = build_constant_table(repo, [])
    assert fold("settings.api_prefix", "main.py", t) == "/api"
    assert fold("settings.missing", "main.py", t) is None


def test_fold_cross_file_constant(tmp_path: Path):
    repo = _repo(tmp_path, {"consts.py": "API_PREFIX = '/v1'\nUSERS = API_PREFIX + '/users'\n", "routes.py": "from consts import USERS\n"})
    t = build_constant_table(repo, [])
    assert fold("API_PREFIX", "routes.py", t) == "/v1"
    assert fold("USERS", "routes.py", t) == "/v1/users"


def test_fold_java_and_class_constants(tmp_path: Path):
    repo = _repo(tmp_path, {"Api.java": "class Api {\n  static final String BASE = \"/api\";\n  static final int LIMIT = 50;\n}\n"})
    t = build_constant_table(repo, [])
    assert fold("Api.BASE", "Other.java", t) == "/api"
    assert fold("LIMIT", "Api.java", t) == "50"


def test_fold_returns_none_for_runtime_values(tmp_path: Path):
    t = build_constant_table(_repo(tmp_path, {"a.py": "PREFIX = os.environ['P']\n"}), [])
    assert fold("PREFIX", "a.py", t) is None
    assert fold("request.user.id", "a.py", t) is None
    assert fold('"/a" + "/b"', "a.py", t) == "/a/b"
    assert fold("`/x/${id}`", "a.ts", t) is None


def test_apply_to_facts_folds_statuses(tmp_path: Path):
    t = build_constant_table(_repo(tmp_path, {"a.py": "x = 1\n"}), [])
    fn = FunctionFacts("a.py", "f", 1, 3, "def f()", returns=(Ret(2, "x", "status.HTTP_201_CREATED"), Ret(3, "y", "200")),
                       raises=(Raise(2, "E", None, "HttpStatus.NOT_FOUND"),))
    out = apply_to_facts([FileFacts("a.py", "python", (fn,))], t)[0].functions[0]
    assert [r.status for r in out.returns] == ["201", "200"] and out.raises[0].status == "404"


def test_fold_module_attribute_and_raise_message(tmp_path: Path):
    repo = _repo(tmp_path, {"res/strings.py": 'USERNAME_TAKEN = "user with this username already exists"\n'})
    t = build_constant_table(repo, [])
    assert fold("strings.USERNAME_TAKEN", "api/users.py", t) == "user with this username already exists"
    fn = FunctionFacts("api/users.py", "f", 1, 3, "def f()", raises=(Raise(2, "HTTPException", "strings.USERNAME_TAKEN", "400"),))
    out = apply_to_facts([FileFacts("api/users.py", "python", (fn,))], t)[0].functions[0]
    assert out.raises[0].message == "user with this username already exists"


def test_a_quoted_number_or_flag_keeps_its_quotes_in_the_constants_card():
    from aletheore.function_facts.constants import ConstantTable, attach_constant_cards
    from aletheore.function_facts.model import FileFacts

    table = ConstantTable(
        by_file={"c.py": {"CODE": '"123"', "FLAG": '"true"', "LIMIT": "50", "ON": "true"}},
        lines={("c.py", "CODE"): 1, ("c.py", "FLAG"): 2, ("c.py", "LIMIT"): 3, ("c.py", "ON"): 4},
    )
    (card,) = attach_constant_cards([FileFacts("c.py", "python", (), ())], table)[0].types
    shown = {f.name: f.default for f in card.fields}
    assert shown == {"CODE": "'123'", "FLAG": "'true'", "LIMIT": "50", "ON": "true"}
