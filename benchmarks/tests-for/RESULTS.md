# tests-for results

Scored against measured per-test coverage on 7 pinned repositories, 153 source files. Truth comes from
`coverage.py` contexts (Python) and per-test `-coverprofile` runs (Go); neither shares code with the scanner.

Macro averages per repository. `p/r/suite` is precision / recall over the test files that actually executed the
file, and the share of the collected suite the selection costs.

| repo | files | likely | today | calls | likely+calls | today+calls |
|---|---|---|---|---|---|---|
| click 8.1.7 | 14 | 0.74/0.22/7% | 0.45/0.93/127% | 0.71/0.52/42% | 0.78/0.60/44% | 0.45/0.93/127% |
| attrs 24.2.0 | 13 | 0.59/0.47/18% | 0.22/1.00/120% | 0.77/0.74/26% | 0.76/0.83/36% | 0.22/1.00/120% |
| marshmallow 3.22.0 | 10 | 0.82/0.43/37% | 0.43/1.00/137% | 0.75/0.57/39% | 0.82/0.68/55% | 0.43/1.00/137% |
| rich 13.9.4 | 61 | 0.92/0.40/5% | 0.39/1.00/77% | 0.88/0.47/9% | 0.95/0.53/10% | 0.39/1.00/77% |
| chi (Go) | 32 | 0.48/0.87/20% | 0.46/0.92/25% | 0.82/0.67/11% | 0.48/0.88/21% | 0.46/0.92/25% |
| mux (Go) | 4 | 0.41/0.79/133% | 0.40/1.00/200% | 0.51/0.79/117% | 0.40/0.79/138% | 0.40/1.00/200% |
| **httpx 0.27.2 (held out)** | 19 | 0.21/0.11/1% | 0.47/1.00/102% | 0.81/0.53/26% | 0.81/0.53/26% | 0.47/1.00/102% |

Pooled over the 153 files:

| variant | precision | recall | suite |
|---|---|---|---|
| `likely` (today's high-confidence tier) | 0.68 | 0.46 | 14% |
| `today` (today's whole answer) | 0.41 | 0.98 | 85% |
| `calls` (the third signal alone) | **0.82** | 0.56 | **21%** |
| `likely+calls` | 0.78 | 0.65 | 26% |
| `today+calls` | 0.41 | 0.98 | 85% |

## What the numbers say

- **The call path is the most precise signal on its own**: 0.82 precision at 21% of the suite, against 0.68 at 14%
  for the high-confidence tier. Added to that tier it lifts recall from 0.46 to 0.65 while the selection stays at
  a quarter of the suite.
- **Where the high-confidence tier is weak, the call path supplies most of the recall**: click 0.22 to 0.60,
  httpx 0.11 to 0.53, attrs 0.47 to 0.83. Where that tier is already strong (rich 0.40 to 0.53, chi 0.87 to 0.88)
  the gain is small, which is the honest shape of a third signal rather than a replacement.
- **Today's answer buys its recall with a selection larger than the suite.** In five of seven repositories `today`
  costs more than 100% of the collected test files, because `conftest.py` and helper files under `tests/` count as
  test files under the current path rule and are never collected as tests. Precision, not recall, is the missing
  half.
- **The gain depends on the language's test layout, not on the extractor.** Python repositories gain 0.13 to 0.42 of
  recall. Go repositories gain almost nothing (chi +0.01, mux 0.00) because a Go test in the same package imports
  the package it tests, so the direct-import signal already answers. The fallback the issue asks for is
  load-bearing: `src/click/_textwrap.py` has 8 true test files and no resolved call edge into it, and only the
  static signals find them.
- **Depth 2 is the right default.** On click, depth 3 and depth 4 produced the same selection (recall 0.52 to 0.53,
  suite 42% to 44%), so the extra hops cost precision for nothing.

## Held out

`httpx 0.27.2` was scored once with the feature frozen and its per-file rows suppressed (`score.py --held-out`);
its misses were not read while the signal was written. It reproduced the shape the dev repositories showed:
precision 0.81 at 26% of the suite, recall 0.53, and a high-confidence tier that on its own finds almost nothing
(0.11).

Its suite does not run cleanly here: 1327 tests pass, 10 fail and 93 live-server tests error out with a client
timeout in this environment, so the truth covers 28 of the 31 collected test files. Recall is therefore measured
against a slightly smaller suite than a full CI run would give. The first attempt at this truth hung for over an
hour on those server tests and was killed; the run that produced these numbers used a per-test timeout.

## What this does not measure

- **Test files, not test functions.** The unit of the answer is a test file, so a file with one relevant test out of
  fifty scores the same as a file where all fifty matter.
- **Coverage of a line is not proof the assertion is relevant.** A test that imports the module and calls one
  function still counts for every line it executes.
- **Suites that cannot run in this environment are reported as skipped, never as zero.** `rich` has 10 failing
  tests at its pin and the truth covers the 839 that ran; `httpx` has 10 failures and 93 live-server errors and the
  truth covers the 1327 that ran.
- **The Go truth needs one `go test` per test** (1m44s for chi's 138 tests), so the Go half of the corpus is small
  on purpose.
