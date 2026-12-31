# Aletheore for VS Code

See what the open file affects without leaving the editor. The extension is a
thin client over the tools Aletheore already ships; it reimplements none of the
analysis.

| Feature | Command | Transport |
| --- | --- | --- |
| Dependents of this file | `Aletheore: Show Dependents of This File` | MCP `aletheore_imported_by` |
| Blast radius of this file | `Aletheore: Show Blast Radius` | MCP `aletheore_get_blast_radius` |
| Tests for this file | `Aletheore: Show Tests for This File` | CLI `aletheore tests-for --json` |
| Function facts for this file | `Aletheore: Show Function Facts for This File` | CLI `aletheore facts --json` |
| Callers of the symbol under the cursor | `Aletheore: Show Callers of Symbol Under Cursor` | MCP `aletheore_calls` |
| Callees of the symbol under the cursor | `Aletheore: Show Callees of Symbol Under Cursor` | MCP `aletheore_calls` |
| Usages of the symbol under the cursor | `Aletheore: Show Usages of Symbol Under Cursor` | CLI `aletheore usages --json` |
| Explain the symbol under the cursor | `Aletheore: Explain Symbol Under Cursor` | MCP `aletheore_explain` |
| Findings for this file | `Aletheore: Refresh Findings for This File` (also on save) | MCP `aletheore_static_analysis` + `aletheore_secrets` |

Why MCP for six of the nine: the server returns structured answers (path
lists, call edges with `from`/`to`/`confidence`, symbol explanations with
callers/callees/tests, findings with severity and line), so nothing parses the
CLI's human-readable text. `tests-for`, `facts`, and `usages` have no MCP tool
yet, and their `--json` output is the same data the text reports render from.

`tests-for --json` requires Aletheore **0.18.0** or newer. A CLI without
the flag gets "update Aletheore" instead of a parse error. The command costs
about 400–600 ms (420–580 ms p50 in the benchmark), because the extension runs
the CLI as a subprocess: that is process start, not analysis.

MCP results are TOON-encoded; the extension decodes them with the format's
reference implementation (`@toon-format/toon`) instead of a local parser.

## Crash reports

If the extension itself fails with an unexpected error, it sends a report to
Aletheore's error tracker (Sentry): the error type, function names and line
numbers inside the extension, and the extension, VS Code, Node and operating
system versions. It never sends file paths, symbols, code or your workspace's
name, and nothing is sent unless there is a failure.

It is on by default. Any one of these turns it off: `aletheore.crashReporting`,
VS Code's own telemetry setting, `aletheore config crash-reporting off`, or
`ALETHEORE_CRASH_REPORTING=0`.

## Requirements

- `aletheore` on `PATH`, in the workspace's `.venv`, or set
  `aletheore.executablePath`. Missing CLI: the extension shows the install
  command and a link, never a stack trace.
- A workspace you trust: a cloned repository can ship both settings and a
  `.venv`, so nothing runs in a restricted workspace (see below).
- A scan of the repository. The extension never scans on open unless
  `aletheore.scanOnOpen` is enabled; without a scan it says so and offers the
  scan command. A save says the same once per repository and session, and never
  starts a scan. A scan that scan-on-open starts refreshes the active file's findings when
  it finishes.
- `Aletheore: Explain Symbol Under Cursor` reads the code graph index built by
  `aletheore scan`. With no code graph index (or an empty one), the server's
  error reaches you as a readable message offering **Scan now**, never a stack
  trace.

Findings are those of the last `aletheore scan`, not of the text you are
editing. After each refresh the Aletheore output channel gives the time of that
scan and says so when the file was modified since that scan began, because the
findings may then sit on old lines. For a scan the extension ran, "began" is the
moment it started, so a save made during the scan counts; for a scan it did not
run, the reference is the modification time of `.aletheore/air.json`. A
2-second tolerance covers filesystems with coarse timestamps, so a file saved
up to 2 seconds before the scan started is also reported as changed (the safe
side). Run the scan command to update them.

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| `aletheore.executablePath` | `""` | Explicit path to the `aletheore` executable. Machine scoped. |
| `aletheore.scanOnOpen` | `false` | Scan automatically when a file is opened and no scan exists. Machine scoped. |
| `aletheore.findingsOnSave` | `true` | Refresh the Problems entries for the saved file. |

## Workspace trust

The extension runs the `aletheore` CLI, and a repository can supply the binary
itself (`.venv/bin/aletheore`) as well as its own `.vscode/settings.json`. So in
a workspace you have not trusted, nothing is resolved or spawned — not the
configured path, not the `.venv` — and every command says so and offers
**Manage Workspace Trust**. `aletheore.executablePath` and
`aletheore.scanOnOpen` are machine scoped, so a repository cannot set them;
`capabilities.untrustedWorkspaces` declares the same thing to VS Code.

## Development

```sh
cd vscode
npm install
npm run compile
npm test        # unit tests (node:test), no display needed
```

The benchmark that measures this extension lives in
`benchmarks/vscode-extension/`; its results are in that folder's `RESULTS.md`.
