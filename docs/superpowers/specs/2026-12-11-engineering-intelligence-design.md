# Aletheore Engineering Intelligence: design

Date: 2026-12-11. Status: draft for approval. Nothing is built yet.

## Intent and why

Aletheore should be the evidence layer that coding agents and developers rely on for
"what does this code do, what breaks if I change it, and why is it failing".
The goal is to improve Aletheore itself as a repository and engineering intelligence tool,
not only the Investigator. Competing categories (code generators, repo chat, review bots)
are crowded, so the work has to deepen evidence, not add another assistant.

Every output must resolve to evidence: file, line, symbol, commit, dependency, trace or test.

## Goals

1. **Runtime evidence.** Ingest production errors and traces and link frames to symbols in the scanned graph.
2. **Change impact.** One tool that takes a proposed change (file, symbol or diff) and returns affected files,
   dependents, tests, endpoints and consumers, each with evidence.
3. **Debugging path.** From an error, stack trace or failing test, return the likely code path, recent
   commits touching it, related past fixes and the tests that cover it.
4. **Test intelligence.** Map functions to tests, flag changed code with no covering test, suggest the minimal test set for a change.
5. **Ownership and history.** Owners and abandoned modules from git history, exposed to agents.
6. **Skills as delivery.** Each new capability ships with one skill telling agents when and how to call it.
   A small number of imported workflow skills that call Aletheore tools (verify citations before claiming done,
   destructive-command guard).
7. **Measured outcome.** Each capability has a before/after measurement, with and without Aletheore connected.

## Non-goals and anti-goals

- No code generator, no generic repo chat, no new fleet of independent agents.
- No second scanner. Capabilities share the existing evidence layer
  (`evidence.py`, `evidence_packet.py`, `evidence_resolution.py`).
- Not a clone of gstack, pstack or mattpocock/skills. Those are agent workflow packs, not evidence sources.
- A capability that cannot show a measured gain stays experimental and off by default.
- Anti-goal: confident findings without evidence. An empty or uncertain answer beats an invented one.

## Constraints

- Public CLI is AGPL, paid code lives in the private repo. Capabilities that run in the CLI and MCP go public;
  hosted review features go private. Decide per capability.
- Imported content (gstack, pstack, mattpocock/skills are MIT) needs attribution in `skills/NOTICE.md`
  and passes `skill_vetting.py`.
- MCP profile size budgets exist (see recent commit raising the full profile budget). New tools must fit
  or replace existing ones.
- Privacy: runtime data (errors, traces) can hold user data. Ingestion stays local by default and strips
  request bodies and secrets.
- Prior measurements to respect: only 19% of known bugs need out-of-diff code, extra retrieved context
  did not help in the docs-brief, context-lookup and repo-map experiments, while verification and
  investigation steps did (investigator and verifier experiments). So the order favours
  verification-style capabilities over bigger context dumps.

## Approaches considered

- **A. Engine-first:** deepen evidence, build capabilities on it. Most defensible, most work.
- **B. Skills-first:** import popular skill packs. Fast, easy to copy, does not make Aletheore smarter.
- **C. Hybrid (chosen by the user):** engine first, skills as the delivery layer, a few imported
  workflow skills only where they call Aletheore tools, measured before and after.

## Design

### Build order

1. **Runtime ingestion** (extend `runtime_events.py`, currently 70 lines, Sentry shape only).
   Add OTel span/exception events and a generic stack-trace parser (Python, JS, Java, Go to start).
   Resolve each frame to a symbol in the graph. Output: `RuntimeEvidence` records in the evidence packet.
   Source of events: file/stdin first, Sentry API connector second.
2. **Change impact tool.** Compose existing pieces (`dependents.py`, `code_graph_diff.py`, `tests_for.py`,
   `endpoints.py`, blast radius MCP tool) into one `aletheore_change_impact` call and CLI command.
   Output: affected files, dependents, covering tests, endpoints, risk note, all with evidence refs.
3. **Debug path tool.** Input: error text, stack trace or failing test. Uses runtime frames when present,
   otherwise locates symbols from the text. Adds recent commits and related past fixes from `git_intel`.
4. **Test intelligence.** Extend `tests_for.py` to function-level mapping and "changed code with no test".
5. **Ownership.** Surface `git_intel` ownership and abandoned-module data as an MCP tool.
6. **Skills.** One skill per capability above, plus the imported workflow skills.
7. **Later, not now:** migration intelligence, engineering memory, multi-agent coordination.

### Skills import (from the screenshot repos)

- gstack, pstack, mattpocock/skills: read, pick skills that map to a tool we have, port with attribution.
- The Karpathy item in the screenshot is a profile, not a repo. The user reviewed `autoresearch` and
  `llm-council` and dropped both (neither adds code evidence, and neither declares a licence).

### Measurement

For each capability, run a fixed agent task set twice (Aletheore connected and not) using the existing
benchmark harness (`benchmarks/`). Track task success, tokens and time. Ship on by default only when the
connected run wins; otherwise keep it opt-in.

## Left to the builder

- Exact output schemas and MCP tool names. My call: prefix `aletheore_`, keep to the existing tool style.
- Which languages for stack-trace parsing beyond the first four.
- Whether each capability goes in the public or private repo.
- Task sets for the measurements.

## Calls I made (user may change)

- Runtime ingestion first, because Debugging, Runtime and Change Impact all need it.
- Local-first ingestion, connectors second.
- Imported skills limited to those that call Aletheore tools.
- Migration, memory and multi-agent coordination deferred.
