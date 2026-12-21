# Graph taint: return-value and alias flow across calls

The graph-taint passes (Python, JS/TS, Java, Kotlin, C#, Go, PHP, Ruby, Rust, Swift, C/C++)
share one engine, `src/aletheore/static_analysis/graph_taint_flow.py`. Each language module
supplies a thin `LanguageAdapter` (grammar facts) and a `ClassModel` per taint class
(general, html, path, and for some languages ldap and structured).

## What is modeled

For every function and taint class the engine computes a `ReturnSummary`:

| field | meaning |
| --- | --- |
| `returns_source` | the return value carries a request source (`source` gives file and line) |
| `returned_parameters` | parameters whose value can reach the return value |
| `writes` | out-parameter, field and container writes visible to the caller: `{target, from_parameters, from_source}` |
| `read_fields` | receiver fields the return value reads (`.q`; `""` means the receiver itself, as in `return this`) |
| `clears` | receiver fields the method unconditionally overwrites with a clean value |
| `returned_object_fields` | for a function that returns an object literal (`Box{q: v}`, `Self { q: v }`): `{field, from_parameters, from_source}` |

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

## Object-level (receiver field) state

Objects are tracked field by field on the variable that holds them. `b.set(x); b.get()` taints
the `get` result, `b.table()` over an untouched field stays clean, `b.reset()` (an unconditional
clean overwrite) clears the field, and a conditional overwrite does not. Builders that return
`this`/`self` write through the temporary receiver, so `Box().with(x)` taints the variable it is
assigned to. Constructors with a body write their fields on the constructed variable;
constructors without one use their declaration (Kotlin primary constructors, C# records and
primary constructors, Swift memberwise). Unqualified field names (Java, Kotlin, C#, Swift, C++)
and Ruby `@ivar`/accessor pairs map to the same `<root>.<field>` path. Struct and composite
literals (Rust, Go) bind their fields on the receiving variable, and a factory that returns a
literal (`NewBox(v)`, `Box::new(v)`) does the same through `returned_object_fields`. A variable's
class comes from a constructor, a fluent return of self, a returned literal or a declaration, and
resolves `b.m()` to `Class.m`. A summarized method call skips the mutator-name heuristic.

Constructors are matched by arity and, for same-arity overloads, by the static type of each
argument (string, number, bool or class name from literals, parameters and declarations; an
argument whose type cannot be told keeps the overload ambiguous, so the conservative rule applies).
This covers Java, C#, Kotlin secondary constructors (including `this(...)` delegation) and C++.
C++ declarations (`Box b(x)`, `Box b{x}`, `Box b;`, `Box b = Box(x)`, including the case tree-sitter
reads as a function declaration) and member-initializer lists are constructor calls, and C++ method
edges (`Box::get`) resolve to their definitions. C# property accessors with bodies are summarized
like any other method.

Recursion (self and mutual) is solved by fixpoint iteration: a call back into a function being
summarized sees its provisional summary, the cycle head recomputes until the summary is stable, and
only a cycle that does not converge within 6 rounds falls back to the conservative rule.

Known limit: a callee with no call-graph edge (unknown library, reflection, dynamic dispatch the
graph cannot resolve) has nothing to summarize, so a call that mentions a tainted value yields a
tainted value. The export marks every such call site `conservative-fallback`. A C++ library class
with no constructor in the repository carries the argument on the whole object. An unresolved
method call on a receiver is tainted when any tracked field under that receiver is tainted.

## Conservative fallbacks (no summary)

The engine returns no summary, and the pass keeps its original rule (a call that mentions a
tainted value yields a tainted value), when:

- the callee is unresolved or dynamic (not in the call graph);
- a recursion cycle through the callee does not converge (cycles that do are summarized);
- the callee has more than 64 return expressions;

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
      "general": {"returns_source": false, "returned_parameters": ["v"], "source": null, "writes": [],
                  "read_fields": [], "clears": [], "returned_object_fields": []}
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
