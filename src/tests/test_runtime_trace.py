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
