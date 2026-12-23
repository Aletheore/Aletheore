from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.spec import spec_for


def _fns(src: str, path: str):
    ff = extract_file(path, src.encode(), spec_for(path))
    return {f.qualified_name: f for f in ff.functions}


GO = '''package main

func (r *Repo) Save(w http.ResponseWriter, x int) error {
	if err := r.db.Exec(x); err != nil {
		return err
	}
	if x == 0 {
		http.Error(w, "bad", 400)
		return nil
	}
	c.JSON(200, x)
	return nil
}
'''


def test_go_err_check_is_a_guard():
    f = _fns(GO, "a.go")["Repo.Save"]
    assert (f.guards[0].condition, f.guards[0].action) == ("err != nil", "return err")
    assert f.calls[0].callee_text == "r.db.Exec"


def test_go_http_error_and_json_status():
    f = _fns(GO, "a.go")["Repo.Save"]
    assert [(r.line, r.status) for r in f.returns if r.status] == [(8, "400"), (11, "200")]
    assert f.guards[1].action == 'http.Error(w, "bad", 400)'


RUST = '''impl Repo {
    pub fn save(&self, x: i32) -> Result<i32, Error> {
        let v = self.db.get(x)?;
        match v {
            Some(a) => a,
            None => return Err(Error::NotFound),
        };
        if x == 0 { return HttpResponse::BadRequest().finish(); }
        self.count = 1;
        Ok(v)
    }
}
'''


def test_rust_question_mark_is_a_propagation_guard():
    f = _fns(RUST, "a.rs")["Repo.save"]
    assert f.guards[0].condition == "self.db.get(x)" and "?" in f.guards[0].action


def test_rust_match_arms_with_err_returns():
    f = _fns(RUST, "a.rs")["Repo.save"]
    arm = [g for g in f.guards if g.condition.startswith("match")]
    assert [(g.condition, g.action) for g in arm] == [("match v: None", "return Err(Error::NotFound)")]


def test_rust_http_response_status():
    f = _fns(RUST, "a.rs")["Repo.save"]
    assert [r.status for r in f.returns] == [None, "400", None]   # the match arm's return, the explicit return, the tail `Ok(v)`
    assert f.returns[-1].text == "Ok(v)"
    assert ("self.count", "write") in [(a.target, a.mode) for a in f.fields]


C = '''static int update(struct api *a, int id) {
    if (id < 0) return -1;
    if (!a) { exit(2); }
    a->count = 1;
    return save(a, id);
}
'''


def test_c_negative_return_and_exit_are_guards():
    f = _fns(C, "a.c")["update"]
    assert [(g.condition, g.action) for g in f.guards] == [("id < 0", "return -1;"), ("!a", "exit(2);")]
    assert f.raises[0].exc_type == "exit(2)"


CPP = '''int Api::update(int id) {
    if (id < 0) throw std::runtime_error("bad");
    try { work(); } catch (const std::exception& e) { return -1; }
    this->count = 1;
    return repo.save(id);
}
'''


def test_cpp_throw_and_catch():
    f = _fns(CPP, "a.cpp")["Api.update"]
    assert (f.raises[0].exc_type, f.raises[0].message) == ("std::runtime_error", "bad")
    assert [g.condition for g in f.guards] == ["id < 0", "catch (const std::exception& e)"]
    assert ("this->count", "write") in [(a.target, a.mode) for a in f.fields]
    assert [c.callee_text for c in f.calls] == ["std::runtime_error", "work", "repo.save"]


PHP = '''<?php
class Api {
    #[Route('/u')]
    public function update($request, $id) {
        if (!$id) { abort(404); }
        $u = $this->repo->find($id);
        $request->validate(['name' => 'required']);
        $this->count = 1;
        try { work(); } catch (Exception $e) { return response()->json([], 500); }
        return response()->json($u, 201);
    }
}
'''


def test_php_abort_and_json_status():
    f = _fns(PHP, "a.php")["Api.update"]
    assert f.decorators == ("#[Route('/u')]",)
    assert (f.raises[0].exc_type, f.raises[0].status) == ("abort(404)", "404")
    assert [r.status for r in f.returns] == ["500", "201"]
    assert (f.guards[0].condition, f.guards[1].condition) == ("!$id", "catch (Exception $e)")


def test_php_request_validate_rules_listed():
    f = _fns(PHP, "a.php")["Api.update"]
    v = [c for c in f.calls if c.callee_text == "$request->validate"][0]
    assert "'name' => 'required'" in v.args_text
    assert ("$this->count", "write") in [(a.target, a.mode) for a in f.fields]
    assert ("$this->repo", "read") in [(a.target, a.mode) for a in f.fields]


RUBY = '''class Api
  before_action :auth
  rescue_from ActiveRecord::RecordNotFound, with: :missing
  def update
    return head 404 unless params[:id]
    u = repo.find(params[:id])
    @count = 1
    render json: u, status: 201
  rescue ActiveRecord::RecordNotFound
    render json: {}, status: :not_found
  end
end
'''


def test_ruby_render_json_status():
    f = _fns(RUBY, "a.rb")["Api.update"]
    assert [(r.line, r.status) for r in f.returns] == [(5, "404"), (8, "201"), (10, ":not_found")]
    assert ("@count", "write") in [(a.target, a.mode) for a in f.fields]


def test_ruby_before_action_and_rescue_from_recorded():
    fns = _fns(RUBY, "a.rb")
    body = fns["Api.<class body>"]
    assert [c.callee_text for c in body.calls] == ["before_action", "rescue_from"]
    assert "with: :missing" in body.calls[1].args_text
    g = fns["Api.update"].guards
    assert (g[0].condition, g[0].action) == ("not (params[:id])", "return head 404")
    assert g[1].condition == "rescue ActiveRecord::RecordNotFound" and g[1].action.startswith("render json:")


SWIFT = '''class Api {
    func update(_ id: Int) throws -> User {
        guard let u = repo.find(id) else { throw NotFound.missing }
        if id == 0 { return fail() }
        self.count = 1
        let r = try repo.save(u)
        return r
    }
}
'''


def test_swift_guard_else_is_a_guard():
    f = _fns(SWIFT, "a.swift")["Api.update"]
    assert (f.guards[0].condition, f.guards[0].action) == ("not (let u = repo.find(id))", "throw NotFound.missing")
    assert (f.guards[1].condition, f.guards[1].action) == ("id == 0", "return fail()")
    assert (f.raises[0].exc_type) == "NotFound.missing"


def test_swift_try_and_throws():
    f = _fns(SWIFT, "a.swift")["Api.update"]
    assert "throws -> User" in f.signature
    assert any("try" in g.action for g in f.guards)
    assert [c.callee_text for c in f.calls] == ["repo.find", "fail", "repo.save"]
    assert ("self.count", "write") in [(a.target, a.mode) for a in f.fields]
