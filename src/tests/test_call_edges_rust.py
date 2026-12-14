from pathlib import Path

from aletheore.call_edges import build_call_graph


def _graph(tmp_path: Path, files: dict[str, str]):
    files = {"Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\n', **files}
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return build_call_graph(tmp_path, ["rust"])


def _pairs(graph):
    return {(e.caller, e.callee) for e in graph.edges}


def test_module_function_and_use_resolution(tmp_path):
    g = _graph(tmp_path, {
        "src/lib.rs": "mod util;\nuse util::helper;\npub fn run() { helper(); util::other(); crate::util::other(); }\n",
        "src/util.rs": "pub fn helper() {}\npub fn other() {}\n",
    })
    assert ("run", "helper") in _pairs(g) and ("run", "other") in _pairs(g)


def test_methods_associated_functions_and_self(tmp_path):
    g = _graph(tmp_path, {
        "src/lib.rs": (
            "pub struct S { inner: T }\npub struct T;\n"
            "impl T { pub fn go(&self) {} pub fn new() -> Self { T } }\n"
            "impl S { pub fn new() -> Self { S { inner: T::new() } }\n"
            "  pub fn run(&self) { self.inner.go(); Self::helper(); }\n  fn helper() {} }\n"
            "pub fn use_it() { let s = S::new(); s.run(); }\n"
        ),
    })
    pairs = _pairs(g)
    assert ("S::run", "T::go") in pairs and ("S::run", "S::helper") in pairs
    assert ("use_it", "S::run") in pairs and ("use_it", "S::new") in pairs


def test_cfg_alternatives_and_shadowing_nested_functions(tmp_path):
    g = _graph(tmp_path, {
        "src/lib.rs": (
            "#[cfg(unix)]\nfn plat() {}\n#[cfg(windows)]\nfn plat() {}\n"
            "pub fn run() { plat(); fn plat() {} plat(); }\n"
            "pub fn run2() { plat(); }\n"
        ),
    })
    lines = {(e.caller, e.callee_line) for e in g.edges if e.callee == "plat"}
    assert ("run2", 2) in lines and ("run", 5) in lines and ("run", 2) not in lines


def test_result_unwrap_and_trait_default_methods(tmp_path):
    g = _graph(tmp_path, {
        "src/lib.rs": (
            "pub struct W;\nimpl W { pub fn open() -> Result<W, ()> { Ok(W) } pub fn read(&self) {} }\n"
            "pub trait Tr { fn d(&self) { } }\nimpl Tr for W {}\n"
            "pub fn run() { let w = W::open().unwrap(); w.read(); w.d(); }\n"
        ),
    })
    pairs = _pairs(g)
    assert ("run", "W::read") in pairs and ("run", "Tr::d") in pairs


def test_collection_elements_type_loops_closures_indexing_and_first(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "Cargo.toml").write_text('[package]\nname="x"\nversion="0.1.0"\n')
    (tmp_path / "src").mkdir()
    (tmp_path / "src/lib.rs").write_text(
        "pub struct S { pub n: i32 }\nimpl S { pub fn csv(&self) -> i32 { 1 } }\npub struct R { pub items: Vec<S> }\n"
        "pub fn mk() -> Vec<S> { vec![] }\n"
        "pub fn a(v: Vec<S>) { for s in &v { s.csv(); } }\n"
        "pub fn b() { let m = mk(); for s in m.iter() { s.csv(); } m.iter().map(|s| s.csv()).count(); }\n"
        "pub fn c(r: &R) { r.items.iter().any(|s| s.csv() > 0); }\n"
        "pub fn d(v: &[S]) { let f = v.first().unwrap(); f.csv(); v[0].csv(); v.iter().for_each(|&s| { s.csv(); }); }\n"
        "pub fn e(o: Option<S>) { o.map(|s| s.csv()); }\n"
    )
    g = build_call_graph(tmp_path, ["rust"])
    assert sorted(e.caller for e in g.edges if e.callee.endswith("csv")) == ["a", "b", "b", "c", "d", "d", "d", "e"]


def test_a_const_slice_of_trait_objects_types_enumerate_loops_and_closures(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "Cargo.toml").write_text('[package]\nname="x"\nversion="0.1.0"\n')
    (tmp_path / "src").mkdir()
    (tmp_path / "src/lib.rs").write_text(
        "pub trait Flag { fn name(&self) -> &'static str; }\npub struct A;\nimpl Flag for A { fn name(&self) -> &'static str { \"a\" } }\n"
        "pub const FLAGS: &[&dyn Flag] = &[&A];\n"
        "pub fn f() {\n  for (i, flag) in FLAGS.iter().enumerate() { flag.name(); }\n  FLAGS.iter().enumerate().for_each(|(i, g)| { g.name(); });\n}\n"
    )
    g = build_call_graph(tmp_path, ["rust"])
    assert sum(1 for e in g.edges if e.callee == "Flag::name") == 2
