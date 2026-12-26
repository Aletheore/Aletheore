# Python client-call benchmark

See [LABELLING.md](LABELLING.md) for the independent human annotation protocol. This is a new benchmark for issue #1543, separate from the existing `http-client-route` join benchmark. It scores the Python extractor already present on main, not an artificial empty baseline.

## Reproduce

Use the committed `sample.json` as the authoritative shared manifest. Regenerate a temporary copy using CPython 3.12 (pinned import declarations only; no call-site review or extractor output), verify it matches, and generate the empty template:

```sh
python benchmarks/client-calls/make_sample.py --root /tmp/client-calls-repos \
  --manifest /tmp/sample.json --template /tmp/labels-template.json
cmp benchmarks/client-calls/sample.json /tmp/sample.json
```

Two humans independently fill separate copies of the label template, mark every reviewed file, and reconcile differences into an adjudicated truth file. Preserve the original files and never disclose the first pass to the second reviewer. Include a minimum of 200 reviewed non-HTTP lookalike sites (use the predeclared extension rule in LABELLING.md if needed). The revised manifest contains 10 import-positive and 10 other files per repository; both reviewers use the wrapper, mocking and unknown-base rules in LABELLING.md. Do not begin labelling until the revised guide and manifest are agreed. Keep held-out labels sealed until the candidate code is frozen.

Check out the exact pins in the corpus folders produced by `make_sample.py` (e.g. `git -C /tmp/client-calls-repos/python-gitlab--python-gitlab checkout --detach <SHA>`), without installing or executing any code from those repositories. Baseline is the unmodified Aletheore source at `51ffe4212346d68f01aa601ce3e036d22ade4994` (the baseline specified in the published guide); candidate is the frozen patch's source. Use the repository's installed Python environment. If both reviewers agreed on an extended manifest of additional pinned negative-sample files before reviewing results, use that identical manifest instead:

```sh
python benchmarks/client-calls/score.py --root /tmp/client-calls-repos \
  --manifest benchmarks/client-calls/sample.json --first /tmp/labels-first.json \
  --second /tmp/labels-second.json --truth /tmp/labels-adjudicated.json \
  --baseline-src /path/to/main/src --candidate-src /path/to/candidate/src \
  --role all --output /tmp/client-call-first-results.json
```

The scorer reads only labelled files' predictions and reports aggregate metrics for dev and held-out repositories separately, before reading misses. It refuses incomplete labels and will not overwrite the recorded output. A human must document reviewer identities, coverage, disagreement, any adjudication and baseline/candidate results in RESULTS.md. `--role dev` can be used for iterations before freezing the patch, supplying dev-only label files so held-out labels stay sealed. Never run a held-out benchmark until implementation and truth are frozen; preserve the first held-out results even if further fixes are made.
