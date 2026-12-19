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

Version `0.10.0` adds optional used/undeclared/unused environment-variable evidence.

Version `0.11.0` adds optional `fix` and `references` to static-analysis
findings. Version `0.12.0` adds optional `hint` classification to those
findings. Version `0.15.0` adds optional Semgrep `confidence` metadata, and
`0.16.0` adds optional category metadata and per-category static-analysis
counts. Readers of 0.8.x through 0.15.x evidence remain supported.

Version `0.9.0` declares the optional fields the scanner gained after `0.8.1`
(`cli_version`, `config_warnings`, `repository.unreadable_files`, the extra
`repository.monorepo` and dependency-check fields, `git.reason`) - see the
changelog entry below.

### Reading older evidence

A reader normally refuses evidence from a different `(major, minor)`. The one
exception is a minor whose bump added optional keys and nothing else: such a
minor is listed in `_READABLE_EARLIER_MINORS` in `src/aletheore/evidence.py`
under the build that can still read it, and evidence from it loads without a
re-scan. Today `0.9` reads `0.8`, and `0.10` reads both `0.8` and `0.9`. A minor that removes, renames or
retypes a key must never be listed there.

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
| `0.16.0` | Added optional `security.static_analysis.findings[].category` for Semgrep's normalized rule category and optional `security.static_analysis.category_counts` for security, correctness, supply-chain, performance, portability, reliability, and other findings. Older evidence remains valid without these fields. |
| `0.15.0` | Added optional `security.static_analysis.findings[].confidence` for normalized Semgrep findings and `security.static_analysis.tier_counts` (HIGH/MEDIUM/INFO) for scanner output. Older evidence remains valid without these fields. |
| `0.14.0` | Added optional `security.static_analysis.findings[].cwe`, containing canonical CWE identifiers for Semgrep findings. Older findings and evidence remain valid without this field. |
| `0.13.0` | Added optional `security.network_access_audit`, a bounded record of configured network services, expected DNS domains, DNS/socket attempts visible to the scanning Python process, unexpected DNS lookups, and subprocess executable names. It omits URLs and arguments and explicitly says that native child-process socket traffic and connections served from DNS caches are not captured. Older evidence remains readable; the two DNS-classification fields are optional for earlier 0.13.0 evidence. |
| `0.12.0` | Added optional `security.static_analysis.findings[].hint` for low-precision patterns that should remain visible in detailed results without becoming inline/blocking findings. Evidence from `0.8.x` through `0.11.x` remains readable. |
| `0.11.0` | Added optional `security.static_analysis.findings[].fix` and `references`. Custom deterministic rules now supply a one-line remediation and a CWE link; Semgrep findings preserve both in AIR and GitHub check annotations. Existing scanner findings and older evidence remain valid. |
| `0.10.0` | Added optional `repository.environment_variables.used`, `undeclared` and `unused` lists alongside `declared`. Static literal reads are detected in all 13 supported source languages using bounded reads. Declarations include `.env` templates, Docker `ARG`/`ENV`, GitHub workflow and Compose environment blocks, Terraform variables and fenced documentation examples. Unmatched names are candidates for review, since other deployment injection and dynamic access may not be visible. This adds fields without removing or retyping existing ones, so `0.8.x` and `0.9.x` evidence remains readable. |
| `0.9.0` | Declared fields the scanner already emitted, all optional: top-level `cli_version` (the CLI that wrote the file, as opposed to `aletheore_version`, the schema version) and `config_warnings`; `repository.unreadable_files` (`{path, reason}`); `repository.monorepo.packages`, `reason` and `manifests_truncated`; `manifest_dirs`, `unreadable_manifest_dirs`, `note` and `reason` on `security.dependency_vulnerabilities` and `security.dependency_licenses`; and `git.reason` when `git.available` is false. Nothing was removed or retyped, so evidence from `0.8.x` is still readable (`_READABLE_EARLIER_MINORS`); every reader already used `.get()` for these keys. |
| `0.8.1` | Symbol entries (`repository.modules[].symbols.functions`/`classes`/`constants`) leave out fields that would be empty: `params`, `docstring` and `return_type` when null, and `is_pure_declaration` when false. A missing key means exactly what the null or false did. Every in-repo reader already used `.get()` with that default (one hosted reader, `live_docs.py`, was changed to match). On the Linux kernel's 2.9 million `#define` constants these fields were always empty and were about 45% of each entry, most of `air.json`. Not a schema change (symbol entries are not in `AIR_JSON_SCHEMA`, per rule 5), so a patch bump: readers of 0.8.0 and 0.8.1 stay compatible. External tools that index these keys directly (`symbol["docstring"]`) should switch to `.get()`. |
| `0.8.0` | Added `repository.error_handling`: error types (classes deriving from exception/error bases), raise or throw sites and catch handlers, each with `file`/`line`, plus a per-type summary (`by_error_type`: raised and caught counts). Python, C/C++, JavaScript/TypeScript, Java, C#, PHP, Kotlin, Ruby and Swift (exceptions), plus Go and Rust (errors as values). Lists are capped and `truncated` says when one was cut; the summary counts every site. Optional in the schema (only `checked` is required) so air.json written before 0.8.0 stays valid until its next scan. |
| `0.7.0` | Added `git.recently_updated`: the most recently touched files repo-wide (`{path, last_commit_at}`), ranked by recency rather than churn - a low-churn file edited five minutes ago and a high-churn hotspot are different questions, and `git.hotspots`' churn-ranked, capped list can exclude the former outright. Computed from `FileChurnTotal.recent_commits` (already gathered while streaming git log for `hotspots`), so this is a second summarization of data already in hand, not a second git walk. `git.hotspots` entries also now carry `last_commit_at` per file; since `hotspots` has no declared item schema (`_ANY_LIST`), that addition alone needed no version bump - `recently_updated` is what requires this one. |
| `0.6.0` | Added `security.static_analysis`: normalized findings (`{tool, rule_id, severity, type, path, line, message}`) from SonarQube, Semgrep, Bearer, gosec, Bandit, and Joern, plus `tools_run`/`tools_skipped` (with per-tool skip reasons). Semgrep/gosec/Bandit are on by default (`--no-check-static-analysis` to skip), self-skip gracefully when their binary isn't installed. Bearer, Joern, and SonarQube are each opt-in: Bearer because its full-repo runtime doesn't scale cleanly with repo size (real data: 18.7s on a 241-file subtree, still running past 300s on a real ~3,331-file repo) — `--check-bearer`, or an interactive ask-and-warn prompt on a real terminal; Joern because a CPG build is real per-scan JVM-startup-plus-parsing cost and needs a separate toolchain — `--check-joern`, no prompt; SonarQube is opt-in/local-only — `checked: false` unless `SONARQUBE_HOST_URL` is set — per the real infra-cost-vs-coverage tradeoff in `docs/audits/deterministic_scanner_integration_scope.md`. Joern added same-day as a follow-up after the first five shipped, reusing the identical schema shape - no further version bump needed. |
| `0.5.0` | Added `repository.modules[].import_confidence` (optional): a map from a resolved import target already present in that module's own `imports` to `"inferred"` (a source-root/namespace-prefix/PSR-4-prefix tiebreak among genuinely multiple candidates picked a winner) or `"ambiguous"` (C# only - a type-reference edge kept despite more than one file declaring that type name, rather than the previous behavior of dropping it outright). Omitted for a module with no non-exact edges - every module in six of the eleven supported languages (js/ts, go, rust, ruby, c/cpp), whose resolvers are never ambiguous, plus the common single-candidate case in the other five. Also fixed a real non-determinism bug found while adding this: Java's multi-source-root tiebreak previously picked whichever root came first in filesystem walk order (not guaranteed stable across runs/platforms), now sorted the same shallowest-first way Python's own source roots already were. |
| `0.3.0` | Added `repository.database.schema`: tables, columns, foreign-key relations, and indexes replayed from Postgres DDL migrations, each citing the file:line that introduced it. Gated — present with `checked: false` when the installation is not entitled, so the section's keys are identical for every user and only `checked` varies. |
| `0.2.0` | Contract formalized: JSON Schema extracted, published, and enforced in CI. No shape change from the `0.2.0` documents already in the wild — this version documents the existing shape rather than altering it. |
