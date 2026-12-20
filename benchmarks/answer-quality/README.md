# Answer quality

How well does a model answer questions about a repository when it is handed different evidence? This measures the
evidence, not the model: the same model, the same questions, a different pack.

## What is measured

64 questions over four small, well-known apps (the RealWorld "Conduit" API in FastAPI and Spring, and the Express backend
with the React frontend), in six kinds: route, behavior, data, impact, navigation, cross (frontend to backend). Each question
has gold facts, each with a `path:line` pointer into the source. A judge scores every answer against the gold facts
(`yes` 1, `partial` 0.5, `no` 0), counts false claims and rates usefulness. The unit is **coverage**: the share of gold facts
answered correctly. Eight questions whose gold facts were written from reading and not checked line by line are marked
`"verified": false` and left out by default (`--all` brings them back): spring-18, spring-20, exr-04, exr-11, exr-14, exr-20,
fastapi-15, fastapi-16.

Arms (what the model is given):

| Arm | Evidence |
|---|---|
| `floor` | nothing |
| `evidence` | the scan's routes, symbols, imports, call edges and client calls for the best-matching files |
| `source` | `evidence` plus the capped source of the top three files |
| `digest` | `evidence` plus the first prototype digest (calls, returns, raises; Python, Java, JS/TS only) |
| `facts` | `evidence` plus the function-facts pack (`docs/function-facts.md`) |

## Corpus

`--corpus DIR` is a directory with four checkouts: `rw-fastapi`, `rw-spring`, `rw-express`, `rw-react`. The gold pointers
for the express and react questions start with `rw-express/` and `rw-react/`, the others are relative to their repository.
`prepare.py` copies them into a work directory (the express and react copies become `rw-combined/backend` and
`rw-combined/frontend`, scanned together so client calls match routes) and scans each, so the corpus stays clean. The
checkouts used for the results below were copies without git history, so their commits are not recorded: when you re-clone,
record the commit here.

| Repo | Language | Commit |
|---|---|---|
| rw-fastapi | Python | not recorded |
| rw-spring | Java | not recorded |
| rw-express | TypeScript | not recorded |
| rw-react | TypeScript/JSX | not recorded |

C and C++ question sets would use the largest HTTP-serving or CLI repository in `~/dev/endpoint-realworld-corpus`; none is
chosen yet (see "Not done").

## Running it

```
python prepare.py --corpus DIR --work WORK
python build_packs.py facts --work WORK                     # builds every pack, prints sizes
python pack_recall.py --work WORK --arm evidence --arm facts   # model-free screen, see below
python run_arm.py facts openrouter MODEL --work WORK --out OUT --dry-run   # estimate input tokens; calls nothing
python run_arm.py facts openrouter MODEL --work WORK --out OUT             # answers (needs the provider key in the environment)
python make_judging.py --out JUDGE --system facts=OUT/MODEL/facts --system evidence=OUT/MODEL/evidence
# give the judge JUDGING.md and JUDGE/*_input.json only; it writes JUDGE/*_judged.json
python score.py --judged JUDGE --mapping JUDGE/_mapping_PRIVATE.json
```

`run_arm.py` reads `NVIDIA_API_KEY`, `OPENAI_API_KEY` or `OPENROUTER_API_KEY` from the environment and never prints it. The
calls cost money on paid models: use `--dry-run` first. Judging uses sub-agents, not a paid judge.

## Results

### Judged, first prototype (one run, 64 questions, model judge)

| Pack given to the model | Behavior | Data | Cross | Route | Impact | Navigation | Overall | Answers with a false claim |
|---|---|---|---|---|---|---|---|---|
| 30B model + scan evidence | 0.10 | 0.13 | 0.11 | 0.26 | 0.59 | 0.52 | 0.31 | 19% |
| 30B + evidence + prototype digest | 0.31 | 0.35 | 0.24 | 0.35 | 0.61 | 0.53 | 0.41 | 23% |
| 30B + evidence + raw source | 0.54 | 0.45 | 0.23 | 0.34 | 0.60 | 0.50 | 0.45 | 9% |
| Repowise + a large model (semantic search on) | 0.66 | 0.38 | 0.08 | 0.36 | 0.49 | 0.48 | 0.42 | 5% |

(The 30B model is `nvidia/nemotron-3.5-lightning-30b-a3b`, about 3B active parameters, a stand-in for a small local model.)

### Judged, this implementation (2026-12-19; one run, 56 verified questions, three sub-agent judges, blind)

Small model `nvidia/nemotron-3.5-lightning-30b-a3b` on all four arms; the judges read the source to check each gold fact.
Coverage is the share of gold facts answered correctly; "false" is the share of answers with at least one false claim.

| Pack given to the model | behavior | cross | data | impact | navigation | route | overall | false | useful (0-5) |
|---|---|---|---|---|---|---|---|---|---|
| evidence | 0.14 | 0.08 | 0.15 | 0.52 | 0.56 | 0.26 | 0.32 | 21% | 1.96 |
| evidence + digest | 0.46 | 0.17 | 0.55 | 0.61 | 0.54 | 0.35 | 0.45 | 23% | 2.55 |
| evidence + raw source | 0.60 | 0.26 | 0.62 | 0.54 | 0.58 | 0.37 | 0.49 | 23% | 2.80 |
| evidence + facts | 0.53 | 0.30 | 0.54 | 0.63 | 0.52 | 0.55 | **0.53** | 23% | **3.09** |

Read it as: the facts pack answers more of the gold facts than the raw source of the top three files (0.53 against 0.49)
at about the same pack size, and clearly more than the scan evidence alone (+0.21). It is ahead on route (0.55 against 0.37),
cross (0.30 against 0.26) and impact, and behind raw source on behavior (0.53 against 0.60), data (0.54 against 0.62) and
navigation (0.52 against 0.58). **It does not reduce false claims**: 23% of its answers contain one, the same as raw source
and the digest. Wrong claims per answer are highest for facts on cross questions (0.83).

Against the plan's gate (task 15), for the three original apps only: (a) beat the evidence arm by 0.15 overall: met (+0.21).
(b) behavior at least 0.55: missed (0.53); data at least 0.50: met (0.54). (c) no more than 10% of answers with a false claim:
missed (23%; the earlier prototype table had 9% for raw source, so this run's judges were stricter or the answers worse).
(d) match or beat Repowise's 0.42: 0.53 here, but Repowise was not rerun, its figure is from a 64-question run with a different
judge pass and a larger model, so this comparison is not like for like. The per-language gate cannot be checked: only three
languages have question sets.

What this does not show: 56 questions and one judge pass (three judge agents, one per question set, so judge strictness
varies by set); differences of a few hundredths between arms are inside the noise. The facts pack was tuned against these same
questions, and the questions were written before it existed but the pack's cards (types, constants, route cards) were added
after looking at where recall was low, so 0.53 is optimistic for unseen repositories.

### Cutting false claims (second judging pass, same 56 questions, five systems judged together)

`run_arm.py --mode careful` adds a prompt that forbids unsupported "only/all/never" claims; `--mode verify` runs a second call
that deletes every statement the evidence does not directly support from the first answer. The judges were told to be strict
about wrong claims, so absolute false-claim shares are higher than in the table above (the same facts answers went from 23% to
32% between passes: judge strictness moves these numbers more than any change to the pack). Compare only within this table.

| System | coverage | wrong claims per answer | answers with a wrong claim | useful |
|---|---|---|---|---|
| facts | 0.524 | 0.48 | 32% | 2.89 |
| facts + careful prompt | 0.520 | 0.52 | 32% | 2.77 |
| facts + verify pass | 0.510 | **0.32** | **23%** | 2.89 |
| raw source | 0.485 | 0.55 | 32% | 2.70 |
| raw source + verify pass | 0.475 | 0.34 | 23% | 2.62 |

The careful prompt does nothing. The verify pass cuts wrong claims per answer by about a third and the share of answers with
one by nine points, for about 0.01 of coverage, on both packs. It costs a second model call per answer. It does not get to the
plan's 10% target. The deterministic claim guard (`function_facts/claim_guard.py`) flags none of the 13 wrong facts answers in
the first pass: the errors are misreadings and over-claims ("only call site", "triggers only on X"), not invented files, symbols
or statuses, so a check of names against the index cannot catch them.

### The other nine languages (judged; `facts` against `evidence` only, the same small model, blind sub-agent judges)

One question set per language, written by an agent that read only the source (`validate_questions.py` finds no problem in any;
a lexical check that each fact's identifiers appear near its pointer passes for 74% of 1,327 facts, the rest being mostly
paraphrases, and the weakest pointers I read by hand were right). Questions where either system produced no answer (14 free-API
rate-limit failures) are left out. 227 questions in all.

| Language (repo) | questions | evidence coverage | facts coverage | facts: answers with a wrong claim |
|---|---|---|---|---|
| Go (gin) | 28 | 0.077 | 0.640 | 46% |
| Kotlin (http4k) | 21 | 0.106 | 0.590 | 19% |
| Rust (axum) | 18 | 0.126 | 0.517 | 33% |
| Ruby (rails) | 22 | 0.101 | 0.481 | 36% |
| C# (aspnet) | 31 | 0.040 | 0.434 | 23% |
| Swift (vapor) | 18 | 0.078 | 0.388 | 39% |
| PHP (laravel) | 21 | 0.165 | 0.351 | 19% |
| C++ (fmt) | 36 | 0.052 | 0.185 | 56% |
| C (jq) | 32 | 0.019 | 0.134 | 34% |
| all nine | 227 | 0.077 | 0.392 | 35% |

The scan evidence alone answers almost nothing on these repositories (0.08), so the 0.31 gain is large but the baseline here is
weaker than on the first three apps (0.32). Against the plan's per-language gate: (a) beating the evidence arm by 0.15: met for
seven of nine languages, missed for C (+0.12) and C++ (+0.13). (b) behavior at least 0.55 and data at least 0.50: missed overall
(behavior 0.37, data 0.36, over all nine; route 0.47, impact 0.63). (c) at most 10% of answers with a false claim: missed in every
language (19% to 56%). C and C++ are the weak spots: the questions are about a command line and a formatting library, the
judged answers are short on gold facts, and jq's builtins are partly written in jq's own language, which is not indexed.

What is not measured: a large model on these sets, Repowise on the same questions, and any run of the verify pass on the nine
new languages.

### Why C and C++ were weak, and what changed

Three causes, found by checking where each gold pointer lands (inside an extracted function? inside a retrieved one?):

1. **C++ headers were read with the C grammar** (C++: 39% of gold pointers fell on lines in no extracted function). `.h` files
   were always sent to the C grammar, which cannot read templates; a header counts as C only in a repository with no C++
   sources (the scanner's own rule, now used here too). The call-edge extractor's macro handling (blanking decoration macros
   such as `FMT_CONSTEXPR`, repairing conditional directives in the middle of a declaration) was not used either. After the
   fix, fmt went from 3,266 functions to 4,673 and from 119 types to 498, and the share of gold pointers outside any function
   fell from 39% to 2%.
2. **Parsers are state machines and the facts did not say so.** Only `if` branches that leave were recorded, and only their
   final `return`; `switch`/`case` clauses were not recorded at all, though fmt's and jq's format and option parsers are made of
   them. Now every `case X:` / `default:` clause is a guard (C, C++, Java, C#, JS/TS, Go, PHP) and a branch's action carries the
   two statements before its exit (`on_text(c); log(c); return 1;`).
3. **Retrieval, in every language** (not specific to C): only 50% of gold functions were in the top 8 and 72% in the top 30, worst
   for C++ (39%), PHP, Swift and C (43%). Questions say "integer range" where code says `parse_nonnegative_int`, and quote error
   messages the ranking did not look at. Ranking now stems words, expands code abbreviations (`int`, `fmt`, `arg`, `spec`...) and
   also reads signatures, raise messages, returns and guard actions. Top-8 recall: 59% overall (C 57%, C++ 47%), top 30: 82%.

Pack recall after the three changes: C 0.54 (was 0.48), C++ 0.85 (0.84), all twelve sets 0.75 (0.72). The judged coverage for
C (0.13) and C++ (0.19) above predates these changes and has not been re-run: the free-API key used for the answers was no longer
on disk, so only the deterministic measures are re-measured here. The pack-recall screen could not see problem 1 (C++ was
already 0.84 with half its functions missing, because a large pack contains many of the right words), which is the main reason
to distrust it as a stand-in for judged answers.

What was still weak after those three changes: jq's builtins are written in jq's own language (`src/builtin.jq`), which is not indexed (8% of its gold
pointers); a call that happens to throw (`throw_format_error(...)`) is not recognised as an exit; and half of the gold functions
are still outside the top 8 for C++ (47% inside).

### Round 2: all twelve sets, after the C and C++ fixes (judged blind, one pass, 298 questions, 20 December 2026)

The same small model, the new packs (grammar and macro handling for C and C++, switch cases, richer branch actions, stemmed
retrieval, throwing helpers as exits), the verify pass on every answer, and the earlier evidence-only answers as the baseline.
Three systems judged together by twelve judge agents (one per set), so the columns compare within this pass only; this pass was
stricter again about wrong claims (the same kind of facts answers now count 40% wrong, against 23% and 32% in the earlier passes).

| System | coverage | wrong claims per answer | answers with a wrong claim | useful (0-5) |
|---|---|---|---|---|
| evidence only | 0.120 | 0.23 | 17% | 0.93 |
| evidence + facts | **0.466** | 0.59 | 40% | 2.69 |
| evidence + facts + verify pass | 0.450 | **0.34** | **26%** | 2.64 |

By kind (coverage, facts / facts+verify): behavior 0.45 / 0.44, data 0.47 / 0.46, route 0.53 / 0.51, impact 0.53 / 0.53,
navigation 0.42 / 0.39, cross 0.29 / 0.29.

By set (coverage: evidence, facts, facts+verify; share of answers with a wrong claim for facts and facts+verify):

| Set | evidence | facts | +verify | wrong: facts | wrong: +verify |
|---|---|---|---|---|---|
| Go (gin) | 0.05 | 0.60 | 0.54 | 46% | 36% |
| Spring | 0.53 | 0.65 | 0.63 | 33% | 22% |
| Kotlin | 0.13 | 0.59 | 0.59 | 30% | 22% |
| FastAPI | 0.35 | 0.55 | 0.55 | 44% | 28% |
| Rust | 0.12 | 0.55 | 0.52 | 39% | 22% |
| PHP | 0.15 | 0.53 | 0.51 | 27% | 12% |
| Ruby | 0.11 | 0.48 | 0.48 | 22% | 13% |
| C# | 0.04 | 0.47 | 0.47 | 26% | 10% |
| Express and React | 0.12 | 0.38 | 0.37 | 50% | 25% |
| Swift | 0.05 | 0.42 | 0.39 | 30% | 17% |
| C++ (fmt) | 0.04 | 0.36 | 0.35 | 61% | 45% |
| C (jq) | 0.02 | 0.21 | 0.19 | 56% | 44% |

C went from 0.13 to 0.21 and C++ from 0.19 to 0.36 (the earlier numbers were from the earlier pass and different judges, so the
comparison is indicative, not exact). Against the plan's gate, per language: (a) beating the evidence answers by 0.15: met in
eleven of twelve sets (Spring misses: +0.11, its evidence arm is already strong at 0.53); C is met by a margin of 0.19 and C++ by
0.31. (b) behavior at least 0.55: missed (0.45); data at least 0.50: missed (0.47). (c) at most 10% of answers with a false
claim: met only by C# with the verify pass (10%), missed everywhere else (12% to 61%). The earlier 10% target looks out of reach
for a 30B-class model on these questions: the verify pass gets 26% overall.

C and C++ are still the weakest: C 0.21 and C++ 0.36 against 0.47 to 0.60 for most of the others, and they have the most false
claims (more than 40% even after verifying).

### Pack recall (model-free, this implementation)

`pack_recall.py` counts the share of each gold fact's distinctive tokens (identifiers, status codes, quoted strings) that
appear in the pack. It says what a model could use, not what it will say, so it screens arms cheaply and is not a score.
56 verified questions, min share 0.6:

| Arm | behavior | cross | data | impact | navigation | route | all | avg pack chars |
|---|---|---|---|---|---|---|---|---|
| floor | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 48 |
| evidence | 0.46 | 0.47 | 0.46 | 0.83 | 0.62 | 0.65 | 0.61 | 15,780 |
| digest | 0.62 | 0.61 | 0.69 | 0.86 | 0.69 | 0.78 | 0.72 | 19,682 |
| source | 0.73 | 0.66 | 0.90 | 0.89 | 0.71 | 0.80 | 0.78 | 21,058 |
| facts | 0.74 | 0.76 | 0.86 | 0.89 | 0.68 | 0.83 | 0.79 | 22,015 |

The ordering of the first three rows matches the judged table above, which is the only reason to trust this screen at all.
Read it as: at the same pack size, the facts pack holds as much of the gold answer as the raw source does overall, more of it
for cross and route questions, less for navigation (68% against 71%), and about the same for the rest. Answer accuracy and
false claims are **not** measured here: that needs judged model answers (not run yet).

## Limits

- One corpus of four small apps in three languages. Nothing here is evidence about the other nine languages.
- The pack recall screen rewards a pack that contains the right words; it cannot see a pack that contains the right words
  next to wrong ones.
- The 24-question classifier test in `src/tests/test_function_facts_retrieve.py` was written while the classifier was; its
  accuracy on held-out questions is unmeasured. The "facts" pack was tuned against these same 56 questions (types, schema and
  constants cards were added after looking at where recall was low), so its recall here is optimistic.
- A model judge, one run, no confidence intervals.

## Not done

- A large-model run of the `facts` arm (needs a cost estimate and approval), and Repowise rerun on the same 56 questions.
- A false-claim rate under 10% (the verify pass gets 23% on the first three apps, not lower).
- Language sets are written by one agent each: no second author checked them.

## Round 3: a large model (gpt-6-luna) on the same packs

Same 300 questions, same packs, answered by `gpt-6-luna` instead of the free lightning model, then judged blind in one pass together with the round-2 lightning facts answers (so all four systems share one judging pass). Answer calls cost a few dollars at the repo's own rate card ($0.10 per 1M input, $0.50 per 1M output; the card was last verified 2026-09-23).

| System | Coverage | Wrong claims per answer | Answers with a wrong claim | Useful |
|---|---|---|---|---|
| luna, evidence only | 0.116 | 0.03 | 3% | 0.99 |
| luna, facts | **0.488** | 0.05 | **5%** | 2.88 |
| luna, facts + verify | 0.472 | 0.05 | 5% | 2.82 |
| lightning, facts (anchor) | 0.469 | 0.61 | 40% | 2.64 |

- The lightning facts row reproduces round 2 (0.466 coverage, 40% wrong), so this judging pass did not drift against the earlier one.
- A larger model does not raise coverage much (0.469 to 0.488); it removes the false claims (40% to 5%). The false-claim gate of 10% is met by facts alone, in 11 of 12 sets. The exception is FastAPI (39%, 28% with verify). The verify pass adds nothing for this model (coverage down 0.016, wrong claims the same).
- The evidence-only arm is nearly empty for the big model too (0.116), so the facts gain over evidence is +0.37.
- Kinds: behavior 0.50 (gate 0.55, missed), data 0.44 (gate 0.50, missed), route 0.53, impact 0.58, navigation 0.43, cross 0.34.
- Weakest sets: C 0.25, Swift 0.41, Express/React 0.43, C++ 0.46. Strongest: Spring 0.67, FastAPI 0.65, Go 0.60.
- Caveats are unchanged: one run, a model judge, packs tuned on these questions, one author per question set.

### Round 3b: Repowise on C and C++ (jq, fmt)

Only two of the twelve repositories had a saved Repowise run (`~/.aletheore-bench/multi-rw-jq` and `multi-rw-fmt`, built 2026-08 with deepseek-v4-flash; the files are identical to the corpus checkouts by hash). Arm `repowise` = the same evidence pack plus the Repowise wiki pages ranked for the question by the index's own BM25 table, at the same 3000-token budget as the facts arm (`repowise_pages.py`). Repowise's vector search and `get_answer` were not used (they need an embedder or an LLM at query time), so this is its pages with plain keyword retrieval, not its best retrieval. Answers by `gpt-6-luna`; judged blind in one separate pass of three systems on the 71 C and C++ questions.

| System | Coverage | Answers with a wrong claim | Useful |
|---|---|---|---|
| luna, evidence only | 0.025 | 0% | 0.21 |
| luna, evidence + Repowise pages | 0.182 | 4% | 1.28 |
| **luna, evidence + function facts** | **0.353** | 4% | 2.08 |

By set (coverage): C 0.013 / 0.243 / 0.251 and C++ 0.035 / 0.131 / 0.436 for evidence / Repowise / facts. On C the two are level; on C++ facts is more than three times Repowise. By kind, Repowise matches facts on data questions (0.275 vs 0.262) and trails on behavior (0.15 vs 0.36). Two sets, one run, one judging pass; not a verdict on Repowise's best configuration.

## Round 4: data extractors and pack changes, same small model (20 December 2026)

Same 300 questions, same small free model, answered on the packs built before (`old`) and after (`new`) the value, enum, table, jbuilder and Go-tag extractors, the helper-of-helper cards, the short-body block and the question-aware card picking. One blind pass of twelve judges; the large model's evidence-only answers sit in the same pass as a drift anchor (it scored 0.116 in round 3 and 0.112 here, so the judges did not move).

| System | Coverage | Answers with a wrong claim | Useful |
|---|---|---|---|
| old packs | 0.466 | 38% | 2.62 |
| new packs | 0.511 | 36% | 2.91 |

By kind (coverage, old to new): data 0.442 to 0.619, behavior 0.462 to 0.495, impact 0.536 to 0.579, navigation 0.406 to 0.413, route 0.529 to 0.512, cross 0.322 to 0.297. Route and cross are within noise of flat.

By set, coverage rose in ten of twelve (C 0.216 to 0.260, C++ 0.355 to 0.455, Ruby 0.458 to 0.558, Rust 0.547 to 0.647, Go 0.594 to 0.665) and was flat or slightly down on C# (0.483 to 0.480), Express and React (0.397 to 0.380) and Swift (0.439 to 0.420). The share of answers with a wrong claim rose on C# (0.16 to 0.32) and Go (0.46 to 0.50); it fell on most others.

What this does not show: one judging pass, one small model, 300 questions; a difference of a few points on a set is inside the noise.

### Round 4b: a call says which branch it sits in (C# and Go only, 59 questions, one blind pass)

Round 4 raised the share of C# answers with a wrong claim. Cause found in the cards: guards record only branches that leave the function, so `if (favorite != null) { Remove(favorite); }` showed `Remove(favorite)` as a plain call and a reader claimed there was no null check. Each call now carries the nearest enclosing branch (`Remove(favorite)  [only if favorite != null]`).

| Packs | C# coverage / answers with a wrong claim | Go coverage / answers with a wrong claim |
|---|---|---|
| round 2 (old) | 0.490 / 16% | 0.591 / 43% |
| round 4 | 0.493 / 26% | 0.665 / 46% |
| round 4 plus branch marker | 0.529 / 16% | 0.666 / 43% |

Coverage held and the wrong-claim shares went back to the round 2 level. This is 31 and 28 questions judged once with one small model; a few answers either way move these numbers, so read it as "no longer worse", not as a measured gain. The Go wrong claims were mostly slips in details the pack did show (a nil return read as an empty string, wrong cited lines), which this change does not target. The large-model rerun on the new packs was not done (the account ran out of credits after 50 answers).
