"""Code inside components, templates and notebooks is read on its real lines, and markup never is."""
import json

import pytest

from aletheore.call_edges import build_call_graph
from aletheore.function_facts import scan, store
from aletheore.function_facts.build import extract_repo


@pytest.fixture()
def read(tmp_path):
    def one(path: str, source: str | bytes):
        (tmp_path / path).write_bytes(source if isinstance(source, bytes) else source.encode())
        (facts,) = [f for f in extract_repo(tmp_path) if f.file == path]
        return facts
    return one


def _calls(facts) -> set[tuple[str, int]]:
    return {(c.callee_text, c.line) for fn in facts.functions for c in fn.calls}


def _conditions(facts) -> set[str]:
    return {c.text for fn in facts.functions for c in fn.conditions}


def _context(facts, callee: str) -> list[tuple[str, str]]:
    (call,) = [c for fn in facts.functions for c in fn.calls if c.callee_text == callee]
    return [(c.kind, c.text) for c in call.context]


VUE = "<template>\n  <p>not_code()</p>\n</template>\n<!-- <script>not_code()</script> -->\n<script%s>\nimport a from 'a'\nif (ok) {\n  save(1)\n}\n</script>\n<style>\n.not_code { }\n</style>\n"
NOTEBOOK = json.dumps({
    "cells": [
        {"cell_type": "markdown", "source": ["not_code()\n"]},
        {"cell_type": "code", "metadata": {}, "outputs": [{"text": ["output_only()\n"]}], "source": ["%matplotlib inline\n", "!pip install x\n", "if ok:\n", "    save(1)\n", "def f(a):\n", "    return g(a)"]},
        {"cell_type": "code", "metadata": {}, "outputs": [], "source": ["%%bash\n", "not_code()\n"]},
        {"cell_type": "code", "metadata": {}, "outputs": [], "source": ["%%time\n", "late()"]},
    ],
    "metadata": {"kernelspec": {"language": "python"}},
}, indent=1)


def _line(text: str, needle: str) -> int:
    return next(i for i, line in enumerate(text.splitlines(), 1) if needle in line)


CASES = {
    "a.vue": (VUE % "", 8), "b.vue": (VUE % ' setup lang="ts"', 8), "a.svelte": (VUE % ' lang="ts"', 8),
    "a.html.erb": ("<h1>not_code()</h1>\n<%# not_code() %>\n<% if ok %>\n  <p><%= save(1) %></p>\n<% end %>\n", 4),
    "a.cshtml": ("@model Foo\n<p>not_code()</p>\n@* not_code() *@\n@{\n    if (ok) { save(1); }\n}\n", 5),
    "a.razor": ("@page \"/x\"\n<p>not_code()</p>\n@code {\n    void F() {\n        if (ok) { save(1); }\n    }\n}\n", 5),
    "a.jsp": ("<%@ page import=\"not_code()\" %>\n<%-- not_code() --%>\n<p>not_code()</p>\n<% if (ok) { %>\n  <b><%= save(1) %></b>\n<% } %>\n", 5),
    "a.blade.php": ("<p>not_code()</p>\n{{-- not_code() --}}\n@if (ok)\n  {{ save(1) }}\n@endif\n", 4),
    "a.ipynb": (NOTEBOOK, _line(NOTEBOOK, "save(1)")),
}


@pytest.mark.parametrize("path", list(CASES))
def test_an_embedded_call_and_condition_are_found_on_their_real_line(read, path):
    source, line = CASES[path]
    facts = read(path, source)
    assert ("save", line) in _calls(facts) and "ok" in _conditions(facts) and not facts.partial
    assert ("if", "ok") in _context(facts, "save")


@pytest.mark.parametrize("path", list(CASES))
def test_markup_is_never_read_as_code(read, path):
    assert "not_code" not in repr(read(path, CASES[path][0]))


def test_notebook_outputs_are_ignored_and_lines_are_the_files(read):
    facts = read("a.ipynb", NOTEBOOK)
    assert "output_only" not in repr(facts)
    f = next(fn for fn in facts.functions if fn.qualified_name == "f")
    assert (f.start_line, f.end_line, f.returns[0].line) == (_line(NOTEBOOK, "def f"), _line(NOTEBOOK, "return g"), _line(NOTEBOOK, "return g"))
    assert "late" in {c for c, _ in _calls(facts)}


def test_a_broken_notebook_is_skipped_as_failed(read):
    assert read("a.ipynb", b"{").skipped == "failed"


def test_a_notebook_is_measured_by_its_code_not_its_pictures(read):
    book = json.loads(NOTEBOOK)
    book["cells"][1]["outputs"] = [{"data": {"image/png": "A" * 1_500_000}}]
    facts = read("a.ipynb", json.dumps(book))
    assert facts.skipped == "" and facts.functions


def test_shell_lines_in_a_notebook_do_not_spoil_the_rest(read):
    rows = ["pip install x==1.0\n", "conda install y\n", "files = !ls\n", "x?\n", "save(1)"]
    facts = read("a.ipynb", json.dumps({"cells": [{"cell_type": "code", "source": rows}]}))
    assert not facts.partial and {c for c, _ in _calls(facts)} == {"save"}


def test_two_scripts_in_one_component(read):
    facts = read("a.vue", '<script lang="ts">\nexport const a = first()\n</script>\n<script setup lang="ts">\nconst b: number = second()\n</script>\n')
    assert {("first", 2), ("second", 5)} <= _calls(facts) and not facts.partial


VUE_MARKUP = """<template>
  <p v-if="user.isAdmin()">{{ label(1) }} not_code()</p>
  <p v-else-if="ok">{{ other() }}</p>
  <b v-else>{{ rest() }}</b>
  <li v-for="(x, i) in items()" :key="x.id" @click="open(x)">{{ show(x) }}<br></li>
  <button @click="save" v-on:keyup.enter="a = 1; b()" :class="{ on: isOn() }">x > y</button>
  <c :d="n &amp;&amp; both(&quot;x&quot;)" title="not_code()" #item="{ not_code }"/>
</template>
<script setup lang="ts">
const t: number = setup()
</script>
"""


def test_vue_markup_expressions(read):
    facts = read("a.vue", VUE_MARKUP)
    want = {("user.isAdmin", 2), ("label", 2), ("other", 3), ("rest", 4), ("items", 5), ("open", 5), ("show", 5), ("save", 6), ("b", 6), ("isOn", 6), ("both", 7), ("setup", 10)}
    assert want <= _calls(facts) and "not_code" not in repr(facts) and not facts.partial
    assert _context(facts, "label") == [("if", "user.isAdmin()")] and _context(facts, "other") == [("else", "user.isAdmin()"), ("if", "ok")]
    assert [k for k, _ in _context(facts, "show")] == ["loop"] and _context(facts, "setup") == []


def test_a_vue_binding_named_like_a_keyword(read):
    facts = read("a.vue", '<template>\n  <i :class="class" :for="for">{{ show(1) }}</i>\n</template>\n')
    assert _calls(facts) == {("show", 2)} and not facts.partial


SVELTE_MARKUP = """<script>
  let a = setup()
</script>
{#if user.isAdmin()}
  <button on:click={save} onclick={() => go(1)} title="a {tip()}">not_code() don't</button>
{:else if ok}
  {@html raw(x)}
{:else}
  {rest()}
{/if}
{#each items() as item, i (item.id)}
  <Row {item} {...props()} bind:value={item.v}/>
{:else}
  {none()}
{/each}
{#await load() then v}{use(v)}{:catch e}{fail(e)}{/await}
<style>.a { color: not_code }</style>
"""


def test_svelte_markup_expressions(read):
    facts = read("a.svelte", SVELTE_MARKUP)
    want = {("setup", 2), ("user.isAdmin", 4), ("save", 5), ("go", 5), ("tip", 5), ("raw", 7), ("rest", 9), ("items", 11), ("props", 12), ("none", 14), ("load", 16), ("use", 16), ("fail", 16)}
    assert want <= _calls(facts) and "not_code" not in repr(facts) and not facts.partial
    assert _context(facts, "raw") == [("else", "user.isAdmin()"), ("if", "ok")] and [k for k, _ in _context(facts, "props")] == ["loop"]
    assert _context(facts, "none") == []


@pytest.mark.parametrize("path,source", [
    ("a.erb", "<% top() %>\n<script>\n  if (ok) { track(<%= id() %>, '<%= x %>'); }\n  function f() { return g(); }\n</script>\n"),
    ("a.jsp", "<% top(); %>\n<script>\n  if (ok) { track(<%= id() %>, '<%= x %>'); }\n  function f() { return g(); }\n</script>\n"),
    ("a.blade.php", "@php top(); @endphp\n<script>\n  if (ok) { track({{ id() }}, '{{ $x }}'); }\n  function f() { return g(); }\n</script>\n"),
    ("a.cshtml", "@{ top(); }\n<script>\n  if (ok) { track(@id(), '@Model.X'); }\n  function f() { return g(); }\n</script>\n"),
    ("a.php", "<?php top(); $s = '<script>not_code()</script>'; ?>\n<script>\n  if (ok) { track(<?= id() ?>, '<?= $x ?>'); }\n  function f() { return g(); }\n</script>\n"),
])
def test_a_script_inside_a_server_template(read, path, source):
    facts = read(path, source)
    assert {("top", 1), ("id", 3), ("track", 3), ("g", 4)} <= _calls(facts) and "not_code()" not in {c for c, _ in _calls(facts)}
    assert _context(facts, "track") == [("if", "ok")] and not facts.partial
    assert {"<module>", "<script>", "f"} <= {fn.qualified_name for fn in facts.functions}


def test_a_scan_reads_scripts_in_templates_too(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "a.erb").write_text("<% top() %>\n<script>track()</script>\n")
    assert scan.refresh(repo, build_call_graph(repo)) is not None
    assert _calls(store.load(repo)[0]) == {("top", 1), ("track", 2)}


def test_a_data_block_is_not_a_script(read):
    assert _calls(read("a.svelte", '<script type="application/ld+json">\n{"a": not_code()}\n</script>\n')) == set()


def test_erb_blocks_and_neighbours_on_one_line(read):
    facts = read("a.erb", "<%= form_for(x) do |f| %><%= f.text(:y) %><%= f.go() -%><% end %>\n<% xs.each do |x| %>\n<%= render(x) %><% end %>\n<%% not_code() %>\n<% a() # not_code() %>\n<%= b() %>")
    assert {("f.text", 1), ("f.go", 1), ("render", 3), ("a", 5), ("b", 6)} <= _calls(facts) and "not_code" not in repr(facts) and not facts.partial
    assert _context(facts, "render") == [("loop", "xs")]


RAZOR = """@using A.B
@if (User.IsAdmin()) {
    <a href="@Url.Action("Drop")">don't not_code()</a>
    Audit(1);
} else {
    @:not_code() @Html.Raw(x)
}
@foreach (var i in Items()) {
    <li>@i.Name() me@not_code.com</li>
}
<b>@(Total(3))</b> @await Html.PartialAsync("p") @Model.Name @@not_code()
<button @onclick="() => Save(1)">x</button>
@functions {
    int F() { return G(); }
}
"""


def test_razor_expressions_and_control_flow(read):
    facts = read("Page.cshtml", RAZOR)
    want = {("User.IsAdmin", 2), ("Url.Action", 3), ("Audit", 4), ("Html.Raw", 6), ("Items", 8), ("i.Name", 9), ("Total", 11), ("Html.PartialAsync", 11), ("Save", 12), ("G", 14)}
    assert want <= _calls(facts) and "not_code" not in repr(facts) and not facts.partial
    assert _context(facts, "Url.Action") == [("if", "User.IsAdmin()")] and _context(facts, "Html.Raw") == [("else", "User.IsAdmin()")]
    assert "Page.F" in {fn.qualified_name for fn in facts.functions}


BLADE = """@extends('layout')
@can('update', $post)
  {!! raw($post) !!}
@elsecan('view', $post)
  @include('part', ['a' => part()])
@endcan
@forelse ($xs as $x)
  {{ show($x) }}
@empty
  {{ none() }}
@endforelse
@unless (busy()) {{ go() }} @endunless
@php
  $a = work();
@endphp
<?php other(); ?> @{{ not_code() }} a@if.not_code() @media (not_code)
@switch(kind()) @case(1) {{ one() }} @break @default {{ rest() }} @endswitch
@verbatim {{ not_code() }} @endverbatim
@auth {{ inside() }} @endauth
"""


def test_blade_directives_and_control_flow(read):
    facts = read("a.blade.php", BLADE)
    want = {("can", 2), ("raw", 3), ("can", 4), ("part", 5), ("show", 8), ("none", 10), ("busy", 12), ("go", 12), ("work", 14), ("other", 16), ("kind", 17), ("one", 17), ("rest", 17), ("inside", 19)}
    assert want <= _calls(facts) and "not_code" not in repr(facts) and not facts.partial
    assert _context(facts, "raw") == [("if", "can('update', $post)")] and [k for k, _ in _context(facts, "show")] == ["loop"]


def test_jsp_declarations_are_methods_of_the_page(read):
    facts = read("user-list.jsp", "<%! int f() { return g(); } %>\n<% a(); %><% b(); %>\n")
    assert "user_list.f" in {fn.qualified_name for fn in facts.functions} and {("g", 1), ("a", 2), ("b", 2)} <= _calls(facts)


def test_crlf_keeps_the_lines(read):
    assert ("save", 8) in _calls(read("a.vue", (VUE % "").replace("\n", "\r\n")))


def test_a_scan_stores_them_and_notices_moved_lines(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    repo = tmp_path / "r"
    repo.mkdir()

    def lines(source: str) -> set[tuple[str, int]]:
        (repo / "a.ipynb").write_text(source)
        assert scan.refresh(repo, build_call_graph(repo)) is not None
        return _calls(store.load(repo)[0])
    assert ("save", _line(NOTEBOOK, "save(1)")) in lines(NOTEBOOK)
    moved = NOTEBOOK.replace('"output_only()\\n"', '"output_only()\\n",\n     "more\\n"')
    assert ("save", _line(NOTEBOOK, "save(1)") + 1) in lines(moved)


def test_lines_stay_right_after_a_loop_over_several_lines(read):
    vue = '<template>\n  <li\n    :class="cls()"\n    v-for="\n      (item, i) in\n        items()\n    "\n    @click\n      =\n      "open(item)"\n  >{{ show(item) }}</li>\n</template>\n<script>\nfunction later() { return g() }\n</script>\n'
    assert {("cls", 3), ("items", 6), ("open", 10), ("show", 11), ("g", 14)} <= _calls(read("a.vue", vue))
    svelte = "{#each\n  items()\n  as\n  { id,\n    name }\n  (key(id))}\n  {show(id)}\n{/each}\n<script>\nfunction later() { return g() }\n</script>\n"
    facts = read("a.svelte", svelte)
    assert {("items", 2), ("show", 7), ("g", 10)} <= _calls(facts) and not facts.partial


def test_a_percent_sign_inside_an_expression_is_not_a_magic(read):
    source = ["msg = fmt('%s'\n", "    % name)\n", "text = \"\"\"\n", "!not_code\n", "\"\"\"\n", "n = a \\\n", "  % b\n", "%time run()\n", "def go():\n", "    return h()\n"]
    facts = read("a.ipynb", json.dumps({"cells": [{"cell_type": "code", "source": source}]}, indent=1))
    assert {c for c, _ in _calls(facts)} == {"fmt", "h"} and "go" in {f.qualified_name for f in facts.functions} and not facts.partial


def test_a_page_whose_scripts_cannot_be_read_says_so(read):
    facts = read("a.php", "<?php top(); ?>\n" + "<script <!--\n" * 5000)
    assert ("top", 1) in _calls(facts) and facts.partial


def test_notebook_handles_non_string_language_metadata(read):
    doc = {"metadata": {"kernelspec": {"language": 123}}, "cells": [{"cell_type": "code", "source": "x = foo()\n"}]}
    facts = read("a.ipynb", json.dumps(doc))
    assert ("foo", 1) in _calls(facts)
