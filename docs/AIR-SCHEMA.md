# The AIR Contract

**Purpose:** Define AIR (`air.json`) as a versioned public contract and the rules for changing it.
**Status:** Active baseline
**Owner:** Arihant Kaul
**Related Documents:** [README.md](README.md), [../schemas/air.schema.json](../schemas/air.schema.json), [../SECURITY.md](../SECURITY.md)
**Last Updated:** 2026-09-25

## Purpose

AIR is the deterministic evidence document produced by `aletheore scan`. It is
read by the CLI, the MCP server, the hosted dashboard, the GitHub App worker,
and by customers writing their own tooling. That last group is why AIR is a
contract and not an implementation detail: a key rename that is trivial inside
this repository is a breaking change outside it.

## Where the contract lives

| Artifact | Role |
| --- | --- |
| `src/aletheore/air_schema.py` | The contract itself, as JSON Schema (draft 2020-12). Single source of truth. |
| `schemas/air.schema.json` | The same schema, checked in for external consumers to fetch. Generated, never hand-edited. |
| `EVIDENCE_VERSION` in `src/aletheore/evidence.py` | The version stamped into every scan. |
| `src/tests/test_air_schema.py` | Enforcement. Nothing below is advisory. |

## Versioning

`EVIDENCE_VERSION` is semver, currently pre-1.0. While major is `0`, a **MINOR**
bump signals the breaking change — `0.2.0` and `0.2.7` are the same schema,
`0.2.0` and `0.3.0` are not. `is_evidence_version_compatible` compares
`(major, minor)`, so a reader refuses evidence from a different minor rather
than misreading it. Once AIR reaches `1.0.0`, that comparison moves to major
alone.

Version `0.4.0` adds `git.file_ownership`, a current-source-file keyed
ownership breakdown used by file-scoped ownership queries.

Version `0.5.0` adds `repository.modules[].import_confidence`, an optional
per-module map from a resolved import target to `"inferred"` or
`"ambiguous"` - see the changelog entry below.

Version `0.6.0` adds `security.static_analysis`, normalized findings from
five external deterministic scanners - see the changelog entry below.

Version `0.7.0` adds `git.recently_updated`, a recency-ranked file list -
see the changelog entry below.

Version `0.25.0` adds optional `security.cloud_posture`, imported from operator-run JSON-OCSF posture reports. It stores redacted provider/status summaries and failed-check hints without resource identifiers. `aletheore scan` and `aletheore audit` accept `--cloud-posture-report PATH`; import never accesses cloud credentials or calls cloud APIs.

Version `0.22.0` adds WebSocket client calls and route candidates to `repository.http_clients`, and `repository.api_protocol_clients` for generated gRPC calls and GraphQL operation fields linked to protocol contracts. Links remain static candidates, with ambiguity and source locations preserved. It also adds repository-local AsyncAPI reference-resolution coverage; remote references are never fetched. Version `0.21.0` adds local AsyncAPI 2.x and 3.x send/receive operations to `repository.event_messaging.asyncapi_contracts`; contract claims remain distinct from code sites and observed delivery. Version `0.20.0` adds local `repository.service_catalog` entities from Backstage catalog files, including ownership, system and explicit dependency references. Version `0.19.0` adds optional `consumer` endpoint metadata and imports Pact HTTP interactions as contract expectations, not server routes. Version `0.18.0` adds optional `protocol` and `service` fields to API endpoints and maps GraphQL schema operations and Protocol Buffer service methods. Protocol Buffers describe the service interface; the transport is not inferred. Version `0.17.0` adds optional Joern source-to-sink paths to `security.static_analysis.dataflow_paths`. Version `0.16.0` adds optional `git.symbol_intent`, linking current symbols to blame-grounded commits, explicit issue/PR references in commit subjects, and named ADRs. Version `0.15.0` adds optional `repository.event_messaging`, with statically extracted literal destinations and cautious same-name producer/consumer candidates. Version `0.14.0` adds optional OpenAPI operation metadata and contract drift candidates to `repository.api_endpoints`; the comparison reports static unmatched candidates and preserves schema references without reading example values.

Version `0.9.0` declares the optional fields the scanner gained after `0.8.1`
(`cli_version`, `config_warnings`, `repository.unreadable_files`, the extra
`repository.monorepo` and dependency-check fields, `git.reason`) - see the
changelog entry below.

Version `0.12.0` adds the optional top-level `coverage` section, populated only
when a valid explicit or conventional report is found. It stores normalized
per-file covered/missed line numbers, optional branch counts, totals, and the
selected report format/path. No report leaves the section absent; older `0.11.x`
evidence remains readable. Automatic discovery checks `coverage/lcov.info`,
`lcov.info`, `coverage.xml`, `coverage/coverage.xml`, `coverage.json`,
`coverage/coverage.json`, `coverage.out`, then `cover.out` (a file whose first
line starts with `mode:` is read as a Go coverprofile). If more than one exists,
the first is used and other conventional reports are named in the scan output;
`--coverage PATH` overrides that order.

### Reading older evidence

A reader normally refuses evidence from a different `(major, minor)`. The one
exception is a minor whose bump added optional keys and nothing else: such a
minor is listed in `_READABLE_EARLIER_MINORS` in `src/aletheore/evidence.py`
under the build that can still read it, and evidence from it loads without a
re-scan. The current reader is `0.31`, which accepts all previously additive minors through `0.8`. A minor that removes, renames or
retypes a key must never be listed there.

Version `0.26.0` declares optional `method` and `client` on entries in
`repository.http_clients.coverage.unresolved_calls`. Python extraction records
a method when known (or `null` if dynamic), and the static client/call name
when available. Older entries and other languages may omit these fields.
Unresolved entries do not contain a resolved URL or prove execution.

## Migration rules

1. **Any change to `AIR_JSON_SCHEMA` requires an `EVIDENCE_VERSION` MINOR bump.**
   This includes adding a key. Additive changes feel safe, but a consumer that
   version-checks and then reads the new key would silently get `KeyError` on
   older evidence that passed the check.
2. **Update all four artifacts together** in one change: the schema module, the
   regenerated `schemas/air.schema.json`, `EVIDENCE_VERSION`, and the
   `EXPECTED_SCHEMA_FINGERPRINT` / `EXPECTED_EVIDENCE_VERSION` constants in
   `test_air_schema.py`.
3. **Never update the fingerprint alone.** The fingerprint exists to make step 1
   impossible to skip. Changing it to make a red test green defeats the only
   mechanism preventing silent drift.
4. **Record the change** in the changelog below.
5. **Do not narrow an array's item schema to match a detector's current output.**
   Item schemas deliberately require only the fields consumers read; detectors
   stay free to add their own keys without a version bump.

Regenerate the published schema with:

```bash
cd src && python3 -c "import json, pathlib; from aletheore.air_schema import AIR_JSON_SCHEMA; \
pathlib.Path('../schemas/air.schema.json').write_text(json.dumps(AIR_JSON_SCHEMA, indent=2) + '\n')"
```

## What is enforced, and where

- **Producer conformance.** `test_scan_output_conforms_to_the_schema` runs a real
  scan of a real git repo and validates the result with `deep=True`. The schema
  is a claim about what `scan_repository` emits, so it is checked against actual
  output rather than a fixture.
- **Consumer coverage.** `test_schema_covers_every_path_consumers_index` asserts
  the reverse: every two-level path the CLI, MCP server, and dashboard index
  into is declared. A schema that omitted a key consumers depend on would pass
  conformance while protecting nothing.
- **Drift.** `test_schema_changes_require_an_evidence_version_bump` pins the
  fingerprint.
- **Read boundary.** `load_evidence_file` validates shape after the version
  check and raises `MalformedEvidenceError` naming the offending path. A
  truncated, hand-edited, or foreign file now fails at the boundary instead of
  as a `KeyError` several modules downstream.

Validation at the read boundary is shallow (`deep=False`): it checks the
section skeleton and container types, which is what a consumer about to index
into evidence actually depends on, and stays O(sections) regardless of repo
size. Deep validation walks every element of every typed array — tens of
thousands of objects on a large repo — and is reserved for the test suite.

## Conditional sections

`git` is the one section whose contents are conditional. A repository with no
commits yields `{"available": false}` and nothing else, so `available` is its
only required key. **Consumers must branch on `git.available` before reading
anything else in that section.** `git.hotspots` is likewise present only when
git is available and modules were found.

`architecture.config_applied` is `null` whenever the repository ships no
architecture config, which is the common case.

## Changelog

| Version | Change |
| --- | --- |
| `0.32.0` | Enriched endpoint evidence with handler spans, docstrings, inferred auth and middleware, request/response types, status codes and test-source markers. GraphQL operations now use separate protocol/operation/field fields and can link SDL fields to uniquely matching Spring resolvers. Older endpoint records remain valid. Added optional `field_provenance` for populated endpoint metadata. Each field records its source, evidence and whether it is directly declared or inferred; empty endpoint metadata is omitted from new scans. |
| `0.31.0` | Adds optional `security.dependency_inventory`, a local-only list of the packages, versions and manifests found, available in AIR, `aletheore query dependencies`, the dashboard and MCP. Does not remove or retype existing evidence fields. |
| `0.30.0` | Added optional `tools_skipped` to `repository.error_handling`, listing files whose source changed or could not be mapped during analysis; those files contribute no partial findings. Evidence through `0.26.x` remains readable. |
| `0.29.0` | Added optional `security.static_analysis.guarded_flows` to retain graph findings whose path-sensitive guard proof establishes safety, while excluding them from actionable findings. The CLI summary reports the proven-safe flow count. Evidence through `0.25.x` remains readable. |
| `0.28.0` | Added optional `security.cloud_posture` for redacted JSON-OCSF posture reports. `scan` and `audit` accept `--cloud-posture-report`; imported failed checks remain hints without source-file locations. No report leaves the key absent, and evidence through `0.24.x` remains readable. |
| `0.27.0` | Added optional confidence, category, canonical CWE, fix guidance, references and hint metadata to normalized static-analysis findings; added HIGH/MEDIUM/INFO tier counts and per-category finding counts. Existing findings without these fields remain valid. |
| `0.26.0` | Declared optional Python unresolved HTTP call evidence: `method` (string or null) and `client` (static call name). Older additive minors remain readable. |
| `0.25.0` | Added optional `repository.call_graph.carried_from`: the `scanned_at` of the full scan the calls were read in, set when a quick rescan (`aletheore watch`, the MCP server's watcher) kept that scan's call graph. Edges of files and symbols that are gone are dropped and lines follow functions that moved; calls added or removed since are not known. |
| `0.24.0` | Added optional `repository.dead_code.reachable_by_call`: files that nothing imports but a resolved or exact call reaches from a file in use, each with the call site. They are no longer in `unreachable_modules`. A finding whose only callers are inferred stays and carries `inferred_caller`. |
| `0.23.0` | Added optional top-level `coverage` evidence from LCOV, Cobertura, or coverage.py JSON. `aletheore scan --coverage PATH` selects a report explicitly; otherwise conventional report paths are checked in documented priority order and the selection is reported. The section includes normalized per-file line and branch evidence plus aggregate and producer-reported totals. `aletheore query coverage FILE` accepts repository-relative, absolute, and Windows-style paths. No report leaves the section absent, and no existing AIR keys were removed or retyped, so `0.11.x` and earlier readable minors remain compatible. |
| `0.22.0` | Added separate WebSocket client and route candidates, protocol-client evidence for gRPC and GraphQL, and bounded repository-local AsyncAPI references. Remote references, execution, service identity and delivery are not inferred. |
| `0.16.0` | Added optional `git.symbol_intent` with symbol-level commit blame summaries, explicit issue/PR references from commit subjects, ADR references, and caps/time-limit coverage. Uncommitted lines are not attributed to a commit; ADR names are explicit matches while file-only references are inferred. |
| `0.21.0` | Added AsyncAPI 2.x and 3.x `send`/`receive` operations under `repository.event_messaging.asyncapi_contracts`, with exact channel-to-destination candidates in `contract_links`. Contract claims stay separate from code sites; remote references are not fetched and delivery is not verified. |
| `0.20.0` | Added local `repository.service_catalog` entries from `catalog-info.yaml`/`.yml` with normalized entity refs, owner/system/domain fields and declared dependencies. No remote entity locations are fetched. |
| `0.19.0` | Added optional endpoint `consumer` metadata and extracted Pact HTTP interactions from `pacts/*.json`. These are provider expectations and are deliberately excluded from HTTP server-route joins. |
| `0.18.0` | Added optional endpoint `protocol` and `service` metadata; GraphQL query/mutation/subscription fields and Protocol Buffer service methods are represented as contract endpoints and remain distinct from HTTP routes. A Protocol Buffer service declaration does not prove that gRPC is its transport. |
| `0.17.0` | Added optional Joern data-flow paths from common Go HTTP input calls to command execution calls. Paths are graph-reachable evidence, capped at 500, and persisted in `.aletheore/dataflow.json`; the current source/sink catalog is intentionally scoped and does not claim complete Go taint coverage. |
| `0.15.0` | Added optional `repository.event_messaging` with literal producer and consumer destinations, exact-name candidate links for Kafka, Redis Pub/Sub, and NATS, and explicit coverage for ambiguous or dynamic sites. RabbitMQ queue names and routing keys stay separate because bindings cannot be established from calls alone. No runtime delivery is inferred. |
| `0.14.0` | Added optional OpenAPI operation metadata and `repository.api_endpoints.contract_drift` candidates. |
| `0.13.0` | Added optional `repository.http_clients` for static HTTP client calls, route-match candidates and coverage. Calls store paths without query strings or fragments; route matches do not establish runtime execution or service identity. Earlier additive evidence versions remain readable. |
| `0.12.0` | Added optional environment variable syntax reads, deployment declaration sites, name joins, coverage details, and static Terraform resource references. Records names and locations only, not values; static matches are not proof of runtime behavior. The older evidence versions remain readable. |
| `0.11.0` | Added the optional top-level `scan_state`: `commit` (the HEAD sha the scan describes) and `dirty` (true when tracked files differ from HEAD or an untracked file exists, ignoring `.aletheore/` and the root `.gitignore`, which a scan writes), each `null` when git cannot say (not a repository, no commits). Optional and nothing was removed or retyped, so evidence from `0.10.x`, `0.9.x` and `0.8.x` is still readable (`_READABLE_EARLIER_MINORS`). |
| `0.10.0` | Added `repository.call_graph`: resolved symbol-level call edges (Python, Go, TypeScript/JavaScript, Java, C#, Rust, C, C++, Kotlin, Swift, Ruby, PHP); `stats.by_language` carries the same four counts per extractor language. `edges` rows are `[caller_file, caller, call_line, callee_file, callee, callee_line, confidence]` with the file columns indexing `files` and confidence 0 = resolved, 1 = inferred; `stats` carries call sites, edges, external and unresolved counts; `truncated` says when the 150,000-row cap cut the list. Optional (only `checked` is required) and nothing was removed or retyped, so evidence from `0.9.x` and `0.8.x` is still readable (`_READABLE_EARLIER_MINORS`). Skipped with `ALETHEORE_NO_CALL_GRAPH=1`, and by the watcher's incremental rebuild. |
| `0.9.0` | Declared fields the scanner already emitted, all optional: top-level `cli_version` (the CLI that wrote the file, as opposed to `aletheore_version`, the schema version) and `config_warnings`; `repository.unreadable_files` (`{path, reason}`); `repository.monorepo.packages`, `reason` and `manifests_truncated`; `manifest_dirs`, `unreadable_manifest_dirs`, `note` and `reason` on `security.dependency_vulnerabilities` and `security.dependency_licenses`; and `git.reason` when `git.available` is false. Nothing was removed or retyped, so evidence from `0.8.x` is still readable (`_READABLE_EARLIER_MINORS`); every reader already used `.get()` for these keys. |
| `0.8.1` | Symbol entries (`repository.modules[].symbols.functions`/`classes`/`constants`) leave out fields that would be empty: `params`, `docstring` and `return_type` when null, and `is_pure_declaration` when false. A missing key means exactly what the null or false did. Every in-repo reader already used `.get()` with that default (one hosted reader, `live_docs.py`, was changed to match). On the Linux kernel's 2.9 million `#define` constants these fields were always empty and were about 45% of each entry, most of `air.json`. Not a schema change (symbol entries are not in `AIR_JSON_SCHEMA`, per rule 5), so a patch bump: readers of 0.8.0 and 0.8.1 stay compatible. External tools that index these keys directly (`symbol["docstring"]`) should switch to `.get()`. |
| `0.8.0` | Added `repository.error_handling`: error types (classes deriving from exception/error bases), raise or throw sites and catch handlers, each with `file`/`line`, plus a per-type summary (`by_error_type`: raised and caught counts). Python, C/C++, JavaScript/TypeScript, Java, C#, PHP, Kotlin, Ruby and Swift (exceptions), plus Go and Rust (errors as values). Lists are capped and `truncated` says when one was cut; the summary counts every site. Optional in the schema (only `checked` is required) so air.json written before 0.8.0 stays valid until its next scan. |
| `0.7.0` | Added `git.recently_updated`: the most recently touched files repo-wide (`{path, last_commit_at}`), ranked by recency rather than churn - a low-churn file edited five minutes ago and a high-churn hotspot are different questions, and `git.hotspots`' churn-ranked, capped list can exclude the former outright. Computed from `FileChurnTotal.recent_commits` (already gathered while streaming git log for `hotspots`), so this is a second summarization of data already in hand, not a second git walk. `git.hotspots` entries also now carry `last_commit_at` per file; since `hotspots` has no declared item schema (`_ANY_LIST`), that addition alone needed no version bump - `recently_updated` is what requires this one. |
| `0.6.0` | Added `security.static_analysis`: normalized findings (`{tool, rule_id, severity, type, path, line, message}`) from SonarQube, Semgrep, Bearer, gosec, Bandit, and Joern, plus `tools_run`/`tools_skipped` (with per-tool skip reasons). Semgrep/gosec/Bandit are on by default (`--no-check-static-analysis` to skip), self-skip gracefully when their binary isn't installed. Bearer, Joern, and SonarQube are each opt-in: Bearer because its full-repo runtime doesn't scale cleanly with repo size (real data: 18.7s on a 241-file subtree, still running past 300s on a real ~3,331-file repo) — `--check-bearer`, or an interactive ask-and-warn prompt on a real terminal; Joern because a CPG build is real per-scan JVM-startup-plus-parsing cost and needs a separate toolchain — `--check-joern`, no prompt; SonarQube is opt-in/local-only — `checked: false` unless `SONARQUBE_HOST_URL` is set — per the real infra-cost-vs-coverage tradeoff in `docs/audits/deterministic_scanner_integration_scope.md`. Joern added same-day as a follow-up after the first five shipped, reusing the identical schema shape - no further version bump needed. |
| `0.5.0` | Added `repository.modules[].import_confidence` (optional): a map from a resolved import target already present in that module's own `imports` to `"inferred"` (a source-root/namespace-prefix/PSR-4-prefix tiebreak among genuinely multiple candidates picked a winner) or `"ambiguous"` (C# only - a type-reference edge kept despite more than one file declaring that type name, rather than the previous behavior of dropping it outright). Omitted for a module with no non-exact edges - every module in six of the eleven supported languages (js/ts, go, rust, ruby, c/cpp), whose resolvers are never ambiguous, plus the common single-candidate case in the other five. Also fixed a real non-determinism bug found while adding this: Java's multi-source-root tiebreak previously picked whichever root came first in filesystem walk order (not guaranteed stable across runs/platforms), now sorted the same shallowest-first way Python's own source roots already were. |
| `0.3.0` | Added `repository.database.schema`: tables, columns, foreign-key relations, and indexes replayed from Postgres DDL migrations, each citing the file:line that introduced it. Gated — present with `checked: false` when the installation is not entitled, so the section's keys are identical for every user and only `checked` varies. |
| `0.2.0` | Contract formalized: JSON Schema extracted, published, and enforced in CI. No shape change from the `0.2.0` documents already in the wild — this version documents the existing shape rather than altering it. |
