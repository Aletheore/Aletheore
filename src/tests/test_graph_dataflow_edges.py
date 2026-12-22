"""Argument-to-parameter and return-to-caller edges across resolved calls, per language.

Every language gets one positive case (an exact argument edge into a callee in another file and the exact return edge
back to the caller's variable) and one dispatch control (a call several repository definitions can receive, which must
come out as an ``unknown`` with its candidates and no edge). The binder cases below them pin the rules that make an
edge ``exact`` or ``unknown``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aletheore.call_edges import build_call_graph
from aletheore.static_analysis.graph_dataflow_edges import (
    LANGUAGES,
    SCHEMA,
    export_dataflow_edges,
    filter_records,
    trace,
)


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def _export(root: Path, files: dict[str, str], language: str) -> dict:
    repo = _write(root, files)
    document = export_dataflow_edges(repo, build_call_graph(repo, [language]), [language])
    assert document["schema"] == SCHEMA
    assert document["coverage"]["failed_groups"] == []
    return document


def _argument(document: dict, parameter: str, function_suffix: str) -> dict:
    found = [r for r in document["edges"] if r["kind"] == "argument" and r["to"]["parameter"] == parameter
             and r["to"]["function"].endswith(function_suffix)]
    assert len(found) == 1, (parameter, function_suffix, document["edges"], document["unknown"])
    return found[0]


def _return(document: dict, function_suffix: str) -> dict:
    found = [r for r in document["edges"] if r["kind"] == "return" and r["from"]["function"].endswith(function_suffix)]
    assert len(found) == 1, (function_suffix, document["edges"], document["unknown"])
    return found[0]


def _dispatch_unknown(document: dict, caller_file: str, name: str) -> dict:
    found = [r for r in document["unknown"] if r["kind"] == "call" and r["call"]["file"] == caller_file
             and r["reason"] in {"ambiguous_dispatch", "unresolved_dispatch"} and name in r.get("expression", "")]
    assert len(found) == 1, (caller_file, name, document["unknown"], document["edges"])
    record = found[0]
    assert record["reason"] == "ambiguous_dispatch", record
    assert record["candidate_count"] >= 2
    assert len(record["candidates"]) >= 2
    # no argument or return edge is asserted for that call
    line = record["call"]["line"]
    assert not [r for r in document["edges"] if r["call"]["file"] == caller_file and r["call"]["line"] == line
                and name in json.dumps(r["to"])], document["edges"]
    return record


# ------------------------------------------------------------------------------------------- one case per language
#
# (language, positive files, caller file, callee suffix, argument parameter, argument expression, assigned name,
#  control files, control caller file, dispatched name)

CASES = {
    "python": (
        {"app.py": "from util import clean\n\ndef handler(raw):\n    value = clean(raw, limit=3)\n    return value\n",
         "util.py": "def clean(text, limit=10):\n    return text.strip()[:limit]\n"},
        "app.py", "clean", "text", "raw", "value",
        {"app.py": "def handler(store, raw):\n    store.save(raw)\n",
         "a.py": "class FileStore:\n    def save(self, value):\n        return value\n",
         "b.py": "class DbStore:\n    def save(self, value):\n        return value\n"},
        "app.py", "save",
    ),
    "javascript": (
        {"app.js": 'const { clean } = require("./util");\nfunction handler(raw) {\n  const value = clean(raw, 3);\n'
                   "  return value;\n}\nmodule.exports = { handler };\n",
         "util.js": "function clean(text, limit = 10) {\n  return text.trim().slice(0, limit);\n}\nmodule.exports = { clean };\n"},
        "app.js", "clean", "text", "raw", "value",
        {"app.js": "function handler(store, raw) {\n  store.save(raw);\n}\nmodule.exports = { handler };\n",
         "a.js": "class FileStore {\n  save(value) {\n    return value;\n  }\n}\nmodule.exports = { FileStore };\n",
         "b.js": "class DbStore {\n  save(value) {\n    return value;\n  }\n}\nmodule.exports = { DbStore };\n"},
        "app.js", "save",
    ),
    "typescript": (
        {"app.ts": 'import { clean } from "./util";\nexport function handler(raw: string): string {\n'
                   "  const value = clean(raw, 3);\n  return value;\n}\n",
         "util.ts": "export function clean(text: string, limit: number = 10): string {\n"
                    "  return text.trim().slice(0, limit);\n}\n"},
        "app.ts", "clean", "text", "raw", "value",
        {"app.ts": "interface Store { save(value: string): string }\n"
                   "export function handler(store: Store, raw: string) {\n  store.save(raw);\n}\n",
         "a.ts": "export class FileStore {\n  save(value: string): string {\n    return value;\n  }\n}\n",
         "b.ts": "export class DbStore {\n  save(value: string): string {\n    return value;\n  }\n}\n"},
        "app.ts", "save",
    ),
    "java": (
        {"Controller.java": "class Controller {\n  String handler(String raw) {\n    String value = Util.clean(raw, 3);\n"
                            "    return value;\n  }\n}\n",
         "Util.java": "class Util {\n  static String clean(String text, int limit) {\n    return text.trim();\n  }\n}\n"},
        "Controller.java", "clean", "text", "raw", "value",
        {"Controller.java": "class Controller {\n  void handler(Store store, String raw) {\n    store.save(raw);\n  }\n}\n",
         "Store.java": "interface Store {\n  String save(String value);\n}\n",
         "FileStore.java": "class FileStore implements Store {\n  public String save(String value) {\n    return value;\n  }\n}\n",
         "DbStore.java": "class DbStore implements Store {\n  public String save(String value) {\n    return value;\n  }\n}\n"},
        "Controller.java", "save",
    ),
    "kotlin": (
        {"Controller.kt": "class Controller {\n  fun handler(raw: String): String {\n    val value = Util.clean(raw, limit = 3)\n"
                          "    return value\n  }\n}\n",
         "Util.kt": "object Util {\n  fun clean(text: String, limit: Int = 10): String {\n    return text.trim()\n  }\n}\n"},
        "Controller.kt", "clean", "text", "raw", "value",
        {"Controller.kt": "class Controller {\n  fun handler(store: Store, raw: String) {\n    store.save(raw)\n  }\n}\n",
         "Store.kt": "interface Store {\n  fun save(value: String): String\n}\n",
         "FileStore.kt": "class FileStore : Store {\n  override fun save(value: String): String {\n    return value\n  }\n}\n",
         "DbStore.kt": "class DbStore : Store {\n  override fun save(value: String): String {\n    return value\n  }\n}\n"},
        "Controller.kt", "save",
    ),
    "csharp": (
        {"Controller.cs": "class Controller {\n  public string Handler(string raw) {\n    var value = Util.Clean(raw, limit: 3);\n"
                          "    return value;\n  }\n}\n",
         "Util.cs": "static class Util {\n  public static string Clean(string text, int limit = 10) {\n    return text.Trim();\n  }\n}\n"},
        "Controller.cs", "Clean", "text", "raw", "value",
        {"Controller.cs": "class Controller {\n  public void Handler(IStore store, string raw) {\n    store.Save(raw);\n  }\n}\n",
         "IStore.cs": "interface IStore {\n  string Save(string value);\n}\n",
         "FileStore.cs": "class FileStore : IStore {\n  public string Save(string value) {\n    return value;\n  }\n}\n",
         "DbStore.cs": "class DbStore : IStore {\n  public string Save(string value) {\n    return value;\n  }\n}\n"},
        "Controller.cs", "Save",
    ),
    "go": (
        {"go.mod": "module example.test/app\n\ngo 1.21\n",
         "api.go": 'package app\n\nimport "example.test/app/util"\n\nfunc Handler(raw string) string {\n'
                   "\tvalue := util.Clean(raw, 3)\n\treturn value\n}\n",
         "util/util.go": 'package util\n\nimport "strings"\n\nfunc Clean(text string, limit int) string {\n'
                         "\treturn strings.TrimSpace(text)\n}\n"},
        "api.go", "Clean", "text", "raw", "value",
        {"go.mod": "module example.test/app\n\ngo 1.21\n",
         "api.go": "package app\n\ntype Store interface {\n\tSave(value string) string\n}\n\n"
                   "func Handler(store Store, raw string) {\n\tstore.Save(raw)\n}\n",
         "file.go": "package app\n\ntype FileStore struct{}\n\nfunc (f FileStore) Save(value string) string {\n\treturn value\n}\n",
         "db.go": "package app\n\ntype DbStore struct{}\n\nfunc (d DbStore) Save(value string) string {\n\treturn value\n}\n"},
        "api.go", "Save",
    ),
    "php": (
        {"Controller.php": "<?php\nclass Controller {\n  public function handler($raw) {\n    $value = Util::clean($raw, 3);\n"
                           "    return $value;\n  }\n}\n",
         "Util.php": "<?php\nclass Util {\n  public static function clean($text, $limit = 10) {\n    return trim($text);\n  }\n}\n"},
        "Controller.php", "clean", "text", "$raw", "$value",
        {"Controller.php": "<?php\nclass Controller {\n  public function handler($store, $raw) {\n    $store->save($raw);\n  }\n}\n",
         "FileStore.php": "<?php\nclass FileStore {\n  public function save($value) {\n    return $value;\n  }\n}\n",
         "DbStore.php": "<?php\nclass DbStore {\n  public function save($value) {\n    return $value;\n  }\n}\n"},
        "Controller.php", "save",
    ),
    "ruby": (
        {"controller.rb": "class Controller\n  def handler(raw)\n    value = Util.clean(raw, limit: 3)\n    value\n  end\nend\n",
         "util.rb": "class Util\n  def self.clean(text, limit: 10)\n    text.strip\n  end\nend\n"},
        "controller.rb", "clean", "text", "raw", "value",
        {"controller.rb": "class Controller\n  def handler(store, raw)\n    store.save(raw)\n  end\nend\n",
         "file_store.rb": "class FileStore\n  def save(value)\n    value\n  end\nend\n",
         "db_store.rb": "class DbStore\n  def save(value)\n    value\n  end\nend\n"},
        "controller.rb", "save",
    ),
    "rust": (
        {"Cargo.toml": '[package]\nname = "sample"\nversion = "0.1.0"\nedition = "2021"\n',
         "src/lib.rs": "pub mod util;\n\npub fn handler(raw: String) -> String {\n    let value = util::clean(raw, 3);\n"
                       "    value\n}\n",
         "src/util.rs": "pub fn clean(text: String, limit: usize) -> String {\n    text.trim().to_string()\n}\n"},
        "src/lib.rs", "clean", "text", "raw", "value",
        {"Cargo.toml": '[package]\nname = "sample"\nversion = "0.1.0"\nedition = "2021"\n',
         "src/lib.rs": "pub mod store;\nuse store::Store;\n\npub fn handler(store: &dyn Store, raw: String) {\n"
                       "    store.save(raw);\n}\n",
         "src/store.rs": "pub trait Store {\n    fn save(&self, value: String) -> String;\n}\n\npub struct FileStore;\n"
                         "impl Store for FileStore {\n    fn save(&self, value: String) -> String {\n        value\n    }\n}\n\n"
                         "pub struct DbStore;\nimpl Store for DbStore {\n    fn save(&self, value: String) -> String {\n"
                         "        value\n    }\n}\n"},
        "src/lib.rs", "save",
    ),
    "swift": (
        {"Controller.swift": "struct Controller {\n  func handler(raw: String) -> String {\n"
                             "    let value = Util.clean(raw, limit: 3)\n    return value\n  }\n}\n",
         "Util.swift": "class Util {\n  static func clean(_ text: String, limit: Int = 10) -> String {\n"
                       "    return text.trimmingCharacters(in: .whitespaces)\n  }\n}\n"},
        "Controller.swift", "clean", "text", "raw", "value",
        {"Controller.swift": "struct Controller {\n  func handler(store: Store, raw: String) {\n    store.save(raw)\n  }\n}\n",
         "Store.swift": "protocol Store {\n  func save(_ value: String) -> String\n}\n",
         "FileStore.swift": "struct FileStore: Store {\n  func save(_ value: String) -> String {\n    return value\n  }\n}\n",
         "DbStore.swift": "struct DbStore: Store {\n  func save(_ value: String) -> String {\n    return value\n  }\n}\n"},
        "Controller.swift", "save",
    ),
    "c": (
        {"main.c": "char *clean(const char *text, int limit);\n\nchar *handler(const char *raw) {\n"
                   "    char *value = clean(raw, 3);\n    return value;\n}\n",
         "helper.c": "#include <string.h>\n\nchar *clean(const char *text, int limit) {\n    return strdup(text);\n}\n"},
        "main.c", "clean", "text", "raw", "value",
        {"main.c": "struct store { const char *(*save)(const char *value); };\n\n"
                   "void handler(struct store *s, const char *raw) {\n    s->save(raw);\n}\n",
         "file_store.c": "static const char *save(const char *value) {\n    return value;\n}\n"
                         "const char *(*file_save)(const char *) = save;\n",
         "db_store.c": "static const char *save(const char *value) {\n    return value;\n}\n"
                       "const char *(*db_save)(const char *) = save;\n"},
        "main.c", "save",
    ),
    "cpp": (
        {"main.cpp": "#include <string>\nstd::string clean(const std::string &text, int limit);\n\n"
                     "std::string handler(const std::string &raw) {\n    std::string value = clean(raw, 3);\n"
                     "    return value;\n}\n",
         "helper.cpp": "#include <string>\n\nstd::string clean(const std::string &text, int limit) {\n"
                       "    return text.substr(0, limit);\n}\n"},
        "main.cpp", "clean", "text", "raw", "value",
        {"main.cpp": '#include "store.hpp"\n\nvoid handler(Store *store, const std::string &raw) {\n'
                     "    store->save(raw);\n}\n",
         "store.hpp": "#include <string>\nclass Store {\npublic:\n    virtual std::string save(const std::string &value) = 0;\n};\n",
         "file_store.cpp": '#include "store.hpp"\nclass FileStore : public Store {\npublic:\n'
                           "    std::string save(const std::string &value) override {\n        return value;\n    }\n};\n",
         "db_store.cpp": '#include "store.hpp"\nclass DbStore : public Store {\npublic:\n'
                         "    std::string save(const std::string &value) override {\n        return value;\n    }\n};\n"},
        "main.cpp", "save",
    ),
}


def test_every_graph_language_has_a_case():
    assert sorted(CASES) == sorted(LANGUAGES)
    assert len(LANGUAGES) == 13


@pytest.mark.parametrize("language", sorted(CASES))
def test_positive_exact_argument_and_return_edges_cross_files(tmp_path, language):
    files, caller_file, callee, parameter, argument, assigned = CASES[language][:6]
    document = _export(tmp_path, files, language)
    edge = _argument(document, parameter, callee)
    assert edge["status"] == "exact"
    assert edge["language"] == language
    assert edge["call"]["file"] == caller_file
    assert edge["from"]["expression"] == argument
    assert argument.lstrip("$") in edge["from"]["mentions"]
    assert edge["to"]["file"] != caller_file
    assert edge["to"]["parameter_index"] == 0
    assert edge["provenance"]["call_edge"]["confidence"] in {"resolved", "exact"}
    assert edge["provenance"]["rule"] in {"positional", "label"}
    returned = _return(document, callee)
    assert returned["status"] == "exact"
    assert returned["to"]["binding"] == "assigned"
    assert returned["to"]["targets"] == [assigned]
    assert returned["from"]["file"] == edge["to"]["file"]
    assert returned["call"] == edge["call"]
    # the second argument binds too, positionally or by its name or label
    limit = _argument(document, "limit", callee)
    assert limit["status"] == "exact" and limit["from"]["expression"] == "3"
    stats = document["coverage"]["by_language"][language]
    assert stats["argument_edges"]["exact"] >= 2 and stats["return_edges"]["exact"] >= 1
    # the CLI trace follows the argument into the callee and back out through its return
    path = trace(document, f"{caller_file}:{edge['call']['line']}")
    assert any([hop["kind"] for hop in item["hops"]][:2] == ["argument", "return"] for item in path["paths"]), path


@pytest.mark.parametrize("language", sorted(CASES))
def test_dispatch_control_is_an_unknown_with_candidates_not_an_edge(tmp_path, language):
    files, caller_file, name = CASES[language][6:]
    document = _export(tmp_path, files, language)
    record = _dispatch_unknown(document, caller_file, name)
    assert record["status"] == "unknown"
    assert record["language"] == language
    assert all(item["function"].rsplit(".", 1)[-1].rsplit("::", 1)[-1] == name for item in record["candidates"])
    assert document["coverage"]["by_language"][language]["unknown"]["ambiguous_dispatch"] >= 1


# ------------------------------------------------------------------------------------------------- binding rules


def _py(tmp_path: Path, call: str, signature: str) -> dict:
    return _export(tmp_path, {
        "app.py": f"from util import target\n\ndef handler(a, b, rest, opts):\n    value = {call}\n    return value\n",
        "util.py": f"def target({signature}):\n    return 1\n",
    }, "python")


def _bound(document: dict) -> dict[str, tuple[str, str]]:
    return {r["to"]["parameter"]: (r["status"], r["from"]["expression"]) for r in document["edges"] if r["kind"] == "argument"}


def _binding_unknown(document: dict) -> list[dict]:
    return [r for r in document["unknown"] if r["reason"] == "binding"]


def test_python_keyword_arguments_bind_by_name_not_position(tmp_path):
    document = _py(tmp_path, "target(y=a, x=b)", "x, y")
    assert _bound(document) == {"x": ("exact", "b"), "y": ("exact", "a")}
    assert {r["provenance"]["rule"] for r in document["edges"] if r["kind"] == "argument"} == {"keyword"}


def test_python_star_args_spread_is_unknown_not_a_positional_guess(tmp_path):
    document = _py(tmp_path, "target(*rest)", "x, y")
    assert _bound(document) == {}
    unknown = _binding_unknown(document)
    assert {r["to"]["parameter"] for r in unknown if "to" in r} == {"x", "y"}


def test_python_keyword_splat_leaves_named_parameters_unknown(tmp_path):
    document = _py(tmp_path, "target(a, **opts)", "x, y")
    assert _bound(document) == {"x": ("exact", "a")}
    assert {r["to"]["parameter"] for r in _binding_unknown(document) if "to" in r} == {"y"}


def test_python_default_parameter_is_not_an_edge_and_variadic_elements_are_marked(tmp_path):
    document = _py(tmp_path, "target(a, b, rest)", "x, *more, y=2")
    edges = [r for r in document["edges"] if r["kind"] == "argument"]
    assert {(r["to"]["parameter"], r["from"]["expression"], bool(r.get("element"))) for r in edges} == {
        ("x", "a", False), ("more", "b", True), ("more", "rest", True)}
    assert document["coverage"]["by_language"]["python"]["default_parameters"] == 1


def test_python_more_arguments_than_parameters_is_reported(tmp_path):
    document = _py(tmp_path, "target(a, b)", "x")
    assert _bound(document) == {"x": ("exact", "a")}
    assert any(r.get("from", {}).get("expression") == "b" and "more arguments" in r["detail"] for r in _binding_unknown(document))


def test_python_method_receiver_is_its_own_edge_and_inherits_the_call_edge_confidence(tmp_path):
    document = _export(tmp_path, {
        "app.py": "from box import Box\n\ndef handler(raw):\n    box = Box()\n    box.put(raw)\n",
        "box.py": "class Box:\n    def put(self, value):\n        self.value = value\n",
    }, "python")
    receiver = [r for r in document["edges"] if r["kind"] == "receiver"]
    assert [(r["from"]["expression"], r["to"]["parameter"]) for r in receiver] == [("box", "self")]
    # `box`'s type comes from its constructor, so the call edge is inferred and so is every binding across it
    assert receiver[0]["status"] == "inferred"
    assert _bound(document)["value"] == ("inferred", "raw")


def test_javascript_spread_argument_is_unknown(tmp_path):
    document = _export(tmp_path, {
        "app.js": 'const { target } = require("./util");\nfunction handler(args) {\n  return target(...args);\n}\n'
                  "module.exports = { handler };\n",
        "util.js": "function target(x, y) {\n  return x;\n}\nmodule.exports = { target };\n",
    }, "javascript")
    assert [r for r in document["edges"] if r["kind"] == "argument"] == []
    assert {r["to"]["parameter"] for r in _binding_unknown(document) if "to" in r} == {"x", "y"}
    returned = _return(document, "target")
    assert returned["to"]["binding"] == "returned"


def test_csharp_named_argument_binds_out_of_order(tmp_path):
    document = _export(tmp_path, {
        "Controller.cs": "class Controller {\n  public void Handler(string a, string b) {\n    Util.Pick(second: a, first: b);\n  }\n}\n",
        "Util.cs": "static class Util {\n  public static void Pick(string first, string second) { }\n}\n",
    }, "csharp")
    assert _bound(document) == {"first": ("exact", "b"), "second": ("exact", "a")}


def test_swift_label_mismatch_is_unknown(tmp_path):
    document = _export(tmp_path, {
        "Controller.swift": "struct Controller {\n  func handler(raw: String) {\n    Util.pick(other: raw)\n  }\n}\n",
        "Util.swift": "class Util {\n  static func pick(value: String) {}\n  static func pick2(other: String) {}\n}\n",
    }, "swift")
    assert [r for r in document["edges"] if r["kind"] == "argument"] == []


def test_go_variadic_spread_binds_the_whole_slice_and_multi_value_calls_are_unknown(tmp_path):
    document = _export(tmp_path, {
        "go.mod": "module example.test/app\n\ngo 1.21\n",
        "api.go": "package app\n\nfunc pair() (string, string) { return \"a\", \"b\" }\n\n"
                  "func join(first string, rest ...string) string { return first }\n\n"
                  "func two(a string, b string) string { return a }\n\n"
                  "func Handler(items []string) {\n\tjoin(\"x\", items...)\n\ttwo(pair())\n}\n",
    }, "go")
    edges = {(r["to"]["parameter"], r["from"]["expression"]) for r in document["edges"] if r["kind"] == "argument"
             and r["to"]["function"] == "join"}
    assert edges == {("first", '"x"'), ("rest", "items")}
    unknown = [r for r in _binding_unknown(document) if r.get("to", {}).get("function") == "two"]
    assert {r["to"]["parameter"] for r in unknown} == {"a", "b"}


def test_go_multi_value_return_maps_each_element_to_its_variable(tmp_path):
    document = _export(tmp_path, {
        "go.mod": "module example.test/app\n\ngo 1.21\n",
        "api.go": "package app\n\nfunc split(v string) (string, error) { return v, nil }\n\n"
                  "func Handler(raw string) string {\n\tvalue, err := split(raw)\n\t_ = err\n\treturn value\n}\n",
    }, "go")
    returns = sorted((r["from"]["expression"], tuple(r["to"]["targets"])) for r in document["edges"] if r["kind"] == "return")
    assert returns == [("nil", ("err",)), ("v", ("value",))]


def test_ruby_keyword_and_trailing_hash(tmp_path):
    document = _export(tmp_path, {
        "controller.rb": "class Controller\n  def handler(raw)\n    Util.pick(raw, mode: :fast)\n  end\nend\n",
        "util.rb": "class Util\n  def self.pick(value, options)\n    value\n  end\nend\n",
    }, "ruby")
    bound = {r["to"]["parameter"]: r for r in document["edges"] if r["kind"] == "argument"}
    assert bound["value"]["from"]["expression"] == "raw" and bound["value"]["status"] == "exact"
    assert bound["options"]["provenance"]["rule"] == "trailing_hash" and bound["options"].get("element") is True


def test_kotlin_trailing_lambda_binds_the_last_parameter(tmp_path):
    document = _export(tmp_path, {
        "Controller.kt": "class Controller {\n  fun handler(raw: String) {\n    Util.each(raw) { it.length }\n  }\n}\n",
        "Util.kt": "object Util {\n  fun each(value: String, block: (String) -> Int) {\n    block(value)\n  }\n}\n",
    }, "kotlin")
    bound = {r["to"]["parameter"]: r for r in document["edges"] if r["kind"] == "argument" and r["to"]["function"].endswith("each")}
    assert bound["value"]["from"]["expression"] == "raw"
    assert bound["block"]["provenance"]["rule"] == "trailing_lambda"


def test_php_named_arguments_bind_by_name(tmp_path):
    document = _export(tmp_path, {
        "Controller.php": "<?php\nclass Controller {\n  public function handler($a, $b) {\n"
                          "    Util::pick(second: $a, first: $b);\n  }\n}\n",
        "Util.php": "<?php\nclass Util {\n  public static function pick($first, $second) { }\n}\n",
    }, "php")
    assert _bound(document) == {"first": ("exact", "$b"), "second": ("exact", "$a")}


def test_filter_and_trace_follow_values_across_two_hops(tmp_path):
    repo = _write(tmp_path, {
        "app.py": "from util import wrap\n\ndef handler(raw):\n    out = wrap(raw)\n    return out\n",
        "util.py": "from db import run\n\ndef wrap(value):\n    return run(value)\n",
        "db.py": "def run(query):\n    return query\n",
    })
    document = export_dataflow_edges(repo, build_call_graph(repo, ["python"]), ["python"])
    assert {r["to"]["parameter"] for r in filter_records(document, "util.py", "exact", "argument")["edges"]} == {"value", "query"}
    result = trace(document, "app.py:4")
    kinds = [[hop["kind"] for hop in path["hops"]] for path in result["paths"]]
    assert ["argument", "argument", "return", "return"] in kinds, result
    with pytest.raises(ValueError):
        trace(document, "app.py")


def test_trace_reports_an_unknown_call_that_receives_the_carried_value(tmp_path):
    repo = _write(tmp_path, {
        "app.py": "from service import process\n\ndef handler(store, raw):\n    process(raw, store)\n",
        "service.py": "def process(value, store):\n    store.save(value)\n",
        "file_store.py": "class FileStore:\n    def save(self, value):\n        return value\n",
        "db_store.py": "class DbStore:\n    def save(self, value):\n        return value\n",
    })
    document = export_dataflow_edges(repo, build_call_graph(repo, ["python"]), ["python"])
    result = trace(document, "app.py:4")
    assert result["paths"]
    assert any(stop["unknown"]["reason"] == "ambiguous_dispatch" and
               stop["unknown"]["call"]["file"] == "service.py" for stop in result["stops"]), result


def test_cli_dataflow_edges_json_and_text(tmp_path):
    from aletheore.cli import app

    files, caller_file = CASES["python"][0], CASES["python"][1]
    repo = _write(tmp_path, files)
    runner = CliRunner()
    result = runner.invoke(app, ["dataflow-edges", "--path", str(repo), "--language", "python", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["schema"] == SCHEMA
    assert {r["to"]["parameter"] for r in payload["edges"] if r["kind"] == "argument"} >= {"text", "limit"}
    text = runner.invoke(app, ["dataflow-edges", "clean", "--path", str(repo), "-l", "python", "--kind", "return"])
    assert text.exit_code == 0, text.output
    assert "[exact] return" in text.output and "assigned value" in text.output
    follow = runner.invoke(app, ["dataflow-edges", "--path", str(repo), "-l", "python", "--from", f"{caller_file}:4"])
    assert follow.exit_code == 0, follow.output
    assert "data-flow path(s)" in follow.output
    bad = runner.invoke(app, ["dataflow-edges", "--path", str(repo), "--language", "cobol"])
    assert bad.exit_code == 2


# ------------------------------------------------------------------------------------- cases found on real projects


def _args_into(document: dict, function_suffix: str) -> dict[str, tuple[str, str]]:
    return {r["to"]["parameter"]: (r["status"], r["from"]["expression"]) for r in document["edges"]
            if r["kind"] == "argument" and function_suffix in r["to"]["function"]}


def test_java_call_inside_a_lambda_binds_to_the_inner_call_not_the_enclosing_one(tmp_path):
    document = _export(tmp_path, {
        "App.java": "import java.util.List;\nclass App {\n  void handler(List<String> items) {\n"
                    "    items.forEach(item -> Util.clean(item));\n  }\n}\n",
        "Util.java": "class Util {\n  static String clean(String text) { return text.trim(); }\n}\n",
    }, "java")
    assert _args_into(document, "clean") == {"text": ("exact", "item")}


def test_java_diamond_constructor_is_located(tmp_path):
    document = _export(tmp_path, {
        "App.java": "class App {\n  void handler(String raw) {\n    Box<String> box = new Box<>(raw);\n  }\n}\n",
        "Box.java": "class Box<T> {\n  T value;\n  Box(T value) { this.value = value; }\n}\n",
    }, "java")
    assert _args_into(document, "Box") == {"value": ("exact", "raw")}


def test_java_overload_is_picked_by_arity_and_trace_keeps_overloads_apart(tmp_path):
    document = _export(tmp_path, {
        "App.java": "class App {\n  void handler(String raw) {\n    String out = Util.pick(raw, 2);\n  }\n}\n",
        "Util.java": "class Util {\n  static String pick(String a) { return a; }\n"
                     "  static String pick(String b, int n) { return b; }\n}\n",
    }, "java")
    assert _args_into(document, "pick") == {"b": ("exact", "raw"), "n": ("exact", "2")}
    argument = _argument(document, "b", "pick")
    assert argument["to"]["line"] == 3
    returned = _return(document, "pick")
    assert returned["from"]["function_line"] == 3 and returned["from"]["expression"] == "b"
    result = trace(document, "App.java:3")
    assert result["paths"], result


def test_java_overloaded_caller_edges_are_split_by_the_overload_that_holds_them(tmp_path):
    document = _export(tmp_path, {
        "App.java": "class App {\n  void handler(String a) {\n    Util.one(a);\n  }\n"
                    "  void handler(String a, String b) {\n    Util.two(b);\n  }\n}\n",
        "Util.java": "class Util {\n  static void one(String x) { }\n  static void two(String y) { }\n}\n",
    }, "java")
    one, two = _argument(document, "x", "one"), _argument(document, "y", "two")
    assert (one["call"]["function_line"], one["from"]["expression"]) == (2, "a")
    assert (two["call"]["function_line"], two["from"]["expression"]) == (5, "b")


def test_void_callee_has_no_return_edge(tmp_path):
    document = _export(tmp_path, {
        "App.java": "class App {\n  void handler(String raw) {\n    Util.log(raw);\n  }\n}\n",
        "Util.java": "class Util {\n  static void log(String text) { System.out.println(text); }\n}\n",
    }, "java")
    assert _args_into(document, "log") == {"text": ("exact", "raw")}
    assert [r for r in document["edges"] if r["kind"] == "return"] == []


def test_csharp_params_array_and_positional_after_named_in_place(tmp_path):
    document = _export(tmp_path, {
        "Controller.cs": "class Controller {\n  public void Handler(string a, string b, string c) {\n"
                         "    Util.Join(first: a, b, c);\n  }\n}\n",
        "Util.cs": "static class Util {\n  public static string Join(string first, params string[] rest) { return first; }\n}\n",
    }, "csharp")
    edges = {(r["to"]["parameter"], r["from"]["expression"], bool(r.get("element"))) for r in document["edges"]
             if r["kind"] == "argument"}
    assert edges == {("first", "a", False), ("rest", "b", True), ("rest", "c", True)}


def test_kotlin_primary_constructor_with_no_body_gets_edges(tmp_path):
    document = _export(tmp_path, {
        "App.kt": "fun handler(raw: String) {\n  val box = Box(raw)\n}\n",
        "Box.kt": "class Box(val value: String, val size: Int = 1)\n",
    }, "kotlin")
    argument = _argument(document, "value", "Box.<init>")
    assert argument["from"]["expression"] == "raw" and argument["to"]["implicit_constructor"] == "kotlin_primary_constructor"
    assert [r for r in document["edges"] if r["kind"] == "return"] == []


def test_rust_tuple_struct_constructor_binds_by_position(tmp_path):
    document = _export(tmp_path, {
        "Cargo.toml": "[package]\nname = \"app\"\nversion = \"0.1.0\"\n",
        "src/lib.rs": "mod wrap;\nuse crate::wrap::Wrapper;\n\npub fn handler(raw: String) -> Wrapper {\n    Wrapper(raw)\n}\n",
        "src/wrap.rs": "pub struct Wrapper(pub String);\n",
    }, "rust")
    argument = _argument(document, "0", "Wrapper")
    assert argument["from"]["expression"] == "raw" and argument["to"]["implicit_constructor"]


def test_swift_memberwise_init_treats_an_optional_var_as_defaulted(tmp_path):
    document = _export(tmp_path, {
        "App.swift": "func handler(raw: String) {\n  let item = Item(name: raw)\n}\n",
        "Item.swift": "struct Item {\n  let name: String\n  var note: String?\n}\n",
    }, "swift")
    argument = _argument(document, "name", "Item.init")
    assert argument["from"]["expression"] == "raw" and argument["to"]["implicit_constructor"]
    assert _binding_unknown(document) == []


def test_swift_trailing_closure_fills_a_defaulted_last_parameter(tmp_path):
    document = _export(tmp_path, {
        "App.swift": "func handler(raw: String) {\n  Util.run(raw) { value in print(value) }\n}\n",
        "Util.swift": "enum Util {\n  static func run(_ value: String, done: ((String) -> Void)? = nil) {}\n}\n",
    }, "swift")
    bound = {r["to"]["parameter"]: r for r in document["edges"] if r["kind"] == "argument"}
    assert bound["value"]["from"]["expression"] == "raw"
    assert bound["done"]["provenance"]["rule"] == "trailing_lambda"


def test_swift_protocol_requirement_is_not_a_callee_body(tmp_path):
    document = _export(tmp_path, {
        "App.swift": "func handler(store: Store, raw: String) {\n  store.save(raw)\n}\n",
        "Store.swift": "protocol Store {\n  func save(_ value: String)\n}\n"
                       "struct Disk: Store {\n  func save(_ value: String) {}\n}\n"
                       "struct Memory: Store {\n  func save(_ value: String) {}\n}\n",
    }, "swift")
    record = _dispatch_unknown(document, "App.swift", "save")
    assert {c["function"] for c in record["candidates"]} == {"Disk.save", "Memory.save"}


def test_c_macro_call_is_not_bound_to_a_function(tmp_path):
    document = _export(tmp_path, {
        "app.c": "#include \"util.h\"\n#define CHECK(x) check_value(x, __LINE__)\n"
                 "void handler(int raw) {\n  CHECK(raw);\n}\n",
        "util.c": "#include \"util.h\"\nint check_value(int value, int line) { return value; }\n",
        "util.h": "int check_value(int value, int line);\n",
    }, "c")
    assert [r for r in document["edges"] if r["call"]["line"] == 4] == []
    unknown = [r for r in document["unknown"] if r["reason"] == "call_site_not_located" and r["call"]["line"] == 4]
    assert len(unknown) == 1 and "macro" in unknown[0]["detail"]


def test_cpp_header_with_templates_is_indexed_as_cpp(tmp_path):
    document = _export(tmp_path, {
        "app.cpp": "#include \"util.h\"\nint handler(int raw) {\n  int out = twice(raw);\n  return out;\n}\n",
        "util.h": "template <typename T>\nauto twice(T value) -> T {\n  return value * 2;\n}\n",
    }, "cpp")
    assert _args_into(document, "twice") == {"value": ("exact", "raw")}
    assert _return(document, "twice")["to"]["targets"] == ["out"]


def test_python_class_call_binds_to_init_after_self(tmp_path):
    document = _export(tmp_path, {
        "app.py": "from box import Box\n\ndef handler(raw):\n    box = Box(raw)\n    return box\n",
        "box.py": "class Box:\n    def __init__(self, value):\n        self.value = value\n",
    }, "python")
    assert _args_into(document, "__init__") == {"value": ("exact", "raw")}
    assert not [r for r in document["edges"] if r["kind"] == "receiver"]


def test_declared_at_accepts_a_holding_type_but_not_the_file_root(tmp_path):
    from types import SimpleNamespace

    from aletheore.static_analysis.graph_dataflow_edges import _declared_at, _parse

    path = tmp_path / "box.py"
    path.write_text("import os\n\nclass Box:\n    def put(self, value):\n        return value\n", encoding="utf-8")
    root, _source = _parse(path)
    method = next(node for node in _walk(root) if node.type == "function_definition")
    function = SimpleNamespace(node=method)
    assert _declared_at(function, 4) and _declared_at(function, 5)
    assert _declared_at(function, 3)  # the class line, which call graphs give a constructor
    assert not _declared_at(function, 1)  # the file root starts here, but it is not a type

    swift = tmp_path / "Done.swift"
    swift.write_text("import Foundation\n@available(macOS 10.15, *)\nfinal class Done {\n  init(count: Int) {}\n}\n",
                     encoding="utf-8")
    root, _source = _parse(swift)
    init = next(node for node in _walk(root) if node.type == "init_declaration")
    assert _declared_at(SimpleNamespace(node=init), 3)  # the name line after an attribute
    assert not _declared_at(SimpleNamespace(node=init), 1)


def _walk(node):
    yield node
    for child in node.children:
        yield from _walk(child)


def test_record_limit_counts_only_the_requested_languages(tmp_path):
    files = {
        "app.c": "#include \"util.h\"\nint handler(int raw) {\n  return clean(raw);\n}\n",
        "util.c": "int clean(int value) { return value; }\n",
        "util.h": "int clean(int value);\n",
        "big.cpp": "int twice(int v) { return v * 2; }\nint many(int a) {\n"
                   + "".join(f"  int x{i} = twice(a);\n" for i in range(20)) + "  return a;\n}\n",
    }
    repo = _write(tmp_path, files)
    graph = build_call_graph(repo, ["c", "cpp"])
    full = export_dataflow_edges(repo, graph, ["c"])
    wanted = len(full["edges"]) + len(full["unknown"])
    assert wanted and all(r["language"] == "c" for r in full["edges"] + full["unknown"])
    limited = export_dataflow_edges(repo, graph, ["c"], limit=wanted)
    assert limited["coverage"]["truncated"] is False
    assert limited["edges"] == full["edges"] and limited["unknown"] == full["unknown"]
    assert set(limited["coverage"]["by_language"]) <= {"c"}
