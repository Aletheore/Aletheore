from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.spec import spec_for


def _fns(src: str, path: str):
    ff = extract_file(path, src.encode(), spec_for(path))
    return {f.qualified_name: f for f in ff.functions}


JAVA = '''class Api {
  /** Update a user. */
  @PutMapping("/user") @PreAuthorize("hasRole('X')")
  public ResponseEntity<User> update(@Valid @RequestBody Param p) throws IOException {
    if (p == null) { throw new NotFound("x"); }
    User u = userService.updateUser(p);
    this.count = 1;
    return ResponseEntity.ok(u);
  }
  public ResponseEntity<Void> gone() { return new ResponseEntity<>(HttpStatus.NOT_FOUND); }
}
'''


def test_java_annotations_with_arguments():
    f = _fns(JAVA, "Api.java")["Api.update"]
    assert f.decorators == ('@PutMapping("/user")', '@PreAuthorize("hasRole(\'X\')")')
    assert "@Valid @RequestBody Param p" in f.signature and "PutMapping" not in f.signature
    assert f.docstring == "Update a user."


def test_java_response_entity_status():
    fns = _fns(JAVA, "Api.java")
    assert fns["Api.update"].returns[0].status == "200"
    assert fns["Api.gone"].returns[0].status == "HttpStatus.NOT_FOUND"


def test_java_throws_clause_and_throw_statement():
    f = _fns(JAVA, "Api.java")["Api.update"]
    assert "throws IOException" in f.signature
    r = f.raises[0]
    assert (r.exc_type, r.message) == ("NotFound", "x")
    assert (f.guards[0].condition, f.guards[0].action) == ("p == null", 'throw new NotFound("x");')
    assert [c.callee_text for c in f.calls] == ["new NotFound", "userService.updateUser", "ResponseEntity.ok"]
    assert [(a.target, a.mode) for a in f.fields] == [("this.count", "write")]


KOTLIN = '''class Api(val repo: Repo) {
    @PutMapping("/user")
    fun update(p: Param?): User {
        val q = p ?: throw NotFound("x")
        require(q.id > 0)
        if (q.id == 0) return fail()
        this.count = 1
        val u = repo.save(q)
        return when (u.kind) { 1 -> return a() ; else -> throw Bad() }
    }
}
'''


def test_kotlin_elvis_throw_is_a_guard():
    f = _fns(KOTLIN, "Api.kt")["Api.update"]
    assert any(g.condition == "p is null" and g.action.startswith("throw NotFound") for g in f.guards)
    assert f.decorators == ('@PutMapping("/user")',)


def test_kotlin_require_check_are_guards():
    f = _fns(KOTLIN, "Api.kt")["Api.update"]
    assert any(g.condition == "q.id > 0" and "require" in g.action for g in f.guards)
    assert any(g.condition == "q.id == 0" and g.action == "return fail()" for g in f.guards)


def test_kotlin_when_branches_are_guards():
    f = _fns(KOTLIN, "Api.kt")["Api.update"]
    conds = [g.condition for g in f.guards if g.condition.startswith("when")]
    assert conds == ["when u.kind: 1", "when u.kind: else"]
    assert [c.callee_text for c in f.calls if c.callee_text in ("repo.save", "fail")] == ["fail", "repo.save"]
    assert ("this.count", "write") in [(a.target, a.mode) for a in f.fields]


CSHARP = '''class Api {
    [HttpPut("{id}")]
    [Authorize]
    public IActionResult Update(int id) {
        if (id == 0) { return NotFound(); }
        var u = _svc.Update(id);
        this.count = 1;
        try { Work(); } catch (KeyNotFoundException e) { return StatusCode(409); }
        throw new InvalidOperationException("x");
        return Ok(u);
    }
}
'''


def test_csharp_attributes_authorize_and_route():
    f = _fns(CSHARP, "Api.cs")["Api.Update"]
    assert f.decorators == ('[HttpPut("{id}")]', "[Authorize]")
    assert "[Authorize]" not in f.signature and f.signature.startswith("public IActionResult Update(int id)")


def test_csharp_ok_notfound_returns_carry_status():
    f = _fns(CSHARP, "Api.cs")["Api.Update"]
    assert [(r.line, r.status) for r in f.returns] == [(5, "404"), (8, "409"), (10, "200")]
    assert (f.guards[0].condition, f.guards[0].action) == ("id == 0", "return NotFound();")
    assert f.guards[1].condition == "catch (KeyNotFoundException e)"


def test_csharp_throw_new():
    f = _fns(CSHARP, "Api.cs")["Api.Update"]
    assert (f.raises[0].exc_type, f.raises[0].message) == ("InvalidOperationException", "x")
    assert ("this.count", "write") in [(a.target, a.mode) for a in f.fields]
