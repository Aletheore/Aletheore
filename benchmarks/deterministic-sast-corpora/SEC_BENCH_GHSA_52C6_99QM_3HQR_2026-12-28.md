# Cached real-project archive traversal replay: GHSA-52c6-99qm-3hqr

Date: 2026-12-28

## Scope and provenance

Replayed the cached affected-version Java source snapshot for GHSA-52c6-99qm-3hqr (CVE-2026-63436, CWE-22), at commit `0a9d0e1f333bd45493d492376b3d864f19c6d9fe`. This was an offline static replay; no archive was extracted and no exploit was attempted.

The advisory scopes the flaw to a fluent ZIP unpack callback that joins an entry name to the destination and writes without a containment check. Its separate `ZipUtil.unpack(...)` path already has a destination-boundary guard.

## Aletheore native scanner result

The native archive-path scanner emitted one candidate at `src/main/java/org/zeroturnaround/zip/Zips.java:688` in the vulnerable `UnpackingCallback`. It reported zero skipped files. The project-wide result contained one finding, and the guarded parallel extraction path stayed quiet.

The finding remains a LOW-confidence CWE-22 hint. The static replay confirms the modeled entry-name-to-destination write shape and guard contrast, not runtime exploitability.

## Regression coverage and validation

Added a Java callback-shaped positive fixture using a `ZipEntry` parameter, a local `getName()` alias, destination join, and file creation/copy. Added a canonical containment control that stays quiet. The broader archive fixture gate also checks Kotlin archive member coverage and a fixed-name reassignment control.

Validation:
- Archive-slip scanner suite: 22 passed.
- Ruff and `git diff --check`: passed.
- Cached snapshot scan: one Java candidate at the vulnerable callback, zero skips.

This is one development-cohort replay, not held-out precision evidence.
