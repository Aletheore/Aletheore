import pytest

from aletheore.runtime_resolve import resolve_frames


def _evidence():
    def module(path, functions):
        return {
            "path": path,
            "symbols": {
                "functions": [{"name": n, "start_line": s, "end_line": e} for n, s, e in functions],
                "classes": [],
            },
        }

    return {
        "repository": {
            "modules": [
                module("pkg/handler.py", [("handle", 40, 50), ("helper", 60, 70)]),
                module("pkg/views.py", [("show", 1, 10)]),
                module("pkg/legacy_views.py", [("old", 1, 10)]),
                module("a/util.py", [("one", 1, 10)]),
                module("b/util.py", [("two", 1, 10)]),
            ]
        }
    }


def _frame(file, line, function=None, in_app=True):
    return {"file": file, "line": line, "function": function, "in_app": in_app}


def test_exact_suffix_match_gets_innermost_function():
    [result] = resolve_frames(_evidence(), [_frame("/srv/app/pkg/handler.py", 42, "handle")])

    assert result["kind"] == "symbol"
    assert result["file"] == "pkg/handler.py"
    assert result["symbol"] == "handle"
    assert result["line"] == 42
    assert result["confidence"] == "exact"


def test_line_outside_any_symbol_is_inferred():
    [result] = resolve_frames(_evidence(), [_frame("/srv/app/pkg/handler.py", 55)])

    assert result["file"] == "pkg/handler.py"
    assert result["symbol"] is None
    assert result["confidence"] == "inferred"


def test_ambiguous_basename_is_weak():
    [result] = resolve_frames(_evidence(), [_frame("util.py", 3)])

    assert result["confidence"] == "weak"
    assert result["file"] is None
    assert "a/util.py" in result["suggestion"] and "b/util.py" in result["suggestion"]


def test_longer_suffix_breaks_the_tie():
    [result] = resolve_frames(_evidence(), [_frame("/srv/app/b/util.py", 3)])

    assert result["file"] == "b/util.py"
    assert result["symbol"] == "two"
    assert result["confidence"] == "exact"


def test_windows_path_matches():
    [result] = resolve_frames(_evidence(), [_frame("C:\\proj\\pkg\\handler.py", 42)])

    assert result["file"] == "pkg/handler.py"
    assert result["symbol"] == "handle"


def test_not_in_app_frame_unavailable():
    [result] = resolve_frames(_evidence(), [_frame("/x/site-packages/pkg/handler.py", 42, in_app=False)])

    assert result["confidence"] == "unavailable"
    assert result["file"] is None


def test_unknown_file_unavailable():
    [result] = resolve_frames(_evidence(), [_frame("/srv/app/nope.py", 1)])

    assert result["confidence"] == "unavailable"


def test_views_py_does_not_match_legacy_views_py():
    [result] = resolve_frames(_evidence(), [_frame("views.py", 3)])

    assert result["file"] == "pkg/views.py"
    assert result["confidence"] == "exact"


def test_empty_frames_and_empty_evidence():
    assert resolve_frames(_evidence(), []) == []
    [result] = resolve_frames({}, [_frame("a.py", 1)])
    assert result["confidence"] == "unavailable"


def test_resolve_runtime_error_from_text():
    from aletheore.runtime_resolve import resolve_runtime_error

    text = 'Traceback (most recent call last):\n  File "/srv/app/pkg/handler.py", line 42, in handle\nValueError: bad input\n'
    result = resolve_runtime_error(_evidence(), text)

    assert result["exception_type"] == "ValueError"
    assert result["exception_value"] == "bad input"
    [entry] = result["frames"]
    assert entry["frame"]["line"] == 42
    assert entry["resolution"]["symbol"] == "handle"
    assert entry["resolution"]["confidence"] == "exact"


def test_resolve_runtime_error_none_when_no_frames():
    from aletheore.runtime_resolve import resolve_runtime_error

    assert resolve_runtime_error(_evidence(), "no trace here") is None


def test_dotnet_method_that_moved_is_found_by_name_and_a_constructor_keeps_its_line():
    from aletheore.runtime_resolve import resolve_runtime_error

    module = {"path": "src/App/Service.cs", "symbols": {
        "functions": [{"name": "Service", "start_line": 7, "end_line": 11}, {"name": "Run", "start_line": 20, "end_line": 24}],
        "classes": [{"name": "Service", "start_line": 3, "end_line": 25}],
    }}
    text = (
        "System.Exception: x\n   at App.Service.Run(String x) in C:\\build\\src\\App\\Service.cs:line 9\n"
        "   at App.Service..ctor(Int32 n) in C:\\build\\src\\App\\Service.cs:line 8\n"
    )

    result = resolve_runtime_error({"repository": {"modules": [module]}}, text)

    assert [(e["resolution"]["symbol"], e["resolution"]["line"], e["resolution"]["confidence"]) for e in result["frames"]] == [
        ("Service", 8, "exact"), ("Run", 20, "inferred"),
    ]


def test_dotnet_method_name_that_disagrees_with_the_line_is_weak_unless_the_compiler_made_it(tmp_path):
    from aletheore.runtime_resolve import resolve_runtime_error

    source = ["class Service", "{", "    public string Name", "    {", "        get { return _x.Name; }", "    }", "    void Stop()", "    {", "    }", "}"]
    (tmp_path / "Service.cs").write_text("\n".join(source), encoding="utf-8")
    module = {"path": "Service.cs", "symbols": {
        "functions": [{"name": "Stop", "start_line": 7, "end_line": 9}], "classes": [{"name": "Service", "start_line": 1, "end_line": 10}],
    }}
    evidence = {"repo_path": str(tmp_path), "repository": {"modules": [module]}}
    text = (
        "System.Exception: x\n   at Service.get_Name() in /b/Service.cs:line 5\n   at Service.Gone() in /b/Service.cs:line 8\n"
        "   at Service.<>c.<Gone>b__0_0() in /b/Service.cs:line 8\n"
        "   at Service.<>c.<<Gone>b__1_0>d.MoveNext() in /b/Service.cs:line 8\n   at Service.MoveNext() in /b/Service.cs:line 8\n"
        "   at Service.LambdaHandler() in /b/Service.cs:line 8\n"
    )

    named_lambda, move_next, in_async_lambda, in_lambda, gone, getter = [e["resolution"] for e in resolve_runtime_error(evidence, text)["frames"]]

    for changed in (gone, in_lambda, in_async_lambda, move_next, named_lambda):
        assert (changed["confidence"], changed["symbol"]) == ("weak", None)
    assert (getter["confidence"], getter["line"], getter["suggestion"]) == ("inferred", 5, None)


@pytest.mark.parametrize(("function", "line", "expected"), [
    ("App.Service.get_Value", 21, (None, "weak")),
    ("App.Service.op_Addition", 21, (None, "weak")),
    ("App.Service.Finalize", 21, (None, "weak")),
    ("App.Service..ctor", 21, (None, "weak")),
    ("App.Service.<Run>g__Local|0_1", 21, (None, "weak")),
    ("App.Service.<>c.<.ctor>b__0_0", 21, (None, "weak")),
    ("App.Service.<get_Value>b__1_0", 21, (None, "weak")),
    ("App.Service.<.ctor>g__Local|0_0", 21, (None, "weak")),
    ("App.Service.<Run>g__Local|0_0[T]", 21, (None, "weak")),
    ("App.Service.<App.IJob.Run>b__0_0", 21, (None, "weak")),
    ("Program.<Main>$", 21, (None, "weak")),
    ("Program.<<Main>$>g__Local|0_0", 21, (None, "weak")),
    ("Program.<>c.<<Main>$>b__0_0", 21, (None, "weak")),
    ("Program.<<Main>$>g__Stop|0_0", 21, (None, "weak")),
    ("Program.<Main>$", 15, (None, "inferred")),
    ("App.Service.<App.IJob.Stop>b__0_0", 21, ("Stop", "exact")),
    ("App.Service..ctor", 8, ("Service", "exact")),
    ("App.Service`1.<>c__DisplayClass0_0.<.ctor>b__0", 8, ("Service", "exact")),
    ("App.Outer+Service`1..cctor", 8, ("Service", "exact")),
    ("App.Service.<Stop>g__Local|0_1", 21, ("Stop", "exact")),
    ("App.Service.get_Value", 15, (None, "inferred")),
    ("App.Service.get_total", 31, ("get_total", "exact")),
])
def test_dotnet_name_that_is_not_checked_is_never_exact_in_another_function(function, line, expected):
    module = {"path": "Service.cs", "symbols": {"classes": [{"name": "Service", "start_line": 3, "end_line": 25}], "functions": [
        {"name": "Service", "start_line": 7, "end_line": 11}, {"name": "Stop", "start_line": 20, "end_line": 24},
        {"name": "get_total", "start_line": 30, "end_line": 32},
    ]}}

    [result] = resolve_frames({"repository": {"modules": [module]}}, [_frame("/b/Service.cs", line, function)])

    assert (result["symbol"], result["confidence"], result["line"]) == (*expected, line)


def test_dotnet_library_frame_is_resolved_when_the_scanned_repository_is_that_library():
    module = {"path": "src/Extensions.cs", "symbols": {"classes": [], "functions": [{"name": "AddJobs", "start_line": 3, "end_line": 9}]}}
    evidence = {"repository": {"modules": [module]}}
    function = "Microsoft.Extensions.DependencyInjection.Extensions.AddJobs"

    [ours, other] = resolve_frames(evidence, [
        {**_frame(path, 5, function), "in_app": False} for path in ("/_/src/Extensions.cs", "/_/lib/src/Extensions.cs")
    ])

    assert (ours["symbol"], ours["confidence"], other["confidence"]) == ("AddJobs", "exact", "unavailable")

    module["path"] = "site-packages/jobs.py"
    [python] = resolve_frames(evidence, [{**_frame("/_/site-packages/jobs.py", 5, "AddJobs"), "in_app": False}])
    assert python["confidence"] == "unavailable"


def test_dotnet_repository_root_path_resolves_to_the_file_at_the_root():
    functions = [{"name": "AddJobs", "start_line": 3, "end_line": 9}]
    modules = [{"path": path, "symbols": {"classes": [], "functions": functions}} for path in ("src/Extensions.cs", "tools/_/src/Extensions.cs")]

    results = resolve_frames({"repository": {"modules": modules}}, [
        {**_frame("/_/src/Extensions.cs", 5, "Lib.Extensions.AddJobs"), "in_app": in_app} for in_app in (False, True)
    ])

    assert [(r["file"], r["confidence"]) for r in results] == [("src/Extensions.cs", "exact")] * 2


def test_csharp_verbatim_method_name_matches_the_name_in_the_trace():
    module = {"path": "Service.cs", "symbols": {"classes": [], "functions": [
        {"name": "@Run", "start_line": 1, "end_line": 5}, {"name": "Stop", "start_line": 6, "end_line": 9},
    ]}}
    frames = [_frame("/b/Service.cs", line, "App.Service.Run") for line in (2, 7)]

    same, moved = resolve_frames({"repository": {"modules": [module]}}, frames)

    assert (same["symbol"], same["confidence"], same["suggestion"]) == ("@Run", "exact", None)
    assert (moved["symbol"], moved["line"], moved["confidence"]) == ("@Run", 1, "inferred")


def test_csharp_unicode_escaped_method_name_matches_the_name_in_the_trace(tmp_path):
    from aletheore.scanner.graph import build_module_graph

    for spelling in (r"\u0052un", r"\U00000052un", r"R\u200Dun"):
        (tmp_path / "Service.cs").write_text(f"class Service {{\n    void {spelling}() {{}}\n}}\n")
        modules, _, _ = build_module_graph(tmp_path)
        evidence = {"repository": {"modules": modules}}

        [result] = resolve_frames(evidence, [_frame("/b/Service.cs", 2, "App.Service.Run")])

        assert (result["confidence"], result["symbol"], result["suggestion"]) == ("exact", spelling, None)


def test_csharp_escaped_accessor_like_and_non_ascii_method_names(tmp_path):
    from aletheore.scanner.graph import build_module_graph

    (tmp_path / "Service.cs").write_text(
        "class Service {\n    void Other() {}\n    void \\u00C9cho() {}\n    void \\u0067et_value() {}\n    void Run\\u093E() {}\n    void Run\\u037A() {}\n}\n"
    )
    modules, _, _ = build_module_graph(tmp_path)
    evidence = {"repository": {"modules": modules}}

    [moved, accessor_like, combining, letter] = resolve_frames(evidence, [
        _frame("/b/Service.cs", 2, "App.Service.\u00c9cho"), _frame("/b/Service.cs", 4, "App.Service.get_value"),
        _frame("/b/Service.cs", 2, "App.Service.Run\u093e"), _frame("/b/Service.cs", 2, "App.Service.Run\u037a"),
    ])

    assert (moved["symbol"], moved["line"], moved["confidence"]) == (r"\u00C9cho", 3, "inferred")
    assert (accessor_like["symbol"], accessor_like["confidence"], accessor_like["suggestion"]) == (r"\u0067et_value", "exact", None)
    assert (combining["symbol"], combining["line"], combining["confidence"]) == (r"Run\u093E", 5, "inferred")
    assert (letter["symbol"], letter["line"], letter["confidence"]) == (r"Run\u037A", 6, "inferred")


def test_csharp_accessor_with_a_combining_mark_is_not_relocated_to_a_method_of_that_name(tmp_path):
    from aletheore.scanner.graph import build_module_graph

    (tmp_path / "Service.cs").write_text(
        "class A {\n    int Run\\u093E { get { return 1; } }\n}\nclass B {\n    void get_Run\\u093E() {}\n}\n"
    )
    modules, _, _ = build_module_graph(tmp_path)

    [result] = resolve_frames({"repository": {"modules": modules}}, [_frame("/b/Service.cs", 2, "A.get_Run\u093e")])

    assert (result["line"], result["suggestion"]) == (2, None)


@pytest.mark.parametrize("function,expected", [
    ("App.Service.<Run>g__Local\u093e|0_0", (None, 2, "weak")),
    ("App.Service.<Run\u093e>g__Local|0_0", (None, 2, "weak")),
    ("App.Service.<>c.<App.IJob\u0301.Run\u093e>b__0_0", ("Run\u093e", 10, "inferred")),
])
def test_csharp_generated_name_with_a_combining_mark_disagrees_with_the_line(function, expected):
    module = {"path": "Service.cs", "symbols": {"classes": [], "functions": [
        {"name": "Other", "start_line": 1, "end_line": 5}, {"name": "Run\u093e", "start_line": 10, "end_line": 12},
    ]}}

    [result] = resolve_frames({"repository": {"modules": [module]}}, [_frame("/b/Service.cs", 2, function)])

    assert (result["symbol"], result["line"], result["confidence"]) == expected


def test_node_function_named_like_a_csharp_lambda_is_not_relocated():
    module = {"path": "app.js", "symbols": {"classes": [], "functions": [
        {"name": "Other", "start_line": 1, "end_line": 5}, {"name": "Run", "start_line": 10, "end_line": 12},
    ]}}

    [result] = resolve_frames({"repository": {"modules": [module]}}, [_frame("/srv/app.js", 2, "Service.<Run>b__0_0")])

    assert (result["symbol"], result["line"], result["suggestion"]) == ("Other", 2, None)
