"""Find test functions with no recognizable assertion or failure check."""

from __future__ import annotations

import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files
from aletheore.static_analysis.native_file_cache import cached_findings

_MAX_TEST_FILES = 5_000
_NON_TEST_FIXTURE_DIRS = {"fixture", "fixtures", "testdata", "golden", "snapshots"}
_FUNCTION_NODES = {
    "function_definition", "function_declaration", "function_item", "method_declaration", "method",
    "arrow_function", "function_expression", "function",
}
_TEST_NAME = re.compile(r"(?i)^(?:test|tests|it)_?[a-z0-9_$]*$")
_TEST_ANNOTATION = re.compile(r"(?im)(?:#\s*\[\s*test\s*\]|@(?:org\.junit\.)?Test\b|\[(?:Fact|Theory|Test|TestMethod)\])")
_TEST_CALLBACK = re.compile(r"(?is)\b(?:test|it)(?:\.(?:only|skip|each))?\s*\([^)]{0,160},\s*$")
_RUBY_TEST_CALLBACK = re.compile(r"(?im)\b(?:it|specify)\s+(['\"]).{0,160}\1\s+do\s*$")
_ASSERTION_NAME = re.compile(
    r"(?i)(?:^|[.:>_])(?:assert[a-z0-9_]*|should(?:be|equal|notbe|notcontain|contain|match|raise|throw)?|"
    r"verify[a-z0-9_]*|fail[a-z0-9_]*|expect[A-Z][A-Za-z0-9_]*|xctassert[a-z0-9_]*|(?:eq|eql|include|raise_error)|"
    r"to(?:be|equal|contain|match|have|throw)[a-z0-9_]*|"
    r"(?:EXPECT|ASSERT|CHECK|REQUIRE|TEST_ASSERT)_[A-Z0-9_]+)$"
)
_ASSERT_OBJECT_METHOD = re.compile(r"(?i)(?:^|[.:])(?:assert|require)\.[A-Za-z_]\w*$")
_CATCH_ASSERTION = re.compile(r"(?i)^(?:CHECK|REQUIRE)(?:_[A-Z0-9_]+)?$")
_ASSERT_MODULE_METHOD = re.compile(
    r"(?i)(?:^|[.:])assert\.(?:ok|fail|equal|notEqual|deepEqual|notDeepEqual|strictEqual|notStrictEqual|"
    r"match|doesNotMatch|throws|doesNotThrow|rejects|ifError|contains|notContains)$"
)
_EXPECTED_FAILURE_CALL = re.compile(r"(?i)(?:^|[.:])(?:raises|throws|rejects)$")
_SUPERTEST_HTTP_EXPECT = re.compile(r"(?is)\b(?:request|supertest|agent)\s*\(.*")
_DOTNET_ASSERTION = re.compile(r"(?i)(?:^|\.)(?:Assert|Assertions)\.(?:True|False|Equal|NotEqual|Null|NotNull|Same|NotSame|That|Throws|ThrowsAsync|Contains|DoesNotContain|Fail)$")
_CALL_NODES = {"call", "call_expression", "method_invocation", "invocation_expression", "function_call_expression",
               "member_call_expression", "scoped_call_expression", "macro_invocation", "command_call"}


def _is_test_file(path: Path) -> bool:
    parts = [part.lower() for part in path.parts]
    name = path.name.lower()
    # Test-shaped source snippets are common in fixture corpora and are not
    # executable test cases. Treating them as tests creates noisy findings
    # for intentionally vulnerable examples and parser inputs.
    if any(part in _NON_TEST_FIXTURE_DIRS for part in parts[:-1]):
        return False
    return (
        any(part in {"test", "tests", "__tests__", "spec", "specs"} for part in parts[:-1])
        or bool(re.search(r"(?:^|[._-])(?:test|spec)(?:[._-]|$)", name))
        or name.startswith("test_")
    )


def _node_text(node, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _function_name(node, source: bytes) -> str:
    name = node.child_by_field_name("name")
    if name is not None:
        return _node_text(name, source).strip("`\"'")
    declarator = node.child_by_field_name("declarator")
    if declarator is not None:
        stack = [declarator]
        while stack:
            child = stack.pop()
            if child.type in {"identifier", "field_identifier", "operator_name"}:
                return _node_text(child, source)
            stack.extend(reversed(child.named_children))
    return ""


def _is_test_node(node, source: bytes, language: str, name: str) -> bool:
    if _TEST_NAME.match(name) or (language == "go" and name.startswith("Test")):
        return True
    if language in {"rust", "java", "kotlin", "csharp", "php"} and _TEST_ANNOTATION.search(_node_text(node, source)):
        return True
    prefix = source[max(0, node.start_byte - 384):node.start_byte].decode("utf-8", errors="ignore")
    if language in {"rust", "java", "kotlin", "csharp", "php"} and _TEST_ANNOTATION.search(prefix):
        return True
    if language in {"javascript", "typescript"}:
        # In `it.each([[label, () => value]])(title, callback)`, callbacks in
        # the data table are not tests. Only the callback passed as an
        # argument to the invocation may be classified through the test-name
        # prefix heuristic.
        parent = node.parent
        while parent is not None and parent.type == "parenthesized_expression":
            parent = parent.parent
        if parent is not None and parent.type == "arguments" and _TEST_CALLBACK.search(prefix):
            return True
    if language == "ruby" and _TEST_CALLBACK.search(prefix):
        return True
    if language == "ruby" and _RUBY_TEST_CALLBACK.search(prefix):
        return True
    return False


def _contains_assertion(node, source: bytes, language: str) -> bool:
    if language == "python":
        stack = [node]
        while stack:
            current = stack.pop()
            if current.type == "assert_statement":
                return True
            stack.extend(current.named_children)
    stack = [node]
    while stack:
        current = stack.pop()
        if current.type in _CALL_NODES:
            target = (
                current.child_by_field_name("function")
                or current.child_by_field_name("name")
                or current.child_by_field_name("method")
                or current.child_by_field_name("macro")
                or (current.named_children[0] if current.named_children else None)
            )
            text = _node_text(target, source) if target is not None else _node_text(current, source)
            if current.type == "macro_invocation":
                macro = re.match(r"\s*([A-Za-z_]\w*)\s*!", text)
                if macro:
                    text = macro.group(1)
            if (
                _ASSERTION_NAME.search(text)
                or _ASSERT_OBJECT_METHOD.search(text)
                or (language in {"c", "cpp"} and _CATCH_ASSERTION.fullmatch(text))
                or _ASSERT_MODULE_METHOD.search(text)
                or _EXPECTED_FAILURE_CALL.search(text)
                or _DOTNET_ASSERTION.search(text)
            ):
                return True
            if language in {"javascript", "typescript"}:
                expression = _node_text(current, source)
                if (_SUPERTEST_HTTP_EXPECT.search(expression)
                        and re.search(r"\.(?:get|post|put|patch|delete|head|options)\s*\(", expression)
                        and re.search(r"\.expect\s*\(", expression)):
                    return True
            if language == "go" and re.search(r"\b\w+\.\s*(?:Error|Errorf|Fatal|Fatalf|Fail|FailNow)\b", text):
                return True
            if current.type == "macro_invocation" and _ASSERTION_NAME.search(text):
                return True
        elif language == "kotlin" and current.type == "identifier" and re.fullmatch(
            r"(?:shouldBe|shouldEqual|shouldNotBe|shouldContain|shouldThrow)", _node_text(current, source)
        ):
            return True
        stack.extend(current.named_children)
    return False


def _analyze_file(path: Path, relative: str) -> tuple[list[dict], str | None]:
    language_info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
    if language_info is None:
        return [], None
    source = read_bytes_or_none(path)
    if source is None:
        return [], "test source could not be read"
    language, grammar = language_info
    tree = Parser(grammar).parse(source)
    if tree.root_node.has_error:
        return [], "syntax errors prevent reliable test-body analysis"
    findings: list[dict] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type in _FUNCTION_NODES or (language == "ruby" and node.type in {"block", "do_block"}):
            name = _function_name(node, source)
            if _is_test_node(node, source, language, name):
                body = node.child_by_field_name("body") or node
                if not _contains_assertion(body, source, language):
                    line = source[:node.start_byte].count(b"\n") + 1
                    findings.append({
                        "tool": "test_assertions",
                        "rule_id": "test-function-without-assertion",
                        "severity": "minor",
                        "type": "code_smell",
                        "path": relative,
                        "line": line,
                        "message": "This test function has no recognizable assertion or explicit failure check; verify that it can fail when behavior is wrong.",
                        "hint": True,
                    })
        stack.extend(reversed(node.named_children))
    return findings, None


def check_test_assertions(repo_path: Path) -> dict:
    repo = Path(repo_path).resolve()
    findings: list[dict] = []
    skipped: list[str] = []
    candidates = []
    capped = False
    for path in _iter_source_files(repo):
        language_info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
        if language_info is not None and _is_test_file(path):
            if len(candidates) >= _MAX_TEST_FILES:
                capped = True
                break
            candidates.append((path, path.relative_to(repo).as_posix()))
    jobs = candidates
    result = cached_findings(
        repo,
        kind="static_test_assertions",
        module_file=__file__,
        jobs=jobs,
        analyze=_analyze_file,
        failure_label="test assertion",
    )
    findings.extend(result["findings"])
    skipped.extend(result["tools_skipped"])
    if capped:
        skipped.append(f"test assertion review reached its {_MAX_TEST_FILES}-file cap")
    unreadable = {
        item.split(": ", 1)[0]
        for item in skipped
        if item.endswith(": test source could not be read")
    }
    checked_languages = {
        LANGUAGE_BY_EXTENSION[path.suffix.lower()][0]
        for path, relative in jobs if relative not in unreadable
    }
    return {
        "checked": True,
        "findings": findings,
        "tools_skipped": skipped[:100],
        "languages_checked": sorted(checked_languages),
    }
