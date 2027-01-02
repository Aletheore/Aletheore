# Gradle Shadow ZIP entry path replay (2026-12-28)

## Scope

Replayed Aletheore's native archive-path scanner on the cached Gradle Shadow
snapshot for [GHSA-rr8v-fxxf-c986](https://github.com/advisories/GHSA-rr8v-fxxf-c986)
(CVE-2026-75598). The snapshot declares `VERSION_NAME=9.5.2-SNAPSHOT`, below
the advisory's fixed 9.6.0 release.

## Replay

- Snapshot: `/private/tmp/sec-bench-cache/GradleUp__shadow__ghsa-rr8v-fxxf-c986`
- Snapshot commit: `e822f993dba4f10fb69bfec26ca8959bdaa50ffd`
- Scanner: Aletheore native archive-path scanner
- Finding: `src/main/kotlin/com/github/jengelman/gradle/plugins/shadow/tasks/ShadowCopyAction.kt:211`
- Rule: `kotlin-unsafe-archive-member-path`
- Full-repository result: one candidate, zero skipped files

The finding lands on `zipOutStr.putNextEntry(entry)`. The path is derived
from `FileCopyDetails.path` in `visitFile` and forwarded through
`writeToZip` without a local archive-entry containment proof. This matches
the advisory's affected output-path behavior. It is a static candidate; the
scan does not build Shadow or prove that a downstream consumer extracts the
resulting archive unsafely.

The native archive-path scanner regression suite passed (**22 tests**),
including positive and guarded safe controls.
