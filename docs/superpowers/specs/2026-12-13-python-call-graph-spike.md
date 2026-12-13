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
