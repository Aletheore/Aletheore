# Runtime-error benchmark

`aletheore runtime-error` and the `aletheore_runtime_error` MCP tool turn a pasted stack trace into the
repository functions it names. This benchmark checks that against real crashes.

## Method

- 62 tiny programs, each with a deliberate crash on a line marked `CRASH` (and `CRASH_ROOT` for the root cause of a
  chained exception). Languages: Python, Node, Java, Go, Ruby, PHP. Each is built and run for real; the trace is the program's
  actual stderr (stdout too for pytest and `go test`). Ground truth comes from the marker comments, not from the parser.
- Each program's directory is scanned with `aletheore scan`, then the trace is resolved with the real code path.
- Every trace is scored in five forms: as captured, with the paths of a Linux CI box, with Windows paths, with a
  timestamp prefix on every line (as in `kubectl logs` or Heroku), and JSON-escaped on one line (as in a log field).
- Pass = the innermost frame that resolves into the repo is the marked line, in the marked file, in the marked function.
  `confident-wrong` = it resolved with `exact` or `inferred` confidence to the wrong place.

Run it: `python benchmarks/runtime-error/bench.py [--round dev|heldout|lang2|all] [--drift]`

## Results

| Run | Scored | Crash site correct | Confident-wrong |
|---|---|---|---|
| Dev round, parser as first written | 87 traces (29 scenarios x 3 path forms) | 63 (72%) | 9 |
| Held-out round, first pass, clean traces | 69 (23 scenarios x 3 path forms) | 66 (96%) | 3 |
| Held-out round, first pass, log-prefixed and JSON-escaped | 46 | 0 | 0 |
| After fixes, everything | 260 (52 scenarios x 5 forms) | 260 (100%) | 0 |
| Final, with Ruby and PHP | 310 (62 scenarios x 5 forms) | 310 (100%) | 0 |

The held-out round was written after the dev round's fixes and scored once, before any further change. The 96% and
the 0 are the honest generalisation numbers. The final 100% is a fit: every defect found was fixed and re-scored on the
same scenarios, so it shows the defects are gone, not that new traces will be perfect.

Final root-cause check (chained exceptions, 8 scenarios x 5 forms): 40 of 40 found. Library frames flagged as app code: 0 of 175.

## Ruby and PHP, and a trace from older code (added later)

**Ruby and PHP.** Both were unsupported (0 of 10). The traces were captured from real `ruby 4.0` and `php 8.5` crashes, then the
parsers were written, so the 50 of 50 (10 scenarios x 5 forms) is a fit, not a held-out number. One defect surfaced: Ruby traces with
Windows paths half-parsed and resolved to the wrong frame.

**Code drift.** A line number points at whatever is there now. If the code changed after the crash, the old tool named the wrong
function without a warning. The `--drift` variants run each program, then edit the crashing file, rescan, and resolve the old trace.
Each cell is `right / warned / silent-wrong` out of 54 programs (46 for the old resolver, which predates Ruby and PHP):

| Change made after the crash | Old resolver | Now, no commit given | Now, `--commit` given |
|---|---|---|---|
| 3 lines inserted at the top of the file | 8 / 0 / 36 | 53 / 0 / 1 | 53 / 1 / 0 |
| 1 line inserted inside the crashing function | not measured | 54 / 0 / 0 | 54 / 0 / 0 |
| The crashing function renamed | not measured | 35 / 19 / 0 | 35 / 19 / 0 |

Reading it:
- The old resolver was silently wrong in 78% of the shifted cases. Three signals now catch it: the function name the trace printed,
  the source line the trace printed (Python, Ruby, pytest, the first frame of an uncaught Node error), and file modification after the
  scan. `--commit` adds a fourth: files that differ from the named commit are downgraded.
- The one silent miss is an anonymous PHP closure: the trace carries no name and no source line to compare.
- After an edit inside the function the function is still right in 54 of 54, but the line number still points at the crash statement
  in only 31 of 54. The 23 others (Java, Go, PHP and most Node) show the old line number with no warning unless `--commit` is given.
  `--commit` adds a note to those frames, but the benchmark does not score the note.
- A rename is the clearest case for the name check: 19 of 54 were warned, and none silently named a stale function.
- These signals were tuned against these same programs, and only three kinds of change were tried. A function moved to another file,
  deleted, or a whole file rewritten were not.

## What the benchmark found and what was changed

Dev round: Go frames with several arguments were dropped; Java's `Exception in thread "main"` line lost the exception
type; Windows Node traces reported the type as `C`; Python exception groups and Node ESM (`file://`) traces were not
parsed at all; Python stdlib and Homebrew-Go frames were flagged as app code; JS class methods resolved with no symbol.
A SyntaxError scenario and the pytest scenarios were benchmark mistakes (wrong marker line, stdout not captured).

Held-out round: stack overflow in Go resolved the right function but my ground truth named the wrong line (Go reports
the function's declaration line); the exception type was read from a `runtime:` preamble; neither log-prefixed nor
JSON-escaped input was handled; a chained exception's frames from two tracebacks were interleaved into one list
(found afterwards by running the CLI, not by a metric). Now the final exception is the trace and earlier ones are `causes`.

## Not covered (do not read the 100% as more than it is)

- Rust, C#, Kotlin and Scala crashes are not parsed or tested. PHP's Laravel and Symfony log formats were not tested, only the
  interpreter's own uncaught-exception report.
- The programs are small and written by one person on one machine (macOS arm64; Python 3.12, Node 24, JDK 25, Go 1.25).
  Not run on Windows or Linux, and no Python before 3.11.
- Not tested against big frameworks (Django, Spring, Express) or minified or source-mapped JavaScript, where frames
  point at generated code.
- Without `--commit`, a trace from older code than the scan is caught only where the trace carries a second signal (see above).
- Only the formats in the scenarios are verified. Other log prefixes are stripped only for the shapes in `_LOG_PREFIX`.

## Comparison with Repowise 0.64.0 (production-errors placement)

`compare_repowise.py` gives both tools the same real stderr from the same 52 programs, on the same commit, in two path
forms (as captured, and as from a Linux CI box). Repowise gets its own supported input: an `errors-export` document with
the stack text, the exception type from the ground truth, the commit SHA as the release (its rule for placing frames),
and `--runtime-root` for the path mapping. It ran with a sandboxed HOME, no model and no key. A tool that abstains is
scored `no-answer`, not wrong.

| | Correct | Wrong | No answer |
|---|---|---|---|
| aletheore runtime-error (104 traces) | 104 | 0 | 0 |
| Repowise (104 traces) | 72 | 0 | 32 |

By language, Repowise correct / no-answer: Java 20/0 (tie), Python 28/8, Node 20/6, Go 4/18.

What Repowise declined, and why it reported:
- Go, 18 of 22: `capture_site`. Its Go parser expects the runtime's `panic` frame in the stack, as OpenTelemetry records it; a raw
  `go run` panic does not print one. A different input contract, not a defect, but a pasted Go panic gets no answer.
- Python, 8: exception groups, a SyntaxError, and pytest's report format (`no_app_frame`). pytest output is not what an error tracker holds.
- Node, 6: a timer callback and a path with a space (`no_span`), and a getter (`second_signal_mismatch`).

Read it with these in mind:
- The scenarios were written for this tool and its parser was fitted to them; Repowise was not tuned at all. This is not an unbiased win.
- It measures one job: paste a raw crash trace, find the function. Repowise's job is different: error groups from a tracker, with
  counts and users, pinned to the deployed commit, with the tests that cover the function. None of that was tested.
- Repowise is stricter on purpose: it places nothing unless the release is a commit it can read, and unless a second signal agrees.
  aletheore does not compare the trace's code version with the scan, so a trace from older code can resolve to the wrong function.
  This benchmark cannot show that cost; Repowise's refusals are partly the price of avoiding it.
- Timing: aletheore resolves in under a millisecond after a scan; Repowise's ingest took a median of 1.3 s per trace, after a one-off 6.8 s index of each tiny repo.
- Graphify was not compared: its open-source version has no stack-trace feature (its Sentry connector is in the hosted product).
