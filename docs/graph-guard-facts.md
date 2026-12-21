# Graph guard facts

`aletheore.static_analysis.graph_guard_facts` answers one question for a taint finding: **does a sanitizer check provably protect this sink?** Every graph-taint finding in all 11 languages (Python, JavaScript/TypeScript, Java, C#, Go, Rust, Kotlin, Swift, PHP, Ruby, C/C++) now carries a `guard` block (schema `aletheore.graph-guard-facts/1`).

## What it tracks

- **Which value was checked.** State maps access paths (`x`, `this.q`) to value ids. `y = x` shares the id (an alias); any other write mints a new id, so an overwrite voids earlier checks.
- **Whether the check dominates the sink.** Early exits, `if`/`else`, loops, `switch`/`match`, `try`/`catch`, `&&`/`||`/`!` are interpreted. A check holds only if it holds on every path that reaches the sink.
- **Across calls.** The check is followed down the reported call path: a validation in the caller is carried to the callee's parameter (and dropped if the value was rewritten before the call).
- **Strength.** Numeric, charset, allowlist (constant containers), path-containment and anchored-regex checks are `strong` for the sink classes they protect (`PROTECTS`); everything else is `weak`.

## Result

`guard.status`:

| status | meaning |
|---|---|
| `proven` | every tainted value at the sink has a strong protecting check on all paths |
| `unguarded` | a path reaches the sink with no check, a non-dominating check, or an overwritten value |
| `unknown` | the graph cannot prove safety: weak checks only, by-reference/closure escapes, unmodelled constructs, unreachable sink, unresolved call on the path |

Each entry in `guard.checks` has `line`, `expression`, `kind`, `assurance`, `validates`, `aliases`, `passes_when`, `dominates_sink` (`yes`/`no`/`unknown`), `reason`, and `file`/`function` when the check is in a caller.

## Using it

```python
from aletheore.static_analysis.graph_guard_facts import split_by_guard
proven, candidates = split_by_guard(findings)
```

Only `proven` moves a finding out of the candidate list; `unguarded`, `unknown` and unannotated findings stay candidates. Findings are not suppressed by default.

## Known limits

Helper validators (a function that validates and returns a bool or raises) are not yet summarized across calls, so a check inside such a helper reads as `unguarded` or `unknown` rather than `proven`. Failures inside the analysis return `unknown`, never an exception.
