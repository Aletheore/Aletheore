# Results

## Pilot, 2026-12-27: not the benchmark #2197 asks for

One repository, this one, which was looked at while building the feature. One labeller, a language model
(Claude Sonnet 5.6), not two people. 62 items at `8bc2047bc`, seed 1, 80 files, 40 per pool at most.
Treat it as a check that the harness works and a first hint, not as a measurement of accuracy.

| Metric | Result |
| --- | --- |
| Precision | 22/22 |
| Recall | 1/13 |
| Link accuracy | not labelled |
| Disagreement | needs a second labeller |

- Every extracted item sampled was a commit message. This repository's messages are long and explain themselves,
  so precision here is likely higher than elsewhere.
- The misses are mostly comments that give a reason without a `WHY`, `NOTE` or `DECISION` prefix. The feature
  reads only prefixed comments by design, so this is the cost of that rule, on a sample of 13.

```bash
python benchmarks/decisions/score.py benchmarks/decisions/pilot/key.jsonl benchmarks/decisions/pilot/labels_claude.jsonl
```

Still needed: at least 200 items over 5 repositories, two human labellers, held-out repositories, link labels and
30 staleness cases.
