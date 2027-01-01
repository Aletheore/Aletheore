from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.spec import spec_for

PY = b'''
import x

@router.get("/user", status_code=200)
def get_user(user_id: int):
    """Fetch one user."""
    row = repo.find(user_id)
    audit.log("read", user_id)
    if row is None:
        raise HTTPException(status_code=403, detail="no")
    return {"user": row}


class Svc:
    def update(self, u):
        self.cache = u
        return self.repo.save(u)

    def outer(self):
        def inner():
            return helper()
        return inner()
'''

TS = b'''
router.post('/users', async (req, res) => {
  const u = await svc.create(req.body);
  res.status(201).json({ user: u });
});

export function plain(a: number) {
  return a + 1;
}

class Ctl {
  list() { return db.all(); }
}
'''


def _fns(src: bytes, path: str):
    spec = spec_for(path)
    assert spec is not None
    ff = extract_file(path, src, spec)
    return ff, {f.qualified_name: f for f in ff.functions}


def test_python_calls_in_source_order_with_lines():
    _, fns = _fns(PY, "m.py")
    g = fns["get_user"]
    assert [c.callee_text for c in g.calls[:3]] == ["repo.find", "audit.log", "HTTPException"]
    assert g.calls[0].line == 7 and g.calls[1].line == 8
    assert g.docstring == "Fetch one user."
    assert g.signature.startswith("def get_user(user_id: int)")


def test_python_decorator_args_kept():
    _, fns = _fns(PY, "m.py")
    assert fns["get_user"].decorators == ('@router.get("/user", status_code=200)',)


def test_python_raise_http_exception_carries_status_code():
    _, fns = _fns(PY, "m.py")
    r = fns["get_user"].raises[0]
    assert (r.exc_type, r.status, r.line) == ("HTTPException", "403", 10)


def test_python_returns_and_field_writes():
    _, fns = _fns(PY, "m.py")
    assert fns["get_user"].returns[0].text == '{"user": row}'
    assert [(a.target, a.mode) for a in fns["Svc.update"].fields] == [("self.cache", "write"), ("self.repo", "read")]


def test_nested_functions_get_their_own_entries():
    _, fns = _fns(PY, "m.py")
    assert "Svc.outer.inner" in fns and "Svc.outer" in fns
    assert [c.callee_text for c in fns["Svc.outer.inner"].calls] == ["helper"]
    assert [c.callee_text for c in fns["Svc.outer"].calls] == ["inner"]


def test_ts_inline_express_handler_named_from_route():
    _, fns = _fns(TS, "r.ts")
    assert "router.post('/users')" in fns
    assert "plain" in fns and "Ctl.list" in fns


def test_ts_res_status_json_is_a_return_with_status():
    _, fns = _fns(TS, "r.ts")
    h = fns["router.post('/users')"]
    assert [(r.status, r.line) for r in h.returns] == [("201", 4)]
    assert "svc.create" in [c.callee_text for c in h.calls]


def test_parse_error_file_is_partial_but_keeps_intact_functions():
    src = b"def ok():\n    return helper()\n\ndef broken(:\n    pass\n"
    ff, fns = _fns(src, "bad.py")
    assert ff.partial is True
    assert "ok" in fns and [c.callee_text for c in fns["ok"].calls] == ["helper"]


def test_crlf_and_non_utf8_keep_line_numbers():
    src = b"def a():\r\n    x = 'caf\xe9'\r\n    return go()\r\n"
    _, fns = _fns(src, "w.py")
    assert fns["a"].calls[0].line == 3


def test_caps_set_truncated_flag():
    body = "\n".join(f"    f{i}()" for i in range(200))
    _, fns = _fns(f"def big():\n{body}\n".encode(), "big.py")
    assert len(fns["big"].calls) == 160 and "truncated" in fns["big"].flags and dict(fns["big"].omitted)["calls"] == 40


def test_a_long_function_is_stored_whole_enough_for_the_card_to_pick_the_matching_call():
    from aletheore.function_facts.render import render_function

    body = "\n".join(f"    step{i}()" for i in range(100)) + "\n    load_secret_key()\n"
    _, fns = _fns(f"def big():\n{body}".encode(), "big.py")
    plain = render_function(fns["big"], 20000)
    asked = render_function(fns["big"], 20000, "where is the secret key loaded")
    assert "load_secret_key" not in plain and "load_secret_key" in asked
    assert plain.count("step") == 40 and asked.count("step") == 39        # the card still shows 40 calls and counts the rest
    assert "more calls not shown" in asked


def test_unknown_suffix_has_no_spec():
    assert spec_for("README.md") is None


def test_python_raise_message_from_keyword_argument():
    _, fns = _fns(b"def f():\n    raise HTTPException(status_code=400, detail=strings.TAKEN)\n    raise ValueError(message='bad')\n", "m.py")
    assert [r.message for r in fns["f"].raises] == ["strings.TAKEN", "bad"]
