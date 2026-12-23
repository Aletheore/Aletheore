# What mapping behavior costs a scan

Measured on 2026-12-23 on 26 repositories at pinned commits, before this work (`6f416bac4`) and after it (`24a60165d`).

Limits: at most 10% slower in total, and no repository more than 20% slower. Result: **7.1% in total, 13.7% at most** (BookStack).

Only the function-facts pass changed, so that pass was run at both commits, once each, from an empty cache and with one worker. The machine was
busy and clock times did not repeat, so the pass is compared in processor instructions, which repeat within about 1%. The ratio is
applied to the time the pass took in one whole scan of the old commit. Both counts include starting Python and leave out joining the call graph. That scan ran without network checks and external analyzers,
which makes it shorter, and the percentages here higher, than in a normal scan. A change that costs memory traffic and not
instructions would not show.

| Repository | Before (billion instructions) | After | Pass before (s) | Whole scan before (s) | Scan time added |
| --- | --- | --- | --- | --- | --- |
| asynq | 15.6 | 30.3 | 2.6 | 25.4 | +9.6% |
| BookStack | 125.5 | 272.0 | 21.5 | 182.7 | +13.7% |
| btop | 34.3 | 47.2 | 6.2 | 39.1 | +6.0% |
| bullmq | 110.9 | 245.9 | 17.3 | 153.9 | +13.7% |
| civetweb | 326.8 | 415.1 | 76.9 | 590.0 | +3.5% |
| CleanArchitecture | 4.8 | 6.8 | 0.6 | 12.5 | +2.0% |
| cli | 8.8 | 14.9 | 1.3 | 15.1 | +6.0% |
| flysystem | 11.1 | 17.1 | 1.5 | 16.8 | +4.8% |
| healthchecks | 28.2 | 50.4 | 4.4 | 65.0 | +5.3% |
| HikariCP | 10.0 | 16.0 | 1.6 | 13.6 | +7.1% |
| hyperfine | 6.4 | 11.1 | 0.7 | 9.0 | +5.7% |
| ktlint | 63.3 | 89.7 | 8.6 | 72.8 | +4.9% |
| ktor-samples | 10.6 | 16.8 | 1.3 | 37.4 | +2.0% |
| kue | 6.8 | 14.1 | 0.8 | 8.1 | +10.6% |
| lobsters | 17.1 | 45.9 | 2.8 | 43.5 | +10.8% |
| quartznet | 354.0 | 608.3 | 35.4 | 357.1 | +7.1% |
| resque | 5.2 | 11.9 | 0.5 | 10.8 | +6.0% |
| restinio | 31.6 | 50.8 | 4.0 | 37.0 | +6.6% |
| shiori | 23.2 | 51.3 | 3.2 | 61.8 | +6.3% |
| spring-petclinic-rest | 6.9 | 8.9 | 0.8 | 9.6 | +2.4% |
| SwiftLint | 41.4 | 63.9 | 7.1 | 71.7 | +5.4% |
| SwiftPackageIndex-Server | 42.1 | 70.5 | 6.9 | 65.5 | +7.1% |
| tmux | 75.8 | 108.5 | 11.2 | 63.8 | +7.6% |
| umami | 65.2 | 163.0 | 7.7 | 118.3 | +9.8% |
| uptime-kuma | 33.4 | 86.6 | 4.1 | 72.4 | +9.0% |
| zero-to-production | 3.4 | 5.6 | 0.1 | 3.8 | +1.7% |
