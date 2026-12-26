# Code graph index: what is done, what is left, what is next

Single place that says where the move to the index stands. Updated in the same change as the work it records.
Last updated: 2026-12-15 (architecture sections from the index).

<!-- cspell:ignore isinstance -->

**The direction:** `aletheore scan` writes everything graph-shaped to `.aletheore/graph.db`; commands read the index;
`air.json` shrinks to what is not graph-shaped, and finally loses its call-graph part. Until a consumer has moved, it
keeps reading `air.json` and nothing about its output changes. Every move is gated: before and after outputs compared
on FastAPI and ERPNext (results folders next to this file).

## Done

| Item | Where | Notes |
| --- | --- | --- |
| Store, build, scan hook, `explain`, `path`, `neighbors` | PR 1667 | Gates in `RESULTS.md`; scan cost borderline |
| Review fixes: rescans, stale warning, minors | PR 1667 | read-only open, one snapshot per query, stable ids |
| Index holds every field `air.json` holds per call edge (caller name, callee line) and the call-graph summary | PR 1667 | test compares row for row |
| Evidence coverage register (`code_graph/coverage.py`) | PR 1667 | a new scan section with no decision fails a test |

## In progress

| Item | Branch | State |
| --- | --- | --- |
| `usages` reads the index (step 1) | PR 1668, stacked on 1667 | gate passed: 50 of 50 sampled names identical on FastAPI and ERPNext |
| Import edges in the index (PR 1669); `dependents` and the import walk of `tests-for` read them (step 2) | feat/imports-on-index, stacked on 1668 | gate passed: modules, dependency graph, 30 `dependents` and 30 `tests-for` answers identical on both repos |
| `impact` and `tests-for` read call edges from the index (step 3) | PR 1670, stacked on 1669 | gate passed: rebuilt call-graph section identical to `air.json`'s; 22 `impact` and 15 `tests-for` answers identical on both repos |
| MCP server's evidence reader and a new `aletheore_explain` tool read the index (step 8, first half) | feat/mcp-on-index, stacked on 1671 | gate passed: `read_evidence` over the index equals the plain `air.json` read on both repos; first read per scan is slower (ERPNext 0.63 s against 0.11 s), then cached; MCP profile budget raised 29,250 to 29,500 for the one new tool |
| `aletheore_calls` answers straight from index queries, no evidence loaded (step 8, second half, first tool) | feat/mcp-direct-calls, stacked on 1673 | gate passed: 160 of 160 answers identical to the `air.json` answer on both repos; 0.8 to 1.5 ms per call; unlike `air.json`, complete past the 150,000-edge cap |
| Every MCP tool has a recorded decision, checked against its code; hotspots, high-risk files and file ownership stored as facts (step 8, third part) | PR 1675, stacked on 1674 | of 52 tools: 2 index-direct, 28 index-fed, 13 not-graph, 1 history, 8 still on `air.json` |
| The last eight sections stored whole in the index, so no MCP tool reads `air.json` sections around the index (step 8, done) | feat/mcp-sections-on-index, stacked on 1675 | gate passed: all 16 stored sections identical on both repos, database checked with real schema tables in a test; of 52 tools 2 index-direct, 36 index-fed, 13 not-graph, 1 history, 0 on `air.json` |
| The MCP evidence reader rebuilds the call graph only for the tools that walk calls (cold-call fix) | feat/mcp-sections-on-index | gate passed on both repos: plain read and `calls=True` read identical to `air.json`; first evidence-reading call of a fresh server 1,200 to 704 ms on ERPNext, 346 to 196 ms on FastAPI (cloud machine); `READS_CALL_GRAPH` register checked by test; agent layer not re-run (paid, founder's key) |
| Clusters, cross-cluster edges and layer violations computed from the index's import edges and stored inputs, not stored as sections (step 2, last part) | feat/architecture-on-index, stacked on 1677 | gate passed on both repos: scan output identical to before, index read and a full recompute identical to the scan's sections; scan's sections kept as a cache checked by fingerprint (recompute 0.26 s on ERPNext); cold MCP call unchanged (700 ms against 704 ms) |
| Endpoints, error sites, dead code, secrets and static-analysis findings stored as facts, linked to symbols, shown by `explain` (step 5, storage half) | feat/facts-on-index, stacked on 1670 | gate passed: all five sections rebuilt from the index equal the scan's on both repos; no consumer reads them from the index yet; static-analysis not exercised (no tools in the benchmark scan) |

## Next, in order

1. ~~`usages` onto the index~~ done on its branch; becomes Done when merged. The index is used only when it was written by the same scan as the evidence; `ALETHEORE_NO_CODE_GRAPH_READS=1` forces `air.json`.
2. ~~Import edges in the index; `dependents` and the `tests-for` import walk onto it~~ done on its branch. Still on `air.json`: `tests-for`'s call-graph reachability and cycles. Architecture clusters and layer violations are now computed from the index's import edges (branch `feat/architecture-on-index`).
3. ~~Change impact and `tests-for` call reachability onto the index~~ done on its branch. Still on `air.json`: the MCP server's own evidence reader, `map_detail` (dashboard map), `query` and other commands that read modules directly.
4. ~~C edge kinds: base classes, type annotations, `isinstance`, value references~~ done on `feat/reference-edges` (stacked on `feat/architecture-on-index`): `inherits`, `type_ref` and `value_ref` for all 12 call-graph languages, function values included, index only, call graph byte-identical. Results per language in `STEP4-DESIGN.md`; scan cost about +8 to 9%, over the 5% budget (see step 7).
5. (Storage done on its branch; consumers and the remaining sections open.) Other evidence as nodes and edges: endpoints (route to handler), error raise and handle sites, dead-code flags,
   security findings by file and line, runtime-error frames, schema tables. Each lands in the coverage register first.
6. Exact edges from each language's own tooling (PR 1641): the `exact` confidence is already in the schema; check
   it on the index when that merges. Never score `exact` edges against the same tooling's truth.
7. Cheaper writes (only changed files rebuilt in memory) so scan cost is clearly under +5%.
8. MCP tools over the index (long-lived process: where the speed gain shows). Mind the MCP profile size budget.
9. Hosted counterpart (Postgres, private repo) on the same schema and queries.
10. Drop the call-graph section from `air.json` once nothing reads it (evidence version bump).

## Known gaps (carried, not forgotten)

- Gate 1 and the hand-checked paths were not run on ERPNext; no non-Python language checked by hand; no real Windows run.
- Kotlin and Swift miss many calls (type inference); 12 languages have no measured accuracy.
- The full test suite has not been run on any of these branches (about 1 hour).
- Whether hosted scan workers set `ALETHEORE_NO_CODE_GRAPH`.

## MCP tools and where their data comes from

Every one of the 52 registered tools has a decision in `code_graph/mcp_coverage.py`, enforced by test. No tool reads
graph, fact or stored-whole sections from `air.json` any more: 2 answer from index queries, 36 read the index-built
evidence, 13 are not graph data (skills, text search, live analysis, the scan), 1 compares older scans.

Stored whole, not decomposed (the index returns them exactly as the scan wrote them; they have no file or symbol to
hang on): infrastructure, environment variables, dependency vulnerabilities and licenses, database (schema tables as
nodes and edges stay step 5). Clusters, cross-cluster edges and layer violations are no longer stored whole: the index
stores their inputs and computes them from its import edges (`architecture_from_index`), reusing the scan's result only
while a fingerprint of the graph and the inputs matches.
