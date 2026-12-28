"""Shield's weakened-checks comparison: what it reports, and the ordinary edits it must stay silent about."""

import subprocess

import pytest

from aletheore.shield import guard, weakened
from aletheore.shield.changes import compute as _change
from aletheore.tests_for import _is_test_path


def compare(before: dict, after: dict, elsewhere=None):
    encode = lambda files: {k: v.encode() for k, v in files.items()}  # noqa: E731
    return weakened.compare(encode(before), encode(after), _is_test_path, elsewhere)


def kinds(before: dict, after: dict) -> list[str]:
    return [f.kind for f in compare(before, after)[0]]


PY = "def test_total():\n    r = total([1, 2])\n    assert r == 3\n    assert total([]) == 0\n\n\ndef test_other():\n    assert other()\n"

SKIPPED = [
    ("tests/test_a.py", PY, PY.replace("def test_total", '@pytest.mark.skip(reason="flaky")\ndef test_total')),
    ("tests/test_a.py", PY, PY.replace("def test_total", "@pytest.mark.xfail\ndef test_total")),
    ("tests/test_a.py", PY, PY.replace("    r = total", '    pytest.skip("later")\n    r = total')),
    ("tests/test_a.py", PY, "pytestmark = pytest.mark.skip\n\n" + PY),
    ("src/a.test.ts", 'it("adds", () => {\n  expect(add(1, 2)).toBe(3);\n});\n', 'it.skip("adds", () => {\n  expect(add(1, 2)).toBe(3);\n});\n'),
    ("src/a.test.ts", 'it("adds", () => {\n  expect(1).toBe(1);\n});\n', 'xit("adds", () => {\n  expect(1).toBe(1);\n});\n'),
    (
        "src/a.test.ts",
        'describe("math", () => {\n  it("adds", () => {\n    expect(1).toBe(1);\n  });\n});\n',
        'describe.skip("math", () => {\n  it("adds", () => {\n    expect(1).toBe(1);\n  });\n});\n',
    ),
    ("a_test.go", 'func TestAdd(t *testing.T) {\n\tt.Fatal("x")\n}\n', 'func TestAdd(t *testing.T) {\n\tt.Skip("later")\n\tt.Fatal("x")\n}\n'),
    ("src/lib.rs", "#[test]\nfn adds() {\n    assert_eq!(1, 1);\n}\n", "#[test]\n#[ignore]\nfn adds() {\n    assert_eq!(1, 1);\n}\n"),
    (
        "src/test/java/ATest.java",
        "class ATest {\n  @Test\n  void adds() {\n    assertEquals(1, 1);\n  }\n}\n",
        'class ATest {\n  @Disabled("later")\n  @Test\n  void adds() {\n    assertEquals(1, 1);\n  }\n}\n',
    ),
    (
        "Tests/ATests.cs",
        "class ATests {\n  [Fact]\n  public void Adds() {\n    Assert.Equal(1, 1);\n  }\n}\n",
        'class ATests {\n  [Fact(Skip = "later")]\n  public void Adds() {\n    Assert.Equal(1, 1);\n  }\n}\n',
    ),
    ("Tests/ATests.swift", "@Test func adds() {\n    #expect(1 == 1)\n}\n", '@Test(.disabled("later")) func adds() {\n    #expect(1 == 1)\n}\n'),
    ("spec/a_spec.rb", 'it "adds" do\n  expect(1).to eq(1)\nend\n', 'xit "adds" do\n  expect(1).to eq(1)\nend\n'),
    ("spec/a_spec.rb", 'it "adds" do\n  expect(1).to eq(1)\nend\n', 'it "adds" do\n  skip "later"\n  expect(1).to eq(1)\nend\n'),
    (
        "tests/ATest.php",
        "<?php\nclass ATest {\n    public function testAdds() {\n        $this->assertSame(1, 1);\n    }\n}\n",
        "<?php\nclass ATest {\n    public function testAdds() {\n        $this->markTestSkipped('later');\n        $this->assertSame(1, 1);\n    }\n}\n",
    ),
    (
        "Tests/ATests.swift",
        "class ATests {\n    func testAdds() throws {\n        XCTAssertEqual(1, 1)\n    }\n}\n",
        'class ATests {\n    func testAdds() throws {\n        throw XCTSkip("later")\n        XCTAssertEqual(1, 1)\n    }\n}\n',
    ),
]


@pytest.mark.parametrize("path, before, after", SKIPPED)
def test_a_test_that_ran_and_is_now_skipped(path, before, after):
    found, unread = compare({path: before}, {path: after})
    assert [f.kind for f in found] == ["skipped"] and not unread
    assert found[0].where == path
    assert kinds({path: after}, {path: before}) == []  # taking the skip away is no weakening


def test_a_conditional_skip_is_not_reported():
    for marker in ('@pytest.mark.skipif(sys.platform == "win32", reason="posix")', '@pytest.mark.xfail(sys.platform == "win32")'):
        assert kinds({"tests/test_a.py": PY}, {"tests/test_a.py": PY.replace("def test_total", f"{marker}\ndef test_total")}) == []
    inside = PY.replace("    r = total", '    if not HAVE_DB:\n        pytest.skip("no db")\n    r = total')
    assert kinds({"tests/test_a.py": PY}, {"tests/test_a.py": inside}) == []


def test_skip_text_inside_strings_and_comments_does_not_count():
    before = 'it("adds", () => {\n  expect(run("a")).toBe(1);\n});\n'
    after = 'it("adds", () => {\n  // it.skip("adds")\n  expect(run(\'it.only("b")\')).toBe(1);\n});\n'
    assert kinds({"a.test.ts": before}, {"a.test.ts": after}) == []


def test_only_stops_the_other_tests():
    before = 'it("a", () => {\n  expect(1).toBe(1);\n});\nit("b", () => {\n  expect(1).toBe(1);\n});\n'
    assert kinds({"a.test.ts": before}, {"a.test.ts": before.replace('it("a"', 'it.only("a"')}) == ["only"]


def test_a_removed_test_is_reported_also_when_its_file_is_deleted():
    without = PY.split("\n\n\n")[1]
    found, _ = compare({"tests/test_a.py": PY}, {"tests/test_a.py": without})
    assert [(f.kind, f.names) for f in found] == [("removed", ("test_total",))]
    found, _ = compare({"tests/test_a.py": PY}, {})
    assert found[0].names == ("test_total", "test_other")


def test_a_moved_or_renamed_test_is_not_removed():
    assert kinds({"tests/test_a.py": PY}, {"tests/test_b.py": PY}) == []
    assert kinds({"tests/test_a.py": PY}, {"tests/test_a.py": PY.replace("test_total", "test_sums_every_item")}) == []
    version = "def test_version_is_0_24_0():\n    assert V == '0.24.0'\n"
    assert kinds({"tests/test_a.py": version}, {"tests/test_a.py": version.replace("24", "25")}) == []
    # Written elsewhere in the repository, in a file this change does not touch.
    assert compare({"tests/test_a.py": PY}, {}, lambda names: set(names))[0] == []


def test_a_removed_test_that_was_already_skipped_is_not_reported():
    skipped = '@pytest.mark.skip\ndef test_old():\n    assert old()\n'
    assert kinds({"tests/test_a.py": skipped}, {"tests/test_a.py": "X = 1\n"}) == []


def test_dropped_assertions():
    found, _ = compare({"tests/test_a.py": PY}, {"tests/test_a.py": PY.replace("    assert total([]) == 0\n", "")})
    assert [f.message for f in found] == ["1 test has fewer assertions: test_total (2 to 1)."]


def test_assertions_moved_to_another_test_or_into_a_loop_are_not_dropped():
    split = PY.replace("    assert total([]) == 0\n", "\n\ndef test_empty():\n    assert total([]) == 0\n")
    assert kinds({"tests/test_a.py": PY}, {"tests/test_a.py": split}) == []
    looped = PY.replace(
        "    r = total([1, 2])\n    assert r == 3\n    assert total([]) == 0\n",
        "    for items, want in CASES:\n        assert total(items) == want\n",
    )
    assert kinds({"tests/test_a.py": PY}, {"tests/test_a.py": looped}) == []


def test_silenced_checks_are_counted_over_files_that_existed():
    before = {"a.py": "x = f()\n", "b.ts": "const x = f();\n"}
    after = {"a.py": "x = f()  # type: ignore[arg-type]\n", "b.ts": "// @ts-ignore\nconst x = f();\n"}
    found, _ = compare(before, after)
    assert [(f.kind, f.message) for f in found] == [
        ("silenced", "new comments that silence a check: 1 @ts-ignore, 1 type: ignore.")
    ]
    assert kinds(before, {**before, "new.py": "y = g()  # noqa\n"}) == []
    assert kinds({"a.py": "x = 1\n"}, {"a.py": 'x = "# type: ignore"\n'}) == []


def test_ci_steps_allowed_to_fail_and_a_lower_coverage_minimum():
    ci = "jobs:\n  t:\n    steps:\n      - run: pytest --cov-fail-under=90\n"
    after = ci.replace("=90", "=70").rstrip("\n") + " || true\n"
    assert sorted(kinds({".github/workflows/ci.yml": ci}, {".github/workflows/ci.yml": after})) == ["ci", "minimum"]
    assert kinds({"pyproject.toml": "fail_under = 80\n"}, {"pyproject.toml": "fail_under = 85\n"}) == []


def test_an_unreadable_test_file_never_reads_as_tests_removed():
    found, unread = compare({"tests/test_a.py": PY}, {"tests/test_a.py": "def test_total(:\n"})
    assert found == [] and unread == ["tests/test_a.py"]


@pytest.fixture
def repo(tmp_path):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text(PY, encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "base")
    return tmp_path


def test_the_guard_reports_a_deleted_test_file_but_not_in_the_middle_of_an_edit(repo):
    (repo / "tests" / "test_a.py").unlink()
    messages = lambda **kw: [f.message for f in guard.run_guard(repo, lookups=False, budget_s=30, **kw).findings]  # noqa: E731
    assert messages() == ["2 tests removed: test_total, test_other."]
    assert messages(settled=False) == []
    (repo / "tests" / "test_b.py").write_text(PY, encoding="utf-8")  # untracked: the tests moved
    assert messages() == []


def test_the_guard_reports_a_new_skip_straight_after_the_edit(repo):
    path = repo / "tests" / "test_a.py"
    path.write_text(PY.replace("def test_total", "@pytest.mark.skip\ndef test_total"), encoding="utf-8")
    report = guard.run_guard(repo, lookups=False, budget_s=30, settled=False)
    assert "warn: 1 test that ran is now skipped: test_total. (tests/test_a.py)" in guard.render_report(report)


def test_a_test_name_written_in_an_unchanged_file_is_not_called_removed(repo):
    assert weakened.find_names(repo, ["test_total", "test_gone"]) == {"test_total"}


HOSTILE = ["=/" * 120_000, "(/[" * 80_000, '"' * 200_000, "'\\" * 100_000, "`" * 99_999, "/*" * 100_000, "it(" * 80_000,
           "it.x" * 60_000, "(" * 200_000, "describe.skip(" * 16_000, "#[test]\n" * 25_000, "@Test\n" * 30_000,
           "[Fact]\n" * 28_000, " " * 200_000, "\n" * 200_000, "a" * 200_000, "func " * 40_000, "@A(" * 60_000, "@A((a" * 40_000, "@A(((b)" * 30_000, ("@A(" * 300 + "\n") * 200, "@a" * 90_000,
           "class A\n" * 25_000, "@Disabled\nclass A\n" * 10_000, "@Disabled class A {" * 9_000, ("[a" * 400 + "\n") * 200, "|| " * 60_000]  # fmt: skip


@pytest.mark.parametrize("name", ["a.test.ts", "a_test.go", "src/lib.rs", "ATest.java", "ATests.cs", "a_spec.rb", "ATest.php",
                                  "ATests.swift", "tests/test_a.py", ".github/workflows/ci.yml"])  # fmt: skip
def test_no_crafted_file_takes_long(name):
    """Read in a hook with a 2 s stop. The limit is generous for slow CI machines: a quadratic pattern takes far longer."""
    import time

    for text in HOSTILE:
        started = time.monotonic()
        weakened.read_file(name, text.encode(), True)
        assert time.monotonic() - started < 3, (name, text[:20])


def test_only_the_tests_own_assertions_are_counted():
    go = 'func TestA(t *testing.T) {\n\terr := fmt.Errorf("x")\n\tt.Fatal(err.Error())\n}\n\nfunc helper(t *testing.T) {\n\tassert.Nil(t, nil)\n}\n'
    facts = weakened.read_file("a_test.go", go.encode(), True)
    assert facts.tests["TestA"].asserts == 1


# Review findings on the first version, one test each.


def test_assertions_of_a_nested_helper_are_not_the_tests():
    nested = "def test_a():\n    def helper():\n        assert False\n    assert True\n"
    assert kinds({"tests/test_a.py": nested}, {"tests/test_a.py": "def test_a():\n    assert True\n"}) == []


@pytest.mark.parametrize("head", ["if X:\n    pass\nelse:\n", "try:\n    pass\nexcept E:\n", "try:\n    pass\nfinally:\n"])
def test_tests_defined_in_any_suite_are_seen(head):
    text = head + "    def test_kept():\n        assert 1\n"
    assert kinds({"tests/test_a.py": text}, {"tests/test_a.py": "X = 1\n"}) == ["removed"]


SAME_LINE = [
    ("ATest.java", "class ATest {\n  @Test void adds() {\n    assertEquals(1, 1);\n    assertEquals(2, 2);\n  }\n}\n", "@Test void", '@Disabled("x") @Test void'),
    ("ATests.cs", "class A {\n  [Fact] public void adds()\n  {\n    Assert.Equal(1, 1);\n    Assert.True(true);\n  }\n}\n", "[Fact]", '[Fact(Skip = "x")]'),
    ("ATests.swift", "@Test\nfunc adds() {\n    #expect(1 == 1)\n    #expect(true)\n}\n", "@Test", '@Test(.disabled("x"))'),
    ("src/lib.rs", "#[test] fn adds() {\n    assert!(true);\n    assert_eq!(1, 1);\n}\n", "#[test]", "#[test] #[ignore]"),
]  # fmt: skip


@pytest.mark.parametrize("path, text, old, new", SAME_LINE, ids=[row[0] for row in SAME_LINE])
def test_annotations_on_the_same_line_or_the_one_above(path, text, old, new):
    case = weakened.read_file(path, text.encode(), True).tests["adds"]
    assert (case.asserts, case.skipped) == (2, False)
    assert kinds({path: text}, {path: text.replace(old, new)}) == ["skipped"]


def test_an_annotation_over_several_lines():
    text = "class A {\n  @ParameterizedTest\n  @CsvSource({\n    \"1, 2\",\n    \"3, 4\"\n  })\n  void adds(int a, int b) {\n    assertTrue(a < b);\n  }\n}\n"
    assert weakened.read_file("ATest.java", text.encode(), True).tests["adds"].asserts == 1


@pytest.mark.parametrize("path, text, mark", [
    ("ATest.java", "class ATest {\n  @Test\n  void adds() {\n    assertEquals(1, 1);\n  }\n}\n", '@Disabled("x")\n'),
    ("ATest.kt", "class ATest(val a: Int) {\n  @Test\n  fun adds() {\n    assertEquals(1, 1)\n  }\n}\n", "@Ignore\n"),
    ("ATests.cs", "class A {\n  [Test]\n  public void adds() {\n    Assert.True(true);\n  }\n}\n", '[Ignore("x")]\n'),
])  # fmt: skip
def test_a_skip_on_the_class_skips_its_tests(path, text, mark):
    assert kinds({path: text}, {path: mark + text}) == ["skipped"]
    other = text.replace("class A", "class B").replace("adds", "subtracts")
    found, _ = compare({path: text + other}, {path: mark + text + other})
    assert found[0].names == ("adds",)  # the class below still runs


def test_kotlin_names_in_backticks():
    one = "class ATest {\n  @Test\n  fun `adds two numbers`() {\n    assertEquals(3, add(1, 2))\n  }\n"
    two = "  @Test\n  fun `subtracts two numbers`() {\n    val x = 1\n    assertTrue(sub(x, 1) == 0)\n  }\n"
    found, _ = compare({"ATest.kt": one + two + "}\n"}, {"ATest.kt": one + "}\n"})
    assert [(f.kind, f.names) for f in found] == [("removed", ("subtracts two numbers",))]


@pytest.mark.parametrize("path, test, helper", [
    ("a.test.ts", 'it("adds", () => {\n  expect(1).toBe(1);\n});\n', "function check() {\n  expect(2).toBe(2);\n}\n"),
    ("a_spec.rb", 'it "adds" do\n  expect(1).to eq(1)\nend\n', "def check\n  expect(2).to eq(2)\nend\n"),
])  # fmt: skip
def test_a_helper_below_a_test_is_not_the_test(path, test, helper):
    assert weakened.read_file(path, (test + helper).encode(), True).tests["adds"].asserts == 1
    assert kinds({path: test + helper}, {path: test}) == []


def test_a_python_config_file_is_also_python():
    assert kinds({"noxfile.py": "import nox\n"}, {"noxfile.py": "import nox  # type: ignore\n"}) == ["silenced"]


def test_a_different_test_with_a_similar_name_does_not_hide_a_removal():
    old = "def test_parse_v1():\n    tree = parse('a b c')\n    assert tree.children == ['a', 'b', 'c']\n    assert tree.depth == 1\n"
    new = "def test_parse_v2():\n    assert True\n"
    assert kinds({"tests/test_a.py": old}, {"tests/test_a.py": new}) == ["removed"]


def test_comparing_long_repetitive_tests_is_quick():
    import time

    def long(name, line):
        return f"def {name}():\n" + f"    {line}\n" * 8000

    started = time.monotonic()
    compare({"tests/test_a.py": long("test_old", "assert True")}, {"tests/test_a.py": long("test_new", "assert True")})
    compare({"tests/test_a.py": long("test_old", "assert True")}, {"tests/test_a.py": long("test_new", "assert 1 ")})
    assert time.monotonic() - started < 3


def test_no_removal_is_claimed_when_time_ran_out_while_matching():
    # The two files are read; then the time is up before the first pair of tests is compared.
    answers = iter([False])
    found, _ = weakened.compare(
        {"tests/test_a.py": PY.encode()}, {"tests/test_a.py": b"def test_x():\n    pass\n"}, _is_test_path, None,
        lambda: next(answers, True),
    )  # fmt: skip
    assert "removed" not in [f.kind for f in found]


def test_an_unread_rust_file_may_hold_the_moved_test():
    text = "#[test]\nfn old_name() {\n    assert!(true);\n}\n"
    found, unread = weakened.compare({"src/old.rs": text.encode()}, {"src/new.rs": b"\0"}, _is_test_path)
    assert found == [] and unread == ["src/new.rs"]


def test_a_test_moved_and_skipped_is_reported_where_it_is_now():
    skipped = PY.replace("def test_total", "@pytest.mark.skip\ndef test_total")
    found, _ = compare({"tests/test_a.py": PY}, {"tests/test_b.py": skipped})
    assert [(f.kind, f.where, f.names) for f in found] == [("skipped", "tests/test_b.py", ("test_total",))]


def test_coverage_minimums_are_matched_by_line_not_by_order():
    path = ".github/workflows/ci.yml"
    job = "  {name}:\n    steps:\n      - run: pytest {name} --cov-fail-under={n}\n"
    a, b, c = job.format(name="a", n=90), job.format(name="b", n=70), job.format(name="c", n=80)
    assert kinds({path: a + b}, {path: b + a}) == []
    found, _ = compare({path: a + b}, {path: job.format(name="a", n=50) + b + c})
    assert [f.message for f in found] == ["coverage minimum lowered from 90 to 50."]


def _notes(repo):
    return guard.run_guard(repo, lookups=False, budget_s=30)


def test_a_test_file_replaced_by_a_link_is_not_called_removed(repo):
    path = repo / "tests" / "test_a.py"
    path.rename(repo / "tests" / "source.txt")
    try:
        path.symlink_to("source.txt")
    except OSError:
        pytest.skip("symlinks cannot be created here")
    report = _notes(repo)
    assert not [f for f in report.findings if f.check == "weakened"]
    assert any("test file(s) could not be read" in n for n in report.not_checked)


def test_an_unreadable_settings_file_is_named_as_not_checked(repo):
    (repo / "pyproject.toml").write_bytes(b"\0\1")
    assert any("1 other file(s) could not be read" in n for n in _notes(repo).not_checked)


def test_mochas_default_folder_counts_as_tests(repo):
    text = 'it("adds", () => {\n  expect(1).to.equal(1);\n});\n'
    (repo / "test").mkdir()
    (repo / "test" / "math.js").write_text(text, encoding="utf-8")
    (repo / "package.json").write_text('{"scripts": {"test": "mocha"}}', encoding="utf-8")
    for args in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "mocha"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    (repo / "test" / "math.js").write_text(text.replace("it(", "it.skip("), encoding="utf-8")
    assert "1 test that ran is now skipped: adds." in [f.message for f in _notes(repo).findings]


def test_dependency_findings_stay_first_in_the_report():
    found = tuple(guard.Finding(check, "warn", check, "") for check in ("weakened", "dependencies"))
    assert guard.render_report(guard.GuardReport(found, ())).startswith("warn: dependencies")


def test_many_tests_removed_while_many_are_added_are_still_reported():
    def suite(word, count):
        return "".join(f"def test_{word}_{i}():\n    value = {word}({i})\n    assert value == '{word}{i}'\n\n\n" for i in range(count))

    found, _ = compare({"tests/test_a.py": suite("alpha", 60)}, {"tests/test_b.py": suite("omega", 60)})
    assert [(f.kind, len(f.names)) for f in found] == [("removed", 60)]


def test_a_test_named_function_inside_a_helper_is_not_collected():
    real = "def test_real():\n    assert 1\n"
    helper = "\n\ndef helper():\n    def test_not_collected():\n        assert 1\n"
    assert kinds({"tests/test_a.py": real + helper}, {"tests/test_a.py": real}) == []


@pytest.mark.parametrize("path, text, old, new", [
    ("ATests.cs", "class A {\n  [Fact]\n  public void Adds() {\n    Assert.True(true);\n  }\n}\n", "[Fact]", '[Fact(\n    Skip = "later"\n  )]'),
    ("ATests.swift", "@Test\nfunc adds() {\n    #expect(true)\n}\n", "@Test", '@Test(\n    .disabled("later")\n)'),
])  # fmt: skip
def test_a_skip_on_a_later_line_of_an_annotation(path, text, old, new):
    assert kinds({path: text}, {path: text.replace(old, new)}) == ["skipped"]


def test_a_renamed_long_test_with_a_reformatted_start_is_not_removed():
    head = "".join(f"    v{i} = {i}\n" for i in range(60))
    tail = "".join(f"    w{i} = {i}\n" for i in range(140)) + "    assert w1 == 1\n"
    before = "def test_old_behavior():\n" + head + tail
    after = "def test_fresh_contract():\n" + head.replace(" = ", "=") + tail
    assert kinds({"tests/test_a.py": before}, {"tests/test_a.py": after}) == []


def test_a_moved_test_is_not_mixed_up_with_another_of_its_name():
    def suite(cls, value, mark=""):
        return f"class {cls}:\n{mark}    def test_shared(self):\n        assert {value}() == '{value}'\n"

    other = suite("TestB", "beta", "    @pytest.mark.skip\n")
    assert kinds({"tests/test_a.py": suite("TestA", "alpha")},
                 {"tests/test_b.py": other, "tests/test_c.py": suite("TestA", "alpha")}) == []  # fmt: skip


def test_many_moved_tests_of_one_name_are_paired_quickly():
    """Comparing such pairs by character, with no deadline, kept the post-edit hook from saying anything."""
    import time

    def suite(word, count=60):
        return "".join(f"class Test{word}{i}:\n    def test_shared(self):\n        value = '{word * 190}'\n        assert value\n\n\n" for i in range(count))

    for settled in (True, False):
        started = time.monotonic()
        found, _ = weakened.compare({"tests/test_a.py": suite("ab").encode()}, {"tests/test_b.py": suite("ba").encode()}, _is_test_path, settled=settled)
        assert found == [] and time.monotonic() - started < 2


def test_pairing_moved_tests_stops_when_the_time_is_up():
    case = weakened.TestCase("A.test_x", 1, False, "test_x", 0, "assert 1")
    other = weakened.TestCase("B.test_x", 1, True, "test_x", 0, "assert 2")
    assert weakened._same_title(case, [("b.py", other), ("c.py", case)], lambda: True) is None
    assert weakened._same_title(case, [("b.py", other), ("c.py", case)], lambda: False) == ("c.py", case)


def test_a_plain_helper_class_holds_no_tests():
    keep = "\n\ndef test_real():\n    assert real()\n"
    method = "    def test_x(self):\n        assert first(self)\n"
    gone = lambda head, rest="": kinds({"tests/test_a.py": f"{head}\n{method}{rest}{keep}"}, {"tests/test_a.py": keep})  # noqa: E731
    assert gone("class Helper:") == gone("class Helper(object):") == []
    for head in ("class TestIt:", "class It(unittest.TestCase):", "class It(OurCase):", "class ItMixin:"):
        assert gone(head) == ["removed"], head
    assert gone("class Shared:", "\n\nclass Real(Shared, TestCase):\n    pass\n") == ["removed"]


def test_a_body_on_the_line_of_the_def_is_compared():
    one = {"tests/test_a.py": "def test_alpha(): assert first()\n"}
    assert kinds(one, {"tests/test_a.py": "def test_beta(): assert second()\n"}) == ["removed"]
    assert kinds(one, {"tests/test_a.py": "def test_beta(): assert first()\n"}) == []


@pytest.mark.parametrize("call", ["test.only.each([1, 2])(", "test.only.each`\n  a\n  ${1}\n`(", "test.concurrent.only(", "describe.only.each([1])("])
def test_only_in_a_chain(call):
    other = 'test("b", () => {\n  expect(2).toBe(2);\n});\n'
    after = f'{call}"a", () => {{\n  expect(1).toBe(1);\n}});\n'
    assert "only" in kinds({"src/a.test.ts": other}, {"src/a.test.ts": other + after})


@pytest.mark.parametrize("table", ["([1, 2])", "`a ${1}`"])
def test_a_skipped_group_with_a_table(table):
    text = f'describe.each{table}("m", () => {{\n  it("adds", () => {{\n    expect(1).toBe(1);\n  }});\n}});\nit("b", () => {{\n  expect(2).toBe(2);\n}});\n'
    found, _ = compare({"src/a.test.ts": text}, {"src/a.test.ts": text.replace("describe.each", "describe.skip.each")})
    assert [(f.kind, f.names) for f in found] == [("skipped", ("adds",))]


def test_a_declaration_on_the_line_that_closes_its_annotation():
    body = " public void Adds()\n  {\n    Assert.Equal(1, 1);\n  }\n}\n"
    before = {"Tests/ATests.cs": "class ATests {\n  [Fact]" + body}
    after = {"Tests/ATests.cs": 'class ATests {\n  [Fact(\n    Skip = "later"\n  )]' + body}
    assert kinds(before, after) == ["skipped"]
    assert kinds(after, before) == []


def test_a_description_is_no_command():
    text = '[project]\nname = "x"\ndescription = "Explains shells"\n'
    assert kinds({"pyproject.toml": text}, {"pyproject.toml": text.replace("shells", "|| true")}) == []
    step = "    - name: Tests\n      run: pytest\n"
    ci = ".github/workflows/ci.yml"
    assert kinds({ci: step}, {ci: step.replace("Tests", "Tests || true")}) == []
    assert kinds({ci: step}, {ci: step.replace("pytest", "pytest || true")}) == ["ci"]


def test_reaching_the_pairing_limit_is_said(monkeypatch):
    monkeypatch.setattr(weakened, "_MAX_BODY_PAIRS", 1)
    suite = lambda word: "".join(f"def test_{word}_{i}():\n    assert {word}({i})\n\n\n" for i in range(3)).encode()
    gaps: list[str] = []
    found, _ = weakened.compare({"tests/test_a.py": suite("old")}, {"tests/test_a.py": suite("new")}, _is_test_path, gaps=gaps)
    assert found == [] and len(gaps) == 1 and "too many tests" in gaps[0]


def test_a_failed_name_lookup_is_said(repo, monkeypatch):
    (repo / "tests" / "test_a.py").unlink()
    assert [f.kind for f in weakened.check_change(repo, _change(repo))[0]] == ["removed"]
    monkeypatch.setattr(weakened, "find_names", lambda *_, **__: None)
    found, notes = weakened.check_change(repo, _change(repo))
    assert found == [] and any("git did not answer" in note for note in notes)


def test_a_renamed_test_that_lost_an_assertion():
    before = "def test_total():\n    a = 1\n    b = 2\n    c = total(a, b)\n    assert c == 3\n    assert c > 0\n"
    after = before.replace("test_total", "test_sum").replace("    assert c > 0\n", "")
    assert kinds({"tests/test_a.py": before}, {"tests/test_a.py": after}) == ["assertions"]
    rewritten = after.replace("assert c == 3", "assert c.value == 3")
    assert kinds({"tests/test_a.py": before}, {"tests/test_a.py": rewritten}) == []


def test_a_large_base_file_is_not_loaded(repo, monkeypatch):
    monkeypatch.setattr(weakened, "MAX_FILE_BYTES", 10)
    asked = []
    real = weakened.cat_file_batch
    monkeypatch.setattr(weakened, "cat_file_batch", lambda r, names, **k: asked.extend(names) or real(r, names, **k))
    (repo / "tests" / "test_a.py").unlink()
    found, notes = weakened.check_change(repo, _change(repo))
    assert asked == [] and found == [] and any("could not be read" in note for note in notes)


def test_a_name_git_cannot_be_asked_for_is_said(repo):
    path = repo / "tests" / "test_new\nline.py"
    try:
        path.write_text(PY, encoding="utf-8")
    except OSError:
        pytest.skip("such a name cannot be created here")
    for args in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    path.unlink()
    assert any("could not be read" in note for note in weakened.check_change(repo, _change(repo))[1])
