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
