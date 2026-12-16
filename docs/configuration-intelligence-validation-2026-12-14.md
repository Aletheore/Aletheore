# Configuration intelligence: initial real-repository audit

Date: 2026-12-14. This is a manual precision sample, not a recall benchmark or a claim that all results were checked. All checkouts were clean at the recorded commits. For each repository, the first six emitted reads and first five emitted declarations (or all if fewer) were checked against the source line. Names and locations were checked; values were not recorded.

| Repository | Commit | All emitted reads | Reads checked / correct | All declaration sites | Declarations checked / correct |
| --- | --- | ---: | ---: | ---: | ---: |
| Express RealWorld | `6ac99ea5aeadc4e001dd4d6933c2e269f878a969` | 5 | 5 / 5 | 1 | 1 / 1 |
| Rails RealWorld | `a2ae4fff78b3337683cea988c023281dcb5551b9` | 3 | 3 / 3 | 0 | 0 / 0 |
| Vapor RealWorld | `f46c2bb4ffd620fbd83937a5fc22d0957c4e95cf` | 5 | 5 / 5 | 11 | 5 / 5 |
| Laravel RealWorld | `e45c37c8a5f57131c9d239f1fc104c227e66b6ee` | 70 | 6 / 6 | 46 | 5 / 5 |
| Viper | `528f7416c4b56a4948673984b190bf8713f0c3c4` | 4 | 4 / 4 | 2 | 2 / 2 |
| ripgrep | `3e85c6c148fdce38a99ceeb9d2780dc7b03b4a4f` | 14 | 6 / 6 | 20 | 5 / 5 |

The sample is 29/29 reads and 18/18 declaration sites. It covers TypeScript, Ruby, Swift, PHP, Go and Rust, dotenv files and Actions declarations. It is too small and selective to estimate population precision reliably; no recall was measured. Laravel's Vue component reported a partial parse; the result's coverage lists it. The first audit found chained Rust expressions could produce duplicate read sites; the recorded counts are after the fix and its regression test. Synthetic tests cover the remaining supported languages, configuration formats, joins, flag calls, and Terraform references.
