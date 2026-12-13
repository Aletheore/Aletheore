# tests-for benchmark

Scores `aletheore tests-for` against measured per-test coverage: for every source file, the answer is compared with
the set of test files that actually execute at least one line of it. A second, weaker check covers `--since`: on real
commits that changed both source and tests, does the answer include the tests that changed with the commit?

Two ground truths, both produced outside the tool:

- **Python:** the repository's own suite runs under `pytest-cov` with `--cov-context=test`, so every executed line
  carries the test that ran it. The `.coverage` SQLite database is read directly (`line_bits` joined to `context`),
  which keeps a 500 MB JSON report out of the picture.
- **Go:** every `Test*` function in a package runs on its own with `-coverprofile`, and the profile's statement
  entries say which files the test touched. The test-to-file map comes from a regex over the package's `_test.go`
  files, not from `go test`, which does not report it. A name defined in several files of one directory (package `x`
  and `x_test`) runs once and is credited to every file that defines it.

Neither side imports the scanner, so a wrong `tests-for` answer cannot be scored as correct.

## Variants

| name | selection |
| --- | --- |
| `likely` | today's high-confidence tier: direct import or naming match |
| `today` | today's whole answer: the high-confidence tier plus the transitive-import tier |
| `calls` | the third signal alone: test files with a resolved call path into the file |
| `likely+calls` | high-confidence tier plus the call path |
| `today+calls` | whole answer plus the call path |

Metrics per file: precision and recall against the coverage truth, and the share of the collected suite the
selection costs. `score.py` prints per-file rows and a macro average; `--held-out` suppresses the rows so a held-out
repository is scored once without its misses being read.

## Reproducing

```sh
# 1. pins (one directory per repo, at the commit in pins.txt)
./fetch_repos.sh                      # clones into ~/dev/testsfor-bench/repos

# 2. truth, inside the repository's own environment
cd ~/dev/testsfor-bench/repos/click && /path/to/click-venv/bin/python \
  /path/to/benchmarks/tests-for/truth_python.py . truth/click.json --cov src/click
cd ~/dev/testsfor-bench/repos/chi && python /path/to/benchmarks/tests-for/truth_go.py . truth/chi.json

# 3. score (scans the repo on first run, reuses .aletheore/air.json afterwards)
python score.py ~/dev/testsfor-bench/repos/click truth/click.json --out results/click.json
python score.py ~/dev/testsfor-bench/repos/httpx truth/httpx.json --out results/httpx.json --held-out

# 4. --since on real history: a detached worktree per commit, scanned, then diffed against its own parent
python since_check.py ~/dev/testsfor-bench/repos/click ~/dev/testsfor-bench/repos/chi --commits 10 \
  --json ~/dev/testsfor-bench/results/since.json
#   --timeout SECONDS bounds each scan and each tests-for call (default 900); a commit that fails or times out
#   becomes its own error row, so one pathological commit cannot end the run
```

## Rules this benchmark follows

- Every repository is pinned by commit in `pins.txt`; a score is only comparable at its pin.
- Repositories marked `held-out` were scored once, with the feature frozen, and their misses were not read while the
  signal was written. Their rows are suppressed on the first run for that reason.
- The truth shares no code with the scanner. Where the truth is weaker than it looks (a test file that only imports
  the file and asserts nothing, or a line reached through a fixture in `conftest.py`), `RESULTS.md` says so.
- A suite that cannot run in the environment is a recorded `skipped`, never a zero.
- The `--since` check runs no tests at all: it is static, one scan per commit, and `RESULTS.md` says plainly that a
  commit's failing tests are therefore not part of its ground truth.
