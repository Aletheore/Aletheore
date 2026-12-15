# Local dashboard: interactive architecture map (design)

Status: draft for approval (functions in v1 confirmed by user), 2026-12-13

## Intent and why
`aletheore dashboard` today is a vertical stack of stat cards plus a force-directed file graph. You cannot click down to code, and the evidence we scan (secrets, CVEs, hotspots, ownership, dead code) is never shown on the structure it belongs to. Inspired by Coevon (rockpunkgod/coevon): a drillable, left-to-right architecture map with impact tracing. Our difference: every node carries scanned evidence, so the map answers "where is it risky, and why", not only "where is it".

## Goals
- Opens on an architecture map: subsystem cards, left to right by dependency direction, labeled arrows between them.
- Drill: subsystem -> files -> symbols -> source pane, with findings pinned to lines. Breadcrumb + Esc/back keep selection and viewport.
- Impact: select any node, toggle Downstream / Upstream, highlight the blast radius with a count.
- Lens switcher recolors the whole map: Risk, Hotspots, Ownership, Dead code, Changed since last scan. Badges (secret, CVE, endpoint count) always visible.
- Search box over subsystems, files, functions, endpoints.
- No LLM needed; first render from existing `air.json` / `graph.db`. Live refresh on rescan (existing SSE).

## Non-goals
- Agent dispatch, worktrees, requirement flow (Coevon's other half).
- Multi-repo system map.
- Editing code from the dashboard.
- LLM-written business names (possible later, optional pass).

## Anti-goals (failure even if it works)
- A hairball: 106 raw clusters or 376 files drawn at once.
- Anything slower than ~1s to first paint on this repo, or needing internet/CDN (dashboard is local-first; no external scripts).
- Showing guessed data as fact: unresolved edges and unknown owners are marked as such.

## Constraints from the code
- Clusters in `architecture.clusters` are numbered import-density communities (106 here, many tiny), not named. Layout must group them under directory-derived names (e.g. `github-app/scan_worker`, `src/aletheore/scanner`), merging tiny clusters, capped at about 12-20 top-level cards.
- Symbols: `air.json` modules carry functions and classes with name, start/end line, params and docstring (all 376 modules here). `graph.db` is git history only (churn, ownership), not symbols. There is no stored call graph; function callers come from `usages.py`, a name-based git-grep, so they are approximate (same-name collisions).
- Available per file: dependency edges, hotspots (churn, co-change), ownership, endpoints (file, line, handler), dead-code list, finding paths. Symbol-level data lives in `graph.db`; confirm it covers functions and call edges before promising the symbol layer.
- Dashboard is a single inline HTML string in `dashboard.py` (1,664 lines) served by Starlette; no JS build step exists.

## Approaches considered
1. **Vanilla JS + SVG/Canvas, hand-rolled layered layout (recommended).** Matches today's no-build, no-CDN setup; full control of the Coevon-style card look; layered left-to-right layout is a small algorithm on a DAG of about 20 nodes. Cost: we write layout, pan/zoom and edge routing ourselves.
2. **Bundle a graph library (React Flow / ELK) as a prebuilt static asset.** Better edge routing and zoom for free; adds a build step and a vendored bundle to the CLI package, bigger maintenance surface.
3. **Generate Mermaid diagrams.** Fast, but not interactive enough for drill/impact/lenses; rejected.

Chosen by Claude (user handed over the how): approach 1; revisit 2 only if edge routing proves unreadable on large repos.

## Design sketch
- Backend (new Starlette routes, scanner unchanged): `/api/map` (grouped subsystems, edges with counts, badges per lens), `/api/node?id=` (children, evidence), `/api/impact?id=&dir=`, `/api/source?path=&line=` (read-only, path confined to repo root).
- Frontend: map canvas, left rail (Map, Findings, History, Endpoints), right inspector with evidence and source. Existing cards (repo overview, git activity, trends) move into the inspector/summary rail so nothing is lost.
- Large repos: collapse to top-level folders first; expand on drill.

## Left to the builder
Exact grouping/merge heuristic, edge routing, visual style (should read as Aletheore, not a Coevon copy), test plan (layout on 3 repo sizes, path-traversal tests for `/api/source`), whether `graph.db` supplies the symbol layer or v1 stops at files.

## Open for you
- Decided (user): v1 reaches functions.

## Function layer (decided)
- Function nodes: exact definitions and line ranges from `air.json`; a function's findings are pinned by line-range containment; hotspot/ownership inherited from its file.
- Function impact: callers/callees via name-based usages, always labeled "approximate" and showing the matching source line; ambiguous names (several definitions) are listed, not merged. File- and subsystem-level impact stays exact (import graph).
- Not in v1: a true call graph (would need a per-language resolver; separate project).
