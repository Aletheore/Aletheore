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

## `--since` on real history

The issue asks for a second, weaker check: on at least 50 commits that changed both source and tests, does the answer
for `--since` include the tests that changed with them? `since_check.py` reads each commit in a detached worktree,
scans it, and runs `tests-for --since <commit>^`, so the diff is that commit's own change set and the scan sees the
tree as it was at the commit.

59 commits across the six development repositories (up to 10 per repository, the newest ones that changed both a
source and a test file; marshmallow has 9 that qualify):

| repo | commits | changed tests included | changed sources answered | selected / known tests | median |
|---|---|---|---|---|---|
| click 8.1.7 | 10 | 20/20 | 15/15 | 93% | 90% |
| attrs 24.2.0 | 10 | 20/21 | 18/18 | 88% | 88% |
| marshmallow 3.22.0 | 9 | 24/24 | 24/33 | 82% | 88% |
| rich 13.9.4 | 10 | 12/12 | 13/13 | 82% | 82% |
| chi (Go) | 10 | 14/14 | 16/16 | 23% | 17% |
| mux (Go) | 10 | 12/12 | 15/15 | 100% | 100% |
| **pooled** | **59** | **102/103** | **101/110** | **75%** | **88%** |

- **The changed-test number is weak by construction.** A test file the commit touched is in the answer through the
  `changed-test` signal, so 102/103 says the plumbing works, not that the signal is good. The one exception is
  `tests/test_mypy.yml` at attrs `f5683b85`, a YAML fixture for the mypy plugin that no path rule calls a test file.
- **The number that can fail is the changed sources.** 101 of 110 changed source files got at least one selected
  test, and 56 of 59 commits answer every changed source file they touched. All nine misses are marshmallow's
  `examples/*.py`, `performance/benchmark.py` and `docs/conf.py`; no test in that repository imports them at the pin
  (`grep -rl flask_example tests/` is empty), so the answer is empty because the tests do not exist, not because the
  scan dropped them.
- **Cost is the weak point.** On the Python repositories the selection is most of the suite (median 82-90%), because
  a change to a central module pulls in every test file that imports the package - the same transitive-import
  behaviour the coverage benchmark measures as `today`. Go is the opposite: chi answers most commits with 2 of 33
  test files.
- **What is not measured here: failures.** The suites are not run per commit - the check is static, one scan per
  worktree - so "the tests that failed with the change" is not in this table. That gap is what makes this ground
  truth weaker than the coverage benchmark, as the issue asks to state.

## Required outcome

The issue's acceptance line reads: *combined recall higher than today's at a suite fraction no more than 10
percentage points higher; if it does not hold, record that.*

**It does not hold on this corpus, and the way it fails is the point.** Recall: `likely+calls` 0.65 against `today`
0.98, a drop of 0.33, while the suite cost moves the other way, 85% to 26%. `today` reaches 0.98 by selecting more
than the suite itself - over 100% in five of seven repositories, because `conftest.py` and helper modules under
`tests/` match the path rule and are never collected as tests. A variant that answers a quarter of the suite cannot
match the recall of one that answers everything, and a recall-only comparison rewards exactly the selection that
says "run everything".

What the numbers do support, stated as the trade it is: at 26% of the suite `likely+calls` recovers 0.65 of the
truth at 0.78 precision, against 0.46 at 0.68 for the high-confidence tier it extends - better on both axes, for 12
percentage points more selection. Against today's whole-suite answer it trades recall for a selection a third the
size, and the `--since` check above shows what that trade looks like on real commits: the tests that changed with
the commit are found, and on Go the selection stays small.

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
