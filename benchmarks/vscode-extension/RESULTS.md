# VS Code extension benchmark

What this measures: the extension's own transport code (`vscode/out/src/mcp.js`,
`vscode/out/src/cli.js`), not a reimplementation. Every number below comes from
`bench.mjs`, which spawns `aletheore mcp <repo>` exactly as the extension does,
calls the same tools, and compares each MCP answer against the CLI's answer for
the same query.

## Environment

| | |
| --- | --- |
| Machine | Apple M1, 16 GB, macOS 27.2.1 |
| Node | 26.14.0 (extension host is Node 20/22; the client is bundled to CJS) |
| npm | 11.21.3 |
| Aletheore | The project checkout at `95d57f1c`, installed editable into `.venv`. Its `--version` says `0.15.0`: that is the install's recorded metadata, not the code that ran. |
| Extension commit | `95d57f1c` + this branch's benchmark commits |

## Repositories

Cloned shallow at the pinned tag, then `aletheore scan` once, then the
benchmark. LOC counts Python files as `git ls-files '*.py' | xargs wc -l`.
"Indexed" is the number of files the scan's clusters list.

| Repository | Pin | Python LOC | Indexed files |
| --- | --- | --- | --- |
| `pallets/itsdangerous` | `2.2.0` → `096c8d4` | 1,736 | 9 |
| `psf/requests` | `v2.32.3` → `0e322af` | 11,209 | 21 |
| `encode/httpx` | `0.28.1` → `26d48e0` | 17,751 | 23 |
| `pallets/flask` | `3.1.0` → `ab81496` | 17,868 | 35 |
| `django/django` | `5.1` → `373cb30` | 473,187 | 963 |

The first three are the calibration set: they are what the harness and the
budgets were built against. `requests` and `flask` are held out — scored once,
after the harness was final, and not used to relax any budget.

## Method

- **Cold**: a fresh server process, MCP handshake, and the first
  `aletheore_imported_by` call, five trials per repository.
- **Warm**: one long-lived server; 40 sampled files for `dependents` and
  `secrets`, up to 20 `file:symbol` pairs for `calls`, 20 CLI invocations for
  `tests-for`. `static-analysis` is repo-wide, so it runs once.
- **Correctness**: for every sampled query, the MCP answer is compared with the
  CLI's answer for the same query (`query imported-by`, `query calls`,
  `query secrets`). `identical` is exact set equality; `capped` means the server
  said it had more edges than it returned (not an equality failure);
  `subset violations` would mean the MCP answer named something the CLI does not.
- **Labels** (`--labels`): an answer key written from the repository's own
  syntax (`labels/generate.py`, Python `ast`), never from the output it
  measures. Where a label exists, the MCP answer is compared with it directly —
  the CLI is a second implementation, not ground truth.
- **Shared failures**: a query where both transports fail is counted on its own
  line, not as "identical". Two implementations agreeing on nothing is a
  measurement, not a pass.
- **Activation** (`activation.mjs`): bundle load and `activate()` in plain Node
  with a minimal `vscode` stub, plus the heap the process holds afterwards. A
  stand-in for the extension host, not the host itself.
- **Activation, real host** (`host/run.mjs`): VS Code is launched through
  `@vscode/test-electron` and `activate()` is called from inside the extension
  host. The manifest loaded by the host has `activationEvents: []`, so the call
  is a real cold activation instead of a promise that is already resolved.
  Records activation time and the host process's own heap and RSS.
- **Gate** (`gate.mjs`): three runs, the median p50 of each feature, and the
  absolute floor below which a rise is ignored. Details in "The CI gate".

## Query counts

How many queries each recorded run actually made, straight from the JSON in
`results/`:

| Repository | dependents | calls | secrets | static-analysis | tests-for |
| --- | ---: | ---: | ---: | ---: | ---: |
| itsdangerous | 9 | 8 | 9 | 1 | 9 |
| requests | 21 | 16 | 21 | 1 | 20 |
| httpx | 23 | 18 | 23 | 1 | 20 |
| flask | 35 | 15 | 35 | 1 | 20 |
| django | 40 | 9 | 40 | 1 | 20 |

The counts follow the sample, not the repository: a large repository is
sampled, a small one is covered whole.

## Latency, milliseconds (p50 / p95)

| Repository | Cold | Dependents | Calls | Secrets | Tests-for |
| --- | --- | --- | --- | --- | --- |
| itsdangerous (1.7k LOC) | 637 / 760 | 1.6 / 5.0 | 2.6 / 4.9 | 1.3 / 1.8 | 420 / 429 |
| requests (11k, held out) | 800 / 865 | 1.7 / 6.8 | 3.3 / 9.7 | 1.4 / 6.6 | 439 / 482 |
| httpx (18k) | 1539 / 1960 | 1.4 / 8.0 | 5.2 / 48.3 | 1.2 / 1.9 | 474 / 623 |
| flask (18k, held out) | 654 / 842 | 1.4 / 6.2 | 4.1 / 10.6 | 1.3 / 2.0 | 468 / 929 |
| django (473k) | 890 / 946 | 1.8 / 3.8 | 144 / 377 | 1.4 / 2.7 | 580 / 1426 |

Reading it:

- Warm `dependents` and `secrets` are answered from the scan in **1–2 ms**;
  clicking the command is dominated by the editor, not by Aletheore.
- `calls` is computed on demand, so it grows with the number of call sites
  (144 ms p50 on Django's most-called constructor).
- `tests-for` is **420–580 ms p50, and that is process start**, not analysis:
  the extension runs `aletheore tests-for --json` as a subprocess. An MCP tool
  for `tests-for` would remove that cost; until then, it is the price of the
  feature and is stated in the extension's README.
- Cold start is 0.6–1.9 s, mostly Python import time. Nothing runs it on
  activation: the first command pays it, once per repository.

## Correctness

| Repository | Dependents | Calls | Secrets |
| --- | --- | --- | --- |
| itsdangerous | 9/9 identical | 8/8 identical | 9/9 identical |
| requests | 21/21 | 16/16 | 21/21 |
| httpx | 23/23 | 17/18 identical, 1 capped | 23/23 |
| flask | 35/35 | 15/15 | 35/35 |
| django | 40/40 | 8/9 identical, 1 capped | 40/40 |

No subset violations anywhere: in every comparison the MCP answer was a subset
of the CLI's, and where they differ the difference is visible below rather than
silent.

## Labelled set: itsdangerous

`labels/itsdangerous.json` holds the queries and their expected answers for
`pallets/itsdangerous` at `096c8d4`, generated from the checkout's own syntax:
15 `dependents` queries (every file in the repository, with the files that
import it directly, relative imports resolved) and 100 `calls` queries (every
function and public method the files define). It is produced by
`labels/generate.py`, which imports nothing from Aletheore and does not need a
scan, so the answer key cannot be tuned to the answers.

Run with `--labels`, the benchmark also scores the MCP answer against that key.
The run this section reports is `results/itsdangerous-labelled.json`:

| Query set | Checked | Label mismatches | CLI mismatches | Subset violations |
| --- | ---: | ---: | ---: | ---: |
| dependents (15) | 15 | 0 | 0 | 0 |

The `calls` entries in the label file are query selectors, not answers: the
expected edge lists are the CLI's, and claiming a hand-written edge list would
be a stronger claim than this benchmark can support.

A deliberately wrong label (one expectation dropped) fails that run's label
count, and a baseline lowered below the measured p50 fails with
`REGRESSION: ...` and exit 1 — both were checked while building this.

## Shared failures

None in the recorded runs: no query failed on both sides, so no "agreement" in
the tables above is two implementations failing together. The counter is part
of every new run (`sharedFailures` per feature, `failed` for queries that
raised); the per-repository JSON in `results/` predates it and does not carry
the field.

## Two behaviours the benchmark surfaced

Both are reported here, not worked around:

1. **`aletheore_calls` caps an edge list at 50 and can still say
   `truncated: false`.** On `django/contrib/admin/sites.py:__init__` the payload
   has `total_callers: 71`, 50 listed edges, and `truncated: false`. The
   extension therefore trusts the counts, not the flag: the header reads
   `callers of … (showing 50 of 71)`. The two `capped` rows above are this case.
2. **`query imported-by` and `query dependents` are different questions.** The
   MCP tool `aletheore_imported_by` returns direct importers; `query
   imported-by` does too; `aletheore dependents` (CLI) returns the transitive
   closure. The benchmark compares against `query imported-by`, because that is
   the same question. An earlier run against `dependents` produced a 3/40
   "mismatch" that was only the transitive superset — worth knowing before
   reading any other comparison.

## Resources

| Repository | MCP server RSS | Scan directory |
| --- | --- | --- |
| itsdangerous | 110 MB | 0.4 MB |
| requests | 45 MB | 1.4 MB |
| httpx | 112 MB | 2.2 MB |
| flask | 39 MB | 2.9 MB |
| django | 35 MB | 67 MB |

RSS is sampled from the server process after the warm loop; it reflects the
graph pages touched during the sampled queries, which is why it varies with the
sample rather than with repository size alone. The scan directory is what a
repository pays once: 67 MB for a 473k-line checkout.

## Activation and memory

`activation.mjs` loads the compiled bundle in plain Node with a `vscode` stub
and calls `activate()`; it is the extension's own startup cost, not the
extension host's. Five runs on the development machine (Apple M1, Node 26):

| Measurement | p50 | max |
| --- | ---: | ---: |
| Bundle load | 0.39 ms | 2.79 ms |
| `activate()` | 0.01 ms | 0.12 ms |
| Heap after activate | +160 KB | +655 KB |

Eleven disposables are registered (commands, listeners, the output channel, the
diagnostics collection). Nothing in `activate()` runs Python: the first command
pays the server start, which is the cold number above. The benchmark job records
its own numbers on Node 22 (linux-x64: bundle load 1.12 ms, `activate()` 0.01 ms,
heap +192 KB p50) and uploads them with the benchmark JSON as the
`vscode-extension-benchmark` artifact, because a laptop figure is not a runner
figure.

### The real extension host

`host/run.mjs` launches VS Code through `@vscode/test-electron` and calls
`activate()` from inside the extension host. The manifest the host loads has
`activationEvents: []` (with `onStartupFinished` the host would activate the
extension before the suite starts and `activate()` would return an already
resolved promise), so `alreadyActiveAtStart` is `false` and the call is the real
cold activation (the harness fails if it ever is `true`). Five launches on the
development machine (Apple M1, VS Code 1.150.0, Electron 43.8.13 / Node 24.22.3,
darwin-arm64), the run recorded in `results/host.json`:

| Measurement | p50 | max |
| --- | ---: | ---: |
| `activate()` (bundle load plus the extension's own startup) | 137.4 ms | 252.1 ms |
| Extension host heap, after activation | 47.8 MB | 49.6 MB |
| Extension host heap, before → after | 36.6 → 47.8 MB (+10.6 MB) | +12.9 MB |
| Extension host RSS, after activation | 176.1 MB | 179.5 MB |
| Host boot to the test suite | 700 ms | 1047 ms |

Two things the table does not say by itself:

- The heap and RSS are the **whole extension host**, not the extension's share:
  the host loads 96 extensions (its built-ins) before the suite runs. The stub's
  +160 KB is the extension's own delta in a warm Node process; this is the
  process the user actually pays for, and the two answer different questions.
  The heap delta is an upper bound rather than a clean attribution: the host
  keeps working between the two samples, so treat "RSS after activation" as the
  stable figure and the delta as what the host grew by while activating.
- The test suite runs the harness's argument parsing (`run.test.mjs`), so a
  `--runs 0`, a NaN, a flag that swallowed the next flag, an unknown flag
  (`--run 5`) or the `--runs=5` form fails in CI instead of writing a file that
  reads like a measurement.
- `activate()` is 137 ms here and 0.01 ms in the stub because the host also loads
  the bundle and runs its activation machinery. The number is also host-startup
  noise: two sessions of five runs gave 86.8 ms and 137.4 ms p50 for the same
  code. The stub stays the repeatable budget number; the host is the honest one,
  and the CI job records the runner class's own figure.

The `extension-host` CI job runs the same harness across `ubuntu-latest`
(under `xvfb-run`), `macos-latest`, and `windows-latest` with the VS Code build
pinned to `1.150.0` (the download is cached, so the pin is cheap), and uploads
`results/host-ci.json`, so each runner class has its own numbers instead of
lending the laptop's. It then compares them with a baseline recorded on that
runner class: see "The extension-host gate".

## Budgets

`budgets.json` holds the ceilings, set once from the measurements above and
checked on every subsequent run:

```sh
node benchmarks/vscode-extension/bench.mjs \
  --repo ~/bench-repos/django --label django \
  --check benchmarks/vscode-extension/budgets.json \
  --out benchmarks/vscode-extension/results/django.json
```

A run that exceeds a ceiling prints `BUDGET: <name> <value> > <ceiling>` and
exits 1, so a regression is a red run instead of a judgement call. The
held-out repositories (`requests`, `flask`) passed the fixed budgets on their
first check.

## The CI gate

The `benchmark` job runs `gate.mjs`, which repeats the benchmark three times and
compares the **median** of the three p50s with the committed baseline. A run is
red only when both of these are true:

- the median p50 is more than 20% above the baseline (`--max-regression 0.2`), and
- the rise is larger than the absolute floor, 1.5 ms (`--floor-ms 1.5`).

The floor exists because the smallest warm queries are answered in 2-4 ms: 20%
of 2.4 ms is 0.48 ms, below the shared runner's own jitter, so without a floor
the job reddens for reasons that have nothing to do with the diff. The median is
the other half of the same argument: one noisy run out of three no longer
decides the job. A feature that stops appearing in the runs, or one the baseline
has no entry for, is a **failure** rather than a skip: a benchmark that silently
measures nothing, and a feature the gate quietly stops watching, are the two
ways a green run could mean nothing. Both were recorded while building this,
against the same gate the job runs:

| Case | Baseline | Measured | Result |
| --- | ---: | ---: | --- |
| rise under the floor (`secrets`) | 0.85 ms | 1.1 ms (+29%) | pass — `+0.25ms over the baseline is above 20% but under the 1.5ms floor` |
| deliberate 2x slowdown (`tests-for`) | 150 ms | 358.9 ms (+139%) | exit 1 — `REGRESSION: testsFor p50 358.9ms > 180ms (+139% over 150ms, +208.9ms over the 1.5ms floor)` |

The same two cases are unit-tested with the committed CI numbers, and the job
runs those tests before the gate: `secrets` 2.4 ms -> 2.9 ms passes (the rise is
0.5 ms, under the floor), 2.4 ms -> 4.9 ms fails (a doubling, 2.5 ms over).
`node --test benchmarks/vscode-extension/gate.test.mjs` is the command; eight
other cases cover one noisy run in three, a slow metric inside 20%, a missing
baseline entry and the kebab-case flags.

The baseline is recorded on the same runner class, not on a laptop: an absolute
ceiling that a slower GitHub runner trips on its own is noise, not a
regression. `results/itsdangerous-ci-baseline.json` was recorded on the runner
class it gates — linux-x64, Node 22: cold 1235 ms, dependents 2.8 ms, calls
3.6 ms, secrets 2.4 ms, tests-for 644 ms p50. A new runner class records its own
baseline with `gate.mjs --write-baseline`, which runs the benchmark three times
and writes the **median** p50 of each feature: one noisy run must not set the
number every later run is compared with.

The job uploads `results/itsdangerous-ci-gate.json` (every feature, its three
runs, the median, the limit and the verdict) and the three raw runs under
`results/gate-runs/`, so a red run can be read without re-running it.

### The extension-host gate

The `extension-host` job runs `host/gate.mjs` on the measurement it has just
taken. `host/run.mjs` launches VS Code five times and writes the median of each
number; the gate compares two of those medians with
`results/host-ci-baseline.json`. A run is red when either is true:

- `activate()` is above twice the baseline **and** more than 150 ms over it, or
- the extension host's RSS is more than 20% above the baseline.

The limits come from what the runner does with unchanged code. Seven jobs on
`ubuntu-latest` (linux-x64, VS Code 1.150.0), five launches each:

| Run | `activate()` p50 | `activate()`, single launches | Host RSS p50 | Host RSS, largest launch | In the baseline |
| --- | ---: | ---: | ---: | ---: | --- |
| 48985976374 | 84.3 ms | 63.68 to 306.27 ms | 192.93 MB | 219.47 MB | |
| 48986614721 | 96.26 ms | 48.25 to 209.71 ms | 210.48 MB | 213.19 MB | |
| 48987091665 | 144.28 ms | 58.88 to 181.76 ms | 193.39 MB | 196.84 MB | |
| 49012237143 | 115.42 ms | 103.93 to 241.38 ms | 193.69 MB | 204.76 MB | yes |
| 49012578594 | 113.35 ms | 65.88 to 185.67 ms | 194.97 MB | 198.93 MB | |
| 49020021995 | 75.02 ms | 65.06 to 366.61 ms | 200.64 MB | 213.63 MB | yes |
| 49020234373 | 88.83 ms | 76.06 to 176.34 ms | 194.61 MB | 200.36 MB | yes |

The baseline is the median of the three jobs that ran the `vscode/` tree `master`
has now (the other four ran pull-request branches whose extension differs):
88.83 ms and 194.61 MB, so the limits are 238.83 ms and 233.53 MB.

- The activation median of a clean job moved between 75 and 144 ms. With the
  20% band of the transport gate the limit would be 106.6 ms, and three of these
  seven jobs would have been red. Twice the baseline and 150 ms over it leaves
  every job above with at least 94 ms to spare.
- The cost of that width: an activation that grows by less than 150 ms passes.
  This gate catches an extension that starts doing real work in `activate()`,
  not a 20% drift.
- RSS is steadier: medians of 192.9 to 210.5 MB, and no single launch above
  219.5 MB, so 20% over the baseline is clear of everything recorded.

A measurement from another platform or another VS Code build is refused (exit 2)
instead of compared, so bumping `VSCODE_VERSION` in the workflow needs a new
baseline. Linux gates against `results/host-ci-baseline.json`, while macOS and
Windows check `results/host-ci-baseline-<runner>.json` and record a baseline
artifact (`--write-baseline`) with a warning until one is committed for that OS.
Download the `vscode-extension-host-<runner>` artifact of one or more runs on
the target build and pass them to `host/gate.mjs --write-baseline`, which writes
the median of their p50s. A metric the run or the baseline lacks is a failure,
for the same reason as in the transport gate.

`node --test benchmarks/vscode-extension/host/gate.test.mjs` runs in the job
before the measurement: the slowest and the largest clean job above pass, an
activation or an RSS just over its limit fails, and the exit code is 0, 1 or 2
for a pass, a regression and an input the gate cannot compare. The job uploads
`results/host-ci-gate.json` next to the measurement.

## Reproducing

```sh
git clone --depth 1 --branch 5.1 https://github.com/django/django.git ~/bench-repos/django
~/oss-drafts/aletheore/.venv/bin/aletheore scan ~/bench-repos/django

cd vscode && npm ci && npm run compile && cd ..
node benchmarks/vscode-extension/bench.mjs \
  --repo ~/bench-repos/django --label django --samples 40 --correctness 20 --cold 5 \
  --out benchmarks/vscode-extension/results/django.json
```

With the labelled set and the gate (the small repository is the CI one):

```sh
node benchmarks/vscode-extension/labels/generate.py \
  --repo ~/bench-repos/itsdangerous --name itsdangerous --pin 2.2.0 \
  --out benchmarks/vscode-extension/labels/itsdangerous.json

node benchmarks/vscode-extension/bench.mjs \
  --repo ~/bench-repos/itsdangerous --label itsdangerous \
  --labels benchmarks/vscode-extension/labels/itsdangerous.json \
  --baseline benchmarks/vscode-extension/results/itsdangerous-ci-baseline.json \
  --out benchmarks/vscode-extension/results/itsdangerous.json

node benchmarks/vscode-extension/activation.mjs --runs 5 \
  --out benchmarks/vscode-extension/results/activation.json
node benchmarks/vscode-extension/gate.mjs \
  --repo ~/bench-repos/itsdangerous --label itsdangerous \
  --labels benchmarks/vscode-extension/labels/itsdangerous.json \
  --baseline benchmarks/vscode-extension/results/itsdangerous-ci-baseline.json \
  --runs 3 --floor-ms 1.5 --samples 20 --correctness 10 --cold 3 \
  --out benchmarks/vscode-extension/results/itsdangerous-ci-gate.json

node benchmarks/vscode-extension/host/run.mjs --runs 5 \
  --out benchmarks/vscode-extension/results/host.json
# on a Linux machine without a display (the CI job does this): prefix with `xvfb-run -a`

# the host gate, on a measurement from the runner class of the baseline
node benchmarks/vscode-extension/host/gate.mjs \
  --baseline benchmarks/vscode-extension/results/host-ci-baseline.json \
  --measured benchmarks/vscode-extension/results/host-ci.json
```

`gate.mjs` exits non-zero on a violation, so it is a red run on its own; the two
recorded cases above are what a red and a green run look like.

The per-repository JSON in `results/` is the raw output; this file is the
summary. Numbers move with the machine — the point of the budgets is the shape
of the distribution and the order of magnitude, not the third digit.
