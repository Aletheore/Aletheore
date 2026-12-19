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

- Question sets for Kotlin, Go, Rust, C#, PHP, Ruby, Swift, C and C++ (plan task 2), and so no per-language gate.
- A large-model run of the `facts` arm (needs a cost estimate and approval), and Repowise rerun on the same 56 questions.
- A way to cut false claims: the facts pack gives a model more true material but not fewer wrong statements.
