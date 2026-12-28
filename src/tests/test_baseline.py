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
    here = os.path.dirname(os.path.dirname(pytest.__file__))  # borrow this environment's pytest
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
    ("go", "--- FAIL: TestA (0.00s)\n    --- FAIL: TestA/empty (0.00s)\nFAIL\tex.com/a\t0.1s", ["TestA/empty"]),
    ("cargo", "test tests::adds ... FAILED\ntest result: FAILED. 0 passed; 1 failed", ["tests::adds"]),
    ("jest", "  ● math › adds\n\nTests:       1 failed, 2 passed, 3 total", ["math › adds"]),
    ("vitest", "\x1b[31m FAIL \x1b[39m src/a.test.ts > math > adds\n Tests  1 failed | 2 passed (3)", ["src/a.test.ts > math > adds"]),
    ("rspec", "rspec ./spec/a_spec.rb:12 # Math adds\n3 examples, 1 failure", ["Math adds"]),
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
