# `aletheore usages` on the call graph: homonym benchmark (2026-12-14)

<!-- cspell:ignore scip subclassing erpnext dunder -->

## Correction and current numbers (read this first)

Two things made the tables below out of date, and one overstated a claim:

1. **The truth dropped real usages.** The scorer inherited `score_scip.py`'s rule of ignoring SCIP references on lines that start with
   `def`, `async def` or `class`. A call in a parameter default (`def f(x = Depends(g))`) is a real usage on such a line. It is now kept
   (`usages_precision.py --keep-def-lines`). This raises Graphify's FastAPI precision from 80.2% to 91.8% and lowers recall for every tool.
2. **Master changed.** The tables below used the call graph from before #1640 (call-edge upgrades). Current master builds FastAPI with
   5,320 edges instead of 3,916.
3. **The "ahead of Graphify" claim for FastAPI did not hold on the old edges** under the fairer truth (our resolved recall 29.4% against
   Graphify's 31.9%). On current master's edges it does hold, by a wide margin (below).

Current master edges, references on `def` lines kept (`usages_*_current_master.json`), same 30 names per repo:

| micro | FastAPI old | FastAPI resolved | FastAPI Graphify | ERPNext old | ERPNext resolved | ERPNext Graphify |
| --- | --- | --- | --- | --- | --- | --- |
| precision | 8.0% | **97.2%** | 91.8% | 10.6% | **97.1%** | 95.4% |
| recall | 96.3% | 67.7% | 31.9% | 97.8% | 82.3% | 77.1% |
| call-recall | 97.0% | 76.6% | 36.1% | 98.3% | 85.2% | 79.9% |
| empty resolved lists | 0/84 | 21/84 | 15/84 | 8/93 | 19/93 | 19/93 |

Resolved plus textual ("new all") on FastAPI: precision 8.6%, recall 97.5%. Both gates still pass on the rebased branch (bare-name union
covers every old hit; per-definition recall is never below the old recall).
With the Python `<module>` caller of PR #1659 the FastAPI resolved list reaches precision 97.7%, recall 83.3%, 18/84 empty.

The sections below are the original run on the older edges and the stricter truth, kept for the record.


Branch `feat/usages-on-call-graph`. Design: `docs/superpowers/specs/2026-12-14-usages-on-call-graph-design.md`.
Script: `usages_precision.py` (per-symbol rows in `usages_fastapi.json`, `usages_erpnext.json`). Edge gate: `gate_frozen_edges.py`.

## What was measured

30 names per repo (seed 0) that are defined in two or more project files (non-dunder, 5+ characters), FastAPI `a11076c`
and ERPNext `632ac08`: 84 and 93 definitions. For each definition, four answers are compared by `(path, line)` against the
SCIP index's references to that definition (the same truth as `score_scip.py`; import, comment and `def` lines removed):

- **old**: what `usages <name>` returned before this change (every whole-word text hit, the same list for each definition).
- **new resolved**: the resolved calls of `usages <file>:<name>`.
- **new all**: resolved calls plus the labelled textual remainder of the same command.
- **Graphify**: its `calls` edges into that definition, matched on (file, name).

Edges are master's engine only (`ALETHEORE_NO_EXACT_EDGES`): the `.aletheore/air.json` left from the PR 1641 run holds `exact`
edges built from the same index as the truth, so it was not used. The call graph was rebuilt for this benchmark.

## Results (exact line match)

With a +-2 line tolerance Aletheore's rows move by under 1 point; Graphify's recall rises by 3 to 5 points (ERPNext micro recall 77.1% to 81.9%, FastAPI 36.5% to 40.1%) because its edge lines are less exact. The Graphify comparison on recall is therefore closer under tolerance: ERPNext 82.4% (ours) vs 81.9% (theirs), FastAPI 38.5% vs 40.1% (theirs ahead). Precision comparisons do not change.

Micro = summed over all definitions (weights big symbols). Median = per definition. Call-recall counts only call-shaped references.

| | FastAPI micro precision | micro recall | micro call-recall | median precision | empty answers |
| --- | --- | --- | --- | --- | --- |
| old | 6.0% | 95.1% | 95.9% | 2.3% | 0/84 |
| **new resolved** | **93.7%** | 38.5% | 44.3% | 100% | 22/84 |
| new all (resolved + remainder) | 6.3% | 96.8% | 97.9% | 2.7% | 1/84 |
| Graphify | 80.2% | 36.5% | 42.1% | 100% | 15/84 |

| | ERPNext micro precision | micro recall | micro call-recall | median precision | empty answers |
| --- | --- | --- | --- | --- | --- |
| old | 10.6% | 97.8% | 98.3% | 6.4% | 8/93 |
| **new resolved** | **97.1%** | 82.3% | 85.2% | 100% | 19/93 |
| new all (resolved + remainder) | 17.5% | 98.1% | 98.5% | 13.0% | 10/93 |
| Graphify | 95.4% | 77.1% | 79.9% | 100% | 19/93 |

## Gates

1. **Call graph frozen: PASS.** `gate_frozen_edges.py` on an `origin/master` tree and on this branch gives identical digests:
   FastAPI 3,916 edges `c9f2000f...`, ERPNext 54,710 edges `de0dba55...` (`sha256` of files + edges).
2. **No recall loss: PASS.** For every sampled bare name the resolved groups plus the remainder contain every hit old `usages`
   returned (60 names, 0 violations). For every one of the 177 definitions, `new all` recall is at or above old recall with a selector.
3. **Target (my proposal): median precision of the resolved list at least 90%: met** (100% of non-empty lists; micro 93.7% and 97.1%).
   Recall no lower than Graphify on the same set: met at exact line match (38.5 vs 36.5, 82.3 vs 77.1); **not met on FastAPI under a +-2 line tolerance** (38.5 vs 40.1).
4. `<module>` caller: not part of this work (separate PR).
5. Existing `usages` tests pass unedited; 630 targeted tests pass (Task 3 ledger line).

## What this does not show, plainly

- **The resolved list is empty for a lot of definitions**: 22 of 84 (FastAPI) and 19 of 93 (ERPNext). Graphify is empty for 15 and 19.
  On FastAPI that is worse than Graphify in count, though micro recall is level. Medians over non-empty lists therefore flatter every
  tool; read the micro columns. Module-level calls (no edge in either engine) are one known cause; the remainder block still shows them.
- **"New all" is not more precise than old**: it is old's text hits split into a resolved block and a labelled remainder, so its
  precision is old's by design (6.3%, 17.5%). The gain is in what the reader gets first and in the resolved block being
  trustworthy, not in the union.
- **Resolved recall is 39% (FastAPI) and 82% (ERPNext) of SCIP references**, not 100%: decorator and constructor calls need receiver
  types, and non-call references (type annotations, subclassing) are not edges. That is C (reference graph).
- n = 30 names per repo, Python only, one seed. The JSON lists every definition so a different sample can be rerun.
- Graphify rows match on (file, name), so two same-named definitions in one file share one answer there.
- PR 1641's `exact` edges are not scored here (circular). Rerun after it merges and report recall only.

## Review fixes (same day)

A fresh whole-branch review found, on real non-Python scans, that annotated Java/C#/Kotlin/C definitions never matched their edges,
that one-line definitions could take another symbol's edge, that Python class constructor calls were not credited to the class,
that a language with zero edges did not fall back, and that Go/Rust `Class.method` selectors failed. All are fixed with tests, and
the benchmark above was rerun after them (the first run was: FastAPI resolved micro precision 94.1%, recall 37.6%, 25 empty). The
Python-only benchmark could not have caught the non-Python cases; they are covered by fixtures, not by this table.
