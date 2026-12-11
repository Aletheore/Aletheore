# Runtime-error benchmark

`aletheore runtime-error` and the `aletheore_runtime_error` MCP tool turn a pasted stack trace into the
repository functions it names. This benchmark checks that against real crashes.

## Method

- 52 tiny programs, each with a deliberate crash on a line marked `CRASH` (and `CRASH_ROOT` for the root cause of a
  chained exception). Languages: Python, Node, Java, Go. Each is built and run for real; the trace is the program's
  actual stderr (stdout too for pytest and `go test`). Ground truth comes from the marker comments, not from the parser.
- Each program's directory is scanned with `aletheore scan`, then the trace is resolved with the real code path.
- Every trace is scored in five forms: as captured, with the paths of a Linux CI box, with Windows paths, with a
  timestamp prefix on every line (as in `kubectl logs` or Heroku), and JSON-escaped on one line (as in a log field).
- Pass = the innermost frame that resolves into the repo is the marked line, in the marked file, in the marked function.
  `confident-wrong` = it resolved with `exact` or `inferred` confidence to the wrong place.

Run it: `python benchmarks/runtime-error/bench.py [--round dev|heldout|all]`

## Results

| Run | Scored | Crash site correct | Confident-wrong |
|---|---|---|---|
| Dev round, parser as first written | 87 traces (29 scenarios x 3 path forms) | 63 (72%) | 9 |
| Held-out round, first pass, clean traces | 69 (23 scenarios x 3 path forms) | 66 (96%) | 3 |
| Held-out round, first pass, log-prefixed and JSON-escaped | 46 | 0 | 0 |
| After fixes, everything | 260 (52 scenarios x 5 forms) | 260 (100%) | 0 |

The held-out round was written after the dev round's fixes and scored once, before any further change. The 96% and
the 0 are the honest generalisation numbers. The final 100% is a fit: every defect found was fixed and re-scored on the
same scenarios, so it shows the defects are gone, not that new traces will be perfect.

Final root-cause check (chained exceptions, 6 scenarios x 5 forms): 30 of 30 found. Library frames flagged as app code: 0 of 175.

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

- Ruby and PHP crashes are not parsed (0 of 10). Rust, C#, Kotlin and Scala were not tested.
- The programs are small and written by one person on one machine (macOS arm64; Python 3.12, Node 24, JDK 25, Go 1.25).
  Not run on Windows or Linux, and no Python before 3.11.
- Not tested against big frameworks (Django, Spring, Express) or minified or source-mapped JavaScript, where frames
  point at generated code.
- A trace from a different version of the code than the one scanned can resolve to the wrong function; the line and
  the scan's age are not compared.
- Only the formats in the scenarios are verified. Other log prefixes are stripped only for the shapes in `_LOG_PREFIX`.
