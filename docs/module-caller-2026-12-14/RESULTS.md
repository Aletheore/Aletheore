# Python module-level calls get a `<module>` caller (2026-12-14)

<!-- cspell:ignore scip -->

Branch `feat/module-level-call-edges`, one commit on `origin/master` `7461c020` (which already holds the call-edge upgrades of #1640).

## What changed

The Python extractor only recorded a call when it sat inside a function (`caller is not None`), so a call at module level was
neither an edge nor even counted in `call_sites`: `app = FastAPI()`, `if __name__ == "__main__": main()`, decorators such as
`@app.get("/")`, and class-body calls like `x = helper()`. They now get the caller `<module>` (the name the TypeScript extractor
already uses). Names rebound at module level (`helper = None; helper()`) stay unresolved, and the module's own imports, functions and
classes still resolve through the symbol table. Nothing else changes: function bodies keep their own caller.

## Measured (Python, against SCIP; `score_ours_calls.py`, same truth rules as `score_scip.py`)

| | FastAPI before | FastAPI after | ERPNext before | ERPNext after |
| --- | --- | --- | --- | --- |
| Call-site recall | 63.5% | **94.3%** | 89.6% | 89.8% |
| Call sites outside any function | 18.1% | **99.9%** | 0.0% | 100% |
| Call sites inside functions | 91.0% | 91.0% | 89.8% | 89.8% |
| Pair-level recall (file calls symbol) | 48.7% | **95.3%** | 88.9% | 89.0% |
| Precision on judged edges | 99.85% | 99.89% | 99.99% | 99.99% |
| Wrong edges / judged | 8 / 5,232 | 8 / 7,448 | 4 / 51,878 | 4 / 51,997 |
| Python edges | 5,288 | 7,497 | 54,489 | 54,610 |

Invariants checked on both repos: no edge was removed, and every new edge has the caller `<module>` (FastAPI +2,209, ERPNext +121).
Stored `call_sites` rises (FastAPI 20,629 to 25,119) because module-level calls are now counted. Outside functions, FastAPI has 2,702
call sites (38% of all) because of its tutorial files; ERPNext has 119 (0.2%), which is why it barely moves.
The scorer reproduces the earlier published numbers on the unchanged engine (FastAPI 53.2%, ERPNext 89.6% call-site recall before #1640).

## Effect on `aletheore usages` (branch of PR #1658, FastAPI, 30 homonym names, truth keeps references on `def` lines)

| resolved list | edges before | with `<module>` |
| --- | --- | --- |
| micro precision | 97.2% | 97.7% |
| micro recall | 67.7% | **83.3%** |
| call-recall | 76.6% | **94.3%** |
| definitions with an empty list | 21 / 84 | 18 / 84 |

ERPNext is unchanged there (97.1% / 82.3%). Graphify on the same set: precision 91.8%, recall 31.9%.

## What this does not cover

- **Python only.** TypeScript already had `<module>`. Go, Ruby, PHP, Rust and the rest have no ground truth in this setup and were not
  changed; module-level calls there are still dropped.
- **Edge cap.** FastAPI gains 42% more edges. A repository close to the 150,000-edge storage cap reaches it sooner; the existing
  truncation flag still applies.
- **Consumers now see a caller named `<module>`** (callers listings, change impact, `tests-for` chains). That is accurate for code that
  runs at import, but a reader may not expect the name. A test file's module-level calls (decorator arguments, fixtures) now count as that
  test file reaching the callee.
- Precision is judged only where SCIP has a same-named reference on the edge's line (45 and 205 edges were unverifiable before).
