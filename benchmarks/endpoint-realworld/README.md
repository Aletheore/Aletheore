# Scanner endpoint recall on real RealWorld implementations

Measures how many of an application's real HTTP routes `aletheore scan` finds, on **other people's code**: the open-source
implementations of the [RealWorld](https://github.com/gothinkster/realworld) ("Conduit") spec. Every implementation is meant to serve the
same 19 API routes, so the spec is the ground truth and no one has to read each repository to build an answer key.

- `corpus.txt`: one line per implementation, `name owner/repo commit` (a pinned commit; an optional trailing `ui` marks a server-rendered web
  app that serves pages, not the spec's API, so it is listed but left out of the mean).
- `score.py`: clones each repo at its pin into `~/dev/endpoint-realworld-corpus/`, scans a copy with a throwaway `HOME`, and compares the scanner's
  endpoints with the spec. `--json FILE` writes the per-repo misses and extras; `ALETHEORE_SRC` points it at a frozen copy of the scanner so a
  long run is not disturbed by edits.
- Two scores per repository. **Strict** keeps the `/api` prefix the spec names; **loose** drops it, because many apps mount under a base path
  the scanner cannot know (a proxy, a config value, `@ApplicationPath` in another module). Recall is what the spec needs that the scanner found;
  precision is what the scanner listed that the spec needs. An app that implements only part of the spec scores low recall however good the
  scanner is, so a low number is a prompt to open the repository, not a verdict.
- `first-run.txt`, `first-run-added.txt`: the numbers before any scanner change, kept so the fixes are measured against something. The added set's
  run already included the Hapi, Adonis and Symfony fixes.

```bash
python benchmarks/endpoint-realworld/score.py                 # every entry
python benchmarks/endpoint-realworld/score.py javalin phoenix # some
```

Results and what each miss turned out to be: [RESULTS.md](RESULTS.md).
