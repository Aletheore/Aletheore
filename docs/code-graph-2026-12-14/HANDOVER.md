# Code graph index: handover

<!-- cspell:ignore retarget codegraph qualname isinstance PYTHONPATH cacheprovider usagesenv nemotron SCIP -->

Written 2026-12-15. Read this first, then `TRACKER.md` (what is done and next) and `RESULTS.md` (every measurement).

## What this is

A persistent code graph in `.aletheore/graph.db` (tables `code_meta`, `code_files`, `code_symbols`, `code_edges`,
`code_facts`, beside the git-history tables), written by every scan. The aim, set by the founder: the index replaces
`air.json` as the source for graph-shaped evidence, one consumer at a time, with a before and after gate on each and no
drop in output quality. `air.json` stays the source of truth until the last step.

## The PR stack (none merged; each needs the founder's approval)

Merge in this order and retarget each PR to `master` as its base lands.

| Order | PR | Branch | What |
| --- | --- | --- | --- |
| 1 | 1667 | `feat/code-graph-index` (worktree `~/dev/aletheore-wt-codegraph`) | store, scan hook, `explain`, `path`, `neighbors`, coverage register, tracker |
| 2 | 1668 | `feat/usages-on-index` | `usages` reads the index |
| 3 | 1669 | `feat/imports-on-index` | import edges; `dependents`, `tests-for` import walk |
| 4 | 1670 | `feat/calls-on-index` | `impact` and `tests-for` call edges |
| 5 | 1671 | `feat/facts-on-index` | endpoints, errors, dead code, secrets, static analysis as facts |
| 6 | 1673 | `feat/mcp-on-index` | MCP `read_evidence` over the index; `aletheore_explain` |
| 7 | 1674 | `feat/mcp-direct-calls` | `aletheore_calls` straight from index queries |
| 8 | 1675 | `feat/mcp-all-on-index` | MCP register; hotspots and file ownership as facts |
| 9 | 1677 | `feat/mcp-sections-on-index` | last eight sections stored whole; benchmark; this handover |

Branches 2 to 9 live in worktree `~/dev/aletheore-wt-usages-index` (currently on `feat/mcp-sections-on-index`). A
later branch contains every earlier one; fixes made low in the stack were merged forward by hand. CI was checked only on
the first five PRs (spell check fixed). Check CI on 1671 to 1677 before asking for reviews.

## How it works, in six lines

- Symbol ids are `path::qualname` (`@line` then `#n` on collisions). Edge kinds: `calls` (confidence resolved,
  inferred or exact) and `imports` (file to file).
- Facts (`code_graph/facts.py`): list fields whose items name a file, a list section, or a path-keyed dict become one
  row per item, linked to the enclosing symbol; everything else stays in a small summary. A new section is one line.
- Whole sections (`WHOLE_SECTIONS`): sections with nothing to link are stored as one JSON row each, exactly as written.
  The architecture sections are computed instead, from stored inputs and the import edges (`architecture_from_index`).
- Same-scan rule: a command or tool uses the index only when `meta.scanned_at` equals the evidence's `scanned_at`.
  Otherwise, or with `ALETHEORE_NO_CODE_GRAPH_READS=1` or any read problem, it reads `air.json` exactly as before.
  `ALETHEORE_NO_CODE_GRAPH=1` skips the write.
- `evidence_on_index(evidence, repo, calls=False, sections=False)` swaps index data into an evidence dict, so consumers
  need no change. The MCP server's `read_evidence` calls it with both on.
- Two registers fail a test on anything undecided: `code_graph/coverage.py` (every scan section) and
  `code_graph/mcp_coverage.py` (every MCP tool, checked against the tool's code).

## State of the MCP tools (52 registered)

2 answer from index queries (`aletheore_calls`, `aletheore_explain`), 36 read the index-built evidence, 13 are not graph
data (skills, text search, live analysis, scan), 1 compares older scans (`aletheore_changes`), 0 read `air.json`
sections around the index. MCP full-profile definition budget is 29,500 characters (measured 29,489).

## Measured, and what it means

Full numbers in `RESULTS.md` and `bench/`. Short version: outputs are identical in every gate (FastAPI, ERPNext copy);
`aletheore_calls` is 6 to 26 times faster; scan cost is about 5 to 7% more; a one-shot CLI call is dominated by 1.2 s
of startup either way; the first evidence-reading MCP call of a fresh server is 4 to 6 times slower (0.6 s on ERPNext);
an agent run (OpenCode, NVIDIA model) shows no detectable difference in answers or wall time. No effect on review
quality has been measured.

## Next, in order

1. ~~**Lazy call graph in `read_evidence`.**~~ Done 2026-12-15 (see `RESULTS.md`): `read_evidence(repo, calls=True)` only
   for the tools in `READS_CALL_GRAPH`. ERPNext cold first call 1,200 to 704 ms; most of what is left is the background
   watcher's startup walk overlapping the first call. Still open: the agent layer re-run (paid, founder's key), and
   whether to delay the watcher's walk until after the first call.
2. Check CI on 1671 to 1677; ask the founder to approve merging the stack.
3. ~~Step 2: compute clusters and layer violations from the index.~~ Done 2026-12-15 on `feat/architecture-on-index`
   (stacked on 1677, see `RESULTS.md`): the index stores the inputs and computes the sections from its import edges; the
   scan's result is reused while a fingerprint matches. The node list still comes from `air.json`'s module list.
4. ~~Step 4: new edge kinds.~~ Built 2026-12-15 on `feat/reference-edges` (stacked on `feat/architecture-on-index`),
   all 12 languages, function values included (the founder asked for the full version in one change). Results, truth
   limits per language and gates in `STEP4-DESIGN.md`. Open: Swift recall is not measured (no Swift indexer could be
   installed); scan cost is about +8 to 9%, over the 5% budget; three call-graph gaps found (Java interface constants,
   C# constructor initializers, Rust lookup depth) were left alone because the call graph was frozen.
5. Step 5: schema tables as nodes and edges. No benchmark repo has schema data; use one with SQL migrations.
6. Step 6: exact edges from PR 1641 once it merges (confidence `exact`; never score against the same tooling's truth).
7. Step 7 cheaper writes; step 9 hosted Postgres counterpart (private repo); step 10 drop the sections from `air.json`
   (evidence version bump; the real load-time payoff).

## Known gaps

The full test suite was never run on any branch (about 1 hour; targeted runs of 600 to 1,300 tests all passed). Gate 1
and the hand-checked paths were not run on ERPNext; no non-Python language was checked by hand; no real Windows run;
hosted workers' use of `ALETHEORE_NO_CODE_GRAPH` is unchecked; static-analysis facts were not exercised on real repos (the
benchmark scans run no tools); the database section was checked only in a test with real schema tables.

## How to run things

- Tests: from `src/` of the worktree, `PYTHONPATH=$PWD <venv>/bin/pytest tests/test_code_graph_*.py tests/test_mcp_*.py -q
  -p no:cacheprovider`. The venv used so far is `usagesenv` in the session scratchpad; the disk is nearly full, so
  reuse an existing venv through `PYTHONPATH` rather than creating one.
- CLI: `python -c "from aletheore.cli import app; app()" ...` (there is no `__main__`).
- Gates, all in this folder: `gates.py scan COPY [--endpoints]`, `gate_usages.py`, `gate_imports.py`,
  `gate_calls.py`, `gate_facts.py COPY`, `gate_mcp.py COPY`, `gate_mcp_calls.py COPY`. Benchmark copies of FastAPI and an
  ERPNext `--lean` copy lived in the session scratchpad and may be gone; recreate with `gates.py prepare`.
- Benchmark: `bench/systems.py REPO OUT` (no model), `bench/run_agent.py OUT REPS` then `bench/score.py OUT`. The agent
  layer runs OpenCode with `stdin` closed (it hangs otherwise), model `nvidia/nemotron-3-super-120b-a12b` through
  OpenRouter with reasoning off; the key is read from `~/.hermes/.env` and never printed or stored. Costs about $0.01
  per run. Do not use a sub-agent of your own for it.

## Founder preferences recorded this stretch

Prefer the index over `air.json` wherever it is the better version; migrate one consumer at a time with before and after
gates; never regress an output; keep a note of what is done and what is next (`TRACKER.md`); scanner upgrades are
landing in parallel (SCIP exact edges, security scanning, per-language scanners) and everything must work together on
the index; ask before paid API spend; benchmark agents are OpenCode or Antigravity, not Codex.
