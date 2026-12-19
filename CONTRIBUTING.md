# Contributing

Thanks for looking at Aletheore. About 30 people have already sent fixes, scanner
rules, client adapters, docs and bug reports, and every one of them is on the
contributors wall in the README. Your first PR can be small.

## Your first PR in about 30 minutes

1. Pick an issue labeled
   [good first issue](https://github.com/Aletheore/Aletheore/labels/good%20first%20issue).
   Comment "I'd like to take this" so nobody else starts the same one.
2. Set up and run the tests (below). Most starter issues touch one file plus its test.
3. Open the PR, sign off your commits (`git commit -s`), and read the bot's review.

You don't need to open an issue before a PR. If you're unsure whether an idea fits,
ask in [Discussions](https://github.com/Aletheore/Aletheore/discussions) first.

## Good places to start

These parts of the code take small, self-contained contributions, each with a
test next to an existing example you can copy:

- **Semgrep security rules**: `src/aletheore/static_analysis/semgrep_rules/`, one
  YAML file per rule, with a test in `src/tests/semgrep_rules/`. Seventeen rules
  exist today across Go, Java, Kotlin, JS, PHP, Ruby, Rust, Swift and C#.
- **MCP client targets** for `aletheore mcp-install`: `_MCP_CLIENT_CONFIGS` in
  `src/aletheore/cli.py`. Most targets are one entry plus a test; cite the client's
  own docs for the config path in a comment, as the existing entries do.
- **Endpoint route rules**: `src/aletheore/route_rules.py`, declarative rules
  checked against real projects.
- **Docs**: `docs/TROUBLESHOOTING.md`, `docs/GLOSSARY.md`, and the command
  reference in `src/README.md`.

## How review works

Development is led by the maintainer, who is the only one who merges, so review
can take a while. A PR may be closed if it doesn't fit the project's direction;
for bigger changes, opening a Discussion first avoids that.

Within a few minutes of opening a PR, the `aletheore` bot posts a review summary
and inline comments. Go through every inline comment before asking for a human review:

- If the finding is real, fix it and push. The bot marks a comment as no longer
  detected once the code changes.
- If it is a false positive, reply `/dismiss` in that comment's own thread (not as
  a separate top-level PR comment), with a short reason after it, for example
  `/dismiss this path is only reached in tests`. Aletheore won't raise that finding
  again on this repo, so only dismiss when you are sure it is wrong; if you are
  unsure, say so in the thread and we will look.

A PR with unaddressed bot findings usually gets sent back for them first, so doing
this up front saves a round trip.

Follow the [pull request template](.github/pull_request_template.md), including the
test plan and checklist. Sign off every commit (`git commit -s`) to certify the
[Developer Certificate of Origin](https://developercertificate.org/). That is the
only paperwork needed.

## Running the tests

The suite lives in `src/tests` and runs on Python 3.11, 3.12, 3.13 and 3.14, the
versions CI tests. From a clean checkout:

    python -m venv .venv
    source .venv/bin/activate
    cd src
    pip install -e ".[dev]"

That installs the package in editable mode together with the test dependencies
(`pytest`, `pytest-asyncio`, `pytest-xdist` and friends). Then the whole suite is
one command from the `src` directory:

    pytest

One file, or one test:

    pytest tests/test_cli.py
    pytest tests/test_cli.py::test_importing_cli_does_not_eagerly_load_heavy_dependencies

For a faster full pass, `pytest -n auto` spreads the suite across one worker per core.

## Other ways to help

- **Bug reports and feature proposals** via
  [GitHub Issues](https://github.com/Aletheore/Aletheore/issues). The templates
  cover bug reports, wrong findings (false positives and misses), documentation
  gaps, and proposals. A "wrong finding" report on a real repository is one of the
  most useful things you can send.
- **Security reports**: see [SECURITY.md](SECURITY.md), not a public issue.
- **Questions and discussion** via
  [GitHub Discussions](https://github.com/Aletheore/Aletheore/discussions).
- **Telling people about it.** If Aletheore helped you, a star or a short post
  about what it found is genuinely helpful for a solo-maintained project.

## Licensing

Aletheore is licensed under the [GNU Affero General Public License v3.0](LICENSE).
By contributing, you agree that your contribution is licensed under the same terms,
and the sign-off certifies you have the right to submit it. Copyright stays with
the contributor.
