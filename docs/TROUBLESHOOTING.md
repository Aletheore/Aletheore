# CLI troubleshooting

These examples assume Aletheore is installed and you are running it from the
project directory. Paths and evidence schema versions in messages vary by
installation.

## No coding agent found

**Message** (line wrapping may vary):

```text
error: no coding agent found. Install one (Claude Code, Codex CLI, OpenCode,
Gemini CLI or Ollama) so its command is on your PATH, or set an API key such as
ANTHROPIC_API_KEY or OPENAI_API_KEY, then run the audit again. To pick one
explicitly, pass --agent NAME.
```

**Why:** the deterministic scan succeeded, but `aletheore audit` cannot find
an available agent for its reasoning phase.

**Fix:** install and sign in to a supported CLI, or configure an API key for
a supported provider. Run the audit again. `--agent NAME` selects an adapter
rather than installing it.

| Agent name | Required command or environment variable |
| --- | --- |
| `claude` | `claude` |
| `codex` | `codex` |
| `opencode` | `opencode` |
| `gemini-cli` | `gemini` |
| `mistral-vibe` | `mistral-vibe` |
| `grok-build` | `grok` |
| `ollama` | Reachable local Ollama server with the model installed |
| `anthropic` | `ANTHROPIC_API_KEY` |
| `openai` | `OPENAI_API_KEY` |
| `mistral` | `MISTRAL_API_KEY` |
| `grok` | `XAI_API_KEY` |
| `gemini` | `GEMINI_API_KEY` |
| `deepseek` | `DEEPSEEK_API_KEY` |

For example, run `aletheore audit --agent claude` after setting up Claude
Code. For the CLI versions of Gemini and Grok, use
`aletheore audit --agent gemini-cli` and `aletheore audit --agent grok-build`,
respectively. The names `gemini` and `grok` select API adapters instead.

For a local Ollama installation, run `ollama list` to check the server and
available models. If the server is not running, start the Ollama application
or run `ollama serve` in a separate terminal. If the audit model is missing,
check the Ollama entry in `KNOWN_ADAPTERS` in
[`aletheore/cli.py`](../src/aletheore/cli.py) for your installed version.
For this version, the default is `llama3.1:8b`, so run
`ollama pull llama3.1:8b`. Then run
`aletheore audit --agent ollama`.

If you only need the evidence, run `aletheore scan`, which does not
require an agent. An audit that reaches this error also leaves the evidence
available in `.aletheore/air.json`.

## Requested agent is unavailable

**Example messages:**

```text
error: requested adapter 'claude' is not available on PATH
error: requested adapter 'openai' is not available on PATH
```

**Why:** the selected adapter cannot be used. For a CLI adapter, its command
may not be installed or may be missing from your shell's PATH. For an API
adapter, its credentials may be missing even though the current error
mentions PATH. For Ollama, the local server may be unreachable.

**Fix:** choose the check for the requested adapter:

- CLI: look up its executable in the table and check that command. For
  example, for `gemini-cli`, run `gemini --version` or
  `Get-Command gemini` in PowerShell. Install the selected CLI if needed and
  open a new terminal after changing PATH.
- API: configure the corresponding key from the table; installing another
  CLI will not fix a missing API credential.
- Ollama: follow the server and model checks in the preceding section.

Use the agent name from the table with `--agent`, not necessarily the
executable name.

## Incorrect project path

**Messages:**

```text
error: path does not exist: missing
error: path is not a directory: app.py
```

**Why:** the path supplied to the command does not exist or names a file
instead of a directory.

**Fix:** change to the project directory and run `aletheore scan`, or pass an
existing project directory explicitly, for example `aletheore scan ./my-project`.

Scanning an ordinary folder without Git is supported, but scanning your home
directory instead of your project may trigger the safety prompt. Choose the
actual project folder rather than bypassing that prompt.

## No evidence in the current directory

**Example message** (path varies):

```text
error: no evidence found at /tmp/project/.aletheore/air.json - run 'aletheore scan /tmp/project' first
```

**Why:** the query reads a previous scan, and none exists in the selected
directory. You may be in the wrong folder.

**Fix:** point to the intended project with `aletheore query endpoints --path
./my-project`, or run `aletheore scan` from that project first.

## Empty endpoint list or dependency graph

**Output:** after a successful scan, `aletheore query endpoints` may return:

```json
{
  "checked": true,
  "endpoints": []
}
```

The same scan also produces this message when running
`aletheore healthcheck --base-url http://127.0.0.1:8000`:

```text
No API endpoints are mapped in .aletheore/air.json, so there is nothing to check. Run `aletheore scan` on a repo that defines HTTP routes first.
```

**Why:** this is not a scan error. Endpoint mapping may have been disabled,
or the scanner could not find supported route definitions. When mapping is
disabled, the endpoint query reports `checked: false` with a skipped reason.
An unsupported source language can also produce an empty module dependency graph. For example, a directory containing only a Fortran
source file produced empty `languages`, `modules` and `endpoints` lists
in the evidence.

**Fix:** check that you scanned the correct project, that its source files
are not excluded, and that the language and framework are covered by
Aletheore's [CLI documentation](../src/README.md). If endpoint mapping was
disabled, scanning again without changing that setting may leave it disabled.
Run `aletheore scan --map-endpoints` and query or run healthcheck again. For
unsupported languages or route shapes, report a minimal example in the
[issue tracker](https://github.com/Aletheore/Aletheore/issues). An empty
list does not prove that a project has no endpoints.

## Evidence schema is incompatible after an upgrade

**Example message** (path and versions vary):

```text
error: /tmp/project/.aletheore/air.json was written with evidence schema '0.0.0', which isn't compatible with this build's evidence schema (0.10.0) - re-run 'aletheore scan' to refresh it
```

**Why:** the existing evidence was written using a schema that the current
CLI cannot read.

**Fix:** if you need the old snapshot for historical comparisons, copy
`.aletheore/air.json` to a separate location **before** running another scan,
which overwrites that file. Then run `aletheore scan` from the same project
and rerun the query.
Do not edit the version field manually; a different version can have a
different evidence structure.

## Scan is slow on a large repository

The [scan command reference](../src/README.md) lists options for skipping
checks. Each skipped check also removes coverage:

- `--no-check-vulnerabilities` skips the OSV.dev dependency-vulnerability check,
  so the scan will not report vulnerabilities that check would find.
- `--no-check-licenses` skips dependency-license lookups and the repository's
  declared-license check. The report will omit dependency-license
  classifications and findings.
- `--no-check-static-analysis` skips the static-analysis scanners, including
  the opt-in ones. Their findings will not appear in the scan report.

Use these flags only when the omitted coverage is acceptable. To report a scan
that is still slow, use the [bug report template](../.github/ISSUE_TEMPLATE/bug-report.md)
and include the repository size, language mix, elapsed time, Aletheore version,
and exact `aletheore scan` command with its flags.

## Vulnerability check was skipped

**Example output** (`aletheore query vulnerabilities`):

```json
{
  "checked": false,
  "reason": "OSV.dev unreachable or timed out: <urlopen error ...>",
  "findings": []
}
```

The dashboard shows `Not checked` with the same `reason` string. If you compare
two snapshots where either one skipped the check, `aletheore diff
--fail-on-new-vulnerabilities` prints to stderr and does not enforce the gate:

```text
note: --fail-on-new-vulnerabilities not enforced: the vulnerability check was skipped in the new snapshot. Diff two scans that both ran it (no --no-check-vulnerabilities).
```

(The message names `the old`, `the new`, or `the old and the new` snapshot.)

**Why:** `check_vulnerabilities` in
[`aletheore/vulnerabilities.py`](../src/aletheore/vulnerabilities.py) posts
uncached dependency pins to `https://api.osv.dev/v1/querybatch` with a
10-second timeout (`DEFAULT_TIMEOUT_SECONDS`). Rather than failing the whole
scan when that request raises a network, timeout, or OS error, Aletheore
records `checked: false` with the `OSV.dev unreachable or timed out: ...`
reason and continues. Common causes are:

- No internet connection, a firewall, or a proxy blocking `api.osv.dev`.
- A corporate proxy that re-signs HTTPS traffic with a private CA.
  `_tls_context()` explicitly supplies `certifi`'s CA bundle when creating its
  TLS context, so it uses that bundle instead of the system trust store.
  Setting `SSL_CERT_FILE` does not override it.

Separately, passing `--no-check-vulnerabilities` skips the check intentionally
and records a different reason in `evidence.py`:
`skipped (--no-check-vulnerabilities)` (not `OSV.dev unreachable or timed out`).

Results for looked-up packages are cached for 24 hours in
`~/.cache/aletheore/vulnerability-cache.json`. Because only uncached or expired
pins trigger a request, a second scan can still report `checked: true` offline
if every dependency pin in the project is already in that cache. (If an
individual advisory detail lookup fails after the batch query succeeds, the
finding is still kept with an empty summary and severity instead of marking the
whole check as skipped.)

**Fix:**

- Restore network access to `https://api.osv.dev` (or configure your shell's
  standard `HTTPS_PROXY` / `HTTP_PROXY` environment variables for
  `urllib.request` if required by your network), then rerun `aletheore scan`.
- If you are behind a TLS-inspecting proxy and see certificate verification
  errors, `SSL_CERT_FILE` will not take effect because `_tls_context()` pins
  `certifi.where()` directly. Either bypass TLS inspection for `api.osv.dev` or
  append your proxy's CA certificate (PEM) to the file printed by
  `python -c "import certifi; print(certifi.where())"` in the same Python
  environment Aletheore runs in. Note that upgrading `certifi` overwrites that
  file, so you will need to re-append the CA certificate after an upgrade.
- If you intentionally want an offline scan without vulnerability lookups, pass
  `--no-check-vulnerabilities`. Remember that `aletheore diff
  --fail-on-new-vulnerabilities` only enforces when both snapshots ran the
  check.

## Semantic search index errors

`aletheore index` builds the local semantic search index used by
`aletheore query search-codebase`, `aletheore query answer`, and the matching
MCP tools. It defaults to a local Ollama server with
`hf.co/ggml-org/jina-embeddings-v2-base-code-Q8_0-GGUF:latest`.

### No index found

**Example message** (paths vary):

```text
no index found at /tmp/project/.aletheore/index - run 'aletheore index /tmp/project' first
```

**Why:** `query search-codebase` or `query answer` was run before an index was
built for that project.

**Fix:** run `aletheore index ./my-project` (or `aletheore index` from inside
the project directory), then rerun the query.

### Ollama not running or embedding model missing

**Example messages:**

```text
aletheore: local embedding model 'hf.co/ggml-org/jina-embeddings-v2-base-code-Q8_0-GGUF:latest' isn't pulled yet - running 'ollama pull hf.co/ggml-org/jina-embeddings-v2-base-code-Q8_0-GGUF:latest' now (this only happens once)...
```

```text
could not reach a local embedding model at http://127.0.0.1:11434/v1 - Ollama doesn't appear to be running.

To use local, private embeddings (nothing leaves your machine):
  1. Install Ollama: https://ollama.com/download
  2. Start it (it usually starts automatically after install; if not, run 'ollama serve')
  3. Pull the embedding model: 'ollama pull hf.co/ggml-org/jina-embeddings-v2-base-code-Q8_0-GGUF:latest'
  4. Run 'aletheore index' again
```

If Ollama answers with something other than a connection error, the message
reads:

```text
could not reach embedding model 'hf.co/ggml-org/jina-embeddings-v2-base-code-Q8_0-GGUF:latest' at http://127.0.0.1:11434/v1 (<ExceptionType>) - try 'ollama pull hf.co/ggml-org/jina-embeddings-v2-base-code-Q8_0-GGUF:latest' and confirm ollama is running
```

**Why:** when Ollama is installed (`ollama` is on `PATH`) but its server is not
running, Aletheore first tries to start it automatically via
`_try_auto_start_ollama_server`, printing:

```text
aletheore: Ollama is installed but its server isn't running - starting 'ollama serve' now...
```

If spawning fails or the server does not come up in time, it prints
`aletheore: could not start 'ollama serve' (<ExceptionType>); continuing without it`
or
`aletheore: 'ollama serve' didn't respond within 30s - continuing without it`
before showing the setup instructions above. On first use, Aletheore also
automatically runs `ollama pull <model>` when the `ollama` binary is on `PATH`.
If Ollama is not installed, fails to start, or the pull fails, indexing cannot
embed the repository locally.

**Fix:** install Ollama, start it with `ollama serve` (or open the Ollama app),
run `ollama pull hf.co/ggml-org/jina-embeddings-v2-base-code-Q8_0-GGUF:latest`,
and rerun `aletheore index`.

### OpenAI fallback refused in a non-interactive terminal

**Message** (prefixed by the Ollama hint above):

```text
... An OPENAI_API_KEY is configured and could be used as a fallback, but this isn't an interactive terminal, so Aletheore won't send code to OpenAI without being asked - run this from a real terminal to be prompted.
```

**Why:** `OPENAI_API_KEY` is set, but Ollama is unreachable and stdin is not
interactive. Aletheore refuses to send repository code to OpenAI's embeddings
API without explicit confirmation.

**Fix:** either start local Ollama so nothing leaves your machine, or rerun
`aletheore index` from an interactive terminal to confirm (or decline) the
OpenAI fallback.

### Index dimension or embedder mismatch

**Example messages** (paths, dimensions, and model names vary):

```text
the index at /tmp/project/.aletheore/index holds 768-dimension vectors but the query embedded to 1536 dimensions - the embedding provider available now differs from the one used to build this index. Re-run 'aletheore index /tmp/project' to rebuild it with the provider currently available
```

```text
the index at /tmp/project/.aletheore/index was built with 'hosted:...' embeddings but this query embedded with 'local:...' - both happen to produce 768-dimension vectors, so without this check the search would silently rank against an unrelated vector space instead of failing loudly. Re-run 'aletheore index /tmp/project' to rebuild it with the provider currently available
```

**Why:** the existing index was built with a different embedding provider or
model than the one available for the query. Even when two models both output
768-dimension vectors, their vector spaces are incompatible.

**Fix:** rebuild the index with `aletheore index ./my-project` so stored
vectors and query vectors come from the same embedder, then rerun the query.

## Code graph index errors

`aletheore explain`, `aletheore path`, `aletheore neighbors`, and the
`aletheore_explain` MCP tool read the SQLite code graph index written by
`aletheore scan` at `.aletheore/graph.db`.

### Missing, unreadable, or incompatible code graph index

**Example messages:**

```text
error: no code graph index; run 'aletheore scan' first
error: the code graph index was written by a different version; run 'aletheore scan' first
error: the code graph index cannot be read (DatabaseError); run 'aletheore scan' first
```

**Why:** `.aletheore/graph.db` does not exist yet, has no metadata yet, was
written by another schema version after an Aletheore upgrade, or could not be
opened in read-only mode.

**Fix:** run `aletheore scan ./my-project` (or `aletheore scan` from inside the
project directory) to build or refresh `.aletheore/graph.db`.

### Stale code graph index warning

**Example messages** (reason varies):

```text
warning: the code graph index may be stale (the repository is at a different commit than the one that was scanned); run 'aletheore scan'
warning: the code graph index may be stale (files changed in the working tree since the scan); run 'aletheore scan'
warning: the code graph index may be stale (the index is older than the last scan); run 'aletheore scan'
```

**Why:** the command still returns results from the stored graph, but the
repository's `HEAD` commit changed, tracked files changed in the working tree
since a clean scan, or `.aletheore/air.json` was rebuilt more than two minutes
after `.aletheore/graph.db`.

**Fix:** rerun `aletheore scan` so symbol definitions and call edges match the
current files.

### Unknown or ambiguous symbol selector

**Example messages:**

```text
error: no symbol matches 'process_orders'; did you mean process_order?
error: 'run' names 2 definitions; pick one by its full id (FILE:NAME can still be ambiguous):
  src/a.py::run  (function, src/a.py:1)
  src/b.py::run  (function, src/b.py:10)
```

**Why:** the selector did not match any indexed symbol, or matched multiple
definitions across files or within the same file (for example nested functions
or overloads).

**Fix:** pass one of the listed full symbol IDs (`path::Qualified.name`), or
narrow an ambiguous name with `FILE:NAME` or `Class.method` (note that `FILE:NAME`
can still match multiple definitions inside the same file).

## Function facts errors (`aletheore facts`)

### Repository not scanned for facts yet

**Example message:**

```text
not indexed yet, run aletheore scan
```

**Why:** `.aletheore/` has no function-facts table yet (for example, the repository
has not been scanned or the scan ran with `ALETHEORE_NO_FUNCTION_FACTS=1`).

**Fix:** run `aletheore scan ./my-project` without `ALETHEORE_NO_FUNCTION_FACTS=1`,
then rerun `aletheore facts <target>`.

### Target file or function not found in facts

**Example message:**

```text
no facts for src/missing.py
```

**Why:** `<target>` did not match any indexed file path or qualified/method name
in the stored facts (generated, minified, or >1 MB files are skipped during scan,
and new files added since the last scan are not indexed yet).

**Fix:** check the repository-relative path or symbol name, or rerun `aletheore scan`
if the file was recently added.

## Citation verification errors (`aletheore verify`)

### Missing report, unreadable report, or invalid UTF-8

**Example messages:**

```text
error: report file not found: report.md
error: could not read report.md: ...
error: report.md is not valid UTF-8: ...
```

**Why:** the report path passed to `aletheore verify` does not exist, could not
be read, or contains non-UTF-8 bytes.

**Fix:** verify the report file path and encoding (UTF-8), then rerun
`aletheore verify <report> --path ./my-project`.

### Missing or unusable scan evidence

**Example message:**

```text
error: no usable evidence at /path/to/repo/.aletheore/air.json - run 'aletheore scan /path/to/repo' first
```

**Why:** `aletheore verify` checks citations against `.aletheore/air.json`, which
has not been created yet or could not be loaded.

**Fix:** run `aletheore scan ./my-project` first, then rerun `aletheore verify`.

### Unverified citations (`exit code 1`)

**Example message:**

```text
3 of 5 citations in report.md verified against /path/to/repo.
Unverified citations:
  - src/app.py:999 (line out of range)
```

**Why:** one or more `file:line` references in the report point to a missing file,
a non-existent line number, or a location not yet in the index.

**Fix:** correct or remove the reported citations in the markdown file (use
`--json` if consuming results in CI).

## MCP installation errors (`aletheore mcp-install`)

### Workspace guard blocks a broad directory

**Example message:**

```text
/home/user is your home directory, not a project: no .git, package.json, pyproject.toml or other project files were found there. Using it would read everything inside.
```

**Why:** running `aletheore mcp-install` (or `scan`) against a filesystem root,
home directory, or personal folder without project markers triggers the workspace
guard. In interactive terminals it prompts `[y/N]`; non-interactive runs exit `2`.

**Fix:** pass the project directory (`aletheore mcp-install ./my-project`), or pass
`--yes` (or set `ALETHEORE_ASSUME_YES=1`) if you intentionally want to proceed.

### Unknown MCP client target

**Example message:**

```text
error: unknown target(s): foo. Valid targets: claude-code, cursor, vscode, kiro, opencode, antigravity, roo, zed, gemini-cli, qwen-code, junie, kilo-code, codex-cli, claude-desktop, windsurf
```

**Why:** one or more `--target` values are not recognized client names.

**Fix:** choose from the listed valid targets, or omit `--target` (use
`--dry-run` first to preview config paths).

### Skipped JSONC/commented config files or symlink escapes

**Example messages:**

```text
zed: skipped (existing file is JSONC and rewriting would destroy comments or trailing commas): ...
error: at least one target was skipped because its config path escapes the repo via a symlink - see the per-target lines above for which one.
error: nothing was written; skipped or failed: ...
```

**Why:** existing JSON config files containing comments or invalid JSON are not
overwritten automatically (so comments are not stripped), and config paths
pointing outside the repository through a symlink are blocked for safety.

**Fix:** for JSONC files, merge the printed JSON snippet manually into your client
config; for symlink errors, replace the symlink inside the repository with a regular
directory/file and rerun `aletheore mcp-install`.
