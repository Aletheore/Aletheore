# Graph taint: return-value and alias flow across calls

The graph-taint passes (Python, JS/TS, Java, Kotlin, C#, Go, PHP, Ruby, Rust, Swift, C/C++)
share one engine, `src/aletheore/static_analysis/graph_taint_flow.py`. Each language module
supplies a thin `LanguageAdapter` (grammar facts) and a `ClassModel` per taint class
(general, html, path, and for some languages ldap and structured).

## What is modeled

For every function and taint class the engine computes a `ReturnSummary`:

| field | meaning |
|---|---|
| `returns_source` | the return value carries a request source (`source` gives file and line) |
| `returned_parameters` | parameters whose value can reach the return value |
| `writes` | out-parameter, field and container writes visible to the caller: `{target, from_parameters, from_source}` |

A call site `x = f(a)` taints `x` only through what `f`'s summary says. A helper that ignores
its argument, returns a constant, or sanitizes for the class (numeric parse, HTML escape,
path basename) no longer taints the caller. A helper that returns a request source taints
the caller even when no argument is tainted, and a request handler becomes a root when a
resolved callee hands it a source (`flow_source` then points at the helper's file and line).

Alias handling inside a function: field paths (`self.q`, `this.q`, `$this->q`, `s.q`) are
field-sensitive and an exact-path store with a clean value clears them; container and
builder mutators (`append`, `push`, `add`, `<<`, `push_str`, `Collections.addAll`...);
element and pointer stores (`a[i] = v`, `*out = v`); compound assignment (weak update);
destructuring and pattern bindings; loop variables; out/ref/inout parameters.

## Conservative fallbacks (no summary)

The engine returns no summary, and the pass keeps its original rule (a call that mentions a
tainted value yields a tainted value), when:

- the callee is unresolved or dynamic (not in the call graph);
- the call graph has a recursion cycle through the callee;
- the callee's return expression reads instance state (`self`, `this`, receiver, `@ivar`, an unqualified C++ member);
- the callee has more than 64 return expressions;
- Go: named results with a bare `return`.

## Export

```python
from aletheore.static_analysis.graph_taint_return_export import export_return_flow
report = export_return_flow(repo_path, call_graph, "python")   # or any of supported_languages()
```

```jsonc
{
  "schema": "aletheore.graph-return-flow/1",
  "language": "python",
  "functions": [{
    "file": "util.py", "name": "pick", "line": 1, "parameters": ["v"],
    "summaries": {                         // one entry per taint class; null = conservative fallback
      "general": {"returns_source": false, "returned_parameters": ["v"], "source": null, "writes": []}
    },
    "calls": [                             // every call site in the function
      {"line": 4, "callee": "run", "callee_file": "db.py",
       "resolution": "resolved",           // resolved | any lower confidence the call graph reports
       "effect": "summarized"}             // summarized | conservative-fallback
    ]
  }],
  "skipped": []
}
```

## Fixtures

`src/tests/test_graph_taint_return_flow.py` holds the executable fixtures, one section per
language: returned source, passthrough chain, sanitizer return, ignored argument, out-parameter /
field / container writes, compound assignment, loop and destructuring aliases, unresolved
calls, plus the export tests above.
