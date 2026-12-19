from aletheore.function_facts.datamodel import extract_types
from aletheore.function_facts.spec import spec_for


def _types(src: str, path: str):
    return {t.name: t for t in extract_types(path, src.encode(), spec_for(path))}


def _f(t):
    return {f.name: f for f in t.fields}


def test_pydantic_model_fields_with_constraints():
    t = _types(
        'class Settings(BaseSettings):\n    api_prefix: str = "/api"\n    max_connection_count: int = Field(10, ge=1)\n    debug: bool\n',
        "s.py",
    )["Settings"]
    f = _f(t)
    assert t.bases == ("BaseSettings",)
    assert (f["api_prefix"].type_text, f["api_prefix"].default) == ("str", '"/api"')
    assert f["max_connection_count"].constraints == ("Field(10, ge=1)",)
    assert f["debug"].default is None and [x.name for x in t.fields] == ["api_prefix", "max_connection_count", "debug"]


def test_jpa_entity_fields_and_relations():
    t = _types(
        '@Entity\nclass Article extends Base {\n  @Id private String id;\n'
        '  @ManyToOne(fetch = LAZY) @JoinColumn(name = "author_id") private User author;\n'
        '  @Column(nullable = false) private int count = 0;\n  static final String KIND = "article";\n}\n',
        "A.java",
    )["Article"]
    f = _f(t)
    assert t.annotations == ("@Entity",) and t.bases == ("Base",)
    assert f["author"].constraints == ("@ManyToOne(fetch = LAZY)", '@JoinColumn(name = "author_id")')
    assert t.relations and t.relations[0].startswith("author: User (ManyToOne)")
    assert f["count"].default == "0" and f["count"].constraints == ("@Column(nullable = false)",)
    assert "static" in f["KIND"].constraints and f["KIND"].default == '"article"'


def test_java_record_and_enum_members():
    ts = _types("record Point(int x, int y) {}\nenum Color { RED, GREEN }\n", "P.java")
    assert [f.name for f in ts["Point"].fields] == ["x", "y"] and ts["Point"].kind == "record"
    assert [f.name for f in ts["Color"].fields] == ["RED", "GREEN"] and ts["Color"].kind == "enum"


def test_kotlin_data_class_and_enum():
    ts = _types('data class User(val id: String, var name: String = "x") {\n  @Column(nullable = false) var email: String? = null\n}\nenum class Role { ADMIN, USER }\n', "U.kt")
    f = _f(ts["User"])
    assert (f["name"].type_text, f["name"].default) == ("String", '"x"') and f["email"].constraints == ("@Column(nullable = false)",)
    assert [x.name for x in ts["Role"].fields] == ["ADMIN", "USER"] and ts["Role"].kind == "enum"


def test_csharp_properties_with_attributes():
    t = _types('public class Article {\n  [Key] public int Id { get; set; }\n  [Required, MaxLength(100)] public string Title { get; set; } = "";\n  public User Author;\n}\n', "A.cs")["Article"]
    f = _f(t)
    assert f["Id"].constraints == ("[Key]",) and f["Title"].constraints == ("[Required, MaxLength(100)]",) and f["Title"].default == '""'
    assert f["Author"].type_text == "User"


def test_ts_interface_and_class_fields():
    ts = _types("export interface Article { slug: string; title?: string; tags: string[]; }\nclass Dto { @IsString() name: string = 'x'; private id: number; }\nenum Role { Admin = 'admin' }\ntype P = { a: number };\n", "a.ts")
    assert [f.name for f in ts["Article"].fields] == ["slug", "title", "tags"] and "optional" in _f(ts["Article"])["title"].constraints
    assert _f(ts["Dto"])["name"].constraints == ("@IsString()",) and _f(ts["Dto"])["name"].default == "'x'"
    assert _f(ts["Role"])["Admin"].default == "'admin'" and "P" in ts


def test_go_struct_tags_kept():
    t = _types('package m\ntype User struct {\n\tID int `json:"id" validate:"required"`\n\tEmail, Alt string\n}\n', "u.go")["User"]
    f = _f(t)
    assert f["ID"].constraints == ('json:"id"', 'validate:"required"') and f["Email"].type_text == "string" and "Alt" in f


def test_rust_struct_derive_serde():
    t = _types('#[derive(Debug, Serialize)]\npub struct User {\n    pub id: i32,\n    #[serde(rename = "n")]\n    pub name: String,\n}\nenum Role { Admin, User(i32) }\n', "u.rs")
    assert t["User"].annotations == ("#[derive(Debug, Serialize)]",)
    assert _f(t["User"])["name"].constraints == ('#[serde(rename = "n")]',)
    assert [f.name for f in t["Role"].fields] == ["Admin", "User"] and t["Role"].kind == "enum"


def test_php_properties_and_swift_and_cpp():
    php = _types("<?php\nclass Article extends Model {\n  protected $fillable = ['title', 'body'];\n  public string $slug = 'x';\n}\n", "a.php")["Article"]
    assert php.bases == ("Model",) and _f(php)["$fillable"].default == "['title', 'body']" and _f(php)["$slug"].type_text == "string"
    sw = _types('struct User: Codable {\n  let id: Int\n  var name: String = "x"\n  var email: String?\n}\nenum Role { case admin, user }\n', "u.swift")
    assert _f(sw["User"])["name"].default == '"x"' and _f(sw["User"])["id"].constraints == ("let",)
    assert [f.name for f in sw["Role"].fields] == ["admin", "user"]
    cpp = _types("struct User : Base {\n  int id;\n  std::string name = \"x\";\n  static const int MAX = 5;\n};\n", "u.cpp")["User"]
    assert cpp.bases == ("Base",) and _f(cpp)["MAX"].constraints == ("static", "const") and _f(cpp)["name"].default == '"x"'


def test_field_cap_is_marked():
    body = "".join(f"    f{i}: int = {i}\n" for i in range(55))
    t = _types(f"class Big:\n{body}", "b.py")["Big"]
    assert len(t.fields) == 40 and t.truncated == 15


def test_class_without_fields_is_left_out():
    assert _types("class Empty:\n    def f(self):\n        pass\n", "e.py") == {}
