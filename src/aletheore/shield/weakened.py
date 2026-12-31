"""Did the change weaken the checks that judge it? Tests removed or skipped, assertions dropped, warnings silenced.

A coding agent that cannot make a check pass sometimes changes the check. The test run is green afterwards, so nothing
else in Shield (or in the agent's own report) shows it. This compares the text of the changed files before and after
and states what it counted:

- a test that existed is gone: no changed file holds one of that name or with much the same body, and the name is nowhere
  else in the repository's code (so a moved or renamed test is not reported);
- a test that ran is now always skipped, or `.only` makes the rest of its file not run;
- a test that is still there lost assertions, and its file as a whole has fewer than before (so splitting one test into
  two is not reported, nor is folding assertions into a parametrized test or a loop);
- more comments that silence a type checker, linter or coverage tool, more CI steps allowed to fail, a lower coverage
  minimum.

None of these is wrong in itself: a test of a removed feature should go. The findings say what happened, never why.
Conditional skips (`skipif`, a skip inside an `if`) are not reported. No code is run and no model is called. Python is
read with `ast` and `tokenize`; other languages with a small lexer that blanks strings and comments, so the word
`it.skip(` inside a string does not count.
"""

from __future__ import annotations

import ast
import functools
import io
import re
import tokenize
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from aletheore.shield.changes import ChangeSet
from aletheore.shield.gitutil import UNLIMITED, Budget, cat_file_batch, object_sizes, run_git

MAX_FILE_BYTES = 512 * 1024
MAX_FILES = 300
_NAMES_SHOWN = 4
_SAME_BODY = 0.6
_SAME_NAME = 0.8  # test_version_is_0_24_0 became test_version_is_0_25_0
_SAME_TEXT = 0.5
_BODY_CHARS = 400
_NAME_CHARS = 120
_MAX_BODY_PAIRS = 50_000  # the time budget ends it sooner

_LANG = {
    ".py": "py", ".pyi": "py",
    ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js", ".ts": "js", ".tsx": "js", ".mts": "js", ".cts": "js",
    ".vue": "js", ".svelte": "js",
    ".go": "go", ".rs": "rs", ".java": "jvm", ".kt": "jvm", ".kts": "jvm", ".cs": "cs", ".rb": "rb", ".php": "php",
    ".swift": "swift",
}  # fmt: skip
_CONFIG = re.compile(
    r"(?:^|/)(?:\.github/(?:workflows|actions)/.+\.ya?ml|\.gitlab-ci\.yml|pyproject\.toml|setup\.cfg|tox\.ini|pytest\.ini"
    r"|\.coveragerc|noxfile\.py|Makefile|package\.json)$"
)


@dataclass(frozen=True)
class TestCase:
    __test__ = False  # not a pytest class
    name: str
    asserts: int
    skipped: bool
    title: str  # the name as written: no class prefix, no "(2)" for a second test of the same name
    spread: int  # parametrize markers and loops: more of them can explain fewer assertions
    body: str


@dataclass
class FileFacts:
    tests: dict[str, TestCase] = field(default_factory=dict)
    only: int = 0
    silenced: Counter = field(default_factory=Counter)
    allowed_to_fail: int = 0
    minimums: list[tuple[str, float]] = field(default_factory=list)  # the setting's line without its number, and the number


@dataclass(frozen=True)
class Weakening:
    kind: str  # "removed" | "skipped" | "only" | "assertions" | "silenced" | "ci" | "minimum"
    message: str
    where: str
    names: tuple[str, ...] = ()


def relevant(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in _LANG or bool(_CONFIG.search(path))


# --------------------------------------------------------------------------------------------------
# Silencing comments
# --------------------------------------------------------------------------------------------------

_SILENCERS = (
    ("type: ignore", re.compile(r"#\s*(?:type|pyright|mypy|ty):\s*ignore\b")),
    ("noqa", re.compile(r"#\s*(?:ruff:\s*|flake8:\s*)?noqa\b", re.I)),
    ("pylint: disable", re.compile(r"#\s*pylint:\s*disable\b")),
    ("no cover", re.compile(r"#\s*pragma:\s*no cover\b|(?:istanbul|c8|v8)\s+ignore\b")),
    ("nosec", re.compile(r"#\s*nosec\b")),
    ("@ts-ignore", re.compile(r"@ts-(?:ignore|nocheck|expect-error)\b")),
    ("eslint-disable", re.compile(r"\b(?:eslint|oxlint)-disable|\bbiome-ignore\b")),
    ("nolint", re.compile(r"//\s*nolint\b")),
    ("rubocop:disable", re.compile(r"#\s*rubocop:disable\b")),
    ("phpstan-ignore", re.compile(r"@(?:phpstan-ignore|psalm-suppress)\b")),
    ("NOSONAR", re.compile(r"\bNOSONAR\b")),
)
_SILENCING_CODE = (
    ("@SuppressWarnings", re.compile(r"@Suppress(?:Warnings)?\s*\("), {"jvm"}),
    ("#[allow]", re.compile(r"#!?\[allow\("), {"rs"}),
    ("#pragma warning disable", re.compile(r"#pragma\s+warning\s+disable\b"), {"cs"}),
)
_MAY_SILENCE = re.compile(
    r"ignore|noqa|pylint|no cover|nosec|@ts-|-disable|nolint|rubocop|@phpstan|@psalm|NOSONAR|@Suppress|\[allow|#pragma", re.I
)


def _count_silencers(comments: list[str], masked: str, lang: str) -> Counter:
    found: Counter = Counter()
    for comment in comments:
        for name, pattern in _SILENCERS:
            if pattern.search(comment):
                found[name] += 1
    for name, pattern, langs in _SILENCING_CODE:
        if lang in langs:
            count = len(pattern.findall(masked))
            if count:
                found[name] += count
    return found


# --------------------------------------------------------------------------------------------------
# Python
# --------------------------------------------------------------------------------------------------

_CHECK_CALL = re.compile(r"_*(?:assert|check|expect|verify|raises|warns|fail\b|must_)", re.I)


def _leaf(node: ast.AST) -> str:
    while isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Call):
        node = node.func
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _always_skips(node: ast.AST) -> bool:
    """`@pytest.mark.skip`, `@unittest.skip("...")`, an unconditional `xfail`; not `skipif` or `xfail(condition)`."""
    name = _dotted(node)
    if name in ("pytest.mark.skip", "mark.skip", "unittest.skip", "skip", "unittest.expectedFailure", "expectedFailure"):
        return True
    if name in ("pytest.mark.xfail", "mark.xfail"):
        return not (isinstance(node, ast.Call) and (node.args or any(k.arg == "condition" for k in node.keywords)))
    return False


_TEST_CLASS = re.compile(r"Test|Mixin|Base")
_PLAIN_BASES = {"object", "ABC", "Protocol", "NamedTuple", "Enum"}


def _may_hold_tests(node: ast.ClassDef, bases_here: set[str]) -> bool:
    """False for a plain helper class, whose `test_...` methods no runner collects. A class with a base may be a
    `unittest.TestCase` through it, and one that is used as a base or named like one lends its tests to others."""
    return (
        bool(_TEST_CLASS.search(node.name))
        or node.name in bases_here
        or any(_leaf(base) not in _PLAIN_BASES for base in node.bases)
    )


def _own_nodes(function: ast.AST):
    """The nodes of a function, without the bodies of functions and classes defined inside it."""
    stack = list(ast.iter_child_nodes(function))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            stack.extend(ast.iter_child_nodes(node))


def _python(text: str, is_test_file: bool) -> FileFacts:
    facts = FileFacts()
    comments = []
    if _MAY_SILENCE.search(text):
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type == tokenize.COMMENT:
                comments.append(token.string)
    facts.silenced = _count_silencers(comments, "", "py")
    if not is_test_file:
        return facts
    tree = ast.parse(text)
    bases_here = {_leaf(base) for node in ast.walk(tree) if isinstance(node, ast.ClassDef) for base in node.bases}

    def marks(body: list[ast.stmt]) -> bool:
        for statement in body:
            if isinstance(statement, ast.Assign) and any(_leaf(t) == "pytestmark" for t in statement.targets):
                value = statement.value
                values = value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]
                if any(_always_skips(v) for v in values):
                    return True
            if isinstance(statement, ast.Expr) and _dotted(statement.value) == "pytest.skip":
                return True
        return False

    def visit(body: list[ast.stmt], prefix: str, skipped: bool) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef):
                if not _may_hold_tests(node, bases_here):
                    continue
                here = skipped or marks(node.body) or any(_always_skips(d) for d in node.decorator_list)
                visit(node.body, f"{prefix}{node.name}.", here)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                asserts = spread = 0
                for inner in _own_nodes(node):
                    if isinstance(inner, ast.Assert):
                        asserts += 1
                    elif isinstance(inner, ast.Call) and _CHECK_CALL.match(_leaf(inner)):
                        asserts += 1
                    elif isinstance(inner, (ast.For, ast.AsyncFor, ast.While, ast.comprehension)):
                        spread += 1
                spread += sum(_leaf(d) == "parametrize" for d in node.decorator_list)
                own = any(_always_skips(d) for d in node.decorator_list) or any(
                    isinstance(s, ast.Expr) and _leaf(s.value) in ("skip", "skipTest", "xfail") and isinstance(s.value, ast.Call)
                    or isinstance(s, ast.Raise) and s.exc is not None and _leaf(s.exc) == "SkipTest"
                    for s in node.body
                )
                first = node.body[0]  # may be on the line of the `def`, whose name is not part of the body
                start = text_lines[first.lineno - 1].encode()[first.col_offset :].decode("utf-8", "replace")
                source = "\n".join([start, *text_lines[first.lineno : node.end_lineno]])
                name = prefix + node.name
                facts.tests[name] = TestCase(name, asserts, skipped or own, node.name, spread, source)
            elif not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):  # a test may be defined under if/else, try/except/finally or with
                for suite in ("body", "orelse", "finalbody"):
                    visit(getattr(node, suite, None) or [], prefix, skipped)
                for handler in getattr(node, "handlers", None) or []:
                    visit(handler.body, prefix, skipped)

    text_lines = text.split("\n")
    visit(tree.body, "", marks(tree.body))
    return facts


# --------------------------------------------------------------------------------------------------
# Other languages
# --------------------------------------------------------------------------------------------------

_TRIPLE = r'"""[\s\S]*?(?:"""|\Z)'
_DOUBLE = r'"(?:\\.|[^"\\\n])*"?'
_SINGLE = r"'(?:\\.|[^'\\\n])*'?"
_CHAR = r"'(?:\\[^\n']{1,10}|[^'\\\n])'"
_SLASHES = r"//[^\n]*|/\*[\s\S]*?(?:\*/|\Z)"
_HASH = r"#[^\n]*"
_BACKTICK = r"`(?:\\[\s\S]|[^`\\])*`?"
# A slash starts a regular expression only where a value may start; its quotes would otherwise open a string. The
# length is bounded so a line of nothing but slashes cannot take quadratic time (this runs inside a hook).
_JS_REGEX = r"(?<=[(,=:\[!&|?{};])[ \t]*/(?![/*])(?:\\.|[^/\\\n]){1,200}/[a-z]{0,8}"
_LEXERS = {
    "js": re.compile(f"(?P<c>{_SLASHES})|(?P<s>{_JS_REGEX}|{_BACKTICK}|{_DOUBLE}|{_SINGLE})"),
    "go": re.compile(f"(?P<c>{_SLASHES})|(?P<s>`[^`]*`?|{_DOUBLE}|{_CHAR})"),
    "rs": re.compile(f'(?P<c>{_SLASHES})|(?P<s>r#"[\\s\\S]*?(?:"#|\\Z)|"(?:\\\\[\\s\\S]|[^"\\\\])*"?|{_CHAR})'),
    "jvm": re.compile(f"(?P<c>{_SLASHES})|(?P<s>{_TRIPLE}|{_DOUBLE}|{_CHAR}|`[^`\\n]*`)"),
    "cs": re.compile(f'(?P<c>{_SLASHES})|(?P<s>{_TRIPLE}|@"(?:""|[^"])*"?|{_DOUBLE}|{_CHAR})'),
    "swift": re.compile(f"(?P<c>{_SLASHES})|(?P<s>{_TRIPLE}|{_DOUBLE})"),
    "rb": re.compile(f"(?P<c>{_HASH})|(?P<s>{_DOUBLE}|{_SINGLE})"),
    "php": re.compile(f"(?P<c>{_SLASHES}|#(?!\\[)[^\\n]*)|(?P<s>{_DOUBLE}|{_SINGLE})"),
}
_NOT_NEWLINE = re.compile(r"[^\n]")


def _mask(text: str, lang: str) -> tuple[str, list[str]]:
    """`text` with strings and comments blanked (same length, same lines), and the comments."""
    comments: list[str] = []

    def blank(match: re.Match) -> str:
        if match.lastgroup == "c":
            comments.append(match.group())
        return _NOT_NEWLINE.sub(" ", match.group())

    return _LEXERS[lang].sub(blank, text), comments


@dataclass(frozen=True)
class _Rules:
    """How a test looks in one language. Every pattern is matched against one line at a time (lines are cut at
    MAX_LINE), except `asserts` and `inner_skip`, which see one test's body; none may nest unbounded repeats."""

    start: re.Pattern  # the line that opens a test; "name" when the name is code, else it is the string that follows
    asserts: re.Pattern
    marker: re.Pattern | None = None  # an attribute line above `start` must match this for it to be a test
    marker_or_name: bool = False  # a name starting with "test" does as well as the marker
    skip: re.Pattern | None = None  # in the attribute lines, or in `start`'s "marks" group
    inner_skip: re.Pattern | None = None  # an unconditional skip as a statement of the body
    group_skip: re.Pattern | None = None  # skips every test inside the group it opens
    only: re.Pattern | None = None


MAX_LINE = 1000
_MAX_ATTRIBUTES = 12  # attribute lines looked at above a test
_GROUP = r"\((?:[^()\n]|\((?:[^()\n]|\([^()\n]*\))*\))*\)"  # round brackets, up to three deep
# One leading annotation: @Test, @Disabled("x"), [Fact(Skip = "x")], #[test]
_ATTRIBUTE = re.compile(rf"[ \t]*(?:@\w[\w.]*(?:{_GROUP}|(?![\w.(]))|#?!?\[[^\[\]\n]*\])")
_OPEN_ATTRIBUTE = re.compile(r"[ \t]*(?:@\w|#?\[)")  # one that goes on over the next lines
_TYPE = re.compile(r"[^\n(={]*\b(?:class|struct|object|record|actor|extension)[ \t]+\w")
_FUNCTION = r"[^\n(]*?\b(?P<name>\w+)[ \t]*(?:<[^>\n]*>)?[ \t]*\("
_CALLED = r"(?:(?:\.\w{1,20}){0,2}[ \t]*\(|\.each[ \t]*$)"  # `.each` before a table in backticks, which is blanked
_RULES = {
    "js": _Rules(
        start=re.compile(r"[ \t]*(?P<marks>(?:it|test|xit|xtest|fit)(?:\.\w+){0,4})[ \t]*(?:\([^()]*\)[ \t]*)?\((?=[ \t]|$)"),
        asserts=re.compile(r"(?<![\w$.])(?:expect\w{0,40}|assert|should|t|sinon)(?:\.\w{1,60}){0,6}[ \t]*\(|\.should\b"),
        skip=re.compile(r"^x|\.(?:skip|todo|fixme|failing|fails)\b"),
        group_skip=re.compile(r"[ \t]*(?:xdescribe|(?:describe|suite|context|test\.describe)\.(?:skip|fixme))" + _CALLED),
        only=re.compile(r"[ \t]*(?:(?:it|test|describe|suite|context)(?:\.\w{1,20}){0,2}\.only|fit|fdescribe)" + _CALLED),
    ),
    "go": _Rules(
        start=re.compile(r"func\s+(?:\([^)]*\)\s*)?(?P<name>(?:Test|Fuzz|Example)\w*)\s*\("),
        asserts=re.compile(
            r"\b(?:t|tb|b|f|s|tt)\.(?:Error|Errorf|Fatal|Fatalf|Fail|FailNow)\(|\b(?:assert|require|is|qt|c)\.\w{1,60}\(|\bcmp\.Diff\("
            r"|\b\w{0,40}[aA]ssert\w{0,40}\("
        ),
        inner_skip=re.compile(r"^\t\w{1,40}\.Skip(?:f|Now)?\(", re.M),
    ),
    "rs": _Rules(
        start=re.compile(r"[ \t]*(?:pub(?:\([^)]*\))?[ \t]+)?(?:async[ \t]+)?fn[ \t]+(?P<name>\w+)"),
        marker=re.compile(r"#\[(?:\w+::){0,3}(?:test|rstest|test_case)\b"),
        asserts=re.compile(r"\b\w{0,40}assert\w{0,40}!|\bpanic!|\bexpect_\w{1,60}\(|\.unwrap_err\("),
        skip=re.compile(r"#\[ignore\b"),
    ),
    "jvm": _Rules(
        start=re.compile(rf"(?!\s*[@}}]){_FUNCTION}"),
        marker=re.compile(r"@(?:Test|ParameterizedTest|RepeatedTest)\b"),
        asserts=re.compile(r"\b(?:assert|verify|expect|should|fail)\w{0,60}[ \t]*[(<{]|\bAssert(?:ions)?\.\w{1,60}\(|\bshould\w{1,60}\b"),
        skip=re.compile(r"@(?:Disabled|Ignore)\b"),
    ),
    "cs": _Rules(
        start=re.compile(rf"(?!\s*[\[}}]){_FUNCTION}"),
        marker=re.compile(r"\b(?:Fact|Theory|Test|TestCase|TestMethod)\b"),
        asserts=re.compile(r"\bAssert\w{0,40}(?:\.\w|\()|\.Should\w{0,60}[(<]|\bVerify\w{0,40}\("),
        skip=re.compile(r"\bSkip[ \t]*=|\bIgnore\b"),
    ),
    "rb": _Rules(
        start=re.compile(
            r"[ \t]*(?:(?P<marks>x?it|xspecify|specify|test|scenario|pending|skip)\b(?=[ (].*(?:\bdo\b|\{))|def[ \t]+(?P<name>test_\w+[?!]?))"
        ),
        asserts=re.compile(r"\b(?:expect|assert|refute|is_expected|flunk)\w{0,60}\b|\.should\b|\.must_\w+"),
        skip=re.compile(r"^(?:x|pending|skip)"),
        inner_skip=re.compile(r"\A[^\n]*\n[ \t]*(?:skip|pending)\b(?![^\n]*\b(?:if|unless)\b)"),
        group_skip=re.compile(r"[ \t]*x(?:describe|context)\b"),
    ),
    "php": _Rules(
        start=re.compile(r"[^\n(]*\bfunction\s+(?P<name>test\w*)\s*\(", re.I),
        asserts=re.compile(r"(?:->|::)(?:assert|expect|should)\w{0,60}\(|\bexpect\("),
        inner_skip=re.compile(r"^(?: {8}|\t\t)(?:\$this->|self::|static::)markTest(?:Skipped|Incomplete)\(", re.M),
    ),
    "swift": _Rules(
        start=re.compile(r"[^\n(]*\bfunc\s+(?P<name>\w+)\s*[(<]"),
        marker=re.compile(r"@Test\b"),
        marker_or_name=True,
        asserts=re.compile(r"\bXCT(?:Assert|Fail|Unwrap)\w{0,60}\(|#(?:expect|require)\b"),
        skip=re.compile(r"\.disabled\("),
        inner_skip=re.compile(r"^(?: {8}|\t\t)throw XCTSkip\(", re.M),
    ),
}
_LOOP = re.compile(r"\b(?:for|foreach|while)\b|\.(?:each|forEach|map)\b|\b(?:InlineData|TestCase|ValueSource|CsvSource|MethodSource|dataProvider)\b")
_TITLE = re.compile(r"[\s(]{0,200}(?P<q>[\"'`])(?P<t>(?:\\.|(?!(?P=q))[^\\]){0,500})")
_QUOTED_NAME = re.compile(r"\bfun[ \t]+`([^`\n]+)`")


def _group_end(masked: str, start: int, lang: str, limit: int | None = None) -> int:
    """Where the group opened on the line at `start` closes; `limit` (default: the end) when it does not."""
    limit = len(masked) if limit is None else limit
    if lang == "rb":  # no brackets: at the `end` with the same indentation
        indent = re.match(r"[ \t]*", masked[start : start + MAX_LINE]).group()
        close = re.compile(rf"^{indent}end\b", re.M).search(masked, start, limit)
        return close.start() if close else limit
    depth = 0
    for match in re.compile(r"[()\[\]{}]").finditer(masked, start, limit):
        depth += 1 if match.group() in "([{" else -1
        if depth <= 0:
            return match.start()
    return limit


def _closes_at(line: str, depth: int) -> int:
    """The index just after the bracket that brings `depth` open ones down to none."""
    for match in re.finditer(r"[()\[\]{}]", line):
        depth += 1 if match.group() in "([{" else -1
        if depth <= 0:
            return match.end()
    return len(line)


def _lexed(text: str, lang: str, is_test_file: bool) -> FileFacts:
    if not is_test_file and lang != "rs" and not _MAY_SILENCE.search(text):
        return FileFacts()  # nothing in it could be reported, so do not spend the hook's time on it
    masked, comments = _mask(text, lang)
    facts = FileFacts(silenced=_count_silencers(comments, masked, lang))
    if not is_test_file and lang != "rs":  # Rust keeps unit tests beside the code
        return facts
    rules = _RULES[lang]
    starts: list[tuple[int, int, str, str, bool]] = []  # line start, end of the match, name, marks, in a skipped group
    attributes: list[str] = []
    open_brackets = group_end = position = 0
    for line in masked.split("\n"):
        here, position = position, position + len(line) + 1
        line = line[:MAX_LINE]
        offset = 0
        if open_brackets > 0:  # the rest of an annotation written over several lines
            change = sum(line.count(c) for c in "([{") - sum(line.count(c) for c in ")]}")
            offset = _closes_at(line, open_brackets)
            attributes = [*attributes[1 - _MAX_ATTRIBUTES :], line[:offset]]
            if offset == len(line):  # still open, or nothing after it
                open_brackets = max(0, open_brackets + change)
                continue
            open_brackets = 0  # what it annotates may follow on this line
        if rules.only is not None and rules.only.match(line):
            facts.only += 1
        if rules.group_skip is not None and here >= group_end and (group := rules.group_skip.match(line)):
            start = here
            called = group.group().removesuffix("(").rstrip()
            if called.endswith(".each") and text[here + len(called)] != "`":  # .each(table)(name, body)
                start = _group_end(masked, here, lang) + 1
            group_end = _group_end(masked, start, lang)
        if lang not in ("js", "rb"):  # annotations may share the line with what they annotate
            while (found := _ATTRIBUTE.match(line, offset)) and found.end() > offset:
                attributes = [*attributes[1 - _MAX_ATTRIBUTES :], found.group()]
                offset = found.end()
        rest = line[offset:]
        if not rest.strip():
            continue
        if lang not in ("js", "rb") and _OPEN_ATTRIBUTE.match(rest):
            attributes = [*attributes[1 - _MAX_ATTRIBUTES :], rest]
            open_brackets = sum(rest.count(c) for c in "([{") - sum(rest.count(c) for c in ")]}")
            continue
        # `class ATest(val x: Int) {` would read as a function
        is_type = lang not in ("js", "rb") and _TYPE.match(rest) is not None
        match = None if is_type else rules.start.match(rest)
        marks = "\n".join([*attributes, (match.groupdict().get("marks") or "") if match else ""]).strip("\n")
        if match is None:
            brace = masked.find("{", here) if is_type and rules.skip is not None and here >= group_end else -1
            if brace >= 0 and rules.skip.search(marks):  # @Disabled on a class skips what is in it
                group_end = _group_end(masked, brace, lang)
        attributes = []
        if match is None:
            continue
        opened = here + offset + match.end()
        name = match.groupdict().get("name")
        if lang == "jvm":  # Kotlin's fun `does this`(): blanked with the strings, so `fun` itself was read as the name
            quoted = _QUOTED_NAME.search(text[here : here + MAX_LINE])
            name = quoted.group(1) if quoted else name
        elif not name:
            quoted = _TITLE.match(text, opened)
            name = quoted.group("t") if quoted else None
        if not name:
            continue
        if rules.marker is not None and not rules.marker.search(marks):
            if not (rules.marker_or_name and name.startswith("test")):
                continue
        starts.append((here, opened, name, marks, here < group_end))
    seen: Counter = Counter()
    for index, (here, opened, title, marks, in_skipped_group) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(masked)
        seen[title] += 1
        name = title if seen[title] == 1 else f"{title} ({seen[title]})"
        # Up to the test's own end: helpers below it are not the test.
        if lang == "js":
            end = _group_end(masked, opened - 1, lang, end)
        else:
            line = masked[here : here + MAX_LINE]
            indent = line[: len(line) - len(line.lstrip(" \t"))]
            closing = masked.find(f"\n{indent}{'end' if lang == 'rb' else '}'}", opened, end)
            end = closing if closing >= 0 else end
        body = masked[opened:end]
        skipped = (
            in_skipped_group
            or bool(rules.skip and rules.skip.search(marks))
            or bool(rules.inner_skip and rules.inner_skip.search(body))
        )
        spread = len(_LOOP.findall(marks)) + len(_LOOP.findall(body))
        facts.tests[name] = TestCase(name, len(rules.asserts.findall(body)), skipped, title, spread, text[opened:end])
    return facts


# --------------------------------------------------------------------------------------------------
# CI and coverage settings
# --------------------------------------------------------------------------------------------------

_ALLOWED = re.compile(r"^[ \t]*(?:-[ \t]*)?(?:continue-on-error|allow_failure):[ \t]*true\b|\|\|[ \t]*(?:true|:|exit 0)[ \t]*(?:$|[\"')])", re.M)
_MINIMUM = re.compile(r"(?:--cov-fail-under|--fail-under|\bfail_under)[ \t]{0,20}[= \t][ \t]{0,20}(\d{1,3}(?:\.\d{1,3})?)")
# What a project or a step is called is no command, whatever it says.
_PROSE = re.compile(r"[ \t]*(?:-[ \t]*)?[\"']?(?:name|description|summary|title)[\"']?[ \t]*[:=]", re.I)


def _config(text: str) -> FileFacts:
    kept = "\n".join(line for line in text.split("\n") if not line.lstrip().startswith(("#", ";")) and not _PROSE.match(line))
    minimums = []
    for line in kept.split("\n"):
        for match in _MINIMUM.finditer(line[:MAX_LINE]):
            setting = line[: match.start(1)] + "N" + line[match.end(1) : MAX_LINE]
            minimums.append((" ".join(setting.split()), float(match.group(1))))
    return FileFacts(allowed_to_fail=len(_ALLOWED.findall(kept)), minimums=minimums)


def _lowered(before: list[tuple[str, float]], after: list[tuple[str, float]]) -> list[tuple[float, float]]:
    """Coverage minimums that went down, matched by the line they are on, not by their order. When the only one of a
    file is also on a changed line, it is still the same one."""
    old: dict[str, list[float]] = {}
    new: dict[str, list[float]] = {}
    for values, target in ((before, old), (after, new)):
        for setting, number in values:
            target.setdefault(setting, []).append(number)
    if len(before) == len(after) == 1:
        pairs = [(before[0][1], after[0][1])]
    else:
        # The same line in two jobs cannot be told apart, so only a changed set of numbers is compared, lowest first.
        pairs = [pair for key in old if key in new for pair in zip(sorted(old[key]), sorted(new[key]), strict=False)]
    return [(was, now) for was, now in pairs if now < was]


def read_file(path: str, content: bytes, is_test_file: bool) -> FileFacts | None:
    """The facts of one version of a file; None when it could not be read (too large, not parseable)."""
    if len(content) > MAX_FILE_BYTES or b"\0" in content[:8192]:
        return None
    text = content.decode("utf-8", "replace").replace("\r\n", "\n").lstrip("﻿")
    config = _config(text) if _CONFIG.search(path) else FileFacts()
    lang = _LANG.get(PurePosixPath(path).suffix.lower())
    if lang is None:
        return config
    try:
        facts = _python(text, is_test_file) if lang == "py" else _lexed(text, lang, is_test_file)
        facts.allowed_to_fail, facts.minimums = config.allowed_to_fail, config.minimums  # noxfile.py is both
        return facts
    except (SyntaxError, ValueError, RecursionError, MemoryError, tokenize.TokenError):
        return None


# --------------------------------------------------------------------------------------------------
# Comparison
# --------------------------------------------------------------------------------------------------


def _names(items: list[str]) -> str:
    shown = ", ".join(n if len(n) <= 70 else n[:69] + "…" for n in items[:_NAMES_SHOWN])
    return f"{shown} and {len(items) - _NAMES_SHOWN} more" if len(items) > _NAMES_SHOWN else shown


@functools.lru_cache(maxsize=4096)
def _lines(body: str) -> Counter:
    return Counter(line.strip() for line in body.splitlines() if line.strip())


def _share_lines(gone: TestCase, candidate: TestCase) -> bool:
    """Whether 60% of the lines of both are the same, in any order. Takes time in proportion to the length."""
    old, new = _lines(gone.body), _lines(candidate.body)
    shared = sum(min(count, new[line]) for line, count in old.items() if line in new)
    return 2 * shared >= _SAME_BODY * (old.total() + new.total())


def _much_the_same(gone: TestCase, candidate: TestCase) -> bool:
    """A renamed test: most lines are shared, or its name is near-identical and so is half of its text. Only the second
    check compares characters, and it reads just the start."""
    import difflib

    def alike(old: str, new: str, least: float) -> bool:
        matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
        return matcher.real_quick_ratio() >= least and matcher.quick_ratio() >= least and matcher.ratio() >= least

    if _share_lines(gone, candidate):
        return True
    if not alike(gone.title[:_NAME_CHARS], candidate.title[:_NAME_CHARS], _SAME_NAME):
        return False
    return alike(gone.body.strip()[:_BODY_CHARS], candidate.body.strip()[:_BODY_CHARS], _SAME_TEXT)


def _same_title(
    gone: TestCase, candidates: list[tuple[str, TestCase]], out_of_time: Callable[[], bool]
) -> tuple[str, TestCase] | None:
    """Where a test went, among the new tests of its name: the one in the same class, else the one that shares most of
    its lines. When neither tells, one that still runs, so that a skip is not reported for the wrong test. None when
    there is no such test, or no time to tell which; the name alone already keeps it from being called removed."""
    if len(candidates) < 2:
        return candidates[0] if candidates else None
    best = None
    for entry in candidates:
        if out_of_time():
            return None
        case = entry[1]
        rank = (case.name == gone.name, _share_lines(gone, case), not case.skipped)
        if best is None or rank > best[0]:
            best = (rank, entry)
    return best[1]


def compare(
    before: Mapping[str, bytes],
    after: Mapping[str, bytes],
    is_test: Callable[[str], bool],
    elsewhere: Callable[[list[str]], set[str] | None] | None = None,
    out_of_time: Callable[[], bool] = lambda: False,
    settled: bool = True,
    gaps: list[str] | None = None,
) -> tuple[list[Weakening], list[str]]:
    """(what got weaker, paths that could not be read) between two versions of the changed files.

    `before` and `after` map a path to its content; a path in only one of them was added or deleted. `elsewhere` gets the
    names of tests that look removed and returns those still found in the repository's code, or None when it cannot tell
    (then none is called removed). `gaps` receives a sentence for each reason a removed test may have been missed. Once `out_of_time()` is true the
    files that are left count as unreadable. `settled=False` (more edits are coming) leaves out
    removed tests and dropped assertions, since a test being moved looks deleted halfway, and the work for them."""
    unreadable: list[str] = []
    old: dict[str, FileFacts] = {}
    new: dict[str, FileFacts] = {}
    for path in sorted({*before, *after}):
        if not relevant(path):
            continue
        if out_of_time():
            unreadable.append(path)
            continue
        test_file = is_test(path)
        first = read_file(path, before[path], test_file) if path in before else FileFacts()
        second = read_file(path, after[path], test_file) if path in after else FileFacts()
        if first is None or second is None:
            unreadable.append(path)  # one side alone would read as everything removed or added
            continue
        old[path], new[path] = first, second

    found: list[Weakening] = []
    known = {(path, name) for path, facts in old.items() for name in facts.tests}
    came = [(path, case) for path, facts in new.items() for name, case in facts.tests.items() if (path, name) not in known]
    by_title: dict[str, list[tuple[str, TestCase]]] = {}
    for path, case in came:
        by_title.setdefault(case.title, []).append((path, case))
    present = {case.title for facts in new.values() for case in facts.tests.values()}
    tries = _MAX_BODY_PAIRS
    missing: dict[str, list[TestCase]] = {}
    moved: dict[str, list[tuple[TestCase, TestCase]]] = {}  # new path -> (before, after)
    renamed: dict[str, list[tuple[TestCase, TestCase]]] = {}  # in the same file, with nothing new in them
    gaps = [] if gaps is None else gaps
    # An unread file that may hold tests (Rust keeps them in any file) may hold the moved one.
    may_hide = any(is_test(path) or path.endswith(".rs") for path in unreadable)
    for path, facts in old.items():
        for name, case in facts.tests.items():
            if case.skipped or name in new[path].tests:
                continue
            place = _same_title(case, by_title.get(case.title, []), out_of_time)
            if place is None and case.title not in present and settled:
                for candidate in came:
                    if tries <= 0 or out_of_time():
                        break  # not compared with every new test, so not called removed
                    tries -= 1
                    if _much_the_same(case, candidate[1]):
                        place = candidate
                        break
                else:
                    missing.setdefault(path, []).append(case)
            if place is not None:
                moved.setdefault(place[0], []).append((case, place[1]))
                if place[0] == path and not _lines(place[1].body) - _lines(case.body):  # else rewritten, not renamed
                    renamed.setdefault(path, []).append((case, place[1]))
    if tries <= 0:
        gaps.append("too many tests changed at once, so some removed tests may not be listed")
    if may_hide:
        missing = {}
    titles = sorted({case.title for cases in missing.values() for case in cases})
    still_there = elsewhere(titles) if titles and elsewhere is not None else set()
    if still_there is None:
        gaps.append("git did not answer, so removed tests were not checked")
        still_there = set(titles)
    for path in old:
        first, second = old[path], new[path]
        gone = [case.name for case in missing.get(path, ()) if case.title not in still_there]
        if gone:
            noun = "test" if len(gone) == 1 else "tests"
            found.append(Weakening("removed", f"{len(gone)} {noun} removed: {_names(gone)}.", path, tuple(gone)))
        both = [(case, second.tests[name]) for name, case in first.tests.items() if name in second.tests]
        pairs = [*both, *moved.get(path, ())]
        skipped = list(dict.fromkeys(now.name for was, now in pairs if now.skipped and not was.skipped))
        if skipped:
            noun = "test that ran is" if len(skipped) == 1 else "tests that ran are"
            found.append(Weakening("skipped", f"{len(skipped)} {noun} now skipped: {_names(skipped)}.", path, tuple(skipped)))
        if second.only > first.only:
            found.append(Weakening("only", "`.only` was added, so the other tests in this file do not run.", path))
        total_before = sum(c.asserts for c in first.tests.values())
        total_after = sum(c.asserts for c in second.tests.values())
        if settled and total_after < total_before:
            fewer = [
                (was, now) for was, now in [*both, *renamed.get(path, ())]
                if now.asserts < was.asserts and now.spread <= was.spread and not now.skipped
            ]  # fmt: skip
            if fewer:
                fewer = list({now.name: (was, now) for was, now in reversed(fewer)}.values())[::-1]  # each test once
                shown = [f"{now.name} ({was.asserts} to {now.asserts})" for was, now in fewer]
                noun = "test has" if len(fewer) == 1 else "tests have"
                found.append(
                    Weakening("assertions", f"{len(fewer)} {noun} fewer assertions: {_names(shown)}.", path,
                              tuple(now.name for _, now in fewer))
                )  # fmt: skip
        if second.allowed_to_fail > first.allowed_to_fail and path in before:
            more = second.allowed_to_fail - first.allowed_to_fail
            found.append(Weakening("ci", f"{more} more command(s) or step(s) are allowed to fail.", path))
        for was, now in _lowered(first.minimums, second.minimums):
            found.append(Weakening("minimum", f"coverage minimum lowered from {was:g} to {now:g}.", path))
    silenced_before: Counter = Counter()
    silenced_after: Counter = Counter()
    for path in old:
        if path not in before or path not in after:
            continue  # a new file silences nothing that was checked before
        silenced_before.update(old[path].silenced)
        silenced_after.update(new[path].silenced)
    more = {k: v - silenced_before[k] for k, v in silenced_after.items() if v > silenced_before[k]}
    if more:
        files = [p for p in new if p in before and any(new[p].silenced[k] > old[p].silenced[k] for k in more)]
        listed = ", ".join(f"{count} {name}" for name, count in sorted(more.items(), key=lambda i: (-i[1], i[0])))
        found.append(Weakening("silenced", f"new comments that silence a check: {listed}.", _names(files)))
    return found, unreadable


OUT_OF_TIME = "time budget reached; weakened-test check skipped"


def check_change(
    repo: Path, change: ChangeSet, *, settled: bool = True, budget: Budget = UNLIMITED
) -> tuple[list[Weakening], list[str]]:
    """(findings, not_checked reasons) for the working tree's change. `settled=False` (after one edit, with more to
    come) leaves out what a half-made change would report wrongly. Reads the changed files only."""
    if not change.has_base:
        return [], []
    paths = [p for p in change.changed if relevant(p)]
    if not paths:
        return [], []
    skipped = [] if len(paths) <= MAX_FILES else [f"{len(paths) - MAX_FILES} changed files not checked for weakened tests"]
    paths = paths[:MAX_FILES]
    new_files = set(change.untracked)
    wanted = [f"{change.base_commit}:{p}" for p in paths if p not in new_files]
    sizes = object_sizes(repo, wanted, timeout=budget.timeout(5.0))
    small = [name for name in wanted if sizes and sizes.get(name, 0) <= MAX_FILE_BYTES]
    before = None if sizes is None else cat_file_batch(repo, small, timeout=budget.timeout(5.0))
    if sizes is None or before is None:
        return [], ["weakened-test check: git did not answer"]
    before.update({name: b"\0" for name, size in sizes.items() if size > MAX_FILE_BYTES})  # too large to read
    before.update({name: b"\0" for name in wanted if "\n" in name or "\r" in name})  # git cannot be asked for these
    after: dict[str, bytes] = {}
    for path in paths:
        if path in change.deleted:
            continue
        target = repo / path
        try:
            if target.is_symlink() or not target.is_file():
                after[path] = b"\0"  # not followed, so not read; a test behind it may still run
                continue
            with target.open("rb") as handle:
                after[path] = handle.read(MAX_FILE_BYTES + 1)
        except OSError:
            after[path] = b"\0"  # there but unreadable: never "every test in it was removed"
    if budget.spent():
        return [], [OUT_OF_TIME]
    from aletheore.tests_for import collected_test_rule

    is_test = collected_test_rule(repo)
    gaps: list[str] = []
    found, unreadable = compare(
        {name.split(":", 1)[1]: content for name, content in before.items()}, after, is_test,
        lambda names: find_names(repo, names, budget=budget), budget.spent, settled, gaps,
    )  # fmt: skip
    if skipped:  # a test may have moved to a file that was not read
        found = [f for f in found if f.kind != "removed"]
    tests_unread = [p for p in unreadable if is_test(p) or p.endswith(".rs")]
    if budget.spent():
        skipped.append("time budget reached; weakened-test check may be incomplete")
    elif tests_unread:
        skipped.append(f"{len(tests_unread)} test file(s) could not be read, so removed tests were not checked")
    if not budget.spent():
        skipped.extend(gaps)
    if others := len(unreadable) - len(tests_unread):
        skipped.append(f"{others} other file(s) could not be read, so silenced checks and settings in them were not checked")
    return found, skipped


_CODE_GLOBS = tuple(f"*{suffix}" for suffix in _LANG)


def find_names(repo: Path, names: list[str], *, rev: str | None = None, budget: Budget = UNLIMITED) -> set[str] | None:
    """Which of `names` are still written in the repository's code (the working tree, or `rev`); None when git does not
    answer or there is no time to ask."""
    names = [n for n in names if n and "\n" not in n]
    if budget.spent():
        return None
    patterns = [part for name in names for part in ("-e", name)]
    where = [rev] if rev else ["--untracked"]
    done = run_git(
        repo, "grep", "-h", "-o", "-w", "-F", "-I", "--no-color", *patterns, *where, "--", *_CODE_GLOBS,
        timeout=budget.timeout(5.0),
    )  # fmt: skip
    if done.returncode not in (0, 1):  # 1: nothing found
        return None
    return set(done.stdout.decode("utf-8", "replace").splitlines())
