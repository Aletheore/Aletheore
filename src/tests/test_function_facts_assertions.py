from pathlib import Path

from aletheore.function_facts.assertions import attach_tests
from aletheore.function_facts.build import extract_repo
from aletheore.function_facts.model import Call


def _files(tmp_path: Path, files: dict[str, str]):
    for rel, body in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    facts = extract_repo(tmp_path)
    sources = {rel: (tmp_path / rel).read_bytes() for rel in files}
    return attach_tests(facts, sources)


def _tests(files):
    return [t for f in files for t in f.tests]


def test_pytest_status_assertion_links_route(tmp_path: Path):
    files = _files(tmp_path, {
        "app/api.py": "def update_user(x):\n    return x\n",
        "tests/test_api.py": (
            "def test_update_forbidden(client):\n"
            "    r = client.put('/api/user', json={})\n"
            "    assert r.status_code == 403\n"
            "    assert r.json()['errors']\n"
        ),
    })
    (t,) = _tests(files)
    assert (t.test_name, t.route, t.line) == ("test_update_forbidden", "PUT /api/user", 1)
    assert "status 403" in t.expectation and "update forbidden" in t.expectation


def test_junit_mockmvc_expect_status(tmp_path: Path):
    files = _files(tmp_path, {"src/test/java/ApiTest.java": (
        "class ApiTest {\n  @Test\n  void rejectsMissingToken() throws Exception {\n"
        "    mockMvc.perform(get(\"/articles/feed\")).andExpect(status().isUnauthorized());\n"
        "    mockMvc.perform(post(\"/articles\")).andExpect(status().isCreated());\n  }\n}\n")})
    (t,) = _tests(files)
    assert t.route == "GET /articles/feed" and "status 401" in t.expectation and "status 201" in t.expectation


def test_jest_supertest_expect(tmp_path: Path):
    files = _files(tmp_path, {"web/api.test.ts": (
        "it('returns 404 for a missing article', async () => {\n"
        "  await request(app).get('/api/articles/nope').expect(404);\n});\n")})
    (t,) = _tests(files)
    assert t.route == "GET /api/articles/nope" and "status 404" in t.expectation


def test_go_table_test_names_become_expectations(tmp_path: Path):
    files = _files(tmp_path, {"svc/h_test.go": (
        "package svc\nfunc TestCreateRejectsDuplicate(t *testing.T) {\n"
        "\tw := httptest.NewRecorder()\n\twant := 409\n\tif w.Code != http.StatusConflict {\n\t\tt.Fatal(\"x\")\n\t}\n}\n")})
    (t,) = _tests(files)
    assert "create rejects duplicate" in t.expectation.lower() and "status 409" in t.expectation


def test_test_name_alone_is_kept_as_expectation(tmp_path: Path):
    files = _files(tmp_path, {"tests/test_x.py": "def test_user_can_follow_another_user(c):\n    c.go()\n"})
    (t,) = _tests(files)
    assert t.expectation == "user can follow another user" and t.route is None and t.target_name is None


def test_target_is_the_first_resolved_call_outside_tests(tmp_path: Path):
    files = _files(tmp_path, {"app/svc.py": "def create(x):\n    return x\n", "tests/test_svc.py": "def test_creates():\n    create(1)\n"})
    # edges come from the call graph in a real scan: stand one in
    fns = [f for f in files if f.file == "tests/test_svc.py"][0].functions
    patched = []
    for f in files:
        if f.file == "tests/test_svc.py":
            from dataclasses import replace

            fn = replace(fns[0], calls=(Call(2, "create", "1", "app/svc.py", "create", "resolved"),))
            f = replace(f, functions=(fn,))
        patched.append(f)
    sources = {"tests/test_svc.py": (tmp_path / "tests/test_svc.py").read_bytes()}
    (t,) = _tests(attach_tests(patched, sources))
    assert (t.target_file, t.target_name) == ("app/svc.py", "create")
