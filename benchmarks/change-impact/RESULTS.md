# Change impact on real commits

`aletheore impact` against the two answers Aletheore already had for the same question: the file's import dependents
(`dependents_of`, the data behind `aletheore_get_blast_radius`) and `tests_for`.

## Method

A **trial** is one (commit, modified non-test source file) pair. The commit's parent is scanned once; for each trial that commit's
change to that one file is put in the working tree, so `git diff HEAD` shows exactly it, as a developer's edit would, and
`change_impact` runs with the product defaults (depth 3, 200 callers). **Ground truth** is what the same commit changed besides that
file: other non-test source files, and test files, that exist at the parent under the same name. Added, deleted and renamed files
cannot be named from the parent and are not counted. Commits touching more than 30 files are skipped.

120 trials from 95 commits, 40 per repository, sampled with a fixed seed from the last 600 non-merge commits of the pinned
checkouts in `repos.lock`: Flask and requests (Python), cobra (Go). 88 trials have file ground truth and 80 have test ground truth.
No trial was skipped, no scan was stale, one caller list was cut at the limit, the call graph was available in all. Re-running
reproduces every number exactly.

**This is a proxy.** A file changed together with the seed is not proof it needed to change, and one that did not change may still
have been affected. It measures agreement with what developers touched, not correctness. Three repositories in two languages is a
small sample.

## Results (macro averages over trials; precision where something was predicted, recall where there was something to find)

Files, 88 trials:

| Predictor | Precision | Recall | Hit rate | Empty | Mean list |
|---|---|---|---|---|---|
| engine, callers only | 44.6 | 6.8 | 18.2 | 64.8 | 0.6 |
| engine, callers + importers (what the answer lists) | 31.1 | 34.8 | 62.5 | 10.2 | 5.5 |
| import dependents, direct | 31.9 | 34.3 | 62.5 | 10.2 | 5.4 |
| import dependents, transitive | 23.0 | 70.9 | 80.7 | 10.2 | 15.9 |

Tests, 80 trials:

| Predictor | Precision | Recall | Hit rate | Empty | Mean list |
|---|---|---|---|---|---|
| engine, tests that reach the change by call path | 59.8 | 44.2 | 47.5 | 41.2 | 1.2 |
| engine, call path + candidates marked high (exploratory, added after the first run) | 46.8 | 65.3 | 71.2 | 15.0 | 3.7 |
| engine, everything listed (call path + all candidates) | 20.0 | 91.4 | 93.8 | 1.2 | 15.8 |
| `tests_for`, high confidence | 47.5 | 57.1 | 63.7 | 17.5 | 3.3 |
| `tests_for`, all tiers | 20.0 | 91.4 | 93.8 | 1.2 | 15.8 |

By language (precision / recall): Python files, engine callers+importers 37.7 / 31.3 against direct dependents 38.9 / 31.2; Go files
13.0 / 43.7 against 12.7 / 42.3. Python tests, call path 66.2 / 34.6 against `tests_for` high 61.8 / 48.8; Go tests, call path
53.1 / 61.9 against 25.5 / 72.6.

Paired bootstrap over trials (4,000 resamples; the unit is the trial):

| Comparison | Difference | 95% interval | Reading |
|---|---|---|---|
| Files: callers+importers against direct dependents, precision | -0.8 points | -2.0 to +0.0 | indistinguishable |
| Files: callers+importers against direct dependents, recall | +0.5 points | +0.0 to +1.3 | indistinguishable |
| Files: callers only against direct dependents, precision (31 trials where both predicted) | +17.8 points | +4.7 to +31.5 | better |
| Tests: call path against `tests_for` high, precision | +13.4 points | +2.6 to +24.1 | better |
| Tests: call path against `tests_for` all, precision | +40.2 points | +30.4 to +50.0 | better |
| Tests, exploratory: call path + high against `tests_for` high, precision | -0.8 points | -6.1 to +3.8 | indistinguishable |
| Tests, exploratory: call path + high against `tests_for` high, recall | +8.1 points | +2.5 to +14.4 | better |

## Verdict

The decision rule written before the run: ship by default only if, for tests, the call-path list is more precise than both baselines
and the full list recalls at least as much as the better one; and for files, the engine is not worse than the direct-dependents
baseline on precision and recall. The script encodes "not worse" as "at least as high", which is stricter than the words.

- **Tests rule: met.** The call-path list is more precise than both `tests_for` lists, and the full list recalls as much as the best.
  Read it as a complement, not a replacement: the call-path list alone recalls less than `tests_for` high (44.2 against 57.1), because
  41% of trials found no test by call path.
- **Files rule: not met as coded, by 0.8 points of precision.** The bootstrap says the difference is noise. This is expected: the
  importers the answer lists are the direct dependents the call graph did not reach, so the combined list contains the baseline.
  Whatever the call graph adds shows only in the callers-only row: more precise when it speaks (+17.8 points) but silent in 65% of trials.

So the call graph is more precise than imports for both files and tests when it finds something, and it finds something in about a
third to a half of trials. It does not beat plain dependents on file-level agreement overall. What the benchmark cannot score is the
rest of the answer: transitive caller chains, affected endpoints, symbols no test reaches, incompatible signature changes, and the
coverage statement. Those have no baseline here.

## Why the call graph is silent so often

The coverage numbers the answer carries say it: about 33% of Python call sites in these repositories resolve to one definition
(`python: only 33% of call sites resolved`), so callers are under-reported and the answer says so on every run. Go resolves
better, and its call-path test list reached 64% of trials against Python's 38%.

## What the benchmark found in the product

The first smoke run showed an edit to code outside any function (a constant, a class body, an import) returned no importers at all,
because `importers_not_reached` skipped `new_code` seeds. The engine's answer was empty where the plain baseline was not. Fixed, with
a regression test, before the 120-trial run.

## Does the risk level mean anything?

Measured, not tuned. For each trial the answer's risk level is compared with how much the same commit actually changed besides the
seed file (other source files plus test files; at least one, by construction):

| Risk level | Trials | Mean co-change | Median | Share with 3 or more |
|---|---|---|---|---|
| low | 6 | 4.17 | 3 | 50% |
| medium | 97 | 4.41 | 2 | 47% |
| high | 17 | 6.53 | 2 | 41% |

The level does not order the trials: the medians are 3, 2, 2 and the share with three or more falls as the level rises. The
Spearman correlation between callers found and co-change size is -0.05. 81% of trials are "medium", and 79% have the reason "a
changed file is a git hotspot", so most of the signal in the level is one reason that fires almost every time. Part of that is the
sampling (every commit here touches a frequently edited file), but it is also what a reader of a real change would see.

What this does and does not show. Co-change is a weak stand-in for risk, so this is not proof the level is wrong. It does show the
level, as built, gives no evidence of ordering real changes, and the thresholds (20 and 100 callers) were left as written because
tuning them on these 120 trials and reporting the fit would be circular. Treat the **reasons** as the information and the level as
unvalidated. Two changes the data suggest, left for a decision: stop a hotspot alone from raising the level, and calibrate the caller
thresholds on a set of commits that is not the one being scored.

## Limits

- Three repositories, two languages, 120 trials from 95 commits; a Flask or requests commit is not a typical commit elsewhere.
- Ground truth is co-change, a proxy, and a file changed in the same commit is more likely a dependent by construction.
- `engine_tests_call_path_plus_high` was added after the first run's results were read; it is exploratory.
- The risk level was measured against co-change and does not order the trials (see above); its thresholds are stated, not tuned.
- Not measured: whether an agent, or a developer, does better with the answer.

## Reproduce

```bash
benchmarks/change-impact/fetch_repos.sh                    # clones the pinned repositories
python benchmarks/change-impact/bench.py --repos-dir ~/dev/change-impact-bench/repos --per-repo 40 --json out.json
pytest benchmarks/change-impact/test_bench_scoring.py      # the scoring helpers
```
