"""Facts a test states: what it is called in words, which route it calls, which function it reaches, and which statuses
and exceptions it asserts. They sit on the test's file and are shown under the function they exercise.

This reads each test function's text, so it knows the common assertion shapes (pytest, JUnit and MockMvc, Jest and
supertest, Go, PHPUnit, Rails) and nothing else: an assertion in a helper the test calls is not seen."""
from __future__ import annotations

import re
from dataclasses import replace

from . import constants
from .model import FileFacts, FunctionFacts, TestFact

_TEST_FILE = re.compile(r"(^|/)(tests?|__tests__|spec|specs|e2e)(/|$)|(^|/)test_[^/]*$|[._-](test|spec)\.\w+$|(Tests?|IT|Spec)\.(java|kt|cs|swift|php|rb|scala)$|_test\.go$|_test\.rs$", re.I)
_TEST_NAME = re.compile(r"^(test|Test|it_|should)|^[A-Za-z0-9_]*_(test|spec)$|^test", re.I)
_NO_CONSTANTS = constants.ConstantTable()      # only standard status names fold here, never the repository's own constants
_TEST_MARK =re.compile(r"^[@\[#]\[?(Test|ParameterizedTest|RepeatedTest|Fact|Theory|TestMethod|TestCase|test)\b")
_VERBS = {"get", "post", "put", "patch", "delete", "head", "options"}
_ROUTE_CALL = re.compile(r"""\b(?:\w+\.)*(get|post|put|patch|delete|head|options|request|perform|fetch|visit)\s*\(\s*(?:\w+\s*,\s*)?["'`](/[^"'`\s]*)["'`]""", re.I)
_STATUS_LINE = re.compile(r"status|code|expect|assert|want|should|is(?:Ok|Created|NotFound|BadRequest|Unauthorized|Forbidden|Conflict)", re.I)
_NUM = re.compile(r"(?<![\w.:/-])([1-5]\d\d)(?![\w.:-])")
_NAMED = re.compile(r"\b(?:http\.Status|HttpStatus\.|HttpStatusCode\.|Status\.|status\.HTTP_|StatusCodes\.Status|StatusCode::)(\w+)")
_MOCKMVC = re.compile(r"status\(\)\.is(\w+)\(")
_MOCKMVC_CODES = {"ok": "200", "created": "201", "accepted": "202", "nocontent": "204", "badrequest": "400", "unauthorized": "401",
                  "forbidden": "403", "notfound": "404", "conflict": "409", "unprocessableentity": "422", "internalservererror": "500"}
_RAISES = re.compile(r"pytest\.raises\(\s*([\w.]+)|assertThrows\(\s*([\w.]+)\.class|assertRaises\(\s*([\w.]+)|toThrow(?:Error)?\(\s*([\w.'\"]*)|expectException\(\s*([\w\\:.]+)|assert_raises\(\s*([\w:]+)|\.Throws<([\w.]+)>")


def _humanize(name: str) -> str:
    name = re.sub(r"^(test_?|Test|should_?|it_)", "", name)
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name.replace("_", " "))
    return " ".join(words.split()).lower()


def _statuses(body: str) -> list[str]:
    out: list[str] = []
    for line in body.splitlines():
        if not _STATUS_LINE.search(line):
            continue
        for m in _MOCKMVC.finditer(line):
            code = _MOCKMVC_CODES.get(m.group(1).lower())
            if code:
                out.append(code)
        for m in _NAMED.finditer(line):
            code = constants.fold(m.group(0), "", _NO_CONSTANTS)
            if code:
                out.append(code)
        for m in _NUM.finditer(line):
            out.append(m.group(1))
    seen: list[str] = []
    for code in out:
        if code not in seen:
            seen.append(code)
    return seen


def _function_body(fn: FunctionFacts, source: bytes) -> str:
    lines = source.decode("utf-8", errors="replace").splitlines()
    return "\n".join(lines[fn.start_line - 1:fn.end_line])


def is_test_file(path: str) -> bool:
    return bool(_TEST_FILE.search(path))


def extract_test_facts(files: list[FileFacts], sources: dict[str, bytes]) -> dict[str, tuple[TestFact, ...]]:
    out: dict[str, tuple[TestFact, ...]] = {}
    for f in files:
        if not is_test_file(f.file) or f.file not in sources:
            continue
        facts: list[TestFact] = []
        for fn in f.functions:
            short = fn.qualified_name.split(".")[-1]
            marked = any(_TEST_MARK.search(d) for d in fn.decorators)
            if not marked and not _TEST_NAME.search(short) and not re.search(r"\b(it|test)\s*\(", fn.signature):
                if not (fn.qualified_name.startswith(("it(", "test(", "describe(")) or "it(" in fn.qualified_name):
                    continue
            body = _function_body(fn, sources[f.file])
            route = None
            m = _ROUTE_CALL.search(body)
            if m:
                verb = m.group(1).lower()
                route = (f"{verb.upper()} " if verb in _VERBS else "") + m.group(2).split("?")[0]
            target = next((c for c in fn.calls if c.resolved_name and c.resolved_file and not is_test_file(c.resolved_file)), None)
            bits = [_humanize(short)] if not short.startswith("<anonymous") and not re.match(r"^(it|test|describe)\(", short) else []
            title = re.match(r"^(?:it|test)\(\s*['\"`]([^'\"`]+)", fn.qualified_name) or re.match(r"^(?:it|test)\(\s*['\"`]([^'\"`]+)", fn.signature)
            if title:
                bits = [title.group(1)]
            codes = _statuses(body)
            bits += [f"status {c}" for c in codes[:4]]
            exc = [g for m2 in _RAISES.finditer(body) for g in m2.groups() if g]
            bits += [f"raises {e.strip(chr(34) + chr(39))}" for e in exc[:2]]
            facts.append(TestFact(f.file, fn.qualified_name, fn.start_line, target.resolved_file if target else None,
                                  target.resolved_name if target else None, route, "; ".join(b for b in bits if b)))
        if facts:
            out[f.file] = tuple(facts)
    return out


def attach_tests(files: list[FileFacts], sources: dict[str, bytes]) -> list[FileFacts]:
    found = extract_test_facts(files, sources)
    return [replace(f, tests=found.get(f.file, ())) for f in files]
