import pytest

from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from scan_worker.semantic_checks import build_semantic_review_hints, find_semantic_regressions


_M7_PARSER_FIXTURES = {
    ".py": (
        "def parse_json(data):\n    if len(data) > 1024: raise ValueError()\n    return json.loads(data)\n"
        "def parse_yaml(data):\n    return yaml.safe_load(data)\n"
    ),
    ".js": (
        "function parseJson(data) {\n if (data.length > 1024) throw new Error();\n return JSON.parse(data);\n}\n"
        "function parseYaml(data) { return yaml.load(data); }\n"
    ),
    ".ts": (
        "function parseJson(data: string) {\n if (data.length > 1024) throw new Error();\n return JSON.parse(data);\n}\n"
        "function parseYaml(data: string) { return yaml.load(data); }\n"
    ),
    ".go": (
        "func parseJson(data []byte) {\n if len(data) > 1024 { panic(\"large\") }\n json.Unmarshal(data, &value)\n}\n"
        "func parseYaml(data []byte) { yaml.Unmarshal(data, &value) }\n"
    ),
    ".rs": (
        "fn parse_json(data: &str) {\n if data.len() > 1024 { panic!(\"large\"); }\n serde_json::from_str(data);\n}\n"
        "fn parse_yaml(data: &str) { serde_yaml::from_str(data); }\n"
    ),
    ".java": (
        "class Parser { Object parseJson(String data) {\n if (data.length() > 1024) throw new RuntimeException();\n return mapper.readTree(data);\n }\n"
        "Object parseYaml(String data) { return mapper.readTree(data); } }\n"
    ),
    ".kt": (
        "fun parseJson(data: String) {\n if (data.length > 1024) throw Exception()\n json.readTree(data)\n}\n"
        "fun parseYaml(data: String) { yaml.readTree(data) }\n"
    ),
    ".rb": (
        "def parse_json(data)\n raise 'large' if data.length > 1024\n JSON.parse(data)\nend\n"
        "def parse_yaml(data)\n YAML.load(data)\nend\n"
    ),
    ".php": (
        "<?php\nfunction parse_json($data) {\n if (strlen($data) > 1024) { throw new Exception(); }\n return json_decode($data);\n}\n"
        "function parse_yaml($data) { return yaml_parse($data); }\n"
    ),
    ".c": (
        "void parse_json(char *data) {\n if (strlen(data) > 1024) return;\n consume_json(data);\n}\n"
        "void parse_yaml(char *data) { consume_yaml(data); }\n"
    ),
    ".cpp": (
        "void parse_json(char *data) {\n if (strlen(data) > 1024) return;\n consume_json(data);\n}\n"
        "void parse_yaml(char *data) { consume_yaml(data); }\n"
    ),
    ".cs": (
        "class Parser { object ParseJson(string data) {\n if (data.Length > 1024) throw new Exception();\n return Json.Parse(data);\n }\n"
        "object ParseYaml(string data) { return Yaml.Parse(data); } }\n"
    ),
    ".swift": (
        "func parseJson(_ data: String) {\n if data.count > 1024 { return }\n JSONDecoder().decode(Data.self, from: Data())\n}\n"
        "func parseYaml(_ data: String) { YAMLDecoder().decode(Data.self, from: Data()) }\n"
    ),
}


@pytest.mark.parametrize("extension,source", sorted(_M7_PARSER_FIXTURES.items()))
def test_m7_parser_cap_disagreement_is_a_prompt_hint_for_every_source_language(extension, source):
    filename = "parser-family" + extension
    diff = f"--- {filename} ---\n@@ -2 +2 @@\n-old guard\n+ if len(data) > 1024: guard\n"
    hints = build_semantic_review_hints(diff, {filename: source})
    assert filename in hints
    assert "M7:" in hints[filename]
    # Snippets are JSON records: newlines in hostile source stay escaped data.
    assert "\\n" in hints[filename]
    assert "parse_json" in hints[filename] or "parseJson" in hints[filename] or "ParseJson" in hints[filename]


_M5_FUNCTION_FIXTURES = {
    ".py": "def first(items):\n result=[]\n for item in items:\n  result.append(transform(item))\n return result\ndef second(values):\n output=[]\n for value in values:\n  output.append(transform(value))\n return output\n",
    ".js": "function first(items) { const result=[]; for (const item of items) { result.push(transform(item)); } return result; }\nfunction second(values) { const output=[]; for (const value of values) { output.push(transform(value)); } return output; }\n",
    ".ts": "function first(items: number[]) { const result: number[]=[]; for (const item of items) { result.push(transform(item)); } return result; }\nfunction second(values: number[]) { const output: number[]=[]; for (const value of values) { output.push(transform(value)); } return output; }\n",
    ".go": "func first(items []int) []int { result := []int{}; for _, item := range items { result = append(result, transform(item)) }; return result }\nfunc second(values []int) []int { output := []int{}; for _, value := range values { output = append(output, transform(value)) }; return output }\n",
    ".rs": "fn first(items: &[i32]) -> Vec<i32> { let mut result = Vec::new(); for item in items { result.push(transform(item)); } result }\nfn second(values: &[i32]) -> Vec<i32> { let mut output = Vec::new(); for value in values { output.push(transform(value)); } output }\n",
    ".java": "class C { List<Integer> first(List<Integer> items) { List<Integer> result = new ArrayList<>(); for (Integer item : items) { result.add(transform(item)); } return result; }\n List<Integer> second(List<Integer> values) { List<Integer> output = new ArrayList<>(); for (Integer value : values) { output.add(transform(value)); } return output; } }\n",
    ".kt": "fun first(items: List<Int>): List<Int> { val result = mutableListOf<Int>(); for (item in items) { result.add(transform(item)) }; return result }\nfun second(values: List<Int>): List<Int> { val output = mutableListOf<Int>(); for (value in values) { output.add(transform(value)) }; return output }\n",
    ".rb": "def first(items)\n result = []\n items.each do |item|\n result << transform(item)\n end\n result\nend\ndef second(values)\n output = []\n values.each do |value|\n output << transform(value)\n end\n output\nend\n",
    ".php": "<?php function first($items) { $result=[]; foreach ($items as $item) { $result[] = transform($item); } return $result; }\n function second($values) { $output=[]; foreach ($values as $value) { $output[] = transform($value); } return $output; }\n",
    ".c": "int first(int *items, int n) { int result=0; for (int i=0; i<n; i++) { result += transform(items[i]); } return result; }\nint second(int *values, int n) { int output=0; for (int i=0; i<n; i++) { output += transform(values[i]); } return output; }\n",
    ".cpp": "int first(std::vector<int> items) { int result=0; for (auto item : items) { result += transform(item); } return result; }\nint second(std::vector<int> values) { int output=0; for (auto value : values) { output += transform(value); } return output; }\n",
    ".cs": "class C { int First(List<int> items) { int result=0; foreach (var item in items) { result += Transform(item); } return result; }\n int Second(List<int> values) { int output=0; foreach (var value in values) { output += Transform(value); } return output; } }\n",
    ".swift": "func first(_ items: [Int]) -> [Int] { var result: [Int] = []; for item in items { result.append(transform(item)) }; return result }\nfunc second(_ values: [Int]) -> [Int] { var output: [Int] = []; for value in values { output.append(transform(value)) }; return output }\n",
}

_M1_FUNCTION_FIXTURES = {
    ".py": "def changed(values):\n return values.intersection(other)\n",
    ".js": "function changed(values) { return values.intersection(other); }\n",
    ".ts": "function changed(values: Set<number>) { return values.intersection(other); }\n",
    ".go": "func changed(values Set) { return values.Intersection(other) }\n",
    ".rs": "fn changed(values: Set) { values.intersection(&other); }\n",
    ".java": "class C { Set changed(Set values) { return values.intersection(other); } }\n",
    ".kt": "fun changed(values: Set<Int>) = values.intersection(other)\n",
    ".rb": "def changed(values)\n values.intersection(other)\nend\n",
    ".php": "<?php function changed($values) { return $values->intersection($other); }\n",
    ".c": "void changed(Set values) { values.intersection(other); }\n",
    ".cpp": "void changed(Set values) { values.intersection(other); }\n",
    ".cs": "class C { Set Changed(Set values) { return values.intersection(other); } }\n",
    ".swift": "func changed(_ values: Set<Int>) { values.intersection(other) }\n",
}


@pytest.mark.parametrize("extension,source", sorted(_M1_FUNCTION_FIXTURES.items()))
def test_m1_intersection_lead_is_available_for_every_source_language(extension, source):
    filename = "changed" + extension
    diff = f"--- {filename} ---\n@@ -1 +1 @@\n-old\n+new\n"
    hints = build_semantic_review_hints(diff, {filename: source})
    assert "M1:" in hints[filename]


@pytest.mark.parametrize(
    "source,rule_id",
    [
        ("def changed(values):\n    return values[1:].index(values[0])\n", "M2"),
        ("def changed(value):\n    part = resolve(value)\n    if part is None: return base\n    return part\n", "M3"),
        ("def changed(value):\n    if flag: return os.path.normpath(value)\n    else: return value\n", "M4"),
        ("def changed(value: float | None):\n    return f'{value:.3f}'\n", "M6"),
    ],
)
def test_remaining_semantic_leads_are_advisory(source, rule_id):
    filename = "changed.py"
    diff = f"--- {filename} ---\n@@ -1 +1 @@\n-old\n+new\n"
    hints = build_semantic_review_hints(diff, {filename: source})
    assert rule_id in hints[filename]


@pytest.mark.parametrize("extension,source", sorted(_M5_FUNCTION_FIXTURES.items()))
def test_m5_similar_unchanged_function_is_a_prompt_hint_for_every_source_language(extension, source):
    filename = "siblings" + extension
    diff = f"--- {filename} ---\n@@ -1 +1 @@\n-old function\n+new function\n"
    hints = build_semantic_review_hints(diff, {filename: source})
    assert filename in hints
    assert "M5:" in hints[filename]
    assert "source_data" in hints[filename]


def test_semantic_review_hints_skip_oversized_sources_and_bound_file_count(monkeypatch):
    import scan_worker.semantic_checks as checks

    filename = "parser.py"
    diff = f"--- {filename} ---\n@@ -1 +1 @@\n-old\n+new\n"
    monkeypatch.setattr(checks, "_MAX_REVIEW_HINT_SOURCE_BYTES", 16)
    assert build_semantic_review_hints(diff, {filename: "x" * 17}) == {}

    monkeypatch.setattr(checks, "_MAX_REVIEW_HINT_SOURCE_BYTES", 512_000)
    monkeypatch.setattr(checks, "_MAX_REVIEW_HINT_FILES", 1)
    sources = {
        "ignored.py": _M5_FUNCTION_FIXTURES[".py"],
        "siblings.py": _M5_FUNCTION_FIXTURES[".py"],
    }
    assert build_semantic_review_hints(diff.replace(filename, "siblings.py"), sources) == {}

    monkeypatch.setattr(checks, "_MAX_REVIEW_HINT_TOTAL_SOURCE_BYTES", 16)
    assert build_semantic_review_hints(
        diff.replace(filename, "siblings.py"), {"first.py": "x" * 8, "siblings.py": _M5_FUNCTION_FIXTURES[".py"]}
    ) == {}


def test_java_empty_catch_inline_braces_is_flagged():
    diff = (
        "--- Service.java ---\n@@ -1,3 +1,5 @@\n"
        " void run() {\n"
        "-    doWork();\n"
        "+    try {\n"
        "+        doWork();\n"
        "+    } catch (IOException e) {}\n"
    )
    file_contents = {
        "Service.java": (
            "void run() {\n"
            "    try {\n"
            "        doWork();\n"
            "    } catch (IOException e) {}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert len(findings) == 1
    assert findings[0]["file"] == "Service.java"
    assert "empty body" in findings[0]["issue"]


def test_java_empty_catch_multiline_with_comment_only_body_is_flagged():
    diff = (
        "--- Service.java ---\n@@ -1,2 +1,5 @@\n"
        "+    try {\n"
        "+        doWork();\n"
        "+    } catch (IOException e) {\n"
        "+        // ignore\n"
        "+    }\n"
    )
    file_contents = {
        "Service.java": (
            "void run() {\n"
            "    try {\n"
            "        doWork();\n"
            "    } catch (IOException e) {\n"
            "        // ignore\n"
            "    }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert len(findings) == 1
    assert "empty body" in findings[0]["issue"]


def test_java_empty_catch_inline_block_comment_body_is_flagged():
    # Real false-negative gap found independently by GLM-5.3-Flash
    # reviewing PR #725 with PR-Agent's own prompt structure: only `//`
    # line comments were stripped before judging inline emptiness, so a
    # `/* ... */` block comment body was misjudged as real content.
    diff = (
        "--- Service.java ---\n@@ -1,1 +1,1 @@\n"
        "-    doWork();\n"
        "+    try { doWork(); } catch (IOException e) { /* handled upstream */ }\n"
    )
    file_contents = {
        "Service.java": "void run() {\n    try { doWork(); } catch (IOException e) { /* handled upstream */ }\n}\n"
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert len(findings) == 1
    assert "empty body" in findings[0]["issue"]


def test_java_empty_catch_multiline_with_block_comment_is_flagged():
    diff = (
        "--- Service.java ---\n@@ -1,2 +1,5 @@\n"
        "+    try {\n"
        "+        doWork();\n"
        "+    } catch (IOException e) {\n"
        "+        /* ignore */\n"
        "+    }\n"
    )
    file_contents = {
        "Service.java": (
            "void run() {\n"
            "    try {\n"
            "        doWork();\n"
            "    } catch (IOException e) {\n"
            "        /* ignore */\n"
            "    }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert len(findings) == 1
    assert "empty body" in findings[0]["issue"]


def test_java_empty_catch_with_a_genuine_multiline_block_comment_is_flagged():
    # Real gap found by Aletheore's own Flash Review on PR #726 (the
    # single-line-only version of this fix): a block comment that
    # genuinely spans multiple lines - its opening line has no closing
    # "*/", and the closing line has no opening "/*" - was left
    # unrecognized by a regex requiring both on the same line, so the
    # body looked non-empty and no finding was produced.
    diff = (
        "--- Service.java ---\n@@ -1,2 +1,7 @@\n"
        "+    try {\n"
        "+        doWork();\n"
        "+    } catch (IOException e) {\n"
        "+        /* This failure is expected during\n"
        "+           normal shutdown and can be\n"
        "+           safely ignored here. */\n"
        "+    }\n"
    )
    file_contents = {
        "Service.java": (
            "void run() {\n"
            "    try {\n"
            "        doWork();\n"
            "    } catch (IOException e) {\n"
            "        /* This failure is expected during\n"
            "           normal shutdown and can be\n"
            "           safely ignored here. */\n"
            "    }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert len(findings) == 1
    assert "empty body" in findings[0]["issue"]


def test_java_empty_catch_block_comment_closing_on_same_line_as_catch_brace_is_flagged():
    # Real gap found auditing this check: the multi-line block-comment
    # tracker consumed the comment's closing "*/" line unconditionally,
    # never checking whether the catch's own closing "}" shared that same
    # line - so a comment ending right before the brace ("... */ }") left
    # `closed` False and the whole finding was silently dropped.
    diff = (
        "--- Service.java ---\n@@ -1,2 +1,6 @@\n"
        "+    try {\n"
        "+        doWork();\n"
        "+    } catch (IOException e) {\n"
        "+        /* this failure is expected\n"
        "+           during shutdown */ }\n"
    )
    file_contents = {
        "Service.java": (
            "void run() {\n"
            "    try {\n"
            "        doWork();\n"
            "    } catch (IOException e) {\n"
            "        /* this failure is expected\n"
            "           during shutdown */ }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert len(findings) == 1
    assert "empty body" in findings[0]["issue"]


def test_java_catch_with_code_after_same_line_block_comment_is_not_flagged():
    # Sibling gap to the "*/ }" fix above, found in a later audit: a block
    # comment that opens AND closes on the same line, followed by a real
    # statement on that same line (e.g. "/* note */ recover();"), was
    # unconditionally discarded by the "if stripped.startswith('/*')"
    # branch - misjudging a catch that actually recovers as empty/swallowed.
    diff = (
        "--- Service.java ---\n@@ -1,2 +1,5 @@\n"
        "+    try {\n"
        "+        doWork();\n"
        "+    } catch (IOException e) {\n"
        "+        /* handled elsewhere */ recover();\n"
        "+    }\n"
    )
    file_contents = {
        "Service.java": (
            "void run() {\n"
            "    try {\n"
            "        doWork();\n"
            "    } catch (IOException e) {\n"
            "        /* handled elsewhere */ recover();\n"
            "    }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert findings == []


def test_java_catch_with_logging_after_same_line_block_comment_is_not_flagged():
    diff = (
        "--- Service.java ---\n@@ -1,2 +1,5 @@\n"
        "+    try {\n"
        "+        doWork();\n"
        "+    } catch (IOException e) {\n"
        "+        /* network hiccup */ logger.error(\"failed\", e);\n"
        "+    }\n"
    )
    file_contents = {
        "Service.java": (
            "void run() {\n"
            "    try {\n"
            "        doWork();\n"
            "    } catch (IOException e) {\n"
            "        /* network hiccup */ logger.error(\"failed\", e);\n"
            "    }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert findings == []


def test_java_catch_with_real_handling_is_not_flagged():
    diff = (
        "--- Service.java ---\n@@ -1,2 +1,5 @@\n"
        "+    try {\n"
        "+        doWork();\n"
        "+    } catch (IOException e) {\n"
        "+        logger.warn(\"failed\", e);\n"
        "+    }\n"
    )
    file_contents = {
        "Service.java": (
            "void run() {\n"
            "    try {\n"
            "        doWork();\n"
            "    } catch (IOException e) {\n"
            "        logger.warn(\"failed\", e);\n"
            "    }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert findings == []


def test_java_catch_that_rethrows_on_the_opening_line_is_not_flagged():
    diff = (
        "--- Service.java ---\n@@ -1,1 +1,1 @@\n"
        "+    } catch (IOException e) { throw new RuntimeException(e); }\n"
    )
    file_contents = {
        "Service.java": (
            "void run() {\n"
            "    } catch (IOException e) { throw new RuntimeException(e); }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert findings == []


def test_java_catch_with_nested_brace_in_body_is_not_flagged():
    # Deliberately conservative: a nested block inside the catch body means
    # this check's simple "no braces at all until the closer" scan can't
    # safely tell where the catch block actually ends, so it backs off
    # rather than risk mis-tracking brace depth into a false positive.
    diff = (
        "--- Service.java ---\n@@ -1,2 +1,6 @@\n"
        "+    try {\n"
        "+        doWork();\n"
        "+    } catch (IOException e) {\n"
        "+        if (retry) {\n"
        "+            doWork();\n"
        "+        }\n"
        "+    }\n"
    )
    file_contents = {
        "Service.java": (
            "void run() {\n"
            "    try {\n"
            "        doWork();\n"
            "    } catch (IOException e) {\n"
            "        if (retry) {\n"
            "            doWork();\n"
            "        }\n"
            "    }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert findings == []


def test_java_empty_catch_not_flagged_when_line_is_unchanged_context():
    # Only newly-added catch blocks are in scope - an unchanged one already
    # existed before this diff and isn't something the diff introduced.
    diff = (
        "--- Service.java ---\n@@ -1,3 +1,3 @@\n"
        " void run() {\n"
        "     } catch (IOException e) {}\n"
        "-    oldCall();\n"
        "+    newCall();\n"
    )
    file_contents = {
        "Service.java": (
            "void run() {\n"
            "    } catch (IOException e) {}\n"
            "    newCall();\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert findings == []


def test_java_removed_exception_handler_is_flagged():
    diff = (
        "--- Caller.java ---\n@@ -1,2 +1,2 @@\n"
        "-    try { opOne(key, store); } catch (ErrorA e) { log.warn(\"failed\", e); }\n"
        "+    opOne(key, store);\n"
    )
    refs = (
        "--- referenced definition (not part of this diff): Callee.java:opOne ---\n"
        "void opOne(String key, Store store) throws ErrorA { ... }"
    )
    file_contents = {"Caller.java": "void handler() {\n    opOne(key, store);\n}\n"}
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert findings
    assert "removed its exception handler" in findings[0]["issue"]


def test_java_removed_exception_handler_is_flagged_across_qualified_vs_unqualified_names():
    # Real gap found auditing this check: it compared throws/catch types by
    # exact string equality, so a fully-qualified throws clause (as a
    # referenced-definition snippet may render it) never matched the
    # unqualified catch type real Java code overwhelmingly writes via an
    # import - a genuinely removed handler went undetected.
    diff = (
        "--- Caller.java ---\n@@ -1,2 +1,2 @@\n"
        "-    try { opOne(key); } catch (IOException e) { log.warn(\"failed\", e); }\n"
        "+    opOne(key);\n"
    )
    refs = (
        "--- referenced definition (not part of this diff): Callee.java:opOne ---\n"
        "void opOne(String key) throws java.io.IOException { ... }"
    )
    file_contents = {"Caller.java": "void handler() {\n    opOne(key);\n}\n"}
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert findings
    assert "removed its exception handler" in findings[0]["issue"]


def test_java_wrong_exception_caught_is_flagged():
    diff = (
        "--- Caller.java ---\n@@ -1,1 +1,1 @@\n"
        "-    try { opOne(key, store); } catch (ErrorA e) { log.warn(\"failed\", e); }\n"
        "+    try { opOne(key, store); } catch (ErrorB e) { log.warn(\"failed\", e); }\n"
    )
    refs = (
        "--- referenced definition (not part of this diff): Callee.java:opOne ---\n"
        "void opOne(String key, Store store) throws ErrorA { ... }"
    )
    file_contents = {
        "Caller.java": (
            "void handler() {\n"
            "    try { opOne(key, store); } catch (ErrorB e) { log.warn(\"failed\", e); }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert findings
    assert "catches ErrorB instead" in findings[0]["issue"]


def test_java_unchecked_throw_new_in_body_is_also_detected():
    # No throws clause - unchecked exception, signal comes from a real
    # `throw new X(...)` in the referenced dependency's own body instead.
    diff = (
        "--- Caller.java ---\n@@ -1,1 +1,1 @@\n"
        "-    try { opOne(key); } catch (IllegalStateException e) { log.warn(\"failed\", e); }\n"
        "+    opOne(key);\n"
    )
    refs = (
        "--- referenced definition (not part of this diff): Callee.java:opOne ---\n"
        "void opOne(String key) { if (key == null) throw new IllegalStateException(\"bad key\"); }"
    )
    file_contents = {"Caller.java": "void handler() {\n    opOne(key);\n}\n"}
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert findings
    assert "removed its exception handler" in findings[0]["issue"]


def test_java_exception_handler_that_still_matches_is_not_flagged():
    diff = (
        "--- Caller.java ---\n@@ -1,1 +1,1 @@\n"
        "-    try { opOne(key); } catch (ErrorA e) { log.warn(\"a\", e); }\n"
        "+    try { opOne(key); } catch (ErrorA e) { log.warn(\"b\", e); }\n"
    )
    refs = (
        "--- referenced definition (not part of this diff): Callee.java:opOne ---\n"
        "void opOne(String key) throws ErrorA { ... }"
    )
    file_contents = {
        "Caller.java": (
            "void handler() {\n"
            "    try { opOne(key); } catch (ErrorA e) { log.warn(\"b\", e); }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert findings == []


def test_java_catch_of_a_broader_supertype_is_not_flagged():
    # Real false positive caught by Aletheore's own Flash Review on the PR
    # that introduced this check (Aletheore/Aletheore#725): catching
    # Exception or Throwable is never wrong, since both are universal
    # supertypes of every exception type - a superclass catch still
    # handles whatever the dependency raises.
    diff = (
        "--- Caller.java ---\n@@ -1,1 +1,1 @@\n"
        "-    try { opOne(key); } catch (IOException e) { log.warn(\"a\", e); }\n"
        "+    try { opOne(key); } catch (Exception e) { log.warn(\"a\", e); }\n"
    )
    refs = (
        "--- referenced definition (not part of this diff): Callee.java:opOne ---\n"
        "void opOne(String key) throws IOException { ... }"
    )
    file_contents = {
        "Caller.java": (
            "void handler() {\n"
            "    try { opOne(key); } catch (Exception e) { log.warn(\"a\", e); }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert findings == []


def test_java_removed_handler_detected_when_only_the_catch_line_changes():
    # Real bug found independently by GLM-5.3-Flash reviewing this same PR
    # (Aletheore/Aletheore#725), more severe than it first looked: the
    # overwhelmingly common real diff shape only touches the catch clause
    # itself - `try {` and the try body stay as unchanged context lines,
    # so they never appear in hunk.removed/hunk.added at all. The original
    # _JAVA_CALL_CATCH_RE required a literal `try {...} catch(...)`
    # sequence within the same removed/added text, which this realistic
    # shape can never satisfy regardless of DOTALL - it only ever matched
    # a whole try/catch block removed-and-readded as one unit (rare) or
    # written entirely on one line (unusual Java style). Confirmed
    # directly against this file's own diff parser before fixing.
    diff = (
        "--- Caller.java ---\n@@ -1,5 +1,4 @@\n"
        " void handler() {\n"
        "     try {\n"
        "         opOne(key);\n"
        "-    } catch (ErrorA e) {\n"
        "-        log.warn(\"failed\", e);\n"
        "-    }\n"
        "+    }\n"
    )
    refs = (
        "--- referenced definition (not part of this diff): Callee.java:opOne ---\n"
        "void opOne(String key) throws ErrorA { ... }"
    )
    file_contents = {
        "Caller.java": "void handler() {\n    try {\n        opOne(key);\n    }\n}\n"
    }
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert any("removed its exception handler" in f["issue"] for f in findings)


def test_java_multicatch_that_still_covers_the_raised_exception_is_not_flagged():
    # Real false positive found independently by GLM-5.3-Flash reviewing
    # this same PR (Aletheore/Aletheore#725): replacing `catch
    # (IOException e)` with the multi-catch `catch (IOException |
    # SQLException e)` was flagged as "catches SQLException instead" even
    # though IOException is still handled - the added-handler check used
    # to require EVERY caught type to be in `raised`, instead of the
    # correct "does ANY caught type cover it" test already used on the
    # removed side.
    diff = (
        "--- Caller.java ---\n@@ -1,1 +1,1 @@\n"
        "-    try { opOne(key); } catch (IOException e) { log.warn(\"a\", e); }\n"
        "+    try { opOne(key); } catch (IOException | SQLException e) { log.warn(\"a\", e); }\n"
    )
    refs = (
        "--- referenced definition (not part of this diff): Callee.java:opOne ---\n"
        "void opOne(String key) throws IOException { ... }"
    )
    file_contents = {
        "Caller.java": (
            "void handler() {\n"
            "    try { opOne(key); } catch (IOException | SQLException e) { log.warn(\"a\", e); }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert findings == []


def test_java_equality_comparison_on_instance_field_is_not_flagged_as_mutation():
    # Real bug found independently by GLM-5.3-Flash reviewing this same PR
    # (Aletheore/Aletheore#725), confirmed directly: bare `=` in the old
    # regex matched the first `=` of `==`, so a dependency body that only
    # COMPARES instance state satisfied the "mutates shared instance
    # state" premise.
    diff = (
        "--- Caller.java ---\n@@ -1,1 +1,2 @@\n"
        "-    worker(x);\n"
        "+    ExecutorService pool = Executors.newFixedThreadPool(4);\n"
        "+    pool.submit(() -> worker(x));\n"
    )
    refs = "--- referenced definition (not part of this diff): Worker.java:worker ---\nif (this.count == expected) { return; }"
    file_contents = {
        "Caller.java": (
            "void run() {\n"
            "    ExecutorService pool = Executors.newFixedThreadPool(4);\n"
            "    pool.submit(() -> worker(x));\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert findings == []


def test_java_mutates_input_with_removed_defensive_copy_is_flagged():
    # Realistic diff shape: removing "working"'s only declaration while an
    # unchanged line still called sortItems(working) would not compile, so
    # a real diff removing the copy must also remove/replace that call in
    # the same hunk - not leave it as untouched context.
    diff = (
        "--- Caller.java ---\n@@ -1,2 +1,1 @@\n"
        "-    List<Item> working = new ArrayList<>(raw);\n"
        "-    sortItems(working);\n"
        "+    sortItems(raw);\n"
    )
    refs = (
        "--- referenced definition (not part of this diff): Callee.java:sortItems ---\n"
        "void sortItems(List<Item> items) { items.sort(...); }"
    )
    file_contents = {"Caller.java": "void run() {\n    sortItems(raw);\n}\n"}
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert any("removed the defensive copy" in f["issue"] for f in findings)


def test_java_unrelated_removed_copy_with_coincidental_variable_name_is_not_flagged():
    # Real false positive found auditing this check: it only verified SOME
    # "new ArrayList<>(x)" assignment was removed and the same raw variable
    # now reaches the call - never that the removed code actually passed
    # the copy to this call. Here the removed copy was kept for an
    # unrelated audit log, and sortItems(raw) is unchanged; the two lines
    # only coincidentally share the same source variable name.
    diff = (
        "--- Caller.java ---\n@@ -1,2 +1,1 @@\n"
        "-    List<Item> backup = new ArrayList<>(raw);\n"
        "-    auditLog.save(backup);\n"
        "+    sortItems(raw);\n"
    )
    refs = (
        "--- referenced definition (not part of this diff): Callee.java:sortItems ---\n"
        "void sortItems(List<Item> items) { items.sort(...); }"
    )
    file_contents = {"Caller.java": "void run() {\n    sortItems(raw);\n}\n"}
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert findings == []


def test_java_defensive_copy_that_remains_is_not_flagged():
    diff = (
        "--- Caller.java ---\n@@ -1,2 +1,2 @@\n"
        "+    List<Item> working = new ArrayList<>(raw);\n"
        "+    sortItems(working);\n"
    )
    refs = (
        "--- referenced definition (not part of this diff): Callee.java:sortItems ---\n"
        "void sortItems(List<Item> items) { items.sort(...); }"
    )
    file_contents = {
        "Caller.java": "void run() {\n    List<Item> working = new ArrayList<>(raw);\n    sortItems(working);\n}\n"
    }
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert findings == []


def test_java_shared_state_under_concurrency_is_flagged():
    diff = (
        "--- Caller.java ---\n@@ -1,1 +1,2 @@\n"
        "-    worker(x);\n"
        "+    ExecutorService pool = Executors.newFixedThreadPool(4);\n"
        "+    pool.submit(() -> worker(x));\n"
    )
    refs = "--- referenced definition (not part of this diff): Worker.java:worker ---\nthis.cache = x;"
    file_contents = {
        "Caller.java": (
            "void run() {\n"
            "    ExecutorService pool = Executors.newFixedThreadPool(4);\n"
            "    pool.submit(() -> worker(x));\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert any("concurrently" in f["issue"] for f in findings)


def test_java_shared_state_under_synchronized_block_is_not_flagged():
    diff = (
        "--- Caller.java ---\n@@ -1,1 +1,3 @@\n"
        "-    worker(x);\n"
        "+    ExecutorService pool = Executors.newFixedThreadPool(4);\n"
        "+    synchronized (this) {\n"
        "+        pool.submit(() -> worker(x));\n"
        "+    }\n"
    )
    refs = "--- referenced definition (not part of this diff): Worker.java:worker ---\nthis.cache = x;"
    file_contents = {
        "Caller.java": (
            "void run() {\n"
            "    ExecutorService pool = Executors.newFixedThreadPool(4);\n"
            "    synchronized (this) {\n"
            "        pool.submit(() -> worker(x));\n"
            "    }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert findings == []


def test_java_retry_loop_mutation_is_flagged():
    diff = (
        "--- Caller.java ---\n@@ -1,1 +1,2 @@\n"
        "-    writeRecord(key, value);\n"
        "+    for (int i = 0; i < retries; i++) {\n"
        "+        writeRecord(key, value);\n"
        "+    }\n"
    )
    refs = "--- referenced definition (not part of this diff): Store.java:writeRecord ---\nstore.put(key, value);"
    file_contents = {
        "Caller.java": (
            "void run() {\n"
            "    for (int i = 0; i < retries; i++) {\n"
            "        writeRecord(key, value);\n"
            "    }\n"
            "}\n"
        )
    }
    findings = find_semantic_regressions(diff, file_contents, refs)
    assert any("could run more than once" in f["issue"] for f in findings)


def test_java_runtime_exec_with_concatenation_is_flagged():
    diff = (
        "--- Runner.java ---\n@@ -1,1 +1,1 @@\n"
        "-    // no-op\n"
        "+    Runtime.getRuntime().exec(\"ping \" + host);\n"
    )
    file_contents = {"Runner.java": "void run() {\n    Runtime.getRuntime().exec(\"ping \" + host);\n}\n"}
    findings = find_semantic_regressions(diff, file_contents, "")
    assert any("inject extra arguments" in f["issue"] for f in findings)
    # Real false positive caught by Aletheore's own Flash Review on the PR
    # that introduced this check (Aletheore/Aletheore#725): Runtime.exec
    # never invokes a shell, so the finding must not claim shell injection
    # or shell metacharacters - it may still correctly say it does NOT
    # invoke a shell, which is why this checks the specific wrong claim
    # rather than the bare word "shell".
    assert not any("shell injection" in f["issue"].lower() or "shell metacharacter" in f["issue"].lower() for f in findings)


def test_java_process_builder_is_never_flagged_even_with_concatenation():
    # Real false positive caught by Aletheore's own Flash Review on the PR
    # that introduced this check (Aletheore/Aletheore#725): ProcessBuilder
    # never invokes a shell, and passing one concatenated string as its
    # sole argument doesn't correspond to a real exploitable shape at all
    # (it just names one literal program with a space in it) - dropped
    # from this check entirely rather than kept with a corrected message.
    diff = (
        "--- Runner.java ---\n@@ -1,1 +1,1 @@\n"
        "-    // no-op\n"
        "+    new ProcessBuilder(\"ping \" + host).start();\n"
    )
    file_contents = {"Runner.java": "void run() {\n    new ProcessBuilder(\"ping \" + host).start();\n}\n"}
    findings = find_semantic_regressions(diff, file_contents, "")
    assert findings == []


def test_go_shell_injection_with_sh_c_is_flagged():
    diff = (
        "--- runner.go ---\n@@ -1,1 +1,1 @@\n"
        "-\t// no-op\n"
        '+\texec.Command("sh", "-c", "ping " + host)\n'
    )
    file_contents = {"runner.go": 'func run() {\n\texec.Command("sh", "-c", "ping " + host)\n}\n'}
    findings = find_semantic_regressions(diff, file_contents, "")
    assert any("shell-injection" in f["issue"] for f in findings)


def test_go_shell_injection_with_full_path_sh_is_flagged():
    # Real gap found in a reverse-audit of #725/#726: the check only
    # matched the bare "sh"/"bash" literal, so exec.Command("/bin/sh",
    # "-c", ...) - at least as common in real Go code as the bare name -
    # went undetected.
    diff = (
        "--- runner.go ---\n@@ -1,1 +1,1 @@\n"
        "-\t// no-op\n"
        '+\texec.Command("/bin/sh", "-c", "ping " + host)\n'
    )
    file_contents = {"runner.go": 'func run() {\n\texec.Command("/bin/sh", "-c", "ping " + host)\n}\n'}
    findings = find_semantic_regressions(diff, file_contents, "")
    assert any("shell-injection" in f["issue"] for f in findings)


def test_go_shell_injection_with_full_path_bash_is_flagged():
    diff = (
        "--- runner.go ---\n@@ -1,1 +1,1 @@\n"
        "-\t// no-op\n"
        '+\texec.Command("/usr/local/bin/bash", "-c", "ping " + host)\n'
    )
    file_contents = {
        "runner.go": 'func run() {\n\texec.Command("/usr/local/bin/bash", "-c", "ping " + host)\n}\n'
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert any("shell-injection" in f["issue"] for f in findings)


def test_go_binary_name_merely_containing_sh_is_not_flagged():
    # The path-prefix widening must not turn into a substring match - a
    # binary whose name happens to contain "sh" (e.g. "fish") is not a
    # shell invocation.
    diff = (
        "--- runner.go ---\n@@ -1,1 +1,1 @@\n"
        "-\t// no-op\n"
        '+\texec.Command("fish", "-c", "ping " + host)\n'
    )
    file_contents = {"runner.go": 'func run() {\n\texec.Command("fish", "-c", "ping " + host)\n}\n'}
    findings = find_semantic_regressions(diff, file_contents, "")
    assert findings == []


def test_go_direct_exec_command_is_not_flagged():
    diff = (
        "--- runner.go ---\n@@ -1,1 +1,1 @@\n"
        "-\t// no-op\n"
        '+\texec.Command("ping", host)\n'
    )
    file_contents = {"runner.go": 'func run() {\n\texec.Command("ping", host)\n}\n'}
    findings = find_semantic_regressions(diff, file_contents, "")
    assert findings == []


def test_go_asymmetric_cache_trust_is_flagged():
    # Real shape from grafana/grafana#103633: a new denial-cache hit
    # returns immediately, but a cache hit via a getCached* helper only
    # short-circuits for one of its two outcomes.
    diff = (
        "--- service.go ---\n@@ -1,1 +1,20 @@\n"
        "-\t// no-op\n"
        "+\tif _, ok := s.permDenialCache.Get(ctx, key); ok {\n"
        "+\t\ts.metrics.Inc()\n"
        "+\t\treturn &Response{Allowed: false}, nil\n"
        "+\t}\n"
        "+\n"
        "+\tcachedPerms, err := s.getCachedIdentityPermissions(ctx, ns, action)\n"
        "+\tif err == nil {\n"
        "+\t\tallowed, err := s.checkPermission(ctx, cachedPerms, req)\n"
        "+\t\tif err != nil {\n"
        "+\t\t\treturn deny, err\n"
        "+\t\t}\n"
        "+\t\tif allowed {\n"
        "+\t\t\treturn &Response{Allowed: allowed}, nil\n"
        "+\t\t}\n"
        "+\t}\n"
        "+\n"
        "+\tpermissions, err := s.getIdentityPermissions(ctx, ns, action)\n"
    )
    file_contents = {"service.go": ""}
    findings = find_semantic_regressions(diff, file_contents, "")
    assert any("don't get the same trust" in f["issue"] for f in findings)


def test_go_symmetric_cache_guards_both_returning_is_not_flagged():
    diff = (
        "--- service.go ---\n@@ -1,1 +1,10 @@\n"
        "-\t// no-op\n"
        "+\tif _, ok := s.permCache.Get(ctx, key); ok {\n"
        "+\t\treturn &Response{Allowed: true}, nil\n"
        "+\t}\n"
        "+\n"
        "+\tif _, ok := s.permDenialCache.Get(ctx, key); ok {\n"
        "+\t\treturn &Response{Allowed: false}, nil\n"
        "+\t}\n"
    )
    file_contents = {"service.go": ""}
    findings = find_semantic_regressions(diff, file_contents, "")
    assert findings == []


def test_go_single_cache_guard_is_not_flagged():
    # Needs at least two distinct cache-like guards to say anything about
    # asymmetry - one guard alone has nothing to be asymmetric relative to.
    diff = (
        "--- service.go ---\n@@ -1,1 +1,10 @@\n"
        "-\t// no-op\n"
        "+\tcachedPerms, err := s.getCachedIdentityPermissions(ctx, ns, action)\n"
        "+\tif err == nil {\n"
        "+\t\tif allowed {\n"
        "+\t\t\treturn &Response{Allowed: allowed}, nil\n"
        "+\t\t}\n"
        "+\t}\n"
    )
    file_contents = {"service.go": ""}
    findings = find_semantic_regressions(diff, file_contents, "")
    assert findings == []


def test_java_shaped_text_in_a_python_docstring_is_not_flagged():
    # Real false positive found independently by GLM-5.3-Flash reviewing
    # PR #725 with PR-Agent's own prompt structure (a genuinely different
    # finding class than the Aletheore-prompt run caught): none of the
    # Java/Go-specific checks were gated by file extension, so a Python
    # docstring showing a Java code example as documentation produced a
    # real "empty catch block" finding on a .py file. Confirmed directly
    # before fixing.
    diff = (
        "--- docs_example.py ---\n@@ -1,2 +1,4 @@\n"
        ' def foo():\n'
        '     """Example:\n'
        "+    try {\n"
        "+        risky();\n"
        "+    } catch (IOException e) {\n"
        "+    }\n"
        '     """\n'
    )
    file_contents = {
        "docs_example.py": (
            'def foo():\n'
            '    """Example:\n'
            "    try {\n"
            "        risky();\n"
            "    } catch (IOException e) {\n"
            "    }\n"
            '    """\n'
        )
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert findings == []


def test_go_shaped_text_in_a_javascript_file_is_not_flagged():
    diff = (
        "--- example.js ---\n@@ -1,1 +1,1 @@\n"
        "-    // no-op\n"
        '+    const example = \'exec.Command("sh", "-c", "ping " + host)\';\n'
    )
    file_contents = {
        "example.js": 'function foo() {\n    const example = \'exec.Command("sh", "-c", "ping " + host)\';\n}\n'
    }
    findings = find_semantic_regressions(diff, file_contents, "")
    assert findings == []


def test_resource_leak_nearby_window_indexes_by_real_newline_lines_not_splitlines():
    # Real gap found in a backward audit: _resource_leak_findings' own
    # "is there still a close() nearby" window indexed source.splitlines()
    # by hunk.new_start/new_end - real, \n-based line numbers parsed
    # straight from GitHub's diff headers. splitlines() also breaks on
    # \v, \f, \x1c-\x1e, NEL, LS, and PS, none of which GitHub or git treat
    # as a line boundary, so a file with one of those characters anywhere
    # earlier than the hunk silently windowed around the WRONG lines - this
    # exact fixture's real f.close() sits well within the check's own
    # +/-8-line tolerance of the hunk, but the ten form-feed characters
    # near the top of the file shift every subsequent splitlines() index by
    # ten, pushing the window past it. Before the fix this fired a false
    # "resource leak" finding for a file where the resource genuinely is
    # closed nearby; after the fix it correctly finds the close() and
    # reports nothing.
    diff = "--- service.py ---\n@@ -5,1 +5,1 @@\n-    f.close()\n+    pass\n"
    file_contents = {
        "service.py": (
            "header\n"
            + ("\x0c" * 10)
            + "\nstmt1\nstmt2\nstmt3\nstmt4\nstmt5\nf.close()\nstmt6\nstmt7\nstmt8\nstmt9\n"
        )
    }

    findings = find_semantic_regressions(diff, file_contents, "")

    assert findings == []


# find_static_analysis_regressions and its tests were removed 2026-09-21
# along with the function itself - see semantic_checks.py's comment at the
# old call site for why (a real, controlled experiment measured it making
# Flash Review's recall/precision worse, not better).
