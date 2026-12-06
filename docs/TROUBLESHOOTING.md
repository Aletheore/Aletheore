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
| `ollama` | `ollama` and a running local model server |
| `anthropic` | `ANTHROPIC_API_KEY` |
| `openai` | `OPENAI_API_KEY` |
| `mistral` | `MISTRAL_API_KEY` |
| `grok` | `XAI_API_KEY` |
| `gemini` | `GEMINI_API_KEY` |
| `deepseek` | `DEEPSEEK_API_KEY` |

For example, run `aletheore audit --agent claude` after setting up Claude
Code. If you only need the evidence, run `aletheore scan`, which does not
require an agent. An audit that reaches this error also leaves the evidence
available in `.aletheore/air.json`.

## Requested agent is unavailable

**Message:**

```text
error: requested adapter 'claude' is not available on PATH
```

**Why:** the selected adapter cannot be used. For a CLI adapter, its command
may not be installed or may be missing from your shell's PATH. For an API
adapter, its credentials may be missing.

**Fix:** verify the CLI is available with `claude --version` (or
`Get-Command claude` in PowerShell), install it if needed, and open a new
terminal after changing PATH. For an API adapter, configure the corresponding
key from the table above. Use the agent name from that table, not necessarily
the executable name.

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

**Why:** this is not a scan error. The scanner could not find supported
route definitions. An unsupported source language can also produce an empty
module dependency graph. For example, a directory containing only a Fortran
source file produced empty `languages`, `modules` and `endpoints` lists
in the evidence.

**Fix:** check that you scanned the correct project, that its source files
are not excluded, and that the language and framework are covered by
Aletheore's [CLI documentation](../src/README.md). If endpoint mapping was
disabled, run `aletheore scan --map-endpoints` and query again. For unsupported
languages or route shapes, report a minimal example in the
[issue tracker](https://github.com/Aletheore/Aletheore/issues). An empty
list does not prove that a project has no endpoints.

## Evidence schema is incompatible after an upgrade

**Example message** (path and versions vary):

```text
error: /tmp/project/.aletheore/air.json was written with evidence schema '0.0.0', which isn't compatible with this build's evidence schema (0.10.0) - re-run 'aletheore scan' to refresh it
```

**Why:** the existing evidence was written using a schema that the current
CLI cannot read.

**Fix:** run `aletheore scan` from the same project, then rerun the query.
Keep the older snapshot separately if you need it for historical comparisons.
Do not edit the version field manually; a different version can have a
different evidence structure.
