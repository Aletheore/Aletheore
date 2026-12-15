# Step 4 design: reference edges (base classes, type annotations, `isinstance`, value references)

<!-- cspell:ignore isinstance issubclass erpnext fastapi supertypes callees SCIP -->

Status: proposal, waiting for the founder's sign-off. Nothing here is built yet. Written 2026-12-15.

## Why

The index links code only by calls and imports. A class that is subclassed, used in a type annotation, checked with
`isinstance` or passed around as a value (FastAPI's `Depends(get_db)`) has no edge from those places. Measured effect:
the resolved list of `usages` finds 39% (FastAPI) and 82% (ERPNext) of the references SCIP finds
(`docs/graphify-head-to-head-2026-12-14/USAGES-RESULTS.md`), and that write-up names non-call references as the cause.
The same gap hides subclasses from `impact` and test files that only use a class as a type from `tests-for`.

## How many edges (measured, upper bound)

A name-only count with Python's `ast` of places where a name that some class in the repo defines appears (not resolved
yet, so this is the most there could be), against the call edges the index holds today:

| Repo | Base classes | Annotations | `isinstance` / `issubclass` | Class as a plain value | Call edges today | Upper bound, share of call edges |
| --- | --- | --- | --- | --- | --- | --- |
| FastAPI | 122 | 2,805 | 123 | 200 | 7,537 | 43% |
| ERPNext | 787 | 617 | 2 | 48 | 53,719 | 2.7% |

So the tracker's "25 to 40% more links" holds only for heavily typed code like FastAPI. On ERPNext (few annotations) the
gain is small and mostly base classes. Function values (such as `Depends(get_db)`) are not in this count.

## What gets built

1. **Three new edge kinds** in `code_edges` (the `kind` column already exists, so no schema change):
   - `inherits`: class to its base class (or interface).
   - `type_ref`: a symbol to a class it names in an annotation, `isinstance`/`issubclass`, or `except`.
   - `value_ref`: a symbol to a class or function it uses as a value without calling it (passed as an argument,
     assigned, returned, put in a list or dict, used as a decorator argument).
   Source is the enclosing function or class (or `<module>`), destination is the definition, the line and column are the
   place of the name, same as call edges.
2. **Precision first.** Only references the extractor resolves to one definition in the repo become edges
   (`confidence = resolved`). No name-only guesses: those stay in the `usages` remainder as today.
3. **Python first**, because its extractor already resolves names through imports (`_Resolver.lookup`) and annotations
   (`type_ref`), and it already reads base classes to resolve methods. Then `inherits` for Java, C#, Kotlin, TypeScript
   and C++, whose extractors already resolve supertypes for method lookup. Annotations in the other languages come later,
   one language at a time.
4. **Index only.** The new edges are not written to `air.json`; its call-graph section stays byte for byte the same.

## What changes for readers (the part that needs care)

Today `explain`, `neighbors` and `path` read every edge of a symbol with no kind filter. New kinds would silently show
up as "callers". So in the same change:

- `explain`: `callers` and `callees` keep only `calls`; new groups `subclasses` / `bases` and `referenced_by` /
  `references`, each with its kind.
- `neighbors` and `path`: take a `kinds` argument; the default stays calls (and imports where used today), so their
  answers do not change unless asked.
- Later, separate PRs, each with its own gate: `usages` adds resolved reference hits, labelled by kind; `impact` and
  `change_impact` list subclasses and type dependents of a changed class in their own group, not mixed into call impact;
  `tests-for` counts a test that references a class.

## Gates

1. Call graph frozen: `air.json`'s call-graph section and the index's `calls` rows identical before and after
   (`gate_frozen_edges.py` digests), on FastAPI and ERPNext.
2. Existing answers unchanged: `explain`, `neighbors`, `path`, `usages`, `impact`, `tests-for` outputs identical with
   default arguments, on both repos.
3. Precision: 50 sampled new edges per kind per repo checked by hand; at least 95% right.
4. Recall (for the `usages` PR): resolved precision stays at or above 90% against the SCIP truth, and resolved recall
   goes up; the existing `usages_precision.py` is rerun unchanged.
5. Cost: scan time and `graph.db` size before and after, reported; under 5% more scan time.

## Plan

| PR | What | Stacked on |
| --- | --- | --- |
| A | Python reference edges in the index; `explain`/`neighbors`/`path` kind filter; gates 1 to 3 and 5 | `feat/architecture-on-index` |
| B | `usages` reads reference edges; gate 4 | A |
| C | `impact`, `change_impact`, `tests-for` use `inherits` and `type_ref` | B |
| D | `inherits` for Java, C#, Kotlin, TypeScript, C++ | A |

## Decisions for the founder

1. The three kind names (`inherits`, `type_ref`, `value_ref`), or `isinstance` as its own kind.
2. Function values (`Depends(get_db)`, callbacks) in PR A, or later. They help FastAPI-style code a lot and are harder
   to resolve precisely.
3. Whether `impact` should count subclasses of a changed class as affected (PR C), or only show them as a separate list.
4. The bar for PR B: resolved precision at least 90% (as for `usages` before), and any rise in recall, or a set target.

Not in step 4: dead-code changes, schema tables (step 5), exact edges (step 6), any `air.json` change.
