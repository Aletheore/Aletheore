from aletheore.runtime_trace import parse_stack_trace

PYTHON_TRACE = """Traceback (most recent call last):
  File "/usr/lib/python3.12/site-packages/flask/app.py", line 1473, in wsgi_app
    response = self.full_dispatch_request()
  File "/srv/app/handler.py", line 42, in handle
    return 1 / 0
ZeroDivisionError: division by zero
"""

NODE_TRACE = """TypeError: Cannot read properties of undefined (reading 'id')
    at getUser (/srv/app/routes/users.js:17:23)
    at Layer.handle [as handle_request] (/srv/app/node_modules/express/lib/router/layer.js:95:5)
    at /srv/app/server.js:9:3
"""

JAVA_TRACE = """java.lang.NullPointerException: user is null
\tat com.example.UserService.load(UserService.java:58)
\tat com.example.Api.get(Api.java:21)
\tat java.base/java.lang.Thread.run(Thread.java:1583)
"""

KOTLIN_TRACE = """Exception in thread "main" java.lang.IllegalStateException: x
\tat com.a.MainKt.run$lambda-0(Main.kt:5)
\tat com.a.MainKt.main(Main.kt:9)
"""

GO_TRACE = """panic: runtime error: index out of range [3] with length 3

goroutine 1 [running]:
main.lookup(...)
\t/srv/app/main.go:31 +0x1d
main.main()
\t/srv/app/main.go:12 +0x25
"""


def test_python_traceback():
    result = parse_stack_trace(PYTHON_TRACE)

    assert result["exception_type"] == "ZeroDivisionError"
    assert result["exception_value"] == "division by zero"
    innermost = result["frames"][-1]
    assert (innermost["file"], innermost["line"], innermost["function"]) == ("/srv/app/handler.py", 42, "handle")
    assert innermost["in_app"] is True


def test_node_stack():
    result = parse_stack_trace(NODE_TRACE)

    assert result["exception_type"] == "TypeError"
    innermost = result["frames"][-1]
    assert innermost["file"] == "/srv/app/routes/users.js"
    assert innermost["line"] == 17
    assert innermost["function"] == "getUser"


def test_java_stack():
    result = parse_stack_trace(JAVA_TRACE)

    assert result["exception_type"] == "java.lang.NullPointerException"
    assert result["exception_value"] == "user is null"
    innermost = result["frames"][-1]
    assert (innermost["file"], innermost["line"]) == ("UserService.java", 58)
    assert innermost["function"] == "com.example.UserService.load"


def test_kotlin_lambda_with_a_hyphen_is_kept():
    result = parse_stack_trace(KOTLIN_TRACE)

    assert len(result["frames"]) == 2
    innermost = result["frames"][-1]
    assert (innermost["file"], innermost["line"]) == ("Main.kt", 5)
    assert innermost["function"] == "com.a.MainKt.run$lambda-0"
    assert result["frames"][0]["function"] == "com.a.MainKt.main"


def test_go_panic():
    result = parse_stack_trace(GO_TRACE)

    assert result["exception_type"] == "panic"
    assert "index out of range" in result["exception_value"]
    innermost = result["frames"][-1]
    assert innermost["file"] == "/srv/app/main.go"
    assert innermost["line"] == 31
    assert innermost["function"] == "main.lookup"


def test_rust_backtrace_pairs_functions_with_locations():
    text = """thread 'main' panicked at src/main.rs:10:5:
index out of bounds
stack backtrace:
   1: app::run::h1a2b3c4d
             at ./src/main.rs:10:5
   2: app::main
             at ./src/main.rs:4:3
"""

    assert parse_stack_trace(text) == {
        "exception_type": "Error",
        "exception_value": "",
        "frames": [
            {"file": "./src/main.rs", "line": 4, "function": "app::main", "in_app": True},
            {"file": "./src/main.rs", "line": 10, "function": "app::run", "in_app": True},
        ],
    }


def test_rust_backtrace_keeps_identifier_continuation_characters():
    text = "   1: app::x\u0301\n    at ./src/main.rs:1:2\n"

    assert parse_stack_trace(text)["frames"][0]["function"] == "app::x\u0301"


def test_rust_backtrace_strips_hashes_only_from_legacy_symbols():
    text = """   1: app[1]::hdeadbeef
    at ./src/main.rs:3:1
   2: <[u8] as app::T>::run::h1a2b3c4d
    at ./src/main.rs:2:1
   3: <[abc] as app::T>::run::h1a2b3c4d
    at ./src/main.rs:1:1
"""

    assert [f["function"] for f in parse_stack_trace(text)["frames"]] == [
        "<[abc] as app::T>::run",
        "<[u8] as app::T>::run",
        "app[1]::hdeadbeef",
    ]


def test_full_rust_backtrace_keeps_inline_trait_and_closure_names():
    text = """stack backtrace:
   1:     0x55d5c8a1b2c3 - <app::Foo as app::Bar>::run::h0123456789abcdef
                               at ./src/main.rs:10:5
                            app::main::{{closure}}
                               at ./src/main.rs:9:5
                            app[d28d9deb04fda6f8]::inlined
                               at ./src/main.rs:7:1
                            core::ops::function::FnOnce::call_once{{vtable.shim}}
                               at ./src/main.rs:8
                            enum2$<core::option::Option<i32> >::map
                               at ./src/main.rs:6:1
   2:     0x55d5c8a1b2c4 - app::no_location
                            app::inlined_into_it
                               at ./src/main.rs:5:1
   3:     0x55d5c8a1b2c5 - app::head
                               at ./src/main.rs:4:3
   4:     0x55d5c8a1b2c6 - app::hface::<dyn Fn() -> Vec<u8>, Output = i32>
                               at ./src/main.rs:3:2
   5:     0x55d5c8a1b2c7 - <unknown>
                               at ./src/main.rs:2:1
                            <fn(&str) .> ! as app::Q>::q
                               at ./src/main.rs:1:1
"""

    assert [(f["function"], f["line"]) for f in parse_stack_trace(text)["frames"]] == [
        ("<fn(&str) .> ! as app::Q>::q", 1),
        (None, 2),
        ("app::hface::<dyn Fn() -> Vec<u8>, Output = i32>", 3),
        ("app::head", 4),
        ("app::inlined_into_it", 5),
        ("enum2$<core::option::Option<i32> >::map", 6),
        ("core::ops::function::FnOnce::call_once{{vtable.shim}}", 8),
        ("app[d28d9deb04fda6f8]::inlined", 7),
        ("app::main::{{closure}}", 9),
        ("<app::Foo as app::Bar>::run", 10),
    ]


def test_rust_function_applies_only_to_the_next_bare_rust_location():
    text = ("   1: app::first\n\n    at ./src/main.rs:1:2\n"
            f"   2: app::second\n{'x' * 2_001}\n    at ./src/main.rs:2:3\n"
            "   3: app::third\n    at own_name (./src/main.rs:3:4)\n"
            "   4: app::fourth\n    unrelated text\n    at ./src/main.rs:4:5\n"
            "   5: failed to open config\n    at ./src/main.rs:5:6\n"
            "   6: io::Error while reading\n    at ./src/main.rs:6:7\n"
            '   7: app::login with token="secret"\n    at ./src/main.rs:7\n'
            "   8: token=secret\n    at ./src/main.rs:8\n"
            "   9: app::login< token=secret\n    at ./src/main.rs:9\n"
            "  10: app::login<token=secret>\n    at ./src/main.rs:10\n"
            "  11: app::login><\n    at ./src/main.rs:11\n")

    frames = parse_stack_trace(text)["frames"]
    assert [f["function"] for f in frames] == [None] * 8 + ["own_name", None, None]


def test_bare_node_frame_ignores_a_preceding_numbered_line():
    text = "TypeError: bad\n   1: app::run\n    at file.js:1:2\n"

    assert parse_stack_trace(text)["frames"] == [
        {"file": "file.js", "line": 1, "function": None, "in_app": True},
    ]


def test_no_frames_returns_none():
    assert parse_stack_trace("") is None
    assert parse_stack_trace("something went wrong, no details") is None


def test_third_party_frames_marked_not_in_app():
    result = parse_stack_trace(PYTHON_TRACE)
    by_file = {f["file"]: f["in_app"] for f in result["frames"]}

    assert by_file["/usr/lib/python3.12/site-packages/flask/app.py"] is False

    node = parse_stack_trace(NODE_TRACE)
    assert [f["in_app"] for f in node["frames"]] == [True, False, True]

    java = parse_stack_trace(JAVA_TRACE)
    assert java["frames"][0]["in_app"] is False  # java.base Thread.run, the outermost frame


def test_windows_path():
    text = 'Traceback (most recent call last):\n  File "C:\\proj\\app\\x.py", line 7, in run\nValueError: bad\n'
    result = parse_stack_trace(text)

    assert result["frames"][0]["file"] == "C:\\proj\\app\\x.py"
    assert result["frames"][0]["line"] == 7


def test_caps_frames_at_200():
    lines = ["Traceback (most recent call last):"]
    for i in range(500):
        lines.append(f'  File "/srv/app/m{i}.py", line {i + 1}, in f{i}')
    lines.append("RuntimeError: deep")
    result = parse_stack_trace("\n".join(lines))

    assert len(result["frames"]) == 200
    assert result["exception_type"] == "RuntimeError"


def test_huge_input_returns_promptly():
    result = parse_stack_trace("x" * 5_000_000)

    assert result is None


# ---- real traces: captured from programs that actually crashed (benchmarks/runtime-error) ----

import json
import random
import time
from pathlib import Path

import pytest

_TRACES = Path(__file__).parent / "data" / "runtime_traces"
_EXPECTED = json.loads((_TRACES / "expected.json").read_text(encoding="utf-8"))


def _matches(frame, truths):
    path = frame["file"].replace("\\", "/")

    def same_file(truth_file):
        # Java frames carry only the bare file name
        return path.endswith(truth_file) or ("/" not in path and truth_file.endswith("/" + path))

    return any(same_file(t["file"]) and frame["line"] == t["line"] for t in truths)


@pytest.mark.parametrize("scenario", sorted(_EXPECTED))
def test_real_trace_innermost_app_frame_is_the_marked_crash_line(scenario):
    expected = _EXPECTED[scenario]
    result = parse_stack_trace((_TRACES / f"{scenario}.txt").read_text(encoding="utf-8"))

    assert result is not None
    if expected["etype"]:
        assert result["exception_type"] == expected["etype"]
    app_frames = [f for f in result["frames"] if f["in_app"]]
    assert app_frames, "no app frames found"
    assert _matches(app_frames[-1], expected["truths"]), app_frames[-1]


@pytest.mark.parametrize("scenario", ["py-nested", "node-nested", "java-nested", "go-nested", "py-pytest-long"])
def test_real_trace_survives_log_prefixes_and_json_escaping(scenario):
    raw = (_TRACES / f"{scenario}.txt").read_text(encoding="utf-8")
    expected = _EXPECTED[scenario]
    prefixed = "\n".join("2026-12-11T10:00:01Z app[web.1]: " + line for line in raw.splitlines())
    escaped = json.dumps(raw)[1:-1]

    for text in (prefixed, escaped):
        result = parse_stack_trace(text)
        assert result is not None
        assert result["exception_type"] == expected["etype"]
        assert _matches([f for f in result["frames"] if f["in_app"]][-1], expected["truths"])


def test_python_exception_group_reports_the_group_not_a_sub_exception():
    result = parse_stack_trace((_TRACES / "py-exception-group.txt").read_text(encoding="utf-8"))

    assert result["exception_type"] == "ExceptionGroup"


def test_go_trace_with_several_goroutines_uses_the_running_one():
    text = (
        "panic: boom\n\ngoroutine 1 [chan receive]:\nmain.main()\n\t/srv/app/main.go:5 +0x1\n\n"
        "goroutine 7 [running]:\nmain.worker()\n\t/srv/app/main.go:12 +0x2\ncreated by main.main in goroutine 1\n\t/srv/app/main.go:6 +0x3\n"
    )
    result = parse_stack_trace(text)

    assert [(f["function"], f["line"]) for f in result["frames"]] == [("main.worker", 12)]


def test_a_real_log_line_is_not_mistaken_for_a_prefixed_trace():
    assert parse_stack_trace("2026-12-11T10:00:01Z INFO started\n2026-12-11T10:00:02Z INFO done\n") is None


def test_fuzz_never_raises_and_never_returns_a_half_filled_result():
    rng = random.Random(7)
    pieces = ['  File "', '", line ', "    at ", "(", ")", ":", "\t", "goroutine 1 [running]:", "panic: x", "Traceback",
              "\\n", "| ", "main.go:5", "x.js:1:2", "Foo.java:9", "E   Err: m", "é", "\x00", " " * 40, "9" * 400]
    for _ in range(400):
        text = "".join(rng.choice(pieces) + rng.choice(["", "\n", " ", "\r\n"]) for _ in range(rng.randint(0, 60)))
        result = parse_stack_trace(text)
        assert result is None or (result["frames"] and result["exception_type"])


def test_huge_inputs_stay_fast():
    started = time.time()
    parse_stack_trace("  File \"/a.py\", line 1, in f\n" * 200_000 + "ValueError: x\n")
    parse_stack_trace("\n".join(["main.f(0x1?, 0x2?)", "\t/srv/app/main.go:5 +0x1"] * 100_000))
    parse_stack_trace("(" * 1_900 + "x" * 100)
    blazor = "Microsoft.JSInterop.JSException: x\n    at " + "(0x1) " * 40_000 + "\n    at f (/a.js:1:2)\n   at A.B() in /a.cs:line 1\n"
    assert parse_stack_trace(blazor)["frames"][0]["file"] == "/a.cs"

    assert time.time() - started < 10


# ---- chained exceptions: the final exception is the trace, earlier ones are causes ----

def _innermost(entry):
    return [f for f in entry["frames"] if f["in_app"]][-1]


@pytest.mark.parametrize("scenario,outer,root", [
    ("py-chained", "RuntimeError", "ValueError"),
    ("java-caused-by", "java.lang.IllegalStateException", "java.lang.NumberFormatException"),
    ("node-cause", "Error", "SyntaxError"),
])
def test_chained_exceptions_split_the_final_exception_from_its_cause(scenario, outer, root):
    expected = _EXPECTED[scenario]
    by_marker = {t["function"]: t for t in expected["truths"]}
    result = parse_stack_trace((_TRACES / f"{scenario}.txt").read_text(encoding="utf-8"))

    assert result["exception_type"] == outer
    [cause] = result["causes"]
    assert cause["exception_type"] == root
    outer_truth, root_truth = expected["truths"][0], expected["truths"][1]
    assert _matches(_innermost(result), [outer_truth])
    assert _matches(_innermost(cause), [root_truth])
    assert by_marker  # both markers exist in the fixture expectations


def test_three_level_java_chain_lists_both_causes_nearest_first():
    result = parse_stack_trace((_TRACES / "java-three-level-cause.txt").read_text(encoding="utf-8"))

    assert [c["exception_type"] for c in result["causes"]] == ["java.lang.RuntimeException", "java.lang.IllegalArgumentException"]


def test_an_unchained_trace_has_no_causes_key():
    assert "causes" not in parse_stack_trace((_TRACES / "py-nested.txt").read_text(encoding="utf-8"))


# ---- Ruby and PHP (real traces captured from ruby 4.0 and php 8.5) ----

def test_ruby_block_frames_run_outermost_first_and_innermost_last():
    result = parse_stack_trace((_TRACES / "ruby-block.txt").read_text(encoding="utf-8"))

    assert result["exception_type"] == "IndexError"
    assert [f["function"] for f in result["frames"]] == ["<main>", "Object#run", "Array#each", "block in Object#run", "Object#explode"]
    assert result["frames"][-1]["line"] == 6


def test_ruby_cause_is_printed_after_the_exception_and_split_from_it():
    result = parse_stack_trace((_TRACES / "ruby-cause.txt").read_text(encoding="utf-8"))

    assert result["exception_type"] == "RuntimeError"
    [cause] = result["causes"]
    assert cause["exception_type"] == "ArgumentError"
    assert cause["frames"][-1]["function"] == "Kernel#Integer"


def test_php_report_printed_twice_is_read_once():
    result = parse_stack_trace((_TRACES / "php-class-method.txt").read_text(encoding="utf-8"))

    assert [(f["function"], f["line"]) for f in result["frames"]] == [(None, 8), ("Billing->charge", 3), ("Billing->apply", 5)]


def test_php_pairs_each_call_site_with_the_function_that_made_the_call():
    result = parse_stack_trace((_TRACES / "php-closure.txt").read_text(encoding="utf-8"))

    assert [(f["function"], f["line"]) for f in result["frames"]] == [(None, 7), ("run", 3), ("{closure:run():3}", 4)]  # [internal function] has no location


def test_php_next_exception_is_the_one_finally_thrown():
    result = parse_stack_trace((_TRACES / "php-previous.txt").read_text(encoding="utf-8"))

    assert result["exception_type"] == "RuntimeException"
    assert [c["exception_type"] for c in result["causes"]] == ["InvalidArgumentException"]


def test_php_vendor_frames_are_not_app_code():
    text = ("PHP Fatal error:  Uncaught Exception: x in /srv/app/src/a.php:3\nStack trace:\n"
            "#0 /srv/app/vendor/lib/b.php(9): a()\n#1 {main}\n  thrown in /srv/app/src/a.php on line 3\n")

    assert [f["in_app"] for f in parse_stack_trace(text)["frames"]] == [False, True]


# ---- review findings on the first push ----

def test_a_log_line_with_real_newlines_and_a_json_escaped_trace_is_read():
    text = 'INFO started\nERROR {"msg": "Traceback (most recent call last):\\n  File \\"/srv/a.py\\", line 3, in f\\nValueError: bad\\n"}\nINFO done\n'

    result = parse_stack_trace(text)

    assert result["frames"][0]["file"] == "/srv/a.py"
    assert result["exception_type"] == "ValueError"
    assert result["exception_value"] == "bad"  # no stray quote or brace from the JSON around it


def test_escaped_trace_keeps_its_own_quotes():
    text = 'ValueError: say \\"hi\\"\\n  File \\"/srv/a.py\\", line 3, in f'.replace("ValueError: say \\\"hi\\\"\\n  File", "Traceback (most recent call last):\\n  File") + '\\nValueError: say \\"hi\\"'

    assert parse_stack_trace(text)["exception_value"] == 'say "hi"'


def test_pytest_frames_with_a_windows_drive_letter_are_read():
    trace = "C:\\proj\\tests\\test_x.py:12: in test_x\n    assert f() == 1\nC:\\proj\\app\\calc.py:3: in f\n    return 1 / 0\nE   ZeroDivisionError: division by zero\n"

    frames = parse_stack_trace(trace)["frames"]

    assert [(f["file"], f["line"]) for f in frames] == [("C:\\proj\\tests\\test_x.py", 12), ("C:\\proj\\app\\calc.py", 3)]


def test_node_paths_with_parentheses_and_frames_without_a_column_are_read():
    trace = ("Error: x\n    at run (C:\\Program Files (x86)\\app\\main.js:10:5)\n    at /tmp/foo (1)/app.js:20:3\n"
             "    at legacy (/srv/old.js:7)\n    at Array.map (<anonymous>)\n")

    frames = parse_stack_trace(trace)["frames"]

    assert [(f["file"], f["line"]) for f in reversed(frames)] == [("C:\\Program Files (x86)\\app\\main.js", 10), ("/tmp/foo (1)/app.js", 20), ("/srv/old.js", 7)]


def test_an_escaped_backslash_before_n_is_not_turned_into_a_newline():
    # the quote is unescaped, so json.loads fails and the manual fallback decodes: \\n is a backslash and an n
    text = 'Traceback (most recent call last):\\n  File "C:\\\\new\\\\a.py", line 3, in f\\nValueError: say "hi"'

    frames = parse_stack_trace(text)["frames"]

    assert frames[0]["file"] == "C:\\new\\a.py"


def test_a_json_log_object_returns_the_stack_not_the_longest_string():
    import json as _json

    trace = 'Traceback (most recent call last):\n  File "/srv/a.py", line 3, in f\nValueError: bad\n'
    record = {"message": "a long explanation\nof what the job was doing\n" * 20, "context": {"stack": trace}}

    result = parse_stack_trace(_json.dumps(record))

    assert result["frames"][0]["file"] == "/srv/a.py"
    assert result["exception_type"] == "ValueError"


@pytest.mark.parametrize("stack", [
    "app/calc.py:2: in compute\n    return 1 / n\nE   ZeroDivisionError: x\n",                      # pytest short form
    "main.rb:6:in 'Object#step': boom (ArgumentError)\n\tfrom main.rb:2:in 'Object#run'\n",         # Ruby
])
def test_a_json_log_object_with_a_short_stack_in_these_formats_still_returns_the_stack(stack):
    import json as _json

    record = {"message": "a long explanation\nof what the job was doing\n" * 30, "stack": stack}

    result = parse_stack_trace(_json.dumps(record))

    assert result is not None and result["frames"][-1]["line"] in (2, 6)


def test_sentry_event_of_an_unexpected_shape_is_none_not_an_exception():
    from aletheore.runtime_events import parse_sentry_event

    for payload in ({"exception": "x"}, {"exception": {"values": [5]}}, {"exception": {"values": [{"stacktrace": []}]}},
                    {"exception": {"values": [{"stacktrace": {"frames": ["a"]}}]}}, {"request": 3}):
        assert parse_sentry_event(payload) is None


def test_node_file_localhost_uri_and_crlf_escaped_trace_decode_cleanly():
    node_trace = (
        "TypeError: boom\n"
        "    at run (file://localhost/srv/app/server.js:12:5)\n"
        "    at win (file://localhost/C:/srv/my%20app/index.js:4:2)\n"
    )
    parsed = parse_stack_trace(node_trace)
    assert [(f["file"], f["line"]) for f in parsed["frames"]] == [
        ("C:/srv/my app/index.js", 4),
        ("/srv/app/server.js", 12),
    ]

    crlf_escaped = (
        'Traceback (most recent call last):\\r\\n'
        '  File "C:\\\\app\\\\main.py", line 7, in handle\\r\\n'
        'ValueError: say "hi"\\r\\n'
    )
    py_parsed = parse_stack_trace(crlf_escaped)
    assert py_parsed["exception_type"] == "ValueError"
    assert py_parsed["exception_value"] == 'say "hi"'
    assert py_parsed["frames"] == [{"file": "C:\\app\\main.py", "line": 7, "function": "handle", "in_app": True}]


PYDANTIC_TRACE = '''Traceback (most recent call last):
  File "/app/main.py", line 12, in <module>
    User(**data)
  File "/app/.venv/lib/python3.12/site-packages/pydantic/main.py", line 214, in __init__
    validated_self = self.__pydantic_validator__.validate_python(data, self_instance=self)
pydantic_core._pydantic_core.ValidationError: 2 validation errors for User
name
  Field required [type=missing, input_value={}, input_type=dict]
address.city
  Field required [type=missing, input_value={}, input_type=dict]
'''


def test_python_message_lines_after_the_exception_are_not_the_exception():
    parsed = parse_stack_trace(PYDANTIC_TRACE)

    assert parsed["exception_type"] == "pydantic_core._pydantic_core.ValidationError"
    assert parsed["exception_value"] == "2 validation errors for User"


def test_python_message_lines_are_not_the_exception_in_a_chained_cause():
    parsed = parse_stack_trace(
        PYDANTIC_TRACE
        + "\nThe above exception was the direct cause of the following exception:\n\n"
        + 'Traceback (most recent call last):\n  File "/app/main.py", line 14, in <module>\n    raise RuntimeError("bad user")\n'
        + "RuntimeError: bad user\nhint: check the form\n"
    )

    assert (parsed["exception_type"], parsed["exception_value"]) == ("RuntimeError", "bad user")
    assert [c["exception_type"] for c in parsed["causes"]] == ["pydantic_core._pydantic_core.ValidationError"]


# ---- .NET (`Exception.ToString()`) ----

DOTNET_TRACE = """System.NullReferenceException: Object reference not set
   at App.Service.Run(String x) in /src/App/Service.cs:line 42
   at App.Program.Main() in /src/App/Program.cs:line 7
"""


def _dotnet(entry):
    return [(f["file"], f["line"], f["function"]) for f in entry["frames"]]


def test_dotnet_stack():
    result = parse_stack_trace(DOTNET_TRACE)

    assert (result["exception_type"], result["exception_value"]) == ("System.NullReferenceException", "Object reference not set")
    assert _dotnet(result) == [("/src/App/Program.cs", 7, "App.Program.Main"), ("/src/App/Service.cs", 42, "App.Service.Run")]
    assert "causes" not in result


def test_dotnet_windows_paths_with_spaces_and_parentheses():
    frames = parse_stack_trace(
        "System.Exception: x\r\n"
        "   at App.Service.Run(String x, List`1 y) in C:\\src\\Service.cs:line 42\r\n"
        "   at App.Net.Send() in C:\\src\\network\\tcp\\Net.cs:line 5\r\n"  # the \\n and \\t are not escapes
        "   at App.Nat.Run() in C:\\src\\nat home(test)\\Nat.cs:line 6\r\n"
        "   at App.Program.Main() in C:\\Program Files (x86)\\made in house\\Program.cs:line 7\r\n"
    )["frames"]

    assert [(f["file"], f["line"]) for f in frames] == [
        ("C:\\Program Files (x86)\\made in house\\Program.cs", 7), ("C:\\src\\nat home(test)\\Nat.cs", 6), ("C:\\src\\network\\tcp\\Net.cs", 5),
        ("C:\\src\\Service.cs", 42),
    ]


def test_dotnet_frames_without_a_location_are_skipped():
    result = parse_stack_trace(
        "Unhandled exception. System.FormatException: bad 'x'\n"
        "   at System.Number.ThrowFormatException[TChar](ReadOnlySpan`1 value)\n"
        "   at System.Int32.Parse(String s)\n"
        "   at App.Program.Main() in /src/App/Program.cs:line 7\n"
    )

    assert (result["exception_type"], result["exception_value"]) == ("System.FormatException", "bad 'x'")
    assert _dotnet(result) == [("/src/App/Program.cs", 7, "App.Program.Main")]
    assert parse_stack_trace("System.Exception: x\n   at System.Int32.Parse(String s)\n") is None


@pytest.mark.parametrize("opening", [
    "System.InvalidOperationException: outer\n ---> App.LoadException: middle\n ---> System.FormatException: inner\n",  # .NET
    "System.InvalidOperationException: outer ---> App.LoadException: middle ---> System.FormatException: inner\n",  # .NET Framework
])
def test_dotnet_inner_exceptions_are_causes_nearest_first(opening):
    result = parse_stack_trace(
        opening
        + "   at App.Num.Parse(String s) in /src/App/Num.cs:line 3\n"
        "   --- End of inner exception stack trace ---\n"
        "   at App.Loader.Load() in /src/App/Loader.cs:line 9\n"
        "   --- End of inner exception stack trace ---\n"
        "   at App.Service.Run() in /src/App/Service.cs:line 42\n"
        "--- End of stack trace from previous location ---\n"
        "   at App.Program.Main() in /src/App/Program.cs:line 7\n"
    )

    assert (result["exception_type"], result["exception_value"]) == ("System.InvalidOperationException", "outer")
    assert [f["line"] for f in result["frames"]] == [7, 42]
    assert [(c["exception_type"], c["exception_value"], [f["line"] for f in c["frames"]]) for c in result["causes"]] == [
        ("App.LoadException", "middle", [9]), ("System.FormatException", "inner", [3]),
    ]


def test_dotnet_aggregate_exception_lists_every_inner_exception():
    first = "System.FormatException: one\n   at App.A.Run() in /src/App/A.cs:line 1\n"
    result = parse_stack_trace(
        f"System.AggregateException: One or more errors occurred. (one) (two)\n ---> {first}"
        "   --- End of inner exception stack trace ---\n"
        "   at App.Program.Main() in /src/App/Program.cs:line 7\n"
        f" ---> (Inner Exception #0) {first.rstrip()}<---\n\n"  # .NET Framework repeats the first one
        " ---> (Inner Exception #1) System.TimeoutException: two\n   at App.B.Run() in /src/App/B.cs:line 2<---\n\n"
        f" ---> (Inner Exception #2) {first.rstrip()}<---\n"  # another failure at the same place
    )

    assert result["exception_type"] == "System.AggregateException"
    assert _dotnet(result) == [("/src/App/Program.cs", 7, "App.Program.Main")]
    assert [(c["exception_type"], [f["line"] for f in c["frames"]]) for c in result["causes"]] == [
        ("System.FormatException", [1]), ("System.TimeoutException", [2]), ("System.FormatException", [1]),
    ]


def test_dotnet_listed_exception_that_was_never_thrown_does_not_take_the_outer_frames():
    result = parse_stack_trace(
        "App.OuterException: outer\n ---> System.AggregateException: two\n ---> System.FormatException: one\n"
        "   at App.A.Run() in /src/A.cs:line 1\n   --- End of inner exception stack trace ---\n"
        " ---> (Inner Exception #1) App.WrapException: wrap\n ---> System.TimeoutException: slow\n"
        "   --- End of inner exception stack trace ---<---\n\n"
        "   --- End of inner exception stack trace ---\n   at App.Program.Main() in /src/Program.cs:line 7\n"
    )

    assert (result["exception_type"], _dotnet(result)) == ("App.OuterException", [("/src/Program.cs", 7, "App.Program.Main")])
    assert [(c["exception_type"], len(c["frames"])) for c in result["causes"]] == [
        ("System.AggregateException", 0), ("System.FormatException", 1), ("App.WrapException", 0), ("System.TimeoutException", 0),
    ]


@pytest.mark.parametrize("header,etype,value", [
    ("System.IO.FileNotFoundException: no 'C:\\new\\data.txt'", "System.IO.FileNotFoundException", "no 'C:\\new\\data.txt'"),
    ("Unhandled Exception: App.Oops: no suffix", "App.Oops", "no suffix"),
    ("OrderException: no namespace", "OrderException", "no namespace"),
    ("Npgsql.PostgresException (0x80004005): 42P01: no table", "Npgsql.PostgresException", "42P01: no table"),
    ("System.ServiceModel.FaultException`1[App.Fault]: refused", "System.ServiceModel.FaultException`1[App.Fault]", "refused"),
    ("App.QuietException", "App.QuietException", ""),
    ("App.BadInputException: 2 errors\nApp.Name: required\nApp.Age: too low", "App.BadInputException", "2 errors"),
    ("System.FormatException : as a test runner prints it", "System.FormatException", "as a test runner prints it"),
    ("[ERR] Request failed: System.Exception: boom", "System.Exception", "boom"),
    ("System.TimeoutException: retrying\nUnhandled exception. System.Exception: boom", "System.Exception", "boom"),
    ("[WRN] Retrying after System.TimeoutException: slow\nSystem.Exception: boom", "System.Exception", "boom"),
    ("System.Exception: " + "x" * 3_000, "System.Exception", "x" * 2_000),
    ("Microsoft.AspNetCore.Diagnostics.ExceptionHandlerMiddleware: Error: unhandled\nSystem.Exception: boom", "System.Exception", "boom"),
    # what Microsoft.Extensions.Logging prints before the exception
    ("App.Startup: Information: ready\nfail: App.Worker[13]\n      Request failed: 500\n      System.Exception: boom", "System.Exception", "boom"),
])
def test_dotnet_exception_headers(header, etype, value):
    result = parse_stack_trace(header + "\n   at App.Service.Run() in /src/App/Service.cs:line 42\n")

    assert (result["exception_type"], result["exception_value"]) == (etype, value)


@pytest.mark.parametrize("printed,function", [
    ("App.Service.<RunAsync>d__5`1.MoveNext", "App.Service.RunAsync"),
    ("App.Service.<Run\u093e>d__0.MoveNext", "App.Service.Run\u093e"),
    ("App.Service.<<Run\u0301>g__Local\u093e|0_0>d.MoveNext", "App.Service.<Run\u0301>g__Local\u093e|0_0"),
    ("App.Service.<>c.<<RunAsync>b__0_0>d.MoveNext", "App.Service.<>c.<RunAsync>b__0_0"),
    ("App.Service.<>c.<<-ctor>b__0_0>d.MoveNext", "App.Service.<>c.<.ctor>b__0_0"),
    ("App.Service.<App-IJob-RunAsync>d__5.MoveNext", "App.Service.App.IJob.RunAsync"),
    ("Program.<<Main>$>d__0.MoveNext", "Program.<Main>$"),
    ("Program.<<<Main>$>g__Load|0_0>d.MoveNext", "Program.<<Main>$>g__Load|0_0"),
    ("App.Service.Read()+MoveNext", "App.Service.Read"),
    ("App.Cursor.MoveNext", "App.Cursor.MoveNext"),
])
def test_dotnet_async_state_machine_is_named_after_its_method(printed, function):
    result = parse_stack_trace(f"System.Exception: x\n   at {printed}() in /src/App/Service.cs:line 42\n")

    assert result["frames"][0]["function"] == function


def test_dotnet_framework_code_is_not_app_code():
    result = parse_stack_trace(
        "System.Exception: x\n   at App.Service.Run() in /src/App/Service.cs:line 42\n"
        "   at Microsoft.AspNetCore.Routing.EndpointMiddleware.Invoke(HttpContext c) in /_/src/Http/EndpointMiddleware.cs:line 5\n"
        "   at Microsoft.Extensions.DependencyInjection.AppExtensions.AddApp(IServiceCollection s) in /src/App/AppExtensions.cs:line 9\n"
    )

    assert [f["in_app"] for f in result["frames"]] == [True, False, True]


@pytest.mark.parametrize("second", ["System.TimeoutException", "App.Oops"])
def test_dotnet_reads_the_first_of_two_traces(second):
    other = DOTNET_TRACE.replace("System.NullReferenceException", second).replace("line 42", "line 99")

    assert parse_stack_trace(DOTNET_TRACE + other) == parse_stack_trace(DOTNET_TRACE)


def test_dotnet_trace_without_locations_does_not_lend_its_exception_to_the_next_one():
    handled = "System.FormatException: bad\n   at System.Int32.Parse(String s)\n"

    assert parse_stack_trace(handled + DOTNET_TRACE) == parse_stack_trace(DOTNET_TRACE)


@pytest.mark.parametrize("inner_at,outer_at", [("in /src/App/Service.cs:line 42", ""), ("", "in /src/App/Service.cs:line 42")])
def test_dotnet_exception_without_a_located_frame_keeps_its_type(inner_at, outer_at):
    result = parse_stack_trace(
        f"App.LoadException: outer\n ---> System.FormatException: inner\n{'   at App.A.Run() ' + inner_at}".rstrip()
        + f"\n   --- End of inner exception stack trace ---\n{'   at App.B.Run() ' + outer_at}".rstrip()
    )

    assert (result["exception_type"], result["exception_value"]) == ("App.LoadException", "outer")
    [cause] = result["causes"]
    assert (cause["exception_type"], cause["exception_value"]) == ("System.FormatException", "inner")
    assert [len(result["frames"]), len(cause["frames"])] == ([0, 1] if inner_at else [1, 0])


def test_dotnet_test_output_with_two_failed_asserts_is_not_merged():
    failed = "  Error Message:\n   Assert.Equal() Failure\n  Stack Trace:\n     at App.T.{0}() in /src/T.cs:line {1}\n  Failed App.T.Next [1 ms]\n"

    assert _dotnet(parse_stack_trace(failed.format("A", 4) + failed.format("B", 9))) == [("/src/T.cs", 4, "App.T.A")]


def test_dotnet_exception_that_was_never_thrown_does_not_take_the_next_ones_frames():
    logged = "App.LoadException: outer\n ---> System.FormatException: inner\n   at App.A.Run() in /src/A.cs:line 1\n   --- End of inner exception stack trace ---\n"
    result = parse_stack_trace(logged + DOTNET_TRACE)

    assert (result["exception_type"], result["frames"]) == ("App.LoadException", [])
    assert _dotnet(result["causes"][0]) == [("/src/A.cs", 1, "App.A.Run")]


def test_dotnet_framework_inner_exception_without_a_message_is_a_cause():
    result = parse_stack_trace(
        "System.Exception: outer ---> App.EmptyException ---> System.Exception: inner\n   at App.A.Run() in /src/A.cs:line 1\n"
        "   --- End of inner exception stack trace ---\n   at App.B.Run() in /src/B.cs:line 2\n"
        "   --- End of inner exception stack trace ---\n   at App.C.Run() in /src/C.cs:line 3\n"
    )

    assert _dotnet(result) == [("/src/C.cs", 3, "App.C.Run")]
    assert [(c["exception_type"], [f["line"] for f in c["frames"]]) for c in result["causes"]] == [
        ("App.EmptyException", [2]), ("System.Exception", [1]),
    ]


@pytest.mark.parametrize("message", ["foo ---> App.SampleException (x ---> App.OtherException: bad): tail", "see <---", "a ---> b: c", "Previous error ---> System.TimeoutException: stale"])
def test_dotnet_message_with_arrows_does_not_break_the_reader(message):
    result = parse_stack_trace(f"System.Exception: {message}\n   at App.A.Run() in /src/A.cs:line 1\n")

    assert (result["exception_type"], result["exception_value"]) == ("System.Exception", message)
    assert _dotnet(result) == [("/src/A.cs", 1, "App.A.Run")]
    assert "causes" not in result


def test_dotnet_listed_exception_with_a_windows_path_is_kept():
    result = parse_stack_trace(
        "System.AggregateException: two\n ---> System.Exception: one\n   --- End of inner exception stack trace ---\n"
        " ---> (Inner Exception #1) System.Exception: two\n   at App.A.Run() in C:\\src\\network\\A.cs:line 4<---\n"
    )

    assert _dotnet(result["causes"][-1]) == [("C:\\src\\network\\A.cs", 4, "App.A.Run")]


def test_dotnet_message_that_mentions_the_first_inner_exception_is_not_a_repeat():
    result = parse_stack_trace(
        "System.Exception: outer\n ---> System.Exception: see (Inner Exception #0)\n   at App.A.Run() in /src/A.cs:line 1\n"
        "   --- End of inner exception stack trace ---\n   at App.B.Run() in /src/B.cs:line 2\n"
    )

    assert [_dotnet(c) for c in result["causes"]] == [[("/src/A.cs", 1, "App.A.Run")]]


def test_node_trace_before_a_dotnet_trace_is_still_read():
    node = "App.ValidationException: bad\n    at check (/srv/app/check.js:3:5)\n"

    assert parse_stack_trace(node + DOTNET_TRACE) == parse_stack_trace(node)
    assert parse_stack_trace(node + "Request failed: " + DOTNET_TRACE) == parse_stack_trace(node)
    assert parse_stack_trace(json.dumps({"stack": node, "downstream": DOTNET_TRACE})) == parse_stack_trace(node)


def test_escaped_python_trace_whose_message_ends_like_a_dotnet_frame_is_still_read():
    text = PYTHON_TRACE.replace("division by zero", "Invalid setting (empty) in config:line 42").strip()

    assert parse_stack_trace(json.dumps(text)[1:-1]) == parse_stack_trace(text)


def test_dotnet_frame_with_an_absurd_line_number_is_skipped():
    assert parse_stack_trace("System.Exception: x\n   at A.B() in /a.cs:line " + "9" * 4_500 + "\n") is None


def test_python_trace_that_quotes_a_dotnet_trace_is_still_read():
    trace = PYTHON_TRACE.replace("ZeroDivisionError: division by zero", "RuntimeError: worker failed: " + DOTNET_TRACE * 2)

    assert parse_stack_trace(trace)["frames"] == parse_stack_trace(PYTHON_TRACE)["frames"]
    blazor = "Microsoft.JSInterop.JSException: x is undefined\n" + PYTHON_TRACE + "   at A.B() in /src/A.cs:line 1\n"
    assert parse_stack_trace(blazor)["frames"] == parse_stack_trace(PYTHON_TRACE)["frames"]
    prefixed = "\n".join("2026-12-11T10:00:01Z app[web.1]: " + line for line in PYTHON_TRACE.splitlines())
    pytest_trace = "    # add up every line\n" * 20 + "    assert total() == 3\nE   AssertionError: no\n\ntests/test_api.py:9: AssertionError\n"
    for stack in (prefixed, pytest_trace):
        assert parse_stack_trace(json.dumps({"stack": stack, "downstream": DOTNET_TRACE}))["frames"] == parse_stack_trace(stack)["frames"]


@pytest.mark.parametrize("arrow", ["\n ---> ", " ---> "])
@pytest.mark.parametrize("log", ["", "Error: "])
def test_dotnet_inner_blazor_exception_keeps_the_dotnet_frames(log, arrow):
    result = parse_stack_trace(
        f"{log}System.InvalidOperationException: Could not load.{arrow}Microsoft.JSInterop.JSException: x is undefined\n"
        "TypeError: x is undefined\n    at run (http://localhost:5000/app.js:1:9)\n"
        "   at App.Index.Run() in /src/Index.razor.cs:line 12\n"
        "   --- End of inner exception stack trace ---\n"
        "   at App.Page.Load() in /src/Page.cs:line 7\n"
    )

    assert result["exception_type"] == "System.InvalidOperationException"
    assert [f["file"] for f in result["frames"]] == ["/src/Page.cs"]
    [cause] = result["causes"]
    assert (cause["exception_type"], cause["frames"][0]["line"]) == ("Microsoft.JSInterop.JSException", 12)


@pytest.mark.parametrize("name", ["Error", "TypeError", "Error [ERR_INTEROP]", "Uncaught (in promise) Error"])
@pytest.mark.parametrize("log", ["", "[ERR] "])
def test_node_message_that_mentions_blazor_keeps_its_javascript_stack(log, name):
    node = f"{log}{name}: Microsoft.JSInterop.JSException: boom\n    at foo (http://x/app.js:1:2)\n"

    assert parse_stack_trace(node + "   at App.Foo() in /src/Foo.cs:line 3\n") == parse_stack_trace(node)


@pytest.mark.parametrize("prefix", [
    "",
    "Unhandled exception. ",
    "Unhandled Exception: ",
    "[ERR] ",
    "Error in circuit abc: ",
    "Standard Error: ",
    "Error: Unhandled exception. ",
    "fail: Microsoft.AspNetCore.Components.Server.Circuits.RemoteRenderer[100]\n"
    "      Unhandled exception rendering component: x is undefined\n      ",
])
def test_dotnet_message_that_quotes_a_javascript_stack_does_not_hide_the_dotnet_frames(prefix):
    result = parse_stack_trace(
        f"{prefix}Microsoft.JSInterop.JSException: x is undefined\nTypeError: x is undefined\n    at http://localhost:5000/app.js:1:497\n    at run (http://localhost:5000/app.js:1:9)\n"
        "   at App.Index.Run() in C:\\src\\network\\Index.razor.cs:line 12\n"
    )

    assert result["exception_type"] == "Microsoft.JSInterop.JSException"
    assert _dotnet(result) == [("C:\\src\\network\\Index.razor.cs", 12, "App.Index.Run")]


def test_dotnet_trace_survives_log_prefixes_and_a_json_log_object():
    expected = parse_stack_trace(DOTNET_TRACE)
    prefixed = "\n".join("2026-12-11T10:00:01Z app[web.1]: " + line for line in DOTNET_TRACE.splitlines())
    windows = prefixed.replace("/src/App/Service.cs", "C:\\src\\network\\Service.cs")

    assert parse_stack_trace(prefixed) == expected
    assert parse_stack_trace(windows)["frames"][-1]["file"] == "C:\\src\\network\\Service.cs"
    assert parse_stack_trace(json.dumps(DOTNET_TRACE)) == expected
    assert parse_stack_trace(json.dumps({"message": "a long explanation\n" * 40, "exception": DOTNET_TRACE})) == expected


def test_dotnet_fuzz_never_raises_and_never_returns_a_trace_without_frames():
    rng = random.Random(7)
    pieces = ["System.Exception", "App.Oops: x", ": msg", " ---> ", "(Inner Exception #0) ", "(Inner Exception #1) ", "<---", " (0x8)",
              "`1[A]", "   at A.B() in /a.cs:line 1", "   at A.B()", "   --- End of inner exception stack trace ---", "\\n"]
    for _ in range(3_000):
        result = parse_stack_trace("".join(rng.choice(pieces) + rng.choice(["", "\n"]) for _ in range(rng.randint(1, 16))))
        assert result is None or (result["exception_type"] and any(e["frames"] for e in (result, *result.get("causes", []))))


def test_dotnet_huge_inputs_stay_fast():
    started = time.time()
    parse_stack_trace("   at A.B(String x) in /a.cs:line 1\n" * 10_000)
    parse_stack_trace("A.B: x\n" + " ---> A.C: y\n   at A.B() in /a.cs:line 1\n" * 5_000)
    for filler in (" ", "A.", "a", " ---> ", ":line 1", "at a() in ", "Exception"):
        parse_stack_trace(((filler * 2_000)[:1_990] + "!\n") * 200)
    causes = "".join(f" ---> (Inner Exception #{i}) A.B: x<---\n" for i in range(1, 15_000))
    parse_stack_trace(f"A.B: x\n   at A.B() in /a.cs:line 1\n{causes}")
    parse_stack_trace(f"A.B: x\n{causes}" + "text\n" * 15_000 + "   at A.B() in /a.cs:line 1\n")
    for filler in (" ---> App.Exception (", "App.Exception (", "A.Exception`1["):
        parse_stack_trace(filler * 20_000)

    assert time.time() - started < 10
