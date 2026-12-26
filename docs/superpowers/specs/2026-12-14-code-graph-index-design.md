# Code graph index in `graph.db` (design)

Status: draft for approval. Branch `feat/code-graph-index`, worktree `~/dev/aletheore-wt-codegraph`, off `origin/master`.
Part 1 of the "symbol graph" track. Part 2 (C: imports, base classes, annotations, `isinstance` as new edge kinds) reuses this
schema and is brainstormed separately.

## Intent and why

Everything that asks "who calls this, how does A reach B, what is this symbol" reads the call-graph section of
`.aletheore/air.json`: one big file (15 MB on ERPNext) decoded on every query, with call edges capped at 150,000
(`MAX_STORED_EDGES`). The hosted service already keeps a durable, incrementally written code graph (files, symbols, import edges,
endpoints; private repo, `code_graph_store.py`), but it has no call edges and the CLI has no local counterpart:
`.aletheore/graph.db` holds git history only. This adds a persistent, uncapped, queryable code graph to `graph.db`, shaped so the
hosted store can follow with the same schema and queries, and so C's new edge kinds are rows, not a redesign.

## Goals

- A local code graph in `.aletheore/graph.db`: files, symbols (stable ids `path::Qualified.name`), and typed edges with
  confidence and call-site line. Written by `aletheore scan`; no 150k cap.
- New queries that read only this store: `explain SYMBOL`, `path A B`, `neighbors SYMBOL` (all with `--json`), reporting the
  confidence of every hop and the weakest one, and joining churn and ownership from the same file.
- The store is a superset of the call-graph part of `air.json`, so existing consumers can move onto it one at a time later.
- Detectable staleness: a query says when the index is older than the scan evidence or the working tree.

## Non-goals

- Migrating `usages`, `tests-for`, `impact` or any other consumer off `air.json` (separate, each with its own before and after gate).
- The hosted Postgres implementation (private repo, separate change on the same schema).
- C's edge kinds (imports, inherits, type annotations, `isinstance`); the schema reserves them.
- MCP tools (they would spend the MCP profile size budget; proposed separately) and a dashboard view.
- Removing or shrinking `air.json`'s call-graph section.

## Anti-goals (a failure even if it works)

- Any existing output or number changing: `air.json` content, `usages`, `tests-for`, `impact`, scan results.
- A noticeably slower scan, or a scan that can leave a half-written graph.
- The index quietly disagreeing with the evidence, or a query answering from a stale index without saying so.
- A guessed edge or a guessed symbol shown as fact: ambiguity is listed, never silently resolved.

## Constraints

- SQLite from the standard library, file `.aletheore/graph.db` (gitignored with the rest of `.aletheore/`). Same file and
  connection conventions as `git_intel/sqlite_store.py`; additive tables only, so the git-history store is untouched.
- A `CodeGraphStore` protocol beside `RepoGraphStore`, SQLite first. The scan re-parses the whole repo every time (see
  `code_graph_diff.py`), so what is incremental is the write: only files whose content changed are rewritten.
- A schema version row; a mismatch drops and rebuilds the code-graph tables only, never the git tables.
- One scan or an MCP watcher plus a tool call can run at once (see `file_cache.py`): writes are one transaction with a busy
  timeout, and a reader never sees a partial graph.
- Windows: repo-relative POSIX paths in the store, as `air.json` uses.

## Approaches considered

- **A. In-memory index over stored evidence.** Quickest, no new storage; inherits the 150k cap and the per-query decode.
- **B. Persistent store in `graph.db` (chosen by the user, "best long term").** No cap, fast queries, joins with git signals,
  matches the hosted shape; costs a schema, a writer and a version policy.
- **C. Export a Graphify-shaped `graph.json`.** Cheap but not queryable by us; rejected.

## Design

**Tables (sketch; exact SQL is the builder's).**

- `code_meta(key, value)`: schema version, scan time, git HEAD sha, evidence version, call-graph version.
- `code_files(path PK, language, content_hash)`.
- `code_symbols(id PK = "path::Qualified.name", path, name, qualname, kind, start_line, end_line, is_public)`; plus one
  `path::<module>` symbol per file that has module-level callers.
- `code_edges(src_id, dst_id, kind, confidence, line, col)` with an index on `dst_id` and on `src_id`.
  `kind` is `calls` now; reserved: `imports`, `inherits`, `annotates`, `references`. `confidence` is `resolved`, `inferred` or `exact`.

**Writing.** After the scan builds the evidence, it also gets the uncapped call graph (the builder decides how: `map_call_graph`
truncates, `build_call_graph` does not), maps each edge onto symbol ids with the same rule `usages` uses (callee file, callee line
inside the definition's range, name match, constructor edges to their class), and writes in one transaction. Rows are replaced per
source file only when that file's symbol-and-edge hash changed; rows for files that no longer exist are deleted. An edge whose
target cannot be mapped to a stored symbol is kept with its file and name and a null `dst_id`, never dropped.

**Queries.**

- `explain SYMBOL`: definition, kind, visibility, callers and callees with counts by confidence, tests that reach it, churn and owners.
- `path A B`: shortest chain of edges from A to B (follow edges in their direction by default; `--any-direction` for relatedness),
  every hop with file:line and confidence, then the weakest hop. No path is an answer ("no path found, N edges searched"), not an error.
- `neighbors SYMBOL --depth N --up|--down`: bounded blast radius with counts.
- Selectors as in `usages`: a name, `FILE:SYMBOL`, `Class.method`. An ambiguous name lists its definitions and exits non-zero;
  it never picks one.
- A missing or stale index says so and tells the user to run `aletheore scan`; it is not rebuilt silently from `air.json`.

## Acceptance gates (nothing merges if one fails)

1. **Nothing existing moves.** `air.json` is identical (apart from timestamps) with and without the store on FastAPI and ERPNext, and
   the existing targeted tests pass unedited.
2. **The store equals the graph.** Edge count and a digest of the stored edges equal the uncapped `build_call_graph` result on both
   repos; symbols equal the scan's functions and classes.
3. **Scan cost.** Wall time of `aletheore scan` on ERPNext measured before and after; my proposal is at most 5% slower, reported either way.
4. **Query cost.** `explain` and `path` on ERPNext, warm and cold, measured against loading `air.json`; my proposal is under 0.5 s.
5. **Correct paths.** Fixture tests for direction, ties, no path, cycles and ambiguity, plus 10 `path` answers on FastAPI checked by hand
   against the edges.
6. **Safe writes.** A scan killed mid-write leaves the previous graph readable; a schema bump rebuilds only the code-graph tables;
   two concurrent scans do not corrupt the file.

## Left to the builder

SQL and indexes; how to get the uncapped graph out of `map_call_graph` without changing its output; the path algorithm's tie-breaking
(prefer fewer hops, then stronger confidence); output layout of the three commands; how symbols of unsupported languages appear
(symbols yes, edges none, said in the output).

## Dependencies and my calls

- Node identity reuses the edge-to-definition matching from PR #1658 (`usage_edges.py`), and module-level callers come from PR #1659.
  Both are unmerged; this work starts after they merge, or stacks on them. My call: wait for the merges, because stacking three
  branches makes attribution of any regression harder.
- My call: no consumer moves onto the store in this project, even where it would be a better source (the user prefers the index long term;
  migration is one consumer per change).
- My call: the hosted Postgres version is a follow-up in the private repo, not part of this design's deliverable.
- My call (builder-check finding): the scan records methods as flat functions with bare names (`get` twice in one file for a method
  and a function). The stored `qualname` is derived from the enclosing class's line range, and for Go and Rust receiver methods from the
  qualified callee name on the edges into them; a symbol with no derivable qualifier keeps its bare name.
- My call (builder-check finding): the local store holds one graph per checkout (the working tree that was scanned), not one per branch;
  the hosted store keeps its installation, repo and branch keys.
