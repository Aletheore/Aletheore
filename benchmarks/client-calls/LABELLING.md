# Python outbound HTTP labelling guide (#1543)

Scope: outbound calls through `requests`, `httpx`, or `aiohttp`. Review the pinned source, not scanner output. Include module calls, imported/aliased verbs, sessions/clients (including async context managers), and executed local wrapper calls where the source establishes forwarding to one of these APIs. Do not count client construction, URL building alone, route decorators, or response reads as an executed request site. If a wrapper's caller cannot be established, mark the HTTP call in the wrapper itself; avoid double counting.

## Each reviewed file

Use `make_sample.py` to produce the same list of files and blank label templates for the two reviewers. Both reviewers independently read every sampled file, even those with no calls. A label uses the one-based line and UTF-8 byte column of the start of the **call expression** (excluding `await`). For each actual in-scope request record:

- `method`: uppercase HTTP verb, or `dynamic` if the value cannot be resolved from the checked-in source.
- `url_kind`: `literal`, `template`, or `dynamic`. Record a root-relative normalized `path`, with `{param}` for unknown interpolation segments, when supported by source. Otherwise use `null`. Do not retain URL origins, credentials, query strings, fragments or private configuration values. A URL constructed from an unresolved base must not be called a fully resolved literal.
- `base`: `literal`, `config`, `env-name`, `unresolved`, or `none`; optional name of a checked-in constant/environment variable (not its value). Never inspect actual environment values or run application code.
- Record the source expression's library and use `note` for uncertain wrapper or dynamic cases. If uncertain whether a call is HTTP at all, put it in `ambiguous` with the reason; report ambiguous counts separately rather than silently including it in truth.

Examples (line and column are the start of the call):

| Source | Method | URL kind | Path | Base |
|---|---|---|---|---|
| `requests.get('https://example.org/api/items?key=x')` | GET | literal | `/api/items` | literal |
| `client = httpx.Client(base_url=BASE); client.get(f'/items/{item_id}')`, with a known base `/api` | GET | template | `/api/items/{param}` | literal |
| `session.request(method, url)` with unknown arguments | dynamic | dynamic | null | unresolved |
| `cache.get('/items')`, confirmed mapping | not HTTP | — | — | — |

For all genuine non-HTTP lookalikes in a sampled file (mapping/cache `.get`, unrelated `.post`, `.request`, etc.), record coordinates in `lookalikes`; include at least 200 independently reviewed sites in the final corpus. Use additional files if needed, pinning their paths before reviewing results. Record other known HTTP libraries (outside the three assigned libraries) in `out_of_scope` to keep them out of this Python-specific score. Do not label based on a receiver's name alone: inspect binding, import, signature and relevant local call context. For example, an unrelated object named `client` is not automatically an HTTP client.

## Independent passes and holdout

1. Freeze `repos.lock` and the sample manifest before reviewing baseline output. At least 100 distinct `.py` source files across at least five pinned consumer repositories (20/repo initially), plus any extra negative sample files. Dev files may be used for development; reserve the complete held-out repositories, not just random files from dev repos.
2. Give both humans the same guide and blank sample (no detector predictions, no other person's annotations). Keep first and second labels separately. Do not use AI-generated labels as human ground truth. Do not expose either pass to the other reviewer until both are complete. Review ambiguous cases; reconcile differences after both are locked, recording disagreement before reconciliation. A disagreement is any union site where existence, library, method, URL kind, normalized path or base classification differs; report numerator/denominator and rate, and file-level coverage. Record both reviewers and adjudication decisions.
3. Dev-only numbers can guide fixes. Do not read held-out sources, labels, or misses while building the extractor. Independent label reviewers may inspect held-out sources; if the implementer is also a reviewer, keep their held-out annotations until **after** the candidate patch is frozen. Freeze baseline and candidate exact source revisions. Score held-out once against the finalized labels before inspecting any misses, record the first result, and do not tune and then present rescored numbers as held-out.
4. Report site precision/recall, method accuracy (over matched true sites with known method, missing predictions are errors), normalized URL accuracy on matched resolvable calls, dynamic-call share and dynamic-label accuracy, and false-positive rate on reviewed lookalikes (`false positives / reviewed non-HTTP lookalikes`, target <1%). Include counts and baseline/candidate values; no inferred accuracy claims from synthetic examples. Record repository-level dev and held-out results separately. Missing labels or unscored sites are not successes.

Existing AIR stores privacy-safe normalized `repository.http_clients.calls` and unresolved sites in coverage, rather than raw URLs. The benchmark uses that contract, not a separate competing list; the guide's path field deliberately matches the documented normalization. Neither a candidate path nor a route match proves execution or service identity.

Note: existing HTTP evidence intentionally drops URL origins and environment variable names, including when a checked-in example resolves the URL. Record the name only in the human annotation where useful; do not add it to public AIR output without reconciling the existing privacy contract with the maintainer.

## Pinned benchmark corpus

The initial sample is 100 distinct Python files, 20 per repository (60 development, 40 held out). These pins are recorded in `benchmarks/client-calls/repos.lock`.

| Split | Repository | Exact commit | Files |
|---|---|---|---:|
| Development | [python-gitlab/python-gitlab](https://github.com/python-gitlab/python-gitlab) | `de32563396e2389c05b274588c216b47cce6a6b8` | 20 |
| Development | [huggingface/huggingface_hub](https://github.com/huggingface/huggingface_hub) | `db026174ef7ee8e24ec513de1244f896993eada2` | 20 |
| Development | [Rapptz/discord.py](https://github.com/Rapptz/discord.py) | `f21785ac6ba3df7131be4a8ba4d279bf5f72bd61` | 20 |
| Held out | [langchain-ai/langsmith-sdk](https://github.com/langchain-ai/langsmith-sdk) | `290f06a628dffb2ca690e389dc48b629f5623312` | 20 |
| Held out | [microsoft/semantic-kernel](https://github.com/microsoft/semantic-kernel) | `f63e0ed87184485933684c2178660f161731f73e` | 20 |

The manifest is generated deterministically from filenames using seed 1543, with up to ten HTTP-like filenames per repository and the remainder selected by stable hash order. No extractor predictions or source bodies are used to select those files. Additional negative-sample files, if needed to reach 200 reviewed lookalikes, must be pinned before examining results.

## Reproducing the benchmark

Run from the Aletheore candidate checkout once the benchmark scripts are available. Use its installed Python environment. First generate the shared sample and an empty template:

```sh
python benchmarks/client-calls/make_sample.py \
  --root /tmp/client-calls-repos \
  --manifest /tmp/sample.json \
  --template /tmp/labels-template.json
```

Keep separate copies of the template as `/tmp/labels-first.json` and `/tmp/labels-second.json`; each person completes their own human annotations without seeing the other person's labels or extractor predictions. After both are locked, reconcile into `/tmp/labels-adjudicated.json`. Ground truth must share no code with the extractor.

After freezing the candidate, check out the corpus pins for final scoring (the reviewers may inspect source earlier on separate copies; do not expose held-out source or labels to the implementer before freezing):

```sh
while read -r role repo sha; do
  case "$role" in dev|held) ;; *) continue ;; esac
  directory=$(printf '%s' "$repo" | sed 's|/|--|g')
  git -C "/tmp/client-calls-repos/$directory" checkout --detach "$sha"
done < benchmarks/client-calls/repos.lock
```

Use unmodified Aletheore baseline commit `51ffe4212346d68f01aa601ce3e036d22ade4994` and the frozen candidate checkout. Replace the two source-directory paths with their actual locations. Record the candidate commit before final scoring:

```sh
python benchmarks/client-calls/score.py \
  --root /tmp/client-calls-repos \
  --manifest /tmp/sample.json \
  --first /tmp/labels-first.json \
  --second /tmp/labels-second.json \
  --truth /tmp/labels-adjudicated.json \
  --baseline-src /path/to/baseline/src \
  --candidate-src /path/to/candidate/src \
  --role all \
  --output /tmp/client-call-first-results.json
```

The scorer reports separate development and held-out aggregates, as well as per-repository results, disagreement and source/manifest/truth hashes. It rejects incomplete labels or fewer than 200 lookalikes in the final corpus and refuses to overwrite the first result. Use `--role dev` only for development iterations, with dev-only labels. Run the held-out evaluation once before viewing any misses. Record the original scores honestly, even if the candidate does not improve the baseline, in `benchmarks/client-calls/RESULTS.md` with the reviewer coverage, adjudication and reproducible command.

**Status:** the guide, sample, and scoring scripts are prepared locally. The human labels and benchmark results are pending. No held-out scores or misses have been examined.
