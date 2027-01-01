"""A small file must not be able to hold up a scan, whatever is in it."""
import time

import pytest

from aletheore.function_facts.build import extract_repo

K = 150_000
LIMIT = 15        # seconds of processor time; each takes 0.2 to 2 on an idle machine, and took 13 to minutes before


def _repeat(text, size=K):
    """On lines of ordinary length: a file of one long line is skipped as minified before anything reads it."""
    line = text * (80 // len(text) or 1) + "\n"
    return line * (size // len(line))


FILES = [
    ("a.svelte", _repeat("{")), ("a.svelte", _repeat("{/*")), ("a.svelte", "{#each " + _repeat(" as [") + "}"), ("a.svelte", "{#each a" + (" " * 80 + "\n") * (K // 81) + "}"), ("a.svelte", "{#await a" + (" " * 80 + "\n") * (K // 81) + "}"),
    ("a.svelte", "{" + _repeat("\\\"\\\n")), ("a.svelte", _repeat("<!--")), ("a.svelte", _repeat("<style>")), ("a.svelte", _repeat("<script>")),
    ("a.vue", "<template>" + _repeat("<a ") + "</template>"), ("a.vue", "<template>" + _repeat("<a \"") + "</template>"), ("a.vue", _repeat("<template>")), ("a.vue", "<template>" + _repeat("{{") + "</template>"),
    ("a.vue", "<template>" + _repeat("<a {") + "</template>"), ("a.vue", _repeat("<script ")),
    ("a.erb", _repeat("<%")), ("a.erb", "<% " + _repeat("# ") + " \" %>"), ("a.jsp", _repeat("<%")), ("a.jsp", _repeat("<%--")),
    ("a.blade.php", _repeat("{{")), ("a.blade.php", _repeat("@if(")), ("a.blade.php", _repeat("@verbatim ")), ("a.blade.php", _repeat("@php ")), ("a.blade.php", "<script>" + _repeat("{!!") + "</script>"),
    ("a.cshtml", _repeat("@a(")), ("a.cshtml", _repeat("@*")), ("a.cshtml", _repeat("@{")), ("a.cshtml", "@{" + _repeat("<a ") + "}"), ("a.cshtml", "@{" + _repeat("<a></a>;") + "}"),
    ("a.ipynb", '{"cells": [\n"' + _repeat('\\"')), ("a.ipynb", '{"cells": [{"cell_type": "code", "source": [' + _repeat('"%", ') + '"x"]}]}'), ("a.ipynb", '{"cells": [' + _repeat(" ") + ' x'),
    ("a.php", "<?php f(); ?>" + _repeat("<script ")),
    ("a.js", "x = " + _repeat("{a:", 10_000)), ("a.js", _repeat("f(", 10_000)), ("a.js", "x = " + _repeat("{a:", 90_000) + "1" + _repeat("}", 30_000)), ("a.js", _repeat("f(", 40_000) + "1" + _repeat(")", 20_000)),
    ("a.py", "x = " + _repeat("[", 3_000) + _repeat("]", 3_000)), ("a.js", "f(" + _repeat("{a: 'b', c: 1}, ", 100_000) + ")"),
]


@pytest.mark.parametrize("path,source", FILES, ids=[f"{p}-{s[:14]!r}" for p, s in FILES])
def test_a_hostile_file_is_given_up_on(tmp_path, path, source):
    (tmp_path / path).write_text(source)
    start = time.process_time()
    [facts] = extract_repo(tmp_path)
    assert time.process_time() - start < LIMIT and facts.skipped in ("", "failed")       # it was read, not skipped for its shape


def test_a_php_file_over_one_megabyte_is_still_searched_for_scripts(tmp_path):
    (tmp_path / "big.php").write_text("<script>\n" * 130_000)
    start = time.process_time()
    [facts] = extract_repo(tmp_path)
    assert facts.skipped != "too_large" and time.process_time() - start < LIMIT
