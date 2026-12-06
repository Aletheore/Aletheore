# Contributing

Pull requests are welcome. Development is driven by the maintainer, who is the
only one who merges, so review can take a while and a PR may be closed if it
doesn't fit the project's direction.

## Opening a pull request

You don't need to open an issue first. To send a PR:

1. Follow the [pull request template](.github/pull_request_template.md),
   including the test plan and checklist.
2. Sign off every commit (`git commit -s`) to certify the
   [Developer Certificate of Origin](https://developercertificate.org/). That is
   the only paperwork needed.
3. Read the Aletheore review. Within a few minutes of opening the PR, the
   `aletheore` bot posts a review summary and inline comments. Go through every
   inline comment before you ask for a human review:
   - If the finding is real, fix it and push. The bot marks a comment as no
     longer detected once the code changes.
   - If it is a false positive, reply `/dismiss` in that comment's own thread
     (not as a separate top-level PR comment), with a short reason after it,
     for example `/dismiss this path is only reached in tests`. Aletheore
     won't raise that finding again on this repo, so only dismiss when you are
     sure it is wrong; if you are unsure, say so in the thread and we will
     look.

   A PR with unaddressed bot findings usually gets sent back for them first,
   so doing this up front saves a round trip.

## Running the tests

The suite lives in `src/tests` and runs on Python 3.11, 3.12, 3.13 and 3.14 —
the versions CI tests. From a clean checkout:

    python -m venv .venv
    source .venv/bin/activate
    cd src
    pip install -e ".[dev]"

That installs the package in editable mode together with the test dependencies
(`pytest`, `pytest-asyncio`, `pytest-xdist` and friends). Then the whole suite
is one command from the `src` directory — `[tool.pytest.ini_options]` in
`src/pyproject.toml` sets `testpaths = ["tests"]`, so pytest looks in the `tests`
folder next to it:

    pytest

One file, or one test:

    pytest tests/test_cli.py
    pytest tests/test_cli.py::test_importing_cli_does_not_eagerly_load_heavy_dependencies

For a faster full pass, `pytest -n auto` spreads the suite across one worker
per core.

## What else is welcome

- **Bug reports and feature proposals** via [GitHub
  Issues](https://github.com/Aletheore/Aletheore/issues) — the issue
  templates cover bug reports, wrong findings (false positives and misses),
  documentation gaps, and proposals.
- **Security reports** — see [SECURITY.md](SECURITY.md), not a public issue.
- **Questions and discussion** via [GitHub
  Discussions](https://github.com/Aletheore/Aletheore/discussions).

## Licensing

Aletheore is licensed under the [GNU Affero General Public License v3.0](LICENSE). By
contributing, you agree that your contribution is licensed under the same terms, and the
sign-off certifies you have the right to submit it. Copyright stays with the contributor.
