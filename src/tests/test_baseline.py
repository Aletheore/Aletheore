"""`aletheore baseline`: which failures the change caused. The runs are real: git worktrees and small pytest suites."""

import json
import os
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from aletheore import baseline, cli

PYTEST = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
CODE = "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a + b\n"  # sub is broken from the start
TESTS = "from calc import add, sub\n\n\ndef test_add():\n    assert add(1, 2) == 3\n\n\ndef test_sub():\n    assert sub(2, 1) == 1\n"


def git(cwd, *args):
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return done.stdout


@pytest.fixture
def repo(tmp_path):
    top = tmp_path / "shop"
    top.mkdir()
    git(top, "init", "-q", "-b", "main")
    (top / "calc").mkdir()
    (top / "calc" / "__init__.py").write_text(CODE, encoding="utf-8")
    (top / "tests").mkdir()
    (top / "tests" / "test_calc.py").write_text(TESTS, encoding="utf-8")
    (top / ".gitignore").write_text("node_modules/\n__pycache__/\n.venv/\n", encoding="utf-8")
    git(top, "add", "-A")
    git(top, "commit", "-qm", "base")
    return top


def names(items):
    return [n.split("::")[-1] for n in items]


def test_failures_are_split_by_who_caused_them(repo):
    (repo / "calc" / "__init__.py").write_text(CODE.replace("a + b", "a * b", 1), encoding="utf-8")
    (repo / "tests" / "test_calc.py").write_text(TESTS + "\n\ndef test_brand_new():\n    assert add(5, 5) == 11\n", encoding="utf-8")
    before = git(repo, "status", "--porcelain")
    result = baseline.run_baseline(PYTEST, cwd=repo)
    assert names(result.caused) == ["test_add"]
    assert names(result.already) == ["test_sub"]
    assert names(result.new_tests) == ["test_brand_new"]
    assert result.exit_code == 1 and not result.unknown
    # Nothing is left behind, and nothing in the working tree changed.
    assert git(repo, "status", "--porcelain") == before
    assert len(git(repo, "worktree", "list").splitlines()) == 1
    assert "3 failed" in result.here.log.read_text(encoding="utf-8")


def test_only_old_failures_exit_zero(repo):
    (repo / "calc" / "__init__.py").write_text(CODE + "\nX = 1\n", encoding="utf-8")
    result = baseline.run_baseline(PYTEST, cwd=repo)
    assert names(result.already) == ["test_sub"] and result.exit_code == 0


def test_a_passing_command_is_not_run_at_the_base(repo):
    result = baseline.run_baseline([*PYTEST, "-k", "test_add"], cwd=repo)
    assert result.base is None and result.exit_code == 0
    assert "the base was not run" in baseline.render(result)


def test_paths_into_the_working_tree_lead_to_the_base(repo, monkeypatch):
    (repo / "calc" / "__init__.py").write_text(CODE.replace("a + b", "a * b", 1), encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(repo))
    assert names(baseline.run_baseline(PYTEST, cwd=repo).caused) == ["test_add"]
    assert names(baseline.run_baseline([*PYTEST, str(repo / "tests")], cwd=repo).caused) == ["test_add"]


def test_a_command_in_a_subfolder(repo, monkeypatch):
    (repo / "calc" / "__init__.py").write_text(CODE.replace("a + b", "a * b", 1), encoding="utf-8")
    result = baseline.run_baseline([*PYTEST, "test_calc.py"], cwd=repo / "tests")
    # Run from here, pytest cannot import `calc` in either place: the base must not be able to when this tree is not.
    assert names(result.already) == ["test_calc.py"] and not result.caused
    monkeypatch.setenv("PYTHONPATH", str(repo))
    result = baseline.run_baseline([*PYTEST, "test_calc.py"], cwd=repo / "tests")
    assert names(result.caused) == ["test_add"] and names(result.already) == ["test_sub"]


@pytest.mark.parametrize("style", ["pth", "finder"])
def test_an_editable_install_does_not_leak_the_new_code_into_the_base(repo, tmp_path, style):
    """Both ways setuptools writes `pip install -e .`: a path in a .pth file, or an import finder with a MAPPING."""
    (repo / "src").mkdir()
    git(repo, "mv", "calc", "src/calc")
    git(repo, "commit", "-qm", "src layout")
    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    ask = [str(python), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"]
    site = subprocess.run(ask, check=True, capture_output=True, text=True).stdout.strip()
    # Borrow this environment's pytest, whose dependencies may be in another folder than itself.
    here = "\n".join(p for p in sys.path if os.path.basename(p) in ("site-packages", "dist-packages"))
    editable = str(repo / "src")
    if style == "finder":
        editable = "import __editable___calc_finder"
        finder = f"import sys\nfrom importlib.util import spec_from_file_location\nMAPPING = {{'calc': {str(repo / 'src' / 'calc')!r}}}\n"
        finder += "class F:\n    @staticmethod\n    def find_spec(name, path=None, target=None):\n"
        finder += "        if name in MAPPING:\n            return spec_from_file_location(name, MAPPING[name] + '/__init__.py')\n"
        with open(os.path.join(site, "__editable___calc_finder.py"), "w", encoding="utf-8") as handle:
            handle.write(finder + "sys.meta_path.append(F)\n")
    with open(os.path.join(site, "x.pth"), "w", encoding="utf-8") as handle:
        handle.write(f"{editable}\n{here}\n")
    (repo / "src" / "calc" / "__init__.py").write_text(CODE.replace("a + b", "a * b", 1), encoding="utf-8")
    result = baseline.run_baseline([str(python), *PYTEST[1:]], cwd=repo)
    assert names(result.caused) == ["test_add"] and names(result.already) == ["test_sub"]


def test_a_branch_is_compared_with_where_it_left_the_default_branch(repo):
    git(repo, "switch", "-qc", "feature")
    (repo / "calc" / "__init__.py").write_text(CODE.replace("a + b", "a * b", 1), encoding="utf-8")
    git(repo, "commit", "-qam", "break add")
    result = baseline.run_baseline(PYTEST, cwd=repo)
    assert names(result.caused) == ["test_add"] and result.base_label == "where this branch left main"
    against_head = baseline.run_baseline(PYTEST, cwd=repo, base="HEAD")
    assert names(against_head.already) == ["test_add", "test_sub"]


def test_a_base_run_that_shows_nothing_is_not_an_answer(repo):
    script = repo / "run.py"
    script.write_text("import os, sys\nif not os.path.exists('new.txt'):\n    sys.exit('no such tool')\n"
                      "print('FAILED tests/test_calc.py::test_add - x')\nprint('1 failed in 0.1s')\nsys.exit(1)\n", encoding="utf-8")  # fmt: skip
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "runner")
    (repo / "new.txt").write_text("x", encoding="utf-8")
    result = baseline.run_baseline([sys.executable, "run.py"], cwd=repo)
    assert result.exit_code == 3 and not result.caused
    assert "shows no test result" in baseline.render(result)


def test_an_unsteady_test_is_set_apart_with_confirm(repo):
    flaky = "import os\n\n\ndef test_flaky():\n    first = not os.path.exists('seen')\n    open('seen', 'w').close()\n    assert not first\n"
    (repo / "tests" / "test_flaky.py").write_text("def test_flaky():\n    pass\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "flaky")
    (repo / "tests" / "test_flaky.py").write_text(flaky, encoding="utf-8")
    result = baseline.run_baseline(PYTEST, cwd=repo, confirm=True)
    assert names(result.unsteady) == ["test_flaky"] and not result.caused


def test_a_command_over_the_time_limit(repo):
    result = baseline.run_baseline([sys.executable, "-c", "import time; time.sleep(60)"], cwd=repo, timeout=1)
    assert result.exit_code == 3 and "did not finish" in result.unknown


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_workspace_packages_in_node_modules_lead_to_the_base(repo, tmp_path):
    (repo / "packages" / "ui").mkdir(parents=True)
    (repo / "packages" / "ui" / "v.txt").write_text("old", encoding="utf-8")
    show = "import sys\nv = open('node_modules/@shop/ui/v.txt').read()\nopen('node_modules/left-pad/i.txt').read()\nprint('FAILED t.py::' + v)\nprint('1 failed in 1s')\nsys.exit(1)\n"
    (repo / "show.py").write_text(show, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "workspace")
    (repo / "node_modules" / "@shop").mkdir(parents=True)
    (repo / "node_modules" / "@shop" / "ui").symlink_to("../../packages/ui")
    (repo / "node_modules" / "left-pad").mkdir()
    (repo / "node_modules" / "left-pad" / "i.txt").write_text("x", encoding="utf-8")
    (repo / "packages" / "ui" / "v.txt").write_text("new", encoding="utf-8")
    result = baseline.run_baseline([sys.executable, "show.py"], cwd=repo)
    assert result.here.failing == ["t.py::new"] and result.base.failing == ["t.py::old"]
    # The cleanup removed links, never what they lead to.
    assert (repo / "node_modules" / "left-pad" / "i.txt").is_file() and (repo / "packages" / "ui" / "v.txt").is_file()


OUTPUTS = [
    ("pytest", "FAILED tests/test_a.py::test_x[a b] - assert 1 == 2\nERROR tests/test_b.py - ImportError\n1 failed", ["tests/test_a.py::test_x[a b]", "tests/test_b.py"]),
    ("unittest", "FAIL: test_x (pkg.test_a.TestA.test_x)\nRan 3 tests in 0.1s", ["test_x (pkg.test_a.TestA.test_x)"]),
    ("go", "--- FAIL: TestA (0.00s)\n    --- FAIL: TestA/empty (0.00s)\nFAIL\tex.com/a\t0.1s", ["TestA/empty (ex.com/a)"]),
    ("cargo", "test tests::adds ... FAILED\ntest result: FAILED. 0 passed; 1 failed", ["tests::adds"]),
    ("jest", "  ● math › adds\n\nTests:       1 failed, 2 passed, 3 total", ["math › adds"]),
    ("vitest", "\x1b[31m FAIL \x1b[39m src/a.test.ts > math > adds\n Tests  1 failed | 2 passed (3)", ["src/a.test.ts > math > adds"]),
    ("rspec", "rspec ./spec/a_spec.rb:12 # Math adds\n3 examples, 1 failure", ["Math adds (./spec/a_spec.rb)"]),
    ("phpunit", "1) App\\ATest::testAdds\nTests: 3, Assertions: 3, Failures: 1.", ["App\\ATest::testAdds"]),
    ("gradle", "ATest > adds() FAILED\n3 tests completed, 1 failed", ["ATest > adds()"]),
    ("dotnet", "  Failed Shop.ATests.Adds [12 ms]\nFailed!  - Failed: 1, Passed: 2", ["Shop.ATests.Adds"]),
    ("maven", "[ERROR]   ATest.adds:14 expected: <1>\nTests run: 3, Failures: 1", ["ATest.adds"]),
    ("xctest", "Test Case '-[ShopTests.ATests testAdds]' failed (0.1 seconds).\nExecuted 3 tests, with 1 failure", ["-[ShopTests.ATests testAdds"]),
    ("tap", "not ok 2 - adds\nnot ok 3 - later # TODO\n1..3", ["adds"]),
]  # fmt: skip


@pytest.mark.parametrize("output, expected", [row[1:] for row in OUTPUTS], ids=[row[0] for row in OUTPUTS])
def test_failing_names_from_each_runner(output, expected):
    assert [n.removeprefix("-[") for n in baseline.failing_tests(output)] == [n.removeprefix("-[") for n in expected]
    assert baseline.tests_ran(output)


def test_the_command_line(repo, monkeypatch):
    monkeypatch.chdir(repo)
    done = CliRunner().invoke(cli.app, ["baseline", "--json", "--", *PYTEST])
    assert done.exit_code == 0, done.output
    data = json.loads(done.stdout[done.stdout.index("{") :])
    assert names(data["already_failing"]) == ["test_sub"] and data["caused_by_change"] == []
    assert CliRunner().invoke(cli.app, ["baseline", "--base", "nope", "--", *PYTEST]).exit_code == 2
    for path in ("", str(repo / "nowhere")):
        assert CliRunner().invoke(cli.app, ["baseline", "--path", path, "--", *PYTEST]).exit_code == 2


UNITTEST = [sys.executable, "-B", "-m", "unittest", "-q"]
UNIT = "import unittest\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n"


def test_tests_of_one_name_in_two_places_are_told_apart():
    go = "--- FAIL: TestValue (0.00s)\nFAIL\nFAIL\tex.com/a\t0.1s\nok  \tex.com/b\t0.1s\n"
    assert baseline.failing_tests(go) == ["TestValue (ex.com/a)"]
    assert baseline.failing_tests(go.replace("ex.com/a", "ex.com/b")) == ["TestValue (ex.com/b)"]
    cargo = "     Running unittests src/lib.rs (target/debug/deps/shop-0123456789abcdef)\ntest tests::adds ... FAILED\n   Doc-tests shop\ntest tests::adds ... FAILED\n     Running tests/it.rs (target/debug/deps/it-0123456789abcdef)\ntest tests::adds ... FAILED\n"
    assert baseline.failing_tests(cargo) == ["tests::adds (shop)", "tests::adds (it)"]
    jest = "PASS src/a.test.ts\nFAIL src/b.test.ts (5.2 s)\n  ● math › adds\n\nFAIL src/c.test.ts\n  ● Test suite failed to run\n"
    assert baseline.failing_tests(jest) == ["math › adds (src/b.test.ts)", "src/c.test.ts"]


@pytest.mark.parametrize("output", ["Ran 0 tests in 0.0s\n\nOK", "ok  \tex.com/a\t0.1s [no tests to run]", "test result: ok. 0 passed; 0 failed", "1..0", "# pass 0\n# fail 0",
                                    "ERROR: test_a (unittest.loader._FailedTest.test_a)\nRan 1 test in 0.0s"])  # fmt: skip
def test_a_run_of_no_tests(output):
    assert not baseline.tests_ran(output)


def test_a_base_that_ran_no_test_blames_nobody(repo):
    hidden = UNIT + "\n\ndef load_tests(*_):\n    return unittest.TestSuite()\n"
    (repo / "test_calc.py").write_text(hidden, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "hidden")
    (repo / "test_calc.py").write_text(UNIT.replace("2), 3", "2), 4"), encoding="utf-8")
    result = baseline.run_baseline(UNITTEST, cwd=repo)
    assert not result.caused and result.exit_code == 3


def test_a_module_the_base_cannot_import_blames_nobody(repo):
    (repo / "test_calc.py").write_text("import nowhere\n" + UNIT, encoding="utf-8")
    (repo / "test_other.py").write_text("import unittest\n\n\nclass O(unittest.TestCase):\n    def test_o(self):\n        pass\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "broken import")
    (repo / "test_calc.py").write_text(UNIT.replace("2), 3", "2), 4"), encoding="utf-8")
    result = baseline.run_baseline(UNITTEST, cwd=repo)
    assert not result.caused and len(result.undetermined) == 1 and result.exit_code == 3
    assert "Not known (fail here" in baseline.render(result)


def test_a_confirming_run_that_does_not_import_clears_nothing(repo):
    (repo / "test_calc.py").write_text(UNIT, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "unit")
    once = "import os\nif os.path.exists('seen'):\n    raise ImportError('x')\nopen('seen', 'w').close()\n"
    (repo / "test_calc.py").write_text(once + UNIT.replace("2), 3", "2), 4"), encoding="utf-8")
    result = baseline.run_baseline(UNITTEST, cwd=repo, confirm=True)
    assert len(result.caused) == 1 and not result.unsteady and result.exit_code == 1


def test_a_staged_new_file_is_still_new(repo):
    (repo / "tests" / "test_new.py").write_text("import nowhere\n", encoding="utf-8")
    for stage in (False, True):
        if stage:
            git(repo, "add", "-A")
        result = baseline.run_baseline([*PYTEST, "--continue-on-collection-errors"], cwd=repo)
        assert names(result.new_tests) == ["tests/test_new.py"] and not result.caused


def test_other_worktrees_keep_their_registration(repo, tmp_path):
    git(repo, "worktree", "add", "-q", "--detach", str(tmp_path / "other"))
    (tmp_path / "other").rename(tmp_path / "moved")
    baseline.run_baseline(PYTEST, cwd=repo)
    listed = git(repo, "worktree", "list", "--porcelain")
    assert listed.count("worktree ") == 2 and "other" in listed


@pytest.mark.skipif(os.name == "nt", reason="runs a script by its first line")
@pytest.mark.parametrize("absolute", [True, False])
def test_a_tracked_runner_is_the_bases_own(repo, absolute):
    text = f"#!{sys.executable}\nprint('1 passed')\n"
    script = repo / "runner"
    script.write_text(text, encoding="utf-8")
    script.chmod(0o755)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "runner")
    script.write_text(text.replace("1 passed", "FAILED tests/test_calc.py::test_add - x") + "raise SystemExit(1)\n", encoding="utf-8")
    result = baseline.run_baseline([str(script) if absolute else "./runner"], cwd=repo)
    assert names(result.caused) == ["test_add"]


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_a_virtual_environment_named_by_a_relative_path(repo):
    (repo / "src").mkdir()
    git(repo, "mv", "calc", "src/calc")
    (repo / "tests" / "test_unit.py").write_text(UNIT, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "src layout")
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", ".venv"], cwd=repo, check=True)
    ask = [".venv/bin/python", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"]
    site = subprocess.run(ask, cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    with open(os.path.join(site, "x.pth"), "w", encoding="utf-8") as handle:
        handle.write(f"{repo / 'src'}\n")
    (repo / "src" / "calc" / "__init__.py").write_text(CODE.replace("a + b", "a * b", 1), encoding="utf-8")
    result = baseline.run_baseline([".venv/bin/python", "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_unit.py", "-q"], cwd=repo)
    assert len(result.caused) == 1 and not result.already


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_an_installed_package_finds_the_bases_workspace_package(repo):
    """Node looks for the imports of a package from the package's real folder upwards."""
    show = "import os, sys\nroot = os.path.dirname(os.path.realpath('node_modules/bridge'))\nv = open(root + '/ui/v.txt').read()\nprint('FAILED t.py::' + v)\nprint('1 failed')\nsys.exit(1)\n"
    (repo / "show.py").write_text(show, encoding="utf-8")
    (repo / "packages" / "ui").mkdir(parents=True)
    (repo / "packages" / "ui" / "v.txt").write_text("old", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "workspace")
    modules = repo / "node_modules"
    for name, needs in (("middle", "ui"), ("bridge", "middle"), ("other", "nothing")):
        (modules / name).mkdir(parents=True)
        (modules / name / "package.json").write_text(json.dumps({"dependencies": {needs: "*"}}), encoding="utf-8")
    (modules / "ui").symlink_to("../packages/ui")
    assert baseline._bound_packages([modules], repo.resolve()) == ({"ui", "middle", "bridge"}, False)
    (repo / "packages" / "ui" / "v.txt").write_text("new", encoding="utf-8")
    result = baseline.run_baseline([sys.executable, "show.py"], cwd=repo)
    assert result.here.failing == ["t.py::new"] and result.base.failing == ["t.py::old"]


TAP = """# Subtest: same name
not ok 1 - same name
  ---
  type: 'test'
  location: '/w/shop/a.test.js:2:1'
  ...
# Subtest: suite
    # Subtest: in  ner
    not ok 1 - in  ner
      ---
      location: '/w/shop/a.test.js:3:23'
      ...
    # Subtest: fine
    ok 2 - fine
    1..2
not ok 2 - suite
  ---
  location: '/w/shop/a.test.js:3:1'
  ...
# Subtest: same name
ok 3 - same name
# Subtest: later
not ok 4 - later # TODO
1..4
"""


def test_tap_names_carry_their_file_and_group():
    results = baseline.read_output(TAP, "/w/shop")
    assert results.failing == ["same name (a.test.js)", "suite > in  ner (a.test.js)"]
    assert results.passed == {"suite > fine", "same name"} and results.skipped == {"later"}


def test_nodes_own_format():
    text = "✖ same name (0.4ms)\n▶ suite\n  ✖ in  ner (0.1ms)\n  ✔ fine (0.03ms)\n✖ suite (0.5ms)\n﹣ skipme (0.04ms) # SKIP\nℹ pass 1\n\n✖ failing tests:\n\ntest at a.test.js:3:23\n✖ in  ner (0.1ms)\n"
    results = baseline.read_output(text)
    assert results.failing == ["same name", "suite > in  ner"] and results.passed == {"suite > fine"} and results.skipped == {"skipme"}


def test_what_passed_is_read_from_each_runner_that_says_it():
    go = "--- FAIL: TestA (0.00s)\n    --- FAIL: TestA/x_y (0.00s)\n    --- PASS: TestA/ok (0.00s)\n--- SKIP: TestS (0.00s)\nFAIL\nFAIL\tex.com/m\t0.1s\n"
    results = baseline.read_output(go)
    assert (results.failing, results.passed, results.skipped) == (["TestA/x_y (ex.com/m)"], {"TestA/ok (ex.com/m)"}, {"TestS (ex.com/m)"})
    unit = "test_a (t.T.test_a) ... noise\nok\ntest_d (t.T.test_d)\nDoc line ... ok\ntest_f (t.T.test_f) ... FAIL\ntest_s (t.T.test_s) ... skipped 'x'\n"
    results = baseline.read_output(unit)
    assert results.passed == {"test_a (t.T.test_a)", "test_d (t.T.test_d)"} and results.skipped == {"test_s (t.T.test_s)"}
    assert baseline.read_output("PASSED tests/test_a.py::T::test_x[a b]\n").passed == {"tests/test_a.py::T::test_x[a b]"}


@pytest.mark.parametrize("command, asked", [
    (["pytest", "-q"], ["pytest", "-rfEp", "-q"]),
    (["uv", "run", "pytest"], ["uv", "run", "pytest", "-rfEp"]),
    (["python", "-m", "unittest", "discover", "-q", "-s", "t"], ["python", "-m", "unittest", "discover", "-v", "-s", "t"]),
    (["go", "test", "./..."], ["go", "test", "-v", "./..."]),
    (["npm", "test"], ["npm", "test"]),
    (["python", "run.py", "pytest"], ["python", "run.py", "pytest"]),
])  # fmt: skip
def test_the_base_run_is_asked_to_name_what_passes(command, asked):
    assert baseline._naming_passes(command) == asked


@pytest.mark.parametrize("runner", ["unittest", "pytest"])
def test_a_test_the_base_skips_blames_nobody(repo, runner):
    command = [*PYTEST, "test_calc.py"] if runner == "pytest" else UNITTEST
    skipped = UNIT.replace("    def test_add", "    @unittest.skip('later')\n    def test_add") + "\n    def test_ok(self):\n        pass\n"
    (repo / "test_calc.py").write_text(skipped, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "skipped")
    (repo / "test_calc.py").write_text(skipped.replace("    @unittest.skip('later')\n", "").replace("2), 3", "2), 4"), encoding="utf-8")
    result = baseline.run_baseline(command, cwd=repo)
    assert not result.caused and len(result.undetermined) == 1 and result.exit_code == 3


def test_a_confirming_run_that_stopped_early_clears_nothing(repo):
    unit = "import os, unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        A\n\n    def test_b(self):\n        B\n"
    (repo / "test_calc.py").write_text(unit.replace("        A", "        pass").replace("        B", "        pass"), encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "unit")
    first = "        seen = os.path.exists('seen')\n        open('seen', 'w').close()\n        self.assertFalse(seen)"
    (repo / "test_calc.py").write_text(unit.replace("        A", first).replace("        B", "        self.fail()"), encoding="utf-8")
    result = baseline.run_baseline([*UNITTEST, "-f"], cwd=repo, confirm=True)
    assert len(result.caused) == 1 and "test_b" in result.caused[0] and not result.unsteady


def _runner(repo, base_output, output, *flags):
    """A made-up runner that prints one text at the base and another here."""
    (repo / "run.py").write_text("import sys\nsys.stdout.reconfigure(encoding='utf-8')\nprint(open('out.txt', encoding='utf-8').read())\nsys.exit(1)\n", encoding="utf-8")
    (repo / "out.txt").write_text(base_output, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "runner")
    (repo / "out.txt").write_text(output, encoding="utf-8")
    return baseline.run_baseline([sys.executable, "run.py", *flags], cwd=repo)


def test_one_name_that_passes_and_fails_is_not_called_old(repo):
    result = _runner(repo, "✖ test_add (1ms)\n✔ test_add (1ms)\n", "✔ test_add (1ms)\n✖ test_add (1ms)\n")
    assert result.undetermined == ["test_add"] and not result.already and result.exit_code == 3


@pytest.mark.parametrize("base, flags", [("2 passed, 1 skipped", []), ("FAILED tests/test_calc.py::test_sub - x\n1 failed", ["--maxfail=1"])])
def test_a_runner_that_does_not_name_passes(repo, base, flags):
    here = "FAILED tests/test_calc.py::test_add - x\n1 failed"
    assert not _runner(repo, base, here, *flags).caused
    assert names(_runner(repo, "3 passed\n", here).caused) == ["test_add"]


def test_a_long_log_is_read_whole(tmp_path):
    log = tmp_path / "log"
    log.write_bytes(b"FAILED tests/test_a.py::test_x - e\n" + b"x" * 9_000_000 + b"\n" + b"noise\n" * 200_000 + b"FAILED tests/test_a.py::test_y - e\n1 failed")
    results = baseline.read_log(log)
    assert names(results.failing) == ["test_x", "test_y"] and results.ran


def test_a_name_in_prose_does_not_make_a_test_old(repo):
    (repo / "README.md").write_text("see test_new\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "docs")
    (repo / "tests" / "test_new.py").write_text("def test_new():\n    assert False\n", encoding="utf-8")
    result = baseline.run_baseline(PYTEST, cwd=repo)
    assert names(result.new_tests) == ["test_new"] and not result.caused


def test_a_new_set_of_parameters_is_a_new_test(repo):
    text = "import pytest\n\n\n@pytest.mark.parametrize('n', [1, 2])\ndef test_n(n):\n    assert n < 3\n"
    (repo / "tests" / "test_n.py").write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "n")
    (repo / "tests" / "test_n.py").write_text(text.replace("[1, 2]", "[1, 2, 3]"), encoding="utf-8")
    assert names(baseline.run_baseline(PYTEST, cwd=repo).new_tests) == ["test_n[3]"]


def test_two_node_runs_in_one_output():
    run = "▶ g{0}\n  ✖ t{0} (1ms)\n✖ g{0} (1ms)\nℹ fail 1\n\n✖ failing tests:\n\ntest at {0}.test.js:1:1\n✖ t{0} (1ms)\n  Error\n"
    assert baseline.read_output(run.format("a") + run.format("b")).failing == ["ga > ta", "gb > tb"]


def test_a_title_that_looks_like_a_group_is_not_one():
    tap = "# Subtest: suite\nnot ok 1 - suite\n# Subtest: suite > child\nnot ok 2 - suite > child\n1..2\n"
    assert baseline.read_output(tap).failing == ["suite", "suite > child"]
    assert baseline.read_output("✖ suite (1ms)\n✖ suite > child (1ms)\n").failing == ["suite", "suite > child"]
    # Even one named like a group whose test fails.
    assert baseline.read_output("✖ g (1ms)\n▶ g\n  ✖ t (1ms)\n✖ g (1ms)\n").failing == ["g", "g > t"]


def test_one_tap_name_twice_in_a_file_is_not_called_old(repo):
    bad = "not ok {} - same\n  ---\n  location: '/x/a.test.js:{}:1'\n  ...\n"
    result = _runner(repo, bad.format(1, 1) + "ok 2 - same\n1..2\n", "ok 1 - same\n" + bad.format(2, 2) + "1..2\n")
    assert not result.already and len(result.undetermined) == 1 and result.exit_code == 3


def test_a_deselected_set_of_parameters_is_not_new(repo):
    (repo / "tests" / "test_n.py").write_text("def test_n(n):\n    pass\n", encoding="utf-8")
    result = _runner(repo, "PASSED tests/test_n.py::test_n[1]\n1 passed, 1 deselected", "FAILED tests/test_n.py::test_n[2] - x\n1 failed")
    assert not result.new_tests and names(result.undetermined) == ["test_n[2]"] and result.exit_code == 3


def test_the_error_text_of_a_node_summary_is_not_another_test():
    output = (
        "✖ real (2ms)\nℹ fail 1\n\n✖ failing tests:\n\ntest at a.test.js:1:1\n✖ real (2ms)\n"
        "  Error: boom\n\n  ✖ new text (1ms)\n      at x\n\n✖ next run (1ms)\nℹ fail 1\n"
    )
    assert baseline.failing_tests(output) == ["real", "next run"]


def test_own_package_returns_false_on_oserror(tmp_path, monkeypatch):
    from pathlib import Path

    entry = tmp_path / "node_modules" / "pkg"
    orig_is_symlink = Path.is_symlink

    def fake_is_symlink(self):
        if self == entry:
            raise OSError("loop")
        return orig_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
    assert baseline._own_package(entry, tmp_path) is False
