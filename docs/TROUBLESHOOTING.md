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
  `_tls_context()` explicitly calls
  `ssl.create_default_context(cafile=certifi.where())`, so it uses `certifi`'s
  CA bundle instead of the system trust store. Setting `SSL_CERT_FILE` does not
  override that call.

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
