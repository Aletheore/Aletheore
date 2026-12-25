import pytest

from aletheore.static_analysis import test_assertion_scanner
from aletheore.static_analysis.test_assertion_scanner import check_test_assertions


@pytest.mark.parametrize(
    ("extension", "source", "language"),
    [
        ("py", "def test_empty():\n    pass\n\ndef test_asserts():\n    assert True\n", "python"),
        ("js", "test('empty', () => {});\ntest('asserts', () => { expect(true).toBe(true); });\n", "javascript"),
        ("ts", "test('empty', () => {});\ntest('asserts', () => { expect(true).toBe(true); });\n", "typescript"),
        ("go", "package sample\nimport \"testing\"\nfunc TestEmpty(t *testing.T) {}\nfunc TestAssert(t *testing.T) { t.Errorf(\"no\") }\n", "go"),
        ("rs", "#[cfg(test)] mod tests { #[test] fn empty_test() {} #[test] fn assert_test() { assert!(true); } }\n", "rust"),
        ("java", "class Sample { @Test void emptyTest() {} @Test void assertTest() { assertTrue(true); } }\n", "java"),
        ("kt", "class Sample {\n@Test\nfun emptyTest() {}\n@Test\nfun assertTest() { assertTrue(true) }\n}\n", "kotlin"),
        ("rb", "def test_empty; end\ndef test_assert; assert true; end\n", "ruby"),
        ("php", "<?php class Sample { public function testEmpty() {} public function testAssert() { self::assertTrue(true); } }\n", "php"),
        ("c", "void test_empty(void) {}\nvoid test_assert(void) { assert(1); }\n", "c"),
        ("cpp", "void test_empty() {}\nvoid test_assert() { EXPECT_TRUE(true); }\n", "cpp"),
        ("cs", "class Sample { [Fact] void EmptyTest() {} [Fact] void AssertTest() { Assert.True(true); } }\n", "csharp"),
        ("swift", "func testEmpty() {}\nfunc testAssert() { XCTAssertTrue(true) }\n", "swift"),
    ],
)
def test_detects_assertion_free_test_functions_in_all_supported_languages(tmp_path, extension, source, language):
    tests = tmp_path / "tests"
    tests.mkdir()
    suffix = "_test.go" if extension == "go" else f".{extension}"
    file_name = "sample" + suffix if extension == "go" else f"test_sample{suffix}"
    (tests / file_name).write_text(source, encoding="utf-8")

    result = check_test_assertions(tmp_path)

    assert result["languages_checked"] == [language]
    assert len(result["findings"]) == 1, result
    assert result["findings"][0]["rule_id"] == "test-function-without-assertion"
    expected_line = 3 if language == "go" else 2 if language == "kotlin" else 1
    assert result["findings"][0]["line"] == expected_line


def test_ignores_assertion_words_in_comments_and_string_literals(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_strings.py").write_text(
        "def test_documentation_only():\n"
        "    # assert True\n"
        "    text = 'assertTrue(expect(value))'\n"
        "    print(text)\n",
        encoding="utf-8",
    )

    findings = check_test_assertions(tmp_path)["findings"]

    assert len(findings) == 1
    assert findings[0]["line"] == 1


@pytest.mark.parametrize(
    ("extension", "source"),
    [
        ("py", "def test_expected_error():\n    with pytest.raises(ValueError):\n        parse('bad')\n"),
        ("py", "def test_unittest_assertion():\n    self.assertEqual(1, 1)\n"),
        ("py", "def test_helper_assertion():\n    _assert_clean_error(run(), 'bad')\n"),
        ("js", "test('node assertion', () => { assert.deepEqual([1], [1]); });\n"),
        ("js", "test('jest matcher', () => { expect(value).toHaveBeenCalled(); });\n"),
        ("go", "func TestRequire(t *testing.T) { require.NoError(t, err) }\n"),
        ("go", "func TestStandardLibraryError(t *testing.T) { t.Error(\"bad\") }\n"),
        ("rb", "it 'uses an RSpec matcher' do\n  expect(1).to eq(1)\nend\n"),
        ("cpp", "void test_catch2() { CHECK(1 == 1); }\n"),
    ],
)
def test_recognizes_common_framework_assertion_forms(tmp_path, extension, source):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / f"test_framework.{extension}").write_text(source, encoding="utf-8")

    assert check_test_assertions(tmp_path)["findings"] == []


@pytest.mark.parametrize("source", [
    "it('status', () => { return request(server).get('/').expect(404); });\n",
    "it('status', () => { return supertest(server).post('/').expect(204); });\n",
    "it('helper assertion', () => { expectNackedOnDeliveryChannelOnly(message); });\n",
    "it.each([['never', () => NEVER]])('rejects %s', async (_, make) => {\n"
    "  await expect(make()).rejects.toThrow();\n"
    "});\n",
])
def test_recognizes_supertest_and_named_expect_helpers_without_treating_each_data_as_test(tmp_path, source):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "sample.test.ts").write_text(source, encoding="utf-8")

    assert check_test_assertions(tmp_path)["findings"] == []


def test_skips_test_shaped_source_fixtures(tmp_path):
    fixtures = tmp_path / "tests" / "fixtures"
    fixtures.mkdir(parents=True)
    (fixtures / "test_example.py").write_text("def test_example():\n    pass\n", encoding="utf-8")

    assert check_test_assertions(tmp_path)["findings"] == []


def test_plain_expectation_without_a_matcher_is_not_an_assertion(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "sample.test.js").write_text(
        "test('missing matcher', () => { expect(value); });\n", encoding="utf-8"
    )

    assert len(check_test_assertions(tmp_path)["findings"]) == 1


def test_reports_unparseable_test_sources_as_partial_coverage(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_invalid.py").write_bytes(b"def test_broken(:\n pass\n")

    result = check_test_assertions(tmp_path)

    assert result["findings"] == []
    assert any("syntax errors" in reason for reason in result["tools_skipped"])


def test_non_test_source_is_not_flagged(tmp_path):
    (tmp_path / "service.py").write_text("def helper():\n    return 1\n", encoding="utf-8")

    assert check_test_assertions(tmp_path)["findings"] == []


def test_test_assertions_scan_large_files_past_per_file_and_total_limits(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    for index in range(17):
        (tests / f"test_large_{index}.py").write_text(
            "#" + ("x" * (2 * 1024 * 1024)) + "\ndef test_empty():\n    pass\n",
            encoding="utf-8",
        )
    result = check_test_assertions(tmp_path)
    assert len(result["findings"]) == 17
    assert result["tools_skipped"] == []


def test_test_assertions_cache_reuses_unchanged_file_and_invalidates_changed_content(tmp_path, monkeypatch):
    (tmp_path / ".aletheore").mkdir()
    tests = tmp_path / "tests"
    tests.mkdir()
    source = tests / "test_cache.py"
    source.write_text("def test_empty():\n    pass\n", encoding="utf-8")
    original = test_assertion_scanner._analyze_file
    analyzed = []

    def counting_analyze(path, relative):
        analyzed.append(relative)
        return original(path, relative)

    monkeypatch.setattr(test_assertion_scanner, "_analyze_file", counting_analyze)
    first = check_test_assertions(tmp_path)
    assert len(first["findings"]) == 1
    assert analyzed == ["tests/test_cache.py"]

    analyzed.clear()
    second = check_test_assertions(tmp_path)
    assert len(second["findings"]) == 1
    assert analyzed == []

    source.write_text("def test_empty():\n    assert True\n", encoding="utf-8")
    third = check_test_assertions(tmp_path)
    assert third["findings"] == []
    assert analyzed == ["tests/test_cache.py"]
