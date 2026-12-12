"""Cases raised in review of the runtime-error PR. Each one passes on the code as merged; they stay so a change
that reintroduces one is caught."""

import json

from aletheore.runtime_resolve import _defines
from aletheore.runtime_trace import _decode_escaped_line, parse_stack_trace

PY_TRACE = 'Traceback (most recent call last):\n  File "/a/b.py", line 3, in f\n    x\nValueError: bad'


def _frames(text):
    result = parse_stack_trace(text)
    assert result is not None
    return [(f["file"], f["line"], f.get("function")) for f in result["frames"]]


def test_escaped_trace_between_real_lines_is_read():
    text = "ERROR boom\n" + json.dumps({"msg": PY_TRACE}) + "\nnext line"
    assert _frames(text) == [("/a/b.py", 3, "f")]


def test_escaped_backslash_before_n_stays_a_backslash():
    assert _decode_escaped_line(r'a\\nb \"q\" bad"x') == 'a\\nb "q" bad"x'


def test_json_log_picks_the_stack_not_the_longest_string():
    text = json.dumps({"message": "line1\n" + "long " * 200, "stack": PY_TRACE})
    assert _frames(text) == [("/a/b.py", 3, "f")]


def test_pytest_frame_with_a_windows_drive():
    text = "C:\\proj\\test_x.py:12: in test_x\n    foo()\nE   ValueError: x\n"
    assert _frames(text) == [("C:\\proj\\test_x.py", 12, "test_x")]


def test_node_frames_with_parentheses_in_the_path_and_without_a_column():
    assert _frames("Error: x\n    at f (/tmp/foo (1)/app.js:10:5)\n") == [("/tmp/foo (1)/app.js", 10, "f")]
    frames = _frames("Error: x\n    at f (/tmp/app.js:10)\n    at /tmp/b.js:3\n")
    assert ("/tmp/app.js", 10, "f") in frames and ("/tmp/b.js", 3, None) in frames


def test_defines_reads_declarations_and_not_mentions():
    assert _defines("foo", ["  void foo(int x);"])
    assert _defines("foo", ["  abstract void foo(int x);"])
    assert _defines("foo", ["  foo(): void;"])
    assert _defines("handler", ["  const handler = async (x) => {}"])
    assert not _defines("foo", ["  foo(1);"])
    assert not _defines("foo", ["  // calls foo(x) here"])
    assert not _defines("foo", ['  s = "foo(x)"'])
