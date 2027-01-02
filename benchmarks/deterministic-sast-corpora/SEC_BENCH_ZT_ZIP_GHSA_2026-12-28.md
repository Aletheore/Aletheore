# Cached GHSA archive traversal replay — 2026-12-28

## Reproduction target

- Repository: `zeroturnaround/zt-zip`
- Cached snapshot: `0a9d0e1f333bd45493d492376b3d864f19c6d9fe`
- Advisory: [GHSA-52c6-99qm-3hqr](https://github.com/advisories/GHSA-52c6-99qm-3hqr), path traversal in the fluent `Zips.get(...).unpack().destination(...).process()` API, fixed in 1.18.0.
- Semgrep: 1.177.0; local catalog: 518 rules.

## Miss and fix

The cached `Zips.UnpackingCallback.process` copies `ZipEntry.getName()` into
`entryName`, constructs `new File(destination, entryName)`, then creates the
file and copies entry contents through `FileUtils`. Before this change the
Java archive rule did not model those path-bearing write sinks and the catalog
replay returned no `java-archive-path-traversal` finding for `Zips.java`.

The shared rule now recognizes `createNewFile`, common `FileUtils` directory
and copy calls, and named write helpers. The native archive-slip scanner also
follows a local string alias from `ZipEntry.getName()` into the constructed
`File` and reports the write at `Zips.java:688`. A fixture covers the same
source, alias, and write shape.

## Evidence and limits

- The exact cached-project Semgrep replay scanned 48 Java files. It completed
  with zero errors and zero skipped rules. The updated catalog produced 16
  archive-path findings where the prior replay had none; the vulnerable fluent
  extractor is among them.
- The native analyzer returned `java-archive-member-path-traversal` at line 688
  for the cached `Zips.java` implementation.
- Several Semgrep hints also occur in the library's separately guarded
  `ZipUtil` extraction path. These results are candidates, not confirmed bugs;
  the rule remains LOW confidence and INFO severity. This single advisory
  snapshot is coverage evidence, not a precision estimate.
- `src/tests/test_archive_slip_scanner.py`: 20 passed, including the Kotlin
  helper flow and a reassigned-fixed-name safe control.
- Archive-slip and orchestrator merge tests: 21 passed.
- `src/tests/semgrep_rules/test_deterministic_rules.py`: 15 passed.
- Ruff, Python compilation, and `git diff --check` passed.


## Kotlin ZIP output path replay

The cached `GradleUp/shadow` snapshot at
`e822f993dba4f10fb69bfec26ca8959bdaa50ffd` contains the advisory's
`ShadowCopyAction`: `visitFile(FileCopyDetails)` forwards `details.path`
through the local `writeToZip` helper, which constructs a ZIP entry and passes
it to `putNextEntry`. Aletheore's native archive scanner now follows that
same-file helper flow and reports the entry write at
`ShadowCopyAction.kt:211`. A fixed generated entry name remains quiet in the
paired fixture, and reassignment of a mutable path alias to a fixed name kills
the prior taint before the ZIP write.

This is a LOW/INFO hint. Whether a dependency archive can supply an unsafe
path depends in part on the Gradle version and input archive; the finding does
not claim every `FileCopyDetails.path` is attacker-controlled. The advisory
describes the Shadow plugin ZIP-slip issue fixed in 9.6.0:
[GHSA-rr8v-fxxf-c986](https://github.com/advisories/GHSA-rr8v-fxxf-c986).
