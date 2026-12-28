# Weakened checks

`replay.py` runs Shield's weakened-checks comparison (`src/aletheore/shield/weakened.py`) over past commits of local
repositories. It reads git only: nothing is checked out, no project code runs and nothing is downloaded.

    python benchmarks/weakened-checks/replay.py --commits 600 --out out.jsonl REPO [REPO ...]

## Result, 2026-12-28

The last 600 non-merge commits of 11 repositories (this one, Orca, zod, axios, Gson, AutoMapper, Gin, Serde, Slim,
Guzzle, Django). 5,069 commits touched a file the check reads.

- 195 commits (3.8%) got a finding other than a silenced check: mostly removed tests, then dropped assertions.
- No commit was reported for skipping an existing test. A text search for added skip markers in the same commits was read
  by eye (at most 45 lines for the first three repositories together and 12 for each other one). All that were
  read were conditional, or came with a new test or one that was already disabled another way. So the replay says the
  check stays quiet when it should; that it does report a skip is shown only by the unit tests, one per language style.
- 36 findings picked at random were read against the diff by Claude, not by a second person. That reading found two
  counting mistakes (Go's `fmt.Errorf`, and helper code below a test), since fixed. In several of the removed-test
  findings the commit also added a different test covering similar ground, which the message does not say.

These are commits people accepted, so the share says how often the check speaks on ordinary work, not how often it is
right about a bad change. How often agents weaken tests was not measured.
