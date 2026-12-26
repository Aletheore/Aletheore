# Step 4: reference edges (base classes, type annotations, value references)

<!-- cspell:ignore isinstance issubclass erpnext fastapi supertypes callees SCIP gson hono leveldb monolog kotlinpoet ripgrep semanticdb kotlinc Sorbet cobra unscorable scorable PCRE PYTHONPATH -->

Status: built on `feat/reference-edges`, stacked on `feat/architecture-on-index`. The founder asked (2026-12-15) for the
full version in one change: function values included, all 12 call-graph languages, recall as high as it goes with high
precision, measured honestly per language. The proposal this replaces is in git history (commit 17927c4).

## Why

The index linked code only by calls and imports. A class that is subclassed, named in a type annotation, checked with
`isinstance`, or a function handed on as a value (FastAPI's `Depends(get_db)`, a callback, a method reference) had no
edge from those places. `usages` found 39% (FastAPI) and 82% (ERPNext) of the references SCIP finds, `impact` missed
subclasses, and `tests-for` missed test files that only use a class as a type.

## What was built

1. **Three edge kinds** in `code_edges` (the `kind` column already existed, so no schema change):
   - `inherits`: a class, struct, trait impl or interface to the type it extends or implements.
   - `type_ref`: a symbol to a type it names: annotations, `isinstance`/`issubclass`, `except`, casts, generic
     arguments, field and parameter types, static receivers.
   - `value_ref`: a symbol to a function, method or class it uses as a value without calling it (an argument, an
     assignment, a return, a list or dict entry, a decorator argument, a method reference, a function pointer).

   The source is the enclosing function or class (or the file's `<module>` row); the destination is the definition; the
   line and column are the place of the name, as for calls. A reference sits on the name it targets and never on a call
   (tests check both in every language).
2. **Precision first.** An edge is written only when the extractor resolves the name to one definition in the repo
   (`resolved`), or, for a method handed on through a typed local, to the one method that type has (`inferred`). Names
   it cannot place stay in the `usages` textual remainder, as before.
3. **Index only.** References are written to `graph.db`, never to `air.json`. The call-graph section of `air.json` and
   the index's `calls` rows are byte-identical before and after (gate 1 below). Each language computes references in
   its own pass after the call walk (a shared `RefsOnlyGraph` walks code the call graph never walked, such as Java
   interface constants and C# attribute arguments, for references only), so no call edge can change.
4. **All 12 call-graph languages**: Python, TypeScript/JavaScript, Go, Java, C#, Rust, C, C++, Ruby, PHP, Kotlin, Swift.

## What changed for readers

Reference edges are opt-in or reported apart, so every existing answer is unchanged with default arguments (gate 2):

- `explain`: `callers` and `callees` keep only calls; new `referenced_by` and `references` blocks, each row with its kind.
- `neighbors` and `path`: `--references` (and `references=True` in the query functions) also follows reference hops;
  each hop says its kind. The default walks calls and imports, as before.
- `usages <file>:<name>`: a new section per definition, "References, named without a call", by kind. Those lines leave
  the textual remainder, so the remainder shrinks and holds only lines no resolver placed.
- `change_impact` (a file target): a `referenced_by` block with `subclasses` and `type_and_value_users`, one hop, not
  followed further and not mixed into call impact.
- `tests-for`: `via_references`, the test files that name something in the target without calling it and that no other
  signal found.
- All of these read references only from an index written for the same scan (`scanned_at` matches). An older index,
  `ALETHEORE_NO_CODE_GRAPH_READS=1`, or no index gives `null` ("not known"), never an empty list.

## How it was measured

`score_references.py` builds the call graph and references from the current source tree and scores every edge into an
in-repo function or class against a SCIP index of the same commit, by (file, line). It sets
`ALETHEORE_NO_EXACT_EDGES=1`: exact edges come from a SCIP index themselves, so scoring them against SCIP would be
circular. Recall is the share of the truth's reference sites covered by any edge (calls alone, then calls plus
references). Precision is the share of scored reference edges the truth confirms; edges whose target the indexer did not
define are reported as unscorable, never as hits. Every disagreement listed below was checked by hand.

| Language | Repo | Truth | Recall, calls only | Recall, calls + references | Reference precision |
| --- | --- | --- | --- | --- | --- |
| Python | FastAPI | scip-python | 65.5% | 96.0% | 100% |
| Python | ERPNext | scip-python | 79.5% | 86.8% | 100% |
| TypeScript | hono | scip-typescript | 40.5% | 70.4% | 100% |
| Go | gin | scip-go | 59.2% | 97.3% | 100% |
| Go | cobra | scip-go | 59.7% | 98.2% | 100% |
| Java | gson | scip-java | 54.7% | 88.2% | 100% |
| C# | FluentValidation | scip-dotnet | 42.5% | 60.4% | 100% of scorable (see limits) |
| Rust | ripgrep | rust-analyzer | 30.6% | 71.1% | 2 wrong of 7,719 |
| C | PCRE2 | clang (c-index-test) | 6.6% | 56.2% | 99.8% |
| C++ | leveldb | clang (c-index-test) | 26.7% | 80.6% | inherits 100%, type_ref 98.4% raw, all correct by hand |
| Ruby | rack | scip-ruby (Sorbet) | 44.0% | 82.6% | inherits 100%, type_ref 99.7% raw, all correct by hand |
| PHP | monolog | scip-php | 33.4% | 98.6% | inherits 100%, type_ref 100% |
| Kotlin | kotlinpoet | semanticdb-kotlinc | 15.9% | 35.8% | inherits 100%, type_ref 99.6% raw, value_ref 100% |
| Swift | swift-argument-parser | none available here | not measured | not measured | 75 of 75 sampled edges correct by hand |

Almost every remaining miss is a call the frozen call graph does not resolve (method calls on untyped receivers, calls
inside macro bodies, implicit constructors and operators, property getters). Step 4 did not touch the call graph, so
those are left for a later step.

### Limits of each truth source

- **C#, scip-dotnet 0.2.16** records no reference at all for a use of a generic type or method. Edges at such uses are
  counted apart with `--generic-blind` (127 inherits, 626 type_ref, 368 calls on FluentValidation); hand-checked
  samples were all correct.
- **C and C++, clang 18 indexer** (`clang_to_scip.py`): records no reference for a name brought in by a `using`
  declaration (all ~46 leveldb "wrong" edges are such uses in `db/c.cc`, checked in the raw indexer output). Only code
  compiled for one configuration is in the truth, so scoring keeps to compiled lines (`--active-lines`).
- **Ruby, scip-ruby**: Sorbet records `method(:x)` only as `Kernel#method` and nothing for `alias`, so `value_ref`
  (11 edges on rack) was checked by hand. The one `type_ref` disagreement is correct by hand. Only `lib/` is indexed.
- **PHP, scip-php**: records no string callables and no method calls on untyped locals, so its call precision (45%) is
  not meaningful and the 9 `value_ref` edges were checked by hand.
- **Kotlin, semanticdb-kotlinc 0.5.0 (K2)**: leaves many uses unrecorded (type arguments, casts, annotations, extension
  receiver types); scored with `--silent-columns`, which counts a reference the truth has no symbol for at that column
  apart (732 type_ref). The 3 raw disagreements are function-type receivers, correct by hand.
- **Rust, rust-analyzer**: the 2 wrong edges are in PCRE2-feature code the SCIP run left out. The truth also includes
  `cfg(windows)` items (about 30 sites) that our pass, which reads items active on macOS or 64-bit Linux, leaves out.
- **Swift**: no indexer could be installed in this environment (the Swift toolchain download was refused), so Swift was
  only checked by hand: 75 sampled edges, all correct. Its recall is not known.

## Gates

1. **Call graph frozen** (`gate_frozen_edges.py`, fresh scans before and after on the same copy):
   `air.json` (minus timestamps), its call-graph section, the index's `calls` and `imports` rows: identical on both
   repos. The only new symbols are `<module>` rows, the holders of file-level references (22 on FastAPI, 88 on ERPNext).
2. **Existing answers unchanged**: 380 sampled answers per repo (`explain`, `neighbors`, `path`, `change_impact`,
   `usages`, `tests-for`, default arguments): 0 changed on FastAPI and on ERPNext, apart from the new keys above. In
   `usages`, 18 (FastAPI) and 1 (ERPNext) textual hits moved into the references section; none disappeared.
3. **Precision**: per language, above.
4. **`usages` against SCIP** (`usages_precision.py`, 30 homonym names, unchanged sample, now counting the references
   section as `new_refs`; micro-averaged over all definitions, exact line):

   | Repo | Resolved calls: precision / recall | Calls + references: precision / recall | Whole answer recall, before → after |
   | --- | --- | --- | --- |
   | FastAPI | 72.0% / 80.4% | 72.3% / 89.6% | 96.8% → 96.2% |
   | ERPNext | 97.1% / 82.2% | 97.0% / 83.2% | 98.1% → 98.1% |

   On FastAPI two `decorator` definitions score lower on the whole answer: scip-python gives every nested `decorator`
   function in `FastAPI` one shared symbol, so its truth for each includes the other four's `return decorator` lines.
   The index now places each of those on its own definition, which is right; before, they sat in every definition's
   textual remainder and matched by accident. Every other definition kept its coverage with a shorter answer.
5. **Cost** (full scans, same copy, alternating before and after):
   - FastAPI: median of 5, 8.79 s → 9.59 s (about +9%); `graph.db` 10.7 MB → 12.5 MB.
   - ERPNext: median of 4, 40.2 s → 43.3 s (about +8%); `graph.db` 76.4 MB → 80.6 MB.

   This is over the 5% budget the proposal set. The Python pass was cut from +49% to +2% of its own time on FastAPI and
   to about +20% on ERPNext with output proven identical (same reference and call digests); the rest is the reference
   walk itself in Python and TypeScript (about +1 s each on ERPNext) and writing the new rows. Further cuts would need a
   different walk, not a trim.

## Found along the way (call graph, not changed here)

- Java: initializers of interface constants are never walked for calls.
- C#: constructor initializers (`: base(...)`, `: this(...)`) are not walked for calls.
- Rust: the call graph's type lookup stops at depth 8 with a first-visit guard; the reference pass uses depth 16 with a
  per-path guard and finds more.

## Reproduce

```sh
PYTHONPATH=src python docs/code-graph-2026-12-14/score_references.py --repo R --scip R.scip --project P \
    --pb2-dir <dir with scip_pb2.py> --languages <lang> --out out.json
PYTHONPATH=<old tree>/src python docs/code-graph-2026-12-14/gate_frozen_edges.py snapshot COPY before.json
PYTHONPATH=<this tree>/src python docs/code-graph-2026-12-14/gate_frozen_edges.py snapshot COPY after.json
python docs/code-graph-2026-12-14/gate_frozen_edges.py compare before.json after.json
```

Run the snapshots from a directory outside `src`, so `python -c` does not import the working tree ahead of
`PYTHONPATH`, and use the same copy path for both, since `air.json` records it.

Not in step 4: dead-code changes, schema tables (step 5), exact edges (step 6), any `air.json` change.
