# Code graph index: gate results (2026-12-14)

<!-- cspell:ignore erpnext fastapi unstored termynal rescan nowatch SCIP -->

Measured with `gates.py` on copies of FastAPI and ERPNext. The ERPNext copy leaves out locale, data and image files
(`prepare --lean`: 160 MB instead of 333 MB, because the disk was nearly full); those files hold no symbols or edges. The
scan uses the quick flag set (no vulnerability, licence, schema, endpoint or static-analysis checks).

| Gate | Result | FastAPI | ERPNext |
| --- | --- | --- | --- |
| 1. `air.json` unchanged | pass (FastAPI); ERPNext not run | identical with and without the store | not run |
| 2. Store equals the graph | pass | 7,537 edges stored = 7,537 in `air.json`; 7,505 symbols = scan's | 53,572 = 53,572; 30,056 = 30,056 |
| 3. Scan cost, target at most +5% | missed once, met once, noise is larger than the effect | n/a | median 5 runs each: 1.098 then 1.000 |
| 4. Query cost, target under 0.5 s | holds for the query, not the process | in-process: explain 44 ms, path 0.5 ms | CLI call 0.65 s, same as the CLI's own startup |
| 5. Paths checked by hand | pass | 10 paths, 26 hops, every hop line read | not run |
| 6. Safe writes | pass | SIGKILL mid-write: previous graph intact, integrity ok | same |

## Notes that matter

- **Gate 2 is partly circular.** The digest compares the stored rows with `build_rows` run again on the same graph. What
  is independent is that stored edge counts equal the `air.json` edge counts and that stored symbols equal the scan's
  functions and classes. It does not prove the symbol mapping is right; gate 5's hand check does that for 26 hops.
- **Edges whose target is not a stored symbol are kept, not dropped:** 26 of 7,537 (0.3%) on FastAPI and 280 of 53,572
  (0.5%) on ERPNext. FastAPI's are JavaScript class methods in `termynal.js` that the scanner does not list as symbols.
- **Gate 3 is noisy.** First run: 46.9 s with the store against 42.7 s without (1.098), before `build_rows` was sped up
  (1.19 s to 0.86 s). Second run: 34.9 s against 34.9 s (1.000), with single runs from 32 to 46 s. Component timing on
  ERPNext puts the cost at about 2.3 s for a first write (build 0.9 s, write 1.45 s) and about 1 s on an unchanged
  rescan, which is roughly 5 to 7% of a 35 to 43 s scan. The target is borderline, not clearly met.
- **Gate 4:** a CLI call costs about 1.2 s on this machine whatever it does (`--help` alone 1.28 s on FastAPI; `usages`,
  which loads `air.json`, 1.25 s). The new queries add 44 ms in process. So the commands are no faster end to end than
  reading `air.json` today; the gain is that they work without loading it, and the query itself is small. Loading and
  decoding `air.json` edges takes 0.13 s (FastAPI) and 0.18 s (ERPNext).
- **Gate 1 on ERPNext was not run;** gate 5 and the paths were checked on FastAPI only.

- **Rescan check (added after review).** The first gate 2 ran on a fresh store only, which hid two rescan bugs. After
  the fixes, on FastAPI: scan, edit a Python file and a JavaScript file, rescan; stored edges (all columns including
  the target id) equal a fresh build, 7,537 = 7,537, no duplicates.

## `usages` on the index (step 1)

`gate_usages.py`: for 40 seeded same-named symbols plus 10 unique ones per repo, the full `usages_data` answer from the
index equals the answer from `air.json` (the only difference allowed is the `source` field).

| Repo | Names | Identical | Resolved sites (index / `air.json`) |
| --- | --- | --- | --- |
| FastAPI | 50 | 50 | 25 / 25 |
| ERPNext | 50 | 50 | 527 / 527 |

Past the 150,000-edge cap of `air.json` the index answers with edges the evidence file does not hold (tested with a
cap of 2); there the two sources differ on purpose, and the report no longer says the graph was truncated.

## Import edges on the index (step 2)

`gate_imports.py`: the modules (imports and imported-by lists, in order), the dependency graph, and for 30 seeded files
the full `dependents` and `tests-for` answers are identical when read through the index and when read from `air.json`.

| Repo | Modules | Dependency graph | `dependents` | `tests-for` |
| --- | --- | --- | --- | --- |
| FastAPI | identical | identical | 30 of 30 | 30 of 30 |
| ERPNext | identical | identical | 30 of 30 | 30 of 30 |

## Call edges for `impact` and `tests-for` from the index (step 3)

`gate_calls.py`: the call-graph section rebuilt from the index (file table and edge rows, in order) equals `air.json`'s,
and `change_impact` (22 targets: files and FILE:SYMBOL) and `tests-for` (15 files) give identical answers.

| Repo | Edges | Section | `impact` | `tests-for` |
| --- | --- | --- | --- | --- |
| FastAPI | 7,537 | identical | 22 of 22 | 15 of 15 |
| ERPNext | 53,572 | identical | 22 of 22 | 15 of 15 |

## Facts: endpoints, errors, dead code, findings (step 5, storage half)

`gate_facts.py`: each section rebuilt from the index equals the scan's section, key for key. The rule is generic: a list
field whose items all name a file becomes one fact per item (kept in the scan's order, linked to the function or class
it sits inside); every other field stays in a small summary. A new section is one line in `facts.py`.

| Repo | Endpoints | Error handling | Dead code | Secrets | Static analysis | Facts stored (linked to a symbol) |
| --- | --- | --- | --- | --- | --- | --- |
| FastAPI | identical | identical | identical | identical | identical (tools not run) | 3,221 (1,656) |
| ERPNext | identical | identical | identical | identical | identical (tools not run) | 2,636 (778) |

## MCP server (step 8, first half)

`gate_mcp.py`: the MCP server's `read_evidence` now builds imports, the call graph and the fact sections from the index
when it was written by the same scan, and falls back to `air.json` otherwise (or with `ALETHEORE_NO_CODE_GRAPH_READS=1`).
The cache key includes the index file and the kill switch, so a rescan or a switch change is picked up. New tool
`aletheore_explain` answers one symbol from the index.

| Repo | Modules | Dependency graph | Call graph | Fact sections | Rest of evidence | First read, plain vs index |
| --- | --- | --- | --- | --- | --- | --- |
| FastAPI | identical | identical | identical | identical | identical | 0.02 s vs 0.11 s |
| ERPNext | identical | identical | identical | identical | identical | 0.11 s vs 0.63 s |

Honest cost: the first read after a scan is slower, because the call graph is rebuilt from rows. It is then cached. Speed
is not the gain here; one source of truth is. A faster path (serve MCP tools straight from index queries instead of
rebuilding evidence) is the open item under step 8.

## MCP `aletheore_calls` straight from the index (step 8, second half, first tool)

`gate_mcp_calls.py`: 40 files per repo and the first function of each (80 questions per repo), the index answer against the
`air.json` answer. One real difference found and fixed: the index holds a repeated edge row that `find_calls` collapsed
through a set, so the query now returns distinct rows (test first, then fix).

| Repo | Identical | Different | Per call, index | Per call, `air.json` (already in memory) |
| --- | --- | --- | --- | --- |
| FastAPI | 80 of 80 | 0 | 0.8 ms | 11.9 ms |
| ERPNext | 80 of 80 | 0 | 1.5 ms | 114.2 ms |

The `air.json` column leaves out loading the evidence (ERPNext 0.63 s through the index path, once per scan). The index
path loads nothing. The answer's `source` stays "scan"; it is no longer marked truncated past the `air.json` cap, because
the index keeps every edge.

## All MCP tools on a decision (step 8, third part)

`code_graph/mcp_coverage.py` gives each of the 52 registered tools a status, and `tests/test_mcp_index_coverage.py` fails
on an undecided or stale tool and checks the status against the tool's code (a tool marked as reading evidence must call
`read_evidence`; a direct tool must use an index query). The server reads the scan file in two places only: the
index-fed `read_evidence`, and the snapshot comparison of `aletheore_changes`.

| Status | Tools |
| --- | --- |
| index-direct (no evidence loaded) | 2: `aletheore_calls`, `aletheore_explain` |
| index-fed (evidence built from the index) | 28 |
| not-graph (skills, text search, live analysis, scan) | 13 |
| history (older scans) | 1 |
| on `air.json` | 8: 3 pending (cluster, layer violations, database), 5 by design |

New: hotspots, high-risk files and file ownership are stored as facts (a list section and a path-keyed section join the
generic rule), so `aletheore_hotspots` and `aletheore_ownership` read the index. `gate_facts.py` and `gate_mcp.py` on
FastAPI and ERPNext: all eight fact sections identical, and the whole evidence (including `git`) identical to the plain read.

## The last eight sections (step 8, done)

Eight sections have nothing to hang on a file or symbol, so they are stored whole in the index (one `section:<name>` row
in `code_meta`, replaced on every scan), exactly as the scan wrote them: database, infrastructure, environment
variables, dependency vulnerabilities, dependency licenses, clusters, cross-cluster edges and layer violations.
`read_evidence` rebuilds them with the rest, so the eight tools that were left on `air.json` read the index now.

`gate_facts.py` on FastAPI and ERPNext: all 16 stored sections (8 as facts, 8 whole) identical to the scan's.
`gate_mcp.py`: the whole evidence identical to the plain read (first read 0.07 s against 0.02 s on FastAPI, 0.48 s against
0.10 s on ERPNext). The database section is `skipped` on both benchmark repos, so its round trip with real schema tables
is a test: a repo with a SQL migration and `map_schema=True`.

What this is not: the scan still computes clusters, layer violations and schema, and `air.json` still holds every
section. Computing them from the index and dropping them from `air.json` are steps 2 and 10.

| Status | Tools |
| --- | --- |
| index-direct | 2 |
| index-fed | 36 |
| not-graph | 13 |
| history | 1 |
| on `air.json` | 0 |

## Before and after benchmark (index against `air.json`)

> **Rerun needed.** The numbers below were produced before three fixes to the benchmark scripts: `aletheore_explain` was off in the
> before arm only (it is now off in both), the dead-code score took 5 paths from an unordered set (it now takes the first 5 the
> answer lists, in order), and the reference answers came from the index (they now come from `air.json`). The scripts also no longer
> hardcode one machine's paths: set `BENCH_SCRATCH`, `BENCH_SRC` and `OPENROUTER_API_KEY` (see `bench/paths.py`). Treat the
> before/after comparison as unconfirmed until it is rerun.

<!-- cspell:ignore nemotron -->

Scripts and raw runs are in `docs/code-graph-2026-12-14/bench/`. Arm "before" is the same code with
`ALETHEORE_NO_CODE_GRAPH_READS=1` (every tool reads `air.json` the old way); arm "after" uses the index. The agent
runs use OpenCode with its shell and file tools off, so the Aletheore MCP tools are its only route; model
`nvidia/nemotron-3-super-120b-a12b` on OpenRouter with reasoning off; 13 tasks (FastAPI and an ERPNext copy), 3 runs per
task per arm (78 runs, about $0.75), arms alternated. References are the scan's own lists, so this measures cost, latency
and agreement with the scan, not truth about the code.

Systems layer (no model, 5 repetitions, median ms):

| | FastAPI before / after | ERPNext before / after |
| --- | --- | --- |
| Server start | 812 / 803 | 809 / 813 |
| First evidence-reading call | 37 / 157 | 111 / 611 |
| Second call | 17 / 17 | 24 / 25 |
| Warm `aletheore_calls` | 16.7 / 7.1 | 100.8 / 3.9 |
| Response bytes, every tool | identical | identical |

Agent layer, 39 runs per arm: wall median 13.2 s before, 11.3 s after; tool calls per run 3.54 / 3.51; tool time per run
0.93 s / 0.90 s (under 10% of the wall time); mean F1 against the scan 0.56 / 0.50 (noise: tool responses are
byte-identical, per-task swings go both ways); tool errors 6 / 3; timeouts 0 / 1 (a dead-code run where the model made
20+ `imported_by` calls). Per-tool latency over all agent calls: `aletheore_calls` 269 ms before, 18.5 ms after;
evidence-reading tools (`overview`, `hotspots`, `locate`, `find_evidence_for_symbol`) are slower after, 1.3 to 6 times,
because each agent session starts a fresh server, so its first such call pays the index rebuild.

Findings: the index makes `aletheore_calls` 6 to 26 times faster and gives identical answers; it makes the first
evidence-reading call of a fresh server 4 to 6 times slower (0.6 s on ERPNext); it changes nothing the agent's answers
can detect. The cold-call cost is the known gap: `read_evidence` always rebuilds the call graph from the index even for
tools that never read it. Next: build the call graph lazily, only for the tools that need it, then re-run this benchmark.

## Lazy call graph in `read_evidence` (2026-12-15)

`read_evidence(repo, calls=False)` now builds imports and the fact and whole sections from the index, and rebuilds the call
graph only when a tool asks for it (`calls=True`), once per scan. The four tools that walk `repository.call_graph` ask:
`aletheore_change_impact`, `aletheore_ask` (only when it routes to tests-for), the `aletheore_calls` fallback (used only
when the index is not from this scan) and `aletheore_managed_audit` (it uploads the whole evidence). The dashboard map
asks too. `READS_CALL_GRAPH` in `code_graph/mcp_coverage.py` lists them and a test checks the list against the tools' code.
Every other tool gets the call-graph section `air.json` holds, which the step 3 gate found identical to the index's.

Measured on a cloud Linux machine, not the founder's Mac, on fresh copies of FastAPI (commit 96e1f9f) and ERPNext
(f88544d, `--lean`: 64 MB here). `bench/systems.py` now takes `BENCH_SRC` and `BENCH_PY` and reads `tasks.json` from its
own folder; the old defaults are kept.

`gate_mcp.py` (now also compares the `calls=True` read):

| Repo | Plain read identical to `air.json` | `calls=True` call graph identical to `air.json`'s | Everything else identical between the two reads | First read, `air.json` / index | Then the call graph |
| --- | --- | --- | --- | --- | --- |
| FastAPI | yes | yes | yes | 0.02 s / 0.05 s | 0.01 s |
| ERPNext | yes | yes | yes | 0.11 s / 0.25 s | 0.22 s |

`bench/systems.py`, 5 repetitions, median ms, same machine; "eager" is the branch before this change
(`systems_*_eager_cloud.json`), "lazy" is after (`systems_*_lazy_cloud.json`):

| | FastAPI `air.json` / eager / lazy | ERPNext `air.json` / eager / lazy |
| --- | --- | --- |
| First evidence-reading call (`aletheore_hotspots`) | 38 / 346 / 196 | 110 / 1,200 / 704 |
| Second call | 15 / 13 / 14 | 19 / 19 / 21 |
| Warm `aletheore_calls` | 21 / 4.1 / 10.7 | 143 / 3.5 / 8.5 |
| Response bytes, every tool | identical | identical |

The cold first call is about 40% cheaper, but still 5 to 6 times the `air.json` read in this benchmark. In process,
without the server, the first read is 0.25 s against 0.11 s on ERPNext. Much of the gap in the benchmark is the
background file watcher, which walks the repository on server start while the first call runs: with
`ALETHEORE_MCP_WATCH=0`, ERPNext's first call is 112 ms (`air.json`) against 312 ms (lazy index), 3 repetitions
(`systems_erpnext_lazy_cloud_nowatch.json`). The `air.json` arm finishes its first call before the walk gets in the way;
the index arm runs longer and overlaps it. What is left in process: decoding `air.json` (0.11 s), the fact sections
(0.05 s) and the import graph (0.02 s).

Warm `aletheore_calls` is answered from index queries in both index columns; its spread (3.5 to 10.7 ms) is run-to-run
noise on this machine, not this change, which does not touch that path.

Targeted tests: `tests/test_code_graph_*.py tests/test_mcp_*.py tests/test_dashboard*.py tests/test_tool_router*.py`,
533 passed (392 in the first two groups before the change, all passing). The agent layer (`bench/run_agent.py`) was
not re-run: it needs the OpenRouter key on the founder's machine and is paid.

## Architecture sections computed from the index (step 2, 2026-12-15)

Clusters, cross-cluster edges and layer violations are no longer stored as sections. The index stores what they are
computed from (`architecture.architecture_inputs`: clustering resolution, the repo's own layer markers, the Rails
association edges read at scan time, and whether the analysis ran), a fingerprint of those inputs and the module graph,
and the scan's computed sections under that fingerprint. `evidence_on_index(..., sections=True)` rebuilds the module
graph's edges from the index's import edges, then `architecture_from_index` reuses the stored sections only while the
fingerprint still matches and otherwise computes them again. The scan and the index call the same function
(`architecture.analyze_architecture`), so the two cannot disagree. Today the fingerprint always matches, because the index
is written only by a full scan; the recompute path is there for when the index's edges change without one. The node list
is still the evidence's (the module list stays in `air.json` for now: the index's file table also holds files that are
not modules, such as YAML files with dead-code facts).

`gate_architecture.py`, a cold scan by this branch against a saved `air.json` from a cold scan by the previous branch
(`feat/mcp-sections-on-index`):

| | FastAPI | ERPNext |
| --- | --- | --- |
| Scan's architecture sections identical to before | yes | yes |
| Rest of the evidence identical to before (all but scan time and state) | yes | yes |
| Architecture rows left among the stored sections | none | none |
| Index read identical to the scan's sections | yes | yes |
| Recomputed from the index (stored sections not reused) identical | yes | yes |
| Clusters / cross-cluster pairs / layer violations | 153 / 24 / 0 | 2,335 / 57 / 15 |
| Fingerprint check | 1 ms | 4 ms |
| Recompute, when the fingerprint does not match | 0.12 s | 0.26 s |

`gate_mcp.py` on the same scans: every comparison identical, first read 0.06 s (FastAPI) and 0.22 s (ERPNext).
`bench/systems.py` (`systems_*_architecture_cloud.json`, 5 repetitions, median): first evidence-reading call 201 ms on
FastAPI and 700 ms on ERPNext, against 196 and 704 ms before this change; response bytes identical for every tool.
Cold ERPNext scans, back to back, four of each: 31.3 to 33.4 s before, 31.6 to 35.0 s after, within run-to-run noise
here. The stored payload is the same size as the three sections it replaces (420 KB on ERPNext, of which 79 bytes are
inputs); it shrinks only once the stored sections are dropped as a cache.

Why the scan's sections are kept as a cache instead of always recomputing: recomputing costs 0.26 s on ERPNext (0.11 s
of that is importing networkx), which would have undone half of the cold-call fix above. Per-tool laziness, as for the
call graph, would help less here: the repo overview (`aletheore_overview`), `aletheore_layer_violations`, the
cluster lookups and blast radius all read the architecture sections.

Tests: `tests/test_code_graph_architecture.py` (new: inputs stored, index read and recompute equal the scan, the stored
sections are reused only while the fingerprint matches, a skipped analysis, an index without stored inputs); with
`tests/test_code_graph_*.py tests/test_mcp_*.py` and the evidence, scan, watch, query, wiki, dashboard and architecture
tests, 918 passed and 59 skipped. Agent layer not re-run (paid, founder's key).

## Reference edges (step 4, 2026-12-15)

Branch `feat/reference-edges`. Full write-up, per-language truth sources and their limits in `STEP4-DESIGN.md`.

| Gate | FastAPI | ERPNext |
| --- | --- | --- |
| `air.json`, its call section, index `calls` and `imports` rows | identical | identical |
| Sampled answers with default arguments (380) | 0 changed | 0 changed |
| New symbols | 22, all `<module>` rows | 88, all `<module>` rows |
| Reference edges (inherits / type_ref / value_ref) | 120 / 1,685 / 1,759 | 794 / 775 / 3,849 |
| `usages` resolved recall against SCIP, calls then calls + references | 80.4% then 89.6% | 82.2% then 83.2% |
| `usages` resolved precision, same | 72.0% then 72.3% | 97.1% then 97.0% |
| Full scan, median before then after | 8.79 s then 9.59 s (+9%) | 40.2 s then 43.3 s (+8%) |
| `graph.db` | 10.7 MB then 12.5 MB | 76.4 MB then 80.6 MB |

Graph-wide recall of calls plus references against each language's indexer, calls only then with references: Python
65.5 to 96.0% (FastAPI) and 79.5 to 86.8% (ERPNext), TypeScript 40.5 to 70.4%, Go 59.2 to 97.3% and 59.7 to 98.2%,
Java 54.7 to 88.2%, C# 42.5 to 60.4%, Rust 30.6 to 71.1%, C 6.6 to 56.2%, C++ 26.7 to 80.6%, Ruby 44.0 to 82.6%, PHP
33.4 to 98.6%, Kotlin 15.9 to 35.8%. Reference precision is 98.4% or higher in every language and every disagreement
was checked by hand. Swift was checked by hand only (75 of 75 edges correct). Full test suite: 7,524 passed, 3 failures
that come from this environment (running as root, line wrapping under parallel runs); they fail the same way on the base branch or pass when run alone.

