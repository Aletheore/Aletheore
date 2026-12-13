# Python call-edge spike: findings (Task 15)

`src/aletheore/scanner/py_calls.py` resolves Python calls with `ast` plus the repo's file list. It names a target only when a static read proves it (same-file name, name imported from a repo file, `module.func()` through an imported module, `self.method()` inside the class). Everything else is listed as unresolved with a reason. It is not wired into `impact()`.

## Measured (non-test and test code, whole repo)

| Repo | Py files | Calls | In-repo calls | Resolved exactly | Time |
|---|---|---|---|---|---|
| this branch | 178 | 16,514 | 13,120 | 31% | 1 s |
| Django | 2,937 | 173,697 | 164,873 | 14% | 42 s |

Unresolved, by reason: receiver type unknown (`obj.method()`) is the largest on both (8,612 and 61,491); on Django, `self.method()` not found on the class (inherited, 45,711) and re-exports (19,419) follow.

## What matters for the map: ambiguous names

A name-based "who calls f" is wrong when several files define `f`. Counting call sites whose name is defined in 2+ files (non-test code):

| Repo | Ambiguous call sites | Pinned to exactly one definition | All calls matching an in-repo function | Resolved |
|---|---|---|---|---|
| this branch | 1,016 | 52% | 7,424 | 49% |
| Django | 11,693 | 16% | 20,591 | 33% |

## Precision

Sampled 40 resolved edges at random (20 Django, 20 this repo) and read each against its source line: 40 of 40 pointed at the right definition (aliases like `_` to `gettext`, relative imports, classes to `__init__`, `self.x()` to the right method). Small sample, so treat it as "no wrong edges found", not a measured rate.

## Not covered

Inherited methods (largest Django gap), `obj.method()` where the type needs inference, re-exports through `__init__.py`, decorators that wrap, dynamic calls. Other languages untouched (Kotlin/Swift gaps are type inference, per earlier analysis).

## Recommendation

**Go, narrowly.** Exact edges are high precision and cheap (1 s on 178 files; 42 s on 2,900 files, so it must run at scan time, not in the dashboard). Use them to replace name matching only where a name is ambiguous and the resolver pins one definition; keep the approximate label everywhere else. Do not claim coverage: on Django it removes ambiguity for 16% of ambiguous sites. Next steps if approved: store edges in `air.json` at scan time, add inherited-method lookup (same-file and imported base classes) which should lift Django most, then feed `confidence: exact` into `impact()`.

---

## Update: narrow go, then all languages (same day)

**Built.** `aletheore/call_edges.py` (all 13 grammars the scanner parses) plus `scanner/call_sites.py` (tree-sitter call sites). Python keeps the AST resolver, now with inherited methods and src-layout imports. A scan writes `.aletheore/call-edges.json` (only resolved edges plus per-language coverage; `air.json` and its schema are untouched, and a failure there never fails a scan). `impact()` marks a caller `exact` only when the scan resolved that call to one definition; every other name match stays `approximate`. The map panel says "N of M calls were resolved to this exact definition by the scan; the rest are matched by name".

**Two tiers.** `exact`: the language's own scoping gives one answer (enclosing types, this file's top-level functions, `Type.member`, `new Type`, Python imports and `self`). `inferred`: the name is defined once in a file the caller can see (its imports plus its directory) or once among sibling types in its file. Inferred edges are stored but shown as approximate.

**Checked against compiler truth** (~/dev/callbench/truth, per call line; "wrong" = an edge on a line whose truth points to other files):

| Language | Repo | Lines with a right exact edge | Wrong exact edges |
|---|---|---|---|
| Go | cobra / chi / gin | 15% / 21% / 24% | 0% / 0% / 1% |
| Java | gson / commons-csv | 46% / 60% | 0% / 0% |
| C# | AutoMapper | 17% | 2% |
| Kotlin | clikt | 40% | 1% |
| Swift | Alamofire | 37% | 4% |
| C | lua / zlib | 43% / 68% | 0% / 0% |
| C++ | CLI11 | 50% | 1% |
| Rust | anyhow / bat | 20% / 20% | 17% (29 edges) / 0% |
| TypeScript | ky | 37% | 0% |

Adding inferred edges lifts coverage to roughly 30-80% of truth lines (AutoMapper 60%, lua 78%, gson 57%, cobra 30%) at 0-7% wrong. Python truth recall is low (flask 14%, click 21%) because truth includes `obj.method()` calls that need type inference; exact edges there stayed 0-1% wrong.

**Not measured / known gaps.** Ruby and PHP have no compiler truth (edges counted only; Ruby calls written without parentheses are not call nodes in the grammar, so they are missed). JavaScript was not scored separately. Calls through variables, chains and inferred receiver types stay unresolved by design. Rust is the weakest on precision (small sample). Build time: 1.3 s for this repo, 53 s for Django, at scan time.
