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

## Calibrating the risk level

The first check scored the level against how many other files the same commit touched, and found no ordering (medians 3, 2, 2 for
low, medium and high; correlation -0.05 with callers found; 79% of trials carried the same "git hotspot" reason). That outcome is a weak
stand-in for risk, so the level was calibrated against a better one: **was the changed file fixed again?** A trial counts as risky
if, within 180 days after the commit, a commit whose message reads like a fix (fix, bug, regression, revert, crash, hotfix) touched the
same file. Only commits at least 180 days older than the pinned head are used, so recent commits do not look safe for lack of time.
`calibrate.py` records the engine's features and the label for each trial; `calibration.py` has the label rules and their tests.

**Fitting sample: 180 trials (60 per repository), 54% fixed again (53 to 55% in each repository).**

| Feature | AUC (95% interval) | Held out, per repository |
|---|---|---|
| file risk score (churn and size percentile, already in the scan) | 0.84 (0.78 to 0.89) | 0.81, 0.84, 0.85 |
| callers reached | 0.66 (0.58 to 0.74) | 0.64 to 0.69 |
| callers in distinct files | 0.63 (0.56 to 0.72) | 0.64 to 0.64 |
| symbols no test reaches | 0.57 (0.49 to 0.66) | includes chance |
| incompatible signature, thin coverage, endpoints, lines changed | 0.47 to 0.53 | no signal |
| **the first version of the level** | **0.54 (0.48 to 0.59)** | 0.49 to 0.57 |

Two things did not work as planned. The function-level label, declared primary before the run, could be resolved for only 43 of 180
trials and has about 3 positives (7%), so it supports no conclusion; everything here rests on the file-level label. And that label is
confounded: a file edited often collects more fix commits, so a high file risk score partly means "busy".

Thresholds learned on two repositories and scored on the third were stable: file risk 0.855, 0.855 and 0.925 (pooled 0.8553), and about
3 callers (2 or 3). The old caller thresholds of 20 and 100 flagged only 14% and 2% of trials; the signal sits near 3. A two-signal
level fitted this way scored AUC 0.77 (0.71 to 0.83) leave-one-repository-out. **That number is optimistic**, because the two signals
were chosen after looking at the same trials.

**Fresh validation: 180 other trials, no (commit, file) pair in common with the fitting sample, thresholds frozen.**

| What was scored | AUC (95% interval) |
|---|---|
| the shipped level | **0.65 (0.58 to 0.73)** |
| file risk score alone, continuous | 0.74 (0.66 to 0.80) |
| callers reached alone | 0.59 (0.51 to 0.67) |

By repository the shipped level scores 0.78 on requests, 0.59 on cobra and 0.55 on Flask. The share of trials fixed again rises with the
level: **35% of low, 50% of medium and 69% of high**, against a base rate of 52%.

What this supports and what it does not. The new level is better than the first one (0.65 against 0.54 on comparable random samples)
and it orders changes the right way. It is not strong, it is weak on Flask, and the two-point level discards information the raw file
risk score keeps. It predicts that code tends to be fixed again, mostly because it is busy; it says nothing about how bad a break
would be. The severity floors (incompatible signature, observed traffic, over 20 or 100 callers) are judgement, not fitted, because
this outcome cannot measure impact. Untested symbols and thin coverage showed no signal and are printed as notes that never move the level.

**Second revision: level banded on file risk alone, third fresh sample (240 trials, no pair shared with the 360 before, cuts frozen at
0.6 and 0.9 before it was scored).** On the 360 labelled trials, leave-one-repository-out, file risk plus callers scored no better than
file risk alone (0.79 pooled; adding callers lowered it), and extra signals (churn, lines changed, symbols, untested, endpoints) made it
worse, so the level now bands the file risk score and callers act only through the severity floors.

| What was scored | AUC (95% interval) |
|---|---|
| the new level (file risk banded, plus floors) | **0.68 (0.62 to 0.74)** |
| the previous level (file risk plus 3 callers), same trials | 0.68 (0.61 to 0.74) |
| file risk score alone, continuous | **0.76 (0.70 to 0.82)** |
| callers reached alone | 0.65 (0.59 to 0.72) |

Fixed again: 20% of low (60 trials), 45% of medium (67), 63% of high (113); base rate 47%. By repository the new level scores 0.79 on
requests, 0.65 on Flask and 0.59 on cobra (raw score 0.88, 0.74, 0.68). So the revision is simpler and explainable but **not more
accurate than the previous level**; the raw score is the better predictor and is now returned with the level. Using three bands loses
information, and I did not fit more bands to this sample because that would repeat the optimism error above.

## Can a better predictor be found? (labels and change-level features)

`label_study.py` is git-only (no scans). Two new labels: **a fix traced to the change** (a later fix-like commit within 180 days removed
lines that blame attributes to this change, so a fix to other lines of the same file does not count) and **a revert**. It also tests
change-level features: files and directories in the commit, tests in the commit, author's earlier commits in the file and repository,
file age, days since the file last changed, lines added and deleted. The file risk score is recomputed from git alone with the engine's
own formula (`file_risk_scores`); it tracks the scan's score closely (for example 0.9326 vs 0.9362) but differs on vendored files and renames.

Sample: the 600 earlier trials (3 repositories) and 960 new ones from eight repositories in four languages (click, rich, httpx, gin,
express, axios, sinatra, fastify; depth-3000 clones pinned in `repos2.lock`), 120 each.

| Outcome (base rate) | Best signal | AUC on 960 new trials (95% interval) |
|---|---|---|
| fixed again, any fix in the file (51%) | file risk score | **0.77 (0.74 to 0.80)**; 0.78 on the first 600 |
| a fix traced to this change (8.6%, 82 positives) | lines added | **0.71 (0.66 to 0.77)**; file risk only 0.60 |
| reverted (0.8%, 8 positives) | none | too rare to say |

Findings. File risk predicts the broad outcome and replicates on repositories it was not fitted on. It barely predicts the strict one.
Lines added predicts the strict one and almost nothing for the broad one (0.53). A model fitted on the 960 and scored on the 600
held-out trials: file risk alone 0.776 on the broad label; lines added alone 0.629 on the traced label; **adding the other signal
lowered both** (0.777 and 0.617; with tests-in-commit and lines deleted, 0.753 and 0.605). So they ship as two signals. Commit size,
directory spread, author experience, tests in the commit, file age and deletions showed no stable signal (pooled AUCs 0.36 to 0.61 on the traced label, with
intervals spanning chance or varying in direction between repositories). Per-repository AUC varies a lot (lines added 0.26 on httpx,
0.92 on fastify for the traced label), so the 0.71 is an average over noisy parts.

Traced-fix rate by lines added, pooled over 1,560 changes: under 5 lines 4.6% (862 changes), 5 to 29 lines 10.5% (541), 30 or more
17.2% (157). On the held-out 600 alone the rates are lower (4%, 9%, 14%) in the same order. The cuts (5 and 30) were chosen from the 960 and
checked against the 600 for direction only; they have not been scored on a third fresh sample. The traced label is still a proxy:
a fix commit message is not proof of a defect, blame follows lines through moves poorly, and a bug fixed outside the window is missed.

## Limits

- Three repositories, two languages, 120 trials from 95 commits; a Flask or requests commit is not a typical commit elsewhere.
- Ground truth is co-change, a proxy, and a file changed in the same commit is more likely a dependent by construction.
- `engine_tests_call_path_plus_high` was added after the first run's results were read; it is exploratory.
- The risk level is calibrated against a later fix (a noisy label: a fix commit may not fix this change, and many bugs are never committed as fixes) and is modest on fresh data (0.68, raw score 0.76); see above.
- Not measured: whether an agent, or a developer, does better with the answer.

## Reproduce

```bash
benchmarks/change-impact/fetch_repos.sh                    # clones the pinned repositories
python benchmarks/change-impact/bench.py --repos-dir ~/dev/change-impact-bench/repos --per-repo 40 --json out.json
pytest benchmarks/change-impact/test_bench_scoring.py      # the scoring helpers
pytest benchmarks/change-impact/test_calibration_labels.py # the fix-commit labels
python benchmarks/change-impact/calibrate.py --repos-dir ~/dev/change-impact-bench/repos --per-repo 60 --json calib.json
python benchmarks/change-impact/calibrate.py --repos-dir ~/dev/change-impact-bench/repos --per-repo 60 --seed 11 --exclude-from calib.json   # a fresh sample
```
