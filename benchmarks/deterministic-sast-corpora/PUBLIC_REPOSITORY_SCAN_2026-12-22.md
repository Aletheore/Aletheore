# Public Repository Local Rule Scan — 2026-12-22

## Scope and provenance

This is a scan-coverage and runtime replay of the implementation snapshot that
became commit `f8090faa3`. It is not a precision benchmark. Findings were not
manually labeled, so the counts below are not true positives, precision, or
recall.

The run used the project-pinned Semgrep 1.190.0 binary with the current local
Semgrep catalog. The catalog contained 298 YAML rules. Its SHA-256 was computed
over each sorted rule's repository-relative path, a NUL byte, its exact bytes,
and a trailing NUL byte:

`65823862b6031ddc3a3bd45860c2197b3de48c71e9aa4117e6508945c363a6ae`

Public source snapshots:

| Repository | Commit | Elapsed | Outer deadline | Local findings | Skips |
| --- | --- | ---: | ---: | ---: | --- |
| pallets/flask | `49943b5a94413a530761350f04e896f76e8d620e` | 99.52 s | 83 s | 35 | Registry config timed out; local catalog completed |
| nestjs/nest | `4e115d6fcd8bf742a38488be06172f7efd478c3f` | 143.55 s | 344 s | 450 | Registry config exited 2; 38 TypeScript partial parses |
| tokio-rs/axum | `b04b2988591c79793d964ebdac2b50e88eccc648` | 116.88 s | 111 s | 790 | Registry config exited 2; local catalog completed |

The counts are output from `check_semgrep` with registry rules enabled. If the
remote `auto` configuration failed, the scanner retried the local catalog and
reported registry loss in `tools_skipped`; it did not report a complete
registry-backed scan.

## Findings from the run

- The local catalog completed on all three repositories. Registry-backed rules
  were unavailable in every run, so these numbers describe Aletheore's local
  catalog only.
- Nest had 38 `PartialParsing` skips. They were TypeScript barrel files using
  `export type *` re-exports that the pinned Semgrep parser did not accept.
  The native JavaScript/TypeScript graph-taint parser has a byte-preserving
  workaround for these non-runtime declarations. The initial Semgrep run did
  not yet use that normalization for parser recovery; the follow-up below
  records the updated Semgrep result.
- Runtime scaled with repository size, but these three observations do not
  establish a safe upper bound. The outer deadline remains uncapped and the
  per-rule timeout is 20 seconds; individual timeout or parser skip evidence
  must remain visible in scan output.
- The local findings include performance and correctness rules as well as
  security rules. Catalog hit counts must not be marketed as security
  vulnerability counts.

## Follow-up: Semgrep TypeScript parser recovery

After the baseline above, the scanner was updated to retry only TypeScript
files with `PartialParsing` errors when they contain standalone TypeScript 5
`export type *` declarations. It stages byte-preserving normalized copies,
maps findings back to their original paths, and deduplicates findings that
Semgrep emitted during both the partial scan and the retry.

The same Nest snapshot (`4e115d6fcd8bf742a38488be06172f7efd478c3f`) was scanned
again with Semgrep 1.190.0. The retry completed in 540.42 seconds and returned
450 local findings, with no TypeScript partial-parse skips. The only remaining
skip was registry configuration unavailability (`semgrep exited 2`); the local
catalog completed. The finding count matched the baseline, and a focused run
with a real Semgrep binary confirmed one hit emitted before and during retry
is returned only once.

## Reproduction

Check out each listed commit, install the locked Semgrep 1.190.0 environment,
and run the repository's normal evidence scan with `check_semgrep` enabled.
Record `checked`, `elapsed_seconds`, `timeout_seconds`, the number of local
findings, and all `tools_skipped` entries. Compare the local rule files using
the hashing procedure above before comparing results. Do not infer precision
from fixture success or raw finding counts; that needs a separate, manually
labeled sample.
