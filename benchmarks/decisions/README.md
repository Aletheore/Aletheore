# Decisions benchmark

Measures what `aletheore query decisions` extracts, against hand labels.

```bash
python benchmarks/decisions/sample.py PATH_TO_REPO --out labels/NAME
# each labeller copies to_label.jsonl, fills in `decision` and `files`, without opening key.jsonl
python benchmarks/decisions/score.py labels/NAME/key.jsonl labels/NAME/alice.jsonl labels/NAME/bob.jsonl
```

`sample.py` needs `src` on `PYTHONPATH` and a full (not shallow) clone.

## Labelling guide

- `decision`: true if the text shown says why something is built or done the way it is, or states a choice about it.
  A description of what code does, a usage line, a dependency bump, a licence line or commented-out code is false.
- A fragment of a longer comment counts only if the fragment itself gives the choice or the reason.
- `files`: repository paths the decision governs, as many as apply. Leave empty if you cannot tell.
- Label alone. Do not run the feature on the repository before labelling.

## Metrics

- Precision: of the sampled items the feature returned, the share labelled a decision.
- Recall: of all sampled commit messages and comment lines labelled a decision, the share the feature returned.
- Link accuracy at 1 and 3: the feature's first 1 or 3 files for an item include a labelled one.
- Disagreement: the share of items two labellers marked differently. Those items are not scored.

Not covered yet: ADR files in the recall pool, and the staleness flag (it needs historical cases of reversed decisions).
