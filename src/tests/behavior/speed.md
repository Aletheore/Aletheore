# What mapping behavior costs a scan

Measured on 2026-12-23 on 26 repositories at pinned commits, before this work (`6f416bac4`) and after it (`4d428efcb`, the same code as on this branch before its move to master).

Limits: at most 10% slower in total, and no repository more than 20% slower. Result: **4.1% in total, 10.1% at most** (BookStack).

Only the function-facts pass changed, so that pass was run at both commits, once each, from an empty cache and with one worker. The machine was
busy and clock times did not repeat, so the pass is compared in processor instructions, which repeat within about 1%. The ratio is
applied to the time the pass took in one whole scan of the old commit. That scan ran without network checks and external analyzers,
which makes it shorter, and the percentages here higher, than in a normal scan. A change that costs memory traffic and not
instructions would not show.

| Repository | Before (billion instructions) | After | Pass before (s) | Whole scan before (s) | Scan time added |
| --- | --- | --- | --- | --- | --- |
| asynq | 14.4 | 21.9 | 2.6 | 25.4 | +5.4% |
| BookStack | 130.6 | 242.6 | 21.5 | 182.7 | +10.1% |
| btop | 32.0 | 36.7 | 6.2 | 39.1 | +2.3% |
| bullmq | 115.5 | 182.3 | 17.3 | 153.9 | +6.5% |
| civetweb | 326.2 | 362.9 | 76.9 | 590.0 | +1.5% |
| CleanArchitecture | 2.9 | 3.7 | 0.6 | 12.5 | +1.2% |
| cli | 7.1 | 9.6 | 1.3 | 15.1 | +3.0% |
| flysystem | 9.7 | 11.2 | 1.5 | 16.8 | +1.4% |
| healthchecks | 27.7 | 34.4 | 4.4 | 65.0 | +1.6% |
| HikariCP | 8.8 | 9.4 | 1.6 | 13.6 | +0.8% |
| hyperfine | 4.7 | 7.7 | 0.7 | 9.0 | +5.0% |
| ktlint | 63.5 | 78.7 | 8.6 | 72.8 | +2.8% |
| ktor-samples | 8.9 | 12.4 | 1.3 | 37.4 | +1.4% |
| kue | 5.2 | 8.8 | 0.8 | 8.1 | +7.0% |
| lobsters | 15.8 | 37.9 | 2.8 | 43.5 | +9.1% |
| quartznet | 366.9 | 508.9 | 35.4 | 357.1 | +3.8% |
| resque | 3.5 | 8.3 | 0.5 | 10.8 | +7.1% |
| restinio | 30.1 | 39.5 | 4.0 | 37.0 | +3.4% |
| shiori | 22.4 | 40.5 | 3.2 | 61.8 | +4.2% |
| spring-petclinic-rest | 5.4 | 5.8 | 0.8 | 9.6 | +0.5% |
| SwiftLint | 41.3 | 55.2 | 7.1 | 71.7 | +3.3% |
| SwiftPackageIndex-Server | 42.5 | 61.5 | 6.9 | 65.5 | +4.7% |
| tmux | 72.6 | 87.4 | 11.2 | 63.8 | +3.6% |
| umami | 66.4 | 145.7 | 7.7 | 118.3 | +7.8% |
| uptime-kuma | 33.2 | 64.1 | 4.1 | 72.4 | +5.3% |
| zero-to-production | 1.5 | 2.2 | 0.1 | 3.8 | +1.8% |
