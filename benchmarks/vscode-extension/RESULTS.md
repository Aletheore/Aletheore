# VS Code extension benchmark

What this measures: the extension's own transport code (`vscode/out/src/mcp.js`,
`vscode/out/src/cli.js`), not a reimplementation. Every number below comes from
`bench.mjs`, which spawns `aletheore mcp <repo>` exactly as the extension does,
calls the same tools, and compares each MCP answer against the CLI's answer for
the same query.

## Environment

| | |
| --- | --- |
| Machine | Apple M1, 16 GB, macOS 27.2.1 |
| Node | 26.14.0 (extension host is Node 20/22; the client is bundled to CJS) |
| npm | 11.21.3 |
| Aletheore | The project checkout at `95d57f1c`, installed editable into `.venv`. Its `--version` says `0.15.0`: that is the install's recorded metadata, not the code that ran. |
| Extension commit | `95d57f1c` + this branch's benchmark commits |

## Repositories

Cloned shallow at the pinned tag, then `aletheore scan` once, then the
benchmark. LOC counts Python files as `git ls-files '*.py' | xargs wc -l`.
"Indexed" is the number of files the scan's clusters list.

| Repository | Pin | Python LOC | Indexed files |
| --- | --- | --- | --- |
| `pallets/itsdangerous` | `2.2.0` → `096c8d4` | 1,736 | 9 |
| `psf/requests` | `v2.32.3` → `0e322af` | 11,209 | 21 |
| `encode/httpx` | `0.28.1` → `26d48e0` | 17,751 | 23 |
| `pallets/flask` | `3.1.0` → `ab81496` | 17,868 | 35 |
| `django/django` | `5.1` → `373cb30` | 473,187 | 963 |

The first three are the calibration set: they are what the harness and the
budgets were built against. `requests` and `flask` are held out — scored once,
after the harness was final, and not used to relax any budget.

## Method

- **Cold**: a fresh server process, MCP handshake, and the first
  `aletheore_imported_by` call, five trials per repository.
- **Warm**: one long-lived server; 40 sampled files for `dependents` and
  `secrets`, up to 20 `file:symbol` pairs for `calls`, 20 CLI invocations for
  `tests-for`. `static-analysis` is repo-wide, so it runs once.
- **Correctness**: for every sampled query, the MCP answer is compared with the
  CLI's answer for the same query (`query imported-by`, `query calls`,
  `query secrets`). `identical` is exact set equality; `capped` means the server
  said it had more edges than it returned (not an equality failure);
  `subset violations` would mean the MCP answer named something the CLI does not.

## Latency, milliseconds (p50 / p95)

| Repository | Cold | Dependents | Calls | Secrets | Tests-for |
| --- | --- | --- | --- | --- | --- |
| itsdangerous (1.7k LOC) | 637 / 760 | 1.6 / 5.0 | 2.6 / 4.9 | 1.3 / 1.8 | 420 / 429 |
| requests (11k, held out) | 800 / 865 | 1.7 / 6.8 | 3.3 / 9.7 | 1.4 / 6.6 | 439 / 482 |
| httpx (18k) | 1539 / 1960 | 1.4 / 8.0 | 5.2 / 48.3 | 1.2 / 1.9 | 474 / 623 |
| flask (18k, held out) | 654 / 842 | 1.4 / 6.2 | 4.1 / 10.6 | 1.3 / 2.0 | 468 / 929 |
| django (473k) | 890 / 946 | 1.8 / 3.8 | 144 / 377 | 1.4 / 2.7 | 580 / 1426 |

Reading it:

- Warm `dependents` and `secrets` are answered from the scan in **1–2 ms**;
  clicking the command is dominated by the editor, not by Aletheore.
- `calls` is computed on demand, so it grows with the number of call sites
  (144 ms p50 on Django's most-called constructor).
- `tests-for` is **420–580 ms p50, and that is process start**, not analysis:
  the extension runs `aletheore tests-for --json` as a subprocess. An MCP tool
  for `tests-for` would remove that cost; until then, it is the price of the
  feature and is stated in the extension's README.
- Cold start is 0.6–1.9 s, mostly Python import time. Nothing runs it on
  activation: the first command pays it, once per repository.

## Correctness

| Repository | Dependents | Calls | Secrets |
| --- | --- | --- | --- |
| itsdangerous | 9/9 identical | 8/8 identical | 9/9 identical |
| requests | 21/21 | 16/16 | 21/21 |
| httpx | 23/23 | 17/18 identical, 1 capped | 23/23 |
| flask | 35/35 | 15/15 | 35/35 |
| django | 40/40 | 8/9 identical, 1 capped | 40/40 |

No subset violations anywhere: in every comparison the MCP answer was a subset
of the CLI's, and where they differ the difference is visible below rather than
silent.

## Two behaviours the benchmark surfaced

Both are reported here, not worked around:

1. **`aletheore_calls` caps an edge list at 50 and can still say
   `truncated: false`.** On `django/contrib/admin/sites.py:__init__` the payload
   has `total_callers: 71`, 50 listed edges, and `truncated: false`. The
   extension therefore trusts the counts, not the flag: the header reads
   `callers of … (showing 50 of 71)`. The two `capped` rows above are this case.
2. **`query imported-by` and `query dependents` are different questions.** The
   MCP tool `aletheore_imported_by` returns direct importers; `query
   imported-by` does too; `aletheore dependents` (CLI) returns the transitive
   closure. The benchmark compares against `query imported-by`, because that is
   the same question. An earlier run against `dependents` produced a 3/40
   "mismatch" that was only the transitive superset — worth knowing before
   reading any other comparison.

## Resources

| Repository | MCP server RSS | Scan directory |
| --- | --- | --- |
| itsdangerous | 110 MB | 0.4 MB |
| requests | 45 MB | 1.4 MB |
| httpx | 112 MB | 2.2 MB |
| flask | 39 MB | 2.9 MB |
| django | 35 MB | 67 MB |

RSS is sampled from the server process after the warm loop; it reflects the
graph pages touched during the sampled queries, which is why it varies with the
sample rather than with repository size alone. The scan directory is what a
repository pays once: 67 MB for a 473k-line checkout.

## Budgets

`budgets.json` holds the ceilings, set once from the measurements above and
checked on every subsequent run:

```sh
node benchmarks/vscode-extension/bench.mjs \
  --repo ~/bench-repos/django --label django \
  --check benchmarks/vscode-extension/budgets.json \
  --out benchmarks/vscode-extension/results/django.json
```

A run that exceeds a ceiling prints `BUDGET: <name> <value> > <ceiling>` and
exits 1, so a regression is a red run instead of a judgement call. The
held-out repositories (`requests`, `flask`) passed the fixed budgets on their
first check.

## Reproducing

```sh
git clone --depth 1 --branch 5.1 https://github.com/django/django.git ~/bench-repos/django
~/oss-drafts/aletheore/.venv/bin/aletheore scan ~/bench-repos/django

cd vscode && npm ci && npm run compile && cd ..
node benchmarks/vscode-extension/bench.mjs \
  --repo ~/bench-repos/django --label django --samples 40 --correctness 20 --cold 5 \
  --out benchmarks/vscode-extension/results/django.json
```

The per-repository JSON in `results/` is the raw output; this file is the
summary. Numbers move with the machine — the point of the budgets is the shape
of the distribution and the order of magnitude, not the third digit.
