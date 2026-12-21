from pathlib import Path

from aletheore.call_edges import build_call_graph
from aletheore.function_facts import scan, store
from aletheore.function_facts.build import extract_repo

HEADER = '''#pragma once
#define FMT_CONSTEXPR constexpr
#define FMT_BEGIN_NAMESPACE namespace fmt { inline namespace v11 {
#define FMT_END_NAMESPACE } }
FMT_BEGIN_NAMESPACE

template <typename Char>
FMT_CONSTEXPR auto is_name_start(Char c) -> bool {
  return ('a' <= c && c <= 'z') || c == '_';
}

template <typename Char>
FMT_CONSTEXPR auto parse_arg_id(const Char* begin, const Char* end) -> const Char* {
  if (begin == end) throw_format_error("invalid format string");
  if (is_name_start(*begin)) return begin;
  return begin + 1;
}

FMT_END_NAMESPACE
'''


def _names(files, path):
    return {fn.qualified_name for f in files if f.file == path for fn in f.functions}


def test_header_in_a_cpp_repository_is_read_as_cpp(tmp_path: Path):
    (tmp_path / "include").mkdir()
    (tmp_path / "include" / "base.h").write_text(HEADER, encoding="utf-8", newline="\n")
    (tmp_path / "src.cc").write_text('#include "include/base.h"\nint main() { return 0; }\n')
    got = extract_repo(tmp_path)
    assert {"is_name_start", "parse_arg_id"} <= {n.split(".")[-1] for n in _names(got, "include/base.h")}
    (base,) = [f for f in got if f.file == "include/base.h"]
    fn = [x for x in base.functions if x.qualified_name.endswith("parse_arg_id")][0]
    assert [c.callee_text for c in fn.calls] == ["throw_format_error", "is_name_start"]
    assert [g.condition for g in fn.guards] == ["begin == end", "is_name_start(*begin)"]      # throw_format_error(...) is a throwing helper: an exit


def test_header_in_a_c_only_repository_stays_c(tmp_path: Path):
    (tmp_path / "util.h").write_text("static inline int twice(int x) { return x * 2; }\n")
    (tmp_path / "main.c").write_text('#include "util.h"\nint main(void) { return twice(2); }\n')
    got = extract_repo(tmp_path)
    assert "twice" in _names(got, "util.h")
    assert [f.language for f in got if f.file == "util.h"] == ["c"]


def test_scan_reads_the_same_functions(tmp_path: Path):
    (tmp_path / "include").mkdir()
    (tmp_path / "include" / "base.h").write_text(HEADER, encoding="utf-8", newline="\n")
    (tmp_path / "src.cc").write_text('#include "include/base.h"\nint main() { return 0; }\n')
    scan.refresh(tmp_path, build_call_graph(tmp_path))
    names = {n.split(".")[-1] for n in _names(store.load(tmp_path), "include/base.h")}
    assert {"is_name_start", "parse_arg_id"} <= names


def test_a_throw_macro_keeps_the_message_it_was_given(tmp_path: Path):
    (tmp_path / "chrono.h").write_text(
        '#define FMT_THROW(x) throw x\nstruct checker {\n  void unsupported() { FMT_THROW(format_error("no date")); }\n};\n')
    (tmp_path / "use.cc").write_text('#include "chrono.h"\nint main() { return 0; }\n')
    fn = [x for f in extract_repo(tmp_path) if f.file == "chrono.h" for x in f.functions if x.qualified_name.endswith("unsupported")][0]
    assert any("no date" in (r.message or "") or "no date" in r.exc_type for r in fn.raises)


def test_conditional_block_inside_a_function_does_not_lose_it(tmp_path: Path):
    (tmp_path / "a.c").write_text(
        "int f(int x) {\n  int y =\n#ifdef FAST\n    x * 2 :\n#endif\n    x;\n  if (y < 0) return -1;\n  return y;\n}\n"
        "int g(void) { return 1; }\n"
    )
    names = _names(extract_repo(tmp_path), "a.c")
    assert {"f", "g"} <= names


def test_crlf_header_keeps_functions_behind_decoration_macros(tmp_path: Path):
    (tmp_path / "include").mkdir()
    (tmp_path / "include" / "base.h").write_bytes(HEADER.replace("\n", "\r\n").encode())
    (tmp_path / "src.cc").write_bytes(b'#include "include/base.h"\r\nint main() { return 0; }\r\n')
    names = {n.split(".")[-1] for n in _names(extract_repo(tmp_path), "include/base.h")}
    assert {"is_name_start", "parse_arg_id"} <= names
