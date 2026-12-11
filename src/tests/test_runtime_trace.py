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
