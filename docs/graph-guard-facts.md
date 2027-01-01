# Graph guard facts

`aletheore.static_analysis.graph_guard_facts` answers one question for a taint finding: **does a sanitizer check provably protect this sink?** Every graph-taint finding in all 11 languages (Python, JavaScript/TypeScript, Java, C#, Go, Rust, Kotlin, Swift, PHP, Ruby, C/C++) now carries a `guard` block (schema `aletheore.graph-guard-facts/1`).

## What it tracks

- **Which value was checked.** State maps access paths (`x`, `this.q`) to value ids. `y = x` shares the id (an alias); any other write mints a new id, so an overwrite voids earlier checks.
- **Whether the check dominates the sink.** Early exits, `if`/`else`, loops, `switch`/`match`, `try`/`catch`, `&&`/`||`/`!` are interpreted. A check holds only if it holds on every path that reaches the sink.
- **Across calls.** The check is followed down the reported call path: a validation in the caller is carried to the callee's parameter (and dropped if the value was rewritten before the call). Only a binding that `graph_dataflow_edges` proves exact carries a check: a spread, keyword splat, variadic element or arity mismatch carries none. Each hop's bindings are listed in `guard.hop_bindings` (see [graph-dataflow-edges.md](graph-dataflow-edges.md)).
- **Strength.** Numeric, charset, allowlist (inline literal containers or narrowly recognised immutable literal declarations), path-containment and anchored-regex checks are `strong` for the sink classes they protect (`PROTECTS`); everything else is `weak`. A name such as `ALLOWED` is not evidence by itself, and computed container members do not prove an allowlist.

## Result

`guard.status`:

| status | meaning |
| --- | --- |
| `proven` | every tainted value at the sink has a strong protecting check on all paths |
| `unguarded` | a path reaches the sink with no check, a non-dominating check, or an overwritten value |
| `unknown` | the graph cannot prove safety: weak checks only, by-reference/closure escapes, unmodelled constructs, unreachable sink, unresolved call on the path |

Each entry in `guard.checks` has `line`, `expression`, `kind`, `assurance`, `validates`, `aliases`, `passes_when`, `dominates_sink` (`yes`/`no`/`unknown`), `reason`, and `file`/`function` when the check is in a caller. Numeric and character-set checks do not prove SSRF safety: a digits-only or alphanumeric host can still resolve to a sensitive address. Unknown (`generic`) sink classes also stay unproven because no sanitizer-to-sink relationship is known.

## Using it

```python
from aletheore.static_analysis.graph_guard_facts import split_by_guard
proven, candidates = split_by_guard(findings)
```

Only `proven` moves a finding out of the candidate list; `unguarded`, `unknown` and unannotated findings stay candidates. Findings are not suppressed by default.

## Helper validators (interprocedural)

A resolved callee (trusted call-graph edge) is summarized once and reused (`GuardSummary`, `function_summary`). The summary lists, per parameter or field of one (`self.q`):

- `validates_on_return`: checks that hold on every normal return. A raise, throw, panic or exit does not return, so a validator that throws on bad input validates its argument for the caller.
- `validates_when_true` / `validates_when_false`: checks that hold when the returned boolean, or the ok/err result, is truthy or falsy. This covers `return is_safe(x)`, early-exit predicates, Go `error` returns (`err != nil` / `err == nil`, including `n, err := f(x)`), Rust `Result` (`?`, `.unwrap()`, `.is_ok()`, `.is_err()`, `if let Err(_)`), and results kept in a variable (dropped once the value is rewritten).
- `returned_value_checks`: checks the returned value has passed (`v = clean(x)`).

Summaries compose through nested helpers; recursion contributes nothing (never a wrong `proven`). A helper that returns early without validating, validates a rewritten copy, or sits behind `&&`, `||` or a ternary branch gives no guarantee. `assert` statements and `assert`/`require`/`check`/`precondition` calls are treated as guards. `export_guard_summaries(repo, call_graph, language)` (module `graph_guard_export`) lists every function's summary.

## Calls the call graph only infers

Edges that are not `resolved`/`exact` (an `obj.method()` on an untyped local, dispatch candidates) are attached to the flow with `attach_inferred`. Their callee summary is used but capped at `weak`, so the check is named and linked (status `unknown`) and is never `proven`: the receiver type may be wrong. When one call has several candidate callees, only guarantees every candidate gives are kept. Rust `assert!`, `debug_assert!`, `assert_eq!` and `assert_ne!` are parsed by re-parsing the macro arguments as an expression (`assert_eq!(x, "lit")` is an allowlist guard; `assert_ne!` proves nothing).

## Calls with no edge

When a tracked value is passed to a function whose name the repository defines but the call graph could not resolve (a callback parameter, a runtime-chosen target), the value's status is `unknown` with a note naming the call, not `unguarded`: the target may validate it, so absence of a check is not asserted. It is never `proven`, because which function runs is undecidable statically.

## Known limits

Reflection, `eval` and dispatch on runtime-built names have no knowable target and stay `unknown`. Failures inside the analysis return `unknown`, never an exception.
