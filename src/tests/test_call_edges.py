from aletheore.call_edges import build_call_edges, load_call_edges, save_call_edges


def _mod(path, language, funcs=(), classes=(), imports=()):
    return {"path": path, "language": language, "imports": list(imports), "imported_by": [],
            "symbols": {"functions": [{"name": n, "start_line": a, "end_line": b} for n, a, b in funcs],
                        "classes": [{"name": n, "start_line": a, "end_line": b} for n, a, b in classes]}}


def _repo(tmp_path, files, modules):
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    return {"repository": {"modules": modules}}


def _edges(result):
    return {(e["from"], e["line"]): e["to"] for e in result["edges"]}


def test_go_bare_call_resolves_to_function_in_same_package_directory(tmp_path):
    ev = _repo(tmp_path, {"p/a.go": "package p\nfunc A() {\n\tB()\n\tfmt.Println()\n}\n", "p/b.go": "package p\nfunc B() {}\n"},
               [_mod("p/a.go", "go", [("A", 2, 5)]), _mod("p/b.go", "go", [("B", 2, 2)])])
    got = build_call_edges(ev, tmp_path)
    assert _edges(got) == {("p/a.go", 3): "p/b.go::B"}
    assert got["coverage"]["go"]["external"] >= 1


def test_name_defined_in_two_visible_files_is_left_unresolved(tmp_path):
    ev = _repo(tmp_path, {"p/a.go": "package p\nfunc A() {\n\tB()\n}\n", "p/b.go": "package p\nfunc B() {}\n", "p/c.go": "package p\nfunc B() {}\n"},
               [_mod("p/a.go", "go", [("A", 2, 4)]), _mod("p/b.go", "go", [("B", 2, 2)]), _mod("p/c.go", "go", [("B", 2, 2)])])
    assert build_call_edges(ev, tmp_path)["edges"] == []


def test_java_this_call_and_static_type_call_and_constructor(tmp_path):
    a = "class A {\n  void f() {\n    this.g();\n    B.make();\n    new B();\n    o.g();\n  }\n  void g() {}\n}\n"
    b = "class B {\n  static void make() {}\n}\n"
    ev = _repo(tmp_path, {"A.java": a, "B.java": b},
               [_mod("A.java", "java", [("f", 2, 7), ("g", 8, 8)], [("A", 1, 9)], imports=["B.java"]),
                _mod("B.java", "java", [("make", 2, 2)], [("B", 1, 3)])])
    got = _edges(build_call_edges(ev, tmp_path))
    assert got[("A.java", 3)] == "A.java::g" and got[("A.java", 4)] == "B.java::make" and got[("A.java", 5)] == "B.java::B"
    assert ("A.java", 6) not in got                           # o.g(): receiver type unknown, never guessed


def test_bare_call_to_a_sibling_types_member_is_inferred_not_exact(tmp_path):
    src = "class A {\n  void f() {}\n}\nclass B {\n  void g() {\n    f();\n  }\n}\n"
    ev = _repo(tmp_path, {"X.java": src}, [_mod("X.java", "java", [("f", 2, 2), ("g", 5, 7)], [("A", 1, 3), ("B", 4, 8)])])
    (edge,) = build_call_edges(ev, tmp_path)["edges"]
    assert edge["to"] == "X.java::f" and edge["how"] == "inferred"


def test_super_call_never_resolves_inside_the_calling_file(tmp_path):
    src = "class B extends A {\n  void f() {\n    super.f();\n  }\n}\n"
    ev = _repo(tmp_path, {"B.java": src, "A.java": "class A {\n  void f() {}\n}\n"},
               [_mod("B.java", "java", [("f", 2, 4)], [("B", 1, 5)], imports=["A.java"]), _mod("A.java", "java", [("f", 2, 2)], [("A", 1, 3)])])
    (edge,) = build_call_edges(ev, tmp_path)["edges"]
    assert edge["to"] == "A.java::f" and edge["how"] == "inferred"


def test_sidecar_round_trip_and_python_included(tmp_path):
    ev = _repo(tmp_path, {"a.py": "def f():\n    pass\n", "b.py": "from a import f\n\n\ndef g():\n    f()\n"},
               [_mod("a.py", "python", [("f", 1, 2)]), _mod("b.py", "python", [("g", 4, 5)], imports=["a.py"])])
    assert load_call_edges(tmp_path) is None
    save_call_edges(ev, tmp_path)
    data = load_call_edges(tmp_path)
    assert {(e["from"], e["to"]) for e in data["edges"]} == {("b.py", "a.py::f")}
    (tmp_path / ".aletheore" / "call-edges.json").write_text("{bad")
    assert load_call_edges(tmp_path) is None


def test_unreadable_or_huge_files_are_skipped_not_fatal(tmp_path):
    ev = {"repository": {"modules": [_mod("gone.go", "go", [("A", 1, 2)])]}}
    assert build_call_edges(ev, tmp_path)["edges"] == []
