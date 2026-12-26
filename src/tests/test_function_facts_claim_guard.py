from pathlib import Path

from aletheore.function_facts import store
from aletheore.function_facts.build import extract_repo
from aletheore.function_facts.claim_guard import check_answer


def _repo(tmp_path: Path) -> Path:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "users.py").write_text(
        "def update_current_user(body):\n"
        "    if not body:\n"
        "        raise HTTPException(status_code=401)\n"
        "    out = json.dumps(body)\n"
        "    return JSONResponse(out, status_code=200)\n"
    )
    (tmp_path / "app" / "repo.py").write_text("def save_user(b):\n    return b\n")
    store.save(tmp_path, extract_repo(tmp_path))
    return tmp_path


def _kinds(answer: str, repo: Path) -> list[str]:
    return [v.kind for v in check_answer(answer, repo)]


def test_cited_file_that_does_not_exist_is_flagged(tmp_path: Path):
    v = check_answer("The check happens at app/nope.py:3 before saving.", _repo(tmp_path))
    assert [(x.kind, x.text) for x in v] == [("missing_file", "app/nope.py:3")]


def test_cited_line_past_end_of_file_is_flagged(tmp_path: Path):
    assert _kinds("See app/users.py:99 for the guard.", _repo(tmp_path)) == ["bad_line"]
    assert _kinds("See app/users.py:2-3 for the guard.", tmp_path) == []


def test_named_function_absent_from_index_is_flagged(tmp_path: Path):
    repo = _repo(tmp_path)
    v = check_answer("It calls `ghost_helper()` and then `save_user()`; it also uses `json.dumps()`.", repo)
    assert [(x.kind, x.text) for x in v] == [("unknown_symbol", "ghost_helper()")]


def test_status_code_claim_not_present_in_function_facts_is_flagged(tmp_path: Path):
    repo = _repo(tmp_path)
    v = check_answer("`update_current_user` returns status 404 when the body is empty.", repo)
    assert [x.kind for x in v] == ["unsupported_status"] and "404" in v[0].detail and "401" in v[0].detail


def test_clean_answer_has_no_violations(tmp_path: Path):
    repo = _repo(tmp_path)
    answer = ("`update_current_user` (app/users.py:1-5) raises 401 when the body is empty and responds with status 200 "
              "otherwise, then calls `save_user()`.")
    assert check_answer(answer, repo) == []


def test_not_shown_statements_are_never_flagged(tmp_path: Path):
    repo = _repo(tmp_path)
    answer = "The 404 case for `update_current_user` is not shown in the facts, so I cannot tell; see app/ghost.py:1 is not checked."
    assert check_answer(answer, repo) == []


def test_no_index_means_no_symbol_or_status_judgements(tmp_path: Path):
    (tmp_path / "a.py").write_text("x = 1\n")
    assert _kinds("`whatever()` returns status 500; see a.py:1 and b.py:1.", tmp_path) == ["missing_file"]


def test_a_citation_past_the_last_line_of_a_newline_terminated_file_is_flagged(tmp_path: Path):
    # users.py has five lines and ends with a newline: the newline closes line 5, it does not open a line 6.
    repo = _repo(tmp_path)
    assert _kinds("See app/users.py:6 for the guard.", repo) == ["bad_line"]
    assert _kinds("See app/users.py:5 for the guard.", repo) == []


def test_duplicate_mention_in_sentence_still_checks_status_and_scopes_callee_file(tmp_path):
    (tmp_path / "svc").mkdir()
    (tmp_path / "svc" / "auth_a.py").write_text(
        "def check():\n    raise HTTPException(status_code=400)\n", encoding="utf-8"
    )
    (tmp_path / "svc" / "auth_b.py").write_text(
        "def check():\n    raise HTTPException(status_code=422)\n", encoding="utf-8"
    )
    (tmp_path / "svc" / "handler.py").write_text(
        "from svc.auth_a import check\n\n"
        "def handle():\n"
        "    check()\n"
        "    return JSONResponse({}, status_code=200)\n",
        encoding="utf-8",
    )
    store.save(tmp_path, extract_repo(tmp_path))

    # Same function named twice in one sentence must still trigger status check.
    v_dup = check_answer("`handle` validates input; `handle` returns status 404 on error.", tmp_path)
    assert [x.kind for x in v_dup] == ["unsupported_status"]

    # `handle()` calls svc/auth_a.py::check (400), NOT svc/auth_b.py::check (422).
    v_callee = check_answer("`handle()` raises status 422 when validation fails.", tmp_path)
    assert [x.kind for x in v_callee] == ["unsupported_status"]


def test_unreadable_resolved_file_reports_missing_file_instead_of_crashing(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    real_read_bytes = Path.read_bytes

    def deny(self, *args, **kwargs):
        if self.name == "users.py":
            raise PermissionError("locked")
        return real_read_bytes(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", deny)
    v = check_answer("See app/users.py:1 for details.", repo)
    assert [(x.kind, x.text) for x in v] == [("missing_file", "app/users.py:1")]
