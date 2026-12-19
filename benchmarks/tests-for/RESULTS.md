# tests-for results

Scored against measured per-test coverage on 7 pinned repositories, 153 source files. Truth comes from
`coverage.py` contexts (Python) and per-test `-coverprofile` runs (Go); neither shares code with the scanner.

Macro averages per repository. `p/r/suite` is precision / recall over the test files that actually executed the
file, and the share of the collected suite the selection costs.

| repo | files | likely | today | calls | likely+calls | today+calls |
|---|---|---|---|---|---|---|
| click 8.1.7 | 14 | 0.77/0.22/7% | 0.69/0.93/85% | 0.86/0.52/34% | 0.92/0.60/36% | 0.69/0.93/85% |
| attrs 24.2.0 | 13 | 0.61/0.47/15% | 0.27/1.00/98% | 0.80/0.74/25% | 0.79/0.83/32% | 0.27/1.00/98% |
| marshmallow 3.22.0 | 10 | 0.89/0.43/29% | 0.54/1.00/101% | 0.77/0.57/34% | 0.88/0.68/45% | 0.54/1.00/101% |
| rich 13.9.4 | 61 | 0.92/0.40/5% | 0.40/1.00/76% | 0.88/0.47/9% | 0.95/0.53/10% | 0.40/1.00/76% |
| chi (Go) | 32 | 0.48/0.87/20% | 0.46/0.92/25% | 0.82/0.67/11% | 0.48/0.88/21% | 0.46/0.92/25% |
| mux (Go) | 4 | 0.42/0.79/129% | 0.43/1.00/183% | 0.52/0.79/112% | 0.41/0.79/133% | 0.43/1.00/183% |
| **httpx 0.27.2 (held out)** | 19 | 0.21/0.11/1% | 0.49/1.00/99% | 0.82/0.53/25% | 0.82/0.53/25% | 0.49/1.00/99% |

Pooled over the 153 files:

| variant | precision | recall | suite |
|---|---|---|---|
| `likely` (today's high-confidence tier) | 0.69 | 0.46 | 13% |
| `today` (today's whole answer) | 0.45 | 0.98 | 75% |
| `calls` (the third signal alone) | **0.83** | 0.56 | **20%** |
| `likely+calls` | 0.80 | 0.65 | 24% |
| `today+calls` | 0.45 | 0.98 | 75% |

### One repair to the ground truth

marshmallow's `collected` list held no file path at all. `truth_python.py` read every `--collect-only -q` line that
contained `::` as a `path::test` row, and that repository's `addopts = "-v --tb=short"` raises pytest's verbosity
enough that `-q` nets out to the normal collect listing, which names no paths at all; the only lines carrying `::`
were eleven parametrized ids built from IPv6 addresses
(`<Function test_url_absolute_valid[http://[2001:db8::1]]`). The suite denominator for that repository was therefore
eleven ids, not files. `collected_files` now runs `--collect-only -qq`, which prints one `path::test` line per
collected item whatever `addopts` says, and keeps a line only when the part before `::` is a `.py` file;
marshmallow's file list is 12 test files. Only that denominator was rebuilt. The measured `truth` map - which test
file executed which line - is the one produced for this pin, and no test was re-run for it.

## What the numbers say

- **The call path is the most precise signal on its own**: 0.83 precision at 20% of the suite, against 0.69 at 13%
  for the high-confidence tier. Added to that tier it lifts recall from 0.46 to 0.65 while the selection stays at
  a quarter of the suite.
- **Where the high-confidence tier is weak, the call path supplies most of the recall**: click 0.22 to 0.60,
  httpx 0.11 to 0.53, attrs 0.47 to 0.83. Where that tier is already strong (rich 0.40 to 0.53, chi 0.87 to 0.88)
  the gain is small, which is the honest shape of a third signal rather than a replacement.
- **The path rule decides how expensive `today` looks.** `today` used to select more than 100% of the collected
  suite in five of seven repositories because `conftest.py`, helper modules under `tests/` and a `test_`-prefixed Go
  file counted as test files under a rule that treated any `tests/` directory as a test directory. The rule now asks
  whether the file is one the runner collects (#1625): pooled, `today` falls from 85% to 75% of the suite and its
  precision rises from 0.41 to 0.45 with recall unchanged at 0.98. Every selection that lost a file lost only a file
  no runner collects (`tests/conftest.py`, `tests/typing/*.py` in click, `test_helpers.go` in mux).
- **Two rows still exceed 100%, and neither is the selection's fault.**
  - mux (183%): the Go truth runs one `go test -run <name>` per `Test*` function, so `bench_test.go` and the five
    `example_*_test.go` files are collected by `go test` but never executed by the truth and never enter its
    denominator. The selection lists all 11 `_test.go` files in the package; the truth can only see 6.
  - marshmallow (`src/marshmallow/exceptions.py`, 108%): the extra file is
    `tests/mypy_test_cases/test_validation_error.py`, a name pytest would collect and this repository lists
    `tests/mypy_test_cases` in `norecursedirs`. A path rule cannot see a `norecursedirs` entry; the alternative is
    teaching the scanner to read pytest configuration, which is a different change.
  Both are honest limits of the ground truth as pinned, not of the path rule, and both are visible in one row each.
- **The gain depends on the language's test layout, not on the extractor.** Python repositories gain 0.13 to 0.42 of
  recall. Go repositories gain almost nothing (chi +0.01, mux 0.00) because a Go test in the same package imports
  the package it tests, so the direct-import signal already answers. The fallback the issue asks for is
  load-bearing: `src/click/_textwrap.py` has 8 true test files and no resolved call edge into it, and only the
  static signals find them.
- **Depth 2 is the right default.** On click, depth 3 and depth 4 selected the same files (recall 0.52 to 0.53,
  suite 34% to 35%), so the extra hops cost precision for nothing.

## Held out

`httpx 0.27.2` was scored once with the feature frozen and its per-file rows suppressed (`score.py --held-out`);
its misses were not read while the signal was written. It reproduced the shape the dev repositories showed:
precision 0.82 at 25% of the suite, recall 0.53, and a high-confidence tier that on its own finds almost nothing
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

60 commits across the six development repositories (the 10 newest per repository that changed both a source and a
test file):

| repo | commits | changed tests included | changed sources answered | selected / known tests | median |
|---|---|---|---|---|---|
| click 8.1.7 | 10 | 13/13 | 15/16 | 92% | 90% |
| attrs 24.2.0 | 10 | 19/19 | 19/19 | 91% | 92% |
| marshmallow 3.22.0 | 10 | 21/21 | 27/38 | 87% | 92% |
| rich 13.9.4 | 10 | 12/12 | 13/13 | 86% | 85% |
| chi (Go) | 10 | 14/14 | 16/16 | 23% | 17% |
| mux (Go) | 10 | 12/12 | 15/15 | 100% | 100% |
| **pooled** | **60** | **91/91** | **105/117** | **76%** | **92%** |

- **The changed-test number is weak by construction.** A test file the commit touched is in the answer through the
  `changed-test` signal, so 91/91 says the plumbing works, not that the signal is good. It is also smaller than it
  was (103/104) for the right reason: a changed `conftest.py` or helper is no longer counted as a changed test file,
  and a YAML fixture for the mypy plugin at attrs `f5683b85` is now neither a test nor a source file.
- **The number that can fail is the changed sources.** 105 of 117 changed source files got at least one selected
  test, and 56 of 60 commits answer every changed source file they touched. Nine of the twelve misses are
  marshmallow's `examples/*.py`, `performance/benchmark.py` and `docs/conf.py`; no test in that repository imports
  them at the pin (`grep -rl flask_example tests/` is empty), so the answer is empty because the tests do not exist,
  not because the scan dropped them. The other three are `tests/conftest.py` (click once, marshmallow twice): a
  changed fixture file is a source file that nothing imports, so the answer names nothing for it. It used to name
  `conftest.py` itself, which was not a test either; selecting the tests next to a changed fixture is a separate
  decision, left out of this change.
- **Cost is the weak point.** On the Python repositories the selection is most of the suite (median 85-92%), because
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
0.98, a drop of 0.33, while the suite cost moves the other way, 75% to 24%. `today` reaches 0.98 by answering with
three quarters of the suite, and in one Go repository with more test files than the truth executes. A variant that
answers a quarter of the suite cannot match the recall of one that answers everything, and a recall-only comparison
rewards exactly the selection that says "run everything".

What the numbers do support, stated as the trade it is: at 24% of the suite `likely+calls` recovers 0.65 of the
truth at 0.80 precision, against 0.46 at 0.69 for the high-confidence tier it extends - better on both axes, for 11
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
