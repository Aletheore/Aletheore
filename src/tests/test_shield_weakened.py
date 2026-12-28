"""Shield's weakened-checks comparison: what it reports, and the ordinary edits it must stay silent about."""

import subprocess

import pytest

from aletheore.shield import guard, weakened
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
           "[Fact]\n" * 28_000, " " * 200_000, "\n" * 200_000, "a" * 200_000, "func " * 40_000, "|| " * 60_000]  # fmt: skip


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
