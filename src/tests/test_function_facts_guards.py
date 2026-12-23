from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.spec import spec_for


def _fns(src: str, path: str):
    ff = extract_file(path, src.encode(), spec_for(path))
    return {f.qualified_name: f for f in ff.functions}


def test_if_guard_with_early_return_is_a_guard():
    fns = _fns(
        "def show(user):\n    if not user:\n        raise HTTPException(status_code=404)\n    return user\n",
        "a.py",
    )
    g = fns["show"].guards
    assert len(g) == 1
    assert (g[0].condition, g[0].action, g[0].line, g[0].action_line) == (
        "not user", "raise HTTPException(status_code=404)", 2, 3,
    )


def test_guard_chain_keeps_order():
    src = (
        "def f(a, b):\n"
        "    if a is None:\n        return None\n"
        "    if b > 3:\n        raise ValueError('big')\n"
        "    elif b < 0:\n        return -1\n"
        "    return a\n"
    )
    g = _fns(src, "a.py")["f"].guards
    assert [x.condition for x in g] == ["a is None", "b > 3", "b < 0"]
    assert [x.action for x in g] == ["return None", "raise ValueError('big')", "return -1"]


def test_branch_without_exit_is_not_a_guard():
    src = "def f(a):\n    if a:\n        log(a)\n    return 1\n"
    assert _fns(src, "a.py")["f"].guards == ()


def test_try_except_maps_caught_type_to_action():
    src = (
        "def f():\n    try:\n        work()\n"
        "    except KeyError:\n        return None\n"
        "    except (ValueError, TypeError) as e:\n        raise HTTPException(status_code=400)\n"
    )
    g = _fns(src, "a.py")["f"].guards
    assert [x.condition for x in g] == ["except KeyError", "except (ValueError, TypeError) as e"]
    assert g[1].action == "raise HTTPException(status_code=400)"


def test_ts_early_return_guard():
    src = (
        "function show(req, res) {\n"
        "  if (!req.user) { return res.status(401).json({ e: 1 }); }\n"
        "  if (req.id === 0) throw new Error('zero');\n"
        "  return 1;\n}\n"
    )
    g = _fns(src, "a.ts")["show"].guards
    assert [x.condition for x in g] == ["!req.user", "req.id === 0"]
    assert g[0].action.startswith("return res.status(401)") and g[1].action == "throw new Error('zero');"


def test_ts_catch_clause_is_a_guard():
    src = "async function f() {\n  try { await go(); } catch (err) { return res.status(500).send('x'); }\n}\n"
    g = _fns(src, "a.ts")["f"].guards
    assert g[0].condition == "catch (err)" and "500" in g[0].action


def test_condition_text_is_capped_with_marker():
    long = " and ".join(f"cond{i}" for i in range(80))
    src = f"def f(x):\n    if {long}:\n        return 1\n"
    c = _fns(src, "a.py")["f"].guards[0].condition
    assert len(c) == 160 and c.endswith("…")
