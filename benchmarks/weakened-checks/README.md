# Weakened checks

`replay.py` runs Shield's weakened-checks comparison (`src/aletheore/shield/weakened.py`) over past commits of local
repositories. It reads git only: nothing is checked out, no project code runs and nothing is downloaded.

    python benchmarks/weakened-checks/replay.py --commits 600 --out out.jsonl REPO [REPO ...]

## Result, 2026-12-28

The last 600 non-merge commits of 11 repositories (this one, Orca, zod, axios, Gson, AutoMapper, Gin, Serde, Slim,
Guzzle, Django). 5,069 commits touched a file the check reads.

- 199 commits (3.9%) got a finding other than a silenced check: mostly removed tests, then dropped assertions.
- One commit was reported for skipping a test that ran: Gson `a2b1c3c88` adds `@Ignore` to an existing test. The first
  version missed it, because the annotation spans several lines. A text search for added skip markers, read by eye (at
  most 45 lines for the first three repositories together and 12 for each other one), showed no other: the rest were
  conditional, or came with a new test or one that was already disabled another way.
- 36 findings picked at random were read against the diff by Claude, not by a second person. That reading found two
  counting mistakes (Go's `fmt.Errorf`, and helper code below a test), since fixed. The sample was drawn before the review fixes of the
  same day; the later runs were only compared with it, not sampled again. In several of the removed-test
  findings the commit also added a different test covering similar ground, which the message does not say.

These are commits people accepted, so the share says how often the check speaks on ordinary work, not how often it is
right about a bad change. How often agents weaken tests was not measured.
