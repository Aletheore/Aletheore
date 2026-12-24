import re
from pathlib import Path

from aletheore.function_facts import store
from aletheore.function_facts.build import extract_repo
from aletheore.function_facts.model import Call, FunctionFacts
from aletheore.function_facts.render import render_function, render_pack
from aletheore.function_facts.retrieve import classify_question, rank

QUESTIONS = {
    "route": [
        "Which endpoint updates the current user?",
        "What HTTP method and URL does the login route use?",
        "Does the article delete route require authentication?",
        "Which handler serves GET /api/articles/feed?",
    ],
    "behavior": [
        "What happens when the username is already taken during update?",
        "What does update_current_user do when the email is taken?",
        "How does the login function decide to reject a password?",
        "What error is raised if the article is missing?",
    ],
    "data": [
        "Which fields does the Article model have?",
        "What columns does the users table store?",
        "What keys are in the profile response JSON?",
        "Which fields are required in the registration schema?",
    ],
    "impact": [
        "Who calls get_current_user_authorizer?",
        "What would break if I change create_access_token_for_user?",
        "Which functions depend on UsersRepository.update_user?",
        "What is affected if check_email_is_taken changes?",
    ],
    "navigation": [
        "Where is the JWT token created?",
        "Which file defines the settings class?",
        "Where is check_username_is_taken defined?",
        "Find the code that hashes passwords.",
    ],
    "cross": [
        "Which backend handler does the frontend call when saving settings?",
        "What does the web client send to the articles API and who serves it?",
        "Which service endpoint does the React app call on login?",
        "Which backend route receives the front-end favorite request?",
    ],
}


def test_classify_covers_each_kind():
    total = hits = 0
    for kind, qs in QUESTIONS.items():
        for q in qs:
            total += 1
            hits += classify_question(q) == kind
    assert total == 24 and hits / total >= 0.9, f"{hits}/{total}"


def _repo(tmp_path: Path) -> Path:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "users.py").write_text(
        '@router.put("/user")\n'
        "def update_current_user(body):\n"
        '    """Update the signed in user."""\n'
        "    if taken(body.username):\n"
        "        raise HTTPException(status_code=400, detail='taken')\n"
        "    return save_user(body)\n\n"
        "def taken(name):\n    return False\n\n"
        "def save_user(body):\n    return body\n"
    )
    (tmp_path / "app" / "articles.py").write_text(
        '@router.get("/articles/feed")\n'
        "def articles_feed():\n    return list_articles()\n\n"
        "def list_articles():\n    return []\n"
    )
    store.save(tmp_path, extract_repo(tmp_path))
    return tmp_path


def test_rank_puts_route_handler_first_for_route_question(tmp_path: Path):
    repo = _repo(tmp_path)
    top = rank("Which endpoint updates the user at PUT /user?", repo, k=3)
    assert top[0].function.qualified_name == "update_current_user"
    feed = rank("Which handler serves GET /articles/feed?", repo, k=3)
    assert feed[0].function.qualified_name == "articles_feed"


def test_render_states_what_is_not_shown():
    fn = FunctionFacts("a.py", "f", 1, 9, "def f()", calls=(Call(2, "g", "", "a.py", "g", "resolved"),),
                       flags=("truncated", "unresolved_calls"), omitted=(("calls", 7),))
    text = render_function(fn)
    assert "…(7 more calls not shown)" in text and "could not be resolved" in text


def test_render_is_deterministic(tmp_path: Path):
    repo = _repo(tmp_path)
    q = "What happens when the username is taken in update_current_user?"
    assert render_pack(q, repo) == render_pack(q, repo)


def test_pack_respects_budget(tmp_path: Path):
    repo = _repo(tmp_path)
    pack = render_pack("What does update_current_user do?", repo, budget_tokens=120)
    assert len(pack) <= 120 * 4 + 200 and "update_current_user" in pack


def test_pack_content_for_behavior_question(tmp_path: Path):
    pack = render_pack("What happens when the username is taken in update_current_user?", _repo(tmp_path))
    assert "HTTPException [status 400]" in pack and "if taken(body.username)" in pack
    assert "save_user" in pack


def test_render_uses_no_third_party_engine_names(tmp_path: Path):
    pack = render_pack("Who calls save_user?", _repo(tmp_path))
    assert not re.search(r"bearer|semgrep|trivy|bandit|codeql|gitleaks|osv", pack, re.I)


def test_clause_guards_render_without_if():
    from aletheore.function_facts.model import Guard

    fn = FunctionFacts("a.ts", "h", 1, 5, "function h()", guards=(Guard(2, "catch (error)", "next(error);", 3), Guard(4, "x == 0", "return 1", 4)))
    text = render_function(fn)
    assert "L2 catch (error) -> next(error);" in text and "L4 if x == 0 -> return 1" in text


def test_empty_index_says_so(tmp_path: Path):
    assert "not indexed yet" in render_pack("anything", tmp_path)


def test_pack_includes_the_handler_of_a_thrown_exception(tmp_path: Path):
    """The function that turns an exception into a response is not the one that throws it; the pack must carry both."""
    (tmp_path / "svc.py").write_text(
        "class OrderRejected(Exception):\n    pass\n\n\n"
        "def place_order(cart):\n    if not cart:\n        raise OrderRejected('empty cart')\n    return cart\n"
    )
    (tmp_path / "errors.py").write_text(
        "def zz_finish(exc):\n    if isinstance(exc, OrderRejected):\n        return Response(status=422)\n    return Response(status=500)\n"
    )
    (tmp_path / "other.py").write_text("".join(f"def place_order_{i}(cart):\n    return cart\n\n\n" for i in range(12)))
    store.save(tmp_path, extract_repo(tmp_path))
    pack = render_pack("What happens when place_order is given an empty cart?", tmp_path)
    assert "handles OrderRejected thrown above" in pack
    assert "422" in pack


def test_loose_page_scripts_are_not_an_answer(tmp_path, monkeypatch):
    from aletheore.call_edges import build_call_graph
    from aletheore.function_facts import scan
    from aletheore.function_facts.retrieve import rank
    from aletheore.function_facts.route_cards import _outside_functions
    from aletheore.function_facts.store import load
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "a.erb").write_text("<script>\n" + "\n".join(f"payment_step({i});" for i in range(300)) + "\nfunction payment() { charge(); }\n</script>\n")
    assert scan.refresh(repo, build_call_graph(repo)) is not None
    assert "<script>" not in {c.function.qualified_name for c in rank("how does the payment step work", repo)}
    assert [_outside_functions(fn) for fn in load(repo)[0].functions if fn.qualified_name == "<script>"] == [True]


def test_render_tiny_and_zero_budgets_never_use_negative_slices():
    from aletheore.function_facts.model import FieldFacts, TypeFacts
    from aletheore.function_facts.render import render_type

    fn = FunctionFacts(
        "app/service.py",
        "very_long_service_function_name",
        1,
        80,
        "def very_long_service_function_name(alpha, beta, gamma):",
        calls=tuple(Call(i, f"helper_{i}", "x", "app/service.py", f"helper_{i}", "resolved") for i in range(10, 30)),
    )
    for budget in (0, 10, 30, 80):
        out = render_function(fn, budget_chars=budget)
        assert len(out) <= budget

    tf = TypeFacts(
        "app/models.py",
        "OrderRecord",
        "class",
        1,
        fields=tuple(FieldFacts(f"field_{i}", "str", (), None, i) for i in range(2, 20)),
        end_line=40,
    )
    for budget in (0, 15, 42, 90):
        out = render_type(tf, budget_chars=budget)
        assert len(out) <= budget
