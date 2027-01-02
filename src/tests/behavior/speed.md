# What mapping behavior costs a scan

Measured on 2026-12-24 on 26 repositories at pinned commits, before this work (`6f416bac4`) and after it (`78c4ae39d`).

Limits: at most 10% slower in total, and no repository more than 20% slower. Result: **7.3% in total, 14.3% at most** (BookStack).

Only the function-facts pass changed, so that pass was run at both commits, once each, from an empty cache and with one worker. The machine was
busy and clock times did not repeat, so the pass is compared in processor instructions, which repeat within about 1%. The ratio is
applied to the time the pass took in one whole scan of the old commit. Both counts include starting Python and leave out joining the call graph. That scan ran without network checks and external analyzers,
which makes it shorter, and the percentages here higher, than in a normal scan. A change that costs memory traffic and not
instructions would not show.

| Repository | Before (billion instructions) | After | Pass before (s) | Whole scan before (s) | Scan time added |
| --- | --- | --- | --- | --- | --- |
| asynq | 15.6 | 31.1 | 2.6 | 25.4 | +10.2% |
| BookStack | 125.5 | 278.5 | 21.5 | 182.7 | +14.3% |
| btop | 34.3 | 47.5 | 6.2 | 39.1 | +6.1% |
| bullmq | 110.9 | 250.5 | 17.3 | 153.9 | +14.2% |
| civetweb | 326.8 | 417.5 | 76.9 | 590.0 | +3.6% |
| CleanArchitecture | 4.8 | 6.9 | 0.6 | 12.5 | +2.1% |
| cli | 8.8 | 15.2 | 1.3 | 15.1 | +6.3% |
| flysystem | 11.1 | 17.5 | 1.5 | 16.8 | +5.1% |
| healthchecks | 28.2 | 52.5 | 4.4 | 65.0 | +5.8% |
| HikariCP | 10.0 | 16.8 | 1.6 | 13.6 | +8.0% |
| hyperfine | 6.4 | 11.2 | 0.7 | 9.0 | +5.8% |
| ktlint | 63.3 | 90.2 | 8.6 | 72.8 | +5.0% |
| ktor-samples | 10.6 | 16.9 | 1.3 | 37.4 | +2.1% |
| kue | 6.8 | 14.2 | 0.8 | 8.1 | +10.7% |
| lobsters | 17.1 | 46.8 | 2.8 | 43.5 | +11.2% |
| quartznet | 354.0 | 617.5 | 35.4 | 357.1 | +7.4% |
| resque | 5.2 | 12.1 | 0.5 | 10.8 | +6.1% |
| restinio | 31.6 | 51.4 | 4.0 | 37.0 | +6.8% |
| shiori | 23.2 | 52.5 | 3.2 | 61.8 | +6.5% |
| spring-petclinic-rest | 6.9 | 9.0 | 0.8 | 9.6 | +2.5% |
| SwiftLint | 41.4 | 64.8 | 7.1 | 71.7 | +5.6% |
| SwiftPackageIndex-Server | 42.1 | 71.3 | 6.9 | 65.5 | +7.3% |
| tmux | 75.8 | 108.9 | 11.2 | 63.8 | +7.7% |
| umami | 65.2 | 165.4 | 7.7 | 118.3 | +10.0% |
| uptime-kuma | 33.4 | 88.3 | 4.1 | 72.4 | +9.3% |
| zero-to-production | 3.4 | 5.7 | 0.1 | 3.8 | +1.8% |
