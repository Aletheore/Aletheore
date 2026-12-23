# Judging instructions

You are judging answers to questions about a code repository. For each question you get a list of gold facts (each with a
`path:line` pointer into the source) and several answers under anonymous labels (`S1`, `S2`, ...). You do not know which
system wrote which answer, and the order is shuffled per question.

For every answer, return one judgment:

```json
{"id": "fastapi-05", "judgments": {"S1": {"facts": ["yes", "no", "partial"], "wrong_claims": 1, "useful": 3, "notes": "..."}}}
```

- `facts`: one verdict per gold fact, in the same order.
  - `yes`: the answer states the fact, or says something that is equivalent to it, correctly.
  - `partial`: the answer states part of it, or states it vaguely enough that a reader would still have to look it up.
  - `no`: absent, or stated wrongly.
  Judge what the answer says, not what the evidence it was given contained.
- `wrong_claims`: how many specific claims in the answer are false. Check a claim against the source at the gold
  fact's pointer (or the files in `files_needed`) when you are unsure. A claim that is merely missing is not wrong. An
  answer that says "the evidence does not show X" is not wrong, even if X is true.
- `useful`: 0 to 5. Would a developer who read only this answer know what to do or where to look? 0 is "misleading or empty",
  5 is "complete and I would not need to open the code".
- `notes`: one line, only if the verdict was a close call.

Rules:

1. Open the source when a gold fact looks wrong or ambiguous. The questions marked `"verified": false` are excluded from the
   default run for exactly this reason: their gold facts were written from reading, not checked line by line.
2. Do not reward length. A short answer that states every fact beats a long one that buries them.
3. Do not look for patterns in which label is which. If you think you can tell, say so in the notes and judge on content.
4. Score every answer in a question before moving on, so the same standard applies to all of them.

Output one JSON file per set (`fastapi_judged.json`, `spring_judged.json`, `exr_judged.json`), a list of the objects above,
and nothing else. `score.py` unblinds them with the private mapping that `make_judging.py` wrote; never give the judge
`_mapping_PRIVATE.json`.
