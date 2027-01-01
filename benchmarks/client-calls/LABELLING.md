# Python outbound HTTP labelling guide (#1543)

Scope: static outbound HTTP request sites through `requests`, `httpx`, or `aiohttp` only. Review pinned source, not scanner output. Include module calls, imported/aliased verbs, real sessions/clients (including async context managers), and one-hop local wrappers as defined below. Count a source call expression once, not runtime executions. Do not count client construction, URL building alone, route decorators, or response reads as requests. Calls through other HTTP libraries (including `httpx2`) are outside this Python-specific benchmark.

## Each reviewed file

Use the committed `benchmarks/client-calls/sample.json` as the authoritative shared list of pinned files. Generate identical blank label templates for the two reviewers using the command below. Both reviewers independently read every sampled file, even those with no calls. A label uses the one-based line and UTF-8 byte column of the start of the **call expression** (excluding `await`). For each actual in-scope request record:

- `method`: uppercase HTTP verb, or `dynamic` if the value cannot be resolved from the checked-in source.
- `url_kind`: `literal`, `template`, or `dynamic`. Record a root-relative normalized `path`, with `{param}` for unknown interpolation segments, when supported by source. Otherwise use `null`. Do not retain URL origins, credentials, query strings, fragments or private configuration values. When an unknown base can affect the URL, classify the URL as dynamic even if the supplied suffix is a literal; see the base rule below.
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

## Counting wrappers, tests and unresolved bases

Apply the following rules consistently in both human passes. Record zero sites for a file when none qualify.

**Direct calls and wrappers.** A qualifying direct library invocation is one site. Count a local wrapper caller instead only when the wrapper definition and caller are in the same sampled file, the binding can be established from the source, and the wrapper has exactly one direct in-scope request site to which it forwards the caller's arguments. Method/URL may still be dynamic. Follow at most one wrapper hop; do not chase arbitrary object methods, cross-module calls, inheritance, or chains of helpers. A wrapper used from a loop still counts as one source call site per expression.

- When any qualifying wrapper caller is labelled in `sites`, put the underlying library call in `out_of_scope` with the reason "represented by wrapper caller" so that it is intentionally excluded from scoring, rather than double-counted or marked ambiguous. Each distinct qualifying caller is labelled at its own coordinate. Do not also count the helper's internal request.
- If no qualifying caller is established in the sampled file, label the actual in-scope library invocation in its body. Multiple HTTP calls in one wrapper, forwarding through further helpers, or unresolved dispatch do not qualify for caller-level counting; label the direct sites individually where they occur.
- A high-level SDK call such as `project.mergerequests.get(1)` in python-gitlab is not itself a site: it is a resource abstraction, not an established one-hop local wrapper. If known to be an indirect HTTP API, record it in `out_of_scope`. If confirmed non-HTTP (e.g. a dictionary lookup), record it as a lookalike. If the receiver cannot be established, use `ambiguous` with a reason rather than guessing.

**Tests and mocks.** Test code follows the same static API rules. A real `httpx.Client(transport=httpx.MockTransport(...)).get(...)` request counts at the actual request expression: the real library API constructs and dispatches an HTTP request, even though the transport prevents network I/O. This is static source evidence, not proof of actual network traffic. A call on a fake receiver (e.g. `Mock().get('/a')`) or a call proven to be replaced by a mock/stub at that site is a non-HTTP lookalike if its shape resembles an HTTP call. Merely having a test filename or a fixture named "mock" is not enough to classify a call as fake.

**Unknown base.** If the client base or a URL prefix is unresolved and may affect the target, use `url_kind: dynamic`, not `literal` or `template`, even for a parameter-free relative path. Keep `path: null` if the complete normalized path cannot be established. Record a normalized path only if source and known API joining semantics establish it independently of the unknown portion (e.g. an RFC 3986 root-relative reference resets the base path). If an absolute literal target overrides the configured base, it is literal; if all unknown parts are recognizable interpolation segments of a known URL structure, it is template. An unknown base with a potential unknown path prefix is dynamic, not merely a template. Identify known config or environment-variable names, never their runtime values.

| Example | Label |
|---|---|
| `def load(path): return requests.get(path)`; `load('/a')` in the same file | `load('/a')` GET literal /a; inner `requests.get(path)` out_of_scope (represented) |
| `def load(path): return requests.get(path)` with no established local caller | `requests.get(path)` GET dynamic, path null |
| `def a(path): return b(path)`; `def b(path): return requests.get(path)`; `a('/a')` | label the qualifying one-hop call `b(path)` (dynamic); not the two-hop `a('/a')` |
| `project.mergerequests.get(1)` | out_of_scope: high-level SDK abstraction |
| `client = httpx.Client(transport=httpx.MockTransport(handler)); client.get('/a')` | real library site, GET; base/URL resolved per source |
| `fake = Mock(); fake.get('/a')` | lookalike |
| `client = httpx.Client(base_url=runtime_base); client.get('/a')` | GET dynamic, base unresolved, path null (unknown base path) |
| `requests.get('https://example.test/a')` | GET literal, path /a, base literal |

## Independent passes and holdout

1. Freeze `repos.lock` and the sample manifest before reviewing baseline output. At least 100 distinct `.py` source files across at least five pinned consumer repositories (20/repo initially), plus any extra negative sample files. Dev files may be used for development; reserve complete held-out repositories, not just random files from dev repos. Only import-stratum selection and dependency verification are permitted before freezing the candidate; do not read held-out call sites or run an extractor on them.
2. Give both humans the same guide and blank sample (no detector predictions, no other person's annotations). Keep first and second labels separately. Do not use AI-generated labels as human ground truth. Do not expose either pass to the other reviewer until both are complete. Review ambiguous cases; reconcile differences after both are locked, recording disagreement before reconciliation. A disagreement is any union site where existence, library, method, URL kind, normalized path or base classification differs; report numerator/denominator and rate, and file-level coverage. Record both reviewers and adjudication decisions.
3. Dev-only numbers can guide fixes. Do not read held-out sources, labels, or misses while building the extractor. Independent label reviewers may inspect held-out sources; if the implementer is also a reviewer, keep their held-out annotations until **after** the candidate patch is frozen. Freeze baseline and candidate exact source revisions. Score held-out once against the finalized labels before inspecting any misses, record the first result, and do not tune and then present rescored numbers as held-out.
4. Report site precision/recall, method accuracy (over matched true sites with known method, missing predictions are errors), normalized URL accuracy on matched resolvable calls, dynamic-call share and dynamic-label accuracy, and false-positive rate on reviewed lookalikes (`false positives / reviewed non-HTTP lookalikes`, target <1%). Include counts and baseline/candidate values; no inferred accuracy claims from synthetic examples. Record repository-level dev and held-out results separately. Missing labels or unscored sites are not successes.

Existing AIR stores privacy-safe normalized `repository.http_clients.calls` and unresolved sites in coverage, rather than raw URLs. The benchmark uses that contract, not a separate competing list; the guide's path field deliberately matches the documented normalization. Neither a candidate path nor a route match proves execution or service identity.

Note: existing HTTP evidence intentionally drops URL origins and environment variable names, including when a checked-in example resolves the URL. Record the name only in the human annotation where useful; do not add it to public AIR output without reconciling the existing privacy contract with the maintainer.

## Pinned benchmark corpus

The replacement sample has 100 distinct Python files, 20 per repository (60 development, 40 held out). The earlier filename-only selection was superseded before accepting either labelling pass or any scoring: huggingface_hub and semantic-kernel were removed because their sampled files lacked in-scope imports. Prefect and OpenAI's Python SDK replace them. OpenAI's current main declares `httpx2`, which is out of scope, so the explicitly pinned v2.20.0 release is used instead; no extractor output or call-site review guided that choice.

| Split | Repository | Exact commit | Declared supported dependency | Files |
|---|---|---|---|---:|
| Development | [python-gitlab/python-gitlab](https://github.com/python-gitlab/python-gitlab) | `de32563396e2389c05b274588c216b47cce6a6b8` | [pyproject.toml](https://github.com/python-gitlab/python-gitlab/blob/de32563396e2389c05b274588c216b47cce6a6b8/pyproject.toml): requests | 20 |
| Development | [PrefectHQ/prefect](https://github.com/PrefectHQ/prefect) | `07bc6a2475faab33cf21a4a7b02629baba45b300` | [pyproject.toml](https://github.com/PrefectHQ/prefect/blob/07bc6a2475faab33cf21a4a7b02629baba45b300/pyproject.toml): httpx | 20 |
| Development | [Rapptz/discord.py](https://github.com/Rapptz/discord.py) | `f21785ac6ba3df7131be4a8ba4d279bf5f72bd61` | [requirements.txt](https://github.com/Rapptz/discord.py/blob/f21785ac6ba3df7131be4a8ba4d279bf5f72bd61/requirements.txt): aiohttp | 20 |
| Held out | [langchain-ai/langsmith-sdk](https://github.com/langchain-ai/langsmith-sdk) | `290f06a628dffb2ca690e389dc48b629f5623312` | [python/pyproject.toml](https://github.com/langchain-ai/langsmith-sdk/blob/290f06a628dffb2ca690e389dc48b629f5623312/python/pyproject.toml): requests | 20 |
| Held out | [openai/openai-python](https://github.com/openai/openai-python) | `f2d096fe978a1fe67f58351ddbfa0d38f3d723b9` (v2.20.0) | [pyproject.toml](https://github.com/openai/openai-python/blob/f2d096fe978a1fe67f58351ddbfa0d38f3d723b9/pyproject.toml): httpx | 20 |

**Selection rule (before annotations or predictions):** retain the three eligible original pinned consumer repositories and replace the two ineligible ones with distinct Python consumer repositories declaring at least one exact supported dependency in their pinned package metadata. Require at least ten parseable Python source files with a direct absolute import of `requests`, `httpx` or `aiohttp`, and at least ten parseable Python files without these imports, per repository. Check dependency metadata and import declarations only. Parse pinned blobs with CPython 3.12; exclude non-regular files, vendored/third-party code and unparseable Python. Exact root package names in imports at any lexical depth are checked (qualified imports and aliases count; relative imports, comments, strings and `httpx2` do not). Selection never reads labels or HTTP detector output; the only source-derived signal is the presence of these import declarations. A file without a direct import may still contain a genuine HTTP call and must be labelled normally.

Within each repository, rank paths separately in each stratum by SHA-256 of UTF-8 `1543:owner/repo:relative/path.py`, take the first ten from each, then sort the selected paths. These 50 import-positive and 50 other files are not ground truth positives or negatives; humans determine that independently. The selector prints aggregate stratum counts, never source contents. At these pins the available import-positive file counts are 37 (python-gitlab), 156 (Prefect), 12 (discord.py), 19 (LangSmith), and 80 (OpenAI Python); each contributes exactly ten to the frozen initial manifest. These are import counts only, not verified HTTP site counts. Held-out repositories remain completely unused for extractor development; only mechanical import classification and dependency metadata were inspected.

If 200 reviewed lookalikes cannot be reached in the initial sample, add the next unused hash-ranked import-negative files in repository order, round-robin across the same five pins, before viewing any extractor output. Freeze one shared extended manifest, give both reviewers the same new blank rows, and preserve all previously completed labels. If a repository has no confirmed in-scope site after both passes, do not claim five positive repository contexts; expand the sample by the next unused hash-ranked import-positive files before any detector output is examined and have both reviewers independently review those files. Record all additions and keep the held-out split intact.

## Reproducing the benchmark

Run from the Aletheore candidate checkout with its installed CPython 3.12 environment. The committed `benchmarks/client-calls/sample.json` is the initial frozen manifest. Regenerate a temporary copy and verify it matches before using the empty template:

```sh
python benchmarks/client-calls/make_sample.py \
  --root /tmp/client-calls-repos \
  --manifest /tmp/sample.json \
  --template /tmp/labels-template.json
cmp benchmarks/client-calls/sample.json /tmp/sample.json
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

Use unmodified Aletheore baseline commit `51ffe4212346d68f01aa601ce3e036d22ade4994` and the frozen candidate checkout. Replace the two source-directory paths with their actual locations. Record the candidate commit before final scoring. If additional pinned negative-sample files were jointly added before reviewing results, use the identical extended manifest agreed by both reviewers instead:

```sh
python benchmarks/client-calls/score.py \
  --root /tmp/client-calls-repos \
  --manifest benchmarks/client-calls/sample.json \
  --first /tmp/labels-first.json \
  --second /tmp/labels-second.json \
  --truth /tmp/labels-adjudicated.json \
  --baseline-src /path/to/baseline/src \
  --candidate-src /path/to/candidate/src \
  --role all \
  --output /tmp/client-call-first-results.json
```

The scorer reports separate development and held-out aggregates, as well as per-repository results, disagreement and source/manifest/truth hashes. It rejects incomplete labels or fewer than 200 lookalikes in the final corpus and refuses to overwrite the first result. Use `--role dev` only for development iterations, with dev-only labels. Run the held-out evaluation once before viewing any misses. Record the original scores honestly, even if the candidate does not improve the baseline, in `benchmarks/client-calls/RESULTS.md` with the reviewer coverage, adjudication and reproducible command.

**Status:** the guide, sample, and scoring scripts are included in this draft. The human labels and benchmark results are pending. No held-out scores or misses have been examined.
