# SCIP exact edges: design

Date: 2026-12-14. Status: draft for approval. Size: project.

## Intent and why

Aletheore's call graph (`src/aletheore/call_edges/`) is built from tree-sitter plus per-language resolvers. It
refuses to guess, so where a receiver type needs real inference (Kotlin/Swift members, C++ templates, dynamic
dispatch) it leaves edges out. SCIP (sourcegraph/scip, Apache-2.0) is the index format that compiler-grade indexers
emit. Reading it gives Aletheore exact edges, inheritance and override relations, and references into external
packages, for the languages that have a mature indexer.

SCIP is an addition. It raises precision and recall per file where an index exists. Tree-sitter stays the
fallback and keeps covering everything SCIP does not.

## Goals

- Accept SCIP output and turn it into `CallEdge`s that the existing consumers (`change_impact`, `tests_for`, the
  MCP `calls` tool, the stored `call_graph` evidence section) use without caring where an edge came from.
- Stage 1: import a user-supplied `.scip` file. Stage 2: on the local CLI only, detect indexers and run them.
- Languages first: TypeScript/JavaScript, Go, Java/Kotlin, Python only if the scip-python license check clears
  (its license reads NOASSERTION on GitHub). Rust via `rust-analyzer scip` is a cheap later add.
- Every edge records its source (`scip` or `tree-sitter`), and the scan says which languages and files used SCIP.
- A measured result: edge precision and recall against compiler truth, tree-sitter alone vs merged.

## Non-goals

- No hosted-worker indexing. scip-java and scip-typescript run the target's build or install, which is untrusted
  code execution on our servers. Revisit only with a sandbox plan.
- Not bundling or installing indexers for the user.
- Not replacing tree-sitter, and not touching Swift/PHP/Dart/Ruby, which have no official indexer.
- Not using SCIP hover docs or symbol search. Edges first.
- Not writing SCIP files.

## Anti-goals (failure even if it technically works)

- A stale or wrong-checkout index producing confident wrong arrows.
- Mixing SCIP and tree-sitter edges inside one file so that the graph can't be explained.
- A scan failing, hanging or slowing badly because an indexer failed or timed out.
- Auto-running a repo's build without the user having asked for it.

## Approaches considered

1. **Import only.** Smallest. Users run indexers themselves.
2. **Import plus local auto-run.** Detect indexers on PATH, run with timeouts, import, fall back per language.
3. **Also hosted indexing.** Heaviest, and unsafe without a sandbox.

Picked by the user: 1, then 2 on the local CLI; 3 deferred. Reason: stage 1 holds all the design risk (conversion
and merge) and is useful alone; stage 2 only adds process handling on top of it.

## Design

**Base.** New worktree from `origin/master`; the current branch predates `call_edges/`. `feat/call-edge-gaps` (43
unmerged commits) edits the same package, so expect small conflicts in `store.py` and rebase later.

**New package `src/aletheore/scip/`**
- `reader.py`: parse an `Index` (metadata, documents, occurrences, symbol information, relationships) from the
  protobuf wire format. Handle both `range` encodings and `enclosing_range`. Respect `position_encoding` (UTF-8, UTF-16
  or UTF-32 columns) when turning columns into the 0-based byte or char columns `CallEdge.col` expects.
- `convert.py`: SCIP to `CallEdge`.
  - Index definitions: symbol to (file, definition line, qualified name from the descriptors).
  - For each reference occurrence in a document, caller = the innermost definition whose `enclosing_range` contains
    it and whose symbol is callable; callee = the referenced symbol's definition if it is defined inside the repo.
  - Callable means SymbolInformation `kind` is function, method or constructor; when an indexer leaves `kind`
    unset, fall back to the descriptor suffix (`().`) for methods. Plain reads, type references and imports are
    not edges.
  - A reference to a symbol defined outside the repo is counted as `external`, matching the existing stats.
  - Inheritance and override: `relationships` with `is_implementation` give extra edge kind data. Store them
    in the section but do not change what existing consumers read in stage 1 (builder's call whether to expose).
- `merge.py`: per-file rule. For each source file covered by an accepted SCIP document, drop every tree-sitter edge
  whose `caller_file` is that file and use the SCIP edges. Every other file keeps tree-sitter edges. No
  edge-by-edge blending.
- `validate.py`: reject a document when its path is missing from the checkout, or any range falls outside the
  file's current line count. Report staleness when covered files are newer than the index file. A rejected
  document falls back to tree-sitter and is counted in the output.

**Data model and storage.** `CallEdge.confidence` gains `"exact"` (SCIP). `CALL_GRAPH_VERSION` goes to 3. Stored rows
encode confidence as today (0 resolved, 1 inferred) plus 2 for exact; add a top-level `scip` object: indexer name and
version per language, files covered, documents rejected with reasons, edges by source. Decoders accept version 2. The
builder must check every consumer of `confidence` (change impact, tests_for, MCP calls, code_graph_diff) so a new value
cannot break or be silently ranked below inferred.

**CLI and config.** Stage 1: `aletheore scan --scip PATH` (repeatable) and `.aletheore.json` `"scip": {"index": [...]}`.
Stage 2: `--scip-auto` or `"scip": {"auto": true}` runs, with a timeout each and output written outside the repo:
`scip-typescript index`, `scip-go`, `scip-java index`, `rust-analyzer scip`. It prints what it is about to run. A missing
indexer or a non-zero exit is a note, not an error. Never on by default. Never in the hosted worker.

**Naming.** Findings and reports stay Aletheore-branded. The flag, docs and coverage line may say "SCIP index" because
the user supplies it. This is my call.

**Dependency.** Lean toward a small hand-written protobuf wire reader (~150 lines, no runtime dependency, no version
conflicts) checked against `scip print` output; the alternative is vendoring `scip_pb2` with Apache-2.0 notice and
adding `protobuf`. Builder's call, state which.

## Success criteria

- Score with the existing oracle (`~/work/lsp-bridge/oracle/edgescore.py` and compiler-truth sets) on at least 5 repos
  across 4 languages: merged graph recall and precision never below tree-sitter alone on any repo, with the gain
  reported per language.
- Import of an index for a roughly 100k-line repo adds seconds, not minutes (builder sets the number from a measurement).
- Corrupt, truncated, stale and wrong-checkout indexes each have a test and degrade to tree-sitter with a message.
- Without any SCIP input, output is identical to today.

## Left to the builder

Exact module layout, protobuf approach, the inheritance edge exposure, indexer timeouts, tests, and rebase against
`feat/call-edge-gaps`. Staged plan: stage 1 (reader, convert, merge, validate, CLI flag, storage) ships and is measured
before stage 2 starts.

## Open items I could not settle

- scip-python license (check the repo LICENSE and its vendored pyright code before depending on it).
- Whether `kind` is reliably set by current scip-typescript and scip-java; confirm on real indexes in stage 1.


## Amendments after stage 1 (2026-12-14)

- **Merge is per call site, not per file.** Real scip-typescript indexes mark arrow functions and class properties as
  Property/Variable kinds, so per-file replacement collapsed TypeScript recall (hono .77 to .03). SCIP now wins where it has
  an in-repo answer at a site and tree-sitter edges stay where the index is silent. See `docs/scip-measurement-2026-12-14.md`.
- **A SCIP reference is an edge only when the source reads as a call** (`(`, optionally after generic arguments), so
  function-pointer references are not counted.
- **Auto-run is on by default for indexers that do not run project code** (scip-typescript, scip-go), by the user's decision.
  scip-java and rust-analyzer run the project's build and stay behind `--scip-auto`. `scip.auto` and
  `ALETHEORE_NO_SCIP_AUTO` control it. `scan_repository` (the library entry point used by watch and hosted scans) never
  starts indexers; only the CLI does.
- **Java:** `scip-java index` works on plain Maven projects but silently writes no index on Apache-style parent POMs.
  The `scip-javac` compiler plugin plus `scip-java aggregate` works there (commons-cli, commons-csv).
